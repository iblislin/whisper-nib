# Copyright 2026 Iblis Lin <iblis@apache.org>
# SPDX-License-Identifier: Apache-2.0
"""
The path field (acceptance criterion, user 2026-12-05): NO typed paths. A read-only display
of the chosen path (or 「預設（目前：…）」 when null), 「瀏覽…」 opens the NATIVE picker,
「清除」 goes back to the default -- Fomantic's `ui action file input`.

Run:  QT_QPA_PLATFORM=offscreen ~/venv/whisper-writer/bin/python -m unittest tests.test_semantic_path_field
"""
import os
import sys
import unittest
from unittest import mock

REPO = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(REPO, 'src'))
sys.path.insert(0, os.path.join(REPO, 'tests'))
from i18n_support import zh_tw_module  # noqa: E402
zh_tw_module(globals())   # rc.4 wave F: these tests pin the zh-TW wording, now the translation
os.environ.setdefault('QT_QPA_PLATFORM', 'offscreen')

from PySide6.QtCore import Qt  # noqa: E402
from PySide6.QtTest import QTest  # noqa: E402
from PySide6.QtWidgets import QApplication, QLineEdit  # noqa: E402

APP = QApplication.instance() or QApplication(sys.argv)

from semantic_qt import PathField, has_error_state  # noqa: E402
from semantic_qt import path_field as pf  # noqa: E402
from semantic_qt.stylesheet import GROUP_POSITION, ROLE  # noqa: E402


class Base(unittest.TestCase):
    def field(self, **kw):
        f = PathField(**kw)
        self.addCleanup(f.deleteLater)
        return f


class NotEditable(Base):
    def test_the_display_cannot_be_typed_into(self):
        f = self.field(default_text=lambda: '/home/u/recordings')
        f.show()
        APP.processEvents()
        before = f.display.text()
        self.assertTrue(f.display.isReadOnly())
        f.display.setFocus()
        QTest.keyClicks(f.display, '/tmp/typed')
        QTest.keyClick(f.display, Qt.Key_Backspace)
        self.assertEqual(f.display.text(), before)
        self.assertIsNone(f.value())
        self.assertFalse(f.display.acceptDrops())

    def test_no_editable_line_edit_anywhere_in_it(self):
        f = self.field()
        edits = f.findChildren(QLineEdit)
        self.assertEqual(edits, [f.display], 'control: the display is found')
        self.assertTrue(all(e.isReadOnly() for e in edits))


class Display(Base):
    def test_null_shows_what_the_default_resolves_to(self):
        f = self.field(default_text=lambda: '/home/u/recordings')
        self.assertIsNone(f.value())
        self.assertEqual(f.display.text(), '預設（目前：/home/u/recordings）')
        self.assertFalse(f.clear_button.isEnabled())

    def test_null_without_a_resolver(self):
        f = self.field()
        self.assertEqual(f.display.text(), '預設')

    def test_a_chosen_path_is_shown(self):
        f = self.field()
        f.set_value('/data/rec')
        self.assertEqual(f.value(), '/data/rec')
        self.assertEqual(f.display.text(), '/data/rec')
        self.assertTrue(f.clear_button.isEnabled())
        f.set_value('')
        self.assertIsNone(f.value())

    def test_action_input_look(self):
        f = self.field()
        self.assertEqual(f.display.property(ROLE), 'action-input-control')
        self.assertEqual(f.browse_button.text(), '瀏覽…')
        self.assertEqual(f.clear_button.text(), '清除')
        self.assertEqual(f.browse_button.property(GROUP_POSITION), 'middle')
        self.assertEqual(f.clear_button.property(GROUP_POSITION), 'last')
        self.assertEqual(f.row.spacing(), 0)     # attached: no gap between input and buttons


class Browse(Base):
    def test_browse_sets_the_value(self):
        calls = []

        def picker(parent, mode, caption, start, file_filter):
            calls.append((mode, start))
            return '/picked/dir'
        f = self.field(mode='directory', picker=picker)
        seen = []
        f.changed.connect(lambda: seen.append(f.value()))
        f.set_value('/old')
        f.browse_button.click()
        self.assertEqual(f.value(), '/picked/dir')
        self.assertEqual(calls, [('directory', '/old')])
        self.assertEqual(seen[-1], '/picked/dir')

    def test_cancelled_picker_keeps_the_value(self):
        f = self.field(picker=lambda *a: '')
        f.set_value('/keep')
        f.browse_button.click()
        self.assertEqual(f.value(), '/keep')

    def test_clear_goes_back_to_the_default(self):
        f = self.field(default_text=lambda: 'D')
        f.set_value('/x')
        seen = []
        f.changed.connect(lambda: seen.append(f.value()))
        f.clear_button.click()
        self.assertIsNone(f.value())
        self.assertEqual(f.display.text(), '預設（目前：D）')
        self.assertEqual(seen, [None])

    def test_default_picker_is_the_native_dialog(self):
        f = self.field(mode='directory')
        with mock.patch.object(pf.QFileDialog, 'getExistingDirectory', return_value='/n') as get:
            f.browse_button.click()
        self.assertEqual(f.value(), '/n')
        options = get.call_args.kwargs.get('options', get.call_args.args[3] if len(get.call_args.args) > 3 else None)
        if options is not None:
            self.assertFalse(options & pf.QFileDialog.DontUseNativeDialog)
        g = self.field(mode='file', file_filter='Models (*.bin)')
        with mock.patch.object(pf.QFileDialog, 'getOpenFileName', return_value=('/m.bin', '')) as get:
            g.browse_button.click()
        self.assertEqual(g.value(), '/m.bin')
        self.assertIn('Models (*.bin)', get.call_args.args + tuple(get.call_args.kwargs.values()))


class Problem(Base):
    def test_validate_shows_the_problem_and_keeps_the_value(self):
        f = self.field(validate=lambda p: '資料夾不存在' if p == '/missing' else None)
        f.set_value('/missing')
        self.assertEqual(f.value(), '/missing')
        self.assertEqual(f.problem(), '資料夾不存在')
        self.assertTrue(has_error_state(f.display))
        self.assertFalse(f.prompt.isHidden())
        self.assertEqual(f.prompt.text(), '資料夾不存在')
        f.set_value(None)
        self.assertEqual(f.problem(), '')
        self.assertFalse(has_error_state(f.display))


if __name__ == '__main__':
    unittest.main()
