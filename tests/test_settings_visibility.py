# Copyright 2026 Iblis Lin <iblis@apache.org>
# SPDX-License-Identifier: Apache-2.0
"""
The settings window shows the settings of the local model or the ones of the API, never both, and
offers no choice of the engine (#272).

Run:  QT_QPA_PLATFORM=offscreen ~/venv/whisper-nib-314/bin/python -m unittest tests.test_settings_visibility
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

from PySide6.QtWidgets import QApplication, QCheckBox, QLabel, QWidget  # noqa: E402

APP = QApplication.instance() or QApplication(sys.argv)

from whisperwriter.utils import ConfigManager  # noqa: E402
from whisperwriter.ui import settings_window as sw  # noqa: E402


class Rule(unittest.TestCase):
    def test_table(self):
        v = sw.model_option_visible
        # use_api: only the api section
        self.assertTrue(v('api', 'base_url', True, 'whispercpp'))
        self.assertFalse(v('local', 'vad_filter', True, 'whispercpp'))
        self.assertFalse(v('whispercpp', 'server_path', True, 'whispercpp'))
        # the local model: both local sections, nothing of the API
        self.assertFalse(v('api', 'base_url', False, 'whispercpp'))
        self.assertTrue(v('whispercpp', 'model_path', False, 'whispercpp'))
        self.assertTrue(v('local', 'vad_filter', False, 'whispercpp'))
        # it chooses whisper.cpp's max_context (0.3.0)
        self.assertTrue(v('local', 'condition_on_previous_text', False, 'whispercpp'))
        self.assertTrue(v('common', 'hotwords', False, 'whispercpp'))


class FalsyValues(unittest.TestCase):
    def test_false_zero_empty_are_kept_none_falls_back(self):
        # Regression: `value or default` showed use_gpu=False as checked and saved it back True.
        stored = {'a': False, 'b': 0, 'c': '', 'd': None, 'e': True}
        with mock.patch.object(sw.ConfigManager, 'get_config_value',
                               side_effect=lambda *keys: stored[keys[-1]]):
            got = [sw.SettingsWindow.get_config_value(None, 'cat', None, k, {'value': 'DEF'})
                   for k in 'abcde']
        self.assertEqual(got, [False, 0, '', 'DEF', True])


class Window(unittest.TestCase):
    def setUp(self):
        cm = ConfigManager()
        cm.schema = cm.load_config_schema()
        cm.config = cm.load_default_config()
        p = mock.patch.object(ConfigManager, '_instance', cm)
        p.start()
        self.addCleanup(p.stop)
        self.w = sw.SettingsWindow()
        self.addCleanup(self.w.deleteLater)

    def hidden(self, name):
        # The whole stacked field (label + input + error prompt) is hidden or shown as one.
        widget = self.w.findChild(QWidget, f'model_options_{name}_input')
        field = self.w.findChild(QWidget, f'model_options_{name}_field')
        self.assertIsNotNone(widget, name)
        self.assertIsNotNone(field, name)
        self.assertTrue(field.isAncestorOf(widget), name)
        label = self.w.findChild(QLabel, f'model_options_{name}_label')
        if label is not None:
            self.assertTrue(field.isAncestorOf(label), f'{name}: label inside its field')
        return field.isHidden()

    def test_the_local_model_is_selected(self):
        self.assertFalse(self.hidden('whispercpp_model_path'))    # (0.2.1 #59: no server path)
        self.assertFalse(self.hidden('whispercpp_device'))
        self.assertFalse(self.hidden('local_vad_filter'))
        self.assertTrue(self.hidden('api_base_url'))

    def test_there_is_no_choice_of_the_engine(self):
        self.assertIsNone(self.w.findChild(QWidget, 'model_options_local_backend_input'))   # #272

    def test_switching_to_the_api_and_back_updates_the_view(self):
        # 0.2.1 #59: use_api is the 「本機模型｜API」 buttons
        group = self.w.findChild(sw.ButtonGroup, 'model_options_use_api_input')
        group.set_value(True)
        self.assertTrue(self.hidden('whispercpp_model_path'))
        self.assertTrue(self.hidden('local_vad_filter'))
        self.assertFalse(self.hidden('api_base_url'))
        group.set_value(False)
        self.assertFalse(self.hidden('whispercpp_model_path'))
        self.assertFalse(self.hidden('local_vad_filter'))
        self.assertTrue(self.hidden('api_base_url'))


if __name__ == '__main__':
    unittest.main()
