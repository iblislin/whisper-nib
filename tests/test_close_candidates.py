# Copyright 2026 Iblis Lin <iblis@apache.org>
# SPDX-License-Identifier: Apache-2.0
"""
#406: the candidate list offers words whose sound is only close (whisperwriter.close_sounds and
CandidateEngine): after the first rows of the words that sound the same, one sound of the word changed.

The dictionary is a handful of lines written for these tests, and every sentence is synthetic. Most tests
bring their own table of exchanges, so that they do not depend on what the count found.

Run: python -m unittest tests.test_close_candidates
"""
import os
import sys
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import sandboxed  # noqa: E402,F401
import unittest

REPO = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(REPO, 'src'))

from whisperwriter import close_sounds as cs  # noqa: E402
from whisperwriter import homophone_candidates as hc  # noqa: E402
from whisperwriter import learned_corrections as lc  # noqa: E402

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


def engine(ranker=None, close=STUCK, **more):
    return hc.CandidateEngine(lexicon, lambda: ranker or Likes(), close=close, **more)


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
        # 1 case in 6,723 for r7.1 and for r8.1, no more than chance: 卡住 is not offered for 卡出
        self.assertNotIn(STOP, cs.PRICES)


class List(unittest.TestCase):
    SENTENCE = '門卡出了'

    def test_a_whole_word(self):
        found = engine(Likes(卡住=6.0)).suggest(self.SENTENCE, 1, 3)
        self.assertIn('卡住', texts(found))
        one = next(s for s in found if s.text == '卡住')
        self.assertEqual((one.sound, one.kind, one.learned), ('close', 'same', False))

    def test_control_without_the_second_step_it_is_not_offered(self):
        found = engine(Likes(卡住=6.0), close={}).suggest(self.SENTENCE, 1, 3, limit=1000)
        self.assertTrue(found)
        self.assertNotIn('卡住', texts(found))

    def test_one_character(self):
        for start, end in ((2, 3), (2, 2)):
            found = engine(Likes(卡住=6.0)).suggest(self.SENTENCE, start, end)
            self.assertIn('住', texts(found))
            self.assertEqual({(s.start, s.end) for s in found}, {(2, 3)})

    def test_the_first_rows_stay_those_of_the_same_sound(self):
        ranker = Likes(卡住=20.0)
        before = engine(ranker, close={}).suggest(self.SENTENCE, 2, 3)
        found = engine(ranker).suggest(self.SENTENCE, 2, 3)
        self.assertGreater(len(before), hc.SAME_SOUND_ROWS)
        self.assertEqual(found[:hc.SAME_SOUND_ROWS], before[:hc.SAME_SOUND_ROWS])
        self.assertEqual(found[hc.SAME_SOUND_ROWS].text, '住')
        self.assertEqual([s.rank for s in found], list(range(1, len(found) + 1)))

    def test_after_them_the_sentence_and_the_price_decide(self):
        # 住 without a word around it that wants it stands behind every word of the same sound
        found = texts(engine().suggest(self.SENTENCE, 2, 3, limit=1000))
        self.assertEqual(set(found[-2:]), {'住', '注'})
        self.assertEqual(texts(engine(Likes(卡住=1.9)).suggest(self.SENTENCE, 2, 3))[-2:], ['住', '注'])
        self.assertEqual(texts(engine(Likes(卡住=2.6)).suggest(self.SENTENCE, 2, 3))[3], '住')

    def test_only_one_sound_of_a_word_differs(self):
        table = {('initial', 'n', 'l'): -2.0}
        both = engine(Likes(), table).suggest('藍籃', 0, 2, limit=1000)
        self.assertIn('男籃', texts(both))
        self.assertIn('藍難', texts(both))
        self.assertNotIn('男難', texts(both))

    def test_a_word_of_the_same_sound_is_never_called_close(self):
        # 處 sounds like 出 already; a table that also leads there changes nothing about it
        table = {('initial', 'c', 'c'): -2.0}
        found = engine(Likes(), table).suggest(self.SENTENCE, 2, 3, limit=1000)
        self.assertEqual({s.sound for s in found}, {'homophone'})

    def test_a_text_that_both_ways_lead_to_is_offered_once(self):
        # the whole word sounds the same, and its second character alone is close
        found = engine(Likes(), {('initial', 'n', 'l'): -2.0}).suggest('男藍', 0, 2, limit=1000)
        self.assertEqual([s.sound for s in found if s.text == '男難'], ['homophone'])

    def test_a_click_selects_what_it_selected_before(self):
        for position in range(len(self.SENTENCE)):
            spans = {engine(Likes(卡住=50.0), close=table).word_at(self.SENTENCE, position)
                     for table in (STUCK, {})}
            self.assertEqual(len(spans), 1, position)

    def learned(self, new, nats):
        """What the user did before: 出 became `new`."""
        class Before(lc.Learned):
            def __init__(self):
                pass

            def bonuses(self, span, now=None):
                return {new: nats} if span == '出' else {}

            def used(self, text):
                return 0

            def only_widened(self, old, new):
                return False
        return Before

    def test_what_the_user_replaced_before_stays_learned(self):
        first = engine(learned=self.learned('住', 4.0)).suggest(self.SENTENCE, 2, 3)[0]
        self.assertEqual((first.text, first.sound, first.learned), ('住', 'learned', True))

    def test_no_close_word_goes_before_one_the_user_corrected_to(self):
        # the learned word is the last of today's list, below the kept rows, and a close word fits far better
        for new, liked in (('楚', {'卡初': 9.0, '卡除': 8.0, '卡處': 7.0, '卡住': 20.0}),
                           ('住', {'卡初': 9.0, '卡除': 8.0, '卡處': 7.0, '卡楚': 6.0, '卡注': 20.0})):
            with self.subTest(new):
                before, now = (texts(engine(Likes(**liked), table, learned=self.learned(new, 0.2)).suggest(
                    self.SENTENCE, 2, 3)) for table in ({}, STUCK))
                place = before.index(new)
                self.assertGreaterEqual(place, hc.SAME_SOUND_ROWS, 'control: below the kept rows')
                self.assertEqual(now[:place + 1], before[:place + 1])
                self.assertEqual(now[place + 1], '注' if new == '住' else '住', 'control: right behind it')

    def test_the_words_of_the_same_sound_are_never_cut_for_close_ones(self):
        self.addCleanup(setattr, hc, 'MAX_CANDIDATES', hc.MAX_CANDIDATES)
        self.addCleanup(setattr, hc, 'MAX_CLOSE', hc.MAX_CLOSE)
        for same, close in ((4, 1), (2, 1), (400, 1), (4, 0)):
            hc.MAX_CANDIDATES, hc.MAX_CLOSE = same, close
            sounds = [s.sound for s in engine().suggest(self.SENTENCE, 2, 3, limit=1000)]
            self.assertEqual((sounds.count('homophone'), sounds.count('close')), (min(same, 4), close))

    def test_the_engine_of_the_app_has_the_table_that_ships(self):
        self.assertEqual(hc.CandidateEngine(lexicon).close, cs.PRICES)
        self.assertTrue(cs.PRICES)


class Panel(unittest.TestCase):
    def test_the_window_has_a_word_for_it(self):
        from whisperwriter.ui.correction_panel import CANDIDATE_SOUNDS
        self.assertIn('close', CANDIDATE_SOUNDS)


if __name__ == '__main__':
    unittest.main()
