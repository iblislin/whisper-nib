# Copyright 2026 Iblis Lin <iblis@apache.org>
# SPDX-License-Identifier: Apache-2.0
"""
The threads field of the settings window (#272): empty reads 「Automatic (6)」 and stores null,
a number is stored as typed, and the two can be changed into each other by keyboard and mouse.

Run:  QT_QPA_PLATFORM=offscreen ~/venv/whisper-nib-314/bin/python -m unittest tests.test_settings_auto_threads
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

from PySide6.QtCore import Qt  # noqa: E402
from PySide6.QtTest import QTest  # noqa: E402
from PySide6.QtWidgets import QApplication  # noqa: E402

APP = QApplication.instance() or QApplication(sys.argv)

from whisperwriter import config_models, cpu_threads  # noqa: E402
from test_settings_conformance import ENVIRONMENTS, env_window, themed  # noqa: E402

THREADS = 'model_options.whispercpp.threads'


class TheThreadsField(unittest.TestCase):
    def shown(self, stored=None):
        themed(self)
        patcher = mock.patch.object(cpu_threads, 'automatic', return_value=6)
        patcher.start()
        self.addCleanup(patcher.stop)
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


if __name__ == '__main__':
    unittest.main()
