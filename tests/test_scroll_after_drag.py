# Copyright 2026 Iblis Lin <iblis@apache.org>
# SPDX-License-Identifier: Apache-2.0
"""
#360: a drag out of one of our text boxes is not followed by a second one that nobody made.

The box makes the content of a drag right before Qt begins it, so that is what is counted. It gives none
here, and then Qt does not begin: a real one would wait for a mouse that nobody has.

Run:  QT_QPA_PLATFORM=offscreen python -m unittest tests.test_scroll_after_drag -v
"""
import os
import sys
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import sandboxed  # noqa: E402,F401
import unittest
from unittest import mock

sys.path.insert(0, os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), 'src'))
os.environ.setdefault('QT_QPA_PLATFORM', 'offscreen')

from PySide6.QtCore import QEvent, QPointF, Qt  # noqa: E402
from PySide6.QtGui import QCursor, QMouseEvent, QTextCursor  # noqa: E402
from PySide6.QtTest import QTest  # noqa: E402
from PySide6.QtWidgets import QApplication  # noqa: E402

from wait_support import assert_within  # noqa: E402

APP = QApplication.instance() or QApplication(sys.argv)

from whisperwriter.ui.widgets import scroll_after_drag  # noqa: E402
from whisperwriter.ui.widgets.diff_highlight import DiffPlainTextEdit  # noqa: E402
from whisperwriter.ui.widgets.text_area import TextArea  # noqa: E402

SCROLL_MS = 100         # Qt's timer in QPlainTextEdit
TEXT = '\n'.join(f'synthetic line {n}' for n in range(40))


class Counting:
    drags = timers = 0

    def createMimeDataFromSelection(self):
        self.drags += 1

    def timerEvent(self, event):
        self.timers += 1
        super().timerEvent(event)


class CorrectionBox(Counting, DiffPlainTextEdit):
    pass


class SettingsBox(Counting, TextArea):
    pass


class AfterADrag(unittest.TestCase):
    """The two boxes of the correction window."""
    kind = CorrectionBox

    def box(self, platform='win32'):
        with mock.patch.object(scroll_after_drag.sys, 'platform', platform):
            box = self.kind()
        self.addCleanup(box.deleteLater)
        box.resize(300, 100)
        box.setPlainText(TEXT)
        box.show()
        self.inside = QTextCursor(box.document())
        self.inside.setPosition(3)
        self.down = True
        patch = mock.patch.object(scroll_after_drag, '_left_is_down', lambda: self.down)
        patch.start()
        self.addCleanup(patch.stop)
        # Qt's timer asks where the pointer is: under the box, far enough for a drag.
        QCursor.setPos(box.viewport().mapToGlobal(box.viewport().rect().bottomLeft())
                       + self.outside().toPoint())
        return box

    @staticmethod
    def outside():
        return QPointF(20, 60)

    def mouse(self, box, kind, place, button=Qt.NoButton, buttons=Qt.LeftButton):
        event = QMouseEvent(kind, place, QPointF(box.viewport().mapToGlobal(place)), button, buttons,
                            Qt.NoModifier)
        QApplication.sendEvent(box.viewport(), event)

    def press_and_leave(self, box):
        """The press, and a first move that is under the box already."""
        start = QPointF(box.cursorRect(self.inside).center())
        self.mouse(box, QEvent.MouseButtonPress, start, button=Qt.LeftButton)
        self.mouse(box, QEvent.MouseMove, QPointF(box.viewport().rect().bottomLeft()) + self.outside())

    def test_no_second_drag(self):
        box = self.box()
        box.selectAll()
        self.press_and_leave(box)
        self.assertEqual(box.drags, 1)
        self.down = False           # dropped elsewhere; no release came here
        assert_within(self, lambda: box.timers, 'the timer that scrolls')
        QTest.qWait(5 * SCROLL_MS)          # (the control is the next test)
        self.assertEqual((box.drags, box.timers), (1, 1))
        self.assertEqual(box.textCursor().selectedText().replace('\u2029', '\n'), TEXT)

    def test_without_the_filter_there_is_one(self):
        box = self.box('linux')
        box.selectAll()
        self.press_and_leave(box)
        self.down = False
        assert_within(self, lambda: box.drags > 1, 'the second drag')

    def test_the_next_drag_works(self):
        box = self.box()
        box.selectAll()
        self.press_and_leave(box)
        self.down = False
        assert_within(self, lambda: box.timers, 'the timer that scrolls')
        self.down = True
        self.press_and_leave(box)
        self.assertEqual(box.drags, 2)

    def test_selecting_past_the_edge_scrolls_on(self):
        box = self.box()
        self.press_and_leave(box)
        assert_within(self, lambda: box.verticalScrollBar().value() >= 3, 'the box scrolls')
        self.assertGreater(box.timers, 1)
        self.assertEqual(box.drags, 0)

    @unittest.skipUnless(sys.platform == 'win32', 'the real mouse')
    def test_the_real_button_is_up(self):
        self.assertFalse(scroll_after_drag._left_is_down())


class AfterADragOutOfASetting(AfterADrag):
    """The settings' boxes of several lines."""
    kind = SettingsBox


if __name__ == '__main__':
    unittest.main()
