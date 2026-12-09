# Copyright 2026 Iblis Lin <iblis@apache.org>
# SPDX-License-Identifier: Apache-2.0
"""
Resolution-independent icons for components that need one before an application supplies its
own: Phosphor's line geometry (MIT, https://phosphoricons.com), painted by QPainter at the
size and device pixel ratio actually asked for, so they are sharp at 100-200 % without QtSvg.

The weight follows the physical size (logical size x device pixel ratio): Thin at 24 px and
up, Regular below -- Thin strokes fall to about half a pixel at 16 px and render faint grey.
Components take a `QIcon` parameter and fall back to `line_icon(...)` when given none.
"""
from PySide6.QtCore import QLineF, QPointF, QRectF, QSize, Qt
from PySide6.QtGui import QIcon, QIconEngine, QPainter, QPen, QPixmap

from .colour import qcolor

# Phosphor draws on a 256 x 256 grid; stroke-width per weight.
PHOSPHOR_GRID = 256
PHOSPHOR_STROKE = {'thin': 8, 'regular': 16}
THIN_FROM_PX = 24

# Line segments of the Phosphor icons used here, on the 256 grid (round caps).
LINES = {
    'x': ((200, 56, 56, 200), (200, 200, 56, 56)),
    'plus': ((40, 128, 216, 128), (128, 40, 128, 216)),
}


def phosphor_weight(logical_px, device_pixel_ratio=1.0):
    """'thin' or 'regular' for an icon drawn logical_px tall on a screen of that ratio."""
    return 'thin' if logical_px * device_pixel_ratio >= THIN_FROM_PX else 'regular'


class _LineIconEngine(QIconEngine):
    def __init__(self, name, color):
        super().__init__()
        self.name = name
        self.color = color
        self.lines = LINES[name]

    def clone(self):
        return _LineIconEngine(self.name, self.color)

    def _draw(self, painter, rect, physical_px, mode):
        side = min(rect.width(), rect.height())
        scale = side / PHOSPHOR_GRID
        origin = QPointF(rect.x() + (rect.width() - side) / 2, rect.y() + (rect.height() - side) / 2)
        color = qcolor(self.color)
        if mode == QIcon.Disabled:
            color.setAlphaF(color.alphaF() * 0.45)
        weight = phosphor_weight(physical_px)
        pen = QPen(color, PHOSPHOR_STROKE[weight] * scale, Qt.SolidLine, Qt.RoundCap, Qt.RoundJoin)
        painter.save()
        painter.setRenderHint(QPainter.Antialiasing)
        painter.setPen(pen)
        for x1, y1, x2, y2 in self.lines:
            painter.drawLine(QLineF(origin + QPointF(x1 * scale, y1 * scale),
                                    origin + QPointF(x2 * scale, y2 * scale)))
        painter.restore()

    def paint(self, painter, rect, mode, state):
        dpr = painter.device().devicePixelRatioF() if painter.device() else 1.0
        self._draw(painter, QRectF(rect), min(rect.width(), rect.height()) * dpr, mode)

    def scaledPixmap(self, size, mode, state, scale):
        physical = QSize(max(1, round(size.width() * scale)), max(1, round(size.height() * scale)))
        pixmap = QPixmap(physical)
        pixmap.fill(Qt.transparent)
        painter = QPainter(pixmap)
        self._draw(painter, QRectF(0, 0, physical.width(), physical.height()),
                   min(physical.width(), physical.height()), mode)
        painter.end()
        pixmap.setDevicePixelRatio(scale)
        return pixmap

    def pixmap(self, size, mode, state):
        return self.scaledPixmap(size, mode, state, 1.0)

    def actualSize(self, size, mode, state):
        return size

    def iconName(self):
        return self.name


def line_icon(name, color):
    """A QIcon of the Phosphor icon `name` ('x', 'plus') in `color` ('#RRGGBB' / 'rgba(...)')."""
    return QIcon(_LineIconEngine(name, color))
