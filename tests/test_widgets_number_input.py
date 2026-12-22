# Copyright 2026 Iblis Lin <iblis@apache.org>
# SPDX-License-Identifier: Apache-2.0
"""
ui/widgets/number_input.py (#16, Task Z, #207): the number inputs over fomantic-qt's
`number_input.NumberInput`.

fomantic-qt's harness owns the look (box, focus, error colours, the right label, the spin button)
and the keys of the spin box; none of that is tested again here. What is pinned is what the app
relies on: the names of a `QSpinBox` the settings window uses (range, special value text, the
line edit, the acceptable-input check), the unit as the right label, the error state through
`set_error_state`, the wheel that edits only while the input has the focus, the text a show
rewrites being announced, and the three checks every family has: the widget grows with the app's
em, fits zh-TW text and follows its layout.

Run:  QT_QPA_PLATFORM=offscreen ~/venv/whisper-nib-314/bin/python -m unittest tests.test_widgets_number_input
"""
import os
import sys
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import sandboxed  # noqa: E402,F401
import unittest

REPO = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(REPO, 'src'))
os.environ.setdefault('QT_QPA_PLATFORM', 'offscreen')

from PySide6.QtCore import QCoreApplication, QEvent, QPoint, QPointF, Qt  # noqa: E402
from PySide6.QtGui import QWheelEvent  # noqa: E402
from PySide6.QtWidgets import QApplication, QLineEdit, QVBoxLayout, QWidget  # noqa: E402

APP = QApplication.instance() or QApplication(sys.argv)

from fomantic_qt import number_input as fomantic_number_input  # noqa: E402
from test_fomantic_theme import run_probe  # noqa: E402
from whisperwriter.ui.widgets.form import Field  # noqa: E402
from whisperwriter.ui.widgets.form_state import has_error_state, set_error_state  # noqa: E402
from whisperwriter.ui.widgets.number_input import (  # noqa: E402
    DecimalInput, NumberInput, number_with_unit,
)


def _delete_now(widget):
    widget.hide()
    widget.deleteLater()
    QCoreApplication.sendPostedEvents(None, QEvent.Type.DeferredDelete)


def shown(testcase, widget, width=420):
    host = QWidget()
    testcase.addCleanup(_delete_now, host)
    box = QVBoxLayout(host)
    box.addWidget(widget)
    box.addStretch(1)
    host.resize(width, 240)
    host.show()
    APP.processEvents()
    return widget


def wheel(widget, steps=1):
    event = QWheelEvent(QPointF(5, 5), QPointF(widget.mapToGlobal(QPoint(5, 5))), QPoint(0, 0),
                        QPoint(0, 120 * steps), Qt.NoButton, Qt.NoModifier, Qt.NoScrollPhase, False)
    QApplication.sendEvent(widget, event)
    return event


class Shape(unittest.TestCase):
    def test_it_is_fomantic_qts_number_input(self):
        for widget in (NumberInput(0, 600, 1, 30), DecimalInput(0.0, 1.0, 0.1, 2, 0.5)):
            self.addCleanup(_delete_now, widget)
            self.assertIsInstance(widget, fomantic_number_input.NumberInput)

    def test_the_names_of_a_spin_box(self):
        n = NumberInput(5, 600, 5, 30)
        self.addCleanup(_delete_now, n)
        self.assertEqual((n.value(), n.minimum(), n.maximum(), n.singleStep()), (30, 5, 600, 5))
        n.setRange(10, 20)
        n.setValue(15)
        self.assertEqual((n.minimum(), n.maximum(), n.value()), (10, 20, 15))
        seen = []
        n.valueChanged.connect(seen.append)
        n.setValue(17)
        self.assertEqual(seen, [17])
        n.setSpecialValueText('No limit')
        n.setValue(10)
        self.assertEqual(n.lineEdit().text(), 'No limit')
        self.assertEqual(n.specialValueText(), 'No limit')
        n.lineEdit().setText('7')
        self.assertFalse(n.hasAcceptableInput())          # below the minimum

    def test_a_decimal_keeps_its_places(self):
        d = DecimalInput(0.0, 1.0, 0.1, 2, 0.5)
        self.addCleanup(_delete_now, d)
        self.assertEqual((d.decimals(), d.value()), (2, 0.5))
        self.assertEqual(d.lineEdit().text(), '0.50')

    def test_the_unit_is_the_right_label(self):
        n = number_with_unit(0, 600, 1, 30, '秒')
        self.addCleanup(_delete_now, n)
        self.assertEqual((n.unit(), n.label_side), ('秒', 'right'))
        d = number_with_unit(0.0, 1.0, 0.1, 0.5, '%', decimals=1)
        self.addCleanup(_delete_now, d)
        self.assertIsInstance(d, DecimalInput)
        self.assertEqual((d.unit(), d.value()), ('%', 0.5))
        self.assertEqual(NumberInput().unit(), '')
        self.addCleanup(_delete_now, NumberInput())

    def test_a_suffix_is_the_spin_boxs_own(self):
        n = NumberInput(0, 10, 1, 3, suffix=' px')
        self.addCleanup(_delete_now, n)
        self.assertEqual(n.suffix(), ' px')
        self.assertIn('px', n.lineEdit().text())


class ErrorState(unittest.TestCase):
    def test_set_error_state_reaches_the_input(self):
        n = shown(self, number_with_unit(0, 600, 1, 30, 'ms'))
        self.assertFalse(n.error)
        set_error_state(n, True)
        self.assertTrue(has_error_state(n))
        self.assertTrue(n.error)
        set_error_state(n, False)
        self.assertFalse(n.error)

    def test_a_field_error_reaches_the_input(self):
        n = NumberInput(0, 600, 1, 30)
        field = Field('Timeout', n)
        self.addCleanup(_delete_now, field)
        field.set_error('請輸入 0～600 之間的數字')
        self.assertTrue(n.error)
        field.set_error('')
        self.assertFalse(n.error)


class Wheel(unittest.TestCase):
    def test_an_unfocused_wheel_is_passed_on_and_a_focused_one_edits(self):
        n = shown(self, NumberInput(0, 100, 1, 50))
        other = QLineEdit(n.window())
        n.window().layout().addWidget(other)
        other.show()
        other.setFocus()
        APP.processEvents()
        event = wheel(n.field)
        self.assertEqual(n.value(), 50)
        self.assertFalse(event.isAccepted(), 'ignored, so the scroll area scrolls')
        n.field.setFocus()
        APP.processEvents()
        if not n.field.hasFocus():
            self.skipTest('offscreen platform gave no focus')
        wheel(n.field)
        self.assertEqual(n.value(), 51)


class ReviewFocus(unittest.TestCase):
    """The checks every family of #16 makes (the plan's Review Focus 1 to 3)."""

    def test_the_input_grows_with_the_app_font(self):
        sizes = []
        for em in (14, 17):
            lines = run_probe(f'''
                import fomantic_qt
                fomantic_qt.configure(em_px={em}.0)
                font = app.font()
                font.setPixelSize({em})
                app.setFont(font)
                from whisperwriter.ui.widgets.number_input import number_with_unit
                n = number_with_unit(0, 600, 1, 30, 'ms')
                print(n.sizeHint().width(), n.sizeHint().height())
            ''')
            sizes.append([int(x) for x in lines[0].split()])
        small, large = sizes
        self.assertGreater(large[0], small[0], 'width')
        self.assertGreater(large[1], small[1], 'height')

    def test_a_zh_tw_unit_fits_its_label(self):
        n = shown(self, number_with_unit(0, 600, 1, 30, '毫秒'), width=300)
        label = n.label_rect()
        advance = n.field.fontMetrics().horizontalAdvance('毫秒')
        self.assertGreaterEqual(label.width(), advance)
        self.assertLessEqual(label.right(), n.width())

    def test_the_input_follows_its_layout_width(self):
        n = shown(self, number_with_unit(0, 600, 1, 30, 'ms'), width=400)
        before = n.field_rect().width()
        n.window().resize(900, 240)
        APP.processEvents()
        self.assertAlmostEqual(n.field_rect().width() - before, 500, delta=1)

    def test_it_does_not_stretch_tall(self):
        host = QWidget()
        self.addCleanup(_delete_now, host)
        box = QVBoxLayout(host)
        n = NumberInput(0, 10, 1, 5)
        box.addWidget(n)
        host.resize(420, 400)
        host.show()
        APP.processEvents()
        self.assertEqual(n.height(), n.sizeHint().height())


class ShowAnnouncement(unittest.TestCase):
    """#88: showing a spin box announces its text only when the show rewrote it (a validator
    would keep a stale verdict); a settled text announced on every show ran the whole settings
    validation three times when the Recording tab opened."""

    def shown_texts(self, widget, before=None):
        seen = []
        widget.lineEdit().textChanged.connect(seen.append)
        if before is not None:
            widget.lineEdit().setText(before)    # half-typed text the value does not match
            seen.clear()
        widget.show()
        APP.processEvents()
        widget.hide()
        return seen

    def test_a_settled_text_is_not_announced_on_show(self):
        for widget in (NumberInput(0, 100, 1, 50), DecimalInput(0.0, 1.0, 0.1, 2, 0.5)):
            self.addCleanup(_delete_now, widget)
            self.assertEqual(self.shown_texts(widget), [])

    def test_a_rewritten_text_is_announced_on_show(self):
        number = NumberInput(0, 100, 1, 50)
        self.addCleanup(_delete_now, number)
        self.assertEqual(self.shown_texts(number, before='500'), ['50'])   # above the range
        decimal = DecimalInput(0.0, 1.0, 0.1, 2, 0.5)
        self.addCleanup(_delete_now, decimal)
        self.assertEqual(self.shown_texts(decimal, before='7'), ['0.50'])


if __name__ == '__main__':
    unittest.main()
