# Copyright 2026 Iblis Lin <iblis@apache.org>
# SPDX-License-Identifier: Apache-2.0
"""
The gateway core (server/gateway/, server plan Task 10; #18, #19, #22): /health, /v1/models, the
proxy to the decoding upstream with the per-backend field mapping, and the server-side
post-processing.

No GPU, no network, no Docker: the upstreams are in-process fakes behind httpx.MockTransport that
behave as the spike measured speaches v0.8.3 and LocalAI v5.2.0
(docs/server-spike-report.md, "Field matrix"): speaches needs `model`, turns VAD on when the
request has no vad_filter, honours hotwords and vad_filter, answers a bad key with 403 and a 422
that echoes the field value; LocalAI calls the text format `txt` (400 for `text`), ignores the
extension fields and answers a bad key with 401 and an integer code.

The gateway's dependencies live in server/requirements-dev.txt, not in the app's venv. Without
them this module skips (the app's suite runs without them); CI's gateway-unit job sets
REQUIRE_GATEWAY_DEPS=1, which turns the skip into a failure there.

Run: ~/venv/whisper-nib-gateway/bin/python -m unittest tests.test_gateway_core -v
"""
import os
import sys
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import sandboxed  # noqa: E402,F401
import io
import json
import logging
import os
import socket
import subprocess
import sys
import tempfile
import threading
import time
import unittest
import wave
from email.parser import BytesParser
from email.policy import HTTP
from unittest import mock

REPO = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
for _p in (os.path.join(REPO, 'server'), os.path.join(REPO, 'src'), REPO):
    if _p not in sys.path:
        sys.path.insert(0, _p)

# The app's venv lacks the gateway's dependencies. A module-level SkipTest would crash
# tools/run_tests_parallel.py (it imports modules by name, which does not turn SkipTest into a
# skip), so every case class below inherits a class-level skip instead.
MISSING = None
try:
    import fastapi  # noqa: F401
    import httpx
    import uvicorn
    from fastapi.testclient import TestClient

    from gateway import app as gateway_app
    from gateway import backends, config, version
except ImportError as _missing:
    if os.environ.get('REQUIRE_GATEWAY_DEPS') == '1':
        raise
    MISSING = ('gateway dependencies missing (%s); install server/requirements-dev.txt, see the '
               'module docstring' % _missing.name)

JFK = ('And so, my fellow Americans, ask not what your country can do for you, '
       'ask what you can do for your country.')
KEY = 'test-gateway-key-0123456789'
UPSTREAM_KEY = 'upstream-secret-key'
SPEACHES_MODEL = 'Systran/faster-whisper-tiny'
LOCALAI_MODEL = 'whisper-tiny'
DSL_CASES = os.path.join(REPO, 'tests', 'replacements_dsl_cases.json')


def tiny_wav(seconds=0.2):
    buf = io.BytesIO()
    with wave.open(buf, 'wb') as w:
        w.setnchannels(1)
        w.setsampwidth(2)
        w.setframerate(16000)
        w.writeframes(b'\0\0' * int(16000 * seconds))
    return buf.getvalue()


def parse_form(request):
    """The multipart form of an httpx.Request as {name: str or bytes}, parsed with the stdlib
    email parser as tests/fake_whisper_server.py does."""
    head = ('Content-Type: %s\r\n\r\n' % request.headers['content-type']).encode('latin-1')
    message = BytesParser(policy=HTTP).parsebytes(head + request.content)
    form = {}
    for part in message.iter_parts():
        name = part.get_param('name', header='content-disposition')
        payload = part.get_payload(decode=True)
        form[name] = payload if part.get_filename() else payload.decode('utf-8')
    return form


class FakeSpeaches:
    """speaches v0.8.3 as measured: global key check (403, non-Error body), /health 'OK' behind
    the key, `model` required (422), vad_filter parsed as a bool (422 echoing the value), the
    text format honoured."""

    def __init__(self, text=JFK, echo_422=None):
        self.text = text
        self.echo_422 = echo_422     # when set: answer every transcription with a 422 echoing it
        self.forms = []

    def __call__(self, request):
        if request.headers.get('authorization') != 'Bearer ' + UPSTREAM_KEY:
            return httpx.Response(403, json={'detail': 'Not authenticated'})
        path = request.url.path
        if path == '/health':
            return httpx.Response(200, text='OK')
        if path == '/v1/models':
            return httpx.Response(200, json={'object': 'list', 'data': [
                {'id': SPEACHES_MODEL, 'object': 'model', 'owned_by': 'Systran'}]})
        if path == '/v1/audio/transcriptions':
            form = parse_form(request)
            self.forms.append(form)
            if self.echo_422 is not None:
                return httpx.Response(422, json={'detail': [
                    {'loc': ['body', 'prompt'], 'msg': 'bad', 'input': self.echo_422}]})
            if 'model' not in form:
                return httpx.Response(422, json={'detail': [
                    {'loc': ['body', 'model'], 'msg': 'Field required', 'input': None}]})
            if form['model'] != SPEACHES_MODEL:
                return httpx.Response(404, json={'detail': 'Model not found'})
            vad = form.get('vad_filter', 'true')
            if vad not in ('true', 'false'):
                return httpx.Response(422, json={'detail': [
                    {'loc': ['body', 'vad_filter'], 'msg': 'bool', 'input': vad}]})
            if form.get('response_format') == 'text':
                return httpx.Response(200, text=self.text)
            return httpx.Response(200, json={'text': self.text})
        return httpx.Response(404, json={'detail': 'Not Found'})


class FakeLocalAI:
    """LocalAI v5.2.0 as measured: 401 with an integer code, /readyz public, `txt` not `text`
    (400 for `text`), extension fields ignored, `model` optional."""

    def __init__(self, text=JFK):
        self.text = text
        self.forms = []

    def __call__(self, request):
        path = request.url.path
        if path == '/readyz':
            return httpx.Response(200)
        if request.headers.get('authorization') != 'Bearer ' + UPSTREAM_KEY:
            return httpx.Response(401, json={'error': {
                'code': 401, 'message': 'An authentication key is required',
                'type': 'invalid_request_error'}})
        if path == '/v1/models':
            return httpx.Response(200, json={'object': 'list', 'data': [
                {'id': LOCALAI_MODEL, 'object': 'model'}]})
        if path == '/v1/audio/transcriptions':
            form = parse_form(request)
            self.forms.append(form)
            fmt = form.get('response_format', 'json')
            if fmt == 'txt':
                return httpx.Response(200, text=self.text)
            if fmt != 'json':
                return httpx.Response(400, json={'error': {
                    'code': 400, 'message': 'invalid response_format', 'type': ''}})
            return httpx.Response(200, json={'segments': [], 'text': self.text})
        return httpx.Response(404)


def make_settings(tmp, **overrides):
    key_file = os.path.join(tmp, 'keys')
    with open(key_file, 'w', encoding='utf-8') as f:
        f.write(KEY + '\n')
    values = {'backend': 'fake', 'key_file': key_file, 'max_upload_bytes': 25 * 1024 * 1024}
    values.update(overrides)
    return config.Settings(_env_file=None, **values)


def auth(key=KEY):
    return {'Authorization': 'Bearer ' + key}


def post(client, fields=None, audio=None, key=KEY, filename='a.wav'):
    files = {'file': (filename, tiny_wav() if audio is None else audio, 'audio/wav')}
    data = dict(fields or {})
    pp = data.pop('post_processing', None)
    if pp is not None:
        files['post_processing'] = (None, json.dumps(pp), 'application/json')
    headers = auth(key) if key is not None else {}
    return client.post('/v1/audio/transcriptions', data=data, files=files, headers=headers)


@unittest.skipIf(MISSING, MISSING)
class GatewayCase(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.tmp = self._tmp.name
        self.addCleanup(self._tmp.cleanup)

    def client(self, backend, **settings):
        app = gateway_app.create_app(make_settings(self.tmp, **settings), backend)
        client = TestClient(app)
        client.__enter__()
        self.addCleanup(client.__exit__, None, None, None)
        return client

    def speaches(self, upstream=None, default_model=SPEACHES_MODEL):
        upstream = upstream or FakeSpeaches()
        return upstream, backends.SpeachesBackend(
            'http://speaches.invalid', api_key=UPSTREAM_KEY, default_model=default_model,
            transport=httpx.MockTransport(upstream))

    def localai(self, upstream=None):
        upstream = upstream or FakeLocalAI()
        return upstream, backends.LocalAIBackend(
            'http://localai.invalid', api_key=UPSTREAM_KEY, transport=httpx.MockTransport(upstream))


# ---- /health and the version ----------------------------------------------------------------

class HealthTest(GatewayCase):
    def test_health_reports_gateway_version_not_upstream(self):
        _, backend = self.speaches()
        reply = self.client(backend).get('/health')
        self.assertEqual(reply.status_code, 200)
        body = reply.json()
        self.assertEqual(body['status'], 'ok')
        self.assertEqual(body['version'], version.VERSION)
        self.assertRegex(body['version'], r'^\d+\.\d+\.\d+(-rc\.\d+)?$')
        self.assertNotIn('0.8.3', json.dumps(body))
        self.assertTrue(body['ready'])
        self.assertEqual(sorted(body['capabilities']), ['hotwords', 'post_processing', 'vad_filter'])

    def test_version_from_pyproject_when_not_baked(self):
        import tomllib
        with open(os.path.join(REPO, 'pyproject.toml'), 'rb') as f:
            expected = tomllib.load(f)['project']['version']
        self.assertEqual(version.resolve_version({}), expected)

    def test_version_from_image_build_env(self):
        self.assertEqual(version.resolve_version({'WHISPERNIB_VERSION': '0.3.0'}), '0.3.0')

    def test_version_env_must_be_semver(self):
        with self.assertRaises(ValueError):
            version.resolve_version({'WHISPERNIB_VERSION': 'v5.2.0 (238b1cbd)'})

    def test_version_env_accepts_a_release_candidate(self):
        # The publish job derives the image's version from a win-vX.Y.Z-rc.N tag and bakes it in
        # as WHISPERNIB_VERSION; a gateway that refused it would crash-loop at start.
        for value in ('0.3.0-rc.1', '0.3.0-rc.12', '10.20.30-rc.0'):
            self.assertEqual(version.resolve_version({'WHISPERNIB_VERSION': value}), value)

    def test_version_env_accepts_exactly_the_release_tag_forms(self):
        # server.yml `Plan the release` allows X.Y.Z and X.Y.Z-rc.N and nothing else.
        for value in ('0.3.0-beta', '0.3.0-rc', '0.3.0-rc.', '0.3.0-rc.1.2', '0.3.0-rc.x',
                      '0.3.0-RC.1', '0.3.0+build', '0.3', '0.3.', 'v0.3.0', 'win-v0.3.0',
                      '0.3.0\n', ' 0.3.0', '0.3.0 ', '', '1.2.3.4'):
            with self.assertRaises(ValueError, msg=repr(value)):
                version.resolve_version({'WHISPERNIB_VERSION': value})

    def test_health_reports_the_full_release_candidate_string(self):
        _, backend = self.speaches()
        with mock.patch.object(gateway_app, 'VERSION', '0.3.0-rc.1'):
            body = self.client(backend).get('/health').json()
        self.assertEqual(body['version'], '0.3.0-rc.1')

    def test_localai_capabilities_list_no_extension_field(self):
        _, backend = self.localai()
        body = self.client(backend).get('/health').json()
        self.assertEqual(body['capabilities'], ['post_processing'])
        self.assertTrue(body['ready'])

    def test_health_without_an_accounts_url_has_no_accounts_member_or_capability(self):
        # the body is what it was before #48: nothing is advertised unless the operator asked
        # (`quick`: #357)
        _, backend = self.speaches()
        body = self.client(backend).get('/health').json()
        self.assertEqual(set(body), {'status', 'version', 'ready', 'capabilities', 'quick'})
        self.assertIs(body['quick'], True)
        self.assertNotIn('accounts', body['capabilities'])
        for empty in ('', None):          # Compose without the overlay passes nothing / empty
            with self.subTest(value=empty):
                body = self.client(backend, accounts_url=empty).get('/health').json()
                self.assertNotIn('accounts', body)
                self.assertNotIn('accounts', body['capabilities'])

    def test_health_advertises_the_account_service(self):
        _, backend = self.speaches()
        body = self.client(backend, accounts_url='https://whisper.example.com').get('/health').json()
        self.assertEqual(body['accounts'], {'url': 'https://whisper.example.com',
                                            'app_sign_in': True})
        self.assertEqual(body['capabilities'],
                         ['accounts', 'hotwords', 'post_processing', 'vad_filter'])
        self.assertEqual(set(body), {'status', 'version', 'ready', 'capabilities', 'quick',
                                     'accounts'})

    def test_the_advertised_account_address_is_the_origin_only(self):
        _, backend = self.speaches()
        for given in ('https://whisper.example.com/', 'https://whisper.example.com:8443'):
            with self.subTest(given=given):
                body = self.client(backend, accounts_url=given).get('/health').json()
                self.assertEqual(body['accounts']['url'], given.rstrip('/'))

    def test_a_loopback_account_address_may_be_http(self):
        _, backend = self.speaches()
        body = self.client(backend, accounts_url='http://127.0.0.1:8002').get('/health').json()
        self.assertEqual(body['accounts']['url'], 'http://127.0.0.1:8002')

    def test_the_gateway_refuses_an_account_address_that_is_not_https_without_a_path(self):
        _, backend = self.speaches()
        for bad in ('http://whisper.example.com', 'whisper.example.com',
                    'https://whisper.example.com/keys', 'http://127.0.0.1.nip.io',
                    'https://', 'ftp://whisper.example.com', 'https://a.example.com/x?y=1'):
            with self.subTest(accounts_url=bad), self.assertRaises(gateway_app.KeyConfigError) as ctx:
                gateway_app.create_app(make_settings(self.tmp, accounts_url=bad), backend)
            self.assertIn('accounts_url', str(ctx.exception).lower().replace('whispernib_', ''))

    def test_health_not_ready_when_upstream_down(self):
        def down(request):
            raise httpx.ConnectError('refused', request=request)
        backend = backends.SpeachesBackend('http://speaches.invalid', api_key=UPSTREAM_KEY,
                                           transport=httpx.MockTransport(down))
        reply = self.client(backend).get('/health')
        self.assertEqual(reply.status_code, 200)
        self.assertFalse(reply.json()['ready'])

    def test_health_responsive_during_decode(self):
        gate, started = threading.Event(), threading.Event()
        backend = backends.FakeBackend(gate=gate, started=started)
        client = self.client(backend)
        self.addCleanup(gate.set)
        outcome = {}
        worker = threading.Thread(target=lambda: outcome.setdefault('reply', post(client)))
        worker.start()
        self.assertTrue(started.wait(5), 'the fake decode never started')
        t0 = time.monotonic()
        reply = client.get('/health')
        elapsed = time.monotonic() - t0
        self.assertEqual(reply.status_code, 200)
        # The decode is held by `gate` until the test sets it, so a /health that waited for it
        # would not answer at all: the bound only has to stay out of reach of a stall (0.4 s).
        self.assertLess(elapsed, 5.0)
        self.assertTrue(worker.is_alive(), 'the decode finished before /health was asked')
        gate.set()
        worker.join(5)
        self.assertEqual(outcome['reply'].status_code, 200)


# ---- auth ----------------------------------------------------------------------------------

class AuthTest(GatewayCase):
    def test_missing_key_refuses_to_start(self):
        settings = config.Settings(_env_file=None, backend='fake',
                                   key_file=os.path.join(self.tmp, 'absent'))
        with self.assertRaises(gateway_app.KeyConfigError):
            gateway_app.create_app(settings, backends.FakeBackend())

    def test_allow_no_auth_exactly_1(self):
        absent = os.path.join(self.tmp, 'absent')
        for value in ('true', 'yes', '01', ' 1'):
            settings = config.Settings(_env_file=None, backend='fake', key_file=absent,
                                       allow_no_auth=value)
            with self.assertRaises(gateway_app.KeyConfigError, msg=value):
                gateway_app.create_app(settings, backends.FakeBackend())
        settings = config.Settings(_env_file=None, backend='fake', key_file=absent, allow_no_auth='1')
        client = TestClient(gateway_app.create_app(settings, backends.FakeBackend()))
        self.assertEqual(client.get('/v1/models').status_code, 200)

    def test_wrong_or_missing_key_is_401_error_shape(self):
        client = self.client(backends.FakeBackend())
        for headers in ({}, auth(KEY + '-wrong'), {'Authorization': KEY}):
            reply = client.get('/v1/models', headers=headers)
            self.assertEqual(reply.status_code, 401)
            error = reply.json()['error']
            self.assertEqual(error['type'], 'authentication_error')
            self.assertIsInstance(error['code'], str)
            self.assertNotIn(KEY, reply.text)
        self.assertEqual(post(client, key=None).status_code, 401)

    def test_health_is_public(self):
        self.assertEqual(self.client(backends.FakeBackend()).get('/health').status_code, 200)


# ---- transcription and post-processing -----------------------------------------------------

class TranscriptionTest(GatewayCase):
    def test_absent_post_processing_is_raw(self):
        raw = '  ask not!!  what your country� can do  '
        client = self.client(backends.FakeBackend(text=raw))
        reply = post(client, {'response_format': 'json'})
        self.assertEqual(reply.status_code, 200)
        self.assertEqual(reply.json(), {'text': raw})

    def test_text_format_is_plain_text(self):
        client = self.client(backends.FakeBackend(text=JFK))
        reply = post(client, {'response_format': 'text'})
        self.assertEqual(reply.status_code, 200)
        self.assertTrue(reply.headers['content-type'].startswith('text/plain'))
        self.assertEqual(reply.text, JFK)

    def test_post_processing_applied_and_raw_text_returned(self):
        raw = '你的country！！'   # Han, Latin, two fullwidth exclamation marks
        client = self.client(backends.FakeBackend(text=raw))
        reply = post(client, {'post_processing': {
            'replacements': ['country=>COUNTRY'], 'collapse_punctuation': True,
            'exclamation_to_period': True, 'x_future_step': 1}})
        self.assertEqual(reply.status_code, 200)
        body = reply.json()
        self.assertEqual(body['raw_text'], raw)
        self.assertEqual(body['text'], '你的COUNTRY。')

    def test_the_gateway_runs_the_comma_and_the_builtin_opencc_keep_list(self):
        # both come from postprocess.py (and its JSON file in the image), nothing else
        raw = 'Docker, 設定是只有三個'
        client = self.client(backends.FakeBackend(text=raw))
        reply = post(client, {'post_processing': {'fullwidth_comma': True, 'opencc_config': 's2tw'}})
        self.assertEqual(reply.status_code, 200)
        self.assertEqual(reply.json()['text'], 'Docker，設定是只有三個')
        reply = post(client, {'post_processing': {'opencc_config': 's2tw'}})
        self.assertEqual(reply.json()['text'], raw)    # the comma is off unless asked for

    def test_the_post_processing_lists_are_capped_in_count_and_item_length(self):
        from gateway import app as gateway_app
        client = self.client(backends.FakeBackend(text='abc'))
        for name in ('replacements', 'opencc_keep'):
            with self.subTest(name):
                ok = ['x=>y'] * gateway_app.PP_MAX_ITEMS
                self.assertEqual(post(client, {'post_processing': {name: ok}}).status_code, 200)
                too_many = post(client, {'post_processing': {name: ok + ['x=>y']}})
                self.assertEqual(too_many.status_code, 422)
                self.assertIn('post_processing.' + name, too_many.json()['error']['message'])
                at_limit = 'a=>' + 'b' * (gateway_app.PP_MAX_ITEM_CHARS - 3)
                self.assertEqual(len(at_limit), gateway_app.PP_MAX_ITEM_CHARS)
                self.assertEqual(post(client, {'post_processing': {name: [at_limit]}}).status_code, 200)
                self.assertEqual(post(client, {'post_processing': {name: [at_limit + 'b']}}).status_code, 422)

    def test_a_rule_that_would_grow_the_text_past_the_limit_is_refused_not_built(self):
        from gateway import app as gateway_app
        # Each 'a' (a whole word) becomes 120 whole-word 'a's: 100 words, then 12,000, then
        # 1,440,000, ... so the second rule alone would build 2.9 million characters and a
        # chain of four a few hundred gigabytes.
        client = self.client(backends.FakeBackend(text=' '.join(['a'] * 100)))
        rule = 'a=>' + 'a ' * 120
        started = time.monotonic()
        reply = post(client, {'post_processing': {'replacements': [rule] * 4}})
        self.assertEqual(reply.status_code, 422)
        self.assertLess(time.monotonic() - started, 5)
        self.assertIn('post_processing.replacements', reply.json()['error']['message'])
        self.assertLess(gateway_app.PP_MAX_TEXT_CHARS, 10 ** 7)       # the limit is a sane size
        # one rule inside the limit still works
        ok = post(client, {'post_processing': {'replacements': [rule]}})
        self.assertEqual(ok.status_code, 200)
        self.assertEqual(len(ok.json()['text']), 100 * 239 + 99)   # the DSL trims the rule's end

    def test_post_processing_with_text_format(self):
        client = self.client(backends.FakeBackend(text=JFK))
        reply = post(client, {'response_format': 'text',
                              'post_processing': {'replacements': ['country=>COUNTRY']}})
        self.assertEqual(reply.status_code, 200)
        self.assertEqual(reply.text, JFK.replace('country', 'COUNTRY'))

    def test_dsl_cases_through_the_endpoint(self):
        with open(DSL_CASES, encoding='utf-8') as f:
            cases = json.load(f)
        self.assertGreater(len(cases), 10)
        backend = backends.FakeBackend()
        client = self.client(backend)
        for case in cases:
            with self.subTest(case['name']):
                backend.text = case['input']
                reply = post(client, {'post_processing': {'replacements': case['spec'].split(',')}})
                self.assertEqual(reply.status_code, 200)
                self.assertEqual(reply.json()['text'], case['expected'])

    def test_capability_dropped_field_not_forwarded(self):
        extensions = {'hotwords': 'JFK', 'vad_filter': 'true',
                      'condition_on_previous_text': 'false', 'temperature_fallback': '0.0,0.2'}
        upstream, backend = self.localai()
        self.assertEqual(post(self.client(backend), extensions).status_code, 200)
        self.assertEqual(set(extensions) & set(upstream.forms[-1]), set())

        upstream, backend = self.speaches()
        self.assertEqual(post(self.client(backend), extensions).status_code, 200)
        form = upstream.forms[-1]
        self.assertEqual((form['hotwords'], form['vad_filter']), ('JFK', 'true'))
        self.assertNotIn('condition_on_previous_text', form)
        self.assertNotIn('temperature_fallback', form)

        fake = backends.FakeBackend()
        self.assertEqual(post(self.client(fake), extensions).status_code, 200)
        self.assertEqual({k: fake.calls[-1][k] for k in extensions},
                         {'hotwords': 'JFK', 'vad_filter': True,
                          'condition_on_previous_text': False, 'temperature_fallback': '0.0,0.2'})

    def test_unknown_field_ignored_and_not_forwarded(self):
        upstream, backend = self.speaches()
        self.assertEqual(post(self.client(backend), {'x_unknown': '1'}).status_code, 200)
        self.assertNotIn('x_unknown', upstream.forms[-1])

    def test_validation_error_does_not_echo_field_values(self):
        client = self.client(backends.FakeBackend())
        bad = {'temperature_fallback': 'SECRET-PROMPT-x', 'vad_filter': 'SECRET-PROMPT-v',
               'temperature': 'SECRET-PROMPT-t', 'response_format': 'SECRET-PROMPT-f',
               'condition_on_previous_text': 'SECRET-PROMPT-c'}
        for name, value in bad.items():
            with self.subTest(name):
                reply = post(client, {name: value})
                self.assertEqual(reply.status_code, 422)
                self.assertNotIn('SECRET-PROMPT', reply.text)
                self.assertIn(name, reply.json()['error']['message'])
        for pp in ('SECRET-PROMPT-json', ['SECRET-PROMPT-list'],
                   {'replacements': 'SECRET-PROMPT=>x'}, {'opencc_config': '../SECRET-PROMPT'},
                   {'collapse_punctuation': 'SECRET-PROMPT'}):
            with self.subTest(pp=pp):
                files = {'file': ('a.wav', tiny_wav(), 'audio/wav'),
                         'post_processing': (None, pp if isinstance(pp, str) else json.dumps(pp),
                                             'application/json')}
                reply = client.post('/v1/audio/transcriptions', files=files, headers=auth())
                self.assertEqual(reply.status_code, 422)
                self.assertNotIn('SECRET-PROMPT', reply.text)

    def test_a_temperature_is_a_finite_number_of_zero_or_more(self):
        # docs/api/openapi.yaml, temperature: "a finite number, 0 or more". No upper limit: the
        # contract names none.
        fake = backends.FakeBackend()
        client = self.client(fake)
        for value in ('nan', 'NaN', 'inf', '-inf', '1e999', '-0.1', '-1e30'):
            with self.subTest(value=value):
                reply = post(client, {'temperature': value})
                self.assertEqual(reply.status_code, 422)
                self.assertIn('temperature', reply.json()['error']['message'])
        self.assertEqual(fake.calls, [])
        for value in ('0', '-0.0', '0.5', '1', '1.5', '2'):
            with self.subTest(value=value):
                self.assertEqual(post(client, {'temperature': value}).status_code, 200)
                self.assertEqual(fake.calls[-1]['temperature'], float(value))
        self.assertEqual(post(client, {}).status_code, 200)
        self.assertNotIn('temperature', fake.calls[-1])

    def test_missing_file_is_422_and_not_multipart_is_400(self):
        client = self.client(backends.FakeBackend())
        reply = client.post('/v1/audio/transcriptions', data={'model': 'x'}, headers=auth(),
                            files={'post_processing': (None, '{}', 'application/json')})
        self.assertEqual(reply.status_code, 422)
        self.assertIn('file', reply.json()['error']['message'])
        reply = client.post('/v1/audio/transcriptions', json={'file': 'x'}, headers=auth())
        self.assertEqual(reply.status_code, 400)
        self.assertIn('error', reply.json())

    def test_oversized_upload_is_413(self):
        backend = backends.FakeBackend()
        client = self.client(backend, max_upload_bytes=1000)
        reply = post(client, audio=b'\0' * 1001)
        self.assertEqual(reply.status_code, 413)
        self.assertIn('error', reply.json())
        self.assertEqual(backend.calls, [])

    def test_upload_deleted_after_decode(self):
        import starlette.formparsers as formparsers
        real = formparsers.SpooledTemporaryFile
        created = []
        spool_dir = os.path.join(self.tmp, 'spool')
        os.mkdir(spool_dir)

        def recording(*args, **kwargs):
            kwargs['dir'] = spool_dir
            spooled = real(*args, **kwargs)
            created.append(spooled)
            return spooled

        client = self.client(backends.FakeBackend())
        with mock.patch.object(formparsers, 'SpooledTemporaryFile', recording):
            reply = post(client, audio=b'\1' * (2 * 1024 * 1024))   # over the 1 MiB spool limit
        self.assertEqual(reply.status_code, 200)
        self.assertEqual(len(created), 1, 'the upload did not go through a spooled file')
        self.assertTrue(created[0]._rolled, 'control: the upload never reached the disk')
        self.assertTrue(created[0].closed, 'the upload is still open after the response')
        self.assertEqual(os.listdir(spool_dir), [])


# ---- Server-Timing and traceparent (#47) -----------------------------------------------------

class ServerTimingTest(GatewayCase):
    """#47 (and #46): a decoded transcription's reply carries a standard `Server-Timing` header
    (`queue;dur=…, decode;dur=…`, milliseconds) so a client can derive its network time without
    any clock agreement; the gateway accepts a W3C `traceparent` from the app."""

    def test_the_header_names_queue_and_decode_in_milliseconds(self):
        self.assertEqual(gateway_app.server_timing_header(0.0123, 1.8407),
                         'queue;dur=12.3, decode;dur=1840.7')
        self.assertEqual(gateway_app.server_timing_header(0, 0), 'queue;dur=0.0, decode;dur=0.0')

    def test_a_decoded_reply_has_it_in_both_response_formats(self):
        client = self.client(backends.FakeBackend(text=JFK))
        for fmt in ('json', 'text', 'verbose_json'):
            reply = post(client, {'response_format': fmt})
            self.assertEqual(reply.status_code, 200, fmt)
            self.assertRegex(reply.headers['server-timing'],
                             r'^queue;dur=\d+\.\d, decode;dur=\d+\.\d$', fmt)

    def test_the_header_parses_the_way_the_app_reads_it(self):
        from whispernib import api_timing
        client = self.client(backends.FakeBackend(text=JFK))
        parsed = api_timing.parse_server_timing(post(client).headers['server-timing'])
        self.assertEqual(sorted(parsed), ['decode', 'queue'])
        self.assertTrue(all(value is not None and value >= 0 for value in parsed.values()))

    def test_a_refused_request_has_none(self):
        client = self.client(backends.FakeBackend())
        for reply in (post(client, key='wrong'),                       # 401
                      post(client, {'response_format': 'nope'}),       # 422
                      post(client, {'temperature': 'abc'})):           # 422
            self.assertNotIn('server-timing', reply.headers, reply.status_code)

    def test_a_traceparent_is_accepted_and_changes_nothing(self):
        client = self.client(backends.FakeBackend(text=JFK))
        header = '00-0af7651916cd43dd8448eb211c80319c-b7ad6b7169203331-01'
        files = {'file': ('a.wav', tiny_wav(), 'audio/wav')}
        for value in (header, 'garbage', ''):
            reply = client.post('/v1/audio/transcriptions', files=files,
                                headers=dict(auth(KEY), traceparent=value))
            self.assertEqual(reply.status_code, 200, value)
            self.assertEqual(reply.json(), {'text': JFK})
            self.assertNotIn('traceparent', reply.headers)    # nothing echoed back

    def test_the_decode_time_is_the_backends_and_the_queue_wait_is_not_in_it(self):
        class FakeClock:
            """The `time` module as the gateway app sees it: monotonic time that only a fake
            backend moves."""
            now = 100.0

            def monotonic(self):
                return self.now

            def time(self):
                return 1_700_000_000.0 + self.now

        clock = FakeClock()

        class SlowBackend(backends.FakeBackend):
            async def transcribe(self, audio, filename, fields):
                text = await super().transcribe(audio, filename, fields)
                clock.now += 1.9
                return text

        client = self.client(SlowBackend())
        with mock.patch.object(gateway_app, 'time', clock):
            reply = post(client)
        self.assertEqual(reply.headers['server-timing'], 'queue;dur=0.0, decode;dur=1900.0')


# ---- per-backend mapping (docs/server-spike-report.md) -------------------------------------

class BackendMappingTest(GatewayCase):
    def test_speaches_absent_vad_filter_is_sent_false(self):
        upstream, backend = self.speaches()
        client = self.client(backend)
        self.assertEqual(post(client).status_code, 200)
        self.assertEqual(upstream.forms[-1]['vad_filter'], 'false')
        self.assertEqual(post(client, {'vad_filter': 'true'}).status_code, 200)
        self.assertEqual(upstream.forms[-1]['vad_filter'], 'true')

    def test_speaches_gets_the_default_model(self):
        upstream, backend = self.speaches()
        self.assertEqual(post(self.client(backend)).status_code, 200)
        self.assertEqual(upstream.forms[-1]['model'], SPEACHES_MODEL)
        # no configured default: the first model the upstream lists
        upstream, backend = self.speaches(default_model=None)
        self.assertEqual(post(self.client(backend)).status_code, 200)
        self.assertEqual(upstream.forms[-1]['model'], SPEACHES_MODEL)

    def test_speaches_unknown_model_is_422_naming_model(self):
        _, backend = self.speaches()
        reply = post(self.client(backend), {'model': 'no-such-model'})
        self.assertEqual(reply.status_code, 422)
        self.assertIn('model', reply.json()['error']['message'])
        self.assertNotIn('no-such-model', reply.text)

    def test_localai_text_format_never_sent_as_text(self):
        upstream, backend = self.localai()
        reply = post(self.client(backend), {'response_format': 'text'})
        self.assertEqual(reply.status_code, 200)
        self.assertTrue(reply.headers['content-type'].startswith('text/plain'))
        self.assertEqual(reply.text, JFK)
        self.assertNotEqual(upstream.forms[-1].get('response_format'), 'text')

    def test_upstream_key_sent_and_upstream_auth_failure_is_503(self):
        upstream = FakeLocalAI()
        backend = backends.LocalAIBackend('http://localai.invalid', api_key='wrong-upstream-key',
                                          transport=httpx.MockTransport(upstream))
        reply = post(self.client(backend))
        self.assertEqual(reply.status_code, 503)
        self.assertIn('Retry-After', reply.headers)
        self.assertNotIn('authentication key', reply.text)

    def test_upstream_unreachable_is_503(self):
        def down(request):
            raise httpx.ConnectError('refused', request=request)
        backend = backends.SpeachesBackend('http://speaches.invalid', api_key=UPSTREAM_KEY,
                                           default_model=SPEACHES_MODEL,
                                           transport=httpx.MockTransport(down))
        client = self.client(backend)
        reply = post(client)
        self.assertEqual(reply.status_code, 503)
        self.assertEqual(reply.headers['Retry-After'], '5')
        self.assertEqual(client.get('/v1/models', headers=auth()).status_code, 503)

    def test_models_lists_upstream_models(self):
        _, backend = self.localai()
        reply = self.client(backend).get('/v1/models', headers=auth())
        self.assertEqual(reply.status_code, 200)
        self.assertEqual(reply.json()['data'][0]['id'], LOCALAI_MODEL)
        self.assertEqual(reply.json()['object'], 'list')


# ---- GET /v1/capabilities (#181) ---------------------------------------------------------------

class CapabilitiesTest(GatewayCase):
    def test_the_version_and_the_models_and_no_preview(self):
        client = self.client(backends.FakeBackend(model_ids=('a', 'b')))
        reply = client.get('/v1/capabilities', headers=auth())
        self.assertEqual(reply.status_code, 200)
        # exactly these: `streaming_preview` would send clients to a worker that does not exist
        body = reply.json()
        self.assertEqual(set(body), {'version', 'transcription_models', 'model_details'})
        self.assertEqual((body['version'], body['transcription_models']), (version.VERSION, ['a', 'b']))

    def test_a_stranger_learns_nothing(self):
        client = self.client(backends.FakeBackend(model_ids=('secret-model',)))
        for headers in ({}, auth(KEY + '-wrong')):
            reply = client.get('/v1/capabilities', headers=headers)
            self.assertEqual(reply.status_code, 401)
            self.assertEqual(reply.json(), client.get('/v1/models', headers=headers).json())
            self.assertNotIn('secret-model', reply.text)
            self.assertNotIn(version.VERSION, reply.text)

    def test_a_backend_that_is_down(self):
        def refuse(request):
            raise httpx.ConnectError('refused', request=request)
        _, backend = self.speaches(refuse)
        reply = self.client(backend).get('/v1/capabilities', headers=auth())
        self.assertEqual((reply.status_code, reply.headers['Retry-After']), (503, '5'))

    def test_the_preview_address_is_not_served(self):
        client = self.client(backends.FakeBackend())
        reply = client.get('/v1/realtime?intent=transcription', headers=auth())
        self.assertEqual(reply.status_code, 404)

    def test_the_refusal_of_the_preview_interface_is_the_gateways_401(self):
        import yaml
        with open(os.path.join(REPO, 'docs', 'api', 'asyncapi.yaml'), encoding='utf-8') as f:
            refusal = yaml.safe_load(f)['channels']['preview']['x-refusals'][0]
        reply = self.client(backends.FakeBackend()).get('/v1/capabilities')
        self.assertEqual((reply.status_code, reply.json()), (refusal['status'], refusal['body']))


# ---- what each model can do: `model_details` (#466) ---------------------------------------------

class SilentBackend:
    """A backend from before #466: it says nothing about its models."""
    name, capabilities, stops_on_hang_up = 'silent', frozenset({'hotwords'}), False

    async def models(self):
        return ['m']

    async def ready(self):
        return True

    async def transcribe(self, audio, filename, fields):
        return JFK


class ModelDetailsTest(GatewayCase):
    LIMIT = {'limit': 222, 'unit': 'whisper_tokens'}

    def said(self, backend, **settings):
        reply = self.client(backend, **settings).get('/v1/capabilities', headers=auth())
        self.assertEqual(reply.status_code, 200)
        from tests.contract import openapi_contract
        self.assertEqual(openapi_contract.validate_response(
            openapi_contract.load_spec(), 'GET', '/v1/capabilities', 200,
            reply.headers['content-type'], reply.content), [])
        return reply.json()

    def test_the_cuda_backend(self):
        _, backend = self.speaches()
        self.assertEqual(self.said(backend)['model_details'], [{
            'id': SPEACHES_MODEL,
            'word_list': {**self.LIMIT, 'keeps': 'start'}, 'prompt': self.LIMIT,
            'request_fields': ['temperature', 'vad_filter'],
            'max_audio_s': 819, 'timestamps': False, 'corrections': False}])

    def test_an_english_only_model_is_counted_with_another_tokenizer(self):
        _, backend = self.speaches()
        for name in ('Systran/faster-whisper-tiny.en', 'x/distil-small.en-int8'):
            self.assertEqual(backend.model_details(name),
                             {'request_fields': ['temperature', 'vad_filter']}, name)
        self.assertIn('word_list', backend.model_details('x/whisper.encoder'))

    def test_the_vulkan_backend(self):
        _, backend = self.localai()
        self.assertEqual(self.said(backend)['model_details'], [{
            'id': LOCALAI_MODEL, 'word_list': False, 'request_fields': [],
            'max_audio_s': 819, 'timestamps': False, 'corrections': False}])

    def test_a_field_is_said_to_work_only_where_it_reaches_the_upstream(self):
        sent = {'temperature': '0.4', 'vad_filter': 'true', 'condition_on_previous_text': 'false',
                'temperature_fallback': '0.0,0.2', 'hotwords': 'JFK'}
        upstream, backend = self.speaches()
        self.assertEqual(post(self.client(backend), sent).status_code, 200)
        entry = backend.model_details(SPEACHES_MODEL)
        reached = {name for name in sent if name in upstream.forms[-1]}
        self.assertEqual(reached, {*entry['request_fields'], 'hotwords'})
        upstream, backend = self.localai()
        self.assertEqual(post(self.client(backend), sent).status_code, 200)
        # `temperature` is sent and has no effect in LocalAI (docs/server-spike-report.md)
        self.assertEqual({name for name in sent if name in upstream.forms[-1]}, {'temperature'})

    def test_a_backend_that_says_nothing(self):
        body = self.said(SilentBackend())
        self.assertNotIn('parallel_transcriptions', body)
        # what the gateway itself knows is still said
        self.assertEqual(body['model_details'], [{'id': 'm', 'max_audio_s': 819, 'timestamps': False,
                                                  'corrections': False}])
        self.assertEqual(post(self.client(SilentBackend())).status_code, 200)

    def test_only_members_of_the_contract_are_passed_on(self):
        class Talkative(backends.FakeBackend):
            def model_details(self, model):
                return {'id': 'other', 'path': '/srv/ZZ-SENTINEL', 'aliases': ['ZZ-SENTINEL'],
                        'max_audio_s': 9999, 'timestamps': 'segment', 'window_s': 30}
        self.assertEqual(self.said(Talkative())['model_details'], [{
            'id': 'fake-whisper', 'window_s': 30, 'max_audio_s': 819, 'timestamps': False,
            'corrections': False}])

    def test_the_longest_recording_is_the_upload_limit(self):
        for limit, longest in ((200000, 6), (32044, 1), (64043, 1), (64044, 2), (32043, None)):
            entry = self.said(backends.FakeBackend(), max_upload_bytes=limit)['model_details'][0]
            self.assertEqual(entry.get('max_audio_s'), longest, limit)
        client = self.client(backends.FakeBackend(), max_upload_bytes=64044)
        self.assertEqual([post(client, audio=tiny_wav(s)).status_code for s in (2, 3)], [200, 413])

    def test_parallel_transcriptions(self):
        backend = backends.FakeBackend()
        self.assertNotIn('parallel_transcriptions', self.said(backend))
        self.assertEqual(self.said(backend, max_concurrent=3)['parallel_transcriptions'], 3)
        backend.parallel_transcriptions = 2
        self.assertEqual(self.said(backend)['parallel_transcriptions'], 2)
        self.assertEqual(self.said(backend, max_concurrent=1)['parallel_transcriptions'], 1)

    def test_the_program_reads_the_answer(self):
        from whispernib import model_details as md
        _, backend = self.speaches()
        body = self.said(backend, default_model=SPEACHES_MODEL, model_aliases={'old': SPEACHES_MODEL})
        want = md.ModelDetails(
            SPEACHES_MODEL, aliases=('old',), word_list=md.WordList(222, 'whisper_tokens', 'start'),
            prompt=md.Prompt(222, 'whisper_tokens'), max_audio_s=819, timestamps=False,
            request_fields=frozenset({'temperature', 'vad_filter'}), corrections=False)
        for name, default in ((SPEACHES_MODEL, None), ('old', None), ('whisper-1', SPEACHES_MODEL)):
            self.assertEqual(md.from_answer(body, name, default), want, name)
        # an older server: the same answer without the new members
        old = {name: body[name] for name in ('version', 'transcription_models')}
        self.assertEqual(md.from_answer(old, SPEACHES_MODEL), md.unknown(SPEACHES_MODEL))

    def test_an_older_program_gets_what_it_got(self):
        """The requests of 0.4.1 (tests/fixtures/backend_requests.json), and /health and /v1/models, which
        are all that it asks: the new members are in none of the answers."""
        with open(os.path.join(REPO, 'tests', 'fixtures', 'backend_requests.json'), encoding='utf-8') as f:
            rows = json.load(f)
        rows = {name: row for name, row in rows.items() if name.startswith('our server')}
        self.assertGreaterEqual(len(rows), 8, 'control: the recorded requests were not found')
        _, backend = self.speaches()
        client = self.client(backend, model_aliases={'old': SPEACHES_MODEL})
        for name, row in rows.items():
            fields = {part[0]: part[3] for part in row['parts'] if not part[2]}
            fields['model'] = 'whisper-1'
            pp = fields.pop('post_processing', None)
            reply = post(client, {**fields, **({'post_processing': json.loads(pp)} if pp else {})})
            self.assertEqual(reply.status_code, 200, name)
            if fields.get('response_format') != 'text':
                self.assertLessEqual(set(reply.json()), {'text', 'raw_text'}, name)
        self.assertEqual(set(client.get('/health').json()),
                         {'status', 'version', 'ready', 'capabilities', 'quick'})
        self.assertEqual(client.get('/v1/models', headers=auth()).json(), {'object': 'list', 'data': [
            {'id': SPEACHES_MODEL, 'object': 'model', 'owned_by': 'whispernib'}]})


class ModelAliasTest(GatewayCase):
    """Other names of a model (WHISPERNIB_MODEL_ALIASES, #466)."""

    def fake(self, aliases, **settings):
        backend = backends.FakeBackend(model_ids=('new', 'other'))
        return backend, self.client(backend, model_aliases=aliases, **settings)

    def aliases(self, client):
        entries = client.get('/v1/capabilities', headers=auth()).json()['model_details']
        return {entry['id']: entry.get('aliases') for entry in entries}

    def test_a_request_with_an_old_name_reaches_the_model(self):
        backend, client = self.fake({'old': 'new', 'older': 'new'}, default_model='other')
        self.assertEqual(self.aliases(client), {'new': ['old', 'older'], 'other': None})
        self.assertEqual(post(client, {'model': 'old'}).status_code, 200)
        self.assertEqual(backend.calls[-1]['model'], 'new')
        self.assertEqual(post(client, {'model': 'oldest'}).status_code, 422)     # control

    def test_a_model_of_that_name_goes_before_an_alias(self):
        backend, client = self.fake({'other': 'new'})
        self.assertEqual(self.aliases(client), {'new': None, 'other': None})
        self.assertEqual(post(client, {'model': 'other'}).status_code, 200)
        self.assertEqual(backend.calls[-1]['model'], 'other')

    def test_an_alias_of_a_model_that_is_not_served(self):
        backend, client = self.fake({'old': 'gone'})
        self.assertEqual(self.aliases(client), {'new': None, 'other': None})
        reply = post(client, {'model': 'old'})
        self.assertEqual((reply.status_code, backend.calls), (422, []))
        self.assertNotIn('gone', reply.text)

    def test_the_setting_is_json_in_the_environment(self):
        with mock.patch.dict(os.environ, {'WHISPERNIB_MODEL_ALIASES': '{"a/old": "a/new"}'}):
            self.assertEqual(config.Settings(_env_file=None).model_aliases, {'a/old': 'a/new'})


# ---- model names: the OpenAI default alias and the gateway's own unknown-model answer (#109) --

class ModelNameTest(GatewayCase):
    def fake(self, model_ids=('fake-whisper', 'other-model'), **settings):
        backend = backends.FakeBackend(model_ids=model_ids)
        return backend, self.client(backend, **settings)

    def test_whisper_1_is_the_default_model(self):
        backend, client = self.fake(default_model='fake-whisper')
        self.assertEqual(post(client, {'model': 'whisper-1'}).status_code, 200)
        self.assertEqual(backend.calls[-1]['model'], 'fake-whisper')

    def test_whisper_1_reaches_a_speaches_upstream_as_its_default(self):
        upstream, backend = self.speaches()
        reply = post(self.client(backend, default_model=SPEACHES_MODEL), {'model': 'whisper-1'})
        self.assertEqual(reply.status_code, 200)
        self.assertEqual(upstream.forms[-1]['model'], SPEACHES_MODEL)

    def test_whisper_1_without_a_configured_default_leaves_the_choice_to_the_backend(self):
        upstream, backend = self.speaches(default_model=None)
        reply = post(self.client(backend), {'model': 'whisper-1'})
        self.assertEqual(reply.status_code, 200)
        self.assertEqual(upstream.forms[-1]['model'], SPEACHES_MODEL)   # speaches' first model

    def test_no_model_and_an_empty_model_mean_the_default(self):
        backend, client = self.fake(default_model='fake-whisper')
        self.assertEqual(post(client).status_code, 200)
        self.assertEqual(post(client, {'model': ''}).status_code, 200)
        self.assertEqual([call.get('model') for call in backend.calls], [None, None])

    def test_a_served_model_is_passed_through(self):
        backend, client = self.fake(default_model='fake-whisper')
        self.assertEqual(post(client, {'model': 'other-model'}).status_code, 200)
        self.assertEqual(backend.calls[-1]['model'], 'other-model')

    def test_an_unknown_model_is_a_422_from_the_gateway_naming_the_served_ones(self):
        backend, client = self.fake(default_model='fake-whisper')
        reply = post(client, {'model': 'no-such-model'})
        self.assertEqual(reply.status_code, 422)
        error = reply.json()['error']
        self.assertEqual(error['code'], 'invalid_field')
        self.assertEqual(error['type'], 'invalid_request_error')
        self.assertIn('fake-whisper', error['message'])
        self.assertIn('other-model', error['message'])
        self.assertNotIn('no-such-model', reply.text, 'an error never echoes a field value')
        self.assertEqual(backend.calls, [], 'the backend never saw the request')

    def test_an_unknown_model_is_refused_before_a_speaches_upstream_is_asked(self):
        upstream, backend = self.speaches()
        reply = post(self.client(backend), {'model': 'no-such-model'})
        self.assertEqual(reply.status_code, 422)
        self.assertIn(SPEACHES_MODEL, reply.json()['error']['message'])
        self.assertEqual(upstream.forms, [], 'no transcription request reached the upstream')

    def test_the_served_list_comes_from_the_same_source_as_v1_models(self):
        _, backend = self.localai()
        client = self.client(backend)
        listed = [m['id'] for m in client.get('/v1/models', headers=auth()).json()['data']]
        self.assertEqual(listed, [LOCALAI_MODEL])
        reply = post(client, {'model': 'no-such-model'})
        self.assertEqual(reply.status_code, 422)
        self.assertIn(LOCALAI_MODEL, reply.json()['error']['message'])
        self.assertEqual(post(client, {'model': LOCALAI_MODEL}).status_code, 200)

    def test_whisper_1_without_a_default_is_kept_when_the_upstream_serves_that_name(self):
        backend, client = self.fake(model_ids=('whisper-1', 'other-model'))
        self.assertEqual(post(client, {'model': 'whisper-1'}).status_code, 200)
        self.assertEqual(backend.calls[-1]['model'], 'whisper-1')

    def test_an_unreachable_model_list_leaves_the_old_pass_through(self):
        class NoList(backends.FakeBackend):
            async def models(self):
                raise backends.BackendError('unavailable')
        backend = NoList()
        reply = post(self.client(backend), {'model': 'anything'})
        self.assertEqual(reply.status_code, 200)
        self.assertEqual(backend.calls[-1]['model'], 'anything')


# ---- privacy: no transcript text or upstream error values in logs or bodies ----------------

class SentinelTest(GatewayCase):
    def capture_logs(self):
        stream = io.StringIO()
        handler = logging.StreamHandler(stream)
        handler.setLevel(logging.DEBUG)
        root = logging.getLogger()
        old_level = root.level
        root.addHandler(handler)
        root.setLevel(logging.DEBUG)

        def restore():
            root.removeHandler(handler)
            root.setLevel(old_level)
        self.addCleanup(restore)
        return stream

    def test_sentinel_never_in_logs_or_error_bodies(self):
        logs = self.capture_logs()
        bodies = []
        fields = {'prompt': 'ZZ-SENTINEL-2', 'hotwords': 'ZZ-SENTINEL-2',
                  'post_processing': {'replacements': ['ZZ-SENTINEL-3=>x']}}

        upstream, backend = self.speaches(FakeSpeaches(text='ZZ-SENTINEL-1 said'))
        client = self.client(backend)
        reply = post(client, fields)
        self.assertEqual(reply.status_code, 200)
        self.assertIn('ZZ-SENTINEL-1', reply.text)     # control: the text did pass through

        # speaches echoes a field value in its 422 body; the gateway must not pass it on
        upstream, backend = self.speaches(FakeSpeaches(echo_422='ZZ-SENTINEL-4'))
        client = self.client(backend)
        reply = post(client, fields)
        self.assertEqual(reply.status_code, 422)
        bodies.append(reply.text)

        # a 422 of the gateway's own
        reply = post(client, {'vad_filter': 'ZZ-SENTINEL-5'})
        self.assertEqual(reply.status_code, 422)
        bodies.append(reply.text)

        logged = logs.getvalue()
        self.assertIn('transcribe', logged, 'control: the gateway logged nothing')
        for sentinel in ('ZZ-SENTINEL-1', 'ZZ-SENTINEL-2', 'ZZ-SENTINEL-3', 'ZZ-SENTINEL-4',
                         'ZZ-SENTINEL-5'):
            self.assertNotIn(sentinel, logged)
            for body in bodies:
                self.assertNotIn(sentinel, body)


# ---- the black-box contract suite against the gateway --------------------------------------

class ContractSuiteTest(GatewayCase):
    # the cases for what every model of the gateway says about itself (#466)
    CLAIMS = ('test_model_details_are_of_listed_models', 'test_the_listed_request_fields',
              'test_time_stamps', 'test_a_recording_longer_than_the_longest_413')

    def serve(self, backend, **settings):
        app = gateway_app.create_app(make_settings(self.tmp, **settings), backend)
        sock = socket.socket()
        sock.bind(('127.0.0.1', 0))
        port = sock.getsockname()[1]
        server = uvicorn.Server(uvicorn.Config(app, log_level='warning', lifespan='on'))
        thread = threading.Thread(target=server.run, kwargs={'sockets': [sock]}, daemon=True)
        thread.start()

        def stop():
            server.should_exit = True
            thread.join(10)
            sock.close()
        self.addCleanup(stop)
        deadline = time.monotonic() + 10
        while not server.started:
            if time.monotonic() > deadline:
                self.fail('uvicorn did not start')
            time.sleep(0.02)
        return 'http://127.0.0.1:%d' % port

    def contract_check(self, url, *extra):
        audio = os.path.join(self.tmp, 'jfk.wav')
        with open(audio, 'wb') as f:
            f.write(tiny_wav())
        key_file = os.path.join(self.tmp, 'client-key')
        with open(key_file, 'w', encoding='utf-8') as f:
            f.write(KEY + '\n')
        run = subprocess.run(
            [sys.executable, os.path.join(REPO, 'tools', 'contract_check.py'), '--url', url,
             '--key-file', key_file, '--audio', audio, '--expect-capability', 'post_processing',
             '--max-upload-bytes', '200000', '--timeout', '30', *extra],
            capture_output=True, text=True, timeout=300)
        return run

    def assert_passes(self, run, min_passed):
        self.assertEqual(run.returncode, 0, run.stdout + run.stderr)
        last = run.stdout.strip().splitlines()[-1]
        passed = int(last.split()[0])
        self.assertGreaterEqual(passed, min_passed, run.stdout)
        self.assertIn('PASS test_full_post_processing', run.stdout)
        self.assertIn('PASS test_partial_post_processing', run.stdout)
        self.assertIn('PASS test_oversized_upload_413', run.stdout)
        self.assertNotIn(KEY, run.stdout + run.stderr)

    def test_contract_suite_passes_against_gateway_with_fake(self):
        url = self.serve(backends.FakeBackend(), max_upload_bytes=200000)
        run = self.contract_check(url, '--expect-capability', 'hotwords',
                                  '--expect-capability', 'temperature_fallback')
        self.assert_passes(run, 12)
        self.assertIn('PASS test_extension_fields_accepted', run.stdout)

    def test_contract_suite_passes_against_gateway_with_speaches(self):
        _, backend = self.speaches()
        url = self.serve(backend, max_upload_bytes=200000)
        run = self.contract_check(url, '--expect-capability', 'vad_filter')
        self.assert_passes(run, 17)
        self.assertIn('PASS test_extension_fields_accepted', run.stdout)
        for case in self.CLAIMS + ('test_a_word_list_up_to_its_limit_and_beyond',):
            self.assertIn('PASS ' + case, run.stdout)

    def test_contract_suite_passes_against_gateway_with_localai(self):
        _, backend = self.localai()
        url = self.serve(backend, max_upload_bytes=200000)
        run = self.contract_check(url)
        self.assert_passes(run, 16)   # extension_fields_accepted skips: LocalAI lists none
        for case in self.CLAIMS + ('test_a_field_the_model_does_not_take_changes_nothing',):
            self.assertIn('PASS ' + case, run.stdout)


if __name__ == '__main__':
    unittest.main()
