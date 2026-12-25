# Copyright 2026 Iblis Lin <iblis@apache.org>
# SPDX-License-Identifier: Apache-2.0
"""
#242: the replacement candidates for a span (whisperwriter.homophone_candidates) and
the hit-rate measurement over the labels (tools/candidate_hit_rate.py).

The dictionary here is a handful of lines in CC-CEDICT's format written for these tests, and every
sentence is synthetic.

Run: python -m unittest tests.test_homophone_candidates
"""
import os
import sys
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import sandboxed  # noqa: E402,F401
import gc
import gzip
import json
import pathlib
import tempfile
import threading
import time
import unittest
from unittest import mock

REPO = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(REPO, 'src'))
sys.path.insert(0, os.path.join(REPO, 'tools'))

from whisperwriter import homophone_candidates as hc  # noqa: E402
from whisperwriter import learned_corrections  # noqa: E402
import candidate_hit_rate as chr_tool  # noqa: E402

CEDICT_LINES = """\
# a test dictionary in CC-CEDICT's line format
問題 问题 [wen4 ti2] /question/
文體 文体 [wen2 ti3] /literary style/
問 问 [wen4] /to ask/
提 提 [ti2] /to lift/
題 题 [ti2] /topic/
這樣 这样 [zhe4 yang4] /like this/
醬 酱 [jiang4] /thick paste/
將 将 [jiang1] /will/
夅 夅 [jiang4] /old variant of 降/
時間 时间 [shi2 jian1] /time/
四 四 [si4] /four/
是 是 [shi4] /to be/
事 事 [shi4] /matter/
星 星 [xing1] /star/
心 心 [xin1] /heart/
我 我 [wo3] /I/
覺 觉 [jue2] /to feel/
得 得 [de5] /structural particle/
不 不 [bu4] /not/
好 好 [hao3] /good/
""".splitlines()


def lexicon():
    return hc.Lexicon(hc.parse_cedict(CEDICT_LINES))


class FakeRanker(hc.Ranker):
    """Prefers texts that contain any of `liked` (three nats per word: more than the prior)."""
    name = 'fake'

    def __init__(self, liked=()):
        self.liked = liked
        self.seen = []

    def score(self, texts):
        self.seen.append(list(texts))
        return [3.0 * sum(w in t for w in self.liked) for t in texts]


class Readings(unittest.TestCase):
    def test_the_taiwan_accent_mergers_share_a_key(self):
        self.assertEqual(hc.accent_key('shi'), hc.accent_key('si'))
        self.assertEqual(hc.accent_key('xing'), hc.accent_key('xin'))
        self.assertEqual(hc.accent_key('zheng'), hc.accent_key('zen'))
        self.assertNotEqual(hc.accent_key('shi', merge=False), hc.accent_key('si', merge=False))
        self.assertNotEqual(hc.accent_key('shi'), hc.accent_key('xi'))

    def test_a_syllable_is_split_with_its_final_in_full(self):
        self.assertEqual(hc.split_syllable('yang4'), ('', 'iang'))
        self.assertEqual(hc.split_syllable('wo'), ('', 'uo'))
        self.assertEqual(hc.split_syllable('wu'), ('', 'u'))
        self.assertEqual(hc.split_syllable('yu'), ('', 'v'))
        self.assertEqual(hc.split_syllable('ju'), ('j', 'v'))
        self.assertEqual(hc.split_syllable('lu:'), ('l', 'v'))
        self.assertEqual(hc.split_syllable('gui'), ('g', 'uei'))
        self.assertEqual(hc.split_syllable('liu'), ('l', 'iou'))
        self.assertEqual(hc.split_syllable('zhang'), ('zh', 'ang'))

    def test_two_syllables_run_together_keep_the_first_initial_and_the_second_final(self):
        self.assertEqual(hc.fuse('zhe', 'yang'), hc.accent_key('jiang'))
        self.assertEqual(hc.fuse('zhi', 'dao'), hc.accent_key('zao'))
        self.assertTrue(hc.fusable('zhe', 'yang'))
        self.assertFalse(hc.fusable('wen', 'ti'), 'no initial to keep')


class Dictionary(unittest.TestCase):
    def test_lines_that_do_not_fit_are_skipped(self):
        entries = list(hc.parse_cedict([
            '# comment', 'not a line', 'ABC ABC [A B C] /letters/',
            '一二三四五 一二三四五 [yi1 er4 san1 si4 wu3] /too long/',
            '兒 儿 [r5 er2] /reading count differs/', '好 好 [hao3] /good/']))
        self.assertEqual(entries, [('好', ['hao3'], True)])

    def test_an_obsolete_form_gives_its_reading_but_is_never_offered(self):
        lx = lexicon()
        self.assertIn('夅', lx.readings)
        self.assertEqual(lx.obsolete, {'夅'})
        self.assertFalse(any('夅' in words for words in lx.index.values()))

    def test_one_line_that_is_no_obsolete_form_is_enough_to_be_offered(self):
        old, good = '后 后 [hou4] /old variant of 後/', '后 后 [hou4] /empress/'
        for lines in ((old, good), (good, old), (old, good, old)):
            lx = hc.Lexicon(hc.parse_cedict(lines))
            self.assertEqual(lx.index[hc.word_key(('hou',))], ['后'], lines)
        self.assertNotIn(hc.word_key(('hou',)), hc.Lexicon(hc.parse_cedict((old, old))).index, 'the control')

    def test_a_span_not_in_the_dictionary_reads_as_its_characters(self):
        readings = lexicon().span_readings('問提')
        self.assertEqual([r.syllables for r in readings], [('wen', 'ti')])
        self.assertEqual(lexicon().span_readings('問X'), [])


def many_words(count):
    """`count` lines of a dictionary: two and three characters, 400 syllables."""
    syllables = [a + b for a in ('b', 'p', 'm', 'f', 'd', 't', 'n', 'l', 'g', 'k', 'h', 'zh', 'ch', 'sh', 'z', 's')
                 for b in ('a', 'ai', 'an', 'ang', 'ao', 'e', 'en', 'eng', 'u', 'un')]
    for n in range(count):
        size = 2 + n % 2
        word = ''.join(chr(0x4e00 + (n * 7 + i * (31 + n // 20000)) % 20000) for i in range(size))
        sound = ' '.join(f'{syllables[(n * 13 + i * 29) % len(syllables)]}{1 + (n + i) % 4}' for i in range(size))
        yield f'{word} {word} [{sound}] /invented/'


class TheCostOfTheDictionary(unittest.TestCase):
    """#373: the dictionary is read while somebody uses the window."""

    def test_the_collector_has_nothing_to_walk_through(self):
        """A list and a tuple for each word made every full collection 120 ms longer (6 ms before), also
        those on the GUI thread, for as long as the program ran."""
        lines = list(many_words(5000))
        list(hc.parse_cedict(lines))        # the caches of the syllables are filled, by whoever comes first
        hc.Lexicon(hc.parse_cedict(lines))
        gc.collect()
        before = len(gc.get_objects())
        lx = hc.Lexicon(hc.parse_cedict(lines))
        gc.collect()
        self.assertGreater(len(lx.readings), 4000, 'the control: they are there')
        self.assertLess(len(gc.get_objects()) - before, 50)

    def test_a_word_with_several_lines(self):
        lx = hc.Lexicon(hc.parse_cedict([
            '得 得 [de5] /particle/', '得 得 [dei3] /must/', '得 得 [de2] /to obtain/', '得 得 [de2] /finished/',
            '女兒 女儿 [nu:3 er2] /daughter/', '行 行 [xing2] /to walk/', '行 行 [hang2] /row/']))
        self.assertEqual(lx.readings['得'], [hc.Reading(('de',), (5,)), hc.Reading(('dei',), (3,)),
                                             hc.Reading(('de',), (2,))])
        self.assertEqual(lx.senses['得'], 4)
        self.assertEqual(lx.readings['女兒'], [hc.Reading(('nv', 'er'), (3, 2))])
        self.assertEqual(list(lx.index[hc.word_key(('de',))]), ['得'], 'once, although two readings sound so')
        self.assertIn('行', lx.index[hc.word_key(('hang',))])
        self.assertEqual(lx.readings.get('沒有'), None)
        self.assertNotIn(hc.word_key(('zhuang',)), lx.index)

    def loaded(self, urgent):
        """How often the reading rested."""
        rests = []
        engine = hc.CandidateEngine(lambda: hc.Lexicon(hc.parse_cedict(many_words(20000))))
        if urgent:
            engine.hurry()
        with mock.patch.object(hc.time, 'sleep', rests.append):
            engine.warm()
        self.assertTrue(engine.lexicon.readings)
        return rests

    def test_the_reading_gives_the_interpreter_lock_away_all_the_time(self):
        self.assertGreater(len(self.loaded(urgent=False)), 20)

    def test_it_rests_less_once_somebody_waits_for_it(self):
        calm, urgent = self.loaded(urgent=False), self.loaded(urgent=True)
        self.assertLess(sum(urgent), sum(calm) / 2)
        self.assertTrue(urgent, 'but the window goes on')

    def test_a_dictionary_that_nobody_reads_beside_a_window_is_read_at_full_speed(self):
        with mock.patch.object(hc.time, 'sleep', side_effect=AssertionError('a tool must not wait')):
            hc.Lexicon(hc.parse_cedict(many_words(5000)))

    def test_a_request_hurries_the_reading_that_runs(self):
        started, go_on = threading.Event(), threading.Event()
        self.addCleanup(go_on.set)

        def load():
            started.set()
            go_on.wait(10)
            return lexicon()
        engine = hc.CandidateEngine(load)
        reading = threading.Thread(target=engine.warm)
        reading.start()
        self.addCleanup(reading.join)
        self.assertTrue(started.wait(10))
        self.assertFalse(engine.wanted())
        start = time.monotonic()
        engine.hurry()                      # the GUI thread: it never waits for the reading
        self.assertLess(time.monotonic() - start, 5)
        self.assertTrue(engine.wanted())


class Spans(unittest.TestCase):
    def test_a_selection_loses_the_spaces_and_marks_at_its_ends(self):
        self.assertEqual(hc.snap_span('，問提 。', 0, 5), (1, 3))
        self.assertEqual(hc.snap_span('問提', 2, 0), (0, 2), 'a selection made backwards')
        self.assertIsNone(hc.snap_span('，。', 0, 2))
        self.assertIsNone(hc.snap_span('問\n提', 0, 3), 'over a line end')
        self.assertEqual(hc.snap_span('問' * 12, 0, 12), (0, 12))
        self.assertIsNone(hc.snap_span('問' * 13, 0, 13), 'too long to be one word')

    def test_a_whole_sentence_is_told_from_a_part(self):
        text = '好。「我覺得」！不好'
        for start, end in ((2, 7), (3, 6), (2, 8), (1, 8), (0, 1), (0, 2), (8, 10), (0, 6)):
            self.assertTrue(hc.is_whole_sentence(text, start, end), text[start:end])
        for start, end in ((3, 5), (4, 6), (8, 9), (1, 2), (0, 5)):
            self.assertFalse(hc.is_whole_sentence(text, start, end), text[start:end])

    def test_a_double_click_points_at_a_han_character_or_a_latin_word(self):
        self.assertEqual(hc.unit_at('問提', 0), (0, 1))
        self.assertEqual(hc.unit_at('問提', 2), (1, 2), 'past the last character')
        self.assertEqual(hc.unit_at('用cloud很', 3), (1, 6))
        self.assertIsNone(hc.unit_at('， ', 1))

    def test_the_windows_around_a_character_never_cut_a_latin_word(self):
        self.assertEqual(hc.windows_around('我問提', 1, 2, 2), [(1, 2), (0, 2), (1, 3)])
        self.assertEqual(hc.windows_around('ab問', 2, 3, 3), [(2, 3), (0, 3)])
        self.assertEqual(hc.windows_around('問，提', 0, 1, 2), [(0, 1)])


WORDS = """\
研究 研究 [yan2 jiu1] /research/
研究生 研究生 [yan2 jiu1 sheng1] /graduate student/
生命 生命 [sheng1 ming4] /life/
起源 起源 [qi3 yuan2] /origin/
得問 得问 [de5 wen4] /made up/
聞 闻 [wen2] /to hear/
""".splitlines()


def words_lexicon():
    return hc.Lexicon(hc.parse_cedict(CEDICT_LINES + WORDS))


class Words(unittest.TestCase):
    """What a double click selects in a correct text (the maintainer, 2026-12-23: as a browser)."""

    def word(self, text, position, lexicon=None):
        span = hc.dictionary_word(lexicon or words_lexicon(), text, position)
        return span and text[span[0]:span[1]]

    def test_the_sentence_is_cut_into_words_not_the_longest_first(self):
        text = '研究生命起源'      # the longest first: 研究生, 命, 起源
        self.assertEqual(hc.segment(words_lexicon(), text), [2, 2, 2])
        self.assertEqual([self.word(text, i) for i in range(6)],
                         ['研究'] * 2 + ['生命'] * 2 + ['起源'] * 2)

    def test_of_two_cuts_the_one_with_more_dictionary_lines(self):
        lines = ['甲乙 甲乙 [jia3 yi3] /made up/', '乙丙 乙丙 [yi3 bing3] /made up/']
        for more, expected in ((lines[0], [2, 1]), (lines[1], [1, 2])):
            lexicon = hc.Lexicon(hc.parse_cedict(lines + [more]))
            self.assertEqual(hc.segment(lexicon, '甲乙丙'), expected)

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
        self.assertEqual(hc.dictionary_word(None, '我研究', 1), (1, 2))
        self.assertEqual(hc.dictionary_word(None, 'use cloud', 5), (4, 9))

    def test_a_long_text_is_not_cut_as_a_whole(self):
        seen = []
        with mock.patch.object(hc, 'segment', lambda lexicon, text: seen.append(text) or [
                1] * len(text)):
            self.assertEqual(self.word('好' * 5000, 2500), '好')
        self.assertLessEqual(len(seen[0]), 2 * hc.CONTEXT_REACH + 1)


class DoubleClick(unittest.TestCase):
    """CandidateEngine.word_at: the word, and more when an error has cut it."""

    def span(self, text, position, ranker):
        engine = hc.CandidateEngine(words_lexicon, lambda: ranker)
        start, end = engine.word_at(text, position)
        return text[start:end]

    def test_a_correct_word_is_selected_whole(self):
        for ranker in (FakeRanker(), hc.PriorRanker()):
            for position in (2, 3):
                self.assertEqual(self.span('我好研究好', position, ranker), '研究', ranker.name)

    def test_a_word_cut_in_two_by_an_error_is_selected_whole(self):
        for ranker in (FakeRanker(liked=('問題',)), hc.PriorRanker()):
            for position in (1, 2):
                self.assertEqual(self.span('我問提好', position, ranker), '問提', ranker.name)

    def test_never_less_than_the_word_and_the_list_still_has_the_fix(self):
        # 得問 is a word of this dictionary, so the error 提 stands alone; 問提 reaches past it
        ranker = FakeRanker(liked=('問題',))
        self.assertEqual(self.span('覺得問提好', 2, ranker), '得問提')
        out = hc.CandidateEngine(words_lexicon, lambda: ranker).suggest('覺得問提好', 2, 2)
        self.assertEqual((out[0].text, out[0].start, out[0].end), ('得問題', 1, 4))

    def test_a_small_gain_does_not_make_it_longer(self):
        class Weak(FakeRanker):
            def score(self, texts):
                return [x / 3 for x in super().score(texts)]
        self.assertEqual(self.span('我問提好', 1, Weak(liked=('問題',))), '問')
        self.assertEqual(self.span('我問提好', 1, FakeRanker(liked=('問題',))), '問提',
                         'control')

    def test_a_better_fix_inside_the_word_keeps_the_word(self):
        class Inside(hc.Ranker):
            def score(self, texts):
                return [9.0 * ('聞提' in t) + 5.0 * ('問題' in t) for t in texts]
        self.assertEqual(self.span('我問提好', 1, Inside()), '問')


class Candidates(unittest.TestCase):
    def test_same_sound_words_of_the_same_length(self):
        found = {c.text: c for c in hc.span_candidates(lexicon(), '問提', 0, 2)}
        self.assertEqual(found['問題'].sound, 'homophone')
        self.assertEqual(found['問題'].kind, 'same')
        self.assertIn('文體', found)
        self.assertNotIn('問提', found, 'never the span itself')

    def test_a_near_sound_is_told_from_the_same_sound(self):
        found = {c.text: c.sound for c in hc.span_candidates(lexicon(), '四', 0, 1)}
        self.assertEqual(found, {'是': 'tw-near', '事': 'tw-near'})
        found = {c.text: c.sound for c in hc.span_candidates(lexicon(), '星', 0, 1)}
        self.assertEqual(found, {'心': 'tw-near'})

    def test_one_character_may_become_two_run_together(self):
        found = {c.text: c for c in hc.span_candidates(lexicon(), '醬', 0, 1)}
        self.assertEqual((found['這樣'].sound, found['這樣'].kind), ('fused', 'split'))
        self.assertEqual(found['將'].kind, 'same')

    def test_two_characters_may_become_one(self):
        found = {c.text: c for c in hc.span_candidates(lexicon(), '這樣', 0, 2)}
        self.assertEqual((found['醬'].sound, found['醬'].kind), ('fused', 'merge'))
        self.assertNotIn('夅', found)


class Engine(unittest.TestCase):
    def engine(self, ranker):
        return hc.CandidateEngine(lexicon, lambda: ranker)

    def test_the_ranker_orders_the_candidates_in_the_sentence(self):
        ranker = FakeRanker(liked=('文體',))
        out = self.engine(ranker).suggest('我覺得問提不好。下一句', 3, 5)
        self.assertEqual(out[0].text, '文體')
        self.assertEqual([s.rank for s in out], list(range(1, len(out) + 1)))
        self.assertTrue(all(t.startswith('我覺得') and t.endswith('不好')
                            for t in ranker.seen[0]), 'scored in its sentence, not past its end')
        out = self.engine(FakeRanker(liked=('問題',))).suggest('我覺得問提不好', 3, 5)
        self.assertEqual((out[0].start, out[0].end, out[0].text), (3, 5, '問題'))

    def test_the_prior_prefers_the_same_length_and_the_same_sound(self):
        out = self.engine(hc.PriorRanker()).suggest('醬', 0, 1)
        self.assertEqual([s.text for s in out], ['將', '這樣'])

    def test_a_double_click_finds_the_word_and_replaces_only_it(self):
        for ranker in (FakeRanker(liked=('問題',)), hc.PriorRanker()):
            for position in (3, 4):
                out = self.engine(ranker).suggest('我覺得問提不好', position, position)
                self.assertEqual({(s.start, s.end) for s in out}, {(3, 5)}, ranker.name)
                self.assertIn('問題', [s.text for s in out])

    def test_a_double_click_stays_on_the_character_when_that_is_the_better_fix(self):
        out = self.engine(FakeRanker(liked=('是',))).suggest('我四好', 1, 1)
        self.assertEqual((out[0].start, out[0].end, out[0].text), (1, 2, '是'))

    def test_a_selection_with_a_correct_character_keeps_that_character(self):
        # #242: the user must never have to replace a correct character and then repair it
        out = self.engine(FakeRanker(liked=('問題',))).suggest('我覺得問提不好', 2, 6)
        self.assertEqual((out[0].start, out[0].end, out[0].text), (2, 6, '得問題不'))
        self.assertEqual((out[0].sound, out[0].kind), ('homophone', 'same'))
        self.assertTrue(all(s.text != '得問提不' for s in out), 'never the text as it is')

    def test_the_ranker_gets_the_sentence_on_both_sides_and_the_text_as_it_is_first(self):
        seen = []

        class Spy(hc.Ranker):
            def rank(self, left, right, candidates):
                seen.append((left, right, candidates))
                return [0.0] * len(candidates)
        self.engine(Spy()).suggest('好。我覺得問提不好！是', 5, 7)
        ((left, right, candidates),) = seen
        self.assertEqual((left, right), ('我覺得', '不好'))
        self.assertEqual(candidates[0], '問提')
        self.assertIn('問題', candidates[1:])

    def test_a_ranker_gets_at_most_the_promised_number_of_candidates(self):
        ranker = FakeRanker()
        self.addCleanup(setattr, hc, 'MAX_CANDIDATES', hc.MAX_CANDIDATES)
        hc.MAX_CANDIDATES = 1
        self.assertEqual(len(self.engine(ranker).suggest('問提', 0, 2)), 1)
        self.assertEqual(len(ranker.seen[0]), 2, 'the text as it is and one replacement')

    def test_the_cut_to_that_number_does_not_depend_on_the_order_of_the_options(self):
        ranker = FakeRanker()
        self.addCleanup(setattr, hc, 'MAX_CANDIDATES', hc.MAX_CANDIDATES)
        hc.MAX_CANDIDATES = 2
        engine = self.engine(ranker)
        engine.ready()
        options = [hc.Option(t, 0.0, hc.Candidate(0, 1, t, 'homophone', 'same'), False)
                   for t in '是事心']
        for order in (options, options[::-1]):
            engine._gains('四', 0, 1, order)
        self.assertEqual(ranker.seen[0], ranker.seen[1])

    def test_a_failed_dictionary_is_not_asked_for_again_at_once(self):
        calls = []

        def missing():
            calls.append(1)
            raise OSError('offline')
        engine = hc.CandidateEngine(missing)
        for _ in range(2):
            with self.assertRaisesRegex(OSError, 'offline'):
                engine.suggest('問提', 0, 2)
        self.assertEqual(len(calls), 1)
        engine.RETRY_S = 0.0
        with self.assertRaises(OSError):
            engine.suggest('問提', 0, 2)
        self.assertEqual(len(calls), 2, 'control: asked again when the wait is over')

    def test_warming_up_never_starts_a_download(self):
        engine = hc.CandidateEngine(lexicon, can_warm=lambda: False)
        engine.warm()
        self.assertIsNone(engine.lexicon)
        engine = hc.CandidateEngine(lexicon)
        engine.warm()
        self.assertIsNotNone(engine.lexicon, 'control')

    def test_a_click_never_merges_two_characters_into_one(self):
        lines = CEDICT_LINES + ['這恙 这恙 [zhe4 yang4] /made up/', '這 这 [zhe4] /this/',
                                '樣 样 [yang4] /kind/']
        engine = hc.CandidateEngine(lambda: hc.Lexicon(hc.parse_cedict(lines)),
                                    lambda: FakeRanker(liked=('醬',)))
        clicked = engine.suggest('這樣', 0, 0)
        self.assertEqual([(s.start, s.end, s.text) for s in clicked], [(0, 2, '這恙')])
        selected = engine.suggest('這樣', 0, 2)
        self.assertEqual(selected[0].text, '醬', 'control: a selection of the two does')

    def test_at_most_the_limit(self):
        out = self.engine(hc.PriorRanker()).suggest('問提', 0, 2, limit=1)
        self.assertEqual(len(out), 1)

    def test_nothing_to_look_up_is_no_candidates(self):
        self.assertEqual(self.engine(hc.PriorRanker()).suggest('hello', 0, 5), [])

    def test_a_ranker_that_cannot_load_falls_back_to_the_sound(self):
        def broken():
            raise OSError('no model')
        engine = hc.CandidateEngine(lexicon, broken)
        self.assertTrue(engine.suggest('問提', 0, 2))
        self.assertEqual(engine.source, 'cedict+prior')

    def test_the_lexicon_is_loaded_once(self):
        calls = []

        def load():
            calls.append(1)
            return lexicon()
        engine = hc.CandidateEngine(load)
        engine.suggest('問提', 0, 2)
        engine.suggest('問提', 0, 2)
        self.assertEqual(len(calls), 1)

    def test_ngram_tokens_are_62s_units(self):
        self.assertEqual(hc.ngram_tokens('我用 Qt 6，好。'), ['我', '用', 'qt', '<num>', ',', '好'])


class FakeKenLM:
    """The parts of the `kenlm` module the ranker uses: a trigram whose probabilities are made up
    from the words themselves."""

    class State:
        words = ()

    class Model:
        order = 3

        def __init__(self, path):
            pass

        def BeginSentenceWrite(self, state):
            state.words = ('<s>',)

        def NullContextWrite(self, state):
            state.words = ()

        def BaseScore(self, state, word, after):
            seen = (state.words + (word,))[-self.order:]
            after.words = seen[1 - self.order:]
            mixed = sum((n + 1) * ord(ch) for n, w in enumerate(seen) for ch in w)
            return -(mixed * mixed % 97) / 10.0

        def score(self, text, bos, eos):
            state, total = FakeKenLM.State(), 0.0
            self.BeginSentenceWrite(state)
            for word in text.split() + ['</s>']:
                after = FakeKenLM.State()
                total += self.BaseScore(state, word, after)
                state = after
            return total


class KenLM(unittest.TestCase):
    def test_scoring_only_what_changes_orders_as_the_whole_sentence_does(self):
        with mock.patch.dict(sys.modules, kenlm=FakeKenLM):
            ranker = hc.KenLMRanker('model')
        candidates = ['問提', '問題', '文體', '這', 'Claude']
        for left, right in (('我覺得這個', '真的不好，是'), ('我', '好'), ('', ''), ('', '不好是'),
                            ('我用 Qt 6，', '')):
            part = ranker.rank(left, right, candidates)
            whole = ranker.score([left + c + right for c in candidates])
            for i in range(1, len(candidates)):
                self.assertAlmostEqual(part[i] - part[0], whole[i] - whole[0], places=6,
                                       msg=(left, right, candidates[i]))


class Download(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        self.tmp = self._tmp.name

    def source(self, lines, name='src.txt.gz', truncate=False):
        path = os.path.join(self.tmp, name)
        with gzip.open(path, 'wt', encoding='utf-8') as f:
            f.write('\n'.join(lines) + '\n')
        if truncate:
            data = pathlib.Path(path).read_bytes()
            pathlib.Path(path).write_bytes(data[:len(data) // 2])
        return pathlib.Path(path).as_uri()

    def test_the_dictionary_is_fetched_once_into_the_folder(self):
        target = os.path.join(self.tmp, 'dictionaries')
        path = hc.ensure_cedict(target, self.source(CEDICT_LINES))
        self.assertEqual(path, os.path.join(target, hc.CEDICT_FILE))
        self.assertIn('問題', hc.load_cedict(path).readings)
        self.assertEqual(hc.ensure_cedict(target, 'file:///nowhere/at/all.gz'), path)

    def test_the_dictionary_is_unpacked_in_one_piece(self):
        # Read line by line through gzip.open it took 11 s instead of 2.6 s beside a busy GUI
        # thread: the interpreter lock is given away at every small read.
        path = hc.ensure_cedict(os.path.join(self.tmp, 'dictionaries'), self.source(CEDICT_LINES))
        with mock.patch.object(gzip, 'open', side_effect=AssertionError('read in small pieces')):
            self.assertIn('問題', hc.load_cedict(path).readings)

    def test_a_truncated_download_leaves_no_dictionary(self):
        target = os.path.join(self.tmp, 'dictionaries')
        with self.assertRaises((OSError, EOFError)):
            hc.ensure_cedict(target, self.source(CEDICT_LINES * 200, truncate=True))
        self.assertFalse(os.path.exists(os.path.join(target, hc.CEDICT_FILE)))

    def test_a_file_with_no_entries_is_refused(self):
        target = os.path.join(self.tmp, 'dictionaries')
        with self.assertRaises(OSError):
            hc.ensure_cedict(target, self.source(['<html>not a dictionary</html>']))
        self.assertFalse(os.path.exists(os.path.join(target, hc.CEDICT_FILE)))


class HitRate(unittest.TestCase):
    def test_substitutions_are_han_spans_within_one_of_each_other(self):
        draft, corrected = '我覺得問提不好 abc', '我覺得問題不好 abd'
        self.assertEqual(list(chr_tool.substitutions(draft, corrected)), [(4, 5, '題')])

    def test_the_sound_relation(self):
        lx = lexicon()
        self.assertEqual(chr_tool.sound_relation(lx, '問提', '問題'), 'same')
        self.assertEqual(chr_tool.sound_relation(lx, '醬', '這樣'), 'fused')
        self.assertEqual(chr_tool.sound_relation(lx, '這樣', '醬'), 'fused')
        self.assertIsNone(chr_tool.sound_relation(lx, '我', '好'))

    def test_a_percentile_is_never_below_the_median(self):
        self.assertEqual(chr_tool.percentile([4, 5], 95), 5)
        self.assertEqual(chr_tool.percentile([7], 90), 7)
        self.assertEqual(chr_tool.percentile(list(range(1, 101)), 95), 95)

    def test_the_selection_is_compared_with_the_other_cut(self):
        engine = hc.CandidateEngine(words_lexicon, FakeRanker)
        # ours: 我|研究|好; theirs: 我研究|好
        self.assertEqual(chr_tool.selection(engine, ['我研究好，'], [[3, 1, 1]]), {
            'clicks': 4, 'same': 0.25, 'one_character_of_more': 0.25, 'shorter': 0.75,
            'longer': 0.0})
        self.assertEqual(chr_tool.selection(engine, ['研究'], [[1, 1]])['longer'], 1.0)
        self.assertEqual(chr_tool.selection(engine, ['我研究好'] * 9, [[1, 2, 1]] * 9, 5), {
            'clicks': 5, 'same': 1.0, 'one_character_of_more': 0.0, 'shorter': 0.0, 'longer': 0.0})

    def test_measure_counts_hits_by_rank(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        rows = [
            {'wav': 'a.wav', 'draft': '我覺得問提不好', 'corrected': '我覺得問題不好', 'action': 'edit'},
            {'wav': 'b.wav', 'draft': '醬不好', 'corrected': '這樣不好', 'action': 'edit'},
            {'wav': 'c.wav', 'draft': '我不好', 'corrected': '好不好', 'action': 'edit'},
            {'wav': 'd.wav', 'draft': '問提', 'corrected': '問提', 'action': 'accept'},
        ]
        with open(os.path.join(tmp.name, 'corrections.jsonl'), 'w', encoding='utf-8') as f:
            f.write(''.join(json.dumps(r, ensure_ascii=False) + '\n' for r in rows))
        with open(os.path.join(tmp.name, 'decode.jsonl'), 'w', encoding='utf-8') as f:
            f.write(json.dumps({'wav': 'a.wav', 'model': '/m/model-r6'}) + '\n')
            f.write(json.dumps({'wav': 'b.wav', 'model': '/m/model-r5'}) + '\n')
        labels = learned_corrections.read_rows(tmp.name)
        result = chr_tool.measure(labels, lexicon(), FakeRanker(liked=('問題', '這樣')))
        self.assertEqual(result['counts']['clips'], 3)
        self.assertEqual(result['counts']['homophone_substitutions'], 2)
        self.assertEqual(result['counts']['fused'], 1)
        for mode in chr_tool.MODES:
            self.assertEqual(result[mode]['top1'], 1.0, mode)
            self.assertEqual(result[mode]['reachable'], 1.0)
        self.assertGreater(result['select']['ms_median'], 0)
        self.assertIn('ms_p95', result['select'])
        # one character typed: 1 + 3 + 1; two: 1 + 6 + 1; both picked from the list: 2
        self.assertEqual(result['actions'], {'typed': 6.5, 'list': 2})
        only_r6 = chr_tool.clips_of_model(tmp.name, 'model-r6')
        self.assertEqual(only_r6, {'a.wav'})
        result = chr_tool.measure(labels, lexicon(), FakeRanker(), wanted=only_r6)
        self.assertEqual(result['counts']['clips'], 1)

    def test_a_clip_is_never_measured_with_what_it_taught(self):
        rows = [{'wav': f'{n}.wav', 'draft': '我問提好', 'corrected': '我文體好', 'action': 'edit',
                 'ts': f'2026-12-0{n}T00:00:00+00:00'} for n in (1, 2)]
        # without the first correction the two words are ordered by the prior: 問題 first
        self.assertEqual(chr_tool.measure(rows[:1], lexicon(), hc.PriorRanker())['select']['top1'],
                         0.0)
        both = chr_tool.measure(rows, lexicon(), hc.PriorRanker())
        self.assertEqual(both['select']['top1'], 0.5, 'the second clip learned from the first')
        alone = chr_tool.measure(rows, lexicon(), hc.PriorRanker(), learning=False)
        self.assertEqual(alone['select']['top1'], 0.0)

    def test_rank_of_compares_the_whole_text(self):
        s = hc.Suggestion(1, 3, '問題', 2, 'homophone', 'same', 0.0, False)
        self.assertEqual(chr_tool.rank_of([s], '我問提', '我問題'), 2)
        self.assertIsNone(chr_tool.rank_of([s], '我問提', '我文體'))


if __name__ == '__main__':
    unittest.main()
