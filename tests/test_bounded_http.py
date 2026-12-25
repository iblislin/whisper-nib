# Copyright 2026 Iblis Lin <iblis@apache.org>
# SPDX-License-Identifier: Apache-2.0
"""
bounded_http.py (#395): the answer of a server that the user named is read up to a limit, and never unpacked.

The last class asks every reader of such an answer: a server that sends 50 MB, packed into a few hundred
bytes or as it is, must not fill the memory through any of them.

Run:  QT_QPA_PLATFORM=offscreen ~/venv/whisper-nib-314/bin/python -m unittest tests.test_bounded_http -v
"""
import os
import sys
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import sandboxed  # noqa: E402,F401
import gzip
import json
import threading
import tracemalloc
import unittest
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from types import SimpleNamespace
from unittest import mock

import httpx

REPO = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(REPO, 'src'))
os.environ.setdefault('QT_QPA_PLATFORM', 'offscreen')

import fake_keyring  # noqa: E402
from whisperwriter import api_watch  # noqa: E402
from whisperwriter import app_sign_in  # noqa: E402
from whisperwriter import bounded_http as bh  # noqa: E402
from whisperwriter import credentials  # noqa: E402
from whisperwriter import key_health  # noqa: E402
from whisperwriter import server_details  # noqa: E402
from whisperwriter import server_version  # noqa: E402

LARGE = 50_000_000
PEAK = 10_000_000


class Server:
    """Answers every request with one status, some headers and a body; counts the bytes it got rid of."""

    def __init__(self, status=200, headers=(), body=b'{}', path_bodies=None):
        self.seen, self.sent = [], 0
        fake = self

        class Handler(BaseHTTPRequestHandler):
            def log_message(self, *args):
                pass

            def answer(self):
                self.rfile.read(int(self.headers.get('Content-Length') or 0))
                fake.seen.append((self.command, self.path, dict(self.headers)))
                data, said = (path_bodies or {}).get(self.path, (body, headers))
                self.send_response(status)
                self.send_header('Content-Length', str(len(data)))
                for name, value in said:
                    self.send_header(name, value)
                self.end_headers()
                try:
                    for at in range(0, len(data), 65536):
                        self.wfile.write(data[at:at + 65536])
                        fake.sent += len(data[at:at + 65536])
                except OSError:         # the client has heard enough
                    pass
            do_GET = do_POST = answer

        self.server = ThreadingHTTPServer(('127.0.0.1', 0), Handler)
        self.server.daemon_threads = True
        self.url = f'http://127.0.0.1:{self.server.server_address[1]}'
        self.thread = threading.Thread(target=self.server.serve_forever, daemon=True)

    def __enter__(self):
        self.thread.start()
        return self

    def __exit__(self, *exc):
        self.server.shutdown()
        self.server.server_close()
        self.thread.join()


class Reading(unittest.TestCase):
    def read(self, limit=100, whole_s=30, method='GET', **server):
        with Server(**server) as there, httpx.Client(timeout=10, trust_env=False) as http:
            got = bh.request(http, method, there.url + '/x', limit=limit, whole_s=whole_s,
                             headers={'X-Ours': '1'})
            return got, there

    def test_a_body_up_to_the_limit(self):
        for size in (0, 1, 100):
            got, there = self.read(body=b'x' * size)
            self.assertEqual((got.status, got.data, got.refused), (200, b'x' * size, None))
        self.assertEqual(there.seen[0][2]['Accept-Encoding'], 'identity')
        self.assertEqual(there.seen[0][2]['X-Ours'], '1')

    def test_one_byte_more_is_refused(self):
        got, _ = self.read(body=b'x' * 101)
        self.assertEqual((got.status, got.data, got.refused), (200, None, bh.TOO_LARGE))

    def test_a_large_one_is_not_read_to_its_end(self):
        got, there = self.read(body=b'x' * LARGE)
        self.assertEqual(got.refused, bh.TOO_LARGE)
        self.assertLess(there.sent, LARGE // 2)

    def test_a_packed_one_is_refused(self):
        for encoding in ('gzip', 'gzip, gzip', 'br', 'identity, gzip'):
            got, _ = self.read(body=gzip.compress(b'x'), headers=[('Content-Encoding', encoding)])
            self.assertEqual((got.data, got.refused), (None, bh.PACKED), encoding)
        got, _ = self.read(body=b'x', headers=[('Content-Encoding', 'Identity')])
        self.assertEqual(got.data, b'x')

    def test_only_a_200_is_read(self):
        for status in (302, 401, 404, 500):
            got, _ = self.read(status=status, body=b'x', headers=[('Location', '/y'), ('X-Theirs', '2')])
            self.assertEqual((got.status, got.data, got.refused), (status, None, None))
            self.assertEqual(got.headers['x-theirs'], '2')

    def test_no_redirect_is_followed_whatever_the_client_does(self):
        with Server(status=302, headers=[('Location', '/y')]) as there, \
                httpx.Client(follow_redirects=True, trust_env=False) as http:
            self.assertEqual(bh.request(http, 'GET', there.url + '/x', limit=9, whole_s=9).status, 302)
            self.assertEqual(len(there.seen), 1)

    def test_one_that_comes_too_slowly_is_refused(self):
        clock = [0.0]

        class Drip(httpx.SyncByteStream):
            def __iter__(self):
                while True:
                    clock[0] += 1
                    yield b'x'
        transport = httpx.MockTransport(lambda request: httpx.Response(200, stream=Drip()))
        with mock.patch.object(bh, '_clock', lambda: clock[0]), httpx.Client(transport=transport) as http:
            got = bh.request(http, 'GET', 'http://x/', limit=1000, whole_s=5)
        self.assertEqual((got.data, got.refused), (None, bh.TOO_SLOW))
        self.assertLess(clock[0], 8)

    def test_json(self):
        for data, want in ((b'{"a": 1}', {'a': 1}), (b'[1]', [1]), (b'<html>', None), (b'', None),
                           (b'\xff\xfe\x00', None), (b'[' * 200_000, None), (None, None)):
            self.assertEqual(bh.Reply(200, httpx.Headers(), data, None).json(), want)


class NobodyFillsTheMemory(unittest.TestCase):
    """Every reader of a server's answer. A new one is added to READERS."""

    def setUp(self):
        fake_keyring.install(self)
        for module in (server_details, server_version, api_watch, key_health):
            module.reset()
            self.addCleanup(module.reset)
        for name in ('mark_invalid', 'is_invalid'):
            patch = mock.patch.object(app_sign_in, name, lambda *a: False)
            patch.start()
            self.addCleanup(patch.stop)

    def health(self, url):
        return server_version._fetch(url + '/health', 30)

    def ping(self, url):
        return api_watch._ask(url + '/health')

    def details(self, url):
        return server_details._fetch(httpx.URL(url + '/v1/capabilities'), 'k')

    def check_key(self, url):
        credentials.store(url + '/v1', 'k')
        with mock.patch.object(server_version, 'probe', lambda *a, **k: {}):
            return key_health.check_unauthorized(url + '/v1')

    def revoke(self, url):
        with app_sign_in.make_client(url) as http:
            return app_sign_in._revoke(url, 'k', http)

    def token(self, url):
        listener = SimpleNamespace(wait=lambda: SimpleNamespace(error=None, code='c'), redirect_uri='http://x/')
        attempt = SimpleNamespace(listener=listener, accounts_url=url, verifier='v', base_url=url + '/v1',
                                  device_name='d')
        with self.assertRaises(app_sign_in.SignInFailed) as caught:
            app_sign_in.finish(attempt)
        return caught.exception.reason

    READERS = {'health': None, 'ping': api_watch.OTHER, 'details': (200, None), 'check_key': False,
               'revoke': True, 'token': 'bad_reply'}

    def test_none_of_them(self):
        right = json.dumps({'status': 'ok', 'version': '0.4.1', 'quick': True}).encode()
        large = b' ' * LARGE + right
        for how, body, headers in (
                ('packed twice', gzip.compress(gzip.compress(large)), [('Content-Encoding', 'gzip, gzip')]),
                ('as it is', large, [])):
            with Server(body=body, headers=headers) as server:
                for name, want in self.READERS.items():
                    with self.subTest(how=how, reader=name):
                        before = len(server.seen)
                        tracemalloc.start()
                        try:
                            got = getattr(self, name)(server.url)
                            peak = tracemalloc.get_traced_memory()[1]
                        finally:
                            tracemalloc.stop()
                        self.assertGreater(len(server.seen), before, 'the control: it asked')
                        self.assertEqual(got, want)
                        self.assertLess(peak, PEAK)

    def test_control_a_small_answer_is_read(self):
        with Server(body=b'{"status": "ok", "version": "0.4.1", "quick": true}') as server:
            self.assertEqual(self.health(server.url)['version'], '0.4.1')
            self.assertEqual(self.ping(server.url), api_watch.QUICK)
            self.assertEqual(self.details(server.url)[1]['version'], '0.4.1')


if __name__ == '__main__':
    unittest.main()
