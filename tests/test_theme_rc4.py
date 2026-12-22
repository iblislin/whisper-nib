# Copyright 2026 Iblis Lin <iblis@apache.org>
# SPDX-License-Identifier: Apache-2.0
"""
rc.4 additions to the application theme (src/whisperwriter/ui/theme.py): apply_theme installs the
theme helpers once (tooltip font, scroll bar fade, plain tooltips wrapped).

Run:  QT_QPA_PLATFORM=offscreen ~/venv/whisper-nib-314/bin/python -m unittest tests.test_theme_rc4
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
os.environ.setdefault('QT_QPA_PLATFORM', 'offscreen')

from PySide6.QtCore import Qt  # noqa: E402
from PySide6.QtGui import QFontInfo  # noqa: E402
from PySide6.QtWidgets import QApplication, QScrollBar, QToolTip  # noqa: E402

APP = QApplication.instance() or QApplication(sys.argv)

from whisperwriter.ui.widgets.scrollbar import ScrollbarFade  # noqa: E402
from test_theme import themed  # noqa: E402
from whisperwriter.ui import theme  # noqa: E402


class Helpers(unittest.TestCase):
    """One themed() for the whole class: applying the theme restyles every widget the suite
    has created so far, which is what makes test_theme slow."""

    @classmethod
    def setUpClass(cls):
        cls.tip_font = QToolTip.font()
        cls.base_px = themed(cls)

    @classmethod
    def addCleanup(cls, function, *args, **kwargs):     # what themed() calls
        cls.addClassCleanup(function, *args, **kwargs)

    @classmethod
    def tearDownClass(cls):
        QToolTip.setFont(cls.tip_font)

    def test_installed_once(self):
        first = theme.theme_helpers(APP)
        self.assertIsNotNone(first)
        # what apply_theme does a second time, without restyling every widget again
        theme.install_theme_helpers(APP)
        self.assertIs(theme.theme_helpers(APP), first)

    def test_tooltip_font_is_the_base_font(self):
        self.assertEqual(QFontInfo(QToolTip.font()).pixelSize(), self.base_px)

    def test_new_scroll_bars_get_the_fade(self):
        bar = QScrollBar(Qt.Vertical)
        bar.ensurePolished()
        self.assertIsNotNone(ScrollbarFade.of(bar))
        bar.deleteLater()


if __name__ == '__main__':
    unittest.main()
