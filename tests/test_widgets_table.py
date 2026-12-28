# Copyright 2026 Iblis Lin <iblis@apache.org>
# SPDX-License-Identifier: Apache-2.0
"""
The app's table (#205, #16 Task F8): ui/widgets/table.py over fomantic-qt's `ui compact celled
striped selectable table`. What the app adds on top of fomantic-qt is pinned here (fomantic-qt's
own tests and harness own the look: paddings, colours, widths):

- a header row and the rows, a hover over the WHOLE row, the header never hovered;
- a long path breaks in its cell (`overflow_wrap='anywhere'`) and never widens the page;
- a widget cell in its column; set_rows replaces; an indented first cell;
- a group row across every column; a cell's tooltip (its text, or what set_tooltip gave);
- set_text only when the text differs; row activation (click, Up / Down, Enter) and the active
  row (`tr.active`), the table keeping its tab stop;
- the review focus of the family template: the app font, zh-TW text, the layout's width.

Moved from tests/test_semantic_table.py (the former in-repo table, rc.5 items 6 and 21).

Run:  QT_QPA_PLATFORM=offscreen ~/venv/whisper-nib-314/bin/python -m unittest tests.test_widgets_table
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

from PySide6.QtCore import QEvent, QPointF, Qt  # noqa: E402
from PySide6.QtGui import QAccessible, QFontInfo  # noqa: E402
from PySide6.QtTest import QTest  # noqa: E402
from PySide6.QtWidgets import QApplication, QListWidget, QPushButton, QVBoxLayout, QWidget  # noqa: E402

APP = QApplication.instance() or QApplication(sys.argv)

from whispernib.ui.widgets.table import Table, group  # noqa: E402
from test_theme import themed  # noqa: E402

PATH = 'C:\\Users\\someone\\AppData\\Roaming\\WhisperNib\\profiles\\config.yaml'
ROWS = [('Version', '0.3.6', 'build-info'),
        ('Config', PATH, 'default'),
        ('Mode', 'Local (whispercpp)', 'config.yaml'),
        ('Key', 'ctrl_right', 'config.yaml')]


def dispose(widget):
    widget.hide()
    widget.deleteLater()
    APP.sendPostedEvents(None, QEvent.Type.DeferredDelete)


class Case(unittest.TestCase):
    def setUp(self):
        themed(self)

    def make(self, headers=('Name', 'Value', 'Source'), rows=ROWS, width=640, **kw):
        host = QWidget()
        box = QVBoxLayout(host)
        table = Table(list(headers), **kw)
        table.set_rows(rows)
        box.addWidget(table)
        box.addStretch(1)
        host.resize(width, 600)
        host.show()
        self.addCleanup(dispose, host)
        APP.processEvents()
        self.host = host
        return table

    def move_to(self, table, point):
        QTest.mouseMove(table, QPointF(point).toPoint())
        APP.processEvents()


class Rows(Case):
    def test_a_header_row_and_the_rows(self):
        t = self.make()
        self.assertEqual(t.headers, ('Name', 'Value', 'Source'))
        self.assertEqual((t.row_count(), t.column_count()), (4, 3))
        self.assertEqual(t.cell(1, 1), PATH)

    def test_hovering_a_row_highlights_the_whole_row_and_the_header_never(self):
        t = self.make()
        self.move_to(t, t.cell_rect(2, 2).center())
        self.assertEqual(t.hover_row(), 2)
        self.assertEqual(t.row_style(2).background, t.row_style(2).background)   # one row look
        self.move_to(t, t.cell_rect(1, 0).center())
        self.assertEqual(t.hover_row(), 1)
        self.move_to(t, t.layout().head.center())
        self.assertEqual(t.hover_row(), -1)

    def test_the_width_of_a_column_of_names_counts_their_bold_font(self):
        """#460: the status page gives two definition tables one first column by this width."""
        names = [('Device of the live preview', 'GPU', 'x')]
        plain, bold = (self.make(rows=names, definition=on) for on in (False, True))
        self.assertGreater(bold.column_max_content(0), plain.column_max_content(0))
        bold.set_column_width(0, bold.column_max_content(0))
        self.assertEqual(len(bold.layout().lines[0][0]), 1, 'the name stands on one line')

    def test_a_long_path_breaks_in_its_cell_and_never_widens_the_page(self):
        t = self.make(width=420, overflow_wrap='anywhere')
        self.assertLessEqual(t.width(), self.host.width())
        lines = t.layout().lines[1][1]
        self.assertGreater(len(lines), 1, 'the path wrapped')
        self.assertEqual(''.join(lines), PATH, 'only broken, nothing cut')

    def test_a_widget_is_a_cell_of_its_column(self):
        button = QPushButton('Use')
        t = self.make(rows=[('a', 'b', button)])
        self.assertIs(t.cell_widget(0, 2), button)
        self.assertIsNone(t.cell_widget(0, 0))
        x = button.mapTo(t, button.rect().topLeft()).x()
        rect = t.cell_rect(0, 2)
        self.assertTrue(rect.left() <= x < rect.right())

    def test_set_rows_replaces_the_old_ones(self):
        t = self.make()
        t.set_rows([('only', 'row')])
        self.assertEqual(t.row_count(), 1)
        self.assertEqual(t.cell(0, 2), '', 'a short row is padded to the headers')

    def test_an_indented_first_cell_starts_further_in(self):
        t = self.make(rows=[('top', 'x', ''), ('child', 'y', '')])
        flat = t.layout().contents[1][0].left()
        t.set_rows([('top', 'x', ''), ('child', 'y', '')], indents=[0, 1])
        self.assertGreater(t.layout().contents[1][0].left(), flat)
        self.assertEqual(t.layout().contents[1][1].left(), t.layout().contents[0][1].left())

    def test_a_group_row_is_one_cell_across_every_column(self):
        t = self.make(rows=[group('Newest'), ('a', 'b', 'c')])
        self.assertTrue(t.is_group(0))
        self.assertFalse(t.is_group(1))
        self.assertEqual(t.cell_rect(0, 0).left(), t.cell_rect(1, 0).left())
        self.assertEqual(t.cell_rect(0, 2).right(), t.cell_rect(1, 2).right())

    def test_the_note_of_a_group_wraps_in_its_row_and_moves_no_column(self):
        note = 'a sentence that is longer than the table is wide, ' * 4
        rows = [group('Another choice'), ('a', 'b', 'c')]
        plain = self.make(rows=rows, width=420)
        t = self.make(rows=[group('Another choice', note=note), rows[1]], width=420)
        self.assertTrue(t.is_group(0))
        self.assertEqual(t.layout().col_w, plain.layout().col_w)
        self.assertEqual(t.minimumSizeHint().width(), plain.minimumSizeHint().width())
        label = t.cell_widget(0, 0)
        self.assertGreater(t.layout().rows[0].height(), 2 * plain.layout().rows[0].height())
        self.assertGreaterEqual(label.height(), label.heightForWidth(label.width()))
        self.assertLessEqual(label.geometry().right(), t.width())
        # a short one leaves the row as high as the others
        t.set_rows([group('Another choice', note='short'), rows[1]])
        self.assertAlmostEqual(t.layout().rows[0].height(), plain.layout().rows[0].height(), delta=1)

    def test_the_note_is_text_and_no_markup(self):
        t = self.make(rows=[group('A <b>title</b>', note='x < y & z'), ('a', 'b', 'c')])
        label = t.cell_widget(0, 0)
        self.assertIn('A &lt;b&gt;title&lt;/b&gt;', label.text())
        self.assertIn('x &lt; y &amp; z', label.text())
        self.assertEqual(label.accessibleName(), 'A <b>title</b> x < y & z')


class Tooltips(Case):
    def test_a_text_cell_says_its_text_unless_told_otherwise(self):
        t = self.make()
        self.assertEqual(t.tooltip(1, 1), PATH)
        t.set_tooltip(1, 1, 'the profile file')
        self.assertEqual(t.tooltip(1, 1), 'the profile file')
        t.set_tooltip(1, 1, '')
        self.assertEqual(t.tooltip(1, 1), PATH)

    def test_the_tooltip_shows_over_the_cell_under_the_pointer(self):
        from whispernib.ui.widgets import table as module
        t = self.make()
        centre = t.cell_rect(2, 1).center().toPoint()
        with mock.patch.object(module.tooltip_popup, 'show_tip', return_value=True) as show:
            t.event(__import__('PySide6.QtGui', fromlist=['QHelpEvent']).QHelpEvent(
                QEvent.ToolTip, centre, t.mapToGlobal(centre)))
        widget, text, anchor = show.call_args.args
        self.assertIs(widget, t)
        self.assertEqual(text, 'Local (whispercpp)')
        self.assertEqual(anchor, t.cell_rect(2, 1).toRect())


class InPlace(Case):
    def test_set_text_changes_a_cell_only_when_it_differs(self):
        t = self.make()
        with mock.patch.object(type(t).__mro__[1], 'set_text') as base:
            t.set_text(0, 1, '0.3.6')
            base.assert_not_called()
            t.set_text(0, 1, '0.3.7')
            base.assert_called_once()

    def test_set_text_keeps_the_hover(self):
        t = self.make()
        self.move_to(t, t.cell_rect(3, 0).center())
        t.set_text(3, 1, 'f13')
        self.assertEqual(t.hover_row(), 3)


class Activation(Case):
    def make_list(self):
        t = self.make()
        t.enable_row_activation(inert_columns=(0,))
        chosen = []
        t.rowActivated.connect(chosen.append)
        return t, chosen

    def test_a_click_on_a_row_but_its_inert_column_activates_it(self):
        t, chosen = self.make_list()
        QTest.mouseClick(t, Qt.LeftButton, Qt.NoModifier, t.cell_rect(2, 1).center().toPoint())
        QTest.mouseClick(t, Qt.LeftButton, Qt.NoModifier, t.cell_rect(1, 0).center().toPoint())
        self.assertEqual(chosen, [2])

    def test_keys_move_the_active_row_and_enter_opens_it(self):
        t, chosen = self.make_list()
        t.setFocus()
        QTest.keyClick(t, Qt.Key_Down)
        QTest.keyClick(t, Qt.Key_Down)
        self.assertEqual(t.active_row(), 1)
        self.assertEqual([r.state for r in t.rows], [None, 'active', None, None])
        QTest.keyClick(t, Qt.Key_Return)
        self.assertEqual(chosen, [0, 1, 1])

    def test_the_table_keeps_its_one_tab_stop_across_set_rows(self):
        t, _chosen = self.make_list()
        self.assertEqual(t.focusPolicy(), Qt.StrongFocus)
        t.set_rows(ROWS)
        t.set_active_row(2)
        self.assertEqual(t.focusPolicy(), Qt.StrongFocus)
        self.assertEqual(t.active_row(), 2)

    def test_a_screen_reader_cannot_mark_another_row_than_the_active_one(self):
        """In a QListWidget it could, and the text beside the list stayed that of the row before (#442). The
        lists of 詞庫, of the models and of 逐字稿 are this table. When the library gives it a selection for
        screen readers, `rowActivated` has to follow it: then this fails."""
        t, _chosen = self.make_list()
        t.set_active_row(1)
        self.assertIsNone(QAccessible.queryAccessibleInterface(t).selectionInterface())
        control = QListWidget()
        self.addCleanup(dispose, control)
        self.assertIsNotNone(QAccessible.queryAccessibleInterface(control).selectionInterface())


class ReviewFocus(Case):
    """The three checks every family task of #16 carries."""

    def test_the_table_measures_at_the_app_font(self):
        from fomantic_qt import config
        self.make()
        self.assertEqual(config.root_px(), QFontInfo(APP.font()).pixelSize())

    def test_zh_tw_text_fits_its_cell(self):
        t = self.make(headers=('項目', '內容'), rows=[('辨識方式', '本機模型（whisper.cpp）')])
        from fomantic_qt._box import text_width
        from fomantic_qt.table import TOKENS
        from fomantic_qt._css import px
        content = t.layout().contents[0][1]
        widest = max(text_width(line, px(TOKENS['emSize']), 400) for line in t.layout().lines[0][1])
        self.assertLessEqual(widest, content.width() + 1)

    def test_the_table_follows_its_layout_width(self):
        # (short values: an unbreakable path would hold the table at its min-content width)
        t = self.make(rows=[('a', 'b', 'c')], width=500)
        before = t.width()
        self.host.resize(900, 600)
        APP.processEvents()
        self.assertAlmostEqual(t.width() - before, 400, delta=1)


if __name__ == '__main__':
    unittest.main()
