#!/usr/bin/env python3
# Copyright 2026 Iblis Lin <iblis@apache.org>
# SPDX-License-Identifier: Apache-2.0
"""CPU-only tests for resumable_train.py (issue #74, step 1).

The core claim: training N steps straight and training N/2 steps, stopping (or crashing), then
resuming from the checkpoint for the rest, give the SAME run: identical loss at every step and
bitwise-identical adapter, optimizer and GradScaler state at the end. The model is a tiny but real
WhisperForConditionalGeneration (128 mel bins, 3 decoder layers: nothing here is turbo's 4 layers or
Breeze's 80 mel) with a real peft LoRA on the same target modules as train_lora_r32.py, trained
through the SAME `run_training` loop the GPU script uses. Dropout is on, so the RNG matters.

Bitwise equality holds because CPU float32 kernels are deterministic for a fixed thread count; the
tests pin one thread, and a control test (two uninterrupted runs must be bitwise equal) makes the
whole file void rather than green if that assumption ever fails.

The MUTATION tests prove the equivalence test can fail: each one switches off one part of the
restore (RNG, data position, optimizer, scheduler, GradScaler, adapter) and asserts that
`assert_equivalent` then reports a difference.

Run (needs torch, transformers, peft, safetensors, numpy; CPU torch is enough):
    python -m unittest -v test_resumable_train        # from tools/gpu-train
See README.md for creating a throwaway venv.
"""
import json
import os
import random
import re
import shutil
import sys
import tempfile
import unittest
from unittest import mock

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)

import numpy as np
import torch
import torch.distributed as dist
import torch.multiprocessing as mp
from peft import LoraConfig, get_peft_model
from transformers import WhisperConfig, WhisperForConditionalGeneration
from transformers.utils import logging as transformers_logging

import ctc_aux
import resumable_train as rt

torch.set_num_threads(1)
transformers_logging.disable_progress_bar()

TARGET_MODULES = ["q_proj", "k_proj", "v_proj", "out_proj", "fc1", "fc2"]   # as train_lora_r32.py
N_ROWS, BATCH, ACCUM, WARMUP, STEPS = 14, 2, 2, 3, 12       # 7 batches/epoch, 2 per step: epoch
                                                            # boundaries fall inside optimizer steps
LR = 1e-2


class Crash(Exception):
    pass


def tiny_config():
    return WhisperConfig(
        vocab_size=64, num_mel_bins=128, d_model=16, encoder_layers=2, decoder_layers=3,
        encoder_attention_heads=2, decoder_attention_heads=2, encoder_ffn_dim=32,
        decoder_ffn_dim=32, max_source_positions=8, max_target_positions=16,
        decoder_start_token_id=1, pad_token_id=0, bos_token_id=1, eos_token_id=2,
        dropout=0.1, attention_dropout=0.1, activation_dropout=0.1,
        suppress_tokens=[], begin_suppress_tokens=[])


CTC_CLASSES = 7        # blank + 6 characters
CTC_LEN = 3            # 8 encoder frames per sample


class TinyDataset(torch.utils.data.Dataset):
    """Fixed random features/labels; row i is a pure function of i. `ctc=True` adds the CTC
    targets a CTC run's batches carry (drawn last, so the other tensors are the same either way)."""
    def __init__(self, n, ctc=False):
        g = torch.Generator()
        g.manual_seed(1234)
        self.feats = torch.randn(n, 128, 16, generator=g)
        self.dec = torch.randint(3, 64, (n, 6), generator=g)
        self.labels = torch.randint(3, 64, (n, 6), generator=g)
        self.ctc = torch.randint(1, CTC_CLASSES, (n, CTC_LEN), generator=g) if ctc else None

    def __len__(self):
        return len(self.feats)

    def __getitem__(self, i):
        item = {"input_features": self.feats[i], "decoder_input_ids": self.dec[i],
                "labels": self.labels[i]}
        if self.ctc is not None:
            item.update(ctc_targets=self.ctc[i], ctc_lengths=torch.tensor(CTC_LEN))
        return item


def collate(batch):
    return {k: torch.stack([b[k] for b in batch]) for k in batch[0]}


def make_base(tmpdir):
    """A saved tiny base model, so every leg loads the same base weights (like from_pretrained)."""
    base_dir = os.path.join(tmpdir, "base")
    torch.manual_seed(7)
    WhisperForConditionalGeneration(tiny_config()).save_pretrained(base_dir)
    return base_dir


def run_leg(base_dir, ckpt_root, *, max_steps, resume="auto", build_seed=0, crash_after=None,
            checkpoint_every=3, keep_last=2, fingerprint_extra=None, save_adapter=None,
            progress=True, ctc_weight=0.0, plain_forward=False, ctc_norm="target", ctc_warmup=0,
            max_grad_norm=None, stop_at_step=None, steps_seen=None):
    """One process-lifetime of training: build everything from scratch, optionally resume, run.
    `ctc_weight` > 0 adds the CTC head and loss exactly as train_lora_r32.py wires them
    (`ctc_norm`, `ctc_warmup` = the ramp of the weight over that many steps; `max_grad_norm`;
    `stop_at_step`; `steps_seen`, a list that gets every step the before-step hook was called with)."""
    torch.manual_seed(build_seed)               # LoRA init draws from it; a resume must not care
    model = WhisperForConditionalGeneration.from_pretrained(base_dir)
    model = get_peft_model(model, LoraConfig(r=4, lora_alpha=8, lora_dropout=0.1,
                                             target_modules=TARGET_MODULES, bias="none"))
    model.train()
    head = torch.nn.Linear(16, CTC_CLASSES) if ctc_weight > 0 else None
    params = [p for p in model.parameters() if p.requires_grad]
    if head is not None:
        params += list(head.parameters())
        ctc_fp = {"weight": ctc_weight}
        if ctc_norm != "target":
            ctc_fp["norm"] = ctc_norm
        if ctc_warmup:
            ctc_fp["warmup_steps"] = ctc_warmup
        fingerprint_extra = dict(fingerprint_extra or {}, ctc=ctc_fp)
    if max_grad_norm is not None:
        fingerprint_extra = dict(fingerprint_extra or {}, max_grad_norm=max_grad_norm)
    optimizer = torch.optim.AdamW(params, lr=LR)
    scheduler = rt.make_warmup_scheduler(optimizer, WARMUP)
    # growth_interval=2 so the scale really moves during a short run.
    scaler = torch.amp.GradScaler("cpu", init_scale=1024.0, growth_interval=2)
    dataset = TinyDataset(N_ROWS, ctc=head is not None)
    sampler = rt.EpochSampler(len(dataset), seed=0)
    loader = rt.make_loader(dataset, sampler, BATCH, collate)
    manager = rt.CheckpointManager(ckpt_root, keep_last=keep_last)
    fingerprint = rt.build_fingerprint(
        {"base_model": base_dir, "lora_r": 4, "lora_alpha": 8, "lora_dropout": 0.1, "lr": LR,
         "batch_size": BATCH, "grad_accum": ACCUM, "warmup_steps": WARMUP, "seed": 0,
         "timestamp_fraction": 0.0, "prompt_fraction": 0.0},
        world_size=1, data_sha256="d" * 64, **(fingerprint_extra or {}))

    start, resumed_final = (0, 0, 0), False
    manager.remove_stale_tmp()
    resume_dir = rt.resolve_resume(resume, manager)
    if resume_dir:
        loaded = rt.load_checkpoint(resume_dir)
        rt.check_compatible(loaded["meta"], fingerprint)
        torch.manual_seed(999)                   # garbage RNG: only the restore can fix it
        start = rt.apply_resume(
            loaded, peft_model=model, optimizer=optimizer, scheduler=scheduler, scaler=scaler,
            sampler=sampler, batch_size=BATCH,
            extra_restore=None if head is None else (lambda st: head.load_state_dict(st["ctc_head"])))
        resumed_final = loaded["meta"]["reason"] == "final"

    losses, logs = [], []
    weight_now = {"w": ctc_weight}

    def before_step(step):
        if steps_seen is not None:
            steps_seen.append(step)
        weight_now["w"] = ctc_aux.ctc_weight_at(step, ctc_weight, ctc_warmup)

    def forward_loss(batch):
        out = model(input_features=batch["input_features"],
                    decoder_input_ids=batch["decoder_input_ids"], labels=batch["labels"])
        if plain_forward:                       # the loss exactly as before #91
            return out.loss
        return ctc_aux.loss_from_output(out, batch, head, weight_now["w"], norm=ctc_norm)

    def on_step(step, loss, lr):
        losses.append((step, loss, lr))
        if crash_after is not None and step == crash_after:
            raise Crash(f"simulated crash after step {step}")

    steps, reason = rt.run_training(
        forward_loss=forward_loss, optimizer=optimizer, scheduler=scheduler, scaler=scaler,
        loader=loader, sampler=sampler, grad_accum=ACCUM, batch_size=BATCH, max_steps=max_steps,
        manager=manager, checkpoint_every=checkpoint_every, fingerprint=fingerprint,
        args_for_meta={"max_steps": max_steps}, save_adapter=save_adapter or model.save_pretrained,
        log=logs.append, on_step=on_step, start=start, resumed_final=resumed_final,
        extra_state=None if head is None else (lambda: {"ctc_head": head.state_dict()}),
        progress_path=os.path.join(ckpt_root, rt.PROGRESS_FILE) if progress else None,
        before_step=before_step if (ctc_warmup or steps_seen is not None) else None,
        max_grad_norm=max_grad_norm, stop_at_step=stop_at_step)
    return {"losses": losses, "steps": steps, "reason": reason, "start": start, "logs": logs,
            "head": None if head is None else {k: v.clone() for k, v in head.state_dict().items()},
            "weights": {n: p.detach().clone() for n, p in model.named_parameters() if p.requires_grad},
            "optimizer": optimizer.state_dict(), "scheduler": scheduler.state_dict(),
            "scaler": scaler.state_dict(), "epoch": sampler.epoch}


def _tensors_equal(a, b):
    if isinstance(a, torch.Tensor):
        return isinstance(b, torch.Tensor) and a.dtype == b.dtype and torch.equal(a, b)
    if isinstance(a, dict):
        return a.keys() == b.keys() and all(_tensors_equal(a[k], b[k]) for k in a)
    if isinstance(a, (list, tuple)):
        return len(a) == len(b) and all(_tensors_equal(x, y) for x, y in zip(a, b))
    return a == b


def assert_equivalent(straight, resumed_tail, resumed_final):
    """`resumed_tail` = the (step, loss, lr) records the resumed leg produced; they must equal the
    straight run's records for the same steps. `resumed_final` = that leg's result dict."""
    by_step = {s: (l, lr) for s, l, lr in straight["losses"]}
    for s, l, lr in resumed_tail:
        if by_step[s] != (l, lr):
            raise AssertionError(f"step {s}: straight loss/lr {by_step[s]} != resumed {(l, lr)}")
    if not resumed_tail:
        raise AssertionError("the resumed leg ran no steps: nothing was compared")
    for what in ("weights", "head", "optimizer", "scheduler", "scaler", "epoch"):
        if not _tensors_equal(straight[what], resumed_final[what]):
            raise AssertionError(f"final {what} differs between straight and resumed run")


class Base(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp(prefix="resume-test-")
        self.addCleanup(shutil.rmtree, self.tmp, ignore_errors=True)
        self.base = make_base(self.tmp)

    def ck(self, name):
        return os.path.join(self.tmp, name)


class EquivalenceTests(Base):
    def straight(self):
        return run_leg(self.base, self.ck("straight"), max_steps=STEPS)

    def test_control_two_uninterrupted_runs_are_bitwise_identical(self):
        # If this fails, every other equality in this file means nothing (non-deterministic CPU).
        a, b = self.straight(), run_leg(self.base, self.ck("straight2"), max_steps=STEPS)
        self.assertEqual(len(a["losses"]), STEPS)
        assert_equivalent(a, b["losses"], b)

    def test_stop_at_half_then_resume_equals_straight(self):
        straight = self.straight()
        leg1 = run_leg(self.base, self.ck("r"), max_steps=STEPS // 2)
        self.assertEqual(leg1["steps"], STEPS // 2)
        leg2 = run_leg(self.base, self.ck("r"), max_steps=STEPS, build_seed=555)
        self.assertEqual(leg2["start"][0], STEPS // 2)
        self.assertEqual([s for s, _, _ in leg2["losses"]], list(range(STEPS // 2 + 1, STEPS + 1)))
        assert_equivalent(straight, leg2["losses"], leg2)

    def test_crash_between_checkpoints_then_resume_equals_straight(self):
        straight = self.straight()
        with self.assertRaises(Crash):
            run_leg(self.base, self.ck("r"), max_steps=STEPS, checkpoint_every=2, crash_after=5)
        leg2 = run_leg(self.base, self.ck("r"), max_steps=STEPS, checkpoint_every=2, build_seed=555)
        self.assertEqual(leg2["start"][0], 4, "must resume from the last checkpoint, step 4")
        # step 4 = 8 batches of a 7-batch epoch: the resume position is mid-epoch 1.
        self.assertEqual(leg2["start"][1:], (1, 1))
        assert_equivalent(straight, leg2["losses"], leg2)

    def test_resume_inside_lr_warmup_equals_straight(self):
        straight = self.straight()
        with self.assertRaises(Crash):
            run_leg(self.base, self.ck("r"), max_steps=STEPS, checkpoint_every=2, crash_after=3)
        leg2 = run_leg(self.base, self.ck("r"), max_steps=STEPS, checkpoint_every=2, build_seed=555)
        self.assertEqual(leg2["start"][0], 2)           # warmup is 3 steps
        assert_equivalent(straight, leg2["losses"], leg2)

    def test_resuming_a_finished_run_changes_nothing(self):
        done = self.straight_into("r")
        again = run_leg(self.base, self.ck("r"), max_steps=STEPS, build_seed=555)
        self.assertEqual((again["steps"], again["losses"]), (STEPS, []))
        self.assertTrue(_tensors_equal(done["weights"], again["weights"]))

    def straight_into(self, name):
        return run_leg(self.base, self.ck(name), max_steps=STEPS)

    def test_dataloader_iteration_does_not_touch_the_global_rng(self):
        ds = TinyDataset(N_ROWS)
        loader = rt.make_loader(ds, rt.EpochSampler(len(ds), 0), BATCH, collate)
        before = torch.get_rng_state()
        for _ in range(3):
            next(iter(loader))
        self.assertTrue(torch.equal(before, torch.get_rng_state()))


class MutationTests(Base):
    """Each part of the restore, switched off, must make the equivalence check fail."""

    def mutated_run(self, patcher):
        straight = run_leg(self.base, self.ck("straight"), max_steps=STEPS)
        with self.assertRaises(Crash):
            run_leg(self.base, self.ck("r"), max_steps=STEPS, checkpoint_every=2, crash_after=5)
        with patcher():
            leg2 = run_leg(self.base, self.ck("r"), max_steps=STEPS, checkpoint_every=2,
                           build_seed=555)
        with self.assertRaises(AssertionError):
            assert_equivalent(straight, leg2["losses"], leg2)

    def test_without_rng_restore(self):
        self.mutated_run(lambda: mock.patch.object(rt, "restore_rng_state", lambda *a, **k: None))

    def test_without_data_position_restore(self):
        self.mutated_run(lambda: mock.patch.object(rt.EpochSampler, "skip_next",
                                                   lambda self, n: None))

    def test_without_epoch_restore(self):
        # epoch kept at 0 on resume -> a different permutation for the mid-run epochs
        self.mutated_run(lambda: mock.patch.object(rt.EpochSampler, "set_epoch",
                                                   lambda self, e: None))

    def test_without_optimizer_restore(self):
        self.mutated_run(lambda: mock.patch.object(torch.optim.AdamW, "load_state_dict",
                                                   lambda self, sd: None))

    def test_without_scheduler_restore(self):
        # Checkpoint at step 2 (inside the 3-step warmup): a fresh scheduler restarts the warmup.
        straight = run_leg(self.base, self.ck("straight"), max_steps=STEPS)
        with self.assertRaises(Crash):
            run_leg(self.base, self.ck("r"), max_steps=STEPS, checkpoint_every=2, crash_after=3)
        with mock.patch.object(torch.optim.lr_scheduler.LambdaLR, "load_state_dict",
                               lambda self, sd: None):
            # also stop the optimizer's own restored lr from masking it
            leg2 = run_leg(self.base, self.ck("r"), max_steps=STEPS, checkpoint_every=2,
                           build_seed=555)
        with self.assertRaises(AssertionError):
            assert_equivalent(straight, leg2["losses"], leg2)

    def test_without_scaler_restore(self):
        self.mutated_run(lambda: mock.patch.object(torch.amp.GradScaler, "load_state_dict",
                                                   lambda self, sd: None))

    def test_without_adapter_restore(self):
        self.mutated_run(lambda: mock.patch.object(rt, "load_adapter_weights",
                                                   lambda *a, **k: None))


class RefusalTests(Base):
    def make_ckpt(self, **extra):
        run_leg(self.base, self.ck("r"), max_steps=3, fingerprint_extra=extra or None)

    def test_a_different_base_model_data_or_hyperparameter_is_refused_and_named(self):
        run_leg(self.base, self.ck("r"), max_steps=3)
        loaded = rt.load_checkpoint(rt.CheckpointManager(self.ck("r")).latest())
        fp = dict(loaded["meta"]["fingerprint"])
        rt.check_compatible(loaded["meta"], fp)                      # same: fine
        bad = dict(fp, base_model="openai/whisper-large-v3", data_sha256="0" * 64, lora_r=32)
        with self.assertRaises(rt.ResumeRefused) as cm:
            rt.check_compatible(loaded["meta"], bad)
        msg = str(cm.exception)
        for key in ("base_model", "data_sha256", "lora_r"):
            self.assertIn(key, msg)
        self.assertNotIn("lr:", msg)                                 # unchanged keys are not listed

    def test_run_leg_refuses_when_the_architecture_differs(self):
        self.make_ckpt(arch=[2, 3, 128])
        with self.assertRaises(rt.ResumeRefused) as cm:
            run_leg(self.base, self.ck("r"), max_steps=6, fingerprint_extra={"arch": [2, 32, 128]})
        self.assertIn("arch", str(cm.exception))

    def test_extending_max_steps_is_allowed(self):
        self.make_ckpt()
        leg = run_leg(self.base, self.ck("r"), max_steps=6)
        self.assertEqual(leg["steps"], 6)

    def test_resume_none_refuses_a_directory_that_already_has_checkpoints(self):
        self.make_ckpt()
        with self.assertRaises(rt.ResumeRefused):
            run_leg(self.base, self.ck("r"), max_steps=6, resume="none")

    def test_resume_none_on_an_empty_directory_starts_fresh(self):
        leg = run_leg(self.base, self.ck("fresh"), max_steps=3, resume="none")
        self.assertEqual(leg["start"], (0, 0, 0))

    def test_auto_with_no_checkpoint_starts_fresh_and_explicit_path_works(self):
        leg = run_leg(self.base, self.ck("r"), max_steps=3)
        self.assertEqual(leg["start"], (0, 0, 0))
        path = rt.CheckpointManager(self.ck("r")).latest()
        again = run_leg(self.base, self.ck("other"), max_steps=6, resume=path)
        self.assertEqual(again["start"][0], 3)

    def test_a_path_that_is_not_a_checkpoint_is_refused(self):
        with self.assertRaises(rt.ResumeRefused):
            rt.resolve_resume(self.tmp, rt.CheckpointManager(self.ck("r")))


CTC_WEIGHT, CTC_STEPS = 0.3, 40
_STEP_LINE = re.compile(r"step=(\d+)/\d+ loss=(\S+) ce=(\S+) ctc=(\S+) lr=")


def logged_parts(leg):
    """[(step, loss, ce, ctc)] parsed from the step lines of a CTC leg's log."""
    return [(int(m[1]), float(m[2]), float(m[3]), float(m[4]))
            for m in map(_STEP_LINE.search, leg["logs"]) if m]


class CTCTests(Base):
    """CTC auxiliary loss (#91): off = untouched, on = both losses fall and a resume is exact."""

    def straight(self, name="straight"):
        return run_leg(self.base, self.ck(name), max_steps=CTC_STEPS, checkpoint_every=10,
                       ctc_weight=CTC_WEIGHT)

    def test_weight_zero_is_bitwise_the_loop_without_any_ctc_code(self):
        plain = run_leg(self.base, self.ck("plain"), max_steps=STEPS, plain_forward=True)
        zero = run_leg(self.base, self.ck("zero"), max_steps=STEPS, ctc_weight=0.0)
        assert_equivalent(plain, zero["losses"], zero)

    def test_weight_zero_adds_nothing_to_the_run(self):
        leg = run_leg(self.base, self.ck("r"), max_steps=3)
        self.assertFalse([m for m in leg["logs"] if "ce=" in m or "ctc=" in m])
        loaded = rt.load_checkpoint(rt.CheckpointManager(self.ck("r")).latest())
        self.assertEqual(set(loaded["state"]), {"optimizer", "scheduler", "scaler", "step", "epoch",
                                                "batches_in_epoch"})
        self.assertNotIn("ctc", loaded["meta"]["fingerprint"])
        n_lora = sum(1 for _n, p in leg["weights"].items())
        self.assertEqual(len(loaded["state"]["optimizer"]["param_groups"][0]["params"]), n_lora)
        with open(os.path.join(self.ck("r"), rt.PROGRESS_FILE)) as f:
            self.assertNotIn("ctc_loss", json.load(f))

    def test_ce_and_ctc_both_fall(self):
        parts = logged_parts(self.straight())
        self.assertEqual(len(parts), CTC_STEPS)
        for i, name in ((2, "CE"), (3, "CTC")):
            first = sum(p[i] for p in parts[:5]) / 5
            last = sum(p[i] for p in parts[-5:]) / 5
            self.assertLess(last, first - 0.05, f"{name} did not fall: {first:.3f} -> {last:.3f}")

    def test_logged_loss_is_the_weighted_sum_of_the_logged_parts(self):
        for _step, total, ce, ctc in logged_parts(self.straight()):
            self.assertAlmostEqual(total, (1 - CTC_WEIGHT) * ce + CTC_WEIGHT * ctc, delta=2e-4)

    def test_progress_file_lists_ce_ctc_and_total_separately(self):
        self.straight("r")
        with open(os.path.join(self.ck("r"), rt.PROGRESS_FILE)) as f:
            p = json.load(f)
        self.assertEqual(p["step"], CTC_STEPS)
        self.assertAlmostEqual(p["loss"], (1 - CTC_WEIGHT) * p["ce_loss"] + CTC_WEIGHT * p["ctc_loss"],
                               delta=2e-4)

    def test_head_is_saved_in_the_checkpoint_and_not_in_the_adapter(self):
        self.straight("r")
        loaded = rt.load_checkpoint(rt.CheckpointManager(self.ck("r")).latest())
        self.assertEqual(set(loaded["state"]["ctc_head"]), {"weight", "bias"})
        for name in os.listdir(loaded["adapter_dir"]):
            if name.endswith(".safetensors"):
                from safetensors.torch import load_file
                self.assertFalse([k for k in load_file(os.path.join(loaded["adapter_dir"], name))
                                  if "ctc" in k])

    def test_stop_at_half_then_resume_equals_straight_including_the_head(self):
        straight = self.straight()
        run_leg(self.base, self.ck("r"), max_steps=CTC_STEPS // 2, checkpoint_every=10,
                ctc_weight=CTC_WEIGHT)
        leg2 = run_leg(self.base, self.ck("r"), max_steps=CTC_STEPS, checkpoint_every=10,
                       ctc_weight=CTC_WEIGHT, build_seed=555)
        self.assertEqual(leg2["start"][0], CTC_STEPS // 2)
        assert_equivalent(straight, leg2["losses"], leg2)
        self.assertTrue(_tensors_equal(straight["head"], leg2["head"]))

    def test_crash_between_checkpoints_then_resume_equals_straight_including_the_head(self):
        straight = self.straight()
        with self.assertRaises(Crash):
            run_leg(self.base, self.ck("r"), max_steps=CTC_STEPS, checkpoint_every=7, crash_after=17,
                    ctc_weight=CTC_WEIGHT)
        leg2 = run_leg(self.base, self.ck("r"), max_steps=CTC_STEPS, checkpoint_every=7,
                       ctc_weight=CTC_WEIGHT, build_seed=555)
        self.assertEqual(leg2["start"][0], 14)
        assert_equivalent(straight, leg2["losses"], leg2)

    def test_resuming_with_another_weight_or_without_ctc_is_refused(self):
        run_leg(self.base, self.ck("r"), max_steps=3, ctc_weight=CTC_WEIGHT)
        for weight in (0.0, 0.5):
            with self.subTest(weight=weight), self.assertRaises(rt.ResumeRefused) as cm:
                run_leg(self.base, self.ck("r"), max_steps=6, ctc_weight=weight)
            self.assertIn("ctc", str(cm.exception))

    def test_mutation_without_head_restore_the_equivalence_check_fails(self):
        straight = self.straight()
        with self.assertRaises(Crash):
            run_leg(self.base, self.ck("r"), max_steps=CTC_STEPS, checkpoint_every=7, crash_after=17,
                    ctc_weight=CTC_WEIGHT)
        # Only the CTC head keeps its fresh weights: transformers loads the base model through
        # Linear.load_state_dict too, and a stub for every Linear leaves that model without weights.
        real, skipped = torch.nn.Linear.load_state_dict, []

        def not_the_head(module, state, *args, **kwargs):
            if module.out_features == CTC_CLASSES:
                skipped.append(module)
                return None
            return real(module, state, *args, **kwargs)
        with mock.patch.object(torch.nn.Linear, "load_state_dict", not_the_head):
            leg2 = run_leg(self.base, self.ck("r"), max_steps=CTC_STEPS, checkpoint_every=7,
                           ctc_weight=CTC_WEIGHT, build_seed=555)
        self.assertEqual(len(skipped), 1)
        self.assertEqual(leg2["start"][0], 14)
        with self.assertRaisesRegex(AssertionError, "straight loss/lr"):
            assert_equivalent(straight, leg2["losses"], leg2)


class CtcRecipeTests(Base):
    """--ctc-norm frames, --ctc-warmup-steps, --stop-at-step through the same loop the GPU script uses."""

    def test_the_weight_ramps_linearly_and_the_logged_loss_is_the_ramped_sum(self):
        leg = run_leg(self.base, self.ck("r"), max_steps=12, checkpoint_every=100, ctc_weight=0.3,
                      ctc_warmup=6)
        parts = logged_parts(leg)
        self.assertEqual(len(parts), 12)
        for step, total, ce, ctc in parts:
            w = 0.3 * min(1.0, step / 6)
            self.assertAlmostEqual(total, (1 - w) * ce + w * ctc, delta=5e-4, msg=f"step {step}")
        # the ramp is visible: step 1 is almost pure CE, step 6 on has the full weight
        s1, s6 = parts[0], parts[5]
        self.assertAlmostEqual(s1[1], (1 - 0.05) * s1[2] + 0.05 * s1[3], delta=5e-4)
        self.assertNotAlmostEqual(s1[1], (1 - 0.3) * s1[2] + 0.3 * s1[3], delta=1e-2)
        self.assertAlmostEqual(s6[1], 0.7 * s6[2] + 0.3 * s6[3], delta=5e-4)

    def test_before_step_gets_every_step_about_to_run_and_a_resume_continues_the_count(self):
        seen = []
        run_leg(self.base, self.ck("r"), max_steps=6, checkpoint_every=3, steps_seen=seen)
        self.assertEqual(seen, [1, 2, 3, 4, 5, 6])
        seen2 = []
        run_leg(self.base, self.ck("r"), max_steps=10, checkpoint_every=3, steps_seen=seen2)
        self.assertEqual(seen2, [7, 8, 9, 10])

    def test_resume_inside_the_ramp_equals_straight_including_the_head(self):
        kw = dict(max_steps=CTC_STEPS, checkpoint_every=7, ctc_weight=CTC_WEIGHT, ctc_warmup=25)
        straight = run_leg(self.base, self.ck("straight"), **kw)
        with self.assertRaises(Crash):
            run_leg(self.base, self.ck("r"), crash_after=17, **kw)
        leg2 = run_leg(self.base, self.ck("r"), build_seed=555, **kw)
        self.assertEqual(leg2["start"][0], 14)                 # inside the 25-step ramp
        assert_equivalent(straight, leg2["losses"], leg2)
        self.assertTrue(_tensors_equal(straight["head"], leg2["head"]))

    def test_a_ramp_that_restarted_on_resume_would_not_be_equivalent(self):
        # the control for the test above: count the steps from the start of the process
        kw = dict(max_steps=CTC_STEPS, checkpoint_every=7, ctc_weight=CTC_WEIGHT, ctc_warmup=25)
        straight = run_leg(self.base, self.ck("straight"), **kw)
        with self.assertRaises(Crash):
            run_leg(self.base, self.ck("r"), crash_after=17, **kw)
        real = ctc_aux.ctc_weight_at
        with mock.patch.object(ctc_aux, "ctc_weight_at", lambda step, w, n: real(max(1, step - 14), w, n)):
            leg2 = run_leg(self.base, self.ck("r"), build_seed=555, **kw)
        with self.assertRaises(AssertionError):
            assert_equivalent(straight, leg2["losses"], leg2)

    def test_frames_norm_starts_small_and_resumes_bitwise(self):
        kw = dict(max_steps=CTC_STEPS, checkpoint_every=7, ctc_weight=CTC_WEIGHT)
        by_target = logged_parts(run_leg(self.base, self.ck("t"), **kw))
        straight = run_leg(self.base, self.ck("f"), ctc_norm="frames", **kw)
        first = logged_parts(straight)[0]
        self.assertLess(first[3], by_target[0][3] / 2)         # 8 frames / 3 characters: x 3 smaller
        with self.assertRaises(Crash):
            run_leg(self.base, self.ck("r"), crash_after=17, ctc_norm="frames", **kw)
        leg2 = run_leg(self.base, self.ck("r"), build_seed=555, ctc_norm="frames", **kw)
        assert_equivalent(straight, leg2["losses"], leg2)
        self.assertTrue(_tensors_equal(straight["head"], leg2["head"]))

    def test_resuming_with_another_norm_or_warmup_is_refused(self):
        run_leg(self.base, self.ck("r"), max_steps=3, ctc_weight=CTC_WEIGHT, ctc_warmup=5)
        for kw in (dict(ctc_warmup=0), dict(ctc_warmup=6), dict(ctc_warmup=5, ctc_norm="frames")):
            with self.subTest(kw), self.assertRaises(rt.ResumeRefused) as cm:
                run_leg(self.base, self.ck("r"), max_steps=6, ctc_weight=CTC_WEIGHT, **kw)
            self.assertIn("ctc", str(cm.exception))

    def test_the_defaults_leave_the_ctc_fingerprint_as_it_was(self):
        run_leg(self.base, self.ck("r"), max_steps=3, ctc_weight=CTC_WEIGHT)
        fp = rt.load_checkpoint(rt.CheckpointManager(self.ck("r")).latest())["meta"]["fingerprint"]
        self.assertEqual(fp["ctc"], {"weight": CTC_WEIGHT})


class StopAtStepTests(Base):
    def test_stopping_early_saves_a_final_checkpoint_and_a_later_run_continues_the_same_curve(self):
        straight = run_leg(self.base, self.ck("straight"), max_steps=STEPS)
        part = run_leg(self.base, self.ck("r"), max_steps=STEPS, stop_at_step=5)
        self.assertEqual((part["steps"], part["reason"]), (5, "stop_at_step"))
        self.assertEqual([(s, m["reason"]) for s, _p, m in rt.CheckpointManager(self.ck("r")).list_complete()
                          if s == 5], [(5, "final")])
        rest = run_leg(self.base, self.ck("r"), max_steps=STEPS, build_seed=555)
        self.assertEqual(rest["start"][0], 5)
        assert_equivalent(straight, rest["losses"], rest)

    def test_a_stop_at_or_past_max_steps_is_the_ordinary_end(self):
        leg = run_leg(self.base, self.ck("r"), max_steps=4, stop_at_step=9)
        self.assertEqual((leg["steps"], leg["reason"]), (4, "max_steps"))


class GradClipTests(unittest.TestCase):
    """--max-grad-norm. SGD, so the size of the clipped gradient is visible in the update (AdamW
    would hide it); the GradScaler is on at 1024, so a clip applied before the unscale shows too."""
    LR = 0.1

    def train_one_step(self, max_grad_norm, loss_scale=1.0, scale=1024.0):
        tmp = tempfile.mkdtemp(prefix="clip-test-")
        self.addCleanup(shutil.rmtree, tmp, ignore_errors=True)
        model = torch.nn.Linear(4, 1, bias=False)
        with torch.no_grad():
            model.weight.copy_(torch.tensor([[1.0, -2.0, 0.5, 3.0]]))
        w0 = model.weight.detach().clone()
        x = torch.tensor([[3.0, 1.0, -2.0, 4.0], [1.0, 5.0, 2.0, -1.0]]) * loss_scale

        class DS(torch.utils.data.Dataset):
            def __len__(self):
                return 2

            def __getitem__(self, i):
                return {"x": x[i]}
        sampler = rt.EpochSampler(2, seed=0)
        loader = rt.make_loader(DS(), sampler, 2, lambda b: {"x": torch.stack([i["x"] for i in b])})
        opt = torch.optim.SGD(model.parameters(), lr=self.LR)
        logs = []
        rt.run_training(
            forward_loss=lambda b: model(b["x"]).pow(2).mean(), optimizer=opt,
            scheduler=rt.make_warmup_scheduler(opt, 0),
            scaler=torch.amp.GradScaler("cpu", init_scale=scale, growth_interval=1000),
            loader=loader, sampler=sampler, grad_accum=1, batch_size=2, max_steps=1,
            manager=rt.CheckpointManager(os.path.join(tmp, "c")), checkpoint_every=100,
            fingerprint={}, args_for_meta={}, save_adapter=lambda d: os.makedirs(d, exist_ok=True),
            log=logs.append, max_grad_norm=max_grad_norm)
        # the true (unscaled) gradient norm of the same loss
        ref = torch.nn.Linear(4, 1, bias=False)
        ref.weight.data.copy_(w0)
        ref(x).pow(2).mean().backward()
        return w0, model.weight.detach(), float(ref.weight.grad.norm()), logs

    def test_a_large_gradient_is_scaled_down_to_the_limit(self):
        w0, w1, g, logs = self.train_one_step(max_grad_norm=0.5)
        self.assertGreater(g, 5.0)                                   # the setup really has a big gradient
        self.assertAlmostEqual(float((w0 - w1).norm()), self.LR * 0.5, places=5)

    def test_the_clip_is_measured_on_the_unscaled_gradient(self):
        # same step with another loss scale: the update must not depend on it (clip before unscale would)
        a = self.train_one_step(0.5, scale=1024.0)
        b = self.train_one_step(0.5, scale=8.0)
        self.assertTrue(torch.allclose(a[0] - a[1], b[0] - b[1], atol=1e-6))

    def test_a_small_gradient_is_left_exactly_as_it_was(self):
        w0, w1, g, _ = self.train_one_step(max_grad_norm=1e6)
        n0, n1, _g, _ = self.train_one_step(max_grad_norm=None)
        self.assertTrue(torch.equal(w1, n1))                         # bitwise the unclipped step

    def test_the_log_line_carries_the_gradient_norm_only_when_clipping_is_on(self):
        _, _, g, logs = self.train_one_step(max_grad_norm=0.5)
        line = [l for l in logs if "step=1/1" in l][0]
        self.assertIn("gnorm=", line)
        self.assertAlmostEqual(float(re.search(r"gnorm=(\S+)", line)[1]), g, delta=g * 1e-3)
        _, _, _, logs = self.train_one_step(max_grad_norm=None)
        self.assertNotIn("gnorm", [l for l in logs if "step=1/1" in l][0])

    def test_a_step_with_non_finite_gradients_is_skipped_not_crashed(self):
        w0, w1, _g, logs = self.train_one_step(max_grad_norm=0.5, loss_scale=1e30)
        self.assertTrue(torch.equal(w0, w1))                         # GradScaler skipped it
        self.assertIn("gnorm=", [l for l in logs if "step=1/1" in l][0])


class CheckpointFilesTests(Base):
    def test_layout_and_meta(self):
        run_leg(self.base, self.ck("r"), max_steps=3, checkpoint_every=3)
        path = os.path.join(self.ck("r"), "ckpt-3")
        for name in ("meta.json", "trainer_state.pt", "rng-rank0.pt",
                     os.path.join("adapter", "adapter_config.json")):
            self.assertTrue(os.path.exists(os.path.join(path, name)), name)
        with open(os.path.join(path, "meta.json")) as f:
            meta = json.load(f)
        self.assertEqual((meta["step"], meta["reason"], meta["format_version"]), (3, "final", 1))
        self.assertEqual(meta["fingerprint"]["base_model"], self.base)
        self.assertEqual(meta["args"], {"max_steps": 3})
        self.assertFalse([n for n in os.listdir(self.ck("r")) if n.endswith(".tmp") and n != "progress.json.tmp"])

    def test_incomplete_directories_are_ignored_and_stale_tmp_is_removed(self):
        run_leg(self.base, self.ck("r"), max_steps=3)
        root = self.ck("r")
        os.makedirs(os.path.join(root, "ckpt-9.tmp"))                       # crashed mid-write
        os.makedirs(os.path.join(root, "ckpt-8"))                           # no meta/state
        os.makedirs(os.path.join(root, "ckpt-7"))
        with open(os.path.join(root, "ckpt-7", "meta.json"), "w") as f:
            f.write("{ truncated")                                          # unreadable meta
        mgr = rt.CheckpointManager(root)
        self.assertEqual([s for s, _p, _m in mgr.list_complete()], [3])
        self.assertTrue(mgr.latest().endswith("ckpt-3"))
        mgr.remove_stale_tmp()
        self.assertFalse(os.path.exists(os.path.join(root, "ckpt-9.tmp")))
        self.assertTrue(os.path.isdir(os.path.join(root, "ckpt-8")))        # not ours to delete

    def test_retention_keeps_last_n_periodic_plus_the_final(self):
        run_leg(self.base, self.ck("r"), max_steps=STEPS, checkpoint_every=2, keep_last=2)
        mgr = rt.CheckpointManager(self.ck("r"))
        got = [(s, m["reason"]) for s, _p, m in mgr.list_complete()]
        self.assertEqual(got, [(8, "periodic"), (10, "periodic"), (12, "final")])

    def test_final_is_never_pruned_by_a_later_extension(self):
        run_leg(self.base, self.ck("r"), max_steps=4, checkpoint_every=2, keep_last=1)
        run_leg(self.base, self.ck("r"), max_steps=STEPS, checkpoint_every=2, keep_last=1)
        got = [(s, m["reason"]) for s, _p, m in rt.CheckpointManager(self.ck("r")).list_complete()]
        self.assertEqual(got, [(4, "final"), (10, "periodic"), (12, "final")])

    def test_deadline_stop_saves_a_final_checkpoint_at_the_stop_step(self):
        calls = {"n": 0}

        def deadline():
            calls["n"] += 1
            return calls["n"] > 4         # stop before the 5th step

        # run_training directly, with the deadline hook
        model, opt, sched, scaler, loader, sampler, mgr = self._parts(self.ck("r"))
        steps, reason = rt.run_training(
            forward_loss=lambda b: model(**b).loss, optimizer=opt, scheduler=sched, scaler=scaler,
            loader=loader, sampler=sampler, grad_accum=ACCUM, batch_size=BATCH, max_steps=100,
            manager=mgr, checkpoint_every=100, fingerprint={}, args_for_meta={},
            save_adapter=model.save_pretrained, log=lambda m: None, deadline_reached=deadline)
        self.assertEqual((steps, reason), (4, "deadline"))
        self.assertEqual([(s, m["reason"]) for s, _p, m in mgr.list_complete()], [(4, "final")])

    def _parts(self, root):
        torch.manual_seed(0)
        model = WhisperForConditionalGeneration.from_pretrained(self.base)
        model = get_peft_model(model, LoraConfig(r=4, lora_alpha=8, target_modules=TARGET_MODULES))
        model.train()
        opt = torch.optim.AdamW([p for p in model.parameters() if p.requires_grad], lr=LR)
        ds = TinyDataset(N_ROWS)
        sampler = rt.EpochSampler(len(ds), 0)
        return (model, opt, rt.make_warmup_scheduler(opt, WARMUP),
                torch.amp.GradScaler("cpu", init_scale=1024.0, growth_interval=2),
                rt.make_loader(ds, sampler, BATCH, collate), sampler,
                rt.CheckpointManager(root, keep_last=2))

    def test_a_failed_periodic_save_is_survived_and_leaves_no_partial_directory(self):
        fails = {"left": 1}
        model_holder = {}

        def flaky_save_adapter(path):
            if fails["left"] > 0:
                fails["left"] -= 1
                os.makedirs(path, exist_ok=True)
                raise OSError(28, "No space left on device")
            model_holder["m"].save_pretrained(path)

        model, opt, sched, scaler, loader, sampler, mgr = self._parts(self.ck("r"))
        model_holder["m"] = model
        logs = []
        steps, _ = rt.run_training(
            forward_loss=lambda b: model(**b).loss, optimizer=opt, scheduler=sched, scaler=scaler,
            loader=loader, sampler=sampler, grad_accum=ACCUM, batch_size=BATCH, max_steps=6,
            manager=mgr, checkpoint_every=3, fingerprint={}, args_for_meta={},
            save_adapter=flaky_save_adapter, log=logs.append)
        self.assertEqual(steps, 6)
        self.assertTrue(any("FAILED" in m for m in logs))
        self.assertEqual([s for s, _p, _m in mgr.list_complete()], [6])     # step 3 lost, 6 final
        self.assertFalse(any(n.endswith(rt.TMP_SUFFIX) for n in os.listdir(self.ck("r"))))

    def test_progress_file_is_readable_json_with_the_notebook_fields(self):
        run_leg(self.base, self.ck("r"), max_steps=6, checkpoint_every=3)
        with open(os.path.join(self.ck("r"), rt.PROGRESS_FILE)) as f:
            p = json.load(f)
        self.assertEqual((p["state"], p["step"], p["max_steps"], p["stop_reason"]),
                         ("finished", 6, 6, "max_steps"))
        for k in ("loss", "lr", "epoch", "elapsed_s", "last_checkpoint", "updated"):
            self.assertIn(k, p)
        self.assertEqual(p["last_checkpoint"]["step"], 6)


class SamplerAndRngTests(unittest.TestCase):
    def test_sampler_is_a_pure_function_and_skip_applies_once(self):
        a, b = rt.EpochSampler(20, seed=3), rt.EpochSampler(20, seed=3)
        a.set_epoch(2); b.set_epoch(2)
        full = list(a)
        self.assertEqual(full, list(b))
        self.assertEqual(sorted(full), list(range(20)))
        b.skip_next(6)
        self.assertEqual(len(b), 14)
        self.assertEqual(list(b), full[6:])
        self.assertEqual(list(b), full)                       # the skip was one-shot
        a.set_epoch(3)
        self.assertNotEqual(list(a), full)                    # another epoch, another order

    def test_ranks_partition_the_data_and_drop_the_ragged_tail(self):
        parts = [list(rt.EpochSampler(21, 0, rank=r, world=2)) for r in (0, 1)]
        self.assertEqual([len(p) for p in parts], [10, 10])
        self.assertEqual(len(set(parts[0]) | set(parts[1])), 20)

    def test_rng_capture_restore_roundtrip_covers_python_numpy_torch(self):
        random.seed(1); np.random.seed(1); torch.manual_seed(1)
        st = rt.capture_rng_state()
        want = (random.random(), float(np.random.rand()), float(torch.rand(1)))
        random.seed(9); np.random.seed(9); torch.manual_seed(9)
        rt.restore_rng_state(st)
        self.assertEqual((random.random(), float(np.random.rand()), float(torch.rand(1))), want)

    def test_warmup_scheduler_matches_the_old_manual_schedule(self):
        for warmup in (0, 1, 5):
            opt = torch.optim.AdamW([torch.nn.Parameter(torch.zeros(1))], lr=1e-4)
            sched = rt.make_warmup_scheduler(opt, warmup)
            for k in range(1, 9):                              # k = step about to run, 1-indexed
                want = 1e-4 * (min(1.0, k / warmup) if warmup else 1.0)
                self.assertAlmostEqual(sched.get_last_lr()[0], want, places=12)
                opt.step(); sched.step()


def _lrs(opt, sched, n):
    """The lr that steps 1..n would use (opt.step then sched.step, as the trainer does)."""
    out = []
    for _ in range(n):
        out.append(sched.get_last_lr()[0])
        opt.step(); sched.step()
    return out


def _fresh(lr=1e-4):
    opt = torch.optim.AdamW([torch.nn.Parameter(torch.zeros(1))], lr=lr)
    return opt


class LrScheduleTests(unittest.TestCase):
    """The schedule is warmup then (optionally) a decay to ~0 at the last step. Before the decay
    option it was warmup then constant: that is still what `decay="none"` gives."""

    def test_none_is_exactly_the_old_warmup_then_constant_schedule(self):
        for warmup in (0, 1, 5):
            a, b = _fresh(), _fresh()
            old = _lrs(a, rt.make_warmup_scheduler(a, warmup), 20)
            new = _lrs(b, rt.make_scheduler(b, warmup, "none", total_steps=20), 20)
            self.assertEqual(old, new)

    def test_linear_decay_formula_and_endpoints(self):
        total, warmup, lr = 20, 4, 1e-4
        opt = _fresh(lr)
        got = _lrs(opt, rt.make_scheduler(opt, warmup, "linear", total), total)
        want = []
        for k in range(1, total + 1):
            w = min(1.0, k / warmup)
            p = max(0, k - 1 - warmup) / (total - warmup)
            want.append(lr * w * (1 - p))
        for g, w in zip(got, want):
            self.assertAlmostEqual(g, w, places=12)
        self.assertAlmostEqual(got[warmup - 1], lr, places=12)       # warmup ends at the full lr
        self.assertAlmostEqual(got[warmup], lr, places=12)           # and the decay starts from it
        self.assertGreater(got[-1], 0.0)                             # the last step still learns
        self.assertLess(got[-1], lr / (total - warmup) * 1.0001)     # but is ~0
        self.assertTrue(all(a >= b for a, b in zip(got[warmup:], got[warmup + 1:])))

    def test_cosine_decay_formula_and_endpoints(self):
        import math
        total, warmup, lr = 30, 5, 1e-4
        opt = _fresh(lr)
        got = _lrs(opt, rt.make_scheduler(opt, warmup, "cosine", total), total)
        for k, g in enumerate(got, start=1):
            p = max(0, k - 1 - warmup) / (total - warmup)
            self.assertAlmostEqual(g, lr * min(1.0, k / warmup) * 0.5 * (1 + math.cos(math.pi * p)),
                                   places=12)
        self.assertAlmostEqual(got[warmup], lr, places=12)
        self.assertLess(got[-1], lr * 0.01)
        self.assertGreater(got[-1], 0.0)
        mid = got[(warmup + total) // 2]
        self.assertTrue(0.4 * lr < mid < 0.6 * lr)                   # about half way down mid-decay

    def test_decay_never_goes_up_again_after_the_warmup_and_has_no_restart(self):
        for kind in ("linear", "cosine"):
            opt = _fresh()
            got = _lrs(opt, rt.make_scheduler(opt, 3, kind, 50), 50)
            tail = got[3:]
            with self.subTest(kind):
                self.assertTrue(all(a >= b for a, b in zip(tail, tail[1:])), "lr rose again")

    def test_resuming_the_scheduler_state_continues_the_curve_without_a_restart(self):
        for kind in ("linear", "cosine"):
            a = _fresh()
            straight = _lrs(a, rt.make_scheduler(a, 3, kind, 40), 40)
            b = _fresh()
            sb = rt.make_scheduler(b, 3, kind, 40)
            first = _lrs(b, sb, 17)
            saved = {"o": b.state_dict(), "s": sb.state_dict()}
            c = _fresh()
            sc = rt.make_scheduler(c, 3, kind, 40)               # a new process: a new scheduler object
            c.load_state_dict(saved["o"]); sc.load_state_dict(saved["s"])
            with self.subTest(kind):
                self.assertEqual(first + _lrs(c, sc, 23), straight)

    def test_a_scheduler_that_is_not_restored_restarts_the_curve(self):
        # the control for the test above: without load_state_dict the lr jumps back to warmup
        b = _fresh()
        sb = rt.make_scheduler(b, 3, "cosine", 40)
        _lrs(b, sb, 17)
        c = _fresh()
        sc = rt.make_scheduler(c, 3, "cosine", 40)
        self.assertNotEqual(sc.get_last_lr()[0], sb.get_last_lr()[0])

    def test_bad_settings_are_refused(self):
        with self.assertRaises(ValueError):
            rt.make_scheduler(_fresh(), 3, "exponential", 40)
        for total in (None, 0, 3):                                   # decay needs an end after the warmup
            with self.subTest(total=total), self.assertRaises(ValueError):
                rt.make_scheduler(_fresh(), 3, "linear", total)


def _dist_worker(rank, root, port):
    os.environ.update(MASTER_ADDR="127.0.0.1", MASTER_PORT=str(port))
    dist.init_process_group("gloo", rank=rank, world_size=2)
    try:
        mgr = rt.CheckpointManager(root, keep_last=2, rank=rank, world=2, barrier=dist.barrier)
        for step in (2, 4, 6, 8):
            torch.manual_seed(100 * rank + step)
            mgr.save(step=step, state={"step": step}, rng=rt.capture_rng_state(),
                     meta={"fingerprint": {}}, final=(step == 8),
                     save_adapter=lambda d: os.makedirs(d, exist_ok=True))
    finally:
        dist.destroy_process_group()


class DistributedSaveTests(unittest.TestCase):
    def test_two_ranks_each_write_their_rng_and_rank0_renames(self):
        with tempfile.TemporaryDirectory(prefix="resume-dist-") as root:
            mp.spawn(_dist_worker, args=(root, 29531), nprocs=2, join=True)
            mgr = rt.CheckpointManager(root)
            self.assertEqual([s for s, _p, _m in mgr.list_complete()], [4, 6, 8])  # 2 pruned; 4, 6 periodic + final
            for rank in (0, 1):
                loaded = rt.load_checkpoint(mgr.latest(), rank=rank)
                torch.manual_seed(100 * rank + 8)
                want = rt.capture_rng_state()["torch"]
                self.assertTrue(torch.equal(loaded["rng"]["torch"], want), f"rank {rank}")
            self.assertFalse(any(n.endswith(rt.TMP_SUFFIX) for n in os.listdir(root)))


if __name__ == "__main__":
    unittest.main()
