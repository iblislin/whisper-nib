# Copyright 2026 Iblis Lin <iblis@apache.org>
# SPDX-License-Identifier: Apache-2.0
"""
Tests for the eval-set text metrics: normalise, CER, term recall and defects.

Run:  ~/venv/whisper-nib-314/bin/python tests/test_evalset_metrics.py -v

The metrics module is pure stdlib, so these tests need no audio or model
dependencies and touch no files.
"""
import os
import sys
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import sandboxed  # noqa: E402,F401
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


class StripFillersTest(unittest.TestCase):
    """References are typed without filler words (maintainer, 2026-12-11), so scoring drops
    the same fillers from both sides."""

    def test_interjections_go_anywhere(self):
        self.assertEqual(metrics.strip_fillers('嗯，我覺得呃可以欸'), '，我覺得可以')
        self.assertEqual(metrics.strip_fillers('喔，好啊'), '，好')

    def test_every_listed_interjection_goes(self):
        for ch in metrics.INTERJECTIONS:
            self.assertEqual(metrics.strip_fillers(f'a{ch}b'), 'ab', ch)

    def test_hedge_before_a_pause_goes(self):
        self.assertEqual(metrics.strip_fillers('那個，我們開始'), '，我們開始')
        self.assertEqual(metrics.strip_fillers('我們就是，要改'), '我們，要改')
        self.assertEqual(metrics.strip_fillers('然後、再來'), '、再來')

    def test_every_pause_mark_counts_and_survives(self):
        # the fullwidth comma the recogniser writes, ASCII ones, the ellipsis; the mark itself
        # is left alone (normalise() drops punctuation later)
        for mark in ('，', ',', '、', ';', '；', '…', '...'):
            self.assertEqual(metrics.strip_fillers(f'就是{mark}好'), f'{mark}好', mark)

    def test_repeated_hedge_goes(self):
        self.assertEqual(metrics.strip_fillers('那個那個我要說'), '我要說')
        self.assertEqual(metrics.strip_fillers('就是就是這樣'), '這樣')

    def test_hedge_as_a_real_word_stays(self):
        for text in ('那個人是誰', '就是這樣', '然後我們走', '這個月', '我要那個杯子'):
            self.assertEqual(metrics.strip_fillers(text), text)

    def test_empty_and_plain_text_unchanged(self):
        self.assertEqual(metrics.strip_fillers(''), '')
        self.assertEqual(metrics.strip_fillers('今天天氣很好'), '今天天氣很好')

    def test_lists_can_be_overridden(self):
        self.assertEqual(metrics.strip_fillers('嗯那個，好', interjections='', hedges=()),
                         '嗯那個，好')
        self.assertEqual(metrics.strip_fillers('嗯那個，好', interjections='嗯', hedges=()),
                         '那個，好')


class CerFillersTest(unittest.TestCase):
    def test_fillers_in_hyp_only_cost_nothing(self):
        self.assertEqual(metrics.cer_without_fillers('今天天氣很好', '嗯，今天天氣呃很好'), (0, 6))

    def test_fillers_in_both_are_dropped_from_both(self):
        self.assertEqual(metrics.cer_without_fillers('嗯今天好', '嗯今天好'), (0, 3))

    def test_plain_cer_still_counts_them(self):
        self.assertEqual(metrics.cer('今天天氣很好', '嗯，今天天氣呃很好'), (2, 6))

    def test_empty_reference_after_stripping(self):
        self.assertEqual(metrics.cer_without_fillers('嗯', '啊哦'), (0, 0))

    def test_real_errors_still_count(self):
        self.assertEqual(metrics.cer_without_fillers('今天天氣很好', '嗯今天天汽很好'), (1, 6))


class EditDistanceTest(unittest.TestCase):
    def test_distance_on_raw_strings(self):
        self.assertEqual(metrics.edit_distance('abc', 'abd'), 1)
        self.assertEqual(metrics.edit_distance('今天好。', '今天好'), 1)
        self.assertEqual(metrics.edit_distance('', 'ab'), 2)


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
