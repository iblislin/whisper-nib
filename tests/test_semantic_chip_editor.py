# Copyright 2026 Iblis Lin <iblis@apache.org>
# SPDX-License-Identifier: Apache-2.0
"""
The chip-grid list editor for single-value lists (hotwords, opencc_keep, activation keys):
3 equal columns of Fomantic labels in the base font, a delete x on each, drag to reorder, a
Phosphor `plus` add button, an item count; a keycap variant whose add action is supplied by
the caller (the app's 「錄製」 key-capture button). Its API mirrors ListEditor, so a caller can
swap one for the other; the stored string is returned byte for byte while unchanged.

Run:  QT_QPA_PLATFORM=offscreen ~/venv/whisper-nib-314/bin/python -m unittest tests.test_semantic_chip_editor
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
zh_tw_module(globals())   # rc.4 wave F: these tests pin the zh-TW wording, now the translation
os.environ.setdefault('QT_QPA_PLATFORM', 'offscreen')

from fomantic_qt.input import Input  # noqa: E402
from PySide6.QtCore import QEvent, QMimeData, QObject, QPoint, QPointF, Qt  # noqa: E402
from PySide6.QtGui import (  # noqa: E402
    QAccessible, QCursor, QDropEvent, QFontInfo, QHoverEvent, QIcon, QPixmap)
from PySide6.QtTest import QTest  # noqa: E402
from PySide6.QtWidgets import QApplication, QLineEdit, QPushButton, QVBoxLayout, QWidget  # noqa: E402

APP = QApplication.instance() or QApplication(sys.argv)

from whispernib.ui.widgets.widget_lists import set_style_sheet  # noqa: E402  (GC-safe, #119)
from whispernib.ui import tokens  # noqa: E402
from whispernib.ui.stylesheet import build_stylesheet  # noqa: E402
from whispernib.ui.widgets.chip_editor import ChipEditor  # noqa: E402
from whispernib.ui.widgets.form_state import has_error_state  # noqa: E402
from whispernib.ui.widgets.chip_editor import CHIP_MIME  # noqa: E402
from whispernib.ui.stylesheet import ERROR, ROLE  # noqa: E402


class Base(unittest.TestCase):
    def editor(self, **kw):
        e = ChipEditor(**kw)
        self.addCleanup(e.deleteLater)
        return e

    def shown(self, e, width=480):
        e.resize(width, e.sizeHint().height())
        e.show()
        APP.processEvents()
        return e


class TheXOfAChip(Base):
    """#309 (maintainer 2026-12-25): grey at rest, red under the mouse; no key leads to it, so it is red
    too while its chip has the keyboard, where Delete removes the chip."""

    def setUp(self):
        # The pointer lies where a test before left it, in the same process (a menu's: over the first chip, which
        # is then painted for the mouse once the window is there, among what is counted here).
        QCursor.setPos(700, 700)
        APP.processEvents()
        self.box = QWidget()
        self.addCleanup(self.box.deleteLater)
        self.addCleanup(self.box.hide)
        layout = QVBoxLayout(self.box)
        self.other = QLineEdit()
        self.e = self.editor()
        self.e.set_text('參數, 介面, 函數')
        layout.addWidget(self.other)
        layout.addWidget(self.e)
        self.box.resize(480, 200)
        self.box.show()
        self.box.activateWindow()
        self.other.setFocus()
        APP.processEvents()
        self.assertFalse(any(chip.underMouse() for chip in self.e.chips))

    def red(self):
        found = []
        for i, chip in enumerate(self.e.chips):
            picture = chip.delete_button.grab().toImage()
            colours = [picture.pixelColor(x, y) for x in range(picture.width())
                       for y in range(picture.height())]
            if any(c.red() - max(c.green(), c.blue()) > 60 for c in colours):
                found.append(i)
        return found

    def hover(self, chip, inside):
        """What Qt does when the mouse comes to the x or leaves it."""
        button = chip.delete_button
        button.setAttribute(Qt.WA_UnderMouse, inside)
        here, away = QPointF(2, 2), QPointF(-1, -1)
        now, before = (here, away) if inside else (away, here)
        QApplication.sendEvent(button, QHoverEvent(
            QEvent.HoverEnter if inside else QEvent.HoverLeave, now, now, before))

    def test_the_mouse(self):
        self.assertEqual(self.red(), [])
        self.hover(self.e.chips[1], True)
        self.assertEqual(self.red(), [1])
        self.hover(self.e.chips[1], False)
        self.assertEqual(self.red(), [])

    def test_the_keyboard(self):
        for chip in self.e.chips:
            self.assertEqual(chip.delete_button.focusPolicy(), Qt.NoFocus)
        self.e.chips[2].setFocus(Qt.TabFocusReason)
        self.assertEqual(self.red(), [2])
        QTest.keyClick(self.e.chips[2], Qt.Key_Delete)
        self.assertEqual(self.e.items(), ['參數', '介面'])
        self.assertEqual(self.red(), [1])               # the next one has the keyboard
        self.other.setFocus()
        self.assertEqual(self.red(), [])

    def watch_paints(self):
        painted = []

        class Watch(QObject):
            def eventFilter(self, obj, event):
                if event.type() == QEvent.Paint:
                    painted.append((obj, event.region().boundingRect()))
                return False
        watch = Watch()
        for widget in (self.e.area, *self.e.chips, *(c.delete_button for c in self.e.chips)):
            widget.installEventFilter(watch)
            self.addCleanup(widget.removeEventFilter, watch)
        return painted

    def test_the_x_is_painted_again_when_the_keyboard_comes_and_goes(self):
        painted, chip = self.watch_paints(), self.e.chips[1]
        for move in (chip.setFocus, self.other.setFocus):
            painted.clear()
            move()
            APP.processEvents()
            self.assertIn(chip.delete_button, [obj for obj, _rect in painted])
            self.assertNotIn(self.e.chips[0].delete_button, [obj for obj, _rect in painted])

    def test_the_mouse_repaints_only_the_x(self):
        painted, chip = self.watch_paints(), self.e.chips[1]
        self.hover(chip, True)
        APP.processEvents()
        self.assertIn(chip.delete_button, [obj for obj, _rect in painted])      # the control
        self.assertNotIn(self.e.chips[0], [obj for obj, _rect in painted])
        x = chip.delete_button.geometry()
        for obj, rect in painted:                       # what is under it is painted within it
            if obj is chip:
                self.assertTrue(x.contains(rect), (x, rect))


class RoundTrip(Base):
    def test_untouched_text_is_returned_byte_for_byte(self):
        e = self.editor()
        e.set_text('a,b ,  c')
        self.assertEqual(e.items(), ['a', 'b', 'c'])
        self.assertEqual(e.rows(), [('a',), ('b',), ('c',)])
        self.assertEqual(e.text(), 'a,b ,  c')

    def test_add_delete_reorder_serialise_in_order(self):
        e = self.editor()
        seen = []
        e.changed.connect(lambda: seen.append(e.text()))
        e.set_text('a, b, c')
        self.assertIsNone(e.add_row(('d',)))
        e.move_row(3, 0)
        e.remove_row(2)
        e.flush()
        self.assertEqual(e.text(), 'd, a, c')
        self.assertEqual(e.count_label.text(), '共 3 項')
        self.assertEqual(seen[-1], 'd, a, c')

    def test_add_item_is_add_row_of_one(self):
        e = self.editor(unique=True)
        e.set_text('a')
        self.assertIsNone(e.add_item('b'))
        self.assertEqual(e.add_item('a'), '重複的項目')
        self.assertEqual(e.items(), ['a', 'b'])

    def test_custom_parse_and_serialise(self):
        e = self.editor(parse=lambda t: [(p,) for p in t.split('|') if p],
                        serialise=lambda rows: '|'.join(r[0] for r in rows))
        e.set_text('x|y')
        e.remove_row(0)
        self.assertEqual(e.text(), 'y')


class Grid(Base):
    def test_three_equal_columns(self):
        e = self.shown(self.editor())
        e.set_text('alpha, b, charlie-delta-echo, d')
        APP.processEvents()
        grid = e.grid
        self.assertEqual(e.columns, 3)
        for c in range(3):
            self.assertEqual(grid.columnStretch(c), 1)
        chips = e.chips
        self.assertEqual(len(chips), 4)
        widths = {chips[i].width() for i in range(3)}
        self.assertLessEqual(max(widths) - min(widths), 1, widths)
        # the fourth chip starts the second row, in the first column
        self.assertEqual(grid.getItemPosition(grid.indexOf(chips[3]))[:2], (1, 0))

    def test_chip_uses_the_base_font_and_fomantic_label_look(self):
        e = self.editor()
        e.set_text('a')
        chip = e.chips[0]
        self.assertEqual(chip.property(ROLE), 'chip')
        self.assertEqual(chip.fontInfo().pixelSize(), e.fontInfo().pixelSize())
        sheet = build_stylesheet(17)
        self.assertIn(f'QFrame[{ROLE}="chip"]', sheet)
        self.assertIn(tokens.LABEL_BACKGROUND, sheet)

    def test_long_item_is_elided_and_has_its_full_text_as_tooltip(self):
        e = self.shown(self.editor(), width=300)
        long = 'supercalifragilisticexpialidocious-and-more'
        e.set_text(long)
        APP.processEvents()
        chip = e.chips[0]
        self.assertEqual(chip.text(), long)
        self.assertNotEqual(chip.label.text(), long)
        self.assertIn(long, chip.toolTip())


class DeleteAndAdd(Base):
    def test_delete_button_removes_its_chip(self):
        e = self.editor()
        e.set_text('a, b, c')
        QTest.mouseClick(e.chips[1].delete_button, Qt.LeftButton)
        self.assertEqual(e.items(), ['a', 'c'])

    def test_delete_key_on_a_focused_chip(self):
        e = self.shown(self.editor())
        e.set_text('a, b')
        QTest.keyClick(e.chips[0], Qt.Key_Delete)
        self.assertEqual(e.items(), ['b'])

    def test_alt_arrows_move_a_chip(self):
        e = self.editor()
        e.set_text('a, b, c')
        QTest.keyClick(e.chips[0], Qt.Key_Right, Qt.AltModifier)
        self.assertEqual(e.items(), ['b', 'a', 'c'])
        QTest.keyClick(e.chips[1], Qt.Key_Left, Qt.AltModifier)
        self.assertEqual(e.items(), ['a', 'b', 'c'])

    def test_enter_in_the_adder_adds(self):
        e = self.editor()
        e.set_text('')
        edit = e.add_inputs[0][1]
        edit.setText('Kafka')
        QTest.keyClick(edit.field, Qt.Key_Return)
        self.assertEqual(e.items(), ['Kafka'])
        self.assertEqual(edit.text(), '')

    def test_the_field_and_its_button_are_one_bar(self):
        """#460: `ui action input`, as the word field of the 「詞庫」 page (#276)."""
        e = self.shown(self.editor())
        edit = e.add_inputs[0][1]
        self.assertIsInstance(edit, Input)
        self.assertEqual(edit.actions(), (e.add_button,))
        field, button = edit.field_rect(), e.add_button.geometry()
        self.assertEqual((round(field.right()), button.right() + 1), (button.left(), edit.width()))
        self.assertEqual(button.height(), round(field.height()))

    def test_the_bar_by_keyboard_and_screen_reader(self):
        e = self.shown(self.editor(placeholder='Add a word', add_tooltip='Add'))
        edit = e.add_inputs[0][1]
        self.assertIs(edit.field.nextInFocusChain(), e.add_button)
        self.assertTrue(e.add_button.focusPolicy() & Qt.TabFocus)
        names = [QAccessible.queryAccessibleInterface(w).text(QAccessible.Text.Name)
                 for w in (edit.field, e.add_button)]
        self.assertEqual(names, ['Add a word', 'Add'])
        edit.setText('Docker')
        QTest.keyClick(e.add_button, Qt.Key_Space)
        self.assertEqual(e.items(), ['Docker'])

    def test_plus_button_adds_and_is_an_icon_button(self):
        e = self.editor()
        e.set_text('')
        e.add_inputs[0][1].setText('Docker')
        self.assertEqual(e.add_button.text(), '')
        self.assertEqual(e.add_button.icon_name(), 'plus')
        self.assertIsNotNone(e.add_button.icon_rect())
        e.add_button.click()
        self.assertEqual(e.items(), ['Docker'])

    def test_the_delete_icon_can_be_supplied(self):
        pixmap = QPixmap(16, 16)
        pixmap.fill(Qt.red)
        icon = QIcon(pixmap)
        e = self.editor(delete_icon=icon)
        e.set_text('a')
        self.assertEqual(e.chips[0].delete_button.icon().cacheKey(), icon.cacheKey())

    def test_rejected_item_is_not_added_and_shows_why(self):
        e = self.editor(validate_row=lambda row: '不能包含逗號' if ',' in row[0] else None)
        e.set_text('')
        edit = e.add_inputs[0][1]
        edit.setText('a,b')
        e.add_from_inputs()
        self.assertEqual(e.items(), [])
        self.assertEqual(e.add_prompt.text(), '不能包含逗號')
        self.assertTrue(has_error_state(edit))


class Validation(Base):
    def test_invalid_existing_item_marks_the_chip_and_the_editor(self):
        e = self.editor(validate_row=lambda row: 'bad' if row[0] == 'x' else None)
        states = []
        e.validityChanged.connect(states.append)
        e.set_text('a, x')
        self.assertFalse(e.is_valid())
        self.assertEqual(e.error(), '第 2 項：bad')
        self.assertTrue(e.chips[1].property(ERROR))
        self.assertIn('bad', e.chips[1].toolTip())
        e.remove_row(1)
        self.assertTrue(e.is_valid())
        self.assertEqual(states, [False, True])


class Drag(Base):
    def test_chips_start_a_drag_and_the_grid_accepts_drops(self):
        e = self.editor()
        e.set_text('a, b, c')
        self.assertTrue(e.area.acceptDrops())
        self.assertTrue(e.chips[0].draggable())

    def test_drop_moves_the_dragged_chip_before_the_chip_under_the_pointer(self):
        e = self.editor()
        e.set_text('a, b, c, d')
        self.shown(e)
        mime = QMimeData()
        mime.setData(CHIP_MIME, e.drag_payload(3))
        target = e.chips[0].geometry().topLeft() + QPoint(2, 2)
        event = QDropEvent(QPointF(target), Qt.MoveAction, mime, Qt.LeftButton, Qt.NoModifier)
        # straight to the widget: QApplication.notify drops a Drop event when no drag is
        # in progress, which a synthetic event never has
        e.area.event(event)
        self.assertEqual(e.items(), ['d', 'a', 'b', 'c'])

    def test_drop_from_another_editor_is_ignored(self):
        e = self.shown(self.editor())
        other = self.editor()
        e.set_text('a, b')
        other.set_text('x, y')
        mime = QMimeData()
        mime.setData(CHIP_MIME, other.drag_payload(0))
        event = QDropEvent(QPointF(5, 5), Qt.MoveAction, mime, Qt.LeftButton, Qt.NoModifier)
        e.area.event(event)
        self.assertEqual(e.items(), ['a', 'b'])


class Keycap(Base):
    def test_keycap_chips_and_a_caller_supplied_add_action(self):
        record = QPushButton('錄製')
        e = self.editor(keycap=True, adder=False, add_widget=record,
                        count_text=lambda n: f'共 {n} 組快捷鍵')
        e.set_text('ctrl_right, ctrl+shift+space')
        self.assertEqual(e.add_inputs, [])
        self.assertIsNone(e.add_button)
        self.assertGreaterEqual(e.tools.indexOf(record), 0)
        chip = e.chips[1]
        self.assertEqual(chip.property(ROLE), 'keycap')
        self.assertEqual(chip.text(), 'ctrl+shift+space')
        self.assertEqual(chip.label.text(), 'ctrl + shift + space')
        # what the key-capture button does when it has recorded a chord
        record.clicked.connect(lambda: e.add_row(('f13',)))
        record.click()
        self.assertEqual(e.items()[-1], 'f13')
        self.assertEqual(e.count_label.text(), '共 3 組快捷鍵')
        self.assertIn(f'QFrame[{ROLE}="keycap"]', build_stylesheet(17))


class Rendered(Base):
    def test_renders_with_the_stylesheet(self):
        sheet = APP.styleSheet()
        self.addCleanup(lambda: set_style_sheet(APP, sheet))
        set_style_sheet(APP, build_stylesheet(max(1, QFontInfo(APP.font()).pixelSize())))
        e = self.shown(self.editor())
        e.set_text('a, b')
        APP.processEvents()
        chip = e.chips[0]
        pixel = chip.grab().toImage().pixelColor(chip.width() // 2, 2)
        self.assertEqual(pixel.name().upper(), tokens.LABEL_BACKGROUND)


if __name__ == '__main__':
    unittest.main()
