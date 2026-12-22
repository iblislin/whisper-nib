# Copyright 2026 Iblis Lin <iblis@apache.org>
# SPDX-License-Identifier: Apache-2.0
"""
ui.window_base: the shared window shell (rc.4 wave E, written from a description of the
behaviour; it replaces the upstream base window).

Run: QT_QPA_PLATFORM=offscreen ~/venv/whisper-nib-314/bin/python -m unittest tests.test_window_base
"""
import os
import sys
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import sandboxed  # noqa: E402,F401
import os
import sys
import unittest
from unittest import mock

REPO = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(REPO, 'src'))
os.environ.setdefault('QT_QPA_PLATFORM', 'offscreen')

from PySide6.QtCore import QEvent, QPointF, Qt  # noqa: E402
from PySide6.QtGui import QFont, QMouseEvent  # noqa: E402
from PySide6.QtWidgets import QApplication, QLabel, QToolButton  # noqa: E402

APP = QApplication.instance() or QApplication(sys.argv)

from whisperwriter.ui import window_base as wb  # noqa: E402


class Em(unittest.TestCase):
    def test_em_follows_the_application_font(self):
        font = APP.font()
        self.addCleanup(APP.setFont, font)
        sizes = []
        for pt in (10, 20):
            f = QFont(font)
            f.setPointSize(pt)
            APP.setFont(f)
            sizes.append(wb.em(2))
        self.assertGreater(sizes[1], sizes[0] * 1.5)


class Framed(wb.Window):
    FRAMELESS = False


class Frameless(wb.Window):
    FRAMELESS = True


class FramedWindow(unittest.TestCase):
    def test_native_frame_resizable_with_a_layout(self):
        w = Framed('Title', 400, 300)
        self.addCleanup(w.deleteLater)
        self.assertEqual(w.windowTitle(), 'Title')
        self.assertFalse(w.windowFlags() & Qt.FramelessWindowHint)
        self.assertGreater(w.maximumWidth(), 10000)
        self.assertEqual((w.width(), w.height()), (400, 300))
        w.main_layout.addWidget(QLabel('x'))
        self.assertIsNone(w.findChild(QToolButton, 'window_close_button'))

    def test_centred_on_the_available_screen(self):
        w = Framed('t', 400, 300)
        self.addCleanup(w.deleteLater)
        w.center_on_screen()
        area = w.screen().availableGeometry()
        self.assertLessEqual(abs(w.frameGeometry().center().x() - area.center().x()), 1)
        self.assertLessEqual(abs(w.frameGeometry().center().y() - area.center().y()), 1)


class FramelessWindow(unittest.TestCase):
    def setUp(self):
        self.w = Frameless('t', 300, 120)
        self.addCleanup(self.w.deleteLater)

    def test_frameless_fixed_size(self):
        self.assertTrue(self.w.windowFlags() & Qt.FramelessWindowHint)
        self.assertEqual((self.w.minimumWidth(), self.w.maximumWidth()), (300, 300))
        self.assertEqual((self.w.minimumHeight(), self.w.maximumHeight()), (120, 120))

    def test_close_button_takes_no_focus_and_closes(self):
        button = self.w.findChild(QToolButton, 'window_close_button')
        self.assertIsNotNone(button)
        self.assertEqual(button.focusPolicy(), Qt.NoFocus)
        self.assertFalse(button.icon().isNull())
        self.w.show()
        button.click()
        self.assertFalse(self.w.isVisible())

    def test_dragging_the_background_moves_the_window(self):
        self.w.show()
        handle = mock.MagicMock()
        with mock.patch.object(self.w, 'windowHandle', return_value=handle):
            press = QMouseEvent(QEvent.MouseButtonPress, QPointF(5, 5), QPointF(5, 5),
                                Qt.LeftButton, Qt.LeftButton, Qt.NoModifier)
            self.w.mousePressEvent(press)
        handle.startSystemMove.assert_called_once_with()


if __name__ == '__main__':
    unittest.main()
