#!/usr/bin/env python3
# Copyright 2026 Iblis Lin <iblis@apache.org>
# SPDX-License-Identifier: Apache-2.0
"""Online logit distillation from a frozen Whisper teacher (issue #111, arm B). Needs only torch
(transformers inside `load_teacher`).

The teacher runs under no_grad on the same audio and the same decoder input as the student, and the
student's next-token distribution is pulled towards the teacher's:

    total = ordinary loss (CE, or CE and CTC, unchanged) + weight * KD
    KD    = T^2 * mean over the positions with a label of KL(teacher_T || student_T)

with both distributions softened by the temperature T (logits / T before the softmax). T^2 keeps the
size of the KD gradient independent of T (Hinton et al. 2015). The positions are exactly those the CE
uses: `labels != -100`, so neither the padding nor the <|startofprev|> prompt is distilled. Nothing is
written to disk; the teacher's outputs live for one batch.

Logits can only be aligned when both models have the same vocabulary, and the teacher can only be fed
the student's features when both have the same mel bins: `check_teacher` refuses anything else.
"""
import glob
import hashlib
import os

import torch
import torch.nn.functional as F

IGNORE = -100
TEACHER_INPUTS = ("clean", "augmented")


def distill_loss(student_logits, teacher_logits, labels, temperature=1.0):
    """KD of one batch: logits (N, L, V), labels (N, L) with -100 where there is nothing to learn.

    The selected positions are cut out BEFORE the float32 softmax: a padded batch with prompts is
    mostly ignored positions, and N * L * 51,866 float32 values would cost gigabytes. Always float32,
    also inside autocast: a fp16 log-softmax over 51,866 classes loses the small probabilities."""
    if student_logits.shape != teacher_logits.shape:
        raise ValueError(f"student logits {tuple(student_logits.shape)} and teacher logits "
                         f"{tuple(teacher_logits.shape)} do not line up")
    if not temperature > 0:
        raise ValueError(f"the temperature must be positive, got {temperature}")
    keep = labels != IGNORE
    if not bool(keep.any()):
        return student_logits.sum() * 0.0
    with torch.autocast(device_type=student_logits.device.type, enabled=False):
        s = F.log_softmax(student_logits[keep].float() / temperature, dim=-1)
        t = F.log_softmax(teacher_logits[keep].detach().float() / temperature, dim=-1)
        return F.kl_div(s, t, reduction="batchmean", log_target=True) * temperature ** 2


def add_distill_loss(result, ce, kd, weight):
    """What forward_loss returns with distillation on: (total, parts). `result` is what
    ctc_aux.loss_from_output gave (a loss, or (loss, parts) with CTC on); the ordinary loss stays
    whole and `weight * kd` comes on top. The parts are detached, for the log."""
    if isinstance(result, tuple):
        loss, parts = result
    else:
        loss, parts = result, {"ce": ce.detach()}
    return loss + weight * kd, {**parts, "kd": kd.detach()}


def teacher_logits(teacher, input_features, decoder_input_ids):
    """The frozen teacher's logits for this batch; no graph, no cache."""
    with torch.no_grad():
        return teacher(input_features=input_features, decoder_input_ids=decoder_input_ids,
                       use_cache=False).logits


def freeze(teacher):
    teacher.eval()                       # no dropout, so it also draws nothing from the global RNG
    teacher.requires_grad_(False)
    return teacher


def check_teacher(teacher_config, student_config):
    """Raise ValueError unless the teacher's logits and features line up with the student's."""
    for key in ("vocab_size", "num_mel_bins", "decoder_start_token_id", "max_source_positions",
                "max_target_positions"):
        a, b = getattr(teacher_config, key), getattr(student_config, key)
        if a != b:
            raise ValueError(f"the teacher cannot be distilled from: {key} is {a}, the student has {b}")


def load_teacher(path, student_config, *, dtype=torch.float16):
    """The merged plain Whisper model in `path`, frozen. Not moved to a device."""
    from transformers import WhisperForConditionalGeneration
    teacher = WhisperForConditionalGeneration.from_pretrained(path, torch_dtype=dtype)
    check_teacher(teacher.config, student_config)
    return freeze(teacher)


def teacher_digest(path):
    """One sha256 over the teacher's weight files, for the resume fingerprint. The path itself is not
    part of it: the same weights in another place are the same teacher."""
    files = sorted(glob.glob(os.path.join(path, "*.safetensors")))
    if not files:
        raise FileNotFoundError(f"no *.safetensors in the teacher directory {path}")
    h = hashlib.sha256()
    for name in files:
        with open(name, "rb") as f:
            for chunk in iter(lambda: f.read(1 << 22), b""):
                h.update(chunk)
    return h.hexdigest()
