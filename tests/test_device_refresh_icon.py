# Copyright 2026 Iblis Lin <iblis@apache.org>
# SPDX-License-Identifier: Apache-2.0
"""
rc.6 item 18 (c): the sound device's 「重新整理」 is an icon button (Phosphor `arrows-clockwise`,
weight by physical size) with its text as the tooltip and the accessible name.

Run:  QT_QPA_PLATFORM=offscreen ~/venv/whisper-nib-314/bin/python -m unittest discover -s tests -p test_device_refresh_icon.py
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
sys.path.insert(0, os.path.join(REPO, 'tests'))
from i18n_support import zh_tw_module  # noqa: E402
zh_tw_module(globals())
os.environ.setdefault('QT_QPA_PLATFORM', 'offscreen')

from PySide6.QtWidgets import QApplication  # noqa: E402

APP = QApplication.instance() or QApplication(sys.argv)

from whisperwriter import sound_devices  # noqa: E402
from whisperwriter.ui import settings_widgets as widgets  # noqa: E402
from whisperwriter.ui.widgets.buttons import Button  # noqa: E402


class RefreshButton(unittest.TestCase):
    def setUp(self):
        patcher = mock.patch.object(sound_devices, 'list_input_devices',
                                    return_value=(['Mic A', 'Mic B'], 'Mic A'))
        self.listing = patcher.start()
        self.addCleanup(patcher.stop)
        self.input = widgets.SoundDeviceInput()
        self.addCleanup(self.input.deleteLater)
        self.button = self.input.refresh_button

    def test_it_has_an_icon_and_no_text(self):
        self.assertEqual(self.button.text(), '')
        self.assertIsNotNone(self.button.icon_rect(), 'the icon is laid out')
        self.assertEqual(self.button.icon_name(), 'arrows-clockwise')

    def test_it_is_a_fomantic_icon_button(self):
        self.assertIsInstance(self.button, Button)
        self.assertEqual(self.button.kind, 'default')

    def test_the_icon_is_the_apps_phosphor_file_in_both_weights(self):
        # the weight follows the physical size (ui-design.md): fomantic-qt's rule is the app's
        from whisperwriter import app_paths
        import os
        for name in ('arrows-clockwise.svg', 'arrows-clockwise-thin.svg'):
            self.assertTrue(os.path.isfile(os.path.join(app_paths.bundle_dir(), 'assets', 'phosphor', name)))

    def test_clicking_still_lists_the_devices_again(self):
        self.listing.reset_mock()
        self.button.click()
        self.listing.assert_called_once()

    def test_english_tooltip(self):
        from i18n_support import back_to_source, use_language
        back_to_source()
        self.addCleanup(use_language, 'zh_TW')
        other = widgets.SoundDeviceInput()
        self.addCleanup(other.deleteLater)
        self.assertEqual(other.refresh_button.toolTip(), 'Refresh')
        self.assertEqual(other.refresh_button.accessibleName(), 'Refresh')


if __name__ == '__main__':
    unittest.main()
