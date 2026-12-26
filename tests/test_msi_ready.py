# Copyright 2026 Iblis Lin <iblis@apache.org>
# SPDX-License-Identifier: Apache-2.0
"""msi_ready: what is asked of Windows Installer before the program ends for an update (#211)."""
import os
import sys
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import sandboxed  # noqa: E402,F401
import contextlib
import io
import unittest

sys.path.insert(0, os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), 'src'))

from whisperwriter import msi_ready  # noqa: E402


class FakeSystem:
    def __init__(self, answer):
        self.answer, self.asked = answer, []

    def _say(self, what):
        self.asked.append(what)
        if isinstance(self.answer, Exception):
            raise self.answer
        return self.answer

    open_mutex = verify_package = _say


class AnotherInstallation(unittest.TestCase):
    def busy(self, answer):
        with contextlib.redirect_stdout(io.StringIO()):
            return msi_ready.installer_busy(FakeSystem(answer))

    def test_the_mutex_exists_or_may_not_be_opened(self):
        self.assertTrue(self.busy(0))
        self.assertTrue(self.busy(msi_ready.ERROR_ACCESS_DENIED))

    def test_no_mutex_another_error_or_a_fault_is_no(self):
        for answer in (2, 6, 87, OSError('x'), AttributeError('x')):
            self.assertFalse(self.busy(answer), answer)

    def test_it_asks_for_windows_installers_own_name(self):
        system = FakeSystem(2)
        msi_ready.installer_busy(system)
        self.assertEqual(system.asked, ['Global\\_MSIExecute'])


class APackage(unittest.TestCase):
    def test_the_code_is_passed_on_and_a_fault_lets_the_update_go_on(self):
        for answer, code in ((0, 0), (1620, 1620), (1619, 1619), (OSError('x'), 0)):
            with contextlib.redirect_stdout(io.StringIO()):
                self.assertEqual(msi_ready.package_error('a.msi', FakeSystem(answer)), code)


@unittest.skipIf(sys.platform == 'win32', 'Windows answers for itself')
class Elsewhere(unittest.TestCase):
    def test_nothing_is_busy_and_every_file_is_good(self):
        self.assertFalse(msi_ready.installer_busy())
        self.assertEqual(msi_ready.package_error('/none'), 0)


class Waiting(unittest.TestCase):
    def setUp(self):
        self.now, self.running = 0.0, True
        self.wait = msi_ready.BusyWait(lambda: self.running, lambda: self.now)

    def blocks(self, now):
        self.now = now
        with contextlib.redirect_stdout(io.StringIO()) as out:
            answer = self.wait.blocks()
        self.said = out.getvalue()
        return answer

    def test_ten_minutes_at_the_most_and_said_once(self):
        self.assertTrue(self.blocks(5))
        self.assertTrue(self.blocks(5 + msi_ready.WAIT_S - 1))
        self.assertFalse(self.blocks(5 + msi_ready.WAIT_S))
        self.assertIn('goes on', self.said)
        self.assertFalse(self.blocks(5 + msi_ready.WAIT_S + 1))
        self.assertEqual(self.said, '')

    def test_another_one_and_another_update_wait_again(self):
        self.assertTrue(self.blocks(0))
        self.running = False
        self.assertFalse(self.blocks(1))
        self.running = True
        self.assertTrue(self.blocks(2000))
        self.wait.begin()                       # cancelled, and asked again an hour later
        self.assertTrue(self.blocks(9000))


if __name__ == '__main__':
    unittest.main()
