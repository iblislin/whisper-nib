# Copyright 2026 Iblis Lin <iblis@apache.org>
# SPDX-License-Identifier: Apache-2.0
"""
server_details.py (#383): GET /v1/capabilities of the configured server, asked in the background after its
/health, and kept. Real HTTP on this computer; the credential store is a stand-in.

* it is asked only when /health is that of a WhisperNib server that has the route, and OpenAI never;
* the key goes to the address it is stored for and nowhere else, and stands in no log, traceback or answer;
* whoever reads what is kept never waits; any fault means that nothing is said.

Run:  QT_QPA_PLATFORM=offscreen ~/venv/whisper-nib-314/bin/python -m unittest tests.test_server_details -v
"""
import os
import sys
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import sandboxed  # noqa: E402,F401
import contextlib
import gzip
import io
import json
import logging
import threading
import tracemalloc
import unittest
from unittest import mock

import httpx

REPO = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(REPO, 'src'))
os.environ.setdefault('QT_QPA_PLATFORM', 'offscreen')

import fake_bare_backend  # noqa: E402
import fake_keyring  # noqa: E402
from fake_bare_backend import KEY, MODEL, BareBackend  # noqa: E402
from wait_support import assert_within, sleep_pump  # noqa: E402
from whisperwriter import bounded_http  # noqa: E402
from whisperwriter import credentials  # noqa: E402
from whisperwriter import model_details as md  # noqa: E402
from whisperwriter import server_details as sd  # noqa: E402
from whisperwriter import server_version as sv  # noqa: E402

ROUTE = '/v1/capabilities'
BARE = md.from_answer({'model_details': [fake_bare_backend.DETAILS]}, MODEL)
OTHER_KEY = 'another-key-for-tests'


class Case(unittest.TestCase):
    def setUp(self):
        self.fake = fake_keyring.install(self)
        self.addCleanup(sd.reset)
        self.addCleanup(sv.reset)
        self.addCleanup(self.join)
        sd.reset()
        sv.reset()
        patch = mock.patch.object(sv, 'app_version', lambda: '0.4.1')
        patch.start()
        self.addCleanup(patch.stop)

    def join(self):
        """Wait for every thread that asks a server."""
        for thread in threading.enumerate():
            if thread.name == 'server-health':
                thread.join(30)
                self.assertFalse(thread.is_alive(), 'a thread still asks the server')

    def serve(self, **options):
        server = BareBackend(**options)
        server.__enter__()
        self.addCleanup(server.__exit__)
        return server, server.url + '/v1'

    def ask(self, base, key=KEY):
        if key is not None:
            credentials.store(base, key)
        sd.prefetch(base)
        self.join()

    def store_as_it_is(self, base, key):
        """Put `key` into the credential store past the check of credentials.store."""
        self.fake.data[(credentials.service(), 'api:' + credentials.origin(base))] = key

    def asked(self, server):
        return [headers for _, path, headers in server.seen if path == ROUTE]


class WhatIsKept(Case):
    def test_health_is_asked_first_then_the_route_with_the_key(self):
        server, base = self.serve()
        self.ask(base)
        self.assertEqual([path for _, path, _ in server.seen], ['/health', ROUTE])
        self.assertNotIn('Authorization', server.seen[0][2])
        self.assertEqual(server.seen[1][2]['Authorization'], 'Bearer ' + KEY)
        self.assertEqual(sd.details(base, MODEL), BARE)
        self.assertEqual(sv.capabilities(base), frozenset())    # and /health is kept as before

    def test_who_wants_to_know_is_told_after_each_answer_and_each_fault(self):
        class Relay:
            def __init__(self):
                self.seen = []

            def send(self, name):
                self.seen.append((name, sd.details(base, MODEL).word_list))
        relay = Relay()
        server, base = self.serve()
        sd.tell(relay)
        self.ask(base)
        self.assertEqual(relay.seen, [('serverAnswered', False)])       # after it was kept
        _, base = self.serve(answers={ROUTE: (500, (), b'')})
        self.ask(base)
        self.assertEqual(relay.seen[1:], [('serverAnswered', None)])

    def test_a_model_that_the_server_does_not_name(self):
        _, base = self.serve()
        self.ask(base)
        self.assertEqual(sd.details(base, 'other'), md.unknown('other'))

    def test_the_default_model_of_health(self):
        server, base = self.serve()
        server.gets['/health']['model'] = MODEL
        self.ask(base)
        self.assertEqual(sd.details(base, 'whisper-1'), BARE)

    def test_it_is_asked_once(self):
        server, base = self.serve()
        for _ in range(3):
            self.ask(base, None if server.seen else KEY)
        self.assertEqual(len(self.asked(server)), 1)

    def test_a_health_that_was_known_before(self):
        """The settings page may have asked /health already."""
        server, base = self.serve()
        sv.probe(base)
        self.ask(base)
        self.assertEqual([path for _, path, _ in server.seen], ['/health', ROUTE])
        self.assertEqual(sd.details(base, MODEL), BARE)

    def test_a_health_that_is_being_asked_now(self):
        server, base = self.serve()
        credentials.store(base, KEY)
        started, go_on = threading.Event(), threading.Event()
        self.addCleanup(go_on.set)
        real = sv._fetch

        def slow(*args):
            started.set()
            go_on.wait(30)
            return real(*args)
        with mock.patch.object(sv, '_fetch', slow):
            sv.prefetch(base)
            self.assertTrue(started.wait(30))
            sd.prefetch(base)
            sd.prefetch(base)
            go_on.set()
            self.join()
        self.assertEqual([path for _, path, _ in server.seen], ['/health', ROUTE])
        self.assertEqual(sd.details(base, MODEL), BARE)

    def test_a_server_without_keys_is_asked_without_one(self):
        body = json.dumps({'model_details': [fake_bare_backend.DETAILS]}).encode()
        server, base = self.serve(answers={ROUTE: (200, (), body)})
        self.ask(base, None)
        self.assertNotIn('Authorization', self.asked(server)[0])
        self.assertEqual(sd.details(base, MODEL), BARE)


class WhoIsAsked(Case):
    def test_only_a_server_that_has_the_route(self):
        for health, wanted in (
                ({'status': 'ok'}, 0),                                          # whisper.cpp's own server
                ({'status': 'ok', 'model': 'm', 'compute_type': 'int8'}, 0),     # the snapshot
                ({'status': 'ok', 'version': '0.3.6'}, 0),
                ({'status': 'ok', 'version': 'new'}, 0),
                ({'status': 'ok', 'version': '0.4.0'}, 1),                       # the control
                ({'status': 'ok', 'version': '1.0.0-rc.1'}, 1)):
            with self.subTest(health=health):
                server, base = self.serve()
                server.gets['/health'] = health
                self.ask(base)
                self.assertEqual(server.seen[0][1], '/health')
                self.assertEqual(len(self.asked(server)), wanted)

    def test_openai_is_never_asked(self):
        with mock.patch.object(threading, 'Thread', side_effect=AssertionError('no thread')):
            for base in ('https://api.openai.com/v1', 'https://API.openai.com:443/v1', '', None):
                sd.prefetch(base)
                self.assertEqual(sd.details(base, 'whisper-1'), md.openai('whisper-1'), base)

    def test_openais_host_is_never_sent_a_key_however_it_is_written(self):
        """`is_openai` is strict, so these are "a server of one's own" to the rest of the program."""
        sent = []
        client = mock.Mock(side_effect=lambda *a: sent.append(a))
        with mock.patch.object(sd.app_sign_in, 'make_client', client):
            for base in ('http://api.openai.com/v1', 'https://api.openai.com:8443/v1',
                         'https://user@api.openai.com/v1', 'https://API.OpenAI.com./v1'):
                credentials.store(base, KEY)
                sv.record(base, {'status': 'ok', 'version': '0.4.1'})
                sd.prefetch(base)
                self.join()
            self.assertEqual(sent, [])
            sv.record('http://127.0.0.1:9/v1', {'status': 'ok', 'version': '0.4.1'})   # the control
            sd.prefetch('http://127.0.0.1:9/v1')
            self.join()
        self.assertEqual(len(sent), 1)


class TheKey(Case):
    def test_it_goes_only_to_the_address_it_is_stored_for(self):
        _, first = self.serve()
        credentials.store(first, KEY)
        other, base = self.serve()
        with mock.patch.dict(os.environ, {'OPENAI_API_KEY': OTHER_KEY}):
            self.ask(base, None)
        self.assertEqual(len(self.asked(other)), 1)
        self.assertNotIn('Authorization', self.asked(other)[0])
        self.assertNotIn(KEY, json.dumps(other.seen))
        self.assertNotIn(OTHER_KEY, json.dumps(other.seen))

    def test_a_redirect_is_not_followed(self):
        target, _ = self.serve()
        for status in (301, 302, 307, 308):
            server, base = self.serve(
                answers={ROUTE: (status, [('Location', target.url + ROUTE)], b'')})
            self.ask(base)
            self.assertEqual(len(self.asked(server)), 1)
            self.assertEqual(sd.details(base, MODEL), md.unknown(MODEL))
        self.assertEqual(target.seen, [])

    def test_a_host_that_the_libraries_read_differently_is_not_asked(self):
        for base, url in (('http://example。com/v1', None), ('https://api.openai。com/v1', None),
                          ('http://a b/v1', None), ('ftp://example.com/v1', None), ('example.com/v1', None),
                          ('http://Example.com/v1/', 'http://example.com/v1/capabilities'),
                          ('http://[::1]:9/v1', 'http://[::1]:9/v1/capabilities'),
                          ('http://bücher.example/v1', 'http://xn--bcher-kva.example/v1/capabilities')):
            with self.subTest(base):
                got = sd.capabilities_url(base)
                self.assertEqual(got and str(got), url)

    def test_the_url_carries_no_user_and_no_query(self):
        server, base = self.serve()
        credentials.store(base, KEY)
        odd = base.replace('http://', 'http://name:word@') + '/?a=b'
        sd.prefetch(odd)
        self.join()
        self.assertEqual(self.asked(server)[0]['Authorization'], 'Bearer ' + KEY)
        self.assertNotIn('word', json.dumps(server.seen))

    def test_it_stands_in_no_log_and_no_traceback(self):
        echo = json.dumps({'error': {'message': f'invalid key {KEY}', 'type': 'x'}}).encode()
        entry = json.dumps({'model_details': [{'id': MODEL, 'aliases': [KEY]}]}).encode()

        def broken(*args, **kwargs):
            raise RuntimeError(f'cannot send Bearer {KEY}')
        said = io.StringIO()
        handler = logging.StreamHandler(said)
        root = logging.getLogger()
        level = root.level
        root.addHandler(handler)
        self.addCleanup(root.removeHandler, handler)
        root.setLevel(logging.DEBUG)
        self.addCleanup(root.setLevel, level)
        with contextlib.redirect_stdout(said), contextlib.redirect_stderr(said):
            for answer in ((401, (), echo), (500, (), echo), (200, (), echo + b'}'), (200, (), entry)):
                _, base = self.serve(answers={ROUTE: answer})
                self.ask(base)
                self.assertFalse(KEY in repr(sd.details(base, MODEL)), 'the key is in the details')
                self.assertFalse(KEY in repr(sd._kept), 'the key is kept')
            for key in (KEY + '\n', KEY + '\nx', KEY + ' x', KEY + '字'):
                # an earlier version stored what no header holds; `credentials` cleans it or drops it
                server, base = self.serve()
                self.store_as_it_is(base, key)
                self.ask(base, None)
                sent = [headers.get('Authorization') for headers in self.asked(server)]
                self.assertTrue(sent == (['Bearer ' + KEY] if key.strip() == KEY else [None]), 'another key')
            _, base = self.serve()
            with mock.patch.object(sd, '_fetch', broken):
                self.ask(base)
        # no assertNotIn: its message would print the text with the key
        self.assertTrue('(RuntimeError)' in said.getvalue(), 'the control: the fault is told')
        self.assertTrue('send_request_headers' in said.getvalue(), "the control: the library's log is read")
        self.assertFalse(KEY in said.getvalue(), 'the key is in a log or a traceback')

    def test_an_answer_holds_for_the_key_that_got_it(self):
        server, base = self.serve()
        self.ask(base)
        self.assertEqual(sd.details(base, MODEL), BARE)
        credentials.store(base, OTHER_KEY)
        self.assertEqual(sd.details(base, MODEL), md.unknown(MODEL))
        sd.prefetch(base)
        self.join()
        self.assertEqual([h['Authorization'] for h in self.asked(server)],
                         ['Bearer ' + KEY, 'Bearer ' + OTHER_KEY])
        self.assertEqual(sd.details(base, MODEL), md.unknown(MODEL))    # refused with 401


class Faults(Case):
    def test_every_other_answer_says_nothing(self):
        right = json.dumps({'model_details': [fake_bare_backend.DETAILS]}).encode()
        for name, answer in {
                'no such route': (404, (), right), 'refused': (401, (), right),
                'broken': (500, (), right), 'not JSON': (200, (), b'<html>'),
                'not an object': (200, (), b'[1]'), 'not UTF-8': (200, (), b'\xff\xfe\x00'),
                'deep': (200, (), b'[' * 200_000), 'too large': (200, (), b' ' * sd.LARGEST + right),
        }.items():
            with self.subTest(name):
                server, base = self.serve(answers={ROUTE: answer})
                self.ask(base)
                self.assertEqual(len(self.asked(server)), 1)
                self.assertEqual(sd.details(base, MODEL), md.unknown(MODEL))

    def test_an_answer_that_is_packed_is_not_unpacked(self):
        """The limit counts bytes that were received: a packed answer of 50 kB can hold 50 MB."""
        right = json.dumps({'model_details': [fake_bare_backend.DETAILS]}).encode()
        large = b' ' * 50_000_000 + right
        for name, encoding, body in (
                ('small', 'gzip', gzip.compress(right)),
                ('small, twice', 'gzip, gzip', gzip.compress(gzip.compress(right))),
                ('large', 'gzip', gzip.compress(large)),
                ('large, twice', 'gzip, gzip', gzip.compress(gzip.compress(large))),
                ('large, not told', None, gzip.compress(large))):
            self.assertLess(len(body), sd.LARGEST, 'the limit itself does not catch it')
            with self.subTest(name):
                headers = [('Content-Encoding', encoding)] if encoding else []
                server, base = self.serve(answers={ROUTE: (200, headers, body)})
                tracemalloc.start()
                try:
                    self.ask(base)
                    peak = tracemalloc.get_traced_memory()[1]
                finally:
                    tracemalloc.stop()
                self.assertEqual(self.asked(server)[0]['Accept-Encoding'], 'identity')
                self.assertEqual(sd.details(base, MODEL), md.unknown(MODEL))
                self.assertLess(peak, 10_000_000, 'it was unpacked')

    def test_control_an_answer_that_says_it_is_not_packed(self):
        right = json.dumps({'model_details': [fake_bare_backend.DETAILS]}).encode()
        _, base = self.serve(answers={ROUTE: (200, [('Content-Encoding', 'Identity')], right)})
        self.ask(base)
        self.assertEqual(sd.details(base, MODEL), BARE)

    def test_a_server_that_is_gone(self):
        base = 'http://127.0.0.1:9/v1'
        sv.record(base, {'status': 'ok', 'version': '0.4.1'})
        self.ask(base)
        self.assertEqual(sd.details(base, MODEL), md.unknown(MODEL))

    def test_a_fault_of_the_moment_is_asked_again_later_and_a_refusal_is_not(self):
        for status, again in ((500, 2), (503, 2), (404, 1), (401, 1)):
            with self.subTest(status):
                server, base = self.serve(answers={ROUTE: (status, (), b'{}')})
                now = [1000.0]
                with mock.patch.object(sd, '_clock', lambda now=now: now[0]):
                    self.ask(base)
                    now[0] += sd.RETRY_AFTER_S - 1
                    self.ask(base, None)
                    self.assertEqual(len(self.asked(server)), 1, 'not at once')
                    now[0] += 2
                    self.ask(base, None)
                self.assertEqual(len(self.asked(server)), again)

    def test_an_answer_that_never_ends_is_given_up(self):
        def drip(self_, method, url, **kwargs):
            @contextlib.contextmanager
            def answer():
                yield httpx.Response(200, stream=Endless(clock))
            return answer()

        class Endless(httpx.SyncByteStream):
            def __init__(self, clock):
                self.clock = clock

            def __iter__(self):
                while True:
                    self.clock[0] += 1.0
                    yield b' '
        clock = [0.0]
        base = 'http://127.0.0.1:9/v1'
        sv.record(base, {'status': 'ok', 'version': '0.4.1'})
        with mock.patch.object(httpx.Client, 'stream', drip), \
                mock.patch.object(bounded_http, '_clock', lambda: clock[0]):
            self.ask(base)
        self.assertLess(clock[0], sd.WHOLE_S + 3)
        self.assertEqual(sd.details(base, MODEL), md.unknown(MODEL))


class NobodyWaits(Case):
    def test_who_reads_or_starts_it_goes_on_while_the_server_hangs(self):
        server, base = self.serve()
        credentials.store(base, KEY)
        inside, go_on = threading.Event(), threading.Event()
        self.addCleanup(go_on.set)
        real = sd._fetch

        def hanging(*args, **kwargs):
            inside.set()
            go_on.wait(30)
            return real(*args, **kwargs)
        with mock.patch.object(sd, '_fetch', hanging):
            done = threading.Event()

            def use():
                sd.prefetch(base)
                inside.wait(30)
                sd.prefetch(base)
                self.assertEqual(sd.details(base, MODEL), md.unknown(MODEL))
                self.assertFalse(sv.in_flight(base), '/health is answered: the settings page goes on')
                done.set()
            thread = threading.Thread(target=use, daemon=True)
            thread.start()
            assert_within(self, done.is_set, 'the caller goes on', pump=sleep_pump)
            thread.join(30)
            go_on.set()
            self.join()
        self.assertEqual(len(self.asked(server)), 1)
        self.assertEqual(sd.details(base, MODEL), BARE)

    def test_reading_asks_nothing(self):
        server, base = self.serve()
        credentials.store(base, KEY)
        self.assertEqual(sd.details(base, MODEL), md.unknown(MODEL))
        self.join()
        self.assertEqual(server.seen, [])


if __name__ == '__main__':
    unittest.main()
