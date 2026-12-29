# Copyright 2026 Iblis Lin <iblis@apache.org>
# SPDX-License-Identifier: Apache-2.0
"""
#340: a whisper-server that neither answers nor ends. A graphics driver did that at the start, in 2 of 119 runs.
A real process stands in for it (tests/fake_whisper_server.py); the limits are short here.

Run:  python -m unittest tests.test_server_stands_still
"""
import os
import sys
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import sandboxed  # noqa: E402,F401
import contextlib
import functools
import subprocess
import threading
import unittest
from unittest import mock

import test_whispercpp_backend as twb  # noqa: E402
import test_whispercpp_preview as twp  # noqa: E402
from i18n_support import back_to_source, use_language  # noqa: E402
from wait_support import assert_within, sleep_pump  # noqa: E402
from whispernib import error_log  # noqa: E402
from whispernib import whispercpp_backend as wcpp  # noqa: E402

SHORT_S = 1.0       # (the stand-in needs some tenths of a second to start)
GPU = ['whisper_backend_init_gpu: using Vulkan0 backend']


def alive(pid):
    try:
        os.kill(pid, 0)
    except OSError:
        return False
    return True


class Case(twb.FakeServerCase):
    def start(self, opts=None, **control):
        self.notices = []
        backend = wcpp.WhisperCppBackend(
            opts or self.opts(**control), log=twb.quiet, log_dir=self.log_dir,
            server_factory=functools.partial(wcpp.WhisperCppServer, start_timeout=SHORT_S),
            notify=lambda title, message: self.notices.append(message))
        self.backends.append(backend)
        return backend

    def servers(self):
        """(pid, whether it had the preview's adapter, whether it was on the GPU) of each start."""
        return [(e['pid'], '--stream-adapter' in e['argv'], '-ng' not in e['argv'])
                for e in self.events() if 'argv' in e]

    def assert_only_the_last_runs(self):
        *before, last = self.servers()
        self.assertEqual([alive(pid) for pid, *_ in before], [False] * len(before))
        self.assertTrue(alive(last[0]))


class AtTheStart(Case):
    def test_once(self):
        """A second start works nearly always: the user only waits longer."""
        backend = self.start(still_starts=1)
        self.assertEqual(backend.transcribe(twb.SILENCE), ' 第一段 第二段')
        self.assertEqual(len(self.servers()), 2)
        self.assert_only_the_last_runs()
        self.assertIn('did not become ready', self.server_log_text())

    def test_twice(self):
        with self.assertRaises(wcpp.ServerDied) as caught:
            self.start(still_starts=9, device_lines=['ggml_vulkan: 0 = Some Card (driver) | uma: 0'])
        self.assertEqual([alive(pid) for pid, *_ in self.servers()], [False, False])
        said = str(caught.exception)
        self.assertIn('stood still', said)
        self.assertNotIn('ggml', said, 'no lines of the log for the user')
        self.assertIn('ggml', self.server_log_text())
        # and the advice is not to download the model again
        category, code = error_log.classify(caught.exception, 'model_load')
        self.assertEqual((category, code), (error_log.MODEL_LOAD, error_log.ENGINE_STOOD_STILL))
        for words in (error_log.code_advice(code), error_log.code_hint(code)):
            self.assertIn('estart', words)
            self.assertNotIn('ownload', words)

    def test_the_words_in_chinese(self):
        self.addCleanup(back_to_source)
        use_language('zh_TW')
        with self.assertRaises(wcpp.ServerDied) as caught:
            self.start(still_starts=9)
        self.assertIn('停住', str(caught.exception))

    def test_the_next_start_works(self):
        with self.assertRaises(wcpp.ServerDied):
            self.start(still_starts=2)
        backend = self.start(still_starts=2)
        self.assertEqual(backend.transcribe(twb.SILENCE), ' 第一段 第二段')

    def test_on_the_cpu_there_is_no_second_try(self):
        """No graphics driver is at work there. It is a slow computer, and would be slow again."""
        with self.assertRaisesRegex(wcpp.ServerDied, 'did not become ready'):
            self.start(self.opts({'device': 'cpu'}, still_starts=9))
        self.assertEqual(len(self.servers()), 1)

    def test_it_does_not_end_when_it_is_asked_to(self):
        with mock.patch.object(wcpp, 'STOP_WAIT_S', 0.3):
            backend = self.start(still_starts=1, ignore_term=True)
            self.assert_only_the_last_runs()
            pid = backend.server.proc.pid
            backend.close()
        self.assertFalse(alive(pid))

    def test_after_a_sigterm_the_kill_comes_before_the_limit(self):
        """#532: the wait was as long as the whole end may take, so kill() was never reached."""
        from whispernib import main, sigterm
        usual = wcpp.STOP_WAIT_S
        with mock.patch.object(wcpp, 'STOP_WAIT_S', usual):
            main._hurry_the_servers()
            self.assertLess(2 * wcpp.STOP_WAIT_S, sigterm.LIMIT_S * sigterm.SAY_AT, 'both waits of stop()')
            self.assertGreaterEqual(wcpp.STOP_WAIT_S, 1, 'a server that ends by itself has the time for it')
            backend = self.start(still_starts=0, ignore_term=True)
            pid, waits, wait = backend.server.proc.pid, [], backend.server.proc.wait
            backend.server.proc.wait = lambda timeout=None: (waits.append(timeout), wait(timeout))[1]
            backend.close()
        self.assertFalse(alive(pid))
        self.assertEqual(waits, [wcpp.STOP_WAIT_AFTER_SIGTERM_S] * 2)

    def test_the_program_says_so_as_soon_as_its_loop_has_ended(self):
        with open(os.path.join(twb.REPO, 'src', 'whispernib', 'main.py'), encoding='utf-8') as f:
            run = f.read().split('code = self.app.exec()')[1]
        self.assertTrue(run.lstrip().startswith('if sigterm.received():\n            _hurry_the_servers()'))

    def test_nothing_can_end_it(self):
        """A process inside a call of the driver outlives even a kill. The program goes on without it."""
        class Stuck:
            pid, stdout, returncode = 1, None, None
            killed = False

            def poll(self):
                return None

            def terminate(self):
                pass

            def kill(self):
                self.killed = True

            def wait(self, timeout=None):
                raise subprocess.TimeoutExpired('whisper-server', timeout)
        said = []
        server = wcpp.WhisperCppServer(self.opts(), log=said.append)
        server.proc = stuck = Stuck()
        server.stop()
        self.assertTrue(stuck.killed)
        self.assertIsNone(server.proc)
        self.assertIn('could not be ended', said[0])

    def test_nor_does_its_output_hold_the_program_up(self):
        """Its pipe stays open, so the thread that reads it stands in readline() and has the lock of the pipe:
        whoever closed the pipe then waited without a limit, the end of the program too."""
        class Outlives(subprocess.Popen):
            """A real process that no signal of ours reaches."""
            def terminate(self):
                pass
            kill = terminate
        began = []

        def popen(*args, **kwargs):
            began.append(Outlives(*args, **kwargs))
            return began[-1]
        server = wcpp.WhisperCppServer(self.opts(still_starts=9, device_lines=['a line']), log=twb.quiet, popen=popen)

        def start():
            with contextlib.suppress(wcpp.WhisperCppError, AttributeError):     # (stop() takes the process away)
                server.start()
        starting = threading.Thread(target=start, daemon=True)
        ending = threading.Thread(target=server.stop, daemon=True)
        try:
            with mock.patch.object(wcpp, 'STOP_WAIT_S', 0.1):
                starting.start()
                assert_within(self, lambda: server.logs.tail(), 'the reader is at the pipe', pump=sleep_pump)
                ending.start()
                ending.join(10)
                self.assertFalse(ending.is_alive(), 'stop() returns')
                reader = server._reader
                self.assertTrue(reader.is_alive(), 'control: it still reads')
        finally:
            subprocess.Popen.kill(began[0])
        reader.join(10)
        self.assertFalse(reader.is_alive())
        self.assertTrue(began[0].stdout.closed, 'and it closes the pipe')
        starting.join(10)
        began[0].wait(10)


class AtTheStartWithThePreview(Case, twp.Files):
    def preview(self, **control):
        self.put(twp.Q8, twp.ADAPTER)
        opts = dict(self.opts(stream={}, using='Vulkan0', **control), model_path=self.path(twp.Q8),
                    stream_adapter=self.path(twp.ADAPTER))
        return self.start(opts)

    def test_once(self):
        backend = self.preview(still_starts=1)
        self.assertEqual([adapter for _pid, adapter, _gpu in self.servers()], [True, False])
        self.assertEqual(backend.preview.reason, twp.wp.TIMED_OUT)

    def test_the_start_without_it_is_the_second_try(self):
        with self.assertRaisesRegex(wcpp.ServerDied, 'stood still'):
            self.preview(still_starts=9)
        self.assertEqual([adapter for _pid, adapter, _gpu in self.servers()], [True, False])


class InTheFirstText(Case):
    def test_the_cpu_takes_over(self):
        backend = self.start(still_takes=1, device_lines=GPU)
        with mock.patch.object(wcpp, 'take_limit_s', lambda seconds, on_gpu: SHORT_S if on_gpu else 60):
            self.assertEqual(backend.transcribe(twb.SILENCE), ' 第一段 第二段')
        self.assertEqual([gpu for _pid, _adapter, gpu in self.servers()], [True, False])
        self.assert_only_the_last_runs()
        self.assertEqual(self.notices, [wcpp.cpu_fallback_message(self.log_dir)])

    def test_the_limit(self):
        for seconds, on_gpu, wanted in ((2, True, 180), (18, True, 180), (60, True, 600), (600, True, 900),
                                        (2, False, 900), (600, False, 900)):
            self.assertEqual(wcpp.take_limit_s(seconds, on_gpu), wanted, (seconds, on_gpu))


if __name__ == '__main__':
    unittest.main()
