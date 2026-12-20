# Copyright 2026 Iblis Lin <iblis@apache.org>
# SPDX-License-Identifier: Apache-2.0
"""
semantic_qt piece of rc.5 item 3 / 4: the small basic label next to a field's title
(Field.set_badge, 「需要重新啟動」). The buttons moved to ui/widgets/buttons.py (#199, tests/test_widgets_buttons.py).

Run:  QT_QPA_PLATFORM=offscreen ~/venv/whisper-writer/bin/python -m unittest tests.test_semantic_actions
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

from PySide6.QtGui import QFontInfo  # noqa: E402
from PySide6.QtWidgets import QApplication, QLabel  # noqa: E402

APP = QApplication.instance() or QApplication(sys.argv)

from whisperwriter.ui.widgets.widget_lists import set_style, set_style_sheet  # noqa: E402  (GC-safe, #119)
from whisperwriter.semantic_qt import Field, build_stylesheet, stylesheet  # noqa: E402
from whisperwriter.ui.widgets.toggle import Toggle  # noqa: E402


def themed():
    set_style(APP, 'Fusion')
    base = max(1, QFontInfo(APP.font()).pixelSize())
    set_style_sheet(APP, build_stylesheet(base))


def pixel(widget, x, y):
    return widget.grab().toImage().pixelColor(x, y)


class FieldBadge(unittest.TestCase):
    def test_a_labelled_field_shows_the_badge_beside_its_title(self):
        field = Field('Input method', QLabel('control'))
        self.assertIsNone(field.badge_text())
        field.set_badge('Restart required')
        field.resize(400, 120)
        field.show()
        APP.processEvents()
        self.assertEqual(field.badge_text(), 'Restart required')
        label_box, badge_box = field.label.geometry(), field.badge.geometry()
        self.assertGreater(badge_box.left(), label_box.left())
        self.assertEqual(label_box.center().y() // 4, badge_box.center().y() // 4)   # one row

    def test_a_toggle_field_shows_it_after_the_switch(self):
        field = Field(None, Toggle('Use API', False), stretch_control=False)
        field.set_badge('Restart required')
        field.resize(400, 80)
        field.show()
        APP.processEvents()
        self.assertGreater(field.badge.geometry().left(), field.control.geometry().right())

    def test_clearing_it_hides_it(self):
        field = Field('x', QLabel('c'))
        field.set_badge('Restart required')
        field.set_badge('')
        self.assertIsNone(field.badge_text())
        self.assertTrue(field.badge is None or field.badge.isHidden())

    def test_the_badge_is_a_styled_label(self):
        field = Field('x', QLabel('c'))
        field.set_badge('Restart required')
        self.assertEqual(field.badge.property(stylesheet.ROLE), 'field-badge')
        self.assertIn('QLabel[semanticRole="field-badge"]', build_stylesheet(17))


if __name__ == '__main__':
    unittest.main()
