# Copyright 2026 Iblis Lin <iblis@apache.org>
# SPDX-License-Identifier: Apache-2.0
"""
What of the environment may reach a server that is not OpenAI (#132).

`OPENAI_API_KEY` is sent to api.openai.com only. The openai library also reads
`OPENAI_ORG_ID`, `OPENAI_PROJECT_ID`, `OPENAI_CUSTOM_HEADERS`, `OPENAI_ADMIN_KEY` and
`OPENAI_WEBHOOK_SECRET` when it is not given them; a local HTTP server records what a real
`transcribe_api` call puts on the wire, so these tests look at the request itself and not at a
mock's keyword arguments.

* `server_version.is_openai` decides by the parsed host and https, and never calls a look-alike
  OpenAI (a substring test did);
* the control: a client built the library's own way, with the same environment, does leak the
  organisation, the project and a custom header, so the recording server can see a leak.

Run: QT_QPA_PLATFORM=offscreen ~/venv/whisper-nib-314/bin/python -m unittest tests.test_env_key_scope -v
"""
import os
import sys
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import sandboxed  # noqa: E402,F401
import http.server
import json
import threading
import unittest
from unittest import mock

import numpy as np
import openai

REPO = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(REPO, 'src'))
sys.path.insert(0, os.path.join(REPO, 'tests'))
os.environ.setdefault('QT_QPA_PLATFORM', 'offscreen')

import fake_keyring  # noqa: E402
from whisperwriter import credentials  # noqa: E402
from whisperwriter import error_log  # noqa: E402
from whisperwriter import server_version  # noqa: E402
from whisperwriter import transcription as tr  # noqa: E402
from whisperwriter.utils import ConfigManager  # noqa: E402

AUDIO = np.zeros(1600, dtype=np.int16)

# Every variable the openai library reads, each with a value no header may ever carry.
LEAKS = {
    'OPENAI_API_KEY': 'SENTINEL-env-key-1',
    'OPENAI_ORG_ID': 'SENTINEL-env-org-2',
    'OPENAI_PROJECT_ID': 'SENTINEL-env-project-3',
    'OPENAI_CUSTOM_HEADERS': 'X-Env-Custom: SENTINEL-env-custom-4\n'
                             'Authorization: Bearer SENTINEL-env-auth-5\n'
                             'openai-organization:SENTINEL-env-org-6',
    'OPENAI_ADMIN_KEY': 'SENTINEL-env-admin-7',
    'OPENAI_WEBHOOK_SECRET': 'SENTINEL-env-webhook-8',
}
SENTINEL_PREFIX = 'SENTINEL-env-'


class Recorder(http.server.BaseHTTPRequestHandler):
    """Answers a transcription request and keeps its headers and body for the test."""
    protocol_version = 'HTTP/1.1'

    def do_POST(self):
        length = int(self.headers.get('Content-Length') or 0)
        body = self.rfile.read(length)
        pairs = list(self.headers.items())      # every line, so a repeated header is not hidden
        self.server.seen.append({'path': self.path, 'headers': dict(pairs), 'pairs': pairs,
                                 'body': body})
        status = getattr(self.server, 'status', 200)
        answer = json.dumps({'text': 'hello'} if status == 200 else
                            {'error': {'message': 'key needed', 'type': 'invalid_request_error'}}
                            ).encode()
        self.send_response(status)
        self.send_header('Content-Type', 'application/json')
        self.send_header('Content-Length', str(len(answer)))
        self.end_headers()
        self.wfile.write(answer)

    def log_message(self, *args):         # the test output stays clean
        pass


class Case(unittest.TestCase):
    def setUp(self):
        self.fake = fake_keyring.install(self)
        server_version.reset()
        self.addCleanup(server_version.reset)
        cm = ConfigManager()
        cm.schema = cm.load_config_schema()
        cm.config = cm.load_default_config()
        patch = mock.patch.object(ConfigManager, '_instance', cm)
        patch.start()
        self.addCleanup(patch.stop)
        env = mock.patch.dict(os.environ, LEAKS)
        env.start()
        self.addCleanup(env.stop)
        self.server = http.server.ThreadingHTTPServer(('127.0.0.1', 0), Recorder)
        self.server.seen = []
        thread = threading.Thread(target=self.server.serve_forever, daemon=True)
        thread.start()
        self.addCleanup(thread.join, 5)
        self.addCleanup(self.server.server_close)
        self.addCleanup(self.server.shutdown)
        self.base = f'http://127.0.0.1:{self.server.server_address[1]}/v1'

    def dictate(self, base_url):
        ConfigManager.get_config_section('model_options')['api']['base_url'] = base_url
        return tr.transcribe_api(AUDIO)

    @staticmethod
    def everything(request):
        """Every header (name and value) and the body of a recorded request, as one text."""
        headers = '\n'.join(f'{name}: {value}' for name, value in request['pairs'])
        return headers + '\n' + request['body'].decode('latin-1')

    @staticmethod
    def authorizations(request):
        """The value of every Authorization line of a recorded request."""
        return [value for name, value in request['pairs'] if name.lower() == 'authorization']


class TheRequestToAnotherServer(Case):
    def test_nothing_of_the_environment_is_on_the_wire(self):
        self.assertEqual(self.dictate(self.base), 'hello')
        self.assertEqual(len(self.server.seen), 1)          # control: a request did arrive
        request = self.server.seen[0]
        self.assertEqual(request['path'], '/v1/audio/transcriptions')
        text = self.everything(request)
        self.assertIn('traceparent', {name.lower() for name in request['headers']})  # our own
        self.assertNotIn(SENTINEL_PREFIX, text)
        names = {name.lower() for name in request['headers']}
        for name in ('openai-organization', 'openai-project', 'x-env-custom'):
            self.assertNotIn(name, names)
        self.assertEqual(self.authorizations(request), ['Bearer ' + tr.NO_KEY_PLACEHOLDER])

    def test_the_servers_own_stored_key_is_what_is_sent(self):
        credentials.store(self.base, 'sk-stored-for-this-server')
        self.dictate(self.base)
        request = self.server.seen[0]
        self.assertEqual(set(self.authorizations(request)), {'Bearer sk-stored-for-this-server'})
        self.assertNotIn(SENTINEL_PREFIX, self.everything(request))

    def test_the_variables_are_not_read_even_when_a_custom_header_has_the_names_of_others(self):
        os.environ['OPENAI_CUSTOM_HEADERS'] = 'Authorization: Bearer SENTINEL-env-auth-9\n' \
                                              'NoColonHere\n: nameless\nX-Other: SENTINEL-env-x-10'
        self.dictate(self.base)
        request = self.server.seen[0]
        self.assertNotIn(SENTINEL_PREFIX, self.everything(request))
        self.assertEqual(set(self.authorizations(request)), {'Bearer ' + tr.NO_KEY_PLACEHOLDER})
        self.assertNotIn('x-other', {name.lower() for name in request['headers']})

    def test_the_control_a_client_built_the_librarys_own_way_does_leak_them(self):
        # without this the tests above could pass because the recorder cannot see a header
        client = openai.OpenAI(api_key='sk-explicit', base_url=self.base, max_retries=0)
        client.audio.transcriptions.create(model='whisper-1', file=('a.wav', b'RIFF', 'audio/wav'))
        headers = {name.lower(): value for name, value in self.server.seen[0]['headers'].items()}
        self.assertEqual(headers['openai-organization'], LEAKS['OPENAI_ORG_ID'])
        self.assertEqual(headers['openai-project'], LEAKS['OPENAI_PROJECT_ID'])
        self.assertEqual(headers['x-env-custom'], 'SENTINEL-env-custom-4')
        # OPENAI_API_KEY itself is not read when a key is given (it is on no line below), but an
        # Authorization line of OPENAI_CUSTOM_HEADERS replaces the explicit key on the wire
        self.assertEqual(headers['authorization'], 'Bearer SENTINEL-env-auth-5')
        self.assertNotIn(LEAKS['OPENAI_API_KEY'], self.everything(self.server.seen[0]))
        self.assertNotIn(LEAKS['OPENAI_ADMIN_KEY'], self.everything(self.server.seen[0]))
        self.assertNotIn(LEAKS['OPENAI_WEBHOOK_SECRET'], self.everything(self.server.seen[0]))


class AServerThatWantsAKeyOfItsOwn(Case):
    """Someone who relied on OPENAI_API_KEY for a server of their own gets a 401 now."""

    def test_the_words_say_why_and_no_key_reaches_a_text_a_log_or_the_error_log(self):
        self.server.status = 401
        printed = []
        with self.assertLogs(level='DEBUG') as logged, \
                mock.patch.object(ConfigManager, 'console_print', side_effect=printed.append):
            with self.assertRaises(openai.AuthenticationError) as caught:
                self.dictate(self.base)
        error = caught.exception
        self.assertIn('401', ' '.join(logged.output))     # control: the libraries' own log was read
        printed += logged.output
        self.assertEqual(len(self.server.seen), 1)       # control: the request did go out
        self.assertEqual(self.authorizations(self.server.seen[0]),
                         ['Bearer ' + tr.NO_KEY_PLACEHOLDER])
        self.assertEqual(error_log.classify(error, 'transcribe'),
                         ('transcribe', 'server-needs-key-env'))
        entry = error_log.ErrorLog(os.path.join(self.tmp.name, 'errors.json')).report(
            error, 'transcribe')
        self.assertEqual(entry['code'], 'server-needs-key-env')
        seen = ' '.join([str(error), repr(error), json.dumps(entry, default=str)] + printed
                        + [error_log.code_summary(entry['code']),
                           error_log.code_advice(entry['code']),
                           error_log.code_hint(entry['code'])])
        self.assertNotIn(SENTINEL_PREFIX, seen)
        self.assertIn('OPENAI_API_KEY', error_log.code_summary(entry['code']))  # the name, never the value


class TheClientOfOpenAi(Case):
    def test_it_is_built_as_before_with_no_header_changes(self):
        seen = {}

        class Client:
            def __init__(self, **kwargs):
                seen.update(kwargs)
                self.audio = mock.Mock()
                self.audio.transcriptions.create.return_value = mock.Mock(text='hello')

        with mock.patch.object(tr, 'OpenAI', Client):
            self.assertEqual(self.dictate('https://api.openai.com/v1'), 'hello')
        self.assertEqual(seen['api_key'], LEAKS['OPENAI_API_KEY'])
        self.assertNotIn('default_headers', seen)

    def test_any_other_server_is_built_with_the_headers_withheld(self):
        seen = {}

        class Client:
            def __init__(self, **kwargs):
                seen.update(kwargs)
                self.audio = mock.Mock()
                raw = mock.Mock(headers={})
                raw.parse.return_value = mock.Mock(text='hello')
                self.audio.transcriptions.with_raw_response.create.return_value = raw

        with mock.patch.object(tr, 'OpenAI', Client):
            self.dictate(self.base)
        headers = seen['default_headers']
        omitted = {name.lower() for name, value in headers.items() if isinstance(value, openai.Omit)}
        self.assertEqual(omitted, {'openai-organization', 'openai-project', 'x-env-custom'})
        # an Authorization line of the environment is overwritten, not omitted (that would drop
        # the real key): with the key of this call
        self.assertEqual({value for name, value in headers.items()
                          if not isinstance(value, openai.Omit)},
                         {'Bearer ' + tr.NO_KEY_PLACEHOLDER})
        self.assertNotIn(SENTINEL_PREFIX, repr(headers))


class WhichUrlsAreOpenAi(unittest.TestCase):
    OPENAI = ('', None, 'https://api.openai.com/v1', 'https://api.openai.com/v1/',
              'https://api.openai.com', 'HTTPS://API.OPENAI.COM/v1', 'https://api.openai.com:443/v1')
    NOT_OPENAI = (
        'https://api.openai.com.evil.example/v1',      # a longer host that starts with it
        'https://evil-api.openai.com/v1', 'https://notapi.openai.com/v1',
        'https://api.openai.com@evil.example/v1',      # the user-info trick
        'https://user:pass@api.openai.com/v1',         # user-info is refused too
        'https://api.openai.com\\@evil.example/v1',    # a backslash: urllib and httpx disagree
        'https://evil.example\\@api.openai.com/v1',
        'https://evil.example/api.openai.com/v1', 'https://evil.example/?api.openai.com',
        'https://evil.example/#api.openai.com',
        'http://api.openai.com/v1',                    # plain http: the key would cross in clear
        'ftp://api.openai.com/v1', 'api.openai.com/v1', '//api.openai.com/v1',
        'https://api.openai.com:8443/v1', 'https://api.openai.com:80/v1',
        'https://api.openai.com./v1', 'https://api.openai.com /v1',
        'https://api.openai.com\t.evil.example/v1', 'https://api.openai.com\n.evil.example/v1',
        ' https://api.openai.com/v1', 'https://api.openai.com:notaport/v1', 'https://[api.openai.com/v1',
        'https://api．openai.com/v1', 'https://api.openai.com%2eevil.example/v1',
        'http://127.0.0.1:8000/v1', '   ',
    )

    def test_openai(self):
        for base_url in self.OPENAI:
            self.assertTrue(server_version.is_openai(base_url), repr(base_url))

    def test_everything_else_is_a_server_of_ones_own(self):
        for base_url in self.NOT_OPENAI:
            self.assertFalse(server_version.is_openai(base_url), repr(base_url))

    def test_what_it_calls_openai_is_where_the_client_really_connects(self):
        # The parser that decides is urllib's; the one that connects is httpx's (through the
        # openai client). For every URL, accepted or not, "is OpenAI" must imply "httpx
        # sends it to https://api.openai.com".
        checked = 0
        for base_url in self.OPENAI + self.NOT_OPENAI:
            try:
                client = openai.OpenAI(api_key='x', base_url=base_url or None)
            except Exception:            # httpx refuses it: nothing is sent anywhere
                self.assertFalse(server_version.is_openai(base_url) and bool(base_url), base_url)
                continue
            checked += 1
            if server_version.is_openai(base_url):
                self.assertEqual((client.base_url.scheme, client.base_url.host),
                                 ('https', 'api.openai.com'), repr(base_url))
        self.assertGreater(checked, len(self.OPENAI))        # the instrument read real clients


if __name__ == '__main__':
    unittest.main()
