# Copyright 2026 Iblis Lin <iblis@apache.org>
# SPDX-License-Identifier: Apache-2.0
"""
#180: a Python signal handler runs while Qt's event loop waits.

Python runs a handler only when the main thread next runs Python code, and Qt's loop waits in C++:
in tools/gnome-test the evdev backend's SIGTERM handler ran 24 s after the window manager's SIGTERM
(and the program ended only then). `signal_wakeup.install` makes the signal wake the loop.
"""
import os
import sys
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import sandboxed  # noqa: E402,F401
import signal
import threading
import time
import unittest

REPO = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(REPO, 'src'))
os.environ.setdefault('QT_QPA_PLATFORM', 'offscreen')

from PySide6.QtCore import QEventLoop, QObject, QTimer  # noqa: E402
from PySide6.QtWidgets import QApplication  # noqa: E402

APP = QApplication.instance() or QApplication(sys.argv)

from whisperwriter import signal_wakeup  # noqa: E402

# The loop's own way out when the handler does not run: far longer than a wake-up takes, and the
# limit the test allows is below it.
GUARD_MS = 6000
LIMIT_S = 3.0


@unittest.skipIf(sys.platform == 'win32', 'POSIX signals')
class TheLoopWakesForASignal(unittest.TestCase):
    def run_loop_until_the_signal(self):
        """Seconds from sending SIGUSR2 (from another thread) to its Python handler, while a
        QEventLoop waits with nothing of Python's to run."""
        loop = QEventLoop()
        handled = []

        def handler(signum, frame):
            handled.append(time.monotonic())
            loop.quit()
        previous = signal.signal(signal.SIGUSR2, handler)
        self.addCleanup(signal.signal, signal.SIGUSR2, previous)
        guard = QTimer()
        guard.setSingleShot(True)
        guard.timeout.connect(loop.quit)
        guard.start(GUARD_MS)
        sent = []

        def send():
            time.sleep(0.3)         # the loop is waiting by then
            sent.append(time.monotonic())
            os.kill(os.getpid(), signal.SIGUSR2)
        sender = threading.Thread(target=send)
        sender.start()
        self.addCleanup(sender.join)
        loop.exec()
        sender.join()
        guard.stop()
        self.assertTrue(handled, 'the handler ran')
        return handled[0] - sent[0]

    def test_the_handler_runs_at_once(self):
        owner = QObject()
        self.addCleanup(owner.deleteLater)
        notifier = signal_wakeup.install(owner)
        self.addCleanup(signal_wakeup.uninstall, notifier)
        self.assertLess(self.run_loop_until_the_signal(), LIMIT_S)

    def test_without_it_the_handler_waits_for_python(self):
        # the positive control: this loop really runs no Python until the guard
        self.assertGreaterEqual(self.run_loop_until_the_signal(), LIMIT_S)


if __name__ == '__main__':
    unittest.main()
