# Copyright 2026 Iblis Lin <iblis@apache.org>
# SPDX-License-Identifier: Apache-2.0
"""
Start-up priority guard (#100): process_priority.raise_startup_priority, and the wiring
in main.py that logs its line once the log is open.

Fakes only: the Windows process-class calls and the Linux nice value are injected, so no
test changes a real priority. The relaunch path (the msiexec flags) is in test_updater.

Run:  QT_QPA_PLATFORM=offscreen /home/iblis/venv/whisper-nib-314/bin/python -m unittest tests.test_startup_priority -v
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

from whisperwriter import process_priority as priority  # noqa: E402

NORMAL = 0x00000020
HIGH = 0x00000080
IDLE = 0x00000040
BELOW_NORMAL = 0x00004000
ABOVE_NORMAL = 0x00008000
CURRENT_PROCESS = -1


def fake_kernel32(current, set_ok=1):
    k = mock.Mock()
    k.GetCurrentProcess.return_value = CURRENT_PROCESS
    k.GetPriorityClass.return_value = current
    k.SetPriorityClass.return_value = set_ok
    return k


class Classes(unittest.TestCase):
    def test_the_values_win32_defines(self):
        self.assertEqual(priority.NORMAL_PRIORITY_CLASS, NORMAL)
        self.assertEqual(priority.IDLE_PRIORITY_CLASS, IDLE)


class WindowsGuard(unittest.TestCase):
    def test_normal_is_left_alone_and_logs_nothing(self):
        k = fake_kernel32(NORMAL)
        self.assertIsNone(priority.raise_startup_priority('win32', kernel32=k))
        k.SetPriorityClass.assert_not_called()

    def test_above_normal_and_high_are_left_alone(self):
        for cls in (ABOVE_NORMAL, HIGH):
            with self.subTest(cls=hex(cls)):
                k = fake_kernel32(cls)
                self.assertIsNone(priority.raise_startup_priority('win32', kernel32=k))
                k.SetPriorityClass.assert_not_called()

    def test_below_normal_is_raised_to_normal_and_logged_with_the_class_found(self):
        k = fake_kernel32(BELOW_NORMAL)
        line = priority.raise_startup_priority('win32', kernel32=k)
        k.SetPriorityClass.assert_called_once_with(CURRENT_PROCESS, NORMAL)
        self.assertTrue(line.startswith('INFO '))
        self.assertIn('BELOW_NORMAL_PRIORITY_CLASS', line)
        self.assertIn('0x4000', line)
        self.assertIn('raised', line)

    def test_idle_is_raised_to_normal_and_logged_with_the_class_found(self):
        k = fake_kernel32(IDLE)
        line = priority.raise_startup_priority('win32', kernel32=k)
        k.SetPriorityClass.assert_called_once_with(CURRENT_PROCESS, NORMAL)
        self.assertIn('IDLE_PRIORITY_CLASS', line)
        self.assertIn('0x40', line)

    def test_a_refused_raise_is_logged_and_says_the_children_stay_below_normal(self):
        k = fake_kernel32(IDLE, set_ok=0)
        line = priority.raise_startup_priority('win32', kernel32=k)
        k.SetPriorityClass.assert_called_once_with(CURRENT_PROCESS, NORMAL)
        self.assertIn('IDLE_PRIORITY_CLASS', line)
        self.assertIn('could not be raised', line)

    def test_an_unreadable_class_is_logged_and_nothing_is_changed(self):
        k = fake_kernel32(0)
        line = priority.raise_startup_priority('win32', kernel32=k)
        k.SetPriorityClass.assert_not_called()
        self.assertIn('could not be read', line)


class LinuxGuard(unittest.TestCase):
    def test_nice_zero_is_left_alone(self):
        getpriority = mock.Mock(return_value=0)
        self.assertIsNone(priority.raise_startup_priority('linux', getpriority=getpriority))
        getpriority.assert_called_once_with(priority.PRIO_PROCESS, 0)

    def test_a_positive_nice_is_logged_and_only_read_never_changed(self):
        getpriority = mock.Mock(return_value=5)
        line = priority.raise_startup_priority('linux', getpriority=getpriority)
        self.assertTrue(line.startswith('INFO '))
        self.assertIn('nice 5', line)
        self.assertIn('privileges', line)
        getpriority.assert_called_once_with(priority.PRIO_PROCESS, 0)

    def test_a_negative_nice_is_left_alone(self):
        getpriority = mock.Mock(return_value=-5)
        self.assertIsNone(priority.raise_startup_priority('linux', getpriority=getpriority))


class OtherPlatforms(unittest.TestCase):
    def test_darwin_reads_and_changes_nothing(self):
        k = mock.Mock()
        getpriority = mock.Mock()
        self.assertIsNone(priority.raise_startup_priority(
            'darwin', kernel32=k, getpriority=getpriority))
        k.SetPriorityClass.assert_not_called()
        getpriority.assert_not_called()


class OsRefusal(unittest.TestCase):
    def test_an_os_error_is_logged_and_never_raised(self):
        getpriority = mock.Mock(side_effect=OSError('refused'))
        line = priority.raise_startup_priority('linux', getpriority=getpriority)
        self.assertTrue(line.startswith('INFO '))
        self.assertIn('not checked', line)


class Wiring(unittest.TestCase):
    """The guard runs after the claim and before any heavy import; its line is printed only
    after prepare_frozen_environment() has opened the log (a windowed build has no stdout)."""

    def test_the_order_in_main_py(self):
        with open(os.path.join(REPO, 'src', 'whisperwriter', 'main.py'), encoding='utf-8') as f:
            source = f.read()
        claim = source.index('if _CLAIM in (single_instance.WOKE, single_instance.WAITING):')
        guard = source.index('raise_startup_priority()')
        heavy = source.index('import ctranslate2')
        opened = source.index('frozen_paths = app_paths.prepare_frozen_environment()')
        logged = source.index('print(_PRIORITY_NOTE)')
        self.assertLess(claim, guard)
        self.assertLess(guard, heavy)
        self.assertLess(opened, logged)


if __name__ == '__main__':
    unittest.main()
