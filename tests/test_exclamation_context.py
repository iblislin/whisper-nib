# Copyright 2026 Iblis Lin <iblis@apache.org>
# SPDX-License-Identifier: Apache-2.0
"""
rc.6 item 7: the exclamation mark becomes the period that fits its context: a half-width `!`
after a CJK character (Han, kana, full-width punctuation) is `。`, after anything else `.`;
full-width `！` is `。` as before; the other exclamation forms are left alone.

Run:  ~/venv/whisper-nib-314/bin/python -m unittest discover -s tests -p test_exclamation_context.py
"""
import os
import sys
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import sandboxed  # noqa: E402,F401
import os
import sys
import unittest
from unittest import mock

REPO = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(REPO, 'src'))
os.environ.setdefault('QT_QPA_PLATFORM', 'offscreen')

from whisperwriter import config_models  # noqa: E402
from whisperwriter import transcription as tr  # noqa: E402


class Function(unittest.TestCase):
    def test_after_han_it_is_a_full_width_period(self):
        self.assertEqual(tr.exclamation_to_period('好!'), '好。')

    def test_after_latin_it_stays_a_dot(self):
        self.assertEqual(tr.exclamation_to_period('ok!'), 'ok.')
        self.assertEqual(tr.exclamation_to_period('OK!'), 'OK.')

    def test_after_a_digit_it_stays_a_dot(self):
        self.assertEqual(tr.exclamation_to_period('第3!'), '第3.')

    def test_a_space_before_it_is_looked_through(self):
        # the character that decides is the one before, ignoring spaces; the space stays
        self.assertEqual(tr.exclamation_to_period('測試 !'), '測試 。')
        self.assertEqual(tr.exclamation_to_period('ok !'), 'ok .')

    def test_after_kana(self):
        self.assertEqual(tr.exclamation_to_period('ありがとう!'), 'ありがとう。')
        self.assertEqual(tr.exclamation_to_period('カタカナ!'), 'カタカナ。')

    def test_after_full_width_punctuation(self):
        self.assertEqual(tr.exclamation_to_period('好，!'), '好，。')
        self.assertEqual(tr.exclamation_to_period('「好」!'), '「好」。')

    def test_full_width_exclamation_is_still_a_full_width_period(self):
        self.assertEqual(tr.exclamation_to_period('好！'), '好。')
        self.assertEqual(tr.exclamation_to_period('ok！'), 'ok。')

    def test_other_exclamation_forms_are_left_alone(self):
        for mark in ('﹗', '︕', '‼'):
            self.assertEqual(tr.exclamation_to_period(f'好{mark}'), f'好{mark}', mark)

    def test_at_the_start_there_is_nothing_before_it(self):
        self.assertEqual(tr.exclamation_to_period('!好'), '.好')
        self.assertEqual(tr.exclamation_to_period('  !'), '  .')

    def test_a_run_follows_the_converted_text(self):
        self.assertEqual(tr.exclamation_to_period('好!!'), '好。。')
        self.assertEqual(tr.exclamation_to_period('ok!!'), 'ok..')

    def test_a_mixed_sentence(self):
        self.assertEqual(tr.exclamation_to_period('好！Yes!太棒了!'), '好。Yes.太棒了。')

    def test_a_newline_counts_as_a_space(self):
        self.assertEqual(tr.exclamation_to_period('好\n!'), '好\n。')

    def test_text_without_one_is_unchanged(self):
        self.assertEqual(tr.exclamation_to_period('好。ok.'), '好。ok.')
        self.assertEqual(tr.exclamation_to_period(''), '')


class Pipeline(unittest.TestCase):
    OPTIONS = dict(opencc_config='off', opencc_keep=None, replacements=None,
                   exclamation_to_period=True, collapse_punctuation=False,
                   cjk_latin_spacing=False, remove_trailing_period=False,
                   add_trailing_space=False, remove_capitalization=False)

    def run_pipeline(self, text, **options):
        merged = dict(self.OPTIONS, **options)
        with mock.patch.object(tr.ConfigManager, 'get_config_section', return_value=merged):
            return tr.post_process_transcription(text)

    def test_the_cases_of_the_plan(self):
        self.assertEqual(self.run_pipeline('好!'), '好。')
        self.assertEqual(self.run_pipeline('ok!'), 'ok.')
        self.assertEqual(self.run_pipeline('OK!'), 'OK.')

    def test_space_before_the_period_is_then_removed_by_cjk_spacing(self):
        self.assertEqual(self.run_pipeline('測試 !'), '測試 。')
        self.assertEqual(self.run_pipeline('測試 !', cjk_latin_spacing=True), '測試。')

    def test_off_leaves_every_mark(self):
        self.assertEqual(self.run_pipeline('好!', exclamation_to_period=False), '好!')


class Description(unittest.TestCase):
    def test_the_setting_says_so(self):
        text = config_models.PostProcessing.model_fields['exclamation_to_period'].description
        self.assertIn('!', text)
        self.assertIn('。', text)
        self.assertIn('Chinese', text)
        self.assertNotIn('and every ! into .', text)


if __name__ == '__main__':
    unittest.main()
