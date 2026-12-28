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


class Counted(getattr(text_diff, '_Matcher', difflib.SequenceMatcher)):
    """Counts the tokens and the pairs of equal ones that the matcher walks over: its time, whatever the computer."""
    steps = 0

    def find_longest_match(self, alo=0, ahi=None, blo=0, bhi=None):
        ahi = len(self.a) if ahi is None else ahi
        Counted.steps += ahi - alo + sum(len(self.b2j.get(self.a[i], ())) for i in range(alo, ahi))
        return super().find_longest_match(alo, ahi, blo, bhi)


def as_it_was(old, new):
    """`diff_ranges` with every token compared with every token, as for every length before #508."""
    with mock.patch.multiple(text_diff, WORK_LIMIT=float('inf'), SCAN_LIMIT=float('inf')):
        return text_diff.diff_ranges(old, new)


class AVeryLongText(unittest.TestCase):
    """#508: the choice of a record of 18,900 characters held the window for 5 s."""
    LENGTH = 20000
    MOST = 750_000     # steps. That pause was about 15 million; this is about 0.2 s of the same computer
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
        with mock.patch.object(text_diff, '_Matcher', Counted):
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

    def test_a_long_list_with_other_marks_between_its_words(self):
        """Hardly two words are equal, so there are few pairs; but the matcher found one word at a time and walked
        over the rest each time: 2 to 16 s."""
        han = [chr(0x4E00 + n) for n in range(self.LENGTH // 2)]
        for name, words in (('Han', han), ('Latin', [f'w{n:04}' for n in range(self.LENGTH // 6)])):
            with self.subTest(name):
                (old, new), steps = self.steps('，'.join(words), '。'.join(words))
                self.assertLessEqual(steps, self.MOST)
                size = len(words[0])
                self.assertEqual(old, [(at, at + 1) for at in range(size, len('，'.join(words)), size + 1)])
                self.assertEqual(new, old)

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

    def test_an_hour_with_every_twentieth_character_changed_is_marked_place_by_place(self):
        """Up to 0.5.0-rc.5 200 changed places used up the work, and all between the first and the last was one
        mark."""
        pick, text = random.Random(5), self.texts()['spoken']
        places = sorted(pick.sample(range(self.LENGTH), self.LENGTH // 20))
        (old, new), steps = self.steps(text, self.edited(text, places))
        self.assertLessEqual(steps, self.MOST)
        self.assertGreater(len(old), 0.8 * len(places))      # (neighbours are one mark)
        self.assertLess(max(end - start for start, end in old), 12)
        self.assertLess(sum(end - start for start, end in old), 1.05 * len(places))
        self.assertEqual(len(new), len(old))

    def test_a_sentence_that_is_the_same_is_not_marked_whatever_else_changed(self):
        """Beyond every limit: all sentences but every third one are others."""
        pick, common = random.Random(3), [chr(0x4E00 + 37 * n) for n in range(600)]

        def sentence():
            return ''.join(pick.choices(common, k=20)) + '。'
        kept = [sentence() for _ in range(300)]
        old, new = (''.join(one + sentence() + sentence() for one in kept) for _ in range(2))
        with mock.patch.object(text_diff, 'PARTS_LIMIT', 1000):
            for text, ranges in zip((old, new), text_diff.diff_ranges(old, new)):
                marked = set()
                for start, end in ranges:
                    marked.update(range(start, end))
                free = sum(marked.isdisjoint(range(at, at + 20)) for at in range(0, len(text), 63))
                self.assertGreaterEqual(free, 298)

    def test_a_text_that_repeats_itself_is_marked_as_far_as_the_work_goes(self):
        """No row of its words comes only once, so nothing is surely the same."""
        text = self.texts()['one sentence again and again']
        places = random.Random(7).sample(range(self.LENGTH), self.LENGTH // 20)
        old, _new = text_diff.diff_ranges(text, self.edited(text, places))
        self.assertGreater(len(old), 300)

    def test_two_texts_with_little_in_common_are_marked_whole(self):
        text, other = self.texts()['spoken'].replace('，', ''), 'x y ' * 5000 + '，' * 9000
        self.assertEqual(text_diff.diff_ranges(text, other), ([(0, len(text))], [(0, len(other))]))

    def test_what_the_way_for_long_texts_leaves_unmarked_is_the_same(self):
        """And with work enough no comparison marks less (against the table of all pairs)."""
        def least(old, new):
            row = list(range(len(new) + 1))
            for i, word in enumerate(old, 1):
                last, row[0] = row[0], i
                for j, other in enumerate(new, 1):
                    last, row[j] = row[j], last if word == other else 1 + min(row[j], row[j - 1])
            return row[-1]
        pick, shortest = random.Random(1986), 0
        for number in range(1200):
            letters = pick.choice(['abcd', 'abcdefghijklmnopqrstuvwxyz'])
            old = pick.choices(letters, k=pick.randrange(0, 40))
            new = pick.choices(letters, k=pick.randrange(0, 40)) if number % 2 else [
                other for word in old for other in pick.choice([word] * 8 + ['', word + 'x', 'y'])]
            for limit in (1_000_000, 60, 0):        # enough, soon used up, none
                with mock.patch.multiple(text_diff, PARTS_LIMIT=limit,STEP=min(limit, 20)):
                    runs = text_diff._in_parts(old, new)
                i = j = marked = 0
                before = None
                for i1, i2, j1, j2 in runs:
                    self.assertEqual(old[i:i1], new[j:j1], (old, new, limit))
                    self.assertTrue(i1 < i2 or j1 < j2, 'no empty run')
                    self.assertNotEqual((i1, j1), before, 'two that touch are one')
                    marked += i2 - i1 + j2 - j1
                    before = i, j = i2, j2
                self.assertEqual(old[i:], new[j:], (old, new, limit))
                if limit > 60 and not {*text_diff._once(old, 4)} & {*text_diff._once(new, 4)}:      # (no anchor)
                    self.assertEqual(marked, least(old, new), (old, new))
                    shortest += 1
        self.assertGreater(shortest, 200)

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
