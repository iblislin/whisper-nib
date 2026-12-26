# Copyright 2026 Iblis Lin <iblis@apache.org>
# SPDX-License-Identifier: Apache-2.0
"""
#318: after SIGTERM the program cleans up as "Exit" does and then ends itself, so that nothing that runs
later (destructors, exit functions of C libraries) can hold it up. The real program object, the real
whisper.cpp backend with a stand-in for whisper-server, and the real instance lock, in a process of its
own. Two hangs of 60 s are planted behind the end of the event loop.

Run:  QT_QPA_PLATFORM=offscreen ~/venv/whisper-nib-314/bin/python -m unittest tests.test_sigterm_ends_like_exit
"""
import os
import sys
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import sandboxed  # noqa: E402,F401
import json
import signal
import subprocess
import tempfile
import textwrap
import unittest

from wait_support import assert_within  # noqa: E402

REPO =os.path.dirname(os.path.dirname(os.path.abspath(__file__)))

PROGRAM = textwrap.dedent('''
    import ctypes, os, signal, sys, threading, time
    from concurrent.futures import ThreadPoolExecutor
    from unittest import mock
    from PySide6.QtCore import QTimer
    from whisperwriter import main, sigterm, single_instance, transcription
    from whisperwriter import whispercpp_backend as wcpp
    way, root = sys.argv[1:]
    there = lambda name: os.path.join(root, name)
    said = lambda *words: print(*words, flush=True)

    class Late:
        def __del__(self, sleep=time.sleep):
            sleep(60)
    if way != 'exit':
        sys.kept = Late()
        libc = ctypes.CDLL(None)
        libc.on_exit(ctypes.cast(libc.pause, ctypes.c_void_p), None)

    def fails():
        raise RuntimeError('planted')

    class App(main.WhisperWriterApp):
        def initialize_components(self):
            options = wcpp.parse_options({
                'whispercpp': {'server_path': there('whisper-server'), 'model_path': there('model.bin'),
                               'extra_args': '--fake-control ' + there('control.json')},
                'local': {'backend': 'whispercpp'}, 'common': {'language': 'zh'}})
            self.input_simulator = None
            self.local_model = wcpp.WhisperCppBackend(options, log=lambda _line: None, log_dir=root)
            close = self.local_model.close
            self.local_model.close = lambda: (said('engine closed'), close())
            self.key_listener = mock.Mock(stop=fails if way == 'cleanup fails' else lambda: None)
        def notify(self, *_args, **_kwargs): pass
        def show_window(self): pass

    lock = single_instance.PosixLock(there('lock'))
    assert lock.try_acquire()
    single_instance._held = lock
    sigterm.install()
    app = App()
    pool = ThreadPoolExecutor(1)

    def writes(name):
        time.sleep(0.7)
        with open(there(name), 'wb') as f:
            f.write(b'whole')

    def end():
        said('server', app.local_model.server.proc.pid)
        transcription._writer.submit(writes, 'sound')
        pool.submit(writes, 'counts')
        app.app.aboutToQuit.connect(lambda: sys.stdout.write('the last line'))     # no end of line, no flush
        if way == 'exit':
            app.exit_app()
        else:
            threading.Timer(0.3, os.kill, (os.getpid(), signal.SIGTERM)).start()

    QTimer.singleShot(0, end)
    app.run()
''')


@unittest.skipUnless(sys.platform.startswith('linux'), 'SIGTERM, and /proc')
class SigtermEndsLikeExit(unittest.TestCase):
    def run_way(self, way):
        """What it said, after the checks that hold for every way."""
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        root = folder.name
        server = os.path.join(root, 'whisper-server')
        fake = os.path.join(REPO, 'tests', 'fake_whisper_server.py')
        with open(server, 'w', encoding='utf-8') as f:
            f.write(f'#!{sys.executable}\nimport runpy\nrunpy.run_path({fake!r}, run_name="__main__")\n')
        os.chmod(server, 0o700)
        with open(os.path.join(root, 'model.bin'), 'wb'):
            pass
        with open(os.path.join(root, 'control.json'), 'w', encoding='utf-8') as f:
            json.dump({'record': os.path.join(root, 'record'), 'state': os.path.join(root, 'state')}, f)
        env = dict(os.environ, QT_QPA_PLATFORM='offscreen', PYTHONPATH=os.path.join(REPO, 'src'))
        # files and not pipes: a child that lives on would hold a pipe open
        with open(os.path.join(root, 'out'), 'w+') as out, open(os.path.join(root, 'err'), 'w+') as err:
            status = subprocess.run([sys.executable, '-c', PROGRAM, way, root], stdout=out, stderr=err,
                                    timeout=120, env=env).returncode
            out.seek(0), err.seek(0)
            text, errors = out.read(), err.read()
        # (the hangs last 60 s, and at 5 s the limit would end it with SIGALRM)
        self.assertEqual(status, 0, text + errors)
        self.assertIn('the last line', text)
        self.assertNotIn('the recordings failed', text)     # they are whole, as the next lines see
        for name in ('sound', 'counts'):
            with open(os.path.join(root, name), 'rb') as f:
                self.assertEqual(f.read(), b'whole', name)
        pid = int(text.split('server ')[1].split()[0])
        # when the clean-up fails, the system ends it (pdeathsig): that comes behind our own end
        assert_within(self, lambda: not self.runs(pid), 'whisper-server to be gone')
        self.assertTrue(self.lock_is_free(os.path.join(root, 'lock')))
        return text

    @staticmethod
    def runs(pid):
        try:
            with open(f'/proc/{pid}/stat') as f:
                return f.read().rpartition(')')[2].split()[0] != 'Z'
        except OSError:
            return False

    @staticmethod
    def lock_is_free(path):
        import fcntl
        with open(path, 'rb+') as f:
            try:
                fcntl.flock(f, fcntl.LOCK_EX | fcntl.LOCK_NB)
            except OSError:
                return False
        return True

    def test_nothing_behind_the_clean_up_holds_it_up(self):
        text = self.run_way('sigterm')
        self.assertEqual(text.count('engine closed'), 1)

    def test_a_clean_up_that_fails_does_not_stop_the_end(self):
        # what is being written is whole all the same, and whisper-server ends with us
        text = self.run_way('cleanup fails')
        self.assertIn("planted", text)

    def test_exit_ends_in_the_usual_way(self):
        # (exit_app closes the engine; the interpreter's own end closes it again)
        self.assertIn('engine closed', self.run_way('exit'))

    def test_the_planted_hangs_hang(self):
        # control: the same program without the repair is ended by the limit
        global PROGRAM
        repaired, PROGRAM = PROGRAM, PROGRAM.replace('sigterm.install()', 'sigterm.install(); '
                                                     'sigterm.received = lambda: False')
        self.addCleanup(globals().__setitem__, 'PROGRAM', repaired)
        with self.assertRaisesRegex(AssertionError, f'{-signal.SIGALRM} != 0'):
            self.run_way('sigterm')


if __name__ == '__main__':
    unittest.main()
