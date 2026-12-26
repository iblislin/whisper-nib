# Copyright 2026 Iblis Lin <iblis@apache.org>
# SPDX-License-Identifier: Apache-2.0
"""
The app's side of the server contract (#22, #19; server plan Task 22):

* `server_version.classify` -- is the server this app talks to older than the app?
* `server_version.probe` / `prefetch` / `capabilities` -- GET /health, cached, never on the
  dictation path, never with the API key.
* the one-time warning 「伺服器版本較舊，請更新伺服器」.
* `transcription.transcribe_api` / `transcribe` -- the server post-processes only when it says
  it can; each content step runs exactly once, on the server or in the app, never both.

Run: QT_QPA_PLATFORM=offscreen ~/venv/whisper-nib-314/bin/python -m unittest tests.test_server_version -v
"""
import os
import sys
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import sandboxed  # noqa: E402,F401
import http.server
import json
import os
import sys
import threading
import unittest
from types import SimpleNamespace
from unittest import mock

import httpx
import numpy as np
import openai

REPO = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(REPO, 'src'))
os.environ.setdefault('QT_QPA_PLATFORM', 'offscreen')

from whisperwriter import api_timing  # noqa: E402
from whisperwriter import decode_log  # noqa: E402
from whisperwriter import postprocess  # noqa: E402
from whisperwriter import server_version as sv  # noqa: E402
from whisperwriter import transcription as tr  # noqa: E402
from whisperwriter.utils import ConfigManager  # noqa: E402

BASE = 'http://127.0.0.1:9/v1'
OTHER = 'http://127.0.0.2:9/v1'
AUDIO = (np.arange(3200, dtype=np.int16) - 1600) * 7
# What the snapshot server (server/server.py) answers: no `version`, but its own two fields.
SNAPSHOT = {'status': 'ok', 'model': 'large-v3', 'compute_type': 'float16'}
# What whisper.cpp's whisper-server answers (#129): not a WhisperNib server.
WHISPER_CPP = {'status': 'ok'}


class Classify(unittest.TestCase):
    """The `classify` table of the plan, one test per row."""

    def test_snapshot_health_without_version_is_server_older(self):
        self.assertEqual(sv.classify('0.3.0', SNAPSHOT), 'server_older')

    def test_whisper_cpps_answer_is_not_a_whispernib_server(self):
        # #129: {"status": "ok"} is what whisper-server answers; it is not "older", it is not ours
        self.assertEqual(sv.classify('0.3.0', WHISPER_CPP), 'not_ours')

    def test_an_answer_without_version_is_ours_only_with_both_snapshot_fields(self):
        for health in ({'status': 'ok', 'model': 'x'}, {'status': 'ok', 'compute_type': 'x'},
                       {}, {'ready': True}):
            self.assertEqual(sv.classify('0.3.0', health), 'not_ours', health)
        self.assertEqual(sv.classify('0.3.0', {'model': 'x', 'compute_type': 'y'}), 'server_older')

    def test_a_versioned_answer_is_never_not_ours(self):
        # the answer of a gateway, with or without its optional fields
        self.assertEqual(sv.classify('0.3.0', {'status': 'ok', 'version': '0.3.0'}), 'supported')
        self.assertEqual(sv.classify('0.3.0', {'version': '0.2.0'}), 'server_older')

    def test_garbage_is_unknown(self):
        for health in (None, 'ok', 3, ['status'], True):
            self.assertEqual(sv.classify('0.3.0', health), 'unknown', health)

    def test_unreachable_server_is_unknown(self):
        self.assertEqual(sv.classify('0.3.0', None), 'unknown')

    def test_same_version_is_supported(self):
        self.assertEqual(sv.classify('0.3.0', {'version': '0.3.0'}), 'supported')

    def test_newer_patch_is_supported(self):
        self.assertEqual(sv.classify('0.3.0', {'version': '0.3.4'}), 'supported')

    def test_newer_minor_is_supported_while_0x(self):
        self.assertEqual(sv.classify('0.3.2', {'version': '0.4.0'}), 'supported')

    def test_older_minor_is_server_older_while_0x(self):
        self.assertEqual(sv.classify('0.3.0', {'version': '0.2.9'}), 'server_older')

    def test_older_patch_is_not_a_mismatch(self):
        # compatibility.md: a patch release only adds optional fields, so a server one patch
        # behind still serves the app; warning here would be noise.
        self.assertEqual(sv.classify('0.3.1', {'version': '0.3.0'}), 'supported')

    def test_from_1_0_the_rule_is_on_the_major(self):
        self.assertEqual(sv.classify('1.5.0', {'version': '1.2.0'}), 'supported')
        self.assertEqual(sv.classify('1.0.0', {'version': '0.9.9'}), 'server_older')
        self.assertEqual(sv.classify('1.0.0', {'version': '2.0.0'}), 'supported')

    def test_dev_build_is_never_a_warning(self):
        for app in ('dev', 'dev (a1b2c3d)', None, ''):
            self.assertEqual(sv.classify(app, SNAPSHOT), 'unknown', app)
            self.assertEqual(sv.classify(app, WHISPER_CPP), 'unknown', app)
            self.assertEqual(sv.classify(app, {'version': '0.1.0'}), 'unknown', app)

    def test_prerelease_and_tag_forms_are_read(self):
        self.assertEqual(sv.classify('0.3.0-rc.2', {'version': '0.3.0'}), 'supported')
        self.assertEqual(sv.classify('win-v0.3.0', {'version': '0.3.0-rc.1'}), 'supported')
        self.assertEqual(sv.classify('0.3.0', {'version': '0.2.1-rc.4'}), 'server_older')

    def test_release_candidates_of_one_release_never_warn_each_other(self):
        # compatibility.md compares the series (0.minor while 0.x), not the prerelease: an app on
        # rc.2 talking to a server still on rc.1 (or the reverse) is the same API, so no
        # "server is older" notice, although SemVer orders rc.1 before rc.2 before 0.3.0.
        for app, server in (('0.3.0-rc.2', '0.3.0-rc.1'), ('0.3.0-rc.1', '0.3.0-rc.2'),
                            ('0.3.0', '0.3.0-rc.1'), ('0.3.0-rc.1', '0.3.0'),
                            ('win-v0.3.0-rc.2', '0.3.0-rc.1'), ('0.3.1', '0.3.0-rc.2')):
            self.assertEqual(sv.classify(app, {'version': server}), 'supported', (app, server))

    def test_a_server_of_an_earlier_series_is_older_whatever_its_candidate_number(self):
        # 0.2.4 < 0.3.0-rc.1 < 0.3.0-rc.2 < 0.3.0 under SemVer; the first is a real mismatch.
        for app in ('0.3.0-rc.1', '0.3.0-rc.2', '0.3.0'):
            for server in ('0.2.4', '0.2.9-rc.3', '0.2.0'):
                self.assertEqual(sv.classify(app, {'version': server}), 'server_older', (app, server))

    def test_a_later_series_candidate_is_not_older(self):
        self.assertEqual(sv.classify('0.3.0', {'version': '0.4.0-rc.1'}), 'supported')
        self.assertEqual(sv.classify('0.3.0-rc.1', {'version': '1.0.0-rc.1'}), 'supported')
        self.assertEqual(sv.classify('1.0.0-rc.1', {'version': '0.9.0'}), 'server_older')

    def test_unreadable_server_version_is_unknown_not_a_warning(self):
        for version in ('banana', '', 3, None, ['0.3.0']):
            self.assertEqual(sv.classify('0.3.0', {'version': version}), 'unknown', version)
        self.assertEqual(sv.classify('0.3.0', ['not', 'a', 'dict']), 'unknown')


class HealthUrl(unittest.TestCase):
    def test_the_v1_suffix_is_replaced(self):
        for base, want in (('http://h:1/v1', 'http://h:1/health'),
                           ('http://h:1/v1/', 'http://h:1/health'),
                           ('http://h:1', 'http://h:1/health'),
                           ('http://h/api/v1', 'http://h/api/health'),
                           ('https://h/api/v1/', 'https://h/api/health')):
            self.assertEqual(sv.health_url(base), want, base)


class Isolated(unittest.TestCase):
    """A fresh cache, no leftover notifier, a fixed app version."""

    APP_VERSION = '0.3.0'

    def setUp(self):
        sv.reset()
        self.addCleanup(sv.reset)
        patch = mock.patch.object(sv, 'app_version', lambda: self.APP_VERSION)
        patch.start()
        self.addCleanup(patch.stop)
        self.notices = []
        sv.set_notifier(lambda title, message: self.notices.append((title, message)))


class Probe(Isolated):
    def test_probe_returns_the_health_object_and_caches_it(self):
        calls = []

        def fetch(url, timeout_s):
            calls.append((url, timeout_s))
            return {'status': 'ok', 'version': '0.3.0', 'capabilities': ['post_processing']}

        with mock.patch.object(sv, '_fetch', fetch):
            first = sv.probe(BASE)
            second = sv.probe(BASE)
        self.assertEqual(first['version'], '0.3.0')
        self.assertIs(first, second)
        self.assertEqual(calls, [('http://127.0.0.1:9/health', 2.0)], 'cached after the first')

    def test_unreachable_server_probes_as_none(self):
        with mock.patch.object(sv, '_fetch', lambda url, timeout_s: None):
            self.assertIsNone(sv.probe(BASE))

    def test_a_failed_probe_is_tried_again_after_a_while_but_not_at_once(self):
        now = [100.0]
        answers = [None, {'status': 'ok', 'version': '0.3.0'}]
        calls = []

        def fetch(url, timeout_s):
            calls.append(url)
            return answers[len(calls) - 1]

        with mock.patch.object(sv, '_fetch', fetch), mock.patch.object(sv, '_clock', lambda: now[0]):
            self.assertIsNone(sv.probe(BASE))
            now[0] += sv.RETRY_AFTER_S - 1
            self.assertIsNone(sv.probe(BASE))
            self.assertEqual(len(calls), 1, 'a failure is not retried at once')
            now[0] += 2
            self.assertEqual(sv.probe(BASE)['version'], '0.3.0')
        self.assertEqual(len(calls), 2)

    def test_openai_base_url_never_probed(self):
        def fetch(url, timeout_s):
            self.fail('the OpenAI API must never be probed: %s' % url)

        with mock.patch.object(sv, '_fetch', fetch), \
                mock.patch.object(threading, 'Thread', side_effect=AssertionError('no thread')):
            for base in ('https://api.openai.com/v1', 'https://api.openai.com/v1/', '', None):
                self.assertIsNone(sv.probe(base), base)
                sv.prefetch(base)
                self.assertEqual(sv.capabilities(base), frozenset(), base)

    def test_probe_never_sends_authorization(self):
        seen = []

        class Handler(http.server.BaseHTTPRequestHandler):
            def do_GET(self):
                seen.append((self.path, dict(self.headers)))
                body = json.dumps({'status': 'ok', 'version': '0.3.0'}).encode()
                self.send_response(200)
                self.send_header('Content-Type', 'application/json')
                self.send_header('Content-Length', str(len(body)))
                self.end_headers()
                self.wfile.write(body)

            def log_message(self, *args):
                pass

        server = http.server.ThreadingHTTPServer(('127.0.0.1', 0), Handler)
        thread = threading.Thread(target=server.serve_forever, daemon=True)
        thread.start()
        self.addCleanup(thread.join, 5)
        self.addCleanup(server.server_close)
        self.addCleanup(server.shutdown)
        base = 'http://127.0.0.1:%d/v1' % server.server_address[1]
        with mock.patch.dict(os.environ, {'OPENAI_API_KEY': 'sk-dummy-key-for-tests'}):
            health = sv.probe(base)
        self.assertEqual(health, {'status': 'ok', 'version': '0.3.0'})
        self.assertEqual([path for path, _ in seen], ['/health'])
        headers = {name.lower(): value for name, value in seen[0][1].items()}
        self.assertNotIn('authorization', headers)
        self.assertNotIn('sk-dummy-key-for-tests', json.dumps(headers))

    def test_a_reply_that_is_not_a_json_object_is_none(self):
        for body, status in ((b'<html>nope</html>', 200), (b'[1, 2]', 200),
                             (b'{"status": "ok"}', 503)):
            with httpx.Client(transport=httpx.MockTransport(
                    lambda request, s=status, b=body: httpx.Response(s, content=b))) as http:
                self.assertIsNone(sv._fetch('http://x/health', 1, http), body)
        with httpx.Client(transport=httpx.MockTransport(
                lambda request: httpx.Response(200, json={'status': 'ok'}))) as http:
            self.assertEqual(sv._fetch('http://x/health', 1, http), {'status': 'ok'})


class NeverBlocking(Isolated):
    """The probe must not hold up a dictation (#22): cached, off the calling thread."""

    def setUp(self):
        super().setUp()
        self.release = threading.Event()
        self.started = threading.Event()

        def slow_fetch(url, timeout_s):
            self.started.set()
            self.release.wait(10)
            return {'status': 'ok', 'version': '0.3.0', 'capabilities': ['post_processing']}

        patch = mock.patch.object(sv, '_fetch', slow_fetch)
        patch.start()
        self.addCleanup(patch.stop)
        self.addCleanup(self.release.set)

    def within(self, seconds, function, *args):
        """Run function on a thread; True when it returned within `seconds`."""
        done = threading.Event()
        thread = threading.Thread(target=lambda: (function(*args), done.set()), daemon=True)
        thread.start()
        return done.wait(seconds)

    def test_prefetch_returns_at_once_and_the_answer_arrives_later(self):
        self.assertTrue(self.within(2, sv.prefetch, BASE), 'prefetch waited for /health')
        self.assertTrue(self.started.wait(5), 'the probe did not start')
        self.assertEqual(sv.capabilities(BASE), frozenset(), 'nothing known while it runs')
        self.release.set()
        for _ in range(100):
            if sv.capabilities(BASE):
                break
            threading.Event().wait(0.05)
        self.assertEqual(sv.capabilities(BASE), frozenset({'post_processing'}))

    def test_capabilities_never_probes(self):
        self.assertTrue(self.within(2, sv.capabilities, BASE))
        self.assertFalse(self.started.is_set(), 'capabilities() started a probe')

    def test_one_probe_in_flight_per_base_url(self):
        counted = []
        with mock.patch.object(sv, '_fetch', lambda url, timeout_s: counted.append(url)
                               or self.release.wait(10)):
            sv.prefetch(BASE)
            sv.prefetch(BASE)
            sv.prefetch(BASE)
            self.release.set()
            for _ in range(100):
                if not sv.in_flight(BASE):
                    break
                threading.Event().wait(0.05)
        self.assertEqual(len(counted), 1)


class Warning(Isolated):
    OLD = SNAPSHOT      # a snapshot server: no version key

    def test_the_snapshot_server_warns(self):
        sv.record(BASE, self.OLD)
        self.assertEqual(len(self.notices), 1)
        title, message = self.notices[0]
        self.assertEqual(title, 'WhisperNib')
        self.assertEqual(message, 'The server is older than this app; please update the server.')

    def test_a_plain_whisper_server_does_not_warn(self):
        """#129: whisper.cpp's {"status": "ok"} is not a WhisperNib server, older or not."""
        sv.record(BASE, WHISPER_CPP)
        self.assertEqual(self.notices, [])
        sv.set_notifier(None)           # nothing waits for a notifier either
        sv.record(OTHER, WHISPER_CPP)
        late = []
        sv.set_notifier(lambda title, message: late.append(message))
        self.assertEqual(late, [])

    def test_the_control_the_snapshot_still_warns_in_the_same_run(self):
        sv.record(BASE, WHISPER_CPP)
        sv.record(OTHER, SNAPSHOT)
        self.assertEqual(len(self.notices), 1)

    def test_warning_shown_once_per_base_url(self):
        sv.record(BASE, self.OLD)
        sv.record(BASE, self.OLD)
        sv.record(BASE, {'version': '0.2.0'})
        self.assertEqual(len(self.notices), 1, 'the same server must not warn twice')
        sv.record(OTHER, self.OLD)
        self.assertEqual(len(self.notices), 2, 'another server warns for itself')

    def test_a_patch_mismatch_does_not_warn(self):
        self.APP_VERSION = '0.3.1'
        sv.record(BASE, {'version': '0.3.0', 'capabilities': []})
        self.assertEqual(self.notices, [])

    def test_a_supported_or_unknown_server_does_not_warn(self):
        sv.record(BASE, {'version': '0.3.0'})
        sv.record(OTHER, None)
        self.assertEqual(self.notices, [])

    def test_a_dev_build_never_warns(self):
        self.APP_VERSION = 'dev (a1b2c3d)'
        sv.record(BASE, self.OLD)
        self.assertEqual(self.notices, [])

    def test_a_warning_raised_before_a_notifier_exists_is_delivered_when_one_is_set(self):
        sv.reset()          # no notifier
        sv.record(BASE, self.OLD)
        late = []
        sv.set_notifier(lambda title, message: late.append(message))
        self.assertEqual(late, ['The server is older than this app; please update the server.'])
        sv.record(BASE, self.OLD)
        self.assertEqual(len(late), 1)

    def test_a_failing_notifier_does_not_break_the_probe(self):
        def boom(title, message):
            raise RuntimeError('no tray')

        sv.set_notifier(boom)
        sv.record(BASE, self.OLD)       # must not raise
        self.assertEqual(sv.capabilities(BASE), frozenset())


class CapabilityRules(Isolated):
    def test_capabilities_come_from_the_cached_health(self):
        sv.record(BASE, {'version': '0.3.0', 'capabilities': ['hotwords', 'post_processing']})
        self.assertEqual(sv.capabilities(BASE), frozenset({'hotwords', 'post_processing'}))

    def test_a_snapshot_or_malformed_health_has_none(self):
        sv.record(BASE, {'status': 'ok'})
        sv.record(OTHER, {'version': '0.3.0', 'capabilities': 'post_processing'})
        self.assertEqual(sv.capabilities(BASE), frozenset())
        self.assertEqual(sv.capabilities(OTHER), frozenset())

    def test_what_a_server_that_is_not_ours_lists_is_not_read(self):
        # #129: capabilities and an account advert are read from a WhisperNib server only
        advert = {'url': 'https://accounts.example.com', 'app_sign_in': True}
        sv.record(BASE, {'status': 'ok', 'capabilities': ['post_processing'], 'accounts': advert})
        self.assertEqual(sv.capabilities(BASE), frozenset())
        self.assertIsNone(sv.accounts(BASE))
        sv.record(OTHER, {'version': '0.3.0', 'capabilities': ['post_processing'],
                          'accounts': advert})                     # the control: ours is read
        self.assertEqual(sv.capabilities(OTHER), frozenset({'post_processing'}))
        self.assertEqual(sv.accounts(OTHER), advert)

    def test_non_string_capabilities_are_dropped(self):
        sv.record(BASE, {'version': '0.3.0', 'capabilities': ['post_processing', 7, None]})
        self.assertEqual(sv.capabilities(BASE), frozenset({'post_processing'}))


class AccountsAdvert(Isolated):
    """#48: /health may name the account service (`accounts`), where the app signs in."""

    GOOD = {'url': 'https://whisper.example.com', 'app_sign_in': True}

    def test_the_accounts_object_is_kept_beside_the_capabilities(self):
        sv.record(BASE, {'version': '0.3.0', 'capabilities': ['accounts'], 'accounts': self.GOOD})
        self.assertEqual(sv.accounts(BASE), self.GOOD)
        self.assertEqual(sv.capabilities(BASE), frozenset({'accounts'}))

    def test_a_health_without_accounts_gives_none(self):
        sv.record(BASE, {'version': '0.3.0', 'capabilities': []})
        self.assertIsNone(sv.accounts(BASE))

    def test_a_malformed_accounts_gives_none_and_no_exception(self):
        for bad in ('https://whisper.example.com', ['x'], 7, None, {}, {'url': 7},
                    {'url': ''}, {'url': None, 'app_sign_in': True},
                    {'url': 'https://whisper.example.com', 'app_sign_in': 'yes'}):
            sv.reset()
            sv.record(BASE, {'version': '0.3.0', 'accounts': bad})
            self.assertIsNone(sv.accounts(BASE), bad)

    def test_app_sign_in_may_be_false_and_is_reported_as_it_is(self):
        sv.record(BASE, {'version': '0.3.0',
                         'accounts': {'url': 'https://whisper.example.com', 'app_sign_in': False}})
        self.assertEqual(sv.accounts(BASE),
                         {'url': 'https://whisper.example.com', 'app_sign_in': False})

    def test_an_unknown_server_the_openai_api_and_a_failed_probe_have_none(self):
        self.assertIsNone(sv.accounts(BASE))
        self.assertIsNone(sv.accounts('https://api.openai.com/v1'))
        sv.record(OTHER, None)
        self.assertIsNone(sv.accounts(OTHER))

    def test_accounts_never_probes(self):
        with mock.patch.object(sv, '_fetch', side_effect=AssertionError('probed')):
            self.assertIsNone(sv.accounts(BASE))

    def test_extra_keys_of_the_object_are_not_passed_on(self):
        sv.record(BASE, {'version': '0.3.0',
                         'accounts': {**self.GOOD, 'secret_thing': 'x'}})
        self.assertEqual(sv.accounts(BASE), self.GOOD)


# ---------------------------------------------------------------------------------------------
# transcribe_api / transcribe against a fake server
# ---------------------------------------------------------------------------------------------

HEALTH_WITH_PP = {'status': 'ok', 'version': '0.3.0', 'ready': True,
                  'capabilities': ['hotwords', 'post_processing']}
CONTENT_KEYS = {'opencc_config', 'opencc_keep', 'replacements', 'fullwidth_comma',
                'numerals_to_digits', 'exclamation_to_period', 'collapse_punctuation',
                'cjk_latin_spacing'}
TYPING_KEYS = {'remove_trailing_period', 'add_trailing_space', 'remove_capitalization'}
CONTENT_STEPS = tr.postprocess.content_steps      # what the fake server runs: the real thing


class FakeServer:
    """The transcription endpoint of a 0.3.0 gateway (or of a snapshot server).

    It recognises `raw`; when the request carries `post_processing` and `honours` is true it
    runs the real content steps over it, as the gateway does, and answers {text, raw_text}.
    """

    def __init__(self, raw, honours=True, server_timing=None, status=200):
        self.raw = raw
        self.honours = honours
        self.server_timing = server_timing    # the Server-Timing header of every reply, if any
        self.status = status
        self.requests = []
        self.options = None         # the post_processing object of the last request

    def parts(self, request):
        from email.parser import BytesParser
        from email.policy import HTTP
        head = b'Content-Type: ' + request.headers['content-type'].encode() + b'\r\n\r\n'
        message = BytesParser(policy=HTTP).parsebytes(head + request.content)
        return {part.get_param('name', header='content-disposition'):
                part.get_payload(decode=True) for part in message.iter_parts()}

    def reply(self, body):
        headers = {'Server-Timing': self.server_timing} if self.server_timing else {}
        if self.status != 200:
            return httpx.Response(self.status, json={'error': {'message': 'x'}}, headers=headers)
        return httpx.Response(200, json=body, headers=headers)

    def handler(self, request):
        self.requests.append(request)
        parts = self.parts(request)
        if 'post_processing' in parts and self.honours:
            self.options = json.loads(parts['post_processing'].decode('utf-8'))
            return self.reply({'text': CONTENT_STEPS(self.raw, self.options),
                               'raw_text': self.raw})
        return self.reply({'text': self.raw})


class Dictation(Isolated):
    """The real transcribe_api / transcribe with the OpenAI SDK on a mock transport."""

    def setUp(self):
        super().setUp()
        cm = ConfigManager()
        cm.schema = cm.load_config_schema()
        cm.config = cm.load_default_config()
        self.mo = cm.config['model_options']
        self.pp = cm.config['post_processing']
        cm.config['misc']['save_recordings'] = 0
        self.mo['use_api'] = True
        self.mo['api'].update(model='whisper-1', base_url=BASE)
        self.mo['common'].update(language='zh', hotwords=None)
        self.pp.update(opencc_config='off', opencc_keep=[], replacements=[],
                       exclamation_to_period=False, collapse_punctuation=False,
                       cjk_latin_spacing=False, remove_trailing_period=False,
                       add_trailing_space=False, remove_capitalization=False)
        self.console = []
        for patch in (mock.patch.object(ConfigManager, '_instance', cm),
                      mock.patch.object(ConfigManager, 'console_print',
                                        lambda m: self.console.append(m)),
                      mock.patch.dict(os.environ, {'OPENAI_API_KEY': 'dummy-key-for-tests'})):
            patch.start()
            self.addCleanup(patch.stop)

    def serve(self, raw, honours=True, **server_options):
        server = FakeServer(raw, honours, **server_options)

        def factory(**kwargs):
            return openai.OpenAI(**kwargs, http_client=httpx.Client(
                transport=httpx.MockTransport(server.handler)))

        patch = mock.patch.object(tr, 'OpenAI', factory)
        patch.start()
        self.addCleanup(patch.stop)
        return server

    def dictate(self, server, base_url=BASE):
        self.mo['api']['base_url'] = base_url
        return tr.transcribe(AUDIO)

    def content_calls(self):
        """A spy on the content steps the APP runs (the fake server keeps its own reference)."""
        spy = mock.Mock(wraps=CONTENT_STEPS)
        patch = mock.patch.object(tr.postprocess, 'content_steps', spy)
        patch.start()
        self.addCleanup(patch.stop)
        return spy


class SnapshotServer(Dictation):
    def test_snapshot_health_is_server_older_and_local_postprocessing(self):
        self.pp.update(replacements=['a=>ab'], add_trailing_space=True)
        server = self.serve('a')
        sv.record(BASE, SNAPSHOT)                  # a snapshot: no version, no capabilities
        calls = self.content_calls()
        text = self.dictate(server)
        self.assertEqual(text, 'ab ')
        self.assertEqual(calls.call_count, 1, 'the content steps ran locally, once')
        self.assertNotIn('post_processing', server.parts(server.requests[0]))
        self.assertEqual(len(self.notices), 1, 'the older server was announced')
        self.assertEqual(sv.classify(self.APP_VERSION, SNAPSHOT), 'server_older')

    def test_a_plain_whisper_server_is_dictated_to_without_a_notice(self):
        """#129: whisper.cpp's answer: local post-processing as with any server that sends no
        capabilities, and nothing said about the server being old."""
        self.pp.update(replacements=['a=>ab'], add_trailing_space=True)
        server = self.serve('a')
        sv.record(BASE, WHISPER_CPP)
        calls = self.content_calls()
        self.assertEqual(self.dictate(server), 'ab ')
        self.assertEqual(calls.call_count, 1)
        self.assertNotIn('post_processing', server.parts(server.requests[0]))
        self.assertEqual(self.notices, [])
        self.assertEqual(sv.capabilities(BASE), frozenset())

    def test_a_server_without_the_capability_gets_no_extension_and_no_warning(self):
        self.pp.update(replacements=['a=>ab'])
        server = self.serve('a')
        sv.record(BASE, {'status': 'ok', 'version': '0.3.0', 'capabilities': ['hotwords']})
        self.assertEqual(self.dictate(server), 'ab')
        self.assertNotIn('post_processing', server.parts(server.requests[0]))
        self.assertEqual(self.notices, [])

    def test_an_unprobed_or_unreachable_server_behaves_exactly_as_before(self):
        self.pp.update(replacements=['a=>ab'], add_trailing_space=True)
        server = self.serve('a')
        self.assertEqual(self.dictate(server), 'ab ')      # nothing probed yet
        sv.record(BASE, None)                               # a probe that failed
        self.assertEqual(self.dictate(server), 'ab ')
        for request in server.requests:
            self.assertNotIn('post_processing', server.parts(request))
        self.assertEqual(self.notices, [])

    def test_openai_base_url_gets_no_extension_whatever_the_cache_says(self):
        self.pp.update(replacements=['a=>ab'])
        server = self.serve('a')
        openai_url = 'https://api.openai.com/v1'
        sv.record(openai_url, HEALTH_WITH_PP)               # a poisoned cache must not matter
        self.assertEqual(self.dictate(server, openai_url), 'ab')
        names = set(server.parts(server.requests[0]))
        self.assertFalse(names & {'post_processing', 'hotwords', 'vad_filter'}, names)


class RequestTiming(Dictation):
    """#47: a `traceparent` with each request to a self-hosted server, and the reply's
    `Server-Timing` split against the app's own monotonic total."""

    def setUp(self):
        super().setUp()
        api_timing.take()                       # nothing left by another test on this thread
        self.addCleanup(api_timing.take)

    def total_of(self, seconds):
        """The app's monotonic clock: the request takes `seconds`."""
        patch = mock.patch.object(tr, 'time', SimpleNamespace(
            monotonic=iter([10.0, 10.0 + seconds]).__next__))
        patch.start()
        self.addCleanup(patch.stop)

    def test_a_self_hosted_server_gets_a_valid_traceparent_per_dictation(self):
        server = self.serve('a')
        self.dictate(server)
        self.dictate(server)
        sent = [request.headers.get('traceparent') for request in server.requests]
        parsed = [api_timing.parse_traceparent(value) for value in sent]
        self.assertTrue(all(parsed), sent)
        self.assertNotEqual(parsed[0].trace_id, parsed[1].trace_id)

    def test_the_retries_of_one_dictation_share_its_trace(self):
        # the SDK resends the same headers: one trace id however many attempts it took
        calls = []

        def flaky(request):
            calls.append(request.headers['traceparent'])
            if len(calls) == 1:
                return httpx.Response(503, json={'error': {'message': 'busy'}})
            return httpx.Response(200, json={'text': 'a'})

        patch = mock.patch.object(tr, 'OpenAI', lambda **kwargs: openai.OpenAI(
            **kwargs, http_client=httpx.Client(transport=httpx.MockTransport(flaky))))
        patch.start()
        self.addCleanup(patch.stop)
        with mock.patch('time.sleep'):
            tr.transcribe_api(AUDIO)
        self.assertEqual(len(calls), 2)
        self.assertEqual(calls[0], calls[1])

    def test_openai_itself_gets_no_traceparent(self):
        server = self.serve('a', server_timing='queue;dur=1, decode;dur=2')
        self.dictate(server, 'https://api.openai.com/v1')
        self.assertNotIn('traceparent', server.requests[0].headers)
        self.assertIsNone(api_timing.take(), 'OpenAI is not told about, or timed against, a trace')

    def test_the_total_is_split_into_network_queue_and_decode(self):
        server = self.serve('a', server_timing='queue;dur=100, decode;dur=1900')
        self.total_of(2.5)
        self.assertEqual(self.dictate_api(server), 'a')
        timing = api_timing.take()
        sent = api_timing.parse_traceparent(server.requests[0].headers['traceparent'])
        self.assertEqual(timing.trace_id, sent.trace_id)
        self.assertEqual(timing.total_s, 2.5)
        self.assertAlmostEqual(timing.queue_s, 0.1)
        self.assertAlmostEqual(timing.decode_s, 1.9)
        self.assertAlmostEqual(timing.network_s, 0.5)

    def test_the_decode_note_names_the_trace_and_the_split(self):
        server = self.serve('a', server_timing='queue;dur=100, decode;dur=1900')
        self.total_of(2.5)
        self.dictate_api(server)
        note = decode_log.take_note()
        self.assertEqual(note['trace_id'], api_timing.take().trace_id)
        self.assertEqual((note['total_s'], note['queue_s'], note['decode_s'], note['network_s']),
                         (2.5, 0.1, 1.9, 0.5))
        self.assertEqual(note['backend'], 'api', 'the note keeps what it had')

    def test_the_console_line_gives_the_trace_id_for_a_dictation_nothing_was_saved_for(self):
        server = self.serve('a', server_timing='queue;dur=100, decode;dur=1900')
        self.total_of(2.5)
        self.dictate_api(server)
        line = [m for m in self.console if 'trace' in m.lower()]
        self.assertEqual(len(line), 1, self.console)
        self.assertIn(api_timing.take().trace_id, line[0])

    def test_a_server_without_server_timing_still_gives_the_total_and_the_trace(self):
        server = self.serve('a')
        self.total_of(1.25)
        self.dictate_api(server)
        timing = api_timing.take()
        self.assertEqual(timing.total_s, 1.25)
        self.assertIsNone(timing.network_s)
        self.assertIsNone(timing.queue_s)
        self.assertIsNotNone(timing.trace_id)

    def test_a_failed_request_leaves_no_timing_and_a_stale_one_is_dropped(self):
        ok = self.serve('a', server_timing='queue;dur=1, decode;dur=2')
        self.dictate_api(ok)                    # leaves a note
        self.serve('a', status=500)
        self.mo['api']['base_url'] = BASE
        with mock.patch('time.sleep'), self.assertRaises(openai.APIStatusError):
            tr.transcribe(AUDIO)
        self.assertIsNone(api_timing.take())

    def dictate_api(self, server):
        self.mo['api']['base_url'] = BASE
        return tr.transcribe_api(AUDIO)


class ServerPostProcessing(Dictation):
    def setUp(self):
        super().setUp()
        sv.record(BASE, HEALTH_WITH_PP)

    def test_server_processed_text_gets_only_typing_steps(self):
        # a=>ab is not idempotent: run twice it gives 'abb'
        self.pp.update(replacements=['a=>ab'], add_trailing_space=True)
        server = self.serve('a')
        calls = self.content_calls()
        self.assertEqual(self.dictate(server), 'ab ')
        self.assertEqual(calls.call_count, 0, 'the app ran a content step the server had run')
        self.assertEqual(server.options['replacements'], ['a=>ab'])

    def test_typing_steps_still_run_in_the_app(self):
        self.pp.update(remove_trailing_period=True, add_trailing_space=True,
                       remove_capitalization=True)
        server = self.serve('Hello.')
        self.assertEqual(self.dictate(server), 'hello ')
        self.assertFalse(TYPING_KEYS & set(server.options), 'typing steps are not sent')

    def test_only_the_content_steps_are_sent_with_their_settings(self):
        self.pp.update(opencc_config='s2twp', opencc_keep=['软件'], replacements=['a=>b'],
                       exclamation_to_period=True, collapse_punctuation=True,
                       cjk_latin_spacing=True)
        server = self.serve('a')
        with mock.patch.object(postprocess, '_opencc_converter', lambda name: (lambda t: t)), \
                mock.patch.object(postprocess, 'convert_keeping', lambda t, c, k: t):
            self.dictate(server)
        self.assertEqual(set(server.options), CONTENT_KEYS)
        self.assertEqual(server.options, {
            'opencc_config': 's2twp', 'opencc_keep': ['软件'], 'replacements': ['a=>b'],
            'fullwidth_comma': True,     # on by default
            'numerals_to_digits': True,  # on by default (#5)
            'exclamation_to_period': True, 'collapse_punctuation': True,
            'cjk_latin_spacing': True})

    def test_each_content_step_runs_exactly_once_in_both_modes(self):
        """The same recognition gives the same text whether the server or the app post-processes
        it, and the app's own content steps run once in one mode and not at all in the other."""
        self.pp.update(replacements=['a=>ab', '你好=>您好'], exclamation_to_period=True,
                       collapse_punctuation=True, cjk_latin_spacing=True,
                       remove_trailing_period=True, add_trailing_space=True,
                       remove_capitalization=True)
        raw = ' Aa!! 你好abc，，Wow!! '
        results = {}
        for mode, health in (('server', HEALTH_WITH_PP), ('local', {'status': 'ok'})):
            sv.reset()
            sv.record(BASE, health)
            server = self.serve(raw)
            calls = self.content_calls()
            results[mode] = (self.dictate(server), calls.call_count)
            self.assertEqual('post_processing' in server.parts(server.requests[0]),
                             mode == 'server')
        self.assertEqual(results['server'][0], results['local'][0])
        self.assertEqual(results['server'][1], 0, 'server mode: the app ran a content step')
        self.assertEqual(results['local'][1], 1, 'local mode: the content steps ran once')
        self.assertTrue(results['local'][0].endswith(' '))

    def test_raw_text_is_kept_on_the_result(self):
        self.pp.update(replacements=['a=>ab'])
        self.serve(' a ')
        result = tr.transcribe_api(AUDIO)
        self.assertEqual(result, 'ab')
        self.assertEqual(result.raw_text, ' a ')
        self.assertIsInstance(result, str)

    def test_a_server_that_did_not_process_is_processed_locally(self):
        # the capability was listed but the reply has no raw_text: the contract says that means
        # the text was not processed, so the app must not trust it
        self.pp.update(replacements=['a=>ab'], add_trailing_space=True)
        server = self.serve('a', honours=False)
        calls = self.content_calls()
        self.assertEqual(self.dictate(server), 'ab ')
        self.assertEqual(calls.call_count, 1)

    def test_post_process_transcription_skips_the_content_steps_for_a_server_text(self):
        self.pp.update(replacements=['a=>ab'], add_trailing_space=True)
        calls = self.content_calls()
        self.assertEqual(tr.post_process_transcription(tr.ServerProcessedText('ab', 'a')), 'ab ')
        self.assertEqual(calls.call_count, 0)
        self.assertEqual(tr.post_process_transcription('a'), 'ab ')
        self.assertEqual(calls.call_count, 1)

    def test_a_plain_str_from_an_engine_is_never_taken_for_server_text(self):
        self.pp.update(replacements=['a=>ab'])
        self.assertEqual(tr.post_process_transcription('a'), 'ab')


class NeverBlocksDictation(Dictation):
    def test_a_slow_health_does_not_hold_up_a_dictation(self):
        release = threading.Event()
        started = threading.Event()

        def slow(url, timeout_s):
            started.set()
            release.wait(10)
            return HEALTH_WITH_PP

        self.addCleanup(release.set)
        self.pp.update(replacements=['a=>ab'])
        server = self.serve('a')
        result = []
        with mock.patch.object(sv, '_fetch', slow):
            sv.prefetch(BASE)
            self.assertTrue(started.wait(5))
            worker = threading.Thread(target=lambda: result.append(tr.transcribe(AUDIO)),
                                      daemon=True)
            worker.start()
            worker.join(5)
            self.assertFalse(worker.is_alive(), 'the dictation waited for /health')
        self.assertEqual(result, ['ab'])
        self.assertNotIn('post_processing', server.parts(server.requests[0]))

    def test_dictating_never_starts_a_probe_by_itself(self):
        # tests and tools that call transcribe_api() must not make network calls to /health
        self.pp.update(replacements=['a=>ab'])
        server = self.serve('a')

        def fetch(url, timeout_s):
            self.fail('transcribe_api probed %s' % url)

        with mock.patch.object(sv, '_fetch', fetch):
            self.assertEqual(self.dictate(server), 'ab')
        self.assertFalse(sv.in_flight(BASE))


class MainWiring(Isolated):
    """main.py: when the probe starts and where the warning is shown."""

    def setUp(self):
        super().setUp()
        from PySide6.QtWidgets import QApplication
        self.app = QApplication.instance() or QApplication(sys.argv)
        from whisperwriter import main
        self.main = main
        cm = ConfigManager()
        cm.schema = cm.load_config_schema()
        cm.config = cm.load_default_config()
        self.mo = cm.config['model_options']
        patch = mock.patch.object(ConfigManager, '_instance', cm)
        patch.start()
        self.addCleanup(patch.stop)

    def prefetched(self, **api):
        with mock.patch.object(sv, 'prefetch') as prefetch:
            self.main._prefetch_server_version()
        return [call.args for call in prefetch.call_args_list]

    def test_an_api_server_is_probed(self):
        self.mo['use_api'] = True
        self.mo['api']['base_url'] = BASE
        self.assertEqual(self.prefetched(), [(BASE,)])

    def test_a_local_engine_probes_nothing(self):
        self.mo['use_api'] = False
        self.mo['api']['base_url'] = BASE
        self.assertEqual(self.prefetched(), [])

    def test_the_warning_is_shown_on_the_tray_and_the_rec_label(self):
        host = self.main.WhisperWriterApp.__new__(self.main.WhisperWriterApp)
        host.tray = mock.Mock()
        host.rec_indicator = mock.Mock()
        with mock.patch('builtins.print'):
            host.announce_server_notice('WhisperNib', 'older')
        host.tray.show_message.assert_called_once_with('WhisperNib', 'older')
        call = host.rec_indicator.show_notice.call_args
        self.assertEqual(call.args[0], 'older')
        self.assertEqual(call.kwargs['icon'], 'warning-circle')

    def test_the_warning_survives_a_host_without_a_status_indicator(self):
        host = self.main.WhisperWriterApp.__new__(self.main.WhisperWriterApp)
        host.tray = mock.Mock()
        host.rec_indicator = None
        with mock.patch('builtins.print'):
            host.announce_server_notice('WhisperNib', 'older')
        host.tray.show_message.assert_called_once()


if __name__ == '__main__':
    unittest.main()
