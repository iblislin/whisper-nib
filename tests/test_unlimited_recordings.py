# Copyright 2026 Iblis Lin <iblis@apache.org>
# SPDX-License-Identifier: Apache-2.0
"""
rc.6 item 9: 「儲存錄音」 can be unlimited. Stored as `misc.save_recordings: -1` (0 still keeps
none, N > 0 keeps the latest N); nothing is ever pruned for -1. The settings window shows a
「不限」 toggle at the right end of the title row (0.2.1 #67) for ANY int setting that
declares `ui(unlimited=...)`; it must not name the setting.

Run:  QT_QPA_PLATFORM=offscreen ~/venv/whisper-nib-314/bin/python -m unittest discover -s tests -p test_unlimited_recordings.py
"""
import os
import sys
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import sandboxed  # noqa: E402,F401
import os
import sys
import tempfile
import unittest
from unittest import mock

REPO = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(REPO, 'src'))
sys.path.insert(0, os.path.join(REPO, 'tests'))
from i18n_support import back_to_source, use_language, zh_tw_module  # noqa: E402
zh_tw_module(globals())
os.environ.setdefault('QT_QPA_PLATFORM', 'offscreen')

import numpy as np  # noqa: E402
from PySide6.QtWidgets import QApplication  # noqa: E402

APP = QApplication.instance() or QApplication(sys.argv)

from whisperwriter import config_models  # noqa: E402
from whisperwriter import transcription as tr  # noqa: E402
from whisperwriter.ui.widgets.number_input import NumberInput  # noqa: E402
from whisperwriter.ui.widgets.toggle import Toggle  # noqa: E402
from test_settings_widgets import window  # noqa: E402
from whisperwriter.utils import ConfigManager  # noqa: E402

PATH = 'misc.save_recordings'
KEYS = ('misc', 'save_recordings')
AUDIO = np.zeros(1600, dtype=np.int16)


class Schema(unittest.TestCase):
    def test_minus_one_is_valid_and_below_it_is_not(self):
        self.assertIsNone(config_models.field_error(KEYS, -1))
        self.assertIsNone(config_models.field_error(KEYS, 0))
        self.assertIsNone(config_models.field_error(KEYS, 500))
        self.assertTrue(config_models.field_error(KEYS, -2))

    def test_the_default_is_still_none_kept(self):
        self.assertEqual(config_models.Config().misc.save_recordings, 0)

    def test_the_metadata_declares_the_unlimited_value_and_its_words(self):
        meta = config_models.ui_schema()['misc']['save_recordings']
        self.assertEqual(meta['unlimited'], -1)
        self.assertEqual(meta['min'], -1)
        self.assertEqual(meta['unlimited_text'], 'Keep all')

    def test_the_settings_that_can_be_unlimited(self):
        found = {path: meta['unlimited'] for path, meta in schema_entries() if 'unlimited' in meta}
        self.assertEqual(found, {PATH: -1, 'recording_options.max_duration': 0,
                                 'misc.capture_max_hours': 0})      # #376
        for path, meta in schema_entries():     # every one has its words for the disabled number
            if 'unlimited' in meta:
                self.assertTrue(meta.get('unlimited_text'), path)

    def test_the_description_says_minus_one_and_the_quality_has_the_disk_estimate(self):
        fields = config_models.Misc.model_fields
        self.assertIn('-1', fields['save_recordings'].description)
        self.assertIn('Recording quality', fields['save_recordings'].description)
        help_of = config_models.field_meta(('misc', 'recording_quality'))['option_help']     # #247
        self.assertIn('145 to 190 MB per hour', help_of['original'])
        self.assertIn('115 MB per hour', help_of['small'])


def schema_entries():
    for category, entries in config_models.ui_schema().items():
        for key, node in entries.items():
            if 'value' in node:
                yield f'{category}.{key}', node
            else:
                for sub, meta in node.items():
                    yield f'{category}.{key}.{sub}', meta


class Pruning(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        patcher = mock.patch.object(tr, 'recordings_dir', return_value=self.tmp.name)
        patcher.start()
        self.addCleanup(patcher.stop)
        self.old = [f'2026010{i}-000000-000.wav' for i in range(1, 6)]
        for name in self.old:
            open(os.path.join(self.tmp.name, name), 'wb').close()

    def wavs(self):
        return sorted(n for n in os.listdir(self.tmp.name) if n.endswith('.wav'))

    def test_minus_one_never_prunes(self):
        name = tr.save_recording(AUDIO, -1)
        self.assertEqual(self.wavs(), sorted(self.old + [name]))

    def test_n_keeps_the_latest_n(self):
        name = tr.save_recording(AUDIO, 2)
        self.assertEqual(self.wavs(), sorted(self.old + [name])[-2:])

    def test_the_control_zero_would_have_pruned_everything(self):
        # control: the same folder DOES lose files for a positive keep, so the -1 test above
        # is not passing because nothing could be removed
        tr.save_recording(AUDIO, 1)
        self.assertEqual(len(self.wavs()), 1)


class Transcribe(unittest.TestCase):
    def saved(self, keep):
        def value(*keys):
            return {('misc', 'save_recordings'): keep,
                    ('model_options', 'use_api'): False}.get(keys)
        with mock.patch.object(tr.ConfigManager, 'get_config_value', side_effect=value), \
                mock.patch.object(tr, 'save_recording', return_value='a.wav') as save, \
                mock.patch.object(tr, 'log_recording'), \
                mock.patch.object(tr, 'transcribe_local', return_value='raw'), \
                mock.patch.object(tr, 'post_process_transcription', return_value='raw'):
            tr.transcribe(AUDIO)
            self.assertTrue(tr.finish_recordings(20))       # written by its own thread (#247)
        return save

    def test_minus_one_saves_every_dictation_without_a_limit(self):
        save = self.saved(-1)
        save.assert_called_once()
        self.assertEqual(save.call_args.args[1], -1)

    def test_zero_saves_nothing(self):
        self.saved(0).assert_not_called()

    def test_n_saves_and_keeps_n(self):
        save = self.saved(3)
        self.assertEqual(save.call_args.args[1], 3)


class Toggle_(unittest.TestCase):
    def setting(self, **overrides):
        self.w = window(self, **overrides)
        return self.w.settings[PATH]

    def test_a_toggle_sits_at_the_right_end_of_the_title_row(self):
        setting = self.setting()
        self.assertIsInstance(setting.widget, NumberInput)       # the rules table still holds
        toggle = setting.unlimited_toggle
        self.assertIsInstance(toggle, Toggle)
        self.assertEqual(toggle.text(), '不限')
        self.assertTrue(setting.field.isAncestorOf(toggle))
        self.assertFalse(toggle.isChecked())
        # a widget of the label row of fomantic-qt's FormField, at its right end (#16 F4)
        form = setting.field.form
        self.assertIs(toggle.parentWidget(), form)
        self.assertEqual(form.label_widgets(), [toggle])

    def test_stored_minus_one_is_toggled_on_the_number_disabled_and_saying_keep_all(self):
        setting = self.setting(**{PATH: -1})
        self.assertTrue(setting.unlimited_toggle.isChecked())
        self.assertFalse(setting.widget.isEnabled())
        self.assertEqual(setting.widget.lineEdit().text(), '保留全部')
        self.assertEqual(setting.value(), -1)

    def test_every_declared_unlimited_value_shows_as_the_toggle_on(self):
        for path, value in (('misc.save_recordings', -1), ('recording_options.max_duration', 0)):
            with self.subTest(path=path):
                setting = window(self, **{path: value}).settings[path]
                self.assertTrue(setting.unlimited_toggle.isChecked())
                self.assertEqual(setting.value(), value)
                self.assertEqual(setting.value(), setting.meta['unlimited'])

    def test_the_convention_is_declared_only_by_unlimited(self):
        for path, meta in schema_entries():
            self.assertNotIn('min_text', meta, path)

    def test_a_number_is_a_number(self):
        setting = self.setting(**{PATH: 25})
        self.assertFalse(setting.unlimited_toggle.isChecked())
        self.assertTrue(setting.widget.isEnabled())
        self.assertEqual(setting.value(), 25)

    def test_zero_is_still_none_kept(self):
        setting = self.setting(**{PATH: 0})
        self.assertFalse(setting.unlimited_toggle.isChecked())
        self.assertEqual(setting.value(), 0)

    def test_the_number_cannot_be_minus_one(self):
        setting = self.setting()
        self.assertEqual(setting.widget.minimum(), 0)

    def test_the_toggle_round_trips_and_gives_the_number_back(self):
        setting = self.setting(**{PATH: 40})
        setting.unlimited_toggle.setChecked(True)
        self.assertEqual(setting.value(), -1)
        self.assertFalse(setting.widget.isEnabled())
        setting.unlimited_toggle.setChecked(False)
        self.assertEqual(setting.value(), 40)
        self.assertTrue(setting.widget.isEnabled())
        self.assertEqual(setting.widget.lineEdit().text(), '40')

    def test_set_value_follows_the_stored_value(self):
        setting = self.setting(**{PATH: 7})
        setting.set_value(-1)
        self.assertTrue(setting.unlimited_toggle.isChecked())
        setting.set_value(9)
        self.assertFalse(setting.unlimited_toggle.isChecked())
        self.assertEqual(setting.value(), 9)

    def test_toggling_is_an_unapplied_change_and_applying_writes_minus_one(self):
        setting = self.setting(**{PATH: 5})
        self.w.mark_clean()
        self.assertFalse(self.w.has_unsaved_changes())
        setting.unlimited_toggle.setChecked(True)
        self.assertTrue(self.w.has_unsaved_changes())
        self.assertEqual(self.w.changed_paths(), [PATH])
        with mock.patch.object(ConfigManager, 'save_config'), \
                mock.patch('whisperwriter.ui.settings_window.credentials'):
            self.assertIsNotNone(self.w.apply_settings())
        self.assertEqual(ConfigManager.get_config_value(*KEYS), -1)

    def test_a_valid_form_with_the_toggle_on_has_no_error(self):
        setting = self.setting(**{PATH: -1})
        self.assertIsNone(setting.validate())
        self.assertEqual(setting.field.error(), '')
        self.assertTrue(self.w.ok_button.isEnabled())

    def test_the_toggle_has_a_tooltip_with_the_setting_description(self):
        setting = self.setting()
        self.assertEqual(setting.unlimited_toggle.toolTip(), setting.widget.toolTip())

    def test_a_setting_that_does_not_declare_it_has_no_toggle(self):
        w = window(self)
        others = [s for s in w.settings.values() if s.kind == 'number' and 'unlimited' not in s.meta]
        self.assertTrue(others)     # control: there are other numbers
        for s in others:
            self.assertIsNone(s.unlimited_toggle, s.path)

    def test_the_window_does_not_name_the_setting(self):
        import inspect
        from whisperwriter.ui import settings_window
        self.assertNotIn('save_recordings', inspect.getsource(settings_window))

    def test_english_wording(self):
        back_to_source()
        self.addCleanup(use_language, 'zh_TW')
        setting = self.setting(**{PATH: -1})
        self.assertEqual(setting.unlimited_toggle.text(), 'Unlimited')
        self.assertEqual(setting.widget.lineEdit().text(), 'Keep all')


if __name__ == '__main__':
    unittest.main()
