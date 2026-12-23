#!/usr/bin/env python3
# Copyright 2026 Iblis Lin <iblis@apache.org>
# SPDX-License-Identifier: Apache-2.0
"""CTC auxiliary loss on the Whisper encoder (issue #91, phase 1). Needs only torch.

The decoder, the exported architecture and the merge are untouched: a Linear head on the encoder
output is trained next to the LoRA with total loss = (1 - weight) * CE + weight * CTC, so the encoder
is pulled towards features that spell what was said. The head lives OUTSIDE the Whisper module
(train_lora_r32.py keeps it as its own object), is saved in the checkpoint's trainer state, and is
never part of the exported model; `strip_ctc_head` / `assert_plain_whisper_keys` are the explicit
guard on the export side (merge_adapter.py).

Pieces:
  Charset             the character set CTC spells (CJK characters, ASCII letters folded to lower
                      case, ASCII digits, punctuation) built from the training texts; id 0 = blank
  tolerant_ctc_loss   alternative-label CTC. A target position may be a SET of acceptable symbols;
                      each multi-symbol set becomes a virtual class whose log probability is the
                      logsumexp of its members' at every frame, then the stock
                      torch.nn.functional.ctc_loss runs on the extended distribution. With one
                      symbol per position nothing is added and the result is the stock loss. The
                      later phonetic targets (readings, accent confusions) use the same function.
  loss_from_output    CE + CTC of one batch from a Whisper output (what forward_loss returns)

Semantics of a set position: every frame of its run may pick any member (the per-frame
probabilities add), and two neighbouring positions need a blank between them only when their sets
are equal.
"""
import hashlib
import unicodedata

import torch
import torch.nn.functional as F

BLANK = 0
HEAD_PREFIX = "ctc_head."
PAD = -1                 # padding in a batch's ctc_targets tensor


# --------------------------------------------------------------------------- character set

def _is_cjk(ch):
    o = ord(ch)
    return (0x3400 <= o <= 0x4DBF or 0x4E00 <= o <= 0x9FFF or 0xF900 <= o <= 0xFAFF
            or 0x20000 <= o <= 0x2FA1F)


def fold_char(ch):
    """The symbol `ch` is spelled as, or None when it is not part of the target alphabet. Case is
    not audible, so ASCII letters are folded to lower case; spaces, symbols and emoji are dropped."""
    if _is_cjk(ch):
        return ch
    if ch.isascii():
        if ch.isalpha():
            return ch.lower()
        if ch.isdigit():
            return ch
    if unicodedata.category(ch).startswith("P"):
        return ch
    return None


class Charset:
    """chars[i] has id i + 1; id 0 is the CTC blank."""

    def __init__(self, chars):
        self.chars = list(chars)
        self._index = {c: i + 1 for i, c in enumerate(self.chars)}

    @classmethod
    def build(cls, texts):
        seen = set()
        for text in texts:
            for ch in text:
                f = fold_char(ch)
                if f is not None:
                    seen.add(f)
        return cls(sorted(seen))

    @property
    def num_classes(self):
        return len(self.chars) + 1

    def encode(self, text):
        """The ids of the characters of `text` that are in the set, in order."""
        out = []
        for ch in text:
            f = fold_char(ch)
            if f is not None and f in self._index:
                out.append(self._index[f])
        return out

    def sha256(self):
        return hashlib.sha256("".join(self.chars).encode("utf-8")).hexdigest()


# --------------------------------------------------------------------------- the loss

def _as_set(item, num_classes, blank):
    members = {int(m) for m in item} if hasattr(item, "__iter__") else {int(item)}
    if not members:
        raise ValueError("an empty set of acceptable symbols")
    for m in members:
        if m == blank or not 0 <= m < num_classes:
            raise ValueError(f"symbol {m} is the blank or outside 0..{num_classes - 1}")
    return tuple(sorted(members))


def tolerant_ctc_loss(log_probs, targets_with_sets, input_lengths, *, blank=BLANK,
                      reduction="mean", zero_infinity=False):
    """Alternative-label CTC.

    log_probs          (T, N, C) log-softmax over the classes (as torch.nn.functional.ctc_loss)
    targets_with_sets  one list per sample; each item is a symbol id or a set of acceptable ids
                       (never the blank)
    input_lengths      (N,) valid frames per sample
    reduction, zero_infinity: as torch.nn.functional.ctc_loss
    """
    T, N, C = log_probs.shape
    if len(targets_with_sets) != N:
        raise ValueError(f"{len(targets_with_sets)} targets for a batch of {N}")
    virtual = {}                                   # members tuple -> class id (C, C + 1, ...)
    flat, lengths = [], []
    for seq in targets_with_sets:
        lengths.append(len(seq))
        for item in seq:
            members = _as_set(item, C, blank)
            if len(members) == 1:
                flat.append(members[0])
            else:
                flat.append(virtual.setdefault(members, C + len(virtual)))
    if virtual:
        extra = [torch.logsumexp(log_probs[:, :, list(m)], dim=-1) for m in virtual]
        log_probs = torch.cat([log_probs, torch.stack(extra, dim=-1)], dim=-1)
    targets = torch.tensor(flat, dtype=torch.long, device=log_probs.device)
    return F.ctc_loss(log_probs, targets, torch.as_tensor(input_lengths),
                      torch.tensor(lengths, dtype=torch.long), blank=blank, reduction=reduction,
                      zero_infinity=zero_infinity)


def make_head(d_model, charset):
    """The CTC head: one Linear from the encoder width to the character set plus blank, in float32
    (it is trained with the GradScaler, which refuses float16 gradients)."""
    return torch.nn.Linear(d_model, charset.num_classes)


NORMS = ("target", "frames")


def ctc_loss_of_batch(head, encoder_out, ctc_targets, ctc_lengths, norm="target", windows=None,
                      full_frames=1500):
    """CTC of one batch. Whisper always encodes a padded 30 s window, so every sample has all
    `encoder_out.shape[1]` frames (1500 for the real models); the padding is blank. A sample whose
    text is longer than the frames gives no loss instead of an infinite one.

    norm="target" (default, what every CTC run so far used): the stock reduction="mean", each
    sample's summed NLL divided by its TARGET length, then the batch mean. That is a per-character
    cost: a fresh head on 1500 frames starts around 1700, about 100 times the cross-entropy even at
    a small weight (the v3t2 run of 2026-12-14: the CE rose from 0.9 to 4.8 within 7 steps).
    norm="frames": each sample's summed NLL divided by its number of INPUT frames, then the batch
    mean. The input lengths passed to ctc_loss are the full padded window (the padding is trained as
    blank), so the divisor is `encoder_out.shape[1]` for every sample, not the share that holds
    speech. A per-frame cost: a fresh head starts around ln(classes), about 8.

    windows (#145, short_window.py): (batch,) encoder frames of each sample's own window, shorter than the
    tensor for some; the frames beyond are not read. norm="frames" then still divides by `full_frames`
    (the 30 s window), so a clip's CTC term weighs the same against the CE whatever its window."""
    if norm not in NORMS:
        raise ValueError(f"unknown CTC normalisation {norm!r}; choose from {NORMS}")
    log_probs = head(encoder_out).float().log_softmax(-1).transpose(0, 1)
    n, frames = encoder_out.shape[0], encoder_out.shape[1]
    seqs = [ctc_targets[i, :int(ctc_lengths[i])].tolist() for i in range(n)]
    if windows is None:
        input_lengths = torch.full((n,), frames, dtype=torch.long)
    else:
        input_lengths, frames = torch.as_tensor(windows).cpu().long(), full_frames
    if norm == "target":
        return tolerant_ctc_loss(log_probs, seqs, input_lengths, zero_infinity=True)
    sums = tolerant_ctc_loss(log_probs, seqs, input_lengths, reduction="none", zero_infinity=True)
    return (sums / frames).mean()


def ctc_weight_at(step, weight, warmup_steps):
    """The CTC weight of optimizer step `step` (1-indexed, the step about to run): `weight`, or with
    `warmup_steps` > 0 a linear ramp min(1, step / warmup_steps) * weight (as the LR warmup, so the
    first step already has a little CTC). A pure function of the step counter, which a checkpoint
    holds, so a resumed run continues the ramp."""
    if not warmup_steps or warmup_steps <= 0:
        return weight
    return weight * min(1.0, step / warmup_steps)


def loss_from_output(out, batch, head, weight, norm="target", windows=None):
    """What forward_loss returns. No head: `out.loss` itself, so the CE-only run is exactly what it
    always was. With a head: (total, {"ce": ..., "ctc": ...}) with total = (1 - weight) * CE +
    weight * CTC, the parts detached (for the log). `norm`, `windows`: see ctc_loss_of_batch."""
    if head is None:
        return out.loss
    ctc = ctc_loss_of_batch(head, out.encoder_last_hidden_state, batch["ctc_targets"],
                            batch["ctc_lengths"], norm=norm, windows=windows)
    total = (1.0 - weight) * out.loss + weight * ctc
    return total, {"ce": out.loss.detach(), "ctc": ctc.detach()}


def sync_head_grads(head, world_size, dist):
    """DDP only averages what is inside the wrapped module; the head sits outside it, so average its
    gradients across ranks with a hook (every rank runs the same backward, same order)."""
    def hook(grad):
        grad = grad.clone()
        dist.all_reduce(grad)
        return grad / world_size
    for p in head.parameters():
        p.register_hook(hook)


# --------------------------------------------------------------------------- export side

def strip_ctc_head(state_dict):
    """A copy of a Whisper state dict without any CTC head tensor."""
    return {k: v for k, v in state_dict.items() if not k.startswith(HEAD_PREFIX)}


def assert_plain_whisper_keys(state_dict, reference_keys):
    """Raise unless `state_dict` has exactly the keys of the plain Whisper model."""
    keys, ref = set(state_dict), set(reference_keys)
    if keys != ref:
        raise ValueError(f"exported keys differ from the plain Whisper model: "
                         f"extra={sorted(keys - ref)[:5]} missing={sorted(ref - keys)[:5]}")
