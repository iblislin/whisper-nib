# Copyright 2026 Iblis Lin <iblis@apache.org>
# SPDX-License-Identifier: Apache-2.0
"""
The bars of the status label's spectrum (#255): how loud each of 26 bands of the voice is right now.

`BandMeter.feed(frame)` takes one 30 ms frame of the recording and returns BANDS heights, 0..1, low
sounds first. The recorders call it on their own thread, never in the audio callback, and only when
the label shows a spectrum (`wants_bands`). The heights go to the label and nowhere else: the shape of
a voice's spectrum says something about what was said, so they are never logged or stored.

- The bands are even on the mel scale from 80 Hz to 8 kHz, as the ear hears them.
- The high sounds of speech are much weaker than the low ones: TILT_DB lifts each octave above
  TILT_FROM_HZ, or an s would not be seen.
- A height is how far the band lies above RANGE_DB below the loudest band of the last while, so a
  quiet microphone fills the bars too. The loudest falls slowly, and not below QUIETEST_DB: the hiss
  of an empty room stays low.
"""
import numpy as np

from whisperwriter.ui.label_style import SPECTRUM_BANDS as BANDS

LOW_HZ, HIGH_HZ = 80.0, 8000.0
SAMPLE_RATE = 16000
WINDOW = 1024                   # 64 ms: two frames, so the lowest bands are told apart
TILT_DB = 4.0
TILT_FROM_HZ = 500.0
RANGE_DB = 36.0
QUIETEST_DB = -46.0            # of full scale
FALL_DB = 0.03                  # per frame: one decibel a second


def _mel(hz):
    return 2595.0 * np.log10(1.0 + hz / 700.0)


def _filters():
    """(BANDS x bins) triangles that each add up to 1, evenly spaced on the mel scale."""
    edges = np.linspace(_mel(LOW_HZ), _mel(HIGH_HZ), BANDS + 2)
    bins = _mel(np.fft.rfftfreq(WINDOW, 1.0 / SAMPLE_RATE))
    low, middle, high = edges[:-2, None], edges[1:-1, None], edges[2:, None]
    triangles = np.clip(np.minimum((bins - low) / (middle - low), (high - bins) / (high - middle)),
                        0.0, None)
    return triangles / np.maximum(triangles.sum(axis=1, keepdims=True), 1e-9)


def _tilt():
    middles = np.linspace(_mel(LOW_HZ), _mel(HIGH_HZ), BANDS + 2)[1:-1]
    hz = 700.0 * (10.0 ** (middles / 2595.0) - 1.0)
    return TILT_DB * np.log2(np.maximum(hz, TILT_FROM_HZ) / TILT_FROM_HZ)


class BandMeter:
    def __init__(self):
        self._samples = np.zeros(WINDOW, dtype=np.float32)
        self._shape = np.hanning(WINDOW).astype(np.float32)
        self._full_scale = float(self._shape.sum()) / 2.0       # of a sine at full scale
        self._filters = _filters().astype(np.float32)
        self._tilt = _tilt()
        self._top = QUIETEST_DB

    def feed(self, frame):
        """The heights after one more frame (int16 samples), a tuple of floats."""
        fresh = np.asarray(frame, dtype=np.float32)[-WINDOW:] / 32768.0
        self._samples = np.concatenate((self._samples[len(fresh):], fresh))
        power = np.abs(np.fft.rfft(self._samples * self._shape) / self._full_scale) ** 2
        loud = 10.0 * np.log10(self._filters @ power + 1e-12) + self._tilt
        self._top = max(self._top - FALL_DB, float(loud.max()), QUIETEST_DB)
        return tuple(np.clip((loud - self._top) / RANGE_DB + 1.0, 0.0, 1.0).tolist())
