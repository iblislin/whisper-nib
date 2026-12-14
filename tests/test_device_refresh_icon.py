# Copyright 2026 Iblis Lin <iblis@apache.org>
# SPDX-License-Identifier: Apache-2.0
"""
rc.6 item 18 (c): the sound device's 「重新整理」 is an icon button (Phosphor `arrows-clockwise`,
weight by physical size) with its text as the tooltip and the accessible name.

Run:  QT_QPA_PLATFORM=offscreen ~/venv/whisper-writer/bin/python -m unittest discover -s tests -p test_device_refresh_icon.py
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

from PySide6.QtCore import QSize  # noqa: E402
from PySide6.QtWidgets import QApplication  # noqa: E402

APP = QApplication.instance() or QApplication(sys.argv)

from whisperwriter import icons  # noqa: E402
from whisperwriter import sound_devices  # noqa: E402
from whisperwriter.semantic_qt.stylesheet import VARIANT  # noqa: E402
from whisperwriter.ui import settings_widgets as widgets  # noqa: E402


def ink(icon, side):
    """The number of non-transparent pixels of an icon drawn side x side."""
    image = icon.pixmap(QSize(side, side)).toImage()
    return sum(1 for y in range(image.height()) for x in range(image.width())
               if image.pixelColor(x, y).alpha() > 0)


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
        self.assertFalse(self.button.icon().isNull())
        self.assertGreater(ink(self.button.icon(), self.button.iconSize().width()), 0)

    def test_the_text_is_the_tooltip_and_the_accessible_name(self):
        self.assertEqual(self.button.toolTip(), '重新整理')
        self.assertEqual(self.button.accessibleName(), '重新整理')

    def test_it_is_an_icon_variant_button(self):
        self.assertEqual(self.button.property(VARIANT), 'icon')

    def test_the_icon_is_the_phosphor_arrows_clockwise(self):
        side = self.button.iconSize().width()
        expected = icons.icon('arrows-clockwise', side, self.colour())
        self.assertEqual(self.button.icon().pixmap(QSize(side, side)).toImage(),
                         expected.pixmap(QSize(side, side)).toImage())

    def colour(self):
        from whisperwriter.semantic_qt.form import qcolor
        from whisperwriter.ui import theme
        return qcolor(theme.BUTTON_TEXT)

    def test_the_weight_follows_the_physical_size(self):
        # the rule (ui-design.md): Thin from 24 physical px, Regular below
        self.assertEqual(icons.weight_for(self.button.iconSize().width(), 1.0), 'regular')
        self.assertEqual(icons.weight_for(self.button.iconSize().width(), 2.0),
                         'thin' if self.button.iconSize().width() * 2 >= 24 else 'regular')

    def test_clicking_still_lists_the_devices_again(self):
        self.listing.reset_mock()
        self.button.click()
        self.listing.assert_called_once()

    def test_the_size_is_the_base_font_not_a_literal(self):
        base = max(1, self.input.fontInfo().pixelSize())
        self.assertEqual(self.button.iconSize(), QSize(base, base))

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
