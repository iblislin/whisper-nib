# Copyright 2026 Iblis Lin <iblis@apache.org>
# SPDX-License-Identifier: Apache-2.0
"""
#238: the live preview's text goes through the same post-processing as the pasted text
(src/whisperwriter/preview_text.py; the table is in docs/rewrite-specs/transcription.md 5.6.1).

Run:  QT_QPA_PLATFORM=offscreen python -m unittest tests.test_preview_text
"""
import os
import sys
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import sandboxed  # noqa: E402,F401
import threading
import unittest
from unittest import mock

os.environ.setdefault('QT_QPA_PLATFORM', 'offscreen')
REPO = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(REPO, 'src'))
sys.path.insert(0, os.path.join(REPO, 'tools'))

import preview_text_bench as bench  # noqa: E402
from whisperwriter import postprocess, preview_text, transcription  # noqa: E402
from whisperwriter import result_thread, streaming_partials  # noqa: E402
from whisperwriter import whisper_stream_wcpp, whispercpp_preview  # noqa: E402
from whisperwriter.preview_text import PreviewText  # noqa: E402
from whisperwriter.utils import ConfigManager  # noqa: E402

OPTIONS = bench.OPTIONS


class Case(unittest.TestCase):
    def preview(self, **options):
        return PreviewText(lambda: dict(OPTIONS, **options))

    def pasted(self, raw, **options):
        """What the app pastes for this raw text: the real function, OpenCC in this process."""
        with mock.patch.object(ConfigManager, 'get_config_section',
                               return_value=dict(OPTIONS, **options)), \
                mock.patch.object(postprocess, 'opencc_uses_package', return_value=True), \
                mock.patch.object(postprocess, '_logger', None):
            return transcription.post_process_transcription(raw)

    def assertSettles(self, steps, preview=None):
        """Every update: settled text only grows, and the whole is the pasted text. The settled
        parts are returned."""
        preview, before, parts = preview or self.preview(), '', []
        shown = ('', '')
        for committed, provisional in steps:
            shown = preview.update(committed, provisional) or shown
            self.assertTrue(shown[0].startswith(before), (before, shown))
            self.assertEqual(''.join(shown), self.pasted(committed + provisional))
            before = shown[0]
            parts.append(before)
        return parts


class A_TheFinishedPreviewIsThePastedText(Case):
    def test_synthetic_takes_in_both_scripts(self):
        updates = 0
        for text, steps in bench.takes(40, seed=1):
            with self.subTest(text):
                settled = self.assertSettles(steps)
                self.assertGreater(len(settled[-1]), 0)
                updates += len(steps)
        self.assertGreater(updates, 1000)

    def test_the_measure_sees_settled_text_that_changes(self):
        # positive control: without the waits the same takes do change settled text
        changed = 0
        for _text, steps in bench.takes(40, seed=1):
            show, before = bench.naive_shown(), ''
            for committed, provisional in steps:
                settled = show(committed, provisional)[0]
                changed += not settled.startswith(before)
                before = settled
        self.assertGreater(changed, 10)

    def test_every_typing_setting(self):
        for options in ({'remove_trailing_period': False}, {'remove_capitalization': True},
                        {'opencc_config': 'off'}, {'numerals_to_digits': False},
                        {'replacements': None, 'opencc_keep': None}):
            for text in ('Run it on Docker.', '用 cloud code 跑十九次。'):
                with self.subTest(options=options, text=text):
                    preview = self.preview(**options)
                    shown = preview.update(text[:6], text[6:])
                    self.assertEqual(''.join(shown), self.pasted(text, **options))
                    shown = preview.update(text, '') or shown
                    self.assertEqual(''.join(shown), self.pasted(text, **options))

    def test_the_trailing_space_is_left_out(self):
        shown = self.preview(add_trailing_space=True).update('好了', '')
        self.assertEqual(''.join(shown) + ' ', self.pasted('好了', add_trailing_space=True))


# #319, the maintainer's rule (2026-12-27): one space between Chinese characters and digits, none beside
# a full-width mark. Written by that rule, not copied from the program.
NUMBERS_WITH_SPACES = (
    ('第兩百九十一張已經做好了', '第 291 張已經做好了'),
    ('井字號四百二先不要合併', '#420 先不要合併'),
    ('ticket 三百可以關了', 'ticket 300 可以關了'),
    ('房間是三百零五', '房間是 305'),
    ('先看附件十四，再回信', '先看附件 14，再回信'),
    ('大概要八十萬，對', '大概要 80 萬，對'),
    ('這本書大概三百字、五百字就講完了', '這本書大概 300 字、500 字就講完了'),
    ('已經二十一世紀了', '已經 21 世紀了'),
    ('二十九你可以測', '29 你可以測'),
    ('版本三點二很穩', '版本 3.2 很穩'),
    ('這條路全長三百六十公里', '這條路全長 360 公里'),
    ('我百分之百同意', '我 100% 同意'),         # behind the % too, as in English (2026-12-27)
    ('完成百分之百，很好', '完成 100%，很好'),
    ('傳說裡有八百萬神靈', '傳說裡有 800 萬神靈'),
    ('看井字號四百二', '看 #420'),                # and before the # of a number (2026-12-27)
    ('看井字號四百二先不要合併', '看 #420 先不要合併'),
    ('先看#420，再看#421', '先看 #420，再看 #421'),
    ('看#四零九就好', '看 #409 就好'),
)


class NumbersAndSpaces(Case):
    """The whole chain with numerals_to_digits and cjk_latin_spacing on, by the two real entries."""

    ON = {'numerals_to_digits': True, 'cjk_latin_spacing': True}

    def test_the_pasted_text(self):
        for said, expected in NUMBERS_WITH_SPACES:
            with self.subTest(said):
                self.assertEqual(self.pasted(said, **self.ON), expected)

    def test_the_preview_shows_the_same_at_the_end(self):
        for said, expected in NUMBERS_WITH_SPACES:
            with self.subTest(said):
                preview, before = self.preview(**self.ON), ''
                for end in range(1, len(said) + 1):
                    shown = preview.update(said[:end], '')
                    if shown:
                        self.assertTrue(shown[0].startswith(before), (before, shown))
                        before = shown[0]
                self.assertEqual(''.join(shown), expected)

    def test_control_without_the_spacing_there_are_no_spaces(self):
        said, _ = NUMBERS_WITH_SPACES[0]
        self.assertEqual(self.pasted(said, numerals_to_digits=True, cjk_latin_spacing=False),
                         '第291張已經做好了')


class B_WhatWaitsInGrey(Case):
    """Each step whose result depends on what follows, cut at the worst place."""

    def test_a_phrase_cut_by_the_border(self):
        settled = self.assertSettles([('我的头', ''), ('我的头', '发'), ('我的头发很长，', ''),
                                      ('我的头发很长，要理发', '')])
        self.assertEqual(settled[-1], '我的頭髮很長')      # the mark at its end waits too

    def test_a_numeral_before_its_measure_word_and_its_range(self):
        # five characters after the numeral's end: past the phrase's wait, not past the numeral's
        settled = self.assertSettles([('總共三天之後再來', ''), ('總共三天之後再來，', '')])
        self.assertEqual(settled, ['總共', '總共 3 天之後再來'])
        preview, before = self.preview(opencc_config='off'), ''     # only the numeral's wait
        for committed in ('要三天', '要三天到', '要三天到五', '要三天到五天', '要三天到五天。好'):
            shown = preview.update(committed, '')
            self.assertEqual(''.join(shown), self.pasted(committed, opencc_config='off'))
            self.assertTrue(shown[0].startswith(before), (before, shown))
            before = shown[0]
        self.assertEqual(before, '要三天到五天。好')

    def test_a_numeral_that_stands_alone_waits_for_what_may_hold_it(self):
        # #319: rule 9 writes 29 for a numeral alone; a set word or a mark of time after it holds it
        for whole, shown in (('二十九你可以測。', '29你可以測。'), ('十二生肖裡面有。', '十二生肖裡面有。'),
                             ('他們十二點就走。', '他們十二點就走。'), ('用版本三點二跑。', '用版本3.2跑。'),
                             ('三點二版出來了。', '3.2版出來了。')):
            preview, before = self.preview(opencc_config='off', cjk_latin_spacing=False), ''
            for end in range(1, len(whole) + 1):
                made = preview.update(whole[:end], '')
                if made:
                    self.assertTrue(made[0].startswith(before), (whole, before, made))
                    self.assertEqual(''.join(made), self.pasted(whole[:end], opencc_config='off',
                                                                cjk_latin_spacing=False))
                    before = made[0]
            self.assertEqual(''.join(made), self.pasted(whole, opencc_config='off',
                                                        cjk_latin_spacing=False))
            self.assertIn(shown.rstrip('。'), ''.join(made))

    def test_the_sign_waits_for_its_number(self):
        # #319: 井字號四百二 becomes #420, so the word cannot be settled before what follows it
        for whole in ('看井字號四百二那張。', '看井字號420那張。', '井字號很重要。'):
            preview, before = self.preview(opencc_config='off', cjk_latin_spacing=False), ''
            for end in range(1, len(whole) + 1):
                made = preview.update(whole[:end], '')
                if made:
                    self.assertTrue(made[0].startswith(before), (whole, before, made))
                    self.assertEqual(''.join(made), self.pasted(whole[:end], opencc_config='off',
                                                                cjk_latin_spacing=False))
                    before = made[0]

    def test_a_number_sign_waits_for_its_digit(self):
        # #319: 看# becomes 看 #4 when a digit comes, so the # cannot be settled while it is the last one
        on = {'opencc_config': 'off', 'cjk_latin_spacing': True}
        for steps, settled in ((('看', '看#', '看#4', '看#420，好'), ('看', '看', '看 #4', '看 #420，好')),
                               (('看#', '看#標題'), ('看', '看#標題'))):
            preview, shown = self.preview(**on), ('', '')
            for committed, expected in zip(steps, settled):
                shown = preview.update(committed, '') or shown
                with self.subTest(committed):
                    self.assertEqual(shown[0], expected)
                    self.assertEqual(''.join(shown), self.pasted(committed, **on))

    def test_a_replacement_cut_by_the_border(self):
        settled = self.assertSettles([
            ('用 cloud', ' co'), ('用 cloud co', 'de 寫'), ('用 cloud code 寫', '程式'),
            ('用 cloud code 寫程式，好', '')])
        self.assertEqual(settled[0], '用')
        self.assertEqual(settled[-1], '用 Claude Code 寫程式')

    def test_a_rule_that_needs_the_end_of_a_word(self):
        settled = self.assertSettles([('use Darker', ''), ('use Darkers now', '')])
        self.assertEqual(settled[0], 'use')

    def test_a_removed_word_between_two_marks(self):
        self.assertSettles([('你好。嗯', ''), ('你好。嗯', '，'), ('你好。嗯，我們走了嗎', '')])

    def test_a_kept_word_cut_by_the_border(self):
        self.assertSettles([('打開控', ''), ('打開控制', ''), ('打開控制台然後再關掉', '')])

    def test_the_trailing_period_comes_back_when_the_text_goes_on(self):
        preview = self.preview()
        self.assertEqual(''.join(preview.update('Stop.', '')), 'Stop')
        self.assertEqual(''.join(preview.update('Stop. Go on', '')), 'Stop. Go on')

    def test_a_dependency_longer_than_the_wait_keeps_what_was_shown(self):
        with mock.patch.object(preview_text, 'NUMERAL_REACH', 0), \
                mock.patch.object(preview_text, 'SCRIPT_REACH', 0):
            preview = self.preview(opencc_config='off')
            first = preview.update('要三天', '')
            self.assertEqual(first, ('要 3 天', ''))
            settled, provisional = preview.update('要三天到五天，好', '')
            self.assertTrue(settled.startswith('要 3 天'), settled)
            self.assertIn('好', settled + provisional)


class C_Updates(Case):
    def test_an_empty_preview_goes_through_and_starts_over(self):
        preview = self.preview()
        preview.update('第一句話說完了。好', '')
        self.assertEqual(preview.update('', ''), ('', ''))
        self.assertEqual(''.join(preview.update('', '软件')), '軟體')

    def test_a_new_utterance_without_the_empty_preview(self):
        preview = self.preview()
        preview.update('第一句話說完了。好', '')
        self.assertEqual(''.join(preview.update('软件', '')), '軟體')

    def test_only_punctuation_shows_nothing(self):
        preview = self.preview()
        self.assertIsNone(preview.update('', '。'))
        self.assertEqual(preview.update('', '好。'), ('', '好。'))
        # not an empty preview, which would mean that the segment was cut (#234)
        self.assertIsNone(preview.update('', '。'))

    def test_the_same_text_is_not_sent_again(self):
        preview = self.preview()
        self.assertIsNotNone(preview.update('', '软件'))
        self.assertIsNone(preview.update('', '軟體'))

    def test_the_passes_get_a_window_and_not_the_take(self):
        text = '這一句話沒有什麼特別的，然後（我們再說）一次。' * 200
        lengths = []
        real = postprocess.content_steps

        def noted(raw, options):
            lengths.append(len(raw))
            return real(raw, options)
        preview = self.preview()
        with mock.patch.object(postprocess, 'content_steps', noted):
            for at in range(5, len(text), 5):
                preview.update(text[:at], text[at:at + 5])
        self.assertGreater(len(lengths), 1000)
        self.assertLess(max(lengths), 2 * preview_text.WINDOW)

    def test_nothing_is_logged_and_no_program_is_run(self):
        said = []
        with mock.patch.object(postprocess, '_logger', said.append), \
                mock.patch.object(postprocess, 'opencc_uses_package', return_value=False), \
                mock.patch.object(postprocess.subprocess, 'run',
                                  side_effect=AssertionError('the command line tool')):
            self.preview().update('用 cloud code 跑十九次软件', '')
            self.preview().partial('用 cloud code 跑十九次软件')
            self.assertEqual(said, [])
            postprocess.apply_replacements('Darker', OPTIONS['replacements'])   # outside: as before
        self.assertEqual(len(said), 1)

    def test_another_thread_is_not_in_the_preview(self):
        seen = []
        with postprocess.for_preview():
            thread = threading.Thread(target=lambda: seen.append(postprocess._in_preview()))
            thread.start()
            thread.join()
            self.assertTrue(postprocess._in_preview())
        self.assertEqual(seen, [False])
        self.assertFalse(postprocess._in_preview())

    def test_a_partial(self):
        preview = self.preview()
        self.assertEqual(preview.partial('用软件跑十九次'), self.pasted('用软件跑十九次'))
        self.assertEqual((preview.partial(''), preview.partial('。')), ('', ''))
        long = '我們今天說的是別的事情，' * 30 + '用软件跑十九次'
        self.assertEqual(preview.partial(long)[-16:], self.pasted(long)[-16:])


class D_OnePlaceForBothPreviews(Case):
    """result_thread.start_preview post-processes whatever engine makes the preview."""

    def started(self, ready=False):
        """(the recorder, the emit function the chosen engine was given)."""
        recorder, given = mock.Mock(), []
        state = whispercpp_preview.State(ready, whispercpp_preview.OFF)
        with mock.patch.object(whisper_stream_wcpp, 'state', return_value=state), \
                mock.patch.object(whisper_stream_wcpp, 'start_for_take',
                                  side_effect=lambda engine, emit: given.append(emit) or 'W'), \
                mock.patch.object(streaming_partials, 'start_for_take', side_effect=given.append):
            result_thread.start_preview(recorder)
        self.assertEqual(len(given), 1)
        return recorder, given[0]

    def test_both(self):
        section = mock.patch.object(ConfigManager, 'get_config_section', return_value=dict(OPTIONS))
        section.start()
        self.addCleanup(section.stop)
        recorder, emit = self.started(ready=True)
        emit(7, '', '这个软件')
        emit(7, '', '這個軟體')         # the same text on the screen
        recorder.previewSignal.emit.assert_called_once_with(7, '', '這個軟體')
        recorder.partialSignal.emit.assert_not_called()
        recorder, emit = self.started()
        emit(7, '这个软件')
        recorder.partialSignal.emit.assert_called_once_with(7, '這個軟體')
        recorder.previewSignal.emit.assert_not_called()


if __name__ == '__main__':
    unittest.main()
