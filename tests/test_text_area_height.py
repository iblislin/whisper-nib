# Copyright 2026 Iblis Lin <iblis@apache.org>
# SPDX-License-Identifier: Apache-2.0
"""
#431: a text box that fits its rows keeps its height when it hears of a font event that changes nothing,
and `rows` lines of Chinese fit it.

`TextArea._fit_rows` runs at construction, before the box has a parent, and again on each FontChange.
The same font gave 124 px when the box was made and 158 px after the event, because the frame width
the box reports goes from 1 to 18 once it is in the settings window. The tests walk the settings
window for every text box, so a text box added later is covered without a list written here.

Run:  QT_QPA_PLATFORM=offscreen ~/venv/whisper-nib-050/bin/python -m unittest discover -s tests -p test_text_area_height.py
"""
import os
import sys
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import sandboxed  # noqa: E402,F401
import unittest

REPO = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(REPO, 'src'))
sys.path.insert(0, os.path.join(REPO, 'tests'))
os.environ.setdefault('QT_QPA_PLATFORM', 'offscreen')

from PySide6.QtCore import QEvent  # noqa: E402
from PySide6.QtGui import QFont  # noqa: E402
from PySide6.QtWidgets import QApplication  # noqa: E402

APP = QApplication.instance() or QApplication(sys.argv)

from theme_support import apply_theme_fresh  # noqa: E402
from test_settings_conformance import ENVIRONMENTS, env_window  # noqa: E402
from whispernib.ui.widgets.text_area import SCROLL_SLACK_PX, TextArea  # noqa: E402

PROMPT = 'model_options.common.initial_prompt'
CHINESE = '這是一段用來看行高的提示文字'


def font_event(widget):
    """A FontChange sent to the widget, as a font that was set again would send it."""
    APP.sendEvent(widget, QEvent(QEvent.Type.FontChange))


def show_its_page(window, box):
    """Select the tab of the settings window that holds the box."""
    for index in range(window.tabs.count()):
        if window.tabs.widget(index).isAncestorOf(box):
            window.tabs.setCurrentIndex(index)
            return
    raise AssertionError(f'{box.objectName() or box!r} is on no page of the settings window')


def last_line_bottom(box):
    """The bottom of the last line of the text, in the box's viewport coordinates."""
    cursor = box.textCursor()
    cursor.setPosition(box.document().lastBlock().position())
    rect = box.cursorRect(cursor)
    return rect.top() + rect.height()


def first_line_top(box):
    """The top of the first line of the text, in the box's viewport coordinates."""
    cursor = box.textCursor()
    cursor.setPosition(box.document().firstBlock().position())
    return box.cursorRect(cursor).top()


def check_rows(testcase, window, box, label):
    """`rows` lines of Chinese: nothing to scroll, the last line whole, the document margin above the
    text and below it plus SCROLL_SLACK_PX; one pixel less scrolls; one line more scrolls."""
    rows = box._rows
    with testcase.subTest(label=label, box=box.objectName() or repr(box), rows=rows):
        window.show()
        APP.processEvents()
        show_its_page(window, box)
        APP.processEvents()
        box.setPlainText('\n'.join([CHINESE] * rows))
        APP.processEvents()
        testcase.assertEqual(box.verticalScrollBar().maximum(), 0)
        testcase.assertLessEqual(last_line_bottom(box), box.viewport().height())
        margin = round(box.document().documentMargin())
        # the margin of the document above the first line, and below the last one plus the slack
        testcase.assertEqual(box.viewport().height() - last_line_bottom(box), margin + SCROLL_SLACK_PX)
        testcase.assertEqual(first_line_top(box), margin)
        fitted = box.minimumHeight()
        box.setFixedHeight(fitted - 1)                  # the slack is the least that holds the rows
        APP.processEvents()
        testcase.assertGreater(box.verticalScrollBar().maximum(), 0)
        box._fit_rows()
        APP.processEvents()
        testcase.assertEqual(box.minimumHeight(), fitted)
        testcase.assertEqual(box.verticalScrollBar().maximum(), 0)
        box.setPlainText('\n'.join([CHINESE] * (rows + 1)))     # control: one line more does scroll
        APP.processEvents()
        testcase.assertGreater(box.verticalScrollBar().maximum(), 0)
        window.hide()


class TextBoxesKeepTheirHeight(unittest.TestCase):
    def setUp(self):
        apply_theme_fresh(APP, self.addCleanup)
        self.window = env_window(self, ENVIRONMENTS['linux (nothing installed)'])
        self.boxes = self.window.findChildren(TextArea)     # walked, not listed by hand

    def test_the_walk_finds_the_text_boxes_and_the_prompt_box(self):     # control
        self.assertGreater(len(self.boxes), 0)
        self.assertIn(self.window.settings[PROMPT].widget, self.boxes)

    def test_a_font_event_keeps_the_height_while_hidden_and_while_shown(self):
        for box in self.boxes:
            with self.subTest(box=box.objectName() or repr(box)):
                built = box.minimumHeight()
                font_event(box)                                   # the page is hidden
                APP.processEvents()
                self.assertEqual(box.minimumHeight(), built)

                self.window.show()
                APP.processEvents()
                show_its_page(self.window, box)
                APP.processEvents()
                self.assertEqual(box.minimumHeight(), built)

                font_event(box)                                   # the page is shown
                APP.processEvents()
                self.assertEqual(box.minimumHeight(), built)
                self.window.hide()

    def test_a_real_font_change_changes_the_height_and_changing_back_gives_the_first(self):
        for box in self.boxes:
            with self.subTest(box=box.objectName() or repr(box)):
                built = box.minimumHeight()
                original = QFont(box.font())
                bigger = QFont(original)
                bigger.setPointSizeF(original.pointSizeF() + 3)
                box.setFont(bigger)
                APP.processEvents()
                self.assertNotEqual(box.minimumHeight(), built)  # a real change of the font counts
                box.setFont(original)
                APP.processEvents()
                self.assertEqual(box.minimumHeight(), built)


class TheRowsFitTheBox(unittest.TestCase):
    """Every text box of the settings window, at the theme's font, at its own rows (#431)."""

    def setUp(self):
        apply_theme_fresh(APP, self.addCleanup)
        self.window = env_window(self, ENVIRONMENTS['linux (nothing installed)'])
        self.boxes = self.window.findChildren(TextArea)     # walked, not listed by hand
        self.assertIn(self.window.settings[PROMPT].widget, self.boxes)     # control

    def test_chinese_rows_fit_and_one_more_row_scrolls(self):
        for box in self.boxes:
            check_rows(self, self.window, box, 'the font of the theme')


class TheRowsFitAtAnotherFontOfTheBox(unittest.TestCase):
    """The same with the box's own font one point larger, and at scale 1.25 and 1.5 as
    test_activity_heatmap sets it (the box's font pixel size times the scale). Only the box's font
    changes: the stylesheet keeps the theme's padding. (apply_theme sets the application's point
    size to BASE_FONT_PT, so an application-wide size is not a way to test this.)"""

    def setUp(self):
        apply_theme_fresh(APP, self.addCleanup)
        self.window = env_window(self, ENVIRONMENTS['linux (nothing installed)'])
        self.boxes = self.window.findChildren(TextArea)

    def each_box_at(self, label, change):
        for box in self.boxes:
            original = QFont(box.font())
            font = QFont(original)
            change(font, box.fontInfo().pixelSize())      # the base is the box's own, before the change
            box.setFont(font)
            APP.processEvents()
            check_rows(self, self.window, box, label)
            box.setFont(original)                         # the next box starts from its own font
            APP.processEvents()

    def test_one_point_larger(self):
        def bigger(font, base_px):
            font.setPointSizeF(font.pointSizeF() + 1)
        self.each_box_at('one point larger', bigger)

    def test_scale_1_25(self):
        self.each_box_at('scale 1.25', lambda font, base_px: font.setPixelSize(round(base_px * 1.25)))

    def test_scale_1_5(self):
        self.each_box_at('scale 1.5', lambda font, base_px: font.setPixelSize(round(base_px * 1.5)))


if __name__ == '__main__':
    unittest.main()
