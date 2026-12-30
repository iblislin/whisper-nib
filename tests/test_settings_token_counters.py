# Copyright 2026 Iblis Lin <iblis@apache.org>
# SPDX-License-Identifier: Apache-2.0
"""
rc.6 item 5: the token counter under 初始提示詞 in the settings window, and the sum with the hotwords,
which the 「詞庫」 page counts itself (#224).

The counters are driven by the `token_budget` metadata of a field, never by its name; the count
comes from `prompt_budget.count_tokens` with the tokenizer of the configured model, off the GUI
thread and debounced; colour and words follow the level (normal / warning / error); a missing
tokenizer says why instead of showing a number.

Run:  QT_QPA_PLATFORM=offscreen ~/venv/whisper-nib-314/bin/python -m unittest discover -s tests -p test_settings_token_counters.py
"""
import os
import sys
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import sandboxed  # noqa: E402,F401
import os
import sys
import tempfile
import unittest
from types import SimpleNamespace
from unittest import mock

REPO = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(REPO, 'src'))
sys.path.insert(0, os.path.join(REPO, 'tests'))
from i18n_support import zh_tw_module  # noqa: E402
zh_tw_module(globals())
os.environ.setdefault('QT_QPA_PLATFORM', 'offscreen')

from PySide6.QtWidgets import QApplication  # noqa: E402

APP = QApplication.instance() or QApplication(sys.argv)

from whispernib import config_models  # noqa: E402
from whispernib import model_details  # noqa: E402
from whispernib import personal_dictionary  # noqa: E402
from whispernib import prompt_budget  # noqa: E402
from whispernib import server_details  # noqa: E402
from whispernib.ui.stylesheet import ROLE  # noqa: E402
from whispernib.ui.token_budget import token_note  # noqa: E402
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
        self.assertEqual(schema['model_options']['common']['initial_prompt']['token_budget'], 'prompt')
        self.assertEqual(schema['model_options']['common']['hotwords']['token_budget'], 'word_list')
        self.assertLessEqual({'prompt', 'word_list'}, set(model_details.ModelDetails._fields))

    def test_the_prompt_has_a_note_and_the_hotwords_count_on_their_own_page(self):     # #224
        w = self.counters()
        self.assertEqual([p for p, s in w.settings.items() if s.field.notes], [PROMPT])
        self.assertIn(HOTWORDS, w.links)
        self.assertEqual(w.links[HOTWORDS].field.notes, [])

    def test_the_window_picks_them_by_the_metadata_not_the_name(self):
        import inspect
        from whispernib.ui import settings_window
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

    def test_the_same_shares_as_the_bar_of_the_dictionary(self):        # 75 % and 90 %, #224
        self.counters()
        for used, level, nearly in ((167, 'normal', False), (168, 'warning', False),
                                    (200, 'warning', False), (201, 'error', True),
                                    (223, 'error', True)):
            self.type_prompt(words(used))
            self.assertEqual(self.level_of(PROMPT), level, used)
            self.assertEqual('快滿了' in self.note(PROMPT).text(), nearly, used)
        self.assertEqual(self.note(PROMPT).property(ROLE), 'field-note')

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
        from whispernib.ui import theme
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

    def test_a_text_that_keeps_its_beginning(self):
        text, level = token_note(230, 'start')
        self.assertEqual(level, 'error')
        self.assertIn('結尾', text)
        self.assertIn('最前面 223', text)

    def test_the_backend_does_not_change_the_initial_prompt(self):
        self.counters(**{'model_options.local.backend': 'whispercpp'})
        self.type_prompt(words(230))
        self.assertIn('最後 223', self.note(PROMPT).text())

    def test_a_server_names_no_end(self):
        text, level = token_note(230, 'server')
        self.assertEqual(text, '超過 223 個 token：保留哪一段由伺服器的引擎決定。')
        self.assertEqual(level, 'error')


class Combined(CounterCase):
    def test_the_two_together_with_the_recommendation(self):
        self.counters(**{HOTWORDS: 'a, b, c'})
        self.type_prompt(words(10))
        self.assertEqual(
            self.total().text(),
            '兩者合計 13 token。建議合計控制在 167 左右：同一個 448 token 的視窗還要放模型寫出的文字。')
        self.assertEqual(self.total().property('semanticLevel'), 'normal')

    def test_over_the_recommendation_is_a_warning_with_the_reason(self):
        self.counters(**{HOTWORDS: 'a, b, c'})
        for typed, level, said in ((164, 'normal', '建議合計控制在 167'), (165, 'warning', '，超過建議的 167'),
                                   (197, 'warning', '，超過建議的 167'), (198, 'error', '遠超過建議的 167')):
            self.type_prompt(words(typed))
            self.assertEqual(self.total().property('semanticLevel'), level, typed)
            self.assertIn(said, self.total().text())

    def test_a_text_over_the_cap_counts_only_what_the_model_keeps(self):
        self.counters(**{HOTWORDS: 'a, b, c'})
        self.type_prompt(words(300))
        self.assertIn('兩者合計 223 token', self.total().text())      # 3 + the 220 they leave, not 303

    def test_the_initial_prompt_gets_what_the_words_leave(self):         # #315
        self.counters(**{HOTWORDS: 'a, b, c'})
        self.type_prompt(words(10))
        self.assertEqual(self.note(PROMPT).text(), '已用 10 / 220 token，剩 210')
        self.type_prompt(words(221))
        self.assertIn('最後 220', self.note(PROMPT).text())
        self.assertEqual(self.note(PROMPT).property('semanticLevel'), 'error')

    def test_words_that_fill_the_prompt_leave_it_nothing(self):
        self.counters(**{HOTWORDS: ', '.join(['a'] * 230)})
        self.type_prompt(words(10))
        self.assertEqual(self.note(PROMPT).text(), '詞庫的詞已經用滿提示的空間，這段文字不會送給模型。')
        self.assertEqual(self.note(PROMPT).property('semanticLevel'), 'error')
        self.assertIn('兩者合計 223 token', self.total().text())
        self.type_prompt('')
        self.assertEqual(self.note(PROMPT).property('semanticLevel'), 'normal')

    def test_a_server_holds_each_text_against_the_whole_cap(self):
        self.counters(**{'model_options.use_api': True, HOTWORDS: 'a, b, c',
                         'model_options.api.base_url': 'http://10.0.0.5:9000/v1'})
        self.type_prompt(words(10))
        self.assertIn('/ 223', self.note(PROMPT).text())

    def test_it_sits_under_the_last_counter(self):
        w = self.counters()
        self.assertIn(self.total(), w.settings[PROMPT].field.notes)


class AnExcludedWordIsNotCounted(CounterCase):
    """#507: the engines leave an excluded word out of the list, and so do the counters."""

    def test_the_two_together_and_the_room_of_the_prompt(self):
        with tempfile.TemporaryDirectory() as folder:
            path = os.path.join(folder, 'personal-dictionary.json')
            personal_dictionary.HandFile(path).change('b', personal_dictionary.BLOCKED)
            with mock.patch('whispernib.app_paths.personal_dictionary_path', return_value=path):
                self.counters(**{HOTWORDS: 'a, b, c'})
                self.type_prompt(words(10))
        self.assertIn('兩者合計 12 token', self.total().text())
        self.assertEqual(self.note(PROMPT).text(), '已用 10 / 221 token，剩 211')


class OpenAiDoesNotGetHotwords(CounterCase):
    def test_the_combined_line_then_counts_only_what_is_sent(self):
        self.counters(**{'model_options.use_api': True, HOTWORDS: 'a, b, c'})
        self.type_prompt(words(10))
        self.assertIn('合計 10 token', self.total().text())

    def test_another_server_receives_them(self):
        self.counters(**{'model_options.use_api': True, HOTWORDS: 'a, b, c',
                         'model_options.api.base_url': 'http://10.0.0.5:9000/v1'})
        self.settle()
        self.assertIn('合計 3 token', self.total().text())

    def test_switching_the_mode_updates_the_sum(self):
        self.counters(**{HOTWORDS: 'a, b, c'})
        self.settle()
        self.assertIn('合計 3 token', self.total().text())
        self.w.settings['model_options.use_api'].widget.set_value(True)    # 0.2.1 #59: buttons
        self.settle()
        self.assertIn('合計 0 token', self.total().text())


class AServerThatSaysWhatItTakes(CounterCase):
    """#383: `model_details` of GET /v1/capabilities, as the program kept it."""

    SERVER = {'model_options.use_api': True, HOTWORDS: 'a, b, c',
              'model_options.api.base_url': 'http://10.0.0.5:9000/v1'}

    def said(self, **members):
        patcher = mock.patch.object(server_details, 'details', lambda base_url, model:
                                    model_details.unknown(model)._replace(**members))
        patcher.start()
        self.addCleanup(patcher.stop)

    def test_one_limit_for_both(self):
        self.said(prompt=model_details.Prompt(223, 'whisper_tokens', True),
                  word_list=model_details.WordList(223, 'whisper_tokens', 'end'))
        self.counters(**self.SERVER)
        self.type_prompt(words(10))
        self.assertEqual(self.note(PROMPT).text(), '已用 10 / 220 token，剩 210')
        self.assertIn('合計 13 token', self.total().text())

    def test_another_limit(self):
        self.said(prompt=model_details.Prompt(99, 'whisper_tokens'),
                  word_list=model_details.WordList(99, 'whisper_tokens'))
        self.counters(**self.SERVER)
        self.type_prompt(words(100))
        self.assertIn('最後 99', self.note(PROMPT).text())
        self.assertIn('建議的 74：同一個 200 token', self.total().text())

    def test_characters(self):
        self.said(prompt=model_details.Prompt(10, 'characters'))
        self.counters(**self.SERVER)
        for text, said in (('四個字。', '已用 4 / 10 字，剩 6'), ('一二三四五六七八九', '快滿了'),
                           ('一二三四五六七八九十一', '最後 10 個字')):
            self.type_prompt(text)
            self.assertIn(said, self.note(PROMPT).text())
        self.assertTrue(self.total().isHidden(), 'tokens and characters cannot be added')

    def test_characters_need_no_tokenizer(self):
        self.said(prompt=model_details.Prompt(10, 'characters'), word_list=False)
        self.counters(provider(reason=prompt_budget.REASON_NO_FILE), **self.SERVER)
        self.type_prompt('四個字。')
        self.assertEqual(self.note(PROMPT).text(), '已用 4 / 10 字，剩 6')

    def test_a_model_that_takes_no_prompt(self):
        self.said(prompt=False)
        self.counters(**self.SERVER)
        self.type_prompt(words(10))
        self.assertEqual(self.note(PROMPT).text(), '目前的模型不讀這段文字，所以它沒有作用。')
        self.assertIn('合計 3 token', self.total().text())

    def test_one_that_takes_no_words_leaves_the_prompt_its_room(self):
        self.said(prompt=model_details.Prompt(223, 'whisper_tokens', True), word_list=False)
        self.counters(**self.SERVER)
        self.type_prompt(words(10))
        self.assertIn('10 / 223', self.note(PROMPT).text())
        self.assertIn('合計 10 token', self.total().text())

    def test_an_answer_that_comes_later_is_shown(self):
        self.counters(**self.SERVER)
        self.settle()
        budget = self.w.token_budget
        budget.timer.stop()
        self.assertIn(budget._relay, set(server_details._told))
        budget._relay.send('serverAnswered')
        APP.processEvents()
        self.assertTrue(budget.timer.isActive())


class AWhisperServerThatIsNotOurs(CounterCase):
    def with_features(self, features):
        self.w.set_engine_provider(lambda: SimpleNamespace(features=features))
        self.type_prompt(words(10))
        return self.note(PROMPT).text()

    def test_it_does_not_read_the_initial_prompt(self):        # #315
        self.counters(**{HOTWORDS: 'a, b, c'})
        self.assertEqual(self.with_features(frozenset()),
                         '這個 whisper-server 不讀這段文字。WhisperNib 附的那一個才會讀。')
        self.assertIn('合計 3 token', self.total().text())
        self.assertIn('10 / 220', self.with_features(frozenset({'start_prompt'})))

    def test_nothing_is_claimed_without_an_engine_or_for_an_api(self):
        self.counters()
        self.w.set_engine_provider(lambda: None)
        self.type_prompt(words(10))
        self.assertIn('10 / 223', self.note(PROMPT).text())
        self.w.settings['model_options.use_api'].widget.set_value(True)
        self.assertIn('10 / 223', self.with_features(frozenset()))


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
        self.assertIsNone(budget.worker, 'a hidden window must not start a count')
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
        self.assertIsNotNone(budget.worker, 'showing the window must start the count')
        budget.worker.join()
        APP.processEvents()
        self.assertEqual(calls, [1])
        self.assertIn('已用', self.note(PROMPT).text())

    def test_showing_again_without_a_change_does_not_count_again(self):
        self.counters()
        budget = self.w.token_budget
        budget.timer.timeout.emit()
        self.w.show()
        self.addCleanup(self.w.hide)
        budget.worker.join()
        first = budget.sequence
        self.w.hide()
        self.w.show()
        self.assertEqual(budget.sequence, first)

    def test_a_shown_window_counts_when_the_timer_fires(self):
        self.counters()
        self.w.show()
        self.addCleanup(self.w.hide)
        budget = self.w.token_budget
        if budget.worker is not None:
            budget.worker.join()
        before = budget.sequence
        budget.timer.timeout.emit()
        self.assertEqual(budget.sequence, before + 1)
        budget.worker.join()

    def test_a_late_result_of_an_older_edit_does_not_win(self):
        self.counters()
        budget = self.w.token_budget
        budget.apply(budget.sequence - 1, {'counts': {}, 'reason': 'old'})
        self.settle()
        self.assertIn('已用', self.note(PROMPT).text())


if __name__ == '__main__':
    unittest.main()
