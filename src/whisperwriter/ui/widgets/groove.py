# Copyright 2026 Iblis Lin <iblis@apache.org>
# SPDX-License-Identifier: Apache-2.0
"""
A groove carved into a surface and lit from above: the logo's engraving (assets/logo/README.md,
"The engraving"; make_logo.py, icons._logo_image) drawn for a bar, at device-pixel resolution
(0.3.0 #60, the floating label's progress bar), or for a ring (#297, the round label's).

With M the groove's mask (a rounded bar) and S the same mask shifted DOWN by d = a quarter of the
groove's height (DEPTH_FRACTION, rounded up), the engraving is three layers over the surface:

    rim    S                 white      drawn first; what shows below the groove is S and not M
    floor  M                 the filled part's colour
    wall   M and not S       the upper inner wall: the groove's top d rows

so a vertical line through the groove reads, top to bottom: wall (d), floor (height - d) and rim
(d). The unfilled part of the bar is the same groove in ONE engraved grey (the label's own
ink over the label, as the Transcribing logo glyph is): the rim under the grey, no wall. The two
parts meet at a vertical cut.

Everything is composited in the pixels it is asked for (the sizes are device pixels, whole numbers;
the depth is a whole number too) so that every row is one layer's colour and nothing is resampled:
the picture is crisp at device pixel ratios 1.0, 1.5 and 2.0. Only the rounded ends are
antialiased. Pinned by tests/test_groove.py.
"""
import math
from fractions import Fraction

from PySide6.QtCore import QPointF, QRect, QRectF, Qt
from PySide6.QtGui import QColor, QImage, QPainter, QPen

# The groove's depth as a share of its height, rounded up to whole device pixels (#225). It was
# one half (0.3.0 #60); a Fraction keeps the rounding exact.
DEPTH_FRACTION = Fraction(1, 4)


def depth_for(height):
    """How far the light shifts the groove: DEPTH_FRACTION of its height, rounded up, and at
    least one pixel."""
    return max(1, math.ceil(height * DEPTH_FRACTION))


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


def _masks(width, height, depth, draw):
    """(M, S): the shape that `draw(painter)` draws in black, and the same moved down by `depth`."""
    pair = []
    for dy in (0, depth):
        image = _blank(width, height)
        painter = QPainter(image)
        painter.setRenderHint(QPainter.Antialiasing, True)
        painter.translate(0, dy)
        draw(painter)
        painter.end()
        pair.append(image)
    return pair


def _engraving(mask, shifted, floor, wall, rim):
    """The three layers over each other; `wall` None for a part without one."""
    out = _tint(shifted, rim)
    painter = QPainter(out)
    painter.drawImage(0, 0, _tint(mask, floor))
    if wall is not None:
        shade = _tint(mask, wall)
        cut = QPainter(shade)
        cut.setCompositionMode(QPainter.CompositionMode_DestinationOut)
        cut.drawImage(0, 0, shifted)            # what is left of M is M and not S
        cut.end()
        painter.drawImage(0, 0, shade)
    painter.end()
    return out


def groove_image(width, height, radius, fill, floor, wall, rim, track_ink, depth=None):
    """The engraved bar as a QImage `width` x (`height` + depth) device pixels: the groove at the
    top, its rim below it.

    `fill` is how many pixels from the left are the filled part (floor and wall); the rest is
    the track (`track_ink`); both have the rim. `radius` rounds the ends (at most height / 2).
    Colours are anything QColor takes. `depth` defaults to depth_for(height)."""
    depth = depth_for(height) if depth is None else depth
    total = height + depth
    radius = min(radius, height / 2)
    fill = max(0, min(width, int(fill)))

    def bar(painter):
        painter.setPen(Qt.NoPen)
        painter.setBrush(Qt.black)
        painter.drawRoundedRect(QRectF(0, 0, width, height), radius, radius)

    masks = _masks(width, total, depth, bar)
    out = _blank(width, total)
    painter = QPainter(out)
    for left, wide, colour, shade in ((fill, width - fill, track_ink, None), (0, fill, floor, wall)):
        if wide > 0:
            painter.setClipRect(QRect(left, 0, wide, total))
            painter.drawImage(0, 0, _engraving(*masks, colour, shade, rim))
    painter.end()
    return out


def ring_groove_image(size, radius, width, floor, wall, rim):
    """An engraved ring as a QImage of `size` x `size` device pixels, the ring in the middle: a line
    `width` wide along a circle of `radius`. The same light: the wall in shade is the outer edge of
    the upper half and the inner edge of the lower one, and the rim lies across from it. `wall` None:
    a track."""
    def ring(painter):
        painter.setBrush(Qt.NoBrush)
        painter.setPen(QPen(Qt.black, width))
        painter.drawEllipse(QPointF(size / 2, size / 2), radius, radius)

    return _engraving(*_masks(size, size, depth_for(width), ring), floor, wall, rim)
