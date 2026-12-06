# Copyright 2026 Iblis Lin <iblis@apache.org>
# SPDX-License-Identifier: Apache-2.0
"""
0.2.1 UI items on the settings window's Recording tab:

- #33 the sound-device dropdown has a `ui labeled input` label before it that holds only the
  Phosphor `microphone` icon (a generic `ui(prefix_icon=...)` option), and the device comes
  BEFORE the recording mode, which then sits next to the silence / minimum durations it governs;
- #35 `ui(row=...)`: consecutive fields of one tab with the same row name share one row.

Run:  QT_QPA_PLATFORM=offscreen ~/venv/whisper-writer/bin/python -m unittest tests.test_settings_recording_tab
"""
import os
import sys
import unittest

REPO = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(REPO, 'src'))
sys.path.insert(0, os.path.join(REPO, 'tests'))
os.environ.setdefault('QT_QPA_PLATFORM', 'offscreen')

from PySide6.QtWidgets import QApplication  # noqa: E402

APP = QApplication.instance() or QApplication(sys.argv)

import config_models  # noqa: E402
from semantic_qt import Dropdown, IconPrefixedInput  # noqa: E402
from semantic_qt.stylesheet import ROLE  # noqa: E402
from test_settings_conformance import ENVIRONMENTS, env_window, themed  # noqa: E402
from test_settings_layout import tab_order  # noqa: E402
from ui import settings_window as sw  # noqa: E402
from ui import settings_widgets  # noqa: E402

LINUX = ENVIRONMENTS['linux (all tools)']
WIN = ENVIRONMENTS['win32']
DEVICE = 'recording_options.sound_device'
MODE = 'recording_options.recording_mode'


class DevicePrefixLabel(unittest.TestCase):
    """#33 (a): a left label with only the microphone icon, declared in the model."""

    def test_the_model_declares_the_icon_and_the_window_never_names_the_setting(self):
        meta = config_models.RecordingOptions.model_fields['sound_device'].json_schema_extra
        self.assertEqual(meta['prefix_icon'], 'microphone')
        with open(os.path.join(REPO, 'src', 'ui', 'settings_window.py'), encoding='utf-8') as f:
            source = f.read()
        self.assertEqual(source.count('microphone'), 1, 'only the tab column icon names it')
        self.assertIn("meta.get('prefix_icon')", source)

    def test_the_dropdown_sits_in_a_labeled_input_with_an_icon_only_label(self):
        themed(self)
        for environment in (WIN, LINUX):
            w = env_window(self, environment)
            setting = w.settings[DEVICE]
            widget = setting.widget
            self.assertIsInstance(widget, settings_widgets.SoundDeviceInput)
            prefix = widget.prefix
            self.assertIsInstance(prefix, IconPrefixedInput)
            self.assertIs(prefix.control, widget.dropdown)
            self.assertIsInstance(widget.dropdown, Dropdown)
            self.assertEqual(prefix.label.text(), '')          # the icon and nothing else
            self.assertFalse(prefix.label.icon.isNull())
            self.assertEqual(prefix.label.property(ROLE), 'left-input-label')

    def test_the_label_is_left_of_the_dropdown_and_as_tall_as_it(self):
        themed(self)
        w = env_window(self, LINUX)
        w.show()
        w.tabs.setCurrentIndex(w.tab_categories.index('recording_options'))
        APP.processEvents()
        prefix = w.settings[DEVICE].widget.prefix
        self.assertLess(prefix.label.geometry().right(), prefix.control.geometry().left() + 1)
        self.assertEqual(prefix.label.height(), prefix.control.height())
        # the refresh button stays after the dropdown, outside the labeled input
        refresh = w.settings[DEVICE].widget.refresh_button
        self.assertGreater(refresh.mapTo(w, refresh.rect().topLeft()).x(),
                           prefix.control.mapTo(w, prefix.control.rect().topRight()).x())

    def test_only_the_setting_that_declares_a_prefix_has_one(self):
        w = env_window(self, LINUX)
        with_prefix = [p for p, s in w.settings.items() if s.meta.get('prefix_icon')]
        self.assertEqual(with_prefix, [DEVICE])

    def test_a_widget_without_a_prefix_slot_fails_loudly(self):
        # a typo in the schema must not silently draw nothing
        meta = {'type': 'int', 'value': 3, 'min': 0, 'max': 9, 'prefix_icon': 'microphone',
                'apply': 'live'}
        w = env_window(self, LINUX)
        with self.assertRaises(TypeError):
            sw.Setting(w, 'recording_options', None, 'invented', meta)


class DeviceBeforeMode(unittest.TestCase):
    """#33 (b): the device first, then the mode, then the durations the mode governs."""

    def test_the_tab_order(self):
        for environment in (WIN, LINUX):
            w = env_window(self, environment)
            names = [name for kind, name in tab_order(w, 'recording_options') if kind == 'field']
            self.assertLess(names.index(DEVICE), names.index(MODE))
            self.assertEqual(names[names.index(MODE) + 1:names.index(MODE) + 3],
                             ['recording_options.silence_duration', 'recording_options.min_duration'])

    def test_the_stored_order_is_not_changed(self):
        # the order is display metadata: the declaration (and so the written file) is as before
        keys = list(config_models.RecordingOptions.model_fields)
        self.assertLess(keys.index('recording_mode'), keys.index('sound_device'))
        meta = config_models.RecordingOptions.model_fields['sound_device'].json_schema_extra
        self.assertEqual(meta['display_after'], 'input_backend')


if __name__ == '__main__':
    unittest.main()
