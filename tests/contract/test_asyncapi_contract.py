# Copyright 2026 Iblis Lin <iblis@apache.org>
# SPDX-License-Identifier: Apache-2.0
"""
The contract of the streaming preview (#181): docs/api/asyncapi.yaml is a valid AsyncAPI document,
its example messages fit their schemas, it agrees with docs/api/openapi.yaml, which announces it,
and an answer of any server without a preview reads as "no preview".

No server implements the interface yet, so these tests are about the documents. The bodies here are
written by hand, so a wrong schema cannot agree with a wrong message by accident.

Run: ~/venv/whisper-nib-314/bin/python -m unittest discover -s tests/contract -t . -v
"""
import os
import sys
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
import sandboxed  # noqa: E402,F401
import base64
import copy
import hashlib
import json
import re
import unittest

REPO = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
sys.path.insert(0, REPO)

from tests.contract import asyncapi_contract as contract  # noqa: E402
from tests.contract.openapi_contract import _schema_errors, load_spec, validate_response  # noqa: E402

DELTA = 'conversation.item.input_audio_transcription.delta'
COMPLETED = 'conversation.item.input_audio_transcription.completed'
PROTOCOL = 'whispernib-realtime-preview.v1'
CAPABILITIES = '/v1/capabilities'
PREVIEW = {'protocol': PROTOCOL, 'url': '/v1/realtime?intent=transcription',
           'models': [{'id': 'm', 'languages': ['zh']}], 'max_streams_per_key': 1}


def streaming_preview(status, body, language=None):
    """The rule of `GET /v1/capabilities` for a client, as written in openapi.yaml: the usable
    `streaming_preview` object of an answer (status, body bytes), or None for "no preview"."""
    if status != 200:
        return None
    try:
        offer = json.loads(body)['streaming_preview']
    except (ValueError, KeyError, TypeError):
        return None
    schema = load_spec()['components']['schemas']['StreamingPreview']
    if _schema_errors(schema, offer) or offer['protocol'] != PROTOCOL:
        return None
    if not any(language is None or language in m.get('languages', [language])
               for m in offer['models']):
        return None
    return offer


def shown(events):
    """The preview of one utterance after `events`, by the rule of TranscriptDelta."""
    committed = provisional = ''
    for event in events:
        if event['type'] == DELTA:
            committed += event['delta']
            provisional = event['whispernib_provisional']
        elif event['type'] == COMPLETED:
            committed, provisional = event['transcript'], ''
    return committed, provisional


class Document(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.raw = contract.load_document()
        cls.doc = contract.resolved(cls.raw)
        cls.channel = cls.doc['channels']['preview']
        cls.openapi = load_spec()

    def assertInvalid(self, change, word):
        broken = copy.deepcopy(self.raw)
        change(broken)
        errors = contract.document_errors(broken)
        self.assertTrue(any(word in e for e in errors), f'no error names {word!r}: {errors}')


class ValidDocument(Document):
    def test_the_document_is_valid(self):
        self.assertEqual(contract.document_errors(self.raw), [])

    def test_the_official_schema_is_the_unmodified_one(self):
        with open(contract.META_SCHEMA, 'rb') as f:
            digest = hashlib.sha256(f.read()).hexdigest()
        with open(os.path.join(os.path.dirname(contract.META_SCHEMA), 'README.md'),
                  encoding='utf-8') as f:
            self.assertIn(digest, f.read())

    def test_control_the_check_finds_what_is_wrong(self):
        messages = 'components', 'messages'

        def message(doc, name):
            return doc[messages[0]][messages[1]][name]
        self.assertInvalid(lambda d: d.pop('info'), 'info')
        self.assertInvalid(lambda d: d['channels']['preview'].update(adress='/x'), 'adress')
        self.assertInvalid(lambda d: d['operations']['sendText'].update(action='publish'), 'publish')
        self.assertInvalid(lambda d: message(d, 'error').update(
            payload={'$ref': '#/components/schemas/Nope'}), 'Nope')
        self.assertInvalid(lambda d: d['operations']['sendText']['messages'].append(
            {'$ref': '#/components/messages/error'}), 'not a message of its channel')
        self.assertInvalid(lambda d: message(d, 'error').pop('examples'), 'no example')
        self.assertInvalid(lambda d: message(d, 'transcriptDelta')['examples'][0]['payload'].pop(
            'whispernib_provisional'), 'whispernib_provisional')

    def test_no_internal_names_or_secrets(self):
        with open(contract.DOCUMENT, encoding='utf-8') as f:
            text = f.read()
        for pattern in (r'/home/', r'\b10\.\d+\.\d+\.\d+\b', r'\b192\.168\.', r'wn_[A-Za-z0-9]{8}'):
            self.assertIsNone(re.search(pattern, text), pattern)

    def test_every_message_is_sent_or_received_once_under_the_type_it_carries(self):
        used = [m['name'] for op in self.doc['operations'].values() for m in op['messages']]
        self.assertEqual(sorted(used), sorted(contract.messages(self.raw)))
        for name, message in contract.messages(self.raw).items():
            self.assertEqual(message['payload']['properties']['type']['const'], name)
            self.assertIn('type', message['payload']['required'])


class Messages(Document):
    def errors(self, name, **members):
        return contract.message_errors(self.raw, name, {'type': name, **members})

    def test_unknown_members_are_tolerated_in_every_message(self):
        for name, message in contract.messages(self.raw).items():
            payload = {**message['examples'][0]['payload'], 'a_later_member': 1}
            self.assertEqual(contract.message_errors(self.raw, name, payload), [], name)

    def settings(self, **over):
        given = {'format': {'type': 'audio/pcm', 'rate': 16000}, 'transcription': {'model': 'm'}, **over}
        return self.errors('session.update', session={'type': 'transcription', 'audio': {'input': given}})

    def test_the_settings(self):
        self.assertEqual(self.settings(), [])
        self.assertEqual(self.settings(turn_detection=None), [])
        for wrong in ({'format': {'type': 'audio/pcm', 'rate': 24000}},
                      {'format': {'type': 'audio/pcm'}},           # no rate is ever assumed
                      {'format': {'type': 'audio/pcmu', 'rate': 16000}},
                      {'transcription': {}}, {'turn_detection': {'type': 'server_vad'}}):
            self.assertTrue(self.settings(**wrong), wrong)

    def test_audio_is_base64_of_at_most_ten_seconds(self):
        ten_seconds = base64.b64encode(bytes(10 * 16000 * 2)).decode()
        self.assertEqual(self.errors('input_audio_buffer.append', audio=ten_seconds), [])
        one_sample_more = base64.b64encode(bytes(10 * 16000 * 2 + 2)).decode()
        for wrong in (one_sample_more, '', 'not base64!', 7):
            self.assertTrue(self.errors('input_audio_buffer.append', audio=wrong), str(wrong)[:20])

    def test_provisional_and_committed_text_come_together(self):
        ids = {'event_id': 'e', 'item_id': 'i', 'content_index': 0}
        self.assertEqual(self.errors(DELTA, delta='a', whispernib_provisional='b', **ids), [])
        self.assertTrue(self.errors(DELTA, delta='a', **ids))
        self.assertTrue(self.errors(DELTA, whispernib_provisional='b', **ids))

    def test_the_example_events_add_up_to_an_utterance(self):
        # in the order of their event ids: committed text only grows, provisional text is replaced
        events = [e['payload'] for m in contract.messages(self.raw).values() for e in m['examples']]
        events = sorted((e for e in events if e['type'] in (DELTA, COMPLETED)),
                        key=lambda e: int(e['event_id'].split('_')[1]))
        states = [shown(events[:n]) for n in range(1, len(events) + 1)]
        self.assertEqual(states, [('', 'the quick brow'), ('the quick', ' brown fox'),
                                  ('the quick', ''), ('the quick brown fox', '')])
        for before, after in zip(states, states[1:]):
            self.assertTrue(after[0].startswith(before[0]))

    def test_an_openai_client_reads_the_committed_text(self):
        # the members OpenAI's documentation gives these two events (read on 2026-12-23)
        for name, members in ((DELTA, {'event_id', 'item_id', 'type', 'content_index', 'delta'}),
                              (COMPLETED, {'content_index', 'event_id', 'item_id', 'transcript',
                                           'type', 'usage'})):
            required = set(contract.messages(self.raw)[name]['payload']['required'])
            self.assertEqual(required - {'whispernib_provisional'}, members)


class RefusalsAndErrors(Document):
    CLOSE_CODES = {1001, 1008, 1009, 1011, 1013}        # registered; 1000 is the client's

    def test_the_refusals_have_the_error_body_of_the_http_api(self):
        refusals = self.channel['x-refusals']
        self.assertEqual([r['status'] for r in refusals], [401, 403, 429, 503])
        schema = self.openapi['components']['schemas']['Error']
        for refusal in refusals:
            self.assertEqual(_schema_errors(schema, refusal['body']), [], refusal['status'])
            self.assertIn('code', refusal['body']['error'])
            self.assertEqual(refusal['retry_after'], refusal['status'] in (429, 503))

    def test_the_stream_errors(self):
        table = {e['code']: e for e in self.channel['x-stream-errors']}
        self.assertEqual(len(table), len(self.channel['x-stream-errors']))
        for code, entry in table.items():
            self.assertRegex(code, r'^[a-z_]+$')
            self.assertTrue(entry['close'] is None or entry['close'] in self.CLOSE_CODES, code)
        for example in contract.messages(self.raw)['error']['examples']:
            error = example['payload']['error']
            self.assertEqual(table[error['code']]['type'], error['type'], error['code'])

    def test_a_key_that_ends_during_a_stream_says_what_the_refusal_says(self):
        # revoked, expired and suspended are one answer, before and during a stream (#29)
        refused = self.channel['x-refusals'][0]['body']['error']
        ended = [e for e in self.channel['x-stream-errors'] if e['code'] == refused['code']]
        self.assertEqual([(e['type'], e['close']) for e in ended], [(refused['type'], 1008)])
        for word in ('revoked', 'expired', 'suspended'):
            self.assertIn(word, ' '.join(self.channel['description'].split()))
            self.assertNotIn(word, json.dumps(ended[0]['meaning']))

    def test_the_key_travels_in_the_authorization_header_only(self):
        ws = self.channel['bindings']['ws']
        self.assertEqual(ws['headers']['required'], ['Authorization'])
        self.assertEqual(list(ws['query']['properties']), ['intent'])


class Announcement(Document):
    """GET /v1/capabilities in openapi.yaml, and what a client makes of any answer to it."""

    def valid(self, body, status=200):
        return validate_response(self.openapi, 'GET', CAPABILITIES, status, 'application/json',
                                 json.dumps(body).encode())

    def body(self, **over):
        return {'version': '0.4.0', 'transcription_models': ['m'], **over}

    def test_the_two_documents_name_each_other_and_the_same_address(self):
        self.assertEqual(self.openapi['externalDocs']['url'], 'asyncapi.yaml')
        self.assertEqual(self.doc['info']['externalDocs']['url'], 'openapi.yaml')
        media = self.openapi['paths'][CAPABILITIES]['get']['responses']['200']['content']
        examples = media['application/json']['examples']
        for example in examples.values():
            self.assertEqual(self.valid(example['value']), [])
        self.assertNotIn('streaming_preview', examples['noPreview']['value'])
        offer = examples['withPreview']['value']['streaming_preview']
        path, _, query = offer['url'].partition('?')
        intent = self.channel['bindings']['ws']['query']['properties']['intent']['const']
        self.assertEqual((path, query), (self.channel['address'], 'intent=' + intent))
        self.assertEqual(offer['protocol'], PROTOCOL)
        self.assertEqual(PROTOCOL.rsplit('.v', 1)[1], self.doc['info']['version'].split('.')[0])
        self.assertIn(PROTOCOL, self.doc['info']['description'])

    def test_it_needs_a_key(self):
        # it names the models, which GET /health does not; no override of the global bearer auth
        self.assertNotIn('security', self.openapi['paths'][CAPABILITIES]['get'])
        self.assertIn('401', self.openapi['paths'][CAPABILITIES]['get']['responses'])

    def test_the_preview_is_optional_and_checked_when_present(self):
        self.assertEqual(self.valid(self.body()), [])
        self.assertEqual(self.valid(self.body(streaming_preview=PREVIEW, later=1)), [])
        for member in PREVIEW:
            partial = {k: v for k, v in PREVIEW.items() if k != member}
            self.assertTrue(self.valid(self.body(streaming_preview=partial)), member)
        for wrong in ({'models': []}, {'max_streams_per_key': 0}, {'max_streams_per_key': '2'}):
            self.assertTrue(self.valid(self.body(streaming_preview={**PREVIEW, **wrong})), wrong)

    def test_the_url_can_never_lead_the_key_to_another_host(self):
        for url in ('wss://evil.example/v1/realtime', 'https://evil.example', '//evil.example/x',
                    '/\\evil.example/x', 'v1/realtime', '', '/', '/a b', '/x\\y'):
            offer = {**PREVIEW, 'url': url}
            self.assertTrue(self.valid(self.body(streaming_preview=offer)), repr(url))
            self.assertIsNone(streaming_preview(200, json.dumps({'streaming_preview': offer})), repr(url))

    def test_an_older_or_foreign_server_reads_as_no_preview(self):
        not_found = json.dumps({'error': {'message': 'not found', 'type': 'invalid_request_error'}})
        for status, body in ((404, not_found), (404, b''), (401, not_found), (503, not_found),
                             (200, b'<html></html>'), (200, b''), (200, b'[]'), (200, b'null'),
                             (200, json.dumps({'status': 'ok'})), (200, json.dumps(self.body())),
                             (200, json.dumps(self.body(streaming_preview=None))),
                             (200, json.dumps(self.body(streaming_preview=True))),
                             (200, json.dumps(self.body(streaming_preview={}))),
                             (200, json.dumps(self.body(streaming_preview={
                                 **PREVIEW, 'protocol': 'whispernib-realtime-preview.v2'})))):
            self.assertIsNone(streaming_preview(status, body), (status, body))

    def test_control_a_preview_is_read_when_there_is_one(self):
        body = json.dumps(self.body(streaming_preview=PREVIEW))
        self.assertEqual(streaming_preview(200, body), PREVIEW)
        self.assertEqual(streaming_preview(200, body, 'zh'), PREVIEW)
        self.assertIsNone(streaming_preview(200, body, 'en'))
        any_language = json.dumps(self.body(streaming_preview={**PREVIEW, 'models': [{'id': 'm'}]}))
        self.assertIsNotNone(streaming_preview(200, any_language, 'en'))


if __name__ == '__main__':
    unittest.main()
