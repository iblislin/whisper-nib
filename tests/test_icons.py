# Copyright 2026 Iblis Lin <iblis@apache.org>
# SPDX-License-Identifier: Apache-2.0
"""
src/icons.py: Phosphor icons rendered from SVG at the device pixel ratio, with the weight
picked by PHYSICAL size (.claude/rules/ui-design.md: Thin at >= 24 px, Regular below).

Run:  QT_QPA_PLATFORM=offscreen ~/venv/whisper-writer/bin/python -m unittest tests.test_icons
"""
import os
import sys
import unittest

os.environ.setdefault('QT_QPA_PLATFORM', 'offscreen')
sys.path.insert(0, os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), 'src'))

from PySide6.QtWidgets import QApplication  # noqa: E402

import icons  # noqa: E402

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


class Logo(unittest.TestCase):
    def test_logo_pixmap_renders_logo_small_at_the_device_pixel_ratio(self):
        from PySide6.QtCore import Qt
        from PySide6.QtGui import QImage, QPainter
        from PySide6.QtSvg import QSvgRenderer
        pm = icons.logo_pixmap(20, dpr=1.5)
        self.assertEqual((pm.width(), pm.devicePixelRatio()), (30, 1.5))
        expected = QImage(30, 30, QImage.Format_ARGB32_Premultiplied)
        expected.fill(Qt.transparent)
        painter = QPainter(expected)
        QSvgRenderer(os.path.join(icons.app_paths.bundle_dir(), 'assets', 'logo', 'logo-small.svg')).render(painter)
        painter.end()
        self.assertEqual(pm.toImage().convertToFormat(QImage.Format_ARGB32_Premultiplied), expected)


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
