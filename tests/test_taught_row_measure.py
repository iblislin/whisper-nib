# Copyright 2026 Iblis Lin <iblis@apache.org>
# SPDX-License-Identifier: Apache-2.0
"""
#440: the program that counts how often the row for a word of the person is there needlessly
(tools/taught_row_measure.py). A made-up dictionary and made-up sentences.

Run: python -m unittest tests.test_taught_row_measure
"""
import os
import sys
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import sandboxed  # noqa: E402,F401
import unittest

REPO = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(REPO, 'src'))
sys.path.insert(0, os.path.join(REPO, 'tools'))

from whisperwriter import homophone_candidates as hc  # noqa: E402
import taught_row_measure as trm  # noqa: E402
from test_taught_row import CEDICT, Hates  # noqa: E402

TEXT = '在木藍房見面'


def lexicon():
    return hc.Lexicon(hc.parse_cedict(CEDICT.splitlines()))


def row(text, *runs):
    return {'written': text, 'runs': [{'start': a, 'end': b, 'right': right, 'kind': 'case'} for a, b, right in runs],
            'group': 'g', 'source': 'cv'}


class Inventing(unittest.TestCase):
    def test_the_same_seed_gives_the_same_words_and_none_is_known(self):
        words = trm.invent(lexicon(), 40, 1, not_in='在嵐坊')
        self.assertEqual(words, trm.invent(lexicon(), 40, 1, not_in='在嵐坊'))
        self.assertNotEqual(words, trm.invent(lexicon(), 40, 2, not_in='在嵐坊'))
        self.assertEqual(len({w for w, _ in words}), 40)
        for word, _ in words:
            self.assertTrue(2 <= len(word) <= 4 and word not in lexicon() and word not in '在嵐坊', word)

    def setUp(self):
        # the pools are places in a list of thousands; this dictionary has twenty characters
        real = trm.characters
        trm.characters = lambda known: (real(known) * 250)[:4000]
        self.addCleanup(setattr, trm, 'characters', real)


class WritingItWrong(unittest.TestCase):
    def test_the_same_sound_by_the_order_and_never_the_name_itself(self):
        wrong = trm.written_wrong(lexicon(), Hates('沐', '嵐', '攔', '覽', '防'), '在', '沐嵐坊', '見面')
        self.assertEqual(wrong[:2], '木藍')
        self.assertNotEqual(wrong, '沐嵐坊')

    def test_none_when_nothing_else_has_the_sound(self):
        self.assertIsNone(trm.written_wrong(lexicon(), Hates(), '', '卡住', ''))


class Counting(unittest.TestCase):
    def ask(self, arm, words, *asked):
        engines = [trm.ARMS[arm](lexicon, lambda: Hates(), taught=trm.Words(w)) for w in (words, [])]
        return trm.ask_needless(*engines, asked)

    def test_on_right_text_every_row_is_needless(self):
        right = row(TEXT)
        count = self.ask('plain', ['沐嵐'], (right, None, 1, 1), (right, None, 4, 4))
        self.assertEqual((count['lists'], count['needless'], count['needless of 2'], count['nine rows differ']),
                         (2, 1, 1, 0))

    def test_on_a_wrong_place_only_a_row_that_does_not_help(self):
        wrong = row(TEXT, (1, 4, '沐嵐坊'))
        count = self.ask('plain', ['沐嵐坊'], (wrong, wrong['runs'][0], 1, 1))
        self.assertEqual((count['right'], count['needless']), (1, 0))
        count = self.ask('plain', ['沐嵐'], (wrong, wrong['runs'][0], 1, 1))
        self.assertEqual((count['right'], count['needless']), (0, 1))

    def test_the_second_arm_does_not_cut_a_word(self):
        # 木藍 is a word of the dictionary, so 藍房 begins inside it
        right = row(TEXT)
        for arm, needless in (('plain', 1), ('whole words', 0)):
            self.assertEqual(self.ask(arm, ['嵐坊'], (right, None, 2, 2))['needless'], needless, arm)
        self.assertEqual(self.ask('whole words', ['沐嵐坊'], (right, None, 2, 2))['needless'], 1, 'control')

    def test_a_name_is_found_in_the_row_apart(self):
        one = {'name': '沐嵐坊', 'pool': 'rarer', 'wrong': '木藍房', 'start': 1, 'text': TEXT}
        for words, there in ((['沐嵐坊'], 1.0), ([], 0.0)):
            engine = hc.CandidateEngine(lexicon, lambda: Hates('沐', '嵐', '坊'), taught=trm.Words(words))
            found, _ = trm.ask_names(engine, [one])
            self.assertEqual(found['click']['all'], [there, 3])
            self.assertEqual(found['selected']['rarer'], [there, 1])


class Judging(unittest.TestCase):
    def result(self, **needless):
        counts = {q: {n: {'lists': 1000, 'needless': 0, 'nine rows differ': 0} for n in trm.TAUGHT}
                  for q in trm.LIMITS}
        for key, (taught, name, value) in needless.items():
            counts[key.replace('_', ' ')][taught][name] = value
        names = {way: {'all': [1.0, 9], 'rarer': [1.0, 9]} for way in ('selected', 'click')}
        return {'needless': counts, 'names': names, 'ms': {'median': 20.0, 'median without': 19.0, 'p95': 50.0}}

    def failed(self, result):
        return [what for what, ok in trm.judged(result).items() if not ok]

    def test_the_limits_of_the_rule(self):
        self.assertEqual(self.failed(self.result()), [])
        self.assertEqual(self.failed(self.result(right_click=(100, 'needless', 10))), [], 'at most 1 of 100')
        self.assertEqual(self.failed(self.result(right_click=(100, 'needless', 11))), ['right click, 100 words'])
        self.assertEqual(self.failed(self.result(error_word=(1000, 'needless', 101))), ['error word, 1000 words'])
        self.assertEqual(self.failed(self.result(error_word=(5000, 'needless', 900))), [], 'only shown')
        self.assertEqual(self.failed(self.result(right_word=(5000, 'nine rows differ', 1))),
                         ['A the nine rows are the same'])
        low = self.result()
        low['names']['click']['rarer'][0] = 0.84
        low['ms']['median'] = 24.5
        self.assertEqual(self.failed(low), ['D3 every group, a click', 'E the time'])


if __name__ == '__main__':
    unittest.main()
