# Copyright 2026 Iblis Lin <iblis@apache.org>
# SPDX-License-Identifier: Apache-2.0
"""
rc.6 item 5: the Whisper prompt budget -- one counting function, the 223-token cap, the colour
levels, and which tokenizer file is used.

Run:  ~/venv/whisper-nib-314/bin/python -m unittest discover -s tests -p test_prompt_budget.py
"""
import os
import sys
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import sandboxed  # noqa: E402,F401
import json
import os
import struct
import sys
import tempfile
import unittest
from unittest import mock

REPO = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(REPO, 'src'))

from whisperwriter import model_details  # noqa: E402
from whisperwriter import models  # noqa: E402
from whisperwriter import prompt_budget  # noqa: E402
from whisperwriter import transcription  # noqa: E402


class FakeTokenizer:
    """encode() gives one token per whitespace-separated word, and remembers what it got."""

    def __init__(self):
        self.seen = []

    def encode(self, text, add_special_tokens=True):
        self.seen.append((text, add_special_tokens))

        class Encoding:
            ids = list(range(len(text.split())))
        return Encoding()


class Cap(unittest.TestCase):
    def test_the_cap_is_half_the_448_token_window_minus_one(self):
        self.assertEqual(prompt_budget.MAX_LENGTH, 448)
        self.assertEqual(prompt_budget.PROMPT_CAP, 448 // 2 - 1)
        self.assertEqual(prompt_budget.PROMPT_CAP, 223)

    def test_the_recommended_total_is_where_the_warning_starts(self):       # #224: was 150
        self.assertEqual(prompt_budget.RECOMMENDED_TOTAL, 167)
        self.assertEqual(prompt_budget.level(167), 'normal')
        self.assertEqual(prompt_budget.level(168), 'warning')


class Levels(unittest.TestCase):
    def test_orange_above_75_percent_and_red_from_90(self):      # one standard, #224
        self.assertEqual([prompt_budget.level(n) for n in (0, 167, 168, 200, 201, 223, 224)],
                         ['normal', 'normal', 'warning', 'warning', 'error', 'error', 'error'])
        self.assertEqual([prompt_budget.level(n, 100) for n in (75, 76, 89, 90)],
                         ['normal', 'warning', 'warning', 'error'])

    def test_the_levels_are_words_a_message_can_carry(self):
        self.assertEqual(set(prompt_budget.LEVELS), {'normal', 'warning', 'error'})


class Counting(unittest.TestCase):
    def test_counts_the_text_the_way_faster_whisper_encodes_it(self):
        # faster-whisper encodes ' ' + text.strip() without special tokens (whisper-vocab.py too)
        tok = FakeTokenizer()
        self.assertEqual(prompt_budget.count_tokens('  a b c  ', tok), 3)
        self.assertEqual(tok.seen, [(' a b c', False)])

    def test_empty_text_is_zero_tokens_without_asking_the_tokenizer(self):
        tok = FakeTokenizer()
        self.assertEqual(prompt_budget.count_tokens('', tok), 0)
        self.assertEqual(prompt_budget.count_tokens(None, tok), 0)
        self.assertEqual(prompt_budget.count_tokens('   ', tok), 0)
        self.assertEqual(tok.seen, [])


SAYS_NOTHING = model_details.unknown('m')


class HowMuchTheModelTakes(unittest.TestCase):
    """#383: from what the model says about itself; a model that says nothing is one of Whisper's."""

    def rooms(self, details, use_api):
        return [prompt_budget.room_for(member, details, use_api) for member in ('prompt', 'word_list')]

    def test_a_model_that_says_nothing_has_what_it_had_in_0_4(self):
        Room = prompt_budget.Room
        self.assertEqual(self.rooms(SAYS_NOTHING, False), [Room(223, 'end'), Room(223, 'end')])
        # #73: which end of the word list a server keeps is not known
        self.assertEqual(self.rooms(SAYS_NOTHING, True), [Room(223, 'end'), Room(223, 'server')])
        self.assertTrue(prompt_budget.in_one_prompt(SAYS_NOTHING, False))
        self.assertFalse(prompt_budget.in_one_prompt(SAYS_NOTHING, True))

    def test_false_is_none(self):
        details = SAYS_NOTHING._replace(prompt=False, word_list=False)
        self.assertEqual(self.rooms(details, True), [None, None])
        self.assertFalse(prompt_budget.in_one_prompt(details._replace(prompt=None), False))

    def test_what_it_says(self):
        details = SAYS_NOTHING._replace(
            prompt=model_details.Prompt(100, 'characters', True),
            word_list=model_details.WordList(50, 'whisper_tokens', 'start'))
        prompt, words = self.rooms(details, True)
        self.assertEqual((prompt.cap, prompt.kept, prompt.characters), (100, 'end', True))
        self.assertEqual((words.cap, words.kept, words.characters), (50, 'start', False))
        self.assertFalse(prompt_budget.in_one_prompt(details, True), 'two units cannot share a limit')
        words = model_details.WordList(100, 'characters')
        self.assertTrue(prompt_budget.in_one_prompt(details._replace(word_list=words), True))
        self.assertEqual(self.rooms(details._replace(word_list=words), True)[1].kept, 'server')

    def test_where_it_comes_from(self):
        openai = prompt_budget.details_for(True, None, 'gpt-4o-transcribe', None)
        self.assertEqual((openai.id, openai.word_list), ('gpt-4o-transcribe', False))
        # the same strict reading of the address as the request's (#383, fault 1 of the design)
        self.assertIsNone(prompt_budget.details_for(True, 'http://api.openai.com.example/v1', 'm', None).word_list)
        with tempfile.TemporaryDirectory() as folder:
            path = os.path.join(folder, 'ggml-x.bin')
            with open(path, 'wb') as f:
                f.write(struct.pack('<I11i', 0x67676d6c, 51866, 1500, 1280, 20, 32, 448, 1280, 20, 4, 128, 7))
            self.assertEqual(prompt_budget.details_for(False, None, None, path).word_list,
                             model_details.WordList(223, 'whisper_tokens', 'end'))
        with mock.patch.object(models, 'resolve_model', return_value=mock.Mock(path=None)):
            self.assertIsNone(prompt_budget.details_for(False, None, None, None).word_list)


class WhoTakesTheHotwords(unittest.TestCase):
    """The settings say it exactly when the request leaves the words out: one reading of the address."""

    def test_the_same_as_the_request(self):
        for base_url in ('https://api.openai.com/v1', 'https://API.OpenAI.com./v1', '', None,
                         'http://api.openai.com/v1', 'https://api.openai.com.example.org/v1',
                         'https://example.org/api.openai.com/v1', 'http://10.0.0.5:9000/v1'):
            with self.subTest(base_url):
                room = prompt_budget.room_for(
                    'word_list', prompt_budget.details_for(True, base_url, 'm', None), True)
                sent = transcription._extension_fields(
                    base_url or 'https://api.openai.com/v1',
                    {'common': {'hotwords': ['a'], 'temperature': 0.0}, 'local': {}}) or {}
                self.assertEqual(room is not None, 'hotwords' in sent)

    def test_the_local_model_always_does(self):
        details = prompt_budget.details_for(False, 'https://api.openai.com/v1', 'm', '/no/such/file.bin')
        self.assertIsNotNone(prompt_budget.room_for('word_list', details, False))


class LengthIn(unittest.TestCase):
    def test_the_unit_and_the_space(self):
        tokens = prompt_budget.Room(9, 'end')
        characters = tokens._replace(characters=True)
        tokenizer = FakeTokenizer()
        self.assertEqual(prompt_budget.length_in(tokens, 'a b', tokenizer, True), 2)
        self.assertEqual(tokenizer.seen[-1][0], ' a b')
        prompt_budget.length_in(tokens._replace(said=True), 'a b', tokenizer, True)
        self.assertEqual(tokenizer.seen[-1][0], 'a b', 'a limit that is said is of the text as sent')
        prompt_budget.length_in(tokens._replace(said=True), 'a b', tokenizer, False, follows=True)
        self.assertEqual(tokenizer.seen[-1][0], ' a b')
        for text, length in ((' 四個字。 ', 4), ('', 0), (None, 0)):
            self.assertEqual(prompt_budget.length_in(characters, text, None, False), length)
        self.assertEqual(prompt_budget.length_in(characters, '四個字。', None, False, follows=True), 5)


def write_tokenizer_json(folder):
    os.makedirs(folder, exist_ok=True)
    path = os.path.join(folder, 'tokenizer.json')
    with open(path, 'w') as f:
        json.dump({'version': '1.0'}, f)
    return path


class FindTokenizer(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.cache = os.path.join(self.tmp.name, 'hub')

    def snapshot(self, repo, name='abc123'):
        return os.path.join(self.cache, f'models--{repo}', 'snapshots', name)

    def test_the_configured_model_folder_comes_first(self):
        mine = write_tokenizer_json(os.path.join(self.tmp.name, 'my-model'))
        write_tokenizer_json(self.snapshot('Systran--faster-whisper-base'))
        found = prompt_budget.find_tokenizer_file(
            model_dir=os.path.dirname(mine), model_name='base', cache_dirs=[self.cache])
        self.assertEqual(found, mine)

    def test_then_the_cached_snapshot_of_the_configured_size(self):
        write_tokenizer_json(self.snapshot('Systran--faster-whisper-base'))
        wanted = write_tokenizer_json(self.snapshot('Systran--faster-whisper-small'))
        found = prompt_budget.find_tokenizer_file(
            model_dir=None, model_name='small', cache_dirs=[self.cache])
        self.assertEqual(found, wanted)

    def test_then_any_multilingual_whisper_tokenizer_never_an_english_only_one(self):
        write_tokenizer_json(self.snapshot('Systran--faster-whisper-base.en'))
        other = write_tokenizer_json(self.snapshot('Systran--faster-whisper-tiny'))
        found = prompt_budget.find_tokenizer_file(
            model_dir=None, model_name='large-v3', cache_dirs=[self.cache])
        self.assertEqual(found, other)

    def test_an_english_only_choice_may_use_the_english_only_tokenizer(self):
        english = write_tokenizer_json(self.snapshot('Systran--faster-whisper-base.en'))
        write_tokenizer_json(self.snapshot('Systran--faster-whisper-tiny'))
        found = prompt_budget.find_tokenizer_file(
            model_dir=None, model_name='base.en', cache_dirs=[self.cache])
        self.assertEqual(found, english)

    def test_a_repository_that_is_not_a_whisper_model_is_ignored(self):
        write_tokenizer_json(self.snapshot('bert-base-chinese'))
        self.assertIsNone(prompt_budget.find_tokenizer_file(
            model_dir=None, model_name='base', cache_dirs=[self.cache]))

    def test_nothing_found_is_none(self):
        self.assertIsNone(prompt_budget.find_tokenizer_file(
            model_dir=None, model_name=None, cache_dirs=[self.cache]))

    def test_control_the_search_does_find_a_planted_file(self):
        planted = write_tokenizer_json(self.snapshot('Systran--faster-whisper-base'))
        self.assertEqual(prompt_budget.find_tokenizer_file(
            model_dir=None, model_name=None, cache_dirs=[self.cache]), planted)


class Unavailable(unittest.TestCase):
    def test_no_file_says_why_in_a_translatable_sentence(self):
        with self.assertRaises(prompt_budget.TokenizerUnavailable) as caught:
            prompt_budget.tokenizer_for(model_dir=None, model_name=None, cache_dirs=[])
        self.assertIn('tokenizer', caught.exception.reason)

    def test_a_corrupt_file_says_so_instead_of_a_wrong_number(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = os.path.join(tmp, 'tokenizer.json')
            with open(path, 'w') as f:
                f.write('not json')
            with self.assertRaises(prompt_budget.TokenizerUnavailable):
                prompt_budget.load_tokenizer(path)


class RealTokenizer(unittest.TestCase):
    """The counting function against a real Whisper tokenizer, when this machine has one."""

    def test_a_real_tokenizer_counts_the_words_of_a_known_string(self):
        found = prompt_budget.find_tokenizer_file(model_dir=None, model_name=None)
        if found is None:
            self.skipTest('no Whisper tokenizer.json on this machine')
        tok = prompt_budget.load_tokenizer(found)
        self.assertGreater(prompt_budget.count_tokens('資料庫, session, Fedora', tok), 5)
        self.assertEqual(prompt_budget.count_tokens('', tok), 0)


if __name__ == '__main__':
    unittest.main()
