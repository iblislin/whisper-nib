# Copyright 2026 Iblis Lin <iblis@apache.org>
# SPDX-License-Identifier: Apache-2.0
"""
rc.6 item 5: the token counters under 初始提示詞 and 自訂詞彙 in the settings window.

The counters are driven by the `token_budget` metadata of a field, never by its name; the count
comes from `prompt_budget.count_tokens` with the tokenizer of the configured model, off the GUI
thread and debounced; colour and words follow the level (normal / warning / error); a missing
tokenizer says why instead of showing a number.

Run:  QT_QPA_PLATFORM=offscreen ~/venv/whisper-writer/bin/python -m unittest discover -s tests -p test_settings_token_counters.py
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
sys.path.insert(0, os.path.join(REPO, 'tests'))
from i18n_support import zh_tw_module  # noqa: E402
zh_tw_module(globals())
os.environ.setdefault('QT_QPA_PLATFORM', 'offscreen')

from PySide6.QtWidgets import QApplication  # noqa: E402

APP = QApplication.instance() or QApplication(sys.argv)

from whisperwriter import config_models  # noqa: E402
from whisperwriter import prompt_budget  # noqa: E402
from whisperwriter.semantic_qt.stylesheet import ROLE  # noqa: E402
from test_settings_widgets import window  # noqa: E402

PROMPT = 'model_options.common.initial_prompt'
HOTWORDS = 'model_options.common.hotwords'


class WordTokenizer:
    """One token per whitespace-separated word (a stand-in for the Whisper tokenizer)."""

    def encode(self, text, add_special_tokens=True):
        class Encoding:
            ids = list(range(len(text.split())))
        return Encoding()


def provider(tokenizer=None, reason=None):
    def tokenizer_for(model_dir=None, model_name=None, cache_dirs=None):
        if reason is not None:
            raise prompt_budget.TokenizerUnavailable(reason)
        return tokenizer or WordTokenizer()
    return tokenizer_for


def words(n):
    return ' '.join(f'w{i}' for i in range(n))


class CounterCase(unittest.TestCase):
    def counters(self, tokenizer_for=None, **overrides):
        patcher = mock.patch.object(prompt_budget, 'tokenizer_for', tokenizer_for or provider())
        patcher.start()
        self.addCleanup(patcher.stop)
        w = window(self, **overrides)
        self.w = w
        return w

    def settle(self):
        self.w.token_budget.flush()

    def note(self, path):
        return self.w.settings[path].field.notes[0]

    def total(self):
        return self.w.token_budget.total_note

    def type_prompt(self, text):
        self.w.settings[PROMPT].widget.setPlainText(text)
        self.settle()


class WhichFieldsGetACounter(CounterCase):
    def test_the_fields_declare_it_in_metadata(self):
        schema = config_models.ui_schema()
        self.assertEqual(schema['model_options']['common']['initial_prompt']['token_budget'], 'end')
        # the hotwords' end depends on the backend (#73), so it is data: a mapping
        self.assertEqual(schema['model_options']['common']['hotwords']['token_budget'],
                         {'ctranslate2': 'start', 'whispercpp': 'end'})

    def test_exactly_the_two_fields_have_a_note(self):
        w = self.counters()
        have = sorted(p for p, s in w.settings.items() if s.field.notes)
        self.assertEqual(have, sorted([PROMPT, HOTWORDS]))

    def test_the_window_picks_them_by_the_metadata_not_the_name(self):
        import inspect
        from whisperwriter.ui import settings_window
        source = inspect.getsource(settings_window)
        self.assertNotIn('initial_prompt', source)
        self.assertNotIn('hotwords', source)


class TheLine(CounterCase):
    def test_used_of_cap_and_what_is_left(self):
        self.counters()
        self.type_prompt(words(10))
        self.assertEqual(self.note(PROMPT).text(), '已用 10 / 223 token，剩 213')

    def test_empty_field_is_zero_used(self):
        self.counters()
        self.settle()
        self.assertEqual(self.note(PROMPT).text(), '已用 0 / 223 token，剩 223')

    def test_updates_as_the_user_edits(self):
        self.counters()
        self.type_prompt(words(3))
        self.assertIn('已用 3 /', self.note(PROMPT).text())
        self.type_prompt(words(7))
        self.assertIn('已用 7 /', self.note(PROMPT).text())

    def test_hotwords_count_the_stored_string(self):
        self.counters(**{HOTWORDS: 'alpha, beta, gamma'})
        self.settle()
        self.assertEqual(self.note(HOTWORDS).text(), '已用 3 / 223 token，剩 220')

    def test_english_wording(self):
        from i18n_support import back_to_source, use_language
        back_to_source()
        self.addCleanup(use_language, 'zh_TW')
        self.counters()
        self.type_prompt(words(10))
        self.assertEqual(self.note(PROMPT).text(), '10 / 223 tokens used, 213 left')


class Colours(CounterCase):
    def level_of(self, path):
        return self.note(path).property('semanticLevel')

    def test_normal_below_80_percent(self):
        self.counters()
        self.type_prompt(words(178))
        self.assertEqual(self.level_of(PROMPT), 'normal')
        self.assertEqual(self.note(PROMPT).property(ROLE), 'field-note')

    def test_warning_from_80_percent_with_the_reason_in_words(self):
        self.counters()
        self.type_prompt(words(179))
        self.assertEqual(self.level_of(PROMPT), 'warning')
        self.assertIn('快滿了', self.note(PROMPT).text())

    def test_the_cap_itself_is_still_a_warning(self):
        self.counters()
        self.type_prompt(words(223))
        self.assertEqual(self.level_of(PROMPT), 'warning')

    def test_error_above_the_cap_says_the_amount_over(self):
        self.counters()
        self.type_prompt(words(230))
        self.assertEqual(self.level_of(PROMPT), 'error')
        self.assertIn('超出 7', self.note(PROMPT).text())

    def test_back_to_normal_when_trimmed(self):
        self.counters()
        self.type_prompt(words(230))
        self.type_prompt(words(5))
        self.assertEqual(self.level_of(PROMPT), 'normal')

    def test_the_levels_have_colours_in_the_stylesheet(self):
        from whisperwriter.ui import theme
        sheet = theme.build_stylesheet(17)
        for level in ('warning', 'error'):
            self.assertRegex(
                sheet, r'QLabel\[semanticRole="field-note"\]\[semanticLevel="%s"\] \{[^}]*color:' % level)


class WhichEndIsDropped(CounterCase):
    def test_initial_prompt_keeps_its_end(self):
        self.counters()
        self.type_prompt(words(230))
        text = self.note(PROMPT).text()
        self.assertIn('開頭會被丟掉', text)
        self.assertIn('最後 223', text)

    def test_hotwords_keep_their_beginning(self):
        self.counters(**{HOTWORDS: ', '.join(f'w{i}' for i in range(230))})
        self.settle()
        text = self.note(HOTWORDS).text()
        self.assertIn('結尾', text)
        self.assertIn('最前面 223', text)
        self.assertIn('重要的詞請放在前面', text)

    # #73: ctranslate2 keeps the first 223 hotwords tokens, whisper.cpp the last 223
    def test_whispercpp_hotwords_keep_their_end(self):
        self.counters(**{'model_options.local.backend': 'whispercpp',
                         HOTWORDS: ', '.join(f'w{i}' for i in range(230))})
        self.settle()
        text = self.note(HOTWORDS).text()
        self.assertIn('開頭會被丟掉', text)
        self.assertIn('最後 223', text)
        self.assertNotIn('最前面', text)

    def test_the_wording_follows_a_backend_switch_live(self):
        self.counters(**{HOTWORDS: ', '.join(f'w{i}' for i in range(230))})
        self.settle()
        self.assertIn('最前面 223', self.note(HOTWORDS).text())
        self.w.settings['model_options.local.backend'].widget.set_value('whispercpp')
        self.settle()
        self.assertIn('最後 223', self.note(HOTWORDS).text())
        self.w.settings['model_options.local.backend'].widget.set_value('ctranslate2')
        self.settle()
        self.assertIn('最前面 223', self.note(HOTWORDS).text())

    def test_the_backend_does_not_change_the_initial_prompt(self):
        self.counters(**{'model_options.local.backend': 'whispercpp'})
        self.type_prompt(words(230))
        self.assertIn('最後 223', self.note(PROMPT).text())

    def test_a_switch_to_another_server_names_no_end(self):
        server = {'model_options.use_api': True,
                  'model_options.api.base_url': 'http://10.0.0.5:9000/v1',
                  HOTWORDS: ', '.join(f'w{i}' for i in range(230))}
        self.counters(**server)
        self.settle()
        text = self.note(HOTWORDS).text()
        self.assertEqual(text, '超過 223 個 token：保留哪一段由伺服器的引擎決定。')
        self.assertEqual(self.note(HOTWORDS).property('semanticLevel'), 'error')
        for named in ('最前面', '最後', '結尾', '開頭'):
            self.assertNotIn(named, text)

    def test_the_server_text_does_not_depend_on_the_local_backend(self):
        server = {'model_options.use_api': True, 'model_options.local.backend': 'whispercpp',
                  'model_options.api.base_url': 'http://10.0.0.5:9000/v1',
                  HOTWORDS: ', '.join(f'w{i}' for i in range(230))}
        self.counters(**server)
        self.settle()
        self.assertIn('由伺服器的引擎決定', self.note(HOTWORDS).text())

    def test_english_server_wording(self):
        from i18n_support import back_to_source, use_language
        back_to_source()
        self.addCleanup(use_language, 'zh_TW')
        self.counters(**{'model_options.use_api': True,
                         'model_options.api.base_url': 'http://10.0.0.5:9000/v1',
                         HOTWORDS: ', '.join(f'w{i}' for i in range(230))})
        self.settle()
        self.assertEqual(self.note(HOTWORDS).text(),
                         'Over 223 tokens: which part the server keeps depends on its engine.')


class Combined(CounterCase):
    def test_the_two_together_with_the_recommendation(self):
        self.counters(**{HOTWORDS: 'a, b, c'})
        self.type_prompt(words(10))
        self.assertEqual(
            self.total().text(),
            '兩者合計 13 token。建議合計控制在 150 左右：同一個 448 token 的視窗還要放模型寫出的文字。')
        self.assertEqual(self.total().property('semanticLevel'), 'normal')

    def test_over_the_recommendation_is_a_warning_with_the_reason(self):
        self.counters()
        self.type_prompt(words(160))
        self.assertEqual(self.total().property('semanticLevel'), 'warning')
        self.assertIn('超過建議的 150', self.total().text())

    def test_a_text_over_the_cap_counts_only_what_the_model_keeps(self):
        self.counters(**{HOTWORDS: 'a, b, c'})
        self.type_prompt(words(300))
        self.assertIn('兩者合計 226 token', self.total().text())      # 223 + 3, not 303

    def test_it_sits_under_the_last_counter(self):
        w = self.counters()
        self.assertIn(self.total(), w.settings[HOTWORDS].field.notes)


class OpenAiDoesNotGetHotwords(CounterCase):
    def test_api_mode_to_openai_says_so_instead_of_a_count(self):
        self.counters(**{'model_options.use_api': True, HOTWORDS: 'a, b, c'})
        self.settle()
        text = self.note(HOTWORDS).text()
        self.assertIn('不會送到 api.openai.com', text)
        self.assertNotIn('已用', text)

    def test_the_combined_line_then_counts_only_what_is_sent(self):
        self.counters(**{'model_options.use_api': True, HOTWORDS: 'a, b, c'})
        self.type_prompt(words(10))
        self.assertIn('合計 10 token', self.total().text())

    def test_another_server_receives_them(self):
        self.counters(**{'model_options.use_api': True, HOTWORDS: 'a, b, c',
                         'model_options.api.base_url': 'http://10.0.0.5:9000/v1'})
        self.settle()
        self.assertIn('已用 3 /', self.note(HOTWORDS).text())

    def test_switching_the_mode_updates_the_note(self):
        self.counters(**{HOTWORDS: 'a, b, c'})
        self.settle()
        self.assertIn('已用 3 /', self.note(HOTWORDS).text())
        self.w.settings['model_options.use_api'].widget.set_value(True)    # 0.2.1 #59: buttons
        self.settle()
        self.assertIn('不會送到 api.openai.com', self.note(HOTWORDS).text())


class NoTokenizer(CounterCase):
    def test_says_cannot_count_with_the_reason_and_no_number(self):
        self.counters(provider(reason=prompt_budget.REASON_NO_FILE))
        self.type_prompt(words(5))
        text = self.note(PROMPT).text()
        self.assertTrue(text.startswith('無法計算：'), text)
        self.assertIn('tokenizer', text)
        self.assertNotIn('5', text)

    def test_no_combined_line_without_numbers(self):
        self.counters(provider(reason=prompt_budget.REASON_NO_PACKAGE))
        self.settle()
        self.assertTrue(self.total().isHidden())


class NeverBlocksTyping(CounterCase):
    def test_editing_only_starts_a_timer_it_does_not_count(self):
        calls = []

        def slow(model_dir=None, model_name=None, cache_dirs=None):
            calls.append(1)
            return WordTokenizer()
        self.counters(slow)
        self.w.token_budget.timer.stop()
        before = len(calls)
        self.w.settings[PROMPT].widget.setPlainText(words(5))
        self.assertTrue(self.w.token_budget.timer.isActive())
        self.assertEqual(len(calls), before, 'typing must not count on the GUI thread')

    def test_the_count_runs_on_another_thread(self):
        import threading
        seen = []

        def spy(model_dir=None, model_name=None, cache_dirs=None):
            seen.append(threading.current_thread())
            return WordTokenizer()
        self.counters(spy)
        self.type_prompt(words(5))
        self.assertTrue(seen)
        self.assertNotIn(threading.main_thread(), seen)

    def test_a_window_that_is_not_shown_loads_no_tokenizer_when_the_timer_fires(self):
        # #3: Tokenizer.from_file holds the GIL for 0.1-0.35 s. Fired by the window being built
        # at start-up (into the tray), it stalled the GUI thread and the audio callback while
        # nobody could see the counters.
        calls = []

        def spy(model_dir=None, model_name=None, cache_dirs=None):
            calls.append(1)
            return WordTokenizer()
        self.counters(spy)
        budget = self.w.token_budget
        self.assertFalse(self.w.isVisible())
        budget.timer.timeout.emit()
        self.assertIsNone(budget.thread, 'a hidden window must not start a count')
        self.assertEqual(calls, [])

    def test_showing_the_window_counts_what_waited(self):
        calls = []

        def spy(model_dir=None, model_name=None, cache_dirs=None):
            calls.append(1)
            return WordTokenizer()
        self.counters(spy)
        budget = self.w.token_budget
        budget.timer.timeout.emit()
        self.w.show()
        self.addCleanup(self.w.hide)
        self.assertIsNotNone(budget.thread, 'showing the window must start the count')
        budget.thread.join()
        APP.processEvents()
        self.assertEqual(calls, [1])
        self.assertIn('已用', self.note(PROMPT).text())

    def test_showing_again_without_a_change_does_not_count_again(self):
        self.counters()
        budget = self.w.token_budget
        budget.timer.timeout.emit()
        self.w.show()
        self.addCleanup(self.w.hide)
        budget.thread.join()
        first = budget.sequence
        self.w.hide()
        self.w.show()
        self.assertEqual(budget.sequence, first)

    def test_a_shown_window_counts_when_the_timer_fires(self):
        self.counters()
        self.w.show()
        self.addCleanup(self.w.hide)
        budget = self.w.token_budget
        if budget.thread is not None:
            budget.thread.join()
        before = budget.sequence
        budget.timer.timeout.emit()
        self.assertEqual(budget.sequence, before + 1)
        budget.thread.join()

    def test_a_late_result_of_an_older_edit_does_not_win(self):
        self.counters()
        budget = self.w.token_budget
        budget.apply(budget.sequence - 1, {'counts': {}, 'reason': 'old'})
        self.settle()
        self.assertIn('已用', self.note(PROMPT).text())


if __name__ == '__main__':
    unittest.main()
