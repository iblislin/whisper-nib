# Copyright 2026 Iblis Lin <iblis@apache.org>
# SPDX-License-Identifier: Apache-2.0
"""
The statistics of the 修正 page are a `ui labeled right labeled input` (#105): an icon label
first and the unit label last, both joined to a read-only input (`semantic_qt.labeled_input`,
until fomantic-qt's input takes a label on both sides). A number input with a unit is
fomantic-qt's own right label now: tests/test_widgets_number_input.py.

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
from whisperwriter.semantic_qt.labeled_input import LabeledInput  # noqa: E402
from whisperwriter.ui import tokens  # noqa: E402
from whisperwriter.ui.stylesheet import build_stylesheet  # noqa: E402
from whisperwriter.ui.widgets.form_state import has_error_state, set_error_state  # noqa: E402
from whisperwriter.ui.stylesheet import ERROR, ROLE  # noqa: E402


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


class LabelOnBothSides(Themed):
    """#105: `ui labeled right labeled input`: an icon label first and the unit label last, both
    joined to the input, whose corners are square and whose seams are borderless on both sides."""

    def make(self):
        from PySide6.QtGui import QIcon, QPixmap
        pixmap = QPixmap(14, 14)
        pixmap.fill(QColor('#000000'))
        from whisperwriter.ui.widgets.form_state import FocusFade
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
