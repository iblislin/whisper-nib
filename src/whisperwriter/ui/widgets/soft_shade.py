# Copyright 2026 Iblis Lin <iblis@apache.org>
# SPDX-License-Identifier: Apache-2.0
"""
The one recipe for the shade and the lit rim of what the program engraves (the maintainer's rule,
.claude/rules/ui-design.md "Shadows fade"): full strength for half the depth, then a straight fade
over one depth. It is the mean of the hard engraving over shifts from 0.5 to 1.5 of its depth (#273).

With M the engraved shape and S the mean of M moved away from the light, the wall in shade is M
without S and the lit rim is S outside M. M itself is drawn once, unmoved, so its edge stays crisp.

Used by the program's logo (icons._logo_image), the status label's logos (icons.letterpress_image,
icons.round_engraved_logo_pixmap) and its grooves (groove.py).
"""
import math

from PySide6.QtCore import Qt
from PySide6.QtGui import QColor, QImage, QPainter

SOFT_START = 0.5
SOFT_LENGTH = 1.0
# Five steps look like 48 at the sizes of an icon (tests/test_logo_light.py), and a fifth of 255 is a
# whole number, so the layers add up to full strength in 8 bits.
SOFT_STEPS = 5
# A depth of one device pixel has no room for a fade: it would leave no row at full strength, only a
# blur. From two on the first row is whole and two more fade.
SOFT_FROM = 2


def reach(depth):
    """How many whole device pixels the shade of an engraving `depth` deep takes."""
    return math.ceil(depth * (SOFT_START + SOFT_LENGTH)) if depth >= SOFT_FROM else depth


def ways(depth, steps=SOFT_STEPS):
    """How far the shape is moved for each layer, the nearest first."""
    return [depth * (SOFT_START + SOFT_LENGTH * (i + 0.5) / steps) for i in range(steps)]


def faded(layer_at, depth, steps=SOFT_STEPS):
    """The mean of `layer_at(way)` over the ways: a mask, only its alpha counts. `layer_at` gives a
    picture of its own for each way (it is changed here: a copy would cost more)."""
    out = None
    share = QColor(0, 0, 0, 255 // steps)           # not setOpacity: it rounds to 1/256
    for way in ways(depth, steps):
        layer = layer_at(way)
        fade = QPainter(layer)
        fade.setCompositionMode(QPainter.CompositionMode_DestinationIn)
        fade.fillRect(layer.rect(), share)
        fade.end()
        if out is None:
            out = QImage(layer.size(), QImage.Format_ARGB32_Premultiplied)
            out.fill(Qt.transparent)
        painter = QPainter(out)
        painter.setCompositionMode(QPainter.CompositionMode_Plus)
        painter.drawImage(0, 0, layer)
        painter.end()
    return out
