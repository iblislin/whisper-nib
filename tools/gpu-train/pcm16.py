#!/usr/bin/env python3
# Copyright 2026 Iblis Lin <iblis@apache.org>
# SPDX-License-Identifier: Apache-2.0
"""16-bit samples of any sound file soundfile reads, for the training scripts.

`soundfile.read(path, dtype="int16")` does not scale a float or double file: a sample of 0.5
becomes 0, so the whole clip comes out silent. Here such a file is read as float and scaled as the
app does it (src/whisperwriter/audio_clip.py): times 32768, rounded to the nearest integer (ties to
even), clipped to -32768 ... 32767. Every other file is read exactly as soundfile gives it.

A copy of these lines is in tools/decontam_check.py, which runs alone on the training computer;
tests/test_float_clips.py holds the two to the same result. numpy and soundfile only.
"""

FLOAT_SUBTYPES = ("FLOAT", "DOUBLE")


def from_float(data):
    """Float samples (full scale 1.0) as int16: scaled, rounded, clipped, never wrapped."""
    import numpy as np
    return np.clip(np.rint(data * 32768.0), -32768, 32767).astype(np.int16)


def read_pcm16(source, always_2d=False, mix=False):
    """(int16 samples, rate) of `source`, a path or a file object.

    `mix`: the mean of the channels as one channel. A float file is averaged as float, before the
    conversion to 16 bit; an integer file as its 16-bit samples, truncated towards zero.
    Raises what soundfile raises (RuntimeError, OSError).
    """
    import soundfile as sf
    with sf.SoundFile(source) as f:
        rate = f.samplerate
        if f.subtype in FLOAT_SUBTYPES:
            data = f.read(dtype="float64", always_2d=always_2d)
            if mix and data.ndim > 1:
                data = data.mean(axis=1)
            return from_float(data), rate
        data = f.read(dtype="int16", always_2d=always_2d)
    if mix and data.ndim > 1:
        data = data.mean(axis=1).astype("int16")
    return data, rate


def is_silent(data):
    """Whether every sample is 0 (or there is none)."""
    return not data.any()
