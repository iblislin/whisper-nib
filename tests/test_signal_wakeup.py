# Copyright 2026 Iblis Lin <iblis@apache.org>
# SPDX-License-Identifier: Apache-2.0
"""
#180: a Python signal handler runs while Qt's event loop waits.

Python runs a handler only when the main thread next runs Python code, and Qt's loop waits in C++:
in tools/gnome-test the evdev backend's SIGTERM handler ran 24 s after the window manager's SIGTERM
(and the program ended only then). `signal_wakeup.install` makes the signal wake the loop.

Each measurement runs in a process of its own (this file with --measure). In the test process a widget
of an earlier module can still be animated in Python: a toast that collapsed for 0.2 s of the loop made
the control fail now and then (2026-12-24), and it could let the other test pass with the wake-up
broken.
"""
import os
import sys
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import sandboxed  # noqa: E402,F401
import signal
import subprocess
import threading
import time
import unittest

REPO = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(REPO, 'src'))
os.environ.setdefault('QT_QPA_PLATFORM', 'offscreen')

# The loop's own way out when the handler does not run: far longer than a wake-up takes, and the
# limit the test allows is below it.
GUARD_MS = 6000
LIMIT_S = 3.0


def measure(installed):
    """In a process of its own: print the seconds from sending SIGUSR2 (from another thread) to its
    Python handler, while a QEventLoop waits with nothing of Python's to run."""
    from PySide6.QtCore import QEventLoop, QObject, QTimer
    from PySide6.QtWidgets import QApplication
    from whisperwriter import signal_wakeup
    app = QApplication(sys.argv[:1])  # noqa: F841 (held while the loop runs)
    owner = QObject()
    notifier = signal_wakeup.install(owner) if installed else None
    loop = QEventLoop()
    handled, sent = [], []

    def handler(signum, frame):
        handled.append(time.monotonic())
        loop.quit()
    signal.signal(signal.SIGUSR2, handler)
    guard = QTimer()
    guard.setSingleShot(True)
    guard.timeout.connect(loop.quit)
    guard.start(GUARD_MS)

    def send():
        time.sleep(0.3)         # the loop is waiting by then
        sent.append(time.monotonic())
        os.kill(os.getpid(), signal.SIGUSR2)
    sender = threading.Thread(target=send)
    sender.start()
    loop.exec()
    sender.join()
    signal_wakeup.uninstall(notifier)
    print('seconds', handled[0] - sent[0])


@unittest.skipIf(sys.platform == 'win32', 'POSIX signals')
class TheLoopWakesForASignal(unittest.TestCase):
    def seconds(self, installed):
        done = subprocess.run([sys.executable, os.path.abspath(__file__), '--measure', 'on' if installed else 'off'],
                              capture_output=True, text=True, timeout=120)
        self.assertEqual(done.returncode, 0, done.stderr)
        said = [line.split() for line in done.stdout.splitlines() if line.startswith('seconds ')]
        self.assertEqual(len(said), 1, done.stdout + done.stderr)
        return float(said[0][1])

    def test_the_handler_runs_at_once(self):
        self.assertLess(self.seconds(installed=True), LIMIT_S)

    def test_without_it_the_handler_waits_for_python(self):
        # the positive control: this loop really runs no Python until the guard
        self.assertGreaterEqual(self.seconds(installed=False), LIMIT_S)


if __name__ == '__main__':
    if sys.argv[1:2] == ['--measure']:
        measure(sys.argv[2] == 'on')
    else:
        unittest.main()
