# Copyright 2026 Iblis Lin <iblis@apache.org>
# SPDX-License-Identifier: Apache-2.0
"""
#191: on Windows a tray click must always open the window, even right after a double click.

Run:  QT_QPA_PLATFORM=offscreen ~/venv/whisper-nib-314/bin/python -m unittest tests.test_win_tray_select

All of it runs on Linux: the Windows calls are fakes. What Qt itself does with the messages
(it drops the select after a double click) was measured on a Windows test machine; the
numbers are in win_tray_select's docstring and the CHANGELOG.
"""
import os
import sys
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import sandboxed  # noqa: E402,F401
import unittest  # noqa: E402
from unittest import mock  # noqa: E402

REPO = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(REPO, 'src'))
os.environ.setdefault('QT_QPA_PLATFORM', 'offscreen')

from PySide6.QtWidgets import QApplication, QSystemTrayIcon  # noqa: E402

from whisperwriter import tray as tray_mod  # noqa: E402
from whisperwriter import win_tray_select as wts  # noqa: E402

APP = QApplication.instance() or QApplication([])

ICON_ID = 0
WM_LBUTTONDOWN, WM_LBUTTONUP, WM_RBUTTONUP, WM_CONTEXTMENU = 0x201, 0x202, 0x205, 0x7B


def tray_lparam(event, icon_id=ICON_ID):
    """NOTIFYICON_VERSION_4: the event in the low word, the icon id in the high word."""
    return (icon_id << 16) | event


class KeepFromQt(unittest.TestCase):
    def test_a_double_click_on_the_tray_is_kept_from_qt(self):
        self.assertTrue(wts.keep_from_qt(wts.QT_TRAY_MESSAGE, tray_lparam(wts.WM_LBUTTONDBLCLK)))

    def test_with_any_icon_id(self):
        self.assertTrue(wts.keep_from_qt(wts.QT_TRAY_MESSAGE,
                                         tray_lparam(wts.WM_LBUTTONDBLCLK, icon_id=7)))

    def test_the_select_and_every_other_tray_event_reach_qt(self):
        for event in (wts.NIN_SELECT, wts.NIN_KEYSELECT, WM_LBUTTONDOWN, WM_LBUTTONUP,
                      WM_RBUTTONUP, WM_CONTEXTMENU, 0x200):
            with self.subTest(event=hex(event)):
                self.assertFalse(wts.keep_from_qt(wts.QT_TRAY_MESSAGE, tray_lparam(event)))

    def test_a_double_click_value_in_another_message_reaches_qt(self):
        # The same number in a message that is not the tray's (WM_LBUTTONDBLCLK itself, a
        # WM_COMMAND, the TaskbarCreated broadcast) is none of our business.
        for message in (wts.WM_LBUTTONDBLCLK, 0x0111, wts.QT_TRAY_MESSAGE + 1, 0xC123):
            with self.subTest(message=hex(message)):
                self.assertFalse(wts.keep_from_qt(message, tray_lparam(wts.WM_LBUTTONDBLCLK)))

    def test_qt_s_tray_message_number(self):
        # MYWM_NOTIFYICON in qwindowssystemtrayicon.cpp is WM_APP + 101
        self.assertEqual(wts.QT_TRAY_MESSAGE, 0x8000 + 101)


class FakeSystem:
    def __init__(self, windows=(11,), subclass_ok=True):
        self.windows = list(windows)
        self.subclass_ok = subclass_ok
        self.asked_pid = None
        self.subclassed = {}

    def find_tray_windows(self, pid):
        self.asked_pid = pid
        return list(self.windows)

    def subclass(self, hwnd, proc):
        if self.subclass_ok:
            self.subclassed[hwnd] = proc
        return self.subclass_ok


class Guard(unittest.TestCase):
    def test_subclasses_the_tray_windows_of_this_process(self):
        system = FakeSystem(windows=(11, 12))
        guard = wts.SelectGuard(system)
        self.assertEqual(guard.install(4321), 2)
        self.assertEqual(system.asked_pid, 4321)
        self.assertEqual(sorted(system.subclassed), [11, 12])

    def test_a_second_install_does_not_subclass_twice(self):
        system = FakeSystem()
        guard = wts.SelectGuard(system)
        guard.install(1)
        guard.install(1)
        self.assertEqual(guard.windows, [11])

    def test_a_window_windows_refused_is_not_counted(self):
        guard = wts.SelectGuard(FakeSystem(subclass_ok=False))
        self.assertEqual(guard.install(1), 0)

    def test_the_installed_procedure_keeps_only_the_double_click(self):
        system = FakeSystem()
        guard = wts.SelectGuard(system, log=mock.Mock())
        guard.install(1)
        proc = system.subclassed[11]
        self.assertTrue(proc(wts.QT_TRAY_MESSAGE, tray_lparam(wts.WM_LBUTTONDBLCLK)))
        self.assertFalse(proc(wts.QT_TRAY_MESSAGE, tray_lparam(wts.NIN_SELECT)))
        self.assertFalse(proc(wts.QT_TRAY_MESSAGE, tray_lparam(WM_LBUTTONUP)))
        self.assertEqual(guard.kept, 1)

    def test_each_kept_double_click_is_logged(self):
        log = mock.Mock()
        guard = wts.SelectGuard(FakeSystem(), log=log)
        guard.filter(wts.QT_TRAY_MESSAGE, tray_lparam(wts.WM_LBUTTONDBLCLK))
        guard.filter(wts.QT_TRAY_MESSAGE, tray_lparam(wts.NIN_SELECT))
        self.assertEqual(log.info.call_count, 1)


class Install(unittest.TestCase):
    def test_nothing_outside_windows(self):
        system = FakeSystem()
        self.assertIsNone(wts.install(platform='linux', system=system))
        self.assertIsNone(system.asked_pid)

    def test_on_windows_it_guards_this_process_by_default(self):
        system = FakeSystem()
        guard = wts.install(platform='win32', system=system)
        self.assertIsInstance(guard, wts.SelectGuard)
        self.assertEqual(system.asked_pid, os.getpid())
        self.assertEqual(guard.windows, [11])

    def test_a_failure_never_stops_the_tray(self):
        system = mock.Mock()
        system.find_tray_windows.side_effect = OSError('no')
        with self.assertLogs('whisperwriter.win_tray_select', 'WARNING'):
            self.assertIsNone(wts.install(platform='win32', system=system, pid=1))


class FakeUser32:
    def __init__(self, foreground=0, visible=True, iconic=False):
        self.foreground, self.visible, self.iconic = foreground, visible, iconic

    def GetForegroundWindow(self):
        return self.foreground

    def IsWindowVisible(self, hwnd):
        return self.visible

    def IsIconic(self, hwnd):
        return self.iconic


class FrontState(unittest.TestCase):
    def test_in_front(self):
        self.assertEqual(wts.front_state(5, 'win32', FakeUser32(foreground=5)), 'in front')

    def test_behind(self):
        self.assertEqual(wts.front_state(5, 'win32', FakeUser32(foreground=9)), 'behind')

    def test_minimised(self):
        self.assertEqual(wts.front_state(5, 'win32', FakeUser32(foreground=5, iconic=True)),
                         'minimised')

    def test_hidden(self):
        self.assertEqual(wts.front_state(5, 'win32', FakeUser32(foreground=5, visible=False)),
                         'hidden')

    def test_nothing_outside_windows_or_without_a_handle(self):
        self.assertIsNone(wts.front_state(5, 'linux', FakeUser32(foreground=5)))
        self.assertIsNone(wts.front_state(0, 'win32', FakeUser32()))

    def test_a_failure_is_reported_not_raised(self):
        broken = mock.Mock()
        broken.IsWindowVisible.side_effect = OSError
        self.assertEqual(wts.front_state(5, 'win32', broken), 'unknown (OSError)')


class TrayUsesTheGuard(unittest.TestCase):
    def make_tray(self, opened):
        return tray_mod.Tray(APP, on_open_window=lambda: opened.append(1), on_correct=lambda: None,
                             on_open_logs=lambda: None, on_exit=lambda: None)

    def test_show_installs_the_guard_once(self):
        mock.patch.object(QSystemTrayIcon, 'show').start()
        install = mock.patch.object(tray_mod.win_tray_select, 'install',
                                    return_value='guard').start()
        self.addCleanup(mock.patch.stopall)
        tray = self.make_tray([])
        tray.show()
        tray.show()
        install.assert_called_once_with()
        self.assertEqual(tray.click_guard, 'guard')

    def test_every_activation_is_logged_with_its_reason(self):
        opened = []
        tray = self.make_tray(opened)
        with self.assertLogs('whisperwriter.tray', 'INFO') as logs:
            tray._activated(QSystemTrayIcon.Trigger)
            tray._activated(QSystemTrayIcon.Context)
        self.assertEqual(len(opened), 1)
        self.assertIn('Trigger', logs.output[0])
        self.assertIn('Context', logs.output[1])


class ShowWindowSaysWhatItDid(unittest.TestCase):
    """Each opening of the window prints one line: built now or not, and (Windows) where the
    window ended up, so a click that "did nothing" leaves evidence in the log."""

    def host(self):
        from PySide6.QtCore import QObject
        from whisperwriter import main
        host = main.WhisperWriterApp.__new__(main.WhisperWriterApp)
        QObject.__init__(host)
        host.settings_window = None
        window = mock.Mock(name='window')
        window.internalWinId.return_value = 77

        def ensure():
            host.settings_window = window
            return window
        host._ensure_settings_window = ensure
        return host, window, main

    def lines(self, host, main, where):
        printed = []
        with mock.patch.object(main.win_tray_select, 'front_state', return_value=where) as front, \
                mock.patch('builtins.print', side_effect=lambda *a, **k: printed.append(a[0])):
            host.show_window()
        return printed, front

    def test_the_first_opening_builds_the_window_and_says_so(self):
        host, window, main = self.host()
        printed, front = self.lines(host, main, 'in front')
        window.bring_to_front.assert_called_once_with()
        front.assert_called_once_with(77)
        self.assertEqual(len(printed), 1)
        self.assertRegex(printed[0], r'^Window: opened in \d+ ms \(built now\), in front$')

    def test_a_later_opening_does_not_say_built(self):
        host, window, main = self.host()
        self.lines(host, main, 'in front')
        printed, _ = self.lines(host, main, 'behind')
        self.assertRegex(printed[0], r'^Window: opened in \d+ ms, behind$')

    def test_outside_windows_the_line_has_no_place(self):
        host, window, main = self.host()
        printed, _ = self.lines(host, main, None)
        self.assertRegex(printed[0], r'^Window: opened in \d+ ms \(built now\)$')


if __name__ == '__main__':
    unittest.main()
