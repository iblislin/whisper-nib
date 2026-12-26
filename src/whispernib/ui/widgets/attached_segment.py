# Copyright 2026 Iblis Lin <iblis@apache.org>
# SPDX-License-Identifier: Apache-2.0
"""
`AttachedSegment`: `ui bottom attached segment` over fomantic-qt's `Segment` (#16, Task Z, #207).

A container whose top edge joins the `top attached` element above it (a `ButtonGroup(attached=
'top')`), so a choice and the settings that belong to it read as one block (0.2.1 #59). The box,
its border, its bottom corners and its padding are fomantic-qt's; `flush=True` makes the
widget the box (but for the 2 px its shadow needs), so it sits as wide as the group above it.
The contents go into `content_layout`.

The shadow of a tall segment is that of a short one (#328). fomantic-qt blurs the shadow of the
whole box again for each new size: 60 to 90 ms for the 1000 x 2200 px of the model settings, on
each frame of a group that slides in the model list. All that shows of it is the line under the
box (`flush` cuts the sides off), and that line does not depend on the height.

fomantic-qt 0.21.0 blurs a small box only and repeats its edges, but it still builds an image of the
whole box for each new size, and while the window is resized by hand each new WIDTH is a new size:
one for each segment and step (40 in 20 steps with the two nested segments of the model page).
Paint of a new width, 1000 px wide and 2200 px high: 4.2 to 4.6 ms with this workaround, 5.8 to
6.3 ms without (no difference at 600 px high), on a fast computer. So it stays. A slide in the model
list does not need it any more: it paints the page 3 times, in about 1 ms more with it.

Remove it with the pin of a release whose outer shadow does not cost such an image.
"""
from dataclasses import replace

from fomantic_qt.segment import Segment
from PySide6.QtCore import QRectF, Qt
from PySide6.QtGui import QColor

# the height of the box whose shadow a taller one takes, in the segment's own bottom margins
# (shadow, border and padding): more than the blur and the round corners reach
SHORT_MARGINS = 4


class AttachedSegment(Segment):
    """A bottom attached segment that takes the width its layout gives; put its contents into
    `content_layout`."""

    # what paintEvent draws now: 'shadow', 'box', or None for both. Of the class, because the library's
    # constructor asks for the style already (since 0.24.0)
    _only = None

    def __init__(self, parent=None, spacing=None):
        super().__init__(width=None, attached='bottom', follows_attached=True, flush=True,
                         parent=parent)
        if spacing is not None:
            self.content_layout.setSpacing(spacing)

    def _short_height(self):
        return SHORT_MARGINS * self.content_layout.contentsMargins().bottom()

    def box_rect(self):
        rect = super().box_rect()
        if self._only == 'shadow':      # the lowest part of the box
            height = self._short_height()
            return QRectF(rect.x(), rect.bottom() - height, rect.width(), height)
        return rect

    def style_now(self):
        style = super().style_now()
        if self._only is None:
            return style
        if self._only == 'box':
            box = replace(style.box, shadows=())
        else:
            box = replace(style.box, background=QColor(Qt.GlobalColor.transparent),
                          border_width=(0.0,) * 4)
        return replace(style, box=box)

    def paintEvent(self, event):  # noqa: N802
        if self.height() <= 2 * self._short_height():
            super().paintEvent(event)
            return
        try:
            for self._only in ('shadow', 'box'):    # the box covers the short one's upper edge
                super().paintEvent(event)
        finally:
            self._only = None
