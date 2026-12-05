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


if __name__ == '__main__':
    unittest.main()
