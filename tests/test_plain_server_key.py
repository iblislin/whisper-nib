# Copyright 2026 Iblis Lin <iblis@apache.org>
# SPDX-License-Identifier: Apache-2.0
"""
API mode against a server that needs no key (#129): a plain whisper.cpp `whisper-server` of one's
own, one person, no authentication.

* with no key stored and none in the environment, a server that is not api.openai.com is sent a
  placeholder so the request goes out; the placeholder is never stored, never shown as a key and
  never logged, and `key_source` stays None so nothing downstream treats it as one;
* api.openai.com with no key fails in plain words (`ApiKeyMissing`, error_log code `no-key`),
  before any client exists, not with the library's own text;
* a 401 from a server that was sent no key is "this server needs a key and none is set"
  (error_log code `server-needs-key`), never "your key was refused": key_health is not asked;
* an OPENAI_API_KEY in the environment keeps its precedence for api.openai.com, and is sent to no
  other server (#132; before that it was sent to whatever server the Base URL named);
* the key field's tooltip and the import message tell the truth about all of this.

The classification of /health (whisper.cpp's {"status": "ok"} is not an older WhisperNib server)
is in tests/test_server_version.py.

Run: QT_QPA_PLATFORM=offscreen ~/venv/whisper-nib-314/bin/python -m unittest tests.test_plain_server_key -v
"""
import os
import sys
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import sandboxed  # noqa: E402,F401
import contextlib
import http.server
import io
import logging
import tempfile
import threading
import traceback
import unittest
from types import SimpleNamespace
from unittest import mock

import httpx
import numpy as np
import openai

REPO = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(REPO, 'src'))
sys.path.insert(0, os.path.join(REPO, 'tests'))
os.environ.setdefault('QT_QPA_PLATFORM', 'offscreen')

from i18n_support import zh_tw_module  # noqa: E402
zh_tw_module(globals())

import fake_keyring  # noqa: E402
from whisperwriter import app_sign_in  # noqa: E402
from whisperwriter import config_models  # noqa: E402
from whisperwriter import credentials  # noqa: E402
from whisperwriter import error_log  # noqa: E402
from whisperwriter import i18n  # noqa: E402
from whisperwriter import key_health  # noqa: E402
from whisperwriter import server_version  # noqa: E402
from whisperwriter import transcription as tr  # noqa: E402
from whisperwriter.ui import setting_actions  # noqa: E402
from whisperwriter.utils import ConfigManager  # noqa: E402

OWN = 'http://192.168.80.1:18080/v1'
OPENAI = 'https://api.openai.com/v1'
AUDIO = np.zeros(1600, dtype=np.int16)


def unauthorised(base_url):
    request = httpx.Request('POST', base_url + '/audio/transcriptions')
    return openai.AuthenticationError(
        'no', response=httpx.Response(401, request=request), body=None)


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
        env = mock.patch.dict(os.environ)
        env.start()
        self.addCleanup(env.stop)
        os.environ.pop(credentials.ENV_VAR, None)
        self.clients = []
        self.error = None

    def use(self, base_url):
        ConfigManager.get_config_section('model_options')['api']['base_url'] = base_url

    def client_class(self):
        case = self

        class Client:
            def __init__(self, **kwargs):
                case.clients.append(kwargs)
                create = mock.Mock(side_effect=case.error,
                                   return_value=SimpleNamespace(text='hello'))
                raw = SimpleNamespace(headers={}, parse=lambda: SimpleNamespace(text='hello'))
                self.audio = SimpleNamespace(transcriptions=SimpleNamespace(
                    create=create,
                    with_raw_response=SimpleNamespace(
                        create=mock.Mock(side_effect=case.error, return_value=raw))))
        return Client

    def dictate(self, base_url):
        """transcribe_api through a fake client; the text, or the exception it raised."""
        self.use(base_url)
        with mock.patch.object(tr, 'OpenAI', self.client_class()):
            return tr.transcribe_api(AUDIO)

    def stored_anything(self):
        return bool(self.fake.data) or os.path.exists(self.file)


class AKeyThatNoHeaderHolds(Case):
    """A stored key with a line break: the HTTP library refused the header and wrote it, key and all, into
    its exception (past the filter of #389, which looks for the key as it is) and into its debug log.
    Real requests to a server on this computer, through the real openai library."""

    KEY = 'sk-SENTINEL-with-a-line-break'

    def setUp(self):
        super().setUp()
        self.authorization = []
        case = self

        class Handler(http.server.BaseHTTPRequestHandler):
            def log_message(self, *args):
                pass

            def answer(self):
                self.rfile.read(int(self.headers.get('Content-Length') or 0))
                if self.path != '/health':
                    case.authorization.append(self.headers.get('Authorization'))
                self.send_response(200 if self.path == '/health' else 401)
                self.send_header('Content-Type', 'application/json')
                self.send_header('Content-Length', '2')
                self.end_headers()
                self.wfile.write(b'{}')
            do_GET = do_POST = answer
        server = http.server.ThreadingHTTPServer(('127.0.0.1', 0), Handler)
        thread = threading.Thread(target=server.serve_forever, daemon=True)
        thread.start()
        self.addCleanup(thread.join, 30)
        self.addCleanup(server.server_close)
        self.addCleanup(server.shutdown)
        self.base = f'http://127.0.0.1:{server.server_address[1]}/v1'
        self.use(self.base)
        self.said = io.StringIO()
        handler, root = logging.StreamHandler(self.said), logging.getLogger()
        self.addCleanup(root.setLevel, root.level)
        self.addCleanup(root.removeHandler, handler)
        root.addHandler(handler)
        root.setLevel(logging.DEBUG)

    def stored(self, key):
        """An earlier version put `key` into the credential store."""
        self.fake.data[(credentials.service(), 'api:' + credentials.origin(self.base))] = key
        credentials.reset_cache()
        self.authorization.clear()

    def told(self, error):
        entry = error_log.ErrorLog(os.devnull).make_entry(error, 'transcribe')
        return ''.join(traceback.format_exception(error)) + repr(entry) + self.said.getvalue()

    # (as it was stored, what the server is sent)
    KEYS = ((KEY + '\n', KEY), (KEY + '\r\n', KEY), (KEY + ' ', KEY),
            (KEY + '\nx', tr.NO_KEY_PLACEHOLDER), (KEY + '字', tr.NO_KEY_PLACEHOLDER))

    def test_a_dictation(self):
        for key, sent in self.KEYS:
            with self.subTest(key=ascii(key[len(self.KEY):])):
                self.stored(key)
                with mock.patch.object(key_health, 'report_unauthorized'), \
                        self.assertRaises(openai.OpenAIError) as caught:
                    tr.transcribe_api(AUDIO)
                told = self.told(caught.exception)
                # assertNotIn would print the text with the key
                self.assertFalse(self.KEY in told, 'the key is in the traceback, the error log or a log')
                self.assertTrue('401' in told, 'the control: the answer of the server is')
                self.assertTrue(self.authorization == ['Bearer ' + sent], 'another key was sent')

    def test_the_check_of_a_refused_key(self):
        for key, sent in self.KEYS:
            with self.subTest(key=ascii(key[len(self.KEY):])):
                self.stored(key)
                with mock.patch.object(app_sign_in, 'mark_invalid'), \
                        mock.patch.object(app_sign_in, 'is_invalid', lambda base_url: False):
                    refused = key_health.check_unauthorized(self.base)
                self.assertFalse(self.KEY in self.said.getvalue(), 'the key is in a log')
                self.assertEqual(refused, sent == self.KEY, 'without a key there is nothing to check')
                self.assertTrue(self.authorization == (['Bearer ' + sent] if refused else []))
        self.assertTrue('send_request_headers' in self.said.getvalue(), "the control: the library's log is read")


class PlaceholderForAServerOfOnesOwn(Case):
    def test_no_key_anywhere_sends_the_placeholder_and_the_request_goes_out(self):
        self.assertEqual(self.dictate(OWN), 'hello')
        self.assertEqual([c['api_key'] for c in self.clients], [tr.NO_KEY_PLACEHOLDER])
        self.assertEqual(self.clients[0]['base_url'], OWN)

    def test_any_server_that_is_not_openai_gets_it(self):
        for base_url in ('http://127.0.0.1:8080/v1', 'https://whisper.example.com/v1',
                         'http://localhost:9/v1/'):
            self.clients.clear()
            self.dictate(base_url)
            self.assertEqual(self.clients[0]['api_key'], tr.NO_KEY_PLACEHOLDER, base_url)

    def test_it_is_never_sent_to_api_openai_com(self):
        for base_url in (OPENAI, 'https://api.openai.com/v1/', '', None):
            with self.assertRaises(tr.ApiKeyMissing, msg=base_url):
                self.dictate(base_url)
        self.assertEqual(self.clients, [], 'a client was built for OpenAI with no key')

    def test_it_is_never_stored_and_is_not_a_key_to_the_rest_of_the_app(self):
        self.dictate(OWN)
        self.assertFalse(self.stored_anything())
        self.assertEqual(credentials.effective_key(OWN), (None, None))
        self.assertIsNone(credentials.get(OWN))

    def test_it_never_reaches_a_log_or_the_console(self):
        printed = []
        out, err = io.StringIO(), io.StringIO()
        with self.assertNoLogs(level='DEBUG'), \
                mock.patch.object(ConfigManager, 'console_print', side_effect=printed.append), \
                contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
            self.dictate(OWN)
        self.assertEqual(self.clients[0]['api_key'], tr.NO_KEY_PLACEHOLDER)     # control: it was sent
        everything = '\n'.join(printed + [out.getvalue(), err.getvalue()])
        self.assertNotIn(tr.NO_KEY_PLACEHOLDER, everything)

    def test_a_stored_key_still_wins_over_the_placeholder(self):
        credentials.store(OWN, 'sk-stored')
        self.dictate(OWN)
        self.assertEqual(self.clients[0]['api_key'], 'sk-stored')


class TheEnvironmentKey(Case):
    """What was found while doing #129, pinned so that it is not widened by accident."""

    def test_it_keeps_its_precedence_over_the_store_for_openai(self):
        credentials.store(OPENAI, 'sk-stored')
        os.environ[credentials.ENV_VAR] = 'sk-env'
        self.dictate(OPENAI)
        self.assertEqual(self.clients[0]['api_key'], 'sk-env')

    def test_it_is_sent_to_openai_and_to_no_other_server(self):
        # #132 (found while doing #129): it used to go to whatever server the Base URL named
        os.environ[credentials.ENV_VAR] = 'sk-env'
        for base_url in (OPENAI, 'https://api.openai.com/v1/', '', None):
            self.clients.clear()
            self.dictate(base_url)
            self.assertEqual(self.clients[0]['api_key'], 'sk-env', base_url)
        for base_url in (OWN, 'https://api.openai.com.evil.example/v1',
                         'https://api.openai.com@evil.example/v1', 'http://api.openai.com/v1'):
            self.clients.clear()
            self.dictate(base_url)
            self.assertEqual(self.clients[0]['api_key'], tr.NO_KEY_PLACEHOLDER, base_url)

    def test_another_server_gets_its_own_stored_key_not_the_environments(self):
        credentials.store(OWN, 'sk-stored')
        os.environ[credentials.ENV_VAR] = 'sk-env'
        self.dictate(OWN)
        self.assertEqual(self.clients[0]['api_key'], 'sk-stored')

    def test_a_look_alike_of_openai_with_no_key_is_not_the_openai_error(self):
        # it is "a server of one's own": the placeholder goes out, no ApiKeyMissing
        self.assertEqual(self.dictate('https://api.openai.com.evil.example/v1'), 'hello')

    def test_an_empty_one_is_no_key(self):
        os.environ[credentials.ENV_VAR] = ''
        self.dictate(OWN)
        self.assertEqual(self.clients[0]['api_key'], tr.NO_KEY_PLACEHOLDER)
        with self.assertRaises(tr.ApiKeyMissing):
            self.dictate(OPENAI)


class OpenAiWithoutAKey(Case):
    def test_it_fails_in_plain_words_not_in_the_librarys(self):
        with self.assertRaises(tr.ApiKeyMissing) as caught:
            self.dictate(OPENAI)
        text = str(caught.exception)
        self.assertIn('API key', text)
        self.assertIn('Settings', text)
        self.assertNotIn('Missing credentials', text)
        self.assertNotIn('OPENAI_API_KEY', text)

    def test_the_error_log_calls_it_what_it_is(self):
        error = tr.ApiKeyMissing(tr.API_KEY_MISSING)
        self.assertEqual(error_log.classify(error, 'transcribe'), ('transcribe', 'no-key'))
        with tempfile.TemporaryDirectory() as folder:
            log = error_log.ErrorLog(os.path.join(folder, 'errors.json'))
            try:
                self.dictate(OPENAI)
            except tr.ApiKeyMissing as raised:
                entry = log.report(raised, stage='transcribe')
        self.assertEqual((entry['category'], entry['code']), ('transcribe', 'no-key'))
        self.assertEqual(log.entries()[0]['code'], 'no-key')

    def test_the_words_the_user_reads_are_about_a_missing_key(self):
        for words in (error_log.code_title('no-key'), error_log.code_summary('no-key'),
                      error_log.code_advice('no-key'), error_log.code_hint('no-key')):
            self.assertIn('金鑰', words)
        self.assertNotIn('Missing credentials', error_log.code_summary('no-key'))


class AServerThatAnswers401WithoutAKey(Case):
    def dictate_refused(self, base_url):
        self.error = unauthorised(base_url)
        with mock.patch.object(key_health, 'report_unauthorized') as report:
            with self.assertRaises(openai.AuthenticationError) as caught:
                self.dictate(base_url)
        return caught.exception, report

    def test_it_is_marked_as_needing_a_key_and_key_health_is_not_asked(self):
        error, report = self.dictate_refused(OWN)
        self.assertTrue(error.server_needs_key)
        report.assert_not_called()          # no key was sent, so none was refused

    def test_the_error_log_says_this_server_needs_a_key(self):
        error, _ = self.dictate_refused(OWN)
        self.assertEqual(error_log.classify(error, 'transcribe'), ('transcribe', 'server-needs-key'))
        self.assertIn('server-needs-key', error_log.CODES)

    def test_it_is_not_the_story_of_a_refused_key(self):
        for words in (error_log.code_title('server-needs-key'),
                      error_log.code_summary('server-needs-key'),
                      error_log.code_advice('server-needs-key'),
                      error_log.code_hint('server-needs-key')):
            self.assertIn('金鑰', words)
            for refused in ('失效', '無效', '撤銷', '到期', '錯誤', '不正確'):
                self.assertNotIn(refused, words)
        english = ' '.join(table['server-needs-key'] for table in
                           (error_log._TITLES, error_log._SUMMARIES, error_log._ADVICE,
                            error_log._HINTS)).lower()
        for refused in ('invalid', 'wrong', 'revoked', 'expired', 'no longer'):
            self.assertNotIn(refused, english)
        self.assertIn('none is set', error_log._SUMMARIES['server-needs-key'])

    def test_no_key_marked_is_marked_only_without_a_key(self):
        # the control: with a key sent the 401 is the old story (key_health decides), not marked
        credentials.store(OWN, 'sk-stored')
        error, report = self.dictate_refused(OWN)
        self.assertFalse(hasattr(error, 'server_needs_key'))
        report.assert_called_once()
        self.assertEqual(error_log.classify(error, 'transcribe'), ('transcribe', 'transcribe'))

    def test_a_401_from_openai_with_the_environment_key_is_the_old_story_too(self):
        os.environ[credentials.ENV_VAR] = 'sk-env'
        error, report = self.dictate_refused(OPENAI)
        self.assertFalse(hasattr(error, 'server_needs_key'))
        report.assert_called_once_with(OPENAI, 'env')

    def test_a_401_with_the_variable_set_says_why_it_was_not_sent(self):
        # #132: someone who relied on OPENAI_API_KEY for a server of their own
        os.environ[credentials.ENV_VAR] = 'sk-env'
        error, report = self.dictate_refused(OWN)
        self.assertTrue(error.server_needs_key)
        self.assertTrue(error.env_key_withheld)
        report.assert_not_called()          # no key was sent, so none was refused
        self.assertEqual(error_log.classify(error, 'transcribe'),
                         ('transcribe', 'server-needs-key-env'))
        for words in (error_log.code_summary('server-needs-key-env'),
                      error_log.code_advice('server-needs-key-env'),
                      error_log.code_hint('server-needs-key-env')):
            self.assertIn('OPENAI_API_KEY', words)
            self.assertIn('金鑰', words)
        self.assertIn('Settings › Model options (Recognition: API)', error_log._ADVICE['server-needs-key-env'])
        self.assertIn('只會送給', error_log.code_advice('server-needs-key-env'))
        for text in (error_log.code_summary('server-needs-key-env'),
                     error_log.code_advice('server-needs-key-env'),
                     error_log.code_hint('server-needs-key-env')):
            self.assertNotIn('sk-env', text)

    def test_without_the_variable_the_words_do_not_mention_it(self):
        error, _ = self.dictate_refused(OWN)
        self.assertFalse(hasattr(error, 'env_key_withheld'))
        for words in (error_log.code_summary('server-needs-key'),
                      error_log.code_advice('server-needs-key'),
                      error_log.code_hint('server-needs-key')):
            self.assertNotIn('OPENAI_API_KEY', words)

    def test_the_sign_in_state_is_untouched(self):
        # the real key_health: nothing is checked, nothing is marked invalid, nobody is told
        notices = []
        key_health.set_notifier(lambda title, message: notices.append(message))
        self.addCleanup(key_health.reset)
        self.error = unauthorised(OWN)
        self.use(OWN)
        with mock.patch.object(tr, 'OpenAI', self.client_class()), \
                mock.patch.object(key_health, 'check_unauthorized') as check:
            with self.assertRaises(openai.AuthenticationError):
                tr.transcribe_api(AUDIO)
            for thread in threading.enumerate():
                if thread.name == 'key-health':
                    thread.join(5)
        check.assert_not_called()
        self.assertFalse(app_sign_in.is_invalid(OWN))
        self.assertEqual(notices, [])


class TheTexts(Case):
    def test_the_key_fields_tooltip_says_a_server_without_authentication_needs_none(self):
        description = config_models.Api.model_fields['api_key'].description
        self.assertIn('without authentication needs none: leave it empty', description)
        self.assertNotIn('may not need one', description)
        shown = i18n.translate('config:model_options.api.api_key', description)
        self.assertIn('留空', shown)              # control: it is in zh-TW, not the English source
        self.assertNotIn('without authentication', shown)

    def test_the_import_message_of_a_server_without_sign_in(self):
        message = setting_actions.IMPORTED_NO_SIGN_IN
        self.assertIn('if it asks for one', message)
        self.assertIn('leave it empty', message)
        shown = setting_actions._import_tr(message)
        self.assertIn('留空', shown)
        self.assertIn('沒有驗證', shown)
        self.assertNotIn('leave it empty', shown)

    def test_the_new_error_words_exist_in_both_languages(self):
        for code in ('no-key', 'server-needs-key', 'server-needs-key-env'):
            for table in (error_log._TITLES, error_log._SUMMARIES, error_log._ADVICE,
                          error_log._HINTS):
                self.assertTrue(table[code])
            self.assertNotEqual(error_log.code_title(code), error_log._TITLES[code])  # translated


if __name__ == '__main__':
    unittest.main()
