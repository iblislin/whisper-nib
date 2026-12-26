# Copyright 2026 Iblis Lin <iblis@apache.org>
# SPDX-License-Identifier: Apache-2.0
"""
The threads field of the settings window (#272): empty reads 「Automatic (6)」 and stores null,
a number is stored as typed, and the two can be changed into each other by keyboard and mouse.

Run:  QT_QPA_PLATFORM=offscreen ~/venv/whisper-nib-314/bin/python -m unittest tests.test_settings_auto_threads

The most the field takes is what this computer has (#435); a larger stored number stays in the
file until the user changes the field, and the tooltip tells about the computer.
"""
import os
import sys
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import sandboxed  # noqa: E402,F401
import unittest
from unittest import mock

REPO = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(REPO, 'src'))
os.environ.setdefault('QT_QPA_PLATFORM', 'offscreen')

from PySide6.QtCore import QRect, Qt  # noqa: E402
from PySide6.QtTest import QTest  # noqa: E402
from PySide6.QtWidgets import QApplication  # noqa: E402

APP = QApplication.instance() or QApplication(sys.argv)

from whisperwriter import config_models, cpu_threads  # noqa: E402
from whisperwriter import whispercpp_backend as wcpp  # noqa: E402
from whisperwriter.cpu_threads import Facts  # noqa: E402
from whisperwriter.ui import settings_window as sw  # noqa: E402
from whisperwriter.utils import ConfigManager  # noqa: E402
from test_model_overrides import Case  # noqa: E402
from test_settings_conformance import ENVIRONMENTS, env_window, themed  # noqa: E402

THREADS = 'model_options.whispercpp.threads'


def computer(testcase, limit=20, facts=Facts(12, 8, 20), automatic=6):
    """The computer the settings page sees, whatever this one is."""
    for name, value in (('automatic', automatic), ('known_limit', limit),
                        ('system_facts', facts)):
        patcher = mock.patch.object(cpu_threads, name, return_value=value)
        patcher.start()
        testcase.addCleanup(patcher.stop)


class TheThreadsField(unittest.TestCase):
    def shown(self, stored=None):
        themed(self)
        computer(self)
        w = env_window(self, ENVIRONMENTS['linux (all tools)'], **{
            'model_options.use_api': False, 'model_options.local.backend': 'whispercpp',
            THREADS: stored})
        w.show()
        w.tabs.setCurrentIndex(w.tab_categories.index('model_options'))
        APP.processEvents()
        setting = w.settings[THREADS]
        return w, setting, setting.spin

    def stored(self, w):
        return config_models.lookup(w.widget_config(), THREADS.split('.'))

    def type_into(self, spin, text):
        spin.field.setFocus()
        spin.lineEdit().selectAll()
        QTest.keyClicks(spin.field, text)

    def test_empty_reads_automatic_with_its_number_and_stores_null(self):
        w, setting, spin = self.shown()
        self.assertEqual(spin.lineEdit().text(), 'Automatic (6)')
        self.assertIsNone(setting.value())
        self.assertIsNone(self.stored(w))
        self.assertIsNone(setting.validate())
        self.assertEqual(setting.raw(), '')

    def test_a_stored_number_is_shown_and_kept(self):
        w, setting, spin = self.shown(4)
        self.assertEqual(spin.lineEdit().text(), '4')
        self.assertEqual(self.stored(w), 4)

    def test_typing_a_number_leaves_automatic(self):
        w, setting, spin = self.shown()
        self.type_into(spin, '12')
        self.assertEqual(self.stored(w), 12)

    def test_an_emptied_field_is_automatic_at_once_and_after_leaving_it(self):
        w, setting, spin = self.shown(4)
        self.type_into(spin, '\b')
        QTest.keyClick(spin.field, Qt.Key.Key_Delete)
        spin.lineEdit().selectAll()
        QTest.keyClick(spin.field, Qt.Key.Key_Delete)
        self.assertEqual(spin.lineEdit().text(), '')
        self.assertIsNone(setting.value())
        self.assertIsNone(setting.validate())
        QTest.keyClick(spin.field, Qt.Key.Key_Return)
        self.assertEqual(spin.lineEdit().text(), 'Automatic (6)')
        self.assertIsNone(self.stored(w))

    def test_leaving_an_emptied_field_does_not_bring_the_number_back(self):
        w, setting, spin = self.shown(4)
        spin.field.setFocus()
        APP.processEvents()
        spin.lineEdit().selectAll()
        QTest.keyClick(spin.field, Qt.Key.Key_Delete)
        spin.field.clearFocus()
        APP.processEvents()
        self.assertEqual(spin.lineEdit().text(), 'Automatic (6)')
        self.assertIsNone(self.stored(w))

    def test_a_click_on_the_text_selects_it_so_that_a_digit_replaces_it(self):
        w, setting, spin = self.shown()
        edit = spin.lineEdit()
        QTest.mouseClick(edit, Qt.MouseButton.LeftButton)
        self.assertEqual(edit.selectedText(), 'Automatic (6)')
        QTest.keyClicks(spin.field, '8')
        self.assertEqual(self.stored(w), 8)

    def test_one_step_down_from_1_is_automatic(self):
        w, setting, spin = self.shown(1)
        spin.field.stepDown()
        self.assertIsNone(self.stored(w))

    def test_the_field_stops_at_what_this_computer_has(self):
        w, setting, spin = self.shown()
        self.assertEqual(spin.maximum(), 20)

    def test_the_tooltip_tells_about_this_computer(self):
        w, setting, spin = self.shown()
        tip = setting.field.control.toolTip()
        self.assertIn('This computer: 8 fast cores, 4 power-saving cores.', tip)
        self.assertIn('The most on this computer is 20.', tip)
        self.assertNotIn('The settings file says', tip)


class ANumberFromABiggerComputer(Case):
    """A stored 32 where 20 is the most (#435)."""

    def open(self, limit=20):
        themed(self)
        computer(self, limit)
        self.load({'schema_version': config_models.SCHEMA_VERSION, 'misc': {'save_recordings': 50},
                   'model_options': {'use_api': False, 'local': {'backend': 'whispercpp'},
                                     'whispercpp': {'threads': 32}}})
        screen = mock.MagicMock()
        screen.availableGeometry.return_value = QRect(0, 0, 1920, 1080)
        with mock.patch.object(sw.QGuiApplication, 'primaryScreen', return_value=screen):
            w = sw.SettingsWindow(environment=ENVIRONMENTS['linux (all tools)'])
        self.addCleanup(w.deleteLater)
        return w, w.settings[THREADS]

    def in_file(self):
        return self.saved()['model_options']['whispercpp']['threads']

    def type_into(self, setting, text):
        setting.spin.lineEdit().selectAll()
        QTest.keyClicks(setting.spin.field, text)

    def servers_t(self):
        options = dict(ConfigManager.get_config_section('model_options'))
        options['whispercpp'] = dict(options['whispercpp'], server_path='/opt/whisper-server',
                                     model_path='/m/ggml-q8_0.bin')
        with mock.patch('sys.stdout'):
            command = wcpp.build_server_command(wcpp.parse_options(options), 1)
        return command[command.index('-t') + 1]

    def test_the_server_gets_the_limit_and_the_file_keeps_the_number(self):
        w, setting = self.open()
        self.assertEqual(setting.spin.lineEdit().text(), '20')
        self.assertIn('The settings file says 32.', setting.field.control.toolTip())
        self.assertEqual(w.unapplied_settings(), [])
        self.assertEqual(self.servers_t(), '20')
        # an Apply for something else writes the form, with the stored number in it
        w.settings['misc.save_recordings'].set_value(60)
        self.assertIsNotNone(w.apply_settings())
        self.assertEqual(self.saved()['misc']['save_recordings'], 60)
        self.assertEqual(self.in_file(), 32)

    def test_a_number_the_user_sets_is_written(self):
        w, setting = self.open()
        self.type_into(setting, '10')
        self.assertEqual(w.unapplied_settings(), [setting])
        self.assertIsNotNone(w.apply_settings())
        self.assertEqual(self.in_file(), 10)
        self.assertNotIn('The settings file says', setting.field.control.toolTip())
        # and the limit itself, typed afterwards, is that number and not the old one
        self.type_into(setting, '20')
        self.assertIsNotNone(w.apply_settings())
        self.assertEqual(self.in_file(), 20)

    def test_a_change_taken_back_is_no_change(self):
        w, setting = self.open()
        self.type_into(setting, '10')
        self.type_into(setting, '20')
        self.assertEqual(w.unapplied_settings(), [])
        self.assertEqual(setting.value(), 32)

    def test_where_the_limit_cannot_be_read_the_number_stands(self):
        w, setting = self.open(limit=None)
        self.assertEqual((setting.spin.maximum(), setting.spin.lineEdit().text()), (64, '32'))
        self.assertEqual(self.servers_t(), '32')


if __name__ == '__main__':
    unittest.main()
