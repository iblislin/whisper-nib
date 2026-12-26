# Copyright 2026 Iblis Lin <iblis@apache.org>
# SPDX-License-Identifier: Apache-2.0
"""
ui.widgets.groove (0.3.0 #60): a groove carved into a surface and lit from above, the logo's
engraving (assets/logo/README.md, "The engraving") drawn at device-pixel resolution.

A vertical line through the middle of the groove reads, top to bottom: the upper inner wall, fading into
the floor, and a white rim below, fading into the ground (#297, ui/widgets/soft_shade.py). The groove's
own edges are crisp. The unfilled track is the same groove in another colour.

Run: QT_QPA_PLATFORM=offscreen ~/venv/whisper-nib-314/bin/python -m unittest tests.test_groove
"""
import os
import sys
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import sandboxed  # noqa: E402,F401
import unittest
from unittest import mock

REPO = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(REPO, 'src'))
os.environ.setdefault('QT_QPA_PLATFORM', 'offscreen')

from PySide6.QtCore import Qt  # noqa: E402
from PySide6.QtGui import QColor, QImage, QPainter  # noqa: E402
from PySide6.QtWidgets import QApplication  # noqa: E402

APP = QApplication.instance() or QApplication(sys.argv)

from soft_shade_support import far_apart, groove_rows, strengths  # noqa: E402
from whisperwriter import icons  # noqa: E402
from whisperwriter.ui.widgets import groove, soft_shade  # noqa: E402

FLOOR, WALL, RIM, INK, INK_WALL = '#5C9AD1', '#10304F', '#FFFFFF', '#AEAEAE', '#424242'
GROUND = '#336633'


def make(width=60, height=8, radius=4, fill=30, depth=None):
    return groove.groove_image(width, height, radius, fill, (FLOOR, WALL), (INK, INK_WALL), RIM, depth)


def on_ground(image):
    out = QImage(image.size(), QImage.Format_RGB32)
    out.fill(QColor(GROUND))
    painter = QPainter(out)
    painter.drawImage(0, 0, image)
    painter.end()
    return out


def column(image, x):
    """The colours of one pixel column, top to bottom, on GROUND."""
    laid = on_ground(image)
    return [laid.pixelColor(x, y) for y in range(laid.height())]


class Depth(unittest.TestCase):
    def test_the_depth_is_a_quarter_of_the_height_rounded_up_and_at_least_one_pixel(self):
        self.assertEqual([groove.depth_for(h) for h in (1, 2, 3, 7, 8, 11, 12)],
                         [1, 1, 1, 2, 2, 3, 3])

    def test_the_picture_has_room_for_all_of_the_rim(self):
        self.assertEqual([soft_shade.reach(d) for d in (1, 2, 3, 4)], [1, 3, 5, 6])
        self.assertEqual([len(strengths(d)) for d in (1, 2, 3, 4)], [1, 3, 5, 6], 'control')
        for height in (3, 6, 8, 9, 12, 16):
            image = make(height=height, radius=2)
            self.assertEqual(image.height(), groove.extent_for(height))
            self.assertEqual(image.height(), height + soft_shade.reach(groove.depth_for(height)))


class TheStack(unittest.TestCase):
    def test_a_column_reads_wall_floor_rim_the_wall_and_the_rim_fading(self):
        for height in (7, 8, 12, 16):
            image, depth = make(height=height), groove.depth_for(height)
            for x, floor, wall in ((15, FLOOR, WALL), (45, INK, INK_WALL)):
                got = column(image, x)
                self.assertEqual(far_apart(got, groove_rows(height, depth, floor, wall, RIM, GROUND)), [],
                                 (height, x))
                # crisp at its own edges: whole at the first row of each
                self.assertEqual(got[0], QColor(wall), (height, x))
                self.assertLessEqual(max(abs(a - 255) for a in got[height].getRgb()[:3]), 1, (height, x))

    def test_one_pixel_deep_there_is_no_fade(self):
        image = make(height=4, radius=2)
        self.assertEqual(groove.depth_for(4), 1)
        self.assertEqual(column(image, 15), [QColor(c) for c in (WALL, FLOOR, FLOOR, FLOOR, RIM)])

    def test_the_fill_ends_at_the_pixel_it_says(self):
        image = make(height=8, fill=30)
        row = 6      # a floor row, below the wall
        self.assertEqual(image.pixelColor(29, row).name().upper(), FLOOR)
        self.assertEqual(image.pixelColor(30, row).name().upper(), INK)

    def test_no_fill_is_all_track_and_full_fill_is_all_groove(self):
        for fill, floor, wall in ((0, INK, INK_WALL), (60, FLOOR, WALL)):
            image = make(fill=fill)
            for x in range(8, 52):
                self.assertEqual(far_apart(column(image, x), groove_rows(8, 2, floor, wall, RIM, GROUND)), [])

    def test_the_end_caps_are_round_and_the_corners_are_clear(self):
        image = make(width=60, height=8, radius=4, fill=60)
        self.assertEqual(image.pixelColor(0, 0).alpha(), 0)
        self.assertEqual(image.pixelColor(59, 0).alpha(), 0)
        self.assertEqual(image.pixelColor(30, 0).alpha(), 255)

    def test_the_rim_under_a_cap_follows_the_cap(self):
        image = make(width=60, height=8, radius=4, fill=60)
        # white below the middle, less at the far corner, and nothing of it there in the last row
        self.assertGreater(image.pixelColor(30, 8).alpha(), 250)
        self.assertLess(image.pixelColor(0, 8).alpha(), 80)
        self.assertGreater(image.pixelColor(30, 10).alpha(), 0)
        self.assertEqual(image.pixelColor(0, 10).alpha(), 0)


class Kept(unittest.TestCase):
    def test_a_moving_fill_draws_no_shade_anew(self):
        groove._bar.cache_clear()
        with mock.patch.object(soft_shade, 'faded', wraps=soft_shade.faded) as made:
            for fill in range(61):
                make(fill=fill)
        self.assertEqual(made.call_count, 2, 'the track and the filled groove')


class OneRecipe(unittest.TestCase):
    """The maintainer's rule "Shadows fade": what the program engraves takes its shade from one place."""

    def test_the_grooves_and_the_logos_fade_through_the_one_helper(self):
        groove._bar.cache_clear()
        icons._logo_images.pop((32, 0.0), None)
        tones = icons.round_engraved_tones(QColor('#E8E8E8'))
        for name, draw in (('bar', lambda: make()),
                           ('ring', lambda: groove.ring_groove_image(101, 40, 8, FLOOR, WALL, RIM)),
                           ("the round label's logo", lambda: icons.round_engraved_logo_pixmap(80, 1.0, tones, 2.6)),
                           ("the bar label's logo", lambda: icons.engraved_logo_pixmap(40, 2.0, INK, RIM)),
                           ("the transcript box's logo", lambda: icons.engraved_glyph_image(64, 2, 0.0, INK, RIM)),
                           ("the program's logo", lambda: icons._logo_image(32, 0.0, 0.0))):
            with mock.patch.object(soft_shade, 'faded', wraps=soft_shade.faded) as made:
                draw()
            self.assertGreater(made.call_count, 0, name)

    def test_it_is_whole_for_half_the_depth_and_fades_over_one(self):
        """A straight edge 40 px deep, against the recipe worked out by itself."""
        def edge(way):
            image = QImage(1, 100, QImage.Format_ARGB32_Premultiplied)
            image.fill(Qt.transparent)
            painter = QPainter(image)
            painter.fillRect(0, round(way), 1, 100, Qt.black)
            painter.end()
            return image

        shifted = soft_shade.faded(edge, 40, steps=17)      # (a 17th of 255 is a whole number too)
        got = [1 - shifted.pixelColor(0, y).alphaF() for y in range(len(strengths(40)))]
        self.assertLess(max(abs(a - b) for a, b in zip(got, strengths(40))), 0.06)
        self.assertEqual(got[:20], [1.0] * 20)


class Ring(unittest.TestCase):
    """#297: the same engraving along a circle, lit from straight above."""

    SIZE, RADIUS, WIDTH = 101, 40, 8            # the ring reaches from 36 to 44 px from the middle

    def ring(self):
        return groove.ring_groove_image(self.SIZE, self.RADIUS, self.WIDTH, FLOOR, WALL, RIM)

    def test_the_shade_and_the_rim_are_where_the_light_from_above_puts_them(self):
        middle = column(self.ring(), 50)
        wanted = groove_rows(8, 2, FLOOR, WALL, RIM, GROUND)
        # the picture's middle is at 50.5, so the ring's edges are half way through a pixel: compare the
        # rows inside, a row further in than the straight groove's
        for name, first in (('the upper half', 7), ('the lower half', 87)):
            rows = middle[first:first + 11]
            self.assertLess(rows[0].blue(), 120, name)                          # the wall, on top
            self.assertEqual(rows[4], QColor(FLOOR), name)
            self.assertGreater(min(rows[8].getRgb()[:3]), 240, name)            # the rim, below
            greens = [c.green() for c in rows[0:5]]
            self.assertEqual(greens, sorted(greens), f'{name}: the wall fades into the floor')
            reds = [c.red() for c in rows[8:]]
            self.assertEqual(reds, sorted(reds, reverse=True), f'{name}: the rim fades into the ground')
            self.assertGreater(len(set(reds)), 2, name)
        self.assertEqual(QColor(wanted[4]), QColor(FLOOR), 'control')

    def test_at_the_sides_there_is_neither(self):
        laid = on_ground(self.ring())
        for first in (8, 88):
            for x in range(first, first + 5):
                self.assertEqual(laid.pixelColor(x, 50), QColor(FLOOR), x)

    def test_both_halves_mirror_each_other_and_the_middle_is_clear(self):
        image = self.ring()
        turned = image.flipped(Qt.Horizontal)       # (held: constBits does not keep it)
        self.assertLessEqual(max(abs(a - b) for a, b in zip(bytes(image.constBits()), bytes(turned.constBits()))),
                             16)                    # (where the wall runs out)
        self.assertEqual(image.pixelColor(50, 50).alpha(), 0)


if __name__ == '__main__':
    unittest.main()
