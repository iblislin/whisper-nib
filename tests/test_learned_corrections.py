# Copyright 2026 Iblis Lin <iblis@apache.org>
# SPDX-License-Identifier: Apache-2.0
"""
#242: what the user's own corrections add to the candidates (whispernib.learned_corrections):
a replacement made before comes first, and one made once does not stay there for ever.

Every sentence is synthetic.

Run: python -m unittest tests.test_learned_corrections
"""
import os
import sys
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import sandboxed  # noqa: E402,F401
import json
import tempfile
import unittest

REPO = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(REPO, 'src'))
sys.path.insert(0, os.path.join(REPO, 'tests'))

from whispernib import homophone_candidates as hc  # noqa: E402
from whispernib import learned_corrections as lc  # noqa: E402
from whispernib import training_exclusion  # noqa: E402
from test_homophone_candidates import FakeRanker, lexicon  # noqa: E402

TS = '2026-12-01T00:00:00+00:00'
NOW = lc.timestamp(TS)
DAY = 86400.0


def edit(draft, corrected, wav='a.wav', ts=TS, action='edit'):
    return {'wav': wav, 'draft': draft, 'corrected': corrected, 'action': action, 'ts': ts}


class Pairs(unittest.TestCase):
    def test_a_replaced_character_is_also_known_with_its_neighbours(self):
        self.assertEqual(lc.pairs_of('我問提好', '我問題好'),
                         [('提', '題', False), ('問提', '問題', True), ('提好', '題好', True)])

    def test_a_latin_word_is_one_unit(self):
        self.assertEqual(lc.pairs_of('用cloud寫', '用Claude寫'), [('cloud', 'Claude', False)])
        self.assertEqual(lc.pairs_of('用克勞寫', '用Claude寫'), [('克勞', 'Claude', False)])

    def test_a_rewritten_clause_and_an_insertion_are_no_pair(self):
        self.assertEqual(lc.pairs_of('問' * 13, '題' * 13), [])
        self.assertEqual(lc.pairs_of('我好', '我很好'), [])


class Bonuses(unittest.TestCase):
    def bonus(self, rows, now=NOW, old='問提', new='問題'):
        return lc.Learned(rows).bonuses(old, now).get(new, 0.0)

    def test_repeating_a_correction_makes_it_stronger(self):
        once = self.bonus([edit('我問提', '我問題')])
        self.assertGreater(once, 1.0)
        self.assertGreater(self.bonus([edit('我問提', '我問題')] * 3), once)

    def test_time_makes_it_weaker(self):
        rows = [edit('我問提', '我問題')]
        fresh = self.bonus(rows)
        old = self.bonus(rows, NOW + 360 * DAY)
        self.assertLess(old, fresh / 2)
        self.assertGreater(old, 0.0)

    def test_leaving_the_word_as_it_is_makes_it_weaker(self):
        rows = [edit('我問提', '我問題')]
        kept = [edit('他問提', '他問提', action='accept')] * 20
        self.assertLess(self.bonus(rows + kept), self.bonus(rows) / 2)

    def test_another_correction_of_the_same_word_makes_it_weaker(self):
        rows = [edit('我問提', '我問題')]
        other = [edit('我問提', '我文體')] * 3
        learned = lc.Learned(rows + other)
        self.assertLess(self.bonus(rows + other), self.bonus(rows))
        found = learned.bonuses('問提', NOW)
        self.assertGreater(found['文體'], found['問題'])

    def test_an_unknown_word_and_a_row_without_a_time(self):
        self.assertEqual(lc.Learned().bonuses('問提', NOW), {})
        self.assertLess(self.bonus([edit('我問提', '我問題', ts=None)]), 0.01, 'long ago')


class Replaced(unittest.TestCase):
    """What stood in the place of exactly this text after a correction (#537)."""

    def of(self, span, *rows):
        return {new: found.last for new, found in lc.Learned(rows).replaced(span, NOW).items()}

    def test_the_whole_text_and_every_part_that_holds_the_change(self):
        row = edit('我問提好', '我問題好')
        for old, new in (('提', '題'), ('問提', '問題'), ('提好', '題好'), ('我問提好', '我問題好')):
            self.assertEqual(self.of(old, row), {new: NOW}, old)
        for old in ('問', '好', '提不', '問提不', ''):
            self.assertEqual(self.of(old, row), {}, old)

    def test_two_changes_in_one_text(self):
        self.assertEqual(self.of('林家慧', edit('找林家慧談', '找琳家惠談')), {'琳家惠': NOW})

    def test_not_a_piece_of_a_change(self):
        row = edit('用克勞德寫', '用Claude寫')
        self.assertEqual(self.of('克勞德', row), {'Claude': NOW})
        self.assertEqual(self.of('克勞', row), {})

    def test_a_text_that_stands_there_twice(self):
        self.assertEqual(self.of('問提', edit('問提和問提', '問提和問題')), {'問題': NOW})

    def test_more_often_and_later_weigh_more(self):
        old = edit('我問提', '我問題', ts='2026-01-01T00:00:00+00:00')
        new = edit('我問提', '我文體')
        found = lc.Learned([old, new]).replaced('問提', NOW)
        self.assertGreater(found['文體'].weight, found['問題'].weight)
        found = lc.Learned([old, old, old, old, new]).replaced('問提', NOW)
        self.assertGreater(found['問題'].weight, found['文體'].weight)
        self.assertEqual((found['問題'].times, found['文體'].times), (4, 1), 'the number itself, whatever the age')


class InTheList(unittest.TestCase):
    def suggest(self, rows, text, start, end, ranker=None, now=NOW):
        learned = lc.Learned(rows)
        engine = hc.CandidateEngine(lexicon, lambda: ranker or hc.PriorRanker(), lambda: learned)
        return engine.suggest(text, start, end, now=now)

    def zero(self, *asked):
        """(text, learned, sound) of row 0."""
        row = self.suggest(*asked)[-1]
        self.assertEqual(row.rank, hc.CLOSE_RANK)
        return row.text, row.learned, row.sound

    def test_a_correction_made_before_has_row_0(self):
        self.assertEqual(self.suggest([], '好問提', 1, 3)[0].text, '問題', 'control')
        self.assertEqual(self.zero([edit('我問提', '我文體')], '好問提', 1, 3), ('文體', True, 'taught'))

    def test_a_correction_does_not_push_everybodys_best_word_away(self):
        class Sure(FakeRanker):
            def score(self, texts):
                return [6.0 * ('問題' in t) for t in texts]
        for times in (1, 12):
            out = self.suggest([edit('我問提', '我文體')] * times, '好問提', 1, 3, Sure())
            self.assertEqual([s.text for s in (out[0], out[-1])], ['問題', '文體'], times)

    def test_a_corrected_part_counts_for_the_text_that_was_corrected(self):
        """雨林 -> 雨玲 is stored as 林 -> 玲. What else holds the character was not corrected."""
        rows = [edit('我問提好', '我問題好')]
        self.assertEqual(self.zero(rows, '他問提好', 1, 4, FakeRanker(('文體',))), ('問題好', True, 'taught'))
        self.assertNotIn('taught', {s.sound for s in self.suggest(rows, '是提好', 0, 2)})

    def test_a_latin_word_in_place_of_han_characters(self):
        rows = [edit('我用克勞好', '我用Claude好')]

        class Hates(hc.Ranker):         # an n-gram has never seen the name
            def score(self, texts):
                return [-30.0 * ('Claude' in t) for t in texts]
        for start, end in ((1, 3), (1, 1), (2, 2)):
            first = self.suggest(rows, '用克勞寫', start, end, Hates())[0]
            self.assertEqual((first.start, first.end, first.text, first.sound),
                             (1, 3, 'Claude', 'learned'), (start, end))

    def test_a_model_cannot_push_the_users_own_word_out_of_the_list(self):
        class Hates(hc.Ranker):
            def score(self, texts):
                return [-30.0 * ('Claude' in t) for t in texts]
        out = self.suggest([edit('我用問提好', '我用Claude好')], '問提好', 0, 2, Hates())
        self.assertEqual(out[0].text, 'Claude')
        self.assertIn('問題', [s.text for s in out], 'control: it had competition')

    def test_a_latin_word_corrected_before(self):
        rows = [edit('用cloud寫', '用Claude寫')]
        self.assertEqual(self.suggest(rows, '我cloud好', 3, 3)[0].text, 'Claude')
        self.assertEqual(self.suggest(rows, '我clouds好', 3, 3), [], 'not inside another word')

    def test_a_pair_widened_to_no_word_is_not_offered_by_itself(self):
        rows = [edit('我問提好', '我問題好')]
        self.assertEqual([(s.text, s.learned, s.rank) for s in self.suggest(rows, '提好', 0, 2)], [('題好', True, 1)],
                         "all of what the person selected; everybody's only word, so row 1")
        clicked = self.suggest(rows, '他提好', 1, 1)
        self.assertEqual({(s.start, s.end) for s in clicked}, {(1, 2)}, 'nor is it the word')

    def test_the_words_the_user_uses_come_before_the_others(self):
        self.assertEqual(self.suggest([], '四', 0, 1)[0].text, '事')
        used = [edit('是', '是', action='accept')] * 3
        self.assertEqual(self.suggest(used, '四', 0, 1)[0].text, '是')


class TheFile(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.tmp = tmp.name
        self.file = lc.LearnedFile(lambda: self.tmp)

    def write(self, rows, mode='w'):
        with open(os.path.join(self.tmp, 'corrections.jsonl'), mode, encoding='utf-8') as f:
            f.write(''.join(json.dumps(r, ensure_ascii=False) + '\n' for r in rows))

    def knows(self, old='問提'):
        return set(self.file.get().bonuses(old, NOW))

    def test_a_missing_file_is_nothing_learned(self):
        self.assertEqual(self.knows(), set())

    def test_a_new_correction_counts_and_an_unchanged_file_is_not_read_again(self):
        self.write([edit('我問提', '我問題')])
        first = self.file.get()
        self.assertIs(self.file.get(), first)
        self.assertEqual(self.knows(), {'問題'})
        self.write([edit('我問提', '我文體', wav='b.wav')], 'a')
        self.assertEqual(self.knows(), {'問題', '文體'})

    def test_the_last_label_of_a_recording_counts(self):
        self.write([edit('我問提', '我問題'), edit('我問提', '我文體')])
        self.assertEqual(self.knows(), {'文體'})
        self.write([edit('我問提', '我問題'), {'wav': 'a.wav', 'action': 'clear'}])
        self.assertEqual(self.knows(), set())

    def test_an_excluded_record_teaches_nothing(self):
        self.write([edit('我問提', '我問題')])
        self.assertEqual(self.knows(), {'問題'})
        training_exclusion.set_excluded(self.tmp, 'a.wav', True)
        self.assertEqual(self.knows(), set())

    def test_an_unreadable_line_is_skipped(self):
        self.write([edit('我問提', '我問題')])
        with open(os.path.join(self.tmp, 'corrections.jsonl'), 'a', encoding='utf-8') as f:
            f.write('{"wav": "b.wa\n[1]\n')
        self.assertEqual(self.knows(), {'問題'})


if __name__ == '__main__':
    unittest.main()
