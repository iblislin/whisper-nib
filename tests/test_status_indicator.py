# Copyright 2026 Iblis Lin <iblis@apache.org>
# SPDX-License-Identifier: Apache-2.0
"""
rc.5 item 10: the upstream StatusWindow is gone; misc.hide_status_window and
misc.recording_indicator became one setting, misc.status_indicator (the floating RecIndicator).

Run:  QT_QPA_PLATFORM=offscreen ~/venv/whisper-nib-314/bin/python -m unittest tests.test_status_indicator
"""
import os
import sys
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import sandboxed  # noqa: E402,F401
import os
import re
import shutil
import subprocess
import sys
import tempfile
import unittest
from unittest import mock

import yaml

REPO = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(REPO, 'src'))

from whisperwriter import config_models  # noqa: E402
from whisperwriter.utils import ConfigManager  # noqa: E402


class Loader(unittest.TestCase):
    """Builds a ConfigManager from a user config in a temp dir, as the app does."""

    def setUp(self):
        self.saved_instance = ConfigManager._instance
        self.tmp = tempfile.mkdtemp()
        env = mock.patch.dict(os.environ, {'WHISPERWRITER_PROFILE': ''})
        env.start()
        self.addCleanup(env.stop)

    def tearDown(self):
        ConfigManager._instance = self.saved_instance
        shutil.rmtree(self.tmp, ignore_errors=True)

    def load(self, misc):
        path = os.path.join(self.tmp, 'config.yaml')
        with open(path, 'w', encoding='utf-8') as f:
            yaml.safe_dump({'misc': misc} if misc is not None else {}, f)
        cm = ConfigManager()
        cm.schema = cm.load_config_schema()
        cm.config = cm.load_default_config()
        ConfigManager._instance = cm
        cm.load_user_config(path)
        return cm

    def saved(self):
        path = os.path.join(self.tmp, 'saved.yaml')
        ConfigManager.save_config(path)
        with open(path, encoding='utf-8') as f:
            return yaml.safe_load(f)


class TheSetting(unittest.TestCase):
    def test_status_indicator_is_a_bool_on_by_default(self):
        entry = config_models.ui_schema()['misc']['status_indicator']
        self.assertEqual(entry['type'], 'bool')
        self.assertIs(entry['value'], True)
        self.assertEqual(entry['title'], 'Show status window')

    def test_the_tooltip_says_what_the_label_shows_and_that_the_tray_changes_either_way(self):
        text = config_models.ui_schema()['misc']['status_indicator']['description']
        for word in ('Recording', 'Transcribing', 'Error', 'tray'):
            self.assertIn(word, text)

    def test_the_two_old_settings_are_gone_from_the_schema(self):
        misc = config_models.ui_schema()['misc']
        self.assertNotIn('hide_status_window', misc)
        self.assertNotIn('recording_indicator', misc)


class Migration(Loader):
    def test_an_explicit_recording_indicator_wins(self):
        for stored in (True, False):
            for hidden in (True, False):
                with self.subTest(recording_indicator=stored, hide_status_window=hidden):
                    cm = self.load({'recording_indicator': stored, 'hide_status_window': hidden})
                    self.assertIs(cm.get_config_value('misc', 'status_indicator'), stored)

    def test_without_it_the_status_window_choice_decides(self):
        cm = self.load({'hide_status_window': True})
        self.assertIs(cm.get_config_value('misc', 'status_indicator'), False)
        cm = self.load({'hide_status_window': False})
        self.assertIs(cm.get_config_value('misc', 'status_indicator'), True)

    def test_with_neither_the_default_applies(self):
        for misc in (None, {}, {'save_recordings': 3}):
            with self.subTest(misc=misc):
                cm = self.load(misc)
                self.assertIs(cm.get_config_value('misc', 'status_indicator'), True)

    def test_an_explicit_new_value_beats_both_old_ones(self):
        cm = self.load({'status_indicator': False, 'recording_indicator': True,
                        'hide_status_window': False})
        self.assertIs(cm.get_config_value('misc', 'status_indicator'), False)

    def test_the_old_keys_are_not_kept_and_not_saved_again(self):
        cm = self.load({'recording_indicator': True, 'hide_status_window': True,
                        'save_recordings': 4})
        self.assertNotIn('recording_indicator', cm.get_config_section('misc'))
        self.assertNotIn('hide_status_window', cm.get_config_section('misc'))
        misc = self.saved()['misc']
        self.assertNotIn('recording_indicator', misc)
        self.assertNotIn('hide_status_window', misc)
        self.assertIs(misc['status_indicator'], True)
        self.assertEqual(misc['save_recordings'], 4)       # control: the rest is untouched

    def test_the_migration_also_covers_a_profile_overlay(self):
        os.makedirs(os.path.join(self.tmp, 'profiles'))
        overlay = os.path.join(self.tmp, 'profiles', 'p.yaml')
        with open(overlay, 'w', encoding='utf-8') as f:
            yaml.safe_dump({'misc': {'hide_status_window': True}}, f)
        with mock.patch.object(sys.modules['whisperwriter.utils'], 'PROFILES_DIR',
                               os.path.join(self.tmp, 'profiles')), \
                mock.patch.dict(os.environ, {'WHISPERWRITER_PROFILE': 'p'}):
            cm = self.load({})
        self.assertIs(cm.get_config_value('misc', 'status_indicator'), False)
        self.assertNotIn('hide_status_window', cm.get_config_section('misc'))


class MainWiring(unittest.TestCase):
    """main.WhisperWriterApp.apply_status_indicator follows misc.status_indicator, live."""

    def setUp(self):
        os.environ.setdefault('QT_QPA_PLATFORM', 'offscreen')
        from whisperwriter import main
        self.main = main
        self.host = main.WhisperWriterApp.__new__(main.WhisperWriterApp)
        self.host.rec_indicator = None
        self.wanted = True
        patches = [mock.patch.object(main, 'RecIndicator'),
                   mock.patch.object(ConfigManager, 'get_config_value',
                                     lambda *keys: self.wanted if keys == ('misc', 'status_indicator')
                                     else None)]
        self.indicator_class = patches[0].start()
        patches[1].start()
        for p in patches:
            self.addCleanup(p.stop)

    def test_on_creates_the_indicator_once(self):
        self.host.apply_status_indicator()
        self.host.apply_status_indicator()
        self.indicator_class.assert_called_once_with()
        self.assertIs(self.host.rec_indicator, self.indicator_class.return_value)

    def test_turning_it_off_hides_and_drops_it(self):
        self.host.apply_status_indicator()
        shown = self.host.rec_indicator
        self.wanted = False
        self.host.apply_status_indicator()
        self.assertIsNone(self.host.rec_indicator)
        shown.hide.assert_called_once_with()
        shown.deleteLater.assert_called_once_with()

    def test_turning_it_on_again_makes_a_new_one(self):
        self.wanted = False
        self.host.apply_status_indicator()
        self.assertIsNone(self.host.rec_indicator)
        self.indicator_class.assert_not_called()
        self.wanted = True
        self.host.apply_status_indicator()
        self.assertIsNotNone(self.host.rec_indicator)


class Deletion(unittest.TestCase):
    def test_the_status_window_module_is_gone(self):
        self.assertFalse(os.path.exists(os.path.join(REPO, 'src', 'whisperwriter', 'ui', 'status_window.py')))

    def test_nothing_imports_it(self):
        out = subprocess.run(['git', '-C', REPO, 'ls-files'], capture_output=True, text=True,
                             check=True).stdout.split('\n')
        scanned, hits = 0, []
        for rel in out:
            if not rel.endswith(('.py', '.spec', '.yml', '.yaml', '.toml')):
                continue
            if rel == 'tests/test_status_indicator.py' or not os.path.isfile(os.path.join(REPO, rel)):
                continue
            with open(os.path.join(REPO, rel), encoding='utf-8') as f:
                text = f.read()
            scanned += 1
            if re.search(r'ui\.status_window|from ui import[^\n]*status_window|import status_window'
                         r'|\bStatusWindow\b', text):
                hits.append(rel)
        self.assertGreater(scanned, 50, 'control: the scan read the tracked sources')
        self.assertEqual(hits, [])

    def test_the_scan_pattern_catches_an_import(self):
        # control: the pattern used above matches what it is meant to find
        self.assertTrue(re.search(r'ui\.status_window', 'from ui.status_window import StatusWindow'))


if __name__ == '__main__':
    unittest.main()
