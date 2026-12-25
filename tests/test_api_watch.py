# Copyright 2026 Iblis Lin <iblis@apache.org>
# SPDX-License-Identifier: Apache-2.0
"""
API mode asks beside the request whether the server is there (#357, src/whisperwriter/api_watch.py).

Two seconds decide that a server does not answer, not how long it may decode. `transcribe_api` runs
here with the real openai library against servers on real sockets of 127.0.0.1; the seconds of the
module are patched short. Where a server must be found DEAD they are very short; where it must NOT
be, the limit of one ping is long, so that a machine that stalls cannot make it look dead.

Run: QT_QPA_PLATFORM=offscreen ~/venv/whisper-nib-314/bin/python -m unittest tests.test_api_watch -v
"""
import os
import sys
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import sandboxed  # noqa: E402,F401
import json
import socket
import threading
import time
import unittest
from unittest import mock

import numpy as np
import openai

from wait_support import assert_within, sleep_pump

REPO = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(REPO, 'src'))

from whisperwriter import api_watch, error_log, server_version  # noqa: E402
from whisperwriter import transcription as tr  # noqa: E402
from whisperwriter.utils import ConfigManager  # noqa: E402

WAIT = 20
HEALTH = {'status': 'ok', 'version': '0.4.1', 'capabilities': [], 'quick': True}
OLD_GATEWAY = {'status': 'ok', 'version': '0.4.0', 'capabilities': [], 'ready': True}
KEY = 'dummy-key-for-tests'


def reply(status, body, extra=''):
    data = json.dumps(body).encode()
    return ('HTTP/1.1 %d X\r\nContent-Type: application/json\r\nContent-Length: %d\r\n%s'
            'Connection: close\r\n\r\n' % (status, len(data), extra)).encode() + data


OURS = reply(200, HEALTH)
TEXT = reply(200, {'text': 'the text'})
SILENCE = None


class Server:
    """A server whose test says how each `GET /health` is answered (the last answer stays; SILENCE
    leaves the caller waiting) and when the text comes (`text_ready`)."""

    def __init__(self, *health):
        self.health = health
        self.pings = []             # the raw request of each one
        self.posts = 0
        self.hung_up = threading.Event()        # a client left while it waited for its text
        self.text_ready = threading.Event()
        self._closing = threading.Event()
        self._threads = []
        self._listener = socket.create_server(('127.0.0.1', 0))
        self._listener.settimeout(0.02)
        self.url = 'http://127.0.0.1:%d/v1' % self._listener.getsockname()[1]
        self._start(self._accept)

    def _start(self, target, *args):
        thread = threading.Thread(target=target, args=args, daemon=True)
        self._threads.append(thread)
        thread.start()

    def _accept(self):
        while not self._closing.is_set():
            try:
                sock, _ = self._listener.accept()
            except TimeoutError:
                continue
            except OSError:
                return
            self._start(self._serve, sock)

    def _serve(self, sock):
        with sock:
            sock.settimeout(WAIT)
            data = b''
            while b'\r\n\r\n' not in data:
                piece = sock.recv(65536)
                if not piece:
                    return
                data += piece
            head, _, body = data.partition(b'\r\n\r\n')
            if head.startswith(b'GET /health '):
                self.pings.append(head)
                answer = self.health[min(len(self.pings), len(self.health)) - 1]
                if answer is not SILENCE:
                    sock.sendall(answer)
                else:
                    self._hold(sock, self._closing)
                return
            length = next(int(line.split(b':')[1]) for line in head.lower().split(b'\r\n')
                          if line.startswith(b'content-length'))
            while len(body) < length:
                body += sock.recv(65536)
            self.posts += 1
            if self._hold(sock, self.text_ready):
                sock.settimeout(WAIT)
                sock.sendall(TEXT)
            elif not self._closing.is_set():
                self.hung_up.set()

    def _hold(self, sock, until):
        """True once `until` is set, False when the client hangs up or the test ends."""
        sock.settimeout(0.02)
        while not until.is_set():
            if self._closing.is_set():
                return False
            try:
                if sock.recv(1) == b'':
                    return False
            except TimeoutError:
                pass
            except OSError:
                return False
        return True

    def close(self):
        self._closing.set()
        self._listener.close()
        for thread in list(self._threads):
            thread.join(WAIT)


class WatchCase(unittest.TestCase):
    def setUp(self):
        for module in (server_version, api_watch):
            module.reset()
            self.addCleanup(module.reset)
        cm = ConfigManager()
        cm.schema = cm.load_config_schema()
        cm.config = cm.load_default_config()
        self.api = cm.config['model_options']['api']
        for patch in (mock.patch.object(ConfigManager, '_instance', cm),
                      mock.patch.object(ConfigManager, 'console_print', lambda m: None),
                      mock.patch.object(tr.credentials, 'effective_key',
                                        return_value=(KEY, 'file'))):
            patch.start()
            self.addCleanup(patch.stop)
        self.addCleanup(self.until_no_thread)

    def until_no_thread(self):
        """Neither the request's thread nor a ping's outlives the test."""
        assert_within(self, lambda: not [t.name for t in threading.enumerate()
                                         if t.name in ('api-request', 'api-ping')],
                      'the threads of the request and its pings to end', pump=sleep_pump)

    def seconds(self, **values):
        for name, value in values.items():
            patch = mock.patch.object(api_watch, name, value)
            patch.start()
            self.addCleanup(patch.stop)

    def server(self, *health):
        server = Server(*health)
        self.addCleanup(server.close)
        return server

    def dictate(self, url):
        self.api.update(model='whisper-1', base_url=url)
        return tr.transcribe_api(np.zeros(16000, dtype=np.int16))

    def start(self, url):
        """A dictation on a thread of its own: (the thread, its outcome)."""
        outcome = {}

        def work():
            try:
                outcome['text'] = self.dictate(url)
            except Exception as error:
                outcome['error'] = error
        thread = threading.Thread(target=work, daemon=True)
        thread.start()
        self.addCleanup(thread.join, WAIT)
        return thread, outcome

    def until(self, condition, what):
        assert_within(self, condition, what, pump=sleep_pump)

    def assert_does_not_answer(self, error, why):
        self.assertIsInstance(error, openai.APIConnectionError)
        self.assertNotIsInstance(error, openai.APITimeoutError)
        self.assertIn('The server does not answer', str(error))
        self.assertIn(why, str(error))
        self.assertEqual(error_log.classify(error), ('network', 'network'))


@unittest.skipUnless(sys.platform.startswith('linux'), 'a full backlog is refused elsewhere')
class DeadAddressTest(WatchCase):
    def dead(self):
        """The port of an address that never reacts: a listener that does not accept and whose
        queue is full, so the kernel drops the next SYN."""
        listener = socket.socket()
        self.addCleanup(listener.close)
        listener.bind(('127.0.0.1', 0))
        listener.listen(0)
        for _ in range(4):
            filler = socket.socket()
            self.addCleanup(filler.close)
            filler.setblocking(False)
            filler.connect_ex(listener.getsockname())
        return listener.getsockname()[1]

    def name_with(self, *ports):
        """The URL of a name that resolves to these addresses, in this order."""
        real = socket.getaddrinfo

        def lookup(host, *args, **kwargs):
            if host not in ('localhost', b'localhost'):
                return real(host, *args, **kwargs)
            return [(socket.AF_INET, socket.SOCK_STREAM, 6, '', ('127.0.0.1', port))
                    for port in ports]
        patch = mock.patch('socket.getaddrinfo', lookup)
        patch.start()
        self.addCleanup(patch.stop)
        return 'http://localhost:%d/v1' % ports[-1]

    def assert_gone(self, url, at_least):
        started = time.monotonic()
        with mock.patch('time.sleep', side_effect=AssertionError('it tried again')):
            with self.assertRaises(openai.APIConnectionError) as caught:
                self.dictate(url)
        self.assert_does_not_answer(caught.exception, 'no connection')
        self.assertGreaterEqual(time.monotonic() - started, at_least)

    def test_one_dead_address_ends_after_its_time_and_there_is_no_further_try(self):
        self.seconds(CONNECT_S=0.3)
        self.assert_gone('http://127.0.0.1:%d/v1' % self.dead(), 0.3)

    def test_two_dead_addresses_get_their_time_each_and_no_further_try(self):
        self.seconds(CONNECT_S=0.3)
        self.assert_gone(self.name_with(self.dead(), self.dead()), 0.6)

    def test_a_dead_address_and_one_that_refuses_are_not_tried_again_either(self):
        # The socket module reports only the last one: "refused", which alone is tried 4 times.
        with socket.socket() as closed:
            closed.bind(('127.0.0.1', 0))
            port = closed.getsockname()[1]
        self.seconds(CONNECT_S=0.3)
        self.assert_gone(self.name_with(self.dead(), port), 0.3)

    def test_a_living_address_behind_a_dead_one_is_reached_and_its_long_decode_not_cut(self):
        server = self.server(OURS)
        url = self.name_with(self.dead(), int(server.url.split(':')[2].split('/')[0]))
        self.seconds(CONNECT_S=1.0, PING_S=0.9, PING_EVERY_S=0.05)
        thread, outcome = self.start(url)
        # Each ping loses 1 s at the dead address too, more than PING_S: it must not count as lost.
        self.until(lambda: len(server.pings) >= 4 or not thread.is_alive(), 'the pings')
        self.assertEqual(outcome, {})
        server.text_ready.set()
        thread.join(WAIT)
        self.assertEqual((outcome, server.posts), ({'text': 'the text'}, 1))


class ServerIsGoneTest(WatchCase):

    def test_a_name_that_is_not_resolved_counts_too_and_nothing_is_sent_later(self):
        # The library has no limit for the name; the thread that asks for it cannot be stopped.
        server = self.server(OURS)
        release = threading.Event()
        self.addCleanup(release.set)
        real = socket.getaddrinfo

        def slow(*args, **kwargs):
            release.wait(WAIT)
            return real(*args, **kwargs)
        self.seconds(CONNECT_S=0.3)
        with mock.patch('socket.getaddrinfo', slow):
            with self.assertRaises(openai.APIConnectionError) as caught:
                self.dictate(server.url)
            self.assert_does_not_answer(caught.exception, 'no connection')
            release.set()
            self.until_no_thread()
        self.assertEqual(server.posts, 0, 'the recording went out after the error was shown')

    def test_connecting_has_its_own_limit_and_sending_keeps_the_old_one(self):
        timeout, _ = tr._answer_limits(4)
        self.assertEqual((timeout.connect, timeout.write, timeout.read), (2, 15, 15))


class ServerIsSilentTest(WatchCase):
    def test_two_lost_pings_end_the_wait_and_the_connection(self):
        server = self.server(SILENCE)
        server_version.record(server.url, HEALTH)       # known from the start of the program
        self.seconds(PING_S=0.2, PING_EVERY_S=0.2, SLICE_S=0.05)
        with mock.patch('time.sleep', side_effect=AssertionError('it tried again')):
            with self.assertRaises(openai.APIConnectionError) as caught:
                self.dictate(server.url)
        self.assert_does_not_answer(caught.exception, 'health checks')
        self.until(server.hung_up.is_set, 'the server to learn that nobody listens')
        self.assertEqual((server.posts, len(server.pings)), (1, 2))

    def test_a_proxy_that_says_502_for_a_known_server_counts_as_lost(self):
        server = self.server(OURS, reply(502, {}))
        self.seconds(PING_S=5.0, PING_EVERY_S=0.05, SLICE_S=0.05)
        with self.assertRaises(openai.APIConnectionError) as caught:
            self.dictate(server.url)
        self.assert_does_not_answer(caught.exception, 'health checks')
        self.assertEqual(len(server.pings), 3)

    def test_an_unknown_server_without_an_answer_is_not_judged(self):
        # It may be another service that answers nothing while it decodes. One ping a request.
        server = self.server(SILENCE)
        self.seconds(PING_S=0.05, PING_EVERY_S=0.05)
        for asked in (1, 2, 3, 3):      # and none any more after UNKNOWN_PINGS of them
            server.text_ready.clear()
            thread, outcome = self.start(server.url)
            self.until(lambda: len(server.pings) == asked, 'the ping')
            # Something has NOT happened: ten times the time that two lost pings take. The test
            # above is the control that they do end a wait.
            time.sleep(1)
            self.assertEqual((outcome, len(server.pings)), ({}, asked))
            server.text_ready.set()
            thread.join(WAIT)
            self.assertEqual(outcome, {'text': 'the text'})


    def test_a_server_error_says_nothing_about_an_unknown_server(self):
        # #389: a proxy whose server was just starting said 502, and a server that promises a quick
        # /health was taken for an old one until the program was started again
        for status in (500, 502, 503):
            with self.subTest(status):
                broken = reply(status, {})
                server = self.server(broken, broken, broken, broken, OURS)
                self.seconds(PING_S=5.0, PING_EVERY_S=0.05)
                for asked in (1, 2, 3, 4):      # one ping a request, also after UNKNOWN_PINGS of them
                    server.text_ready.clear()
                    thread, outcome = self.start(server.url)
                    self.until(lambda: len(server.pings) == asked, 'the ping')
                    time.sleep(0.5)             # ten pauses; the control is the end of this test
                    self.assertEqual((outcome, len(server.pings)), ({}, asked))
                    server.text_ready.set()
                    thread.join(WAIT)
                    self.assertEqual(outcome, {'text': 'the text'})
                server.text_ready.clear()
                thread, outcome = self.start(server.url)
                self.until(lambda: len(server.pings) >= 7, 'the pings of a server that is known now')
                self.assertIs(api_watch._known(server.url), True)
                server.text_ready.set()
                thread.join(WAIT)
                self.assertEqual(outcome, {'text': 'the text'})


class TheKeyStaysHereTest(WatchCase):
    def test_a_server_that_repeats_the_key_does_not_get_it_into_a_log(self):
        # #389: the error's text goes to the errors of 「診斷」, to the log file and to a transcript's row
        import traceback
        for status in (400, 401, 500):
            with self.subTest(status):
                server = self.server(OURS)
                server.text_ready.set()
                answer = reply(status, {'error': {'message': f'no such key: {KEY}', 'got': [f'Bearer {KEY}']}})
                with mock.patch.object(tr, 'API_MAX_RETRIES', 0), \
                        mock.patch(f'{__name__}.TEXT', answer), \
                        mock.patch.object(tr.key_health, 'report_unauthorized'), \
                        self.assertRaises(openai.APIStatusError) as caught:
                    self.dictate(server.url)
                error = caught.exception
                self.assertIn('no such key', str(error), 'control: what else it says stays')
                self.assertEqual(error.status_code, status)
                entry = error_log.ErrorLog(os.devnull).make_entry(error, 'transcribe')
                for told in (str(error), repr(error), repr(error.body), error.message, repr(entry),
                             ''.join(traceback.format_exception(error))):
                    self.assertNotIn(KEY, told)


class ServerIsSlowTest(WatchCase):
    def slow(self, *health, pings):
        """A decode that lasts until `pings` pings were answered."""
        server = self.server(*health)
        self.seconds(PING_S=5.0 if SILENCE not in health else 1.0, PING_EVERY_S=0.05)
        thread, outcome = self.start(server.url)
        self.until(lambda: len(server.pings) >= pings or not thread.is_alive(), 'the pings')
        self.assertEqual(outcome, {}, 'a decode that goes on was cut')
        server.text_ready.set()
        thread.join(WAIT)
        self.assertEqual(outcome, {'text': 'the text'})
        self.assertEqual(server.posts, 1)
        return server

    def test_a_server_that_answers_its_pings_is_waited_for(self):
        self.slow(OURS, pings=8)

    def test_one_lost_ping_is_no_failure(self):
        # found out by the first; the second and the fourth are lost, never two in a row
        self.slow(OURS, SILENCE, OURS, SILENCE, OURS, pings=7)

    def test_no_ping_after_the_answer_and_nothing_private_in_one(self):
        server = self.slow(OURS, pings=3)
        self.until_no_thread()
        count = len(server.pings)
        time.sleep(0.5)             # ten times the pause between two pings; the control is above
        self.assertEqual(len(server.pings), count)
        for ping in server.pings:
            lowered = ping.lower()
            for word in (KEY.encode(), b'authorization', b'cookie', b'traceparent', b'openai'):
                self.assertNotIn(word, lowered)

    def test_a_quick_answer_costs_no_ping(self):
        server = self.server(OURS)
        server.text_ready.set()
        self.assertEqual(self.dictate(server.url), 'the text')
        self.assertEqual(server.pings, [])


class NoHealthAddressTest(WatchCase):
    def test_exactly_one_ping_in_the_life_of_the_program(self):
        for name, answer in (('404', reply(404, {})), ('401', reply(401, {})),
                             ('redirect', reply(302, {}, 'Location: /elsewhere\r\n')),
                             ('another health', reply(200, {'status': 'ok'})),
                             ('an older gateway of ours', reply(200, OLD_GATEWAY)),
                             ('quick, but not true', reply(200, {**HEALTH, 'quick': 'no'})),
                             ('not json', reply(200, 'hello'))):
            with self.subTest(name):
                server = self.server(answer)
                self.seconds(PING_S=5.0, PING_EVERY_S=0.05)
                for _ in range(3):
                    server.text_ready.clear()
                    thread, outcome = self.start(server.url)
                    self.until(lambda: len(server.pings) == 1, 'the one ping')
                    time.sleep(0.5)         # ten pauses; the control is ServerIsSlowTest
                    self.assertEqual(outcome, {})
                    server.text_ready.set()
                    thread.join(WAIT)
                    self.assertEqual(outcome, {'text': 'the text'})
                self.assertEqual((len(server.pings), server.posts), (1, 3))

    def test_an_older_gateway_known_from_the_start_is_not_pinged_and_not_cut(self):
        # Its /health may need longer than a ping waits, when its backend is slow to answer.
        # The control: the same silence of a server that promised to be quick ends the wait
        # (ServerIsSilentTest).
        server = self.server(SILENCE)
        server_version.record(server.url, OLD_GATEWAY)
        self.seconds(PING_S=0.05, PING_EVERY_S=0.05)
        thread, outcome = self.start(server.url)
        self.until(lambda: server.posts == 1, 'the recording to arrive')
        time.sleep(1)
        self.assertEqual((outcome, server.pings), ({}, []))
        server.text_ready.set()
        thread.join(WAIT)
        self.assertEqual(outcome, {'text': 'the text'})

    def test_two_requests_at_once_ask_once(self):
        server = self.server(reply(404, {}))
        self.seconds(PING_S=5.0, PING_EVERY_S=0.05)
        both = [self.start(server.url) for _ in range(2)]
        self.until(lambda: server.posts == 2 and server.pings, 'both requests and the ping')
        time.sleep(0.5)
        server.text_ready.set()
        for thread, outcome in both:
            thread.join(WAIT)
            self.assertEqual(outcome, {'text': 'the text'})
        self.assertEqual(len(server.pings), 1)

    def test_openai_and_a_server_known_as_another_are_never_pinged(self):
        self.assertIs(api_watch._known(None), False)
        self.assertIs(api_watch._known('https://api.openai.com/v1'), False)
        server_version.record('http://10.0.0.5/v1', {'status': 'ok'})
        self.assertIs(api_watch._known('http://10.0.0.5/v1'), False)
        self.assertIsNone(api_watch._known('http://10.0.0.6/v1'))     # control: not found out yet


if __name__ == '__main__':
    unittest.main()
