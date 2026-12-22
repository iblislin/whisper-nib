# Copyright 2026 Iblis Lin <iblis@apache.org>
# SPDX-License-Identifier: Apache-2.0
"""
Draw the images the Qt stylesheet in src/whisperwriter/ui/theme.py needs (the checkbox tick), as
PNG files in assets/.

    QT_QPA_PLATFORM=offscreen ~/venv/whisper-nib-314/bin/python tools/make_theme_icons.py

Why PNG drawn here rather than SVG or a data: URI (measured 2026-12-05, PySide6 6.12.1):
- a Qt stylesheet `image: url("data:...")` loads nothing -- the indicator stayed blank;
- an SVG needs Qt's svg image-format plugin, which links QtSvg, and the Windows build
  excludes PySide6.QtSvg (packaging/windows/whisperwriter.spec);
- assets/*.png is already bundled by that spec, so a PNG here needs no packaging change.

They are drawn large (SIZE px) and scaled down by Qt to the indicator size, so they stay
crisp at 125-200 % display scaling. Colours are Semantic UI 2.5.0's (docs/ui-theme.md).
"""
import os
import sys

from PySide6.QtCore import QPointF, Qt
from PySide6.QtGui import QColor, QGuiApplication, QImage, QPainter, QPainterPath, QPen, QPolygonF

REPO = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
ASSETS = os.path.join(REPO, 'assets')
SIZE = 64

# checkbox.css: `.ui.checkbox input:checked ~ label:after { color: rgba(0, 0, 0, 0.95) }`
CHECK_COLOR = QColor(0, 0, 0, round(0.95 * 255))


def _canvas():
    image = QImage(SIZE, SIZE, QImage.Format_ARGB32)
    image.fill(Qt.transparent)
    painter = QPainter(image)
    painter.setRenderHint(QPainter.Antialiasing)
    return image, painter


def checkmark():
    """The tick Semantic draws from its 'Checkbox' icon font (glyph U+E800)."""
    image, painter = _canvas()
    pen = QPen(CHECK_COLOR, SIZE * 0.13, Qt.SolidLine, Qt.RoundCap, Qt.RoundJoin)
    painter.setPen(pen)
    path = QPainterPath(QPointF(SIZE * 0.20, SIZE * 0.53))
    path.lineTo(SIZE * 0.42, SIZE * 0.74)
    path.lineTo(SIZE * 0.80, SIZE * 0.28)
    painter.drawPath(path)
    painter.end()
    return image


IMAGES = {
    'theme-checkmark.png': checkmark,
}


def main():
    QGuiApplication.instance() or QGuiApplication(sys.argv)
    for name, draw in IMAGES.items():
        path = os.path.join(ASSETS, name)
        if not draw().save(path):
            raise SystemExit(f'could not write {path}')
        print('wrote', path)


if __name__ == '__main__':
    main()
