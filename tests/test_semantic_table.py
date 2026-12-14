# Copyright 2026 Iblis Lin <iblis@apache.org>
# SPDX-License-Identifier: Apache-2.0
"""
semantic_qt.Table (rc.5 items 6 and 21): Fomantic's `ui compact celled striped selectable
table` -- a header row, zebra stripes, a hover highlight on the WHOLE row, values that wrap
inside their cell and never push the page sideways.

Run:  QT_QPA_PLATFORM=offscreen ~/venv/whisper-writer/bin/python -m unittest tests.test_semantic_table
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
os.environ.setdefault('QT_QPA_PLATFORM', 'offscreen')

from PySide6.QtCore import QEvent, Qt  # noqa: E402
from PySide6.QtWidgets import QApplication, QGridLayout, QLabel  # noqa: E402

APP = QApplication.instance() or QApplication(sys.argv)

from whisperwriter.semantic_qt import Span, Table, tokens  # noqa: E402
from whisperwriter.semantic_qt.stylesheet import ROLE  # noqa: E402
from test_theme import themed  # noqa: E402

ROWS = [('Version', '0.2.0-rc.5', 'build-info'),
        ('Config', 'C:\\Users\\someone\\AppData\\Roaming\\WhisperWriter\\config.yaml', 'default'),
        ('Mode', 'Local (whispercpp)', 'config.yaml'),
        ('Key', 'ctrl_right', 'config.yaml')]


def enter(widget):
    QApplication.sendEvent(widget, QEvent(QEvent.Enter))


def leave(widget):
    QApplication.sendEvent(widget, QEvent(QEvent.Leave))


def dispose(widget):
    """Hide and really delete a widget now: deleteLater() alone waits for an event loop that
    unittest never runs, so the shown table would stay alive and each later theme restyle
    would walk it again."""
    widget.hide()
    widget.deleteLater()
    APP.sendPostedEvents(None, QEvent.Type.DeferredDelete)


class TableTests(unittest.TestCase):
    def setUp(self):
        themed(self)
        self.table = Table(['Name', 'Value', 'Source'], stretch=(2, 5, 2))
        self.addCleanup(dispose, self.table)
        self.table.set_rows(ROWS)

    def show(self, width=420):
        # as the page that holds it gives it room: the height its content asks for at this width
        self.table.resize(width, 300)
        self.table.show()
        APP.processEvents()
        self.assertTrue(self.table.hasHeightForWidth(), 'the table must negotiate its height')
        self.table.resize(width, self.table.heightForWidth(width))
        APP.processEvents()
        self.addCleanup(self.table.hide)

    def test_a_header_row_and_the_rows(self):
        self.assertEqual(self.table.row_count(), 4)
        self.assertEqual([self.table.header_cell(c).text() for c in range(3)],
                         ['Name', 'Value', 'Source'])
        self.assertEqual(self.table.cell(0, 0).text(), 'Version')
        self.assertEqual(self.table.cell(3, 1).text(), 'ctrl_right')

    def test_cells_carry_the_table_roles(self):
        self.assertEqual(self.table.header_cell(0).property(ROLE), 'table-header')
        self.assertEqual(self.table.cell(0, 0).property(ROLE), 'table-cell')
        self.assertEqual(self.table.property(ROLE), 'table')

    def test_every_second_row_is_striped(self):
        stripes = [self.table.cell(r, 0).property('semanticStripe') for r in range(4)]
        self.assertEqual(stripes, [False, True, False, True])
        for c in range(3):
            self.assertEqual(self.table.cell(1, c).property('semanticStripe'), True)

    def test_hovering_a_cell_highlights_the_whole_row_and_only_that_row(self):
        enter(self.table.cell(2, 1))
        self.assertEqual([self.table.cell(2, c).property('semanticHover') for c in range(3)],
                         [True, True, True])
        self.assertFalse(any(self.table.cell(r, c).property('semanticHover')
                             for r in (0, 1, 3) for c in range(3)))
        leave(self.table.cell(2, 1))
        self.assertFalse(any(self.table.cell(2, c).property('semanticHover') for c in range(3)))

    def test_moving_to_the_next_row_moves_the_highlight(self):
        enter(self.table.cell(0, 0))
        leave(self.table.cell(0, 0))
        enter(self.table.cell(1, 2))
        self.assertTrue(self.table.cell(1, 0).property('semanticHover'))
        self.assertFalse(self.table.cell(0, 0).property('semanticHover'))

    def test_the_header_is_not_selectable(self):
        enter(self.table.header_cell(0))
        self.assertFalse(self.table.header_cell(0).property('semanticHover'))

    def test_values_wrap_and_a_long_path_can_break(self):
        value = self.table.cell(1, 1)
        self.assertTrue(value.wordWrap())
        self.assertIn('\u200b', value.text(), 'break opportunities after the path separators')
        self.assertEqual(value.toolTip(), ROWS[1][1], 'the raw value is the tooltip')

    def test_long_values_do_not_make_the_table_wider_than_its_room(self):
        self.show(width=300)
        self.assertLessEqual(self.table.minimumSizeHint().width(), 300)
        self.assertLessEqual(self.table.sizeHint().width(), 700)
        for r in range(4):
            for c in range(3):
                cell = self.table.cell(r, c)
                self.assertLessEqual(cell.geometry().right(), self.table.width(), (r, c))

    def test_a_wrapped_row_grows_and_nothing_overlaps(self):
        self.show(width=300)
        for r in range(4):
            cell = self.table.cell(r, 1)
            self.assertGreaterEqual(cell.height(), cell.heightForWidth(cell.width()) - 1, r)
        for r in range(3):
            self.assertLessEqual(self.table.cell(r, 1).geometry().bottom(),
                                 self.table.cell(r + 1, 1).geometry().top(), r)

    def test_a_widget_can_be_a_cell(self):
        keys = QLabel('Ctrl + F13')
        self.table.set_rows([('Listening', keys, '')])
        self.assertIs(self.table.cell_widget(0, 1), keys)
        self.assertEqual(self.table.row_count(), 1)

    def test_set_rows_replaces_the_old_ones(self):
        self.table.set_rows([('a', 'b', 'c')])
        self.assertEqual(self.table.row_count(), 1)
        self.table.set_rows([])
        self.assertEqual(self.table.row_count(), 0)

    def test_a_two_column_table(self):
        table = Table(['Name', 'Value'])
        self.addCleanup(dispose, table)
        table.set_rows([('a', 'b')])
        self.assertEqual(table.cell(0, 1).text(), 'b')

    def test_the_tokens_have_their_sources(self):
        self.assertEqual(tokens.TABLE_STRIPE, 'rgba(0, 0, 50, 0.02)')
        self.assertEqual(len(tokens.TABLE_HEADER_PADDING_EM), 2)


class Indent(unittest.TestCase):
    """0.2.1 #8: a child row (a process under its total) is indented in its first column."""

    def setUp(self):
        themed(self)
        self.table = Table(['Name', 'Value'])
        self.addCleanup(dispose, self.table)
        self.table.set_rows([('Memory', '1.5 GB'), ('App', '300 MB'), ('Server', '1.2 GB')],
                            indents=[0, 1, 1])
        self.table.resize(400, 200)
        self.table.show()
        self.addCleanup(self.table.hide)
        APP.processEvents()

    def test_the_level_is_a_property_of_the_first_cell_only(self):
        self.assertEqual([self.table.cell(r, 0).property('semanticIndent') or 0 for r in range(3)],
                         [0, 1, 1])
        self.assertFalse(self.table.cell(1, 1).property('semanticIndent'))

    def test_an_indented_label_starts_further_in_by_the_indent_token(self):
        base = self.table.cell(0, 0).fontInfo().pixelSize()
        plain = self.table.cell(0, 0).contentsRect().left()
        indented = self.table.cell(1, 0).contentsRect().left()
        pad = tokens.CELL_PADDING_EM[1]
        self.assertEqual(indented - plain,
                         tokens.px(pad + tokens.TABLE_INDENT_EM, base) - tokens.px(pad, base))
        self.assertGreater(indented - plain, base)

    def test_set_rows_without_indents_clears_them(self):
        self.table.set_rows([('a', 'b')])
        self.assertFalse(self.table.cell(0, 0).property('semanticIndent'))

    def test_a_widget_in_the_first_column_is_indented_too(self):
        self.table.set_rows([(QLabel('x'), 'b')], indents=[1])
        self.assertEqual(self.table.cell(0, 0).property('semanticIndent'), 1)

    # 0.3.0 #69: a row can be expanded in place -- its detail is one cell across the whole row,
    # right under it, in the row's stripe and under its hover
    def test_a_detail_spans_the_row_right_under_it(self):
        detail = QLabel('Traceback (most recent call last): ...')
        self.table.set_rows(ROWS, details={1: detail})
        self.table.resize(420, 300)
        self.table.show()
        self.addCleanup(self.table.hide)
        APP.processEvents()
        self.table.resize(420, self.table.heightForWidth(420))
        APP.processEvents()
        frame = detail.parentWidget()
        self.assertEqual(self.table.row_count(), 4, 'a detail is not a data row')
        self.assertIs(self.table.detail_widget(1), detail)
        self.assertIsNone(self.table.detail_widget(0))
        row1, row2 = self.table.cell(1, 0), self.table.cell(2, 0)
        self.assertEqual(frame.geometry().top(), row1.geometry().bottom() + 1)
        self.assertEqual(row2.geometry().top(), frame.geometry().bottom() + 1)
        self.assertEqual(frame.geometry().left(), 0)
        self.assertGreaterEqual(frame.geometry().right(), self.table.cell(1, 2).geometry().right())

    def test_a_detail_has_its_rows_stripe_and_joins_its_hover(self):
        detail = QLabel('x')
        self.table.set_rows(ROWS, details={1: detail})
        frame = detail.parentWidget()
        self.assertEqual(frame.property(ROLE), 'table-cell')
        self.assertTrue(frame.property('semanticStripe'))
        enter(frame)
        self.assertTrue(all(self.table.cell(1, c).property('semanticHover') for c in range(3)))
        leave(frame)

    def test_the_next_set_rows_takes_the_detail_away(self):
        detail = QLabel('x')
        self.table.set_rows(ROWS, details={1: detail})
        self.table.set_rows(ROWS)
        self.assertIsNone(self.table.detail_widget(1))
        self.assertEqual(self.table.row_count(), 4)


class SpanRows(unittest.TestCase):
    """A Span row is ONE cell across all the columns (a group's title): left-aligned, bold if
    asked, and no part in the widths of the columns."""

    def setUp(self):
        themed(self)
        self.table = Table(['Name', 'Value', 'Source'], stretch=(2, 5, 2))
        self.addCleanup(dispose, self.table)

    def grid_span(self, widget):
        grid = self.table.findChild(QGridLayout)
        _row, column, _rows, columns = grid.getItemPosition(grid.indexOf(widget))
        return column, columns

    def test_a_span_row_is_one_cell_across_every_column_and_the_values_keep_their_columns(self):
        self.table.set_rows([Span('Newest'), ROWS[0]])
        title = self.table.cell(0, 0)
        self.assertEqual(self.table.row_count(), 2)
        self.assertEqual(title.text(), 'Newest')
        self.assertTrue(all(self.table.cell(0, c) is title for c in range(3)))
        self.assertEqual(self.grid_span(title), (0, 3))
        self.assertEqual(self.table.cell(1, 1).text(), ROWS[0][1])

    def test_the_title_is_left_aligned_and_bold_when_asked(self):
        self.table.set_rows([Span('Newest', bold=True), Span('Plain')])
        bold, plain = self.table.cell(0, 0), self.table.cell(1, 0)
        self.assertTrue(bold.alignment() & Qt.AlignLeft)
        self.assertTrue(bold.font().bold())
        self.assertFalse(plain.font().bold())

    def test_a_long_title_does_not_widen_the_columns(self):
        self.table.set_rows(ROWS)
        before = self.table.minimumSizeHint().width()
        self.table.set_rows([Span('W' * 400, bold=True)] + ROWS)
        self.assertEqual(self.table.minimumSizeHint().width(), before)

    def test_a_span_row_is_hovered_with_its_row(self):
        self.table.set_rows([Span('Newest'), ROWS[0]])
        enter(self.table.cell(0, 0))
        self.assertTrue(self.table.cell(0, 0).property('semanticHover'))
        self.assertFalse(self.table.cell(1, 0).property('semanticHover'))
        leave(self.table.cell(0, 0))


if __name__ == '__main__':
    unittest.main()
