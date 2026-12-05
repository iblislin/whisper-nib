# Copyright 2026 Iblis Lin <iblis@apache.org>
# SPDX-License-Identifier: Apache-2.0
"""
The settings window against the pydantic config models (src/config_models.py): saving through
the validating facade, the window generated from the models, and loader/UI consistency.
Entries G4, H* and I* of docs/config-pydantic-test-list.md.

Run:  QT_QPA_PLATFORM=offscreen ~/venv/whisper-writer/bin/python -m unittest tests.test_settings_models
"""
import os
import sys
import unittest
from unittest import mock

REPO = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(REPO, 'src'))
sys.path.insert(0, os.path.join(REPO, 'tests'))   # the shared rc.3 reference helpers
os.environ.setdefault('QT_QPA_PLATFORM', 'offscreen')

from PySide6.QtWidgets import QApplication, QPushButton  # noqa: E402

APP = QApplication.instance() or QApplication(sys.argv)

from utils import ConfigManager  # noqa: E402
from ui import settings_window as sw  # noqa: E402


def window(case, **overrides):
    """A settings window over a default config with `overrides` ({'a.b.c': value})."""
    cm = ConfigManager()
    cm.schema = cm.load_config_schema()
    cm.config = cm.load_default_config()
    for path, value in overrides.items():
        node = cm.config
        *parents, leaf = path.split('.')
        for key in parents:
            node = node[key]
        node[leaf] = value
    patch = mock.patch.object(ConfigManager, '_instance', cm)
    patch.start()
    case.addCleanup(patch.stop)
    w = sw.SettingsWindow()
    case.addCleanup(w.deleteLater)
    return w


def save(w):
    """Press Save without touching .env, the real config file or a modal box."""
    with mock.patch.object(sw, 'set_key'), \
            mock.patch.object(ConfigManager, 'save_config') as save_config, \
            mock.patch.object(sw.QMessageBox, 'information'):
        w.save_settings()
    return save_config


class G4SaveWithInvalidNotApplicableValue(unittest.TestCase):
    def test_a_hidden_invalid_value_is_saved_without_raising(self):
        w = window(self)      # use_api off: the api section is hidden
        w.settings['model_options.api.base_url'].widget.setText('')   # stored as null
        self.assertTrue(w.findChild(QPushButton, 'settings_save_button').isEnabled())
        save_config = save(w)
        save_config.assert_called_once()
        self.assertIsNone(ConfigManager.get_config_value('model_options', 'api', 'base_url'))


def rc3_entries():
    """{dotted path: entry} of the rc.3 YAML schema (the reference; see test_config_models)."""
    from test_config_models import rc3_entries as entries
    return entries()


# rc.3 rules table (.claude/rules/ui-design.md): widget kind -> the Qt class it must be.
KIND_CLASS = {
    'toggle': 'Toggle', 'number': 'NumberInput', 'decimal': 'DecimalInput',
    'button_group': 'ButtonGroup', 'dropdown': 'Dropdown', 'editable_dropdown': 'Dropdown',
    'textarea': 'TextArea', 'list': 'ListEditor', 'hotkey_list': 'HotkeyListEditor',
    'hotkey': 'WinHotkeyInput', 'sound_device': 'SoundDeviceInput', 'path': 'PathInput',
    'line_edit': 'QLineEdit',
}


class H1WidgetsByRule(unittest.TestCase):
    def test_every_setting_gets_the_widget_the_rc3_rules_pick_for_its_yaml_entry(self):
        w = window(self)
        reference = rc3_entries()
        self.assertEqual(set(w.settings), set(reference))   # every setting has a widget
        for path, entry in reference.items():
            expected = sw.widget_kind(entry)                 # the rc.3 rule on the rc.3 YAML
            setting = w.settings[path]
            self.assertEqual(setting.kind, expected, path)
            self.assertEqual(type(setting.widget).__name__, KIND_CLASS[expected], path)
        # spelled out for a few, by hand from the rules table
        self.assertEqual(w.settings['model_options.local.device'].kind, 'button_group')
        self.assertEqual(w.settings['model_options.local.model'].kind, 'dropdown')
        self.assertEqual(w.settings['model_options.api.model'].kind, 'editable_dropdown')
        self.assertEqual(w.settings['recording_options.activation_key'].kind, 'hotkey_list')


class H2TooltipsFromDescriptions(unittest.TestCase):
    def test_label_and_input_tooltips_are_the_rc3_descriptions(self):
        from semantic_qt.form import popup_text
        # every greying condition holds here, so no tooltip carries a disabled-reason
        w = window(self, **{'model_options.local.vad_filter': True})
        for path, entry in rc3_entries().items():
            field = w.settings[path].field
            self.assertTrue(field.control.isEnabled(), path)
            expected = popup_text(entry['description'], field.font())
            self.assertEqual(field.control.toolTip(), expected, path)
            if field.label is not None:
                self.assertEqual(field.label.toolTip(), expected, path)


if __name__ == '__main__':
    unittest.main()
