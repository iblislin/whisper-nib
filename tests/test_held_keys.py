# Copyright 2026 Iblis Lin <iblis@apache.org>
# SPDX-License-Identifier: Apache-2.0
"""A key that is held down acts once (#400): the system repeats it, and Shift+Enter in the correction
box labelled one row after another. Moving with a held arrow key stays. Every test shows first that the
same key, pressed again, does act."""
import os
import sys
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import sandboxed  # noqa: E402,F401
import unittest

REPO = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(REPO, 'src'))
sys.path.insert(0, os.path.join(REPO, 'tests'))
os.environ.setdefault('QT_QPA_PLATFORM', 'offscreen')

from PySide6.QtCore import QEvent, Qt  # noqa: E402
from PySide6.QtGui import QKeyEvent, QShortcut  # noqa: E402
from PySide6.QtWidgets import QApplication  # noqa: E402

import test_candidate_popup as candidate_tests  # noqa: E402
import test_correction_panel as panel_tests  # noqa: E402
import test_evalset_ui as evalset_tests  # noqa: E402
import test_widgets_table as table_tests  # noqa: E402
from rewrite_specs import test_settings_window_spec as spec  # noqa: E402
from whisperwriter.ui.error_list import ErrorListView  # noqa: E402
from whisperwriter.ui.transcripts_view import QueueItem  # noqa: E402
from whisperwriter.ui.widgets.chip_editor import ChipEditor  # noqa: E402
from whisperwriter.ui.widgets.list_editor import ListEditor  # noqa: E402

APP = QApplication.instance() or QApplication(sys.argv)
NONE, SHIFT, CTRL, ALT = (Qt.NoModifier, Qt.ShiftModifier, Qt.ControlModifier, Qt.AltModifier)
ENTERS = (Qt.Key_Return, Qt.Key_Enter)


def press(widget, key, modifiers=NONE, held=False, text=''):
    """One key press, or with `held` one of the repeats that the system sends for it."""
    APP.sendEvent(widget, QKeyEvent(QEvent.KeyPress, key, modifiers, text, held))


class CorrectionBox(panel_tests.Case):
    def setUp(self):
        super().setUp()
        self.open_both()
        self.submits = []
        for view in (self.panel, self.popup.panel):
            view.submit = lambda verified=False, **_kw: self.submits.append(verified)

    def count(self, widget, key, modifiers=NONE):
        """(submits of a press, submits of the repeats after it)"""
        self.submits.clear()
        press(widget, key, modifiers)
        pressed = len(self.submits)
        for _ in range(3):
            press(widget, key, modifiers, held=True)
        return pressed, len(self.submits) - pressed

    def test_a_held_enter_submits_once_wherever_the_keyboard_is(self):
        for view in (self.panel, self.popup.panel):
            for key in ENTERS:
                with self.subTest(view=type(view.window()).__name__, key=key):
                    self.assertEqual(self.count(view.edit, key), (1, 0))
                    self.assertEqual(self.count(view.edit, key, SHIFT), (1, 0))
                    self.assertEqual(self.submits, [True])
                    self.assertEqual(self.count(view.list, key), (1, 0))
                    self.assertEqual(self.count(view, key), (1, 0))

    def test_a_held_shift_enter_labels_one_row(self):
        """The whole way, with the debounce out of the way as a slow machine has it."""
        del self.panel.submit
        rows = []
        self.panel.state.set_label, real = (
            lambda wav, *args, **kw: (rows.append(wav), real(wav, *args, **kw))), self.state.set_label
        for held in (False, True, True):
            self.panel._last_submit = 0.0
            press(self.panel.edit, Qt.Key_Return, SHIFT, held=held)
        self.assertEqual(len(rows), 1)

    def test_a_held_enter_on_the_popup_itself(self):
        calls = []
        self.popup.submit = lambda *_a, **_kw: calls.append(1)
        for held in (False, True, True):
            press(self.popup, Qt.Key_Return, held=held)
        self.assertEqual(calls, [1])

    def test_a_key_held_from_before_does_not_close_the_popup(self):
        self.popup.panel._empty = True
        press(self.popup, Qt.Key_Escape, held=True)
        press(self.popup, Qt.Key_X, held=True)
        self.assertTrue(self.popup.isVisible())
        press(self.popup, Qt.Key_X)
        self.assertFalse(self.popup.isVisible())

    def test_held_arrows_still_move_and_held_ctrl_enter_still_types(self):
        view = self.panel
        view.list.setCurrentRow(0)
        press(view.list, Qt.Key_Down)
        press(view.list, Qt.Key_Down, held=True)
        self.assertEqual(view.list.currentRow(), 2)
        press(view.edit, Qt.Key_Down, ALT, held=True)
        self.assertEqual(view.list.currentRow(), 3)
        view.edit.setPlainText('')
        press(view.edit, Qt.Key_Return, CTRL)
        press(view.edit, Qt.Key_Return, CTRL, held=True)
        self.assertEqual(view.edit.toPlainText(), '\n\n')


class Candidates(candidate_tests.Case):
    """The key that picked a row of the list is still down when the list has gone."""

    def test_a_held_key_picks_one_candidate_and_is_not_typed_or_sent(self):
        submits = []
        self.panel.submit = lambda **_kw: submits.append(1)
        for key, text in ((Qt.Key_1, '1'), (Qt.Key_Return, '\r'), (Qt.Key_Escape, '')):
            with self.subTest(key=key):
                self.edit.setPlainText(candidate_tests.DRAFT)
                self.double_click(3)
                self.list_open()
                press(self.edit, key, text=text)
                self.assertFalse(self.is_open())
                after = self.edit.toPlainText()
                self.assertEqual(after != candidate_tests.DRAFT, key != Qt.Key_Escape)
                press(self.edit, key, text=text, held=True)
                press(self.edit, key, text=text, held=True)
                self.assertEqual((self.edit.toPlainText(), submits), (after, []))
        press(self.edit, Qt.Key_Return)                 # the control: pressed again
        self.assertEqual(submits, [1])

    def test_the_key_that_picked_types_again_once_it_is_pressed_again(self):
        self.double_click(3)
        self.list_open()
        press(self.edit, Qt.Key_1, text='1')
        press(self.edit, Qt.Key_1, text='1', held=True)
        self.assertNotIn('1', self.edit.toPlainText())
        press(self.edit, Qt.Key_1, text='1')
        press(self.edit, Qt.Key_1, text='1', held=True)
        self.assertEqual(self.edit.toPlainText().count('1'), 2)

    def test_a_held_arrow_goes_on_through_the_list(self):
        self.double_click(3)
        popup, steps = self.list_open(), []
        popup.step = steps.append
        press(self.edit, Qt.Key_Down)
        press(self.edit, Qt.Key_Down, held=True)
        self.assertEqual(steps, [1, 1])


class Rows(unittest.TestCase):
    def test_a_held_delete_removes_one_word_and_held_alt_arrows_move_it(self):
        for key in (Qt.Key_Delete, Qt.Key_Backspace):
            with self.subTest('chips', key=key):
                e = ChipEditor()
                self.addCleanup(e.deleteLater)
                e.set_text('a, b, c, d')
                press(e.chips[0], key)
                press(e.chips[0], key, held=True)
                self.assertEqual([v for (v,) in e.rows()], ['b', 'c', 'd'])
                press(e.chips[0], key)
                self.assertEqual([v for (v,) in e.rows()], ['c', 'd'])
            with self.subTest('list', key=key):
                e = ListEditor()
                self.addCleanup(e.deleteLater)
                e.set_text('a, b, c, d')
                for held, left in ((False, 3), (True, 3), (False, 2)):
                    e.view.setCurrentItem(e.view.topLevelItem(0))
                    press(e.view, key, held=held)
                    self.assertEqual(len(e.rows()), left)
                e.view.setCurrentItem(e.view.topLevelItem(0))
                press(e.view, Qt.Key_Down, ALT, held=True)
                self.assertEqual([v for (v,) in e.rows()], ['d', 'c'])

    def test_a_held_enter_opens_one_transcript(self):
        item, opened = QueueItem('t1', 'talk.wav', '/talk.wav'), []
        self.addCleanup(item.deleteLater)
        item.clicked.connect(opened.append)
        for key in (*ENTERS, Qt.Key_Space):
            opened.clear()
            press(item, key)
            press(item, key, held=True)
            self.assertEqual(opened, ['t1'])


class Table(table_tests.Case):
    make_list = table_tests.Activation.make_list

    def test_a_held_enter_opens_the_row_once_and_held_arrows_move(self):
        t, chosen = self.make_list()
        press(t, Qt.Key_Down)
        press(t, Qt.Key_Down, held=True)
        self.assertEqual(chosen, [0, 1])
        for key in (*ENTERS, Qt.Key_Space):
            chosen.clear()
            press(t, key)
            press(t, key, held=True)
            self.assertEqual(chosen, [1])


class Errors(unittest.TestCase):
    def test_a_held_enter_does_not_open_and_close_the_details(self):
        from PySide6.QtCore import QStringListModel
        view = ErrorListView()
        self.addCleanup(view.deleteLater)
        view.setModel(QStringListModel(['one', 'two']))
        view.setCurrentIndex(view.model().index(0))
        details, copies = [], []
        view.detailsRequested.connect(details.append)
        view.copyRequested.connect(copies.append)
        for key in (*ENTERS, Qt.Key_Space):
            details.clear()
            press(view, key)
            press(view, key, held=True)
            self.assertEqual(details, [0])
        press(view, Qt.Key_C, CTRL)
        press(view, Qt.Key_C, CTRL, held=True)
        self.assertEqual(copies, [0])


class SettingsWindow(spec.Case):
    def test_a_held_enter_or_esc_does_not_answer_the_window(self):
        w = self.make()
        w.show()
        pressed = []
        w.ok_button.clicked.connect(lambda: pressed.append(1))
        press(w, Qt.Key_Return, held=True)
        press(w, Qt.Key_Escape, held=True)
        self.assertEqual((pressed, w.isVisible()), ([], True))
        press(w, Qt.Key_Return)
        self.assertEqual(pressed, [1])


class EvalsetShortcuts(evalset_tests.UiTestCase):
    def test_a_held_ctrl_enter_saves_one_clip(self):
        """A shortcut is not reached by an event sent to a widget; the switch itself is looked at."""
        for window in (self.listen_window(), self.read_window()):
            shortcuts = window.findChildren(QShortcut)
            self.assertGreaterEqual(len(shortcuts), 2)
            self.assertEqual([s.key().toString() for s in shortcuts if s.autoRepeat()], [])


if __name__ == '__main__':
    unittest.main()
