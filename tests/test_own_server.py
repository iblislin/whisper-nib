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
import http.client
import signal
import socket
import socketserver
import subprocess
import threading
import unittest
import urllib.error
from unittest import mock

REPO = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(REPO, 'src'))
os.environ.setdefault('QT_QPA_PLATFORM', 'offscreen')

from test_whispercpp_backend import SILENCE, FakeServerCase  # noqa: E402
from whispernib import own_server  # noqa: E402
from whispernib import whisper_stream_wcpp  # noqa: E402
from whispernib import whispercpp_backend as wcpp  # noqa: E402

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
        with self.assertRaisesRegex(wcpp.ServerDied, 'another program answers on port'):
            self.backend(**self.LOADS)
        self.assertEqual(left, [programs[-1].port], 'a limited number of tries')
        self.assertGotNothing(*programs)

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


class AServerOfTheUser(Case):
    def test_a_script_that_starts_the_server(self):
        script = os.path.join(self.tmp.name, 'my-server')
        with open(script, 'w', encoding='utf-8') as f:
            f.write(f'#!/bin/sh\n"{self.binary}" "$@"\nexit $?\n')      # not `exec`: a process of its own
        os.chmod(script, 0o755)
        b = self.backend({'server_path': script})
        child = self.events()[0]['pid']
        try:
            self.assertNotEqual(child, b.server.proc.pid)
            for _ in range(2):
                self.assertEqual(b.transcribe(SILENCE), TEXT)
        finally:
            os.kill(child, signal.SIGKILL)      # the script's end does not end it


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
    def test_one_that_nobody_took_yet_is_waited_for_and_never_used(self):
        with self.assertRaises(TimeoutError):
            own_server.OwnServer(self.server()).check(self.connected(accept=False), wait_s=0.1)

    def test_a_server_that_ended_answers_nothing(self):
        proc = self.server()
        proc.kill()
        proc.wait()
        with self.assertRaises(ConnectionError) as caught:
            own_server.OwnServer(proc).check(self.connected(accept=True), wait_s=600)
        self.assertFalse(own_server.is_foreign(caught.exception))


if __name__ == '__main__':
    unittest.main()
