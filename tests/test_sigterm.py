# Copyright 2026 Iblis Lin <iblis@apache.org>
# SPDX-License-Identifier: Apache-2.0
"""
#282: SIGTERM ends the program through its event loop, and always ends it (src/whispernib/sigterm.py).
That nothing is lost on the way is in tests/test_ended_from_outside.py. Every case is a small program in
a process of its own.

Run:  QT_QPA_PLATFORM=offscreen ~/venv/whisper-nib-314/bin/python -m unittest tests.test_sigterm
"""
import os
import sys
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import sandboxed  # noqa: E402,F401
import ast
import signal
import subprocess
import textwrap
import time
import unittest

REPO = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))

PROGRAM = textwrap.dedent('''
    import atexit, ctypes, glob, hashlib, os, signal, sys, threading, time
    from PySide6.QtCore import QTimer
    from PySide6.QtWidgets import QApplication, QWidget
    from whispernib import signal_wakeup, sigterm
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

    def hangs_here():
        time.sleep(60)
    def keeps_the_gil():
        ctypes.PyDLL(None).sleep(60)

    class Late:
        def __del__(self, sleep=time.sleep):
            sleep(60)

    if case == 'a slot':
        app.aboutToQuit.connect(hangs_here)
    if case == 'C code with the GIL':
        app.aboutToQuit.connect(keeps_the_gil)
    if case == 'atexit':
        atexit.register(hangs_here)
    if case == 'systemd':                   # sends SIGTERM to every process of the service
        atexit.register(hangs_here)
        def all_of_them():
            for path in glob.glob('/proc/self/task/*/children'):
                with open(path) as f:
                    for pid in f.read().split():
                        said('child')
                        os.kill(int(pid), signal.SIGTERM)
        atexit.register(all_of_them)
    if case == 'a thread':
        threading.Thread(target=hangs_here).start()
    if case == 'a destructor':
        sys.kept = Late()
    if case == 'after Python':              # an exit function of a C library
        libc = ctypes.CDLL(None)
        libc.on_exit(ctypes.cast(libc.pause, ctypes.c_void_p), None)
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
        self.stderr = done.stderr
        said = [line for line in done.stdout.splitlines() if not line.startswith('SIGTERM:')]
        return done.returncode, said, time.monotonic() - begin

    def test_the_loop_ends_in_the_usual_way(self):
        self.assertEqual(self.run_case('plain')[:2], (0, ['sent', 'aboutToQuit', 'the loop ended']))

    def test_a_usual_end_says_nothing_and_does_not_wait(self):
        *_, took = self.run_case('plain', limit_s=100)
        self.assertEqual(self.stderr, '')       # the copy that watches has the same stderr, and is gone too
        self.assertLess(took, 60)

    @unittest.skipUnless(sys.platform.startswith('linux'), 'end_watch.py is for Linux')
    def test_an_end_that_hangs_says_where(self):
        # (what Python's stacks name, what the C stacks name)
        for case, python, c_code in (
                ('a slot', 'in hangs_here', 'clock_nanosleep'),
                ('C code with the GIL', None, 'sleep'),
                ('atexit', 'in hangs_here', 'clock_nanosleep'),
                ('systemd', 'in hangs_here', 'clock_nanosleep'),
                ('a thread', 'in _shutdown', 'Py_RunMain'),
                ('a destructor', None, 'clock_nanosleep'),
                ('after Python', None, 'pause')):
            with self.subTest(case):
                status, said, _s = self.run_case(case, limit_s=3)
                self.assertEqual(said.count('child'), int(case == 'systemd'))
                self.assertEqual(status, -signal.SIGALRM, self.stderr)
                stacks, found, threads = self.stderr.partition('The end of process')
                self.assertTrue(found, self.stderr)
                main_thread = threads.split('\nThread ')[1]
                self.assertIn(c_code, main_thread, self.stderr)
                if python:
                    self.assertIn(python, stacks)
                else:
                    self.assertEqual(stacks, '', 'no Python can run: only the C stacks can tell')

    def test_the_stacks_are_not_read_without_the_gil(self):
        # #532: faulthandler's own timer crashed the program when a thread ended just then
        with open(os.path.join(REPO, 'src', 'whispernib', 'end_watch.py'), encoding='utf-8') as f:
            calls = [n.func.attr for n in ast.walk(ast.parse(f.read()))
                     if isinstance(n, ast.Call) and isinstance(n.func, ast.Attribute)]
        self.assertIn('dump_traceback', calls, 'the control')
        self.assertNotIn('dump_traceback_later', calls)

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
        with open(os.path.join(REPO, 'src', 'whispernib', 'main.py'), encoding='utf-8') as f:
            entry = f.read().split("if __name__ == '__main__':")[-1]
        self.assertEqual(entry.count('sigterm.install()'), 1)
        self.assertLess(entry.index('sigterm.install()'), entry.index('WhisperWriterApp('))


if __name__ == '__main__':
    unittest.main()
