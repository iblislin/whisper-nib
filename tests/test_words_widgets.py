# Copyright 2026 Iblis Lin <iblis@apache.org>
# SPDX-License-Identifier: Apache-2.0
"""
#224: the widgets made for the 「詞庫」 page that any page may use: tooltips of column titles (a Table and an
item view's header), the tabs of a page (TabMenu), the usage bar (UsageBar), and other columns in a
Table (`set_headers`).

Run: QT_QPA_PLATFORM=offscreen python -m unittest tests.test_words_widgets
"""
import os
import sys
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import sandboxed  # noqa: E402,F401
import unittest

REPO = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(REPO, 'src'))
sys.path.insert(0, os.path.join(REPO, 'tests'))
from theme_support import apply_theme_fresh  # noqa: E402
from wait_support import assert_within  # noqa: E402
os.environ.setdefault('QT_QPA_PLATFORM', 'offscreen')

from PySide6.QtCore import QPoint, Qt  # noqa: E402
from PySide6.QtGui import QHelpEvent  # noqa: E402
from PySide6.QtTest import QTest  # noqa: E402
from PySide6.QtWidgets import QApplication, QVBoxLayout, QWidget  # noqa: E402

APP = QApplication.instance() or QApplication(sys.argv)

from fomantic_qt.contrib.centered_progress import WHITE  # noqa: E402
from whispernib.ui.widgets import tooltip_popup, usage_bar  # noqa: E402
from whispernib.ui.widgets.list_editor import Column, ListEditor  # noqa: E402
from whispernib.ui.widgets.tab_menu import TabMenu  # noqa: E402
from whispernib.ui.widgets.table import Table, group  # noqa: E402
from whispernib.ui.widgets.usage_bar import UsageBar  # noqa: E402


def setUpModule():
    apply_theme_fresh(APP, unittest.addModuleCleanup)


class Case(unittest.TestCase):
    def shown(self, widget):
        window = QWidget()
        QVBoxLayout(window).addWidget(widget)
        window.resize(700, 400)
        window.show()
        self.addCleanup(window.deleteLater)
        self.addCleanup(window.hide)
        APP.processEvents()
        return widget

    def tip_at(self, widget, pos):
        """The text of the popup that a resting pointer at `pos` of `widget` gives, or None."""
        tooltip_popup.controller(APP).hide(now=True)
        QApplication.sendEvent(widget, QHelpEvent(QHelpEvent.ToolTip, pos, widget.mapToGlobal(pos)))
        controller = tooltip_popup.controller(APP)
        return controller._text if controller.popup() is not None else None


class ColumnTitles(Case):
    def test_a_tables_title_has_a_tooltip_of_its_own(self):
        table = self.shown(Table(['One', 'Two']))
        table.set_rows([('a', 'b')])
        table.set_header_tooltip(1, 'what two means')
        APP.processEvents()

        def over(column):
            return self.tip_at(table, table.header_rect(column).center().toPoint())
        self.assertEqual(over(1), 'what two means')
        self.assertIsNone(over(0))
        self.assertEqual(self.tip_at(table, table.cell_rect(0, 1).center().toPoint()), 'b')
        table.set_rows([('c', 'd')])
        self.assertEqual(over(1), 'what two means')         # kept, unlike a cell's
        table.set_header_tooltip(1, '')
        self.assertIsNone(over(1))

    def test_a_list_editors_title_too_and_its_input(self):
        editor = self.shown(ListEditor(columns=[Column('One', tip='what one means'), Column('Two')]))
        header = editor.view.header()

        def over(section):
            x = header.sectionViewportPosition(section) + header.sectionSize(section) // 2
            return self.tip_at(header.viewport(), QPoint(x, header.height() // 2))
        self.assertEqual(over(0), 'what one means')
        self.assertIsNone(over(1))
        self.assertEqual(editor.add_inputs[0][1].toolTip(), 'what one means')

    def test_a_narrow_editor_that_fills_the_page_gives_its_inputs_the_room(self):
        editor = self.shown(ListEditor(columns=[Column('Wrong', placeholder='Wrong (e.g. Darker)')],
                                       fill=True))
        for em, seen, text in ((60, True, 'Wrong (e.g. Darker)'), (30, False, 'Wrong'),
                               (60, True, 'Wrong (e.g. Darker)')):
            editor.window().resize(em * editor.base_px(), 400)
            assert_within(self, lambda: editor.count_label.isVisible() == seen, f'{em} em is laid out')
            self.assertEqual(editor.add_inputs[0][1].placeholderText(), text)

    def test_other_columns(self):
        table = self.shown(Table(['One', 'Two', 'Three'], collapsing=(0, 2)))
        table.set_rows([('a', 'b', 'c')])
        table.set_header_tooltip(1, 'what two means')
        table.set_headers(['One', 'Two'], (0,), rows=[group('words'), ('a', 'b')])
        self.assertEqual((table.column_count(), table.row_count()), (2, 2))
        self.assertTrue(table.is_group(0))
        APP.processEvents()
        self.assertEqual(self.tip_at(table, table.header_rect(1).center().toPoint()), 'what two means')
        self.assertEqual(table.cell(1, 1), 'b')


class Tabs(Case):
    def test_the_keyboard_and_the_mouse_choose(self):
        menu = self.shown(TabMenu(['Words', 'Rules', 'More']))
        heard = []
        menu.activeChanged.connect(heard.append)
        self.assertEqual(menu.active_index(), 0)
        self.assertTrue(menu.focusPolicy() & Qt.TabFocus)
        for key in (Qt.Key_Left, Qt.Key_Right, Qt.Key_End, Qt.Key_Right, Qt.Key_Home):
            QTest.keyClick(menu, key)
        self.assertEqual(heard, [1, 2, 0])          # nothing before the first or after the last
        for _twice in range(2):                     # the tab in front says nothing again
            QTest.mouseClick(menu, Qt.LeftButton, pos=menu.item_rect(1).center().toPoint())
        self.assertEqual((menu.active_index(), heard), (1, [1, 2, 0, 1]))
        self.assertEqual(menu.accessibleName(), 'Rules, tab 2 of 3')
        QTest.keyClick(menu, Qt.Key_Left)
        self.assertEqual(menu.active_index(), 0)

    def test_the_focus_can_be_seen(self):
        menu = self.shown(TabMenu(['Words', 'Rules']))
        menu.clearFocus()
        APP.processEvents()
        without = menu.grab().toImage()
        menu.activateWindow()
        menu.setFocus(Qt.TabFocusReason)
        APP.processEvents()
        self.assertTrue(menu.hasFocus())
        self.assertNotEqual(menu.grab().toImage(), without)


class Usage(Case):
    def test_the_colours_by_share(self):
        self.assertEqual([usage_bar.usage_colour(p) for p in (0, 75, 75.1, 89.9, 90, 100)],
                         ['primary', 'primary', 'orange', 'orange', 'red', 'red'])

    def test_the_number_never_says_more_or_less_than_there_is(self):
        bar = self.shown(UsageBar())
        shown = []
        for used in (0, 1, 222, 223, 300):
            bar.set_usage(used, 223, f'{used} used')
            shown.append(bar.percent_text())
        self.assertEqual(shown, ['0%', '1%', '99%', '100%', '100%'])
        self.assertEqual((bar.line(), bar.accessibleName()), ('300 used', '300 used'))

    def test_the_number_is_white_on_blue_orange_and_red_and_dark_on_the_track(self):
        # fomantic-qt chooses the colour: white where it has a contrast of 2 or more on the bar
        bar = self.shown(UsageBar())
        for share, colour in ((60, 'primary'), (82, 'orange'), (95, 'red')):
            bar.set_usage(share, 100, '')
            self.assertEqual(usage_bar.usage_colour(share), colour)
            on_bar, on_track = bar.text_colours()
            self.assertEqual(on_bar.getRgb(), WHITE.getRgb(), share)
            self.assertEqual(on_track.getRgb(), bar.style_now().track.color.getRgb(), share)
            self.assertLess(on_track.lightness(), 128, share)
            self.assertIsNone(bar.sheen_values())


if __name__ == '__main__':
    unittest.main()
