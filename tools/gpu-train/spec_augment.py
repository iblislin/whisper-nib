#!/usr/bin/env python3
# Copyright 2026 Iblis Lin <iblis@apache.org>
# SPDX-License-Identifier: Apache-2.0
"""SpecAugment on the log-mel input features (frequency and time masking). Needs only torch.

train_lora_r32.py applies it to the training batches only (never to the dev loss) with
`--spec-augment`. Masked cells are set to 0, which is what Hugging Face's own Whisper SpecAugment
(`config.apply_spec_augment`) writes into the features: the log-mel input is normalised to roughly
[-1, 1], so 0 is a neutral mid value.

Each sample gets, independently, `num_freq_masks` bands of width w ~ U{0..freq_mask_param} starting
at s ~ U{0..n_mels - w}, and `num_time_masks` bands of width ~ U{0..time_mask_param} along the frame
axis (the torchaudio FrequencyMasking / TimeMasking definition). The random numbers come from the
global torch RNG and the NUMBER drawn depends only on the shapes and settings, so a run resumed from
a checkpoint (which restores that RNG state) draws exactly the masks the uninterrupted run would.
"""
import torch


def is_enabled(freq_mask_param, time_mask_param, num_freq_masks, num_time_masks):
    """True when the settings can remove anything at all."""
    return bool((freq_mask_param > 0 and num_freq_masks > 0) or (time_mask_param > 0 and num_time_masks > 0))


def _band_mask(batch, size, param, count, limit=None):
    """(batch, size) bool, True where one of `count` bands per sample covers the position. `limit`
    (batch,) long: a sample's bands lie inside its first limit[i] positions (default: all `size`);
    a band wider than that is clipped to it."""
    avail = torch.full((batch,), size, dtype=torch.long) if limit is None else limit.to("cpu").long().clamp(1, size)
    avail = avail[:, None]
    width = (torch.rand(batch, count) * (param + 1)).long().clamp(max=param)             # 0..param
    width = torch.minimum(width, avail)
    start = (torch.rand(batch, count) * (avail - width + 1)).long()                      # 0..avail-width
    start = torch.minimum(start, avail - width)
    pos = torch.arange(size)
    covered = (pos >= start[..., None]) & (pos < (start + width)[..., None])             # (batch, count, size)
    return covered.any(dim=1)


def spec_augment(features, freq_mask_param=0, time_mask_param=0, num_freq_masks=0, num_time_masks=0,
                 valid_frames=None):
    """A copy of `features` (batch, n_mels, frames) with the masked cells set to 0.

    valid_frames (batch,): the number of frames that hold real audio per sample (Whisper pads every
    clip to 30 s). Time bands are drawn inside them, so they cannot fall in the padding; frequency
    bands cover every frame. The number of random draws does not depend on it."""
    if min(freq_mask_param, time_mask_param, num_freq_masks, num_time_masks) < 0:
        raise ValueError("SpecAugment settings must not be negative")
    batch, n_mels, frames = features.shape
    if freq_mask_param > n_mels:
        raise ValueError(f"freq_mask_param {freq_mask_param} is larger than the {n_mels} mel bins")
    if time_mask_param > frames:
        raise ValueError(f"time_mask_param {time_mask_param} is larger than the {frames} frames")
    use_freq = freq_mask_param > 0 and num_freq_masks > 0
    use_time = time_mask_param > 0 and num_time_masks > 0
    if not (use_freq or use_time):
        return features
    mask = torch.zeros(batch, n_mels, frames, dtype=torch.bool)
    if use_freq:
        mask |= _band_mask(batch, n_mels, freq_mask_param, num_freq_masks)[:, :, None]
    if use_time:
        mask |= _band_mask(batch, frames, time_mask_param, num_time_masks, valid_frames)[:, None, :]
    return features.masked_fill(mask.to(features.device), 0)
