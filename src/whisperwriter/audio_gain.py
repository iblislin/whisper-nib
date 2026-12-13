# Copyright 2026 Iblis Lin <iblis@apache.org>
# SPDX-License-Identifier: Apache-2.0
"""
Peak normalisation of a take before it is transcribed (#83).

The whole clip is multiplied by ONE constant gain so that its loudest sample sits at -1 dBFS.
This is neither compression nor per-frame automatic gain control: the shape of the waveform is
untouched, only its level moves. Whisper's log-mel features carry an absolute offset, so the
overall level shifts the model's input; a take recorded quietly is read better when brought up
(the maintainer's 50-take evaluation, #83).

Two guards keep it harmless:
- the gain never exceeds MAX_GAIN_DB, so a near-silent take (a room's noise floor) is not blown
  up into something that looks like speech;
- an all-zero take, or one shorter than MIN_SAMPLES, is returned as it came.

Only what is sent to the engine goes through here; the WAV saved in recordings/ keeps the
original audio (transcription.transcribe saves before any engine function runs).
"""
import numpy as np

from whisperwriter.config_models import SAMPLE_RATE

TARGET_DBFS = -1.0
MAX_GAIN_DB = 30.0
MIN_SAMPLES = SAMPLE_RATE // 10        # 100 ms, the default minimum recording length

INT16_MAX = 32767
INT16_MIN = -32768


def peak_normalise(audio_data):
    """The int16 samples scaled by one constant gain so the peak is TARGET_DBFS.

    A new array; `audio_data` is never changed. The input itself is returned for nothing (None),
    an all-zero or a very short take. The gain is capped at MAX_GAIN_DB, and the result is clipped to the
    int16 range (a peak of -32768 is measured as 32768, not wrapped).
    """
    if audio_data is None or len(audio_data) < MIN_SAMPLES:
        return audio_data
    peak = int(np.abs(audio_data.astype(np.int32)).max())
    if peak == 0:
        return audio_data
    gain = min(INT16_MAX * 10 ** (TARGET_DBFS / 20) / peak, 10 ** (MAX_GAIN_DB / 20))
    scaled = np.rint(audio_data.astype(np.float64) * gain)
    return np.clip(scaled, INT16_MIN, INT16_MAX).astype(np.int16)
