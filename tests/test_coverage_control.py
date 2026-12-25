# Copyright 2026 Iblis Lin <iblis@apache.org>
# SPDX-License-Identifier: Apache-2.0
"""
#378: runs the lines of tests/fixtures/coverage_control/control.py that the coverage report must show as
run: here, in a thread of Python, in a thread of Qt, in a program that a test starts, and in one that ends
with os._exit. Without coverage it only checks that they run. `never` is called by nobody.

Run:  python -m unittest tests.test_coverage_control -v
"""
import os
import sys
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import sandboxed  # noqa: E402,F401
import subprocess
import threading
import unittest

os.environ.setdefault('QT_QPA_PLATFORM', 'offscreen')

FOLDER = os.path.join(os.path.dirname(os.path.abspath(__file__)), 'fixtures', 'coverage_control')
sys.path.insert(0, FOLDER)
import control  # noqa: E402


class TheControlRuns(unittest.TestCase):
    def child(self, code):
        done = subprocess.run([sys.executable, '-c', f'import os, sys; sys.path.insert(0, {FOLDER!r}); import control; {code}'],
                              capture_output=True, text=True, timeout=60)
        self.assertEqual((done.returncode, done.stderr), (0, ''))
        return done.stdout.strip()

    def test_in_this_process(self):
        self.assertEqual(control.in_process(), 'in_process')

    def test_in_a_python_thread(self):
        got = []
        thread = threading.Thread(target=lambda: got.append(control.in_a_python_thread()))
        thread.start()
        thread.join(60)
        self.assertEqual(got, ['in_a_python_thread'])

    def test_in_a_qt_thread(self):
        from PySide6.QtCore import QThread
        got = []

        class Worker(QThread):
            def run(self):
                got.append(control.in_a_qt_thread())
        worker = Worker()
        worker.start()
        self.assertTrue(worker.wait(60000))
        self.assertEqual(got, ['in_a_qt_thread'])

    def test_in_a_program_that_a_test_starts(self):
        self.assertEqual(self.child('print(control.in_a_child())'), 'in_a_child')

    def test_in_a_program_that_ends_without_exit_handlers(self):
        self.assertEqual(self.child('print(control.in_a_child_that_ends_hard(), flush=True); os._exit(0)'),
                         'in_a_child_that_ends_hard')


if __name__ == '__main__':
    unittest.main()
