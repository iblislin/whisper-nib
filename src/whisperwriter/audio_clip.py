# Copyright 2026 Iblis Lin <iblis@apache.org>
# SPDX-License-Identifier: Apache-2.0
"""
Read a recording: the one place that turns a clip on disk into samples (#247).

A clip is a WAV or a FLAC, at any sample rate, mono or stereo. There are two ways to read it:

    read_original(path)   the samples as they were recorded (16-bit, the file's own rate and
                          channels): what a person listens to
    read_model(path)      16 kHz, mono, int16: what a speech model takes

Both take the whole clip or a range (`start_s`, `duration_s`). A range is a slice of the whole,
sample for sample, also after resampling. `info(path)` reads the header only. A 16 kHz mono 16-bit
clip, which is every recording made before #247, comes back from both exactly as it is stored: no
filter, no scaling.

`Resampler` is the conversion to 16 kHz, and also takes sound block by block while it is recorded.
It is a linear-phase FIR low-pass (Kaiser window), evaluated only at the output samples:

- flat (within 0.01 dB) up to 7.3 kHz, at least 95 dB down from 8 kHz up, so nothing above 8 kHz
  folds back into the speech;
- no delay: output sample k is the sound at k / 16000 seconds. Blockwise, the last
  `Resampler.latency_s` seconds arrive with the next block or with `finish()`;
- exact: the coefficients are integers (scaled by 2**30), so every sum of products is an integer
  below 2**53, which float64 holds without rounding. The result therefore does not depend on the
  block sizes, the machine or the BLAS library, and block by block equals the whole bit for bit.

Two channels become one by their mean. Needs numpy and soundfile only (libsndfile, already in every
build): no locked dependency of all builds resamples (libsndfile does not, PyAV is in the Linux
source install only, FFmpeg is a separate program), and this is little code compared with a new
native library in each package. No Qt, no configuration: a script may import it from a checkout.

tests/test_clip_readers.py lists every other place that opens a sound file, with the reason.
"""
import functools
import math
from typing import NamedTuple

import numpy as np
import soundfile as sf

MODEL_RATE = 16000
SUFFIXES = ('.wav', '.flac')        # what a recording's file name may end in

MIN_RATE, MAX_RATE = 4000, 384000
# The filter, relative to half of the lower one of the two rates (8 kHz for a normal clip).
PASS_EDGE = 0.9125                  # 7.3 kHz
STOP_DB = 100.0                     # the design value; tests/test_audio_clip.py measures it
_SCALE = 1 << 30                    # the integer that stands for a coefficient of 1.0
_NO_LENGTH = 1 << 60                # libsndfile's length of a FLAC whose writer never closed it
_READ_FRAMES = 1 << 18             # frames read at a time when resampling
_OUT_BLOCK = 512                    # output samples computed at a time (fits the CPU cache)


class ClipError(RuntimeError):
    """The file is missing, is not a sound file, or holds something that cannot be returned."""


class Info(NamedTuple):
    rate: int
    channels: int
    frames: int
    subtype: str            # libsndfile's name of the sample format, 'PCM_16' for a recording

    @property
    def duration(self):
        return self.frames / self.rate


class Original(NamedTuple):
    samples: np.ndarray     # int16, always (frames, channels)
    rate: int


def is_clip_name(name):
    """Whether a file name ends like a recording (WAV or FLAC, any case)."""
    return name.lower().endswith(SUFFIXES)


def _open(path):
    try:
        f = sf.SoundFile(path)
    except (sf.LibsndfileError, OSError, TypeError) as error:
        raise ClipError(f'cannot read {path}: {error}') from error
    if f.frames >= _NO_LENGTH:
        f.close()
        raise ClipError(f'cannot read {path}: its writing was never finished')
    return f


def _info_of(f):
    return Info(f.samplerate, f.channels, f.frames, f.subtype)


def info(path):
    """The `Info` of a clip, from its header. Raises ClipError."""
    with _open(path) as f:
        return _info_of(f)


def _span(rate, total, start_s, duration_s):
    """[first, last) in samples at `rate` for a range in seconds, inside 0..total."""
    if start_s < 0 or (duration_s is not None and duration_s < 0):
        raise ValueError('a range cannot be negative')
    first = min(total, int(start_s * rate))
    if duration_s is None:
        return first, total
    return first, min(total, first + int(round(duration_s * rate)))


def read_original(path, start_s=0.0, duration_s=None):
    """The clip as recorded: `Original(samples, rate)`, samples int16 of shape (frames, channels).

    Only a 16-bit file: anything else cannot be returned unchanged as int16, so it is a ClipError
    and not a silent conversion."""
    with _open(path) as f:
        if f.subtype != 'PCM_16':
            raise ClipError(f'cannot read {path}: {f.subtype} audio is not 16-bit')
        first, last = _span(f.samplerate, f.frames, start_s, duration_s)
        return Original(_read(f, path, first, last - first), f.samplerate)


def read_model(path, start_s=0.0, duration_s=None):
    """The clip as a model takes it: 16 kHz mono, a 1-D int16 array. Any sample format."""
    with _open(path) as f:
        rate, channels = f.samplerate, f.channels
        if rate == MODEL_RATE and channels == 1:
            first, last = _span(rate, f.frames, start_s, duration_s)
            return _read(f, path, first, last - first)[:, 0]
        first, last = _span(MODEL_RATE, output_length(f.frames, rate), start_s, duration_s)
        if first >= last:
            return np.zeros(0, dtype=np.int16)
        resampler = Resampler(rate, channels, first_output=first)
        at = resampler.first_input
        out, have = [], 0
        while have < last - first:
            count = min(_READ_FRAMES, f.frames - at)
            block = _read(f, path, at, count) if count > 0 else None
            if block is None or not len(block):     # the end (of a cut-off file: before the header's)
                out.append(resampler.finish())
                break
            out.append(resampler.push(block))
            have += len(out[-1])
            at += len(block)
        return np.concatenate(out)[:last - first]


def _read(f, path, first, count):
    """`count` frames of an open file from `first`, as int16 (frames, channels)."""
    try:
        f.seek(first)
        if f.subtype in ('FLOAT', 'DOUBLE'):    # libsndfile would not scale these to int16
            data = f.read(count, dtype='float64', always_2d=True)
            return np.clip(np.rint(data * 32768.0), -32768, 32767).astype(np.int16)
        return f.read(count, dtype='int16', always_2d=True)
    except (sf.LibsndfileError, OSError) as error:
        raise ClipError(f'cannot read {path}: {error}') from error


def to_model(samples, rate):
    """Samples in memory (int16, 1-D or (frames, channels)) as 16 kHz mono int16. Mono samples that
    are 16 kHz already are returned as they are."""
    samples = np.asarray(samples)
    channels = 1 if samples.ndim == 1 else samples.shape[1]
    if rate == MODEL_RATE and channels == 1:
        if samples.dtype != np.int16:
            raise ValueError('samples must be int16')
        return samples.reshape(-1)
    resampler = Resampler(rate, channels)
    return np.concatenate((resampler.push(samples), resampler.finish()))


# -- the resampler ------------------------------------------------------------------------------

def output_length(frames, rate):
    """How many 16 kHz samples cover `frames` frames at `rate`."""
    return -(-frames * MODEL_RATE // rate)


@functools.lru_cache(maxsize=8)
def _design(rate):
    """(up, down, half, table) of the conversion rate -> 16 kHz = rate * up / down.

    `table[phase]` holds the 2 * half integer coefficients (as float64) of an output sample that
    lies phase / up of an input sample after input sample n: they weigh the input samples
    n - half + 1 ... n + half. Every row adds up to exactly _SCALE, so a constant stays the same.
    """
    divisor = math.gcd(rate, MODEL_RATE)
    up, down = MODEL_RATE // divisor, rate // divisor
    nyquist = min(rate, MODEL_RATE) / 2 / rate      # in cycles per input sample
    width = (1 - PASS_EDGE) * nyquist
    cutoff = nyquist - width / 2                    # the middle of the transition band
    # Kaiser's formulas for the length and the shape of the window
    half = math.ceil((STOP_DB - 7.95) / (14.36 * width) / 2) + 1
    beta = 0.1102 * (STOP_DB - 8.7)
    taps = np.arange(1 - half, half + 1, dtype=np.float64)
    table = np.empty((up, 2 * half))
    for phase in range(up):
        distance = taps - phase / up
        window = np.i0(beta * np.sqrt(np.maximum(0.0, 1 - (distance / half) ** 2)))
        row = 2 * cutoff * np.sinc(2 * cutoff * distance) * window
        row = np.rint(row / row.sum() * _SCALE)
        row[half - 1 if phase * 2 <= up else half] += _SCALE - row.sum()
        table[phase] = row
    table.setflags(write=False)
    return up, down, half, table


class Resampler:
    """int16 sound at `rate` with `channels` channels -> 16 kHz mono int16, block by block.

    `push(block)` returns the output samples that are complete so far, `finish()` the rest; the
    sound before the start and after the end counts as silence. The pieces joined together are the
    same whatever the block sizes. A rate of 16 kHz only mixes the channels.

    `first_output` starts in the middle: the first sample returned is that one of the whole
    result, and the first frame pushed must then be frame `first_input` of the sound.
    """

    def __init__(self, rate, channels=1, first_output=0):
        if rate != int(rate) or not MIN_RATE <= rate <= MAX_RATE or channels < 1:
            raise ValueError(f'cannot resample {channels} channel(s) at {rate} Hz')
        self.rate, self.channels = int(rate), channels
        if self.rate == MODEL_RATE:
            self._up, self._down, self._table = 1, 1, None
            self._before = self._after = 0
        else:
            self._up, self._down, half, self._table = _design(self.rate)
            # an output sample after input frame n is made of the frames n - _before ... n + _after
            self._before, self._after = half - 1, half
        self._next = first_output                   # the next output sample to compute
        lowest = first_output * self._down // self._up - self._before
        self.first_input = max(0, lowest)
        # The input still needed, channels added up: _buffer[0] is frame _buffer_at of the sound.
        self._buffer_at = min(lowest, self.first_input)
        self._buffer = np.zeros(self.first_input - self._buffer_at)
        self._end = self.first_input                # frames known so far
        self._finished = False

    @property
    def latency_s(self):
        """How much sound after an output sample must have arrived before push() returns it."""
        return self._after / self.rate

    def push(self, block):
        if self._finished:
            raise ValueError('the resampler has finished')
        block = np.asarray(block)
        if block.dtype != np.int16:
            raise ValueError('samples must be int16')
        if block.ndim == 1:
            block = block[:, None]
        if block.ndim != 2 or block.shape[1] != self.channels:
            raise ValueError(f'expected {self.channels} channel(s), got shape {block.shape}')
        self._append(block.sum(axis=1, dtype=np.float64))
        self._end += len(block)
        # output k needs the frames up to floor(k * down / up) + _after
        return self._compute(-(-(self._end - self._after) * self._up // self._down))

    def finish(self):
        """The last output samples. The resampler takes nothing after this."""
        if self._finished:
            raise ValueError('the resampler has finished')
        self._finished = True
        self._append(np.zeros(self._after))
        return self._compute(output_length(self._end, self.rate))

    def _append(self, mixed):
        self._buffer = np.concatenate((self._buffer, mixed)) if len(self._buffer) else mixed

    def _compute(self, stop):
        """Output samples _next ... stop - 1; then forgets the input no later one needs."""
        if stop <= self._next:
            return np.zeros(0, dtype=np.int16)
        pieces = [self._window(at, min(stop, at + _OUT_BLOCK))
                  for at in range(self._next, stop, _OUT_BLOCK)]
        self._next = stop
        keep_from = stop * self._down // self._up - self._before
        drop = min(len(self._buffer), max(0, keep_from - self._buffer_at))
        self._buffer = self._buffer[drop:].copy()
        self._buffer_at += drop
        return np.concatenate(pieces)

    def _window(self, start, stop):
        if self._table is None:
            total = self._buffer[start - self._buffer_at:stop - self._buffer_at]
            scale = self.channels
        else:
            position = np.arange(start, stop, dtype=np.int64) * self._down
            frame, phase = position // self._up, position % self._up
            first = frame - self._before - self._buffer_at
            windows = np.lib.stride_tricks.sliding_window_view(self._buffer, self._table.shape[1])
            if self._up == 1:
                total = windows[first] @ self._table[0]
            else:
                total = np.einsum('ij,ij->i', windows[first], self._table[phase])
            scale = _SCALE * self.channels
        return np.clip(np.rint(total / scale), -32768, 32767).astype(np.int16)
