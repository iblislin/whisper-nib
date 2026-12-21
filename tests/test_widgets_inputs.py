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

Run:  QT_QPA_PLATFORM=offscreen ~/venv/whisper-writer/bin/python -m unittest tests.test_widgets_inputs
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
from PySide6.QtGui import QInputMethodEvent, QWheelEvent  # noqa: E402
from PySide6.QtTest import QTest  # noqa: E402
from PySide6.QtWidgets import QApplication, QLineEdit, QScrollArea, QVBoxLayout, QWidget  # noqa: E402

APP = QApplication.instance() or QApplication(sys.argv)

from fomantic_qt import dropdown as fomantic_dropdown  # noqa: E402
from fomantic_qt import input as fomantic_input  # noqa: E402
from test_fomantic_theme import run_probe  # noqa: E402
from whisperwriter.semantic_qt.form import has_error_state, set_error_state  # noqa: E402
from whisperwriter.ui.widgets.inputs import (  # noqa: E402
    MAX_MENU_ITEMS, Dropdown, QssDropdown, TextInput, choose_dropdown,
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
        self.assertEqual([t for t, _v in d.box.items()], ['自動偵測', 'Bravo', 'Charlie'])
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
        d.box.set_value('2')
        self.assertEqual((d.value(), seen), (1, []))
        self.assertEqual(d.box.chosen_index(), 1, 'the box is put back too')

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
        self.assertEqual(d.value(), 'b', 'typed together: "bc" matches nothing')

    def test_typed_letters_forget_after_a_pause(self):
        d = dropdown(self, value=None)
        focused(self, d)
        d._typed, d._typed_at = 'b', 0.0          # typed long ago
        QTest.keyClick(d.box, Qt.Key.Key_C)
        self.assertEqual(d.value(), 2.5)

    def test_typing_in_chinese_labels(self):
        d = dropdown(self, items=[(1, '中文'), (2, '日本語')], value=1)
        d._typed = ''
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
    def test_set_error_state_reaches_the_dropdown_and_paints_the_border(self):
        d = dropdown(self)
        self.assertFalse(d._frame.isVisible())
        set_error_state(d, True)
        self.assertTrue(has_error_state(d))
        self.assertTrue(d._frame.isVisible())
        self.assertEqual(d._frame.geometry(), d.rect())
        image = d.grab().toImage()
        edge = image.pixelColor(image.width() // 2, 0)
        self.assertEqual(edge.name(), '#e0b4b4', 'the error border, over the box')
        set_error_state(d, False)
        self.assertFalse(d._frame.isVisible())

    def test_the_error_frame_never_takes_a_click(self):
        d = dropdown(self)
        set_error_state(d, True)
        self.assertTrue(d._frame.testAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents))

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
    """fomantic-qt's menu lists every item, never scrolls and opens only downward, inside the
    window: what the app does about that."""

    def test_a_long_list_is_the_stylesheet_combo_whose_list_scrolls(self):
        short = choose_dropdown([(i, str(i)) for i in range(MAX_MENU_ITEMS)])
        long_ = choose_dropdown([(i, str(i)) for i in range(MAX_MENU_ITEMS + 1)])
        self.addCleanup(_delete_now, short)
        self.addCleanup(_delete_now, long_)
        self.assertIs(type(short), Dropdown)
        self.assertIs(type(long_), QssDropdown)

    def test_the_longest_menu_of_a_fomantic_dropdown_fits_the_smallest_settings_window(self):
        d = dropdown(self, items=[(i, str(i)) for i in range(MAX_MENU_ITEMS)], value=0)
        self.assertLess(d.box.menu_box().height(), 480)

    def test_both_kinds_answer_the_same_names_for_hidden_and_unselectable_rows(self):
        for cls in (Dropdown, QssDropdown):
            d = cls(ITEMS, 1)
            self.addCleanup(_delete_now, d)
            with self.subTest(cls=cls.__name__):
                d.set_item_enabled(2, False, 'why')
                d.set_item_hidden(3, True)
                self.assertEqual([d.is_item_enabled(i) for i in range(4)], [True, True, False, True])
                self.assertEqual([d.is_item_hidden(i) for i in range(4)], [False, False, False, True])
                self.assertEqual(d.item_tip(2), 'why')
                self.assertEqual(d.count(), 4)

    def test_opening_a_dropdown_low_in_a_scrolled_page_scrolls_the_page_up_for_the_menu(self):
        area = QScrollArea()
        self.addCleanup(_delete_now, area)
        body = QWidget()
        column = QVBoxLayout(body)
        column.addSpacing(600)
        d = Dropdown(ITEMS, 1)
        column.addWidget(d)
        column.addSpacing(40)
        area.setWidget(body)
        area.setWidgetResizable(True)
        area.resize(420, 400)
        area.show()
        APP.processEvents()
        bar = area.verticalScrollBar()
        bar.setValue(bar.maximum())
        APP.processEvents()
        below = area.height() - d.mapTo(area, QPoint(0, 0)).y() - d.height()
        need = d.box.menu_box().height()
        if below >= need:
            self.skipTest('the page already leaves room')
        before = bar.value()
        d.open()
        self.assertTrue(d.is_open())
        self.assertLessEqual(bar.value(), bar.maximum())
        self.assertEqual(bar.value(), before, 'at the end of the page there is nothing to scroll to')

    def test_a_page_that_can_scroll_does_scroll_to_make_room(self):
        area = QScrollArea()
        self.addCleanup(_delete_now, area)
        body = QWidget()
        column = QVBoxLayout(body)
        column.addSpacing(600)
        d = Dropdown(ITEMS, 1)
        column.addWidget(d)
        column.addSpacing(900)
        area.setWidget(body)
        area.setWidgetResizable(True)
        area.resize(420, 400)
        area.show()
        APP.processEvents()
        bar = area.verticalScrollBar()
        bar.setValue(330)                       # the dropdown is near the bottom of the view
        APP.processEvents()
        below = area.height() - d.mapTo(area, QPoint(0, 0)).y() - d.height()
        need = round(d.box.menu_box().height())
        self.assertLess(below, need, 'control: the menu would run past the window')
        d.open()
        APP.processEvents()
        below = area.height() - d.mapTo(area, QPoint(0, 0)).y() - d.height()
        self.assertGreaterEqual(below, need)
        self.assertGreater(bar.value(), 330)

    def test_a_click_makes_room_too(self):
        area = QScrollArea()
        self.addCleanup(_delete_now, area)
        body = QWidget()
        column = QVBoxLayout(body)
        column.addSpacing(600)
        d = Dropdown(ITEMS, 1)
        column.addWidget(d)
        column.addSpacing(900)
        area.setWidget(body)
        area.setWidgetResizable(True)
        area.resize(420, 400)
        area.show()
        APP.processEvents()
        area.verticalScrollBar().setValue(330)
        APP.processEvents()
        QTest.mouseClick(d.box, Qt.MouseButton.LeftButton, Qt.KeyboardModifier.NoModifier,
                         d.box.box_rect().center().toPoint())
        self.assertTrue(d.is_open())
        self.assertGreater(area.verticalScrollBar().value(), 330)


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

    def test_the_editor_takes_its_text_colour_from_the_inputs_palette(self):
        t = shown(self, TextInput('x'))
        self.assertIn('palette(text)', t.field.styleSheet())
        t.set_error(True)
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
