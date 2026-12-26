# Copyright 2026 Iblis Lin <iblis@apache.org>
# SPDX-License-Identifier: Apache-2.0
"""
The fault of #328, put back into a probe: each new size of a box blurs its whole outer shadow, as
fomantic-qt did up to 0.20.1. Since 0.21.0 the library blurs a small box only and repeats its edges,
so to take the mode segment's workaround away is not enough to plant the fault.
"""
from fomantic_qt import _box
from whisperwriter.ui.widgets import attached_segment


def put_back():
    """Blur whole boxes from now on; what is returned undoes it."""
    stretched, margins, blurred = _box.outer_shadow, attached_segment.SHORT_MARGINS, {}

    def whole(w, h, radius, shadow):
        if w < 0 or h < 0:
            return stretched(w, h, radius, shadow)
        key = (w, h, radius, shadow.css())
        if key not in blurred:      # a size that was painted before was not blurred again
            blurred[key] = _box.outer_shadow_full(w, h, radius, shadow), _box.shadow_pad(shadow)
        return blurred[key]

    def undo():
        _box.outer_shadow, attached_segment.SHORT_MARGINS = stretched, margins

    _box.outer_shadow = whole
    attached_segment.SHORT_MARGINS = 10 ** 6      # no segment is tall enough for the workaround
    return undo
