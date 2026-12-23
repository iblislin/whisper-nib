# Copyright 2026 Iblis Lin <iblis@apache.org>
# SPDX-License-Identifier: Apache-2.0
"""
ui/widgets/inputs.py (#16, Task F3): the dropdown and the text input over fomantic-qt.

fomantic-qt's harness owns the look (box, caret, menu, colours, the 200 ms slide) and the
dropdown module's own keys (Down opens, Up / Down choose while open, Enter chooses, Escape
closes); none of that is tested again here. What stays pinned is what the app adds or relies on:
items with any value, the list changing under the widget, hidden and unselectable rows, the
keyboard search and the wheel that edits only while focused, a long label cut to the room, the
error border, the names of a `QLineEdit` on the text input, the input method, and the three
checks every family has: the widget grows with the app's em, fits zh-TW text and follows its
layout.

fomantic-qt's em size is process-wide and frozen by the first widget, so the check that needs a
different em runs in an interpreter of its own (as tests/test_fomantic_theme.py does).

Run:  QT_QPA_PLATFORM=offscreen ~/venv/whisper-nib-314/bin/python -m unittest tests.test_widgets_inputs
"""
import os
import sys
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import sandboxed  # noqa: E402,F401
import unittest

REPO = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(REPO, 'src'))
os.environ.setdefault('QT_QPA_PLATFORM', 'offscreen')

from PySide6.QtCore import QCoreApplication, QEvent, QPoint, QPointF, Qt  # noqa: E402
from PySide6.QtGui import QColor, QInputMethodEvent, QWheelEvent  # noqa: E402
from PySide6.QtTest import QTest  # noqa: E402
from PySide6.QtWidgets import QApplication, QLineEdit, QVBoxLayout, QWidget  # noqa: E402

APP = QApplication.instance() or QApplication(sys.argv)

from fomantic_qt import dropdown as fomantic_dropdown  # noqa: E402
from fomantic_qt import input as fomantic_input  # noqa: E402
from test_fomantic_theme import run_probe  # noqa: E402
from whisperwriter.ui.widgets.form_state import has_error_state, set_error_state  # noqa: E402
from whisperwriter.ui.widgets.inputs import (  # noqa: E402
    MAX_MENU_ITEMS, Dropdown, EditableDropdown, TextInput,
)

ITEMS = [(None, '自動偵測'), (1, 'one'), ('b', 'Bravo'), (2.5, 'Charlie')]


def _delete_now(widget):
    widget.hide()
    widget.deleteLater()
    QCoreApplication.sendPostedEvents(None, QEvent.Type.DeferredDelete)


def shown(testcase, widget, width=420):
    """`widget` in a host of `width`, shown; the host is deleted at the end of the test."""
    host = QWidget()
    testcase.addCleanup(_delete_now, host)
    box = QVBoxLayout(host)
    box.addWidget(widget)
    box.addStretch(1)
    host.resize(width, 240)
    host.show()
    APP.processEvents()
    return widget


def dropdown(testcase, items=ITEMS, value=1, width=420):
    return shown(testcase, Dropdown(items, value), width)


def focused(testcase, widget):
    widget.setFocus()
    APP.processEvents()
    if not widget.hasFocus():
        testcase.skipTest('offscreen platform gave no focus')


def wheel(widget, steps=1):
    event = QWheelEvent(QPointF(5, 5), QPointF(widget.mapToGlobal(QPoint(5, 5))), QPoint(0, 0),
                        QPoint(0, 120 * steps), Qt.NoButton, Qt.NoModifier, Qt.NoScrollPhase, False)
    QApplication.sendEvent(widget, event)
    return event


class DropdownShape(unittest.TestCase):
    def test_the_box_is_fomantic_qts_dropdown(self):
        d = dropdown(self)
        self.assertIsInstance(d.box, fomantic_dropdown.Dropdown)
        self.assertIs(d.focusProxy(), d.box)

    def test_values_of_any_type_round_trip(self):
        d = Dropdown(ITEMS, 'b')
        self.addCleanup(_delete_now, d)
        self.assertEqual((d.value(), d.currentText(), d.currentIndex()), ('b', 'Bravo', 2))
        for value in (None, 1, 2.5, 'b'):
            d.set_value(value)
            self.assertEqual(d.value(), value)
        self.assertEqual([d.itemData(i) for i in range(d.count())], [None, 1, 'b', 2.5])
        self.assertEqual(d.itemText(0), '自動偵測')

    def test_a_value_that_is_no_item_selects_the_first(self):
        d = Dropdown(ITEMS, 'nope')
        self.addCleanup(_delete_now, d)
        self.assertEqual(d.currentIndex(), 0)
        d.set_value(1)
        d.set_value('still nope')
        self.assertEqual(d.currentIndex(), 0)

    def test_a_bare_string_is_its_own_value_and_label(self):
        d = Dropdown(['a', 'b'], 'b')
        self.addCleanup(_delete_now, d)
        self.assertEqual((d.value(), d.currentText()), ('b', 'b'))

    def test_the_signals_say_what_changed_and_only_a_change(self):
        d = Dropdown(ITEMS, 1)
        self.addCleanup(_delete_now, d)
        indexes, values = [], []
        d.currentIndexChanged.connect(indexes.append)
        d.valueChanged.connect(values.append)
        d.set_value('b')
        d.set_value('b')
        d.setCurrentIndex(0)
        self.assertEqual((indexes, values), ([2, 0], ['b', None]))

    def test_blocked_signals_stay_blocked(self):
        d = Dropdown(ITEMS, 1)
        self.addCleanup(_delete_now, d)
        seen = []
        d.currentIndexChanged.connect(seen.append)
        d.blockSignals(True)
        d.set_value('b')
        d.set_items([('x', 'X')])
        d.blockSignals(False)
        self.assertEqual(seen, [])

    def test_the_box_follows_the_value_and_a_chosen_item_is_the_boxs(self):
        d = dropdown(self)
        d.set_value('b')
        self.assertEqual(d.box.text(), 'Bravo')
        seen = []
        d.valueChanged.connect(seen.append)
        d.box.set_value('3')            # the box is told the index: item 3 is 2.5
        self.assertEqual((d.value(), seen), (2.5, [2.5]))

    def test_an_empty_dropdown_has_no_value(self):
        d = dropdown(self, items=[], value=None)
        self.assertEqual((d.count(), d.value(), d.currentIndex()), (0, None, -1))
        d.set_items([(None, 'Default'), ('x', 'X')])
        self.assertEqual((d.count(), d.value()), (2, None))

    def test_set_items_keeps_the_chosen_value_when_the_new_list_has_it(self):
        d = dropdown(self)
        d.set_value('b')
        d.set_items([('z', 'Z'), ('b', 'Bravo again')])
        self.assertEqual((d.value(), d.currentIndex(), d.box.text()), ('b', 1, 'Bravo again'))
        d.set_items([('q', 'Q'), ('r', 'R')])
        self.assertEqual(d.currentIndex(), 0)

    def test_set_items_emits_only_when_the_chosen_value_changed(self):
        d = dropdown(self)
        seen = []
        d.valueChanged.connect(seen.append)
        d.set_items(ITEMS)
        self.assertEqual(seen, [])
        d.set_items([('q', 'Q')])
        self.assertEqual(seen, ['q'])

    def test_index_of_value(self):
        d = Dropdown(ITEMS)
        self.addCleanup(_delete_now, d)
        self.assertEqual([d.index_of_value(v) for v in (None, 1, 2.5, 'zzz')], [0, 1, 3, -1])

    def test_focus_goes_to_the_box_and_a_label_buddy_reaches_it(self):
        d = dropdown(self)
        d.setFocus()
        APP.processEvents()
        if not d.box.hasFocus():
            self.skipTest('offscreen platform gave no focus')
        self.assertTrue(d.hasFocus())
        self.assertEqual(d.focusPolicy(), Qt.FocusPolicy.StrongFocus)

    def test_the_tooltip_set_on_the_dropdown_is_the_one_over_the_box(self):
        d = dropdown(self)
        d.setToolTip('why')
        self.assertEqual(d.toolTip(), 'why')
        self.assertEqual(d.box.toolTip(), '', 'the box has none: the event goes up to the dropdown')


class HiddenAndUnselectableRows(unittest.TestCase):
    def test_a_hidden_row_is_not_in_the_list_and_not_chosen_by_the_keys(self):
        d = dropdown(self, value=None)
        d.set_item_hidden(1, True)
        self.assertTrue(d.is_item_hidden(1))
        self.assertEqual((d.box.visible_count(), d.box.item('1').hidden), (3, True))
        self.assertEqual(d.count(), 4, 'a combo box counts its hidden rows')
        self.assertEqual(d.visible_values(), [None, 'b', 2.5])
        d.open()
        QTest.keyClick(d.box, Qt.Key.Key_Down)
        self.assertEqual(d.value(), 'b', 'down from the first passes the hidden row')
        QTest.keyClick(d.box, Qt.Key.Key_Down)
        self.assertEqual(d.value(), 2.5)

    def test_the_chosen_row_hidden_leaves_the_value_shown_as_a_placeholder(self):
        d = dropdown(self, value='b')
        d.set_item_hidden(2, True)
        self.assertEqual((d.value(), d.box.text()), ('b', 'Bravo'))
        d.set_item_hidden(2, False)
        self.assertEqual((d.value(), d.box.text()), ('b', 'Bravo'))
        self.assertEqual(d.box.chosen_index(), 2)

    def test_an_unselectable_row_keeps_its_reason_and_is_listed(self):
        d = dropdown(self)
        d.set_item_enabled(2, False, 'needs a tool')
        self.assertFalse(d.is_item_enabled(2))
        self.assertEqual(d.item_tip(2), 'needs a tool')
        self.assertTrue(d.is_item_enabled(1))
        self.assertIn('Bravo', [t for t, _v in d.box.items()])
        d.set_item_enabled(2, True)
        self.assertEqual(d.item_tip(2), '')

    def test_a_click_on_an_unselectable_row_changes_nothing(self):
        d = dropdown(self, value=1)
        d.set_item_enabled(2, False, 'no')
        d.set_item_enabled(3, False, 'no')
        seen = []
        d.valueChanged.connect(seen.append)
        d.open()
        APP.processEvents()
        row = d.box.item_rect(2).center().toPoint()
        spot = d.box.mapToGlobal(row)
        menu = QApplication.widgetAt(spot)
        self.assertIsNotNone(menu, 'control: the menu is under the point')
        QTest.mouseClick(menu, Qt.MouseButton.LeftButton, Qt.KeyboardModifier.NoModifier,
                         menu.mapFromGlobal(spot))
        self.assertEqual((d.value(), seen), (1, []))
        self.assertTrue(d.is_open(), 'a click on a disabled row leaves the menu open')
        d.set_item_enabled(2, True)
        QTest.mouseClick(menu, Qt.MouseButton.LeftButton, Qt.KeyboardModifier.NoModifier,
                         menu.mapFromGlobal(spot))
        self.assertEqual((d.value(), seen), ('b', ['b']), 'control: the click chooses an enabled row')

    def test_the_arrow_keys_skip_an_unselectable_row(self):
        d = dropdown(self, value=1)
        d.set_item_enabled(2, False, 'no')
        d.open()
        QTest.keyClick(d.box, Qt.Key.Key_Down)
        self.assertEqual(d.value(), 2.5, 'down from 1 passes the greyed Bravo')
        QTest.keyClick(d.box, Qt.Key.Key_Up)
        self.assertEqual(d.value(), 1, 'and back')

    def test_hiding_a_row_keeps_the_greying_of_another(self):
        d = dropdown(self)
        d.set_item_enabled(2, False, 'no')
        d.set_item_hidden(1, True)
        d.set_item_hidden(1, False)
        self.assertFalse(d.is_item_enabled(2))


class Keyboard(unittest.TestCase):
    def test_typing_selects_the_item_that_starts_with_it(self):
        d = dropdown(self, value=None)
        focused(self, d)
        QTest.keyClick(d.box, Qt.Key.Key_B)
        self.assertEqual(d.value(), 'b')
        QTest.keyClick(d.box, Qt.Key.Key_C)
        self.assertEqual(d.value(), 2.5, 'fomantic-qt: one letter, the first item that starts with it')

    def test_typing_in_chinese_labels(self):
        d = dropdown(self, items=[(1, '中文'), (2, '日本語')], value=1)
        focused(self, d)
        QTest.keyClick(d.box, Qt.Key.Key_A)       # nothing starts with "a"
        self.assertEqual(d.value(), 1)

    def test_typing_skips_an_unselectable_row(self):
        d = dropdown(self, value=None)
        d.set_item_enabled(2, False, 'no')
        focused(self, d)
        QTest.keyClick(d.box, Qt.Key.Key_B)
        self.assertEqual(d.value(), None)

    def test_down_opens_and_escape_closes_the_box_keeps_the_rule(self):
        d = dropdown(self)
        focused(self, d)
        QTest.keyClick(d.box, Qt.Key.Key_Down)
        self.assertTrue(d.is_open())
        QTest.keyClick(d.box, Qt.Key.Key_Escape)
        self.assertFalse(d.is_open())

    def test_enter_and_escape_while_closed_are_taken_not_passed_to_the_window(self):
        d = dropdown(self)
        focused(self, d)
        host = d.window()
        called = []
        host.keyPressEvent = lambda ev: called.append(ev.key())
        for key in (Qt.Key.Key_Return, Qt.Key.Key_Escape):
            QTest.keyClick(d.box, key)
        self.assertEqual(called, [], 'a closed dropdown takes Enter and Escape: the window gets none')
        QTest.keyClick(d.box, Qt.Key.Key_F5)
        self.assertEqual(called, [Qt.Key.Key_F5], 'control: a key it does not take does go on')

    def test_enter_while_open_chooses_the_highlighted_item(self):
        d = dropdown(self, value=None)
        focused(self, d)
        QTest.keyClick(d.box, Qt.Key.Key_Down)          # opens
        QTest.keyClick(d.box, Qt.Key.Key_Down)          # highlights and chooses the next
        QTest.keyClick(d.box, Qt.Key.Key_Return)
        self.assertEqual(d.value(), 1)
        self.assertFalse(d.is_open())


class Wheel(unittest.TestCase):
    def test_an_unfocused_dropdown_passes_the_wheel_on(self):
        d = dropdown(self, value=1)
        other = QLineEdit()
        d.window().layout().addWidget(other)
        other.setFocus()
        APP.processEvents()
        event = wheel(d)
        self.assertEqual(d.value(), 1)
        self.assertFalse(event.isAccepted(), 'ignored, so the scroll area scrolls')

    def test_the_wheel_over_the_box_reaches_the_dropdown_and_is_passed_on_too(self):
        d = dropdown(self, value=1)
        event = wheel(d.box)
        self.assertEqual(d.value(), 1)
        self.assertFalse(event.isAccepted())

    def test_a_focused_dropdown_steps_with_the_wheel_over_unselectable_rows(self):
        d = dropdown(self, value=1)
        d.set_item_enabled(2, False, 'no')
        focused(self, d)
        wheel(d, steps=-1)                  # down
        self.assertEqual(d.value(), 2.5)
        wheel(d, steps=1)                   # up
        self.assertEqual(d.value(), 1)

    def test_a_focused_dropdown_does_not_run_off_either_end(self):
        d = dropdown(self, value=None)
        focused(self, d)
        wheel(d, steps=1)
        self.assertIsNone(d.value())
        d.set_value(2.5)
        wheel(d, steps=-1)
        self.assertEqual(d.value(), 2.5)


class ErrorState(unittest.TestCase):
    def test_set_error_state_reaches_the_dropdown(self):
        d = dropdown(self)
        self.assertFalse(d.box.error)
        set_error_state(d, True)
        self.assertTrue(has_error_state(d))
        self.assertTrue(d.box.error)
        self.assertEqual(d.box.style_now().border_color.name(), '#e0b4b4')
        set_error_state(d, False)
        self.assertFalse(d.box.error)

    def test_a_box_made_later_keeps_the_error(self):
        d = dropdown(self)
        set_error_state(d, True)
        d.set_label_icon('microphone')
        self.assertTrue(d.box.error)

    def test_text_input_error_state(self):
        t = shown(self, TextInput('x'))
        self.assertFalse(t.error)
        set_error_state(t, True)
        self.assertTrue(t.error)
        self.assertTrue(has_error_state(t))
        self.assertEqual(t.style_now().field.background.name(), '#fff6f6')
        set_error_state(t, False)
        self.assertFalse(t.error)


class LongLabels(unittest.TestCase):
    LONG = 'A very long device name that goes on and on and on and on and on forever and ever'

    def test_a_long_label_is_cut_to_the_room_and_the_item_keeps_its_text(self):
        d = dropdown(self, items=[('a', 'short'), ('b', self.LONG)], value='b', width=260)
        shown_text = d.box.text()
        self.assertTrue(shown_text.endswith('…'), shown_text)
        self.assertLess(len(shown_text), len(self.LONG))
        self.assertEqual((d.currentText(), d.value()), (self.LONG, 'b'))
        icon_left = d.box.icon_rects()[0].left()
        self.assertLessEqual(d.box.text_rect().right(), icon_left, 'the text stops before the caret')

    def test_widening_gives_the_label_back(self):
        d = dropdown(self, items=[('a', 'short'), ('b', self.LONG)], value='b', width=260)
        self.assertTrue(d.box.text().endswith('…'))
        d.window().resize(1400, 240)
        APP.processEvents()
        self.assertEqual(d.box.text(), self.LONG)

    def test_the_minimum_is_the_dropdowns_own_not_the_longest_label(self):
        d = Dropdown([('a', 'short'), ('b', self.LONG)], 'b')
        self.addCleanup(_delete_now, d)
        self.assertLess(d.minimumSizeHint().width(), d.sizeHint().width() // 2)
        host = shown(self, Dropdown([('b', self.LONG)], 'b'), width=300)
        self.assertEqual(host.width(), host.window().width() - 2 * host.window().layout().contentsMargins().left())

    def test_the_size_hint_is_stable_while_the_choice_changes(self):
        d = Dropdown([('a', 'x'), ('b', self.LONG)], 'a')
        self.addCleanup(_delete_now, d)
        before = d.sizeHint()
        d.set_value('b')
        self.assertEqual(d.sizeHint(), before)


class LongListsAndLowDropdowns(unittest.TestCase):
    """fomantic-qt's menu scrolls past a maximum height and opens upward or inside the window
    when there is no room below (0.12.0): the app only asks for it."""

    def test_a_long_list_scrolls_and_a_short_one_does_not(self):
        short = Dropdown([(i, str(i)) for i in range(MAX_MENU_ITEMS)])
        long_ = Dropdown([(i, str(i)) for i in range(MAX_MENU_ITEMS + 1)])
        self.addCleanup(_delete_now, short)
        self.addCleanup(_delete_now, long_)
        self.assertFalse(short.box.scrolling)
        self.assertTrue(long_.box.scrolling)
        self.assertTrue(Dropdown([], scrolling=True).box.scrolling)

    def test_the_101_languages_open_in_a_menu_with_a_scroll_bar_that_fits_the_window(self):
        d = dropdown(self, items=[(i, f'language {i}') for i in range(101)], value=0, width=520)
        d.open()
        APP.processEvents()
        self.assertTrue(d.box.has_scrollbar())
        menu = d.box.menu_box()
        window = d.window()
        top = d.box.mapTo(window, menu.topLeft().toPoint()).y()
        self.assertGreaterEqual(top, 0)
        self.assertLessEqual(top + menu.height(), window.height())
        d.box.close_menu()

    def test_a_dropdown_low_in_a_window_opens_upward_inside_it(self):
        host = QWidget()
        self.addCleanup(_delete_now, host)
        column = QVBoxLayout(host)
        column.addStretch(1)
        d = Dropdown(ITEMS, 1)
        column.addWidget(d)
        host.resize(420, 400)
        host.show()
        APP.processEvents()
        d.open()
        APP.processEvents()
        self.assertTrue(d.box.is_upward())
        menu = d.box.menu_box()
        top = d.box.mapTo(host, menu.topLeft().toPoint()).y()
        self.assertGreaterEqual(top, 0)
        self.assertLessEqual(top + menu.height(), host.height())
        d.box.close_menu()

    def test_a_dropdown_at_the_top_opens_downward(self):
        d = dropdown(self)
        d.open()
        APP.processEvents()
        self.assertFalse(d.box.is_upward())
        d.box.close_menu()

    def test_both_kinds_answer_the_same_names_for_hidden_and_unselectable_rows(self):
        d = Dropdown(ITEMS, 1)
        self.addCleanup(_delete_now, d)
        d.set_item_enabled(2, False, 'why')
        d.set_item_hidden(3, True)
        self.assertEqual([d.is_item_enabled(i) for i in range(4)], [True, True, False, True])
        self.assertEqual([d.is_item_hidden(i) for i in range(4)], [False, False, False, True])
        self.assertEqual(d.item_tip(2), 'why')
        self.assertEqual(d.count(), 4)


class LabeledDropdown(unittest.TestCase):
    """`ui labeled input` around a dropdown: an icon label joined to the left of the box."""

    def test_a_label_icon_is_joined_to_the_box_and_as_tall_as_it(self):
        d = shown(self, Dropdown(ITEMS, 1, label_icon='microphone'), width=420)
        box = d.box
        self.assertTrue(box.has_label())
        label, body = box.label_rect(), box.box_rect()
        self.assertEqual(label.height(), body.height())
        self.assertAlmostEqual(label.right(), body.left(), delta=1)

    def test_set_label_icon_keeps_the_items_the_value_and_the_error(self):
        d = shown(self, Dropdown(ITEMS, 'b'))
        set_error_state(d, True)
        d.set_item_enabled(2, False, 'no')
        d.set_label_icon('microphone')
        self.assertTrue(d.box.has_label())
        self.assertEqual((d.value(), d.count(), d.box.text()), ('b', 4, 'Bravo'))
        self.assertTrue(d.box.error)
        self.assertTrue(d.box.item('2').disabled)

    def test_set_label_icon_changes_the_label_in_place_and_none_removes_it(self):
        d = shown(self, Dropdown(ITEMS, 1))
        box = d.box
        before = d.sizeHint().width()
        d.set_label_icon('microphone')
        self.assertIs(d.box, box, 'the same box: no rebuild')
        self.assertTrue(box.has_label())
        self.assertGreater(d.sizeHint().width(), before)
        d.set_label_icon(None)
        self.assertFalse(box.has_label())
        self.assertEqual(d.sizeHint().width(), before)

    def test_the_size_hint_counts_the_label(self):
        plain = Dropdown(ITEMS, 1)
        labeled = Dropdown(ITEMS, 1, label_icon='microphone')
        self.addCleanup(_delete_now, plain)
        self.addCleanup(_delete_now, labeled)
        self.assertGreater(labeled.sizeHint().width(), plain.sizeHint().width())
        self.assertGreater(labeled.minimumSizeHint().width(), plain.minimumSizeHint().width())


class InPlace(unittest.TestCase):
    def test_the_box_is_not_replaced_by_a_change_of_the_list_so_focus_and_menu_stay(self):
        d = dropdown(self)
        box = d.box
        focused(self, d)
        d.open()
        d.set_items([('x', 'X'), ('y', 'Y')])
        d.set_item_hidden(1, True)
        d.set_item_enabled(0, False, 'why')
        d.window().resize(700, 300)
        APP.processEvents()
        self.assertIs(d.box, box)
        self.assertTrue(d.is_open() and box.hasFocus())
        self.assertEqual(d.count(), 2)

    def test_hidden_and_unselectable_rows_survive_a_relabelling_by_the_width(self):
        long = 'A very long device name that goes on and on and on and on and on forever'
        d = dropdown(self, items=[('a', long), ('b', long + ' 2'), ('c', 'short')], value='c',
                     width=260)
        d.set_item_hidden(0, True)
        d.set_item_enabled(1, False, 'why')
        shown_before = d.box.item('1').text
        d.window().resize(1400, 240)             # the labels are cut differently: pushed again
        APP.processEvents()
        self.assertNotEqual(d.box.item('1').text, shown_before)
        self.assertTrue(d.box.item('0').hidden)
        self.assertTrue(d.box.item('1').disabled)
        self.assertEqual(d.box.item('1').tooltip, 'why')

    def test_a_disabled_row_keeps_its_reason_as_the_boxs_tooltip(self):
        d = dropdown(self)
        d.set_item_enabled(2, False, 'needs a tool')
        self.assertEqual(d.box.item('2').tooltip, 'needs a tool')
        self.assertTrue(d.box.item('2').disabled)
        d.set_item_enabled(2, True)
        self.assertEqual(d.box.item('2').tooltip, '')


class Editable(unittest.TestCase):
    """The API model: suggestions, typed text is the value."""

    def make(self, value='whisper-1'):
        return shown(self, EditableDropdown(['whisper-1', 'gpt-4o-transcribe'], value))

    def test_it_is_a_search_box_that_adds_what_is_typed(self):
        d = self.make()
        self.assertTrue(d.box.search and d.box.allow_additions and d.box.add_on_blur)

    def test_values_and_a_stored_value_that_is_no_suggestion(self):
        d = self.make('my-local-model')
        self.assertEqual(d.value(), 'my-local-model')
        self.assertEqual(d.box.text(), 'my-local-model')
        d.set_value('gpt-4o-transcribe')
        self.assertEqual(d.value(), 'gpt-4o-transcribe')

    def test_the_box_is_clearable_and_the_icon_empties_it_and_says_so(self):
        d = self.make('whisper-1')
        self.assertTrue(d.box.clearable)
        self.assertTrue(d.box.has_clear())
        seen = []
        d.valueChanged.connect(seen.append)
        d.box.clear()                       # what a click on the icon does
        self.assertEqual((d.value(), d.box.text(), seen), ('', '', ['']))
        self.assertFalse(d.box.has_clear())

    def test_a_box_with_no_suggestions_works_and_lists_none(self):
        d = shown(self, EditableDropdown([], None))
        self.assertEqual((d.count(), d.value()), (0, ''))
        d.set_value('mine')
        self.assertEqual((d.count(), d.value(), d.itemData(0)), (1, 'mine', 'mine'))

    def test_nothing_chosen_is_the_empty_text(self):
        d = self.make(None)
        self.assertEqual(d.value(), '')
        d.set_value('whisper-1')
        d.set_value(None)
        self.assertEqual(d.value(), '')
        self.assertEqual(d.box.text(), '')

    def test_typed_text_is_the_value_at_once_and_says_so(self):
        d = self.make()
        seen = []
        d.editTextChanged.connect(seen.append)
        focused(self, d)
        QTest.keyClicks(d.box.focusProxy(), 'my-m')
        self.assertEqual(d.value(), 'my-m')
        self.assertEqual(seen, ['m', 'my', 'my-', 'my-m'])

    def test_leaving_the_box_makes_the_typed_text_the_value(self):
        d = self.make()
        seen = []
        d.valueChanged.connect(seen.append)
        focused(self, d)
        QTest.keyClicks(d.box.focusProxy(), 'my-model')
        other = QLineEdit()
        d.window().layout().addWidget(other)
        other.show()
        other.setFocus()
        APP.processEvents()
        self.assertEqual(d.value(), 'my-model')
        self.assertEqual(seen, ['my-model'])
        self.assertEqual(d.box.text(), 'my-model')

    def test_a_suggestion_is_chosen_by_name_and_set_value_clears_the_typing(self):
        d = self.make()
        focused(self, d)
        QTest.keyClicks(d.box.focusProxy(), 'gpt')
        d.set_value('whisper-1')
        self.assertEqual(d.value(), 'whisper-1')
        self.assertEqual(d.box.search_text(), '')

    def test_the_wheel_is_never_taken(self):
        d = self.make()
        focused(self, d)
        event = wheel(d)
        self.assertFalse(event.isAccepted())
        self.assertEqual(d.value(), 'whisper-1')

    def test_the_items_are_listed_for_the_settings_window(self):
        d = self.make()
        self.assertEqual([d.itemData(i) for i in range(d.count())], ['whisper-1', 'gpt-4o-transcribe'])

    def test_the_error_state_reaches_the_box(self):
        d = self.make()
        set_error_state(d, True)
        self.assertTrue(d.box.error)

    def test_the_words_fomantic_qt_shows_are_translated(self):
        from whisperwriter import i18n
        self.assertEqual(i18n.translate_in('zh_TW', 'inputs', 'Add '), '新增 ')
        self.assertEqual(i18n.translate_in('zh_TW', 'inputs', 'No results found.'), '找不到符合的項目。')


class TextInputShape(unittest.TestCase):
    def test_it_is_fomantic_qts_input_with_a_line_edit_inside(self):
        t = shown(self, TextInput())
        self.assertIsInstance(t, fomantic_input.Input)
        self.assertIsInstance(t.field, QLineEdit)

    def test_the_names_of_a_line_edit(self):
        t = shown(self, TextInput('abc', 'placeholder'))
        self.assertEqual((t.text(), t.placeholderText()), ('abc', 'placeholder'))
        seen, returned = [], []
        t.textChanged.connect(seen.append)
        t.returnPressed.connect(lambda: returned.append(1))
        t.setText('xy')
        t.setPlaceholderText('other')
        self.assertEqual((t.text(), t.value(), t.placeholderText(), seen), ('xy', 'xy', 'other', ['xy']))
        t.field.setFocus()
        QTest.keyClick(t.field, Qt.Key.Key_Return)
        self.assertEqual(returned, [1])

    def test_the_application_stylesheet_does_not_draw_a_second_box_in_the_editor(self):
        """The stylesheet gives every QLineEdit a border, a background and padding: inside the
        input that was a rounded box in the box (seen in the first picture of #200)."""
        from whisperwriter.ui import theme
        t = TextInput()                 # nothing typed, no placeholder: no ink but the box's own
        host = shown(self, t, width=400)
        host.window().setStyleSheet(theme.build_stylesheet(17))
        APP.processEvents()
        image = host.window().grab().toImage()
        field = t.field
        origin = field.mapTo(host.window(), QPoint(0, 0))
        row = origin.y() + field.height() // 2
        for x in range(origin.x(), origin.x() + 2):          # (the caret stands at +2)
            self.assertEqual(image.pixelColor(x, row).name(), '#ffffff', x)
        for x in range(origin.x() + field.width() - 4, origin.x() + field.width()):
            self.assertEqual(image.pixelColor(x, row).name(), '#ffffff', x)
        for y in list(range(origin.y(), origin.y() + 3)) + list(range(
                origin.y() + field.height() - 3, origin.y() + field.height())):
            self.assertEqual(image.pixelColor(origin.x() + 60, y).name(), '#ffffff', y)

    def test_the_text_is_drawn_in_the_colour_of_the_inputs_state(self):
        """What is drawn, not how fomantic-qt says it (0.16.0 writes the colour out, its #66)."""
        t = shown(self, TextInput('MMMM'))
        t.field.clearFocus()                            # no caret, and not the focus colour

        def ink():
            """The darkest pixel of the text. In the input's picture: the editor has no background,
            so a picture of it alone is transparent, which reads as black."""
            APP.processEvents()
            image, box = t.grab().toImage(), t.field.geometry().adjusted(4, 4, -4, -4)
            return min((image.pixelColor(x, y) for x in range(box.left(), box.right())
                        for y in range(box.top(), box.bottom())), key=lambda c: c.lightness())

        def assert_ink(wanted):
            """Another FreeType mixes the stroke's edge a little differently (#232125 on GitHub's
            runner); black and the focus colour are 20 and more away."""
            got = ink()
            for channel in ('red', 'green', 'blue'):
                self.assertAlmostEqual(getattr(got, channel)(), getattr(QColor(wanted), channel)(),
                                       delta=12, msg=f'{got.name()} is not {wanted}')
        assert_ink('#212121')                           # rgba(0,0,0,.87) on white
        t.set_error(True)
        assert_ink('#9f3a38')
        self.assertEqual(t.field.palette().color(t.field.palette().ColorRole.Text).name(), '#9f3a38')

    def test_a_password_input_hides_what_is_typed(self):
        t = TextInput()
        self.addCleanup(_delete_now, t)
        t.setEchoMode(QLineEdit.Password)
        t.setText('secret')
        self.assertEqual(t.echoMode(), QLineEdit.Password)
        self.assertNotIn('secret', t.field.displayText())

    def test_read_only_takes_no_typing_and_keeps_the_text(self):
        t = shown(self, TextInput('fixed'))
        t.setReadOnly(True)
        self.assertTrue(t.isReadOnly())
        t.field.setFocus()
        QTest.keyClicks(t.field, 'zz')
        self.assertEqual(t.text(), 'fixed')

    def test_a_disabled_input_takes_no_typing_and_fades(self):
        t = shown(self, TextInput('x'))
        t.setEnabled(False)
        QTest.keyClicks(t.field, 'zz')
        self.assertEqual(t.text(), 'x')
        self.assertEqual(t.style_now().root.opacity, 0.45)

    def test_the_placeholder_shows_only_while_empty(self):
        t = shown(self, TextInput('', 'hint'))
        self.assertEqual(t.placeholder(), 'hint')
        self.assertEqual(t.text(), '')

    def test_tab_reaches_the_editor_and_the_proxy_is_the_field(self):
        t = shown(self, TextInput())
        self.assertIs(t.focusProxy(), t.field)
        t.setFocus()
        APP.processEvents()
        if not t.field.hasFocus():
            self.skipTest('offscreen platform gave no focus')
        self.assertTrue(t.hasFocus())

    def test_select_all(self):
        t = shown(self, TextInput('abc'))
        t.selectAll()
        self.assertEqual(t.field.selectedText(), 'abc')


class InputMethod(unittest.TestCase):
    """zh-TW text is typed through an input method: composing and committing work in the
    editor of the input as in any line edit."""

    def test_the_editor_takes_an_input_method(self):
        t = shown(self, TextInput())
        self.assertTrue(t.field.testAttribute(Qt.WidgetAttribute.WA_InputMethodEnabled))

    def test_a_composing_string_is_shown_and_a_commit_is_text(self):
        t = shown(self, TextInput())
        t.field.setFocus()
        pre = QInputMethodEvent('ㄋㄧˇ', [])
        QApplication.sendEvent(t.field, pre)
        self.assertEqual(t.text(), '', 'composing is not text yet')
        commit = QInputMethodEvent()
        commit.setCommitString('你')
        QApplication.sendEvent(t.field, commit)
        self.assertEqual(t.text(), '你')
        more = QInputMethodEvent()
        more.setCommitString('好')
        QApplication.sendEvent(t.field, more)
        self.assertEqual(t.text(), '你好')

    def test_the_input_method_asks_for_the_cursor_inside_the_box(self):
        t = shown(self, TextInput('你好'))
        t.field.setFocus()
        rect = t.field.inputMethodQuery(Qt.InputMethodQuery.ImCursorRectangle)
        self.assertTrue(t.field.rect().adjusted(-4, -4, 4, 4).intersects(rect))


class ReviewFocus(unittest.TestCase):
    """The checks every family of #16 makes (the plan's Review Focus 1 to 3)."""

    def test_dropdown_and_input_grow_with_the_app_font(self):
        sizes = []
        for em in (14, 17):
            lines = run_probe(f'''
                import fomantic_qt
                fomantic_qt.configure(em_px={em}.0)
                font = app.font()
                font.setPixelSize({em})
                app.setFont(font)
                from whisperwriter.ui.widgets.inputs import Dropdown, TextInput
                d = Dropdown([('a', 'Alpha'), ('b', 'Beta')], 'a')
                t = TextInput('x')
                print(d.sizeHint().width(), d.sizeHint().height(), d.minimumSizeHint().width(),
                      t.sizeHint().width(), t.sizeHint().height())
            ''')
            sizes.append([int(x) for x in lines[0].split()])
        small, large = sizes
        for index, what in enumerate(('dropdown width', 'dropdown height', 'dropdown minimum',
                                      'input width', 'input height')):
            self.assertGreater(large[index], small[index], what)

    def test_dropdown_fits_zh_tw_text(self):
        for label in ('自動偵測', '系統預設（目前：內建麥克風）', '中文（zh）'):
            d = dropdown(self, items=[(1, label), (2, 'other')], value=1, width=520)
            box = d.box
            text = box.text_rect()
            self.assertLessEqual(text.right(), box.icon_rects()[0].left(), label)
            self.assertEqual(box.text(), label, 'room enough: not cut')

    def test_the_input_fits_zh_tw_text(self):
        t = shown(self, TextInput('你好，世界', '輸入文字'), width=300)
        metrics = t.field.fontMetrics()
        self.assertLessEqual(metrics.horizontalAdvance('你好，世界'), t.text_rect().width())
        self.assertLessEqual(metrics.horizontalAdvance('輸入文字'), t.text_rect().width())

    def test_dropdown_follows_its_layout_width(self):
        d = dropdown(self, width=400)
        before = d.box.box_rect().width()
        d.window().resize(900, 240)
        APP.processEvents()
        self.assertAlmostEqual(d.box.box_rect().width() - before, 500, delta=1)

    def test_input_follows_its_layout_width(self):
        t = shown(self, TextInput('x'), width=400)
        before = t.field_rect().width()
        t.window().resize(900, 240)
        APP.processEvents()
        self.assertAlmostEqual(t.field_rect().width() - before, 500, delta=1)

    def test_the_dropdown_and_the_input_are_one_height_and_do_not_stretch_tall(self):
        host = QWidget()
        self.addCleanup(_delete_now, host)
        box = QVBoxLayout(host)
        d, t = Dropdown(ITEMS, 1), TextInput('x')
        box.addWidget(d)
        box.addWidget(t)
        host.resize(420, 400)                     # taller than both need, with nothing to take it
        host.show()
        APP.processEvents()
        self.assertEqual(d.height(), t.height())
        self.assertEqual(d.height(), d.sizeHint().height())
        self.assertEqual(t.height(), t.sizeHint().height())

    def test_the_open_menu_is_as_wide_as_the_dropdown_and_below_it(self):
        d = dropdown(self)
        d.open()
        APP.processEvents()
        menu = d.box.menu_box()
        box = d.box.box_rect()
        self.assertEqual(menu.width(), box.width())
        self.assertAlmostEqual(menu.top(), box.bottom() - 1, delta=1)
        d.box.close_menu()

    def test_a_dropdown_left_edge_lines_up_with_an_input(self):
        host = QWidget()
        self.addCleanup(_delete_now, host)
        box = QVBoxLayout(host)
        d, t = Dropdown(ITEMS, 1), TextInput('x')
        box.addWidget(d)
        box.addWidget(t)
        host.resize(420, 200)
        host.show()
        APP.processEvents()
        self.assertEqual((d.x(), d.width()), (t.x(), t.width()))
        box_left = d.x() + d.box.x() + d.box.box_rect().left()
        self.assertEqual(box_left, t.x() + t.field_rect().left(), 'the borders start at one x')


if __name__ == '__main__':
    unittest.main()
