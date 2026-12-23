#!/usr/bin/env python3
# Copyright 2026 Iblis Lin <iblis@apache.org>
# SPDX-License-Identifier: Apache-2.0
"""#145: train the Whisper encoder on windows shorter than 30 s. Needs only torch and transformers.

Whisper always encodes 1500 frames (50 per second, 30 s). At run time the window can be cut to the first
`ctx` frames (whisper.cpp's `audio_ctx`): the log-mel is cut to 2 * ctx frames and the encoder uses the
FIRST ctx rows of its position table. A model that only ever saw 1500 frames repeats itself then.

With `--short-window-share P` (train_lora_r32.py) a share P of the micro-batches is computed that way:

  * the coin is one per micro-batch, so a short batch is also computed on a shorter tensor and costs less;
  * inside a short batch EVERY clip has its own window: its length plus a margin (draw_window), so a 2 s
    clip next to a 12 s one is still trained on a window of about 2 s + margin. The tensor has the longest
    window of the batch; what lies beyond a clip's own window is masked out in the encoder's
    self-attention and in the decoder's cross-attention, and the input of both convolutions is set to 0
    there, so a clip gets exactly the encoder states it gets when it is cut alone (test_short_window.py);
  * every random number is an md5 of (seed, row key, pass), as in noise_mix.py, and the encoder draws the
    same numbers from the global torch RNG as the stock one: a resumed run is the same run, and the
    SpecAugment masks are those of a run without this option.

The margin: U(0, 5) s for 3 clips in 4; for the 4th anything up to the full 30 s, so that the model has
seen every window between "just the clip" and "the full window" (a runtime may use a few fixed sizes).
"""
import hashlib
import math

import torch
import torch.nn as nn

MAX_CTX = 1500           # encoder frames of the full window
FRAMES_PER_S = 50        # encoder frames per second
MARGIN_S = 5.0           # the usual margin: U(0, MARGIN_S)
WIDE_SHARE = 0.25        # share of clips whose margin goes up to the full window
MIN_CTX = 50             # 1 s


def unit(*parts):
    """Deterministic number in [0, 1) from the md5 of the parts joined with '|'."""
    h = hashlib.md5("|".join(str(p) for p in parts).encode("utf-8")).hexdigest()
    return int(h[:13], 16) / float(1 << 52)


def window(seconds, margin, floor=0.0):
    """Encoder frames of a window that holds `seconds` of sound plus `margin` s, at least `floor` s."""
    frames = math.ceil(round(max(seconds + margin, floor) * FRAMES_PER_S, 6))
    return max(MIN_CTX, min(MAX_CTX, frames))


def draw_window(seconds, seed, key, epoch):
    """The window of one training clip in one pass: its length plus a drawn margin."""
    u = unit("r8-window-margin", seed, key, epoch)
    if unit("r8-window-wide", seed, key, epoch) < WIDE_SHARE:
        margin = u * max(0.0, MAX_CTX / FRAMES_PER_S - seconds)
    else:
        margin = u * MARGIN_S
    return window(seconds, margin)


def batch_coin(seed, key, epoch):
    """The number in [0, 1) that decides for a micro-batch; `key` is that of its first row."""
    return unit("r8-window-batch", seed, key, epoch)


def attention_mask(ctx, frames):
    """(batch, 1, 1, frames) bool, True where a clip's own window reaches; None when all are full."""
    ctx = torch.as_tensor(ctx)
    if bool((ctx >= frames).all()):
        return None
    return (torch.arange(frames, device=ctx.device)[None, :] < ctx[:, None])[:, None, None, :]


def encode(encoder, features, ctx):
    """The last hidden state of a transformers WhisperEncoder over windows of ctx[i] encoder frames:
    (batch, max(ctx), d_model). Frames beyond a clip's own window are not zeroed; nobody may read them."""
    ctx = torch.as_tensor(ctx, device=features.device)
    frames = int(ctx.max())
    if not 0 < frames <= encoder.embed_positions.num_embeddings:
        raise ValueError(f"a window of {frames} frames")
    mask = attention_mask(ctx, frames)
    x = features[:, :, :2 * frames]
    if mask is None:
        x = nn.functional.gelu(encoder.conv1(x))
    else:
        # both convolutions look one frame ahead: beyond the window they must meet padding (zeros), as when
        # the clip is cut
        inside = (torch.arange(2 * frames, device=ctx.device)[None, :] < 2 * ctx[:, None])[:, None, :].to(x.dtype)
        x = nn.functional.gelu(encoder.conv1(x * inside)) * inside
    x = nn.functional.gelu(encoder.conv2(x)).permute(0, 2, 1)
    x = x + encoder.embed_positions(torch.arange(frames, device=x.device))
    x = nn.functional.dropout(x, p=encoder.dropout, training=encoder.training)
    for layer in encoder.layers:
        if encoder.training and float(torch.rand([])) < encoder.layerdrop:   # the stock encoder's draw
            continue
        x = layer(x, mask, layer_head_mask=None, output_attentions=False)[0]
    return encoder.layer_norm(x)


class ShortWindow:
    """Switches a loaded Whisper model between the full window and per-clip windows.

    `whisper` is the transformers WhisperModel (peft may have replaced layers inside it). set(ctx) before a
    forward pass: ctx (batch,) of encoder frames, or None for the stock 30 s path, which is then exactly
    the unpatched one. The value must stay until the backward pass is done: gradient checkpointing runs the
    layers again."""

    def __init__(self, whisper):
        if whisper.config._attn_implementation != "sdpa":
            raise ValueError("short windows need the sdpa attention (a boolean mask), not "
                             f"{whisper.config._attn_implementation}")
        self.ctx = None
        self.mask = None
        self._stock = whisper.encoder.forward
        encoder = whisper.encoder

        def forward(input_features, *args, **kwargs):
            from transformers.modeling_outputs import BaseModelOutput
            if self.ctx is None:
                return self._stock(input_features, *args, **kwargs)
            return BaseModelOutput(last_hidden_state=encode(encoder, input_features, self.ctx))

        encoder.forward = forward
        for layer in whisper.decoder.layers:
            layer.encoder_attn.register_forward_pre_hook(self._cross_attention, with_kwargs=True)

    def set(self, ctx):
        self.ctx = ctx
        self.mask = None if ctx is None else attention_mask(ctx, int(torch.as_tensor(ctx).max()))

    def _cross_attention(self, _module, args, kwargs):
        if self.mask is not None:
            kwargs["attention_mask"] = self.mask
        return args, kwargs


def fingerprint(share):
    """What a resume is compared on (added to the run's fingerprint only when the option is on)."""
    return {"share": share, "margin_s": MARGIN_S, "wide_share": WIDE_SHARE, "min_ctx": MIN_CTX}
