# Copyright 2026 Iblis Lin <iblis@apache.org>
# SPDX-License-Identifier: Apache-2.0
"""
semantic_qt pieces of rc.5 item 3 / 4: the `ui basic button`, the `ui buttons` group of ACTIONS
(Buttons, not the state-choosing ButtonGroup) and the small basic label next to a field's title
(Field.set_badge, 「需要重新啟動」).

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

from PySide6.QtCore import Qt  # noqa: E402
from PySide6.QtGui import QColor, QFontInfo  # noqa: E402
from PySide6.QtWidgets import QApplication, QLabel, QPushButton, QWidget  # noqa: E402

APP = QApplication.instance() or QApplication(sys.argv)

from whisperwriter.ui.widgets.widget_lists import set_style, set_style_sheet  # noqa: E402  (GC-safe, #119)
from whisperwriter.semantic_qt import Buttons, Field, build_stylesheet, stylesheet, tokens  # noqa: E402
from whisperwriter.ui.widgets.toggle import Toggle  # noqa: E402


def themed():
    set_style(APP, 'Fusion')
    base = max(1, QFontInfo(APP.font()).pixelSize())
    set_style_sheet(APP, build_stylesheet(base))


def pixel(widget, x, y):
    return widget.grab().toImage().pixelColor(x, y)


class BasicButton(unittest.TestCase):
    def setUp(self):
        themed()
        self.addCleanup(set_style_sheet, APP, '')

    def test_tokens_are_fomantics_basic_button(self):
        # button.css .ui.basic.button
        self.assertEqual(tokens.BASIC_BUTTON_BORDER, 'rgba(34, 36, 38, 0.15)')
        self.assertEqual(tokens.BASIC_BUTTON_BORDER_HOVER, 'rgba(34, 36, 38, 0.35)')
        self.assertEqual(tokens.BASIC_BUTTON_HOVER_BACKGROUND, '#FFFFFF')
        self.assertEqual(tokens.BASIC_BUTTON_ACTIVE_BACKGROUND, '#F8F8F8')

    def test_the_stylesheet_has_the_variant_and_its_states(self):
        qss = build_stylesheet(17)
        variant = f'QPushButton[{stylesheet.VARIANT}="{stylesheet.BASIC_VARIANT}"]'
        for state in ('', ':hover', ':focus', ':pressed', ':disabled'):
            self.assertIn(variant + state, qss, state)

    def test_a_basic_button_is_transparent_not_grey(self):
        page = QWidget()
        page.setObjectName('page')
        page.setAttribute(Qt.WA_StyledBackground, True)
        page.setStyleSheet('#page { background: #FF00FF; }')
        grey = QPushButton('Reset', page)
        basic = QPushButton('Reset', page)
        basic.setProperty(stylesheet.VARIANT, stylesheet.BASIC_VARIANT)
        for b in (grey, basic):
            b.setFocusPolicy(Qt.NoFocus)     # :focus draws the hover colour
        grey.move(0, 0)
        basic.move(0, 80)
        page.resize(300, 200)
        page.show()
        APP.processEvents()
        self.assertEqual(pixel(grey, 6, 6), QColor(tokens.BUTTON_BACKGROUND))
        self.assertEqual(pixel(basic, 6, 6).alpha(), 0)       # nothing painted inside the ring
        ring = pixel(basic, 0, basic.height() // 2)          # the ring: rgba(34, 36, 38, .15)
        self.assertEqual(ring.alpha(), 38)
        for got, want in zip((ring.red(), ring.green(), ring.blue()), (34, 36, 38)):
            self.assertLessEqual(abs(got - want), 6)      # premultiplied rounding

    def test_a_basic_button_is_as_big_as_a_grey_one(self):
        grey, basic = QPushButton('還原成已儲存的設定'), QPushButton('還原成已儲存的設定')
        basic.setProperty(stylesheet.VARIANT, stylesheet.BASIC_VARIANT)
        for b in (grey, basic):
            b.show()
            b.ensurePolished()
        APP.processEvents()
        self.assertEqual(basic.sizeHint(), grey.sizeHint())
        self.assertEqual(basic.sizeHint().height(), grey.sizeHint().height())


class ActionButtons(unittest.TestCase):
    def test_positions_of_two_buttons(self):
        group = Buttons()
        apply_button, ok = QPushButton('套用'), QPushButton('確定')
        group.add_button(apply_button)
        group.add_button(ok)
        self.assertEqual(apply_button.property(stylesheet.GROUP_POSITION), 'first')
        self.assertEqual(ok.property(stylesheet.GROUP_POSITION), 'last')

    def test_positions_of_one_and_three(self):
        one = Buttons()
        a = one.add_button(QPushButton('a'))
        self.assertEqual(a.property(stylesheet.GROUP_POSITION), 'only')
        three = Buttons()
        parts = [three.add_button(QPushButton(t)) for t in 'xyz']
        self.assertEqual([p.property(stylesheet.GROUP_POSITION) for p in parts],
                         ['first', 'middle', 'last'])

    def test_the_buttons_touch_and_do_not_choose(self):
        group = Buttons()
        first = group.add_button(QPushButton('a'))
        second = group.add_button(QPushButton('b'))
        group.show()
        APP.processEvents()
        self.assertEqual(group.layout().spacing(), 0)
        self.assertEqual(first.geometry().right() + 1, second.geometry().left())
        self.assertFalse(first.isCheckable() or second.isCheckable())

    def test_buttons_keep_their_own_tab_stops(self):
        # unlike ButtonGroup (one stop for a state choice), actions are separate stops
        group = Buttons()
        first = group.add_button(QPushButton('a'))
        self.assertNotEqual(first.focusPolicy(), 0)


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
