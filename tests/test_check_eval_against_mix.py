# Copyright 2026 Iblis Lin <iblis@apache.org>
# SPDX-License-Identifier: Apache-2.0
"""tools/gpu-train/check_eval_against_mix.py (#261): an evaluation list against a training mix."""
import os
import sys
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import sandboxed  # noqa: E402,F401
import contextlib
import io
import json
import tempfile
import unittest
from unittest import mock

REPO = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(REPO, 'tools', 'gpu-train'))

import check_eval_against_mix as c  # noqa: E402
import text_overlap  # noqa: E402

MIX = [{'audio': '/a/release-a/train/clip_1.flac', 'text': '今天天氣很好'},
       {'audio': '/a/release-b/clip_2.wav', 'text': 'Open the file.'}]


class CheckEvalAgainstMix(unittest.TestCase):
    def run_check(self, *lists, mix=MIX):
        with tempfile.TemporaryDirectory() as d:
            args = []
            for number, (flag, rows) in enumerate([('--mix', mix)] + [('--eval', r) for r in lists]):
                path = os.path.join(d, f'{number}.jsonl')
                with open(path, 'w', encoding='utf-8') as f:
                    f.write(''.join(json.dumps(r, ensure_ascii=False) + '\n' for r in rows))
                args += [flag, path]
            out, err = io.StringIO(), io.StringIO()
            with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
                status = c.main(args)
            return status, out.getvalue() + err.getvalue()

    def test_the_same_clip_under_another_folder_and_format_is_found(self):
        status, out = self.run_check([{'audio': 'dev/clip_1.mp3', 'text': '別的句子'}])
        self.assertEqual(status, 1)
        self.assertIn('by id 1, by text 0, inside a longer row 0, by either 1', out)

    def test_the_same_sentence_of_another_clip_is_found_whatever_its_punctuation(self):
        status, out = self.run_check([{'id': 'clip_9', 'text': '今天天氣，很好。'}])
        self.assertEqual(status, 1)
        self.assertIn('by id 0, by text 1, inside a longer row 0, by either 1', out)

    def test_a_clean_list_passes_and_every_list_is_counted(self):
        clean = [{'id': 'clip_9', 'text': '明天再說'}]
        self.assertEqual(self.run_check(clean)[0], 0)
        status, out = self.run_check(clean, [{'id': 'clip_2', 'text': 'x'}])
        self.assertEqual(status, 1)
        self.assertIn('evaluation list 2: 1 rows; in the mix by id 1', out)

    def test_a_judged_sentence_inside_a_longer_row_is_found_in_either_script(self):
        mix = MIX + [{'audio': 'clip_3.wav', 'text': '你種你的蔬菜，我畫我的圖畫'}]
        for text in ('我畫我的圖畫', '我画我的图画。', '我畫，我的 圖畫'):
            with self.subTest(text=text):
                status, out = self.run_check([{'id': 'clip_9', 'text': text}], mix=mix)
                self.assertEqual(status, 1)
                self.assertIn('by id 0, by text 0, inside a longer row 1, by either 1', out)
        status, out = self.run_check([{'id': 'clip_9', 'text': '今天天气很好'}])       # a whole row in the other script
        self.assertIn('by text 1, inside a longer row 0', out)

    def test_what_is_like_a_row_but_not_in_it_does_not_hit(self):
        mix = MIX + [{'audio': 'clip_3.wav', 'text': '你種你的蔬菜，我畫我的圖畫'}]
        for text in ('我畫我的圖書', '的圖畫', '你種你的蔬菜我們去公園畫我的圖畫'):      # one character, too short, two parts
            self.assertEqual(self.run_check([{'id': 'clip_9', 'text': text}], mix=mix)[0], 0, text)

    def test_twenty_characters_in_a_row_are_found_and_nineteen_are_not(self):
        long = ''.join(chr(0x4e00 + 7 * i) for i in range(40))
        mix = MIX + [{'audio': 'clip_3.wav', 'text': long}]
        for n, status in ((20, 1), (19, 0)):
            self.assertEqual(self.run_check([{'id': 'clip_9', 'text': '前面' + long[5:5 + n] + '後面'}], mix=mix)[0], status, n)

    def test_without_the_converter_the_check_is_not_made(self):
        def missing():
            raise ImportError('opencc')
        with mock.patch.object(text_overlap, '_one_script', missing):
            self.assertEqual(self.run_check([{'id': 'clip_9', 'text': '一句還沒有看過的話'}])[0], 2)

    def test_the_help_says_what_is_not_found(self):
        out = io.StringIO()
        with contextlib.redirect_stdout(out), self.assertRaises(SystemExit):
            c.main(['--help'])
        self.assertIn('What it does NOT find', out.getvalue())

    def test_what_cannot_be_compared_is_not_called_clean(self):
        for rows in ([], [{'text': '沒有名字'}], [{'id': 'clip_9'}]):
            self.assertEqual(self.run_check(rows)[0], 2, rows)
        self.assertEqual(self.run_check([{'id': 'clip_9', 'text': 'x'}], mix=[])[0], 2)

    def test_no_text_and_no_name_is_printed(self):
        _, out = self.run_check([{'id': 'clip_1', 'text': '今天天氣很好'}])
        self.assertNotIn('clip_1', out)
        self.assertNotIn('天氣', out)

    def test_a_control_that_does_not_hit_stops_the_check(self):
        broken = c.Mix(MIX)
        broken.count = lambda rows: dict(rows=1, by_id=0, by_text=0, inside=0, either=0)
        with self.assertRaisesRegex(ValueError, 'positive control'):
            broken.control()


if __name__ == '__main__':
    unittest.main()
