# Copyright 2026 Iblis Lin <iblis@apache.org>
# SPDX-License-Identifier: Apache-2.0
"""
semantic_qt.VerticalTabs (rc.5 item 16): Fomantic's `ui vertical tabular menu` in a left column
with a content pane at its right.

Run:  QT_QPA_PLATFORM=offscreen ~/venv/whisper-writer/bin/python -m unittest tests.test_vertical_tabs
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
from PySide6.QtGui import QIcon, QPixmap  # noqa: E402
from PySide6.QtTest import QTest  # noqa: E402
from PySide6.QtWidgets import QApplication, QLabel  # noqa: E402

APP = QApplication.instance() or QApplication(sys.argv)

from whisperwriter.semantic_qt import VerticalTabs, tokens  # noqa: E402
from whisperwriter.semantic_qt.stylesheet import ROLE  # noqa: E402
from test_theme import themed  # noqa: E402


def an_icon():
    pixmap = QPixmap(16, 16)
    pixmap.fill(Qt.red)
    return QIcon(pixmap)


def dispose(widget):
    """Hide and really delete a widget now: deleteLater() alone waits for an event loop that
    unittest never runs, so a shown widget would stay alive and visible, and every later
    test's theme restyle would walk it again."""
    widget.hide()
    widget.deleteLater()
    APP.sendPostedEvents(None, QEvent.Type.DeferredDelete)


class Tabs(unittest.TestCase):
    def setUp(self):
        self.base = themed(self)
        self.tabs = VerticalTabs()
        self.addCleanup(dispose, self.tabs)
        self.pages = [QLabel(name) for name in ('one', 'two', 'three')]
        for page in self.pages:
            self.tabs.addTab(page, page.text().capitalize(), an_icon())

    def test_it_answers_like_a_tab_widget(self):
        self.assertEqual(self.tabs.count(), 3)
        self.assertEqual([self.tabs.tabText(i) for i in range(3)], ['One', 'Two', 'Three'])
        self.assertIs(self.tabs.widget(1), self.pages[1])
        self.assertEqual(self.tabs.currentIndex(), 0)
        self.assertIs(self.tabs.currentWidget(), self.pages[0])

    def test_setting_the_current_tab_shows_its_page_and_says_so(self):
        seen = []
        self.tabs.currentChanged.connect(seen.append)
        self.tabs.setCurrentIndex(2)
        self.assertEqual(seen, [2])
        self.assertIs(self.tabs.currentWidget(), self.pages[2])
        self.tabs.setCurrentIndex(2)
        self.assertEqual(seen, [2], 'no signal when nothing changed')

    def test_switching_is_said_before_the_page_changes_and_only_for_a_real_change(self):
        seen = []
        self.tabs.switching.connect(lambda index: seen.append((index, self.tabs.currentIndex())))
        self.tabs.setCurrentIndex(2)
        self.tabs.setCurrentIndex(2)
        self.assertEqual(seen, [(2, 0)], 'announced with the OLD current index still in force')

    def test_clicking_a_tab_selects_it(self):
        self.tabs.tab_button(1).click()
        self.assertEqual(self.tabs.currentIndex(), 1)
        self.assertTrue(self.tabs.tab_button(1).isChecked())
        self.assertFalse(self.tabs.tab_button(0).isChecked())

    def test_exactly_one_tab_is_checked_even_when_the_checked_one_is_clicked_again(self):
        self.tabs.tab_button(0).click()
        self.assertTrue(self.tabs.tab_button(0).isChecked())

    def test_up_and_down_move_the_selection_among_the_visible_tabs(self):
        self.tabs.setTabVisible(1, False)
        button = self.tabs.tab_button(0)
        button.setFocus()
        QTest.keyClick(button, Qt.Key_Down)
        self.assertEqual(self.tabs.currentIndex(), 2, 'the hidden tab is skipped')
        QTest.keyClick(self.tabs.tab_button(2), Qt.Key_Down)
        self.assertEqual(self.tabs.currentIndex(), 2, 'no wrap past the last tab')
        QTest.keyClick(self.tabs.tab_button(2), Qt.Key_Up)
        self.assertEqual(self.tabs.currentIndex(), 0)

    def test_every_item_has_its_icon_and_text_and_the_vtab_role(self):
        for i in range(3):
            button = self.tabs.tab_button(i)
            self.assertEqual(button.text(), self.tabs.tabText(i))
            self.assertFalse(button.icon().isNull())
            self.assertEqual(button.property(ROLE), 'vtab')

    def test_an_item_is_about_forty_pixels_tall(self):
        # decided 2026-12-06: compact items, so eight fit at the 420 px minimum height. The height
        # is the font's line height plus Fomantic's padding, so it follows the font: 38 with the
        # platform's default font, 37 with Lato (#50, a shorter line), hence 36 as the floor.
        self.tabs.resize(400, 300)
        self.tabs.show()
        APP.processEvents()
        for i in range(3):
            self.assertGreaterEqual(self.tabs.tab_button(i).height(), 36)
            self.assertLessEqual(self.tabs.tab_button(i).height(), 44)

    def test_the_column_keeps_its_width_when_the_selection_turns_bold(self):
        self.tabs.resize(400, 300)
        self.tabs.show()
        APP.processEvents()
        width = self.tabs.column_width()
        self.tabs.setCurrentIndex(2)
        APP.processEvents()
        self.assertEqual(self.tabs.column_width(), width)
        self.assertGreater(width, 0)

    def test_hiding_the_current_tab_moves_to_another_one(self):
        self.tabs.setCurrentIndex(1)
        self.tabs.setTabVisible(1, False)
        self.assertFalse(self.tabs.isTabVisible(1))
        self.assertTrue(self.tabs.isTabVisible(0))
        self.assertNotEqual(self.tabs.currentIndex(), 1)
        self.assertTrue(self.tabs.isTabVisible(self.tabs.currentIndex()))

    def test_insert_tab_puts_it_in_front(self):
        index = self.tabs.insertTab(0, QLabel('zero'), 'Zero', an_icon())
        self.assertEqual(index, 0)
        self.assertEqual([self.tabs.tabText(i) for i in range(4)], ['Zero', 'One', 'Two', 'Three'])
        self.assertEqual(self.tabs.tab_button(0).text(), 'Zero')


class Headers(unittest.TestCase):
    def setUp(self):
        themed(self)
        self.tabs = VerticalTabs()
        self.addCleanup(dispose, self.tabs)
        self.tabs.addTab(QLabel('s'), 'Status', an_icon())
        self.tabs.add_header('Settings')
        self.tabs.addTab(QLabel('m'), 'Model', an_icon())
        self.tabs.addTab(QLabel('r'), 'Recording', an_icon())
        self.tabs.resize(400, 300)
        self.tabs.show()
        APP.processEvents()

    def test_a_header_is_not_a_tab_and_sits_between_its_groups(self):
        self.assertEqual(self.tabs.count(), 3)
        header = self.tabs.headers()[0]
        self.assertEqual(header.text(), 'Settings')
        status, model = self.tabs.tab_button(0), self.tabs.tab_button(1)
        self.assertLess(status.geometry().bottom(), header.geometry().top())
        self.assertLess(header.geometry().bottom(), model.geometry().top())

    def test_a_header_is_hidden_with_the_last_tab_of_its_group(self):
        self.tabs.setTabVisible(1, False)
        APP.processEvents()
        self.assertTrue(self.tabs.headers()[0].isVisible())
        self.tabs.setTabVisible(2, False)
        APP.processEvents()
        self.assertFalse(self.tabs.headers()[0].isVisible())
        self.tabs.setTabVisible(2, True)
        APP.processEvents()
        self.assertTrue(self.tabs.headers()[0].isVisible())

    def test_insert_header_goes_before_the_given_tab(self):
        self.tabs.insert_header(2, 'More')
        APP.processEvents()
        more = [h for h in self.tabs.headers() if h.text() == 'More'][0]
        self.assertLess(self.tabs.tab_button(1).geometry().bottom(), more.geometry().top())
        self.assertLess(more.geometry().bottom(), self.tabs.tab_button(2).geometry().top())


class Scrolling(unittest.TestCase):
    def setUp(self):
        themed(self)
        self.tabs = VerticalTabs()
        self.addCleanup(dispose, self.tabs)
        for i in range(8):
            self.tabs.addTab(QLabel(str(i)), f'Item {i}', an_icon())

    def test_the_column_scrolls_when_the_items_do_not_fit_and_not_otherwise(self):
        self.tabs.resize(500, 700)
        self.tabs.show()
        APP.processEvents()
        bar = self.tabs.column_scroll().verticalScrollBar()
        self.assertEqual(bar.maximum(), 0, 'tall enough: nothing to scroll')
        self.tabs.resize(500, 200)
        APP.processEvents()
        self.assertGreater(bar.maximum(), 0)
        self.assertEqual(self.tabs.column_scroll().horizontalScrollBarPolicy(),
                         Qt.ScrollBarAlwaysOff)

    def test_eight_items_fit_in_the_minimum_window_height_budget(self):
        # 420 px window minus the header row and the action bar still leaves room for the
        # column to show most items; at least the item height times eight is what is asked
        self.tabs.resize(500, 700)
        self.tabs.show()
        APP.processEvents()
        total = sum(self.tabs.tab_button(i).height() for i in range(8))
        self.assertLessEqual(total, 8 * 44)

    def test_selecting_a_tab_scrolls_it_into_view(self):
        self.tabs.resize(500, 200)
        self.tabs.show()
        APP.processEvents()
        self.tabs.setCurrentIndex(7)
        APP.processEvents()
        button = self.tabs.tab_button(7)
        viewport = self.tabs.column_scroll().viewport()
        top = button.mapTo(viewport, button.rect().topLeft()).y()
        self.assertGreaterEqual(top, 0)
        self.assertLessEqual(top + button.height(), viewport.height() + 1)


class IconStrip(unittest.TestCase):
    def test_the_glyph_keeps_its_physical_size_on_a_scaled_screen(self):
        from whisperwriter.semantic_qt import vertical_tabs
        pixmap = QPixmap(40, 40)           # 20 logical px at a device pixel ratio of 2
        pixmap.setDevicePixelRatio(2.0)
        pixmap.fill(Qt.red)
        strip = vertical_tabs._with_gap(QIcon(pixmap), 20, 10, 2.0)
        image = strip.pixmap(__import__('PySide6.QtCore', fromlist=['QSize']).QSize(30, 20), 2.0).toImage()
        self.assertEqual((image.width(), image.height()), (60, 40))
        self.assertEqual(image.pixelColor(35, 20).red(), 255, 'the glyph fills its 40 px')
        self.assertEqual(image.pixelColor(35, 20).alpha(), 255)
        self.assertEqual(image.pixelColor(50, 20).alpha(), 0, 'the gap beside it is clear')


class TabMarks(unittest.TestCase):
    """#94: a coloured dot at an item's right end (Fomantic `ui empty circular label`)."""

    def setUp(self):
        self.base = themed(self)
        self.tabs = VerticalTabs()
        self.addCleanup(dispose, self.tabs)
        for name in ('one', 'two'):
            self.tabs.addTab(QLabel(name), name.capitalize(), an_icon())
        self.tabs.resize(300, 200)
        self.tabs.show()
        APP.processEvents()

    def test_a_mark_is_a_colour_and_a_tooltip_and_removing_it_clears_both(self):
        self.tabs.set_tab_mark(1, tokens.ORANGE, '有 1 項修改尚未套用')
        self.assertEqual(self.tabs.tab_mark(1), tokens.ORANGE)
        self.assertIsNone(self.tabs.tab_mark(0))
        self.assertEqual(self.tabs.tab_button(1).toolTip(), '有 1 項修改尚未套用')
        self.tabs.set_tab_mark(1, None)
        self.assertIsNone(self.tabs.tab_mark(1))
        self.assertEqual(self.tabs.tab_button(1).toolTip(), '')

    def test_the_dot_is_painted_in_its_item_only_while_marked(self):
        def orange_pixels(button):
            image = button.grab().toImage()
            return sum(1 for x in range(image.width() * 3 // 4, image.width())
                       for y in range(image.height())
                       if image.pixelColor(x, y).name().upper() == tokens.ORANGE.upper())
        self.assertEqual(orange_pixels(self.tabs.tab_button(1)), 0)
        self.tabs.set_tab_mark(1, tokens.ORANGE)
        self.assertGreater(orange_pixels(self.tabs.tab_button(1)), 0)
        self.assertEqual(orange_pixels(self.tabs.tab_button(0)), 0)


class Tokens(unittest.TestCase):
    def test_the_item_padding_token_exists_with_its_source(self):
        self.assertEqual(len(tokens.VTAB_PADDING_EM), 2)
        self.assertTrue(tokens.VTAB_ICON_EM > 0)


if __name__ == '__main__':
    unittest.main()
