# Copyright 2026 Iblis Lin <iblis@apache.org>
# SPDX-License-Identifier: Apache-2.0
"""
#282: SIGTERM ends the program through its event loop, and always ends it (src/whisperwriter/sigterm.py).
That nothing is lost on the way is in tests/test_ended_from_outside.py. Every case is a small program in
a process of its own.

Run:  QT_QPA_PLATFORM=offscreen ~/venv/whisper-nib-314/bin/python -m unittest tests.test_sigterm
"""
import os
import sys
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import sandboxed  # noqa: E402,F401
import signal
import subprocess
import textwrap
import time
import unittest

REPO = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))

PROGRAM = textwrap.dedent('''
    import hashlib, os, signal, sys, threading, time
    from PySide6.QtCore import QTimer
    from PySide6.QtWidgets import QApplication, QWidget
    from whisperwriter import signal_wakeup, sigterm
    case, sigterm.LIMIT_S = sys.argv[1], int(sys.argv[2])
    said = lambda *words: print(*words, flush=True)
    term = lambda: (said('sent'), os.kill(os.getpid(), signal.SIGTERM))
    sigterm.install()
    app = QApplication(['x'])
    app.aboutToQuit.connect(lambda: said('aboutToQuit'))
    if case == 'before the loop':
        term()
        said('goes on')

    class Asks(QWidget):
        def closeEvent(self, event):        # the settings window with changes that were not applied
            said('asked')
            event.ignore()

    def in_the_loop():
        threading.Timer(0.3, term).start()
        if case == 'a window asks':
            app.window = Asks()
            app.window.show()
        if case.startswith('the exit hangs'):
            threading.Thread(target=time.sleep, args=(60,)).start()
        if case == 'the exit hangs, a second one':
            threading.Timer(1.5, term).start()
        if case == 'the main thread stands':
            said('stands')
            hashlib.pbkdf2_hmac('sha512', b'x', b'y', 400_000_000)      # C code, without the GIL
            said('goes on')

    QTimer.singleShot(0, in_the_loop)
    signal_wakeup.install(app, on_signal=sigterm.limit)
    status = app.exec()
    said('the loop ended')
    sys.exit(status)
''')


@unittest.skipIf(sys.platform == 'win32', 'nobody sends SIGTERM there')
class Sigterm(unittest.TestCase):
    def run_case(self, case, limit_s=30):
        """(exit status, what it said, the seconds it took)."""
        env = dict(os.environ, QT_QPA_PLATFORM='offscreen', PYTHONPATH=os.path.join(REPO, 'src'))
        begin = time.monotonic()
        done = subprocess.run([sys.executable, '-c', PROGRAM, case, str(limit_s)], capture_output=True,
                              text=True, timeout=120, env=env)
        self.assertNotIn('Traceback', done.stderr)
        said = [line for line in done.stdout.splitlines() if not line.startswith('SIGTERM:')]
        return done.returncode, said, time.monotonic() - begin

    def test_the_loop_ends_in_the_usual_way(self):
        self.assertEqual(self.run_case('plain')[:2], (0, ['sent', 'aboutToQuit', 'the loop ended']))

    def test_before_the_loop_it_ends_at_once_as_ever(self):
        self.assertEqual(self.run_case('before the loop')[:2], (-signal.SIGTERM, ['sent']))

    def test_no_window_is_asked(self):
        # nobody sits in front of a service that is restarted: a question would hold it up to the limit
        self.assertEqual(self.run_case('a window asks')[:2], (0, ['sent', 'aboutToQuit', 'the loop ended']))

    def test_a_main_thread_that_stands_is_ended_by_the_limit(self):
        # no handler runs there: it is the thread of signal_wakeup that sets the limit
        status, said, _s = self.run_case('the main thread stands', limit_s=1)
        self.assertEqual((status, said), (-signal.SIGALRM, ['stands', 'sent']))

    def test_an_exit_that_hangs_is_ended_by_the_limit(self):
        status, said, _s = self.run_case('the exit hangs', limit_s=1)
        self.assertEqual((status, said), (-signal.SIGALRM, ['sent', 'aboutToQuit', 'the loop ended']))

    def test_a_second_one_ends_it_at_once(self):
        status, said, took = self.run_case('the exit hangs, a second one', limit_s=100)
        self.assertEqual((status, said), (-signal.SIGTERM, ['sent', 'aboutToQuit', 'the loop ended', 'sent']))
        self.assertLess(took, 60, 'not by the end of what it hangs on')

    def test_the_program_installs_it_before_it_makes_its_key_listener(self):
        with open(os.path.join(REPO, 'src', 'whisperwriter', 'main.py'), encoding='utf-8') as f:
            entry = f.read().split("if __name__ == '__main__':")[-1]
        self.assertEqual(entry.count('sigterm.install()'), 1)
        self.assertLess(entry.index('sigterm.install()'), entry.index('WhisperWriterApp('))


if __name__ == '__main__':
    unittest.main()
