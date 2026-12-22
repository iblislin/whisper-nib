# Copyright 2026 Iblis Lin <iblis@apache.org>
# SPDX-License-Identifier: Apache-2.0
"""
#77, narrowed by #124: the two ACTIVE tray pictures are white line art on a SOLID rounded square
with no outer border (transcribing: Fomantic's primary blue; recording: red). src/whisperwriter/
tray_icon.py draws them and tools/tray_icon_sketches.py renders the same function. The idle
picture is the 0.3.0 logo icon (tray.logo_icon, pinned in tests/test_tray.py), never a square.

Run:  QT_QPA_PLATFORM=offscreen ~/venv/whisper-nib-314/bin/python -m unittest tests.test_tray_icon
"""
import os
import sys
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import sandboxed  # noqa: E402,F401
import unittest

os.environ.setdefault('QT_QPA_PLATFORM', 'offscreen')
REPO = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(REPO, 'src'))

from PySide6.QtGui import QColor  # noqa: E402
from PySide6.QtWidgets import QApplication  # noqa: E402

APP = QApplication.instance() or QApplication(sys.argv)

from whisperwriter import icons  # noqa: E402
from whisperwriter import tray_icon  # noqa: E402
from whisperwriter.ui import tokens  # noqa: E402

LOGICAL_SIZES = (16, 20, 24, 32)
SCALES = (1.0, 1.25, 1.5, 2.0)
EXPECTED = {'recording': tokens.RED, 'transcribing': tokens.PRIMARY}


def physical_sizes():
    return sorted({round(size * scale) for size in LOGICAL_SIZES for scale in SCALES})


def rgb(colour):
    return colour.red(), colour.green(), colour.blue()


def ring(image):
    """Every pixel of the outermost ring of the image."""
    n = image.width()
    return [(x, y) for x in range(n) for y in range(n) if x in (0, n - 1) or y in (0, n - 1)]


def near(a, b, tolerance):
    return all(abs(p - q) <= tolerance for p, q in zip(a, b))


class EveryStateAtEverySize(unittest.TestCase):
    def each(self):
        for state, colour in EXPECTED.items():
            for physical in physical_sizes():
                image = tray_icon.render_image(state, physical)
                self.assertEqual((image.width(), image.height()), (physical, physical))
                yield state, QColor(colour), physical, image

    def test_the_sizes_cover_every_logical_size_at_every_scale(self):
        # control: the loop below really visits these (16, 20, 24 and 32 at 1.0 to 2.0)
        self.assertEqual(physical_sizes(), [16, 20, 24, 25, 30, 32, 36, 40, 48, 64])

    def test_the_middle_of_each_edge_is_the_opaque_background_colour(self):
        for state, colour, physical, image in self.each():
            mid = physical // 2
            for x, y in ((0, mid), (physical - 1, mid), (mid, 0), (mid, physical - 1)):
                pixel = image.pixelColor(x, y)
                self.assertEqual((pixel.alpha(), rgb(pixel)), (255, rgb(colour)),
                                 (state, physical, x, y))

    def test_the_centre_is_not_the_background_but_white_line_art_is_present(self):
        # a line a device pixel thick is not fully white at 16 px (the stroke covers 0.8 px of
        # it): "line art" is a pixel at least half way from the background to white
        white = QColor(icons.LOGO_HIGHLIGHT)
        for state, colour, physical, image in self.each():
            half = sum(abs(w - c) for w, c in zip(rgb(white), rgb(colour))) / 2
            inked = sum(1 for x in range(physical) for y in range(physical)
                        if image.pixelColor(x, y).alpha() == 255
                        and sum(abs(w - p) for w, p in zip(rgb(white), rgb(image.pixelColor(x, y))))
                        <= half)
            self.assertGreaterEqual(inked, 3, (state, physical))
            whitest = max(sum(rgb(image.pixelColor(x, y)))
                          for x in range(physical) for y in range(physical)
                          if image.pixelColor(x, y).alpha() == 255)
            self.assertGreater(whitest, sum(rgb(colour)) + (3 * 255 - sum(rgb(colour))) * 0.6,
                               (state, physical))

    def test_the_corners_are_transparent_so_the_square_is_rounded(self):
        for state, colour, physical, image in self.each():
            n = physical - 1
            for x, y in ((0, 0), (n, 0), (0, n), (n, n)):
                self.assertEqual(image.pixelColor(x, y).alpha(), 0, (state, physical, x, y))

    def test_there_is_no_outer_border(self):
        # the outermost ring is the background colour or transparent: never a darker (or any
        # other) outline. A pixel the curve covers only in part keeps the background's colour
        # with a lower alpha; the art never reaches the ring.
        for state, colour, physical, image in self.each():
            for x, y in ring(image):
                pixel = image.pixelColor(x, y)
                if pixel.alpha() == 255:
                    self.assertEqual(rgb(pixel), rgb(colour), (state, physical, x, y))
                elif pixel.alpha() >= 64:
                    self.assertTrue(near(rgb(pixel), rgb(colour), 6),
                                    (state, physical, x, y, rgb(pixel)))

    def test_one_pixel_in_from_the_edge_there_is_no_hairline_outline_either(self):
        # away from the corners the second column is still the background colour (a border drawn
        # inside the square would show up here)
        for state, colour, physical, image in self.each():
            mid = physical // 2
            inside = image.pixelColor(1, mid)
            self.assertEqual(inside.alpha(), 255, (state, physical))
            self.assertEqual(rgb(inside), rgb(colour), (state, physical))


class Colours(unittest.TestCase):
    def test_transcribing_is_the_primary_blue_and_recording_is_red(self):
        self.assertEqual(tray_icon.state_colour('transcribing'), QColor(tokens.PRIMARY))
        self.assertEqual(tray_icon.state_colour('recording'), QColor(tokens.RED))
        self.assertNotEqual(QColor(tokens.PRIMARY), QColor(tokens.RED), 'control')

    def test_transcribing_is_a_darker_blue_than_the_logo_so_it_tells_apart_from_idle(self):
        # #124: idle is the pale-blue logo; transcribing on the same blue was hard to tell apart
        def luminance(colour):
            return 0.2126 * colour.red() + 0.7152 * colour.green() + 0.0722 * colour.blue()
        self.assertLess(luminance(tray_icon.state_colour('transcribing')),
                        luminance(QColor(icons.LOGO_FLOOR)))
        self.assertNotEqual(tray_icon.state_colour('transcribing'), QColor(icons.LOGO_FLOOR))

    def test_idle_has_no_square_colour(self):
        with self.assertRaises(ValueError):
            tray_icon.state_colour('idle')

    def test_the_line_art_colour_is_the_logo_highlight(self):
        self.assertEqual(tray_icon.line_colour(), QColor(icons.LOGO_HIGHLIGHT))

    def test_the_radius_is_fomantics_4px_at_16px_scaled_with_the_icon(self):
        self.assertEqual(tray_icon.corner_radius(16), tokens.RADIUS_PX)
        self.assertEqual(tray_icon.corner_radius(32), 2 * tokens.RADIUS_PX)


class Pictures(unittest.TestCase):
    def test_the_active_states_are_recording_and_transcribing_only(self):
        self.assertEqual(tray_icon.ACTIVE_STATES, ('recording', 'transcribing'))
        self.assertEqual(set(EXPECTED), set(tray_icon.ACTIVE_STATES))

    def test_the_two_active_states_draw_different_pictures(self):
        for physical in physical_sizes():
            recording, transcribing = (tray_icon.render_image(s, physical)
                                       for s in tray_icon.ACTIVE_STATES)
            self.assertNotEqual(recording, transcribing, physical)

    def test_idle_and_unknown_states_are_not_drawn_here(self):
        # #124: idle is the 0.3.0 logo icon (tray.logo_icon); a square for idle must not come back
        for state in ('idle', 'something-else'):
            with self.assertRaises(ValueError):
                tray_icon.render_image(state, 32)
            with self.assertRaises(ValueError):
                tray_icon.make_icon(state)

    def test_the_icon_carries_a_picture_for_every_size_and_it_is_the_drawn_one(self):
        from PySide6.QtCore import QSize
        for state in tray_icon.ACTIVE_STATES:
            icon = tray_icon.make_icon(state)
            for physical in physical_sizes():
                self.assertIn(QSize(physical, physical), icon.availableSizes(), (state, physical))
                self.assertEqual(icon.pixmap(physical, physical).toImage(),
                                 tray_icon.render_image(state, physical), (state, physical))


class ArtworkByPhysicalSize(unittest.TestCase):
    def test_the_heavier_artwork_is_used_up_to_and_including_32_physical_px(self):
        # the stated exception in .claude/rules/ui-design.md: the tray keeps the heavier artwork
        # where every other icon is already Thin (24 to 32), because Thin is too faint on the square
        self.assertEqual(tray_icon.weight_for(16), 'regular')
        self.assertEqual(tray_icon.weight_for(24), 'regular')
        self.assertEqual(tray_icon.weight_for(32), 'regular')
        self.assertEqual(tray_icon.weight_for(33), 'thin')
        self.assertEqual(icons.weight_for(24, 1.0), 'thin', 'control: the general rule differs')

    def test_the_weight_changes_the_picture_at_the_boundary(self):
        from unittest import mock
        for state in tray_icon.ACTIVE_STATES:
            heavy = tray_icon.render_image(state, 32)
            with mock.patch.object(tray_icon, 'TRAY_THIN_MIN_PX', 32):
                thin = tray_icon.render_image(state, 32)
            self.assertNotEqual(heavy, thin, state)

    def test_the_heavier_logo_glyph_has_more_line_art_than_the_thin_one(self):
        from unittest import mock

        def white_pixels(image):
            return sum(image.pixelColor(x, y).alpha() == 255
                       and near(rgb(image.pixelColor(x, y)), (255, 255, 255), 60)
                       for x in range(image.width()) for y in range(image.height()))
        heavy = white_pixels(tray_icon.render_image('transcribing', 32))
        with mock.patch.object(tray_icon, 'TRAY_THIN_MIN_PX', 32):
            thin = white_pixels(tray_icon.render_image('transcribing', 32))
        self.assertGreater(heavy, thin)


if __name__ == '__main__':
    unittest.main()
