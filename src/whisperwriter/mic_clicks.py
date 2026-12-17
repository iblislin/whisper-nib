# Copyright 2026 Iblis Lin <iblis@apache.org>
# SPDX-License-Identifier: Apache-2.0
"""
Is there a regular train of short clicks in a take? (#150)

A USB microphone can start to put clicks into every recording at a strictly constant rate (seen:
10.69 per second, reaching up to 7 kHz, for six days until the microphone was plugged in again).
Nobody notices, because the recordings are not listened to. `analyse()` looks for it in one take:

1. The take is cut into 8 ms windows every 2 ms; the energy of each window between 4.5 and 7.2 kHz
   is the "click band" (speech has little there, and a click is broadband).
2. A click is a window whose band energy stands more than 4 dB above the running median of the
   31 windows around it; the excess (capped at 8 dB) is the click signal `d`.
3. A train at a constant rate has a harmonic spectrum. The spectrum of `d` is searched for a
   rate between 5 and 25 per second whose first five harmonics all stand above the background
   (the median of the spectrum between 3 and 120 Hz); the mean of those five ratios (each capped
   at 60) is the score.

A take is noisy when its score is above `NOISY_SCORE`, at any rate. Steady hum, irregular noise,
speech and typing give low scores; this was measured on 11,800 real recordings (10,682 clean:
6 single false hits and never three in a row; 1,151 with the noise: 1,138 found). One microphone
only, so the limits are those of that one.

Pure: numpy only, no Qt, no file access. The input is a 1-D int16 array and its sample rate. About
10 ms of CPU for a usual take.
"""
from typing import NamedTuple

import numpy as np

# A take shorter than this is "not checked": too few clicks to tell a train from chance.
MIN_SECONDS = 2.5
# Only the first part of a long take is looked at.
MAX_SECONDS = 40.0
# The click band, in Hz.
BAND_LOW_HZ = 4500.0
BAND_HIGH_HZ = 7200.0
# The rate range searched, in clicks per second, and the harmonics of a rate that are summed.
RATE_LOW_HZ = 5.0
RATE_HIGH_HZ = 25.0
HARMONICS = (1, 2, 3, 4, 5)
# A take is noisy when its score is above this.
NOISY_SCORE = 25.0

_HOPS_PER_SECOND = 500            # a 2 ms hop; the window is four hops (8 ms)
_MEDIAN_WINDOWS = 31              # the running median spans about 62 ms
_CLICK_THRESHOLD_DB = 4.0         # a window this far over the median starts to count as a click
_CLICK_CAP_DB = 8.0               # and counts for at most this much
_FFT_SIZE = 256                   # of one window
_HARMONIC_RATIO_CAP = 60.0        # one harmonic stands for at most this many times the background
_BACKGROUND_LOW_HZ = 3.0
_BACKGROUND_HIGH_HZ = 120.0
_RATE_STEP_HZ = 0.01


class ClickReport(NamedTuple):
    """What `analyse` found in one take."""
    score: float        # the harmonic score: above NOISY_SCORE is noisy
    rate_hz: float      # the click rate the score belongs to, per second
    height_db: float    # the median height of the clicks over the running median, in dB
    seconds: float      # the take's whole length (only the first MAX_SECONDS were looked at)

    @property
    def noisy(self):
        return self.score > NOISY_SCORE


def analyse(samples, sample_rate):
    """The `ClickReport` of a take (1-D int16 samples at `sample_rate` Hz), or None when the take
    is not checked: shorter than MIN_SECONDS. Only the first MAX_SECONDS are looked at. The array
    is not changed. Silence gives score 0."""
    count = len(samples)
    if count < MIN_SECONDS * sample_rate:
        return None
    x = np.asarray(samples[:int(MAX_SECONDS * sample_rate)], dtype=np.int16).astype(np.float32) / 32768

    hop = sample_rate // _HOPS_PER_SECOND
    window = 4 * hop
    frames = np.lib.stride_tricks.sliding_window_view(x, window)[::hop] * np.hanning(window)
    power = np.abs(np.fft.rfft(frames, _FFT_SIZE, axis=1)) ** 2
    freqs = np.fft.rfftfreq(_FFT_SIZE, 1 / sample_rate)
    band = (freqs >= BAND_LOW_HZ) & (freqs < BAND_HIGH_HZ)
    energy = 10 * np.log10(power[:, band].sum(1) + 1e-9)

    padded = np.pad(energy, _MEDIAN_WINDOWS // 2, mode='edge')
    median = np.median(np.lib.stride_tricks.sliding_window_view(padded, _MEDIAN_WINDOWS), 1)
    clicks = np.clip(energy - median - _CLICK_THRESHOLD_DB, 0, _CLICK_CAP_DB)
    length = len(clicks)
    centred = clicks - clicks.mean()

    padded_size = 1 << (int(np.ceil(np.log2(length))) + 2)
    spectrum = np.abs(np.fft.rfft(centred * np.hanning(length), padded_size)) ** 2
    spectrum_hz = np.fft.rfftfreq(padded_size, hop / sample_rate)
    background = np.median(spectrum[(spectrum_hz > _BACKGROUND_LOW_HZ)
                                    & (spectrum_hz < _BACKGROUND_HIGH_HZ)]) + 1e-9

    rates = np.arange(RATE_LOW_HZ, RATE_HIGH_HZ, _RATE_STEP_HZ)
    harmonic_scores = np.mean(
        [np.minimum(np.interp(k * rates, spectrum_hz, spectrum) / background, _HARMONIC_RATIO_CAP)
         for k in HARMONICS], 0)
    best = int(harmonic_scores.argmax())

    is_peak = ((clicks > 0) & (clicks >= np.r_[0, clicks[:-1]]) & (clicks > np.r_[clicks[1:], 0]))
    height = float(np.median((energy - median)[is_peak])) if is_peak.any() else 0.0
    return ClickReport(float(harmonic_scores[best]), float(rates[best]), height, count / sample_rate)
