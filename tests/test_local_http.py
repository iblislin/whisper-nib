# Copyright 2026 Iblis Lin <iblis@apache.org>
# SPDX-License-Identifier: Apache-2.0
"""
#157: a request to this computer never goes through a proxy, whatever HTTP_PROXY / HTTPS_PROXY
say; a request to any other host keeps using it.

A real HTTP server listens on 127.0.0.1 and the proxy variables point at a port where nothing
listens, so a request that took the proxy fails. The positive controls show that the plain
urllib / httpx calls the program used before DO fail in that environment, so the tests that pass
prove the proxy was bypassed, not that the environment was ignored by accident.

Run: QT_QPA_PLATFORM=offscreen ~/venv/whisper-nib-314/bin/python -m unittest tests.test_local_http -v
"""
import os
import sys
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import sandboxed  # noqa: E402,F401
import http.server
import json
import socket
import threading
import unittest
import urllib.error
import urllib.request
from unittest import mock

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), '..', 'src'))

import httpx  # noqa: E402

from whispernib import app_sign_in  # noqa: E402
from whispernib import local_http  # noqa: E402
from whispernib import own_server  # noqa: E402
from whispernib import server_version  # noqa: E402
from whispernib import transcription  # noqa: E402
from whispernib import whispercpp_backend  # noqa: E402


class _Health(http.server.BaseHTTPRequestHandler):
    def do_GET(self):
        body = json.dumps({'status': 'ok'}).encode()
        self.send_response(200)
        self.send_header('Content-Type', 'application/json')
        self.send_header('Content-Length', str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def log_message(self, *args):
        pass


def _dead_port():
    with socket.socket() as s:
        s.bind(('127.0.0.1', 0))
        return s.getsockname()[1]


class LocalRequestsBypassTheProxy(unittest.TestCase):
    def setUp(self):
        self.server = http.server.ThreadingHTTPServer(('127.0.0.1', 0), _Health)
        thread = threading.Thread(target=self.server.serve_forever, daemon=True)
        thread.start()

        def stop():
            self.server.shutdown()
            self.server.server_close()
            thread.join(5)
        self.addCleanup(stop)
        self.url = f'http://127.0.0.1:{self.server.server_address[1]}/health'
        proxy = f'http://127.0.0.1:{_dead_port()}'
        env = {name: proxy for name in ('HTTP_PROXY', 'HTTPS_PROXY', 'ALL_PROXY',
                                         'http_proxy', 'https_proxy', 'all_proxy')}
        patcher = mock.patch.dict(os.environ, env)
        patcher.start()
        self.addCleanup(patcher.stop)
        for name in ('NO_PROXY', 'no_proxy'):
            os.environ.pop(name, None)

    # --- positive controls: the environment really does break a proxied request -----------------

    def test_control_plain_urlopen_takes_the_proxy_and_fails(self):
        with self.assertRaises((urllib.error.URLError, OSError)):
            urllib.request.urlopen(self.url, timeout=5).close()

    def test_control_plain_httpx_takes_the_proxy_and_fails(self):
        with self.assertRaises(httpx.HTTPError):
            httpx.get(self.url, timeout=5)

    # --- the program's requests to this computer ------------------------------------------------

    def test_the_whisper_server_requests_go_direct(self):
        with local_http.urlopen_direct(self.url, timeout=5) as response:
            self.assertEqual(response.status, 200)
        # (it answers only to its own child, #425: here this process stands in for that)
        server = whispercpp_backend.WhisperCppServer({})
        server._own = own_server.OwnServer(mock.Mock(pid=os.getpid(), poll=lambda: None))
        with server._urlopen(self.url, timeout=5) as response:
            self.assertEqual(response.status, 200)

    def test_the_health_probe_goes_direct(self):
        self.assertEqual(server_version._fetch(self.url, 5), {'status': 'ok'})

    def test_the_sign_in_client_for_a_loopback_server_goes_direct(self):
        client = app_sign_in.make_client(self.url)
        self.addCleanup(client.close)
        self.assertEqual(client.get(self.url).status_code, 200)

    def test_the_api_client_for_a_server_on_this_computer_goes_direct(self):
        client = transcription._direct_http_client()
        self.addCleanup(client.close)
        self.assertEqual(client.get(self.url).status_code, 200)


class OtherHostsKeepTheProxy(unittest.TestCase):
    def test_which_hosts_are_this_computer(self):
        for url in ('http://127.0.0.1:8080/v1', 'http://127.1.2.3/', 'http://[::1]:9/',
                    'http://localhost:8000', 'http://LOCALHOST./', 'http://a.localhost/',
                    '127.0.0.1', '::1', 'localhost'):
            self.assertTrue(local_http.is_this_computer(url), url)
        for url in ('https://api.openai.com/v1', 'http://192.168.1.5:8000/v1', 'http://10.0.0.1/',
                    'http://localhost.example.com/', 'http://example.com', '', None, 'http://[bad'):
            self.assertFalse(local_http.is_this_computer(url), url)

    def test_a_client_for_another_host_still_reads_the_environment(self):
        client = app_sign_in.make_client('https://accounts.example.com')
        self.addCleanup(client.close)
        self.assertTrue(client.trust_env)
        client = app_sign_in.make_client('http://127.0.0.1:9000')
        self.addCleanup(client.close)
        self.assertFalse(client.trust_env)

    def test_the_api_client_is_replaced_only_for_this_computer(self):
        sentinel = object()
        with mock.patch.object(transcription, '_direct_http_client', lambda: sentinel):
            self.assertEqual(transcription._proxy_options('http://localhost:8000/v1'),
                             {'http_client': sentinel})
            self.assertEqual(transcription._proxy_options('https://whisper.example.com/v1'), {})
            self.assertEqual(transcription._proxy_options(None), {})

    def test_the_api_client_the_program_builds_skips_the_proxy_only_on_this_computer(self):
        local = transcription.OpenAI(api_key='x', base_url='http://127.0.0.1:9/v1')
        remote = transcription.OpenAI(api_key='x', base_url='https://whisper.example.com/v1')
        self.addCleanup(local.close)
        self.addCleanup(remote.close)
        self.assertFalse(local._client.trust_env)
        self.assertTrue(remote._client.trust_env)


if __name__ == '__main__':
    unittest.main()
