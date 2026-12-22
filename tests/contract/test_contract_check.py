# Copyright 2026 Iblis Lin <iblis@apache.org>
# SPDX-License-Identifier: Apache-2.0
"""
tools/contract_check.py and tests/contract/server_suite.py: the black-box contract suite (#19,
server plan Task 6). The suite is only worth running against a real server if it fails when a
server is wrong, so every test here points it at an in-process fake that is deliberately wrong
in exactly one way (and one fake that is right). The fakes are plain stdlib http.server and
need no GPU, no model and no network beyond 127.0.0.1.

Run: ~/venv/whisper-nib-314/bin/python -m unittest discover -s tests/contract -t . -v
"""
import os
import sys
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
import sandboxed  # noqa: E402,F401
import contextlib
import importlib.util
import io
import json
import os
import shutil
import sys
import tempfile
import threading
import unittest
import wave
from email.parser import BytesParser
from email.policy import HTTP
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

REPO = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
sys.path.insert(0, REPO)

_SPEC = importlib.util.spec_from_file_location(
    'contract_check', os.path.join(REPO, 'tools', 'contract_check.py'))
contract_check = importlib.util.module_from_spec(_SPEC)

KEY = 'k-ABCDEFGH-contract-test-key'
SENTINEL = 'ZZ-SENTINEL-7f3a'
TRANSCRIPT = 'ask not what your country can do for you'
ALL_CAPS = ['hotwords', 'vad_filter', 'condition_on_previous_text', 'temperature_fallback',
            'post_processing']


class Fake:
    """A server that follows docs/api/openapi.yaml, with one optional defect per flag."""

    DEFAULTS = {
        'version': '0.3.0',          # None: /health carries no version
        'capabilities': ALL_CAPS,    # None: /health carries no capabilities
        'open_auth': False,          # True: every endpoint answers without a key
        'reject_field': None,        # a form field name this server answers 422 to
        'omit_text': False,          # the 200 body has no `text`
        'raw_text_always': False,    # raw_text even when post_processing was not sent
        'pp_ignored': False,         # post_processing is accepted but not applied
        'max_upload': None,          # bytes; None: the limit is declared by nobody
        'enforce_max': True,         # False: an oversized upload is decoded anyway
        'sentinel': False,           # the transcript carries SENTINEL
        'bad_shape': False,          # `text` is a list holding the transcript
        'models': ['whisper-1'],
        'capabilities_route': {},    # members put over the right answer; None: no such route
        'capabilities_open': False,  # True: GET /v1/capabilities answers without a key
        'drop_unknown_field': False,  # an unknown form field is answered 422
    }

    def __init__(self, **flags):
        unknown = set(flags) - set(self.DEFAULTS)
        assert not unknown, unknown
        self.flags = dict(self.DEFAULTS, **flags)
        self.requests = []
        fake = self

        class Handler(BaseHTTPRequestHandler):
            def log_message(self, *args):
                pass

            def _send(self, code, body, ctype='application/json'):
                data = body if isinstance(body, bytes) else json.dumps(body).encode('utf-8')
                self.send_response(code)
                self.send_header('Content-Type', ctype)
                self.send_header('Content-Length', str(len(data)))
                self.end_headers()
                self.wfile.write(data)

            def _error(self, code, kind, message):
                self._send(code, {'error': {'message': message, 'type': kind}})

            def _authorised(self):
                if fake.flags['open_auth']:
                    return True
                if self.headers.get('Authorization') == 'Bearer ' + KEY:
                    return True
                self._error(401, 'authentication_error', 'invalid api key')
                return False

            def do_GET(self):
                if self.path == '/health':
                    body = {'status': 'ok', 'ready': True}
                    if fake.flags['version'] is not None:
                        body['version'] = fake.flags['version']
                    if fake.flags['capabilities'] is not None:
                        body['capabilities'] = fake.flags['capabilities']
                    self._send(200, body)
                elif self.path == '/v1/models':
                    if self._authorised():
                        self._send(200, {'object': 'list', 'data': [
                            {'id': m, 'object': 'model'} for m in fake.flags['models']]})
                elif self.path == '/v1/capabilities' and fake.flags['capabilities_route'] is not None:
                    if fake.flags['capabilities_open'] or self._authorised():
                        self._send(200, {'version': fake.flags['version'],
                                         'transcription_models': fake.flags['models'],
                                         **fake.flags['capabilities_route']})
                else:
                    self._error(404, 'invalid_request_error', 'not found')

            def do_POST(self):
                body = self.rfile.read(int(self.headers['Content-Length']))
                if self.path != '/v1/audio/transcriptions':
                    self._error(404, 'invalid_request_error', 'not found')
                    return
                if not self._authorised():
                    return
                msg = BytesParser(policy=HTTP).parsebytes(
                    b'Content-Type: ' + self.headers['Content-Type'].encode() + b'\r\n\r\n' + body)
                fields, audio = {}, b''
                for part in msg.iter_parts():
                    name = part.get_param('name', header='content-disposition')
                    payload = part.get_payload(decode=True)
                    if name == 'file':
                        audio = payload
                    else:
                        fields[name] = payload.decode('utf-8')
                fake.requests.append(fields)
                limit = fake.flags['max_upload']
                if limit is not None and fake.flags['enforce_max'] and len(audio) > limit:
                    self._error(413, 'invalid_request_error', 'file too large')
                    return
                reject = fake.flags['reject_field']
                if reject and reject in fields:
                    self._error(422, 'invalid_request_error', 'invalid field: ' + reject)
                    return
                if fake.flags['drop_unknown_field'] and any(k.startswith('x_') for k in fields):
                    self._error(422, 'invalid_request_error', 'unknown field')
                    return
                text = TRANSCRIPT + (' ' + SENTINEL if fake.flags['sentinel'] else '')
                raw = None
                if 'post_processing' in fields and not fake.flags['pp_ignored']:
                    raw = text
                    for rule in json.loads(fields['post_processing']).get('replacements', []):
                        old, _, new = rule.partition('=>')
                        text = text.replace(old, new)
                elif 'post_processing' in fields:
                    raw = text
                if fake.flags['raw_text_always'] and raw is None:
                    raw = text
                if fields.get('response_format') == 'text':
                    self._send(200, text.encode('utf-8'), 'text/plain; charset=utf-8')
                    return
                out = {} if fake.flags['omit_text'] else {'text': text}
                if fake.flags['bad_shape']:
                    out = {'text': [text]}
                if raw is not None:
                    out['raw_text'] = raw
                self._send(200, out)

        self.server = ThreadingHTTPServer(('127.0.0.1', 0), Handler)
        self.url = 'http://127.0.0.1:%d' % self.server.server_address[1]
        self.thread = threading.Thread(target=self.server.serve_forever, daemon=True)

    def __enter__(self):
        self.thread.start()
        return self

    def __exit__(self, *exc):
        self.server.shutdown()
        self.server.server_close()
        self.thread.join()


def write_wav(path):
    with wave.open(path, 'wb') as w:
        w.setnchannels(1)
        w.setsampwidth(2)
        w.setframerate(16000)
        w.writeframes(b'\0\0' * 1600)


class ContractCheckCase(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        _SPEC.loader.exec_module(contract_check)

    def setUp(self):
        self.tmp = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, self.tmp, True)
        self.key_file = os.path.join(self.tmp, 'key')
        with open(self.key_file, 'w', encoding='utf-8') as f:
            f.write(KEY + '\n')
        self.audio = os.path.join(self.tmp, 'a.wav')
        write_wav(self.audio)
        self.report = os.path.join(self.tmp, 'report.json')

    def run_check(self, fake, *extra, with_report=True):
        argv = ['--url', fake.url, '--key-file', self.key_file, '--audio', self.audio, *extra]
        if with_report:
            argv += ['--json-report', self.report]
        out, err = io.StringIO(), io.StringIO()
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
            code = contract_check.main(argv)
        self.assertNotIn(KEY, out.getvalue() + err.getvalue(), 'the key was printed')
        return code, out.getvalue(), err.getvalue()

    def failing_lines(self, out):
        return [line for line in out.splitlines() if line.startswith(('FAIL', 'ERROR'))]

    def assertFails(self, out, case, *must_mention):
        lines = [line for line in self.failing_lines(out) if case in line]
        self.assertTrue(lines, 'no FAIL line names %s in:\n%s' % (case, out))
        for word in must_mention:
            self.assertTrue(any(word in line for line in lines),
                            '%s: the failure does not mention %r:\n%s' % (case, word, '\n'.join(lines)))


class RightServer(ContractCheckCase):
    def test_a_conforming_server_passes_every_case(self):
        with Fake() as fake:
            code, out, _ = self.run_check(fake)
        self.assertEqual(code, 0, out)
        self.assertEqual(self.failing_lines(out), [])
        for case in ('test_health_public_and_versioned', 'test_models_requires_auth',
                     'test_transcription_requires_auth', 'test_transcription_json',
                     'test_transcription_text_format', 'test_extension_fields_accepted',
                     'test_unknown_field_ignored', 'test_no_post_processing_returns_raw_text',
                     'test_partial_post_processing', 'test_full_post_processing'):
            self.assertIn('PASS ' + case, out)

    def test_a_server_from_before_the_capabilities_route_is_skipped_visibly(self):
        with Fake() as fake:
            _, out, _ = self.run_check(fake)
        self.assertIn('PASS test_capabilities_require_auth_and_name_the_models', out)
        with Fake(capabilities_route=None) as fake:
            code, out, _ = self.run_check(fake)
        self.assertEqual(code, 0, out)
        self.assertIn('SKIP test_capabilities_require_auth_and_name_the_models', out)

    def test_a_release_and_a_release_candidate_version_both_pass(self):
        for version in ('0.3.0', '10.20.30', '0.3.0-rc.1', '0.3.0-rc.12'):
            with self.subTest(version=version):
                with Fake(version=version) as fake:
                    code, out, _ = self.run_check(fake)
                self.assertEqual(code, 0, out)
                self.assertIn('PASS test_health_public_and_versioned', out)

    def test_json_report_lists_every_case_without_the_url(self):
        with Fake() as fake:
            self.run_check(fake)
            url = fake.url
        with open(self.report, encoding='utf-8') as f:
            raw = f.read()
        report = json.loads(raw)
        names = {c['name'] for c in report['cases']}
        self.assertIn('test_transcription_json', names)
        self.assertEqual({c['outcome'] for c in report['cases']} - {'pass', 'skip'}, set())
        self.assertNotIn(url, raw)

    def test_a_server_that_does_not_claim_post_processing_skips_those_cases_visibly(self):
        caps = [c for c in ALL_CAPS if c != 'post_processing']
        with Fake(capabilities=caps) as fake:
            code, out, _ = self.run_check(fake)
        self.assertEqual(code, 0, out)
        self.assertIn('SKIP test_partial_post_processing', out)
        self.assertIn('SKIP test_full_post_processing', out)
        self.assertIn('post_processing', out.split('SKIP test_partial_post_processing', 1)[1].splitlines()[0])


class WrongServers(ContractCheckCase):
    """One defect per test: the exit code is 1 and the line names the case and the culprit."""

    def test_health_without_version(self):
        with Fake(version=None) as fake:
            code, out, _ = self.run_check(fake)
        self.assertEqual(code, 1, out)
        self.assertFails(out, 'test_health_public_and_versioned', 'version')

    def test_health_version_that_is_not_semver(self):
        with Fake(version='latest') as fake:
            code, out, _ = self.run_check(fake)
        self.assertEqual(code, 1, out)
        self.assertFails(out, 'test_health_public_and_versioned', 'version')

    def test_health_version_that_is_a_prefix_match_only(self):
        # #31: X.Y.Z followed by anything used to pass; only X.Y.Z and X.Y.Z-rc.N are release forms
        for version in ('0.3.0-beta', '0.3.0-rc', '0.3.0-rc.', '0.3.0-rc.1x', '0.3.0.1', '0.3.0 '):
            with self.subTest(version=version):
                with Fake(version=version) as fake:
                    code, out, _ = self.run_check(fake)
                self.assertEqual(code, 1, out)
                self.assertFails(out, 'test_health_public_and_versioned', 'version')

    def test_server_that_answers_without_a_key(self):
        with Fake(open_auth=True) as fake:
            code, out, _ = self.run_check(fake)
        self.assertEqual(code, 1, out)
        self.assertFails(out, 'test_models_requires_auth', '401')
        self.assertFails(out, 'test_transcription_requires_auth', '401')

    def test_capabilities_that_break_the_contract(self):
        for flags, word in (({'capabilities_open': True}, '401'),
                            ({'capabilities_route': {'transcription_models': ['another']}},
                             'transcription_models'),
                            ({'capabilities_route': {'version': '9.9.9'}}, 'version'),
                            ({'capabilities_route': {'streaming_preview': {}}}, 'protocol')):
            with self.subTest(flags=flags):
                with Fake(**flags) as fake:
                    code, out, _ = self.run_check(fake)
                self.assertEqual(code, 1, out)
                self.assertFails(out, 'test_capabilities_require_auth_and_name_the_models', word)

    def test_server_that_answers_422_to_vad_filter(self):
        with Fake(reject_field='vad_filter') as fake:
            code, out, _ = self.run_check(fake)
        self.assertEqual(code, 1, out)
        self.assertFails(out, 'test_extension_fields_accepted', 'vad_filter')

    def test_response_without_the_required_text_field_names_it(self):
        # The mutation of Task 6: a required response field is missing.
        with Fake(omit_text=True) as fake:
            code, out, _ = self.run_check(fake)
        self.assertEqual(code, 1, out)
        self.assertFails(out, 'test_transcription_json', "'text' is a required property")

    def test_unknown_field_is_not_ignored(self):
        with Fake(drop_unknown_field=True) as fake:
            code, out, _ = self.run_check(fake)
        self.assertEqual(code, 1, out)
        self.assertFails(out, 'test_unknown_field_ignored', '422')

    def test_raw_text_without_post_processing(self):
        with Fake(raw_text_always=True) as fake:
            code, out, _ = self.run_check(fake)
        self.assertEqual(code, 1, out)
        self.assertFails(out, 'test_no_post_processing_returns_raw_text', 'raw_text')

    def test_post_processing_accepted_but_not_applied(self):
        with Fake(pp_ignored=True) as fake:
            code, out, _ = self.run_check(fake)
        self.assertEqual(code, 1, out)
        self.assertFails(out, 'test_partial_post_processing', 'COUNTRY')
        self.assertFails(out, 'test_full_post_processing', 'COUNTRY')

    def test_models_list_is_empty(self):
        with Fake(models=[]) as fake:
            code, out, _ = self.run_check(fake)
        self.assertEqual(code, 1, out)
        self.assertFails(out, 'test_models_requires_auth', 'data')

    def test_a_listed_capability_that_is_missing(self):
        caps = [c for c in ALL_CAPS if c != 'vad_filter']
        with Fake(capabilities=caps) as fake:
            code, out, _ = self.run_check(fake, '--expect-capability', 'vad_filter')
        self.assertEqual(code, 1, out)
        self.assertFails(out, 'test_expected_capabilities_listed', 'vad_filter')

    def test_expected_capabilities_that_are_listed_pass(self):
        with Fake() as fake:
            code, out, _ = self.run_check(fake, '--expect-capability', 'vad_filter',
                                          '--expect-capability', 'post_processing')
        self.assertEqual(code, 0, out)
        self.assertIn('PASS test_expected_capabilities_listed', out)

    def test_no_server_listening_is_a_failure_not_a_misconfiguration(self):
        with Fake() as fake:
            url = fake.url
        argv = ['--url', url, '--key-file', self.key_file, '--audio', self.audio]
        out, err = io.StringIO(), io.StringIO()
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
            code = contract_check.main(argv)
        self.assertEqual(code, 1, out.getvalue())
        self.assertTrue(self.failing_lines(out.getvalue()))


class OversizedUpload(ContractCheckCase):
    def test_not_run_without_the_option(self):
        with Fake(max_upload=5000) as fake:
            code, out, _ = self.run_check(fake)
        self.assertEqual(code, 0, out)
        self.assertIn('SKIP test_oversized_upload_413', out)

    def test_a_server_that_enforces_its_limit_passes(self):
        with Fake(max_upload=5000) as fake:
            code, out, _ = self.run_check(fake, '--max-upload-bytes', '5000')
        self.assertEqual(code, 0, out)
        self.assertIn('PASS test_oversized_upload_413', out)

    def test_a_server_that_decodes_an_oversized_upload_fails(self):
        with Fake(max_upload=5000, enforce_max=False) as fake:
            code, out, _ = self.run_check(fake, '--max-upload-bytes', '5000')
        self.assertEqual(code, 1, out)
        self.assertFails(out, 'test_oversized_upload_413', '413')


class Misconfigured(ContractCheckCase):
    def call(self, argv):
        out, err = io.StringIO(), io.StringIO()
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
            code = contract_check.main(argv)
        return code, out.getvalue(), err.getvalue()

    def test_no_url_is_exit_2(self):
        code, _, err = self.call(['--key-file', self.key_file, '--audio', self.audio])
        self.assertEqual(code, 2)
        self.assertIn('--url', err)

    def test_missing_key_file_is_exit_2(self):
        code, _, err = self.call(['--url', 'http://127.0.0.1:9', '--audio', self.audio,
                                  '--key-file', os.path.join(self.tmp, 'nope')])
        self.assertEqual(code, 2)
        self.assertIn('key', err)

    def test_empty_key_file_is_exit_2(self):
        open(self.key_file, 'w').close()
        code, _, err = self.call(['--url', 'http://127.0.0.1:9', '--audio', self.audio,
                                  '--key-file', self.key_file])
        self.assertEqual(code, 2)

    def test_missing_audio_is_exit_2(self):
        code, _, err = self.call(['--url', 'http://127.0.0.1:9', '--key-file', self.key_file,
                                  '--audio', os.path.join(self.tmp, 'nope.wav')])
        self.assertEqual(code, 2)
        self.assertIn('audio', err)

    def test_url_that_is_not_http_is_exit_2(self):
        code, _, err = self.call(['--url', 'ftp://example.invalid', '--key-file', self.key_file,
                                  '--audio', self.audio])
        self.assertEqual(code, 2)

    def test_non_positive_max_upload_is_exit_2(self):
        code, _, _ = self.call(['--url', 'http://127.0.0.1:9', '--key-file', self.key_file,
                                '--audio', self.audio, '--max-upload-bytes', '0'])
        self.assertEqual(code, 2)


class Privacy(ContractCheckCase):
    """The suite never prints or stores what the server transcribed (the audio may be a private
    recording). Sentinel discipline of tools/server_bench.py: a marker the fake puts into every
    transcript must not appear in stdout, stderr or the JSON report, passing or failing."""

    def assertNoSentinel(self, *streams):
        for stream in streams:
            self.assertNotIn(SENTINEL, stream)

    def read_report(self):
        with open(self.report, encoding='utf-8') as f:
            return f.read()

    def test_a_passing_run_leaves_no_transcript_behind(self):
        with Fake(sentinel=True) as fake:
            code, out, err = self.run_check(fake)
        self.assertEqual(code, 0, out)
        self.assertNoSentinel(out, err, self.read_report())

    def test_a_failing_run_leaves_no_transcript_behind(self):
        # pp_ignored: the assertions about the text fail; bad_shape: the validator rejects a
        # `text` that holds the sentinel, and its message would quote the value if unredacted.
        for flags in ({'pp_ignored': True}, {'bad_shape': True}, {'raw_text_always': True}):
            with self.subTest(flags=flags), Fake(sentinel=True, **flags) as fake:
                code, out, err = self.run_check(fake)
                self.assertEqual(code, 1, out)
                self.assertTrue(self.failing_lines(out))
                self.assertNoSentinel(out, err, self.read_report())

    def test_the_text_format_is_not_echoed_either(self):
        with Fake(sentinel=True, bad_shape=True) as fake:
            code, out, err = self.run_check(fake)
        self.assertNoSentinel(out, err)
        self.assertEqual(code, 1)


if __name__ == '__main__':
    unittest.main()
