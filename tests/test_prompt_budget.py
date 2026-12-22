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
import sys
import tempfile
import unittest

REPO = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(REPO, 'src'))

from whisperwriter import prompt_budget  # noqa: E402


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

    def test_the_recommended_total_is_about_150(self):
        self.assertEqual(prompt_budget.RECOMMENDED_TOTAL, 150)


class Levels(unittest.TestCase):
    def test_normal_below_80_percent_of_the_cap(self):
        cap = prompt_budget.PROMPT_CAP
        threshold = 0.8 * cap                       # 178.4
        self.assertEqual(prompt_budget.level(0), 'normal')
        self.assertEqual(prompt_budget.level(int(threshold)), 'normal')          # 178
        self.assertEqual(prompt_budget.level(int(threshold) + 1), 'warning')     # 179

    def test_warning_up_to_and_including_the_cap_error_above_it(self):
        cap = prompt_budget.PROMPT_CAP
        self.assertEqual(prompt_budget.level(cap), 'warning')
        self.assertEqual(prompt_budget.level(cap + 1), 'error')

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


class WhichEndSurvives(unittest.TestCase):
    def test_the_initial_prompt_keeps_its_end_and_hotwords_keep_their_beginning(self):
        # faster-whisper: previous_tokens[-cap:] and hotwords_tokens[:cap]
        self.assertEqual(prompt_budget.KEPT_END['end'], 'end')
        self.assertEqual(prompt_budget.KEPT_END['start'], 'start')

    def test_a_plain_end_holds_for_every_backend_and_for_the_api(self):
        for backend in ('ctranslate2', 'whispercpp'):
            for use_api in (False, True):
                self.assertEqual(prompt_budget.kept_end('end', backend, use_api), 'end')
                self.assertEqual(prompt_budget.kept_end('start', backend, use_api), 'start')

    def test_a_mapping_names_the_end_of_the_local_backend(self):
        # #73: ctranslate2 keeps the first 223 hotwords tokens, whisper.cpp the last 223
        budget = {'ctranslate2': 'start', 'whispercpp': 'end'}
        self.assertEqual(prompt_budget.kept_end(budget, 'ctranslate2', False), 'start')
        self.assertEqual(prompt_budget.kept_end(budget, 'whispercpp', False), 'end')

    def test_a_mapping_in_api_mode_names_no_end(self):
        budget = {'ctranslate2': 'start', 'whispercpp': 'end'}
        for backend in ('ctranslate2', 'whispercpp'):
            self.assertEqual(prompt_budget.kept_end(budget, backend, True),
                             prompt_budget.KEPT_BY_SERVER)


class HotwordsSent(unittest.TestCase):
    def test_local_model_always_gets_them(self):
        self.assertTrue(prompt_budget.hotwords_sent(False, 'https://api.openai.com/v1'))

    def test_api_mode_to_openai_does_not(self):
        self.assertFalse(prompt_budget.hotwords_sent(True, 'https://api.openai.com/v1'))
        self.assertFalse(prompt_budget.hotwords_sent(True, ''))      # the default address
        self.assertFalse(prompt_budget.hotwords_sent(True, None))

    def test_api_mode_to_another_server_does(self):
        self.assertTrue(prompt_budget.hotwords_sent(True, 'http://10.0.0.5:9000/v1'))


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
