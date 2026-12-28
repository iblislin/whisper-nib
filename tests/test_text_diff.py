# Copyright 2026 Iblis Lin <iblis@apache.org>
# SPDX-License-Identifier: Apache-2.0
"""
#106: the diff between the recognised text and the correction (whispernib/text_diff.py).
Pure text, no Qt. A range is (start, end) in characters, end excluded.

Run: ~/venv/whisper-nib-314/bin/python -m unittest tests.test_text_diff
"""
import os
import sys
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import sandboxed  # noqa: E402,F401
import difflib
import os
import random
import sys
import unittest
from unittest import mock

REPO = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(REPO, 'src'))

from whispernib import text_diff  # noqa: E402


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


class Text(str):
    """A text that counts how often one of its words is compared with another."""

    def __getitem__(self, place):
        return Text(super().__getitem__(place))

    def __eq__(self, other):
        Counted.steps += 1
        return str.__eq__(self, other)

    def __ne__(self, other):
        Counted.steps += 1
        return str.__ne__(self, other)

    __hash__ = str.__hash__


class Counted(difflib.SequenceMatcher):
    """Counts the pairs of equal tokens that the matcher walks over: its time, whatever the computer."""
    steps = 0

    def find_longest_match(self, alo=0, ahi=None, blo=0, bhi=None):
        ahi = len(self.a) if ahi is None else ahi
        Counted.steps += sum(len(self.b2j.get(self.a[i], ())) for i in range(alo, ahi))
        return super().find_longest_match(alo, ahi, blo, bhi)


def as_it_was(old, new):
    """`diff_ranges` with every token compared with every token, as for every length before #508."""
    with mock.patch.object(text_diff, 'WORK_LIMIT', float('inf')):
        return text_diff.diff_ranges(old, new)


class AVeryLongText(unittest.TestCase):
    """#508: the choice of a record of 18,900 characters held the window for 5 s."""
    LENGTH = 20000
    MOST = 600_000      # steps. That pause was about 15 million; this is about 0.2 s of the same computer
    SENTENCE = '今天的會議把時程往後移了兩個星期，請大家看一下。'

    def texts(self):
        pick = random.Random(508)
        common = [chr(0x4E00 + 37 * n) for n in range(600)]
        weights = [1 / (n + 3) for n in range(len(common))]
        spoken = ''.join('，' if n % 12 == 11 else c for n, c in
                         enumerate(pick.choices(common, weights, k=self.LENGTH)))
        english = ' '.join(pick.choices(['the', 'a', 'of', *(f'word{n}' for n in range(800))],
                                        [60, 40, 40] + [1] * 800, k=self.LENGTH // 6))
        return {'one sentence again and again': (self.SENTENCE * 900)[:self.LENGTH], 'spoken': spoken,
                'English': english, 'no punctuation': spoken.replace('，', '')}

    def edited(self, text, places):
        out = list(text)
        for place in places:
            out[place] = '器'
        return ''.join(out)

    def steps(self, old, new):
        Counted.steps = 0
        with mock.patch.object(text_diff.difflib, 'SequenceMatcher', Counted):
            found = text_diff.diff_ranges(Text(old), Text(new))
        return found, Counted.steps

    def test_no_comparison_of_it_costs_more_than_a_moment(self):
        other = self.edited(self.SENTENCE[::-1] * 900, ())[:self.LENGTH]
        for name, text in self.texts().items():
            spread = range(500, len(text), 1000)
            for what, new in (('the same', text), ('one character', self.edited(text, [9000])),
                              ('many places', self.edited(text, spread)), ('another text', other), ('empty', '')):
                with self.subTest(name, what=what):
                    self.assertLessEqual(self.steps(text, new)[1], self.MOST)

    def test_control_the_whole_comparison_costs_far_more(self):
        text = self.SENTENCE * 200
        with mock.patch.object(text_diff, 'WORK_LIMIT', float('inf')):
            _found, steps = self.steps(text, self.edited(text, [2000]))
        self.assertGreater(steps * (self.LENGTH / len(text)) ** 2, 10 * self.MOST)

    def test_what_was_changed_is_marked_and_nothing_else(self):
        texts = self.texts()
        for name in ('one sentence again and again', 'spoken', 'no punctuation'):
            text = texts[name]
            # (of two equal characters side by side, either can be the one that went)
            places = [p for p in range(500, 18000, 700) if text[p] not in (text[p - 1], text[p + 1])]
            self.assertGreater(len(places), 20)
            with self.subTest(name):
                old, new = text_diff.diff_ranges(text, self.edited(text, places))
                self.assertEqual(old, [(p, p + 1) for p in places])
                self.assertEqual(new, old)
                added = text[:3000] + '器器' + text[3000:12000] + text[12004:]
                self.assertEqual(text_diff.diff_ranges(text, added), ([(12000, 12004)], [(3000, 3002)]))

    def test_two_texts_with_little_in_common_are_marked_whole(self):
        text, other = self.texts()['spoken'], 'x y ' * 5000 + '，' * 9000
        with mock.patch.object(text_diff, 'WORK_LIMIT', 20_000):
            self.assertEqual(text_diff.diff_ranges(text, other), ([(0, len(text))], [(0, len(other))]))

    def test_what_the_way_for_long_texts_leaves_unmarked_is_the_same(self):
        pick = random.Random(1986)
        for _ in range(400):
            old, new = (pick.choices('abcd', k=pick.randrange(0, 30)) for _ in range(2))
            i = j = 0
            for i1, i2, j1, j2 in [*text_diff._few_changes(old, new), (len(old), len(old), len(new), len(new))]:
                self.assertEqual(old[i:i1], new[j:j1], (old, new))
                self.assertTrue(i1 < i2 or j1 < j2 or i1 == len(old), 'no empty run')
                i, j = i2, j2

    def test_an_ordinary_text_is_marked_as_before(self):
        pick, texts = random.Random(106), self.texts()
        compared = 0
        for name, text in texts.items():
            for _ in range(60):
                length = pick.randrange(1, 1500)        # five minutes of speech
                old = text[(start := pick.randrange(len(text) - length)):start + length]
                new = list(old)
                for _ in range(pick.randrange(0, 12)):
                    place = pick.randrange(len(new) + 1)
                    new[place:place + pick.randrange(0, 4)] = pick.choices('的器我，x ', k=pick.randrange(0, 4))
                new = ''.join(new)
                compared += old != new
                self.assertEqual(text_diff.diff_ranges(old, new), as_it_was(old, new), (name, old, new))
        self.assertGreater(compared, 150)


if __name__ == '__main__':
    unittest.main()
