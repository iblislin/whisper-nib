# Copyright 2026 Iblis Lin <iblis@apache.org>
# SPDX-License-Identifier: Apache-2.0
"""
A backend that can do nothing special (#383): a server that speaks docs/api/openapi.yaml, whose model has no
punctuation, no word list, no prompt, no time stamps and no window. It stands in for a small model that is not
Whisper.

    with BareBackend() as server:
        server.url          'http://127.0.0.1:<port>', without /v1
        server.seen         [(method, path, headers)] of every request

It ignores every field and answers any sound with the same words. `details=False`: the same server without
GET /v1/capabilities, as one from before the route. `answers`: {path: (status, headers, bytes)} that stand in
for what a GET would get, for the tests of a server that does something wrong.
"""
import json
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

KEY = 'bare-key-for-tests'
MODEL = 'bare-model'
TEXT = 'and so my fellow americans ask not what your country can do for you'
VERSION = '0.6.0'
DETAILS = {'id': MODEL, 'languages': ['zh'], 'punctuation': False, 'word_list': False, 'prompt': False,
           'request_fields': [], 'window_s': False, 'timestamps': False, 'corrections': False}


class BareBackend:
    def __init__(self, details=True, answers=None, version=VERSION):
        self.seen = []
        self.answers = answers or {}
        self.gets = {
            '/health': {'status': 'ok', 'version': version, 'ready': True, 'quick': True,
                        'capabilities': []},
            '/v1/models': {'object': 'list', 'data': [{'id': MODEL, 'object': 'model'}]},
        }
        if details:
            self.gets['/v1/capabilities'] = {'version': version, 'transcription_models': [MODEL],
                                             'model_details': [DETAILS]}
        fake = self

        class Handler(BaseHTTPRequestHandler):
            def log_message(self, *args):
                pass

            def send(self, status, body, content_type='application/json', headers=()):
                data = body if isinstance(body, bytes) else json.dumps(body).encode('utf-8')
                self.send_response(status)
                self.send_header('Content-Type', content_type)
                self.send_header('Content-Length', str(len(data)))
                for name, value in headers:
                    self.send_header(name, value)
                self.end_headers()
                self.wfile.write(data)

            def refused(self, status, kind, message):
                self.send(status, {'error': {'message': message, 'type': kind}})

            def allowed(self):
                if self.path == '/health' or self.headers.get('Authorization') == 'Bearer ' + KEY:
                    return True
                self.refused(401, 'authentication_error', 'invalid api key')
                return False

            def do_GET(self):
                fake.seen.append(('GET', self.path, dict(self.headers)))
                if self.path in fake.answers:
                    status, headers, body = fake.answers[self.path]
                    self.send(status, body, headers=headers)
                elif self.path not in fake.gets:
                    self.refused(404, 'invalid_request_error', 'not found')
                elif self.allowed():
                    self.send(200, fake.gets[self.path])

            def do_POST(self):
                body = self.rfile.read(int(self.headers['Content-Length']))
                fake.seen.append(('POST', self.path, dict(self.headers)))
                if self.path != '/v1/audio/transcriptions':
                    self.refused(404, 'invalid_request_error', 'not found')
                elif self.allowed():
                    if b'name="response_format"\r\n\r\ntext\r\n' in body:
                        self.send(200, TEXT.encode(), 'text/plain; charset=utf-8')
                    else:
                        self.send(200, {'text': TEXT})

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
