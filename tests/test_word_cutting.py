# Copyright 2026 Iblis Lin <iblis@apache.org>
# SPDX-License-Identifier: Apache-2.0
"""
#275: cutting a text into dictionary words (whisperwriter.word_cutting), and what a double click selects
in a correct text (#242; the maintainer, 2026-12-23: as a browser).

Every sentence is synthetic; the dictionary is the one of tests/test_homophone_candidates.py.

Run: python -m unittest tests.test_word_cutting
"""
import os
import sys
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import sandboxed  # noqa: E402,F401
import random
import subprocess
import unittest
from unittest import mock

REPO = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(REPO, 'src'))

from whisperwriter import lexicon as lx  # noqa: E402
from whisperwriter import word_cutting as wc  # noqa: E402
from test_homophone_candidates import words_lexicon  # noqa: E402


class Words(unittest.TestCase):
    def word(self, text, position):
        span = wc.dictionary_word(words_lexicon(), text, position)
        return span and text[span[0]:span[1]]

    def test_the_sentence_is_cut_into_words_not_the_longest_first(self):
        text = '研究生命起源'      # the longest first: 研究生, 命, 起源
        self.assertEqual(wc.segment(words_lexicon(), text), [2, 2, 2])
        self.assertEqual([self.word(text, i) for i in range(6)],
                         ['研究'] * 2 + ['生命'] * 2 + ['起源'] * 2)

    def test_of_two_cuts_the_one_with_more_dictionary_lines(self):
        lines = ['甲乙 甲乙 [jia3 yi3] /made up/', '乙丙 乙丙 [yi3 bing3] /made up/']
        for more, expected in ((lines[0], [2, 1]), (lines[1], [1, 2])):
            lexicon = lx.Lexicon(lx.parse_cedict(lines + [more]))
            self.assertEqual(wc.segment(lexicon, '甲乙丙'), expected)

    def test_a_number_or_a_pronoun_joins_its_measure_word(self):
        for text in ('兩個', '這次', '每天', '一位'):
            self.assertEqual(self.word('我' + text + '好', 1), text)
        for text in ('他的', '也是', '這好', '個兩'):
            self.assertEqual(self.word(text, 0), text[0])

    def test_a_character_alone_only_when_no_word_holds_it(self):
        self.assertEqual(self.word('我研究', 0), '我')
        self.assertEqual(self.word('我研究', 1), '研究')
        self.assertEqual(self.word('龘', 0), '龘', 'not in the dictionary at all')

    def test_a_word_ends_at_a_mark_a_space_and_a_latin_word(self):
        self.assertEqual(self.word('研，究', 0), '研')
        self.assertEqual(self.word('研究cloud', 4), 'cloud')
        self.assertEqual(self.word('Qt研究', 2), '研究')
        self.assertIsNone(self.word('， ', 1))

    def test_past_the_last_character_it_is_the_word_before(self):
        self.assertEqual(self.word('我研究', 3), '研究')

    def test_without_a_dictionary_it_is_the_character(self):
        self.assertEqual(wc.dictionary_word(None, '我研究', 1), (1, 2))
        self.assertEqual(wc.dictionary_word(None, 'use cloud', 5), (4, 9))

    def test_a_long_text_is_not_cut_as_a_whole(self):
        seen = []
        with mock.patch.object(wc, 'segment', lambda lexicon, text: seen.append(text) or [
                1] * len(text)):
            self.assertEqual(self.word('好' * 5000, 2500), '好')
        self.assertLessEqual(len(seen[0]), 2 * wc.CONTEXT_REACH + 1)


class TheCompactDictionary(unittest.TestCase):
    def setUp(self):
        self.reference = words_lexicon()
        self.compact = lx.CompactLexicon(lx.pack(self.reference, {'name': 'made up'}))

    def test_it_cuts_every_text_in_the_same_way(self):
        draw = random.Random(275)
        pieces = sorted({c for w in self.reference.readings for c in w}) + list('兩個這龘') \
            + [w for w in self.reference.readings if len(w) > 1]
        cuts = set()
        for _ in range(500):
            text = ''.join(draw.choices(pieces, k=draw.randint(0, 20)))
            cut = wc.segment(self.reference, text)
            self.assertEqual(wc.segment(self.compact, text), cut, text)
            self.assertEqual(sum(cut), len(text))
            cuts.update(cut)
        self.assertEqual(cuts, {1, 2, 3}, 'words of every length of this dictionary were found')

    def test_the_readings_are_not_loaded(self):
        with mock.patch.object(lx, '_Sounds', side_effect=AssertionError('the readings')):
            self.assertEqual(wc.dictionary_word(self.compact, '我研究生命', 2), (1, 3))
            with self.assertRaises(AssertionError):
                self.compact.readings_of('研究')      # control: this is what the patch would catch


class TheModule(unittest.TestCase):
    def test_it_brings_in_nothing_else_of_the_program(self):
        code = ("import sys; sys.path.insert(0, sys.argv[1]); import whisperwriter; "
                "before = set(sys.modules); import whisperwriter.word_cutting; "
                "print(sorted(m for m in set(sys.modules) - before if m.startswith('whisperwriter')))")
        done = subprocess.run([sys.executable, '-c', code, os.path.join(REPO, 'src')],
                              capture_output=True, text=True, check=True)
        self.assertEqual(done.stdout.strip(), "['whisperwriter.word_cutting']")


if __name__ == '__main__':
    unittest.main()
