# Copyright 2026 Iblis Lin <iblis@apache.org>
# SPDX-License-Identifier: Apache-2.0
"""
The long list of 「逐字稿」 (#497, #438): ui/widgets/long_table.py makes the rows that are seen, and looks and
works as the one table did that it replaces.

Run:  QT_QPA_PLATFORM=offscreen ~/venv/whisper-nib-314/bin/python -m unittest tests.test_long_table
"""
import os
import sys
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import sandboxed  # noqa: E402,F401
import unittest
from unittest import mock

REPO = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(REPO, 'src'))
sys.path.insert(0, os.path.join(REPO, 'tests'))
os.environ.setdefault('QT_QPA_PLATFORM', 'offscreen')

from PySide6.QtCore import QEvent, Qt  # noqa: E402
from PySide6.QtGui import QAccessible  # noqa: E402
from PySide6.QtTest import QTest  # noqa: E402
from PySide6.QtWidgets import QApplication, QPushButton, QScrollArea, QVBoxLayout, QWidget  # noqa: E402

APP = QApplication.instance() or QApplication(sys.argv)

import test_transcripts_view as page  # noqa: E402
from test_theme import themed  # noqa: E402
from wait_support import assert_within  # noqa: E402
from whispernib.transcripts import store as tstore  # noqa: E402
from whispernib.ui import transcripts_view as tw  # noqa: E402
from whispernib.ui.widgets.checkbox import RowCheck  # noqa: E402
from whispernib.ui.widgets.long_table import PART_ROWS, LongTable  # noqa: E402
from whispernib.ui.widgets.table import Table  # noqa: E402

HEADERS = ('', 'Name', 'N', '')         # (a title wider than the numbers would hide the width of a part)
NAMES = ('short', 'a longer name that takes two or three lines in a narrow column', '測試用的檔案名稱',
         'averyveryverylongwordwithoutanyspaceinitatallforatest')


def setUpModule():
    page.setUpModule()          # the page speaks zh-TW there


def tearDownModule():
    page.tearDownModule()


def rows_of(count):
    return [(n, (('box',), f'{n} {NAMES[n % 4]}', str(n * 37), ('go',) if n % 5 == 1 else ''))
            for n in range(count)]


class Case(unittest.TestCase):
    def setUp(self):
        themed(self)

    def make_cell(self, _key, column, value, old):
        if old is not None:
            return old[1]
        return RowCheck() if column == 0 else QPushButton(value[0])

    def host(self, widget, width=520, height=600):
        area = QScrollArea()
        area.setWidgetResizable(True)
        inside = QWidget()
        box = QVBoxLayout(inside)
        box.addWidget(widget)
        box.addStretch(1)
        area.setWidget(inside)
        area.resize(width, height)

        def dispose():
            area.hide()
            area.deleteLater()
            APP.sendPostedEvents(None, QEvent.Type.DeferredDelete)
        self.addCleanup(dispose)
        area.show()
        area.activateWindow()
        APP.processEvents()
        return area

    def list_of(self, count, **size):
        table = LongTable(HEADERS, self.make_cell, wrapping=1, inert_columns=(0,))
        table.set_rows(rows_of(count))
        area = self.host(table, **size)
        self.counted(table)
        return table, area

    def counted(self, table):
        assert_within(self, lambda: not table._to_count, 'the lines of all names')
        APP.processEvents()

    def made(self, table):
        """The first row of each part that has its table."""
        return [part.first for part in table._parts if part.table is not None]


class Made(Case):
    def test_as_many_rows_are_made_for_a_thousand_as_for_a_hundred(self):
        made = {}
        for count in (100, 1000):
            table, _area = self.list_of(count)
            made[count] = len(table.findChildren(RowCheck))
            self.assertEqual(table.row_count(), count)
        self.assertEqual(made[100], made[1000])
        self.assertLessEqual(made[1000], 3 * PART_ROWS + 1)     # (one is the sample for the size)
        self.assertGreater(made[1000], PART_ROWS, 'control: the rows in view are there')

    def test_opening_a_row_touches_its_part_only(self):
        table, area = self.list_of(1000)
        area.verticalScrollBar().setValue(area.verticalScrollBar().maximum() // 2)
        self.assertGreater(len(self.made(table)), 2, 'control')
        with mock.patch.object(Table, 'set_rows', autospec=True, side_effect=Table.set_rows) as laid_out, \
                mock.patch.object(Table, 'set_active_row', autospec=True,
                                  side_effect=Table.set_active_row) as marked:
            table.set_active_row(3)
        self.assertEqual((laid_out.call_count, marked.call_count), (0, 1))

    def test_scrolling_makes_the_rows_that_come_and_keeps_the_others(self):
        table, area = self.list_of(1000)
        first = table._parts[0].table
        area.verticalScrollBar().setValue(area.verticalScrollBar().maximum() // 2)
        seen = [part for part in table._parts if part.rect.intersects(table._seen())]
        self.assertGreater(seen[0].first, 300, 'control')
        self.assertTrue(all(part.table is not None for part in seen))
        self.assertIs(table._parts[0].table, first)
        self.assertLess(len(self.made(table)), 8)

    def test_a_part_that_nobody_announced_is_made_when_it_is_painted(self):
        def quiet(_table, _event):
            pass
        with mock.patch.object(LongTable, 'showEvent', quiet), mock.patch.object(LongTable, 'moveEvent', quiet), \
                mock.patch.object(LongTable, 'resizeEvent', quiet):
            table = LongTable(HEADERS, self.make_cell, wrapping=1)
            table.resize(500, 300)
            table.set_rows(rows_of(30))
            table._counting.stop()
            self.addCleanup(table.deleteLater)
            self.assertEqual(self.made(table), [], 'control')
            table.show()
            assert_within(self, lambda: self.made(table), 'the first part')

    def test_no_rows_and_rows_again(self):
        table, _area = self.list_of(45)
        table.set_rows([])
        self.assertEqual((table.row_count(), table.height(), len(table._parts)), (0, 0, 0))
        table.set_rows(rows_of(2))
        self.assertEqual((table.cell(1, 2), len(table._parts)), ('37', 1))


class Looks(Case):
    def test_every_cell_stands_where_one_table_has_it(self):
        """The same columns and, but for the rounding of a part, the same heights."""
        for width in (430, 520, 900):
            table, _area = self.list_of(50, width=width)
            whole = Table(HEADERS, collapsing=(0, 2, 3), overflow_wrap='anywhere')
            whole.set_rows([[value if isinstance(value, str) else self.make_cell(key, column, value, None)
                             for column, value in enumerate(cells)] for key, cells in rows_of(50)])
            self.host(whole, width=width)
            self.assertEqual(table.width(), whole.width())
            for hint in ('sizeHint', 'minimumSizeHint'):
                self.assertEqual(getattr(table, hint)().width(), getattr(whole, hint)().width(), (hint, width))
            for row in range(50):
                for column in range(4):
                    mine, theirs = table.cell_rect(row, column), whole.cell_rect(row, column)
                    self.assertAlmostEqual(mine.x(), theirs.x(), 3)
                    self.assertAlmostEqual(mine.width(), theirs.width(), 3)
                    self.assertAlmostEqual(mine.height(), theirs.height(), 3)
                    self.assertLessEqual(abs(mine.y() - theirs.y()), 1 + row // PART_ROWS, (width, row))
            self.assertLessEqual(abs(table.height() - whole.height()), 3)

    def test_the_height_is_right_before_the_rows_are_made(self):
        table, _area = self.list_of(200, width=430)
        said = [part.rect.height() for part in table._parts]
        self.assertLess(len(self.made(table)), 5, 'control')
        for row in range(0, 200, PART_ROWS):
            table.place_of(row)
        self.assertEqual([part.rect.height() for part in table._parts], said)

    def test_a_button_that_cannot_be_pressed_does_not_fade_in_with_its_row(self):
        def make(_key, column, _value, _old):
            if column == 0:
                return RowCheck()
            button = page.Button('go')
            button.setEnabled(False)
            return button
        table = LongTable(HEADERS, make, wrapping=1)
        table.set_rows(rows_of(60))
        self.host(table)
        tracks = table.cell_widget(41, 3).tracks()
        self.assertTrue(tracks, 'control')
        for track in tracks:
            self.assertEqual(track.value, track.end)

    def test_another_width_lays_the_rows_out_again(self):
        table, area = self.list_of(100, width=430)
        before = table.height()
        area.resize(1200, 600)
        APP.processEvents()
        self.counted(table)
        self.assertLess(table.height(), before)
        self.assertEqual(table.height(), sum(part.rect.height() for part in table._parts))
        for part in table._parts:
            if part.table is not None:
                self.assertEqual(part.table.width(), table.width())


class Keys(Case):
    def tab(self, key=Qt.Key_Tab):
        QTest.keyClick(QApplication.focusWidget(), key)
        return QApplication.focusWidget()

    def test_tab_goes_on_where_nothing_was_made_yet(self):
        table, area = self.list_of(100)
        last = max(self.made(table)) + PART_ROWS - 1
        self.assertIsNone(table._parts[last // PART_ROWS + 1].table, 'control')
        table.cell_widget(last, 0).setFocus()       # (the last row of a part has no button)
        self.tab()
        self.assertIsNotNone(table._parts[last // PART_ROWS + 1].table)
        box = table.cell_widget(last + 1, 0)
        self.assertIs(QApplication.focusWidget(), box)
        self.assertTrue(area.viewport().rect().contains(box.mapTo(area.viewport(), box.rect().center())),
                        'the page follows')
        self.assertIs(self.tab(Qt.Key_Backtab), table.cell_widget(last, 0))

    def test_the_tab_order_is_that_of_the_rows_whatever_was_made_first(self):
        table, _area = self.list_of(100)
        table.place_of(99)
        table.place_of(65)
        place = {}
        widget = table.cell_widget(0, 0)
        widget.setFocus()
        seen = [widget]
        while len(seen) < 120:
            seen.append(self.tab())
        for row in range(100):
            for column in (0, 3):
                if (cell := table.cell_widget(row, column)) is not None:
                    place[cell] = row, column
        self.assertEqual([place.get(cell) for cell in seen],
                         [(row, column) for row in range(100) for column in (0, 3) if column == 0 or row % 5 == 1])

    def test_the_tab_order_is_still_that_of_the_rows_after_the_rows_changed(self):
        # a row that moves into another part gets a new tick box there (#497)
        all_rows = rows_of(101)
        before = all_rows[1:]
        changes = {'one more at the front': all_rows,
                   'one less': before[1:],
                   'both': all_rows[:31] + all_rows[32:]}
        for what, after in changes.items():
            with self.subTest(what):
                table, _area = self.list_of(100)
                table.set_rows(before)
                table.place_of(25)
                table.place_of(45)
                self.assertGreaterEqual(len(self.made(table)), 3, 'control')
                held = before[40][0]
                table.cell_widget(40, 0).setFocus()
                table.set_rows(after)
                self.counted(table)
                row = next(n for n, (key, _cells) in enumerate(after) if key == held)
                self.assertIs(QApplication.focusWidget(), table.cell_widget(row, 0), 'the focus stays on its row')
                widget = table.cell_widget(0, 0)
                widget.setFocus()
                expected = [(n, column) for n, (_key, cells) in enumerate(after) for column in (0, 3) if cells[column]]
                seen = [widget]
                while len(seen) < len(expected):
                    seen.append(self.tab())
                place = {cell: (n, column) for n in range(len(after)) for column in (0, 3)
                         if (cell := table.cell_widget(n, column)) is not None}
                self.assertEqual([place.get(cell) for cell in seen], expected)

    def test_the_list_is_one_tab_stop_and_its_parts_are_none(self):
        table, _area = self.list_of(100)
        self.assertTrue(table.focusPolicy() & Qt.TabFocus)
        for row in (0, PART_ROWS):
            table.set_active_row(row)
            self.assertEqual(table.place_of(row)[0].focusPolicy(), Qt.NoFocus)
        inner, row = table.place_of(2)
        QTest.mouseClick(inner, Qt.LeftButton, Qt.NoModifier, inner.cell_rect(row, 1).center().toPoint())
        self.assertTrue(table.hasFocus(), 'a click gives the list the keys')

    def test_arrows_go_through_all_parts(self):
        table, _area = self.list_of(60)
        chosen = []
        table.rowActivated.connect(chosen.append)
        QTest.keyClick(table, Qt.Key_Up)
        self.assertEqual((chosen, table.active_row()), ([59], 59))
        inner, row = table.place_of(59)
        self.assertEqual(inner.active_row(), row)
        for _ in range(20):
            QTest.keyClick(table, Qt.Key_Up)
        self.assertEqual(table.active_row(), 39)
        self.assertIsNone(inner.active_row())
        QTest.keyClick(table, Qt.Key_Return)
        self.assertEqual(chosen[-1], 39)


class OnThePage(page.Case):
    """「逐字稿」 with more transcripts than are seen."""

    def many(self, count=70):
        for n in range(count):
            self.transcript(name=f'{n:03d}.mp4', n=1, status=tstore.INTERRUPTED if n % 9 == 4 else tstore.DONE)
        window = self.window(None, show=False)
        area = QScrollArea()
        area.setWidgetResizable(True)
        area.setWidget(window)
        area.resize(700, 600)
        area.show()
        area.activateWindow()

        def dispose():
            area.hide()
            area.deleteLater()
            APP.sendPostedEvents(None, QEvent.Type.DeferredDelete)
        self.windows.remove(window)     # it goes with the area
        self.addCleanup(dispose)
        APP.processEvents()
        return window, area

    def boxes(self, window):
        return window.past_table.widgets_of(tw.TICK_COLUMN)

    def click(self, window, row, column):
        table, at = window.past_table.place_of(row)
        QTest.mouseClick(table, Qt.LeftButton, Qt.NoModifier, table.cell_rect(at, column).center().toPoint())

    def marked(self, window):
        found = []
        for row in range(window.past_table.row_count()):
            table, at = window.past_table.place_of(row)
            if table.rows[at].state == 'active':
                found.append(row)
        return found

    def test_the_page_makes_the_rows_that_are_seen(self):
        window, _area = self.many()
        self.assertEqual(window.past_table.row_count(), 70)
        self.assertLess(len(self.boxes(window)), 70)
        self.assertGreater(len(self.boxes(window)), 10, 'control')

    def test_a_row_far_down_ticks_opens_and_resumes(self):
        window, area = self.many()
        area.verticalScrollBar().setValue(area.verticalScrollBar().maximum())
        row = next(row for row in range(60, 70) if window.past_table.cell_widget(row, tw.RESUME_COLUMN))
        tid = window._past_ids[row]
        self.click(window, row, tw.TICK_COLUMN)
        self.assertEqual(window._checked, {tid})
        self.assertIsNone(window.source)
        self.click(window, row, 1)
        self.assertEqual(window.source.tid, tid)
        self.assertEqual(self.marked(window), [row])
        window.past_table.cell_widget(row, tw.RESUME_COLUMN).findChild(page.Button).click()
        self.assertEqual(self.queue.resumed, [tid])
        said = QAccessible.queryAccessibleInterface(window.past_table.cell_widget(row, tw.TICK_COLUMN))
        self.assertEqual(said.text(QAccessible.Text.Name), window.past_table.cell(row, 1))

    def test_ticks_count_together_also_of_rows_that_nobody_has_seen(self):
        window, _area = self.many()
        first, last = window._past_ids[0], window._past_ids[-1]
        self.assertNotIn(last, self.boxes(window), 'control')
        window.set_checked(last)
        self.boxes(window)[first].click()
        self.assertEqual(window._checked, {first, last})
        self.assertTrue(window.past_table.cell_widget(69, 0).isChecked(), 'made later, and ticked')
        with mock.patch.object(tw.Modal, 'confirm', return_value=True):
            self.assertTrue(window.delete_selected())
        self.assertEqual((window.past_table.row_count(), window._checked), (68, set()))
        self.assertFalse(window.delete_button.isEnabled())

    def test_a_new_transcript_moves_the_ticks_and_the_focus_with_their_rows(self):
        window, _area = self.many()
        row = PART_ROWS - 1                     # it goes into the next part
        tid = window._past_ids[row]
        box = window.past_table.cell_widget(row, 0)
        box.click()
        box.setFocus()
        self.assertTrue(box.hasFocus(), 'control')
        self.transcript(name='new.mp4', n=1)
        self.queue.queueChanged.emit()
        APP.processEvents()
        self.assertEqual((len(window._past_ids), window._past_ids[row + 1]), (71, tid))
        moved = window.past_table.cell_widget(row + 1, 0)
        self.assertTrue(moved.isChecked())
        self.assertTrue(moved.hasFocus())
        self.assertEqual([t for t, b in self.boxes(window).items() if b.isChecked()], [tid])
        self.assertEqual(window._checked, {tid})

    def test_the_open_row_stays_marked_when_rows_come_and_go(self):
        window, _area = self.many()
        tid = window._past_ids[25]
        window.open_transcript(tid)
        self.store.delete([window._past_ids[3], window._past_ids[60]])
        for name in ('new.mp4', 'newer.mp4'):
            self.transcript(name=name, n=1)
        self.queue.queueChanged.emit()
        self.assertEqual(window._past_ids.index(tid), 26)
        self.assertEqual((window.past_table.active_row(), self.marked(window)), (26, [26]))

    def test_another_name_shows_in_its_row(self):
        window, _area = self.many()
        box = window.past_table.cell_widget(2, 0)
        self.store.set_status(window._past_ids[2], tstore.CANCELLED)
        self.queue.queueChanged.emit()
        self.assertIn('已取消', window.past_table.cell(2, 1))
        self.assertIn('已取消', window.past_table.tooltip(2, 1))
        self.assertIs(window.past_table.cell_widget(2, 0), box)
        self.assertEqual(box.accessibleName(), window.past_table.cell(2, 1))


if __name__ == '__main__':
    unittest.main()
