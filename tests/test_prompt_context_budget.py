# Copyright 2026 Iblis Lin <iblis@apache.org>
# SPDX-License-Identifier: Apache-2.0
"""
#283: the text before (continuous mode, transcripts) is put behind the configured prompt, and
Whisper keeps only the LAST 223 tokens of a prompt. The configured part stays whole; the text
before gets the tokens that are left and loses its old end.

whisper.cpp counts come from a ggml file holding the vocabulary of assets/whisper-tokenizer.json
(see tests/test_whispercpp_tokens.py); faster-whisper and server counts from that file itself.
"""
import os
import sys
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import sandboxed  # noqa: E402,F401
import json
import tempfile
import unittest
from types import SimpleNamespace
from unittest import mock

import numpy as np

REPO = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(REPO, 'src'))

from test_whispercpp_tokens import BUNDLED, bundled_vocabulary, write_ggml  # noqa: E402
from wait_support import assert_within  # noqa: E402
from whisperwriter import prompt_budget, whispercpp_tokens  # noqa: E402
from whisperwriter import transcription as tr  # noqa: E402
from whisperwriter.utils import ConfigManager  # noqa: E402

AUDIO = np.zeros(1600, dtype=np.int16)
CAP = 223
VOCABULARY = bundled_vocabulary()
CHINESE = ('今天早上我們先討論下一季的工作安排，接著看一下上週留下來的問題，'
           '然後決定哪一項要先做。天氣很好，下午大家到公園走走，晚上再回來整理會議紀錄。') * 4
CHINESE = CHINESE[:199] + '尾'
LATIN = ('the quick brown fox jumps over the lazy dog and then we review the deployment notes '
         'before the next release window opens ') * 3 + 'newest words here'
TERMS = ('Kubernetes', 'Kafka', 'Docker', 'GitLab', 'PostgreSQL', 'Grafana', 'Prometheus',
         'Terraform', 'Ansible', 'WhisperNib', 'PySide', 'Vulkan', 'ctranslate2', 'systemd')


def count(text):
    return whispercpp_tokens.count_tokens(VOCABULARY, text)


def vocabulary_of(tokens):
    """A hotwords string of exactly `tokens` whisper.cpp tokens."""
    words = []
    i = 0
    while count(', '.join(words + [TERMS[i % len(TERMS)]])) <= tokens:
        words.append(TERMS[i % len(TERMS)])
        i += 1
    text = ', '.join(words)
    while count(text) < tokens:     # ' a' is one token; a trailing comma would be stripped
        text += ' a'
    assert count(text) == tokens, (count(text), tokens)
    return text


def vocabulary_left(vocabulary, sent):
    """How many tokens of `vocabulary` whisper.cpp keeps of the prompt `sent`."""
    return max(0, count(vocabulary) - max(0, count(sent) - CAP))


class Backend:
    """The part of WhisperCppBackend the app touches; records the prompt of each request."""

    def __init__(self, opts):
        self.opts = opts
        self.prompt_source = 'local'
        self.prompts = []
        self.starts = []        # the initial prompt of each request (#315)
        self.updates = 0

    def update_options(self, opts):
        self.updates += 1
        self.opts = opts

    def transcribe(self, audio, sample_rate=16000):
        self.prompts.append(self.opts['hotwords'])
        self.starts.append(self.opts['initial_prompt'])
        return ' text'

    def transcribe_segments(self, audio, sample_rate=16000):
        self.prompts.append(self.opts['hotwords'])
        return [(0.0, 1.0, ' text')]


class Env(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.tmp = tmp.name
        cm = ConfigManager()
        cm.schema = cm.load_config_schema()
        cm.config = cm.load_default_config()
        cm.config['misc'].update(print_to_terminal=False, save_recordings=0)
        self.cm = cm
        self.mo = cm.config['model_options']
        self.mo['use_api'] = False
        self.mo['common'].update(language='zh', initial_prompt='', hotwords=[], temperature=0.0)
        for patcher in (mock.patch.object(ConfigManager, '_instance', cm),
                        mock.patch.object(tr, '_say')):
            patcher.start()
            self.addCleanup(patcher.stop)
        tr.decode_log.take_note()


class WhisperCppEnv(Env):
    def setUp(self):
        super().setUp()
        self.model_path = os.path.join(self.tmp, 'ggml-vocab.bin')
        write_ggml(self.model_path,
                   sorted(VOCABULARY.token_to_id, key=VOCABULARY.token_to_id.get))
        self.mo['local']['backend'] = 'whispercpp'
        self.mo['whispercpp'].update(server_path='/opt/whisper-server', model_path=self.model_path)

    def backend(self, hotwords):
        self.mo['common']['hotwords'] = hotwords
        return Backend(tr.whispercpp_options())

    def send(self, hotwords, context):
        backend = self.backend(hotwords)
        tr.transcribe_local(AUDIO, backend, context=context)
        return backend.prompts[-1]


class TheVocabularyStays(WhisperCppEnv):
    def test_long_chinese_text_before_does_not_push_the_vocabulary_out(self):
        vocabulary = vocabulary_of(130)
        sent = self.send(vocabulary, CHINESE)
        self.assertGreater(count(CHINESE), 190)      # control: this text is long in tokens
        self.assertEqual(vocabulary_left(vocabulary, sent), 130)

    def test_the_newest_text_fills_what_the_vocabulary_leaves(self):
        vocabulary = vocabulary_of(130)
        sent = self.send(vocabulary, CHINESE)
        self.assertTrue(sent.startswith(vocabulary + ' '))
        before = sent[len(vocabulary) + 1:]
        self.assertTrue(CHINESE.endswith(before))
        self.assertTrue(before.endswith('尾'))
        self.assertLessEqual(count(sent), CAP)
        self.assertGreaterEqual(count(sent), CAP - 4, 'text was cut although it had room')

    def test_latin_text_keeps_its_newest_words(self):
        vocabulary = vocabulary_of(200)
        sent = self.send(vocabulary, LATIN)
        self.assertTrue(sent.startswith(vocabulary + ' '))
        self.assertTrue(sent.endswith('newest words here'))
        self.assertLessEqual(count(sent), CAP)
        self.assertGreaterEqual(count(sent), CAP - 4)

    def test_a_short_text_before_is_sent_as_it_is(self):
        self.assertEqual(self.send('Kafka', '上一句'), 'Kafka 上一句')
        self.assertEqual(self.send('', '上一句'), '上一句')

    def test_without_a_vocabulary_the_text_alone_is_within_the_cap(self):
        context = '龘' * 200
        sent = self.send('', context)
        self.assertGreater(count(context), CAP)
        self.assertLessEqual(count(sent), CAP)
        self.assertTrue(sent and context.endswith(sent))

    def test_the_initial_prompt_goes_out_until_there_is_a_real_text_before(self):      # #315
        self.mo['common']['initial_prompt'] = '會議紀錄。'
        backend = self.backend('Kafka')
        notes = []
        for context in (None, '上一句', None):
            tr.transcribe_local(AUDIO, backend, context=context)
            notes.append(tr.decode_log.take_note()['_initial_prompt'])
        self.assertEqual(backend.starts, ['會議紀錄。', '', '會議紀錄。'])
        self.assertEqual(backend.prompts, ['Kafka', 'Kafka 上一句', 'Kafka'])
        self.assertEqual(notes, ['會議紀錄。', None, '會議紀錄。'])

    def test_a_vocabulary_that_leaves_no_room_for_the_text_keeps_the_initial_prompt(self):
        self.mo['common']['initial_prompt'] = '會議紀錄。'
        backend = self.backend(vocabulary_of(CAP))
        tr.transcribe_local(AUDIO, backend, context=CHINESE)
        self.assertEqual(backend.starts, ['會議紀錄。'])      # the engine finds no room for it either

    def test_a_vocabulary_that_fills_the_cap_goes_out_alone(self):
        for tokens in (CAP, CAP + 40):
            with self.subTest(tokens=tokens):
                vocabulary = vocabulary_of(tokens)
                backend = self.backend(vocabulary)
                tr.transcribe_local(AUDIO, backend, context=CHINESE)
                self.assertEqual(backend.prompts, [vocabulary])
                self.assertEqual(backend.updates, 0)
                self.assertEqual(tr.decode_log.take_note()['previous_context_chars'], 0)

    def test_the_next_request_has_the_configured_vocabulary_again(self):
        backend = self.backend('Kafka')
        tr.transcribe_local(AUDIO, backend, context=CHINESE)
        tr.transcribe_local(AUDIO, backend)
        self.assertNotEqual(backend.prompts[0], 'Kafka')       # control
        self.assertEqual(backend.prompts[1], 'Kafka')

    def test_no_text_before_leaves_the_request_as_it_was(self):
        vocabulary = vocabulary_of(CAP + 40)
        backend = self.backend(vocabulary)
        tr.transcribe_local(AUDIO, backend)
        self.assertEqual((backend.prompts, backend.updates), ([vocabulary], 0))

    def test_a_transcript_sentence_follows_the_same_rule(self):
        vocabulary = vocabulary_of(130)
        backend = self.backend(vocabulary)
        tr.transcribe_timed(AUDIO, backend, context=CHINESE)
        self.assertEqual(vocabulary_left(vocabulary, backend.prompts[-1]), 130)
        self.assertNotEqual(backend.prompts[-1], vocabulary)

    def test_a_cut_anywhere_is_harmless(self):
        context = 'e\u0301 n\u0303 👍🏽 🇹🇼 internationalisation ' * 8
        for tokens in range(150, 224, 7):
            with self.subTest(tokens=tokens):
                vocabulary = vocabulary_of(tokens)
                sent = self.send(vocabulary, context)
                sent.encode('utf-8')
                self.assertTrue(sent.startswith(vocabulary))
                self.assertTrue(context.endswith(sent[len(vocabulary) + 1:]))
                self.assertLessEqual(count(sent), CAP)

    def test_a_lone_surrogate_in_the_text_does_not_stop_the_count(self):
        sent = self.send(vocabulary_of(130), CHINESE + '\udc80')
        self.assertTrue(sent.endswith('\udc80'))

    def test_the_cost_is_a_few_counts_not_one_per_character(self):
        # the app counts bytes; this module's own helpers count str
        for tokens, most in ((130, 11), (CAP + 40, 2)):
            with self.subTest(tokens=tokens):
                vocabulary = vocabulary_of(tokens)
                with mock.patch.object(whispercpp_tokens, 'count_tokens',
                                       wraps=whispercpp_tokens.count_tokens) as counted:
                    self.send(vocabulary, CHINESE)
                of_the_app = [c for c in counted.call_args_list if isinstance(c.args[1], bytes)]
                self.assertTrue(of_the_app)
                self.assertLessEqual(len(of_the_app), most)

    def test_the_joined_string_is_counted_not_its_two_parts(self):
        def a_join_that_costs_more(text):
            return len(text) + (50 if ' ' in text else 0)

        self.assertEqual(tr.context_to_send('ab', 'x' * 100, a_join_that_costs_more, 60),
                         'x' * 7)


class WithoutAVocabularyFile(WhisperCppEnv):
    """Nobody can count without the server: a token is at least one byte, so bytes bound it."""

    def setUp(self):
        super().setUp()
        with open(self.model_path, 'wb') as f:
            f.write(b'not a ggml file')

    def test_a_long_vocabulary_goes_out_alone(self):
        vocabulary = vocabulary_of(130)
        self.assertGreater(len(vocabulary), CAP)
        self.assertEqual(self.send(vocabulary, CHINESE), vocabulary)

    def test_a_short_vocabulary_leaves_room_for_the_bytes_that_are_left(self):
        sent = self.send('Kafka', CHINESE)
        self.assertTrue(sent.startswith('Kafka ') and sent.endswith('尾'))
        self.assertLessEqual(len(sent.encode()), CAP)
        self.assertGreater(len(sent.encode()), CAP - 3)


class WhatIsWrittenDown(WhisperCppEnv):
    def test_both_logs_have_the_text_that_was_sent(self):
        recordings = os.path.join(self.tmp, 'recordings')
        os.makedirs(recordings)
        self.cm.config['misc']['save_recordings'] = -1
        vocabulary = vocabulary_of(130)
        backend = self.backend(vocabulary)
        with mock.patch.dict(os.environ, {'WHISPER_RECORDINGS_DIR': recordings}):
            tr.transcribe(AUDIO, backend, context=CHINESE,
                          session=tr.SessionSegment('s', 2))
            decode = os.path.join(recordings, 'decode.jsonl')
            assert_within(self, lambda: os.path.exists(decode) and os.path.getsize(decode),
                          'the decode row')
            with open(os.path.join(recordings, 'sessions.tsv'), encoding='utf-8') as f:
                noted = f.read().split('\n')[0].split('\t', 3)[3]
            with open(decode, encoding='utf-8') as f:
                row = json.loads(f.readline())
        self.assertEqual(backend.prompts[-1], f'{vocabulary} {noted}')
        self.assertLess(len(noted), tr.CONTEXT_MAX_CHARS)        # control: it was cut
        self.assertEqual((row['previous_context'], row['previous_context_chars']),
                         (True, len(noted)))
        self.assertNotIn('_context_sent', row)


class FasterWhisper(Env):
    def setUp(self):
        super().setUp()
        from tokenizers import Tokenizer
        self.mo['local'].update(backend='ctranslate2', model_path='/models/x')
        self.tokenizer = Tokenizer.from_file(BUNDLED)       # what faster-whisper has

    def tokens(self, text):
        return prompt_budget.count_tokens(text, self.tokenizer)

    def send(self, initial_prompt, hotwords, context):
        self.mo['common'].update(initial_prompt=initial_prompt, hotwords=hotwords)
        model = mock.Mock(hf_tokenizer=self.tokenizer)
        model.transcribe.return_value = ([], None)
        tr.transcribe_local(AUDIO, model, context=context)
        return model.transcribe.call_args.kwargs['initial_prompt']

    def test_the_initial_prompt_stays_next_to_the_hotwords(self):
        prompt, hotwords = vocabulary_of(60), vocabulary_of(100)
        sent = self.send(prompt, hotwords, CHINESE)
        self.assertTrue(sent.startswith(prompt + ' ') and sent.endswith('尾'))
        self.assertLessEqual(self.tokens(sent) + self.tokens(hotwords), CAP)
        self.assertGreaterEqual(self.tokens(sent) + self.tokens(hotwords), CAP - 4)

    def test_hotwords_that_fill_the_cap_leave_no_room_for_the_text(self):
        self.assertEqual(self.send('提示', vocabulary_of(CAP + 40), CHINESE), '提示')

    def test_without_an_initial_prompt_the_models_own_cap_cuts_the_text(self):
        self.assertEqual(self.send('', vocabulary_of(100), CHINESE), CHINESE)


class Server(Env):
    def setUp(self):
        super().setUp()
        self.mo['use_api'] = True
        self.mo['api'].update(model='whisper-1', base_url='')
        self.tokenizer = prompt_budget.load_tokenizer(BUNDLED)

    def send(self, initial_prompt, context):
        self.mo['common']['initial_prompt'] = initial_prompt
        record = {}

        class FakeOpenAI:
            def __init__(self, **kwargs):
                self.audio = SimpleNamespace(transcriptions=SimpleNamespace(create=self.create))

            def create(self, **kwargs):
                record.update(kwargs)
                return SimpleNamespace(text='x')

        with mock.patch.object(tr, 'OpenAI', FakeOpenAI), \
                mock.patch.dict(os.environ, {'OPENAI_API_KEY': 'sk-test'}):
            tr.transcribe_api(AUDIO, context=context)
        return record['prompt']

    def test_the_initial_prompt_stays(self):
        prompt = vocabulary_of(130)
        sent = self.send(prompt, CHINESE)
        self.assertTrue(sent.startswith(prompt + ' ') and sent.endswith('尾'))
        self.assertLessEqual(prompt_budget.count_tokens(sent, self.tokenizer), CAP)
        self.assertEqual(tr.decode_log.take_note()['previous_context_chars'],
                         len(sent) - len(prompt) - 1)

    def test_a_request_within_the_cap_is_unchanged(self):
        self.assertEqual(self.send('提示', '上一句'), '提示 上一句')

    def test_without_an_initial_prompt_the_request_is_as_before(self):
        dense = '龘' * 200       # more than 223 tokens: the server's own cap cuts it, as before
        self.assertGreater(prompt_budget.count_tokens(dense, self.tokenizer), CAP)
        self.assertEqual(self.send('', 'x' + dense), dense)

    def test_without_a_tokenizer_the_initial_prompt_still_stays(self):
        prompt = vocabulary_of(130)
        gone = prompt_budget.TokenizerUnavailable(prompt_budget.REASON_NO_PACKAGE)
        with mock.patch.object(prompt_budget, 'load_tokenizer', side_effect=gone):
            self.assertEqual(self.send(prompt, CHINESE), prompt)


if __name__ == '__main__':
    unittest.main()
