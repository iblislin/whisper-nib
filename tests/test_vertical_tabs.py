# Copyright 2026 Iblis Lin <iblis@apache.org>
# SPDX-License-Identifier: Apache-2.0
"""
ui.widgets.vertical_tabs.VerticalTabs (rc.5 item 16; moved in #16 F7): Fomantic's `ui vertical tabular menu` in a left column
with a content pane at its right.

Run:  QT_QPA_PLATFORM=offscreen ~/venv/whisper-nib-314/bin/python -m unittest tests.test_vertical_tabs
"""
import os
import sys
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import sandboxed  # noqa: E402,F401
import os
import subprocess
import sys
import unittest
from unittest import mock

REPO = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(REPO, 'src'))
sys.path.insert(0, os.path.join(REPO, 'tests'))
os.environ.setdefault('QT_QPA_PLATFORM', 'offscreen')

from PySide6.QtCore import QEvent, QObject, QRect, Qt  # noqa: E402
from PySide6.QtGui import QIcon, QKeyEvent, QPainter, QPixmap  # noqa: E402
from PySide6.QtTest import QTest  # noqa: E402
from PySide6.QtWidgets import QApplication, QFrame, QLabel, QScrollArea, QVBoxLayout, QWidget  # noqa: E402

APP = QApplication.instance() or QApplication(sys.argv)

from whisperwriter.ui import tokens  # noqa: E402
from whisperwriter.ui.widgets.vertical_tabs import VerticalTabs
from whisperwriter.ui.stylesheet import ROLE  # noqa: E402
from whisperwriter.ui import motion  # noqa: E402
from easing_support import reference_bezier  # noqa: E402
from test_theme import themed  # noqa: E402
from wait_support import assert_within, wait_out_timers  # noqa: E402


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


class Widths(QObject):
    """The widths a widget was given."""

    def __init__(self, widget):
        super().__init__(widget)
        self.seen = []
        widget.installEventFilter(self)

    def eventFilter(self, _watched, event):     # noqa: N802
        if event.type() == QEvent.Type.Resize:
            self.seen.append(event.size().width())
        return False


class OpenedForTheFirstTime(unittest.TestCase):
    """#409: a page higher than the window was laid out without its scroll bar and then again with it."""

    def setUp(self):
        themed(self)
        self.tabs = VerticalTabs()
        self.addCleanup(dispose, self.tabs)
        self.tabs.addTab(QLabel('first'), 'First', an_icon())
        self.high, self.low = self.page(40), self.page(2)
        self.tabs.addTab(self.high, 'High', an_icon())
        self.tabs.addTab(self.low, 'Low', an_icon())
        self.tabs.resize(700, 400)
        self.tabs.show()
        APP.processEvents()

    @staticmethod
    def page(lines):
        area, body = QScrollArea(), QWidget()
        area.setWidgetResizable(True)
        area.setFrameShape(QFrame.Shape.NoFrame)
        layout = QVBoxLayout(body)
        for _ in range(lines):
            label = QLabel('a line of some words that wraps in a narrow window ' * 3)
            label.setWordWrap(True)
            layout.addWidget(label)
        area.setWidget(body)
        return area

    def opened(self, index):
        area = self.tabs.widget(index)
        # as with the settings pages, which are filled after setWidget(): the area knows no height yet
        area.verticalScrollBar().setRange(0, 0)
        APP.processEvents()
        widths = Widths(area.widget())
        self.tabs.setCurrentIndex(index)
        for _ in range(5):
            APP.processEvents()
        self.assertEqual(area.verticalScrollBarPolicy(), Qt.ScrollBarPolicy.ScrollBarAsNeeded)
        self.assertEqual(area.widget().width(), area.viewport().width())
        return area, widths.seen

    def test_a_high_page_is_laid_out_at_one_width(self):
        area, widths = self.opened(1)
        self.assertTrue(area.verticalScrollBar().isVisible())
        self.assertEqual(widths, [area.viewport().width()])

    def test_a_low_page_has_no_scroll_bar(self):
        area, widths = self.opened(2)
        self.assertFalse(area.verticalScrollBar().isVisible())
        self.assertEqual(widths, [area.width()])

    def test_the_bar_goes_when_the_window_has_room(self):
        area, _widths = self.opened(1)
        self.tabs.resize(1600, area.widget().height() + 200)
        for _ in range(5):
            APP.processEvents()
        self.assertFalse(area.verticalScrollBar().isVisible())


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
        from whisperwriter.ui.widgets import vertical_tabs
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


class TabMarkFade(unittest.TestCase):
    """A removed dot fades out over DURATION_FAST_MS instead of vanishing. The clock is the
    test's: the fade is paused and put at a time (as `Glide` does for the highlight)."""
    MS = tokens.DURATION_FAST_MS

    def setUp(self):
        self.base = themed(self)
        patcher = mock.patch.object(motion, 'motion_reduced', return_value=False)
        self.reduced = patcher.start()
        self.addCleanup(patcher.stop)
        self.tabs = VerticalTabs()
        self.addCleanup(dispose, self.tabs)
        for name in ('one', 'two'):
            self.tabs.addTab(QLabel(name), name.capitalize(), an_icon())
        self.tabs.resize(300, 200)
        self.tabs.show()
        APP.processEvents()
        self.button = self.tabs.tab_button(1)
        self.blank = self.button.grab().toImage()

    def strength(self):
        """How much opaque ink the dot adds in the item's right quarter: the largest alpha
        there beyond the unmarked item's (an unselected item paints no background, so the
        grab is clear around the dot and the dot's alpha is its opacity; 0 = no dot)."""
        image = self.button.grab().toImage()
        return max(max(0, image.pixelColor(x, y).alpha() - self.blank.pixelColor(x, y).alpha())
                   for x in range(image.width() * 3 // 4, image.width())
                   for y in range(image.height()))

    def at(self, ms):
        self.button._fade.pause()
        self.button._fade.setCurrentTime(ms)
        return self.button.fade_opacity()

    def mark_then_remove(self):
        self.tabs.set_tab_mark(1, tokens.ORANGE, 'x')
        full = self.strength()
        self.tabs.set_tab_mark(1, None)
        return full

    def test_the_dot_fades_along_the_curve_and_is_then_gone(self):
        full = self.mark_then_remove()
        self.assertGreater(full, 100, 'control: the dot is painted while marked')
        self.assertIsNone(self.tabs.tab_mark(1))
        self.assertEqual(self.button.fading_mark(), tokens.ORANGE)
        self.assertEqual(self.strength(), full, 'it starts at full opacity')
        seen = []
        for ms in (60, 150, 240):
            want = 1.0 - reference_bezier(*tokens.EASE_IN_OUT, ms / self.MS)
            self.assertAlmostEqual(self.at(ms), want, delta=0.02, msg=ms)
            seen.append(self.strength())
            self.assertTrue(0 < seen[-1] < full, (ms, seen[-1], full))
        self.assertGreater(seen[0], seen[1])
        self.assertGreater(seen[1], seen[2])
        self.at(self.MS)
        self.assertIsNone(self.button.fading_mark())
        self.assertEqual(self.strength(), 0)

    def test_it_really_runs_by_itself(self):
        self.mark_then_remove()
        self.assertEqual(self.button._fade.state(), self.button._fade.State.Running)
        assert_within(self, lambda: self.button.fading_mark() is None, 'the fade to end')
        self.assertEqual(self.strength(), 0)

    def test_the_tooltip_and_the_description_go_at_once(self):
        self.mark_then_remove()
        self.assertEqual(self.button.toolTip(), '')
        self.assertEqual(self.button.accessibleDescription(), '')
        self.assertIsNotNone(self.button.fading_mark(), 'control: the picture still lingers')

    def test_a_new_colour_during_the_fade_shows_at_once_in_full(self):
        full = self.mark_then_remove()
        self.at(150)
        self.assertLess(self.strength(), full)
        self.tabs.set_tab_mark(1, tokens.BLUE, 'y')
        self.assertEqual(self.tabs.tab_mark(1), tokens.BLUE)
        self.assertIsNone(self.button.fading_mark())
        self.assertNotEqual(self.button._fade.state(), self.button._fade.State.Running)
        self.assertGreaterEqual(self.strength(), full * 0.9)
        self.assertEqual(self.button.toolTip(), 'y')

    def test_a_change_between_two_colours_is_immediate(self):
        self.tabs.set_tab_mark(1, tokens.BLUE, 'x')
        self.tabs.set_tab_mark(1, tokens.ORANGE, 'y')
        self.assertEqual(self.tabs.tab_mark(1), tokens.ORANGE)
        self.assertIsNone(self.button.fading_mark())

    def test_with_less_motion_it_goes_at_once(self):
        self.reduced.return_value = True
        self.mark_then_remove()
        self.assertIsNone(self.button.fading_mark())
        self.assertEqual(self.strength(), 0)

    def test_removing_what_is_not_there_starts_nothing(self):
        self.tabs.set_tab_mark(1, None)
        self.assertIsNone(self.button.fading_mark())
        self.mark_then_remove()
        self.at(100)
        self.tabs.set_tab_mark(1, None)         # again, during the fade: it goes on, unchanged
        self.assertEqual(self.button.fading_mark(), tokens.ORANGE)

    def test_a_hidden_item_has_nothing_to_fade(self):
        self.tabs.set_tab_mark(1, tokens.ORANGE, 'x')
        self.tabs.setTabVisible(1, False)
        self.tabs.set_tab_mark(1, None)
        self.assertIsNone(self.button.fading_mark())


class LooksAsBefore(unittest.TestCase):
    """#147: at rest the column is, pixel for pixel, what the items painted by themselves."""

    def test_the_rest_is_identical_at_every_scale(self):
        script = os.path.join(REPO, 'tests', 'fixtures', 'vtab_rest_probe.py')
        for scale in ('1.0', '1.25', '1.5', '2.0'):
            with self.subTest(scale=scale):
                env = dict(os.environ, QT_SCALE_FACTOR=scale, QT_QPA_PLATFORM='offscreen')
                done = subprocess.run([sys.executable, script], env=env, capture_output=True,
                                      text=True, timeout=240)
                self.assertEqual(done.returncode, 0, done.stderr)
                self.assertEqual(done.stdout.strip().splitlines()[-1],
                                 'compared 10 pictures, 0 differ, 10 distinct')


class Glide(unittest.TestCase):
    """#147: the highlight glides to the chosen item; the page changes at once. The clock is the
    test's: the glide is paused and put at a time."""
    MS = tokens.VTAB_GLIDE_MS

    def setUp(self):
        themed(self)
        patcher = mock.patch.object(motion, 'motion_reduced', return_value=False)
        self.reduced = patcher.start()
        self.addCleanup(patcher.stop)
        self.tabs = VerticalTabs()
        self.addCleanup(dispose, self.tabs)
        for name in ('One', 'Two', 'Three'):
            self.tabs.addTab(QLabel(name), name, an_icon())
        self.tabs.add_header('Settings')
        for name in ('Four', 'Five'):
            self.tabs.addTab(QLabel(name), name, an_icon())
        self.tabs.resize(400, 400)
        self.tabs.show()
        APP.processEvents()
        self.highlight = self.tabs._highlight

    def top(self):
        return self.highlight.span()[0]

    def y(self, index):
        return self.tabs.tab_button(index).y()

    def at(self, ms):
        self.highlight.glide.animation.pause()
        self.highlight.glide.animation.setCurrentTime(ms)
        return self.top()

    def column(self):
        """The column as it is on the screen, without the pane."""
        return self.tabs.grab(self.tabs.column_scroll().geometry()).toImage()

    def test_the_page_changes_at_once_and_the_highlight_follows_the_curve(self):
        seen = []
        self.tabs.currentChanged.connect(seen.append)
        start = self.y(0)
        self.tabs.tab_button(4).click()
        self.assertEqual((seen, self.tabs.currentIndex()), ([4], 4))
        self.assertTrue(self.tabs.currentWidget().isVisible())
        self.assertTrue(self.tabs.tab_button(4).isChecked())
        self.assertEqual(self.top(), start)
        for ms in (40, 100, 150, 220, 290):
            want = start + (self.y(4) - start) * reference_bezier(*tokens.EASE_IN_OUT, ms / self.MS)
            self.assertAlmostEqual(self.at(ms), want, delta=1.5, msg=ms)
        self.assertEqual(self.at(self.MS), self.y(4))
        self.assertFalse(self.highlight.glide.is_running())

    def test_it_really_runs_by_itself(self):
        self.tabs.tab_button(4).click()
        self.assertTrue(self.highlight.glide.is_running())
        assert_within(self, lambda: not self.highlight.glide.is_running(), 'the glide to end')
        self.assertEqual(self.top(), self.y(4))

    def test_a_click_on_the_way_turns_it_round_from_where_it_is(self):
        self.tabs.tab_button(4).click()
        here = self.at(150)
        self.assertGreater(here, self.y(1))
        self.tabs.tab_button(0).click()
        self.assertEqual(self.tabs.currentIndex(), 0)
        self.assertAlmostEqual(self.at(0), here, delta=1)
        self.assertGreater(self.at(10), here, 'it has speed: it bends, it does not stop dead')
        self.assertLess(self.at(150), here)
        self.assertEqual(self.at(self.MS), self.y(0))

    def test_with_less_motion_it_is_there_at_once(self):
        self.reduced.return_value = True
        self.tabs.tab_button(4).click()
        self.assertFalse(self.highlight.glide.is_running())
        self.assertEqual(self.top(), self.y(4))

    def test_a_key_press_glides_and_a_key_held_down_jumps(self):
        button = self.tabs.tab_button(0)
        button.setFocus()
        QTest.keyClick(button, Qt.Key_Down)
        self.assertTrue(self.highlight.glide.is_running())
        held = QKeyEvent(QEvent.Type.KeyPress, Qt.Key_Down, Qt.NoModifier, '', True)
        APP.sendEvent(self.tabs.tab_button(1), held)
        self.assertEqual(self.tabs.currentIndex(), 2)
        self.assertFalse(self.highlight.glide.is_running())
        self.assertEqual(self.top(), self.y(2))

    def test_the_page_before_the_window_shows_is_not_glided_to(self):
        self.tabs.hide()
        self.tabs.setCurrentIndex(3)
        self.assertFalse(self.highlight.glide.is_running())

    def test_a_header_stays_readable_while_the_highlight_passes(self):      # #153
        header = self.tabs.headers()[0]
        ink = lambda image: [(x, y)    # noqa: E731
                             for x in range(header.header.x(), image.width() - 2)
                             for y in range(header.y() + 2, header.y() + header.height() - 2)
                             if image.pixelColor(x, y).lightness() < 100]
        at_rest = ink(self.column())
        self.assertGreater(len(at_rest), 20, 'control: its text shows at rest')
        for goal in (4, 0):             # down past it, and up again
            self.tabs.setCurrentIndex(goal)
            covered = 0
            for ms in range(0, self.MS, 5):
                top, bottom = self.at(ms), self.highlight.span()[1]
                covered += top <= header.y() + 3 and bottom >= header.y() + header.height() - 6
                missing = len(set(at_rest) - set(ink(self.column())))
                self.assertLess(missing, len(at_rest) * 0.1, (goal, ms))
            self.assertGreater(covered, 0, 'control: the highlight was under the whole header')
            self.highlight.glide.stop()

    def test_an_item_gets_bold_as_far_as_it_is_covered_and_its_text_stays_put(self):
        button = self.tabs.tab_button(1)

        def ink():
            """(left edge, amount) of the dark pixels of item 1's text, right of its icon."""
            image = self.column()
            x0 = tokens.px(tokens.VTAB_PADDING_EM[1], 17) + button.iconSize().width()
            columns = {x: sum(255 - image.pixelColor(x, y).lightness()
                              for y in range(button.y() + 8, button.y() + button.height() - 8)
                              if image.pixelColor(x, y).lightness() < 160)
                       for x in range(x0, image.width() - 4)}
            return min(x for x, amount in columns.items() if amount), sum(columns.values())
        plain = ink()
        self.tabs.setCurrentIndex(1)
        self.at(110)
        share = self.highlight.span()[1] - button.y()
        self.assertTrue(0.1 * button.height() < share < 0.9 * button.height(), share)
        middle = ink()
        self.at(self.MS)
        bold = ink()
        self.assertGreater(bold[1], plain[1] * 1.1)
        self.assertTrue(plain[1] < middle[1] < bold[1], (plain, middle, bold))
        self.assertLessEqual(max(abs(middle[0] - plain[0]), abs(bold[0] - plain[0])), 1)

    def test_every_frame_on_the_screen_is_whole(self):
        """Only what moved is repainted; what is left on the screen equals a fresh painting."""
        self.tabs.set_tab_mark(1, tokens.ORANGE, 'x')
        self.tabs.setCurrentIndex(4)
        screen = QPixmap(self.tabs.size())
        regions = []

        class Seen(QObject):
            def eventFilter(self, obj, event):
                if event.type() == QEvent.Type.Paint:
                    regions.append(event.region().boundingRect())
                return False
        seen = Seen()
        self.highlight.installEventFilter(seen)
        APP.processEvents()
        before = self.column()
        screen = before.copy()
        for ms in (60, 130, 200, 260, self.MS):
            regions.clear()
            self.at(ms)
            assert_within(self, lambda: regions, 'the frame to be painted')
            painted = [QRect(r) for r in regions]
            now = self.column()
            painter = QPainter(screen)
            for rect in painted:
                painter.drawImage(rect, now, rect)
            painter.end()
            self.assertEqual(screen, now, f'at {ms} ms something outside {painted} had changed')

    def test_a_resize_an_inserted_and_a_hidden_item_keep_it_on_its_item(self):
        self.tabs.setCurrentIndex(3)
        self.at(self.MS)
        for change in (lambda: self.tabs.resize(500, 250),
                       lambda: self.tabs.insertTab(1, QLabel('new'), 'New', an_icon()),
                       lambda: self.tabs.setTabVisible(0, False),
                       lambda: self.tabs.setTabText(self.tabs.currentIndex(), 'A much longer text')):
            change()
            APP.processEvents()
            current = self.tabs.tab_button(self.tabs.currentIndex())
            self.assertEqual(self.highlight.span(),
                             (current.y(), current.y() + current.height()))
            self.assertEqual(self.highlight.size(), self.tabs.column_scroll().widget().size())
        self.assertEqual(current.text(), 'A much longer text')

    def test_an_item_hidden_on_the_way_moves_the_end_with_its_item(self):
        self.tabs.setCurrentIndex(4)
        self.at(150)
        end = self.y(4)
        self.tabs.setTabVisible(1, False)
        APP.processEvents()
        self.assertLess(self.y(4), end)
        self.assertEqual(self.at(self.MS), self.y(4))

    def test_hiding_the_current_item_glides_to_the_one_shown_next(self):
        self.tabs.setCurrentIndex(4)
        self.at(self.MS)
        self.tabs.setTabVisible(4, False)
        self.assertEqual(self.tabs.currentIndex(), 3)
        self.assertEqual(self.at(self.MS), self.y(3))

    def test_the_column_deleted_on_the_way(self):
        tabs = VerticalTabs()
        for name in ('One', 'Two'):
            tabs.addTab(QLabel(name), name, an_icon())
        tabs.show()
        tabs.setCurrentIndex(1)
        self.assertTrue(tabs._highlight.glide.is_running())
        gone = []
        tabs._highlight.destroyed.connect(lambda: gone.append(True))
        dispose(tabs)
        self.assertEqual(gone, [True])
        wait_out_timers(self, self.MS, 'the frames that will not come')

    def test_a_click_takes_the_scrolled_column_along(self):
        self.tabs.resize(400, 130)
        APP.processEvents()
        bar = self.tabs.column_scroll().verticalScrollBar()
        self.assertEqual(bar.value(), 0)
        self.assertGreater(self.y(3) + self.tabs.tab_button(3).height(), 130)
        self.tabs.tab_button(3).click()
        scroll = self.tabs.column_scroll().findChild(motion.ScrollGlide)
        self.assertTrue(scroll.is_running())
        self.assertEqual(bar.value(), 0, 'no jump')
        assert_within(self, lambda: not scroll.is_running(), 'the column to arrive')
        self.assertEqual(bar.value(), self.y(3) + self.tabs.tab_button(3).height()
                         - self.tabs.column_scroll().viewport().height())


class Tokens(unittest.TestCase):
    def test_the_item_padding_token_exists_with_its_source(self):
        self.assertEqual(len(tokens.VTAB_PADDING_EM), 2)
        self.assertTrue(tokens.VTAB_ICON_EM > 0)


if __name__ == '__main__':
    unittest.main()
