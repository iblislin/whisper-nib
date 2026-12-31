# Copyright 2026 Iblis Lin <iblis@apache.org>
# SPDX-License-Identifier: Apache-2.0
"""
#537: the control 「‹ 1/3 ›」 that turns the pages of the list of candidates, on a parent of its own, which records
what reaches it. In the list itself it is tried in test_candidate_popup.py.

Run: QT_QPA_PLATFORM=offscreen python -m unittest tests.test_page_control
"""
import os
import sys
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import sandboxed  # noqa: E402,F401
from theme_support import apply_theme_fresh  # noqa: E402
import unittest
from unittest import mock

sys.path.insert(0, os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), 'src'))
os.environ.setdefault('QT_QPA_PLATFORM', 'offscreen')

from PySide6.QtCore import QPoint, QPointF, QRect, Qt  # noqa: E402
from PySide6.QtGui import QImage  # noqa: E402
from PySide6.QtTest import QTest  # noqa: E402
from PySide6.QtWidgets import QApplication, QLineEdit, QWidget  # noqa: E402

APP = QApplication.instance() or QApplication(sys.argv)

from whispernib.ui.widgets.page_control import PageControl  # noqa: E402


class Parent(QWidget):
    def __init__(self):
        super().__init__()
        self.got = []

    def mousePressEvent(self, _event):  # noqa: N802
        self.got.append('press')

    def mouseReleaseEvent(self, _event):  # noqa: N802
        self.got.append('release')

    def wheelEvent(self, event):  # noqa: N802
        self.got.append('wheel')
        event.accept()


class Case(unittest.TestCase):
    def setUp(self):
        self.window = Parent()
        self.edit = QLineEdit(self.window)
        self.control = PageControl(self.window)
        self.control.move(0, 60)
        self.window.resize(300, 120)
        self.turns = []
        self.control.turned.connect(self.turns.append)
        self.window.show()
        self.window.activateWindow()
        self.page(1, 3)
        self.addCleanup(self.window.deleteLater)
        self.addCleanup(self.window.close)

    def page(self, page, pages):
        self.control.set_page(page, pages)
        self.control.resize(self.control.sizeHint())
        QApplication.processEvents()

    def parts(self):
        back, on = self.control.arrows()
        return back, self.control.number(), on

    def click(self, part):
        QTest.mouseClick(part, Qt.LeftButton, Qt.NoModifier, part.rect().center())


class Size(Case):
    def setUp(self):
        apply_theme_fresh(APP, self.addCleanup)     # the program's sizes: there a space for a digit is a pixel off
        super().setUp()

    def test_it_is_the_same_on_every_page_and_nothing_moves(self):
        for pages in (3, 10, 14, 27):
            sizes, places = set(), set()
            for page in range(pages):
                self.page(page, pages)
                sizes.add((self.control.sizeHint().width(), self.control.sizeHint().height()))
                back, number, on = self.parts()
                places.add((back.geometry().getRect(), number.x(), on.geometry().right()))
            self.assertEqual((len(sizes), len(places)), (1, 1), (pages, sizes, places))

    def test_a_list_with_fewer_pages_is_narrower_again(self):
        first = self.control.sizeHint().width()
        self.page(0, 14)
        self.assertGreater(self.control.sizeHint().width(), first)
        self.page(0, 3)
        self.assertEqual(self.control.sizeHint().width(), first)


class Keyboard(Case):
    def test_no_part_takes_it(self):
        self.edit.setFocus()
        self.assertIs(QApplication.focusWidget(), self.edit, 'control')
        for part in (*self.parts(), self.control):
            self.click(part)
            self.assertIs(QApplication.focusWidget(), self.edit, part)
        for _ in range(4):
            QTest.keyClick(QApplication.focusWidget(), Qt.Key_Tab)
            self.assertIs(QApplication.focusWidget(), self.edit)
        self.edit.clearFocus()
        self.control.setFocus()
        self.window.setFocus()
        self.assertNotIn(QApplication.focusWidget(), (*self.parts(),))


class Mouse(Case):
    def test_an_arrow_turns(self):
        back, _number, on = self.parts()
        self.click(back)
        self.click(on)
        self.assertEqual((self.turns, self.window.got), ([-1, 1], []))

    def test_a_click_on_the_number_or_a_disabled_arrow_goes_nowhere(self):
        for page, arrow in ((0, 0), (2, 2)):
            self.page(page, 3)
            self.assertFalse(self.parts()[arrow].isEnabled())
            for part in (self.parts()[arrow], self.parts()[1]):
                for button in (Qt.LeftButton, Qt.RightButton):
                    QTest.mouseClick(part, button, Qt.NoModifier, part.rect().center())
        self.assertEqual((self.turns, self.window.got), ([], []))
        QTest.mouseClick(self.window, Qt.LeftButton, Qt.NoModifier, QPoint(280, 100))
        self.assertEqual(self.window.got, ['press', 'release'], 'control')

    def test_the_wheel_goes_to_the_parent(self):
        """Through the window, as the platform sends it: only such an event goes on from a part to its parent."""
        for page in (0, 1):
            self.page(page, 3)
            for part in self.parts():
                self.window.got.clear()
                at = QPointF(part.mapTo(self.window, part.rect().center()))
                QTest.wheelEvent(self.window.windowHandle(), at, QPoint(0, -120))
                QApplication.processEvents()
                self.assertEqual(self.window.got, ['wheel'], (page, part))


class Painting(Case):
    """repaint-cost.md: the library draws each arrow once for a ratio and a colour and keeps the picture."""

    def paint(self, ratio):
        image = QImage(self.control.size() * ratio, QImage.Format_ARGB32_Premultiplied)
        image.setDevicePixelRatio(ratio)
        image.fill(Qt.white)
        self.control.render(image, QPoint())
        return image.copy(QRect(0, 0, image.width(), image.height()))

    def test_a_later_paint_reads_no_file_also_at_another_ratio(self):
        for ratio in (1.0, 1.5, 2.0):
            first = self.paint(ratio)
            with mock.patch('fomantic_qt.icon.render', side_effect=AssertionError('made')) as render, \
                    mock.patch('fomantic_qt.icon.svg_path', side_effect=AssertionError('read')) as read:
                for _ in range(2):
                    self.assertEqual(self.paint(ratio), first)
                for page in (0, 2, 1):      # an arrow disabled and enabled again
                    self.page(page, 3)
                    self.paint(ratio)
            self.assertEqual((render.call_count, read.call_count), (0, 0), ratio)


if __name__ == '__main__':
    unittest.main()
