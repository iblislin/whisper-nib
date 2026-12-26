# Copyright 2026 Iblis Lin <iblis@apache.org>
# SPDX-License-Identifier: Apache-2.0
"""
#381: the first count of tokens does not hold the window. `tokenizers` reads its file with Python's lock held
(66 to 160 ms, no other thread runs), and the program read it after the first dictation, on two threads at once: for the
speed on the status page and for the day's counts. whispercpp_tokens.read_merges reads the same file in Python.

Run:  QT_QPA_PLATFORM=offscreen ~/venv/whisper-nib-314/bin/python -m unittest tests.test_token_count_stall
"""
import os
import sys
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import sandboxed  # noqa: E402,F401
import glob
import json
import random
import subprocess
import tempfile
import textwrap
import threading
import types
import unittest
from unittest import mock

REPO = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(REPO, 'src'))

from whisperwriter import daily_stats, prompt_budget, transcription_timing, whispercpp_tokens  # noqa: E402

BUNDLED = os.path.join(REPO, 'assets', 'whisper-tokenizer.json')


def texts():
    """Lines of our own documents, and characters of many scripts in no order."""
    found = []
    for path in sorted(glob.glob(os.path.join(REPO, 'docs', '*.md')))[:12]:
        with open(path, encoding='utf-8') as f:
            # (a special token written out, `<|zh|>`, is one token for `tokenizers`; nobody dictates it)
            found += [line for line in f.read().split('\n') if line.strip() and '<|' not in line][:300]
    rng = random.Random(381)
    pool = [chr(c) for low, high in ((32, 127), (0x4e00, 0x4f00), (0x3040, 0x30ff), (0x300, 0x320), (0x1f600, 0x1f640),
                                     (0xac00, 0xac40), (0x600, 0x640), (0xe0, 0x17f)) for c in range(low, high)]
    return found + [''.join(rng.choices([*pool, ' ', '\t', '\u3000'], k=rng.randint(1, 40))) for _ in range(3000)]


class TheSameCount(unittest.TestCase):
    def check(self, path):
        from tokenizers import Tokenizer
        theirs, ours = Tokenizer.from_file(path), prompt_budget.load_tokenizer(path)
        self.assertIsInstance(ours, prompt_budget.FileTokenizer)
        every = texts()
        self.assertGreater(len(every), 4000)
        self.assertEqual([text for text in every if ours.count(' ' + text)
                          != len(theirs.encode(' ' + text, add_special_tokens=False).ids)], [])

    def test_as_the_tokenizers_package(self):
        self.check(BUNDLED)

    def test_as_the_package_with_a_merge_that_is_missing(self):
        """The files of faster-whisper's own models lack the first: ' the' is made of ' t', which is never made."""
        self.check(self.rewritten(lambda data: data['model']['merges'].pop(0)))

    def rewritten(self, change, **layout):
        with open(BUNDLED, encoding='utf-8') as f:
            data = json.load(f)
        change(data)
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        path = os.path.join(folder.name, 'tokenizer.json')
        with open(path, 'w', encoding='utf-8') as f:
            json.dump(data, f, **layout)
        return path

    def test_each_way_to_write_the_file(self):
        def pairs(data):
            data['model']['merges'] = [merge.split(' ') for merge in data['model']['merges']]
        wanted = prompt_budget.load_tokenizer(BUNDLED)
        for change in (lambda data: None, pairs):
            for layout in ({}, {'separators': (',', ':')}, {'indent': 2, 'ensure_ascii': False}):
                ours = prompt_budget.load_tokenizer(self.rewritten(change, **layout))
                for text in ('他說 "hello\\world" 了', 'Claude Code, glab snippet, MCP', '資料庫'):
                    self.assertEqual(ours.count(text), wanted.count(text), (layout, text))

    def test_a_file_of_another_kind_goes_to_the_package(self):
        def normalizes(data):
            data['normalizer'] = {'type': 'Lowercase'}
        for change in (normalizes, lambda data: data.update(pre_tokenizer={'type': 'Whitespace'}),
                       lambda data: data['model'].update(merges=data['model']['merges'][:5])):
            path = self.rewritten(change)
            with self.assertRaises(ValueError):
                whispercpp_tokens.read_merges(path)
            self.assertGreater(prompt_budget.count_tokens('ABC', prompt_budget.load_tokenizer(path)), 0)


class OnceAndWithoutThePackage(unittest.TestCase):
    def setUp(self):
        prompt_budget.forget_tokenizers()
        self.addCleanup(prompt_budget.forget_tokenizers)

    def test_two_threads_that_ask_at_once_read_the_file_once(self):
        """The speed and the day's counts, after the first dictation."""
        begun, go = threading.Event(), threading.Event()
        real, reads = whispercpp_tokens.read_merges, []

        def slow(path):
            reads.append(path)
            begun.set()
            go.wait(20)
            return real(path)
        found = []
        with mock.patch.object(whispercpp_tokens, 'read_merges', slow):
            threads = [threading.Thread(target=lambda: found.append(prompt_budget.load_tokenizer(BUNDLED)))
                       for _ in range(2)]
            for thread in threads:
                thread.start()
            self.assertTrue(begun.wait(20))
            go.set()
            for thread in threads:
                thread.join(20)
        self.assertEqual((len(reads), len(found), found[0] is found[1]), (1, 2, True))

    def test_the_reading_lets_others_have_the_lock(self):
        """Without the pauses a paint of the window took as long as the whole reading, and with 250 of them the
        first paint of the box with the text took ten times as long as alone."""
        with mock.patch.object(whispercpp_tokens.time, 'sleep') as pause:
            whispercpp_tokens.read_merges(BUNDLED)
        self.assertGreater(pause.call_count, 1500)

    def test_the_pauses_have_a_limit_however_long_the_system_makes_them(self):
        """A pause of 0.1 ms lasts 0.15 ms on Linux and 0.6 on Windows (15.6 with its coarse timer)."""
        for lasts, least in ((0.00015, 1900), (0.0006, 700), (0.001, 400), (0.0156, 25), (0.1, 4)):
            with self.subTest(lasts=lasts):
                clock = types.SimpleNamespace(now=0.0, pauses=0)

                def sleep(_seconds, clock=clock, lasts=lasts):
                    clock.now += lasts
                    clock.pauses += 1
                with mock.patch.object(whispercpp_tokens, 'time', types.SimpleNamespace(
                        sleep=sleep, perf_counter=lambda clock=clock: clock.now)):
                    whispercpp_tokens.read_merges(BUNDLED)
                self.assertLessEqual(clock.now, whispercpp_tokens.BREATHS_S + lasts)
                self.assertGreaterEqual(clock.pauses, least, 'and the window still gets its turn')

    def test_one_long_pause_does_not_end_them(self):
        """(the machine was busy for a moment)"""
        clock = types.SimpleNamespace(now=0.0, pauses=0)

        def sleep(_seconds):
            clock.pauses += 1
            clock.now += 0.05 if clock.pauses == 10 else 0.0001
        with mock.patch.object(whispercpp_tokens, 'time', types.SimpleNamespace(
                sleep=sleep, perf_counter=lambda: clock.now)):
            whispercpp_tokens.read_merges(BUNDLED)
        self.assertGreater(clock.pauses, 1700)

    def test_a_dictation_does_not_load_the_package(self):
        """With every engine. The control: the package is there, and loading it is seen."""
        code = textwrap.dedent('''
            import sys
            from whisperwriter import daily_stats, prompt_budget, transcription_timing
            for options in ({'local': {'backend': 'ctranslate2', 'model': 'small'}}, {'local': {'backend': 'whispercpp'}},
                            {'use_api': True}):
                transcription_timing.output_tokens('今天開會', options)
                assert daily_stats.count_text('今天開會', daily_stats.tokenizer_source()())['whisper_tokens'] > 2
            print('tokenizers' in sys.modules)
            import tokenizers
            print('tokenizers' in sys.modules)
        ''')
        done = subprocess.run([sys.executable, '-c', code], capture_output=True, text=True, timeout=120,
                              env=dict(os.environ, PYTHONPATH=os.path.join(REPO, 'src')))
        self.assertEqual((done.returncode, done.stdout.split()), (0, ['False', 'True']), done.stderr)

    def test_the_counts_of_a_dictation(self):
        from tokenizers import Tokenizer
        text, theirs = 'Claude Code, glab snippet, MCP', Tokenizer.from_file(BUNDLED)

        def wanted(text):
            return len(theirs.encode(text, add_special_tokens=False).ids)
        with mock.patch.object(prompt_budget, 'default_cache_dirs', return_value=[]):
            # the day's counts without a space in front, the speed with one, as ever
            self.assertEqual(daily_stats.count_text(f' {text} ', daily_stats.tokenizer_source()())['whisper_tokens'],
                             wanted(text))
            self.assertEqual(transcription_timing.output_tokens(text, {'local': {}}), wanted(' ' + text))
        self.assertNotEqual(wanted(text), wanted(' ' + text), 'the control')


if __name__ == '__main__':
    unittest.main()
