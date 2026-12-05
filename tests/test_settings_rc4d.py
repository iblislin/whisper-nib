# Copyright 2026 Iblis Lin <iblis@apache.org>
# SPDX-License-Identifier: Apache-2.0
"""
rc.4 wave D, the settings window side (docs/rc4-waveD-ledger.md).

Run:  QT_QPA_PLATFORM=offscreen ~/venv/whisper-writer/bin/python -m unittest discover -s tests -p test_settings_rc4d.py
"""
import os
import sys
import unittest

REPO = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(REPO, 'src'))
os.environ.setdefault('QT_QPA_PLATFORM', 'offscreen')

from PySide6.QtWidgets import QApplication  # noqa: E402

APP = QApplication.instance() or QApplication(sys.argv)

from test_settings_widgets import window  # noqa: E402


class T3TitlesInTheWindow(unittest.TestCase):
    def test_labels_are_the_titles(self):
        w = window(self)
        self.assertEqual(w.settings['model_options.api.base_url'].field.label.text(), 'Base URL')
        self.assertEqual(w.settings['model_options.whispercpp.use_gpu'].widget.text(), 'Use GPU')


class S1NoSampleRate(unittest.TestCase):
    def test_sample_rate_is_not_in_the_window(self):
        w = window(self)
        self.assertIn('recording_options.min_duration', w.settings)   # control
        self.assertNotIn('recording_options.sample_rate', w.settings)


import config_models  # noqa: E402
from test_settings_widgets import patched_config  # noqa: E402
from ui import settings_window as sw  # noqa: E402


def env_window(testcase, environment, **overrides):
    patched_config(testcase, **overrides)
    w = sw.SettingsWindow(environment=environment)
    testcase.addCleanup(w.deleteLater)
    return w


def tab_visible(w, title):
    titles = [w.tabs.tabText(i) for i in range(w.tabs.count())]
    return w.tabs.isTabVisible(titles.index(title))


WIN = config_models.Environment('win32', frozenset({'updater'})) \
    if hasattr(config_models, 'Environment') else None
LIN = config_models.Environment('linux', frozenset({'ctranslate2'})) \
    if hasattr(config_models, 'Environment') else None


class P3FakeWindowsOnLinux(unittest.TestCase):
    def test_input_backend_hidden_popup_hotkey_shown(self):
        w = env_window(self, WIN)
        self.assertTrue(w.settings['recording_options.input_backend'].field.isHidden())
        self.assertFalse(w.settings['correction_popup.hotkey'].field.isHidden())
        self.assertFalse(w.settings['updates.channel'].field.isHidden())
        self.assertTrue(tab_visible(w, 'Correction popup'))

    def test_linux_typing_tools_are_not_offered(self):
        w = env_window(self, WIN)
        options = w.settings['post_processing.input_method'].widget
        values = [options.itemData(i) for i in range(options.count())]
        self.assertEqual(values, ['pynput', 'clipboard'])


class P4Linux(unittest.TestCase):
    def test_windows_settings_and_their_tabs_are_hidden(self):
        w = env_window(self, LIN)
        self.assertFalse(w.settings['recording_options.input_backend'].field.isHidden())
        self.assertTrue(w.settings['correction_popup.hotkey'].field.isHidden())
        self.assertFalse(tab_visible(w, 'Correction popup'))
        self.assertFalse(tab_visible(w, 'Updates'))
        self.assertTrue(tab_visible(w, 'Misc'))      # control

    def test_a_missing_tool_greys_its_option_with_the_reason(self):
        w = env_window(self, LIN)
        combo = w.settings['post_processing.input_method'].widget
        index = [combo.itemData(i) for i in range(combo.count())].index('ydotool')
        item = combo.model().item(index)
        self.assertFalse(item.isEnabled())
        self.assertIn('ydotool', item.toolTip())

    def test_a_greyed_button_group_option(self):
        w = env_window(self, config_models.Environment('linux', frozenset()),
                       **{'model_options.local.backend': 'whispercpp'})
        group = w.settings['model_options.local.backend'].widget
        button = group.buttons[group.options().index('ctranslate2')]
        self.assertFalse(button.isEnabled())
        self.assertIn('CTranslate2', button.toolTip())
        self.assertTrue(group.buttons[group.options().index('whispercpp')].isEnabled())


if __name__ == '__main__':
    unittest.main()
