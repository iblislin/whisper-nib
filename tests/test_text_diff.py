# Copyright 2026 Iblis Lin <iblis@apache.org>
# SPDX-License-Identifier: Apache-2.0
"""
#106: the diff between the recognised text and the correction (whisperwriter/text_diff.py).
Pure text, no Qt. A range is (start, end) in characters, end excluded.

Run: ~/venv/whisper-nib-314/bin/python -m unittest tests.test_text_diff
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

from whisperwriter import text_diff  # noqa: E402


def pieces(text, ranges):
    """The text under each range, so a test reads as words, not offsets."""
    return [text[start:end] for start, end in ranges]


class Tokenise(unittest.TestCase):
    def words(self, text):
        return [text[start:end] for start, end in text_diff.tokenise(text)]

    def test_each_han_character_is_a_token(self):
        self.assertEqual(self.words('今天天氣'), ['今', '天', '天', '氣'])

    def test_a_latin_word_or_number_is_one_token(self):
        self.assertEqual(self.words('hello World2 42'),
                         ['hello', ' ', 'World2', ' ', '42'])

    def test_whitespace_and_punctuation_are_a_token_each(self):
        self.assertEqual(self.words('a,,  b\n'), ['a', ',', ',', ' ', ' ', 'b', '\n'])

    def test_mixed_zh_and_en(self):
        self.assertEqual(self.words('用Python寫程式'),
                         ['用', 'Python', '寫', '程', '式'])

    def test_the_offsets_cover_the_characters_they_name(self):
        text = '我用 GPU，好'
        self.assertEqual(text_diff.tokenise(text)[3], (3, 6))      # GPU


class DiffRanges(unittest.TestCase):
    def diff(self, old, new):
        old_ranges, new_ranges = text_diff.diff_ranges(old, new)
        return pieces(old, old_ranges), pieces(new, new_ranges)

    def test_identical_texts_mark_nothing(self):
        self.assertEqual(text_diff.diff_ranges('今天天氣很好', '今天天氣很好'), ([], []))

    def test_both_empty_mark_nothing(self):
        self.assertEqual(text_diff.diff_ranges('', ''), ([], []))

    def test_a_han_replace_marks_both_sides(self):
        self.assertEqual(self.diff('今天天氣很好', '今天天器很好'), (['氣'], ['器']))

    def test_a_replaced_run_is_one_range(self):
        self.assertEqual(text_diff.diff_ranges('我要吃蘋果', '我要吃香蕉'),
                         ([(3, 5)], [(3, 5)]))

    def test_an_english_word_replace_marks_the_whole_word(self):
        self.assertEqual(self.diff('use whisper here', 'use whispers here'),
                         (['whisper'], ['whispers']))

    def test_an_insertion_marks_only_the_new_side(self):
        old_ranges, new_ranges = text_diff.diff_ranges('今天很好', '今天天氣很好')
        self.assertEqual(old_ranges, [])
        self.assertEqual(pieces('今天天氣很好', new_ranges), ['天氣'])

    def test_a_deletion_marks_only_the_old_side(self):
        old_ranges, new_ranges = text_diff.diff_ranges('今天天氣很好', '今天很好')
        self.assertEqual(pieces('今天天氣很好', old_ranges), ['天氣'])
        self.assertEqual(new_ranges, [])

    def test_mixed_zh_and_en(self):
        self.assertEqual(self.diff('我用拍森寫程式', '我用Python寫程式'),
                         (['拍森'], ['Python']))

    def test_punctuation_is_a_unit(self):
        self.assertEqual(self.diff('你好,世界', '你好，世界'), ([','], ['，']))

    def test_a_whitespace_only_difference_marks_nothing(self):
        self.assertEqual(text_diff.diff_ranges('use GPU now', 'use  GPU now'), ([], []))
        self.assertEqual(text_diff.diff_ranges('你好 世界', '你好世界'), ([], []))
        self.assertEqual(text_diff.diff_ranges('a\nb', 'a b'), ([], []))

    def test_a_range_does_not_swallow_the_whitespace_around_it(self):
        self.assertEqual(self.diff('say hello now', 'say  goodbye  now'),
                         (['hello'], ['goodbye']))

    def test_whitespace_inside_a_changed_run_stays_in_one_range(self):
        old = 'the quick brown fox'
        new = 'the slow green fox'
        self.assertEqual(self.diff(old, new), (['quick brown'], ['slow green']))

    def test_one_side_empty_marks_the_other_whole(self):
        self.assertEqual(self.diff('', '你好'), ([], ['你好']))
        self.assertEqual(self.diff('你好', ''), (['你好'], []))

    def test_ranges_are_in_order_and_do_not_overlap(self):
        old = '一二三四五六七八九'
        new = '一2三四5六七八9'
        for ranges, text in zip(text_diff.diff_ranges(old, new), (old, new)):
            self.assertEqual(ranges, sorted(ranges))
            for (_, end), (start, _) in zip(ranges, ranges[1:]):
                self.assertLessEqual(end, start)
            for start, end in ranges:
                self.assertTrue(0 <= start < end <= len(text))


if __name__ == '__main__':
    unittest.main()
