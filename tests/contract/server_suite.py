# Copyright 2026 Iblis Lin <iblis@apache.org>
# SPDX-License-Identifier: Apache-2.0
"""
The black-box contract suite: does the server behind a URL keep docs/api/openapi.yaml? (#19,
server plan Task 6.)

It talks plain HTTP to any server (the 0.2.x snapshot, speaches, LocalAI, the 0.3.0 gateway or
a test fake) and needs no GPU. The module is deliberately NOT named test_*: unittest discovery
never collects it, so it cannot be skipped or run against nothing by accident. Run it through
tools/contract_check.py, which supplies the Settings (URL, key, audio).

Every case checks the response with tests/contract/openapi_contract.py and then asserts the
semantics the schema cannot express.

PRIVACY. The audio may be a private recording, so what the server transcribed is compared and
dropped, never printed or stored: failure messages name a field or a status, never a value, and
every validator message is redacted of any string that came out of the response body.
"""
import concurrent.futures
import contextlib
import functools
import json
import os
import re
import secrets
import struct
import sys
import time
import unittest
import urllib.error
import urllib.request
from dataclasses import dataclass, field

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__)))))

from tests.contract import openapi_contract   # noqa: E402

HEALTH = '/health'
MODELS = '/v1/models'
CAPABILITIES = '/v1/capabilities'
TRANSCRIBE = '/v1/audio/transcriptions'
# Exactly the forms a release carries, like server/gateway/version.py: X.Y.Z and X.Y.Z-rc.N.
SEMVER = re.compile(r'\d+\.\d+\.\d+(?:-rc\.\d+)?')

# The optional request fields that change the result, with a valid value for each.
EXTENSION_VALUES = {
    'hotwords': 'JFK',
    'vad_filter': 'true',
    'condition_on_previous_text': 'false',
    'temperature_fallback': '0.0,0.2,0.4',
}
# A valid value for each name that `request_fields` may have.
REQUEST_VALUES = {**{name: value for name, value in EXTENSION_VALUES.items() if name != 'hotwords'},
                  'temperature': '0.2'}
# The replacement the post-processing cases ask for; the sample audio (whisper.cpp's jfk.wav)
# contains the word.
PP_FROM, PP_TO = 'country', 'COUNTRY'
PP_PARTIAL = {'replacements': [PP_FROM + '=>' + PP_TO]}
PP_FULL = {
    'opencc_config': 's2twp',
    'opencc_keep': ['JFK'],
    'replacements': [PP_FROM + '=>' + PP_TO],
    'exclamation_to_period': True,
    'collapse_punctuation': True,
    'cjk_latin_spacing': True,
    'x_future_step': True,   # tolerant reader: a member the contract does not name is ignored
}


@dataclass
class Settings:
    url: str                       # base URL, no trailing slash, no /v1
    key: str                       # the API key; never printed
    audio: bytes                   # a WAV with speech (the jfk sample in CI)
    audio_name: str = 'audio.wav'
    model: str | None = None       # the `model` form field; absent when None
    expect_capabilities: tuple = ()
    max_upload_bytes: int | None = None
    timeout: float = 120.0
    spec: dict = field(default_factory=functools.cache(openapi_contract.load_spec))


class Reply:
    def __init__(self, status, content_type, body, headers):
        self.status, self.content_type, self.body, self.headers = status, content_type, body, headers


class _NoAuth:
    """Marker: send no Authorization header."""


NO_KEY = _NoAuth()


def build_multipart(fields, json_fields, audio, audio_name):
    """(content type, body). Parts named in `json_fields` carry Content-Type: application/json."""
    boundary = 'contract' + secrets.token_hex(12)
    chunks = []
    for name, value in fields.items():
        head = 'Content-Disposition: form-data; name="%s"\r\n' % name
        if name in json_fields:
            head += 'Content-Type: application/json\r\n'
        chunks.append(('--%s\r\n%s\r\n%s\r\n' % (boundary, head, value)).encode('utf-8'))
    chunks.append(('--%s\r\nContent-Disposition: form-data; name="file"; filename="%s"\r\n'
                   'Content-Type: audio/wav\r\n\r\n' % (boundary, audio_name)).encode('utf-8'))
    chunks.append(audio)
    chunks.append(('\r\n--%s--\r\n' % boundary).encode('utf-8'))
    return 'multipart/form-data; boundary=' + boundary, b''.join(chunks)


def _strings(node, out):
    if isinstance(node, str):
        out.add(node)
    elif isinstance(node, dict):
        for value in node.values():
            _strings(value, out)
    elif isinstance(node, list):
        for value in node:
            _strings(value, out)
    return out


def redact(messages, body):
    """The validator's messages with every string value from `body` replaced by <value>. A
    jsonschema message quotes the offending value ("['...'] is not of type 'string'"), and in a
    transcription body that value is what the speaker said."""
    secrets_ = set()
    try:
        _strings(json.loads(body), secrets_)
    except ValueError:
        pass
    try:
        secrets_.add(body.decode('utf-8').strip())
    except UnicodeDecodeError:
        pass
    secrets_.discard('')
    out = []
    for message in messages:
        for text in sorted(secrets_, key=len, reverse=True):
            message = message.replace(repr(text), "'<value>'").replace(json.dumps(text), '"<value>"')
            if len(text) >= 4:
                message = message.replace(text, '<value>')
        out.append(message)
    return out


class ServerContract(unittest.TestCase):
    """Bound to a Settings by load_suite(); never instantiated bare."""

    settings: Settings = None
    _capabilities = None

    @classmethod
    def setUpClass(cls):
        if cls.settings is None:
            raise RuntimeError('server_suite is run through tools/contract_check.py, '
                               'which supplies the server URL, key and audio')

    # ---- plumbing --------------------------------------------------------------------------

    def http(self, method, path, key=None, body=None, content_type=None):
        """key: None = the suite's key, NO_KEY = no header, str = that key."""
        s = self.settings
        headers = {'Accept': 'application/json'}
        if key is None:
            headers['Authorization'] = 'Bearer ' + s.key
        elif key is not NO_KEY:
            headers['Authorization'] = 'Bearer ' + key
        if content_type:
            headers['Content-Type'] = content_type
        request = urllib.request.Request(s.url + path, data=body, method=method, headers=headers)
        try:
            with urllib.request.urlopen(request, timeout=s.timeout) as response:
                return Reply(response.status, response.headers.get('Content-Type', ''),
                             response.read(), response.headers)
        except urllib.error.HTTPError as err:
            return Reply(err.code, err.headers.get('Content-Type', ''), err.read(), err.headers)

    def transcribe(self, fields=None, key=None, audio=None, json_fields=()):
        s = self.settings
        form = {}
        if s.model:
            form['model'] = s.model
        form.update(fields or {})
        content_type, body = build_multipart(form, json_fields, s.audio if audio is None else audio,
                                             s.audio_name)
        if audio is None:   # the suite's own requests must keep the contract it checks
            problems = openapi_contract.validate_request(s.spec, 'POST', TRANSCRIBE, content_type, body)
            if problems:
                self.fail('the suite built a request that breaks the contract: ' + '; '.join(problems))
        return self.http('POST', TRANSCRIBE, key=key, body=body, content_type=content_type)

    def check(self, reply, method, path, status):
        """Expect `status` and a body that matches the contract for it."""
        where = '%s %s' % (method, path)
        if reply.status != status:
            self.fail('%s: expected HTTP %d, got %d' % (where, status, reply.status))
        problems = openapi_contract.validate_response(
            self.settings.spec, method, path, reply.status, reply.content_type, reply.body)
        if problems:
            self.fail('%s %d does not match the contract: %s'
                      % (where, status, '; '.join(redact(problems, reply.body))))

    def body_json(self, reply):
        try:
            value = json.loads(reply.body)
        except ValueError:
            self.fail('the response body is not JSON')
        if not isinstance(value, dict):
            self.fail('the response body is not a JSON object')
        return value

    def capabilities(self):
        if self._capabilities is None:
            reply = self.http('GET', HEALTH, key=NO_KEY)
            caps = []
            if reply.status == 200:
                try:
                    caps = json.loads(reply.body).get('capabilities') or []
                except (ValueError, AttributeError):
                    caps = []
            type(self)._capabilities = [c for c in caps if isinstance(c, str)]
        return self._capabilities

    def need_capability(self, name):
        if name not in self.capabilities():
            self.skipTest('the server does not list the %s capability in /health' % name)

    def text_of(self, body):
        text = body.get('text')
        if not isinstance(text, str) or not text.strip():
            self.fail('the 200 body has an empty or missing text (is the audio speech?)')
        return text

    # ---- /health ---------------------------------------------------------------------------

    def test_health_public_and_versioned(self):
        reply = self.http('GET', HEALTH, key=NO_KEY)
        self.check(reply, 'GET', HEALTH, 200)
        version = self.body_json(reply).get('version')
        if not isinstance(version, str) or not SEMVER.fullmatch(version):
            self.fail('GET /health: version is not X.Y.Z or X.Y.Z-rc.N')

    def test_expected_capabilities_listed(self):
        wanted = self.settings.expect_capabilities
        if not wanted:
            self.skipTest('no --expect-capability given')
        missing = [name for name in wanted if name not in self.capabilities()]
        if missing:
            self.fail('GET /health does not list the capabilities: ' + ', '.join(missing))

    # ---- /v1/models ------------------------------------------------------------------------

    def test_models_requires_auth(self):
        self.check(self.http('GET', MODELS, key=NO_KEY), 'GET', MODELS, 401)
        self.check(self.http('GET', MODELS, key=self.settings.key + '-wrong'), 'GET', MODELS, 401)
        reply = self.http('GET', MODELS)
        self.check(reply, 'GET', MODELS, 200)
        if not self.body_json(reply).get('data'):
            self.fail('GET /v1/models: data is empty')

    # ---- /v1/capabilities ------------------------------------------------------------------

    def test_capabilities_require_auth_and_name_the_models(self):
        reply = self.http('GET', CAPABILITIES)
        if reply.status == 404:
            self.skipTest('the server has no GET /v1/capabilities (it predates the route)')
        self.check(self.http('GET', CAPABILITIES, key=NO_KEY), 'GET', CAPABILITIES, 401)
        self.check(self.http('GET', CAPABILITIES, key=self.settings.key + '-wrong'), 'GET',
                   CAPABILITIES, 401)
        self.check(reply, 'GET', CAPABILITIES, 200)
        body = self.body_json(reply)
        listed = [m.get('id') for m in self.body_json(self.http('GET', MODELS)).get('data', [])]
        if body['transcription_models'] != listed:
            self.fail('GET /v1/capabilities: transcription_models is not the list of GET /v1/models')
        if body['version'] != self.body_json(self.http('GET', HEALTH, key=NO_KEY)).get('version'):
            self.fail('GET /v1/capabilities: version is not the one of GET /health')

    # ---- what the model says about itself (`model_details`, #383) ---------------------------
    #
    # Only what is claimed is asked for: a member that is not there skips its case. That a word list
    # helps is not shown here; it needs speech, a right text and a measurement.

    def said(self):
        """The body of GET /v1/capabilities; {} from a server without the route."""
        reply = self.http('GET', CAPABILITIES)
        if reply.status == 404:
            return {}
        self.check(reply, 'GET', CAPABILITIES, 200)
        return self.body_json(reply)

    def claim(self, member):
        """The value of `member` for the model that the suite's requests go to."""
        entries = self.said().get('model_details') or []
        name = self.settings.model or self.body_json(self.http('GET', HEALTH, key=NO_KEY)).get('model')
        entry = next((e for e in entries if name in (e['id'], *e.get('aliases', ()))), None)
        if entry is None and name is None and len(entries) == 1:
            entry = entries[0]
        if entry is None:
            self.skipTest('the server says nothing about this model')
        if member not in entry:
            self.skipTest('the server does not say `%s`' % member)
        return entry[member]

    def accepts(self, fields, what):
        """The body of a transcription with these fields, which has to succeed."""
        try:
            reply = self.transcribe(fields)
            self.check(reply, 'POST', TRANSCRIBE, 200)
        except AssertionError as err:
            self.fail('%s: %s' % (what, err))
        return self.body_json(reply)

    def test_model_details_are_of_listed_models(self):
        body = self.said()
        if 'model_details' not in body:
            self.skipTest('the server does not say what its models can do')
        ids = [entry['id'] for entry in body['model_details']]
        if len(set(ids)) != len(ids):
            self.fail('GET /v1/capabilities: model_details has two entries for one id')
        if not set(ids) <= set(body['transcription_models']):
            self.fail('GET /v1/capabilities: model_details names a model that is not in transcription_models')

    def test_a_word_list_up_to_its_limit_and_beyond(self):
        claim = self.claim('word_list')
        if claim is False:
            self.skipTest('the model takes no word list')
        for times in (1, 2):
            # one token and one character for each `a`, with a space or without
            words = {'whisper_tokens': ' a', 'characters': 'a'}.get(claim['unit'])
            if words is None:
                self.skipTest('the suite does not know the unit')
            self.accepts({'hotwords': (words * claim['limit'] * times).strip()},
                         'word_list: a list of %d times the limit' % times)

    def test_a_field_the_model_does_not_take_changes_nothing(self):
        asked = 0
        for member, name in (('word_list', 'hotwords'), ('prompt', 'prompt')):
            with contextlib.suppress(unittest.SkipTest):
                if self.claim(member) is False:
                    asked += 1
                    plain = self.accepts({}, 'no field')
                    if self.accepts({name: 'JFK'}, name)['text'] != plain['text']:
                        self.fail('%s is false, and the field `%s` changes the text' % (member, name))
        if not asked:
            self.skipTest('neither word_list nor prompt is false')

    def test_the_languages_and_no_other(self):
        listed = self.claim('languages')
        for code in listed:
            self.accepts({'language': code}, 'languages: %s' % code)
        other = next(code for code in ('is', 'mt', 'sw') if code not in listed)
        reply = self.transcribe({'language': other})
        self.check(reply, 'POST', TRANSCRIBE, 422)
        if 'language' not in self.body_json(reply)['error']['message']:
            self.fail('languages: the 422 for another language does not name the field')

    def test_the_listed_request_fields(self):
        for name in self.claim('request_fields'):
            if name in REQUEST_VALUES:
                self.accepts({name: REQUEST_VALUES[name]}, 'request_fields: %s' % name)

    def test_time_stamps(self):
        claim = self.claim('timestamps')
        segments = self.accepts({'response_format': 'verbose_json'}, 'verbose_json').get('segments')
        if claim is False:
            if segments is not None:
                self.fail('timestamps is false, and the answer has segments')
        elif claim == 'segment':
            if not segments:
                self.fail('timestamps says segment, and the answer has no segments')
            times = [t for segment in segments for t in (segment['start'], segment['end'])]
            if times != sorted(times):
                self.fail('segments: the times go back')

    def test_a_recording_longer_than_the_longest_413(self):
        samples = int((self.claim('max_audio_s') + 1) * 16000)
        head = b'RIFF' + struct.pack('<I', 36 + 2 * samples) + b'WAVEfmt ' + struct.pack(
            '<IHHIIHH', 16, 1, 1, 16000, 32000, 2, 16) + b'data' + struct.pack('<I', 2 * samples)
        self.check(self.transcribe(audio=head + bytes(2 * samples)), 'POST', TRANSCRIBE, 413)

    def test_as_many_at_once_as_it_says(self):
        """For the backend itself. A gateway in front of it has a queue, and may refuse a key's second."""
        n = self.said().get('parallel_transcriptions')
        if n is None:
            self.skipTest('the server does not say `parallel_transcriptions`')
        with concurrent.futures.ThreadPoolExecutor(n) as pool:
            replies = list(pool.map(lambda _: self.transcribe(), range(n)))
        for reply in replies:
            self.check(reply, 'POST', TRANSCRIBE, 200)

    def test_no_punctuation_when_it_says_so(self):
        if self.claim('punctuation') is not False:
            self.skipTest('the text has punctuation')
        if any(mark in self.accepts({}, 'no field')['text'] for mark in ',.!?;:，。！？；：、'):
            self.fail('punctuation is false, and the text has some')

    # ---- /v1/audio/transcriptions ----------------------------------------------------------

    def test_transcription_requires_auth(self):
        self.check(self.transcribe(key=NO_KEY), 'POST', TRANSCRIBE, 401)
        self.check(self.transcribe(key=self.settings.key + '-wrong'), 'POST', TRANSCRIBE, 401)

    def test_transcription_json(self):
        reply = self.transcribe({'response_format': 'json'})
        self.check(reply, 'POST', TRANSCRIBE, 200)
        self.text_of(self.body_json(reply))

    def test_transcription_text_format(self):
        reply = self.transcribe({'response_format': 'text'})
        self.check(reply, 'POST', TRANSCRIBE, 200)
        if not reply.content_type.lower().startswith('text/plain'):
            self.fail('response_format=text: the content type is not text/plain')
        if not reply.body.strip():
            self.fail('response_format=text: the body is empty (is the audio speech?)')

    def test_extension_fields_accepted(self):
        listed = [name for name in EXTENSION_VALUES if name in self.capabilities()]
        if not listed:
            self.skipTest('the server lists none of the four extension capabilities in /health')
        failures = []
        for name in listed:
            try:
                self.check(self.transcribe({name: EXTENSION_VALUES[name]}), 'POST', TRANSCRIBE, 200)
            except AssertionError as err:
                failures.append('%s: %s' % (name, err))
        if failures:
            self.fail('; '.join(failures))

    def test_unknown_field_ignored(self):
        self.check(self.transcribe({'x_whispernib_unknown_field': '1'}), 'POST', TRANSCRIBE, 200)

    def test_no_post_processing_returns_raw_text(self):
        reply = self.transcribe()
        self.check(reply, 'POST', TRANSCRIBE, 200)
        body = self.body_json(reply)
        self.text_of(body)
        if 'raw_text' in body:
            self.fail('without post_processing the body must not carry raw_text (the compatibility '
                      'rule: an absent field behaves as before)')

    def post_processed(self, rules):
        reply = self.transcribe({'post_processing': json.dumps(rules)}, json_fields=('post_processing',))
        self.check(reply, 'POST', TRANSCRIBE, 200)
        body = self.body_json(reply)
        text = self.text_of(body)
        raw = body.get('raw_text')
        if not isinstance(raw, str) or not raw.strip():
            self.fail('with post_processing the body must carry the unprocessed raw_text')
        if PP_TO not in text:
            self.fail('the replacement %s was not applied to text (the audio must say %r)'
                      % (PP_TO, PP_FROM))
        if PP_TO in raw:
            self.fail('raw_text must be the text before post-processing but already holds %s' % PP_TO)

    def test_partial_post_processing(self):
        self.need_capability('post_processing')
        self.post_processed(PP_PARTIAL)

    def test_full_post_processing(self):
        self.need_capability('post_processing')
        self.post_processed(PP_FULL)

    def test_oversized_upload_413(self):
        limit = self.settings.max_upload_bytes
        if limit is None:
            self.skipTest('no --max-upload-bytes given')
        reply = self.transcribe(audio=b'\0' * (limit + 1))
        self.check(reply, 'POST', TRANSCRIBE, 413)


# ---- running -------------------------------------------------------------------------------

class Result(unittest.TestResult):
    """Collects one outcome per case and prints one line as each finishes. A message is the
    assertion text (which this module keeps free of values) or, for an unexpected exception,
    the exception class and, for a network error, its text; never a traceback with locals."""

    def __init__(self, out):
        super().__init__()
        self.out = out
        self.cases = []
        self._start = {}

    def startTest(self, test):
        super().startTest(test)
        self._start[test.id()] = time.monotonic()

    def _record(self, test, outcome, message=''):
        name = test.id().rsplit('.', 1)[-1]
        seconds = time.monotonic() - self._start.get(test.id(), time.monotonic())
        self.cases.append({'name': name, 'outcome': outcome, 'message': message,
                           'seconds': round(seconds, 3)})
        label = {'pass': 'PASS', 'fail': 'FAIL', 'error': 'ERROR', 'skip': 'SKIP'}[outcome]
        line = '%s %s' % (label, name)
        if message:
            line += ': ' + message
        print(line, file=self.out, flush=True)

    def addSuccess(self, test):
        super().addSuccess(test)
        self._record(test, 'pass')

    def addSkip(self, test, reason):
        super().addSkip(test, reason)
        self._record(test, 'skip', reason)

    def addFailure(self, test, err):
        super().addFailure(test, err)
        self._record(test, 'fail', str(err[1]))

    def addError(self, test, err):
        super().addError(test, err)
        exc = err[1]
        if isinstance(exc, (OSError, urllib.error.URLError)):
            message = '%s: %s' % (type(exc).__name__, exc)
        else:
            message = type(exc).__name__
        self._record(test, 'error', message)

    def counts(self):
        return {kind: sum(1 for c in self.cases if c['outcome'] == kind)
                for kind in ('pass', 'fail', 'error', 'skip')}


def load_suite(settings):
    bound = type('ServerContract', (ServerContract,), {'settings': settings, '_capabilities': None})
    return unittest.defaultTestLoader.loadTestsFromTestCase(bound)


def run_suite(settings, out):
    """(Result, counts). Cases run in alphabetical order; each is independent."""
    result = Result(out)
    load_suite(settings).run(result)
    return result
