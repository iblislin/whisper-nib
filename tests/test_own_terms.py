# Copyright 2026 Iblis Lin <iblis@apache.org>
# SPDX-License-Identifier: Apache-2.0
"""
#275: the list of candidates reads the personal dictionary (whispernib.own_terms and the engine).
Every word, name and sentence is made up.

Run: python -m unittest tests.test_own_terms
"""
import os
import sys
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import sandboxed  # noqa: E402,F401
import unittest
from unittest import mock

REPO = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(REPO, 'src'))

from whispernib import homophone_candidates as hc  # noqa: E402
from whispernib import dictionary_federation, lexicon as lx, own_terms, personal_dictionary  # noqa: E402
from whispernib.terms import Term, TermSource  # noqa: E402

LINES = """\
問題 问题 [wen4 ti2] /question/
問 问 [wen4] /to ask/
題 题 [ti2] /topic/
提 提 [ti2] /to lift/
聞 闻 [wen2] /to hear/
我 我 [wo3] /I/
林 林 [lin2] /woods/
臨 临 [lin2] /to face/
玲 玲 [ling2] /tinkling/
小 小 [xiao3] /small/
曉 晓 [xiao3] /dawn/
克 克 [ke4] /gram/
勞 劳 [lao2] /to toil/
德 德 [de2] /virtue/
""".splitlines()


class Source(TermSource):
    def __init__(self, *terms, never=()):
        self.now, self.never = tuple(terms), frozenset(never)

    def terms(self):
        return self.now

    def blocked(self):
        return self.never


def term(text, weight=1.0, readings=()):
    return Term(text, weight, readings, 'user')


def lexicon():
    return lx.Lexicon(lx.parse_cedict(LINES))


def suggest(text, start, end, source, learned=None, ranker=hc.PriorRanker):
    return hc.CandidateEngine(lexicon, ranker, learned, own=source).suggest(text, start, end)


def texts(*asked):
    return [s.text for s in suggest(*asked)]


class ANameTheDictionaryDoesNotHave(unittest.TestCase):
    def test_it_is_offered_by_the_sound_of_its_characters(self):
        self.assertNotIn('林曉', texts('我問臨小提', 2, 4, None), 'control')
        row = suggest('我問臨小提', 2, 4, Source(term('林曉')))[-1]
        self.assertEqual((row.start, row.end, row.text, row.rank), (2, 4, '林曉', hc.CLOSE_RANK))
        self.assertEqual((row.sound, row.kind, row.learned), ('taught', 'same', False))

    def test_the_accent_mergers_count(self):
        self.assertEqual(suggest('玲小', 0, 2, Source(term('林曉')))[-1].text, '林曉')

    def test_another_sound_is_not_offered(self):
        self.assertNotIn('林曉', texts('問小', 0, 2, Source(term('林曉'))))

    def test_what_stands_there_already_is_not_offered(self):
        self.assertNotIn('林曉', texts('林曉', 0, 2, Source(term('林曉'))))

    def test_a_long_one(self):
        out = suggest('臨小問題提', 0, 5, Source(term('林曉問題題')))
        self.assertEqual((out[-1].text, out[-1].rank), ('林曉問題題', hc.CLOSE_RANK))

    def test_no_reading_no_offer(self):
        self.assertNotIn('林煒', texts('臨小', 0, 2, Source(term('林煒'))))


class ATermWithLatinLetters(unittest.TestCase):
    def test_only_with_a_reading_that_the_user_typed(self):
        self.assertEqual(suggest('我問克勞德', 2, 5, Source(term('Claude'))), [])
        for reading in ('ke4 lao2 de2', 'ke lao de', 'Ke Lao De'):
            out = suggest('我問克勞德', 2, 5, Source(term('Claude', readings=(reading,))))
            self.assertEqual([(s.text, s.kind) for s in out], [('Claude', 'other')], reading)

    def test_a_model_cannot_push_it_away(self):
        class HatesLatin(hc.Ranker):
            def score(self, texts):
                return [-50.0 * t.isascii() for t in texts]
        source = Source(term('Claude', readings=('ke lao de',)))
        self.assertEqual([(s.text, s.rank) for s in suggest('克勞德', 0, 3, source, ranker=HatesLatin)],
                         [('Claude', hc.CLOSE_RANK)])

    def test_a_reading_that_is_no_pinyin_is_left_out(self):
        for typed in ('', 'ㄎㄜˋ ㄌㄠˊ', 'k l d', 'ke, lao', '克勞德', 'zh4'):
            self.assertIsNone(own_terms.typed_reading(typed), typed)
        self.assertEqual(own_terms.typed_reading('lü4 e2'), lx.Reading(('lv', 'e'), (4, 2)))


class TheWeight(unittest.TestCase):
    """As a part of what the list replaces; a word for all of it is in row 0 and has no score."""

    def score(self, source, learned=None):
        return next(s.score for s in suggest('我問提', 0, 3, source, learned) if s.text == '我問題')

    def test_it_counts_in_nats(self):
        self.assertAlmostEqual(self.score(Source(term('問題', 2.5))) - self.score(None), 2.5, 2)

    def test_the_same_evidence_does_not_count_twice(self):
        class Learned:
            def used(self, word):
                return 7 if word == '問題' else 0

            def bonuses(self, old, now=None):
                return {'問題': 1.0} if old == '問提' else {}

            def only_widened(self, old, new):
                return False

            def replaced(self, span, now=None):
                return {}
        plain, said = self.score(None), 1.0 + hc.PRIOR_USED * 3
        self.assertAlmostEqual(self.score(None, Learned) - plain, said, 2)
        self.assertAlmostEqual(self.score(Source(term('問題', 1.0)), Learned) - plain, said, 2)
        self.assertAlmostEqual(self.score(Source(term('問題', 4.0)), Learned) - plain, 4.0, 2)


class ABlockedWord(unittest.TestCase):
    def test_it_is_never_offered_whatever_its_source(self):
        self.assertIn('問題', [s.text for s in suggest('問提', 0, 2, Source())], 'control')
        out = suggest('問提', 0, 2, Source(never=['問題']))
        self.assertTrue(out, 'the others stay')
        self.assertNotIn('問題', [s.text for s in out], 'neither whole nor by its second character')
        latin = Source(term('Claude', readings=('ke lao de',)), never=['claude'])
        self.assertEqual(suggest('克勞德', 0, 3, latin), [])


class AChange(unittest.TestCase):
    def test_the_next_list_knows_it(self):
        source = Source()
        engine = hc.CandidateEngine(lexicon, own=source)

        def offered():
            return '林曉' in [s.text for s in engine.suggest('臨小', 0, 2)]
        self.assertFalse(offered())
        source.now = (term('林曉'),)
        self.assertTrue(offered())
        source.never = frozenset(['林曉'])       # the terms are the same object
        self.assertFalse(offered())

    def test_the_index_is_made_once_for_the_same_terms(self):
        engine = hc.CandidateEngine(lexicon, own=Source(term('林曉')))
        with mock.patch.object(dictionary_federation, 'OwnTerms', wraps=own_terms.OwnTerms) as made:
            engine.warm()
            self.assertEqual(made.call_count, 1, 'warm makes it')
            engine.suggest('臨小', 0, 2)
            engine.suggest('問提', 0, 0)
        self.assertEqual(made.call_count, 1)

    def test_the_app_reads_the_one_personal_dictionary(self):
        self.assertIs(hc.default_engine()._federation.sources[1].source, personal_dictionary.default_dictionary())


if __name__ == '__main__':
    unittest.main()
