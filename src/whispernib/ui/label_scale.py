# Copyright 2026 Iblis Lin <iblis@apache.org>
# SPDX-License-Identifier: Apache-2.0
"""
How large the floating label is on its screen (#253): one factor on the label's font size.

The label was made for a 2560x1440 screen at 100 %, and at a fixed size it takes twice that share
of a small laptop's screen. The factor is the screen's height in logical px over 1440, so the label
keeps its share of every 16:9 screen. It is the height of the WHOLE screen: a taskbar that comes and
goes does not change the size. A user's own factor (a size setting) belongs here, multiplied in
before the lower limit.

Two limits:

- LABEL_SCALE_MIN: below it the text would be smaller than the rest of the program's;
- a screen turned upright counts by its width, its short side. By its height the label would
  grow to almost two thirds of the width of a 1080x1920 screen. No landscape screen is affected.
"""
from whisperwriter.ui.tokens import LABEL_SCALE_MIN, LABEL_SCALE_REFERENCE_PX


def label_scale(geometry):
    """The factor for a screen whose full `geometry()` (logical px) is `geometry`."""
    height = min(geometry.height(), geometry.width())
    return max(LABEL_SCALE_MIN, height / LABEL_SCALE_REFERENCE_PX)
