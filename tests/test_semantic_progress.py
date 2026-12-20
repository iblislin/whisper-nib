# Copyright 2026 Iblis Lin <iblis@apache.org>
# SPDX-License-Identifier: Apache-2.0
"""
The progress component (Fomantic `ui progress`): rounded track, PRIMARY bar, the percentage and
the caller's text as the `.ui.progress > .label` below the track (centred on the whole track,
issue #10), the `active` sheen while running, green on success, red with the reason on error.

Run:  QT_QPA_PLATFORM=offscreen ~/venv/whisper-writer/bin/python -m unittest tests.test_semantic_progress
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
sys.path.insert(0, os.path.join(REPO, 'tests'))
from i18n_support import zh_tw_module  # noqa: E402
zh_tw_module(globals())   # rc.4 wave F: these tests pin the zh-TW wording, now the translation
os.environ.setdefault('QT_QPA_PLATFORM', 'offscreen')

from PySide6.QtGui import QColor, QFontMetrics  # noqa: E402
from PySide6.QtWidgets import QApplication  # noqa: E402

APP = QApplication.instance() or QApplication(sys.argv)

from whisperwriter.semantic_qt import Progress, tokens  # noqa: E402


def close(a, b, tolerance=3):
    return all(abs(x - y) <= tolerance for x, y in zip(a.getRgb()[:3], b.getRgb()[:3]))


class Base(unittest.TestCase):
    def progress(self, **kw):
        p = Progress(**kw)
        self.addCleanup(p.deleteLater)
        p.resize(400, p.sizeHint().height())
        return p

    def bar_pixel(self, p, x=3):
        p.show()
        APP.processEvents()
        rect = p.bar_rect()
        return p.grab().toImage().pixelColor(rect.left() + x, rect.center().y())


class Values(Base):
    def test_percent_and_label(self):
        p = self.progress()
        p.set_percent(25, '正在匯出')
        self.assertEqual(p.percent(), 25)
        self.assertEqual(p.percent_text(), '25%')
        self.assertEqual(p.label_text(), '正在匯出')
        self.assertEqual(p.state(), 'active')

    def test_it_does_not_count_bytes(self):
        # #143: one way to write a download's size, fomantic-qt's download row
        self.assertFalse(hasattr(Progress, 'set_bytes'))

    def test_percent_is_clamped(self):
        p = self.progress()
        p.set_percent(140)
        self.assertEqual(p.percent(), 100)
        p.set_percent(-5)
        self.assertEqual(p.percent(), 0)

    def test_custom_label(self):
        p = self.progress()
        p.set_percent(40, '解壓縮中')
        self.assertEqual(p.label_text(), '解壓縮中')


class Look(Base):
    def test_bar_height_is_one_point_seven_five_em(self):
        p = self.progress()
        base = p.fontInfo().pixelSize()
        self.assertEqual(p.bar_rect().height(), tokens.px(tokens.PROGRESS_BAR_HEIGHT_EM, base))
        self.assertGreater(p.sizeHint().height(), p.bar_rect().height())

    def test_primary_bar_while_running(self):
        p = self.progress(animated=False)
        p.set_percent(50)
        self.assertTrue(close(self.bar_pixel(p), QColor(tokens.PROGRESS_BAR)))

    def test_bar_keeps_its_minimum_width(self):
        p = self.progress(animated=False)
        p.set_percent(1)
        base = p.fontInfo().pixelSize()
        self.assertGreaterEqual(p.filled_width(), tokens.px(tokens.PROGRESS_BAR_MIN_WIDTH_EM, base))
        p.set_percent(0)
        self.assertEqual(p.filled_width(), 0)

    def test_success_is_green(self):
        p = self.progress(animated=False)
        p.set_percent(60)
        p.set_success('下載完成')
        self.assertEqual(p.state(), 'success')
        self.assertEqual(p.percent(), 100)
        self.assertEqual(p.label_text(), '下載完成')
        self.assertEqual(p.label_color().name().upper(), tokens.PROGRESS_SUCCESS_TEXT.upper())
        self.assertTrue(close(self.bar_pixel(p), QColor(tokens.PROGRESS_SUCCESS)))

    def test_error_is_red_with_the_reason(self):
        p = self.progress(animated=False)
        p.set_percent(30)
        p.set_error('連線中斷：timeout')
        self.assertEqual(p.state(), 'error')
        self.assertEqual(p.percent(), 30)          # the bar stays where it failed
        self.assertEqual(p.label_text(), '連線中斷：timeout')
        self.assertEqual(p.label_color().name().upper(), tokens.PROGRESS_ERROR_TEXT.upper())
        self.assertTrue(close(self.bar_pixel(p), QColor(tokens.PROGRESS_ERROR)))


class Label(Base):
    """Issue #10: the number is the `.ui.progress > .label` below the track, not text in the bar."""
    SCALES = (1.0, 1.5, 2.0)

    def scaled(self, scale, percent, **kw):
        p = self.progress(animated=False, **kw)
        font = p.font()
        font.setPixelSize(round(17 * scale))
        p.setFont(font)
        p.setFixedHeight(p.sizeHint().height())
        p.resize(400, p.height())
        p.set_percent(percent)
        return p

    def test_label_text_carries_the_number(self):
        p = self.progress()
        p.set_percent(7)
        self.assertEqual(p.display_text(), '7%')
        p.set_percent(25, '正在匯出')
        self.assertEqual(p.display_text(), '25% · 正在匯出')
        p.set_error('連線中斷')
        self.assertEqual(p.display_text(), '25% · 連線中斷')

    def test_label_is_centred_on_the_track(self):
        for scale in self.SCALES:
            for percent in (7, 50, 100):
                with self.subTest(scale=scale, percent=percent):
                    p = self.scaled(scale, percent)
                    self.assertLessEqual(abs(p.label_rect().center().x() - p.bar_rect().center().x()), 1)

    def test_label_sits_the_cited_margin_below_the_track(self):
        for scale in self.SCALES:
            with self.subTest(scale=scale):
                p = self.scaled(scale, 50)
                base = p.fontInfo().pixelSize()
                gap = tokens.px(tokens.PROGRESS_LABEL_GAP_EM, base)
                self.assertEqual(p.label_rect().top() - p.bar_rect().bottom() - 1, gap)
                self.assertLessEqual(p.label_rect().bottom(), p.height())

    def test_size_hint_grows_by_the_label_height(self):
        for scale in self.SCALES:
            with self.subTest(scale=scale):
                p = self.scaled(scale, 50)
                base = p.fontInfo().pixelSize()
                label = QFontMetrics(p._label_font()).height()
                self.assertEqual(p.sizeHint().height(),
                                 p.bar_rect().height() + tokens.px(tokens.PROGRESS_LABEL_GAP_EM, base) + label)

    def test_painted_text_is_centred_on_the_track(self):
        for scale in self.SCALES:
            with self.subTest(scale=scale):
                p = self.scaled(scale, 50)
                p.show()
                APP.processEvents()
                image = p.grab().toImage()
                bottom = p.bar_rect().bottom() + 1
                xs = [x for x in range(image.width()) for y in range(bottom, image.height())
                      if image.pixelColor(x, y).alpha() and image.pixelColor(x, y).lightness() < 160]
                self.assertTrue(xs, 'no label ink below the track')
                self.assertLessEqual(abs((min(xs) + max(xs)) / 2 - p.bar_rect().center().x()), 2)

    def test_no_text_inside_the_bar(self):
        for scale in self.SCALES:
            for percent in (7, 50, 100):
                with self.subTest(scale=scale, percent=percent):
                    p = self.scaled(scale, percent)
                    p.show()
                    APP.processEvents()
                    image = p.grab().toImage()
                    rect = p.bar_rect()
                    y = rect.center().y()
                    expected = QColor(tokens.PROGRESS_BAR)
                    for x in range(rect.left() + 4, p.filled_width() - 4):
                        self.assertTrue(close(image.pixelColor(x, y), expected, 2), (x, y))


class Tiny(Base):
    """`ui tiny progress` (0.2.1 #8): a thin share bar for a table cell, no text."""

    def test_the_bar_is_half_an_em_of_the_tiny_font_and_thinner_than_the_standard_one(self):
        tiny, standard = self.progress(tiny=True), self.progress()
        base = tiny.fontInfo().pixelSize()
        # CSS: 0.5em of the 0.857rem tiny font, the font NOT rounded to a whole px first (a browser
        # keeps the fraction and snaps the box once; test_progress_look pins it at the app's em)
        css = tokens.PROGRESS_TINY_BAR_HEIGHT_EM * tokens.PROGRESS_TINY_FONT_EM * base
        self.assertEqual(tiny.bar_rect().height(), max(1, round(css)))
        self.assertLess(tiny.bar_rect().height(), standard.bar_rect().height() / 3)

    def test_it_is_as_tall_as_its_bar_because_it_has_no_label(self):
        p = self.progress(tiny=True)
        p.set_percent(40, 'ignored')
        self.assertEqual(p.sizeHint().height(), p.bar_rect().height())

    def test_a_small_share_has_no_two_and_a_half_em_minimum(self):
        p = self.progress(tiny=True, animated=False)
        p.resize(200, p.sizeHint().height())
        p.set_percent(2)
        self.assertEqual(p.filled_width(), 4)
        p.set_percent(0)
        self.assertEqual(p.filled_width(), 0)

    def test_it_is_primary_and_draws_no_text(self):
        p = self.progress(tiny=True, animated=False)
        p.set_percent(100, 'a label')
        p.show()
        APP.processEvents()
        image = p.grab().toImage()
        y = p.bar_rect().center().y()
        pixels = [image.pixelColor(x, y) for x in range(4, p.width() - 4)]
        self.assertTrue(all(close(c, QColor(tokens.PROGRESS_BAR)) for c in pixels),
                        'the percentage text would break the solid bar')

    def test_it_keeps_its_fixed_width_so_shares_compare(self):
        p = self.progress(tiny=True)
        em = max(1, round(p.fontInfo().pixelSize() * tokens.PROGRESS_TINY_FONT_EM))
        self.assertEqual(p.sizeHint().width(), tokens.px(tokens.PROGRESS_TINY_WIDTH_EM, em))

    def test_the_standard_progress_is_unchanged(self):
        p = self.progress()
        base = p.fontInfo().pixelSize()
        self.assertEqual(p.bar_rect().height(), tokens.px(tokens.PROGRESS_BAR_HEIGHT_EM, base))
        self.assertFalse(p.tiny)


class Sheen(Base):
    def test_runs_only_while_active_and_visible(self):
        p = self.progress()
        p.set_percent(20)
        self.assertFalse(p.sheen_running())       # not shown yet
        p.show()
        APP.processEvents()
        self.assertTrue(p.sheen_running())
        self.assertEqual(p.sheen.duration(), tokens.PROGRESS_ACTIVE_MS)
        p.set_success()
        self.assertFalse(p.sheen_running())
        p.set_percent(10)
        self.assertTrue(p.sheen_running())
        p.set_error('x')
        self.assertFalse(p.sheen_running())
        p.set_percent(10)
        p.hide()
        self.assertFalse(p.sheen_running())


if __name__ == '__main__':
    unittest.main()
