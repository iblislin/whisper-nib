# Copyright 2026 Iblis Lin <iblis@apache.org>
# SPDX-License-Identifier: Apache-2.0
"""
model_details.py (#383): what a model says about itself. Three states: not said (None), it cannot (False), a value.

Run:  ~/venv/whisper-nib-314/bin/python -m unittest tests.test_model_details -v
"""
import os
import sys
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import sandboxed  # noqa: E402,F401
import contextlib
import io
import json
import struct
import subprocess
import tempfile
import unittest

REPO = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, REPO)
sys.path.insert(0, os.path.join(REPO, 'src'))

import fake_bare_backend  # noqa: E402
from whisperwriter import model_details as md  # noqa: E402
from whisperwriter import models  # noqa: E402
from whisperwriter.transcripts import context_window  # noqa: E402

GOOD = {
    'aliases': (['old'], ('old',)),
    'languages': (['zh', 'en'], ('zh', 'en')),
    'punctuation': (True, True),
    'word_list': ({'limit': 223, 'unit': 'whisper_tokens', 'keeps': 'end'},
                  md.WordList(223, 'whisper_tokens', 'end')),
    'prompt': ({'limit': 9, 'unit': 'characters', 'shared_with_word_list': True},
               md.Prompt(9, 'characters', True)),
    'request_fields': (['vad_filter', 'temperature'], frozenset({'vad_filter', 'temperature'})),
    'window_s': (30, 30),
    'max_audio_s': (819.2, 819.2),
    'timestamps': ('segment', 'segment'),
    'corrections': ({'format': 'whispernib-corrections.v1', 'limit': 500},
                    md.Corrections('whispernib-corrections.v1', 500)),
}
# What is taken for "not said".
BAD = {
    'aliases': ('old', [1], {}, False),
    'languages': ('zh', [], [1], [''], False, {}),
    'punctuation': ('yes', 1, 0, [], {}),
    'word_list': (True, 0, 223, [], {}, {'limit': 223}, {'unit': 'characters'},
                  {'limit': 0, 'unit': 'characters'}, {'limit': True, 'unit': 'characters'},
                  {'limit': '9', 'unit': 'characters'}, {'limit': 1.5, 'unit': 'characters'},
                  {'limit': 9, 'unit': 'syllables'}, {'limit': 9, 'unit': ['characters']}),
    'prompt': (True, {'limit': 9}, {'limit': 9, 'unit': 'syllables'}),
    'request_fields': ('vad_filter', [1], False, {}),
    'window_s': (True, 0, -1, '30', float('nan'), float('inf'), 10 ** 400, []),
    'max_audio_s': (True, False, 0, -1, '819', float('nan'), 10 ** 400),
    'timestamps': (True, 'word', 1, ['segment']),
    'corrections': (True, {'format': 'whispernib-corrections.v1'}, {'limit': 5},
                    {'format': 'whispernib-corrections.v9', 'limit': 5}),
}
CAN_BE_FALSE = ('punctuation', 'word_list', 'prompt', 'window_s', 'timestamps', 'corrections')
NOT_SAID = md.ModelDetails('m')


def read(entry, model='m', **more):
    return md.from_answer({'version': '0.5.0', 'transcription_models': ['m'], 'model_details': entry}, model, **more)


class ThreeStates(unittest.TestCase):
    def test_every_member_has_a_row(self):
        self.assertEqual(set(md.ModelDetails._fields), {'id', *GOOD})
        self.assertEqual(set(BAD), set(GOOD))

    def test_not_there(self):
        self.assertEqual(read([{'id': 'm'}]), NOT_SAID)
        self.assertEqual(NOT_SAID.aliases, ())
        self.assertEqual({getattr(NOT_SAID, name) for name in GOOD if name != 'aliases'}, {None})

    def test_a_value(self):
        for name, (sent, want) in GOOD.items():
            with self.subTest(name):
                self.assertEqual(read([{'id': 'm', name: sent}]), NOT_SAID._replace(**{name: want}))

    def test_false(self):
        for name in CAN_BE_FALSE:
            with self.subTest(name):
                self.assertIs(getattr(read([{'id': 'm', name: False}]), name), False)

    def test_a_value_that_cannot_be_read_is_not_there_and_spoils_nothing_else(self):
        for name, values in BAD.items():
            for value in values:
                with self.subTest(name=name, value=str(value)[:40]):
                    entry = {'id': 'm', **{n: sent for n, (sent, _) in GOOD.items()}, name: value}
                    want = {n: result for n, (_, result) in GOOD.items()}
                    want[name] = getattr(NOT_SAID, name)
                    self.assertEqual(read([entry]), md.ModelDetails('m', **want))

    def test_an_empty_list_of_request_fields_is_a_value(self):
        self.assertEqual(read([{'id': 'm', 'request_fields': []}]).request_fields, frozenset())

    def test_an_unknown_request_field_is_left_out(self):
        self.assertEqual(read([{'id': 'm', 'request_fields': ['vad_filter', 'new']}]).request_fields,
                         frozenset({'vad_filter'}))

    def test_an_unknown_end_or_share_is_not_said_and_the_limit_stays(self):
        got = read([{'id': 'm', 'word_list': {'limit': 9, 'unit': 'characters', 'keeps': 'middle'},
                     'prompt': {'limit': 9, 'unit': 'characters', 'shared_with_word_list': 'yes'}}])
        self.assertEqual(got.word_list, md.WordList(9, 'characters', None))
        self.assertEqual(got.prompt, md.Prompt(9, 'characters', None))


class WhichEntry(unittest.TestCase):
    ENTRIES = [{'id': 'a', 'aliases': ['old-a', 'b'], 'window_s': 1}, {'id': 'b', 'window_s': 2},
               {'id': 'c', 'window_s': 3}]

    def test_by_its_id_before_an_alias(self):
        self.assertEqual(read(self.ENTRIES, 'b').window_s, 2)

    def test_by_an_alias(self):
        got = read(self.ENTRIES, 'old-a')
        self.assertEqual((got.id, got.window_s), ('a', 1))

    def test_a_model_without_an_entry(self):
        self.assertEqual(read(self.ENTRIES, 'z'), md.ModelDetails('z'))

    def test_openais_name_and_no_name_mean_the_default_of_the_server(self):
        for name in ('whisper-1', '', None):
            self.assertEqual(read(self.ENTRIES, name, default='c').window_s, 3, name)
            self.assertEqual(read(self.ENTRIES, name), md.ModelDetails(name or ''), name)

    def test_openais_name_is_a_model_where_there_is_one(self):
        self.assertEqual(read([{'id': 'whisper-1', 'window_s': 9}, *self.ENTRIES], 'whisper-1',
                              default='c').window_s, 9)

    def test_an_answer_that_is_none(self):
        for body in (None, [], 'x', 3, {}, {'model_details': None}, {'model_details': {'id': 'm'}},
                     {'model_details': [None, 3, {}, {'id': 7}, ['m']]}):
            self.assertEqual(md.from_answer(body, 'm'), NOT_SAID, body)

    def test_a_broken_entry_does_not_hide_the_right_one(self):
        self.assertEqual(read([None, {'id': 3}, {'id': 'm', 'window_s': 5}]).window_s, 5)


class FixedEntries(unittest.TestCase):
    def test_openai_takes_no_word_list(self):
        got = md.openai('gpt-4o-transcribe')
        self.assertEqual((got.id, got.word_list, got.corrections), ('gpt-4o-transcribe', False, False))
        self.assertEqual(got.request_fields, {'temperature'})
        self.assertIsNone(got.prompt, 'the program goes on as it does')


class ToEntry(unittest.TestCase):
    def test_from_answer_reads_it_back(self):
        full = md.ModelDetails('m', **{name: result for name, (_, result) in GOOD.items()})
        bare = md.from_answer({'model_details': [fake_bare_backend.DETAILS]}, fake_bare_backend.MODEL)
        half = NOT_SAID._replace(word_list=md.WordList(9, 'characters'), request_fields=frozenset())
        for details in (full, bare, half, NOT_SAID):
            entry = json.loads(json.dumps(md.to_entry(details)))
            self.assertEqual(read([entry], details.id), details)
        self.assertEqual(md.to_entry(NOT_SAID), {'id': 'm'})
        self.assertEqual(md.to_entry(bare), fake_bare_backend.DETAILS)


class WhisperFile(unittest.TestCase):
    def file(self, n_vocab=51866, n_audio_ctx=1500, n_text_ctx=448, magic=0x67676d6c, size=None,
             name='ggml-x-q8_0.bin'):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        path = os.path.join(folder.name, name)
        with open(path, 'wb') as f:
            f.write(struct.pack('<I11i', magic, n_vocab, n_audio_ctx, 1280, 20, 32, n_text_ctx, 1280, 20, 4,
                                128, 7)[:size])
        return path

    def test_a_multilingual_model(self):
        path = self.file()
        got = md.of_whisper_file(path)
        self.assertEqual(got, md.ModelDetails(
            'ggml-x-q8_0.bin', word_list=md.WordList(223, 'whisper_tokens', 'end'),
            prompt=md.Prompt(223, 'whisper_tokens', True),
            request_fields=frozenset({'temperature', 'vad_filter', 'condition_on_previous_text'}),
            window_s=30.0, timestamps='segment', corrections=False))
        self.assertEqual(got.window_s, context_window.context_window_s(path, 'whispercpp'))

    def test_every_model_of_ours_writes_punctuation(self):
        names = {name for asset in models.MODEL_ASSETS for name in models.asset_names(asset)}
        for name in (*names, models.BUNDLED_FILE):
            self.assertIs(md.of_whisper_file(self.file(name=name)).punctuation, True, name)

    def test_the_numbers_come_from_the_file(self):
        got = md.of_whisper_file(self.file(n_audio_ctx=750, n_text_ctx=1024))
        self.assertEqual((got.window_s, got.word_list.limit, got.prompt.limit), (15.0, 511, 511))

    def test_an_english_only_model_has_another_tokenizer(self):
        got = md.of_whisper_file(self.file(n_vocab=51864))
        self.assertEqual((got.languages, got.word_list, got.prompt), (('en',), None, None))
        self.assertIsNone(md.of_whisper_file(self.file(n_vocab=51865)).languages)

    def test_a_file_that_cannot_be_read_says_nothing(self):
        for path in (self.file(magic=1), self.file(size=20), self.file(n_audio_ctx=0),
                     self.file(n_text_ctx=2), self.file() + '.gone'):
            self.assertEqual(md.of_whisper_file(path), md.ModelDetails(os.path.basename(path)))


class TheBareBackend(unittest.TestCase):
    """The stand-in keeps the contract, and the program reads from it what it says."""

    def suite(self, server):
        from tools import contract_check
        with tempfile.TemporaryDirectory() as folder:
            key, audio = os.path.join(folder, 'key'), os.path.join(folder, 'a.wav')
            with open(key, 'w', encoding='utf-8') as f:
                f.write(fake_bare_backend.KEY)
            with open(audio, 'wb') as f:
                f.write(b'RIFF')
            out = io.StringIO()
            with contextlib.redirect_stdout(out), contextlib.redirect_stderr(out):
                code = contract_check.main(['--url', server.url, '--key-file', key, '--audio', audio])
        return code, out.getvalue()

    def test_it_passes_the_contract_suite(self):
        with fake_bare_backend.BareBackend() as server:
            code, out = self.suite(server)
        self.assertEqual(code, 0, out)
        self.assertIn('PASS test_capabilities_require_auth_and_name_the_models', out)

    def test_so_does_the_one_without_the_route(self):
        with fake_bare_backend.BareBackend(details=False) as server:
            code, out = self.suite(server)
        self.assertEqual(code, 0, out)
        self.assertIn('SKIP test_capabilities_require_auth_and_name_the_models', out)

    def test_control_the_suite_sees_a_wrong_answer(self):
        with fake_bare_backend.BareBackend(answers={
                '/v1/capabilities': (200, (), b'{"version": 3}')}) as server:
            self.assertEqual(self.suite(server)[0], 1)

    def test_everything_is_false(self):
        got = md.from_answer({'model_details': [fake_bare_backend.DETAILS]}, fake_bare_backend.MODEL)
        self.assertEqual(got, md.ModelDetails(
            'bare-model', languages=('zh',), punctuation=False, word_list=False, prompt=False,
            request_fields=frozenset(), window_s=False, timestamps=False, corrections=False))


class TheModuleIsSmall(unittest.TestCase):
    def test_it_needs_the_standard_library_only(self):
        """The server's image is to take a copy of it (#305)."""
        code = ('import sys, json; from whisperwriter import model_details; '
                'print(json.dumps(sorted({m.partition(".")[0] for m in sys.modules} - '
                'set(sys.stdlib_module_names) - {"whisperwriter", "__main__"})))')
        done = subprocess.run([sys.executable, '-S', '-c', code], capture_output=True, text=True,
                              check=True, env={**os.environ, 'PYTHONPATH': os.path.join(REPO, 'src')})
        self.assertEqual([m for m in json.loads(done.stdout) if not m.startswith('_')], [])


if __name__ == '__main__':
    unittest.main()
