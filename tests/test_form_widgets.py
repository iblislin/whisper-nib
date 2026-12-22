# Copyright 2026 Iblis Lin <iblis@apache.org>
# SPDX-License-Identifier: Apache-2.0
"""
The generic Semantic UI form widgets (text area, list editor): focus fade and the list editor's
round trip. The number inputs are tests/test_widgets_number_input.py.

Run:  QT_QPA_PLATFORM=offscreen ~/venv/whisper-nib-314/bin/python -m unittest discover -s tests -p test_form_widgets.py
"""
import os
import sys
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import sandboxed  # noqa: E402,F401
import os
import sys
import unittest

REPO = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(REPO, 'src'))
sys.path.insert(0, os.path.join(REPO, 'tests'))
from i18n_support import zh_tw_module  # noqa: E402
from wait_support import assert_within  # noqa: E402
zh_tw_module(globals())   # rc.4 wave F: these tests pin the zh-TW wording, now the translation
os.environ.setdefault('QT_QPA_PLATFORM', 'offscreen')

from PySide6.QtCore import Qt  # noqa: E402
from PySide6.QtTest import QTest  # noqa: E402
from PySide6.QtWidgets import QApplication, QLineEdit, QVBoxLayout, QWidget  # noqa: E402

APP = QApplication.instance() or QApplication(sys.argv)

from whisperwriter.ui.widgets.form_state import FocusFade, has_error_state  # noqa: E402
from whisperwriter.ui.widgets.list_editor import Column, ListEditor, TOGGLE  # noqa: E402
from whisperwriter.ui.widgets.text_area import TextArea  # noqa: E402
from whisperwriter.ui import tokens  # noqa: E402


class Inputs(unittest.TestCase):
    def test_textarea_is_rows_tall_and_tab_moves_focus(self):
        short, tall = TextArea(rows=2), TextArea(rows=6)
        self.addCleanup(short.deleteLater)
        self.addCleanup(tall.deleteLater)
        self.assertLess(short.height(), tall.height())
        self.assertTrue(short.tabChangesFocus())
        self.assertEqual(short.property('semanticRole'), 'textarea')


# The field's tests moved to tests/test_widgets_form.py with the adapter (#16, Task F4).


class FocusFadeHelper(unittest.TestCase):
    def test_fades_in_on_focus_and_returns_to_the_app_stylesheet(self):
        host = QWidget()
        self.addCleanup(host.deleteLater)
        layout = QVBoxLayout(host)
        a, b = QLineEdit(), QLineEdit()
        layout.addWidget(a)
        layout.addWidget(b)
        fade = FocusFade.install(a)
        host.show()
        b.setFocus()
        APP.processEvents()
        a.setFocus()
        APP.processEvents()
        if not a.hasFocus():
            self.skipTest('offscreen platform gave no focus')
        self.assertTrue(fade.is_animating())
        self.assertEqual(fade.animation.duration(), tokens.FOCUS_FADE_MS)
        assert_within(self, lambda: not fade.is_animating() and 'border-color' in a.styleSheet(),
                      'the focus fade to end holding the focus colour')
        self.assertIn('border-color', a.styleSheet())      # focused: holds the focus colour
        b.setFocus()
        assert_within(self, lambda: a.styleSheet() == '',
                      'the fade out to give the app stylesheet back')
        self.assertEqual(a.styleSheet(), '')                # at rest: the app stylesheet again


class ListEditorRoundTrip(unittest.TestCase):
    def editor(self, **kw):
        e = ListEditor(**kw)
        self.addCleanup(e.deleteLater)
        return e

    def test_untouched_text_is_returned_byte_for_byte(self):
        e = self.editor()
        e.set_text('a,b ,  c')
        self.assertEqual(e.rows(), [('a',), ('b',), ('c',)])
        self.assertEqual(e.text(), 'a,b ,  c')

    def test_add_delete_reorder_serialise_in_order(self):
        e = self.editor()
        e.set_text('a, b, c')
        self.assertIsNone(e.add_row(('d',)))
        e.move_row(3, 0)
        e.remove_row(2)
        e.flush()
        self.assertEqual(e.text(), 'd, a, c')
        self.assertEqual(e.count_label.text(), '共 3 項')

    def test_enter_in_the_adder_adds(self):
        e = self.editor()
        e.set_text('')
        edit = e.add_inputs[0][1]
        edit.setText('Kafka')
        QTest.keyClick(edit, Qt.Key_Return)
        self.assertEqual(e.rows(), [('Kafka',)])
        self.assertEqual(edit.text(), '')

    def test_rejected_row_is_not_added_and_shows_why(self):
        e = self.editor(validate_row=lambda row: '不能包含逗號' if ',' in row[0] else None)
        e.set_text('')
        edit = e.add_inputs[0][1]
        edit.setText('a,b')
        e.add_from_inputs()
        self.assertEqual(e.rows(), [])
        self.assertEqual(e.add_prompt.text(), '不能包含逗號')
        self.assertTrue(has_error_state(edit))

    def test_unique_rejects_duplicates(self):
        e = self.editor(unique=True)
        e.set_text('a')
        self.assertEqual(e.add_row(('a',)), '重複的項目')

    def test_invalid_existing_row_makes_the_editor_invalid(self):
        e = self.editor(validate_row=lambda row: 'bad' if row[0] == 'x' else None)
        e.set_text('a, x')
        self.assertFalse(e.is_valid())
        self.assertEqual(e.error(), '第 2 項：bad')
        e.remove_row(1)
        e.flush()
        self.assertTrue(e.is_valid())

    def test_toggle_column(self):
        e = self.editor(columns=[Column('a'), Column('loose', kind=TOGGLE)],
                        parse=lambda t: [(p, False) for p in t.split(',') if p],
                        serialise=lambda rows: ','.join(('~' if l else '') + a for a, l in rows))
        e.set_text('x,y')
        e.set_cell(1, 1, True)
        e.flush()
        self.assertEqual(e.text(), 'x,~y')

    def test_drag_reorder_is_enabled_and_drops_land_between_rows(self):
        e = self.editor()
        e.set_text('a, b')
        self.assertEqual(e.view.dragDropMode(), e.view.DragDropMode.InternalMove)
        item = e.view.topLevelItem(0)
        self.assertTrue(item.flags() & Qt.ItemIsDragEnabled)
        self.assertFalse(item.flags() & Qt.ItemIsDropEnabled)


if __name__ == '__main__':
    unittest.main()
