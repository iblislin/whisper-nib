# Copyright 2026 Iblis Lin <iblis@apache.org>
# SPDX-License-Identifier: Apache-2.0
"""
daily_stats (#16): the per-day dictation counters behind the activity heatmap.

Temp dirs only: never the real daily-stats file or the real dictation-stats.tsv.

Run:  QT_QPA_PLATFORM=offscreen ~/venv/whisper-nib-314/bin/python -m unittest tests.test_daily_stats
"""
import os
import sys
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import sandboxed  # noqa: E402,F401
import datetime
import importlib.util
import json
import os
import sys
import tempfile
import unittest
from unittest import mock

REPO = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(REPO, 'src'))

from whisperwriter import app_paths  # noqa: E402
from whisperwriter import daily_stats  # noqa: E402

DAY = datetime.date(2026, 12, 7)
NEXT_DAY = datetime.date(2026, 12, 8)

SAMPLES = [
    '今天天氣很好',
    'Hello world, this is a test.',
    '混合 mixed 中英文 text 123 與 punctuation，對吧？',
    '  前後有空白  ',
    '',
    'abc def\nghi 漢字',
]


class FakeEncoding:
    def __init__(self, ids):
        self.ids = ids


class FakeTokenizer:
    """One token per character: deterministic, and the same object for both implementations."""

    def encode(self, text, add_special_tokens=True):
        assert add_special_tokens is False
        return FakeEncoding(list(range(len(text))))


def load_tool():
    """tools/dictation_stats.py as a module. It imports `tokenizers` at the top, so a stub is
    put in when the package is missing (the counting under test never uses it)."""
    path = os.path.join(REPO, 'tools', 'dictation_stats.py')
    spec = importlib.util.spec_from_file_location('dictation_stats_under_test', path)
    module = importlib.util.module_from_spec(spec)
    with mock.patch.dict(sys.modules, {'tokenizers': mock.MagicMock()}):
        spec.loader.exec_module(module)
    return module


def write_tsv(path, rows):
    with open(path, 'w', encoding='utf-8', newline='') as f:
        f.write('date\tutterances\than_chars\tlatin_words\ttotal_chars\twhisper_tokens\n')
        for day, counts in rows.items():
            f.write('\t'.join([day] + [str(counts[k]) for k in daily_stats.COUNTERS]) + '\n')


def row(utterances=0, han=0, latin=0, total=0, tokens=0):
    return {'utterances': utterances, 'han_chars': han, 'latin_words': latin,
            'total_chars': total, 'whisper_tokens': tokens}


class Temp(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.dir = tmp.name
        self.path = os.path.join(self.dir, 'sub', 'daily-stats.json')
        self.tsv = os.path.join(self.dir, 'dictation-stats.tsv')

    def stats(self, legacy=None, today=lambda: DAY):
        stats = daily_stats.DailyStats(self.path, legacy, today)
        self.addCleanup(stats.close)
        return stats


class CountingRules(unittest.TestCase):
    def test_counts_equal_the_tool_s_on_sample_strings(self):
        tool = load_tool()
        tokenizer = FakeTokenizer()
        for text in SAMPLES:
            if not text.strip():
                continue        # an empty dictation is not recorded at all (see below)
            lines = [f'2026-12-07T10:00:00+08:00 host whisperwriter[1]: {tool.MARKER}{text}']
            expected = tool.tally(lines, tokenizer)['2026-12-07']
            got = daily_stats.count_text(text, tokenizer)
            self.assertEqual(got, expected, repr(text))

    def test_the_patterns_are_the_tool_s(self):
        tool = load_tool()
        # same set of matching characters over the whole BMP (the sources spell the ranges
        # differently: escapes here, literal characters there)
        every = ''.join(chr(c) for c in range(0x10000) if not 0xD800 <= c <= 0xDFFF)
        self.assertEqual(daily_stats.HAN.findall(every), tool.HAN.findall(every))
        self.assertGreater(len(daily_stats.HAN.findall(every)), 20000)
        self.assertEqual(daily_stats.LATIN_WORD.pattern, tool.LATIN_WORD.pattern)
        self.assertEqual(daily_stats.COUNTERS, tuple(tool.FIELDS[1:]))

    def test_the_sums_of_a_day_equal_the_tool_s_tally_of_several_lines(self):
        tool = load_tool()
        tokenizer = FakeTokenizer()
        texts = [t for t in SAMPLES if t.strip()]
        lines = [f'2026-12-07T10:00:0{n}+08:00 h s: {tool.MARKER}{t}' for n, t in enumerate(texts)]
        expected = tool.tally(lines, tokenizer)['2026-12-07']
        total = row()
        for text in texts:
            for key, value in daily_stats.count_text(text, tokenizer).items():
                total[key] += value
        self.assertEqual(total, expected)

    def test_no_tokenizer_counts_zero_tokens_not_an_error(self):
        counts = daily_stats.count_text('你好 world')
        self.assertEqual(counts['whisper_tokens'], 0)
        self.assertEqual(counts['han_chars'], 2)
        self.assertEqual(counts['latin_words'], 1)

    def test_a_tokenizer_that_fails_counts_zero_tokens(self):
        broken = mock.Mock()
        broken.encode.side_effect = RuntimeError('boom')
        self.assertEqual(daily_stats.count_text('你好', broken)['whisper_tokens'], 0)

    def test_tokens_have_no_leading_space_unlike_the_prompt_counter(self):
        seen = []

        class Spy:
            def encode(self, text, add_special_tokens=True):
                seen.append(text)
                return FakeEncoding([1])
        daily_stats.count_text('  hello ', Spy())
        self.assertEqual(seen, ['hello'])


class Recording(Temp):
    def test_one_dictation_increments_today_once(self):
        stats = self.stats()
        stats.record('你好 world', FakeTokenizer())
        self.assertEqual(stats.snapshot(), {'2026-12-07': row(1, 2, 1, 8, 8)})

    def test_two_dictations_add_up_and_a_new_day_is_a_new_row(self):
        stats = self.stats()
        stats.record('你好', None)
        stats.record('再見', None)
        stats.record('Hello', None, day=NEXT_DAY)
        snapshot = stats.snapshot()
        self.assertEqual(snapshot['2026-12-07'], row(2, 4, 0, 4, 0))
        self.assertEqual(snapshot['2026-12-08'], row(1, 0, 1, 5, 0))

    def test_empty_or_blank_text_is_not_a_dictation(self):
        stats = self.stats()
        stats.record('', None)
        stats.record('   \n', None)
        stats.record(None, None)
        self.assertEqual(stats.snapshot(), {})
        self.assertFalse(os.path.exists(self.path))

    def test_it_survives_a_restart(self):
        self.stats().record('你好', None)
        again = self.stats()
        self.assertEqual(again.snapshot(), {'2026-12-07': row(1, 2, 0, 2, 0)})
        again.record('你好', None)
        self.assertEqual(self.stats().snapshot()['2026-12-07']['utterances'], 2)

    def test_the_file_holds_counts_never_text(self):
        self.stats().record('私密的句子 secret sentence', None)
        with open(self.path, encoding='utf-8') as f:
            content = f.read()
        self.assertNotIn('私密', content)
        self.assertNotIn('secret', content)
        self.assertEqual(set(json.loads(content)['days']['2026-12-07']), set(daily_stats.COUNTERS))

    def test_the_async_path_counts_on_a_worker_with_the_tokenizer_source(self):
        stats = self.stats()
        stats.record_async('你好', lambda: FakeTokenizer())
        stats.record_async('再見', lambda: (_ for _ in ()).throw(RuntimeError('no tokenizer')))
        stats.wait()
        counts = stats.snapshot()['2026-12-07']
        self.assertEqual(counts['utterances'], 2)
        self.assertEqual(counts['whisper_tokens'], 2)       # the second one had no tokenizer: 0

    def test_the_async_path_uses_the_day_of_the_call(self):
        days = iter([DAY, NEXT_DAY])
        stats = self.stats(today=lambda: next(days))
        stats.record_async('你好', None)
        stats.wait()
        self.assertEqual(list(stats.snapshot()), ['2026-12-07'])

    def test_a_file_that_cannot_be_read_is_set_aside_and_counting_goes_on(self):
        os.makedirs(os.path.dirname(self.path))
        with open(self.path, 'w', encoding='utf-8') as f:
            f.write('{not json')
        stats = self.stats()
        stats.record('你好', None)
        self.assertEqual(stats.snapshot()['2026-12-07']['utterances'], 1)
        with open(self.path + '.unreadable', encoding='utf-8') as f:
            self.assertEqual(f.read(), '{not json')

    def test_a_write_failure_never_breaks_a_dictation(self):
        stats = self.stats()
        with mock.patch('whisperwriter.daily_stats.os.replace', side_effect=OSError('read-only')):
            stats.record('你好', None)
        self.assertEqual(stats.snapshot()['2026-12-07']['utterances'], 1)

    def test_the_path_is_in_the_user_data_dir_not_the_recordings_folder(self):
        path = app_paths.daily_stats_path({'APPDATA': '/appdata'})
        # a machine without the old folder gets the new name (#44 step 3)
        self.assertEqual(path, os.path.join('/appdata', 'WhisperNib', 'daily-stats.json'))
        self.assertNotIn(app_paths.RECORDINGS_DIR_NAME, path)


class TsvImport(Temp):
    def test_the_tsv_is_merged_on_first_use(self):
        write_tsv(self.tsv, {'2026-12-01': row(5, 50, 5, 70, 60)})
        stats = self.stats(self.tsv)
        self.assertEqual(stats.snapshot(), {'2026-12-01': row(5, 50, 5, 70, 60)})

    def test_an_overlapping_day_takes_the_larger_of_each_counter_not_the_sum(self):
        # the app counted first (no TSV yet); the TSV shows up later and overlaps today
        self.stats(self.tsv).record('你好', FakeTokenizer())     # 1 utterance, 2 han, 2 chars, 2 tokens
        write_tsv(self.tsv, {'2026-12-07': row(5, 1, 0, 10, 1)})
        merged = self.stats(self.tsv).snapshot()['2026-12-07']
        # utterances 1 vs 5 -> 5; han 2 vs 1 -> 2; chars 2 vs 10 -> 10; tokens 2 vs 1 -> 2
        self.assertEqual(merged, row(5, 2, 0, 10, 2))

    def test_a_dictation_after_the_import_is_added_on_top(self):
        write_tsv(self.tsv, {'2026-12-07': row(5, 10, 0, 10, 100)})
        stats = self.stats(self.tsv)
        stats.record('你好', None)
        self.assertEqual(self.stats(self.tsv).snapshot()['2026-12-07'], row(6, 12, 0, 12, 100))

    def test_the_import_runs_once(self):
        write_tsv(self.tsv, {'2026-12-01': row(5, 50, 5, 70, 60)})
        self.stats(self.tsv).snapshot()
        # the TSV grows (the daily timer): a second start must not merge it again
        write_tsv(self.tsv, {'2026-12-01': row(9, 90, 9, 90, 90), '2026-12-02': row(1, 1, 1, 1, 1)})
        again = self.stats(self.tsv).snapshot()
        self.assertEqual(again, {'2026-12-01': row(5, 50, 5, 70, 60)})
        with open(self.path, encoding='utf-8') as f:
            self.assertTrue(json.load(f)['imported_tsv'])

    def test_a_restart_with_the_same_tsv_does_not_double_count(self):
        write_tsv(self.tsv, {'2026-12-01': row(5, 50, 5, 70, 60)})
        for _ in range(3):
            self.assertEqual(self.stats(self.tsv).snapshot()['2026-12-01'], row(5, 50, 5, 70, 60))

    def test_a_missing_tsv_is_not_marked_as_imported(self):
        stats = self.stats(self.tsv)
        self.assertEqual(stats.snapshot(), {})
        write_tsv(self.tsv, {'2026-12-01': row(1, 1, 1, 1, 1)})
        self.assertEqual(self.stats(self.tsv).snapshot(), {'2026-12-01': row(1, 1, 1, 1, 1)})

    def test_bad_tsv_rows_are_skipped(self):
        with open(self.tsv, 'w', encoding='utf-8') as f:
            f.write('date\tutterances\than_chars\tlatin_words\ttotal_chars\twhisper_tokens\n'
                    '2026-12-01\t1\t2\t3\t4\t5\n'
                    'not-a-date\t1\t2\t3\t4\t5\n'
                    '2026-12-02\tx\t2\t3\t4\t5\n'
                    '2026-12-03\t-1\t2\t3\t4\t5\n')
        self.assertEqual(self.stats(self.tsv).snapshot(), {'2026-12-01': row(1, 2, 3, 4, 5)})

    def test_the_tsv_is_never_written(self):
        write_tsv(self.tsv, {'2026-12-01': row(5, 50, 5, 70, 60)})
        with open(self.tsv, 'rb') as f:
            before = f.read()
        stats = self.stats(self.tsv)
        stats.record('你好', None)
        with open(self.tsv, 'rb') as f:
            self.assertEqual(f.read(), before)

    def test_only_linux_has_a_legacy_tsv(self):
        self.assertIsNone(daily_stats.legacy_tsv_path({}, platform='win32'))
        self.assertTrue(daily_stats.legacy_tsv_path({}, platform='linux').endswith(
            os.path.join('whisperwriter', 'dictation-stats.tsv')))
        self.assertEqual(daily_stats.legacy_tsv_path({'WHISPER_STATS_TSV': '/x.tsv'}, 'linux'), '/x.tsv')


if __name__ == '__main__':
    unittest.main()
