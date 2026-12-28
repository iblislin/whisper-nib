# Copyright 2026 Iblis Lin <iblis@apache.org>
# SPDX-License-Identifier: Apache-2.0
"""
The program ends while a dictation is still being worked on (#285): with its own exit code, not with the
abort of a QThread that Qt destroys while it runs (-6; systemd's Restart=on-failure takes that for a
crash and starts the program again after the user chose Exit), and without waiting for a transcription.

The real recorder threads, exit_app(), restart_app(), run() and clean-up, in a process of its own. The
microphone delivers silence, and transcribe() takes as long as the case says. On main before #285 every
state but `pasting` ended with -6, 50 of 50 times.

Run:  QT_QPA_PLATFORM=offscreen ~/venv/whisper-nib-314/bin/python -m unittest tests.test_exit_during_dictation
"""
import os
import sys
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import sandboxed  # noqa: E402,F401
import concurrent.futures
import subprocess
import tempfile
import textwrap
import unittest

import whole_lines  # noqa: E402

REPO = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))

PROGRAM = textwrap.dedent('''
    import os, signal, sys, threading, time
    from unittest import mock
    import numpy as np
    from PySide6.QtCore import QCoreApplication, QEvent, QTimer
    from whispernib import main, result_thread, sigterm, transcription
    state, way, root = sys.argv[1:]
    said = lambda *words: print(*words, flush=True)
    transcribing = threading.Event()

    def transcribe(audio, _model, **_kept):
        transcribing.set()
        time.sleep(60 if state.endswith('long') else 0.5)
        return 'text'

    class Silence:                              # the microphone in a quiet room
        def __init__(self, blocksize, callback, **_kwargs):
            self.block, self.callback, self.closed = np.zeros((blocksize, 1), np.int16), callback, threading.Event()
        def __enter__(self):
            threading.Thread(target=self.feed, daemon=True).start()
        def feed(self):
            while not self.closed.wait(0.03):
                self.callback(self.block, len(self.block), None, None)
        def __exit__(self, *_exc):
            self.closed.set()

    result_thread.transcribe = transcribe
    result_thread.sd.InputStream = Silence
    result_thread.resolve_input_device = lambda _name: None
    result_thread.capture_rate = lambda _device: 16000

    class Take(result_thread.ResultThread):
        def _record_take(self):                 # past the microphone at once
            self.audio_seconds = 1.0
            return np.zeros(16000, dtype=np.int16)

    class Session(result_thread.ContinuousRecorder):
        def _listen(self, options):             # one segment is cut, and the session goes on
            if state.startswith('session transcribing'):
                self._jobs.put((0, np.zeros(16000, dtype=np.int16)))
                self._queued = self._outstanding = 1
            super()._listen(options)

    class App(main.WhisperWriterApp):
        def initialize_components(self):
            self.input_simulator, self.local_model = None, mock.Mock(close=lambda: said('engine closed'))
            self.key_listener = mock.Mock(stop=lambda: said('hotkeys stopped'))
            self.typist = main.OrderedWorker('typing')
        def notify(self, *_args, **_kwargs): pass
        def show_window(self): pass

    main.QProcess.startDetached = lambda *_args: said('the next one starts')
    main.single_instance.release = lambda: None
    sigterm.install()
    app = App()

    def write_sound():
        time.sleep(3)                   # longer than the wait for the thread, within SIGTERM's limit
        with open(os.path.join(root, 'sound'), 'wb') as f:
            f.write(b'whole')

    def end():
        assert app.result_thread.isRunning() or state == 'pasting', 'nothing runs any more'
        transcription._writer.submit(write_sound)
        said('ends')
        if way == 'exit':
            app.exit_app()
        elif way == 'restart':
            app.restart_app()
        elif way == 'outside':
            QCoreApplication.sendEvent(app.app, QEvent(QEvent.Type.Quit))
        else:
            os.kill(os.getpid(), signal.SIGTERM)

    def begin():
        recorder = Session() if state.startswith('session') else \\
            result_thread.ResultThread() if state == 'recording' else Take()
        app.result_thread = recorder
        if state == 'pasting':
            recorder.resultSignal.connect(lambda _text: app.typist.submit(time.sleep, 60))
            recorder.finished.connect(lambda: QTimer.singleShot(200, end))
        recorder.start()
        if 'recording' in state:
            QTimer.singleShot(500, end)
        elif state != 'pasting':
            look = QTimer(app)
            look.timeout.connect(lambda: transcribing.is_set() and (look.stop(), end()))
            look.start(20)

    QTimer.singleShot(0, begin)
    QTimer.singleShot(30000, lambda: os._exit(9))
    app.run()
''')
STATES = ('recording', 'transcribing', 'transcribing long', 'pasting',
          'session recording', 'session transcribing', 'session transcribing long')


@unittest.skipIf(sys.platform == 'win32', 'SIGTERM; the rest is the same there')
class ExitDuringADictation(unittest.TestCase):
    @staticmethod
    def run_case(case):
        """((state, way), the finished process, whether the sound of the last take is on the disk)."""
        state, way = case
        with tempfile.TemporaryDirectory() as folder:
            env = dict(os.environ, QT_QPA_PLATFORM='offscreen', PYTHONUNBUFFERED='1', PYTHONPATH=os.pathsep.join(
                filter(None, (os.path.join(REPO, 'src'), os.environ.get('PYTHONPATH')))))
            # far below the 60 s of the long transcription and of the paste
            done = subprocess.run([sys.executable, '-c', whole_lines.SOURCE + PROGRAM, state, way, folder],
                                  capture_output=True, text=True, timeout=50, env=env)
            return case, done, os.path.exists(os.path.join(folder, 'sound'))

    def check(self, way, states, said):
        # three at a time: each takes 5 s, most of it waiting
        with concurrent.futures.ThreadPoolExecutor(3) as pool:
            for case, done, sound in pool.map(self.run_case, [(state, way) for state in states]):
                with self.subTest(case):
                    lines = done.stdout.splitlines()
                    self.assertIn('ends', lines, done.stdout + done.stderr)
                    self.assertNotIn('Traceback', done.stderr)
                    self.assertEqual(done.returncode, 0, done.stderr)
                    self.assertTrue(sound, 'the sound of the last take')
                    self.assertEqual(sum(line.startswith(said) for line in lines), 1, done.stdout)
                    # whatever can be cancelled ends in the usual way
                    self.assertEqual('Exit: a dictation was still' in done.stdout, case[0].endswith('long'))

    def test_exit(self):
        self.check('exit', STATES, 'engine closed')

    def test_restart(self):
        self.check('restart', ('recording', 'session transcribing long'), 'the next one starts')

    def test_ended_from_outside(self):
        self.check('outside', ('recording', 'transcribing long'), 'Ended from outside')

    def test_sigterm(self):
        # within the limit of sigterm.py, which would end it with SIGALRM
        self.check('sigterm', ('session recording', 'transcribing long'), 'SIGTERM: ending')


if __name__ == '__main__':
    unittest.main()
