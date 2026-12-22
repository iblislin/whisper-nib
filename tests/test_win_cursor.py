# Copyright 2026 Iblis Lin <iblis@apache.org>
# SPDX-License-Identifier: Apache-2.0
"""
#120: the main window answers WM_SETCURSOR for its client area on Windows.

Run:  QT_QPA_PLATFORM=offscreen ~/venv/whisper-nib-314/bin/python -m unittest tests.test_win_cursor

All of it runs on Linux: user32 is a fake and the MSG is built in memory, so nothing sets a
real cursor.
"""
import os
import sys
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import sandboxed  # noqa: E402,F401
import ctypes  # noqa: E402
import unittest  # noqa: E402
from ctypes import wintypes  # noqa: E402
from unittest import mock  # noqa: E402

REPO = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(REPO, 'src'))
os.environ.setdefault('QT_QPA_PLATFORM', 'offscreen')

from PySide6.QtCore import QByteArray, Qt  # noqa: E402
from PySide6.QtGui import QCursor  # noqa: E402
from PySide6.QtWidgets import QApplication, QVBoxLayout, QWidget  # noqa: E402

from whisperwriter import win_cursor as wc  # noqa: E402

APP = QApplication.instance() or QApplication([])

HTLEFT, HTBOTTOM, HTCAPTION = 10, 15, 2
WM_MOUSEMOVE = 0x0200
HWND = 0x1234


def decide(**overrides):
    args = dict(message=wc.WM_SETCURSOR, hit_test=wc.HTCLIENT, hwnd=HWND, window_hwnd=HWND,
                override_active=False, shape=Qt.ArrowCursor)
    args.update(overrides)
    return wc.cursor_id(**args)


class CursorId(unittest.TestCase):
    def test_the_client_area_of_the_window_gets_the_arrow(self):
        # the #120 case: the frame left SIZEWE behind and the widget below wants the arrow
        self.assertEqual(decide(), 32512)

    def test_each_shape_gets_its_system_cursor(self):
        self.assertEqual(decide(shape=Qt.PointingHandCursor), 32649)
        self.assertEqual(decide(shape=Qt.IBeamCursor), 32513)
        self.assertEqual(decide(shape=Qt.SizeHorCursor), 32644)
        self.assertEqual(decide(shape=Qt.SizeVerCursor), 32645)

    def test_the_frame_keeps_its_own_cursor(self):
        for hit in (HTLEFT, HTBOTTOM, HTCAPTION):
            self.assertIsNone(decide(hit_test=hit), hit)

    def test_another_window_is_left_alone(self):
        self.assertIsNone(decide(hwnd=HWND + 1))
        self.assertIsNone(decide(window_hwnd=0, hwnd=0))      # no native window yet

    def test_an_override_cursor_is_left_to_qt(self):
        self.assertIsNone(decide(override_active=True))

    def test_a_shape_qt_builds_itself_is_left_to_qt(self):
        for shape in (Qt.BitmapCursor, Qt.BlankCursor, Qt.OpenHandCursor, Qt.SplitHCursor):
            self.assertIsNone(decide(shape=shape), shape)

    def test_other_messages_are_left_alone(self):
        self.assertIsNone(decide(message=WM_MOUSEMOVE))


class Tree(unittest.TestCase):
    """A window with a plain child, a hand child, and a plain grandchild under the hand."""

    def setUp(self):
        self.window = QWidget()
        layout = QVBoxLayout(self.window)
        self.plain = QWidget()
        self.hand = QWidget()
        self.hand.setCursor(Qt.PointingHandCursor)
        inner = QVBoxLayout(self.hand)
        self.under_hand = QWidget()
        inner.addWidget(self.under_hand)
        layout.addWidget(self.plain)
        layout.addWidget(self.hand)
        self.window.resize(200, 200)
        self.window.show()

    def tearDown(self):
        self.window.close()
        self.window.deleteLater()


class EffectiveShape(Tree):
    def test_a_widget_without_a_cursor_shows_the_arrow(self):
        self.assertEqual(wc.effective_shape(self.plain), Qt.ArrowCursor)

    def test_a_widget_shows_its_own_cursor(self):
        self.assertEqual(wc.effective_shape(self.hand), Qt.PointingHandCursor)

    def test_a_child_shows_its_parents_cursor(self):
        self.assertEqual(wc.effective_shape(self.under_hand), Qt.PointingHandCursor)

    def test_a_disabled_widget_shows_its_parents_cursor(self):
        self.plain.setCursor(Qt.IBeamCursor)
        self.plain.setEnabled(False)
        self.assertEqual(wc.effective_shape(self.plain), Qt.ArrowCursor)

    def test_the_search_stops_at_the_window(self):
        outer = QWidget()
        outer.setCursor(Qt.WaitCursor)
        self.window.setParent(outer, Qt.Window)         # still a window, now with a parent
        try:
            self.assertEqual(wc.effective_shape(self.plain), Qt.ArrowCursor)
        finally:
            self.window.setParent(None)
            outer.deleteLater()


class FakeUser32:
    def __init__(self):
        self.calls = []

    def LoadCursorW(self, instance, idc):  # noqa: N802 - the Win32 name
        self.calls.append(('LoadCursorW', instance, idc))
        return 0x9000 + idc

    def SetCursor(self, handle):  # noqa: N802 - the Win32 name
        self.calls.append(('SetCursor', handle))
        return 0


class Filter(Tree):
    def setUp(self):
        super().setUp()
        self.user32 = FakeUser32()
        self.under = self.plain
        self.filter = wc.ClientCursor(self.window, user32=self.user32, widget_at=lambda: self.under)
        self.hwnd = int(self.window.internalWinId() or 0)
        self.assertNotEqual(self.hwnd, 0, 'the offscreen window has a native id')   # control

    def send(self, hit_test=wc.HTCLIENT, message=wc.WM_SETCURSOR, hwnd=None,
             event_type=b'windows_generic_MSG'):
        msg = wintypes.MSG()
        msg.hWnd = self.hwnd if hwnd is None else hwnd
        msg.message = message
        msg.lParam = hit_test | (WM_MOUSEMOVE << 16)
        self._msg = msg                                     # alive while the filter reads it
        return self.filter.nativeEventFilter(QByteArray(event_type), ctypes.addressof(msg))

    def test_the_client_area_gets_the_arrow_and_windows_is_told_so(self):
        self.assertEqual(self.send(), (True, 1))
        self.assertEqual(self.user32.calls, [('LoadCursorW', None, 32512), ('SetCursor', 0x9000 + 32512)])

    def test_the_cursor_of_the_widget_under_the_pointer_is_used(self):
        self.under = self.under_hand
        self.assertEqual(self.send(), (True, 1))
        self.assertEqual(self.user32.calls[-1], ('SetCursor', 0x9000 + 32649))

    def test_the_frame_is_left_to_windows(self):
        self.assertEqual(self.send(hit_test=HTLEFT), (False, 0))
        self.assertEqual(self.user32.calls, [])

    def test_another_window_is_left_alone(self):
        self.assertEqual(self.send(hwnd=self.hwnd + 1), (False, 0))
        self.assertEqual(self.user32.calls, [])

    def test_a_widget_of_another_window_is_left_alone(self):
        other = QWidget()
        try:
            self.under = other
            self.assertEqual(self.send(), (False, 0))
            self.under = None
            self.assertEqual(self.send(), (False, 0))
        finally:
            other.deleteLater()
        self.assertEqual(self.user32.calls, [])

    def test_an_override_cursor_is_left_to_qt(self):
        QApplication.setOverrideCursor(QCursor(Qt.WaitCursor))
        try:
            self.assertEqual(self.send(), (False, 0))
        finally:
            QApplication.restoreOverrideCursor()
        self.assertEqual(self.user32.calls, [])
        self.assertEqual(self.send(), (True, 1))            # control: handled once restored

    def test_other_messages_and_event_types_are_left_alone(self):
        self.assertEqual(self.send(message=WM_MOUSEMOVE), (False, 0))
        self.assertEqual(self.filter.nativeEventFilter(QByteArray(b'xcb_generic_event_t'), 0), (False, 0))
        self.assertEqual(self.user32.calls, [])

    def test_a_cursor_handle_is_loaded_once(self):
        self.send()
        self.send()
        loads = [c for c in self.user32.calls if c[0] == 'LoadCursorW']
        self.assertEqual(len(loads), 1)
        self.assertEqual(len(self.user32.calls), 3)


class Install(unittest.TestCase):
    def test_nothing_is_installed_off_windows(self):
        app = mock.Mock()
        self.assertIsNone(wc.install(QWidget(), app, platform='linux'))
        app.installNativeEventFilter.assert_not_called()

    def test_on_windows_the_filter_is_installed_and_returned(self):
        app = mock.Mock()
        window = QWidget()
        try:
            cursor_filter = wc.install(window, app, platform='win32')
            self.assertIsInstance(cursor_filter, wc.ClientCursor)
            self.assertIs(cursor_filter.window, window)
            app.installNativeEventFilter.assert_called_once_with(cursor_filter)
        finally:
            window.deleteLater()

    def test_a_failure_does_not_stop_the_start(self):
        app = mock.Mock()
        app.installNativeEventFilter.side_effect = RuntimeError('boom')
        window = QWidget()
        try:
            self.assertIsNone(wc.install(window, app, platform='win32'))
        finally:
            window.deleteLater()

    def test_the_main_window_gets_one(self):
        from whisperwriter import main
        host = main.WhisperWriterApp.__new__(main.WhisperWriterApp)
        main.QObject.__init__(host)
        host.settings_window = None
        window = mock.Mock(name='window')
        with mock.patch.object(main, 'AppWindow', return_value=window), \
                mock.patch.object(main.WhisperWriterApp, 'connect_window'), \
                mock.patch.object(main.win_cursor, 'install', return_value='filter') as install:
            self.assertIs(host._ensure_settings_window(), window)
        install.assert_called_once_with(window, None)
        self.assertEqual(host.client_cursor, 'filter')


if __name__ == '__main__':
    unittest.main()
