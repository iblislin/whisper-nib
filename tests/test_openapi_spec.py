# Copyright 2026 Iblis Lin <iblis@apache.org>
# SPDX-License-Identifier: Apache-2.0
"""
docs/api/openapi.yaml: the structure of the contract between the app and its server (#19).

These tests read the spec with PyYAML only (no OpenAPI library): they pin the shape the plan
promises (docs/superpowers/plans/2026-12-09-server-0.3.0.md, Task 2) and tie it to the code
that must agree with it (config_models.PostProcessing, pyproject's version, the fields
transcribe_api sends). Request/response validation against the spec is Task 4's job.

Run: QT_QPA_PLATFORM=offscreen ~/venv/whisper-nib-314/bin/python -m unittest tests.test_openapi_spec -v
"""
import os
import sys
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import sandboxed  # noqa: E402,F401
import os
import re
import sys
import tomllib
import unittest

import yaml

REPO = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(REPO, 'src'))

from whispernib import config_models  # noqa: E402

SPEC_PATH = os.path.join(REPO, 'docs', 'api', 'openapi.yaml')

with open(SPEC_PATH, encoding='utf-8') as _f:
    SPEC = yaml.safe_load(_f)

EXTENSION_FIELDS = {'hotwords', 'vad_filter', 'condition_on_previous_text',
                    'temperature_fallback', 'post_processing'}
# what transcribe_api sends today (transcription.py, _extension_fields and the OpenAI call)
APP_SENT_FIELDS = {'file', 'model', 'language', 'prompt', 'temperature'} | EXTENSION_FIELDS - {'post_processing'}


def resolve(node):
    """Follow a local '#/...' $ref (one level at a time) until a concrete node is reached."""
    while isinstance(node, dict) and '$ref' in node:
        ref = node['$ref']
        assert ref.startswith('#/'), ref
        target = SPEC
        for part in ref[2:].split('/'):
            target = target[part]
        node = target
    return node


def transcription_op():
    return SPEC['paths']['/v1/audio/transcriptions']['post']


def form_schema():
    content = resolve(transcription_op()['requestBody'])['content']['multipart/form-data']
    return resolve(content['schema'])


def transcription_form():
    schema = form_schema()
    return schema['properties'], schema.get('required', [])


def pp_schema():
    return resolve(SPEC['components']['schemas']['PostProcessing'])


def response(op, code):
    return resolve(op['responses'][str(code)])


class Structure(unittest.TestCase):
    def test_parses_and_is_openapi_3_1(self):
        self.assertEqual(SPEC['openapi'][:4], '3.1.')

    def test_three_required_paths(self):
        self.assertTrue({'/health', '/v1/models', '/v1/audio/transcriptions'} <= set(SPEC['paths']))

    def test_info_version_matches_pyproject(self):
        with open(os.path.join(REPO, 'pyproject.toml'), 'rb') as f:
            version = tomllib.load(f)['project']['version']
        self.assertRegex(version, r'^\d+\.\d+\.\d+')
        self.assertEqual(SPEC['info']['version'], version)

    def test_bearer_auth_is_global_and_health_is_public(self):
        scheme = SPEC['components']['securitySchemes']['bearerAuth']
        self.assertEqual((scheme['type'], scheme['scheme']), ('http', 'bearer'))
        self.assertEqual(SPEC['security'], [{'bearerAuth': []}])
        self.assertEqual(SPEC['paths']['/health']['get']['security'], [])
        # the other two operations inherit the global requirement (no override)
        self.assertNotIn('security', SPEC['paths']['/v1/models']['get'])
        self.assertNotIn('security', transcription_op())

    def test_no_internal_names_or_secrets_in_the_spec(self):
        with open(SPEC_PATH, encoding='utf-8') as f:
            text = f.read()
        for pattern in (r'/home/', r'\b10\.\d+\.\d+\.\d+\b', r'\b192\.168\.', r'tenant', r'sk-[A-Za-z0-9]{8}'):
            self.assertIsNone(re.search(pattern, text), pattern)


class Health(unittest.TestCase):
    def schema(self):
        content = response(SPEC['paths']['/health']['get'], 200)['content']['application/json']
        return resolve(content['schema'])

    def test_required_fields_and_types(self):
        schema = self.schema()
        self.assertEqual(sorted(schema['required']), ['capabilities', 'ready', 'status', 'version'])
        props = schema['properties']
        self.assertEqual(props['status']['enum'], ['ok'])
        self.assertEqual(props['version']['type'], 'string')
        self.assertEqual(props['ready']['type'], 'boolean')
        self.assertEqual(props['capabilities']['type'], 'array')
        self.assertEqual(props['capabilities']['items']['type'], 'string')
        self.assertEqual(props['model']['type'], 'string')
        self.assertNotIn('model', schema['required'])

    def test_tolerant_reader_and_known_capabilities(self):
        schema = self.schema()
        self.assertIs(schema['additionalProperties'], True)
        described = schema['properties']['capabilities'].get('description', '') + \
            schema['properties']['capabilities']['items'].get('description', '')
        for name in ('hotwords', 'vad_filter', 'condition_on_previous_text',
                     'temperature_fallback', 'post_processing'):
            self.assertIn(name, described)

    def test_capabilities_match_the_extension_fields(self):
        # every extension field is a capability the server can advertise
        props, _ = transcription_form()
        marked = {k for k, v in props.items() if v.get('x-whispernib-extension')}
        described = self.schema()['properties']['capabilities']['description']
        for name in marked:
            self.assertIn(name, described)


class Models(unittest.TestCase):
    def test_list_shape_and_401(self):
        op = SPEC['paths']['/v1/models']['get']
        schema = resolve(response(op, 200)['content']['application/json']['schema'])
        self.assertEqual(sorted(schema['required']), ['data', 'object'])
        self.assertEqual(schema['properties']['object']['enum'], ['list'])
        item = resolve(schema['properties']['data']['items'])
        self.assertEqual(sorted(item['required']), ['id', 'object'])
        self.assertEqual(item['properties']['object']['enum'], ['model'])
        self.assertEqual(item['properties']['owned_by']['type'], 'string')
        self.assertNotIn('owned_by', item['required'])
        self.assertIn('401', op['responses'])


class Transcriptions(unittest.TestCase):
    def test_extension_fields_are_marked_and_optional(self):
        props, required = transcription_form()
        marked = {k for k, v in props.items() if v.get('x-whispernib-extension')}
        self.assertEqual(marked, EXTENSION_FIELDS)
        self.assertEqual(required, ['file'])

    def test_every_field_the_app_sends_is_declared(self):
        props, _ = transcription_form()
        self.assertTrue(APP_SENT_FIELDS <= set(props), APP_SENT_FIELDS - set(props))

    def test_field_types_and_defaults(self):
        props, _ = transcription_form()
        self.assertEqual((props['file']['type'], props['file']['format']), ('string', 'binary'))
        self.assertEqual(props['temperature']['type'], 'number')
        self.assertEqual(props['temperature']['default'], 0)
        self.assertEqual(props['response_format']['enum'], ['json', 'text', 'verbose_json'])
        self.assertEqual(props['response_format']['default'], 'json')
        self.assertEqual(props['hotwords']['type'], 'string')
        self.assertEqual(props['vad_filter']['type'], 'boolean')
        self.assertIs(props['vad_filter']['default'], False)
        self.assertEqual(props['condition_on_previous_text']['type'], 'boolean')
        self.assertIs(props['condition_on_previous_text']['default'], True)

    def test_temperature_description_says_finite_and_zero_or_more(self):
        # server/gateway/app.py (parse_fields) refuses a temperature that is not finite or below 0,
        # and the contract says so in the description. No minimum keyword: a tightening of a
        # constraint is a breaking change for docs/api/compatibility.md.
        props, _ = transcription_form()
        self.assertEqual(resolve(props['temperature'])['description'],
                         'Sampling temperature: a finite number, 0 or more.')

    def test_temperature_fallback_pattern_accepts_what_the_app_sends(self):
        pattern = form_schema()['properties']['temperature_fallback']['pattern']
        self.assertEqual(pattern, r'^\s*\d+(\.\d+)?(\s*,\s*\d+(\.\d+)?)*\s*$')
        for good in ('0.0,0.2,0.4', '0', '0.0, 0.2', ' 1 '):
            self.assertRegex(good, pattern)
        for bad in ('', 'a,b', '0.2,', ',0.2', '-1'):
            self.assertNotRegex(bad, pattern)

    def test_post_processing_part_is_json_encoded(self):
        content = resolve(transcription_op()['requestBody'])['content']['multipart/form-data']
        self.assertEqual(content['encoding']['post_processing']['contentType'], 'application/json')
        self.assertEqual(form_schema()['properties']['post_processing']['$ref'],
                         '#/components/schemas/PostProcessing')

    def test_responses(self):
        op = transcription_op()
        for code in ('200', '400', '401', '403', '413', '422', '429', '503'):
            self.assertIn(code, op['responses'])
        ok = response(op, 200)['content']
        self.assertEqual(sorted(ok), ['application/json', 'text/plain'])
        schema = resolve(ok['application/json']['schema'])
        self.assertEqual(schema['required'], ['text'])
        self.assertEqual(schema['properties']['text']['type'], 'string')
        self.assertEqual(schema['properties']['raw_text']['type'], 'string')
        self.assertNotIn('raw_text', schema['required'])
        for code in ('429', '503'):
            header = response(op, code)['headers']['Retry-After']
            self.assertIn('schema', resolve(header))

    def test_timing_and_tracing_are_optional_and_additive(self):
        # #47: an optional request header and an optional response header; nothing required
        op = transcription_op()
        trace = [p for p in op['parameters'] if p['name'] == 'traceparent']
        self.assertEqual(len(trace), 1)
        self.assertEqual((trace[0]['in'], trace[0]['required']), ('header', False))
        timing = resolve(response(op, 200)['headers']['Server-Timing'])
        self.assertEqual(timing['schema']['type'], 'string')
        for name in ('queue', 'decode'):
            self.assertIn(name + ';dur=', timing['schema']['example'])
        for code in ('400', '401', '422', '429', '503'):
            self.assertNotIn('Server-Timing', response(op, code).get('headers', {}), code)

    def test_error_body_is_the_openai_shape(self):
        error = resolve(SPEC['components']['schemas']['Error'])
        self.assertEqual(error['required'], ['error'])
        inner = resolve(error['properties']['error'])
        self.assertEqual(sorted(inner['required']), ['message', 'type'])
        self.assertEqual(inner['properties']['message']['type'], 'string')
        self.assertEqual(inner['properties']['type']['type'], 'string')
        self.assertIn('code', inner['properties'])
        self.assertNotIn('code', inner['required'])
        # every error status of every operation carries it
        for path in SPEC['paths'].values():
            for op in path.values():
                for code, raw in op['responses'].items():
                    if code.startswith(('4', '5')):
                        body = resolve(raw)['content']['application/json']['schema']
                        self.assertEqual(body['$ref'], '#/components/schemas/Error', code)

    def test_absent_post_processing_means_raw_text(self):
        # the compatibility rule, written where the integrator reads it
        text = transcription_op()['description'] + form_schema()['properties']['post_processing']['description']
        self.assertIn('raw_text', text)
        self.assertRegex(text, r'(?i)absent')


class PostProcessing(unittest.TestCase):
    def test_mirrors_the_config_content_steps(self):
        # same names and JSON types as config_models.PostProcessing (schema 4)
        for name, t in {'opencc_config': 'string', 'opencc_keep': 'array', 'replacements': 'array',
                        'fullwidth_comma': 'boolean', 'exclamation_to_period': 'boolean', 'collapse_punctuation': 'boolean',
                        'cjk_latin_spacing': 'boolean', 'numerals_to_digits': 'boolean'}.items():
            self.assertEqual(pp_schema()['properties'][name]['type'], t)
            self.assertIn(name, config_models.PostProcessing.model_fields)

    def test_only_the_content_steps_and_all_optional(self):
        schema = pp_schema()
        self.assertEqual(set(schema['properties']),
                         {'opencc_config', 'opencc_keep', 'replacements', 'fullwidth_comma',
                          'numerals_to_digits', 'exclamation_to_period', 'collapse_punctuation',
                          'cjk_latin_spacing'})
        for typing_step in ('remove_trailing_period', 'add_trailing_space', 'remove_capitalization'):
            self.assertNotIn(typing_step, schema['properties'])
        self.assertNotIn('required', schema)
        self.assertIs(schema['additionalProperties'], True)
        for name in ('opencc_keep', 'replacements'):
            self.assertEqual(schema['properties'][name]['items']['type'], 'string')


if __name__ == '__main__':
    unittest.main()
