# Copyright 2026 Iblis Lin <iblis@apache.org>
# SPDX-License-Identifier: Apache-2.0
"""
ui/widgets/stat_input.py (#16, Task Z, #207): the statistics of the 修正 page over fomantic-qt's
`Input` with a label on each side.

fomantic-qt's harness owns the look (both labels, the seams, the error border, the icon
drawn at the device's pixel ratio). Pinned here is what the app relies on: the read-only
centred number that takes no focus and no typing, the icon that can be replaced, the unit label,
and the three checks every family has: the widget grows with the app's em, fits zh-TW text and
follows its layout. How the four sit on the page is tests/test_correction_label_stats.py.

Run:  QT_QPA_PLATFORM=offscreen ~/venv/whisper-nib-314/bin/python -m unittest tests.test_widgets_stat_input
"""
import os
import sys
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import sandboxed  # noqa: E402,F401
import unittest

REPO = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(REPO, 'src'))
os.environ.setdefault('QT_QPA_PLATFORM', 'offscreen')

from PySide6.QtCore import QCoreApplication, QEvent, Qt  # noqa: E402
from PySide6.QtGui import QColor, QIcon, QPixmap  # noqa: E402
from PySide6.QtTest import QTest  # noqa: E402
from PySide6.QtWidgets import QApplication, QVBoxLayout, QWidget  # noqa: E402

APP = QApplication.instance() or QApplication(sys.argv)

from fomantic_qt.input import Input  # noqa: E402
from test_fomantic_theme import run_probe  # noqa: E402
from whispernib.ui.widgets.stat_input import StatInput  # noqa: E402


def _delete_now(widget):
    widget.hide()
    widget.deleteLater()
    QCoreApplication.sendPostedEvents(None, QEvent.Type.DeferredDelete)


def icon_of(colour):
    pixmap = QPixmap(14, 14)
    pixmap.fill(QColor(colour))
    return QIcon(pixmap)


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


class Shape(unittest.TestCase):
    def test_it_is_fomantic_qts_input_with_a_label_on_each_side(self):
        s = shown(self, StatInput('min', icon_of('#000000')))
        self.assertIsInstance(s, Input)
        self.assertEqual((s.unit(), s.right_label_text), ('min', 'min'))
        self.assertTrue(s.has_label() and s.has_right_label())
        left, number, right = s.label_rect(), s.field_rect(), s.right_label_rect()
        self.assertEqual((left.right(), number.right()), (number.left(), right.left()))

    def test_the_number_is_read_only_centred_and_takes_no_focus(self):
        s = shown(self, StatInput('min', icon_of('#000000')))
        s.setText('12')
        self.assertEqual((s.text(), s.field.text()), ('12', '12'))
        self.assertTrue(s.field.isReadOnly())
        # across; the height of the line is the library's (AlignTop with a margin since fomantic-qt 0.24.0)
        self.assertEqual(s.field.alignment() & Qt.AlignHorizontal_Mask, Qt.AlignHCenter)
        self.assertEqual((s.focusPolicy(), s.field.focusPolicy()), (Qt.NoFocus, Qt.NoFocus))
        QTest.keyClicks(s.field, 'abc')
        self.assertEqual(s.field.text(), '12')

    def test_the_icon_can_be_replaced_and_the_label_keeps_its_width(self):
        s = shown(self, StatInput('min', icon_of('#000000')))
        width = s.label_rect().width()
        new = icon_of('#ff0000')
        s.set_icon(new)
        self.assertIs(s.label_icon, new)
        self.assertEqual(s.label_rect().width(), width)
        s.set_icon(None)
        self.assertTrue(s.label_icon.isNull())

    def test_the_number_floor_counts_both_labels_and_the_text(self):
        s = shown(self, StatInput('minutes', icon_of('#000000')))
        labels = s.label_width() + s.right_label_width()
        self.assertGreater(s.number_floor(0), labels)
        self.assertEqual(s.number_floor(50) - s.number_floor(0), 50)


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
                from PySide6.QtGui import QIcon
                from whispernib.ui.widgets.stat_input import StatInput
                s = StatInput('min', QIcon())
                print(s.sizeHint().width(), s.sizeHint().height(), s.number_floor(40))
            ''')
            sizes.append([int(x) for x in lines[0].split()])
        small, large = sizes
        for index, what in enumerate(('width', 'height', 'floor')):
            self.assertGreater(large[index], small[index], what)

    def test_a_zh_tw_unit_fits_its_label(self):
        s = shown(self, StatInput('錄音分鐘', icon_of('#000000')), width=400)
        advance = s.field.fontMetrics().horizontalAdvance('錄音分鐘')
        self.assertGreaterEqual(s.right_label_rect().width(), advance)
        self.assertLessEqual(s.right_label_rect().right(), s.width() + 1)

    def test_the_input_follows_its_layout_width(self):
        s = shown(self, StatInput('min', icon_of('#000000')), width=400)
        before = s.field_rect().width()
        s.window().resize(900, 240)
        APP.processEvents()
        self.assertAlmostEqual(s.field_rect().width() - before, 500, delta=1)


if __name__ == '__main__':
    unittest.main()
