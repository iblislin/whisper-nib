# Copyright 2026 Iblis Lin <iblis@apache.org>
# SPDX-License-Identifier: Apache-2.0
"""
The progress component (Fomantic `ui progress`): rounded track, PRIMARY bar, the percentage
inside the bar, 「已下載 X / Y MB」 below, the `active` sheen while running, green on success,
red with the reason on error.

Run:  QT_QPA_PLATFORM=offscreen ~/venv/whisper-writer/bin/python -m unittest tests.test_semantic_progress
"""
import os
import sys
import unittest

REPO = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(REPO, 'src'))
sys.path.insert(0, os.path.join(REPO, 'tests'))
from i18n_support import zh_tw_module  # noqa: E402
zh_tw_module(globals())   # rc.4 wave F: these tests pin the zh-TW wording, now the translation
os.environ.setdefault('QT_QPA_PLATFORM', 'offscreen')

from PySide6.QtGui import QColor  # noqa: E402
from PySide6.QtWidgets import QApplication  # noqa: E402

APP = QApplication.instance() or QApplication(sys.argv)

from semantic_qt import Progress, tokens  # noqa: E402

MB = 1024 * 1024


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
    def test_bytes_give_percent_and_label(self):
        p = self.progress()
        p.set_bytes(5 * MB, 20 * MB)
        self.assertEqual(p.percent(), 25)
        self.assertEqual(p.percent_text(), '25%')
        self.assertEqual(p.label_text(), '已下載 5.0 / 20.0 MB')
        self.assertEqual(p.state(), 'active')

    def test_unknown_total(self):
        p = self.progress()
        p.set_bytes(3 * MB, 0)
        self.assertEqual(p.percent(), 0)
        self.assertEqual(p.label_text(), '已下載 3.0 MB')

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
