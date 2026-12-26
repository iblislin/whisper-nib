# Copyright 2026 Iblis Lin <iblis@apache.org>
# SPDX-License-Identifier: Apache-2.0
"""
Issue #70: the floating label's Transcribing text is a random playful phrase.

- the lists (ui/status_phrases.py): 48 zh-TW phrases and 12 English ones, pinned as the user
  approved them, no duplicates, every Chinese phrase ends in 「中」 and has at most 6 characters;
- the picking: the interface language chooses the list, a pick never repeats the previous one;
- the label: one phrase per transcription, kept while it lasts, plain text when the setting is
  off, Recording and Error untouched, the REC -> Transcribing width morph runs to the phrase's
  own width;
- the setting `misc.playful_status_text`: a live bool, default on, greyed while the status
  window is off.

Run:  QT_QPA_PLATFORM=offscreen ~/venv/whisper-nib-314/bin/python -m unittest discover -s tests -p test_status_phrases.py
"""
import os
import sys
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import sandboxed  # noqa: E402,F401
import os
import random
import sys
import unittest
from unittest import mock

REPO = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(REPO, 'src'))
sys.path.insert(0, os.path.join(REPO, 'tests'))
os.environ.setdefault('QT_QPA_PLATFORM', 'offscreen')
from i18n_support import back_to_source, use_language, zh_tw_module  # noqa: E402
zh_tw_module(globals())

from PySide6.QtWidgets import QApplication  # noqa: E402

APP = QApplication.instance() or QApplication([])

from whisperwriter import config_models  # noqa: E402
from whisperwriter.ui import status_phrases  # noqa: E402
from whisperwriter.ui.rec_indicator import RecIndicator  # noqa: E402

PATH = 'misc.playful_status_text'


def first(items):
    """A chooser that always takes the first candidate."""
    return items[0]


class TheLists(unittest.TestCase):
    def test_the_approved_counts(self):
        self.assertEqual(len(status_phrases.ZH_TW), 48)
        self.assertEqual(len(status_phrases.EN), 12)

    def test_no_phrase_appears_twice(self):
        self.assertEqual(len(set(status_phrases.ZH_TW)), len(status_phrases.ZH_TW))
        self.assertEqual(len(set(status_phrases.EN)), len(status_phrases.EN))

    def test_every_chinese_phrase_ends_in_zhong_and_is_at_most_six_characters(self):
        for phrase in status_phrases.ZH_TW:
            self.assertTrue(phrase.endswith('中'), phrase)
            self.assertLessEqual(len(phrase), status_phrases.MAX_ZH_CHARS, phrase)
            self.assertGreaterEqual(len(phrase), 3, phrase)
        self.assertEqual(status_phrases.MAX_ZH_CHARS, 6)

    def test_the_list_is_exactly_the_approved_one(self):
        # the four groups of issue #70, in order (the "do not use" list is not here)
        self.assertEqual(status_phrases.ZH_TW[:3], ('研墨中', '蘸墨中', '吸墨中'))
        self.assertEqual(status_phrases.ZH_TW[17:19], ('筆歌墨舞中', '洗耳恭聽中'))      # ink | listening
        self.assertEqual(status_phrases.ZH_TW[24:26], ('接住接住中', '推敲中'))           # listening | weighing
        self.assertEqual(status_phrases.ZH_TW[37:39], ('咬文嚼字中', '醞釀中'))           # weighing | cooking
        self.assertEqual(status_phrases.ZH_TW[-1], '行雲流水中')
        for unused in ('鐵畫銀鉤中', '提按頓挫中', '藏鋒中', '鈐印中', '慢工出細活中', '拼拼湊湊中',
                       '捻鬚沉吟中', '咕嚕咕嚕中', '待墨乾中'):
            self.assertNotIn(unused, status_phrases.ZH_TW)
        self.assertEqual(status_phrases.EN, (
            'Inking', 'Penning', 'Scribbling', 'Mulling', 'Wordsmithing', 'Pondering',
            'Drafting', 'Composing', 'Simmering', 'Steeping', 'Brewing words',
            'Listening closely'))


class Picking(unittest.TestCase):
    def tearDown(self):
        back_to_source()
        use_language('zh_TW')

    def test_zh_tw_gets_the_chinese_list_and_everything_else_the_english_one(self):
        self.assertIs(status_phrases.phrases('zh_TW'), status_phrases.ZH_TW)
        self.assertIs(status_phrases.phrases('en'), status_phrases.EN)
        self.assertIs(status_phrases.phrases('fr'), status_phrases.EN)

    def test_the_default_language_is_the_installed_one(self):
        self.assertIs(status_phrases.phrases(), status_phrases.ZH_TW)       # the module runs as zh_TW
        use_language('en')
        self.assertIs(status_phrases.phrases(), status_phrases.EN)
        back_to_source()                                                      # none installed
        self.assertIs(status_phrases.phrases(), status_phrases.EN)

    def test_a_pick_is_from_the_list(self):
        rng = random.Random(7)
        for _ in range(200):
            self.assertIn(status_phrases.pick('zh_TW', chooser=rng.choice), status_phrases.ZH_TW)

    def test_a_pick_never_repeats_the_previous_one(self):
        # `first` would pick the previous phrase again if it were still a candidate
        self.assertEqual(status_phrases.pick('zh_TW', previous='研墨中', chooser=first), '蘸墨中')
        self.assertEqual(status_phrases.pick('zh_TW', chooser=first), '研墨中')
        rng = random.Random(1)
        previous = None
        for _ in range(500):
            current = status_phrases.pick('en', previous=previous, chooser=rng.choice)
            self.assertNotEqual(current, previous)
            previous = current

    def test_a_one_entry_list_may_repeat(self):
        with mock.patch.object(status_phrases, 'EN', ('Inking',)):
            self.assertEqual(status_phrases.pick('en', previous='Inking', chooser=first), 'Inking')

    def test_every_phrase_can_be_picked(self):
        rng = random.Random(3)
        seen, previous = set(), None
        for _ in range(3000):
            previous = status_phrases.pick('zh_TW', previous=previous, chooser=rng.choice)
            seen.add(previous)
        self.assertEqual(seen, set(status_phrases.ZH_TW))


class TheLabel(unittest.TestCase):
    def setUp(self):
        self.playful = True
        self.chosen = []
        self.rng = random.Random(11)

        def chooser(items):
            pick = self.rng.choice(items)
            self.chosen.append(pick)
            return pick

        self.badge = RecIndicator(playful_source=lambda: self.playful, phrase_chooser=chooser)
        self.addCleanup(self.badge.deleteLater)
        self.addCleanup(self.badge.hide)

    def transcription(self):
        """One dictation: Recording, then Transcribing, then back to idle."""
        self.badge.updateStatus('recording')
        self.badge.updateStatus('transcribing')
        text = self.badge.text()
        self.badge.updateStatus('idle')
        return text

    def test_transcribing_shows_a_phrase_of_the_chinese_list(self):
        self.badge.updateStatus('transcribing')
        self.assertIn(self.badge.text(), status_phrases.ZH_TW)
        self.assertEqual(self.badge.icon_name(), 'logo')

    def test_the_phrase_stays_the_same_for_the_whole_transcription(self):
        self.badge.updateStatus('recording')
        self.badge.updateStatus('transcribing')
        phrase = self.badge.text()
        for _ in range(20):
            self.badge.updateStatus('transcribing')       # e.g. a repeated status signal
            self.assertEqual(self.badge.text(), phrase)
        self.assertEqual(len(self.chosen), 1)             # picked once, not once per update

    def test_the_next_transcription_never_repeats_the_previous_phrase(self):
        previous = self.transcription()
        for _ in range(300):
            current = self.transcription()
            self.assertNotEqual(current, previous)
            previous = current

    def test_transcriptions_use_many_different_phrases(self):
        self.assertGreater(len({self.transcription() for _ in range(100)}), 20)

    def test_the_phrase_after_an_error_is_a_new_one(self):
        first_phrase = self.transcription()
        self.badge.updateStatus('error')
        self.badge.updateStatus('transcribing')
        self.assertNotEqual(self.badge.text(), first_phrase)

    def test_recording_and_error_texts_are_unchanged(self):
        self.badge.updateStatus('recording')
        self.assertEqual(self.badge.text(), 'REC')
        self.badge.updateStatus('error')
        self.assertEqual(self.badge.text(), '錯誤')

    def test_off_it_is_the_plain_text_every_time(self):
        self.playful = False
        for _ in range(5):
            self.assertEqual(self.transcription(), '轉寫中')
        self.assertEqual(self.chosen, [])                 # nothing was even picked

    def test_the_setting_is_read_every_time_transcribing_starts(self):
        self.assertIn(self.transcription(), status_phrases.ZH_TW)
        self.playful = False
        self.assertEqual(self.transcription(), '轉寫中')
        self.playful = True
        self.assertIn(self.transcription(), status_phrases.ZH_TW)

    def test_a_notice_between_two_transcriptions_does_not_keep_the_phrase(self):
        phrase = self.transcription()
        self.badge.updateStatus('idle')
        self.badge.show_notice('notice', '#21BA45')
        self.badge.updateStatus('transcribing')
        self.assertNotEqual(self.badge.text(), phrase)

    def test_the_width_morph_runs_to_the_width_of_the_phrase(self):
        # the shortest and the longest phrase: each REC -> Transcribing morph ends at its own width
        widths = {}
        for phrase in ('煮字中', '熱騰騰出爐中'):
            self.badge._phrase_chooser = lambda items, phrase=phrase: phrase
            self.badge._last_phrase = None
            self.badge.updateStatus('recording')
            start = self.badge.width()
            self.badge.updateStatus('transcribing')
            self.assertEqual(self.badge.text(), phrase)
            self.badge._morph_frame(0.0)
            self.assertEqual(self.badge.width(), start)           # starts from the REC width
            self.badge._morph_frame(1.0)
            self.assertEqual(self.badge.width(), self.badge.sizeHint().width(), phrase)
            widths[phrase] = self.badge.width()
            self.badge.updateStatus('idle')
        self.assertLess(widths['煮字中'], widths['熱騰騰出爐中'])

    def test_the_label_stays_a_pill_with_the_longest_phrase(self):
        self.badge._phrase_chooser = lambda items: '熱騰騰出爐中'
        self.badge.updateStatus('transcribing')
        self.assertGreater(self.badge.width(), self.badge.height())
        self.assertEqual(self.badge.height(), self.badge.sizeHint().height())

    def test_the_default_reads_the_setting(self):
        from test_settings_widgets import patched_config
        from whisperwriter.utils import ConfigManager
        patched_config(self, **{PATH: True})
        badge = RecIndicator(phrase_chooser=first)
        self.addCleanup(badge.deleteLater)
        self.addCleanup(badge.hide)
        badge.updateStatus('transcribing')
        self.assertEqual(badge.text(), '研墨中')
        ConfigManager.set_config_value(False, 'misc', 'playful_status_text')
        badge.updateStatus('idle')
        badge.updateStatus('transcribing')
        self.assertEqual(badge.text(), '轉寫中')

    def test_without_a_loaded_configuration_it_is_the_plain_text(self):
        from whisperwriter.utils import ConfigManager
        with mock.patch.object(ConfigManager, '_instance', None):
            badge = RecIndicator()
            self.addCleanup(badge.deleteLater)
            self.addCleanup(badge.hide)
            badge.updateStatus('transcribing')
            self.assertEqual(badge.text(), '轉寫中')


class English(unittest.TestCase):
    def setUp(self):
        use_language('en')
        self.addCleanup(use_language, 'zh_TW')
        self.playful = True
        self.badge = RecIndicator(playful_source=lambda: self.playful)
        self.addCleanup(self.badge.deleteLater)
        self.addCleanup(self.badge.hide)

    def test_the_english_interface_uses_the_english_list(self):
        for _ in range(30):
            self.badge.updateStatus('transcribing')
            self.assertIn(self.badge.text(), status_phrases.EN)
            self.badge.updateStatus('idle')

    def test_off_it_is_the_plain_english_text(self):
        self.playful = False
        self.badge.updateStatus('transcribing')
        self.assertEqual(self.badge.text(), 'Transcribing')


class TheSetting(unittest.TestCase):
    def meta(self):
        node = config_models.ui_schema()
        for key in PATH.split('.'):
            node = node[key]
        return node

    def test_a_live_portable_bool_that_is_on_by_default(self):
        meta = self.meta()
        self.assertEqual(meta['type'], 'bool')
        self.assertIs(meta['value'], True)
        self.assertEqual((meta['apply'], meta['portability']), ('live', 'portable'))
        self.assertIs(config_models.Config().misc.playful_status_text, True)

    def test_it_sits_under_the_style_in_the_feedback_section(self):
        meta = self.meta()
        self.assertEqual((meta['tab'], meta['section']), ('recording_options', 'Feedback'))
        self.assertEqual(meta['display_after'], 'misc.status_style')

    def test_it_applies_only_while_the_status_window_is_on(self):
        conditions = config_models.conditions_of(('misc', 'playful_status_text'))
        self.assertEqual({c['setting']: c['in'] for c in conditions},
                         {'misc.status_indicator': [True], 'misc.status_style': ['bar']})    # #255

    def test_a_new_key_with_a_default_needs_no_schema_step(self):
        from whisperwriter import config_upgrade
        config = {'schema_version': config_models.SCHEMA_VERSION, 'misc': {}}
        config_upgrade.upgrade(config)
        self.assertEqual(config, {'misc': {}})
        self.assertIs(config_models.Config(**config).misc.playful_status_text, True)

    def test_the_window_shows_a_titled_toggle_and_greys_it_with_the_status_window(self):
        from test_settings_conformance import ENVIRONMENTS, env_window
        w = env_window(self, ENVIRONMENTS['linux (all tools)'])
        setting = w.settings[PATH]
        self.assertEqual(setting.kind, 'toggle')
        self.assertEqual(setting.widget.text(), '趣味狀態文字')
        switch = w.settings['misc.status_indicator']
        self.assertTrue(setting.field.control.isEnabled())
        switch.set_value(False)
        self.assertFalse(setting.field.control.isEnabled())
        self.assertIs(setting.value(), True)                       # never cleared
        switch.set_value(True)
        self.assertTrue(setting.field.control.isEnabled())

    def test_the_description_says_what_off_shows(self):
        from test_settings_conformance import ENVIRONMENTS, env_window
        w = env_window(self, ENVIRONMENTS['linux (all tools)'])
        tip = w.settings[PATH].field.control.toolTip() or w.settings[PATH].widget.toolTip()
        self.assertIn('轉寫中', tip)


if __name__ == '__main__':
    unittest.main()
