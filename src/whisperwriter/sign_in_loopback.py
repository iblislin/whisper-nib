# Copyright 2026 Iblis Lin <iblis@apache.org>
# SPDX-License-Identifier: Apache-2.0
"""
The loopback listener of the app sign-in (#48, RFC 8252 section 7.3).

The browser finishes the sign-in at the account service and is redirected to
`http://127.0.0.1:<port>/callback?code=<one-time code>&state=<state>`; this is what listens there.
It lives for one sign-in:

* it binds **127.0.0.1 only**, on a port the OS picks (so the Windows Defender Firewall never asks
  anything, and the redirect URI carries the IP literal, never `localhost`, which may resolve to
  ::1);
* it answers `GET /callback` and nothing else; a request whose `state` is not the one this
  sign-in made (compared in constant time) gets a 400 and the listener **keeps listening**, so
  another program on the machine cannot end the sign-in by sending one fake request;
* the first request with the right state ends it: `wait()` returns the code (or the error word
  the service sent), and the port is closed. A timeout (300 s) or `cancel()` ends it too;
* **nothing is logged.** http.server's default `log_message` writes the request line, query
  string included, to stderr, and the frozen app's stderr is whisperwriter.log: the
  authorization code would be written to disk. The handler overrides it, and the server's
  `handle_error` (which prints a traceback to stderr), to do nothing.

`wait()` blocks, so a caller runs it on a worker thread. The code is a one-time, 60 s credential
that is worth nothing without the PKCE verifier the app never sends over this channel; the page
the browser shows says only that the sign-in is done.
"""
import hmac
import http.server
import threading
import time
from collections import namedtuple
from urllib.parse import parse_qs, urlsplit

from whisperwriter.i18n import QT_TRANSLATE_NOOP, translate

HOST = '127.0.0.1'
CALLBACK_PATH = '/callback'
TIMEOUT_S = 300
MAX_VALUE_LENGTH = 512          # a code is 43 characters; anything longer is not one
MAX_ERROR_LENGTH = 40

# code: the one-time authorization code (success); error: a short word ('access_denied',
# 'timeout', 'cancelled', 'error') when there is no code
Result = namedtuple('Result', 'code error')

DONE_PAGE_TITLE = QT_TRANSLATE_NOOP('sign_in', 'WhisperNib sign-in')
DONE_PAGE_TEXT = QT_TRANSLATE_NOOP('sign_in', 'Sign-in complete. You can close this tab.')
REFUSED_TEXT = 'Bad request'
PAGE = ('<!DOCTYPE html><html lang="{lang}"><head><meta charset="utf-8">'
        '<title>{title}</title></head><body><p>{text}</p></body></html>')


def _error_word(value):
    """The service's `error` value as one of a short, plain shape; anything else is 'error'."""
    if value and len(value) <= MAX_ERROR_LENGTH and all(c.islower() or c == '_' for c in value):
        return value
    return 'error'


class _Handler(http.server.BaseHTTPRequestHandler):
    server_version = 'WhisperNib'
    sys_version = ''

    def log_message(self, format, *args):    # noqa: A002 -- the name http.server calls
        """Silence. The default writes the request line, with the authorization code in its query
        string, to stderr, which the frozen app keeps in whisperwriter.log. log_request and
        log_error both come here."""

    def _send(self, status, body, content_type='text/html; charset=utf-8'):
        data = body.encode('utf-8')
        self.send_response(status)
        self.send_header('Content-Type', content_type)
        self.send_header('Content-Length', str(len(data)))
        self.send_header('Cache-Control', 'no-store')
        self.send_header('Referrer-Policy', 'no-referrer')
        self.send_header('Content-Security-Policy', "default-src 'none'")
        self.send_header('Connection', 'close')
        self.end_headers()
        self.wfile.write(data)

    def do_GET(self):
        parts = urlsplit(self.path)
        if parts.path != CALLBACK_PATH:
            self._send(404, REFUSED_TEXT, 'text/plain; charset=utf-8')
            return
        query = parse_qs(parts.query, keep_blank_values=True)
        if any(len(values) != 1 for values in query.values()):
            self._send(400, REFUSED_TEXT, 'text/plain; charset=utf-8')
            return
        values = {name: v[0] for name, v in query.items()}
        state = values.get('state', '')
        if not state or not hmac.compare_digest(state.encode('utf-8'),
                                                self.server.expected_state.encode('utf-8')):
            self._send(400, REFUSED_TEXT, 'text/plain; charset=utf-8')
            return
        code, error = values.get('code'), values.get('error')
        if error is not None:
            result = Result(None, _error_word(error))
        elif code and len(code) <= MAX_VALUE_LENGTH:
            result = Result(code, None)
        else:
            self._send(400, REFUSED_TEXT, 'text/plain; charset=utf-8')
            return
        self._send(200, self.server.done_page())
        self.server.listener.finish(result)

    def _not_allowed(self):
        self._send(405, REFUSED_TEXT, 'text/plain; charset=utf-8')

    do_POST = do_PUT = do_DELETE = do_PATCH = do_HEAD = do_OPTIONS = _not_allowed


class _Server(http.server.ThreadingHTTPServer):
    daemon_threads = True

    def __init__(self, listener, expected_state):
        super().__init__((HOST, 0), _Handler)
        self.listener = listener
        self.expected_state = expected_state

    def handle_error(self, request, client_address):
        """The default prints a traceback (and the client address) to stderr: nothing here is
        worth a line in the log, and a stray exception must not be the way a code escapes."""

    def done_page(self):
        from whisperwriter import i18n
        return PAGE.format(lang='zh-TW' if i18n.current_language() == 'zh_TW' else 'en',
                           title=translate('sign_in', DONE_PAGE_TITLE),
                           text=translate('sign_in', DONE_PAGE_TEXT))


class Listener:
    """One sign-in's callback listener. Binding happens in the constructor, so `redirect_uri`
    is known before the browser is opened; `close()` (or the end of `wait()`) frees the port."""

    def __init__(self, expected_state, timeout_s=TIMEOUT_S):
        if not expected_state:
            raise ValueError('a state is required')
        self._lock = threading.Lock()
        self._done = threading.Event()
        self._result = None
        self._deadline = time.monotonic() + timeout_s
        self._closed = False
        self._server = _Server(self, expected_state)
        self.address = self._server.server_address[:2]
        self.redirect_uri = f'http://{HOST}:{self.address[1]}{CALLBACK_PATH}'
        self._thread = threading.Thread(target=self._server.serve_forever, kwargs={'poll_interval': 0.1},
                                        name='sign-in-loopback', daemon=True)
        self._thread.start()

    def finish(self, result):
        """Record the first result; later ones are ignored."""
        with self._lock:
            if self._result is None:
                self._result = result
        self._done.set()

    def cancel(self):
        self.finish(Result(None, 'cancelled'))

    def wait(self):
        """Block until a request with the right state, cancel() or the timeout; then close the
        port and return the Result."""
        self._done.wait(max(0.0, self._deadline - time.monotonic()))
        self.finish(Result(None, 'timeout'))      # a no-op when something finished first
        self.close()
        return self._result

    def close(self):
        with self._lock:
            if self._closed:
                return
            self._closed = True
        self._server.shutdown()
        self._server.server_close()
        self._thread.join(5)
