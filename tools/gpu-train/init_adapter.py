#!/usr/bin/env python3
# Copyright 2026 Iblis Lin <iblis@apache.org>
# SPDX-License-Identifier: Apache-2.0
"""Begin a NEW run from a finished adapter (`--init-adapter` of train_lora_r32.py, #548).

`--resume` continues one run: the same optimizer, the same learning rate curve, the same data order.
This is the other thing: only the weights are taken over (the LoRA, and the CTC head when the CTC loss
is on), everything else begins at step 0. So nothing here may be accepted that would make the start
another model than the source was; `InitRefused` says what does not fit.

FOLDER is a folder with `adapter_config.json` and `adapter_model.safetensors` that this trainer wrote:

    <checkpoint-dir>/ckpt-<step>/adapter     the head is `ctc_head` in ../trainer_state.pt
    <checkpoint-dir>/best-dev                the head is `ctc_head.pt` in the folder
    <checkpoint-dir>/adapter-<step>          the same (--keep-adapters-every)

`final/` holds no head, so it serves only a run without the CTC loss.

A row of the head belongs to one character, and which one follows from the training texts alone
(ctc_aux.Charset: sorted, id = place + 1). The head file does not say it. The checkpoints do: the
fingerprint in meta.json holds the sha256 of the characters in their order. It is compared with that of
the new run; a head without such a record beside it is refused, because its size alone proves nothing.

An adapter is a difference to ONE base model. Its config holds that model's name only, and another model of
the same shape would load without a word. So every run writes the sha256 of its base model's weights into
meta.json (`args`, not the fingerprint: older checkpoints must still resume), and a start from an adapter of
another base is refused. An adapter that is older than that record is judged by the name, and the log says so.
"""
import glob
import hashlib
import json
import os

import torch

import distill
import resumable_train as rt

CONFIG_FILE = "adapter_config.json"
WEIGHTS_FILE = "adapter_model.safetensors"
HEAD_FILE = "ctc_head.pt"
HEAD_KEY = "ctc_head"            # in trainer_state.pt
BASE_KEY = "base_model_sha256"   # in the `args` of meta.json

# What peft can do and this trainer does not: a start from such an adapter would not be the same model.
_PLAIN = {"use_rslora": False, "use_dora": False, "rank_pattern": {}, "alpha_pattern": {},
          "modules_to_save": None, "bias": "none"}


class InitRefused(Exception):
    """The adapter or its CTC head cannot be the start of this run; the message says why."""


def is_adapter_folder(folder):
    return all(os.path.isfile(os.path.join(folder, name)) for name in (CONFIG_FILE, WEIGHTS_FILE))


def base_digest(name):
    """One sha256 over the weight files of the base model `name` (a folder, or a name in the Hugging Face
    cache, where a model of one file gives the name of its blob). None when it has no *.safetensors."""
    folder = name
    if not os.path.isdir(name):
        from transformers.utils import cached_file
        folder = os.path.dirname(cached_file(name, "config.json", local_files_only=True))
    try:
        return distill.teacher_digest(folder)
    except FileNotFoundError:
        return None


def _source_metas(folder):
    """The meta.json of the run that wrote `folder`, [] when no checkpoint is beside it: ../meta.json (a
    checkpoint's adapter/), else those of the ckpt-*/ next to it."""
    parent = os.path.dirname(os.path.abspath(folder))
    paths = [os.path.join(parent, rt.META_FILE)]
    if not os.path.isfile(paths[0]):
        paths = sorted(glob.glob(os.path.join(glob.escape(parent), f"{rt.CKPT_PREFIX}*", rt.META_FILE)))
        paths = [p for p in paths if not os.path.dirname(p).endswith(rt.TMP_SUFFIX)]
    metas = []
    for path in paths:
        with open(path, encoding="utf-8") as f:
            metas.append(json.load(f))
    return metas


def source_fingerprint(folder):
    """The fingerprint of the run that wrote `folder`, or None when no checkpoint is beside it. Several
    checkpoints must agree."""
    found = [meta.get("fingerprint", {}) for meta in _source_metas(folder)]
    if any(fp != found[0] for fp in found):
        raise InitRefused(f"the checkpoints beside {folder} are of different runs: which one wrote it is not known")
    return found[0] if found else None


def _check_base(folder, source_name, name, digest):
    """Refuse an adapter that belongs to another base model than `name` with the weights `digest`. Returns
    a sentence for the log when the weights could not be compared, else None."""
    recorded = {(meta.get("args") or {}).get(BASE_KEY) for meta in _source_metas(folder)} - {None}
    if recorded and digest is not None:
        if recorded != {digest}:
            raise InitRefused(f"the adapter in {folder} was trained on other base weights: sha256 "
                              f"{', '.join(sorted(recorded))}, this run {digest} ({name})")
        return None
    if source_name != name:
        raise InitRefused(f"the adapter in {folder} was trained on the base model {source_name!r}, this run has "
                          f"{name!r}, and no sha256 of the weights says that they are the same")
    return (f"WARNING: only the NAME of the base model was compared ({name}): no sha256 of its weights is recorded "
            f"for {folder}. Another model under this name makes the start another model. This run's base: "
            f"sha256 {digest}")


def load_adapter(peft_model, folder, *, r, alpha, target_modules, arch, base_model, base_sha256):
    """Check the adapter in `folder` against this run, then copy it into `peft_model`. `arch`: the
    base model's shape as in the fingerprint; `base_model`, `base_sha256`: its name and base_digest() of it.
    Returns (sha256 of the weights file, the base model's name in its config, a warning or None). Nothing
    is changed when it refuses."""
    from peft import get_peft_model_state_dict
    from safetensors.torch import load_file
    with open(os.path.join(folder, CONFIG_FILE), encoding="utf-8") as f:
        cfg = json.load(f)
    targets = cfg.get("target_modules")
    wrong = [f"{name}: adapter={have!r} this run={want!r}" for name, have, want in (
        ("peft_type", cfg.get("peft_type"), "LORA"),
        ("lora_r", cfg.get("r"), r),
        ("lora_alpha", cfg.get("lora_alpha"), alpha),
        ("target_modules", sorted(targets) if isinstance(targets, list) else targets, sorted(target_modules)),
        *((name, cfg.get(name) or want, want) for name, want in _PLAIN.items())) if have != want]
    if wrong:
        raise InitRefused(f"the adapter in {folder} is of another kind:\n  " + "\n  ".join(wrong))
    source = source_fingerprint(folder)
    if source is not None and source.get("arch") != list(arch):
        raise InitRefused(f"the adapter in {folder} was trained on a base model of another shape (encoder and "
                          f"decoder layers, mel bins, width, vocabulary): {source.get('arch')}, this run {list(arch)}")
    weights = os.path.join(folder, WEIGHTS_FILE)
    have = {k: tuple(v.shape) for k, v in load_file(weights).items()}
    want = {k: tuple(v.shape) for k, v in get_peft_model_state_dict(peft_model).items()}
    if have != want:
        odd = sorted(k for k in set(have) | set(want) if have.get(k) != want.get(k))
        raise InitRefused(f"the adapter in {folder} does not fit a base model of this shape: {len(odd)} tensors "
                          f"differ, first {odd[0]}: adapter={have.get(odd[0])} this run={want.get(odd[0])}")
    source_base = cfg.get("base_model_name_or_path")
    warning = _check_base(folder, source_base, base_model, base_sha256)
    rt.load_adapter_weights(peft_model, folder)
    return rt.file_sha256(weights), source_base, warning


def head_digest(state):
    """sha256 over the head's tensors, so it is the same from trainer_state.pt and from ctc_head.pt."""
    h = hashlib.sha256()
    for name in sorted(state):
        value = state[name].detach().cpu().contiguous()
        h.update(f"{name}|{value.dtype}|{tuple(value.shape)}|".encode("ascii"))
        h.update(value.numpy().tobytes())
    return h.hexdigest()


def load_head(head, folder, charset):
    """Copy the CTC head that belongs to the adapter in `folder` into `head`, whose rows are the
    characters of `charset`. Returns head_digest() of it. Nothing is changed when it refuses."""
    beside = os.path.join(folder, HEAD_FILE)
    trainer_state = os.path.join(os.path.dirname(os.path.abspath(folder)), rt.STATE_FILE)
    state = None
    if os.path.isfile(beside):
        state = torch.load(beside, map_location="cpu", weights_only=True)
    elif os.path.isfile(trainer_state):
        state = torch.load(trainer_state, map_location="cpu", weights_only=True).get(HEAD_KEY)
    if state is None:
        raise InitRefused(f"the CTC loss is on, and there is no CTC head for {folder}: neither {HEAD_FILE} in it nor "
                          f"`{HEAD_KEY}` in the {rt.STATE_FILE} of its checkpoint")
    have, want = ({k: tuple(v.shape) for k, v in s.items()} for s in (state, head.state_dict()))
    if have != want:
        raise InitRefused(f"the CTC head of {folder} has another size: {have}, this run {want} "
                          f"(the characters of the training texts and the blank)")
    source = source_fingerprint(folder)
    recorded = ((source or {}).get("ctc") or {}).get("charset_sha256")
    if recorded is None:
        raise InitRefused(f"which characters the CTC head of {folder} spells is not known: no checkpoint "
                          f"({rt.META_FILE}) of its run is beside it")
    if recorded != charset.sha256():
        raise InitRefused(f"the CTC head of {folder} spells other characters: sha256 {recorded}, this run "
                          f"{charset.sha256()} (from the training texts)")
    head.load_state_dict(state)
    return head_digest(state)
