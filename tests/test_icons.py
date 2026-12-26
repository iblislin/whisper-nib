# Copyright 2026 Iblis Lin <iblis@apache.org>
# SPDX-License-Identifier: Apache-2.0
"""
src/whisperwriter/icons.py: Phosphor icons rendered from SVG at the device pixel ratio, with the weight
picked by PHYSICAL size (.claude/rules/ui-design.md: Thin at >= 24 px, Regular below).

Run:  QT_QPA_PLATFORM=offscreen ~/venv/whisper-nib-314/bin/python -m unittest tests.test_icons
"""
import os
import sys
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import sandboxed  # noqa: E402,F401
import os
import sys
import unittest

os.environ.setdefault('QT_QPA_PLATFORM', 'offscreen')
sys.path.insert(0, os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), 'src'))

from PySide6.QtWidgets import QApplication  # noqa: E402

from whisperwriter import icons  # noqa: E402

app = QApplication.instance() or QApplication([])


class WeightByPhysicalSize(unittest.TestCase):
    def test_sixteen_logical_pixels_are_regular_at_100_percent_and_thin_at_150(self):
        # 16 x 1.0 = 16 physical px -> Regular; 16 x 1.5 = 24 physical px -> Thin
        self.assertEqual(icons.weight_for(16, 1.0), 'regular')
        self.assertEqual(icons.weight_for(16, 1.5), 'thin')

    def test_the_boundary_is_24_physical_pixels(self):
        self.assertEqual(icons.weight_for(24, 1.0), 'thin')
        self.assertEqual(icons.weight_for(23, 1.0), 'regular')
        self.assertEqual(icons.weight_for(12, 2.0), 'thin')


class SvgPath(unittest.TestCase):
    def test_regular_and_thin_follow_phosphor_file_names(self):
        # @phosphor-icons/core names: regular/<name>.svg, thin/<name>-thin.svg
        self.assertEqual(os.path.basename(icons.svg_path('warning-circle', 'regular')), 'warning-circle.svg')
        self.assertEqual(os.path.basename(icons.svg_path('warning-circle', 'thin')), 'warning-circle-thin.svg')
        self.assertTrue(os.path.isfile(icons.svg_path('warning-circle', 'thin')))


def render_file(file_name, physical_px):
    """Reference rendering of one bundled SVG, independent of icons.py's choice."""
    from PySide6.QtCore import Qt
    from PySide6.QtGui import QImage, QPainter
    from PySide6.QtSvg import QSvgRenderer
    image = QImage(physical_px, physical_px, QImage.Format_ARGB32_Premultiplied)
    image.fill(Qt.transparent)
    painter = QPainter(image)
    QSvgRenderer(os.path.join(icons.app_paths.bundle_dir(), 'assets', 'phosphor', file_name)).render(painter)
    painter.end()
    return image


def icon_image(ic, logical_px, dpr):
    from PySide6.QtCore import QSize
    from PySide6.QtGui import QImage
    pm = ic.pixmap(QSize(logical_px, logical_px), dpr)
    return pm, pm.toImage().convertToFormat(QImage.Format_ARGB32_Premultiplied)


class IconRendering(unittest.TestCase):
    def test_dpr_1_draws_regular_and_dpr_1_5_draws_thin(self):
        _, at_100 = icon_image(icons.icon('warning-circle', 16, dpr=1.0), 16, 1.0)
        _, at_150 = icon_image(icons.icon('warning-circle', 16, dpr=1.5), 16, 1.5)
        self.assertEqual(at_100, render_file('warning-circle.svg', 16))
        self.assertEqual(at_150, render_file('warning-circle-thin.svg', 24))
        self.assertNotEqual(at_150, render_file('warning-circle.svg', 24))

    def test_color_recolours_every_drawn_pixel(self):
        from PySide6.QtGui import QColor
        # 64 px: Thin strokes are 2 px there, so some pixels are fully covered
        _, image = icon_image(icons.icon('warning-circle', 64, color='#DB2828', dpr=1.0), 64, 1.0)
        inked = [image.pixelColor(x, y) for x in range(64) for y in range(64)
                 if image.pixelColor(x, y).alpha() == 255]
        self.assertGreater(len(inked), 20, 'control: the icon drew solid pixels')
        self.assertEqual({c.name() for c in inked}, {QColor('#DB2828').name()})

    def test_a_translucent_qcolor_keeps_its_alpha(self):
        # theme tokens such as TEXT are rgba(0, 0, 0, 0.87); callers pass them as QColor
        from PySide6.QtGui import QColor
        _, image = icon_image(icons.icon('warning-circle', 64, color=QColor(0, 0, 0, 153), dpr=1.0), 64, 1.0)
        alphas = {image.pixelColor(x, y).alpha() for x in range(64) for y in range(64)}
        self.assertEqual(max(alphas), 153)

    def test_without_dpr_the_applications_device_pixel_ratio_decides(self):
        from unittest import mock
        from PySide6.QtGui import QGuiApplication
        with mock.patch.object(QGuiApplication, 'devicePixelRatio', return_value=1.5):
            pm, image = icon_image(icons.icon('warning-circle', 16), 16, 1.5)
        self.assertEqual(pm.devicePixelRatio(), 1.5)
        self.assertEqual(image, render_file('warning-circle-thin.svg', 24))


FG, HIGHLIGHT = '#A9A9A9', '#FFFFFF'


def opaque_pixels(image):
    return [(x, y, image.pixelColor(x, y)) for x in range(image.width()) for y in range(image.height())
            if image.pixelColor(x, y).alpha() == 255]


class EngravedLogo(unittest.TestCase):
    """The logo glyph 'letterpressed' into a label: no blue square (user, 2026-12-06)."""

    def image(self, px=64, dpr=1.0):
        from PySide6.QtGui import QImage
        pm = icons.engraved_logo_pixmap(px, dpr, FG, HIGHLIGHT)
        return pm, pm.toImage().convertToFormat(QImage.Format_ARGB32)

    def test_only_the_glyph_is_drawn_on_a_transparent_background(self):
        _, image = self.image()
        w, h = image.width(), image.height()
        for x, y in ((0, 0), (w - 1, 0), (0, h - 1), (w - 1, h - 1)):
            self.assertEqual(image.pixelColor(x, y).alpha(), 0, (x, y))
        inked = opaque_pixels(image)
        self.assertGreater(len(inked), 50, 'control: the glyph was drawn')
        # never blue: every pixel is a grey between the two colours (edges blend them)
        self.assertTrue(all(c.red() == c.green() == c.blue() for _, _, c in inked))
        self.assertIn('#a9a9a9', {c.name() for _, _, c in inked})

    def test_a_highlight_edge_shows_below_the_glyph(self):
        # the centre column runs down the stem and the nib's slit to the tip: its lowest inked
        # pixel is the highlight, offset one device px below the grey glyph
        _, image = self.image(64, 1.0)
        x = image.width() // 2
        inked = [y for y in range(image.height()) if image.pixelColor(x, y).alpha() > 128]
        self.assertTrue(inked, 'control: the centre column has ink')
        bottom = image.pixelColor(x, inked[-1])
        # highlight: well above the glyph's 0xA9 (an antialiased tip blends it a little)
        self.assertGreater(bottom.red(), 0xA9 + 40, bottom.name())
        self.assertTrue(any(image.pixelColor(x, y).red() < 190 for y in inked), 'grey glyph above')

    def glyph_box(self, image):
        """(left, top, right, bottom) of the grey glyph pixels (the highlight is lighter)."""
        pts = [(x, y) for x in range(image.width()) for y in range(image.height())
               if image.pixelColor(x, y).alpha() > 128 and image.pixelColor(x, y).red() < 0xA9 + 20]
        xs, ys = [p[0] for p in pts], [p[1] for p in pts]
        return min(xs), min(ys), max(xs), max(ys)

    def test_the_glyph_fills_its_box(self):
        # user 2026-12-06: crop to the glyph's own bounds, so no logo.svg margin is left
        _, image = self.image(64, 1.0)
        left, top, right, bottom = self.glyph_box(image)
        self.assertLessEqual(left, 1)
        self.assertLessEqual(top, 1)
        self.assertGreaterEqual(right, image.width() - 2)
        self.assertGreaterEqual(bottom, 64 - 3)            # the glyph's own height is 64 px

    def test_height_is_the_requested_height_at_the_device_pixel_ratio(self):
        for dpr in (1.0, 1.5):
            pm, image = self.image(30, dpr)
            _, top, _, bottom = self.glyph_box(image)
            self.assertAlmostEqual((bottom - top + 1) / (30 * dpr), 1, delta=0.1)
            self.assertEqual(pm.devicePixelRatio(), dpr)
            self.assertLess(pm.width(), pm.height(), 'the glyph is taller than wide, not a square')

    def test_the_highlight_offset_is_one_device_pixel_per_unit_of_ratio(self):
        # max(1, round(dpr)) device px: 1 at 100 %, 2 at 200 %; the pixmap makes room for what it
        # reaches: from 2 on it fades over half as much again (#297)
        for dpr, rows in ((1.0, 1), (1.25, 1), (2.0, 3), (3.0, 5)):
            pm, _ = self.image(30, dpr)
            self.assertEqual(pm.height(), round(30 * dpr) + rows, dpr)
            self.assertAlmostEqual(sum(icons.engraved_logo_size(30, dpr)[1:]) * dpr, pm.height(), msg=dpr)

    def test_the_highlight_fades_where_it_has_room(self):
        # below the lowest point of the microphone's arc, where the line lies flat
        _, image = self.image(48, 3.0)
        x = round(image.width() * 0.3)
        column = [image.pixelColor(x, y) for y in range(image.height())]
        last = max(y for y, c in enumerate(column) if c.alpha() > 250 and c.red() < 0xA9 + 20)
        faded = [c.alpha() for c in column[last + 1:] if c.alpha()]
        self.assertEqual(faded, sorted(faded, reverse=True))
        self.assertGreater(faded[0], 240)
        self.assertGreater(len({a // 40 for a in faded}), 2, faded)


class WithoutQtSvg(unittest.TestCase):
    def test_a_build_without_qtsvg_gets_an_empty_icon_and_a_warning_not_a_crash(self):
        # packaging/windows/whisperwriter.spec excluded PySide6.QtSvg up to rc.3; an icon is
        # decoration, so its absence must not take the window that shows it down with it
        from unittest import mock
        with mock.patch.object(icons, '_warned_no_qtsvg', False), \
                mock.patch.dict(sys.modules, {'PySide6.QtSvg': None}), \
                self.assertLogs('icons', level='WARNING') as logs:
            ic = icons.icon('warning-circle', 16, dpr=1.0)
            pm = icons.pixmap('warning-circle', 16, dpr=1.0)
        self.assertTrue(ic.isNull())
        self.assertTrue(pm.isNull())
        self.assertIn('QtSvg', logs.output[0])


if __name__ == '__main__':
    unittest.main()
