# Copyright 2026 Iblis Lin <iblis@apache.org>
# SPDX-License-Identifier: Apache-2.0
"""
#406: behind its rows the candidate list offers ONE word whose sound is only close
(whispernib.close_sounds and CandidateEngine), when that is clearly better than the text as it is.

The dictionary is a handful of lines written for these tests, and every sentence is synthetic. Most tests
bring their own table of exchanges, so that they do not depend on what the count found.

Run: python -m unittest tests.test_close_candidates
"""
import os
import sys
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import sandboxed  # noqa: E402,F401
import unittest
from unittest import mock

REPO = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(REPO, 'src'))

from whispernib import close_sounds as cs  # noqa: E402
from whispernib import homophone_candidates as hc  # noqa: E402
from whispernib import learned_corrections as lc  # noqa: E402
from whispernib.terms import Term, TermSource  # noqa: E402

CEDICT = """\
卡 卡 [ka3] /card/
咖 咖 [ka1] /coffee/
卡住 卡住 [ka3 zhu4] /to jam/
住 住 [zhu4] /to live/
注 注 [zhu4] /to pour/
出 出 [chu1] /to go out/
初 初 [chu1] /beginning/
除 除 [chu2] /to remove/
處 处 [chu4] /place/
楚 楚 [chu3] /clear/
男 男 [nan2] /male/
藍 蓝 [lan2] /blue/
籃 篮 [lan2] /basket/
難 难 [nan2] /hard/
球 球 [qiu2] /ball/
流 流 [liu2] /to flow/
門 门 [men2] /door/
了 了 [le5] /particle/
男難 男难 [nan2 nan2] /made up/
男藍 男蓝 [nan2 nan2] /made up, read in another way than its characters/
卡除 卡除 [ka3 chu2] /made up/
這 这 [zhe4] /this/
次 次 [ci4] /time/
刺 刺 [ci4] /thorn/
這字 这字 [zhe4 zi4] /made up/
"""
STOP = ('initial', 'z', 'c')            # said zh, written ch
STUCK = {STOP: -2.0}


def lexicon():
    return hc.Lexicon(hc.parse_cedict(CEDICT.splitlines()))


class Likes(hc.Ranker):
    """Some nats for each text that holds a word."""
    name = 'likes'

    def __init__(self, **words):
        self.words, self.calls = words, []

    def score(self, texts):
        self.calls.append(texts)
        return [sum(n for w, n in self.words.items() if w in t) for t in texts]


def engine(ranker=None, close=STUCK, narrow=None, always=None, **more):
    return hc.CandidateEngine(lexicon, lambda: ranker or Likes(), close=close, narrow=narrow or {},
                              always=always or {}, **more)


def texts(found):
    return [s.text for s in found]


class Near(unittest.TestCase):
    def test_a_written_sound_leads_to_what_may_have_been_said(self):
        self.assertEqual(cs.near('c|u', STUCK), [('z|u', -2.0)])

    def test_never_the_other_way_round(self):
        self.assertEqual(cs.near('z|u', STUCK), [])

    def test_a_rime_changes_behind_every_medial(self):
        table = {('rime', 'an', 'en'): -2.4}
        self.assertEqual([cs.near(key, table)[0][0] for key in ('b|en', 'x|in', 'g|uen', 'q|vn')],
                         ['b|an', 'x|ian', 'g|uan', 'q|van'])

    def test_the_table_that_ships_has_the_prices_of_the_count(self):
        for (part, said, written), price in cs.PRICES.items():
            self.assertIn(part, ('initial', 'medial', 'rime'))
            self.assertNotEqual(said, written)
            self.assertLessEqual(price, hc.PRIOR['tw-near'])

    def test_the_count_did_not_find_the_exchange_of_the_issue(self):
        # 1 case in 6,723 for r7.1 and for r8.1, no more than chance: only the narrow case offers 卡住 for 卡出
        self.assertNotIn(STOP, cs.PRICES)


class List(unittest.TestCase):
    SENTENCE = '門卡出了'
    CLEAR = 2.0 + hc.CLOSE_MARGIN + 0.1     # above the price of STUCK and the margin

    def both(self, ranker, start, end, close=STUCK, **more):
        """(the list without close sounds, with them)."""
        return [engine(ranker, table, **more).suggest(self.SENTENCE, start, end) for table in ({}, close)]

    def test_the_rows_are_the_same_and_the_close_word_stands_behind_them(self):
        for start, end, word in ((2, 3, '住'), (2, 2, '住'), (1, 3, '卡住')):
            with self.subTest(word=word, start=start):
                before, now = self.both(Likes(卡住=20.0), start, end)
                self.assertTrue(before)
                self.assertEqual(now[:-1], before)
                self.assertEqual((now[-1].text, now[-1].rank, now[-1].sound, now[-1].kind, now[-1].learned),
                                 (word, hc.CLOSE_RANK, 'close', 'same', False))
                self.assertEqual(self.SENTENCE[:now[-1].start] + now[-1].text + self.SENTENCE[now[-1].end:],
                                 '門卡住了')

    def test_it_has_the_same_rank_whatever_the_limit_is(self):
        for limit in (1, 9, 1000):
            found = engine(Likes(卡住=20.0)).suggest(self.SENTENCE, 2, 3, limit=limit)
            self.assertEqual((found[-1].text, found[-1].rank), ('住', 0))
            self.assertEqual(len(found), min(limit, 4) + 1)

    def test_only_a_word_that_is_clearly_better_than_the_text(self):
        # its price counts too: 2.0 of the 4.1 nats
        for nats, there in ((0.0, False), (2.1, False), (self.CLEAR - 0.2, False), (self.CLEAR, True)):
            before, now = self.both(Likes(卡住=nats), 2, 3)
            self.assertEqual(len(now) - len(before), there, nats)

    def test_a_text_that_is_right_gets_none(self):
        # what the sentence likes is the text as it is, and a close word gains nothing over it
        before, now = self.both(Likes(卡出=9.0, 卡住=9.0), 2, 3)
        self.assertEqual(now, before)

    def test_never_more_than_one(self):
        found = engine(Likes(卡住=20.0, 卡注=30.0)).suggest(self.SENTENCE, 2, 3)
        self.assertEqual([s.text for s in found if s.sound == 'close'], ['注'])

    def test_what_the_user_writes_often_counts(self):
        class Often(lc.Learned):
            def used(self, text):
                return 15 if text == '住' else 0
        likes = Likes(卡住=self.CLEAR - 0.5)
        self.assertNotIn('住', texts(engine(likes, learned=lambda: lc.Learned()).suggest(self.SENTENCE, 2, 3)))
        self.assertIn('住', texts(engine(likes, learned=Often).suggest(self.SENTENCE, 2, 3)))

    def test_an_order_that_knows_nothing_of_the_text_has_no_such_row(self):
        made = hc.CandidateEngine(lexicon, close={('initial', 'z', 'c'): 100.0}, narrow=cs.NARROW)
        for start, end in ((2, 3), (1, 3)):
            found = made.suggest(self.SENTENCE, start, end)
            self.assertTrue(found)
            self.assertNotIn('close', {s.sound for s in found})
        self.assertFalse(made.ranker.uses_context, 'control: this is that order')

    def test_it_can_be_the_only_row(self):
        likes = Likes(球=20.0)
        self.assertEqual(engine(likes, {}).suggest('流', 0, 1), [], 'control: nothing sounds like it')
        found = engine(likes, {('initial', 'q', 'l'): -1.0}).suggest('流', 0, 1)
        self.assertEqual([(s.text, s.rank) for s in found], [('球', hc.CLOSE_RANK)])

    def test_only_one_sound_of_a_word_differs(self):
        table = {('initial', 'n', 'l'): -2.0}
        for word, there in (('男籃', True), ('藍難', True), ('男難', False)):
            found = texts(engine(Likes(**{word: 20.0}), table).suggest('藍籃', 0, 2, limit=1000))
            self.assertEqual(word in found, there, word)

    def test_a_word_of_the_same_sound_is_never_called_close(self):
        # 處 sounds like 出 already; a table that also leads there changes nothing about it
        table = {('initial', 'c', 'c'): -2.0}
        found = engine(Likes(卡處=20.0), table).suggest(self.SENTENCE, 2, 3, limit=1000)
        self.assertEqual({s.sound for s in found}, {'homophone'})

    def test_a_text_that_both_ways_lead_to_is_offered_once(self):
        # the whole word sounds the same, and its second character alone is close
        found = engine(Likes(男難=20.0), {('initial', 'n', 'l'): -2.0}).suggest('男藍', 0, 2, limit=1000)
        self.assertEqual([s.sound for s in found if s.text == '男難'], ['homophone'])

    def test_a_click_selects_what_it_selected_before(self):
        for position in range(len(self.SENTENCE)):
            spans = {engine(Likes(卡住=50.0), close=table).word_at(self.SENTENCE, position)
                     for table in (STUCK, {})}
            self.assertEqual(len(spans), 1, position)

    def test_what_the_user_replaced_before_stays_learned(self):
        class Before(lc.Learned):
            def bonuses(self, span, now=None):
                return {'住': 4.0} if span == '出' else {}
        found = engine(Likes(卡住=20.0), learned=Before).suggest(self.SENTENCE, 2, 3)
        self.assertEqual((found[0].text, found[0].sound, found[0].learned), ('住', 'learned', True))
        self.assertEqual(texts(found).count('住'), 1)

    def test_a_blocked_word_is_not_offered(self):
        class Blocked(TermSource):
            def terms(self):
                return ()

            def blocked(self):
                return frozenset({'住'})
        likes = Likes(卡住=20.0)
        self.assertIn('住', texts(engine(likes).suggest(self.SENTENCE, 2, 3)), 'control')
        self.assertNotIn('住', texts(engine(likes, own=Blocked()).suggest(self.SENTENCE, 2, 3)))

    def test_the_model_gets_a_bounded_number_and_no_word_of_the_same_sound_is_cut_for_a_close_one(self):
        for same, close in ((4, 1), (2, 1), (400, 1), (4, 0)):
            with self.subTest(same=same, close=close), mock.patch.object(hc, 'MAX_CANDIDATES', same), \
                    mock.patch.object(hc, 'MAX_CLOSE', close):
                likes = Likes()
                sounds = [s.sound for s in engine(likes).suggest(self.SENTENCE, 2, 3, limit=1000)]
                self.assertEqual(sounds, ['homophone'] * min(same, 4))
                self.assertEqual(len(likes.calls[-1]), 1 + min(same, 4) + close)

    def test_the_app_offers_no_counted_exchange_in_a_part_of_a_word(self):
        """They were judged for row 0 on 2026-12-26 and did not pass. Since #543 they are there for the whole selection
        only: `LastRows`."""
        with mock.patch('whispernib.personal_dictionary.default_dictionary'):
            app = hc.default_engine()
        self.assertEqual((app.close, app.narrow, app.always), ({}, cs.NARROW, cs.ALWAYS))
        # ㄕ written, ㄔ said (c / s): 書 for 出, one of the counted exchanges
        words = CEDICT + '書 书 [shu1] /book/\n看書 看书 [kan4 shu1] /to read/\n看 看 [kan4] /to look/\n'
        likes = Likes(看出=30.0)
        made = {name: hc.CandidateEngine(lambda: hc.Lexicon(hc.parse_cedict(words.splitlines())), lambda: likes, **more)
                for name, more in (('app', {}), ('counted', {'close': cs.PRICES}))}
        found = {name: [s.text for s in e.suggest('他看書了', 2, 2) if s.sound == 'close'] for name, e in made.items()}
        self.assertEqual(found, {'app': [], 'counted': ['看出']}, 'control: with the table it is there')


class NoWordSelected(unittest.TestCase):
    """The narrow case: what is selected is no word, a word that differs only in aspiration is one."""

    def ask(self, text, start, end, narrow=cs.NARROW, close=None, likes=None, **more):
        likes = likes or Likes(卡住=30.0, 這字=30.0)
        return engine(likes, close or {}, narrow, **more).suggest(text, start, end, limit=1000)

    def test_a_selection_that_is_no_word_finds_the_word(self):
        for text in ('印表機的紙卡出了', '我的車門又卡出了', '拉鍊卡出拉不動'):
            at = text.index('卡出')
            found = self.ask(text, at, at + 2)
            self.assertEqual((found[-1].text, found[-1].rank, found[-1].sound), ('卡住', hc.CLOSE_RANK, 'close'), text)
            self.assertNotIn('卡住', texts(self.ask(text, at, at + 2, {})), 'control: without the narrow case')

    def test_it_goes_before_a_counted_exchange_that_the_sentence_likes_better(self):
        table = STUCK          # 卡注 is no word, but the text with 出 changed alone
        likes = Likes(卡住=10.0, 卡注=40.0)
        self.assertEqual(self.ask('門卡出了', 1, 3, {}, table, likes)[-1].text, '卡注', 'control')
        self.assertEqual(self.ask('門卡出了', 1, 3, cs.NARROW, table, likes)[-1].text, '卡住')

    def test_a_counted_exchange_has_the_row_when_the_narrow_case_is_not_clear(self):
        likes = Likes(卡住=1.0, 卡注=40.0)
        self.assertEqual(self.ask('門卡出了', 1, 3, cs.NARROW, STUCK, likes)[-1].text, '卡注')

    def test_silent_when_the_selection_is_a_word(self):
        self.assertNotIn('卡住', texts(self.ask('門卡除了', 1, 3)))
        self.assertNotIn('這字', texts(self.ask('看這次了', 1, 3)), 'a measured word')
        self.assertIn('這字', texts(self.ask('看這刺了', 1, 3)), 'control: the same sound, no word')

    def test_silent_when_the_selection_is_a_term_of_the_user(self):
        class Own(TermSource):
            def terms(self):
                return (Term('卡出', 1.0, (), 'user'),)
        self.assertNotIn('卡住', texts(self.ask('門卡出了', 1, 3, own=Own())))

    def test_only_the_whole_selection_counts(self):
        # a word and one more character is no word, and no word of three characters sounds like it
        self.assertNotIn('卡住了', texts(self.ask('門卡出了', 1, 4)))

    def test_a_click_takes_one_character_and_the_case_is_silent(self):
        for at in (1, 2):
            found = self.ask('門卡出了', at, at)
            self.assertEqual({(s.start, s.end) for s in found}, {(at, at + 1)})
            self.assertEqual([s for s in found if s.sound == 'close'], [])

    def test_the_pairs_go_both_ways_at_the_highest_price_of_the_counted_ones(self):
        self.assertEqual({(said, wrote) for _, said, wrote in cs.NARROW},
                         {p for pair in ('zc', 'jq', 'bp', 'dt', 'gk') for p in (tuple(pair), tuple(pair[::-1]))})
        self.assertEqual(set(cs.NARROW.values()), {min(cs.PRICES.values())})
        self.assertEqual(set(cs.NARROW) & set(cs.PRICES), set())


RUN_TOGETHER = """\
哭 哭 [ku1] /to cry/
庫 库 [ku4] /warehouse/
褲 裤 [ku4] /trousers/
苦 苦 [ku3] /bitter/
卡柱 卡柱 [ka3 zhu4] /made up/
卡竹 卡竹 [ka3 zhu2] /made up/
卡煮 卡煮 [ka3 zhu3] /made up/
"""
CLOSE = ['卡竹', '卡煮', '卡柱', '卡住']      # best first by RANKER
FUSED = ['哭', '庫', '褲', '苦']


class AmongTheRows(unittest.TestCase):
    """#543: when the selection is no word, up to three words of a close sound take the place of the weakest rows of
    two syllables run together (卡出 said fast is 哭)."""
    TEXT = '門卡出了'
    LIKES = dict(哭=-1.0, 庫=-2.0, 褲=-3.0, 苦=-4.0, 卡竹=-20.0, 卡煮=-30.0, 卡柱=-40.0, 卡住=-50.0)

    def ask(self, narrow=cs.NARROW, text=TEXT, at=(1, 3), words=RUN_TOGETHER, likes=None, limit=9, **more):
        made = hc.CandidateEngine(lambda: hc.Lexicon(hc.parse_cedict((CEDICT + words).splitlines())),
                                  lambda: Likes(**(self.LIKES | (likes or {}))), narrow=narrow, **more)
        return made.suggest(text, *at, limit=limit)

    def rows(self, *args, **more):
        return [s for s in self.ask(*args, **more) if s.rank != hc.CLOSE_RANK]

    def test_three_stand_last_in_the_place_of_the_weakest_ones(self):
        before, now = self.rows({}), self.rows()
        self.assertEqual([s.text for s in before if s.sound == 'fused'], FUSED, 'control')
        self.assertEqual(len(before), 9, 'control')
        self.assertEqual(texts(now), [t for t in texts(before) if t not in FUSED[1:]] + CLOSE[:3])
        self.assertEqual([s.rank for s in now], list(range(1, 10)))
        self.assertEqual([(s.sound, s.kind, s.learned) for s in now[-3:]], [('close', 'same', False)] * 3)
        self.assertEqual({(s.start, s.end) for s in now}, {(1, 3)})

    def test_no_more_of_them_than_fused_rows(self):
        for kept in (0, 1, 2, 3):
            words = ''.join(line + '\n' for line in RUN_TOGETHER.splitlines() if line[0] not in FUSED[kept:])
            now, before = self.rows(words=words), self.rows({}, words=words)
            # five rows are no fused ones: up to three more close words go behind them, where there is room (#543)
            self.assertEqual([s.text for s in now[:len(before)] if s.sound == 'close'], CLOSE[:kept], kept)
            self.assertEqual(texts(now[len(before):]), CLOSE[kept:][:min(3, 9 - len(before))])
            if not kept:
                self.assertEqual(now[:len(before)], before, 'no fused row: none of them changes')

    def test_no_more_fused_rows_go_than_there_are_close_words(self):
        words = ''.join(line + '\n' for line in RUN_TOGETHER.splitlines() if line[:2] not in CLOSE)
        self.assertEqual([s.text for s in self.rows(words=words) if s.sound in ('fused', 'close')],
                         FUSED[:3] + ['卡住'])

    def test_a_selection_that_is_a_word_changes_nothing(self):
        for text, at in (('門卡除了', (1, 3)), ('門出了', (1, 2)), ('門卡出了', (2, 2))):
            self.assertEqual(self.ask(text=text, at=at), self.ask({}, text=text, at=at), text)

    def test_the_word_on_row_0_is_not_there_twice(self):
        found = self.ask(likes={'卡住': 30.0})
        self.assertEqual([(s.text, s.rank) for s in found if s.sound == 'close'],
                         [('卡竹', 7), ('卡煮', 8), ('卡柱', 9), ('卡住', hc.CLOSE_RANK)])

    def test_a_word_of_the_person_on_row_0_leaves_the_close_word_among_the_rows(self):
        class Own(TermSource):
            def terms(self):
                return (Term('咖楚', 1.0, (), 'user'),)
        found = self.ask(likes={'卡住': 30.0, '咖楚': -90.0}, taught=Own())
        self.assertEqual([(s.text, s.sound) for s in found[-4:]],
                         [('卡住', 'close'), ('卡竹', 'close'), ('卡煮', 'close'), ('咖楚', 'taught')])

    def test_a_fused_word_of_the_person_never_gives_way(self):
        class Own(TermSource):
            def terms(self):
                return (Term('苦', 0.0, (), 'user'),)
        for source in ('own', 'taught'):
            self.assertEqual([s.text for s in self.rows(**{source: Own()}) if s.sound == 'fused'], ['苦'], source)

    def test_nor_one_that_a_correction_gave(self):
        class Before(lc.Learned):
            def bonuses(self, span, now=None):
                return {'苦': 0.1} if span == '卡出' else {}
        rows = self.rows(learned=Before)
        self.assertEqual([(s.text, s.learned) for s in rows if s.sound == 'fused'], [('苦', True)])

    def test_the_highlight_when_a_fused_word_was_the_correction_more_often(self):
        """#537: a fused word on row 1 is no own word by its sound, and what it was corrected to counts all the same."""
        def rows(word, times):
            return [{'action': 'edit', 'draft': self.TEXT, 'corrected': self.TEXT.replace('卡出', word),
                     'ts': '2026-12-01T00:00:00+00:00'}] * times
        for one, zero, first in ((2, 1, False), (1, 1, True), (1, 2, True)):
            made = lc.Learned(rows('哭', one) + rows('咖楚', zero))
            found = self.ask(learned=lambda made=made: made, likes={'哭': 30.0})
            self.assertEqual([(s.text, s.learned) for s in (found[0], found[-1])], [('哭', True), ('咖楚', True)])
            self.assertEqual(found[-1].first, first, (one, zero))

    def test_nor_a_row_of_the_same_sound_however_weak(self):
        same = [s for s in self.rows({}, limit=1000) if s.sound == 'homophone']
        likes = {s.text: -99.0 for s in same}
        now = self.rows(likes=likes)
        self.assertEqual({s.text for s in now if s.sound == 'homophone'}, {s.text for s in same})
        self.assertEqual(texts(now)[-3:], CLOSE[:3], 'behind them all the same')

    def test_a_blocked_word_is_not_there(self):
        class Blocked(TermSource):
            def terms(self):
                return ()

            def blocked(self):
                return frozenset({'卡竹'})
        self.assertEqual([s.text for s in self.rows(own=Blocked()) if s.sound == 'close'], CLOSE[1:])

    def test_a_longer_list_begins_with_the_same_page_and_no_word_leaves_it(self):
        """#537: with pages the close words stand on the first one, and the fused rows go behind all others."""
        extra = RUN_TOGETHER + ''.join(f'卡{c} 卡{c} [ka3 chu1] /made up/\n' for c in '甲乙丙丁戊己庚')
        likes = {f'卡{c}': -9.0 for c in '甲乙丙丁戊己庚'}
        before = texts(self.rows({}, words=extra, likes=likes, limit=27))
        now = self.rows(words=extra, likes=likes, limit=27)
        self.assertGreater(len(before), 12, 'control: more than a page')
        self.assertEqual(now[:9], self.rows(words=extra, likes=likes))
        gone = [t for t in before[:9] if t not in texts(now[:9])]
        self.assertEqual(gone, FUSED[1:])
        self.assertEqual(texts(now), [t for t in before[:9] if t not in gone] + CLOSE[:3] + before[9:] + gone
                         + CLOSE[3:], 'the fourth close word is the last row')
        self.assertEqual(texts(self.rows(words=extra, likes=likes, limit=len(before))),
                         texts(now)[:len(before) - 1] + CLOSE[3:], 'what is too long loses the fused rows')

    def test_own_words_come_in_after_them(self):
        """#537: with three own words on the first page two of everybody's rows go to the next one, the last ones."""
        class Own(TermSource):
            def terms(self):
                return tuple(Term(word, 1.0, ('ka3 chu1',), 'user') for word in ('咖楚', '咖褚', '咖杵'))
        alone = self.rows(limit=27)
        found = self.ask(taught=Own(), limit=27)
        self.assertEqual([s.sound for s in found if s.rank in (hc.CLOSE_RANK, 2, 3)], ['taught'] * 3)
        rest = [s.text for s in found if s.sound != 'taught']
        self.assertEqual(rest, texts(alone), 'the order of everybody\'s list')
        self.assertEqual([s.text for s in found if s.sound == 'close' and 1 <= s.rank <= 9], CLOSE[:1])
        self.assertEqual([s.text for s in found if s.sound == 'close' and s.rank > 9], CLOSE[1:])


EXCHANGED = """\
書 书 [shu1] /book/
叔 叔 [shu1] /uncle/
輸 输 [shu1] /to lose/
卡書 卡书 [ka3 shu1] /made up/
卡叔 卡叔 [ka3 shu1] /made up/
卡輸 卡输 [ka3 shu1] /made up/
卡鼠 卡鼠 [ka3 shu3] /made up/
"""


class LastRows(unittest.TestCase):
    """#543: for each selection up to three words of an exchanged sound are the last rows, behind all others."""
    LIKES = dict(卡書=40.0, 卡叔=30.0, 卡輸=20.0, 卡鼠=10.0)
    NEW = ['卡書', '卡叔', '卡輸', '卡鼠']       # best first; ㄕ for the ㄔ that is written

    def ask(self, words='', always=cs.ALWAYS, at=(1, 3), text='門卡出了', likes=None, limit=27, narrow=None, **more):
        made = hc.CandidateEngine(lambda: hc.Lexicon(hc.parse_cedict((CEDICT + EXCHANGED + words).splitlines())),
                                  lambda: Likes(**(self.LIKES | (likes or {}))), narrow=narrow or {}, always=always, **more)
        return made.suggest(text, *at, limit=limit)

    WORD = '卡出 卡出 [ka3 chu1] /made up/\n'

    def test_a_word_gets_them_as_its_last_rows_and_nothing_else_changes(self):
        before, now = self.ask(self.WORD, {}), self.ask(self.WORD)
        self.assertGreater(len(before), 3, 'control')
        self.assertEqual(now[:len(before)], before)
        self.assertEqual([(s.text, s.rank, s.sound) for s in now[len(before):]],
                         [(w, len(before) + n, 'close') for n, w in enumerate(self.NEW[:3], 1)])

    def test_one_character_too(self):
        for at in ((2, 3), (2, 2)):
            found = self.ask(at=at, likes={'書': 5.0})
            self.assertEqual([s.text for s in found if s.sound == 'close'], ['書', '叔', '輸'], at)
            self.assertNotIn(hc.CLOSE_RANK, [s.rank for s in found])

    def test_no_word_selected_gives_them_row_0_as_well(self):
        found = self.ask()
        self.assertEqual([(s.text, s.rank) for s in found if s.sound == 'close'][-1], ('卡書', hc.CLOSE_RANK))
        self.assertEqual([s.text for s in found if s.sound == 'close' and s.rank], self.NEW[1:])

    def test_aspiration_and_the_exchanges_stand_in_one_order(self):
        found = self.ask(narrow=cs.NARROW, likes={'卡住': 25.0})
        self.assertEqual([s.text for s in found if s.sound == 'close'], ['卡叔', '卡住', '卡輸', '卡書'])

    def test_aspiration_stays_out_when_a_word_is_selected(self):
        found = self.ask(self.WORD, narrow=cs.NARROW, likes={'卡住': 99.0})
        self.assertNotIn('卡住', texts(found))

    # more than a page: 14 words of the same sound, and fused rows wherever the ranker puts them
    MANY = WORD + ''.join(f'卡{c} 卡{c} [ka3 chu1] /made up/\n' for c in '甲乙丙丁戊己庚辛壬癸子丑寅卯') + RUN_TOGETHER

    def test_a_full_list_loses_fused_rows_of_the_later_pages_first(self):
        same = {f'卡{c}': 60.0 - n for n, c in enumerate('甲乙丙丁戊己庚辛壬癸子丑寅卯')}
        for fused, gone in ((99.0, 0), (47.5, 3)):      # all on page 1; in the middle of page 2
            likes = same | {t: fused for t in FUSED}
            before = self.ask(self.MANY, {}, likes=likes, limit=20)
            now = self.ask(self.MANY, likes=likes, limit=20)
            self.assertEqual((len(before), len(now)), (20, 20), 'control: full')
            self.assertEqual(now[:9], before[:9])
            self.assertEqual(texts(now[17:]), self.NEW[:3])
            lost = [s for s in before if s.text not in texts(now)]
            self.assertEqual(len(lost), 3)
            self.assertEqual(sum(s.sound == 'fused' for s in lost), gone, fused)
            kept = [t for t in texts(before) if t not in texts(lost)]
            self.assertEqual(texts(now[:17]), kept, 'the others keep their order')

    def test_no_row_of_the_first_page_goes_for_them(self):
        for limit in (1, 5, 9):
            self.assertEqual(self.ask(self.MANY, limit=limit), self.ask(self.MANY, {}, limit=limit))

    def test_a_word_of_the_person_does_not_give_way(self):
        class Own(TermSource):
            def terms(self):
                return tuple(Term('咖' + c, 1.0, ('ka3 chu1',), 'user') for c in '楚褚杵儲廚')
        found = self.ask(self.MANY, taught=Own(), limit=12)
        self.assertEqual(sum(s.sound == 'taught' for s in found), 5)
        self.assertEqual(texts(found[-2:-1]), self.NEW[:1], 'the only row that was free behind page 1')

    def test_a_blocked_word_is_not_there(self):
        class Blocked(TermSource):
            def terms(self):
                return ()

            def blocked(self):
                return frozenset({'卡書'})
        self.assertEqual([s.text for s in self.ask(self.WORD, own=Blocked()) if s.sound == 'close'], self.NEW[1:])

    def test_the_table_is_the_counted_one_both_ways(self):
        self.assertEqual(set(cs.ALWAYS), {(p, a, b) for p, *pair in cs.PRICES for a, b in (pair, pair[::-1])})
        self.assertEqual({e: cs.ALWAYS[e] for e in cs.PRICES}, cs.PRICES)
        self.assertEqual({p for e, p in cs.ALWAYS.items() if e not in cs.PRICES}, {min(cs.PRICES.values())})
        self.assertEqual(set(cs.ALWAYS) & set(cs.NARROW), set())


def model():
    return next((p for p in (os.environ.get(hc.LM_ENV), hc.model_path()) if p and os.path.exists(p)), None)


@unittest.skipUnless(model(), 'the language model of the program is not in this checkout '
                              '(tools/fetch_candidate_model.py, or WHISPERNIB_CANDIDATE_LM)')
class WithTheRealModel(unittest.TestCase):
    """The dictionary and the trigram of the program, invented sentences."""
    SENTENCES = ('初音', '我測了初音', '我現在用初音', '今天要測試初音的功能', '打開初音', '直接讀取微軟初音的詞',
                 '新初音', '微軟初音', '初音輸入法', '微軟新初音輸入法', '初音符號', '我用初音輸入法打字',
                 '請打開初音輸入法')

    @classmethod
    def setUpClass(cls):
        cls.engine = hc.CandidateEngine(hc.load_lexicon, lambda: hc.load_ranker(model()))
        cls.engine.ready()
        assert cls.engine.ranker.uses_context, cls.engine.ranker.name

    def ask(self, text, wrong):
        at = text.index(wrong)
        return self.engine.suggest(text, at, at + len(wrong))

    def test_the_sentences_of_the_issue(self):
        """All 13, since the last rows are there: 12 before, without 打開初音."""
        missing = [t for t in self.SENTENCES if '注音' not in texts(self.ask(t, '初音'))]
        self.assertEqual(missing, [])

    def test_the_exchanges_of_0_6_0(self):
        """One sentence for each pair, both ways: the wrong text is no word."""
        for text, wrong, right in (('請給我一個持例', '持例', '實例'), ('這張桌子的表面很書糙', '書糙', '粗糙'),
                                   ('部門裡還有一個空薛', '空薛', '空缺'), ('比賽正式揭開去幕', '去幕', '序幕'),
                                   ('山腳下有一個安靜的村弱', '村弱', '村落'), ('他顯蘭不知道會議改時間了', '顯蘭', '顯然'),
                                   ('她剪了一頭躉髮', '躉髮', '短髮'), ('他的簡部受了傷', '簡部', '頸部'),
                                   ('這些東西總購多少錢', '總購', '總共'), ('學校炯月開學', '炯月', '九月')):
            self.assertIn(right, texts(self.ask(text, wrong)), text)

    def test_a_wrong_word_that_is_a_word(self):
        """輸入 heard as 出入: on the last rows, and page 1 and row 0 are as without the exchanges."""
        text = '請出入密碼'
        found = self.ask(text, '出入')
        self.assertIn('輸入', [s.text for s in found if s.rank > 24])
        without = hc.CandidateEngine(lambda: self.engine.lexicon, lambda: self.engine.ranker, always={})
        self.assertEqual([s for s in found if s.rank <= 9],
                         [s for s in without.suggest(text, 1, 3) if s.rank <= 9])

    def test_the_first_example_stays_on_row_0(self):
        for text in ('印表機的紙又卡出了', '他卡出了'):
            self.assertEqual([(s.text, s.rank) for s in self.ask(text, '卡出')][-1], ('卡住', hc.CLOSE_RANK), text)


class Panel(unittest.TestCase):
    def test_the_window_has_a_word_for_it(self):
        from whispernib.ui.correction_panel import CANDIDATE_SOUNDS
        self.assertIn('close', CANDIDATE_SOUNDS)


if __name__ == '__main__':
    unittest.main()
