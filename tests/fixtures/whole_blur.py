# Copyright 2026 Iblis Lin <iblis@apache.org>
# SPDX-License-Identifier: Apache-2.0
"""
The fault of #328, put back into a probe: each new size of a box blurs its whole outer shadow, as
fomantic-qt did up to 0.20.1. Since 0.21.0 the library blurs a small box only, so to take the mode
segment's workaround away is not enough to plant the fault. Since 0.23.0 it paints from the parts of
that small image, so the fault goes in where painting takes the image: `_box._small_shadow`.
"""
from fomantic_qt import _box
from whisperwriter.ui.widgets import attached_segment


def put_back():
    """Blur whole boxes from now on; what is returned undoes it."""
    small, margins, blurred = _box._small_shadow, attached_segment.SHORT_MARGINS, {}

    def whole(w, h, radius, shadow):
        key = (w, h, radius, shadow.css())
        if key not in blurred:      # a size that was painted before was not blurred again
            blurred[key] = _box.outer_shadow_full(w, h, radius, shadow)
        return blurred[key], _box.shadow_pad(shadow), (w, h)

    def undo():
        _box._small_shadow, attached_segment.SHORT_MARGINS = small, margins

    _box._small_shadow = whole
    attached_segment.SHORT_MARGINS = 10 ** 6      # no segment is tall enough for the workaround
    return undo
