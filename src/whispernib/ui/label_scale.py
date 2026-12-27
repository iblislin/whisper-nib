# Copyright 2026 Iblis Lin <iblis@apache.org>
# SPDX-License-Identifier: Apache-2.0
"""
How large the floating label is on its screen (#253, #487): one factor on the label's font size,
the screen's factor times the user's (`misc.status_size`, in percent).

The label was made for a 2560x1440 screen at 100 %, and at a fixed size it takes twice that share
of a small laptop's screen. The screen's factor is its height in logical px over 1440, so the label
keeps its share of every 16:9 screen. It is the height of the WHOLE screen: a taskbar that comes and
goes does not change the size.

Two limits, both of the SCREEN's factor alone, so that neither cancels what the user asked for:

- LABEL_SCALE_MIN: below it the text would be smaller than the rest of the program's;
- a screen turned upright counts by its width, its short side. By its height the label would
  grow to almost two thirds of the width of a 1080x1920 screen. No landscape screen is affected.

The smallest a label can get is LABEL_SCALE_MIN x SIZE_MIN = 0.35: a 9 pt text, which is still
read (it is the size of Windows' own interface text).
"""
from whispernib.ui.tokens import LABEL_SCALE_MIN, LABEL_SCALE_REFERENCE_PX

SIZE_MIN, SIZE_MAX, SIZE_DEFAULT = 70, 200, 100     # of misc.status_size, percent


def size_percent(value):
    """`value` as the user's size in percent; SIZE_DEFAULT for anything that is no number in range."""
    if isinstance(value, bool) or not isinstance(value, (int, float)) or not SIZE_MIN <= value <= SIZE_MAX:
        return SIZE_DEFAULT
    return value


def label_scale(geometry, percent=SIZE_DEFAULT):
    """The factor for a screen whose full `geometry()` (logical px) is `geometry`, for a user who
    wants the label at `percent` of its usual size."""
    height = min(geometry.height(), geometry.width())
    return max(LABEL_SCALE_MIN, height / LABEL_SCALE_REFERENCE_PX) * size_percent(percent) / 100
