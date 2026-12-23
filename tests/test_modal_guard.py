# Copyright 2026 Iblis Lin <iblis@apache.org>
# SPDX-License-Identifier: Apache-2.0
"""
A modal that a test did not expect fails that test at once (tests/modal_guard.py).

Run:  QT_QPA_PLATFORM=offscreen ~/venv/whisper-nib-314/bin/python -m unittest tests.test_modal_guard
"""
import os
import sys
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import sandboxed  # noqa: E402,F401
import contextlib
import io
import json
import subprocess
import time
import unittest
from unittest import mock

REPO = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(REPO, 'src'))
os.environ.setdefault('QT_QPA_PLATFORM', 'offscreen')

from PySide6.QtCore import QTimer  # noqa: E402
from PySide6.QtWidgets import QApplication, QDialog, QFileDialog, QMessageBox  # noqa: E402

APP = QApplication.instance() or QApplication(sys.argv)

import modal_guard  # noqa: E402
from wait_support import assert_within  # noqa: E402
from whisperwriter.ui.widgets.modal import Modal  # noqa: E402


def message():
    Modal.message(None, 'Update failed', 'the reason')


class Guard(unittest.TestCase):
    def outcome(self, *bodies, **attributes):
        """Run one planted test for each function: [(its number, what its failure says)], the seconds."""
        planted = type('Planted', (unittest.TestCase,),
                       {f'test_{n}': body for n, body in enumerate(bodies)} | attributes)
        result = unittest.TestResult()
        started = time.monotonic()
        with contextlib.redirect_stderr(io.StringIO()):
            unittest.TestSuite(planted(f'test_{n}') for n in range(len(bodies))).run(result)
        self.assertEqual(result.errors, [])
        self.assertEqual(result.testsRun, len(bodies))
        self.assertIs(modal_guard.STATE.test, self, 'what a planted test declared ended with it')
        return [(int(test.id()[-1]), text) for test, text in result.failures], time.monotonic() - started

    def assert_named(self, text):
        self.assertIn("'Update failed': 'the reason'", text)
        self.assertIn('not always the one that caused it', text)
        self.assertIn('in message', text, 'the stack names the place')

    def test_opened_by_the_test_itself(self):
        failures, seconds = self.outcome(lambda _t: message())
        self.assertEqual([n for n, _ in failures], [0])
        self.assert_named(failures[0][1])
        self.assertLess(seconds, 2)

    def test_opened_by_a_slot_during_a_wait(self):
        """The event loop drops a slot's exception; the wait must not use up its 20 s either."""
        def waits(test):
            QTimer.singleShot(0, message)
            assert_within(test, lambda: False, 'what never comes')
        failures, seconds = self.outcome(waits)
        self.assertEqual([n for n, _ in failures], [0], 'reported once')
        self.assert_named(failures[0][1])
        self.assertNotIn('what never comes;', failures[0][1])
        self.assertLess(seconds, 2)

    def test_opened_late_by_the_test_before(self):
        def leaves_it_behind(_test):
            QTimer.singleShot(0, message)

        def innocent(test):
            seen = []
            QTimer.singleShot(20, lambda: seen.append(1))
            assert_within(test, lambda: seen, 'the timer')
        failures, seconds = self.outcome(leaves_it_behind, innocent, lambda _t: None)
        self.assertEqual([n for n, _ in failures], [1])
        self.assertLess(seconds, 2)

    def test_opened_in_a_cleanup_or_between_two_tests(self):
        failures, _seconds = self.outcome(lambda t: t.addCleanup(message), lambda _t: None)
        self.assertEqual([n for n, _ in failures], [0])
        failures, _seconds = self.outcome(lambda _t: None, setUpClass=classmethod(lambda _c: message()))
        self.assertEqual([n for n, _ in failures], [0])

    def test_dialogs_of_qt(self):
        for name, opens in (('QDialog', lambda _t: QDialog().exec()),
                            ('a question', lambda _t: QMessageBox(QMessageBox.Question, '', 'a question').exec()),
                            *((name, lambda _t, name=name: getattr(QFileDialog, name)(None, 'Open'))
                              for name in modal_guard.FILE_DIALOGS)):
            with self.subTest(name):
                failures, seconds = self.outcome(opens)
                self.assertEqual(len(failures), 1)
                self.assertIn(f"{name}'\nThe test that fails", failures[0][1])
                self.assertLess(seconds, 2)

    def test_the_program_sees_a_rejected_modal_and_no_file(self):
        def looks(test):
            test.assertIs(Modal.confirm(None, 't', 'x'), False)
            test.assertEqual(QFileDialog.getOpenFileName(None, 'Open'), ('', ''))
            with test.assertRaises(AssertionError):
                modal_guard.fail_on_unexpected()
        self.assertEqual(self.outcome(looks)[0], [])

    def test_a_test_that_declares_it_gets_the_real_one(self):
        def answers(test):
            QTimer.singleShot(0, lambda: Modal.running().accept())
            test.assertIs(Modal.confirm(None, 't', 'x'), True)

        def for_itself(test):
            test.REAL_MODALS = True
            answers(test)
        self.assertEqual(self.outcome(answers, REAL_MODALS=True)[0], [])
        failures, _seconds = self.outcome(for_itself, lambda _t: message())
        self.assertEqual([n for n, _ in failures], [1], 'one test declares for itself only')

    def test_a_declared_modal_that_nobody_answers_is_closed(self):
        with mock.patch.object(modal_guard, 'REAL_LIMIT_S', 0.2):
            failures, _seconds = self.outcome(
                lambda t: t.assertIs(Modal.confirm(None, 't', 'x'), False), REAL_MODALS=True)
        self.assertEqual(len(failures), 1)
        self.assertIn('nobody answered for 0.2 s', failures[0][1])

    def test_the_end_of_a_patch_puts_the_guard_back(self):
        def patched(test):
            for owner, name in ((Modal, 'exec'), (QDialog, 'exec'), (QFileDialog, 'getOpenFileName')):
                with mock.patch.object(owner, name, return_value=1):
                    test.assertEqual(getattr(owner, name)(), 1)
        failures, _seconds = self.outcome(patched, lambda _t: message(), lambda _t: QDialog().exec(),
                                          lambda _t: QFileDialog.getOpenFileName(None, 'Open'))
        self.assertEqual([n for n, _ in failures], [1, 2, 3])

    def test_installing_it_twice_wraps_once(self):
        before = unittest.TestCase.run, Modal.exec, QDialog.exec, list(sys.meta_path)
        modal_guard.install()
        self.assertEqual(before, (unittest.TestCase.run, Modal.exec, QDialog.exec, list(sys.meta_path)))


class ALateController(unittest.TestCase):
    """The case that stopped a shard, forced (tests/fixtures/late_controller_probe.py)."""
    FIRST = 'test_a_failed_launch_after_the_release_says_why_and_quits'
    LAST = 'test_the_tray_ends_through_exit_now_when_given'

    def probe(self, *arguments):
        path = os.path.join(REPO, 'tests', 'fixtures', 'late_controller_probe.py')
        done = subprocess.run([sys.executable, path, *arguments], capture_output=True, text=True,
                              encoding='utf-8', timeout=120)
        self.assertEqual(done.returncode, 0, done.stderr[-3000:])
        return json.loads(done.stdout.splitlines()[-1])

    def test_it_ends_with_its_own_test(self):
        seen = self.probe()
        self.assertEqual((seen['late'], list(seen['failed'])), (0, [self.FIRST]))

    def test_without_that_the_next_test_fails_at_once_and_does_not_hang(self):
        seen = self.probe('--no-cleanup')
        self.assertEqual((seen['late'], list(seen['failed'])), (1, [self.FIRST, self.LAST]))
        self.assertIn('a modal opened that this test did not expect', seen['failed'][self.LAST])
        self.assertIn('on_install_ended', seen['failed'][self.LAST])


if __name__ == '__main__':
    unittest.main()
