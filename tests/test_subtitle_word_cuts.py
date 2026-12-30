# Copyright 2026 Iblis Lin <iblis@apache.org>
# SPDX-License-Identifier: Apache-2.0
"""
#492: a long cue or line without punctuation is cut between words, not inside one.

All sentences here are made up. Run: python -m unittest tests.test_subtitle_word_cuts
"""
import contextlib
import hashlib
import os
import random
import subprocess
import sys
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import sandboxed  # noqa: E402,F401
import unittest
from unittest import mock

REPO = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(REPO, 'src'))

from whispernib import homophone_candidates  # noqa: E402
from whispernib.transcripts import subtitles  # noqa: E402

WIDE = subtitles.MAX_LINES * subtitles.LINE_WIDTH
LONG = subtitles.MAX_CUE_S + 2.0      # seconds that need two cues

# (before, the thing that stays whole, after): the thing is in the middle, where the exact cut falls
MIDDLE = (
    ('我們明天早上要把舊的桌子搬到機房', '然後', '請大家幫忙把地上的電線整理好再回'),
    ('這次活動的所有商品價格全部都調整成', ' 3.2 折', '歡迎大家週末一起過來看看喜歡的'),
    ('下一步我們打算用 Kubernetes 來', '部署', '我們的服務這樣之後更新就比較方便很多了呢'),
)


def pieces(text, seconds=LONG):
    return [c.text for c in subtitles.shape_cue(0.0, seconds, text)]


class NoWords:
    """A dictionary without a word: every Han character is a word of its own."""
    MAX_LENGTH = 4

    def lines(self, word):
        return 0


def installed(get):
    """Another dictionary than the program's, as a new process would find it."""
    class Installed:
        def __init__(self):
            self.get = get
    return mock.patch.multiple(homophone_candidates, InstalledLexicon=Installed), \
        mock.patch.object(subtitles, '_installed', None, create=True)


@contextlib.contextmanager
def no_words(get=NoWords):
    first, second = installed(lambda: get())
    with first, second:
        yield


def centred(thing, side=12, filler='天'):
    """`thing` with the exact middle of the text inside it."""
    return filler * side + thing + filler * side


class Cuts(unittest.TestCase):
    def assert_whole(self, parts, thing):
        self.assertTrue(any(thing.strip() in part for part in parts), f'{thing!r} is cut: {parts}')

    def test_the_word_hou_of_ran_hou_stays_whole(self):
        self.check_middle(MIDDLE[0])

    def test_a_number_with_a_point_stays_whole(self):
        self.check_middle(MIDDLE[1])

    def test_the_word_bu_shu_stays_whole(self):
        self.check_middle(MIDDLE[2])

    def check_middle(self, example):
        before, thing, after = example
        text = before + thing + after
        exact = round(len(text) / 2)
        start = len(before) + len(thing) - len(thing.lstrip())
        self.assertTrue(start < exact < len(before + thing), 'control: the exact cut is not inside it')
        parts = pieces(text)
        self.assertEqual(len(parts), 2, parts)
        self.assert_whole(parts, thing)

    def test_a_line_is_not_broken_inside_a_word(self):
        text = '搬' * int(subtitles.LINE_WIDTH - 1) + '然後大家回去'
        lines = subtitles.wrap_lines(text)
        self.assert_whole(lines, '然後')
        self.assertTrue(all(subtitles.text_width(line) <= subtitles.LINE_WIDTH for line in lines), lines)

    def test_numbers_and_their_units_stay_whole(self):
        for thing in ('15 公分', '100 km/h', '-3.5%', '1,250,000 元', '2026 年', '12 月', '50 %',
                      '兩百公里', 'Kubernetes', '12:30'):
            with self.subTest(thing):
                self.assert_whole(pieces(centred(thing)), thing)
                # the old line break, after LINE_WIDTH, falls inside the thing
                text = '天' * (int(subtitles.LINE_WIDTH) - 1) + thing + '天' * 10
                self.assert_whole(subtitles.wrap_lines(text), thing)

    def test_a_date_is_cut_only_between_year_and_month(self):
        text = '天' * 17 + '2026 年 12 月' + '天' * 17
        parts = pieces(text)
        self.assert_whole(parts, '2026 年')
        self.assert_whole(parts, '12 月')

    def test_a_part_does_not_begin_with_a_particle(self):
        for before, particle, after in (
                ('大家都知道天下沒有白吃', '的', '午餐所以要努力工作'),
                ('我們昨天晚上把所有工作做完', '了', '今天早上大家可以休息')):
            text = before + particle + after
            with self.subTest(text):
                # the exact middle is before the particle
                text = text + '天' * (2 * len(before) - len(text))
                cuts = pieces(text)
                self.assertGreater(len(cuts), 1)
                self.assertFalse([part for part in cuts if part[0] in '的了嗎呢吧'], cuts)
                line = '天' * (int(subtitles.LINE_WIDTH) - len(before)) + before + particle + after
                self.assertNotEqual(subtitles.wrap_lines(line)[1][0], particle)

    def test_a_word_that_begins_with_such_a_character_may_come_first(self):
        text = '天' * 13 + '了解' + '天' * 11
        self.assertEqual(pieces(text), ['天' * 13, '了解' + '天' * 11])

    def test_after_punctuation_a_particle_may_come_first(self):
        text = '天' * 13 + '，' + '的' + '天' * 13
        self.assertEqual(pieces(text), ['天' * 13 + '，', '的' + '天' * 13])

    def test_a_sign_inside_latin_text_is_no_punctuation(self):
        for thing in ('.env', '.NET', 'abc.com/s?q=1', 'a.b,c!d', 'key:value'):
            with self.subTest(thing):
                # beside the middle, and the exact middle inside it
                self.assert_whole(pieces('請大家先打開' + thing + '檔案然後再把裡面的內容全部改成新的'), thing)
                self.assert_whole(pieces(centred(thing)), thing)
                self.assert_whole(subtitles.wrap_lines('請大家先打開' + thing + '檔案然後再把裡面的內容改成新的'), thing)

    def test_the_sign_after_latin_text_stays_punctuation(self):
        text = '天' * 9 + ' really? ' + '天' * 14
        self.assertEqual(pieces(text)[0], '天' * 9 + ' really?')

    def test_a_single_character_is_not_left_alone_on_a_line(self):
        with no_words():
            lines = subtitles.wrap_lines('龘' * (int(subtitles.LINE_WIDTH) + 1))
        self.assertEqual([len(line) for line in lines], [int(subtitles.LINE_WIDTH) - 1, 2])


class Limits(unittest.TestCase):
    def test_exactly_the_width_is_one_cue_and_one_more_is_two(self):
        self.assertEqual(len(pieces('天' * int(WIDE), 1.0)), 1)
        parts = pieces('天' * (int(WIDE) + 1), 1.0)
        self.assertEqual(len(parts), 2)
        self.assertTrue(all(subtitles.text_width(p) <= WIDE for p in parts))

    def test_exactly_the_time_is_one_cue_and_more_is_two(self):
        text = '我們回去吧' * 3
        self.assertEqual(len(pieces(text, subtitles.MAX_CUE_S)), 1)
        cues = subtitles.shape_cue(0.0, subtitles.MAX_CUE_S + 0.1, text)
        self.assertGreater(len(cues), 1)
        self.assertTrue(all(c.end - c.start <= subtitles.MAX_CUE_S + 1e-9 for c in cues))

    def test_exactly_one_line_and_one_more(self):
        line = int(subtitles.LINE_WIDTH)
        self.assertEqual(len(subtitles.wrap_lines('天' * line)), 1)
        lines = subtitles.wrap_lines('天' * (line + 1))
        self.assertEqual(len(lines), 2)
        self.assertTrue(all(subtitles.text_width(part) <= line for part in lines))

    def test_the_width_wins_over_a_very_long_word(self):
        word = 'a' * int(2 * WIDE + 1)
        parts = pieces('請看 ' + word, 1.0)
        self.assertTrue(all(subtitles.text_width(p) <= WIDE for p in parts), parts)
        self.assertEqual(''.join(parts).replace(' ', ''), '請看' + word)
        lines = subtitles.wrap_lines('a' * int(2 * subtitles.LINE_WIDTH + 2))
        self.assertEqual(subtitles.text_width(lines[0]), subtitles.LINE_WIDTH)


WORDS = ('我們', '然後', '部署', '服務', '大家', '電線', '整理', '的', '了', '請', '，', '。', ' Kubernetes ',
         ' 3.2 折', '15 公分', ' 100 km/h ', '2026 年', ' hello ', ' world ', ' example.com/a/b ', '12:30')


def mixed(seed, count=300):
    draw = random.Random(seed)
    for _ in range(count):
        text = ''.join(draw.choice(WORDS) for _ in range(draw.randint(1, 80))).strip()
        yield text, draw.uniform(0.5, 40.0)


class ManyMixedSentences(unittest.TestCase):
    def test_no_text_is_lost_or_doubled_and_the_times_rise(self):
        for text, seconds in mixed(492):
            cues = subtitles.shape_cue(5.0, 5.0 + seconds, text)
            rest = text
            for cue in cues:
                self.assertTrue(rest.lstrip().startswith(cue.text), (text, cue))
                rest = rest.lstrip()[len(cue.text):]
                self.assertEqual(''.join(subtitles.wrap_lines(cue.text)), cue.text)
            self.assertEqual(rest.strip(), '', text)
            self.assertEqual((cues[0].start, cues[-1].end), (5.0, 5.0 + seconds))
            for before, after in zip(cues, cues[1:]):
                self.assertLessEqual(before.end, after.start + 1e-9)
                self.assertLess(before.start, before.end)

    def test_every_cue_fits_the_limits(self):
        for text, seconds in mixed(493):
            seconds = min(seconds, subtitles.MAX_CUE_S / 2 * len(text))
            for cue in subtitles.shape_cue(0.0, seconds, text):
                self.assertLessEqual(subtitles.text_width(cue.text), WIDE, text)
                self.assertLessEqual(cue.end - cue.start, subtitles.MAX_CUE_S + 1e-6, text)


# Cues that are short enough or are cut at punctuation: (text, seconds, sha256 of the ASS file that
# the code of 8f3cf9e9, before #492, made of them; ASS holds the times and the line breaks)
UNCHANGED = (
    ('好', 3.0,
     '85e6a953d08f9fee'),
    ('', 3.0,
     '7e7ef2ae9200fc27'),
    ('Hello world.', 3.0,
     'ba574bee8ae578d2'),
    ('我們回去吧', 3.0,
     '9661392a3d71e84f'),
    ('天' * 30, 3.0,
     '5060957b9e557afa'),
    ('第一句話很長，第二句話也很長，第三句話更長。', 16.0,
     '5ddcdff37259a1e3'),
    ('前半段說完了，後半段接著說', 9.0,
     'ed960753cdebddd1'),
    ('And so, my fellow Americans, ask not what your country can do for you, '
     'ask what you can do for your country.', 12.0,
     '9f61f114dcb29d88'),
    ('天' * 30 + '。' + '地' * 30 + '！' + '人' * 30, 12.0,
     'c6ad86b963715f86'),
    ('天' * 30 + '，' + '地' * 30, 3.0,
     '0590c8ae5d1240fa'),
    ('Yes, it is. No; wait: really? ' * 6, 20.0,
     '9c869458dbe04e0d'),
)


class AsBefore(unittest.TestCase):
    def test_cues_that_are_short_or_have_punctuation_are_byte_for_byte_the_same(self):
        for text, seconds, digest in UNCHANGED:
            made = subtitles.encode('ass', subtitles.shape_cue(0.0, seconds, text))
            self.assertEqual(hashlib.sha256(made).hexdigest()[:16], digest, (text, seconds))

    def test_without_the_dictionary_file_the_cut_is_the_old_one_and_nothing_is_raised(self):
        text = '天' * 9 + '然後' + '天' * 9
        missing = homophone_candidates.InstalledLexicon(lambda: os.path.join(REPO, 'no such file'))
        first, second = installed(missing.get)
        with first, second:
            self.assertEqual(pieces(text)[0], '天' * 9 + '然')
        with mock.patch.dict(sys.modules, {'whispernib.homophone_candidates': None}), second:
            self.assertEqual(pieces(text)[0], '天' * 9 + '然')

    def test_importing_the_module_loads_no_dictionary(self):
        code = ('import sys; sys.path.insert(0, sys.argv[1]); from whispernib.transcripts import subtitles; '
                'print([m for m in ("whispernib.homophone_candidates", "whispernib.lexicon", '
                '"whispernib.word_cutting") if m in sys.modules]); '
                'subtitles.wrap_lines("天" * 30); print("whispernib.lexicon" in sys.modules)')
        done = subprocess.run([sys.executable, '-c', code, os.path.join(REPO, 'src')],
                              capture_output=True, text=True, check=True)
        self.assertEqual(done.stdout.split('\n')[:2], ['[]', 'True'])


if __name__ == '__main__':
    unittest.main()
