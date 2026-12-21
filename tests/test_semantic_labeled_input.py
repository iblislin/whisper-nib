# Copyright 2026 Iblis Lin <iblis@apache.org>
# SPDX-License-Identifier: Apache-2.0
"""
A number input with a unit is Fomantic's `ui right labeled input` with a FILLED label
(label.css .ui.label #E8E8E8; input.css .ui.labeled.input > .label), and the error state tints
the label too (form.css .field.error .ui.label #ECD1D1, text #9F3A38).

Run:  QT_QPA_PLATFORM=offscreen ~/venv/whisper-writer/bin/python -m unittest tests.test_semantic_labeled_input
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

from PySide6.QtCore import QPoint  # noqa: E402
from PySide6.QtGui import QColor, QFontInfo  # noqa: E402
from PySide6.QtWidgets import QApplication, QLineEdit, QVBoxLayout, QWidget  # noqa: E402

APP = QApplication.instance() or QApplication(sys.argv)

from whisperwriter.ui.widgets.widget_lists import set_style_sheet  # noqa: E402  (GC-safe, #119)
from whisperwriter.semantic_qt import (  # noqa: E402
    DecimalInput, Field, LabeledInput, NumberInput, build_stylesheet, has_error_state,
    number_with_unit, set_error_state, tokens,
)
from whisperwriter.semantic_qt.stylesheet import ERROR, ROLE  # noqa: E402


def close(a, b, tolerance=3):
    return all(abs(x - y) <= tolerance for x, y in zip(a.getRgb()[:3], b.getRgb()[:3]))


class Themed(unittest.TestCase):
    def setUp(self):
        sheet = APP.styleSheet()
        self.addCleanup(lambda: set_style_sheet(APP, sheet))
        set_style_sheet(APP, build_stylesheet(max(1, QFontInfo(APP.font()).pixelSize())))
        self.host = QWidget()
        self.addCleanup(self.host.deleteLater)
        self.layout = QVBoxLayout(self.host)

    def shown(self, widget):
        self.layout.addWidget(widget)
        self.host.resize(320, 120)
        self.host.show()
        APP.processEvents()
        return widget


class Structure(Themed):
    def test_label_after_the_input_with_the_unit(self):
        w = LabeledInput(NumberInput(0, 600, 1, 30), '秒')
        self.assertEqual(w.label.text(), '秒')
        self.assertEqual(w.label.property(ROLE), 'input-label')
        self.assertEqual(w.control.property(ROLE), 'labeled-input-control')
        layout = w.layout()
        self.assertIs(layout.itemAt(0).widget(), w.control)
        self.assertIs(layout.itemAt(1).widget(), w.label)
        self.assertEqual(layout.spacing(), 0)

    def test_value_passes_through(self):
        w = number_with_unit(0, 600, 1, 30, '秒')
        self.assertIsInstance(w.control, NumberInput)
        self.assertEqual(w.value(), 30)
        w.setValue(45)
        self.assertEqual(w.control.value(), 45)
        d = number_with_unit(0.0, 1.0, 0.1, 0.5, '%', decimals=1)
        self.assertIsInstance(d.control, DecimalInput)
        self.assertAlmostEqual(d.value(), 0.5)

    def test_label_is_as_tall_as_the_input(self):
        w = self.shown(LabeledInput(NumberInput(0, 600, 1, 30), 'ms'))
        self.assertEqual(w.label.height(), w.control.height())


class Look(Themed):
    def test_filled_label(self):
        w = self.shown(LabeledInput(NumberInput(0, 600, 1, 30), 'ms'))
        pixel = w.label.grab().toImage().pixelColor(QPoint(3, w.label.height() // 2))
        self.assertTrue(close(pixel, QColor(tokens.LABEL_BACKGROUND)), pixel.name())
        sheet = build_stylesheet(17)
        self.assertIn(f'QLabel[{ROLE}="input-label"]', sheet)
        self.assertIn(tokens.LABEL_BACKGROUND, sheet)

    def test_error_tints_the_label(self):
        w = self.shown(LabeledInput(NumberInput(0, 600, 1, 30), 'ms'))
        set_error_state(w, True)
        APP.processEvents()
        self.assertTrue(has_error_state(w.control))
        self.assertTrue(w.label.property(ERROR))
        pixel = w.label.grab().toImage().pixelColor(QPoint(3, w.label.height() // 2))
        self.assertTrue(close(pixel, QColor(tokens.LABEL_ERROR_BACKGROUND)), pixel.name())
        set_error_state(w, False)
        self.assertFalse(w.label.property(ERROR))
        self.assertFalse(has_error_state(w.control))

    def test_field_error_reaches_the_label(self):
        w = LabeledInput(NumberInput(0, 600, 1, 30), 'ms')
        field = Field('Timeout', w)
        self.addCleanup(field.deleteLater)
        field.set_error('請輸入 0～600 之間的數字')
        self.assertTrue(w.label.property(ERROR))

    def test_error_keeps_the_seam_borderless(self):
        # The focus fade sets a widget stylesheet in the error state; the input's right edge
        # must stay transparent there, as Fomantic's `right labeled` input forces it.
        other = QLineEdit()
        self.layout.addWidget(other)
        w = self.shown(LabeledInput(NumberInput(0, 600, 1, 30), 'ms'))
        other.setFocus()
        APP.processEvents()
        set_error_state(w, True)
        self.assertIn('border-right-color: transparent', w.control.styleSheet())


class IconLabelFirst(Themed):
    """#33: `ui labeled input` with the label BEFORE the input, holding only an icon."""

    def make(self):
        from PySide6.QtGui import QColor as Colour, QIcon, QPixmap
        from whisperwriter.semantic_qt import IconPrefixedInput
        from whisperwriter.ui.widgets.inputs import QssDropdown
        pixmap = QPixmap(14, 14)
        pixmap.fill(QColor('#000000'))
        icon = QIcon(pixmap)
        return IconPrefixedInput(QssDropdown([('a', 'Alpha'), ('b', 'Beta')], 'a'), icon, 14), Colour

    def test_the_label_comes_first_and_the_control_after_it(self):
        w, _ = self.make()
        layout = w.layout()
        self.assertIs(layout.itemAt(0).widget(), w.label)
        self.assertIs(layout.itemAt(1).widget(), w.control)
        self.assertEqual(layout.spacing(), 0)
        self.assertEqual(w.label.property(ROLE), 'left-input-label')
        self.assertEqual(w.control.property(ROLE), 'left-labeled-input-control')
        self.assertEqual(w.label.text(), '')            # an icon and nothing else

    def test_value_passes_through_and_the_label_is_as_tall_as_the_control(self):
        w, _ = self.make()
        self.assertEqual(w.value(), 'a')
        w.set_value('b')
        self.assertEqual(w.control.value(), 'b')
        self.shown(w)
        self.assertEqual(w.label.height(), w.control.height())

    def test_the_label_is_filled_and_holds_the_icon(self):
        w, _ = self.make()
        self.shown(w)
        image = w.label.grab().toImage()
        corner = image.pixelColor(QPoint(2, image.height() // 2))
        self.assertTrue(close(corner, QColor(tokens.LABEL_BACKGROUND)), corner.name())
        dark = [1 for x in range(image.width()) for y in range(image.height())
                if image.pixelColor(x, y).red() < 40]
        self.assertGreaterEqual(len(dark), 14 * 14 - 20, 'control: the 14 px icon was painted')
        # it sits in the middle of the label
        xs = [x for x in range(image.width()) for y in range(image.height())
              if image.pixelColor(x, y).red() < 40]
        self.assertAlmostEqual((min(xs) + max(xs)) / 2, (image.width() - 1) / 2, delta=1.0)

    def test_disabled_paints_the_icon_greyed(self):
        w, _ = self.make()
        self.shown(w)
        w.label.setEnabled(False)
        APP.processEvents()
        image = w.label.grab().toImage()
        dark = [1 for x in range(image.width()) for y in range(image.height())
                if image.pixelColor(x, y).red() < 40]
        self.assertEqual(dark, [], 'a disabled icon is not drawn at full strength')

    def test_the_controls_left_corners_are_square_and_the_seam_is_borderless(self):
        w, _ = self.make()
        self.shown(w)
        sheet = build_stylesheet(max(1, QFontInfo(APP.font()).pixelSize()))
        self.assertIn(f'QComboBox[{ROLE}="left-labeled-input-control"]', sheet)
        self.assertIn('border-top-left-radius: 0px', sheet)
        # focus fade keeps the left edge transparent at rest and in the error state
        other = QLineEdit()
        self.layout.addWidget(other)
        other.setFocus()
        APP.processEvents()
        set_error_state(w, True)
        self.assertIn('border-left-color: transparent', w.control.styleSheet())
        self.assertTrue(w.label.property(ERROR))
        pixel = w.label.grab().toImage().pixelColor(QPoint(2, w.label.height() // 2))
        self.assertTrue(close(pixel, QColor(tokens.LABEL_ERROR_BACKGROUND)), pixel.name())
        set_error_state(w, False)
        self.assertFalse(w.label.property(ERROR))


class LabelOnBothSides(Themed):
    """#105: `ui labeled right labeled input`: an icon label first and the unit label last, both
    joined to the input, whose corners are square and whose seams are borderless on both sides."""

    def make(self):
        from PySide6.QtGui import QIcon, QPixmap
        pixmap = QPixmap(14, 14)
        pixmap.fill(QColor('#000000'))
        from whisperwriter.semantic_qt.form import FocusFade
        control = QLineEdit('12')
        FocusFade.install(control)
        return LabeledInput(control, 'min', icon=QIcon(pixmap), icon_side=14)

    def test_icon_label_then_the_number_then_the_unit_label_with_no_gap(self):
        w = self.make()
        layout = w.layout()
        self.assertIs(layout.itemAt(0).widget(), w.icon_label)
        self.assertIs(layout.itemAt(1).widget(), w.control)
        self.assertIs(layout.itemAt(2).widget(), w.label)
        self.assertEqual(layout.spacing(), 0)
        self.assertEqual(w.icon_label.property(ROLE), 'left-input-label')
        self.assertEqual(w.label.property(ROLE), 'input-label')
        self.assertEqual(w.control.property(ROLE), 'both-labeled-input-control')

    def test_without_an_icon_it_is_the_old_right_labeled_input(self):
        w = LabeledInput(NumberInput(0, 600, 1, 30), 'ms')
        self.assertIsNone(w.icon_label)
        self.assertEqual(w.control.property(ROLE), 'labeled-input-control')
        self.assertEqual(w.layout().count(), 2)

    def test_the_labels_are_as_tall_as_the_input_and_touch_it(self):
        w = self.shown(self.make())
        control, icon, unit = w.control, w.icon_label, w.label
        self.assertEqual(icon.height(), control.height())
        self.assertEqual(unit.height(), control.height())
        self.assertEqual(icon.geometry().right() + 1, control.geometry().left())
        self.assertEqual(control.geometry().right() + 1, unit.geometry().left())

    def test_both_labels_are_filled(self):
        w = self.shown(self.make())
        for label in (w.icon_label, w.label):
            image = label.grab().toImage()
            inside = image.pixelColor(QPoint(image.width() // 2, 2))
            self.assertTrue(close(inside, QColor(tokens.LABEL_BACKGROUND)), inside.name())

    def test_the_stylesheet_squares_all_four_corners_and_clears_both_seams(self):
        sheet = build_stylesheet(max(1, QFontInfo(APP.font()).pixelSize()))
        block = sheet[sheet.index(f'QLineEdit[{ROLE}="both-labeled-input-control"] {{'):]
        block = block[:block.index('}')]
        for line in ('border-radius: 0px', 'border-left-color: transparent',
                     'border-right-color: transparent'):
            self.assertIn(line, block)

    def test_the_error_state_tints_both_labels_and_keeps_both_seams_borderless(self):
        w = self.shown(self.make())
        other = QLineEdit()
        self.layout.addWidget(other)
        other.setFocus()
        APP.processEvents()
        set_error_state(w, True)
        self.assertTrue(w.icon_label.property(ERROR))
        self.assertTrue(w.label.property(ERROR))
        self.assertIn('border-left-color: transparent', w.control.styleSheet())
        self.assertIn('border-right-color: transparent', w.control.styleSheet())
        set_error_state(w, False)
        self.assertFalse(w.icon_label.property(ERROR))


if __name__ == '__main__':
    unittest.main()
