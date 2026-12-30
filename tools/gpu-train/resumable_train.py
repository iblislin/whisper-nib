#!/usr/bin/env python3
# Copyright 2026 Iblis Lin <iblis@apache.org>
# SPDX-License-Identifier: Apache-2.0
"""Full, resumable training state for train_lora_r32.py (issue #74, step 1).

Why this exists: on 2026-12-11 the r5t run crashed at step 1362/1793 (disk full) and had to
restart from zero, because the trainer only kept adapter-only checkpoints. A checkpoint made here
holds everything a continued run needs for it to be EQUIVALENT to an uninterrupted one:

  adapter/            the LoRA adapter (peft save_pretrained, plus whatever `save_adapter` adds,
                      e.g. the processor) -- directly usable for evaluation and merging
  trainer_state.pt    optimizer, LR scheduler, GradScaler, the global step, and the data position
                      (epoch, batches already consumed in that epoch); with the CTC auxiliary loss
                      (#91) also `ctc_head`, the head's weights (`run_training(extra_state=...)`)
  rng-rank<R>.pt      python / numpy / torch / cuda RNG states, one file per rank
  meta.json           format version, step, reason ("periodic" | "final"), time, the training args,
                      and the fingerprint that a resume is checked against

A checkpoint is written to `ckpt-<step>.tmp`, every file is fsync'ed, and only then is the directory
renamed to `ckpt-<step>`. A directory without the `.tmp` suffix is therefore always complete; a
crash in the middle of a write leaves only a `.tmp` directory, which is ignored and later removed.

Data order: the training sampler is `EpochSampler`, a pure function of (seed, epoch, rank, world),
so "epoch + batches consumed" pins the exact position. The DataLoader is given its own
`torch.Generator`, because `iter(DataLoader)` otherwise draws a base seed from the GLOBAL torch RNG,
which would shift the dropout RNG stream of a resumed run relative to an uninterrupted one.

Distributed (single host, torchrun): every rank calls `CheckpointManager.save`; each rank writes its
own RNG file, rank 0 writes the rest and renames. The world size is part of the fingerprint.

Needs only torch (peft/safetensors only inside `load_adapter_weights`). The CPU equivalence test is
test_resumable_train.py in this directory.
"""
import hashlib
import json
import math
import os
import random
import re
import shutil
import time

import torch
from torch.utils.data import DataLoader, Sampler

FORMAT_VERSION = 1
CKPT_PREFIX = "ckpt-"
TMP_SUFFIX = ".tmp"
STATE_FILE = "trainer_state.pt"
META_FILE = "meta.json"
ADAPTER_SUBDIR = "adapter"
PROGRESS_FILE = "progress.json"
_CKPT_RE = re.compile(r"^ckpt-(\d+)$")

# Hyperparameters that must be identical to resume. Deliberately NOT here: max_steps (a run may be
# extended or shortened), deadline, checkpoint cadence, dev-loss cadence, paths, gradient
# checkpointing (does not change the arithmetic that matters here).
COMPAT_KEYS = ("base_model", "lora_r", "lora_alpha", "lora_dropout", "lr", "batch_size",
               "grad_accum", "warmup_steps", "seed", "timestamp_fraction", "prompt_fraction",
               "world_size")


class ResumeRefused(Exception):
    """The checkpoint does not belong to this run; the message lists what differs."""


# --------------------------------------------------------------------------- fingerprint

def file_sha256(path):
    h = hashlib.sha256()
    with open(path, "rb") as f:
        for chunk in iter(lambda: f.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def files_digest(paths):
    """One digest over several files, in the given order (the order matters to the data)."""
    h = hashlib.sha256()
    for p in paths:
        h.update(file_sha256(p).encode("ascii"))
    return h.hexdigest()


def build_fingerprint(args, world_size, **extra):
    """The values a resume is compared on: COMPAT_KEYS taken from `args` (a Namespace or dict),
    `world_size`, plus `extra` (data digest, vocabulary digests, model architecture...)."""
    src = vars(args) if not isinstance(args, dict) else args
    fp = {k: src.get(k) for k in COMPAT_KEYS if k != "world_size"}
    fp["world_size"] = world_size
    fp.update(extra)
    return json.loads(json.dumps(fp))      # plain JSON types only, so == is meaningful


def diff_fingerprints(saved, current):
    """Human-readable list of differences ([] when they match)."""
    out = []
    for k in sorted(set(saved) | set(current)):
        a, b = saved.get(k, "<absent>"), current.get(k, "<absent>")
        if a != b:
            out.append(f"{k}: checkpoint={a!r} current={b!r}")
    return out


def check_compatible(meta, fingerprint):
    if meta.get("format_version") != FORMAT_VERSION:
        raise ResumeRefused(f"checkpoint format_version={meta.get('format_version')!r}, "
                            f"this trainer reads {FORMAT_VERSION}")
    diffs = diff_fingerprints(meta.get("fingerprint", {}), fingerprint)
    if diffs:
        raise ResumeRefused("refusing to resume, the checkpoint was made by a different run:\n  "
                            + "\n  ".join(diffs))


# --------------------------------------------------------------------------- RNG

def capture_rng_state():
    st = {"python": random.getstate(), "torch": torch.get_rng_state()}
    try:
        import numpy as np
        st["numpy"] = np.random.get_state()
    except ImportError:
        pass
    if torch.cuda.is_available():
        st["cuda"] = torch.cuda.get_rng_state_all()
    return st


def restore_rng_state(st, log=print):
    random.setstate(st["python"])
    torch.set_rng_state(st["torch"])
    if "numpy" in st:
        import numpy as np
        np.random.set_state(st["numpy"])
    if "cuda" in st:
        if torch.cuda.is_available() and len(st["cuda"]) == torch.cuda.device_count():
            torch.cuda.set_rng_state_all(st["cuda"])
        else:
            log("WARNING: checkpoint has CUDA RNG states for a different device count; not restored")


# --------------------------------------------------------------------------- data order

class EpochSampler(Sampler):
    """Shuffled indices for one epoch as a pure function of (seed, epoch): the permutation comes
    from its own generator seeded seed+epoch, the tail that does not fill every rank is dropped
    (as DistributedSampler(drop_last=True)), and rank r takes every world-th index from r.
    `skip_next(k)` drops the first k indices of the NEXT iteration only: the resume position."""

    def __init__(self, n, seed, rank=0, world=1):
        self.n, self.seed, self.rank, self.world = n, seed, rank, world
        self.epoch = 0
        self._skip = 0

    def set_epoch(self, epoch):
        self.epoch = epoch

    def skip_next(self, n_samples):
        self._skip = max(0, int(n_samples))

    def _indices(self):
        g = torch.Generator()
        g.manual_seed(self.seed + self.epoch)
        perm = torch.randperm(self.n, generator=g).tolist()
        total = self.n // self.world * self.world
        return perm[:total][self.rank::self.world]

    def __iter__(self):
        idx = self._indices()[self._skip:]
        self._skip = 0
        return iter(idx)

    def __len__(self):
        return max(0, len(self._indices()) - self._skip)


def make_warmup_scheduler(optimizer, warmup_steps):
    """Linear warmup from lr/warmup to lr over `warmup_steps` steps, then constant. The learning
    rate used by optimizer step k (1-indexed) is lr * min(1, k / warmup_steps), exactly what the
    trainer applied before it had a scheduler object; scheduler.step() runs after each step."""
    w = warmup_steps if warmup_steps and warmup_steps > 0 else 0
    return torch.optim.lr_scheduler.LambdaLR(
        optimizer, lambda e: min(1.0, (e + 1) / w) if w else 1.0)


DECAY_KINDS = ("none", "linear", "cosine")


def make_scheduler(optimizer, warmup_steps, decay="none", total_steps=None):
    """Warmup (as make_warmup_scheduler), then the decay `decay` down to ~0 at step `total_steps`.

    The factor applied to the base lr by optimizer step k (1-indexed) is
        min(1, k / warmup) * decay_factor(p),   p = max(0, k - 1 - warmup) / (total - warmup)
    with decay_factor = 1 - p (linear) or 0.5 * (1 + cos(pi * p)) (cosine). So the first step after
    the warmup runs at the full lr, the last step (k = total) at 1 / (total - warmup) of it (linear),
    and p never exceeds 1. The curve is a function of the step counter only, and the counter is in
    the scheduler's state, so a resumed run continues the same curve: there is no restart. `total`
    is part of the curve, so a resume with another total_steps is a different run (the trainer puts
    it in the fingerprint when a decay is on). decay="none" is make_warmup_scheduler itself."""
    if decay not in DECAY_KINDS:
        raise ValueError(f"unknown lr decay {decay!r}; choose from {DECAY_KINDS}")
    if decay == "none":
        return make_warmup_scheduler(optimizer, warmup_steps)
    w = warmup_steps if warmup_steps and warmup_steps > 0 else 0
    if not total_steps or total_steps <= w:
        raise ValueError(f"lr decay {decay!r} needs total_steps > warmup_steps, "
                         f"got total_steps={total_steps!r} warmup_steps={w}")
    span = total_steps - w

    def factor(completed):
        k = completed + 1
        warm = min(1.0, k / w) if w else 1.0
        p = min(1.0, max(0, k - 1 - w) / span)
        return warm * ((1.0 - p) if decay == "linear" else 0.5 * (1.0 + math.cos(math.pi * p)))
    return torch.optim.lr_scheduler.LambdaLR(optimizer, factor)


def make_loader(dataset, sampler, batch_size, collate_fn):
    """DataLoader with its own generator (see the module docstring) and drop_last, as before."""
    return DataLoader(dataset, batch_size=batch_size, sampler=sampler, collate_fn=collate_fn,
                      num_workers=0, drop_last=True, generator=torch.Generator())


# --------------------------------------------------------------------------- files

def _fsync_path(path):
    fd = os.open(path, os.O_RDONLY)
    try:
        os.fsync(fd)
    finally:
        os.close(fd)


def _fsync_tree(root):
    for dirpath, _dirs, files in os.walk(root):
        for name in files:
            _fsync_path(os.path.join(dirpath, name))
        _fsync_path(dirpath)


def _atomic_write_json(path, obj):
    tmp = f"{path}.tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(obj, f, indent=1, sort_keys=True)
        f.flush()
        os.fsync(f.fileno())
    os.replace(tmp, path)


def write_folder(path, save):
    """`save(dir)` writes a folder that appears at `path` only when it is whole. One that is there
    already is replaced: a run that was stopped and goes on writes the same step again."""
    tmp = path + TMP_SUFFIX
    shutil.rmtree(tmp, ignore_errors=True)
    try:
        save(tmp)
        _fsync_tree(tmp)
        shutil.rmtree(path, ignore_errors=True)
        os.rename(tmp, path)
    except BaseException:
        shutil.rmtree(tmp, ignore_errors=True)          # free the space the failed write used
        raise
    _fsync_path(os.path.dirname(path))


def write_progress(path, **fields):
    """Atomically replace the small JSON file a notebook (or a person) reads to see progress."""
    fields["updated"] = time.strftime("%Y-%m-%dT%H:%M:%S%z")
    _atomic_write_json(path, fields)


def _jsonable(args):
    return json.loads(json.dumps(args, default=str))


class CheckpointManager:
    """Owns one checkpoint directory (`root`). All ranks call save(); see the module docstring."""

    def __init__(self, root, keep_last=2, rank=0, world=1, barrier=None, log=print):
        self.root, self.keep_last = root, max(1, int(keep_last))
        self.rank, self.world, self.log = rank, world, log
        self.barrier = barrier or (lambda: None)
        self.is_main = rank == 0
        if self.is_main:
            os.makedirs(root, exist_ok=True)
        self.barrier()

    # -- discovery
    def _path(self, step):
        return os.path.join(self.root, f"{CKPT_PREFIX}{step}")

    def list_complete(self):
        """[(step, path, meta)] ascending by step; only renamed (complete) directories that carry
        a readable meta.json and a trainer_state.pt."""
        out = []
        if not os.path.isdir(self.root):
            return out
        for name in os.listdir(self.root):
            m = _CKPT_RE.match(name)
            if not m:
                continue
            p = os.path.join(self.root, name)
            try:
                with open(os.path.join(p, META_FILE), encoding="utf-8") as f:
                    meta = json.load(f)
            except (OSError, ValueError):
                continue
            if not os.path.isfile(os.path.join(p, STATE_FILE)):
                continue
            out.append((int(m.group(1)), p, meta))
        return sorted(out, key=lambda t: t[0])

    def latest(self):
        done = self.list_complete()
        return done[-1][1] if done else None

    def remove_stale_tmp(self):
        """Delete leftover `ckpt-*.tmp` directories of a crashed write (rank 0 only; they are this
        class's own output and never complete)."""
        if not (self.is_main and os.path.isdir(self.root)):
            return
        for name in os.listdir(self.root):
            if name.startswith(CKPT_PREFIX) and name.endswith(TMP_SUFFIX):
                shutil.rmtree(os.path.join(self.root, name), ignore_errors=True)
                self.log(f"removed stale incomplete checkpoint {name}")

    def _prune(self, keep):
        """Keep the newest `keep` periodic checkpoints; final ones are never pruned."""
        periodic = [t for t in self.list_complete() if t[2].get("reason") != "final"]
        for _step, path, _meta in periodic[:max(0, len(periodic) - keep)]:
            shutil.rmtree(path, ignore_errors=True)
            self.log(f"pruned old checkpoint {os.path.basename(path)}")

    # -- writing
    def save(self, *, step, state, rng, meta, save_adapter, final=False):
        """Write ckpt-<step> atomically. `state` = dict for trainer_state.pt (optimizer, scheduler,
        scaler, position...), `rng` = this rank's capture_rng_state(), `meta` = extra meta fields,
        `save_adapter(dir)` = callback that writes the adapter (rank 0 only). Returns the final
        path on rank 0 (None on other ranks) or raises OSError on rank 0 after cleaning up."""
        final_path = self._path(step)
        tmp = final_path + TMP_SUFFIX
        err = None
        already = os.path.isdir(final_path)       # same step checkpointed before; one view for all ranks
        self.barrier()
        if self.is_main and not already:
            try:
                if os.path.isdir(tmp):
                    shutil.rmtree(tmp)
                # Make room first: keep_last-1 old ones (at least 1) while the new one is written.
                # A final checkpoint adds no periodic one, so it needs no room made.
                if not final:
                    self._prune(max(self.keep_last - 1, 1))
                os.makedirs(tmp)
            except OSError as e:
                err = e
        self.barrier()
        if not already:
            try:
                if err is None:
                    torch.save(rng, os.path.join(tmp, f"rng-rank{self.rank}.pt"))
            except OSError as e:
                if self.is_main:
                    err = e
        self.barrier()
        result = None
        if self.is_main and already:
            # Only the reason may change (periodic -> final); the content is the same step's.
            if final:
                self._set_reason(final_path, "final")
            result = final_path
        elif self.is_main:
            try:
                if err is not None:
                    raise err
                save_adapter(os.path.join(tmp, ADAPTER_SUBDIR))
                torch.save(state, os.path.join(tmp, STATE_FILE))
                full_meta = dict(meta)
                full_meta.update(format_version=FORMAT_VERSION, step=step, world_size=self.world,
                                 reason="final" if final else "periodic",
                                 saved_at=time.strftime("%Y-%m-%dT%H:%M:%S%z"),
                                 torch_version=torch.__version__)
                with open(os.path.join(tmp, META_FILE), "w", encoding="utf-8") as f:
                    json.dump(full_meta, f, indent=1, sort_keys=True)
                _fsync_tree(tmp)
                os.rename(tmp, final_path)
                _fsync_path(self.root)
                self._prune(self.keep_last)
                result = final_path
            except OSError as e:
                shutil.rmtree(tmp, ignore_errors=True)      # free the space the failed write used
                err = e
        self.barrier()
        if err is not None and self.is_main:
            raise err
        return result

    def _set_reason(self, path, reason):
        meta_path = os.path.join(path, META_FILE)
        with open(meta_path, encoding="utf-8") as f:
            meta = json.load(f)
        if meta.get("reason") != reason:
            meta["reason"] = reason
            _atomic_write_json(meta_path, meta)


# --------------------------------------------------------------------------- resuming

def resolve_resume(spec, manager):
    """'none' -> None; 'auto' -> latest complete checkpoint in the manager's directory (None if
    there is none); otherwise `spec` is a checkpoint directory. Raises ResumeRefused for a path
    that is not a complete checkpoint, and for 'none' on a directory that already holds
    checkpoints (starting over would mix two runs' files)."""
    if spec == "none":
        existing = manager.list_complete()
        if existing:
            raise ResumeRefused(
                f"--resume none, but {manager.root} already holds checkpoints "
                f"({', '.join(os.path.basename(p) for _s, p, _m in existing)}); "
                "use a new --run-name / --checkpoint-dir, or move them away yourself")
        return None
    if spec == "auto":
        return manager.latest()
    if not (os.path.isfile(os.path.join(spec, META_FILE)) and os.path.isfile(os.path.join(spec, STATE_FILE))):
        raise ResumeRefused(f"--resume {spec}: not a complete checkpoint directory "
                            f"(needs {META_FILE} and {STATE_FILE})")
    return spec


def load_checkpoint(ckpt_dir, rank=0):
    """-> dict(meta, state, rng, adapter_dir). trainer_state.pt / rng files hold optimizer state,
    numpy RNG arrays and tuples, so they are loaded with weights_only=False: these are this
    trainer's own files (never fetch a checkpoint from somewhere you do not trust)."""
    with open(os.path.join(ckpt_dir, META_FILE), encoding="utf-8") as f:
        meta = json.load(f)
    state = torch.load(os.path.join(ckpt_dir, STATE_FILE), map_location="cpu", weights_only=False)
    rng_path = os.path.join(ckpt_dir, f"rng-rank{rank}.pt")
    if not os.path.isfile(rng_path):
        raise ResumeRefused(f"{ckpt_dir} has no RNG state for rank {rank} "
                            "(made with a different world size?)")
    rng = torch.load(rng_path, map_location="cpu", weights_only=False)
    return {"meta": meta, "state": state, "rng": rng,
            "adapter_dir": os.path.join(ckpt_dir, ADAPTER_SUBDIR)}


def load_adapter_weights(peft_model, adapter_dir):
    """Copy the saved adapter tensors into the live peft model in place (dtype of the live
    parameters is kept, values are bit-identical for same-dtype tensors)."""
    from peft import set_peft_model_state_dict
    st_path = os.path.join(adapter_dir, "adapter_model.safetensors")
    if os.path.isfile(st_path):
        from safetensors.torch import load_file
        sd = load_file(st_path)
    else:
        sd = torch.load(os.path.join(adapter_dir, "adapter_model.bin"), map_location="cpu",
                        weights_only=True)
    res = set_peft_model_state_dict(peft_model, sd)
    unexpected = list(getattr(res, "unexpected_keys", []) or [])
    if unexpected:
        raise ResumeRefused(f"adapter in {adapter_dir} has keys this model does not: {unexpected[:5]}")


def apply_resume(loaded, *, peft_model, optimizer, scheduler, scaler, sampler, batch_size, log=print,
                 extra_restore=None):
    """Put a loaded checkpoint into the live objects and return (step, epoch, batches_in_epoch).
    `extra_restore(state)` restores what `run_training(extra_state=...)` added to the trainer state
    (the CTC head, #91). The RNG states are restored LAST, so nothing done here can disturb them."""
    load_adapter_weights(peft_model, loaded["adapter_dir"])
    st = loaded["state"]
    optimizer.load_state_dict(st["optimizer"])
    scheduler.load_state_dict(st["scheduler"])
    scaler.load_state_dict(st["scaler"])
    if extra_restore is not None:
        extra_restore(st)
    sampler.set_epoch(st["epoch"])
    sampler.skip_next(st["batches_in_epoch"] * batch_size)
    restore_rng_state(loaded["rng"], log=log)
    return st["step"], st["epoch"], st["batches_in_epoch"]


# --------------------------------------------------------------------------- the loop

def run_training(*, forward_loss, optimizer, scheduler, scaler, loader, sampler, grad_accum,
                 batch_size, max_steps, manager, checkpoint_every, fingerprint, args_for_meta,
                 save_adapter, log, deadline_reached=lambda: False, on_step=None,
                 start=(0, 0, 0), resumed_final=False, progress_path=None, is_main=True,
                 step_suffix=lambda: "", extra_state=None, before_step=None, max_grad_norm=None,
                 stop_at_step=None):
    """The optimizer-step loop of train_lora_r32.py, with checkpointing and the data position.

    forward_loss(batch) -> scalar loss tensor (device moves, dtype, autocast live in the caller), or
    (loss, {name: scalar tensor}) when the loss has parts worth logging on their own (CE and CTC,
    #91): the parts are averaged per step like the loss and go into the step line and progress.json
    as `name` and `<name>_loss`.
    extra_state() -> dict merged into trainer_state.pt (the CTC head); None adds nothing.
    before_step(step) runs before each optimizer step with the 1-indexed step about to run (a
    function of the counter in the checkpoint, so a resumed run continues, e.g. the CTC weight ramp).
    max_grad_norm: clip the global gradient norm to this value after the GradScaler has unscaled the
    gradients (so the limit is on the true gradient), and add ` gnorm=<norm before clipping>` to the
    step line; None (default) = no clipping and the step line is what it was.
    stop_at_step: stop (with a final checkpoint, stop_reason "stop_at_step") once this many steps
    are done, WITHOUT changing max_steps, which fixes the LR curve; a later run continues from it.
    start = (step, epoch, batches_in_epoch) from apply_resume (or (0, 0, 0)).
    on_step(step, loss, lr) runs after the step is logged and before its checkpoint (dev loss;
    a test raises from it to simulate a crash).
    Returns (steps_done, stop_reason)."""
    step, epoch, batches_in_epoch = start
    t_start = time.time()
    step0 = step
    last_ckpt = {"step": step if step else None, "path": None}
    last_seen = {}
    final_saved_step = step if resumed_final else None
    sampler.set_epoch(epoch)
    data_iter = iter(loader)

    def next_batch():
        nonlocal data_iter, epoch, batches_in_epoch
        try:
            batch = next(data_iter)
        except StopIteration:
            epoch += 1
            batches_in_epoch = 0
            sampler.set_epoch(epoch)
            data_iter = iter(loader)
            batch = next(data_iter)
        batches_in_epoch += 1
        return batch

    def checkpoint(final):
        nonlocal final_saved_step
        state = {"optimizer": optimizer.state_dict(), "scheduler": scheduler.state_dict(),
                 "scaler": scaler.state_dict(), "step": step, "epoch": epoch,
                 "batches_in_epoch": batches_in_epoch}
        if extra_state is not None:
            state.update(extra_state())
        meta = {"epoch": epoch, "batches_in_epoch": batches_in_epoch,
                "fingerprint": fingerprint, "args": _jsonable(args_for_meta)}
        try:
            path = manager.save(step=step, state=state, rng=capture_rng_state(), meta=meta,
                                save_adapter=save_adapter, final=final)
        except OSError as e:
            if final:
                raise
            log(f"WARNING: checkpoint at step {step} FAILED ({e!r}); training continues, "
                f"the last good checkpoint is step {last_ckpt['step']}")
            return
        if is_main:
            last_ckpt.update(step=step, path=path, time=time.strftime("%Y-%m-%dT%H:%M:%S%z"))
            log(f"saved checkpoint -> {path}")
        if final:
            final_saved_step = step

    def progress(state_name, **more):
        if progress_path and is_main:
            done = step - step0
            elapsed = time.time() - t_start
            eta = (max_steps - step) * elapsed / done if done else None
            write_progress(progress_path, state=state_name, step=step, max_steps=max_steps,
                           epoch=epoch, elapsed_s=round(elapsed, 1),
                           eta_s=None if eta is None else round(eta, 1),
                           resumed_from_step=step0 or None,
                           last_checkpoint=dict(last_ckpt), **last_seen, **more)

    stop_reason = "max_steps"
    progress("running")
    while True:
        if step >= max_steps:
            stop_reason = "max_steps"
            break
        if stop_at_step is not None and step >= stop_at_step:
            stop_reason = "stop_at_step"
            break
        if deadline_reached():
            stop_reason = "deadline"
            break

        if before_step is not None:
            before_step(step + 1)
        lr_now = scheduler.get_last_lr()[0]
        optimizer.zero_grad()
        micro_loss_sum = 0.0
        part_sums = {}
        for _micro in range(grad_accum):
            batch = next_batch()
            out = forward_loss(batch)
            if isinstance(out, tuple):
                out, parts = out
                for name, value in parts.items():
                    part_sums[name] = part_sums.get(name, 0.0) + float(value)
            loss = out / grad_accum
            scaler.scale(loss).backward()
            micro_loss_sum += loss.item() * grad_accum
        gnorm_text = ""
        if max_grad_norm is not None:
            scaler.unscale_(optimizer)          # the limit is on the true gradient, not the scaled one
            gnorm = torch.nn.utils.clip_grad_norm_(
                [p for group in optimizer.param_groups for p in group["params"]], max_grad_norm)
            gnorm_text = f" gnorm={float(gnorm):.4f}"
        scaler.step(optimizer)
        scaler.update()
        scheduler.step()

        step += 1
        step_loss = micro_loss_sum / grad_accum
        step_parts = {name: total / grad_accum for name, total in part_sums.items()}
        parts_text = "".join(f" {name}={value:.4f}" for name, value in step_parts.items())
        log(f"step={step}/{max_steps} loss={step_loss:.4f}{parts_text} lr={lr_now:.6g}{gnorm_text} "
            f"elapsed_s={time.time() - t_start:.1f} epoch={epoch} "
            f"batch_in_epoch={batches_in_epoch}{step_suffix()}")
        if on_step is not None:
            on_step(step, step_loss, lr_now)

        is_last = step >= max_steps
        if is_last or step % checkpoint_every == 0:
            checkpoint(final=is_last)
        last_seen.update(loss=round(step_loss, 6), lr=lr_now)
        last_seen.update({f"{name}_loss": round(value, 6) for name, value in step_parts.items()})
        progress("running")

    if final_saved_step != step:
        checkpoint(final=True)
    progress("finished", stop_reason=stop_reason)
    return step, stop_reason
