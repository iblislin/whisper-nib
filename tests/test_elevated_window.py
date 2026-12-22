# Copyright 2026 Iblis Lin <iblis@apache.org>
# SPDX-License-Identifier: Apache-2.0
"""
A program run as administrator in front keeps the hotkey from a WhisperNib that is not (#159,
elevated_window.py).

Measured on a Windows test machine (tools/windows-hook-probe): with an elevated window in front, a
low-level keyboard hook of a non-elevated process saw 0 of 3 right-Ctrl presses, an elevated hook
3 of 3. The app cannot get the keys, so it says so, once per such program, with the way out.

Windows is a fake here: the foreground window, its process's elevation and the errors Windows gives
are what the tests set; the notifier records its calls.

Run: QT_QPA_PLATFORM=offscreen ~/venv/whisper-nib-314/bin/python -m unittest tests.test_elevated_window -v
"""
import os
import sys
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import sandboxed  # noqa: E402,F401
import unittest

REPO = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(REPO, 'src'))
os.environ.setdefault('QT_QPA_PLATFORM', 'offscreen')

from i18n_support import zh_tw_module  # noqa: E402
zh_tw_module(globals())

from whisperwriter import elevated_window  # noqa: E402

OWN_PID = 4000
ACCESS_DENIED = 5
INVALID_PARAMETER = 87


class WinError(OSError):
    def __init__(self, code):
        super().__init__(code, f'error {code}')
        self.winerror = code


class FakeProcess:
    def __init__(self, path, elevated=False, open_error=None, token_error=None):
        self.path, self.elevated = path, elevated
        self.open_error, self.token_error = open_error, token_error


class FakeWindows:
    """The calls elevated_window makes of Windows."""

    def __init__(self, own_elevated=False):
        self.own = own_elevated
        self.front = None               # Foreground(pid, window class) or None
        self.processes = {}
        self.opened = []
        self.closed = []

    def show(self, pid, process=None, window_class='AppWindow'):
        if process is not None:
            self.processes[pid] = process
        self.front = elevated_window.Foreground(pid, window_class)

    def own_elevated(self):
        return self.own

    def foreground(self):
        return self.front

    def open_process(self, pid):
        process = self.processes[pid]
        if process.open_error:
            raise WinError(process.open_error)
        self.opened.append(pid)
        return pid

    def image_path(self, handle):
        return self.processes[handle].path

    def token_elevation(self, handle):
        process = self.processes[handle]
        if process.token_error:
            raise WinError(process.token_error)
        return 1 if process.elevated else 0

    def close(self, handle):
        self.closed.append(handle)


class Case(unittest.TestCase):
    def setUp(self):
        self.windows = FakeWindows()
        self.notices = []
        self.watcher = elevated_window.Watcher(
            lambda title, message: self.notices.append((title, message)),
            system=self.windows, own_pid=OWN_PID)

    def bring(self, pid, *args, **kwargs):
        self.windows.show(pid, *args, **kwargs)
        return self.watcher.poll()


class AProgramRunAsAdministrator(Case):
    def test_is_named_in_one_notice_with_the_way_out(self):
        self.bring(100, FakeProcess(r'C:\LegacyApp\LegacyApp.exe', elevated=True))
        self.assertEqual(len(self.notices), 1)
        title, message = self.notices[0]
        self.assertIn('LegacyApp.exe', title + message)
        self.assertIn('系統管理員', message)
        self.assertIn('以系統管理員身分執行', message)       # the way out, in Windows' own words

    def test_is_told_once_however_often_it_comes_back(self):
        legacy = FakeProcess(r'C:\LegacyApp\LegacyApp.exe', elevated=True)
        self.bring(100, legacy)
        self.bring(200, FakeProcess(r'C:\Windows\notepad.exe'))
        self.bring(100)
        self.bring(101, FakeProcess(r'C:\LEGACYAPP\LEGACYAPP.EXE', elevated=True))   # started again
        self.assertEqual(len(self.notices), 1)

    def test_a_second_such_program_gets_its_own_notice(self):
        self.bring(100, FakeProcess(r'C:\LegacyApp\LegacyApp.exe', elevated=True))
        self.bring(300, FakeProcess(r'C:\Tools\Other.exe', elevated=True))
        self.assertEqual(len(self.notices), 2)
        self.assertIn('Other.exe', ''.join(self.notices[1]))

    def test_is_told_when_the_own_elevation_cannot_be_read(self):
        def fail():
            raise WinError(ACCESS_DENIED)
        self.windows.own_elevated = fail
        with self.assertLogs('whisperwriter.elevated_window', 'WARNING'):
            self.bring(100, FakeProcess(r'C:\LegacyApp\LegacyApp.exe', elevated=True))
        self.assertEqual(len(self.notices), 1)

    def test_the_handles_it_opened_are_closed(self):
        self.bring(100, FakeProcess(r'C:\LegacyApp\LegacyApp.exe', elevated=True))
        self.bring(200, FakeProcess(r'C:\Windows\notepad.exe'))
        self.assertEqual(sorted(self.windows.opened), [100, 200])
        self.assertEqual(sorted(self.windows.closed), [100, 200])


class NothingToSay(Case):
    def test_a_program_that_is_not_elevated(self):
        self.bring(200, FakeProcess(r'C:\Windows\notepad.exe'))
        self.assertEqual(self.notices, [])
        self.assertEqual(self.windows.opened, [200])     # it was looked at

    def test_when_whisper_nib_itself_runs_as_administrator(self):
        self.windows.own = True
        self.bring(100, FakeProcess(r'C:\LegacyApp\LegacyApp.exe', elevated=True))
        self.assertEqual(self.notices, [])

    def test_its_own_elevation_is_looked_at_once(self):
        calls = []
        self.windows.own_elevated = lambda: calls.append(1) or False
        self.bring(200, FakeProcess(r'C:\Windows\notepad.exe'))
        self.bring(300, FakeProcess(r'C:\Tools\Other.exe'))
        self.assertEqual(calls, [1])

    def test_its_own_window_in_front_is_not_looked_at(self):
        self.bring(OWN_PID, FakeProcess(r'C:\WhisperNib\WhisperNib.exe', elevated=True))
        self.assertEqual(self.windows.opened, [])
        self.assertEqual(self.notices, [])

    def test_no_window_in_front(self):
        self.windows.front = None
        self.assertIsNone(self.watcher.poll())
        self.assertEqual(self.notices, [])

    def test_the_same_window_is_looked_at_once_while_it_stays_in_front(self):
        self.bring(200, FakeProcess(r'C:\Windows\notepad.exe'))
        self.watcher.poll()
        self.watcher.poll()
        self.assertEqual(self.windows.opened, [200])

    def test_a_process_that_is_gone_is_not_called_elevated(self):
        self.bring(100, FakeProcess(r'C:\LegacyApp\LegacyApp.exe', open_error=INVALID_PARAMETER))
        self.assertEqual(self.notices, [])


class AccessDeniedCountsAsElevated(Case):
    """A non-elevated process may not open what runs above it: that is the case to tell."""

    def test_the_process_cannot_be_opened(self):
        with self.assertLogs('whisperwriter.elevated_window', 'INFO') as logged:
            self.bring(100, FakeProcess(None, open_error=ACCESS_DENIED), window_class='ThunderRT6FormDC')
        self.assertEqual(len(self.notices), 1)
        title, message = self.notices[0]
        self.assertEqual(title, '快捷鍵在前面的程式裡沒有作用')
        self.assertIn('以系統管理員身分執行', message)
        self.assertIn('class:ThunderRT6FormDC', ''.join(logged.output))

    def test_the_window_title_is_never_read(self):
        """A window title may carry personal data, and notify() prints its text."""
        self.assertEqual(elevated_window.Foreground._fields, ('pid', 'window_class'))

    def test_its_token_cannot_be_read(self):
        self.bring(100, FakeProcess(r'C:\LegacyApp\LegacyApp.exe', token_error=ACCESS_DENIED))
        self.assertEqual(len(self.notices), 1)
        self.assertIn('LegacyApp.exe', ''.join(self.notices[0]))

    def test_once_per_window_class_when_the_file_is_unknown(self):
        denied = FakeProcess(None, open_error=ACCESS_DENIED)
        self.bring(100, denied, window_class='ThunderRT6FormDC')
        self.bring(200, FakeProcess(r'C:\Windows\notepad.exe'))
        self.bring(100, window_class='ThunderRT6FormDC')
        self.bring(400, FakeProcess(None, open_error=ACCESS_DENIED), window_class='OtherClass')
        self.assertEqual(len(self.notices), 2)


class TheNoticeOffersTheSwitch(unittest.TestCase):
    """#159: in the installed program a click on the notice turns on 「以系統管理員身分執行」, so the
    notice says that, and the click handler reaches notify()."""

    def setUp(self):
        self.windows = FakeWindows()
        self.notices = []
        self.offer = lambda: None

    def watcher(self, offer):
        return elevated_window.Watcher(lambda *args: self.notices.append(args),
                                       system=self.windows, own_pid=OWN_PID, offer=offer)

    def test_the_click_handler_goes_with_the_notice(self):
        watcher = self.watcher(self.offer)
        self.windows.show(100, FakeProcess(r'C:\LegacyApp\LegacyApp.exe', elevated=True))
        watcher.poll()
        title, message, on_click = self.notices[0]
        self.assertIs(on_click, self.offer)
        self.assertIn('按這則通知', message)
        self.assertIn('以系統管理員身分執行', message)
        self.assertNotIn('按右鍵', message)

    def test_unnamed_program_too(self):
        watcher = self.watcher(self.offer)
        self.windows.show(100, FakeProcess(None, open_error=ACCESS_DENIED))
        watcher.poll()
        self.assertIn('按這則通知', self.notices[0][1])
        self.assertEqual(len(self.notices[0]), 3)

    def test_without_an_offer_the_notice_names_the_right_click(self):
        """From source there is no installed program to switch: the old text, two arguments."""
        watcher = self.watcher(None)
        self.windows.show(100, FakeProcess(r'C:\LegacyApp\LegacyApp.exe', elevated=True))
        watcher.poll()
        self.assertEqual(len(self.notices[0]), 2)
        self.assertIn('按右鍵', self.notices[0][1])


class OffWindows(unittest.TestCase):
    def test_a_watcher_without_windows_does_nothing(self):
        notices = []
        watcher = elevated_window.Watcher(lambda *a: notices.append(a), system=None)
        self.assertIsNone(watcher.poll())
        self.assertEqual(notices, [])

    @unittest.skipIf(sys.platform == 'win32', 'the default system is the real one on Windows')
    def test_the_default_system_off_windows_is_none(self):
        self.assertIsNone(elevated_window.default_system())


if __name__ == '__main__':
    unittest.main()
