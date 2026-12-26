# Copyright 2026 Iblis Lin <iblis@apache.org>
# SPDX-License-Identifier: Apache-2.0
"""
#108: the transcript box's spinner is the logo's glyph, engraved, with the status page logo's nib turn.

- the program's logo with its hard engraving (what the .ico has) is byte-identical to what it was before
  the turn's drawing was moved into `icons._paint_nib_turn` (SHA-256 of the rendered pixels at two sizes
  and seven angles, taken before the refactor);
- the REC label's Transcribing logo (`icons.engraved_logo_pixmap`) is byte-identical to what it was
  before its letterpress was shared with the spinner (SHA-256 at two sizes and scales);
- the status page logo (`icons._logo_image`) and the spinner (`icons.engraved_glyph_image`) turn the
  nib through that ONE function, with the angle they were given;
- the engraved glyph: the size asked for, the microphone still while the nib turns, the nib edge-on
  at 90 degrees, back at rest at 360, the white highlight one offset below the ink at the bottom.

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
from whisperwriter.ui.widgets import soft_shade  # noqa: E402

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
INK, WALL, HIGHLIGHT = '#8B8B8B', '#10304F', '#FFFFFF'     # ENGRAVE_INK over the label; the groove's wall
OFFSET = 1                                                  # one device px at 1x


def digest(image):
    image = image.convertToFormat(QImage.Format_ARGB32_Premultiplied)
    return hashlib.sha256(bytes(image.constBits())).hexdigest()[:16]


def glyph(angle, px=64):
    return icons.engraved_glyph_image(px, OFFSET, angle, QColor(INK), QColor(HIGHLIGHT))


def rgb_of(colour):
    return colour.red(), colour.green(), colour.blue()


def rows_of(image, css):
    """The rows holding a pixel of colour `css` (its RGB, at any opacity: the thin tip is antialiased)."""
    want = rgb_of(QColor(css))
    return [y for y in range(image.height())
            if any(image.pixelColor(x, y).alpha() > 0 and rgb_of(image.pixelColor(x, y)) == want
                   for x in range(image.width()))]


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

    def test_the_highlight_is_one_offset_below_the_ink_at_the_bottom(self):
        # the Transcribing logo's letterpress: the ink stops one offset above the last row, where the
        # white highlight is (control: the highlight is there)
        px = 64
        image = glyph(0.0, px)
        self.assertLessEqual(max(rows_of(image, INK)), px - 1 - OFFSET)
        self.assertIn(px - 1, rows_of(image, HIGHLIGHT), 'control: the highlight is in the last row')

    def test_the_glyph_fills_the_height_less_the_highlight_row(self):
        px = 64
        image = glyph(0.0, px)
        rows = [y for y in range(px) if alpha_columns(image, [y])]
        self.assertLessEqual(min(rows), 1)                  # the top of the capsule
        self.assertEqual(max(rows), px - 1)                 # the nib's tip, and the highlight under it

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

    def test_the_ink_and_the_highlight_are_the_given_colours_and_no_groove_wall_is_drawn(self):
        image = glyph(0.0, 96)
        seen = {rgb_of(image.pixelColor(x, y)) for y in range(96) for x in range(96)
                if image.pixelColor(x, y).alpha() > 0}
        self.assertIn(rgb_of(QColor(INK)), seen)
        self.assertIn(rgb_of(QColor(HIGHLIGHT)), seen)
        self.assertNotIn(rgb_of(QColor(WALL)), seen)


class C2_Its_highlight_fades(unittest.TestCase):
    """The rule "Shadows fade": from two device px on the light edge fades (ui/widgets/soft_shade.py)."""

    def glyph(self, offset, angle=0.0, px=160):
        return icons.engraved_glyph_image(px, offset, angle, QColor(INK), QColor(HIGHLIGHT))

    def test_five_steps_at_rest_three_while_it_turns_none_with_one_pixel(self):
        for offset, angle, steps in ((1, 0.0, None), (1, 70.0, None), (2, 0.0, 5), (2, 360.0, 5), (2, 70.0, 3)):
            with mock.patch.object(soft_shade, 'faded', wraps=soft_shade.faded) as made, \
                    mock.patch.object(icons, '_paint_nib_turn', wraps=icons._paint_nib_turn) as drawn:
                self.glyph(offset, angle)
            self.assertEqual([call.args[2] for call in made.call_args_list], [steps] if steps else [], (offset, angle))
            self.assertEqual(drawn.call_count, 1 + (steps or 1), (offset, angle))

    def test_it_is_the_size_asked_for_with_all_of_the_fade_in_it(self):
        for offset in (1, 2, 3):
            image = self.glyph(offset)
            self.assertEqual((image.width(), image.height()), (160, 160))
            last = max(rows_of(image, INK))
            self.assertLessEqual(last, 159 - soft_shade.reach(offset))
            # the light edge is under the nib's tip too, at rest and turned (the nib moves with the edge)
            for picture in (image, self.glyph(offset, 40.0)):
                self.assertTrue(alpha_columns(picture, [last + offset]), offset)

    def test_the_rows_below_the_yoke_and_below_the_nib_fade(self):
        image = self.glyph(4)
        for name, columns, bottom in (('yoke', range(45, 70), 110), ('nib', range(80, 100), 160)):
            fades = []
            for x in columns:
                column = [image.pixelColor(x, y) for y in range(bottom)]
                ink = [y for y, c in enumerate(column) if c.alpha() == 255 and rgb_of(c) == rgb_of(QColor(INK))]
                if ink:
                    fades.append(sum(10 < c.alpha() < 245 for c in column[max(ink) + 1:]))
            self.assertGreater(len(fades), 10, f'{name}: control')
            self.assertGreaterEqual(sorted(fades)[len(fades) // 2], 4, name)

    def test_the_microphone_stays_while_the_nib_turns_but_for_the_steps(self):
        rest, turned = self.glyph(2), self.glyph(2, 130.0)
        self.assertLessEqual(max(abs(a - b) for y in range(80) for x in range(160) for a, b in zip(
            rest.pixelColor(x, y).getRgb()[3:], turned.pixelColor(x, y).getRgb()[3:])), 8)


# icons.engraved_logo_pixmap(height, dpr, ENGRAVE_INK over the label, white) before the letterpress
# was shared with the spinner: the first 16 hex digits of the SHA-256 of the pixmap's pixels, taken
# from the code before the refactor (the REC label's Transcribing logo must not change). From two device
# px of highlight on it fades since #297: tests/test_icons.py.
TRANSCRIBING_LOGO_GOLDEN = {(20, 1.0): '5f169b971ec34aba', (33, 1.25): 'ef75533b6afc525c'}
TRANSCRIBING_INK = '#8B8B8B'          # ENGRAVE_INK (rgba(0, 0, 0, .4)) over LABEL_BACKGROUND #E8E8E8


class D_The_transcribing_logo_is_unchanged(unittest.TestCase):
    maxDiff = None

    def test_it_renders_the_same_pixels_as_before_the_letterpress_was_shared(self):
        got = {}
        for height, dpr in TRANSCRIBING_LOGO_GOLDEN:
            pixmap = icons.engraved_logo_pixmap(height, dpr, QColor(TRANSCRIBING_INK), QColor('#FFFFFF'))
            got[(height, dpr)] = digest(pixmap.toImage())
        self.assertEqual(got, TRANSCRIBING_LOGO_GOLDEN)


if __name__ == '__main__':
    unittest.main(verbosity=2)
