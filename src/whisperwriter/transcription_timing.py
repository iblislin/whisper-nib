# Copyright 2026 Iblis Lin <iblis@apache.org>
# SPDX-License-Identifier: Apache-2.0
"""
The status page's 「最近一次轉寫」 per 30 s window (0.2.1 #8, docs/rc8-plan.md).

Whisper encodes every 30 s window in full: a recording shorter than 30 s is padded to one
window, so "seconds per second of audio" would call a 2 s clip fifteen times slower than a 30 s
one although both cost one encoder pass. The comparable figure across recording lengths,
engines and devices is the decode time of ONE started window, which is what this module
computes. Nothing here touches Qt.
"""
import math

WINDOW_S = 30.0


def window_count(audio_s):
    """How many 30 s windows a recording of `audio_s` seconds starts: 1 for anything up to 30 s
    (a 5 s clip counts as one), 2 from just above 30 s, and so on. None when the length is not
    a usable number (unknown, negative, NaN)."""
    if isinstance(audio_s, bool) or not isinstance(audio_s, (int, float)):
        return None
    if math.isnan(audio_s) or math.isinf(audio_s) or audio_s < 0:
        return None
    return max(1, math.ceil(audio_s / WINDOW_S))


def per_window(seconds, audio_s):
    """The decode time of one started window, or None when it cannot be told: no decode time,
    or no usable recording length."""
    windows = window_count(audio_s)
    if windows is None or isinstance(seconds, bool) or not isinstance(seconds, (int, float)):
        return None
    if math.isnan(seconds) or seconds < 0:
        return None
    return seconds / windows
