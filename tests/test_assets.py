# Copyright 2026 Iblis Lin <iblis@apache.org>
# SPDX-License-Identifier: Apache-2.0
"""
The generated images in assets/ match their SVG sources and the icon rules
(.claude/rules/ui-design.md: Phosphor only, Regular at <= 20 px, Thin at >= 24 px, no Fill).

Run:  QT_QPA_PLATFORM=offscreen ~/venv/whisper-writer/bin/python -m unittest tests.test_assets
"""
import os
import sys
import unittest

os.environ.setdefault('QT_QPA_PLATFORM', 'offscreen')
REPO = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
ASSETS = os.path.join(REPO, 'assets')
sys.path.insert(0, os.path.join(REPO, 'src'))

from PySide6.QtCore import Qt  # noqa: E402
from PySide6.QtGui import QImage, QPainter  # noqa: E402
from PySide6.QtSvg import QSvgRenderer  # noqa: E402
from PySide6.QtWidgets import QApplication  # noqa: E402

app = QApplication.instance() or QApplication([])


def render(svg, px):
    image = QImage(px, px, QImage.Format_ARGB32)
    image.fill(Qt.transparent)
    painter = QPainter(image)
    QSvgRenderer(svg).render(painter)
    painter.end()
    return image


def load(path):
    image = QImage(path)
    assert not image.isNull(), path
    return image.convertToFormat(QImage.Format_ARGB32)


def alpha_distance(a, b):
    """Mean absolute alpha difference (0-255) of two same-sized images."""
    assert a.size() == b.size(), (a.size(), b.size())
    w, h = a.width(), a.height()
    return sum(abs(a.pixelColor(x, y).alpha() - b.pixelColor(x, y).alpha())
               for x in range(w) for y in range(h)) / (w * h)


def phosphor(file_name):
    return os.path.join(ASSETS, 'phosphor', file_name)


class StatusIcons(unittest.TestCase):
    """microphone.png / pencil.png: tray and status window, 16-32 logical px -> Regular."""

    CASES = (('microphone.png', 'microphone'), ('pencil.png', 'pencil-simple'))

    def test_one_x_and_two_x_files_are_32_and_64_px(self):
        for png, _ in self.CASES:
            stem = png[:-4]
            self.assertEqual(load(os.path.join(ASSETS, png)).size().toTuple(), (32, 32), png)
            self.assertEqual(load(os.path.join(ASSETS, f'{stem}@2x.png')).size().toTuple(), (64, 64), png)

    def test_they_are_drawn_from_the_regular_weight(self):
        for png, name in self.CASES:
            for suffix, px in (('', 32), ('@2x', 64)):
                image = load(os.path.join(ASSETS, f'{png[:-4]}{suffix}.png'))
                to_regular = alpha_distance(image, render(phosphor(f'{name}.svg'), px))
                to_thin = alpha_distance(image, render(phosphor(f'{name}-thin.svg'), px))
                self.assertLess(to_regular * 3, to_thin, (png, suffix, to_regular, to_thin))


class PhosphorSources(unittest.TestCase):
    def listed_icons(self):
        import re
        with open(phosphor('README.md'), encoding='utf-8') as f:
            return re.findall(r'^\| `([a-z-]+)` \|', f.read(), re.M)

    def test_every_listed_icon_has_both_weights(self):
        names = self.listed_icons()
        self.assertGreaterEqual(len(names), 5, 'control: the README table was parsed')
        for name in names:
            for file_name in (f'{name}.svg', f'{name}-thin.svg'):
                self.assertTrue(os.path.isfile(phosphor(file_name)), file_name)

    def test_no_fill_weight_and_nothing_unlisted(self):
        names = set(self.listed_icons())
        for file_name in os.listdir(os.path.join(ASSETS, 'phosphor')):
            if not file_name.endswith('.svg'):
                continue
            self.assertNotIn('-fill', file_name)
            self.assertIn(file_name[:-4].removesuffix('-thin'), names, file_name)


if __name__ == '__main__':
    unittest.main()
