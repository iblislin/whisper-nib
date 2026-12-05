# Copyright 2026 Iblis Lin <iblis@apache.org>
# SPDX-License-Identifier: Apache-2.0
"""
rc.4 additions to the application theme (src/ui/theme.py): apply_theme installs the
semantic_qt helpers once (tooltip font, scroll bar fade, plain tooltips wrapped).

Run:  QT_QPA_PLATFORM=offscreen ~/venv/whisper-writer/bin/python -m unittest tests.test_theme_rc4
"""
import os
import sys
import unittest

REPO = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(REPO, 'src'))
sys.path.insert(0, os.path.join(REPO, 'tests'))
os.environ.setdefault('QT_QPA_PLATFORM', 'offscreen')

from PySide6.QtCore import Qt  # noqa: E402
from PySide6.QtGui import QFontInfo  # noqa: E402
from PySide6.QtWidgets import QApplication, QScrollBar, QToolTip  # noqa: E402

APP = QApplication.instance() or QApplication(sys.argv)

from semantic_qt import ScrollbarFade  # noqa: E402
from test_theme import themed  # noqa: E402
from ui import theme  # noqa: E402


class Helpers(unittest.TestCase):
    def setUp(self):
        tip_font = QToolTip.font()
        self.addCleanup(lambda: QToolTip.setFont(tip_font))
        self.base_px = themed(self)
        self.addCleanup(theme.remove_theme_helpers, APP)

    def test_installed_once(self):
        first = theme.theme_helpers(APP)
        self.assertIsNotNone(first)
        theme.apply_theme(APP)
        self.assertIs(theme.theme_helpers(APP), first)

    def test_tooltip_font_is_the_base_font(self):
        self.assertEqual(QFontInfo(QToolTip.font()).pixelSize(), self.base_px)

    def test_new_scroll_bars_get_the_fade(self):
        bar = QScrollBar(Qt.Vertical)
        self.addCleanup(bar.deleteLater)
        bar.ensurePolished()
        self.assertIsNotNone(ScrollbarFade.of(bar))


if __name__ == '__main__':
    unittest.main()
