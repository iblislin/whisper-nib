# Copyright 2026 Iblis Lin <iblis@apache.org>
# SPDX-License-Identifier: Apache-2.0
"""
#106: the rounded background blocks a text box paints under its text
(ui/widgets/diff_highlight.py). The geometry is tested through `diff_rects()`, the rectangles
the painter is given, taken from the text layout and checked against `cursorRect`; one test
looks at a pixel to prove the blocks are drawn under the text and are rounded.

Run: QT_QPA_PLATFORM=offscreen ~/venv/whisper-nib-314/bin/python tests/test_diff_highlight.py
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
os.environ.setdefault('QT_QPA_PLATFORM', 'offscreen')

from PySide6.QtGui import QColor, QTextCursor  # noqa: E402
from PySide6.QtWidgets import QApplication  # noqa: E402

APP = QApplication.instance() or QApplication(sys.argv)

from whispernib.ui.widgets.diff_highlight import DiffPlainTextEdit  # noqa: E402

RED = QColor('#FF0000')
TEXT = '今天天氣很好我要吃蘋果然後去公園玩'


def box(text=TEXT, width=400):
    edit = DiffPlainTextEdit()
    edit.setPlainText(text)
    edit.resize(width, 120)
    edit.show()
    for _ in range(3):
        APP.processEvents()
    return edit


def cursor_rect(edit, position):
    cursor = QTextCursor(edit.document())
    cursor.setPosition(position)
    return edit.cursorRect(cursor)


class Geometry(unittest.TestCase):
    def test_no_ranges_no_rects(self):
        self.assertEqual(box().diff_rects(), [])

    def test_a_range_on_one_line_is_one_rect_between_its_cursor_rects(self):
        edit = box()
        edit.set_diff([(2, 4)], RED)
        (rect,) = edit.diff_rects()
        self.assertAlmostEqual(rect.left(), cursor_rect(edit, 2).left(), delta=1)
        self.assertAlmostEqual(rect.right(), cursor_rect(edit, 4).left(), delta=1)
        self.assertAlmostEqual(rect.top(), cursor_rect(edit, 2).top(), delta=1)
        self.assertAlmostEqual(rect.height(), cursor_rect(edit, 2).height(), delta=1)

    def test_two_ranges_on_one_line_are_two_rects(self):
        edit = box()
        edit.set_diff([(1, 2), (5, 7)], RED)
        self.assertEqual(len(edit.diff_rects()), 2)

    def test_a_range_that_wraps_across_two_lines_is_two_rects(self):
        edit = box(width=130)
        first_line_end = edit.document().firstBlock().layout().lineAt(0).textLength()
        self.assertGreater(edit.document().firstBlock().layout().lineCount(), 1, 'the box wraps')
        start, end = first_line_end - 2, first_line_end + 2
        edit.set_diff([(start, end)], RED)
        upper, lower = edit.diff_rects()
        self.assertLess(upper.top(), lower.top())
        self.assertAlmostEqual(upper.left(), cursor_rect(edit, start).left(), delta=1)
        self.assertAlmostEqual(lower.right(), cursor_rect(edit, end).left(), delta=1)
        self.assertGreater(upper.right(), lower.right(), 'the upper part runs to the wrap')

    def test_a_mark_looks_only_at_its_own_lines(self):
        """#508: in a very long paragraph every mark looked at every line, at each repaint."""
        edit = box(TEXT * 300, width=400)
        lines = edit.document().firstBlock().layout().lineCount()
        self.assertGreater(lines, 100)
        marks = [(place, place + 30) for place in range(0, len(TEXT) * 300 - 30, 100)]
        edit.set_diff(marks, RED)
        looked = []
        sys.setprofile(lambda _frame, event, what: looked.append(1) if event == 'c_call' and getattr(
            what, '__name__', '') == 'lineAt' else None)
        try:
            rects = edit.diff_rects()
        finally:
            sys.setprofile(None)
        self.assertGreaterEqual(len(rects), len(marks))
        self.assertGreaterEqual(len(looked), len(rects), 'control: the calls are seen')
        self.assertLessEqual(len(looked), len(rects) + len(marks))

    def test_a_range_over_two_paragraphs_is_one_rect_per_paragraph(self):
        edit = box('今天\n天氣很好')
        edit.set_diff([(1, 5)], RED)
        upper, lower = edit.diff_rects()
        self.assertLess(upper.top(), lower.top())

    def test_a_range_past_the_text_is_clamped(self):
        edit = box('你好')
        edit.set_diff([(1, 50), (7, 9)], RED)
        (rect,) = edit.diff_rects()
        self.assertAlmostEqual(rect.right(), cursor_rect(edit, 2).left(), delta=1)

    def test_the_rects_follow_the_scroll(self):
        edit = box('\n'.join(['行'] * 30))
        edit.set_diff([(58, 59)], RED)
        before = edit.diff_rects()[0].top()
        edit.verticalScrollBar().setValue(edit.verticalScrollBar().maximum())
        APP.processEvents()
        self.assertLess(edit.diff_rects()[0].top(), before)


class LeavesTheTextAlone(unittest.TestCase):
    def test_highlighting_changes_neither_text_nor_undo_nor_cursor(self):
        edit = box()
        edit.moveCursor(QTextCursor.End)
        edit.insertPlainText('！')
        edit.moveCursor(QTextCursor.Start)
        edit.moveCursor(QTextCursor.Right)
        before = (edit.toPlainText(), edit.document().revision(), edit.textCursor().position(),
                  edit.document().availableUndoSteps(), edit.document().isModified(),
                  edit.textCursor().hasSelection())
        edit.set_diff([(0, 3), (5, 9)], RED)
        edit.set_diff([], RED)
        edit.set_diff([(2, 4)], RED)
        after = (edit.toPlainText(), edit.document().revision(), edit.textCursor().position(),
                 edit.document().availableUndoSteps(), edit.document().isModified(),
                 edit.textCursor().hasSelection())
        self.assertEqual(before, after)
        self.assertTrue(edit.document().isUndoAvailable())


class Painting(unittest.TestCase):
    def test_the_block_is_drawn_under_the_text_and_is_rounded(self):
        edit = DiffPlainTextEdit()
        edit.setPlainText('█' * 6)
        edit.resize(300, 80)
        edit.show()
        APP.processEvents()
        edit.set_diff([(0, 6)], RED)
        (rect,) = edit.diff_rects()
        image = edit.grab().toImage()
        edge = image.pixelColor(int(rect.left()), int(rect.top()))   # the very corner
        middle = image.pixelColor(int(rect.right()) - 2, int(rect.center().y()))
        outside = image.pixelColor(int(rect.right()) + 8, int(rect.center().y()))
        self.assertNotEqual(edge, RED, 'the corner is rounded off')
        self.assertEqual(outside, edit.palette().base().color(), 'nothing outside the block')
        self.assertTrue(rect.width() > 10 and middle != outside, 'the block is painted')
        edit.set_diff([], RED)
        self.assertEqual(edit.grab().toImage().pixelColor(
            int(rect.right()) + 8, int(rect.center().y())), outside)

    def test_the_text_stays_on_top_of_the_block(self):
        edit = DiffPlainTextEdit()
        edit.setStyleSheet('QPlainTextEdit { background: white; color: black; }')
        edit.setPlainText('█████')
        edit.resize(300, 80)
        edit.show()
        APP.processEvents()
        edit.set_diff([(0, 5)], RED)
        rect = edit.diff_rects()[0]
        pixel = edit.grab().toImage().pixelColor(int(rect.center().x()), int(rect.center().y()))
        self.assertLess(pixel.red(), 80, 'a solid glyph is black over the red block')


if __name__ == '__main__':
    unittest.main()
