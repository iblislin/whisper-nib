# Copyright 2026 Iblis Lin <iblis@apache.org>
# SPDX-License-Identifier: Apache-2.0
"""
semantic_qt.LabeledButtonGroup (#73): Fomantic `ui labeled button`s (a button with a basic label
joined to its right) used as one single-choice group, keyboard as `ButtonGroup`.

Run:  QT_QPA_PLATFORM=offscreen ~/venv/whisper-writer/bin/python -m unittest tests.test_semantic_labeled_buttons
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

from PySide6.QtCore import QPoint, Qt  # noqa: E402
from PySide6.QtGui import QColor, QFontInfo  # noqa: E402
from PySide6.QtTest import QTest  # noqa: E402
from PySide6.QtWidgets import QApplication, QWidget  # noqa: E402

APP = QApplication.instance() or QApplication(sys.argv)

from whisperwriter.ui.widgets.widget_lists import set_style_sheet  # noqa: E402  (GC-safe, #119)
from whisperwriter.semantic_qt import ButtonGroup, LabeledButtonGroup, build_stylesheet, tokens  # noqa: E402
from whisperwriter.semantic_qt import labeled_buttons  # noqa: E402

OPTIONS = [('a', '1,234', 'words'), ('b', '56', 'dictations'), ('c', '7,890,123', 'tokens')]


def close(a, b, tolerance=3):
    return all(abs(x - y) <= tolerance for x, y in zip(a.getRgb()[:3], b.getRgb()[:3]))


class Behaviour(unittest.TestCase):
    def setUp(self):
        self.group = LabeledButtonGroup(OPTIONS, 'a', gap=10)
        self.changes = []
        self.group.valueChanged.connect(self.changes.append)
        self.addCleanup(self.group.deleteLater)
        self.group.resize(600, 50)
        self.group.show()
        APP.processEvents()

    def test_it_is_a_button_group(self):
        self.assertIsInstance(self.group, ButtonGroup)
        self.assertEqual((self.group.options(), self.group.value()), (['a', 'b', 'c'], 'a'))

    def test_each_option_is_a_button_with_text_and_a_label_with_its_unit(self):
        self.assertEqual([(self.group.text(k), self.group.unit(k)) for k in 'abc'],
                         [('1,234', 'words'), ('56', 'dictations'), ('7,890,123', 'tokens')])
        self.assertEqual([b.text() for b in self.group.buttons], ['1,234', '56', '7,890,123'])
        self.group.set_text('b', '99')
        self.group.set_unit('b', 'x')
        self.assertEqual((self.group.button('b').text(), self.group.label('b').text()), ('99', 'x'))

    def test_the_chosen_button_is_primary_and_the_others_grey(self):
        self.assertEqual([self.group.button(k).property('semantic') for k in 'abc'],
                         ['primary', None, None])
        self.group.set_value('c')
        self.assertEqual([self.group.button(k).property('semantic') for k in 'abc'],
                         [None, None, 'primary'])

    def test_clicking_a_button_or_its_label_chooses_it(self):
        QTest.mouseClick(self.group.button('b'), Qt.LeftButton)
        self.assertEqual(self.group.value(), 'b')
        QTest.mouseClick(self.group.label('c'), Qt.LeftButton)
        self.assertEqual(self.group.value(), 'c')
        self.assertEqual(self.changes, ['b', 'c'])

    def test_other_mouse_buttons_on_a_label_do_nothing(self):
        QTest.mouseClick(self.group.label('b'), Qt.RightButton)
        QTest.mouseClick(self.group.label('b'), Qt.MiddleButton)
        self.assertEqual((self.group.value(), self.changes), ('a', []))

    def test_one_tab_stop_left_right_home_end_move_the_choice(self):
        self.assertTrue(self.group.focusPolicy() & Qt.TabFocus)
        self.assertTrue(all(b.focusPolicy() == Qt.NoFocus for b in self.group.buttons))
        self.assertTrue(all(l.focusPolicy() == Qt.NoFocus for l in self.group.labels))
        self.group.setFocus()
        for press, expected in ((Qt.Key_Right, 'b'), (Qt.Key_Right, 'c'), (Qt.Key_Right, 'c'),
                                (Qt.Key_Left, 'b'), (Qt.Key_End, 'c'), (Qt.Key_Home, 'a')):
            QTest.keyClick(self.group, press)
            self.assertEqual(self.group.value(), expected, press)

    def test_enter_return_and_space_choose_the_current_option(self):
        self.group.setFocus()
        QTest.keyClick(self.group, Qt.Key_Right)
        for press in (Qt.Key_Return, Qt.Key_Enter, Qt.Key_Space):
            QTest.keyClick(self.group, press)
            self.assertEqual(self.group.value(), 'b')
        self.assertEqual(self.changes, ['b'])            # already chosen: no second change

    def test_the_pairs_are_equal_columns_with_the_given_gap(self):
        pairs = self.group.pairs
        widths = [p.width() for p in pairs]
        self.assertLessEqual(max(widths) - min(widths), 1, widths)       # equal up to rounding
        self.assertEqual(pairs[1].x() - (pairs[0].x() + pairs[0].width()), 10)

    def test_the_label_is_joined_to_the_button_and_as_tall_as_it(self):
        for key in 'abc':
            button, label = self.group.button(key), self.group.label(key)
            self.assertEqual(label.height(), button.height())
            self.assertEqual(label.x(), button.x() + button.width() - labeled_buttons.LABEL_OVERLAP_PX)
            self.assertEqual(label.x() + label.width(), button.parentWidget().width())

    def test_tooltip_reaches_every_part(self):
        self.group.setToolTip('3 days')
        for part in (self.group, *self.group.buttons, *self.group.labels):
            self.assertEqual(part.toolTip(), '3 days')

    def test_parts_show_a_pointing_hand(self):
        for part in (*self.group.buttons, *self.group.labels):
            self.assertEqual(part.cursor().shape(), Qt.PointingHandCursor)

    def test_it_imports_nothing_of_the_application(self):
        with open(labeled_buttons.__file__, encoding='utf-8') as handle:
            source = handle.read()
        self.assertNotIn('whisperwriter.ui', source)
        self.assertNotIn('from whisperwriter import', source)


class Look(unittest.TestCase):
    """The look, measured from a grab of the host (a widget's own grab fills its rounded corners)."""

    def setUp(self):
        sheet = APP.styleSheet()
        self.addCleanup(lambda: set_style_sheet(APP, sheet))
        set_style_sheet(APP, build_stylesheet(max(1, QFontInfo(APP.font()).pixelSize())))
        self.host = QWidget()
        self.group = LabeledButtonGroup(OPTIONS, 'a', gap=10, parent=self.host)
        self.addCleanup(self.host.deleteLater)
        self.host.resize(600, 60)
        self.group.resize(600, 60)
        self.host.show()
        self.BACKGROUND = self.host.palette().window().color()       # what a round corner shows
        self.host.setFocus()
        self.group.clearFocus()
        APP.processEvents()

    def pixel(self, widget, x, y):
        """The colour at (x, y) of `widget`, read from the host's grab."""
        point = widget.mapTo(self.host, QPoint(x, y))
        return self.host.grab().toImage().pixelColor(point)

    def test_the_chosen_button_is_primary_blue_and_the_others_default_grey(self):
        self.assertTrue(close(self.pixel(self.group.button('a'), 10, 15), QColor(tokens.PRIMARY)))
        self.assertTrue(close(self.pixel(self.group.button('b'), 10, 15), QColor(tokens.BUTTON_BACKGROUND)))

    def test_the_label_is_a_basic_label_white_with_a_thin_border(self):
        label = self.group.label('b')
        self.assertTrue(close(self.pixel(label, 4, label.height() // 2),
                              QColor(tokens.BASIC_LABEL_BACKGROUND), 2))
        top = self.pixel(label, label.width() // 2, 0)
        self.assertFalse(close(top, self.BACKGROUND, 2), top.name())      # the 1 px border is drawn
        self.assertTrue(close(top, self.BACKGROUND, 60), top.name())      # ... and is faint

    def test_the_buttons_right_corners_are_square_and_its_left_corners_round(self):
        button = self.group.button('b')
        grey = QColor(tokens.BUTTON_BACKGROUND)
        right = button.width() - 1 - labeled_buttons.LABEL_OVERLAP_PX      # the last column is the label's
        self.assertTrue(close(self.pixel(button, right, 0), grey))
        self.assertTrue(close(self.pixel(button, right, button.height() - 1), grey))
        self.assertFalse(close(self.pixel(button, 0, 0), grey))             # round: the host shows

    def test_the_labels_left_corners_are_square_and_its_right_corners_round(self):
        label = self.group.label('b')
        edge = self.pixel(label, label.width() // 2, 0)                   # the border colour
        self.assertTrue(close(self.pixel(label, 1, 0), edge, 4))
        self.assertFalse(close(self.pixel(label, label.width() - 1, 0), edge, 4))

    def test_the_chosen_button_darkens_to_the_focus_colour_while_the_group_has_focus(self):
        self.group.setFocus()
        APP.processEvents()
        self.assertTrue(close(self.pixel(self.group.button('a'), 10, 15), QColor(tokens.PRIMARY_FOCUS)))


if __name__ == '__main__':
    unittest.main()
