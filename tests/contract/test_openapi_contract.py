# Copyright 2026 Iblis Lin <iblis@apache.org>
# SPDX-License-Identifier: Apache-2.0
"""
tests/contract/openapi_contract.py: the validator that checks a request or a response against
docs/api/openapi.yaml (#19, server plan Task 4). Every request body here is built by hand, so a
wrong validator cannot agree with a wrong client by accident.

Run: ~/venv/whisper-nib-314/bin/python -m unittest discover -s tests/contract -t . -v
"""
import os
import sys
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
import sandboxed  # noqa: E402,F401
import json
import os
import sys
import unittest

# tools/run_tests_parallel.py discovers this module with tests/ as the top level, where
# `tests.contract` is not importable unless the repository root is on the path.
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__)))))

from tests.contract.openapi_contract import load_spec, validate_request, validate_response  # noqa: E402

BOUNDARY = 'testboundary7MA4YWxkTrZu0gW'
CONTENT_TYPE = f'multipart/form-data; boundary={BOUNDARY}'
PATH = '/v1/audio/transcriptions'


def part(name, value, content_type=None, filename=None):
    disposition = f'Content-Disposition: form-data; name="{name}"'
    if filename:
        disposition += f'; filename="{filename}"'
    head = disposition + '\r\n'
    if content_type:
        head += f'Content-Type: {content_type}\r\n'
    payload = value if isinstance(value, bytes) else value.encode('utf-8')
    return f'--{BOUNDARY}\r\n{head}\r\n'.encode() + payload + b'\r\n'


def multipart(*parts):
    return b''.join(parts) + f'--{BOUNDARY}--\r\n'.encode()


def audio():
    return part('file', b'RIFF\x00\x01binary', 'audio/wav', 'audio.wav')


def post(spec, *parts):
    return validate_request(spec, 'POST', PATH, CONTENT_TYPE, multipart(*parts))


class Spec(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.spec = load_spec()

    def mentions(self, errors, word):
        self.assertTrue(errors, 'expected at least one error')
        self.assertTrue(any(word in e for e in errors), f'no error names {word!r}: {errors}')


class LoadSpec(Spec):
    def test_all_refs_are_resolved(self):
        self.assertNotIn('$ref', json.dumps(self.spec))

    def test_control_the_spec_has_content(self):
        self.assertIn('/health', self.spec['paths'])
        self.assertIn('post_processing', json.dumps(self.spec['paths'][PATH]))


class Requests(Spec):
    def test_valid_request_has_no_errors(self):
        self.assertEqual(post(self.spec, audio(), part('model', 'whisper-1'), part('language', 'zh'),
                              part('temperature', '0.2'), part('vad_filter', 'true'),
                              part('condition_on_previous_text', 'false')), [])

    def test_file_alone_is_valid(self):
        self.assertEqual(post(self.spec, audio()), [])

    def test_missing_file_names_the_file(self):
        errors = post(self.spec, part('model', 'whisper-1'))
        self.assertEqual(len(errors), 1, errors)
        self.mentions(errors, 'file')

    def test_vad_filter_not_a_boolean(self):
        errors = post(self.spec, audio(), part('vad_filter', 'maybe'))
        self.mentions(errors, 'vad_filter')

    def test_temperature_not_a_number(self):
        self.mentions(post(self.spec, audio(), part('temperature', 'warm')), 'temperature')

    def test_response_format_outside_the_enum(self):
        self.mentions(post(self.spec, audio(), part('response_format', 'srt')), 'response_format')

    def test_temperature_fallback_pattern(self):
        self.assertEqual(post(self.spec, audio(), part('temperature_fallback', '0.0,0.2,0.4')), [])
        self.mentions(post(self.spec, audio(), part('temperature_fallback', 'hot')),
                      'temperature_fallback')

    def test_post_processing_json_is_decoded_and_checked(self):
        rules = json.dumps({'opencc_config': 's2twp', 'cjk_latin_spacing': True, 'replacements': ['a=>b']})
        self.assertEqual(post(self.spec, audio(),
                              part('post_processing', rules, 'application/json')), [])
        bad = json.dumps({'cjk_latin_spacing': 'yes'})
        self.mentions(post(self.spec, audio(), part('post_processing', bad, 'application/json')),
                      'cjk_latin_spacing')

    def test_post_processing_that_is_not_json(self):
        errors = post(self.spec, audio(), part('post_processing', 'not json {', 'application/json'))
        self.mentions(errors, 'post_processing')

    def test_unknown_form_field_is_tolerated(self):
        self.assertEqual(post(self.spec, audio(), part('some_future_field', 'x')), [])

    def test_wrong_content_type(self):
        errors = validate_request(self.spec, 'POST', PATH, 'application/json', b'{}')
        self.mentions(errors, 'multipart/form-data')

    def test_unknown_path_and_method(self):
        self.mentions(validate_request(self.spec, 'POST', '/v1/nope', CONTENT_TYPE, b''), '/v1/nope')
        self.mentions(validate_request(self.spec, 'DELETE', PATH, CONTENT_TYPE, b''), 'DELETE')

    def test_body_that_is_not_multipart(self):
        errors = validate_request(self.spec, 'POST', PATH, CONTENT_TYPE, b'plain text, no boundary')
        self.assertTrue(errors)


class Responses(Spec):
    def check(self, path, status, content_type, body, method='GET'):
        return validate_response(self.spec, method, path, status, content_type, body)

    def test_health_ok(self):
        body = json.dumps({'status': 'ok', 'version': '0.3.0', 'capabilities': ['hotwords'],
                           'ready': True}).encode()
        self.assertEqual(self.check('/health', 200, 'application/json', body), [])

    def test_health_without_version(self):
        body = json.dumps({'status': 'ok', 'capabilities': [], 'ready': True}).encode()
        self.mentions(self.check('/health', 200, 'application/json', body), 'version')

    def test_health_tolerates_new_members(self):
        body = json.dumps({'status': 'ok', 'version': '0.3.0', 'capabilities': [], 'ready': False,
                           'gpu': 'x'}).encode()
        self.assertEqual(self.check('/health', 200, 'application/json; charset=utf-8', body), [])

    def test_health_with_the_account_service(self):
        # #48: optional; a server without an account service omits both the member and the value
        body = json.dumps({'status': 'ok', 'version': '0.3.0', 'ready': True,
                           'capabilities': ['accounts', 'hotwords'],
                           'accounts': {'url': 'https://whisper.example.com',
                                        'app_sign_in': True}}).encode()
        self.assertEqual(self.check('/health', 200, 'application/json', body), [])

    def test_health_accounts_member_has_the_documented_types(self):
        for accounts in ({'url': 5, 'app_sign_in': True},
                         {'url': 'https://whisper.example.com', 'app_sign_in': 'yes'},
                         'https://whisper.example.com'):
            with self.subTest(accounts=accounts):
                body = json.dumps({'status': 'ok', 'version': '0.3.0', 'ready': True,
                                   'capabilities': [], 'accounts': accounts}).encode()
                self.assertNotEqual(self.check('/health', 200, 'application/json', body), [])

    def test_models(self):
        body = json.dumps({'object': 'list', 'data': [{'id': 'm', 'object': 'model'}]}).encode()
        self.assertEqual(self.check('/v1/models', 200, 'application/json', body), [])
        self.mentions(self.check('/v1/models', 200, 'application/json', b'{"object": "list"}'), 'data')

    def capabilities(self, entry=None, **members):
        body = {'version': '0.5.0', 'transcription_models': ['m'], **members}
        if entry is not None:
            body['model_details'] = [entry]
        return self.check('/v1/capabilities', 200, 'application/json', json.dumps(body).encode())

    # one value that is right for each member of an entry, and values that are not (#383)
    LIMITED = ({'limit': 223, 'unit': 'whisper_tokens'}, (True, 223, {}, {'limit': 223}, {'unit': 'x'},
                                                          {'limit': 0, 'unit': 'x'}))
    DETAILS = {
        'aliases': (['old'], ('old', [1])),
        'languages': (['zh', 'en'], ('zh', [], [1])),
        'punctuation': (True, ('yes', 1)),
        'word_list': LIMITED,
        'prompt': LIMITED,
        'request_fields': (['vad_filter'], ('vad_filter', [1], False)),
        'window_s': (30, (True, 0, '30')),
        'max_audio_s': (819, (False, 0, '819')),
        'timestamps': ('segment', (True, 1)),
        'corrections': ({'format': 'whispernib-corrections.v1', 'limit': 500},
                        (True, {'format': 'x'}, {'limit': 1})),
    }
    CAN_BE_FALSE = ('punctuation', 'word_list', 'prompt', 'window_s', 'timestamps', 'corrections')

    def test_a_model_may_say_nothing_about_itself(self):
        self.assertEqual(self.capabilities(), [])
        self.assertEqual(self.capabilities({'id': 'm'}), [])
        self.mentions(self.capabilities({'punctuation': True}), 'id')

    def test_every_member_of_an_entry_takes_its_value_and_no_other(self):
        schema = self.spec['components']['schemas']['ModelDetails']['properties']
        self.assertEqual(set(schema), {'id', *self.DETAILS}, 'a member without a row here')
        for name, (right, wrong) in self.DETAILS.items():
            self.assertEqual(self.capabilities({'id': 'm', name: right}), [], name)
            for value in wrong:
                with self.subTest(name=name, value=value):
                    self.mentions(self.capabilities({'id': 'm', name: value}), name)

    def test_false_says_that_the_model_cannot(self):
        for name in self.DETAILS:
            errors = self.capabilities({'id': 'm', name: False})
            self.assertEqual(errors == [], name in self.CAN_BE_FALSE, (name, errors))

    def test_an_unknown_word_or_member_is_no_error(self):
        # a later server may say it: words are open, as in the capabilities of /health
        self.assertEqual(self.capabilities({'id': 'm', 'timestamps': 'word', 'request_fields': ['new'],
                                            'word_list': {'limit': 9, 'unit': 'new', 'keeps': 'new',
                                                          'more': 1}, 'more': 1}), [])

    def test_parallel_transcriptions_is_a_count(self):
        self.assertEqual(self.capabilities(parallel_transcriptions=1), [])
        for value in (0, '2', 1.5):
            self.mentions(self.capabilities(parallel_transcriptions=value), 'parallel_transcriptions')

    def test_every_example_of_the_capabilities_fits_its_schema(self):
        media = self.spec['paths']['/v1/capabilities']['get']['responses']['200']['content']
        examples = media['application/json']['examples']
        self.assertTrue(any('model_details' in e['value'] for e in examples.values()))
        for name, example in examples.items():
            body = json.dumps(example['value']).encode()
            self.assertEqual(self.check('/v1/capabilities', 200, 'application/json', body), [], name)

    def test_segments_of_a_transcription(self):
        def answer(segments):
            return self.check(PATH, 200, 'application/json',
                              json.dumps({'text': 'x', 'segments': segments}).encode(), 'POST')
        self.assertEqual(answer([{'start': 0, 'end': 1.5, 'text': 'x', 'more': 1}]), [])
        self.mentions(answer([{'start': 0, 'text': 'x'}]), 'end')

    def test_transcription_with_an_extra_member_is_valid(self):
        body = b'{"text": "x", "extra": 1}'
        self.assertEqual(self.check(PATH, 200, 'application/json', body, 'POST'), [])

    def test_transcription_without_text(self):
        self.mentions(self.check(PATH, 200, 'application/json', b'{"raw_text": "x"}', 'POST'), 'text')

    def test_text_plain_response(self):
        self.assertEqual(self.check(PATH, 200, 'text/plain; charset=utf-8', 'hello'.encode(), 'POST'), [])

    def test_undeclared_status(self):
        errors = self.check(PATH, 418, 'application/json', b'{}', 'POST')
        self.mentions(errors, '418')

    def test_error_body_shape(self):
        ok = json.dumps({'error': {'message': 'm', 'type': 'invalid_request_error'}}).encode()
        self.assertEqual(self.check(PATH, 422, 'application/json', ok, 'POST'), [])
        self.mentions(self.check(PATH, 422, 'application/json', b'{"error": {"message": "m"}}', 'POST'),
                      'type')

    def test_body_that_is_not_json(self):
        self.mentions(self.check('/health', 200, 'application/json', b'<html>'), 'JSON')

    def test_undeclared_content_type(self):
        self.mentions(self.check('/health', 200, 'text/html', b'<html>'), 'text/html')

    def test_unknown_path(self):
        self.mentions(self.check('/nope', 200, 'application/json', b'{}'), '/nope')


if __name__ == '__main__':
    unittest.main()
