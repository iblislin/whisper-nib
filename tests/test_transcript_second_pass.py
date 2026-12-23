# Copyright 2026 Iblis Lin <iblis@apache.org>
# SPDX-License-Identifier: Apache-2.0
"""
#218: the second pass. Which sentences go to the engine together, and how the new words come back
to the lines of the first pass.

Every text is made up here; no engine is started.

Run: QT_QPA_PLATFORM=offscreen ~/venv/whisper-nib-314/bin/python -m unittest tests.test_transcript_second_pass
"""
import os
import sys
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import sandboxed  # noqa: E402,F401
import ast
import random
import unittest

REPO = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(REPO, 'src'))

from whisperwriter.transcripts import context_window, second_pass  # noqa: E402
from whisperwriter.transcripts.second_pass import SecondPass, Sentence  # noqa: E402


def sentences(*times):
    """One line for each (start, end)."""
    return [Sentence(start, end, i, i + 1) for i, (start, end) in enumerate(times)]


def windows_of(collected, window_s, now_s=0.0, ended=True):
    """Every window that is ready, as lists of line numbers."""
    passes = SecondPass(window_s)
    for s in collected:
        passes.add(s)
    out = []
    while (window := passes.next_window(now_s, ended)) is not None:
        out.append([s.first_cue for s in window])
        passes.done(window)
        if len(out) > len(collected):
            raise AssertionError('done() does not take a window away')
    return out


def speech(rng, count):
    """Sentences of 0.5 to 10 s with pauses of 0.5 to 14 s."""
    out, t = [], 0.0
    for i in range(count):
        start = t + rng.choice([0.5, 0.5, 1.0, 2.0, 14.0])
        t = start + rng.uniform(0.5, 10.0)
        out.append(Sentence(start, t, 2 * i, 2 * i + 2))
    return out


class Windows(unittest.TestCase):
    def test_a_window_is_ready_when_the_next_sentence_would_not_fit(self):
        first, second, third = sentences((0, 9), (10, 19), (20, 29.75))
        passes = SecondPass(30.0)
        passes.add(first)
        passes.add(second)
        self.assertIsNone(passes.next_window(19.0, False))
        passes.add(third)       # ends 29.75 s after the first start: over 30 s less the margin
        self.assertEqual(passes.next_window(29.75, False), [first, second])

    def test_a_window_may_be_exactly_the_length_less_the_margin(self):
        full = sentences((0, 9), (10, 19), (20, 29.5), (30, 31))
        self.assertEqual(windows_of(full, 30.0), [[0, 1, 2], [3]])

    def test_ten_seconds_without_speech_end_a_window(self):
        two = sentences((0, 3), (4, 6))
        passes = SecondPass(30.0)
        for s in two:
            passes.add(s)
        self.assertIsNone(passes.next_window(15.9, False))
        self.assertEqual(passes.next_window(16.0, False), two)

    def test_a_long_pause_ends_a_window_also_when_it_is_noticed_late(self):
        self.assertEqual(windows_of(sentences((0, 3), (4, 6), (16, 18), (19, 20)), 30.0),
                         [[0, 1], [2, 3]])

    def test_the_end_of_the_recording_ends_a_window(self):
        passes = SecondPass(30.0)
        self.assertIsNone(passes.next_window(0.0, True))
        passes.add(sentences((0, 3))[0])
        self.assertIsNone(passes.next_window(3.0, False))
        self.assertEqual(len(passes.next_window(3.0, True)), 1)

    def test_done_gives_the_time_that_is_reviewed(self):
        collected = sentences((0, 9), (10, 19), (20, 29), (30, 34))
        passes = SecondPass(30.0, collected)
        window = passes.next_window(34.0, True)
        self.assertEqual(passes.next_window(34.0, True), window, 'not done: the same one again')
        self.assertEqual(passes.done(window), 29)
        self.assertEqual(passes.done(window), 29)
        self.assertEqual(passes.next_window(34.0, True), collected[3:])

    def test_window_length_comes_only_from_the_engine(self):
        full = sentences((0, 5), (6, 11.5), (12, 14), (15, 20))
        self.assertEqual(windows_of(full, 12.0), [[0, 1], [2, 3]])
        self.assertEqual(windows_of(full, 30.0), [[0, 1, 2, 3]])
        # longer than the whole window: it still goes, alone
        self.assertEqual(windows_of(sentences((0, 10), (11, 12)), 6.0), [[0], [1]])
        for module in (second_pass, context_window):
            with open(module.__file__, encoding='utf-8') as f:
                numbers = [n.value for n in ast.walk(ast.parse(f.read()))
                           if isinstance(n, ast.Constant) and isinstance(n.value, (int, float))]
            self.assertGreater(len(numbers), 3, 'control: the numbers of the module are read')
            self.assertFalse({30, 29.5, 1500} & set(numbers), module.__name__)

    def test_a_window_after_a_restart(self):
        for seed in range(200):
            rng = random.Random(seed)
            collected = speech(rng, 40)
            whole = windows_of(collected, 30.0)
            self.assertEqual(sorted(sum(whole, [])), [s.first_cue for s in collected])
            # the same sentences as they arrive, and the program ends now and then
            passes, held, got, reviewed = SecondPass(30.0), [], [], 0.0
            for i, s in enumerate(collected):
                passes.add(s)
                held.append(list(s))                # as transcript.json holds it
                if rng.random() < 0.3:
                    passes = SecondPass(30.0, held)
                ended = i == len(collected) - 1
                # no later sentence starts before this moment
                now = s.end if ended else rng.uniform(s.end, collected[i + 1].start)
                while rng.random() < 0.7 or ended:
                    window = passes.next_window(now, ended)
                    if window is None:
                        break
                    if rng.random() < 0.2:          # it ends while the request runs
                        passes = SecondPass(30.0, held)
                        continue
                    reviewed = passes.done(window)
                    held = [h for h in held if h[1] > reviewed]
                    got.append([x.first_cue for x in window])
                    self.assertLessEqual(len(got), len(whole), seed)
            self.assertEqual(got, whole, seed)
            self.assertEqual((held, reviewed), ([], collected[-1].end))


def plain(text):
    return ''.join(text.split())


def edits(a, b):
    """The edit distance, written the slow and obvious way."""
    row = list(range(len(b) + 1))
    for i, x in enumerate(a, 1):
        last, row = row, [i]
        for j, y in enumerate(b, 1):
            row.append(min(last[j - 1] + (x != y), last[j] + 1, row[-1] + 1))
    return row[-1]


class Align(unittest.TestCase):
    PIECES = ['我', '們', '今', '天', '好', '的', '模', '型', ' GitHub ', ' server', 'log ', '3.5', "don't",
              '，', '。', '？', '「', '」', '(', ')', ' ', '\u3000', '\n', '...', '-', 'é', 'e\u0301', '\u0301',
              'テスト', 'ก็', '한국 ', '😀', '𠮷', '$5', '100%', '_', '\x1f']

    def text(self, rng, most=30):
        return ''.join(rng.choice(self.PIECES) for _ in range(rng.randrange(most)))

    def test_nothing_is_lost(self):
        for seed in range(2000):
            rng = random.Random(seed)
            first = [self.text(rng) for _ in range(rng.randrange(1, 8))]
            if rng.random() < 0.7:      # near the first pass, as a real answer is
                second = ''.join(rng.choice([c, c, c, c, c, c, '', self.text(rng, 3)])
                                 for c in ''.join(first))
            else:
                second = self.text(rng, 120)
            lines = second_pass.align(first, second)
            self.assertEqual(len(lines), len(first), seed)
            self.assertEqual(plain(''.join(lines)), plain(second), seed)
            self.assertEqual([s.strip() for s in lines], lines, seed)

    def test_the_lines_cost_no_more_than_the_whole(self):
        # the best cut: the edits of the lines add up to the edits of the whole text
        for seed in range(300):
            rng = random.Random(seed)
            first = [''.join(rng.choice('甲乙丙丁') for _ in range(rng.randrange(6))) for _ in range(5)]
            # a mark of a pause attracts a cut, but never at the price of one more edit
            second = ''.join(rng.choice('甲乙丙丁。') for _ in range(rng.randrange(25)))
            lines = second_pass.align(first, second)
            self.assertEqual(sum(edits(a, b.replace('。', '')) for a, b in zip(first, lines)),
                             edits(''.join(first), second.replace('。', '')), (first, second, lines))

    def assert_lines(self, first, expected, second=None):
        second = ''.join(expected) if second is None else second
        self.assertEqual(second_pass.align(first, second), expected)

    def test_a_word_moves_to_the_line_of_its_neighbours(self):
        cases = [
            # corrected inside a line
            (['我們先看機器學習', '再看深度學席'], ['我們先看機器學習，', '再看深度學習。']),
            # a word that the first pass missed: the punctuation says which side
            (['今天天氣很好', '我們出去走走'], ['今天天氣很好，', '那我們出去走走。']),
            (['今天天氣很好', '我們出去走走'], ['今天天氣很好啊，', '我們出去走走。']),
            # an opening mark goes with what it opens
            (['他說', '你好'], ['他說：', '「你好」']),
            (['看這個', '附錄一'], ['看這個', '（附錄一）']),
            # a line that lost its words stays, empty
            (['我們開始', '嗯', '第一個題目'], ['我們開始，', '', '第一個題目']),
        ]
        for first, expected in cases:
            with self.subTest(expected=expected):
                self.assert_lines(first, expected)

    def test_latin_words_stay_whole(self):
        cases = [
            # cut in two by the first pass: either line would do, but the word is on one of them
            (['我們用 Git', 'Hub 來管理程式碼'], '我們用 GitHub 來管理程式碼',
             ['我們用', 'GitHub 來管理程式碼']),
            (['他說 hello', 'word 是什麼意思'], '他說 Hello World 是什麼意思？',
             ['他說 Hello', 'World 是什麼意思？']),
            (['版本是 3', '5 然後重開 server'], '版本是 3.5，然後重開 server。',
             ['版本是 3.5，', '然後重開 server。']),
            (["we don't", 'know it yet'], "We don't know it, yet.", ["We don't", 'know it, yet.']),
        ]
        for first, second, expected in cases:
            with self.subTest(second=second):
                self.assert_lines(first, expected, second)

    def test_case_and_width_are_not_a_difference(self):
        # else all three words would differ and the window would be refused
        first = ['ｇｐｕ server', 'don’t']
        lines = second_pass.align(first, "GPU Server Don't")
        self.assertEqual(lines, ['GPU Server', "Don't"])
        self.assertEqual(second_pass.accept(first, lines), dict(enumerate(lines)))

    def test_no_line_and_no_words(self):
        self.assertEqual(second_pass.align([], '沒有地方放'), [])
        self.assertEqual(second_pass.align(['一', '二'], ''), ['', ''])
        self.assertEqual(plain(''.join(second_pass.align(['一', '二'], ' 。。 '))), '。。')


class Accept(unittest.TestCase):
    FIRST = ['我們先看機器學習', '再看深度學席', '最後是問題']

    def accept(self, first, second):
        return second_pass.accept(first, second_pass.align(first, second))

    def test_only_the_lines_that_changed(self):
        self.assertEqual(self.accept(self.FIRST, '我們先看機器學習再看深度學習最後是問題'),
                         {1: '再看深度學習'})
        self.assertEqual(self.accept(self.FIRST, ''.join(self.FIRST)), {})

    def test_a_line_that_would_become_empty_keeps_its_text(self):
        self.assertEqual(self.accept(['我們開始', '嗯', '第一個題目'], '我們開始，第一個題目。'),
                         {0: '我們開始，', 2: '第一個題目。'})
        # punctuation alone is no text
        self.assertEqual(second_pass.accept(['我們開始', '嗯'], ['我們開始吧', '。']), {0: '我們開始吧'})

    def test_a_loop_or_an_empty_answer_changes_nothing(self):
        for second in ('', ' ', '。', '謝謝' * 100, '我們先看機器學習' * 12, '完全不相干的另外一段話',
                       'Thank you for watching.'):
            with self.subTest(second=second[:12]):
                self.assertEqual(self.accept(self.FIRST, second), {})

    def test_exactly_half_is_still_accepted(self):
        self.assertEqual(self.accept(['甲乙', '丙丁'], '甲乙戊己'), {1: '戊己'})
        self.assertEqual(self.accept(['甲乙', '丙丁'], '甲庚戊己'), {})

    def test_a_first_pass_without_words(self):
        self.assertEqual(second_pass.accept([], []), {})
        self.assertEqual(second_pass.accept([''], ['']), {})


if __name__ == '__main__':
    unittest.main()
