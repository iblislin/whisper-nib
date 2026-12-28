# Copyright 2026 Iblis Lin <iblis@apache.org>
# SPDX-License-Identifier: Apache-2.0
"""
The program ends while a paste is under way (#285): the key is out, and the program in front has not read
the clipboard yet. It must get the dictated text all the same.

    Windows   the end waits for the paste as long as the paste itself would (WindowsRoute.leave, 4 s), and
              the user's old content is back. Against fake_windows_clipboard.
    X11       the end does not wait: xclip stays and holds the text, or the old content when the text was
              read (X11Route.leave). Against a real X server (Xvfb) and a program in another process.

The real InputSimulator, typing worker, exit_app(), clean-up and run(), in a process of its own. With
`dictation` the next one is being transcribed meanwhile, with `session` a segment of a continuous one (a
session pastes only at its end, so the paste is always that of the dictation before). Then the limit for
the thread (main.DICTATION_EXIT_WAIT_S) and the hard end come in too, which runs nothing of the
interpreter's exit: they must not cut the paste short.

Run:  python -m unittest tests.test_exit_during_paste -v      (needs Xvfb, xclip and xdotool)
"""
import os
import sys
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import sandboxed  # noqa: E402,F401
import subprocess
import tempfile
import textwrap
import unittest
from unittest import mock

REPO = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(REPO, 'src'))

import test_x11_loan  # noqa: E402
import whole_lines  # noqa: E402

READS_AFTER_S = 2.5         # (Windows) after the key; longer than main.DICTATION_EXIT_WAIT_S
OLD, NEW = test_x11_loan.OLD, test_x11_loan.NEW

# The program in front, which can also be given a file instead of a number of seconds: it reads when that is there.
SLEEPS = 'time.sleep(float(delay))'
assert test_x11_loan.PROGRAM.count(SLEEPS) == 1
WAITS_FOR_A_FILE = '''
import os, time
def wait(delay):
    if not os.path.isabs(delay):
        time.sleep(float(delay))
    else:
        while not os.path.exists(delay):
            time.sleep(0.01)
''' + test_x11_loan.PROGRAM.replace(SLEEPS, 'wait(delay)')

PROGRAM = textwrap.dedent('''
    import atexit, os, signal, sys, threading, time, types
    from unittest import mock
    import numpy as np
    from PySide6.QtCore import QCoreApplication, QEvent, QTimer
    from fake_windows_clipboard import WORD, FakeWindows
    from whispernib import input_simulation as sim, main, result_thread, sigterm, updater, win_clipboard, x11_loan
    from whispernib.last_paste import LastPaste
    system, during, way, window, reads_after, end_after, old, new = sys.argv[1:]
    said = lambda *words: print(*words, flush=True)
    key_is_out = threading.Event()

    sim.ConfigManager = types.SimpleNamespace(
        get_config_value=lambda *keys: {'input_method': 'clipboard'}.get(keys[-1], 0), console_print=said)
    sim.blocked_reason = lambda: None
    sim.activate_window = lambda _window: None
    if system == 'windows':
        # How long a paste waits for its reader is not the question here (test_windows_clipboard_bounded.py has
        # it): with the 3.4 s of the program the reader, which comes after 2.5 s, had 0.9 s for a machine that
        # stands still, and then nobody had read the text and it stayed, as it should.
        sim.WINDOWS_READ_TIMEOUT_S = sim.WINDOWS_LEAVE_S = 25
        windows, pasted = FakeWindows(old), []
        sim._windows_clipboard = win_clipboard.Clipboard(windows)
        sim.active_window_id = lambda: str(WORD)
        sim.window_class = lambda _window: ''
        sim.wait_for_modifiers_released = lambda: True

        def read():
            time.sleep(float(reads_after))
            pasted.append(windows.paste(WORD))

        def press(_key):
            if not key_is_out.is_set():
                threading.Thread(target=read, daemon=True).start()
                key_is_out.set()
        simulator = sim.InputSimulator.__new__(sim.InputSimulator)
        simulator.input_method, simulator._route, simulator.dotool_process = 'clipboard', sim.WindowsRoute(), None
        simulator.last_paste, simulator.keyboard = LastPaste(monitor_ok=lambda: True), mock.MagicMock()
        simulator.keyboard.press.side_effect = press
        simulator.target_window_id = str(WORD)
        # what is there when the process ends, by either way
        last = lambda: said('AT THE END', pasted, windows.text(), windows.left_behind())
        atexit.register(last)
        hard_exit, updater.hard_exit = updater.hard_exit, lambda code: (last(), hard_exit(code))
    else:
        sim.wayland_session.is_wayland = lambda: False
        x11_loan.GUARD_S = 0
        sim.active_window_id = lambda: window       # (Xvfb without a window manager names none)
        simulator = sim.InputSimulator()
        simulator.target_window_id = window

    class Take(result_thread.ResultThread):
        def _record_take(self):
            return np.zeros(16000, dtype=np.int16)

    class Session(result_thread.ContinuousRecorder):
        def _listen(self, options):             # one segment is cut, and the session goes on
            self._queued = self._outstanding = 1
            self._jobs.put((0, np.zeros(16000, dtype=np.int16)))
            while self.is_running:
                self._blocks.get()

    class App(main.WhisperWriterApp):
        def initialize_components(self):
            self.input_simulator, self.local_model = simulator, None
            self.key_listener = mock.Mock()
            self.typist = main.OrderedWorker('typing', on_error=lambda error: said('paste failed', repr(error)))
        def notify(self, *_args, **_kwargs): pass
        def show_window(self): pass

    main.single_instance.release = lambda: None
    result_thread.transcribe = lambda *_args, **_kept: time.sleep(60)
    sigterm.install()
    app = App()

    def end():
        said('ends', time.time())
        if way == 'exit':
            app.exit_app()
        elif way == 'outside':
            QCoreApplication.sendEvent(app.app, QEvent(QEvent.Type.Quit))
        else:
            os.kill(os.getpid(), signal.SIGTERM)

    def look():
        if system == 'x11':
            loan = sim._x11_clipboard.last()
            if loan is not None and loan.sent:
                key_is_out.set()
            if end_after == 'read':         # at once: the old content is not back yet, the end has to do it
                if loan is not None and loan.sent and loan.verdict() == x11_loan.READ:
                    timer.stop()
                    end()
                return
        if key_is_out.is_set():
            timer.stop()
            QTimer.singleShot(300, end)

    def begin():
        if during != 'alone':
            app.result_thread = Take() if during == 'dictation' else Session()
            app.result_thread.start()
        app.typist.submit(simulator.typewrite, new)
        timer.start(10)

    timer = QTimer()
    timer.timeout.connect(look)
    QTimer.singleShot(0, begin)
    QTimer.singleShot(30000, lambda: os._exit(9))
    app.run()
''')


def end_during_a_paste(system, during, way, window='', reads_after=READS_AFTER_S, end_after='key'):
    """`end_after`: the program ends 0.3 s after the 'key', or as soon as the text was 'read' (X11)."""
    env = dict(os.environ, QT_QPA_PLATFORM='offscreen', PYTHONUNBUFFERED='1',
               PYTHONPATH=os.pathsep.join(filter(None, (
                   os.path.join(REPO, 'src'), os.path.join(REPO, 'tests'), os.environ.get('PYTHONPATH')))))
    return subprocess.run([sys.executable, '-c', whole_lines.SOURCE + PROGRAM, system, during, way, window,
                           str(reads_after), end_after, OLD, NEW], capture_output=True, text=True, timeout=50, env=env)


def with_a_second_one():
    """PROGRAM with another dictation that waits behind the paste (#496); the program in front reads after each."""
    changed = PROGRAM
    for old, new in (("app.typist.submit(simulator.typewrite, new)\n",
                      "app.typist.submit(simulator.typewrite, new)\n"
                      "    app.typist.submit(simulator.typewrite, 'the second')\n"),
                     ("        if not key_is_out.is_set():\n", "        if _key == 'v':\n"),
                     # how long they are is not the question here, and a machine may stand still
                     ("\nsigterm.install()", "\nmain.WAITING_PASTE_S = main.WAITING_PASTE_OUTSIDE_S = 10\n"
                                              "sigterm.LIMIT_S = 20\nsigterm.install()")):
        assert changed.count(old) == 1, old
        changed = changed.replace(old, new)
    return mock.patch.object(sys.modules[__name__], 'PROGRAM', changed)


class OnWindows(unittest.TestCase):
    def check(self, during, way):
        done = end_during_a_paste('windows', during, way)
        self.assertEqual(done.returncode, 0, done.stdout + done.stderr)
        self.assertEqual('Exit: a dictation was still' in done.stdout, during != 'alone', 'the hard end')
        self.assertIn(f'AT THE END {[NEW]} {OLD} set()', done.stdout.splitlines(), done.stderr)

    def test_exit(self):
        for during in ('alone', 'dictation', 'session'):
            with self.subTest(during):
                self.check(during, 'exit')

    def test_an_installer(self):
        for during in ('alone', 'dictation'):
            with self.subTest(during):
                self.check(during, 'outside')


    def test_the_dictation_that_waits_is_pasted_too(self):
        for way in ('exit', 'outside'):
            with self.subTest(way), with_a_second_one():
                done = end_during_a_paste('windows', 'alone', way, reads_after=0.5)
                self.assertEqual(done.returncode, 0, done.stdout + done.stderr)
                self.assertIn(f"AT THE END {[NEW, 'the second']} {OLD} set()", done.stdout.splitlines(), done.stderr)


class OnX11(test_x11_loan.Case):
    def check(self, during, way, stays, reads_after=0, end_after='key'):
        """With `end_after` 'key' the program in front reads only when ours has ended."""
        with tempfile.TemporaryDirectory() as folder:
            ended = os.path.join(folder, 'ended')
            # (not SIGSTOP: tests/stall_helper.py lets every process go on again)
            with mock.patch.object(test_x11_loan, 'PROGRAM', WAITS_FOR_A_FILE):
                program = test_x11_loan.Program(self, ended if end_after == 'key' else str(reads_after))
            done = end_during_a_paste('x11', during, way, program.window, end_after=end_after)
            self.assertEqual(done.returncode, 0, done.stdout + done.stderr)
            self.assertTrue(end_after == 'read' or not program.pasted, 'the control: not read before the end')
            with open(ended, 'w', encoding='utf-8'):
                pass
            self.within(lambda: program.pasted, 'the paste')
        self.assertEqual((program.pasted, self.on_the_clipboard()), ([NEW], stays), done.stdout)

    def test_exit_and_sigterm_before_it_was_read(self):
        """Until 2026-12-25 the reader came 2.5 s after the key. The end by SIGTERM gives the clipboard away
        after 2.3 s when a dictation is being transcribed: on a slow machine it had been read by then, and the
        old content went back, as it should."""
        for during, way in (('alone', 'exit'), ('session', 'exit'), ('alone', 'sigterm'), ('dictation', 'sigterm')):
            with self.subTest(way=way, during=during):
                self.copy(OLD)
                self.check(during, way, NEW)

    def test_the_dictation_that_waits_is_pasted_too(self):
        for way in ('exit', 'sigterm'):
            with self.subTest(way), with_a_second_one():
                self.copy(OLD)
                program = test_x11_loan.Program(self, '0.5')
                done = end_during_a_paste('x11', 'alone', way, program.window)
                self.assertEqual(done.returncode, 0, done.stdout + done.stderr)
                self.within(lambda: len(program.pasted) == 2, 'both pastes')
                self.assertEqual(program.pasted, [NEW, 'the second'], done.stdout)
                program.end()

    def test_the_end_takes_longer_than_the_wait_for_a_reader(self):
        """#380: a transcription that still runs. Until its limit the old content came over the text, 3 of 3."""
        # (SIGTERM has a limit of its own, sigterm.LIMIT_S; it is raised too, the rest of the end needs time as well)
        slow = PROGRAM.replace('\nsigterm.install()', '\nmain.DICTATION_EXIT_WAIT_S = 4\nsigterm.LIMIT_S = 20\n'
                                                      'sigterm.install()')
        self.assertNotEqual(slow, PROGRAM, 'control')
        for way in ('exit', 'sigterm'):
            with self.subTest(way), mock.patch.object(sys.modules[__name__], 'PROGRAM', slow):
                self.copy(OLD)
                self.check('dictation', way, NEW)

    def test_when_it_was_read_the_old_content_stays(self):
        """However long the reader takes. Until 2026-12-25 the end came 0.3 s after the key: a reader that was
        slower than that had read nothing yet, and then the new text stays, as it should."""
        for way, reads_after in (('exit', 0), ('sigterm', 0), ('exit', 0.6), ('sigterm', 0.6)):
            with self.subTest(way, reads_after=reads_after):
                self.copy(OLD)
                self.check('alone', way, OLD, reads_after, end_after='read')


if __name__ == '__main__':
    unittest.main()
