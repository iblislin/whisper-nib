# Copyright 2026 Iblis Lin <iblis@apache.org>
# SPDX-License-Identifier: Apache-2.0
"""
#254: ui/label_place.py, the one calculation of where the status label and what stands beside it go.
A place is a share of the free room on each axis (0: against the left / top edge, 1: the other one,
.5: centred), and the four positions of `misc.status_position` are four such places.

The tables below are literals on purpose: they were taken, with a probe, from the label's code as it
was before it used this module (`_anchor_for` / `_place`, `round_label.centre_of`, a margin of
9 px), so that they are no second copy of the rule under test.

Run:  QT_QPA_PLATFORM=offscreen ~/venv/whisper-nib-314/bin/python -m unittest tests.test_label_place
"""
import os
import sys
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import sandboxed  # noqa: E402,F401
import re
import unittest

REPO = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(REPO, 'src'))

from PySide6.QtCore import QPoint, QRect, QSize  # noqa: E402

from whisperwriter.ui import label_place  # noqa: E402

FIXED = ('top', 'bottom', 'left', 'right')
MARGIN = 9
# (area, size, the label's top left at top, bottom, left, right)
TABLE = (
    ((0, 0, 1920, 1032), (250, 40), ((834, 9), (834, 983), (9, 495), (1661, 495))),
    ((0, 0, 1920, 1032), (251, 41), ((834, 9), (834, 982), (9, 495), (1660, 495))),
    ((0, 0, 1920, 1032), (168, 40), ((875, 9), (875, 983), (9, 495), (1743, 495))),
    ((0, 0, 1920, 1032), (169, 39), ((875, 9), (875, 984), (9, 496), (1742, 496))),
    ((0, 0, 1921, 1033), (250, 40), ((835, 9), (835, 984), (9, 496), (1662, 496))),
    ((0, 0, 1921, 1033), (251, 41), ((835, 9), (835, 983), (9, 496), (1661, 496))),
    ((0, 0, 1921, 1033), (168, 40), ((876, 9), (876, 984), (9, 496), (1744, 496))),
    ((0, 0, 1921, 1033), (169, 39), ((876, 9), (876, 985), (9, 497), (1743, 497))),
    ((0, 0, 1366, 720), (250, 40), ((557, 9), (557, 671), (9, 339), (1107, 339))),
    ((0, 0, 1366, 720), (251, 41), ((557, 9), (557, 670), (9, 339), (1106, 339))),
    ((0, 0, 1366, 720), (168, 40), ((598, 9), (598, 671), (9, 339), (1189, 339))),
    ((0, 0, 1366, 720), (169, 39), ((598, 9), (598, 672), (9, 340), (1188, 340))),
    ((0, 0, 1365, 719), (250, 40), ((557, 9), (557, 670), (9, 339), (1106, 339))),
    ((0, 0, 1365, 719), (251, 41), ((557, 9), (557, 669), (9, 339), (1105, 339))),
    ((0, 0, 1365, 719), (168, 40), ((598, 9), (598, 670), (9, 339), (1188, 339))),
    ((0, 0, 1365, 719), (169, 39), ((598, 9), (598, 671), (9, 340), (1187, 340))),
    ((48, 0, 1872, 1080), (250, 40), ((858, 9), (858, 1031), (57, 519), (1661, 519))),
    ((48, 0, 1872, 1080), (251, 41), ((858, 9), (858, 1030), (57, 519), (1660, 519))),
    ((48, 0, 1872, 1080), (168, 40), ((899, 9), (899, 1031), (57, 519), (1743, 519))),
    ((48, 0, 1872, 1080), (169, 39), ((899, 9), (899, 1032), (57, 520), (1742, 520))),
    ((0, 33, 1919, 1047), (250, 40), ((834, 42), (834, 1031), (9, 536), (1660, 536))),
    ((0, 33, 1919, 1047), (251, 41), ((834, 42), (834, 1030), (9, 536), (1659, 536))),
    ((0, 33, 1919, 1047), (168, 40), ((875, 42), (875, 1031), (9, 536), (1742, 536))),
    ((0, 33, 1919, 1047), (169, 39), ((875, 42), (875, 1032), (9, 537), (1741, 537))),
    ((-1920, 0, 1920, 1032), (250, 40), ((-1085, 9), (-1085, 983), (-1911, 495), (-259, 495))),
    ((-1920, 0, 1920, 1032), (251, 41), ((-1085, 9), (-1085, 982), (-1911, 495), (-260, 495))),
    ((-1920, 0, 1920, 1032), (168, 40), ((-1044, 9), (-1044, 983), (-1911, 495), (-177, 495))),
    ((-1920, 0, 1920, 1032), (169, 39), ((-1044, 9), (-1044, 984), (-1911, 496), (-178, 496))),
    ((-1921, 0, 1921, 1033), (250, 40), ((-1086, 9), (-1086, 984), (-1912, 496), (-259, 496))),
    ((-1921, 0, 1921, 1033), (251, 41), ((-1086, 9), (-1086, 983), (-1912, 496), (-260, 496))),
    ((-1921, 0, 1921, 1033), (168, 40), ((-1045, 9), (-1045, 984), (-1912, 496), (-177, 496))),
    ((-1921, 0, 1921, 1033), (169, 39), ((-1045, 9), (-1045, 985), (-1912, 497), (-178, 497))),
    ((0, -1081, 1920, 1033), (250, 40), ((834, -1072), (834, -97), (9, -585), (1661, -585))),
    ((0, -1081, 1920, 1033), (251, 41), ((834, -1072), (834, -98), (9, -585), (1660, -585))),
    ((0, -1081, 1920, 1033), (168, 40), ((875, -1072), (875, -97), (9, -585), (1743, -585))),
    ((0, -1081, 1920, 1033), (169, 39), ((875, -1072), (875, -96), (9, -584), (1742, -584))),
    ((-1365, -767, 1365, 719), (250, 40), ((-808, -758), (-808, -97), (-1356, -428), (-259, -428))),
    ((-1365, -767, 1365, 719), (251, 41), ((-808, -758), (-808, -98), (-1356, -428), (-260, -428))),
    ((-1365, -767, 1365, 719), (168, 40), ((-767, -758), (-767, -97), (-1356, -428), (-177, -428))),
    ((-1365, -767, 1365, 719), (169, 39), ((-767, -758), (-767, -96), (-1356, -427), (-178, -427))),
    ((0, 0, 1080, 1872), (250, 40), ((414, 9), (414, 1823), (9, 915), (821, 915))),
    ((0, 0, 1080, 1872), (251, 41), ((414, 9), (414, 1822), (9, 915), (820, 915))),
    ((0, 0, 1080, 1872), (168, 40), ((455, 9), (455, 1823), (9, 915), (903, 915))),
    ((0, 0, 1080, 1872), (169, 39), ((455, 9), (455, 1824), (9, 916), (902, 916))),
    ((1920, -5, 1081, 1871), (250, 40), ((2335, 4), (2335, 1817), (1929, 910), (2742, 910))),
    ((1920, -5, 1081, 1871), (251, 41), ((2335, 4), (2335, 1816), (1929, 910), (2741, 910))),
    ((1920, -5, 1081, 1871), (168, 40), ((2376, 4), (2376, 1817), (1929, 910), (2824, 910))),
    ((1920, -5, 1081, 1871), (169, 39), ((2376, 4), (2376, 1818), (1929, 911), (2823, 911))),
)
# (area, half the square of the disc and its ripples, the disc's centre at top, bottom, left, right)
ROUND = (
    ((0, 0, 1920, 1032), 94, ((959, 94), (959, 938), (94, 515), (1826, 515))),
    ((0, 0, 1920, 1032), 137, ((959, 137), (959, 895), (137, 515), (1783, 515))),
    ((0, 0, 1921, 1033), 94, ((960, 94), (960, 939), (94, 516), (1827, 516))),
    ((0, 0, 1921, 1033), 137, ((960, 137), (960, 896), (137, 516), (1784, 516))),
    ((0, 0, 1366, 720), 94, ((682, 94), (682, 626), (94, 359), (1272, 359))),
    ((0, 0, 1366, 720), 137, ((682, 137), (682, 583), (137, 359), (1229, 359))),
    ((0, 0, 1365, 719), 94, ((682, 94), (682, 625), (94, 359), (1271, 359))),
    ((0, 0, 1365, 719), 137, ((682, 137), (682, 582), (137, 359), (1228, 359))),
    ((48, 0, 1872, 1080), 94, ((983, 94), (983, 986), (142, 539), (1826, 539))),
    ((48, 0, 1872, 1080), 137, ((983, 137), (983, 943), (185, 539), (1783, 539))),
    ((0, 33, 1919, 1047), 94, ((959, 127), (959, 986), (94, 556), (1825, 556))),
    ((0, 33, 1919, 1047), 137, ((959, 170), (959, 943), (137, 556), (1782, 556))),
    ((-1920, 0, 1920, 1032), 94, ((-960, 94), (-960, 938), (-1826, 515), (-94, 515))),
    ((-1920, 0, 1920, 1032), 137, ((-960, 137), (-960, 895), (-1783, 515), (-137, 515))),
    ((-1921, 0, 1921, 1033), 94, ((-961, 94), (-961, 939), (-1827, 516), (-94, 516))),
    ((-1921, 0, 1921, 1033), 137, ((-961, 137), (-961, 896), (-1784, 516), (-137, 516))),
    ((0, -1081, 1920, 1033), 94, ((959, -987), (959, -142), (94, -565), (1826, -565))),
    ((0, -1081, 1920, 1033), 137, ((959, -944), (959, -185), (137, -565), (1783, -565))),
    ((-1365, -767, 1365, 719), 94, ((-683, -673), (-683, -142), (-1271, -408), (-94, -408))),
    ((-1365, -767, 1365, 719), 137, ((-683, -630), (-683, -185), (-1228, -408), (-137, -408))),
    ((0, 0, 1080, 1872), 94, ((539, 94), (539, 1778), (94, 935), (986, 935))),
    ((0, 0, 1080, 1872), 137, ((539, 137), (539, 1735), (137, 935), (943, 935))),
    ((1920, -5, 1081, 1871), 94, ((2460, 89), (2460, 1772), (2014, 930), (2907, 930))),
    ((1920, -5, 1081, 1871), 137, ((2460, 132), (2460, 1729), (2057, 930), (2864, 930))),
)


class TodaysPixels(unittest.TestCase):
    def test_the_four_positions_are_todays_pixels(self):
        for area, size, points in TABLE:
            for name, point in zip(FIXED, points):
                got = label_place.spot(QRect(*area), MARGIN, label_place.PLACES[name], QSize(*size))
                self.assertEqual(got, QPoint(*point), (area, size, name))
        for area, half, centres in ROUND:      # a disc: a square around it, without the margin
            for name, centre in zip(FIXED, centres):
                got = label_place.spot(QRect(*area), 0, label_place.PLACES[name],
                                       QSize(2 * half, 2 * half))
                self.assertEqual(got + QPoint(half, half), QPoint(*centre), (area, half, name))


# (first, length): small ones, so that every width and every pixel can be tried
RANGES = ((9, 40), (0, 41), (57, 100), (-331, 101), (9, 250), (-1911, 333))
SHARES = tuple(i / 97 for i in range(98))       # .5 is not among them: 97 is odd


class Along(unittest.TestCase):
    def test_every_share_every_width_stays_in_the_range(self):
        for first, length in RANGES:
            for size in range(1, length + 1):
                for share in SHARES:
                    at = label_place.along(first, length, share, size)
                    self.assertTrue(first <= at <= first + length - size, (first, length, share, size, at))

    def test_a_wider_label_grows_by_the_shares(self):
        for first, length in RANGES:
            for share in SHARES + (.5,):
                for size in range(1, length):
                    step = (label_place.along(first, length, share, size)
                            - label_place.along(first, length, share, size + 1))
                    self.assertIn(step, (0, 1), (first, length, share, size))

    def test_a_dropped_label_comes_back_to_its_pixel(self):
        for first, length in RANGES:
            for size in (1, 2, 7, length // 3, length - 8, length - 1):
                for at in range(first, first + length - size + 1):
                    share = label_place.share_at(first, length, at, size)
                    self.assertTrue(0 <= share <= 1, share)
                    back = label_place.along(first, length, share, size)
                    self.assertLessEqual(abs(back - at), 1, (first, length, size, at, share))
                pixels = [label_place.along(first, length, share, size) for share in (0., .5, 1.)]
                for share, at in zip((0., .5, 1.), pixels):     # both ends and the middle: to the pixel
                    found = label_place.share_at(first, length, at, size)
                    self.assertEqual(label_place.along(first, length, found, size), at)
                    if len(set(pixels)) == 3:       # ... and the share itself, where they differ
                        self.assertEqual(found, share, (first, length, size))

    def test_the_way_back_on_a_screen_is_mostly_exact(self):
        misses = [at for at in range(9, 9 + 1902 - 251 + 1)
                  if label_place.along(9, 1902, label_place.share_at(9, 1902, at, 251), 251) != at]
        self.assertEqual(misses, [])

    def test_a_label_as_wide_as_the_range_is_where_it_was(self):
        # no room: the fixed positions keep what the rule gives, 1 px off the range for .5 and 1
        for first, length in RANGES:
            centred = first + (length - 1) // 2 - length // 2 if first >= 0 else None
            self.assertEqual(label_place.along(first, length, 0., length), first)
            if centred is not None:             # today's centre().x() - width // 2
                self.assertEqual(label_place.along(first, length, .5, length), centred)
            self.assertTrue(first - 1 <= label_place.along(first, length, .31, length) <= first)

    def test_a_label_wider_than_the_range(self):
        # there is no place where it fits: it is not clamped, it hangs over by the same shares
        self.assertEqual(label_place.along(9, 100, 0., 140), 9)
        self.assertEqual(label_place.along(9, 100, 1., 140), 9 + 100 - 140)
        self.assertEqual(label_place.along(9, 100, .5, 140), 58 - 70)      # centre().x() - width // 2
        self.assertLess(label_place.along(9, 100, .25, 140), 9)
        self.assertGreater(label_place.along(9, 100, .25, 140), 9 + 100 - 140)
        at = label_place.along(9, 100, .25, 140)
        self.assertEqual(label_place.along(9, 100, label_place.share_at(9, 100, at, 140), 140), at)


class ThePlaceOnAScreen(unittest.TestCase):
    AREA = QRect(-100, 50, 1000, 600)

    def test_the_way_back_is_limited_to_the_range(self):
        size = QSize(200, 40)
        for place in ((0., 0.), (1., 1.), (.5, .5), (.31, .77)):
            place = label_place.Place(*place)
            top_left = label_place.spot(self.AREA, 9, place, size)
            back = label_place.place_at(self.AREA, 9, top_left, size)
            self.assertEqual(label_place.spot(self.AREA, 9, back, size), top_left, place)
        self.assertEqual(label_place.place_at(self.AREA, 9, QPoint(-5000, -5000), size), (0., 0.))
        self.assertEqual(label_place.place_at(self.AREA, 9, QPoint(5000, 5000), size), (1., 1.))

    def test_steps_of_one_pixel_cross_the_whole_range(self):
        # one share too coarse for its pixel, and an arrow key would stop there for good
        for area in (QRect(-331, 0, 340, 110), QRect(0, 0, 1920, 1032)):
            for size in (QSize(17, 9), QSize(251, 40), QSize(311, 91)):
                room = area.width() - 18 - size.width()
                for step, start in ((1, 0.), (-1, 1.)):
                    place = label_place.Place(start, .31)
                    corner = label_place.spot(area, 9, place, size)
                    for _ in range(room):
                        place = label_place.stepped(area, 9, place, size, step, 0)
                        corner += QPoint(step, 0)
                        self.assertEqual(label_place.spot(area, 9, place, size), corner, (size, step))
                        self.assertEqual(place.y, .31)
                    self.assertEqual(place.x, 1. - start, (size, step))
                    self.assertEqual(label_place.stepped(area, 9, place, size, step, 0), place)

    def test_near_a_fixed_share_it_goes_there(self):
        size = QSize(200, 40)
        for x in (0., .5, 1.):
            corner = label_place.spot(self.AREA, 9, label_place.Place(x, .2), size)
            for off in (-8, 8):
                place = label_place.place_near(self.AREA, 9, corner + QPoint(off, 0), size, 8)
                self.assertEqual(place.x, x, off)
                self.assertEqual(label_place.spot(self.AREA, 9, place, size), corner, off)
            off = -9 if x else 9
            place = label_place.place_near(self.AREA, 9, corner + QPoint(off, 0), size, 8)
            self.assertEqual(label_place.spot(self.AREA, 9, place, size), corner + QPoint(off, 0))
        self.assertEqual(label_place.place_near(self.AREA, 9, QPoint(-5000, 5000), size, 0), (0., 1.))

    def test_the_box_is_above_only_below_the_middle(self):
        for y, above in ((0., False), (.5, False), (.50001, True), (1., True)):
            self.assertEqual(label_place.box_above(label_place.Place(.5, y)), above, y)
        for x, left in ((0., False), (.5, False), (.50001, True), (1., True)):
            self.assertEqual(label_place.text_on_left(label_place.Place(x, .5)), left, x)

    def test_read_place(self):
        default = label_place.DEFAULT_PLACE
        nan, inf = float('nan'), float('inf')
        for value in (None, 'top', 3, [0.1, 0.2], {}, {'x': .1}, {'y': .1}, {'x': '0.1', 'y': .2},
                      {'x': True, 'y': .2}, {'x': .1, 'y': nan}, {'x': inf, 'y': .2},
                      {'x': -0.1, 'y': .2}, {'x': .1, 'y': 1.1}):
            self.assertEqual(label_place.read_place(value), default, value)
        self.assertEqual(label_place.read_place({'x': .31, 'y': .77}), (.31, .77))
        self.assertEqual(label_place.read_place({'x': 0, 'y': 1}), (0., 1.))
        self.assertIsInstance(label_place.read_place({'x': 0, 'y': 1}).y, float)

    def test_place_for_a_position(self):
        custom = label_place.Place(.31, .77)
        for name in FIXED:
            self.assertEqual(label_place.place_for(name, custom), label_place.PLACES[name])
        self.assertEqual(label_place.place_for(label_place.CUSTOM, custom), custom)
        for value in ('middle', None, 3):
            self.assertEqual(label_place.place_for(value, custom), label_place.DEFAULT_PLACE)


SOURCES = ('rec_indicator.py', 'round_label.py')
# a place computed by hand: the screen's centre, half a label's width, a side chosen by its name
BY_HAND = re.compile(r"screen\w*(\(\))?\.center\(\)|\bwidth // 2\b|== 'bottom'|== 'right'")


class OnlyOneFormula(unittest.TestCase):
    def test_the_scan_finds_such_a_line(self):
        for line in ('middle = screen.center()', 'x - width // 2', "if position == 'bottom':",
                     'return screen.center().x()'):
            self.assertRegex(line, BY_HAND)

    def test_nobody_else_computes_a_place(self):
        found = []
        for name in SOURCES:
            path = os.path.join(REPO, 'src', 'whisperwriter', 'ui', name)
            with open(path, encoding='utf-8') as f:
                found += [(name, number, line.strip()) for number, line in enumerate(f, 1)
                          if BY_HAND.search(line)]
        self.assertEqual(found, [])


if __name__ == '__main__':
    unittest.main()
