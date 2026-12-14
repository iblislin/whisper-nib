# Copyright 2026 Iblis Lin <iblis@apache.org>
# SPDX-License-Identifier: Apache-2.0
"""
#51 (maintainer, 2026-12-10): with faster-whisper, hotwords + previous text share one 223-token
budget, as in whisper.cpp.

faster-whisper 1.2.1 builds each window's prompt as <|startofprev|> + the hotwords (at most 223
tokens) + the last 223 tokens of the previous text, so a 161-token hotword list could take 384
of the 448-token context and truncate the output (measured: temperature fallback, up to 2x
slower). transcription's capped model keeps the hotwords whole and gives the previous text only
what is left: 223 - N tokens, none once N >= 223.

The installed faster-whisper is pinned by behaviour, not by its version string: its own
get_prompt must build exactly the layout above, and generate_segments must call
self.get_prompt with the previous tokens, or the override in our code would silently stop
applying. faster_whisper is a dependency of the Linux install (pyproject group `linux`); a test
run without it fails here rather than skips.

Run:  ~/venv/whisper-nib-314/bin/python -m unittest tests.test_ct2_prompt_cap
"""
import os
import sys
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import sandboxed  # noqa: E402,F401
import inspect
import os
import sys
import unittest
from types import SimpleNamespace
from unittest import mock

REPO = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(REPO, 'src'))

import faster_whisper  # noqa: E402
from faster_whisper.transcribe import WhisperModel  # noqa: E402

from whisperwriter import transcription  # noqa: E402

SOT_PREV = 50361
SOT_SEQUENCE = [50258, 50260, 50359]
NO_TIMESTAMPS = 50363


class FakeTokenizer:
    """Encodes text as one token per character (offset 1000): N characters, N tokens."""
    sot_prev = SOT_PREV
    sot_sequence = SOT_SEQUENCE
    no_timestamps = NO_TIMESTAMPS
    timestamp_begin = 50364

    def encode(self, text):
        return [1000 + i for i, _ in enumerate(text)]


def hotwords_of(tokens):
    """A hotwords string the fake tokenizer encodes to `tokens` tokens (the leading space that
    faster-whisper adds is one of them)."""
    return 'x' * (tokens - 1)


def bare(cls):
    """An instance without __init__ (no model is loaded): only max_length is set."""
    model = cls.__new__(cls)
    model.max_length = 448
    return model


PREVIOUS = list(range(1, 501))       # 500 tokens of previous text


class InstalledFasterWhisperShape(unittest.TestCase):
    """Fails when the installed faster-whisper builds its prompt differently (then re-check the
    override in transcription.capped_prompt_model before changing this test)."""

    def test_get_prompt_layout(self):
        prompt = WhisperModel.get_prompt(bare(WhisperModel), FakeTokenizer(), PREVIOUS,
                                         hotwords=hotwords_of(161))
        self.assertEqual(prompt[0], SOT_PREV)
        self.assertEqual(prompt[1:162], FakeTokenizer().encode(' ' + hotwords_of(161)))
        self.assertEqual(prompt[162:162 + 223], PREVIOUS[-223:])       # NOT capped by N
        self.assertEqual(prompt[162 + 223:], SOT_SEQUENCE)
        self.assertEqual(len(prompt), 1 + 161 + 223 + 3)

    def test_hotwords_are_cut_to_223_and_previous_text_to_223(self):
        prompt = WhisperModel.get_prompt(bare(WhisperModel), FakeTokenizer(), PREVIOUS,
                                         hotwords=hotwords_of(300), without_timestamps=True)
        self.assertEqual(len(prompt), 1 + 223 + 223 + 3 + 1)
        self.assertEqual(prompt[-1], NO_TIMESTAMPS)

    def test_generate_segments_asks_self_get_prompt_with_the_previous_tokens(self):
        source = inspect.getsource(WhisperModel.generate_segments)
        self.assertIn('previous_tokens = all_tokens[prompt_reset_since:]', source)
        self.assertIn('prompt = self.get_prompt(\n                tokenizer,\n'
                      '                previous_tokens,', source)
        self.assertIn('hotwords=options.hotwords', source)

    def test_the_whisper_context_is_448(self):
        self.assertIn('self.max_length = 448', inspect.getsource(WhisperModel.__init__))
        self.assertEqual(faster_whisper.__version__, '1.2.1')     # pyproject pins it


class CappedPrompt(unittest.TestCase):
    def capped(self):
        return bare(transcription.capped_prompt_model(WhisperModel))

    def prompt(self, hotword_tokens, previous=PREVIOUS, **kwargs):
        hotwords = hotwords_of(hotword_tokens) if hotword_tokens else None
        return self.capped().get_prompt(FakeTokenizer(), previous, hotwords=hotwords, **kwargs)

    def test_previous_text_gets_what_the_hotwords_leave(self):
        prompt = self.prompt(161)
        self.assertEqual(prompt[1:162], FakeTokenizer().encode(' ' + hotwords_of(161)))
        self.assertEqual(prompt[162:-3], PREVIOUS[-62:])          # 223 - 161
        self.assertEqual(len(prompt), 1 + 223 + 3)

    def test_hotwords_at_or_over_the_cap_leave_no_previous_text(self):
        for tokens in (223, 224, 300):
            with self.subTest(tokens=tokens):
                prompt = self.prompt(tokens)
                self.assertEqual(len(prompt), 1 + 223 + 3)
                self.assertNotIn(PREVIOUS[-1], prompt)

    def test_without_hotwords_the_previous_text_keeps_223(self):
        prompt = self.prompt(0)
        self.assertEqual(prompt, [SOT_PREV] + PREVIOUS[-223:] + SOT_SEQUENCE)

    def test_short_previous_text_is_kept_whole(self):
        prompt = self.prompt(161, previous=[7, 8, 9])
        self.assertEqual(prompt[162:-3], [7, 8, 9])

    def test_no_previous_text_is_unchanged(self):
        self.assertEqual(self.prompt(161, previous=[]),
                         WhisperModel.get_prompt(bare(WhisperModel), FakeTokenizer(), [],
                                                 hotwords=hotwords_of(161)))

    def test_a_prefix_is_passed_through(self):
        # with a prefix faster-whisper leaves the hotwords out, so nothing is capped by them
        capped = self.prompt(161, prefix='abc')
        plain = WhisperModel.get_prompt(bare(WhisperModel), FakeTokenizer(), PREVIOUS,
                                        hotwords=hotwords_of(161), prefix='abc')
        self.assertEqual(capped, plain)

    def test_the_class_is_built_once_per_base(self):
        self.assertIs(transcription.capped_prompt_model(WhisperModel),
                      transcription.capped_prompt_model(WhisperModel))
        self.assertTrue(issubclass(transcription.capped_prompt_model(WhisperModel),
                                   WhisperModel))


class Budget(unittest.TestCase):
    def test_previous_text_budget(self):
        self.assertEqual(transcription.previous_text_budget(0), 223)
        self.assertEqual(transcription.previous_text_budget(161), 62)
        self.assertEqual(transcription.previous_text_budget(223), 0)
        self.assertEqual(transcription.previous_text_budget(400), 0)

    def test_the_loader_builds_the_capped_model(self):
        built = []

        class Base:
            def __init__(self, *args, **kwargs):
                built.append(type(self))

        local = {'model_path': None, 'compute_type': 'float16', 'device': 'cuda',
                 'model': 'small'}
        with mock.patch.dict(sys.modules, {'faster_whisper': SimpleNamespace(WhisperModel=Base)}), \
                mock.patch.object(transcription.ConfigManager, 'get_config_section',
                                  return_value=local), \
                mock.patch.object(transcription, '_say'):
            transcription._load_faster_whisper_model()
        self.assertTrue(issubclass(built[0], Base))
        self.assertIsNot(built[0], Base)
        self.assertIs(built[0], transcription.capped_prompt_model(Base))

    def test_the_decode_note_carries_the_budget(self):
        model = SimpleNamespace(
            hf_tokenizer=SimpleNamespace(encode=lambda text, add_special_tokens=False:
                                         SimpleNamespace(ids=list(range(len(text))))),
            transcribe=lambda **kwargs: (iter([]), None))
        mo = {'common': {'language': 'zh', 'hotwords': ['ab', 'cd'], 'temperature': 0.0,
                         'initial_prompt': None},
              'local': {'condition_on_previous_text': True, 'vad_filter': False,
                        'model_path': None, 'model': 'small'}}
        transcription.decode_log.take_note()
        transcription._faster_whisper_segments(
            transcription.np.zeros(16000, dtype='int16'), model, mo, None, False)
        note = transcription.decode_log.take_note()
        hotword_tokens = len(' ' + transcription.config_models.items_text(['ab', 'cd']))
        self.assertEqual(note['previous_text_budget_tokens'], 223 - hotword_tokens)
        mo['local']['condition_on_previous_text'] = False
        transcription._faster_whisper_segments(
            transcription.np.zeros(16000, dtype='int16'), model, mo, None, False)
        self.assertEqual(transcription.decode_log.take_note()['previous_text_budget_tokens'], 0)


if __name__ == '__main__':
    unittest.main()
