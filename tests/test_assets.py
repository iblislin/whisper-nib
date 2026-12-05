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
        self.assertGreaterEqual(len(names), 3, 'control: the README table was parsed')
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


LOGO = os.path.join(ASSETS, 'logo')
ICO_SIZES = (16, 20, 24, 32, 48, 64, 128, 256)


def ico_entries(path):
    """{size: QImage} for every entry of an .ico, read through Qt's ico plugin."""
    from PySide6.QtGui import QImageReader
    reader = QImageReader(path)
    count = reader.imageCount()
    entries = {}
    for i in range(count):
        reader.jumpToImage(i)
        image = reader.read()
        assert not image.isNull(), (path, i, reader.errorString())
        entries[image.width()] = image.convertToFormat(QImage.Format_ARGB32)
    return entries


class Logo(unittest.TestCase):
    def test_ww_logo_png_is_256_px(self):
        self.assertEqual(load(os.path.join(ASSETS, 'ww-logo.png')).size().toTuple(), (256, 256))

    def test_ico_holds_every_size_from_16_to_256(self):
        entries = ico_entries(os.path.join(ASSETS, 'ww-logo.ico'))
        self.assertEqual(sorted(entries), list(ICO_SIZES))
        for px, image in entries.items():
            self.assertEqual(image.height(), px)

    def test_small_entries_come_from_the_small_artwork_and_large_ones_from_the_large(self):
        entries = ico_entries(os.path.join(ASSETS, 'ww-logo.ico'))
        self.assertTrue(entries, 'control: the ico was read')
        for px, image in entries.items():
            to_small = alpha_distance_rgb(image, render(os.path.join(LOGO, 'logo-small.svg'), px))
            to_large = alpha_distance_rgb(image, render(os.path.join(LOGO, 'logo.svg'), px))
            if px <= 32:
                self.assertLess(to_small, to_large, px)
            else:
                self.assertLess(to_large, to_small, px)


def alpha_distance_rgb(a, b):
    """Mean absolute difference of the white glyph (red channel on the blue square)."""
    assert a.size() == b.size(), (a.size(), b.size())
    w, h = a.width(), a.height()
    return sum(abs(a.pixelColor(x, y).red() - b.pixelColor(x, y).red())
               for x in range(w) for y in range(h)) / (w * h)


class LogoSources(unittest.TestCase):
    def read(self, name):
        with open(os.path.join(LOGO, name), encoding='utf-8') as f:
            return f.read()

    def test_artwork_is_paths_only_on_the_primary_blue(self):
        import xml.etree.ElementTree as ET
        from semantic_qt.tokens import PRIMARY
        for name in ('logo.svg', 'logo-small.svg'):
            root = ET.fromstring(self.read(name))
            tags = {el.tag.split('}')[-1] for el in root.iter()}
            self.assertEqual(tags, {'svg', 'g', 'path'}, name)   # no text, no font, no image
            background = next(el for el in root.iter() if el.get('id') == 'background')
            self.assertEqual(background.get('fill').upper(), PRIMARY.upper(), name)

    def test_licence_notice_names_the_author_and_apache_2_0(self):
        notice = self.read('LICENSE')
        self.assertIn('Copyright 2026 Iblis Lin', notice)
        self.assertIn('Apache License, Version 2.0', notice)


if __name__ == '__main__':
    unittest.main()
