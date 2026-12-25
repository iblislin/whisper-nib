# Copyright 2026 Iblis Lin <iblis@apache.org>
# SPDX-License-Identifier: Apache-2.0
"""
src/whisperwriter/transcription_timing.py (0.2.1 #8): the decode time per STARTED 30 s window, not time divided
by the recording's length.

Run: ~/venv/whisper-nib-314/bin/python -m unittest tests.test_transcription_timing
"""
import os
import sys
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import sandboxed  # noqa: E402,F401
import math
import os
import sys
import threading
import unittest
from types import SimpleNamespace
from unittest import mock

REPO = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(REPO, 'src'))

from whisperwriter import api_timing as at  # noqa: E402
from whisperwriter import prompt_budget  # noqa: E402
from whisperwriter import transcription_timing as tt  # noqa: E402
from whisperwriter import whispercpp_tokens  # noqa: E402


class WindowCount(unittest.TestCase):
    def test_a_short_recording_still_starts_one_window(self):
        for seconds in (0.0, 0.1, 2.0, 5.0, 29.9, 30.0):
            self.assertEqual(tt.window_count(seconds), 1, seconds)

    def test_just_over_30_seconds_starts_a_second_window(self):
        self.assertEqual(tt.window_count(30.01), 2)
        self.assertEqual(tt.window_count(60.0), 2)
        self.assertEqual(tt.window_count(60.5), 3)
        self.assertEqual(tt.window_count(95), 4)

    def test_a_length_that_is_not_a_number_is_unknown_not_a_window(self):
        for bad in (None, '5', -1.0, math.nan, math.inf, True):
            self.assertIsNone(tt.window_count(bad), repr(bad))


class PerWindow(unittest.TestCase):
    def test_a_five_second_clip_is_one_window_so_the_time_is_the_figure(self):
        self.assertEqual(tt.per_window(1.8, 5.0), 1.8)

    def test_a_long_recording_is_divided_by_its_windows_not_by_its_seconds(self):
        self.assertAlmostEqual(tt.per_window(6.0, 61.0), 2.0)         # 3 windows
        self.assertNotAlmostEqual(tt.per_window(6.0, 61.0), 6.0 / 61.0)

    def test_the_figure_does_not_depend_on_the_clip_length_inside_one_window(self):
        self.assertEqual(tt.per_window(1.8, 2.0), tt.per_window(1.8, 28.0))

    def test_unknown_inputs_give_none(self):
        self.assertIsNone(tt.per_window(None, 5.0))
        self.assertIsNone(tt.per_window(1.8, None))
        self.assertIsNone(tt.per_window(-1.0, 5.0))
        self.assertIsNone(tt.per_window(math.nan, 5.0))


class TokenRate(unittest.TestCase):
    """#26: the output tokens per second of processing time."""

    def test_tokens_over_seconds(self):
        self.assertAlmostEqual(tt.token_rate(84, 2.0), 42.0)

    def test_unknown_or_unusable_inputs_give_none(self):
        for tokens, seconds in ((None, 2.0), (84, None), (84, 0.0), (84, -1.0), (84, math.nan),
                                (True, 2.0), (-1, 2.0)):
            self.assertIsNone(tt.token_rate(tokens, seconds), (tokens, seconds))

    def test_no_output_is_a_rate_of_zero(self):
        self.assertEqual(tt.token_rate(0, 2.0), 0.0)


class FakeTokenizer:
    def __init__(self):
        self.seen = []

    def encode(self, text, add_special_tokens=True):
        self.seen.append((text, add_special_tokens))
        return SimpleNamespace(ids=list(range(len(text.split()))))


class OutputTokens(unittest.TestCase):
    """#26: the output is counted with the tokenizer the app counts its prompts with, chosen
    by the active engine; no tokenizer for the active model means no count."""

    def test_faster_whisper_counts_with_the_prompt_budget_tokenizer_of_the_model(self):
        tokenizer = FakeTokenizer()
        with mock.patch.object(prompt_budget, 'tokenizer_for', return_value=tokenizer) as found:
            count = tt.output_tokens('  hello big world ', {
                'use_api': False,
                'local': {'backend': 'ctranslate2', 'model': 'large-v3',
                          'model_path': '/models/x/model.bin'}})
        self.assertEqual(count, 3)
        found.assert_called_once_with('/models/x', 'large-v3')
        self.assertEqual(tokenizer.seen, [(' hello big world', False)])

    def test_whisper_cpp_counts_with_the_vocabulary_of_its_model_file(self):
        vocabulary = object()
        with mock.patch.object(whispercpp_tokens, 'vocabulary_for', return_value=vocabulary) as v, \
                mock.patch.object(whispercpp_tokens, 'count_tokens', return_value=7) as count, \
                mock.patch.object(prompt_budget, 'tokenizer_for') as hf:
            result = tt.output_tokens('你好 world', {
                'use_api': False, 'local': {'backend': 'whispercpp'},
                'whispercpp': {'model_path': '/models/ggml-large-v3.bin'}})
        self.assertEqual(result, 7)
        v.assert_called_once_with('/models/ggml-large-v3.bin', gently=True)
        count.assert_called_once_with(vocabulary, ' 你好 world')
        hf.assert_not_called()

    def test_an_unreadable_whisper_cpp_model_gives_no_count(self):
        with mock.patch.object(whispercpp_tokens, 'vocabulary_for', return_value=None):
            self.assertIsNone(tt.output_tokens('text', {
                'local': {'backend': 'whispercpp'}, 'whispercpp': {'model_path': '/x.bin'}}))

    def test_no_tokenizer_on_this_machine_gives_no_count(self):
        unavailable = prompt_budget.TokenizerUnavailable(prompt_budget.REASON_NO_FILE)
        with mock.patch.object(prompt_budget, 'tokenizer_for', side_effect=unavailable):
            self.assertIsNone(tt.output_tokens('text', {'local': {'model': 'small'}}))

    def test_the_api_model_is_unknown_so_nothing_is_counted(self):
        with mock.patch.object(prompt_budget, 'tokenizer_for') as hf, \
                mock.patch.object(whispercpp_tokens, 'vocabulary_for') as v:
            self.assertIsNone(tt.output_tokens('text', {'use_api': True,
                                                        'local': {'model': 'small'}}))
        hf.assert_not_called()
        v.assert_not_called()

    def test_empty_output_is_zero_tokens(self):
        with mock.patch.object(prompt_budget, 'tokenizer_for', return_value=FakeTokenizer()):
            self.assertEqual(tt.output_tokens('  ', {'local': {'model': 'small'}}), 0)

    def test_a_tokenizer_that_fails_gives_no_count_not_an_error(self):
        broken = mock.Mock()
        broken.encode.side_effect = RuntimeError('boom')
        with mock.patch.object(prompt_budget, 'tokenizer_for', return_value=broken):
            self.assertIsNone(tt.output_tokens('text', {'local': {'model': 'small'}}))


class ReportAsync(unittest.TestCase):
    """#26: the timing of one transcription is handed on from a worker of its own, so counting
    the tokens never delays the dictation nor runs on the GUI thread."""

    def test_the_timing_is_emitted_with_the_token_count(self):
        got = []
        with mock.patch.object(tt, 'output_tokens', return_value=12) as count:
            tt.report_async(got.append, 1.5, 7.5, 'text', {'local': {}})
            tt.wait()
        count.assert_called_once_with('text', {'local': {}})
        self.assertEqual(got, [{'seconds': 1.5, 'audio_s': 7.5, 'tokens': 12}])

    def test_an_api_timing_rides_along_as_plain_data(self):
        # #47: the network / queue / decode split of an API take, for the status page
        got = []
        api = at.split(2.0, {'queue': 0.5, 'decode': 1.0}, trace_id='ab' * 16)
        with mock.patch.object(tt, 'output_tokens', return_value=None):
            tt.report_async(got.append, 2.0, 7.5, 'text', {'use_api': True}, api=api)
            tt.wait()
        self.assertEqual(got, [{'seconds': 2.0, 'audio_s': 7.5, 'tokens': None,
                                'api': api.as_dict()}])

    def test_no_api_timing_adds_no_key(self):
        got = []
        with mock.patch.object(tt, 'output_tokens', return_value=1):
            tt.report_async(got.append, 2.0, 7.5, 'text', {}, api=None)
            tt.wait()
        self.assertNotIn('api', got[0])

    def test_the_count_runs_on_another_thread(self):
        threads = []

        def count(text, options):
            threads.append(threading.current_thread())
            return 1
        with mock.patch.object(tt, 'output_tokens', count):
            tt.report_async(lambda timing: None, 1.0, 1.0, 'text', {})
            tt.wait()
        self.assertEqual(len(threads), 1)
        self.assertIsNot(threads[0], threading.current_thread())

    def test_a_failing_count_still_reports_the_times(self):
        got = []
        with mock.patch.object(tt, 'output_tokens', side_effect=RuntimeError('boom')):
            tt.report_async(got.append, 2.0, None, 'text', {})
            tt.wait()
        self.assertEqual(got, [{'seconds': 2.0, 'audio_s': None, 'tokens': None}])

    def test_a_receiver_that_is_gone_is_not_an_error(self):
        def gone(timing):
            raise RuntimeError('Internal C++ object already deleted.')
        with mock.patch.object(tt, 'output_tokens', return_value=1):
            tt.report_async(gone, 1.0, 1.0, 'text', {})
            tt.wait()       # nothing raised on the worker reaches here, and nothing hangs


if __name__ == '__main__':
    unittest.main()
