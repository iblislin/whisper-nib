# Copyright 2026 Iblis Lin <iblis@apache.org>
# SPDX-License-Identifier: Apache-2.0
"""
semantic_qt.ValueBox (#73): a read-only `ui right labeled input` that is also a choice -- no
caret, no selectable text, a pointing hand, one Tab stop, Enter / Space / click emit `clicked`,
and the chosen box has a PRIMARY border all round (its label's edges included).

Run:  QT_QPA_PLATFORM=offscreen ~/venv/whisper-writer/bin/python -m unittest tests.test_semantic_value_box
"""
import os
import sys
import unittest

REPO = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(REPO, 'src'))
os.environ.setdefault('QT_QPA_PLATFORM', 'offscreen')

from PySide6.QtCore import Qt  # noqa: E402
from PySide6.QtGui import QColor, QFontInfo  # noqa: E402
from PySide6.QtTest import QTest  # noqa: E402
from PySide6.QtWidgets import QApplication, QLabel, QLineEdit, QVBoxLayout, QWidget  # noqa: E402

APP = QApplication.instance() or QApplication(sys.argv)

from whisperwriter.semantic_qt import ValueBox, build_stylesheet, tokens  # noqa: E402
from whisperwriter.semantic_qt import value_box  # noqa: E402


def close(a, b, tolerance=3):
    return all(abs(x - y) <= tolerance for x, y in zip(a.getRgb()[:3], b.getRgb()[:3]))


class Plain(unittest.TestCase):
    def setUp(self):
        self.box = ValueBox('1,234', 'words')
        self.clicks = []
        self.box.clicked.connect(lambda: self.clicks.append(1))
        self.addCleanup(self.box.deleteLater)
        self.box.resize(300, 50)
        self.box.show()
        APP.processEvents()

    def test_it_shows_the_value_and_its_unit(self):
        self.assertEqual((self.box.text(), self.box.unit(), self.box.value()), ('1,234', 'words', '1,234'))
        self.box.set_text('5')
        self.box.set_unit('字')
        self.assertEqual((self.box.control.text(), self.box.label.text()), ('5', '字'))

    def test_the_control_is_a_label_not_an_editor(self):
        self.assertIsInstance(self.box.control, QLabel)
        self.assertNotIsInstance(self.box.control, QLineEdit)
        self.assertEqual(self.box.control.textInteractionFlags(), Qt.NoTextInteraction)

    def test_a_left_click_on_the_control_or_the_label_emits_clicked(self):
        QTest.mouseClick(self.box.control, Qt.LeftButton)
        self.assertEqual(len(self.clicks), 1)
        QTest.mouseClick(self.box.label, Qt.LeftButton)
        self.assertEqual(len(self.clicks), 2)

    def test_other_buttons_and_a_release_outside_do_nothing(self):
        QTest.mouseClick(self.box.control, Qt.RightButton)
        QTest.mouseClick(self.box.label, Qt.MiddleButton)
        QTest.mouseClick(self.box.control, Qt.LeftButton, Qt.NoModifier, self.box.control.rect().bottomRight() * 3)
        self.assertEqual(self.clicks, [])

    def test_enter_return_and_space_emit_clicked_other_keys_do_not(self):
        self.box.control.setFocus()
        for key in (Qt.Key_Return, Qt.Key_Enter, Qt.Key_Space):
            QTest.keyClick(self.box.control, key)
        self.assertEqual(len(self.clicks), 3)
        for key in (Qt.Key_A, Qt.Key_Backspace, Qt.Key_Delete, Qt.Key_Left, Qt.Key_Escape):
            QTest.keyClick(self.box.control, key)
        QTest.keyClick(self.box.control, Qt.Key_C, Qt.ControlModifier)
        QTest.keyClick(self.box.control, Qt.Key_Space, Qt.ControlModifier)
        self.assertEqual(len(self.clicks), 3)
        self.assertEqual(self.box.text(), '1,234')

    def test_it_is_one_tab_stop_on_the_control(self):
        self.assertTrue(self.box.control.focusPolicy() & Qt.TabFocus)
        self.assertEqual(self.box.focusProxy(), self.box.control)
        self.assertEqual(self.box.label.focusPolicy(), Qt.NoFocus)

    def test_the_pointer_is_a_hand_over_the_control_and_the_label(self):
        self.assertEqual(self.box.control.cursor().shape(), Qt.PointingHandCursor)
        self.assertEqual(self.box.label.cursor().shape(), Qt.PointingHandCursor)

    def test_the_tooltip_reaches_the_control_and_the_label(self):
        self.box.setToolTip('3 days')
        self.assertEqual({self.box.toolTip(), self.box.control.toolTip(), self.box.label.toolTip()},
                         {'3 days'})

    def test_a_screen_reader_hears_value_and_unit(self):
        self.assertEqual(self.box.control.accessibleName(), '1,234 words')
        self.box.set_text('9')
        self.assertEqual(self.box.control.accessibleName(), '9 words')

    def test_selecting_sets_and_clears_the_property_on_both_parts(self):
        self.assertFalse(self.box.is_selected())
        self.box.set_selected(True)
        self.assertTrue(self.box.is_selected())
        for part in (self.box.control, self.box.label):
            self.assertTrue(part.property('semanticSelected'))
        self.box.set_selected(False)
        for part in (self.box.control, self.box.label):
            self.assertFalse(part.property('semanticSelected'))

    def test_the_label_follows_the_controls_focus(self):
        self.box.control.setFocus()
        APP.processEvents()
        self.assertTrue(self.box.label.property('semanticValueFocus'))
        self.box.control.clearFocus()
        APP.processEvents()
        self.assertFalse(self.box.label.property('semanticValueFocus'))

    def test_it_imports_nothing_of_the_application(self):
        with open(value_box.__file__, encoding='utf-8') as handle:
            source = handle.read()
        self.assertNotIn('whisperwriter.ui', source)
        self.assertNotIn('from whisperwriter import', source)


class Themed(unittest.TestCase):
    """The look, measured from a grab."""

    def setUp(self):
        sheet = APP.styleSheet()
        self.addCleanup(lambda: APP.setStyleSheet(sheet))
        APP.setStyleSheet(build_stylesheet(max(1, QFontInfo(APP.font()).pixelSize())))
        self.host = QWidget()
        self.host.setStyleSheet('QWidget { background: white; }')
        layout = QVBoxLayout(self.host)
        self.first, self.second = ValueBox('1', 'a'), ValueBox('2', 'b')
        layout.addWidget(self.first)
        layout.addWidget(self.second)
        self.addCleanup(self.host.deleteLater)
        self.host.resize(300, 140)
        self.host.show()
        APP.processEvents()

    def pixel(self, box, part, where):
        """The colour of the middle of `part`'s top / bottom edge, or of the label's right edge."""
        widget = box.control if part == 'control' else box.label
        rect = widget.rect()
        point = {'top': (rect.center().x(), 0), 'bottom': (rect.center().x(), rect.height() - 1),
                 'right': (rect.width() - 1, rect.center().y())}[where]
        return widget.grab().toImage().pixelColor(*point)

    def test_the_chosen_box_has_a_primary_border_all_round(self):
        primary = QColor(tokens.PRIMARY)
        self.first.set_selected(True)
        self.host.setFocus()                      # the first box would otherwise take the focus
        self.first.control.clearFocus()
        APP.processEvents()
        self.assertFalse(self.first.control.hasFocus())
        for part, where in (('control', 'top'), ('control', 'bottom'), ('label', 'top'),
                            ('label', 'bottom'), ('label', 'right')):
            self.assertTrue(close(self.pixel(self.first, part, where), primary), (part, where))
        for part, where in (('control', 'top'), ('label', 'top')):
            self.assertFalse(close(self.pixel(self.second, part, where), primary), (part, where))

    def test_the_chosen_box_darkens_to_primary_focus_while_it_has_the_focus(self):
        self.first.set_selected(True)
        self.first.control.setFocus()
        APP.processEvents()
        darker = QColor(tokens.PRIMARY_FOCUS)
        for part, where in (('control', 'top'), ('control', 'bottom'), ('label', 'top'),
                            ('label', 'bottom'), ('label', 'right')):
            self.assertTrue(close(self.pixel(self.first, part, where), darker), (part, where))

    def test_unchosen_boxes_have_the_ordinary_input_border(self):
        border = self.pixel(self.second, 'control', 'top')
        self.assertFalse(close(border, QColor('white'), 2))      # a border is drawn
        self.assertFalse(close(border, QColor(tokens.PRIMARY)))

    def test_the_label_is_as_tall_as_the_control(self):
        self.assertEqual(self.first.label.height(), self.first.control.height())
        self.assertGreaterEqual(self.first.control.height(), tokens.input_height(
            max(1, QFontInfo(APP.font()).pixelSize()), 1) - 2)


if __name__ == '__main__':
    unittest.main()
