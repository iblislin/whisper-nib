# Copyright 2026 Iblis Lin <iblis@apache.org>
# SPDX-License-Identifier: Apache-2.0
"""
The exact request that the program sends, for each kind of backend and four sets of settings (#383).

tests/fixtures/backend_requests.json was written by the program of 0.4.1, before a model could say what it
can do; since #315 whisper.cpp here also gets the initial prompt (`start_prompt`). A server that says nothing about its model must go on getting these requests. So a row changes only
in a commit that means to change what is sent, and says so.

A row holds the address, the headers that are ours and every part of the form in its order: name, type, file
name, content. Left out: the boundary (random), the value of `traceparent` (random), the headers that the
HTTP library and openai's SDK write about themselves. The sound is there as its SHA-256.

Everything runs as in the program: `transcribe_api` with the real SDK over a transport that keeps the request,
`transcribe_local` and `transcribe_timed` with the real WhisperCppBackend, whose server is not started.

Run:   QT_QPA_PLATFORM=offscreen ~/venv/whisper-nib-314/bin/python -m unittest tests.contract.test_request_table
Renew: the same Python with  tests/contract/test_request_table.py --write   (only when the change is meant)
"""
import os
import sys
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
import sandboxed  # noqa: E402,F401
import hashlib
import json
import tempfile
import unittest
from email.parser import BytesParser
from email.policy import HTTP
from unittest import mock

import httpx
import numpy as np
import openai

REPO = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
sys.path.insert(0, os.path.join(REPO, 'src'))
os.environ.setdefault('QT_QPA_PLATFORM', 'offscreen')

from test_whispercpp_tokens import small_vocabulary_tokens, write_ggml  # noqa: E402
from whisperwriter import credentials  # noqa: E402
from whisperwriter import server_details  # noqa: E402
from whisperwriter import server_version  # noqa: E402
from whisperwriter import transcription as tr  # noqa: E402
from whisperwriter import whispercpp_backend as wb  # noqa: E402
from whisperwriter.utils import ConfigManager  # noqa: E402

TABLE = os.path.join(REPO, 'tests', 'fixtures', 'backend_requests.json')
AUDIO = (np.arange(3200, dtype=np.int16) - 1600) * 7   # 0.2 s
KEY = 'dummy-key-for-tests'
OWN = 'http://127.0.0.1:9/v1'
OPENAI = 'https://api.openai.com/v1'

EVERY_FIELD = ['hotwords', 'vad_filter', 'condition_on_previous_text', 'temperature_fallback',
               'post_processing']
# name: (address, what GET /health answered; None: no answer yet)
SERVERS = {
    'OpenAI': (OPENAI, None),
    'no answer yet': (OWN, None),
    'unknown server': (OWN, {'status': 'ok'}),
    'our server 0.4.x': (OWN, {'status': 'ok', 'version': '0.4.1', 'ready': True, 'quick': True,
                               'capabilities': ['hotwords', 'vad_filter', 'post_processing']}),
    'our server, every field': (OWN, {'status': 'ok', 'version': '0.4.1', 'ready': True, 'quick': True,
                                      'capabilities': EVERY_FIELD}),
}

BEFORE = '我們昨天把測試機搬到新的機櫃，今天要確認網路。'
FULL = {'language': 'zh', 'temperature': 0.2, 'initial_prompt': '以下是繁體中文的句子。',
        'hotwords': ['Kafka', 'Docker', '部署'], 'vad_filter': True, 'condition_on_previous_text': False}
# name: (settings, the text of the segment before)
SETTINGS = {
    'nothing set': ({'language': None, 'temperature': 0.0, 'initial_prompt': None, 'hotwords': [],
                     'vad_filter': False, 'condition_on_previous_text': True}, None),
    'everything set': (FULL, None),
    'with the text before': (FULL, BEFORE),
    # the prompt leaves little room for the text before, and the list is longer than a model takes
    'at the limits': ({**FULL, 'initial_prompt': '句子要有標點，專有名詞用原文。' * 10,
                       'hotwords': [f'名詞{n}' for n in range(90)]}, BEFORE * 6),
}
POST_PROCESSING = {'opencc_config': 's2twp', 'opencc_keep': ['软件'], 'replacements': ['a=>b'],
                   'fullwidth_comma': True, 'numerals_to_digits': True, 'exclamation_to_period': False,
                   'collapse_punctuation': False, 'cjk_latin_spacing': True}

# What the libraries say about themselves and about the connection.
NOT_OURS = ('accept', 'accept-encoding', 'connection', 'content-length', 'host', 'user-agent')


def parts_of(content_type, body):
    """[[name, content type, file name, content]] of a multipart body, in its order."""
    message = BytesParser(policy=HTTP).parsebytes(
        b'Content-Type: ' + content_type.encode() + b'\r\nMIME-Version: 1.0\r\n\r\n' + body)
    out = []
    for part in message.iter_parts():
        payload = part.get_payload(decode=True)
        filename = part.get_param('filename', header='content-disposition')
        out.append([part.get_param('name', header='content-disposition'),
                    part['content-type'] and str(part['content-type']), filename,
                    'sha256 ' + hashlib.sha256(payload).hexdigest() if filename
                    else payload.decode('utf-8')])
    return out


def row_of(method, url, headers, body):
    headers = {name.lower(): value for name, value in headers.items()}
    kept = {name: value for name, value in sorted(headers.items())
            if name not in NOT_OURS and not name.startswith('x-stainless-')}
    kept['content-type'] = kept['content-type'].partition(';')[0]
    if 'traceparent' in kept:
        kept['traceparent'] = '(there)'
    return {'request': f'{method} {url}', 'headers': kept,
            'parts': parts_of(headers['content-type'], body)}


class NoServer(wb.WhisperCppServer):
    """The real server object without the process: its requests are kept."""
    sent = None         # the list that takes the rows

    def start(self, abort_if=None):
        self.port, self.load_s = 1, 0.0

    def alive(self):
        return True

    def stop(self):
        pass


class Answer:
    status = 200

    def __init__(self, body):
        self.body = body

    def read(self):
        return self.body

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        return False


class Requests(unittest.TestCase):
    maxDiff = None

    def setUp(self):
        server_version.reset()
        self.addCleanup(server_version.reset)
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.model = os.path.join(folder.name, 'model.bin')
        write_ggml(self.model, small_vocabulary_tokens(b' K', '名'.encode(), '詞'.encode()))
        self.vad = os.path.join(folder.name, 'vad.bin')
        with open(self.vad, 'wb') as f:
            f.write(b'x')
        cm = ConfigManager()
        cm.schema = cm.load_config_schema()
        cm.config = cm.load_default_config()
        self.config = cm.config
        self.config['post_processing'].update(POST_PROCESSING)
        self.config['recording_options']['normalise_audio'] = False
        self.config['misc']['whisper_stream_preview'] = False
        for patch in (mock.patch.object(ConfigManager, '_instance', cm),
                      mock.patch.object(ConfigManager, 'console_print', lambda m: None),
                      mock.patch.object(server_version, 'app_version', lambda: '0.4.1'),
                      mock.patch.object(credentials, 'effective_key', lambda *a, **k: (KEY, 'file'))):
            patch.start()
            self.addCleanup(patch.stop)

    def settings(self, values):
        options = self.config['model_options']
        for name, value in values.items():
            section = 'local' if name in ('vad_filter', 'condition_on_previous_text') else 'common'
            self.assertIn(name, options[section])
            options[section][name] = value
        return options

    def api_row(self, server, settings):
        address, health = SERVERS[server]
        values, before = SETTINGS[settings]
        options = self.settings(values)
        options['use_api'] = True
        options['api'].update(model='whisper-1', base_url=address)
        server_version.reset()
        if health is not None:
            server_version.record(address, health)
        rows = []

        def handler(request):
            rows.append(row_of(request.method, str(request.url), request.headers, request.content))
            return httpx.Response(200, json={'text': 'x'})

        def client(**kwargs):
            return openai.OpenAI(
                **kwargs, http_client=httpx.Client(transport=httpx.MockTransport(handler)))
        with mock.patch.object(tr, 'OpenAI', client):
            tr.transcribe_api(AUDIO, context=before)
        self.assertEqual(len(rows), 1, 'one dictation, one request')
        return rows[0]

    def local_row(self, call, settings):
        values, before = SETTINGS[settings]
        options = self.settings(values)
        options['use_api'] = False
        options['local']['backend'] = 'whispercpp'
        options['whispercpp'].update(server_path=__file__, model_path=self.model,
                                     vad_model_path=self.vad, device='cpu', suppress_nst=True)
        rows = []

        def urlopen(request, timeout=None):
            rows.append(row_of(request.get_method(), request.full_url, dict(request.header_items()),
                               request.data))
            return Answer(b'{"segments": [{"start": 0.0, "end": 0.2, "text": "x"}]}')
        engine = wb.WhisperCppBackend(
            tr.whispercpp_options(), log=lambda m: None, log_dir=False,
            server_factory=lambda opts, **kw: NoServer(opts, urlopen=urlopen, log=lambda m: None, **kw))
        self.addCleanup(engine.close)
        call(AUDIO, engine, context=before)
        self.assertEqual(len(rows), 1, 'one recording, one request')
        return rows[0]

    def table(self):
        rows = {f'{server} | {settings}': self.api_row(server, settings)
                for server in SERVERS for settings in SETTINGS}
        for name, call in (('whisper.cpp here, dictation', tr.transcribe_local),
                           ('whisper.cpp here, transcript', tr.transcribe_timed)):
            rows.update({f'{name} | {settings}': self.local_row(call, settings)
                         for settings in SETTINGS})
        return rows

    def changed(self):
        """The names of the rows that are not as in the file."""
        with open(TABLE, encoding='utf-8') as f:
            was = json.load(f)
        now = json.loads(json.dumps(self.table()))
        return [name for name in {**was, **now} if was.get(name) != now.get(name)]


class TheRequestsOf041(Requests):
    def test_every_request_is_the_one_of_the_table(self):
        with open(TABLE, encoding='utf-8') as f:
            was = json.load(f)
        now = json.loads(json.dumps(self.table()))
        self.assertEqual(list(now), list(was))
        self.assertEqual(len(was), 4 * (len(SERVERS) + 2))
        for name in was:
            with self.subTest(name):
                self.assertEqual(now[name], was[name])


class WhatAModelSaysIsFollowed(Requests):
    """#383, step 5: a field that the model has no use for is not sent, the text before fits its limit, and
    everything else is as in the table."""

    NOTHING = {'id': 'whisper-1', 'languages': ['en'], 'punctuation': False, 'word_list': False,
               'prompt': False, 'request_fields': [], 'window_s': False, 'max_audio_s': 0.1,
               'timestamps': False, 'corrections': False}
    EVERY = {'id': 'whisper-1', 'word_list': {'limit': 223, 'unit': 'tokens'},
             'prompt': {'limit': 223, 'unit': 'tokens'},
             'request_fields': ['temperature', 'temperature_fallback', 'vad_filter',
                                'condition_on_previous_text']}

    def setUp(self):
        super().setUp()
        self.said = []
        for patch in (mock.patch.dict(server_details._kept, clear=True),
                      mock.patch.object(server_details, '_key_now', lambda base_url: None),
                      mock.patch.object(tr, '_told_left_out', set()),
                      mock.patch.object(tr, '_say', lambda line: line.startswith('API timing')
                                        or self.said.append(line))):
            patch.start()
            self.addCleanup(patch.stop)
        with open(TABLE, encoding='utf-8') as f:
            self.was = json.load(f)

    def answers(self, entry, base_url=OWN):
        server_details._kept[base_url] = server_details._Kept(None, {'model_details': [entry]})

    def parts(self, settings, server='our server, every field'):
        row = json.loads(json.dumps(self.api_row(server, settings)))
        was = self.was[f'{server} | {settings}']
        self.assertEqual({**row, 'parts': 0}, {**was, 'parts': 0})
        return row['parts'], was['parts']

    def prompt(self, settings='with the text before'):
        return next(part[3] for part in self.parts(settings)[0] if part[0] == 'prompt')

    def test_one_that_can_do_everything_gets_the_requests_of_the_table(self):
        for entry in (self.EVERY, {'id': 'whisper-1'}, {'id': 'another', 'word_list': False}):
            self.answers(entry)
            self.assertEqual(self.changed(), [], entry)
        self.assertEqual(self.said, [])

    def test_openai_gets_the_requests_of_the_table_whatever_is_kept_for_it(self):
        self.answers(self.NOTHING, OPENAI)
        self.assertEqual(self.changed(), [])
        self.assertEqual(self.said, [])

    def test_the_engine_here_does_not_ask_a_server(self):
        self.answers(self.NOTHING)
        self.assertEqual({name for name in self.changed() if name.startswith('whisper.cpp')}, set())

    def test_each_field_is_left_out_by_itself_and_the_others_keep_their_place(self):
        cases = [({'word_list': False}, {'hotwords'}), ({'prompt': False}, {'prompt'}),
                 (self.NOTHING, {'hotwords', 'prompt', *self.EVERY['request_fields']})]
        cases += [({'request_fields': [other for other in self.EVERY['request_fields'] if other != name]},
                   {name}) for name in self.EVERY['request_fields']]
        for said, gone in cases:
            with self.subTest(sorted(gone)):
                self.answers({'id': 'whisper-1', **said})
                now, was = self.parts('with the text before')
                self.assertLessEqual(gone, {part[0] for part in was}, 'the control: they were sent')
                self.assertEqual(now, [part for part in was if part[0] not in gone])

    def test_the_log_says_it_once(self):
        self.answers(self.NOTHING)
        for _ in range(3):
            self.parts('with the text before')
        self.assertEqual(self.said, ['The server says that its model whisper-1 does not use these, so they are '
                                     'not sent: condition_on_previous_text, hotwords, prompt, temperature, '
                                     'temperature_fallback, vad_filter.'])
        self.answers({'id': 'whisper-1', 'prompt': False})      # another model behind the same name
        self.parts('with the text before')
        self.assertEqual((len(self.said), self.said[-1][-7:]), (2, 'prompt.'))

    def test_what_would_not_have_been_sent_is_not_in_the_log(self):
        self.answers({'id': 'whisper-1', 'word_list': False, 'prompt': False})
        self.parts('nothing set')
        self.assertEqual(self.said, [])

    def test_the_text_before_fits_the_limit_of_the_model(self):
        first, whole = FULL['initial_prompt'], self.prompt()
        self.assertTrue(whole.startswith(first) and whole.endswith(BEFORE))
        for limit in (len(first) + 6, len(whole) - 1, len(whole)):
            self.answers({'id': 'whisper-1', 'prompt': {'limit': limit, 'unit': 'characters'}})
            sent = self.prompt()
            self.assertTrue(sent.startswith(first) and whole.endswith(sent[len(first):].strip()))
            self.assertEqual(len(sent), limit)
        self.answers({'id': 'whisper-1', 'prompt': {'limit': 5, 'unit': 'characters'}})
        self.assertEqual(self.prompt(), first, 'the words of the user are never cut')

    def test_a_list_in_the_same_prompt_takes_its_part_first(self):
        room = {'limit': 40, 'unit': 'characters'}
        shared = {'id': 'whisper-1', 'word_list': room, 'prompt': {**room, 'shared_with_word_list': True}}
        self.answers({**shared, 'prompt': room})
        alone = self.prompt()
        self.answers(shared)
        together = self.prompt()
        words = next(part[3] for part in self.parts('with the text before')[0] if part[0] == 'hotwords')
        self.assertLess(len(together), len(alone))
        self.assertLessEqual(len(words) + 1 + len(together), 40)

    def test_an_answer_that_comes_meanwhile_is_for_the_next_request(self):
        """Also for the second try of the same one (openai's SDK sends it again after a 503)."""
        settings = 'with the text before'
        full = self.was[f'our server, every field | {settings}']['parts']
        options = self.settings(SETTINGS[settings][0])
        options['use_api'] = True
        options['api'].update(model='whisper-1', base_url=OWN)
        server_version.record(*SERVERS['our server, every field'])
        rows = []

        def handler(request):
            rows.append(json.loads(json.dumps(
                row_of(request.method, str(request.url), request.headers, request.content)))['parts'])
            self.answers(self.NOTHING)
            return httpx.Response(503 if len(rows) == 1 else 200, json={'text': 'x'},
                                  headers={'retry-after-ms': '1'})

        def client(**kwargs):
            return openai.OpenAI(
                **kwargs, http_client=httpx.Client(transport=httpx.MockTransport(handler)))
        with mock.patch.object(tr, 'OpenAI', client):
            for _ in range(2):
                tr.transcribe_api(AUDIO, context=SETTINGS[settings][1])
        self.assertEqual(rows[:2], [full, full])
        self.assertEqual(len(rows), 3)
        self.assertNotIn('prompt', [part[0] for part in rows[2]])

    def test_an_answer_that_comes_while_the_request_is_put_together_does_not_split_it(self):
        """Half of one answer and half of the other: what is said is read once."""
        real, read = server_details.details, []

        def details(*args):
            read.append(real(*args))
            self.answers(self.NOTHING)      # from here on
            return read[-1]
        self.answers(self.EVERY)
        with mock.patch.object(server_details, 'details', details):
            now, was = self.parts('with the text before')
        self.assertEqual((now, len(read)), (was, 1))


class TheTableSeesOneField(Requests):
    """The controls: one field more, less or different in what is sent, and the rows are red."""

    def own_servers(self):
        return {f'{server} | {settings}' for server in SERVERS if server != 'OpenAI'
                for settings in SETTINGS}

    def with_fields(self, change):
        real = tr._extension_fields

        def fields(base_url, model_options):
            out = real(base_url, model_options)
            if out is not None:
                change(out)
            return out
        with mock.patch.object(tr, '_extension_fields', fields):
            return set(self.changed())

    def test_one_more_field(self):
        self.assertEqual(self.with_fields(lambda f: f.update(new='1')), self.own_servers())

    def test_one_field_less(self):
        self.assertEqual(self.with_fields(lambda f: f.pop('temperature_fallback')),
                         self.own_servers())

    def test_one_value_different(self):
        self.assertEqual(self.with_fields(lambda f: f.update(temperature_fallback='0.0')),
                         self.own_servers())

    def test_one_field_of_the_local_engine(self):
        real = wb.build_request_fields
        with mock.patch.object(wb, 'build_request_fields',
                               lambda *a, **k: [f for f in real(*a, **k) if f[0] != 'suppress_nst']):
            changed = set(self.changed())
        self.assertEqual(changed, {f'whisper.cpp here, {what} | {settings}' for settings in SETTINGS
                                   for what in ('dictation', 'transcript')})

    def test_the_room_for_the_text_before(self):
        with mock.patch.object(tr, 'CONTEXT_MAX_CHARS', 20):
            changed = set(self.changed())
        self.assertIn('unknown server | with the text before', changed)
        self.assertNotIn('unknown server | everything set', changed)


def write():
    case = TheRequestsOf041()
    case.setUp()
    try:
        rows = case.table()
    finally:
        case.doCleanups()
    with open(TABLE, 'w', encoding='utf-8', newline='\n') as f:
        json.dump(rows, f, ensure_ascii=False, indent=1)
        f.write('\n')
    print(f'{len(rows)} requests written to {TABLE}')


if __name__ == '__main__':
    if sys.argv[1:] == ['--write']:
        write()
    else:
        unittest.main()
