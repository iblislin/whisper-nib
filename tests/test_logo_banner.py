# Copyright 2026 Iblis Lin <iblis@apache.org>
# SPDX-License-Identifier: Apache-2.0
"""
rc.6 item 4: the C2-high engraved logo, 96 px logical, centred at the top of the 狀態 and 診斷
pages. It is rendered from assets/logo/logo.svg with the engraving that makes the .ico entries
(assets/logo/make_logo.py), for the physical size of the screen it is on -- never a scaled bitmap.

Run:  QT_QPA_PLATFORM=offscreen ~/venv/whisper-nib-314/bin/python -m unittest tests.test_logo_banner
"""
import os
import sys
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import sandboxed  # noqa: E402,F401
import importlib.util
import os
import sys
import unittest

REPO = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(REPO, 'src'))
sys.path.insert(0, os.path.join(REPO, 'tests'))
os.environ.setdefault('QT_QPA_PLATFORM', 'offscreen')
from i18n_support import zh_tw_module  # noqa: E402
zh_tw_module(globals())

from PySide6.QtCore import Qt  # noqa: E402
from PySide6.QtGui import QImage  # noqa: E402
from PySide6.QtWidgets import QApplication  # noqa: E402

APP = QApplication.instance() or QApplication([])

from whisperwriter import icons  # noqa: E402
from whisperwriter.ui import tokens  # noqa: E402
from test_app_window import build  # noqa: E402
from whisperwriter.ui import app_window as aw  # noqa: E402


def load_make_logo():
    spec = importlib.util.spec_from_file_location(
        'make_logo', os.path.join(REPO, 'assets', 'logo', 'make_logo.py'))
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


make_logo = load_make_logo()


def mean_abs_diff(a, b):
    """Mean absolute RGBA difference of two same-sized images."""
    assert a.size() == b.size(), (a.size(), b.size())
    a = a.convertToFormat(QImage.Format_ARGB32)
    b = b.convertToFormat(QImage.Format_ARGB32)
    total = 0
    for y in range(a.height()):
        for x in range(a.width()):
            p, q = a.pixelColor(x, y), b.pixelColor(x, y)
            total += (abs(p.red() - q.red()) + abs(p.green() - q.green())
                      + abs(p.blue() - q.blue()) + abs(p.alpha() - q.alpha()))
    return total / (4 * a.width() * a.height())


def over_white(image):
    from PySide6.QtGui import QColor, QPainter
    out = QImage(image.size(), QImage.Format_ARGB32)
    out.fill(QColor('white'))
    painter = QPainter(out)
    painter.drawImage(0, 0, image)
    painter.end()
    return out


class LogoPixmap(unittest.TestCase):
    """icons.logo_pixmap draws what the .ico's engraved entries are, at any physical size."""

    def test_the_pixmap_is_the_physical_size_and_carries_the_ratio(self):
        for dpr, physical in ((1.0, 96), (1.25, 120), (1.5, 144), (2.0, 192)):
            pm = icons.logo_pixmap(96, dpr)
            self.assertEqual((pm.width(), pm.height()), (physical, physical), dpr)
            self.assertEqual(pm.devicePixelRatio(), dpr)

    def test_it_is_the_ico_engraving_at_that_physical_size(self):
        for dpr in (1.0, 1.5, 2.0):
            physical = round(96 * dpr)
            drawn = icons.logo_pixmap(96, dpr).toImage()
            reference = make_logo.entry_image(physical)
            self.assertLess(mean_abs_diff(drawn, reference), 0.5, dpr)

    def test_a_larger_ratio_is_rendered_again_not_scaled_from_the_smaller(self):
        small = icons.logo_pixmap(96, 1.0).toImage()
        scaled = small.scaled(192, 192, Qt.IgnoreAspectRatio, Qt.SmoothTransformation)
        real = icons.logo_pixmap(96, 2.0).toImage()
        reference = make_logo.entry_image(192)
        self.assertLess(mean_abs_diff(real, reference), 0.5)
        self.assertGreater(mean_abs_diff(scaled, reference), 1.5,
                           'control: a scaled bitmap is measurably different')

    def test_the_engraving_colours_are_present(self):
        image = icons.logo_pixmap(96, 1.0).toImage().convertToFormat(QImage.Format_ARGB32)
        colours = {image.pixelColor(x, y).name() for x in range(96) for y in range(96)}
        for expected in ('#dff0ff', '#5c9ad1', '#10304f'):     # surface, floor, shadow (2c)
            self.assertIn(expected, colours)


class Banner(unittest.TestCase):
    def setUp(self):
        self.w = build(self)
        self.base = max(1, self.w.fontInfo().pixelSize())

    def pages(self):
        return {'status': self.w.status_page, 'diagnostics': self.w.diagnostics_page}

    def test_the_size_is_an_em_token_that_is_96_logical_px_at_the_base_font(self):
        self.assertEqual(tokens.px(tokens.LOGO_SIZE_EM, 17), 96)
        self.assertEqual(aw.logo_side(self.base), tokens.px(tokens.LOGO_SIZE_EM, self.base))
        self.assertEqual(aw.logo_side(self.base * 2), 2 * aw.logo_side(self.base))

    def test_both_pages_start_with_the_logo_banner(self):
        for name, page in self.pages().items():
            banner = page.layout().itemAt(0).widget()
            self.assertIsInstance(banner, aw.LogoBanner, name)
            self.assertEqual(banner.objectName(), 'page_logo', name)
            self.assertEqual(page.findChildren(aw.LogoBanner), [banner], name)

    def test_every_page_has_the_soft_logo_and_only_the_status_page_turns_its_light(self):
        self.assertIsNotNone(self.w.status_page.findChild(aw.LogoBanner).light)
        for page in (self.w.diagnostics_page, self.w.about_page):
            banner = page.findChild(aw.LogoBanner)
            self.assertIsNone(banner.light)
            self.assertEqual(banner.logo_pixmap(1.0).toImage(),
                             icons.logo_pixmap(banner.width(), 1.0, 0.0, 0).toImage())

    def test_it_is_centred_and_its_content_follows_below_it(self):
        self.w.resize(1000, 800)
        self.w.show()
        APP.processEvents()
        for name, page in self.pages().items():
            self.w.tabs.setCurrentIndex(self.w.tabs.indexOf(
                page.parentWidget().parentWidget()))
            APP.processEvents()
            banner = page.layout().itemAt(0).widget()
            side = aw.logo_side(self.base)
            self.assertEqual((banner.width(), banner.height()), (side, side), name)
            centre = banner.mapTo(page, banner.rect().center()).x()
            self.assertLessEqual(abs(centre - page.width() // 2), 1, name)
            below = [page.layout().itemAt(i).widget() for i in range(1, page.layout().count())
                     if page.layout().itemAt(i).widget() is not None
                     and page.layout().itemAt(i).widget().isVisible()]
            self.assertTrue(below, name)
            for widget in below:
                self.assertGreaterEqual(widget.mapTo(page, widget.rect().topLeft()).y(),
                                        banner.mapTo(page, banner.rect().bottomLeft()).y(), name)

    def test_it_paints_the_engraving_at_the_screens_physical_size(self):
        banner = self.w.status_page.layout().itemAt(0).widget()
        side = aw.logo_side(self.base)
        banner.resize(banner.sizeHint())
        self.assertEqual((banner.logo_pixmap(1.0).width(), banner.logo_pixmap(1.5).width()),
                         (side, round(side * 1.5)))
        self.assertEqual(banner.logo_pixmap(1.5).devicePixelRatio(), 1.5)
        painted = banner.grab().toImage()
        self.assertEqual((painted.width(), painted.height()), (side, side))
        # a grab has the page behind it: compare both over white
        self.assertLess(mean_abs_diff(over_white(painted), over_white(make_logo.entry_image(side))), 1.0)

    def test_it_has_a_name_for_screen_readers(self):
        banner = self.w.status_page.layout().itemAt(0).widget()
        self.assertTrue(banner.accessibleName())


if __name__ == '__main__':
    unittest.main()
