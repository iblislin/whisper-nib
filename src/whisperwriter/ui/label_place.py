# Copyright 2026 Iblis Lin <iblis@apache.org>
# SPDX-License-Identifier: Apache-2.0
"""
The calculations of where the floating label and the preview box beside it stand and how large the
box may get (#254). No widget and no configuration.
"""


def box_limit(width, percent, margin):
    """How wide the preview box may get, in px: `percent` of `width` (the screen's available area)
    less the margin on both sides."""
    return max(1, round(width * percent / 100) - 2 * margin)
