# Copyright 2026 Iblis Lin <iblis@apache.org>
# SPDX-License-Identifier: Apache-2.0
"""
ui.widgets.groove (0.3.0 #60): a groove carved into a surface and lit from above, the logo's
engraving (assets/logo/README.md, "The engraving") drawn at device-pixel resolution.

With M the groove's mask and S the same mask shifted DOWN by d = a quarter of the groove's height
(rounded up), a vertical line through the middle of the groove reads, top to bottom: the upper
inner wall (M and not S, d tall), the floor (the rest of M) and a white rim (S and not M,
d tall). The unfilled
track is the same groove in one engraved grey: the rim under the grey, no wall.

Run: QT_QPA_PLATFORM=offscreen ~/venv/whisper-nib-314/bin/python -m unittest tests.test_groove
"""
import os
import sys
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import sandboxed  # noqa: E402,F401
import os
import sys
import unittest

REPO = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(REPO, 'src'))
os.environ.setdefault('QT_QPA_PLATFORM', 'offscreen')

from PySide6.QtCore import Qt  # noqa: E402
from PySide6.QtGui import QColor  # noqa: E402
from PySide6.QtWidgets import QApplication  # noqa: E402

APP = QApplication.instance() or QApplication(sys.argv)

from whisperwriter.ui.widgets import groove  # noqa: E402

FLOOR, WALL, RIM, INK = '#5C9AD1', '#10304F', '#FFFFFF', '#AEAEAE'


def make(width=60, height=8, radius=4, fill=30, depth=None):
    return groove.groove_image(width, height, radius, fill, FLOOR, WALL, RIM, INK, depth=depth)


def column(image, x):
    """The colours of one pixel column, top to bottom, as '#rrggbb' (None when transparent)."""
    out = []
    for y in range(image.height()):
        c = image.pixelColor(x, y)
        out.append(None if c.alpha() == 0 else c.name().upper())
    return out


class Depth(unittest.TestCase):
    def test_the_depth_is_a_quarter_of_the_height_rounded_up_and_at_least_one_pixel(self):
        self.assertEqual([groove.depth_for(h) for h in (1, 2, 3, 7, 8, 11, 12)],
                         [1, 1, 1, 2, 2, 3, 3])


class TheStack(unittest.TestCase):
    def test_the_picture_is_the_groove_and_its_rim(self):
        image = make(width=60, height=8)
        self.assertEqual((image.width(), image.height()), (60, 8 + 2))

    def test_a_filled_column_reads_wall_floor_rim(self):
        image = make(height=8, fill=30)
        self.assertEqual(column(image, 15),
                         [WALL] * 2 + [FLOOR] * 6 + [RIM] * 2)

    def test_an_unfilled_column_is_the_grey_over_its_rim(self):
        image = make(height=8, fill=30)
        self.assertEqual(column(image, 45), [INK] * 8 + [RIM] * 2)

    def test_an_odd_height_still_has_a_whole_number_of_rows_in_each_layer(self):
        image = make(height=7, fill=30)
        self.assertEqual(column(image, 15), [WALL] * 2 + [FLOOR] * 5 + [RIM] * 2)

    def test_the_fill_ends_at_the_pixel_it_says(self):
        image = make(height=8, fill=30)
        row = 6      # a floor row, below the wall
        self.assertEqual(image.pixelColor(29, row).name().upper(), FLOOR)
        self.assertEqual(image.pixelColor(30, row).name().upper(), INK)

    def test_no_fill_is_all_track_and_full_fill_is_all_groove(self):
        empty, full = make(fill=0), make(fill=60)
        every = lambda image: {image.pixelColor(x, y).name().upper()  # noqa: E731
                               for x in range(8, 52) for y in range(image.height())
                               if image.pixelColor(x, y).alpha()}
        self.assertEqual(every(empty), {INK, RIM})
        self.assertEqual(every(full), {WALL, FLOOR, RIM})

    def test_the_end_caps_are_round_and_the_corners_are_clear(self):
        image = make(width=60, height=8, radius=4, fill=60)
        self.assertEqual(image.pixelColor(0, 0).alpha(), 0)
        self.assertEqual(image.pixelColor(59, 0).alpha(), 0)
        self.assertEqual(image.pixelColor(30, 0).alpha(), 255)

    def test_the_rim_under_a_cap_follows_the_cap(self):
        image = make(width=60, height=8, radius=4, fill=60)
        # the bottom row of the picture: transparent at the far corner, white mid-way
        self.assertEqual(image.pixelColor(0, image.height() - 1).alpha(), 0)
        self.assertEqual(image.pixelColor(30, image.height() - 1).name().upper(), RIM)


class Crisp(unittest.TestCase):
    def test_every_interior_pixel_is_exactly_one_of_the_colours_with_no_blending(self):
        image = make(width=120, height=11, radius=5, fill=70)
        seen = set()
        for y in range(image.height()):
            for x in range(8, image.width() - 8):          # clear of the caps' antialiasing
                c = image.pixelColor(x, y)
                self.assertEqual(c.alpha(), 255, (x, y))
                seen.add(c.name().upper())
        self.assertEqual(seen, {WALL, FLOOR, RIM, INK})

    def test_it_is_at_the_pixel_size_it_was_asked_for_whatever_the_ratio(self):
        for height in (6, 8, 9, 12, 16):
            with self.subTest(height=height):
                image = make(height=height, radius=2)
                self.assertEqual(image.height(), height + groove.depth_for(height))



class Ring(unittest.TestCase):
    """#297: the same engraving along a circle, lit from straight above."""

    SIZE, RADIUS, WIDTH = 101, 40, 8            # the ring reaches from 36 to 44 px from the middle

    def ring(self, wall=WALL):
        return groove.ring_groove_image(self.SIZE, self.RADIUS, self.WIDTH, FLOOR, wall, RIM)

    def across(self, image, side):
        """The layers met on the way out from the middle, at the top, the bottom, the left or right."""
        names = {QColor(c).name(): n for c, n in ((FLOOR, 'floor'), (WALL, 'wall'), (RIM, 'rim'))}
        dx, dy = {'top': (0, -1), 'bottom': (0, 1), 'left': (-1, 0), 'right': (1, 0)}[side]
        seen = []
        for r in range(28, 50):
            c = image.pixelColor(50 + dx * r, 50 + dy * r)
            name = names.get(c.name()) if c.alpha() == 255 else None
            if name and (not seen or seen[-1] != name):
                seen.append(name)
        return seen

    def test_the_shade_and_the_rim_are_where_the_light_from_above_puts_them(self):
        image = self.ring()
        self.assertEqual(self.across(image, 'top'), ['rim', 'floor', 'wall'])
        self.assertEqual(self.across(image, 'bottom'), ['wall', 'floor', 'rim'])
        for side in ('left', 'right'):
            self.assertEqual(self.across(image, side), ['floor'], side)

    def test_a_track_has_a_rim_and_no_wall(self):
        image = self.ring(wall=None)
        self.assertEqual(self.across(image, 'top'), ['rim', 'floor'])
        self.assertEqual(self.across(image, 'bottom'), ['floor', 'rim'])

    def test_both_halves_mirror_each_other_and_the_middle_is_clear(self):
        image = self.ring()
        turned = image.flipped(Qt.Horizontal)       # (held: constBits does not keep it)
        self.assertLessEqual(max(abs(a - b) for a, b in zip(bytes(image.constBits()), bytes(turned.constBits()))),
                             16)                    # (four pixels, where the wall runs out)
        self.assertEqual(image.pixelColor(50, 50).alpha(), 0)


if __name__ == '__main__':
    unittest.main()
