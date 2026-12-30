# Copyright 2026 Iblis Lin <iblis@apache.org>
# SPDX-License-Identifier: Apache-2.0
"""
#440, #439: row 0 of the candidate list is the best word of the person (the personal dictionary, or words taught to an
input method) that has the sound of the text. The further ones: test_dictionary_federation.py (#537).

The dictionary is a handful of lines written for these tests. Every name and sentence is made up.

Run: python -m unittest tests.test_taught_row
"""
import os
import sys
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import sandboxed  # noqa: E402,F401
import itertools
import unittest
from unittest import mock

REPO = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(REPO, 'src'))

from whispernib import homophone_candidates as hc  # noqa: E402
from whispernib import personal_dictionary as pd  # noqa: E402
from whispernib.terms import Term, TermSource  # noqa: E402

CEDICT = """\
木 木 [mu4] /wood/
藍 蓝 [lan2] /blue/
木藍 木蓝 [mu4 lan2] /indigo/
沐 沐 [mu4] /to bathe/
嵐 岚 [lan2] /mist/
攔 拦 [lan2] /to block/
覽 览 [lan3] /to look at/
房 房 [fang2] /house/
坊 坊 [fang1] /workshop/
防 防 [fang2] /to guard/
在 在 [zai4] /at/
見 见 [jian4] /to see/
面 面 [mian4] /face/
見面 见面 [jian4 mian4] /to meet/
林 林 [lin2] /woods/
玲 玲 [ling2] /tinkling/
卡 卡 [ka3] /card/
住 住 [zhu4] /to live/
出 出 [chu1] /to go out/
初 初 [chu1] /beginning/
卡住 卡住 [ka3 zhu4] /to jam/
"""
SENTENCE = '在木藍房見面'      # 沐嵐坊 was said
WRONG = 1, 4


def lexicon():
    return hc.Lexicon(hc.parse_cedict(CEDICT.splitlines()))


class Source(TermSource):
    def __init__(self, *words, never=()):
        self.now = tuple(w if isinstance(w, Term) else Term(w, 0.0, (), 'user') for w in words)
        self.never = frozenset(never)

    def terms(self):
        return self.now

    def blocked(self):
        return self.never


class Hates(hc.Ranker):
    """Every candidate that holds one of the words is far worse than the text."""
    name = 'hates'

    def __init__(self, *words):
        self.words = words

    def score(self, texts):
        return [-50.0 * any(w in t for w in self.words) for t in texts]


class Likes(hc.Ranker):
    """Everybody's best word is one that holds one of these: with it on row 1, own words have the other places."""
    name = 'likes'

    def __init__(self, *words):
        self.words = words

    def score(self, texts):
        return [20.0 * any(w in t for w in self.words) for t in texts]


def engine(*words, own=None, ranker=None, **more):
    return hc.CandidateEngine(lexicon, lambda: ranker or Hates(), own=own, taught=Source(*words), **more)


def row_of(found):
    """Row 0 of a list when it holds a word of the person, or None."""
    rows = [s for s in found if s.rank == hc.CLOSE_RANK]
    assert len(rows) < 2, rows
    return rows[0] if rows and rows[0].sound == 'taught' else None


def after(suggestion, text=SENTENCE):
    return text[:suggestion.start] + suggestion.text + text[suggestion.end:]


class Selected(unittest.TestCase):
    def test_the_word_stands_behind_the_rows_with_the_key_zero(self):
        found = engine('沐嵐坊').suggest(SENTENCE, *WRONG)
        self.assertEqual((found[-1].text, found[-1].start, found[-1].end), ('沐嵐坊', *WRONG))
        self.assertEqual((found[-1].rank, found[-1].sound, found[-1].kind, found[-1].learned),
                         (hc.CLOSE_RANK, 'taught', 'same', False))

    def test_the_other_rows_are_those_of_the_list_without_it(self):
        for start, end in ((1, 4), (1, 3), (2, 3), (1, 1), (2, 2), (3, 3), (4, 6), (0, 0)):
            with self.subTest(start=start, end=end):
                plain = engine().suggest(SENTENCE, start, end)
                found = engine('沐嵐坊', '沐嵐', '嵐坊').suggest(SENTENCE, start, end)
                others = [s._replace(rank=rank) for rank, s in enumerate(
                    (s for s in found if s.sound != 'taught'), 1)]
                self.assertEqual(others, plain, 'in the same order')
                self.assertEqual(found[:1], plain[:1], 'and the best of them is row 1')

    def test_nothing_taught_no_row(self):
        self.assertIsNone(row_of(engine().suggest(SENTENCE, *WRONG)))
        without = hc.CandidateEngine(lexicon, lambda: Hates())
        self.assertIsNone(row_of(without.suggest(SENTENCE, *WRONG)))

    def test_a_piece_of_the_selection_is_not_enough(self):
        self.assertIsNone(row_of(engine('沐嵐').suggest(SENTENCE, *WRONG)))
        self.assertIsNotNone(row_of(engine('沐嵐').suggest(SENTENCE, 1, 3)), 'control')

    def test_marks_at_the_ends_do_not_count(self):
        text = '在「木藍房」見面'
        row = row_of(engine('沐嵐坊').suggest(text, 1, 6))
        self.assertEqual(after(row, text), '在「沐嵐坊」見面')

    def test_the_mergers_count_and_nothing_wider(self):
        self.assertEqual(row_of(engine('沐玲').suggest('在木林見面', 1, 3)).text, '沐玲')     # ling, lin
        self.assertIsNone(row_of(engine('沐玲').suggest('在木藍見面', 1, 3)))

    def test_it_is_there_when_nothing_else_is(self):
        term = Term('木見', 0.0, ('ka3 zhu4',), 'user')
        self.assertEqual(engine().suggest('卡住', 0, 2), [], 'control')
        self.assertEqual([(s.text, s.rank) for s in engine(term).suggest('卡住', 0, 2)], [('木見', hc.CLOSE_RANK)])


class DoubleClick(unittest.TestCase):
    def test_every_character_of_the_wrong_name_leads_to_the_whole_name(self):
        for at in range(*WRONG):
            found = engine('沐嵐坊').suggest(SENTENCE, at, at)
            self.assertEqual(after(row_of(found)), '在沐嵐坊見面', at)
            self.assertIsNone(row_of(engine().suggest(SENTENCE, at, at)), 'control')

    def test_a_character_beside_it_does_not(self):
        for at in (0, 4, 5):
            self.assertIsNone(row_of(engine('沐嵐坊').suggest(SENTENCE, at, at)), at)

    def test_a_piece_ends_at_a_mark_and_at_a_latin_letter(self):
        for text in ('在木藍，房見面', '在木藍a房見面', '在木藍\n房見面'):
            self.assertIsNone(row_of(engine('沐嵐坊').suggest(text, 1, 1)), text)

    def test_at_the_ends_of_a_text(self):
        for at in (0, 2, 3):        # 3: the caret behind the last character
            self.assertEqual(row_of(engine('沐嵐坊').suggest('木藍房', at, at)).text, '沐嵐坊', at)


class WhichWords(unittest.TestCase):
    def test_two_han_characters_or_more_and_around_a_click_at_most_four(self):
        text = '木藍房木藍房'
        for word, there, clicked in (('沐', False, False), ('沐嵐', True, True), ('沐嵐坊', True, True),
                                     ('沐嵐坊沐', True, True), ('沐嵐坊沐嵐', True, False)):
            self.assertEqual(row_of(engine(word).suggest(text, 0, len(word))) is not None, there, word)
            self.assertEqual(row_of(engine(word).suggest(text, 0, 0)) is not None, clicked, word)

    def test_a_term_with_latin_letters_or_another_length_by_its_reading(self):
        reading = ('mu4 lan2 fang2',)
        for word in ('Mulan', '沐嵐', '沐嵐a'):
            row = row_of(engine(Term(word, 0.0, reading, 'user')).suggest(SENTENCE, *WRONG))
            self.assertEqual(row.text, word)

    def test_a_typed_reading_counts(self):
        # 沐坊坊 said like 木藍房
        term = Term('沐坊坊', 0.0, ('mu4 lan2 fang2',), 'user')
        self.assertEqual(row_of(engine(term).suggest(SENTENCE, *WRONG)).text, '沐坊坊')

    def test_a_word_that_the_dictionary_has_too(self):
        self.assertEqual(row_of(engine('木藍').suggest('沐嵐', 0, 2)).text, '木藍')

    def test_not_where_the_word_stands_already(self):
        self.assertIsNone(row_of(engine('沐嵐坊').suggest('在沐嵐坊見面', 1, 4)))

    def test_also_for_a_piece_that_is_another_word_of_the_person(self):
        # #537: two names with one sound, and the wrong one of them was written
        for other in (engine('沐嵐坊', '沐嵐房'), engine('沐嵐坊', own=Source('沐嵐房')), engine('沐嵐坊')):
            self.assertEqual(row_of(other.suggest('在沐嵐房見面', 1, 4)).text, '沐嵐坊')

    def test_not_a_blocked_word(self):
        self.assertIsNone(row_of(engine('沐嵐坊', own=Source(never=['沐嵐坊'])).suggest(SENTENCE, *WRONG)))

    def test_it_stands_there_once_whatever_the_model_thinks_of_it(self):
        for ranker in (hc.PriorRanker(), Hates('沐嵐坊')):
            found = engine(own=Source('沐嵐坊'), ranker=ranker).suggest(SENTENCE, *WRONG)
            self.assertEqual([s.rank for s in found if s.text == '沐嵐坊'], [hc.CLOSE_RANK])


class Several(unittest.TestCase):
    """The order of the rule: longer, the same sound without the mergers, the same tones, the later used,
    the text."""

    def best(self, text, at, *words):
        """The word in the row, whatever the order in which the words come."""
        rows = {row_of(engine(*some, ranker=Likes('木覽', '木玲')).suggest(text, *at)).text
                for some in itertools.permutations(words)}
        self.assertEqual(len(rows), 1, rows)
        return rows.pop()

    def test_the_longer_one(self):
        self.assertEqual(self.best(SENTENCE, (1, 1), '沐嵐', '沐嵐坊', '沐覽'), '沐嵐坊')

    def test_then_the_same_sound(self):
        self.assertEqual(self.best('在木林見面', (1, 3), '沐玲', '沐林'), '沐林')

    def test_then_the_same_tones(self):
        self.assertEqual(self.best('在木攔見面', (1, 3), '沐覽', '沐嵐'), '沐嵐')

    def test_then_the_later_used(self):
        def used(word, when):
            return Term(word, 0.0, (), 'user', when)
        self.assertEqual(self.best('在木藍見面', (1, 3), used('沐嵐', 5.0), used('沐攔', 9.0)), '沐攔')
        self.assertEqual(self.best('在木藍見面', (1, 3), used('沐嵐', 9.0), used('沐攔', 5.0)), '沐嵐')

    def test_a_word_without_a_time_comes_after_one_with_a_time(self):
        for word, other in (('沐嵐', '沐攔'), ('沐攔', '沐嵐')):
            self.assertEqual(self.best('在木藍見面', (1, 3), Term(word, 0.0, (), 'user', 1.0), other), word)

    def test_without_any_time_the_text_decides_whatever_the_order_of_the_words(self):
        # a file of an input method has no time that means the same as ours
        self.assertEqual(self.best('在木藍見面', (1, 3), '沐嵐', '沐攔'), min('沐嵐', '沐攔'))

    def test_a_word_in_both_sources_has_the_time_that_is_known(self):
        own = Source(Term('沐攔', 0.0, (), 'user', 3.0))
        words = '沐嵐', '沐攔'
        found = engine(*words, own=own, ranker=Hates(*words)).suggest('在木藍見面', 1, 3, limit=1)
        self.assertEqual(row_of(found).text, '沐攔')


class TheOneRowApart(unittest.TestCase):
    """#406 has a row with the same key."""
    CLOSE = {('initial', 'z', 'c'): -1.0}

    def zero(self, *words):
        found = engine(*words, ranker=Likes('卡住'), narrow=self.CLOSE).suggest('卡出', 0, 2)
        self.assertEqual([s.text for s in found if s.rank == 1], ['卡初'], "everybody's best word")
        return [(s.text, s.sound) for s in found if s.rank == hc.CLOSE_RANK]

    def test_the_taught_word_goes_before_the_close_one(self):
        self.assertEqual(self.zero(), [('卡住', 'close')], 'control')
        self.assertEqual(self.zero(Term('卡見', 0.0, ('ka3 chu1',), 'user')), [('卡見', 'taught')])

    def test_a_taught_word_on_row_1_leaves_it_to_the_close_one(self):
        self.assertEqual(self.zero('卡初'), [('卡住', 'close')])


class TheSources(unittest.TestCase):
    def test_a_change_is_known_to_the_next_list(self):
        source = Source()
        made = hc.CandidateEngine(lexicon, lambda: Hates(), taught=source)
        self.assertIsNone(row_of(made.suggest(SENTENCE, *WRONG)))
        source.now = (Term('沐嵐坊', 0.0, (), 'user'),)
        self.assertIsNotNone(row_of(made.suggest(SENTENCE, *WRONG)))

    def test_the_personal_dictionary_says_when_a_word_was_used(self):
        texts = [pd.Text(when, None, '在沐嵐坊見面') for when in (100.0, 300.0)]
        with mock.patch.object(pd, 'correction_texts', return_value=texts):
            made = pd.PersonalDictionary(os.path.join(REPO, 'no-such-file'), lambda: 'no-such-folder',
                                         vocabulary=lambda: ('沐嵐坊', '沐覽'))
            self.assertEqual({t.text: t.used for t in made.terms()}, {'沐嵐坊': 300.0, '沐覽': None})


if __name__ == '__main__':
    unittest.main()
