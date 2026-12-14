# Copyright 2026 Iblis Lin <iblis@apache.org>
# SPDX-License-Identifier: Apache-2.0
"""
#108: the transcript box's spinner is the logo's glyph, engraved, with the status page logo's nib turn.

- the status page's logo is byte-identical to what it was before the turn's drawing was moved into
  `icons._paint_nib_turn` (SHA-256 of the rendered pixels at two sizes and seven angles, taken
  before the refactor), so the page's behaviour did not change;
- the status page logo (`icons._logo_image`) and the spinner (`icons.engraved_glyph_image`) turn the
  nib through that ONE function, with the angle they were given;
- the engraved glyph: the size asked for, the microphone still while the nib turns, the nib edge-on
  at 90 degrees, back at rest at 360, the rim taking the engraving's depth at the bottom.

Run:  QT_QPA_PLATFORM=offscreen ~/venv/whisper-nib-314/bin/python -m unittest tests.test_nib_spinner
"""
import os
import sys
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import sandboxed  # noqa: E402,F401
import hashlib
import os
import sys
import unittest
from unittest import mock

os.environ.setdefault('QT_QPA_PLATFORM', 'offscreen')
REPO = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(REPO, 'src'))

from PySide6.QtGui import QColor, QImage  # noqa: E402
from PySide6.QtWidgets import QApplication  # noqa: E402

APP = QApplication.instance() or QApplication(sys.argv)

from whisperwriter import icons  # noqa: E402

# icons._logo_image(px, angle) before #108 touched icons.py: first 16 hex digits of the SHA-256
# of its ARGB32-premultiplied pixels.
STATUS_LOGO_GOLDEN = {
    (96, 0.0): 'e20189fadfc12b91', (96, 45.0): '4ce6e5471c462495', (96, 90.0): '52fd0c2ffafc0945',
    (96, 137.5): 'f307e2c603638fa5', (96, 180.0): 'fefd38ee19496991', (96, 270.0): '52fd0c2ffafc0945',
    (96, 333.0): 'd7ddb8db152390dc',
    (192, 0.0): 'cb0009bfdb1e1221', (192, 45.0): '9e6930d5e6f6b754', (192, 90.0): '3c328011bf4e7694',
    (192, 137.5): '06aa187d1e989b92', (192, 180.0): 'c690e02ca88f59a5', (192, 270.0): '3c328011bf4e7694',
    (192, 333.0): '3cb27bfb0c020b18',
}
FLOOR, WALL, RIM = '#5D5D5D', '#10304F', '#FFFFFF'


def digest(image):
    image = image.convertToFormat(QImage.Format_ARGB32_Premultiplied)
    return hashlib.sha256(bytes(image.constBits())).hexdigest()[:16]


def glyph(angle, px=64):
    return icons.engraved_glyph_image(px, angle, QColor(FLOOR), QColor(WALL), QColor(RIM))


def alpha_columns(image, rows):
    """(left, right) columns holding any non-transparent pixel in `rows`, or None."""
    xs = [x for y in rows for x in range(image.width()) if image.pixelColor(x, y).alpha() > 0]
    return (min(xs), max(xs)) if xs else None


class A_The_status_page_logo_is_unchanged(unittest.TestCase):
    def test_it_renders_the_same_pixels_as_before_the_turn_was_shared(self):
        self.assertEqual(len(STATUS_LOGO_GOLDEN), 14)
        for (px, angle), expected in STATUS_LOGO_GOLDEN.items():
            self.assertEqual(digest(icons._logo_image(px, angle)), expected, (px, angle))


class B_One_function_draws_the_turn(unittest.TestCase):
    def test_the_status_logo_and_the_spinner_both_go_through_it_with_their_angle(self):
        with mock.patch.object(icons, '_paint_nib_turn', wraps=icons._paint_nib_turn) as turn:
            icons._logo_image(96, 40.0)
            self.assertEqual([call.args[5] for call in turn.call_args_list], [40.0, 40.0])  # mask + shifted
            turn.reset_mock()
            glyph(70.0)
            self.assertEqual([call.args[5] for call in turn.call_args_list], [70.0, 70.0])

    def test_the_spinner_turn_is_the_logos_perspective(self):
        # the same distance on the grid: patch it and the spinner's nib changes with it
        base = digest(glyph(60.0))
        with mock.patch.object(icons, 'LOGO_SPIN_PERSPECTIVE', icons.LOGO_SPIN_PERSPECTIVE / 4):
            self.assertNotEqual(digest(glyph(60.0)), base)


class C_The_engraved_glyph(unittest.TestCase):
    def test_it_is_the_size_asked_for_and_not_empty(self):
        for px in (40, 48, 64):
            image = glyph(0.0, px)
            self.assertEqual((image.width(), image.height()), (px, px))
            self.assertTrue(alpha_columns(image, range(px)), px)

    def test_the_depth_is_half_a_stroke_at_least_one_pixel(self):
        self.assertEqual(icons.engraved_glyph_depth(24), 1)
        self.assertGreaterEqual(icons.engraved_glyph_depth(96), icons.engraved_glyph_depth(48))
        self.assertGreaterEqual(icons.engraved_glyph_depth(96), 2)

    def test_the_glyph_fills_the_height_less_the_rim(self):
        px = 64
        image = glyph(0.0, px)
        depth = icons.engraved_glyph_depth(px)
        rows = [y for y in range(px) if alpha_columns(image, [y])]
        self.assertLessEqual(max(rows), px - 1)
        self.assertGreaterEqual(min(rows), 0)
        self.assertLessEqual(min(rows), 1)                  # the top of the capsule
        self.assertGreaterEqual(max(rows), px - 1 - 1)      # the rim under the nib's tip
        self.assertGreater(depth, 0)

    def test_a_full_turn_is_the_resting_glyph(self):
        self.assertEqual(digest(glyph(360.0)), digest(glyph(0.0)))
        self.assertNotEqual(digest(glyph(100.0)), digest(glyph(0.0)))

    def test_the_microphone_stays_while_the_nib_turns(self):
        px = 64
        rest, turned = glyph(0.0, px), glyph(130.0, px)
        # the capsule and the yoke are the rows above the stem (grid y < 168 of 256, scaled by the fit)
        for y in range(0, px // 2):
            for x in range(px):
                self.assertEqual(rest.pixel(x, y), turned.pixel(x, y), (x, y))
        self.assertTrue(any(rest.pixel(x, y) != turned.pixel(x, y)
                            for y in range(px // 2, px) for x in range(px)))     # the nib moved

    def test_the_nib_is_edge_on_at_90_degrees_and_stays_inside_its_own_width(self):
        px = 96
        rows = range(int(px * 0.80), px - 4)      # under the stem: only the nib
        at_rest = alpha_columns(glyph(0.0, px), rows)
        edge_on = alpha_columns(glyph(90.0, px), rows)
        half = alpha_columns(glyph(45.0, px), rows)
        self.assertTrue(at_rest, 'control: the resting nib is there')
        # edge-on the nib is a hair line: nothing, or a few columns
        self.assertTrue(edge_on is None or edge_on[1] - edge_on[0] < 0.35 * (at_rest[1] - at_rest[0]))
        self.assertLess(half[1] - half[0], at_rest[1] - at_rest[0])
        self.assertGreaterEqual(half[0], at_rest[0] - 1)
        self.assertLessEqual(half[1], at_rest[1] + 1)

    def test_the_layers_are_the_given_colours(self):
        image = glyph(0.0, 96)
        seen = {image.pixelColor(x, y).rgb() for y in range(96) for x in range(96)
                if image.pixelColor(x, y).alpha() == 255}
        self.assertIn(QColor(FLOOR).rgb(), seen)
        self.assertIn(QColor(WALL).rgb(), seen)
        self.assertIn(QColor(RIM).rgb(), seen)


if __name__ == '__main__':
    unittest.main(verbosity=2)
