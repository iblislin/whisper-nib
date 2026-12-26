# Copyright 2026 Iblis Lin <iblis@apache.org>
# SPDX-License-Identifier: Apache-2.0
"""
#406: the parts of a syllable (whisperwriter.close_sounds) and the count of the sounds that a model
exchanges (tools/sound_exchanges.py).

The dictionary is a handful of lines written for these tests; every sentence is synthetic.

Run: python -m unittest tests.test_sound_exchanges
"""
import os
import sys
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import sandboxed  # noqa: E402,F401
import unittest

REPO = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(REPO, 'src'))
sys.path.insert(0, os.path.join(REPO, 'tools'))

from whisperwriter import close_sounds as cs  # noqa: E402
from whisperwriter import homophone_candidates as hc  # noqa: E402
import sound_exchanges as se  # noqa: E402

CEDICT = """\
卡 卡 [ka3] /card/
住 住 [zhu4] /to live/
出 出 [chu1] /to go out/
初 初 [chu1] /beginning/
祖 祖 [zu3] /ancestor/
班 班 [ban1] /class/
幫 帮 [bang1] /to help/
男 男 [nan2] /male/
藍 蓝 [lan2] /blue/
星 星 [xing1] /star/
心 心 [xin1] /heart/
長 长 [chang2] /long/
長 长 [zhang3] /chief/
常 常 [chang2] /often/
張 张 [zhang1] /surname/
獎 奖 [jiang3] /prize/
桑 桑 [sang1] /mulberry/
校長 校长 [xiao4 zhang3] /headmaster/
校 校 [xiao4] /school/
"""


def lexicon():
    return hc.Lexicon(hc.parse_cedict(CEDICT.splitlines()))


class Parts(unittest.TestCase):
    def test_a_syllable_has_an_initial_a_medial_and_a_rime(self):
        for syllable, parts in {'zhu': ('z', 'u', ''), 'ban': ('b', '', 'an'), 'xin': ('x', 'i', 'en'),
                                'jun': ('j', 'v', 'en'), 'gun': ('g', 'u', 'en'), 'tie': ('t', 'i', 'eh'),
                                'yue': ('', 'v', 'eh'), 'liang': ('l', 'i', 'ang'), 'wo': ('', 'u', 'o'),
                                'er': ('', '', 'er'), 'liu': ('l', 'i', 'ou')}.items():
            self.assertEqual(cs.parts(hc.accent_key(syllable)), parts, syllable)

    def test_the_parts_go_together_again(self):
        syllables = ('a ai an ang ao e ei en er o ou yi ya ye yao you yan yin yang ying yong wu wa wo wai wei '
                     'wan wen wang weng yu yue yuan yun zhi zhu zhuang chong shuai jiong jue juan jun qu lv lve '
                     'nv bo po gui gun guo dui diu bing beng ri er').split()
        for syllable in syllables:
            key = hc.accent_key(syllable)
            self.assertEqual(cs.joined(*cs.parts(key)), key, syllable)


class Exchanges(unittest.TestCase):
    def of(self, right, wrong):
        lex = lexicon()
        return se.classify(se.keys_of(lex, right, 0, len(right)), se.keys_of(lex, wrong, 0, len(wrong)))

    def test_one_part_of_one_syllable(self):
        self.assertEqual(self.of('卡住', '卡出'), ('initial', 'z', 'c'))
        self.assertEqual(self.of('卡出', '卡住'), ('initial', 'c', 'z'))
        self.assertEqual(self.of('幫', '班'), ('rime', 'ang', 'an'))
        self.assertEqual(self.of('男', '藍'), ('initial', 'n', 'l'))

    def test_the_same_sound_is_no_exchange(self):
        self.assertEqual(self.of('出', '初'), 'same')
        self.assertEqual(self.of('星', '心'), 'same')
        self.assertEqual(self.of('祖', '住'), 'same')

    def test_more_than_one_part_or_more_than_one_syllable_is_more(self):
        self.assertEqual(self.of('男', '幫'), 'more')
        self.assertEqual(self.of('住班', '出幫'), 'more')

    def test_one_reading_with_the_same_sound_is_enough(self):
        self.assertEqual(self.of('長', '常'), 'same')
        self.assertEqual(self.of('長', '張'), 'same')
        self.assertEqual(self.of('張', '長'), 'same')

    def test_readings_that_name_two_exchanges_are_ambiguous(self):
        self.assertEqual(self.of('桑', '長'), 'ambiguous')

    def test_the_word_around_a_character_says_how_it_is_read(self):
        lex = lexicon()
        self.assertEqual(se.keys_of(lex, '校長', 1, 2), [('z|ang',)])
        self.assertEqual(self.of('桑', '校長'[1]), 'ambiguous')
        self.assertEqual(se.classify(se.keys_of(lex, '桑', 0, 1), se.keys_of(lex, '校長', 1, 2)),
                         ('initial', 's', 'z'))

    def test_a_character_without_a_reading_is_unknown(self):
        self.assertEqual(self.of('卡', '龘'), 'unknown')


class Count(unittest.TestCase):
    def count(self, *rows):
        return se.count(lexicon(), rows, deals=200)

    def test_the_two_directions_are_apart(self):
        out = self.count(('a', '我卡住了', '我卡出了'), ('b', '男', '藍'), ('b', '藍', '男'), ('a', '男', '藍'))
        self.assertEqual(out['cases'][('initial', 'z', 'c')]['n'], 1)
        self.assertNotIn(('initial', 'c', 'z'), out['cases'])
        self.assertEqual(out['cases'][('initial', 'n', 'l')]['n'], 2)
        self.assertEqual(out['cases'][('initial', 'n', 'l')]['corpora'], {'a': 1, 'b': 1})
        self.assertEqual(out['cases'][('initial', 'l', 'n')]['n'], 1)

    def test_the_same_pair_of_words_counts_once_in_a_corpus(self):
        out = self.count(('a', '男', '藍'), ('a', '男', '藍'), ('b', '男', '藍'))
        self.assertEqual(out['cases'][('initial', 'n', 'l')]['n'], 2)

    def test_a_run_with_another_number_of_characters_is_not_used(self):
        out = self.count(('a', '卡住了', '幫了'))
        self.assertEqual(out['cases'], {})
        self.assertEqual(out['runs']['other length'], 1)

    def test_spaces_in_the_reference_change_nothing(self):
        out = self.count(('a', '我 卡 住 了', '我卡出了'))
        self.assertEqual(out['cases'][('initial', 'z', 'c')]['n'], 1)

    def test_how_often_a_part_was_said(self):
        out = self.count(('a', '男男藍', '男藍藍'))
        self.assertEqual(out['said'][('initial', 'n')], 2)
        self.assertEqual(out['said'][('initial', 'l')], 1)
        self.assertEqual(out['syllables'], 3)

    def test_chance_is_counted_by_dealing_the_right_sides_anew(self):
        # one kind of run only: every deal gives the same count, so chance explains it all
        rows = [(c, '男', '藍') for c in 'abcdef']
        case = self.count(*rows)['cases'][('initial', 'n', 'l')]
        self.assertEqual((case['chance'], case['reached']), (6.0, 1.0))

    def test_the_conditions(self):
        good = {'n': 5, 'corpora': {'a': 4, 'b': 1}, 'chance': 0.2, 'reached': 0.001}
        self.assertTrue(se.comes_in(good))
        for change in ({'n': 4}, {'corpora': {'a': 5}}, {'reached': 0.0011}):
            self.assertFalse(se.comes_in(good | change), change)


class Price(unittest.TestCase):
    def out(self, n, chance=0.0):
        return {'cases': {('initial', 'z', 'c'): {'n': n, 'chance': chance}}, 'said': {('initial', 'z'): 1000},
                'syllables': 10_000, 'same': 200}

    def test_it_is_the_rarity_against_an_error_of_the_same_sound(self):
        # 2 in 1,000 against 2 in 100: a tenth
        self.assertAlmostEqual(se.price([self.out(2)], ('initial', 'z', 'c')), -2.303, places=3)
        self.assertAlmostEqual(se.price([self.out(3, 1.0)], ('initial', 'z', 'c')), -2.303, places=3)

    def test_it_is_never_above_the_price_of_a_merged_sound(self):
        self.assertEqual(se.price([self.out(500)], ('initial', 'z', 'c')), hc.PRIOR['tw-near'])


if __name__ == '__main__':
    unittest.main()
