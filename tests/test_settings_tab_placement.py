# Copyright 2026 Iblis Lin <iblis@apache.org>
# SPDX-License-Identifier: Apache-2.0
"""
rc.6 items 12 and 13: display placement. A setting can declare `ui(tab=...)` to show on another
tab of the settings window, under its own `section` header, without moving in the configuration
file; the window never names the setting.

- item 12: 「儲存錄音」 and 「錄音資料夾」 show on the tab 「修正」 (rc.8 item 5; 「修正與錄音」 in rc.6), under 「錄音保存」,
  right after 「清單顯示筆數」;
- item 13: 「完成時提示音」 and 「顯示狀態視窗」 show at the end of the 錄音 tab under 「提示」.

Run:  QT_QPA_PLATFORM=offscreen ~/venv/whisper-nib-314/bin/python -m unittest discover -s tests -p test_settings_tab_placement.py
"""
import os
import sys
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import sandboxed  # noqa: E402,F401
import inspect
import os
import sys
import unittest
from unittest import mock

REPO = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(REPO, 'src'))
sys.path.insert(0, os.path.join(REPO, 'tests'))
from i18n_support import back_to_source, use_language, zh_tw_module  # noqa: E402
zh_tw_module(globals())
os.environ.setdefault('QT_QPA_PLATFORM', 'offscreen')

from PySide6.QtWidgets import QApplication  # noqa: E402

APP = QApplication.instance() or QApplication(sys.argv)

from whispernib import config_models  # noqa: E402
from test_settings_conformance import ENVIRONMENTS, env_window  # noqa: E402
from test_settings_layout import tab_order  # noqa: E402
from whispernib.ui import settings_window as sw  # noqa: E402
from whispernib.utils import ConfigManager  # noqa: E402

WIN = ENVIRONMENTS['win32']
LINUX = ENVIRONMENTS['linux (all tools)']

KEEPING = ('misc.save_recordings', 'misc.recording_quality', 'misc.recordings_dir')    # quality: #247
COMPATIBILITY = ('post_processing.paste_key_hold_ms',)    # #184: the end of the Misc page
FEEDBACK = ('misc.noise_on_completion', 'misc.status_indicator', 'misc.status_position',   # rc.8 item 4
            'misc.status_style', 'misc.status_style_custom', 'misc.status_waveform',    # #255
            'misc.status_ripples', 'misc.status_ripple_waves', 'misc.status_ripples_follow_voice',
            'misc.status_place',    # #254: a control in the row of the position
            'misc.status_opacity',    # 0.2.2 #10
            'misc.status_size',    # #487
            'misc.transcript_box_width',    # #254
            'misc.transcript_font',    # #89
            'misc.transcript_typing_ms',    # 2026-12-14
            'misc.playful_status_text',    # 0.2.2 #70
            'misc.streaming_partials',    # #66 M0
            'misc.whisper_stream_preview')    # #71


def schema_meta(path):
    node = config_models.ui_schema()
    for key in path.split('.'):
        node = node[key]
    return node


class Metadata(unittest.TestCase):
    def test_the_recordings_settings_declare_the_correction_tab(self):
        for path in KEEPING:
            meta = schema_meta(path)
            self.assertEqual(meta['tab'], 'correction_popup', path)
            self.assertEqual(meta['section'], 'Keeping recordings', path)

    def test_the_feedback_settings_declare_the_recording_tab(self):
        for path in FEEDBACK:
            meta = schema_meta(path)
            self.assertEqual(meta['tab'], 'recording_options', path)
            self.assertEqual(meta['section'], 'Feedback', path)

    def test_the_compatibility_settings_declare_the_misc_tab(self):
        for path in COMPATIBILITY:
            meta = schema_meta(path)
            self.assertEqual(meta['tab'], 'misc', path)
            self.assertEqual(meta['section'], 'Compatibility', path)

    def test_nothing_else_is_moved(self):
        moved = []
        for category, entries in config_models.ui_schema().items():
            for key, node in entries.items():
                metas = [(f'{category}.{key}', node)] if 'value' in node else [
                    (f'{category}.{key}.{k}', m) for k, m in node.items()]
                moved += [path for path, meta in metas if 'tab' in meta]
        self.assertEqual(sorted(moved), sorted(
            KEEPING + FEEDBACK + COMPATIBILITY + ('post_processing.exact_replace',)))    # #85

    def test_the_configuration_keys_stay_where_they_are(self):
        defaults = config_models.Config().model_dump()
        for path in KEEPING + FEEDBACK:
            category, key = path.split('.')
            self.assertIn(key, defaults[category], path)
        self.assertNotIn('save_recordings', defaults['correction_popup'])
        self.assertNotIn('noise_on_completion', defaults['recording_options'])

    def test_the_apply_levels_are_unchanged(self):
        self.assertEqual(config_models.apply_level(('misc', 'save_recordings')), 'live')
        self.assertEqual(config_models.apply_level(('misc', 'recordings_dir')), 'restart')

    def test_the_tab_title_comes_from_the_models(self):
        self.assertEqual(config_models.TAB_TITLES['correction_popup'], 'Correction')


class CorrectionTab(unittest.TestCase):
    def setUp(self):
        self.w = env_window(self, WIN)

    def test_the_tab_order(self):
        order = tab_order(self.w, 'correction_popup')
        self.assertEqual(order, [
            ('field', 'correction_popup.hotkey'),
            ('field', 'post_processing.exact_replace'),     # #85, Windows
            ('field', 'correction_popup.history_length'),
            ('header', '錄音保存'),
            ('field', 'misc.save_recordings'),
            ('field', 'misc.recording_quality'),    # #247
            ('field', 'misc.recordings_dir'),
        ])

    def test_the_list_length_and_the_keep_count_sit_side_by_side(self):
        names = [path for kind, path in tab_order(self.w, 'correction_popup') if kind == 'field']
        self.assertEqual(names.index('misc.save_recordings'),
                         names.index('correction_popup.history_length') + 1)

    def test_the_tab_is_named_correction_again(self):   # rc.8 item 5
        index = self.w.tab_categories.index('correction_popup')
        self.assertEqual(self.w.tabs.tabText(index), '修正')

    def test_the_misc_tab_keeps_the_others_and_has_no_empty_header(self):
        order = tab_order(self.w, 'misc')
        fields = [path for kind, path in order if kind == 'field']
        self.assertEqual(fields, ['misc.print_to_terminal', 'misc.log_dir', 'misc.ui_language',
                                  'misc.transcripts_low_priority',     # #79
                                  'misc.capture_max_hours',            # #376
                                  'misc.capture_live_text',            # #218
                                  'post_processing.paste_key_hold_ms'])   # #184, Windows
        # the one header is the section 「相容性」, directly before that setting (the block of
        # #159 follows it); a Linux window hides both (tests/test_run_as_admin_block.py)
        self.assertEqual([(kind, name) for kind, name in order if kind == 'header'],
                         [('header', '相容性')])
        self.assertEqual(order[-2:], [('header', '相容性'),
                                      ('field', 'post_processing.paste_key_hold_ms')])

    def test_the_setting_keeps_its_configuration_keys(self):
        setting = self.w.settings['misc.save_recordings']
        self.assertEqual(setting.keys, ('misc', 'save_recordings'))
        self.assertEqual(setting.category, 'misc')
        self.assertEqual(setting.field.objectName(), 'misc_save_recordings_field')

    def test_applying_writes_the_old_key(self):
        setting = self.w.settings['misc.save_recordings']
        setting.set_value(12)
        with mock.patch.object(ConfigManager, 'save_config'), \
                mock.patch('whispernib.ui.settings_window.credentials'):
            level = self.w.apply_settings()
        self.assertEqual(level, 'live')
        self.assertEqual(ConfigManager.get_config_value('misc', 'save_recordings'), 12)
        self.assertNotIn('save_recordings', ConfigManager.get_config_section('correction_popup'))

    def test_the_conditions_still_follow_the_setting_not_the_tab(self):
        # the models' own rules are looked up by the setting's keys
        self.assertTrue(config_models.applicability(('misc', 'save_recordings'), {}).applies)


class RecordingTab(unittest.TestCase):
    def setUp(self):
        self.w = env_window(self, WIN)

    def test_the_feedback_section_ends_the_tab_in_the_order_beep_then_status_window(self):
        order = tab_order(self.w, 'recording_options')
        tail = order[-18:]
        self.assertEqual(tail, [('header', '提示'), ('field', 'misc.noise_on_completion'),
                                ('field', 'misc.status_indicator'), ('field', 'misc.status_position'),
                                ('field', 'misc.status_style'),            # #255: beside the position
                                ('field', 'misc.playful_status_text'),     # under the style (#255)
                                ('field', 'misc.status_style_custom'),
                                ('field', 'misc.status_waveform'),
                                ('field', 'misc.status_ripples'),
                                ('field', 'misc.status_ripple_waves'),
                                ('field', 'misc.status_ripples_follow_voice'),
                                ('field', 'misc.status_opacity'),
                                ('field', 'misc.status_size'),    # #487
                                ('field', 'misc.transcript_box_width'),    # #254
                                ('field', 'misc.transcript_font'),    # #89
                                ('field', 'misc.transcript_typing_ms'),    # 2026-12-14
                                ('field', 'misc.streaming_partials'),      # #66 M0
                                ('field', 'misc.whisper_stream_preview')])      # #71

    def test_the_tab_keeps_its_own_settings_before_it(self):
        order = tab_order(self.w, 'recording_options')
        own = [path for kind, path in order if kind == 'field'
               and path.startswith('recording_options.')]
        self.assertGreater(len(own), 4)
        last_own = max(i for i, (kind, path) in enumerate(order) if path in own)
        self.assertLess(last_own, order.index(('header', '提示')))

    def test_on_linux_too(self):
        w = env_window(self, LINUX)
        self.assertEqual(tab_order(w, 'recording_options')[-18:][0], ('header', '提示'))
        self.assertEqual(
            [p for k, p in tab_order(w, 'correction_popup') if k == 'field'][-3:], list(KEEPING))

    def test_the_settings_are_in_the_window_once(self):
        self.assertEqual(len([p for p in self.w.settings if p == 'misc.save_recordings']), 1)
        # (#254: a setting `beside` another has a control in that one's field, and no field of its own)
        fields = [s.field for s in self.w.settings.values() if s.anchor is None]
        self.assertEqual(len(fields), len(set(map(id, fields))))
        beside = {path: s.anchor for path, s in self.w.settings.items() if s.anchor is not None}
        self.assertEqual(beside, {'misc.status_place': self.w.settings['misc.status_position']})


class English(unittest.TestCase):
    def test_titles(self):
        back_to_source()
        self.addCleanup(use_language, 'zh_TW')
        w = env_window(self, WIN)
        index = w.tab_categories.index('correction_popup')
        self.assertEqual(w.tabs.tabText(index), 'Correction')
        self.assertIn(('header', 'Keeping recordings'), tab_order(w, 'correction_popup'))
        self.assertIn(('header', 'Feedback'), tab_order(w, 'recording_options'))


class Generic(unittest.TestCase):
    def test_the_window_names_none_of_the_moved_settings(self):
        source = inspect.getsource(sw)
        # (`recordings_dir` is in it as the name of an app_paths default provider, `default_from`)
        for name in ('save_recordings', 'noise_on_completion', 'status_indicator',
                     'status_position', 'playful_status_text', 'status_opacity', 'status_size', 'Keeping recordings', 'Feedback'):
            self.assertNotIn(name, source, name)

    def test_a_setting_with_a_tab_shows_where_it_says_even_in_a_fake_schema(self):
        schema = {
            'one': {'a': {'value': True, 'type': 'bool'},
                    'moved': {'value': True, 'type': 'bool', 'tab': 'two', 'section': 'S'}},
            'two': {'b': {'value': True, 'type': 'bool'}},
        }
        entries = sw.tab_settings(schema, 'two')
        self.assertEqual([(c, k) for c, _s, k, _m in entries], [('two', 'b'), ('one', 'moved')])
        self.assertEqual([(c, k) for c, _s, k, _m in sw.tab_settings(schema, 'one')],
                         [('one', 'a')])

    def test_display_after_may_name_a_setting_of_another_category(self):
        schema = {
            'one': {'a': {'value': True, 'type': 'bool'}},
            'two': {'b': {'value': True, 'type': 'bool'},
                    'c': {'value': True, 'type': 'bool'}},
            'three': {'moved': {'value': True, 'type': 'bool', 'tab': 'two',
                                'display_after': 'two.b'}},
        }
        order = [k for _c, _s, k, _m in sw.tab_settings(schema, 'two')]
        self.assertEqual(order, ['b', 'moved', 'c'])


if __name__ == '__main__':
    unittest.main()
