# Copyright 2026 Iblis Lin <iblis@apache.org>
# SPDX-License-Identifier: Apache-2.0
"""
#425: a program that is not ours answers on the port of our whisper-server. It must never get a byte:
no sound, and no question either.

`Foreign` is such a program. It answers 200 to everything and keeps what it was sent. It runs in the
test's own process, which is not the server that the backend started, and that is what counts.

Run:  QT_QPA_PLATFORM=offscreen ~/venv/whisper-nib-314/bin/python -m unittest tests.test_own_server
"""
import os
import sys
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import sandboxed  # noqa: E402,F401
import contextlib
import http.client
import signal
import socket
import socketserver
import subprocess
import threading
import time
import unittest
import urllib.error
from unittest import mock

REPO = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(REPO, 'src'))
os.environ.setdefault('QT_QPA_PLATFORM', 'offscreen')

import psutil  # noqa: E402

import test_whisper_stream_wcpp  # noqa: E402
from i18n_support import back_to_source, use_language  # noqa: E402
from test_whispercpp_backend import SILENCE, FakeServerCase  # noqa: E402
from wait_support import assert_within, sleep_pump  # noqa: E402
from whispernib import error_log  # noqa: E402
from whispernib import model_check  # noqa: E402
from whispernib import own_server  # noqa: E402
from whispernib import whisper_stream_wcpp  # noqa: E402
from whispernib import whispercpp_backend as wcpp  # noqa: E402
from whispernib import whispercpp_preview as wp  # noqa: E402

TEXT = ' 第一段 第二段'
BODY = b'{"status":"ok"}'


class Foreign(socketserver.ThreadingTCPServer):
    """Listens on `port` (0: any), answers 200 to every request, and keeps the bytes in `received`."""
    daemon_threads = False      # server_close() waits for the answers that still run
    allow_reuse_address = os.name != 'nt'

    def __init__(self, case, port=0, share=False):
        self.allow_reuse_port = share
        self.received = []
        super().__init__(('127.0.0.1', port), Answer)
        self.port = self.server_address[1]
        self._thread = threading.Thread(target=self.serve_forever, kwargs={'poll_interval': 0.01})
        self._thread.start()
        self._open = True
        case.addCleanup(self.end)

    def end(self):
        """Stop, and wait until every connection was read to its end."""
        if self._open:
            self._open = False
            self.shutdown()
            self._thread.join()
            self.server_close()


class Answer(socketserver.BaseRequestHandler):
    def handle(self):
        self.request.settimeout(10)
        got = b''
        try:
            while not self.whole(got):
                part = self.request.recv(65536)
                if not part:
                    break
                got += part
            if got:
                self.request.sendall(b'HTTP/1.1 200 OK\r\nContent-Type: application/json\r\nContent-Length: '
                                     b'%d\r\nConnection: close\r\n\r\n' % len(BODY) + BODY)
        except OSError:
            pass
        if got:
            self.server.received.append(got)

    @staticmethod
    def whole(got):
        head, end, body = got.partition(b'\r\n\r\n')
        length = [int(line.split(b':')[1]) for line in head.lower().split(b'\r\n')
                  if line.startswith(b'content-length:')]
        return bool(end) and len(body) >= (length or [0])[0]


class Case(FakeServerCase):
    def backend(self, whispercpp=None, **control):
        # (without the count the backend waits 3 s for the server's word about it)
        return super().backend(whispercpp, **dict({'prompt_tokens': 7}, **control))

    def ports(self, *first):
        """free_port() gives these first, then really free ones. Returns the list of those not yet given."""
        free, first = wcpp.free_port, list(first)
        patcher = mock.patch.object(wcpp, 'free_port', lambda: first.pop(0) if first else free())
        patcher.start()
        self.addCleanup(patcher.stop)
        return first

    def assertGotNothing(self, *foreign):
        for program in foreign:
            program.end()
            self.assertEqual([got[:60] for got in program.received], [])


class ForeignOnThePort(Case):
    # A real server opens its port only after the model is loaded, and the foreign one has it until then
    LOADS = {'slow_load_with_fa_s': 0.5}
    LOADS_FOR_LONG = {'slow_load_with_fa_s': 60}    # it never comes to the port: it is ended before

    def test_control_the_foreign_program_answers_200_and_keeps_what_it_gets(self):
        foreign = Foreign(self)
        connection = http.client.HTTPConnection('127.0.0.1', foreign.port, timeout=10)
        self.addCleanup(connection.close)
        connection.request('POST', '/inference', b'sound')
        self.assertEqual(connection.getresponse().status, 200)
        foreign.end()
        self.assertEqual(len(foreign.received), 1)
        self.assertTrue(foreign.received[0].endswith(b'sound'))

    def test_a_port_taken_before_the_start_costs_a_port_and_no_sound(self):
        foreign = Foreign(self)
        left = self.ports(foreign.port)
        b = self.backend(**self.LOADS)
        self.assertEqual(left, [], 'the foreign port was tried')
        self.assertNotEqual(b.server.port, foreign.port)
        self.assertEqual(b.transcribe(SILENCE), TEXT)
        self.assertEqual(len(self.requests()), 1)
        self.assertEqual(b.restarts, 0)
        self.assertGotNothing(foreign)
        self.assertEqual(self.server_log_text().count(f'another program answers on port {foreign.port}'), 1)

    def test_every_port_taken_is_an_error_after_three_tries(self):
        programs = [Foreign(self) for _ in range(wcpp.BIND_ATTEMPTS + 1)]
        left = self.ports(*(program.port for program in programs))
        with self.assertRaises(wcpp.ServerNotOurs):     # (the invented server is a Python script)
            self.backend(**self.LOADS_FOR_LONG)
        self.assertEqual(left, [programs[-1].port], 'a limited number of tries')
        self.assertGotNothing(*programs)
        log = self.server_log_text()
        self.assertEqual(log.count('whisper-server gets another port'), wcpp.BIND_ATTEMPTS - 1)
        self.assertEqual(log.count(f'answers on port {programs[-2].port}; that was the last try'), 1)

    def test_without_a_script_nothing_is_said_about_one(self):
        programs = [Foreign(self) for _ in range(wcpp.BIND_ATTEMPTS)]
        self.ports(*(program.port for program in programs))
        with mock.patch.object(wcpp, 'is_script', return_value=False), \
                self.assertRaises(wcpp.PortsHeld) as caught:
            self.backend(**self.LOADS_FOR_LONG)
        self.assertPortsHeld(caught.exception)
        self.assertGotNothing(*programs)

    def test_a_script_is_not_blamed_when_its_server_says_that_it_has_no_port(self):
        programs = [Foreign(self) for _ in range(wcpp.BIND_ATTEMPTS)]
        self.ports(*(program.port for program in programs))
        with mock.patch.object(wcpp, 'HAND_OVER_WAIT_S', 30), self.assertRaises(wcpp.PortsHeld) as caught:
            self.backend(**self.LOADS)
        self.assertPortsHeld(caught.exception)
        self.assertGotNothing(*programs)

    def assertPortsHeld(self, error):
        self.assertTrue(error.model_not_to_blame)
        self.assertEqual(error_log.classify(error, 'model_load'), (error_log.MODEL_LOAD, error_log.PORTS_HELD))
        self.assertEqual(error_log.code_advice(error_log.PORTS_HELD), str(error))
        self.addCleanup(back_to_source)
        for language, script, port in (('en', 'script', 'every port'), ('zh_TW', '腳本', '連接埠')):
            use_language(language)
            said = [str(type(error)()), error_log.code_hint(error_log.PORTS_HELD)]
            self.assertIn(port, said[0])
            for words in said:
                self.assertNotIn(script, words)
                self.assertNotIn('exec', words)

    def held(self):
        """A port that nobody can open, and where nobody answers."""
        holder = socket.socket()
        self.addCleanup(holder.close)
        holder.bind(('127.0.0.1', 0))
        return holder.getsockname()[1]

    def test_ports_that_cannot_be_opened(self):
        # the server itself says so, after it loaded the model: also a script did its part then
        self.ports(*(self.held() for _ in range(wcpp.BIND_ATTEMPTS)))
        with self.assertRaises(wcpp.PortsLost) as caught:
            self.backend()
        self.assertPortsHeld(caught.exception)
        self.assertIsInstance(caught.exception, wcpp.ServerDied)
        self.assertIn("couldn't bind", str(caught.exception.__cause__), 'the details are kept')

    def test_the_failure_beside_an_engine_that_runs_does_not_blame_the_file(self):
        selected = os.path.join(self.tmp.name, 'selected.bin')
        with open(selected, 'wb') as f:
            f.write(b'selected')
        self.ports(*(self.held() for _ in range(wcpp.BIND_ATTEMPTS)))
        b = wcpp.WhisperCppBackend(dict(self.opts(prompt_tokens=7), selected_model=selected),
                                   log=lambda _message: None, log_dir=self.log_dir)
        self.addCleanup(b.close)
        self.assertEqual(b.running_model, selected)
        path, error = model_check.failed_beside(b)
        self.assertEqual(model_check.diagnose(path, error, self.nobody).kind, model_check.OTHER)

    def nobody(self):
        self.fail('nobody asks the release')

    def test_a_program_that_ends_meanwhile_starts_no_server_after_it(self):
        # close() on another thread (#448, #505), at the moment when the foreign answer was seen
        foreign, ending = Foreign(self), []
        server = wcpp.WhisperCppServer(self.opts(**self.LOADS), log=lambda _message: None)
        self.addCleanup(server.stop)
        stop = server.stop

        def stop_and_end():
            ending.append(True)
            stop()
        with mock.patch.object(server, 'stop', stop_and_end), self.assertRaises(wcpp.EarlyRestart), \
                mock.patch.object(wcpp, 'free_port', side_effect=[foreign.port, AssertionError('another server')]):
            server.start(abort_if=lambda _server: bool(ending))
        self.assertIsNone(server.proc)
        self.assertGotNothing(foreign)

    def test_a_foreign_program_on_the_port_of_a_server_that_died(self):
        b = self.backend(**self.LOADS)
        port = b.server.port
        b.server.proc.kill()
        b.server.proc.wait()
        foreign = Foreign(self, port)
        self.ports(port)            # the search finds it once more, just before the other program
        self.assertEqual(b.transcribe(SILENCE), TEXT)
        self.assertNotEqual(b.server.port, port)
        self.assertGotNothing(foreign)

    def test_a_server_that_dies_just_before_the_request(self):
        b = self.backend()
        server, port, alive = b.server, b.server.port, wcpp.WhisperCppServer.alive
        server.proc.kill()
        server.proc.wait()
        foreign = Foreign(self, port)
        with mock.patch.object(wcpp.WhisperCppServer, 'alive', lambda s: s is server or alive(s)):
            self.assertEqual(b.transcribe(SILENCE), TEXT)
        self.assertGotNothing(foreign)

    @unittest.skipUnless(sys.platform.startswith('linux'), 'SO_REUSEPORT shares connections on Linux')
    def test_two_that_listen_on_one_port(self):
        # what httplib asks for: both binds work, and the system deals the connections out
        foreign = Foreign(self, share=True)
        self.ports(foreign.port)
        b = self.backend(reuse_port=True)
        for _ in range(8):
            self.assertEqual(b.transcribe(SILENCE), TEXT)
        self.assertGotNothing(foreign)


class WhoIsToBlame(Case):
    """#517: only a failure that the model file can have caused leads to a look at the file."""

    def error(self, whispercpp=None, **control):
        with self.assertRaises(wcpp.WhisperCppError) as caught:
            self.backend(whispercpp, **control)
        return caught.exception

    def test_a_server_that_ends_while_it_loads(self):
        self.assertFalse(self.error(exit_on_start=3).model_not_to_blame)

    def test_a_flag_that_the_server_does_not_know(self):
        error = self.error({'extra_args': self.opts()['extra_args'][0] + ' ' + self.opts()['extra_args'][1]
                            + ' --stream-adapter x'})
        self.assertIn('usage', str(error))
        self.assertTrue(error.model_not_to_blame)

    def test_a_usage_of_something_else_before_the_model(self):
        # the script's other command does not work, and then the model does not load
        path = os.path.join(self.tmp.name, 'my-server')
        with open(path, 'w', encoding='utf-8') as f:
            f.write(f'#!/bin/sh\necho "usage: other"\nexec "{self.binary}" "$@"\n')
        os.chmod(path, 0o755)
        error = self.error({'server_path': path}, exit_on_start=3)
        self.assertIn('usage: other', self.server_log_text())
        self.assertFalse(error.model_not_to_blame)

    def test_a_server_that_the_system_does_not_start(self):
        self.assertTrue(self.error({'server_path': os.path.join(self.tmp.name, 'nope')}).model_not_to_blame)

    def test_an_option_that_cannot_be_used(self):
        for option in ({'threads': 0}, {'extra_args': '"'}, {'extra_args': '-pr'}, {'flash_attn': 'maybe'}):
            with self.subTest(option):
                self.assertTrue(self.error(option).model_not_to_blame)

    def test_a_path_that_the_server_cannot_be_given(self):
        with self.assertRaises(wcpp.WhisperCppError) as caught:
            wcpp.process_paths('C:\\模型\\m.bin', None, platform='win32', short_path=lambda _path: None)
        self.assertTrue(caught.exception.model_not_to_blame)

    def test_what_is_a_script(self):
        def written(name, data):
            path = os.path.join(self.tmp.name, name)
            with open(path, 'wb') as f:
                f.write(data)
            return path
        self.assertFalse(wcpp.is_script(written('server', b'\x7fELF\x02\x01')))
        self.assertFalse(wcpp.is_script(written('server.exe', b'MZ\x90\x00')))
        self.assertTrue(wcpp.is_script(written('server.sh', b'#!/bin/sh\n')))
        self.assertTrue(wcpp.is_script(written('server.bat', b'@echo off\r\n')))
        self.assertTrue(wcpp.is_script(os.path.join(self.tmp.name, 'not-there')))


class EveryWayToTheServer(Case):
    def test_none_of_them_sends_to_a_foreign_program(self):
        b = self.backend()
        foreign = Foreign(self)
        ours, b.server.port = b.server.port, foreign.port
        with self.assertRaises(urllib.error.URLError) as caught:
            b.server.infer([('language', 'zh')], b'sound')
        self.assertTrue(own_server.is_foreign(caught.exception))
        self.assertEqual(b.server.stream_info()['status'], 'failed')
        with self.assertRaises(own_server.NotOurServer):
            b.server.connection(timeout=5).request('POST', '/stream/feed', b'sound')
        self.assertGotNothing(foreign)
        b.server.port = ours
        self.assertEqual(b.transcribe(SILENCE), TEXT)

    def test_the_preview_sends_nothing_to_a_foreign_program(self):
        b = self.backend()
        foreign = Foreign(self)
        b.server.port = foreign.port
        worker = whisper_stream_wcpp.ServerPreviewWorker.__new__(whisper_stream_wcpp.ServerPreviewWorker)
        worker._server = b.server
        with self.assertRaises(own_server.NotOurServer):
            worker._post('feed?take=1', b'sound')
        self.assertGotNothing(foreign)


class ThePreviewWhileSomebodySpeaks(test_whisper_stream_wcpp.Case):
    def test_a_refusal_takes_the_preview_away_and_the_dictation_goes_on(self):
        engine = self.engine()
        worker, emitted = self.worker(engine)
        self.say(worker, 4.05)
        self.wait(lambda: emitted, 'the first text')
        foreign, ours = Foreign(self), engine.server.port
        engine.server.port = foreign.port
        with self.assertLogs('whisper_stream', 'WARNING') as logged:
            self.say(worker, 2.0)
            self.wait(lambda: worker.failed and not worker.is_alive(), 'the refusal')
        self.assertEqual(logged.records[0].getMessage(), 'whisper stream: NotOurServer; no preview for this take')
        self.assertEqual(emitted[-1], ('', ''), 'the label shows no old text')
        foreign.end()
        self.assertEqual(foreign.received, [])
        engine.server.port = ours
        worker.close(10.0)
        self.assertEqual(engine.transcribe(SILENCE), TEXT)
        self.assertEqual(engine.restarts, 0)
        worker, emitted = self.worker(engine)       # and the next recording has a preview again
        self.say(worker, 4.05)
        self.wait(lambda: emitted, 'the next preview')


class AStockServerThatEndsWithZero(test_whisper_stream_wcpp.Case):
    """whisper.cpp's own server ends with status 0 after its usage, for a flag that it does not know (the
    preview's), as a script does that let somebody else start the server."""

    def test_a_foreign_program_on_its_port_does_not_cost_the_engine(self):
        foreign, free, given = Foreign(self), wcpp.free_port, []

        def port():
            given.append(foreign.port if not given else free())
            return given[-1]
        wait_ready = wcpp.WhisperCppServer._wait_ready

        def looks_late(server, *args):      # (it ends within a few hundredths of a second)
            if server.opts.get('stream_adapter'):
                server.proc.wait(30)
            return wait_ready(server, *args)
        with mock.patch.object(wcpp, 'free_port', port), \
                mock.patch.object(wcpp.WhisperCppServer, '_wait_ready', looks_late):
            b = self.start(using='Vulkan0')         # no `stream`: a stock server
        self.assertEqual(b.preview.reason, wp.SERVER_UNSUPPORTED)
        self.assertEqual(b.transcribe(SILENCE), TEXT)
        foreign.end()
        self.assertEqual(foreign.received, [])


class ScriptCase(Case):
    def script(self, *lines):
        path = os.path.join(self.tmp.name, 'my-server')
        with open(path, 'w', encoding='utf-8') as f:
            f.write('\n'.join(('#!/bin/sh', *lines, '')))
        os.chmod(path, 0o755)
        return {'server_path': path}


class AServerOfTheUser(ScriptCase):
    def test_a_script_that_starts_the_server(self):
        # not `exec`: the server is a process of its own, and the script ends it
        b = self.backend(self.script(f'"{self.binary}" "$@" &', 'trap "kill $!" TERM', 'wait', 'wait'))
        self.assertNotEqual(self.events()[0]['pid'], b.server.proc.pid)
        for _ in range(2):
            self.assertEqual(b.transcribe(SILENCE), TEXT)

    def started_and_forgotten(self):
        """Lines of a script: a `sleep` that is nobody's child and holds the pipe of the script."""
        pids = os.path.join(self.tmp.name, 'forgotten')

        def end():
            with contextlib.suppress(OSError), open(pids, encoding='utf-8') as f:
                for line in f:
                    with contextlib.suppress(ProcessLookupError):
                        os.kill(int(line), signal.SIGKILL)
        self.addCleanup(end)
        return f'(setsid sleep 600 </dev/null & echo $! >> "{pids}")', pids

    def test_what_holds_the_pipe_and_is_no_child_does_not_hold_the_program(self):
        forget, pids = self.started_and_forgotten()
        b = self.backend(self.script(forget, f'exec "{self.binary}" "$@"'))
        closing = threading.Thread(target=b.close, daemon=True)
        closing.start()
        assert_within(self, lambda: not closing.is_alive(), 'the engine to be closed', pump=sleep_pump)
        # no child of the script: it is not ours to end
        with open(pids, encoding='utf-8') as f:
            self.assertTrue(running(int(f.read())))

    def test_closing_ends_the_server_that_a_script_started(self):
        # the script neither `exec`s it nor passes the signal on, as a .bat cannot
        b = self.backend(self.script(f'"{self.binary}" "$@"', 'exit $?'))
        child = self.events()[0]['pid']
        self.assertNotEqual(child, b.server.proc.pid)
        b.close()
        self.assertFalse(running(child))

    def test_a_restart_leaves_one_server(self):
        b = self.backend(self.script(f'"{self.binary}" "$@"', 'exit $?'))
        first = self.events()[0]['pid']
        b.server.stop()
        b._start()
        second = [e['pid'] for e in self.events() if 'argv' in e][-1]
        self.assertFalse(running(first))
        self.assertTrue(running(second))
        b.close()
        self.assertFalse(running(second))

    def test_a_child_of_the_script_gets_time_to_end_before_it_is_killed(self):
        ready, done = (os.path.join(self.tmp.name, name) for name in ('ready', 'done'))
        slow = os.path.join(self.tmp.name, 'slow.py')
        with open(slow, 'w', encoding='utf-8') as f:
            f.write('import signal, sys, time\n'
                    'def end(*_):\n'
                    '    time.sleep(0.3)\n'
                    f'    open({done!r}, "w").close()\n'
                    '    sys.exit()\n'
                    'signal.signal(signal.SIGTERM, end)\n'
                    f'open({ready!r}, "w").close()\n'
                    'time.sleep(600)\n')
        b = self.backend(self.script(f'"{sys.executable}" "{slow}" &', f'"{self.binary}" "$@"', 'exit $?'))
        assert_within(self, lambda: os.path.exists(ready), 'the slow child to be ready', pump=sleep_pump)
        b.close()
        self.assertTrue(os.path.exists(done), 'it was killed before it had ended by itself')

    @unittest.skipUnless(sys.platform.startswith('linux'), 'the lists under /proc')
    def test_the_default_server_is_stopped_without_a_look_at_all_processes(self):
        b = self.backend()
        with mock.patch.object(psutil.Process, 'children') as looked:
            b.server.stop()
        looked.assert_not_called()

    @unittest.skipUnless(sys.platform.startswith('linux'), 'the lists under /proc')
    def test_has_children(self):
        self.assertTrue(own_server._has_children(os.getppid()))
        alone = subprocess.Popen(['sleep', '600'])
        self.addCleanup(alone.wait)
        self.addCleanup(alone.kill)
        self.assertFalse(own_server._has_children(alone.pid))
        with mock.patch.object(own_server, 'open', side_effect=FileNotFoundError, create=True):
            self.assertTrue(own_server._has_children(alone.pid), 'not known: look')

    def test_a_server_that_ignores_the_request_to_end_is_killed(self):
        with mock.patch.object(wcpp, 'STOP_WAIT_S', 0.5):
            b = self.backend(self.script(f'"{self.binary}" "$@"', 'exit $?'), ignore_term=True)
            child = self.events()[0]['pid']
            b.close()
        self.assertFalse(running(child))

    def test_a_pid_that_another_program_has_by_now_is_not_signalled(self):
        other = subprocess.Popen(['sleep', '600'])
        self.addCleanup(other.wait)
        self.addCleanup(other.kill)
        # stand-in for a used pid: the process that we remember started earlier than the one that has it
        remembered = psutil.Process(other.pid)
        remembered._ident = (other.pid, remembered.create_time() - 100.0)
        own_server.end_for_good([remembered], 0.1, 0.1)
        self.assertIsNone(other.poll())

    def test_a_server_that_loads_for_long_is_waited_for(self):
        b = self.backend(slow_load_with_fa_s=3.0)
        self.assertGreater(b.server.load_s, 3.0)
        self.assertEqual(len(self.argvs()), 1, 'started once')
        self.assertNotIn('another program', self.server_log_text())


class AServerThatIsNoChild(ScriptCase):
    """The script lets somebody else start the server, as `docker run` and `systemctl start` do."""

    def service(self):
        """A line of the script. The server's parent ends at once, so the server is nobody's child."""
        self.addCleanup(self.end_services)
        return f'(setsid "{self.binary}" "$@" </dev/null >/dev/null 2>&1 &)'

    def end_services(self):
        for event in self.events():
            if 'argv' in event:
                try:
                    os.kill(event['pid'], signal.SIGKILL)
                except ProcessLookupError:
                    pass

    def assertToldSoon(self, options, starts=wcpp.BIND_ATTEMPTS, **control):
        """The start ends with the user's words after `starts` servers, far below the limit of a start."""
        t0 = time.monotonic()
        with self.assertRaises(wcpp.ServerNotOurs) as caught:
            self.backend(options, **control)
        self.assertLess(time.monotonic() - t0, wcpp.START_TIMEOUT_S / 2)
        self.assertEqual(len(self.argvs()), starts)
        self.assertEqual(self.requests(), [])
        return caught.exception

    def test_the_script_waits_for_the_service(self):
        # its `sleep` is a child that holds the pipe of the script: it must not hold us
        error = self.assertToldSoon(self.script(self.service(), 'sleep 600'))
        self.assertIn('did not start the server', str(error))
        self.assertIn('exec in a shell script', str(error))
        self.assertIn('without start in a .bat', str(error))
        self.assertIn('Recognition: API', str(error))
        self.assertTrue(error.model_not_to_blame)
        self.assertNotIn('model', error_log.code_hint(error_log.SERVER_NOT_OURS))
        self.assertEqual(error_log.classify(error, 'model_load'), (error_log.MODEL_LOAD, error_log.SERVER_NOT_OURS))
        self.assertEqual(error_log.code_advice(error_log.SERVER_NOT_OURS), str(error))

    def test_the_words_in_chinese(self):
        self.addCleanup(back_to_source)
        use_language('zh_TW')
        error = self.assertToldSoon(self.script(self.service(), 'exec sleep 600'))
        self.assertIn('不是 WhisperNib 啟動的', str(error))
        self.assertIn('shell 腳本用 exec，.bat 不要用 start', str(error))
        self.assertIn('辨識方式：API', str(error))

    def test_the_system_does_not_name_the_other_process(self):
        # the server of a container belongs to another user
        with mock.patch.object(own_server, '_holder_of', return_value=None):
            self.assertToldSoon(self.script(self.service(), 'exec sleep 600'))

    def test_the_script_ends_when_the_service_runs(self):
        answers = ('import socket, sys, time\n'
                   'while True:\n'
                   '    try: socket.create_connection(("127.0.0.1", int(sys.argv[1]))).close(); break\n'
                   '    except OSError: time.sleep(0.02)')
        wait = os.path.join(self.tmp.name, 'wait.py')
        with open(wait, 'w', encoding='utf-8') as f:
            f.write(answers)
        port = 'while [ "$1" != --port ]; do shift; done'
        # one start: each further one would leave one more server behind, with the model on the card
        self.assertToldSoon(self.script(self.service(), port, f'"{sys.executable}" "{wait}" "$2"'), starts=1)

        # with another code it is no such script, and the port may have been lost to somebody
        self.end_services()     # the record names them: without it nobody ends them, and they outlive the tests
        os.remove(self.record)
        self.assertToldSoon(self.script(self.service(), port, f'"{sys.executable}" "{wait}" "$2"', 'exit 1'))

    def test_the_script_ends_a_moment_after_the_service_answers(self):
        with mock.patch.object(wcpp, 'HAND_OVER_WAIT_S', 30):
            self.assertToldSoon(self.script(self.service(), 'sleep 1'), starts=1)

    def test_a_program_that_is_no_script_and_hands_the_start_over(self):
        with mock.patch.object(wcpp, 'HAND_OVER_WAIT_S', 30), \
                mock.patch.object(wcpp, 'is_script', return_value=False):
            self.assertToldSoon(self.script(self.service(), 'sleep 1'), starts=1)

    def test_with_a_preview_and_a_card_it_is_told_as_soon(self):
        opts = dict(self.opts(self.script(self.service(), 'exec sleep 600'), stream={}),
                    stream_adapter=self.binary)
        with self.assertRaises(wcpp.ServerNotOurs):
            wcpp.WhisperCppBackend(opts, log=lambda _message: None, log_dir=self.log_dir)
        self.assertEqual(len(self.argvs()), wcpp.BIND_ATTEMPTS, 'no second round without the preview')

    def test_what_the_script_left_running_is_ended(self):
        pids = os.path.join(self.tmp.name, 'pids')
        self.assertToldSoon(self.script(self.service(), 'sleep 600 &', f'echo $! >> "{pids}"', 'wait'))
        with open(pids, encoding='utf-8') as f:
            pids = [int(line) for line in f]
        self.assertEqual(len(pids), wcpp.BIND_ATTEMPTS)
        assert_within(self, lambda: not any(map(running, pids)), 'the children of the scripts to end',
                      pump=sleep_pump)


def running(pid):
    try:
        return psutil.Process(pid).status() != psutil.STATUS_ZOMBIE
    except psutil.NoSuchProcess:
        return False


class OneConnection(unittest.TestCase):
    """own_server.OwnServer by itself."""

    def server(self):
        proc = subprocess.Popen([sys.executable, '-c', 'import sys; sys.stdin.read()'], stdin=subprocess.PIPE)

        def end():
            proc.stdin.close()
            proc.wait()
        self.addCleanup(end)
        return proc

    def connected(self, accept):
        listener = socket.create_server(('127.0.0.1', 0))
        self.addCleanup(listener.close)
        client = socket.create_connection(listener.getsockname())
        self.addCleanup(client.close)
        if accept:
            self.addCleanup(listener.accept()[0].close)
        return client

    def test_one_that_another_process_took_is_refused_at_once(self):
        with self.assertRaises(own_server.NotOurServer):
            own_server.OwnServer(self.server()).check(self.connected(accept=True), wait_s=600)

    @unittest.skipUnless(sys.platform.startswith('linux'), 'Linux names no process before the accept')
    def test_one_that_our_server_did_not_take_yet_is_waited_for_and_not_used(self):
        proc = subprocess.Popen([sys.executable, '-c', 'import socket, sys\n'
                                 's = socket.create_server(("127.0.0.1", 0))\n'
                                 'print(s.getsockname()[1], flush=True)\n'
                                 'sys.stdin.read()'], stdin=subprocess.PIPE, stdout=subprocess.PIPE)
        self.addCleanup(proc.wait)
        self.addCleanup(proc.stdin.close)
        self.addCleanup(proc.stdout.close)
        client = socket.create_connection(('127.0.0.1', int(proc.stdout.readline())))
        self.addCleanup(client.close)
        with self.assertRaises(own_server.OwnerUnknown):
            own_server.OwnServer(proc).check(client, wait_s=0.1)

    def test_one_that_waits_at_another_program_is_refused_at_once(self):
        with self.assertRaises(own_server.NotOurServer):
            own_server.OwnServer(self.server()).check(self.connected(accept=False), wait_s=600)

    @unittest.skipUnless(sys.platform.startswith('linux'), 'Linux names no process before the accept')
    def test_a_server_that_is_given_up_ends_the_wait(self):
        # stop() on another thread, and a server that nothing ends (#340): poll() says that it runs
        proc = self.server()
        own, asked = own_server.OwnServer(proc), threading.Event()

        def listens(*_):
            asked.set()
            return True
        said = []

        def wait():
            try:
                own.check(client, wait_s=600)
            except ConnectionError as error:
                said.append(str(error))
        client = self.connected(accept=False)
        with mock.patch.object(own, '_listens', listens):
            waiting = threading.Thread(target=wait, daemon=True)
            waiting.start()
            self.assertTrue(asked.wait(30))
            self.assertEqual(said, [])
            own.give_up()
            waiting.join(30)
        self.assertEqual(said, ['whisper-server has ended'])

    def test_a_server_that_ended_answers_nothing(self):
        proc = self.server()
        proc.kill()
        proc.wait()
        with self.assertRaises(ConnectionError) as caught:
            own_server.OwnServer(proc).check(self.connected(accept=True), wait_s=600)
        self.assertFalse(own_server.is_foreign(caught.exception))


class Clock:
    """own_server's time: it goes on only when the check pauses, and `at_pause` runs in each pause."""

    def __init__(self):
        self.now, self.pauses, self.at_pause = 0.0, [], lambda: None
        self.tick = 0.0         # what each look at the clock costs

    def monotonic(self):
        now = self.now
        self.now += self.tick
        return now

    def sleep(self, seconds):
        assert seconds >= 0, 'time.sleep raises ValueError for this'
        self.pauses.append(seconds)
        assert len(self.pauses) < 1000, 'the check does not end'
        self.now += seconds
        self.at_pause()


# Listens on the port of argv[1] (0: any, then shared with nobody), and accepts one connection for each line it gets
ACCEPTS_WHEN_TOLD = ('import socket, sys\n'
                     'port = int(sys.argv[1])\n'
                     's = socket.create_server(("127.0.0.1", port), reuse_port=bool(port))\n'
                     'print(s.getsockname()[1], flush=True)\n'
                     'kept = []\n'
                     'while sys.stdin.readline():\n'
                     '    kept.append(s.accept()[0])\n'
                     '    print("taken", flush=True)\n')


@unittest.skipUnless(sys.platform.startswith('linux'), 'Linux names no process before the accept')
class LooksAgain(unittest.TestCase):
    """#465: our server's own rows are read again before all processes are."""

    def setUp(self):
        self.clock = Clock()
        self.full = []          # the pauses made before each reading of all processes
        read = own_server._holder_of

        def holder_of(*args):
            self.full.append(list(self.clock.pauses))
            answer = read(*args)
            self.after_full()
            return answer
        self.after_full = lambda: None
        for patcher in (mock.patch.object(own_server, 'time', self.clock),
                        mock.patch.object(own_server, '_holder_of', holder_of)):
            patcher.start()
            self.addCleanup(patcher.stop)

    def server(self, port=0):
        proc = subprocess.Popen([sys.executable, '-c', ACCEPTS_WHEN_TOLD, str(port)],
                                stdin=subprocess.PIPE, stdout=subprocess.PIPE)
        self.addCleanup(proc.wait)
        self.addCleanup(proc.stdout.close)
        self.addCleanup(proc.stdin.close)
        proc.port = int(proc.stdout.readline())
        return proc

    def accept(self, proc):
        proc.stdin.write(b'\n')
        proc.stdin.flush()
        self.assertEqual(proc.stdout.readline().strip(), b'taken')

    def connected(self, proc):
        client = socket.create_connection(('127.0.0.1', proc.port))
        self.addCleanup(client.close)
        return client

    def test_a_server_that_accepts_a_moment_later_costs_no_reading_of_all_processes(self):
        proc = self.server()

        def at_pause():
            if len(self.clock.pauses) == 2:
                self.accept(proc)
        self.clock.at_pause = at_pause
        own_server.OwnServer(proc).check(self.connected(proc), wait_s=600)
        self.assertEqual(self.clock.pauses, list(own_server.SOON_PAUSES_S[:2]))
        self.assertEqual(self.full, [])

    def test_one_that_accepts_later_is_found_as_before(self):
        proc = self.server()
        self.after_full = lambda: self.accept(proc)
        own_server.OwnServer(proc).check(self.connected(proc), wait_s=600)
        self.assertEqual(self.full, [list(own_server.SOON_PAUSES_S)])
        self.assertEqual(self.clock.pauses, [*own_server.SOON_PAUSES_S, own_server.LOOK_AGAIN_S])

    def test_other_systems_read_all_processes_at_once(self):
        proc = self.server()
        self.after_full = lambda: self.accept(proc)
        with mock.patch.object(psutil, 'LINUX', False):
            own_server.OwnServer(proc).check(self.connected(proc), wait_s=600)
        self.assertEqual(self.full, [[]])

    def test_a_server_that_is_given_up_meanwhile(self):
        proc = self.server()
        own = own_server.OwnServer(proc)
        self.clock.at_pause = own.give_up
        with self.assertRaisesRegex(ConnectionError, 'has ended'):
            own.check(self.connected(proc), wait_s=600)
        self.assertEqual((len(self.clock.pauses), self.full), (1, []))

    def test_a_server_that_ends_meanwhile(self):
        proc = self.server()

        def at_pause():
            proc.kill()
            proc.wait()
        self.clock.at_pause = at_pause
        with self.assertRaisesRegex(ConnectionError, 'has ended'):
            own_server.OwnServer(proc).check(self.connected(proc), wait_s=600)
        self.assertEqual((len(self.clock.pauses), self.full), (1, []))

    def test_a_wait_shorter_than_the_looks(self):
        for wait_s in (0.0, 0.005):
            with self.subTest(wait_s):
                proc = self.server()
                self.clock.now, self.clock.pauses, self.full = 0.0, [], []
                with self.assertRaises(own_server.OwnerUnknown):
                    own_server.OwnServer(proc).check(self.connected(proc), wait_s=wait_s)
                self.assertAlmostEqual(sum(self.clock.pauses), wait_s)
                self.assertEqual(len(self.full), 1)

    def test_looks_that_take_longer_than_the_wait_are_followed_by_no_pause(self):
        proc = self.server()
        self.clock.tick = 1.0
        with self.assertRaises(own_server.OwnerUnknown):
            own_server.OwnServer(proc).check(self.connected(proc), wait_s=0.5)
        self.assertEqual((self.clock.pauses, len(self.full)), ([], 1))

    def test_a_remembered_holder_that_has_ended_is_dropped(self):
        proc, gone = self.server(), self.server()
        own = own_server.OwnServer(proc)
        own._holder = psutil.Process(gone.pid)
        gone.kill()
        gone.wait()
        client = self.connected(proc)
        self.accept(proc)
        own.check(client, wait_s=600)
        self.assertEqual((own._holder.pid, self.full), (proc.pid, []), 'our own rows, in the same round')

    def holder_whose_pid_is_used_again(self, other, *running):
        """What psutil gives for a remembered holder whose pid `other` has now: the rows of `other`, and
        is_running() (which compares the start time) false, after `running`. A real pid cannot be chosen
        without a namespace of its own, which GitHub's runner does not give."""
        holder = mock.Mock()
        holder.net_connections = psutil.Process(other.pid).net_connections
        holder.is_running.side_effect = [*running, False]
        return holder

    def test_a_pid_that_another_program_has_now_is_not_taken_for_the_holder(self):
        for accepts in ('before the check', 'in a pause'):
            with self.subTest(accepts):
                proc, other = self.server(), self.server()
                own = own_server.OwnServer(proc)
                own._holder = self.holder_whose_pid_is_used_again(other)
                client = self.connected(other)
                if accepts == 'before the check':
                    self.accept(other)
                    self.clock.at_pause = lambda: None
                else:
                    self.clock.at_pause = lambda other=other: self.accept(other)
                with self.assertRaises(own_server.NotOurServer):
                    own.check(client, wait_s=600)

    def test_a_pid_that_is_used_again_while_its_rows_are_read(self):
        proc, other = self.server(), self.server()
        own = own_server.OwnServer(proc)
        own._holder = self.holder_whose_pid_is_used_again(other, True)
        client = self.connected(other)
        self.accept(other)
        with self.assertRaises(own_server.NotOurServer):
            own.check(client, wait_s=600)
        self.assertIsNone(own._holder)

    def end(self, proc):
        proc.kill()
        proc.wait()         # reaped: from now on the pid may be anybody's

    def test_our_server_reaped_while_its_rows_are_read(self):
        proc = self.server()
        client = self.connected(proc)
        self.accept(proc)
        read = psutil.Process.net_connections

        def read_and_end(process, *args):
            rows = read(process, *args)
            self.end(proc)
            return rows
        # true: the pid can have gone to another program before psutil looked it up, which is "running" then
        with mock.patch.object(psutil.Process, 'net_connections', read_and_end), \
                mock.patch.object(psutil.Process, 'is_running', return_value=True), \
                self.assertRaisesRegex(ConnectionError, 'has ended'):
            own_server.OwnServer(proc).check(client, wait_s=600)

    def test_our_server_reaped_while_all_processes_are_read(self):
        proc = self.server()
        own = own_server.OwnServer(proc)
        client = self.connected(proc)
        self.accept(proc)
        ours = own._ours

        def ours_and_end(*args):
            process = ours(*args)
            self.end(proc)
            return process
        with mock.patch.object(psutil.Process, 'net_connections', return_value=[]), \
                mock.patch.object(own_server, '_holder_of', return_value=proc.pid), \
                mock.patch.object(own, '_ours', ours_and_end), \
                self.assertRaisesRegex(ConnectionError, 'has ended'):
            own.check(client, wait_s=600)

    def test_the_children_of_a_reaped_pid_are_not_ended(self):
        proc = self.server()
        self.end(proc)
        with mock.patch.object(psutil, 'Process') as looked_up:
            own_server.OwnServer(proc).end_children()
        looked_up.assert_not_called()

    def test_a_process_that_does_not_listen_is_not_looked_at_again(self):
        # a script of the user's at the first connection, or our server while another program has its port
        proc = self.server()            # it listens, but not there
        foreign = Foreign(self)
        self.send_to(foreign, own_server.OwnServer(proc))
        self.assertEqual(self.full, [[]])
        foreign.end()
        self.assertEqual(foreign.received, [])

    def test_another_program_beside_our_server_gets_nothing(self):
        foreign = Foreign(self, share=True)
        proc = self.server(foreign.port)
        taking = threading.Thread(target=self.accept_all, args=(proc,))
        own = own_server.OwnServer(proc)
        with mock.patch.object(own_server, 'time', time):       # the two accept in their own time
            taking.start()
            try:
                for _ in range(64):                             # the system deals the connections out
                    self.full = []
                    try:
                        self.send_to(foreign, own)
                        break
                    except AssertionError:
                        pass                                    # this one came to our server
                else:
                    self.fail('no connection came to the other program')
            finally:
                proc.kill()
                taking.join()
        self.assertGreaterEqual(len(self.full), 1, 'not before all processes were read')
        foreign.end()
        self.assertEqual(foreign.received, [])

    def accept_all(self, proc):
        with contextlib.suppress(OSError):
            while True:
                proc.stdin.write(b'\n')
                proc.stdin.flush()
                if not proc.stdout.readline():
                    return

    def send_to(self, foreign, own):
        connection = own_server.Connection('127.0.0.1', foreign.port, own=lambda: own, timeout=30)
        self.addCleanup(connection.close)
        with self.assertRaises(own_server.NotOurServer):
            connection.request('POST', '/inference', b'sound')


if __name__ == '__main__':
    unittest.main()
