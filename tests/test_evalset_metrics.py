# Copyright 2026 Iblis Lin <iblis@apache.org>
# SPDX-License-Identifier: Apache-2.0
"""
Tests for the eval-set text metrics: normalise, CER, term recall and defects.

Run:  ~/venv/whisper-writer/bin/python tests/test_evalset_metrics.py -v

The metrics module is pure stdlib, so these tests need no audio or model
dependencies and touch no files.
"""
import os
import sys
import unittest

REPO = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(REPO, 'src'))

from whisperwriter.evalset import metrics


class NormaliseTest(unittest.TestCase):
    def test_drops_punctuation_and_whitespace(self):
        self.assertEqual(metrics.normalise('我用 glab 開了 MR。'), '我用glab開了mr')

    def test_folds_fullwidth_latin(self):
        self.assertEqual(metrics.normalise('ＧＬＡＢ　ＭＲ'), 'glabmr')

    def test_keeps_digits_and_symbols(self):
        self.assertEqual(metrics.normalise('v1.2 + $5'), 'v12+$5')


class CerTest(unittest.TestCase):
    def test_cer_ignores_punct_space_width(self):
        self.assertEqual(metrics.cer('我用 glab 開了 MR。', '我用glab開了MR'), (0, 10))

    def test_cer_counts_substitution(self):
        self.assertEqual(metrics.cer('開snippet', '開snipe'), (2, 8))

    def test_cer_empty_reference_returns_zero_length(self):
        self.assertEqual(metrics.cer('。 ', 'ab c'), (3, 0))


class TermHitsTest(unittest.TestCase):
    def test_term_hits(self):
        self.assertEqual(
            metrics.term_hits('glab snippet 和 glab', 'GLAB snippet', ['glab', 'snippet']),
            (2, 3))

    def test_term_matches_across_spacing(self):
        self.assertEqual(
            metrics.term_hits('glab snippet', 'glabsnippet', ['glab snippet']), (1, 1))

    def test_absent_terms_contribute_nothing(self):
        self.assertEqual(
            metrics.term_hits('glab 開', 'glab', ['snippet', 'glab']), (1, 1))

    def test_hit_is_capped_by_hypothesis_count(self):
        self.assertEqual(metrics.term_hits('glab glab', 'glab', ['glab']), (1, 2))

    def test_term_that_normalises_to_nothing_is_ignored(self):
        self.assertEqual(metrics.term_hits('glab', 'glab', ['。']), (0, 0))


class DefectsTest(unittest.TestCase):
    def test_defects(self):
        self.assertEqual(metrics.defects('然後我們然後我們然後我們然後我們')['loop'], 1)
        self.assertEqual(metrics.defects('正常一句話'), {'fffd': 0, 'loop': 0})
        self.assertEqual(metrics.defects('a�b')['fffd'], 1)

    def test_loop_needs_four_repeats(self):
        self.assertEqual(metrics.defects('然後我們然後我們然後')['loop'], 0)

    def test_loop_needs_four_chars(self):
        self.assertEqual(metrics.defects('abcabcabcabc')['loop'], 0)


if __name__ == '__main__':
    unittest.main()
