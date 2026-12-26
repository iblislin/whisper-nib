# Copyright 2026 Iblis Lin <iblis@apache.org>
# SPDX-License-Identifier: Apache-2.0
"""
The filters of tools/teacher_sentences.py (#223), which need no model: script and Mainland
vocabulary, format, the N-character overlap index, exact and near dedup, the target-word check,
the stage order, the prompt seeds and the diversity measure.

Run:  ~/venv/whisper-writer/bin/python -m unittest tests.test_teacher_sentences
"""
import os
import sys
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import sandboxed  # noqa: E402,F401
import tempfile
import unittest

REPO = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(REPO, 'tools'))
sys.dont_write_bytecode = True

import teacher_sentences as t  # noqa: E402

# Every Chinese sentence in this file is made up for the test, never training text.

# A slice of OpenCC's own tables, in their format: 这 is Simplified-only; 干 lists itself among its
# Traditional candidates; 群 is not in its own candidates (羣) but is Taiwan's standard form;
# 霉 is listed as 黴 only, but Taiwan writes 發霉 (TAIWAN_STANDARD).
ST = '这\t這\n干\t幹 乾 干\n群\t羣\n表\t表 錶\n霉\t黴\n'
TWV = '羣\t群\n'


def table():
    with tempfile.TemporaryDirectory() as d:
        with open(os.path.join(d, 'STCharacters.txt'), 'w', encoding='utf-8') as f:
            f.write(ST)
        with open(os.path.join(d, 'TWVariants.txt'), 'w', encoding='utf-8') as f:
            f.write(TWV)
        return t.load_simplified_only(d)


class ScriptCheck(unittest.TestCase):
    def setUp(self):
        self.simp = table()

    def test_only_characters_missing_from_their_own_candidates_are_simplified(self):
        self.assertEqual(self.simp, {'这': '這'})

    def test_simplified_glyph_drops_the_sentence(self):
        self.assertEqual(t.script_check('我们这次先这样', self.simp), ('script:simplified', '这'))

    def test_shared_characters_pass(self):
        # 干, 群 and 表 are correct Traditional; a per-character s2t round trip would flag 干 and 群
        self.assertIsNone(t.script_check('這群人在表演，干卿底事', self.simp))

    def test_mainland_term_in_traditional_glyphs_drops_the_sentence(self):
        self.assertEqual(t.script_check('這個視頻的分辨率太低', self.simp),
                         ('script:mainland', '視頻 分辨率'))

    def test_mainland_terms_found_in_the_pilot(self):
        # 入職 and 網遊 slipped through the pilot's first list (maintainer's review)
        for text, term in (('他下週一正式入職', '入職'), ('週末都在玩網遊', '網遊'),
                           ('這波廣告的轉化率很低', '轉化率'), ('我們先跟廠商對接 API', '對接'),
                           ('營銷活動下週開始', '營銷')):
            with self.subTest(text=text):
                self.assertEqual(t.script_check(text, self.simp), ('script:mainland', term))

    def test_taiwan_text_containing_a_mainland_term_in_a_known_context_passes(self):
        self.assertIsNone(t.script_check('他負責經營銷售通路', self.simp))
        self.assertIsNone(t.script_check('全世界面臨同樣的問題', self.simp))
        self.assertEqual(t.script_check('世界面臨的問題寫在界面上', self.simp),
                         ('script:mainland', '界面'))

    def test_taiwan_word_containing_an_excluded_mainland_word_passes(self):
        self.assertIsNone(t.script_check('這個演算法跑得很慢', self.simp))


class FormatCheck(unittest.TestCase):
    def test_plain_spoken_sentence_passes(self):
        self.assertIsNone(t.format_check('明天早上十點開會，記得帶筆電。'))

    def test_english_terms_are_fine(self):
        self.assertIsNone(t.format_check('這個 merge request 我晚點再看。'))

    def test_rejections(self):
        cases = {
            '1. 我明天會早到。': 'format:numbered',
            '- 我明天會早到。': 'format:numbered',
            '以下是八個句子：': 'format:chatter',
            '這些句子都用到了早到這個詞': 'format:chatter',
            '下面是我的回答，請參考：': 'format:chatter',
            '如果你 cứ 這樣一直早到就好了': 'format:foreign-script',
            '**我明天會早到**': 'format:markup',
            '早到了。': 'format:length',
            '我' * 81: 'format:length',
            'Please deploy the new build to staging and production today 我們明天早到': 'format:not-mostly-han',
            '「我明天一定會早到喔」': 'format:quoted',
            '我明天會早到。你呢？我也是。': 'format:several-sentences',
        }
        for text, reason in cases.items():
            with self.subTest(text=text):
                self.assertEqual(t.format_check(text), reason)

    def test_ordinary_words_that_open_a_model_answer_are_not_chatter(self):
        # 好的 and 希望 dropped 152 good sentences in the pilot's first run
        self.assertIsNone(t.format_check('好的，我明天會早到。'))
        self.assertIsNone(t.format_check('我希望大家明天都能早到。'))

    def test_one_final_question_or_exclamation_is_one_sentence(self):
        self.assertIsNone(t.format_check('你明天會不會早到啊？'))
        self.assertIsNone(t.format_check('太好了，大家都早到了！'))


class MoeOverlap(unittest.TestCase):
    def setUp(self):
        self.idx = t.MoeIndex(['春眠不覺曉，處處聞啼鳥。夜來風雨聲'], 8)

    def test_eight_consecutive_characters_overlap_across_punctuation(self):
        self.assertTrue(self.idx.overlaps('他說春眠不覺曉處處聞了'))

    def test_seven_do_not(self):
        self.assertFalse(self.idx.overlaps('他說春眠不覺曉處了'))

    def test_short_text_never_overlaps(self):
        self.assertFalse(self.idx.overlaps('春眠'))


class Dedup(unittest.TestCase):
    def test_exact_after_punctuation_and_space_removed(self):
        d = t.NearDedup(0.7)
        self.assertIsNone(d.check('我明天會早到，你呢？'))
        self.assertEqual(d.check('我明天會早到 你呢'), 'dedup:exact')

    def test_near_duplicate(self):
        d = t.NearDedup(0.7)
        self.assertIsNone(d.check('我們明天早上九點在公司門口集合，不要遲到'))
        self.assertEqual(d.check('我們明天早上九點在公司門口集合，不要遲到喔'), 'dedup:near')

    def test_different_sentences_are_kept(self):
        d = t.NearDedup(0.7)
        self.assertIsNone(d.check('我們明天早上九點在公司門口集合'))
        self.assertIsNone(d.check('晚餐想吃火鍋還是拉麵，你決定'))


class TargetCheck(unittest.TestCase):
    def test_present_and_used(self):
        self.assertIsNone(t.target_check('這位詩人最近出了新書', '詩人', '私人'))

    def test_absent(self):
        self.assertEqual(t.target_check('這位作家最近出了新書', '詩人', '私人'), 'target:absent')

    def test_talked_about_as_a_word(self):
        for text in ('你說的是「詩人」嗎', '詩人這個詞我常唸錯', '是詩人，不是那個'):
            with self.subTest(text=text):
                self.assertEqual(t.target_check(text, '詩人', '私人'),
                                 'target:mentioned-as-word')

    def test_partner_present(self):
        self.assertEqual(t.target_check('這位詩人很少談私人的事', '詩人', '私人'),
                         'target:partner-present')


class Stages(unittest.TestCase):
    def test_order_and_first_reason_wins(self):
        rec = {'id': 'x', 'seed': 1, 'target': '詩人', 'partner': '私人', 'content': '\n'.join([
            '这位詩人很有名',                 # script beats target
            '1. 這位詩人很有名，大家都認識',      # format
            '這位詩人很有名，大家都認識他',       # kept
            '這位詩人很有名，大家都認識他。',     # dedup (exact)
            '這位作家很有名，大家都認識他喔',     # target absent
        ])}
        got = [r for _, _, r in t.run_filters([rec], {'这': '這'}, None)]
        self.assertEqual(got, ['script:simplified', 'format:numbered', None, 'dedup:exact',
                               'target:absent'])

    def test_moe_runs_before_dedup(self):
        idx = t.MoeIndex(['春眠不覺曉處處聞啼鳥'], 8)
        rec = {'id': 'x', 'seed': 1, 'target': '詩人', 'partner': '私人',
               'content': '詩人說春眠不覺曉處處聞啼鳥\n詩人說春眠不覺曉處處聞啼鳥'}
        got = [r for _, _, r in t.run_filters([rec], {}, idx)]
        self.assertEqual(got, ['moe:overlap', 'moe:overlap'])


class Prompts(unittest.TestCase):
    def test_both_words_of_every_pair_are_targets(self):
        ts = t.targets()
        self.assertEqual(len(ts), 2 * len(t.PAIRS))
        self.assertIn(('私人', '詩人'), ts)

    def test_seeds_are_fixed_by_the_master_seed(self):
        a = t.make_prompts(2, 8, 223)
        self.assertEqual(a, t.make_prompts(2, 8, 223))
        self.assertNotEqual([p['seed'] for p in a], [p['seed'] for p in t.make_prompts(2, 8, 1)])

    def test_prompt_names_target_and_forbids_partner(self):
        p = t.make_prompts(1, 8, 0)[0]
        user = p['messages'][1]['content']
        self.assertIn(f"「{p['target']}」", user)
        self.assertIn(f"不要用到「{p['partner']}」", user)


class Diversity(unittest.TestCase):
    def test_distinct_over_all_character_4grams(self):
        self.assertEqual(t.char4_diversity(['一二三四五', '一二三四']), (2, 3))


if __name__ == '__main__':
    unittest.main()
