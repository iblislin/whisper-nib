# Copyright 2026 Iblis Lin <iblis@apache.org>
# SPDX-License-Identifier: Apache-2.0
"""
A groove carved into a surface and lit from above: the logo's engraving (assets/logo/README.md,
"The engraving"; make_logo.py, icons._logo_image) drawn for a bar, at device-pixel resolution
(0.3.0 #60, the floating label's progress bar), or for a ring (#297, the round label's).

With M the groove's mask (a rounded bar) and S the same mask moved DOWN by d = a quarter of the
groove's height (DEPTH_FRACTION, rounded up), the engraving is three layers over the surface:

    rim    S                 white      drawn first; what shows below the groove is S and not M
    floor  M                 the part's colour
    wall   M and not S       the upper inner wall

S is soft (#297, soft_shade.py): the wall is whole for half of d and has faded into the floor after one
and a half, and so does the rim into the surface below. Where d is one pixel both are hard, there is no
room for a fade. The filled part and the empty track are the same groove in two colours; they meet at
a vertical cut.

Everything is composited in the pixels it is asked for (the sizes are device pixels, whole numbers)
and nothing is resampled, so the groove's own edges are crisp at any device pixel ratio: only its shade
and its rim fade, a row at a time, and only the rounded ends are antialiased. Pinned by
tests/test_groove.py.
"""
import math
from fractions import Fraction
from functools import lru_cache

from PySide6.QtCore import QPointF, QRectF, Qt
from PySide6.QtGui import QColor, QImage, QPainter, QPen

from whisperwriter.ui.widgets import soft_shade

# The groove's depth as a share of its height, rounded up to whole device pixels (#225). It was
# one half (0.3.0 #60); a Fraction keeps the rounding exact.
DEPTH_FRACTION = Fraction(1, 4)


def depth_for(height):
    """How far the light shifts the groove: DEPTH_FRACTION of its height, rounded up, and at
    least one pixel."""
    return max(1, math.ceil(height * DEPTH_FRACTION))


def extent_for(height):
    """How many device pixels the groove and its rim take."""
    return height + soft_shade.reach(depth_for(height))


def _blank(width, height):
    image = QImage(width, height, QImage.Format_ARGB32_Premultiplied)
    image.fill(Qt.transparent)
    return image


def _tint(mask, colour):
    out = QImage(mask)
    painter = QPainter(out)
    painter.setCompositionMode(QPainter.CompositionMode_SourceIn)
    painter.fillRect(out.rect(), QColor(colour))
    painter.end()
    return out


def _engraving(width, height, depth, draw, floor, wall, rim):
    """The layers over each other, for the shape that `draw(painter)` draws in black at the top of a
    picture of `width` x `height`."""
    def mask(way=0.0):
        image = _blank(width, height)
        painter = QPainter(image)
        painter.setRenderHint(QPainter.Antialiasing, True)
        painter.translate(0, way)
        draw(painter)
        painter.end()
        return image

    shape = mask()
    shifted = soft_shade.faded(mask, depth) if depth >= soft_shade.SOFT_FROM else mask(depth)
    shade = _tint(shape, wall)
    painter = QPainter(shade)
    painter.setCompositionMode(QPainter.CompositionMode_DestinationOut)
    painter.drawImage(0, 0, shifted)            # what is left of M is M and not S
    painter.end()
    out = _tint(shifted, rim)
    painter = QPainter(out)
    painter.drawImage(0, 0, _tint(shape, floor))
    painter.drawImage(0, 0, shade)
    painter.end()
    return out


@lru_cache(maxsize=8)
def _bar(width, height, radius, depth, floor, wall, rim):
    """A whole bar in one colour (QRgb values). Kept: while the fill moves only its cut does."""
    def bar(painter):
        painter.setPen(Qt.NoPen)
        painter.setBrush(Qt.black)
        painter.drawRoundedRect(QRectF(0, 0, width, height), radius, radius)

    return _engraving(width, height + soft_shade.reach(depth), depth, bar,
                      *(QColor.fromRgba(c) for c in (floor, wall, rim)))


def groove_image(width, height, radius, fill, filled, track, rim, depth=None):
    """The engraved bar as a QImage of device pixels, `width` x (`height` + the reach of its rim): the
    groove at the top, its rim below it.

    `fill` is how many pixels from the left are the filled part; `filled` and `track` are the (floor,
    wall) of that part and of the rest. `radius` rounds the ends (at most height / 2). Colours are
    anything QColor takes. `depth` defaults to depth_for(height)."""
    depth = depth_for(height) if depth is None else depth
    fill = max(0, min(width, int(fill)))
    out = _blank(width, height + soft_shade.reach(depth))
    painter = QPainter(out)
    for left, wide, tones in ((fill, width - fill, track), (0, fill, filled)):
        if wide > 0:
            whole = _bar(width, height, min(radius, height / 2), depth,
                         *(QColor(c).rgba() for c in (*tones, rim)))
            painter.drawImage(left, 0, whole, left, 0, wide, -1)
    painter.end()
    return out


def ring_groove_image(size, radius, width, floor, wall, rim):
    """An engraved ring as a QImage of `size` x `size` device pixels, the ring in the middle: a line
    `width` wide along a circle of `radius`. The same light: the wall in shade is the outer edge of
    the upper half and the inner edge of the lower one, and the rim lies across from it."""
    def ring(painter):
        painter.setBrush(Qt.NoBrush)
        painter.setPen(QPen(Qt.black, width))
        painter.drawEllipse(QPointF(size / 2, size / 2), radius, radius)

    return _engraving(size, size, depth_for(width), ring, floor, wall, rim)
