# Copyright 2026 Iblis Lin <iblis@apache.org>
# SPDX-License-Identifier: Apache-2.0
"""
#537: the sources of the person's own words, their order, and the fixed places in the list of candidates
(whispernib.dictionary_federation and the engine).

The dictionary is a handful of lines written for these tests. Every name and sentence is made up.

Run: python -m unittest tests.test_dictionary_federation
"""
import os
import sys
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import sandboxed  # noqa: E402,F401
import contextlib
import io
import threading
import unittest
from unittest import mock

REPO = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(REPO, 'src'))

from whispernib import dictionary_federation as df  # noqa: E402
from whispernib import homophone_candidates as hc  # noqa: E402
from whispernib import learned_corrections as lc  # noqa: E402
from whispernib import lock_rests  # noqa: E402
from whispernib.terms import Term, TermSource  # noqa: E402
from test_taught_row import CEDICT, Hates, Likes, Source, lexicon  # noqa: E402

TEXT = '在木藍見面'
AT = 1, 3               # 木藍, mu4 lan2; the same sound: 沐嵐, 沐攔 (tones too), 沐覽
NOW = lc.timestamp('2026-12-20T00:00:00+00:00')
MORE = '幕 幕 [mu4] /curtain/\n母 母 [mu3] /mother/\n籃 篮 [lan2] /basket/\n' + ''.join(
    f'{chr(0x4e00 + n)} {chr(0x4e00 + n)} [mu4] /made up/\n' for n in range(100, 112))


def corrected(new, times=1, draft=TEXT, day=1):
    """`times` corrections of 木藍 to `new`."""
    return [{'action': 'edit', 'draft': draft, 'corrected': draft.replace('木藍', new),
             'ts': f'2026-12-{day:02}T00:00:00+00:00'}] * times


def engine(own=(), taught=(), by_itself=(), rows=(), never=(), ranker=None, words=lexicon, **more):
    learned = lc.Learned(rows)      # everybody's best words are none of the own ones, unless a test wants it
    return hc.CandidateEngine(words, lambda: ranker or Likes('木覽', '木玲'), lambda: learned, own=Source(*own, never=never),
                              taught=Source(*taught), by_itself=Source(*by_itself), **more)


def larger():
    return hc.Lexicon(hc.parse_cedict((CEDICT + MORE).splitlines()))


def asked(made, text=TEXT, at=AT, **more):
    """(row 0 or None, the others)."""
    found = made.suggest(text, *at, now=NOW, **more)
    zero = [s for s in found if s.rank == hc.CLOSE_RANK]
    others = [s for s in found if s.rank != hc.CLOSE_RANK]
    assert [s.rank for s in others] == list(range(1, len(others) + 1)), found
    return zero[0] if zero else None, others


def own_words(made, **more):
    """The person's words in their order, wherever they stand."""
    zero, others = asked(made, **more)
    return [s.text for s in (zero, *others) if s is not None and s.sound == 'taught']


class TheOrderOfOwnWords(unittest.TestCase):
    def test_the_fit_goes_before_the_source(self):
        # 沐覽 differs in one tone, however sure its source is
        self.assertEqual(own_words(engine(own=['沐覽'], by_itself=['沐嵐'])), ['沐嵐', '沐覽'])
        self.assertEqual(own_words(engine(own=['沐玲'], by_itself=['沐霖', '沐林']), text='在木林見面'),
                         ['沐林', '沐玲'], 'the accent mergers come last')

    def test_then_the_source(self):
        words = '沐嵐', '沐攔', '木攔', '木嵐'
        self.assertEqual(own_words(engine(rows=corrected(words[0]), own=[words[1]], taught=[words[2]],
                                          by_itself=[words[3]])), list(words))
        self.assertEqual(own_words(engine(rows=corrected(words[3]), own=[words[2]], taught=[words[1]],
                                          by_itself=[words[0]])), list(words[::-1]), 'not the text decides')

    def test_then_how_much_it_is_used_and_how_lately(self):
        def words(*some):
            return own_words(engine(own=[Term(text, weight, (), 'user', used) for text, weight, used in some]))
        self.assertEqual(words(('沐嵐', 1.0, 9.0), ('沐攔', 2.0, 5.0)), ['沐攔', '沐嵐'])
        self.assertEqual(words(('沐嵐', 1.0, None), ('沐攔', 1.0, 5.0)), ['沐攔', '沐嵐'])
        self.assertEqual(own_words(engine(rows=corrected('沐嵐') + corrected('沐攔', 3))), ['沐攔', '沐嵐'])

    def test_a_word_of_two_sources_is_one_row_by_the_better_one(self):
        made = engine(own=['沐攔', '沐嵐'], taught=['木嵐', '沐嵐'], by_itself=['木嵐'], rows=corrected('沐嵐'))
        self.assertEqual(own_words(made), ['沐嵐', '沐攔', '木嵐'])
        zero, others = asked(made)
        texts = [s.text for s in (zero, *others)]
        self.assertEqual(len(texts), len(set(texts)))

    def test_only_a_corrected_one_says_so(self):
        zero, others = asked(engine(own=['沐攔'], rows=corrected('沐嵐')))
        self.assertEqual((zero.text, zero.learned), ('沐嵐', True))
        self.assertEqual([s.learned for s in others if s.text == '沐攔'], [False])

    def test_a_word_of_another_sound_is_no_own_word_here(self):
        plain = asked(engine())
        self.assertEqual(asked(engine(own=['沐房'], taught=['卡住'], by_itself=['見面'])), plain)
        self.assertIsNone(plain[0])

    def test_a_corrected_word_of_another_sound_stays_where_it_was(self):
        zero, others = asked(engine(rows=corrected('卡住')))
        self.assertIsNone(zero)
        self.assertIn(('卡住', 'learned', True), [(s.text, s.sound, s.learned) for s in others])


class ThePlaces(unittest.TestCase):
    OWN = '沐嵐', '沐攔', '木嵐', '木攔', '幕嵐'

    def test_row_1_is_everybodys_best_word_whatever_the_person_has(self):
        for best in ('木覽', *self.OWN):
            for count in range(6):
                zero, others = asked(engine(own=self.OWN[:count], words=larger, ranker=Likes(best)))
                if best not in ('沐嵐', '沐攔', '幕嵐'):        # two characters differ: only own words can be these
                    self.assertEqual(others[0].text, best, count)
                self.assertNotIn(others[0].text, ('沐嵐', '沐攔', '幕嵐'))
                left = [w for w in self.OWN[:count] if w != others[0].text]
                self.assertEqual(zero.text if zero else None, min(left, default=None), 'equal but for the text')

    def test_so_many_on_the_first_page_and_the_others_after_it(self):
        for most in (2, 3, 4):
            with mock.patch.object(hc, 'OWN_ON_FIRST_PAGE', most):
                zero, others = asked(engine(own=self.OWN, words=larger))
            self.assertGreater(len(others), 9 + len(self.OWN) - most, 'control: enough words')
            kinds = ''.join('o' if s.sound == 'taught' else '.' for s in others)
            self.assertEqual(kinds[:9], '.' + 'o' * (most - 1) + '.' * (9 - most), most)
            self.assertEqual(kinds[9:].rstrip('.'), 'o' * (len(self.OWN) - most), 'first on the second page')

    def test_the_rest_keeps_its_order(self):
        plain = [s.text for s in asked(engine(words=larger))[1]]
        found = [s.text for s in asked(engine(own=self.OWN, words=larger))[1] if s.sound != 'taught']
        self.assertEqual(found, [t for t in plain if t not in self.OWN][:len(found)])

    def test_an_own_word_on_row_1_counts_as_one_of_the_first_page(self):
        for best in ('木嵐', '木攔'):
            for most in (2, 3, 4):
                with mock.patch.object(hc, 'OWN_ON_FIRST_PAGE', most):
                    zero, others = asked(engine(own=self.OWN, words=larger, ranker=Likes(best)))
                first = [zero.text, *(s.text for s in others[:9])]
                self.assertEqual((others[0].text, others[0].sound, others[0].learned), (best, 'homophone', False))
                self.assertEqual(sum(text in self.OWN for text in first), most)
                texts = [zero.text, *(s.text for s in others)]
                self.assertEqual(len(texts), len(set(texts)))
                self.assertEqual([t for t in texts if t in self.OWN and t != best], sorted({*self.OWN} - {best}))

    def test_what_the_person_adds_does_not_make_a_word_everybodys_best(self):
        """木嵐 is 1 nat behind 木覽 for everybody, and before it with what the person did."""
        class Close(hc.Ranker):
            def score(self, texts):
                return [20.0 * ('木覽' in t) + 19.0 * ('木嵐' in t) for t in texts]
        self.assertEqual([s.text for s in asked(engine(ranker=Close()))[1][:2]], ['木覽', '木嵐'], 'control')
        for more in ({'own': [Term('木嵐', 6.0, (), 'user')]}, {'rows': corrected('木嵐', 9)}):
            zero, others = asked(engine(ranker=Close(), **more))
            self.assertEqual((zero.text, others[0].text), ('木嵐', '木覽'))
            self.assertEqual((zero.learned, zero.first), ('rows' in more,) * 2)

    def test_the_highlight_and_the_note_of_a_corrected_word_on_row_1(self):
        zero, others = asked(engine(rows=corrected('木嵐'), ranker=Likes('木嵐')))
        self.assertIsNone(zero)
        self.assertEqual((others[0].text, others[0].learned), ('木嵐', True), 'Enter repeats the correction')
        # corrected to two words: to which one more often, however long ago; equally often: row 0
        for one, two, first in ((5, 1, False), (1, 5, True), (2, 2, True), (3, 2, False), (2, 3, True)):
            for old, new in ((1, 1), (1, 19), (19, 1)):
                rows = corrected('木嵐', one, day=old) + corrected('木攔', two, day=new)
                rows = [dict(row, ts=row['ts'].replace('2026-12-01', '2024-12-01')) for row in rows]
                zero, others = asked(engine(rows=rows, ranker=Likes('木嵐')))
                self.assertEqual((zero.text, zero.learned, others[0].text, others[0].learned),
                                 ('木攔', True, '木嵐', True))
                self.assertEqual(zero.first, first, (one, two, old, new))

    def test_the_highlight_when_another_text_was_corrected_to_the_word_on_row_1(self):
        """After a click row 0 can replace more than row 1 does: then it was not the same text."""
        rows = corrected('木嵐', 5, draft='給木藍看') + [{
            'action': 'edit', 'draft': '找木藍房', 'corrected': '找沐嵐坊', 'ts': '2026-12-01T00:00:00+00:00'}]
        ranker = Likes('木嵐')
        ranker.widens = False       # everybody's words replace the word that was clicked
        zero, others = asked(engine(rows=rows, ranker=ranker), text='在木藍房見面', at=(1, 1))
        self.assertEqual((others[0].text, others[0].start, others[0].end, others[0].learned), ('木嵐', 1, 3, True))
        self.assertEqual((zero.text, zero.learned, zero.first), ('沐嵐坊', True, True))

    def test_a_part_made_by_the_person_is_not_everybodys_best(self):
        made = engine(own=['在沐攔', '沐嵐'], ranker=Likes('在沐嵐'))
        self.assertEqual(asked(engine(own=['沐嵐'], ranker=Likes('在沐嵐')), at=(0, 3))[1][0].text, '在沐嵐', 'control')
        zero, others = asked(made, at=(0, 3))
        self.assertEqual(zero.text, '在沐攔')
        self.assertNotEqual(others[0].text, '在沐嵐')
        self.assertIn('在沐嵐', [s.text for s in others[1:]])

    def test_at_most_27_beside_row_0(self):
        lines = CEDICT + ''.join(f'{chr(0x4e00 + n)} {chr(0x4e00 + n)} [lan2] /made up/\n' for n in range(100, 160))
        zero, others = asked(engine(own=['沐嵐'], words=lambda: hc.Lexicon(hc.parse_cedict(lines.splitlines()))))
        self.assertEqual((zero.text, len(others)), ('沐嵐', 27))

    def test_own_words_alone(self):
        made = engine(own=[Term(w, 0.0, ('ka3 zhu4',), 'user') for w in ('木見', '木面')])
        zero, others = asked(made, text='卡住', at=(0, 2))
        self.assertEqual({zero.text, *(s.text for s in others)}, {'木見', '木面'})


class Excluded(unittest.TestCase):
    def test_whatever_source_has_it(self):
        for more in ({'own': ['沐嵐']}, {'taught': ['沐嵐']}, {'by_itself': ['沐嵐']}, {'rows': corrected('沐嵐')}):
            for never, there in (((), True), (('沐嵐',), False)):
                zero, others = asked(engine(never=never, **more))
                self.assertEqual('沐嵐' in {s.text for s in (zero, *others) if s}, there, more)


class Broken(TermSource):
    def __init__(self, error=None, wait=None):
        self.error, self.wait, self.asked = error, wait, 0

    def terms(self):
        self.asked += 1
        if self.wait is not None:
            self.wait.wait(20)
        if self.error is not None:
            raise self.error
        return Term('沐攔', 0.0, (), 'user'),

    def blocked(self):
        return frozenset()


class AFault(unittest.TestCase):
    def ask(self, made, times=1):
        """(own words of the last list, the lines of the log)."""
        with contextlib.redirect_stdout(io.StringIO()) as log:
            for _ in range(times):
                found = own_words(made)
        return found, log.getvalue().splitlines()

    def made(self, source, **place):
        place = place or {'taught': source}
        return hc.CandidateEngine(lexicon, lambda: Hates(), own=place.get('own', Source('沐嵐')),
                                  taught=place.get('taught'))

    def test_a_source_that_raises_is_left_out_with_one_line_and_no_word(self):
        found, log = self.ask(self.made(Broken(ValueError('沐攔 in /a/path'))), times=3)
        self.assertEqual(found, ['沐嵐'])
        self.assertEqual(log, ['candidates: the own words of "taught by hand" are left out (ValueError)'])

    def test_the_custom_dictionary_too(self):
        broken = Broken(OSError())
        found, log = self.ask(self.made(None, own=broken, taught=Source('沐嵐')))
        self.assertEqual((found, len(log)), (['沐嵐'], 1))

    def test_what_it_gave_before_stays(self):
        source = Broken()
        made = self.made(source)
        self.assertEqual(self.ask(made), (['沐嵐', '沐攔'], []))
        source.error = OSError()
        self.assertEqual(self.ask(made)[0], ['沐嵐', '沐攔'])

    def test_a_slow_one_is_not_waited_for_twice_and_comes_later(self):
        gate = threading.Event()
        self.addCleanup(gate.set)
        source = Broken(wait=gate)
        made = self.made(source)
        with mock.patch.object(df, 'SLOW_S', 0.05):
            found, log = self.ask(made, times=3)
            self.assertEqual(found, ['沐嵐'])
            self.assertEqual(log, ['candidates: the own words of "taught by hand" are left out (TimeoutError)'])
            self.assertEqual(source.asked, 1, 'one look at a time')
            gate.set()
            made._federation._readings[-1]._ended.wait(20)
        self.assertEqual(self.ask(made), (['沐嵐', '沐攔'], []))

    def test_the_sources_behind_a_slow_one_answer(self):
        """All are asked on one thread; one that hangs keeps it, and the others get another."""
        gate = threading.Event()
        self.addCleanup(gate.set)
        slow, behind = Broken(wait=gate), Broken()
        made = hc.CandidateEngine(lexicon, lambda: Likes('木覽'), own=Source('沐嵐'), taught=slow, by_itself=behind)
        with mock.patch.object(df, 'SLOW_S', 0.05):
            for times in (1, 2, 3):
                found, _log = self.ask(made)
                self.assertEqual(found, ['沐嵐', '沐攔'])
                self.assertEqual((slow.asked, behind.asked), (1, times), 'each once a list, the slow one not again')
            gate.set()
            made._federation._readings[1]._ended.wait(20)
        self.ask(made)
        self.assertEqual((slow.asked, behind.asked), (2, 4), 'and asked again when it is over')

    def test_getting_ready_says_nothing_of_a_slow_one(self):
        gate = threading.Event()
        self.addCleanup(gate.set)
        made = self.made(Broken(wait=gate))
        with mock.patch.object(df, 'SLOW_S', 0.05), contextlib.redirect_stdout(io.StringIO()) as log:
            made.warm()
        self.assertEqual(log.getvalue(), '')

    def test_a_fault_while_the_words_are_looked_up(self):
        made = self.made(Source('沐攔'))
        with mock.patch.object(df.Terms, 'words', side_effect=KeyError('沐攔')):
            found, log = self.ask(made, times=2)
        self.assertEqual((found, [line.split('(')[-1] for line in log]), ([], ['KeyError)', 'KeyError)']))
        self.assertEqual(len({line for line in log}), 2, 'one line for each source')

    def test_the_corrections_that_cannot_be_read(self):
        def learned():
            raise OSError
        made = hc.CandidateEngine(lexicon, lambda: Hates(), learned, own=Source('沐嵐'))
        found, log = self.ask(made)
        self.assertEqual((found, log), (['沐嵐'], ['candidates: the own words of "corrections" are left out (OSError)']))


class Rests(unittest.TestCase):
    def test_the_reading_rests_as_the_list_that_asks(self):
        seen = []

        class Looks(TermSource):
            def terms(self):
                seen.append(getattr(lock_rests._here, 'rests', None) is not None)
                return ()
        made = hc.CandidateEngine(lexicon, lambda: Hates(), own=Looks())
        made.suggest(TEXT, *AT)
        with lock_rests.beside_a_window():
            made.suggest(TEXT, *AT)
        self.assertEqual(seen, [False, True])


if __name__ == '__main__':
    unittest.main()
