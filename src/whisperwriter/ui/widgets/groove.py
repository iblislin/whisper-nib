# Copyright 2026 Iblis Lin <iblis@apache.org>
# SPDX-License-Identifier: Apache-2.0
"""
A groove carved into a surface and lit from above: the logo's engraving (assets/logo/README.md,
"The engraving"; make_logo.py, icons._logo_image) drawn for a bar, at device-pixel resolution
(0.3.0 #60, the floating label's progress bar).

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

from PySide6.QtCore import QRect, QRectF, Qt
from PySide6.QtGui import QColor, QImage, QPainter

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


def _mask(width, height, total, radius, dy):
    """The groove's alpha mask (a rounded bar `height` tall, `dy` pixels down) in a picture
    `total` tall."""
    image = _blank(width, total)
    painter = QPainter(image)
    painter.setRenderHint(QPainter.Antialiasing, True)
    painter.setPen(Qt.NoPen)
    painter.setBrush(Qt.black)
    painter.drawRoundedRect(QRectF(0, dy, width, height), radius, radius)
    painter.end()
    return image


def _tint(mask, colour):
    out = QImage(mask)
    painter = QPainter(out)
    painter.setCompositionMode(QPainter.CompositionMode_SourceIn)
    painter.fillRect(out.rect(), QColor(colour))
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
    mask = _mask(width, height, total, radius, 0)
    shifted = _mask(width, height, total, radius, depth)
    wall_layer = _tint(mask, wall)
    painter = QPainter(wall_layer)
    painter.setCompositionMode(QPainter.CompositionMode_DestinationOut)
    painter.drawImage(0, 0, shifted)            # what is left of M is M and not S
    painter.end()
    out = _blank(width, total)
    painter = QPainter(out)
    painter.drawImage(0, 0, _tint(shifted, rim))
    if fill < width:
        painter.setClipRect(QRect(fill, 0, width - fill, total))
        painter.drawImage(0, 0, _tint(mask, track_ink))
    if fill > 0:
        painter.setClipRect(QRect(0, 0, fill, total))
        painter.drawImage(0, 0, _tint(mask, floor))
        painter.drawImage(0, 0, wall_layer)
    painter.end()
    return out
