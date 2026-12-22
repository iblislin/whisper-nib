# Copyright 2026 Iblis Lin <iblis@apache.org>
# SPDX-License-Identifier: Apache-2.0
"""
The parts of tools/zh_lm_pilot.py that need no model and no pinyin library: the Taiwan-accent
syllable mergers, the common-character filter, the convention pairs that are never made into
items, and the Wilson interval.

Run:  ~/venv/whisper-nib-314/bin/python -m unittest tests.test_zh_lm_pilot
"""
import os
import sys
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import sandboxed  # noqa: E402,F401
import unittest

REPO = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(REPO, 'tools'))
sys.dont_write_bytecode = True

import zh_lm_pilot as z  # noqa: E402


class TaiwanAccentMergers(unittest.TestCase):
    def test_retroflex_initials_merge_with_flat_ones(self):
        self.assertEqual(z.tw_near('zhi'), {'zi'})
        self.assertEqual(z.tw_near('ci'), {'chi'})
        self.assertEqual(z.tw_near('shang'), {'sang'})

    def test_ing_in_and_eng_en_finals_merge(self):
        self.assertEqual(z.tw_near('qing'), {'qin'})
        self.assertEqual(z.tw_near('fen'), {'feng'})

    def test_both_mergers_combine(self):
        self.assertEqual(z.tw_near('zheng'), {'zeng', 'zhen', 'zen'})

    def test_weak_mergers_and_an_ang_are_not_included(self):
        self.assertEqual(z.tw_near('nan'), set())
        self.assertEqual(z.tw_near('lang'), set())
        self.assertEqual(z.tw_near('fu'), set())

    def test_syllable_itself_is_excluded(self):
        self.assertNotIn('zhi', z.tw_near('zhi'))


class CommonCharacters(unittest.TestCase):
    def test_big5_level_one_only(self):
        self.assertTrue(z.common_char('\u4e00'))       # 一, Big5 A440 (first level-1 character)
        self.assertTrue(z.common_char('\u932f'))       # 錯, Big5 BFF9
        self.assertFalse(z.common_char('\u4e2c'))      # 丬: not in Big5
        self.assertFalse(z.common_char('a'))
        self.assertFalse(z.common_char('\uff0c'))      # fullwidth comma: Big5 A141, a symbol

    def test_level_two_character_is_rejected(self):
        self.assertFalse(z.common_char('\u4e42'))      # 乂: Big5 C940, the first level-2 character


class Conventions(unittest.TestCase):
    def test_pronoun_and_particle_groups_are_conventions(self):
        self.assertIn('\u5979', z.CONVENTION['\u4ed6'])   # 她 for 他
        self.assertIn('\u5f97', z.CONVENTION['\u7684'])   # 得 for 的

    def test_unrelated_character_has_no_convention_group(self):
        self.assertNotIn('\u932f', z.CONVENTION)          # 錯


class Wilson(unittest.TestCase):
    def test_interval_contains_the_estimate(self):
        p, lo, hi = z.wilson(90, 100)
        self.assertAlmostEqual(p, 90.0)
        self.assertLess(lo, 90.0)
        self.assertGreater(hi, 90.0)
        self.assertAlmostEqual(lo, 82.6, places=1)
        self.assertAlmostEqual(hi, 94.5, places=1)

    def test_empty_sample(self):
        self.assertEqual(z.wilson(0, 0), (None, None, None))


if __name__ == '__main__':
    unittest.main()
