# Copyright 2026 Iblis Lin <iblis@apache.org>
# SPDX-License-Identifier: Apache-2.0
"""
Test support for the CT2 model catalogue (#54): a Hugging Face stand-in on 127.0.0.1 that serves
`/<repo>/resolve/<revision>/<file>`, and a way to make a stock model out of a few bytes. Nothing
real is ever downloaded and every folder is a temporary one.
"""
import hashlib
import http.server
import threading

from whisperwriter import ct2_models


def make_spec(key, files, repo=None, revision='a' * 40):
    """A stock Ct2Spec whose files are `files` ({name: bytes})."""
    return ct2_models.Ct2Spec(
        key, key, ct2_models.OPENAI, 'hf', repo or f'test/{key}', revision,
        tuple(ct2_models.Ct2File(name, len(data), hashlib.sha256(data).hexdigest())
              for name, data in files.items()),
        False)


class FakeHuggingFace:
    """Serves {url path: bytes}; `slow` makes a body come in small chunks with a pause, so a
    cancel has something to interrupt; `gate` (a threading.Event) holds every body after its
    first chunk until the test sets it, so a test that needs a download in flight does not
    depend on how fast the machine is; `requests` lists what was asked for."""

    def __init__(self):
        self.files = {}
        self.requests = []
        self.slow = False
        self.gate = None
        self.status = {}            # url path -> an HTTP status to answer instead
        outer = self

        class Handler(http.server.BaseHTTPRequestHandler):
            def log_message(self, *args):
                pass

            def do_GET(self):
                outer.requests.append(self.path)
                if self.path in outer.status:
                    self.send_error(outer.status[self.path])
                    return
                body = outer.files.get(self.path)
                if body is None:
                    self.send_error(404)
                    return
                self.send_response(200)
                self.send_header('Content-Length', str(len(body)))
                self.end_headers()
                step = 2048 if outer.slow or outer.gate is not None else len(body) or 1
                for i in range(0, len(body), step):
                    try:
                        self.wfile.write(body[i:i + step])
                        self.wfile.flush()
                    except OSError:
                        return
                    if i == 0 and outer.gate is not None:
                        outer.gate.wait(30)             # a limit only so a broken test ends
                    if outer.slow:
                        threading.Event().wait(0.04)       # a loaded machine must still see it

        self.server = http.server.ThreadingHTTPServer(('127.0.0.1', 0), Handler)
        self.base = f'http://127.0.0.1:{self.server.server_address[1]}'
        threading.Thread(target=self.server.serve_forever, daemon=True).start()

    def serve(self, spec, files):
        for name, data in files.items():
            self.files[f'/{spec.repo}/resolve/{spec.revision}/{name}'] = data

    def close(self):
        if self.gate is not None:
            self.gate.set()
        self.server.shutdown()
        self.server.server_close()
