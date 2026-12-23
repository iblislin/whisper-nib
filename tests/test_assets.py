# Copyright 2026 Iblis Lin <iblis@apache.org>
# SPDX-License-Identifier: Apache-2.0
"""
The generated images in assets/ match their SVG sources and the icon rules
(.claude/rules/ui-design.md: Phosphor only, Regular at <= 20 px, Thin at >= 24 px, no Fill).

Run:  QT_QPA_PLATFORM=offscreen ~/venv/whisper-nib-314/bin/python -m unittest tests.test_assets
"""
import os
import sys
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import sandboxed  # noqa: E402,F401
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


class ProjectIcons(unittest.TestCase):
    """assets/icons/: the icons this project draws itself (#82), kept out of assets/phosphor/."""

    def listed(self):
        import re
        with open(os.path.join(ASSETS, 'icons', 'README.md'), encoding='utf-8') as f:
            return re.findall(r'^\| `([a-z-]+)` \|', f.read(), re.M)

    def test_every_listed_icon_has_both_weights_and_nothing_is_unlisted(self):
        names = self.listed()
        self.assertEqual(names, ['santa-hat'], 'control: the README table was parsed')
        files = sorted(f for f in os.listdir(os.path.join(ASSETS, 'icons')) if f.endswith('.svg'))
        self.assertEqual(files, sorted(f'{n}{w}.svg' for n in names for w in ('', '-thin')))

    def test_none_of_them_is_in_the_phosphor_folder(self):
        for name in self.listed():
            self.assertFalse(os.path.exists(phosphor(f'{name}.svg')), name)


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


def load_make_logo():
    """assets/logo/make_logo.py as a module (it is a script, not a package)."""
    import importlib.util
    spec = importlib.util.spec_from_file_location('make_logo', os.path.join(LOGO, 'make_logo.py'))
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


make_logo = load_make_logo()

# rc.5 item 13, chosen 2026-12-06 (issue #3): C2-high
# colours "2c" (0.2.1, the user's choice 2026-12-06); C2-high was floor 4A8CC8, shadow 24598C
SURFACE, FLOOR, SHADOW, HIGHLIGHT = (0xDF, 0xF0, 0xFF), (0x5C, 0x9A, 0xD1), (0x10, 0x30, 0x4F), (255, 255, 255)


def mean_abs_diff(a, b):
    """Mean absolute RGBA difference of two same-sized images."""
    assert a.size() == b.size(), (a.size(), b.size())
    total = 0
    for y in range(a.height()):
        for x in range(a.width()):
            p, q = a.pixelColor(x, y), b.pixelColor(x, y)
            total += (abs(p.red() - q.red()) + abs(p.green() - q.green())
                      + abs(p.blue() - q.blue()) + abs(p.alpha() - q.alpha()))
    return total / (a.width() * a.height() * 4)


def near(color, rgb, tolerance=6):
    return (abs(color.red() - rgb[0]) <= tolerance and abs(color.green() - rgb[1]) <= tolerance
            and abs(color.blue() - rgb[2]) <= tolerance and color.alpha() == 255)


def count_near(image, rgb):
    return sum(near(image.pixelColor(x, y), rgb)
               for x in range(image.width()) for y in range(image.height()))


def column_runs(image, x):
    """The colour classes met walking down column x: [(class, length)], antialiasing skipped."""
    names = {'surface': SURFACE, 'floor': FLOOR, 'shadow': SHADOW, 'highlight': HIGHLIGHT}
    runs = []
    for y in range(image.height()):
        color = image.pixelColor(x, y)
        name = next((n for n, rgb in names.items() if near(color, rgb)), None)
        if name is None:
            continue
        if runs and runs[-1][0] == name:
            runs[-1][1] += 1
        else:
            runs.append([name, 1])
    return runs


class LogoColours(unittest.TestCase):
    def test_the_chosen_variant_s_colours(self):
        self.assertEqual(
            [make_logo.SURFACE.upper(), make_logo.FLOOR.upper(), make_logo.SHADOW.upper(),
             make_logo.HIGHLIGHT.upper()],
            ['#DFF0FF', '#5C9AD1', '#10304F', '#FFFFFF'])


class Logo(unittest.TestCase):
    def test_whispernib_logo_png_is_256_px(self):
        self.assertEqual(load(os.path.join(ASSETS, 'whispernib-logo.png')).size().toTuple(), (256, 256))

    def test_ico_holds_every_size_from_16_to_256(self):
        entries = ico_entries(os.path.join(ASSETS, 'whispernib-logo.ico'))
        self.assertEqual(sorted(entries), list(ICO_SIZES))
        for px, image in entries.items():
            self.assertEqual(image.height(), px)

    def test_the_png_is_the_engraved_artwork(self):
        png = load(os.path.join(ASSETS, 'whispernib-logo.png'))
        self.assertLess(mean_abs_diff(png, make_logo.entry_image(256)), 1.0)

    def test_entries_of_24_px_and_up_are_engraved_and_16_and_20_are_flat(self):
        entries = ico_entries(os.path.join(ASSETS, 'whispernib-logo.ico'))
        self.assertEqual(sorted(entries), list(ICO_SIZES), 'control: the ico was read')
        for px, image in entries.items():
            expected = make_logo.entry_image(px)
            self.assertLess(mean_abs_diff(image, expected), 1.5, px)
            if px >= 24:
                self.assertGreater(mean_abs_diff(image, make_logo.entry_image(px, flat=True)), 0.5, px)
            else:
                self.assertEqual(count_near(image, HIGHLIGHT), 0, px)
                self.assertEqual(count_near(image, SHADOW), 0, px)

    def test_flat_entries_use_the_small_artwork_and_engraved_ones_the_large(self):
        # 16 and 20 px: logo-small.svg (heavier strokes, solid nib); 24 px and up: logo.svg
        for px in (16, 20):
            to_small = alpha_distance_rgb(make_logo.entry_image(px), render(os.path.join(LOGO, 'logo-small.svg'), px))
            to_large = alpha_distance_rgb(make_logo.entry_image(px), render(os.path.join(LOGO, 'logo.svg'), px))
            self.assertLess(to_small, to_large, px)
        for px in (24, 32, 48):
            to_small = alpha_distance_rgb(make_logo.entry_image(px), render(os.path.join(LOGO, 'logo-small.svg'), px))
            to_large = alpha_distance_rgb(make_logo.entry_image(px), render(os.path.join(LOGO, 'logo.svg'), px))
            self.assertLess(to_large, to_small, px)


class Engraving(unittest.TestCase):
    """C2-high at 256 px: the glyph is carved in and lit from above."""

    @classmethod
    def setUpClass(cls):
        cls.image = make_logo.entry_image(256)

    def test_the_surface_is_pale_blue_and_the_corners_are_transparent(self):
        self.assertTrue(near(self.image.pixelColor(12, 128), SURFACE))
        self.assertTrue(near(self.image.pixelColor(244, 128), SURFACE))
        self.assertEqual(self.image.pixelColor(0, 0).alpha(), 0)

    def test_all_three_engraving_colours_are_present(self):
        for name, rgb in (('floor', FLOOR), ('shadow', SHADOW), ('highlight', HIGHLIGHT)):
            self.assertGreater(count_near(self.image, rgb), 400, name)

    def test_a_horizontal_stroke_reads_shadow_then_floor_then_highlight_top_to_bottom(self):
        # glyph mask M, S = M shifted down by d (half the stroke): the top half of a horizontal
        # stroke is M and not S (shadow), the bottom half is M and S (floor), and S below M is
        # the white rim. Column 128 crosses the capsule's bottom, the yoke and the nib.
        runs = column_runs(self.image, 128)
        triples = [(runs[i], runs[i + 1], runs[i + 2]) for i in range(len(runs) - 2)
                   if [r[0] for r in runs[i:i + 3]] == ['shadow', 'floor', 'highlight']]
        self.assertTrue(triples, runs)
        shadow, floor, highlight = triples[0]
        stroke = 8                     # Thin, on the 256 grid
        for run in (shadow, floor, highlight):
            self.assertAlmostEqual(run[1], stroke / 2, delta=1.5, msg=triples[0])

    def test_the_highlight_is_below_the_glyph_not_above_it(self):
        # lit from above: nothing white sits directly over a shadow pixel
        w, h = self.image.width(), self.image.height()
        above = 0
        for x in range(w):
            for y in range(1, h):
                if near(self.image.pixelColor(x, y), SHADOW) and near(self.image.pixelColor(x, y - 1), HIGHLIGHT):
                    above += 1
        self.assertEqual(above, 0)

    def test_the_shift_is_exact_in_the_control_the_script_runs(self):
        for px in (24, 32, 48, 256):
            measured, expected, _ = make_logo.check_shift(px)
            self.assertAlmostEqual(measured, expected, delta=0.05, msg=px)

    def test_16_and_20_px_are_flat_floor_colour_only(self):
        for px in (16, 20):
            image = make_logo.entry_image(px)
            self.assertGreater(count_near(image, FLOOR, ) + count_near(image, SURFACE), px * px // 2, px)
            self.assertEqual(count_near(image, SHADOW), 0, px)
            self.assertEqual(count_near(image, HIGHLIGHT), 0, px)


class SoftEngraving(unittest.TestCase):
    """The READMEs' large picture (#273): the wall and the rim fade out, and the light can turn."""

    PX = 256

    @classmethod
    def setUpClass(cls):
        cls.image = make_logo.soft_image(cls.PX).convertToFormat(QImage.Format_ARGB32)

    def lit_share(self, image, x, y):
        """0 in the shadowed wall, 1 on the floor, by the red channel."""
        return (image.pixelColor(x, y).red() - SHADOW[0]) / (FLOOR[0] - SHADOW[0])

    def test_the_wall_is_dark_for_half_the_depth_and_then_fades_in_a_straight_line(self):
        # down through the horizontal stroke of the yoke at its lowest point, 8 px thick here, d = 4:
        # full strength to 2 px, the floor from 6 px on, a quarter more light per pixel between them.
        # The stroke's edge lies inside a pixel, so where the fade starts is known to one pixel.
        x = self.PX // 2
        hard = make_logo.entry_image(self.PX).convertToFormat(QImage.Format_ARGB32)
        top = next(y for y in range(140, 200) if near(hard.pixelColor(x, y), SHADOW))
        shares = [self.lit_share(self.image, x, top + i) for i in range(7)]
        self.assertLess(shares[0], 0.02, shares)
        self.assertLess(shares[1], 0.25, shares)
        for i in (2, 3):
            self.assertAlmostEqual(shares[i + 1] - shares[i], 0.25, delta=0.03, msg=shares)
        self.assertGreater(shares[6], 0.98, shares)

    def test_full_strength_is_reached_so_the_mean_lost_nothing_to_rounding(self):
        # 48 layers at an opacity rounded to 1/256 would leave the rim and the floor at 5/6
        for name, rgb in (('floor', FLOOR), ('shadow', SHADOW), ('highlight', HIGHLIGHT)):
            self.assertGreater(count_near(self.image, rgb), 100, name)

    def test_the_light_from_the_left_is_the_mirror_of_the_light_from_the_right(self):
        left = make_logo.soft_image(96, 45).convertToFormat(QImage.Format_ARGB32)
        right = make_logo.soft_image(96, -45).convertToFormat(QImage.Format_ARGB32)
        self.assertLess(mean_abs_diff(left.flipped(Qt.Horizontal), right), 0.3)
        self.assertGreater(mean_abs_diff(left, right), 1.0, 'control: the two sides differ')
        # lit from the left, the left wall of a stem is in the shadow: its right one is lit
        y = 96 * 80 // 256
        dark = [x for x in range(96) if left.pixelColor(x, y).red() < (SHADOW[0] + FLOOR[0]) // 2]
        lit = [x for x in range(96) if near(left.pixelColor(x, y), FLOOR, 12)]
        self.assertTrue(dark and lit, (dark, lit))
        self.assertLess(min(dark), min(lit))

    def test_a_light_from_the_side_leaves_the_top_of_a_stroke_unshadowed(self):
        # the shift turns with the light: it does not only gain a sideways part
        def darkest(light):
            image = make_logo.soft_image(96, light)
            return min(image.pixelColor(48, y).red() for y in range(0, 40))
        self.assertLess(darkest(0), 40, 'control: lit from above, the capsule has a dark upper wall')
        self.assertGreater(darkest(90), FLOOR[0] - 12)

    def test_the_file_of_the_readmes_is_that_picture_and_large_enough_for_a_dense_screen(self):
        path = os.path.join(LOGO, 'whispernib-logo-large.png')
        picture = load(path)
        self.assertGreaterEqual(picture.width(), 512)
        # compared at a smaller size: the comparison is per pixel in Python
        small = picture.scaled(128, 128, Qt.IgnoreAspectRatio, Qt.SmoothTransformation)
        drawn = make_logo.soft_image(picture.width()).scaled(
            128, 128, Qt.IgnoreAspectRatio, Qt.SmoothTransformation)
        self.assertLess(mean_abs_diff(small, drawn.convertToFormat(QImage.Format_ARGB32)), 0.5)
        for name in ('README.md', 'README.en.md'):
            with open(os.path.join(REPO, name), encoding='utf-8') as f:
                self.assertIn('<img src="assets/logo/whispernib-logo-large.png"', f.read(), name)

    def test_the_large_picture_is_not_packaged_with_the_app(self):
        # the Windows spec (the Linux one runs it too) takes every PNG of assets/ and names the files
        # of assets/logo/ one by one
        with open(os.path.join(REPO, 'packaging', 'windows', 'whisperwriter.spec'), encoding='utf-8') as f:
            spec = f.read()
        self.assertIn("os.path.join(ASSETS, '*.png')", spec)
        self.assertIn("os.path.join(ASSETS, 'logo', 'logo.svg')", spec)
        self.assertNotIn('logo-large', spec)
        self.assertNotIn("'logo', '*", spec)
        self.assertFalse(os.path.exists(os.path.join(ASSETS, 'whispernib-logo-large.png')))


class LogoSources(unittest.TestCase):
    def read(self, name):
        with open(os.path.join(LOGO, name), encoding='utf-8') as f:
            return f.read()

    def test_artwork_is_paths_only_in_the_flat_view_colours(self):
        import xml.etree.ElementTree as ET
        for name in ('logo.svg', 'logo-small.svg'):
            root = ET.fromstring(self.read(name))
            tags = {el.tag.split('}')[-1] for el in root.iter()}
            self.assertEqual(tags, {'svg', 'g', 'path'}, name)   # no text, no font, no image
            background = next(el for el in root.iter() if el.get('id') == 'background')
            self.assertEqual(background.get('fill').upper(), '#DFF0FF', name)
            glyph = next(el for el in root.iter() if el.tag.endswith('}g'))
            self.assertEqual(glyph.get('stroke').upper(), '#4A8CC8', name)

    def test_both_ids_the_transcribing_badge_relies_on_survive(self):
        import xml.etree.ElementTree as ET
        root = ET.fromstring(self.read('logo.svg'))
        ids = {el.get('id') for el in root.iter()}
        self.assertTrue({'background', 'glyph'} <= ids)

    def test_the_badge_still_gets_the_bare_glyph(self):
        from whisperwriter import icons
        svg = icons._logo_glyph_svg()
        self.assertNotIn(b'id="background"', svg)
        pm = icons.engraved_logo_pixmap(48, 1.0, '#a9a9a9', '#ffffff')
        self.assertFalse(pm.isNull())
        self.assertAlmostEqual(pm.width() / (pm.height() - 1), 120 / 206, delta=0.03)

    def test_licence_notice_names_the_author_and_apache_2_0(self):
        notice = self.read('LICENSE')
        self.assertIn('Copyright 2026 Iblis Lin', notice)
        self.assertIn('Apache License, Version 2.0', notice)


def alpha_distance_rgb(a, b):
    """Mean absolute difference of the white glyph (red channel on the blue square)."""
    assert a.size() == b.size(), (a.size(), b.size())
    w, h = a.width(), a.height()
    return sum(abs(a.pixelColor(x, y).red() - b.pixelColor(x, y).red())
               for x in range(w) for y in range(h)) / (w * h)


if __name__ == '__main__':
    unittest.main()
