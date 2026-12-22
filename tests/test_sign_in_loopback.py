# Copyright 2026 Iblis Lin <iblis@apache.org>
# SPDX-License-Identifier: Apache-2.0
"""
The loopback listener of the app sign-in (#48, RFC 8252): a one-shot HTTP server on
127.0.0.1:<port chosen by the OS> that receives the browser's redirect
`/callback?code=...&state=...` and hands the one-time authorization code to the sign-in client.

What the tests pin, each one a security property of the design (docs/superpowers/specs/
2026-12-11-app-sign-in-design.md, 〈端到端流程〉 and 〈安全審查要點〉):

* it binds 127.0.0.1 only (not 0.0.0.0): a connection to the machine's other address is refused;
* a request with the wrong `state` is answered 400 and the listener KEEPS listening, so another
  program on the machine cannot end the sign-in by sending one fake request;
* the code is accepted once, then the port is closed; a timeout or cancel closes it too;
* nothing of the request line (it carries the authorization code) reaches stderr. The frozen
  app's stderr is whisperwriter.log, and http.server's default log_message writes there.

Codes and states in the tests are sentinel strings.

Run: QT_QPA_PLATFORM=offscreen ~/venv/whisper-nib-314/bin/python -m unittest tests.test_sign_in_loopback -v
"""
import os
import sys
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import sandboxed  # noqa: E402,F401
import contextlib
import http.client
import io
import os
import socket
import sys
import threading
import time
import unittest

REPO = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(REPO, 'src'))
sys.path.insert(0, os.path.join(REPO, 'tests'))
os.environ.setdefault('QT_QPA_PLATFORM', 'offscreen')

from i18n_support import zh_tw_module  # noqa: E402
zh_tw_module(globals())   # the page the browser shows is in the interface language

from whisperwriter import sign_in_loopback as loopback  # noqa: E402

STATE = 'state-SENTINEL-0123456789abcdef'
CODE = 'code-SENTINEL-do-not-log-9876543210'
DONE_TEXT = '登入完成，可以關閉這個分頁。'


def get(listener, target, method='GET'):
    """(status, headers, body) of one request to the listener, over a real socket."""
    port = int(listener.redirect_uri.split(':')[2].split('/')[0])
    connection = http.client.HTTPConnection('127.0.0.1', port, timeout=5)
    try:
        connection.request(method, target)
        response = connection.getresponse()
        return response.status, dict(response.getheaders()), response.read().decode('utf-8')
    finally:
        connection.close()


def port_of(listener):
    return int(listener.redirect_uri.split(':')[2].split('/')[0])


def refuses(host, port):
    with socket.socket() as sock:
        sock.settimeout(2)
        return sock.connect_ex((host, port)) != 0


class ListenerCase(unittest.TestCase):
    def listener(self, **kwargs):
        made = loopback.Listener(STATE, **kwargs)
        self.addCleanup(made.close)
        return made

    def wait_in_thread(self, listener):
        box = {}
        thread = threading.Thread(target=lambda: box.update(result=listener.wait()), daemon=True)
        thread.start()
        self.addCleanup(thread.join, 5)
        self.addCleanup(listener.cancel)       # runs first: a wait that never ended ends now
        return box, thread


class BindingTest(ListenerCase):
    def test_it_binds_127_0_0_1_on_a_port_the_os_chose(self):
        listener = self.listener()
        self.assertEqual(listener.address, ('127.0.0.1', port_of(listener)))
        self.assertGreaterEqual(port_of(listener), 1024)
        self.assertEqual(listener.redirect_uri, f'http://127.0.0.1:{port_of(listener)}/callback')

    def test_the_machines_other_address_does_not_reach_it(self):
        with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as probe:
            try:
                probe.connect(('192.0.2.1', 9))          # UDP: picks the outgoing address, sends nothing
                other = probe.getsockname()[0]
            except OSError:
                other = None
        if not other or other.startswith('127.'):
            self.skipTest('this machine has no non-loopback IPv4 address')
        listener = self.listener()
        self.assertTrue(refuses(other, port_of(listener)),
                        f'{other}:{port_of(listener)} accepted a connection')
        self.assertFalse(refuses('127.0.0.1', port_of(listener)))      # control: loopback does

    def test_two_listeners_get_two_ports(self):
        self.assertNotEqual(port_of(self.listener()), port_of(self.listener()))


class CallbackTest(ListenerCase):
    def test_the_right_state_returns_the_code_and_shows_a_finished_page(self):
        listener = self.listener()
        box, thread = self.wait_in_thread(listener)
        status, headers, body = get(listener, f'/callback?code={CODE}&state={STATE}')
        thread.join(5)
        self.assertEqual(status, 200)
        self.assertIn(DONE_TEXT, body)
        self.assertEqual(box['result'], loopback.Result(CODE, None))
        self.assertTrue(headers['Content-Type'].startswith('text/html'))

    def test_the_page_loads_nothing_and_is_not_cached_or_leaked_by_referrer(self):
        listener = self.listener()
        self.wait_in_thread(listener)
        _status, headers, body = get(listener, f'/callback?code={CODE}&state={STATE}')
        for outside in ('http://', 'https://', '<script', '<link', '<img', 'src='):
            self.assertNotIn(outside, body)
        self.assertEqual(headers['Cache-Control'], 'no-store')
        self.assertEqual(headers['Referrer-Policy'], 'no-referrer')
        self.assertIn("default-src 'none'", headers['Content-Security-Policy'])

    def test_the_port_is_closed_once_the_code_was_taken(self):
        listener = self.listener()
        box, thread = self.wait_in_thread(listener)
        get(listener, f'/callback?code={CODE}&state={STATE}')
        thread.join(5)
        self.assertTrue(refuses('127.0.0.1', port_of(listener)))

    def test_a_wrong_state_is_a_400_and_the_listener_keeps_listening(self):
        listener = self.listener()
        box, thread = self.wait_in_thread(listener)
        status, _h, body = get(listener, f'/callback?code={CODE}&state=somebody-elses-state')
        self.assertEqual(status, 400)
        self.assertNotIn(CODE, body)
        self.assertTrue(thread.is_alive())
        self.assertEqual(get(listener, f'/callback?code={CODE}')[0], 400)          # no state at all
        self.assertEqual(get(listener, '/callback')[0], 400)
        status, _h, _b = get(listener, f'/callback?code={CODE}&state={STATE}')
        thread.join(5)
        self.assertEqual(status, 200)
        self.assertEqual(box['result'].code, CODE)

    def test_the_state_is_compared_in_constant_time(self):
        import hmac
        calls = []
        real = hmac.compare_digest

        def spy(a, b):
            calls.append((a, b))
            return real(a, b)

        listener = self.listener()
        self.wait_in_thread(listener)
        with unittest_mock_patch(loopback.hmac, 'compare_digest', spy):
            get(listener, f'/callback?code={CODE}&state={STATE}')
        self.assertTrue(calls)

    def test_a_repeated_parameter_is_refused(self):
        listener = self.listener()
        box, thread = self.wait_in_thread(listener)
        self.assertEqual(get(listener, f'/callback?code=a&code=b&state={STATE}')[0], 400)
        self.assertTrue(thread.is_alive())

    def test_another_path_or_method_does_not_end_the_wait(self):
        listener = self.listener()
        box, thread = self.wait_in_thread(listener)
        self.assertEqual(get(listener, f'/other?code={CODE}&state={STATE}')[0], 404)
        self.assertEqual(get(listener, f'/callback/x?code={CODE}&state={STATE}')[0], 404)
        self.assertIn(get(listener, f'/callback?code={CODE}&state={STATE}', method='POST')[0], (404, 405))
        self.assertIn(get(listener, f'/callback?code={CODE}&state={STATE}', method='PUT')[0], (404, 405))
        self.assertTrue(thread.is_alive())
        self.assertEqual(get(listener, f'/callback?code={CODE}&state={STATE}')[0], 200)
        thread.join(5)
        self.assertEqual(box['result'].code, CODE)

    def test_the_server_denying_the_request_returns_the_error_word(self):
        listener = self.listener()
        box, thread = self.wait_in_thread(listener)
        status, _h, body = get(listener, f'/callback?error=access_denied&state={STATE}')
        thread.join(5)
        self.assertEqual(status, 200)
        self.assertEqual(box['result'], loopback.Result(None, 'access_denied'))
        self.assertNotIn('access_denied', body)

    def test_an_error_with_the_wrong_state_is_ignored_too(self):
        listener = self.listener()
        box, thread = self.wait_in_thread(listener)
        self.assertEqual(get(listener, '/callback?error=access_denied&state=nope')[0], 400)
        self.assertTrue(thread.is_alive())

    def test_an_error_word_is_reduced_to_a_known_shape(self):
        listener = self.listener()
        box, thread = self.wait_in_thread(listener)
        get(listener, f'/callback?error=%3Cscript%3Ealert(1)&state={STATE}')
        thread.join(5)
        self.assertEqual(box['result'], loopback.Result(None, 'error'))

    def test_a_code_that_is_too_long_is_refused(self):
        listener = self.listener()
        self.wait_in_thread(listener)
        self.assertEqual(get(listener, f'/callback?code={"x" * 2000}&state={STATE}')[0], 400)


class EndTest(ListenerCase):
    def test_the_timeout_ends_the_wait_and_frees_the_port(self):
        listener = self.listener(timeout_s=0.3)
        started = time.monotonic()
        result = listener.wait()
        self.assertEqual(result, loopback.Result(None, 'timeout'))
        self.assertLess(time.monotonic() - started, 3)
        self.assertTrue(refuses('127.0.0.1', port_of(listener)))

    def test_cancel_ends_the_wait_and_frees_the_port(self):
        listener = self.listener()
        box, thread = self.wait_in_thread(listener)
        listener.cancel()
        thread.join(5)
        self.assertFalse(thread.is_alive())
        self.assertEqual(box['result'], loopback.Result(None, 'cancelled'))
        self.assertTrue(refuses('127.0.0.1', port_of(listener)))

    def test_a_cancel_before_the_wait_still_ends_it(self):
        listener = self.listener()
        listener.cancel()
        self.assertEqual(listener.wait(), loopback.Result(None, 'cancelled'))

    def test_the_first_result_stands(self):
        listener = self.listener()
        box, thread = self.wait_in_thread(listener)
        get(listener, f'/callback?code={CODE}&state={STATE}')
        thread.join(5)
        listener.cancel()
        self.assertEqual(listener.wait().code, CODE)

    def test_close_is_idempotent(self):
        listener = self.listener()
        listener.close()
        listener.close()


class NothingIsLoggedTest(ListenerCase):
    """BaseHTTPRequestHandler.log_message writes the request line -- the query string, so the
    authorization code -- to stderr, and the frozen app's stderr is whisperwriter.log."""

    def test_a_callback_carrying_a_code_writes_nothing_to_stderr(self):
        captured = io.StringIO()
        with contextlib.redirect_stderr(captured):
            listener = self.listener()
            box, thread = self.wait_in_thread(listener)
            get(listener, f'/callback?code={CODE}&state={STATE}')
            thread.join(5)
            listener.close()
        self.assertNotIn(CODE, captured.getvalue())
        self.assertNotIn(STATE, captured.getvalue())
        self.assertEqual(captured.getvalue(), '')

    def test_refused_requests_write_nothing_either(self):
        captured = io.StringIO()
        with contextlib.redirect_stderr(captured):
            listener = self.listener()
            self.wait_in_thread(listener)
            get(listener, f'/callback?code={CODE}&state=wrong-{STATE}')
            get(listener, f'/nope?code={CODE}')
            get(listener, f'/callback?code={CODE}&state={STATE}', method='POST')
        self.assertEqual(captured.getvalue(), '')

    def test_an_exception_in_the_handler_prints_no_traceback(self):
        from unittest import mock
        captured = io.StringIO()
        with contextlib.redirect_stderr(captured), \
                mock.patch.object(loopback._Handler, 'do_GET',
                                  side_effect=RuntimeError(f'boom {CODE}')):
            listener = self.listener()
            self.wait_in_thread(listener)
            with contextlib.suppress(Exception):
                get(listener, f'/callback?code={CODE}&state={STATE}')
        self.assertEqual(captured.getvalue(), '')

    def test_the_handler_logs_nothing_through_the_logging_module_either(self):
        listener = self.listener()
        self.wait_in_thread(listener)
        with self.assertNoLogs(level='DEBUG'):
            get(listener, f'/callback?code={CODE}&state={STATE}')


def unittest_mock_patch(target, name, value):
    from unittest import mock
    return mock.patch.object(target, name, value)


if __name__ == '__main__':
    unittest.main()
