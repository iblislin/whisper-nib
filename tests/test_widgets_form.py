# Copyright 2026 Iblis Lin <iblis@apache.org>
# SPDX-License-Identifier: Apache-2.0
"""
ui/widgets/form.py (#16, Task F4): the form field over fomantic-qt's `FormField`.

fomantic-qt owns the label (font, weight, the red label of the error state), the pointing prompt
with its scale-in and scale-out, the label row's widgets, the field with no label and the
control that follows its width; none of that is tested again here. What stays pinned is what the
app adds or relies on: the error state of a stylesheet control, the one description as the
tooltip of the label and the control, the field greyed with its reason, the gate, the hint under
the control, the strip at the left edge, the badge and the companions, the buttons beside the
control that wrap under it, and the three checks every family has: the widget grows with the
app's em, fits zh-TW text and follows its layout.

Run:  QT_QPA_PLATFORM=offscreen ~/venv/whisper-nib-314/bin/python -m unittest tests.test_widgets_form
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
from PySide6.QtGui import QFontMetricsF  # noqa: E402
from PySide6.QtWidgets import QApplication, QLineEdit, QVBoxLayout, QWidget  # noqa: E402

APP = QApplication.instance() or QApplication(sys.argv)

from fomantic_qt.label import Label  # noqa: E402
from test_fomantic_theme import run_probe  # noqa: E402
from wait_support import assert_within  # noqa: E402
from whisperwriter.ui import tokens  # noqa: E402
from whisperwriter.ui.widgets.buttons import Button  # noqa: E402
from whisperwriter.ui.widgets.form import Field  # noqa: E402
from whisperwriter.ui.widgets.form_state import has_error_state  # noqa: E402
from whisperwriter.ui.widgets.inputs import TextInput  # noqa: E402
from whisperwriter.ui.widgets.toggle import Toggle  # noqa: E402


def _delete_now(widget):
    widget.hide()
    widget.deleteLater()
    QCoreApplication.sendPostedEvents(None, QEvent.Type.DeferredDelete)


def shown(testcase, field, width=420, height=300):
    """`field` in a host of `width`, shown; the host is deleted at the end of the test."""
    host = QWidget()
    testcase.addCleanup(_delete_now, host)
    box = QVBoxLayout(host)
    box.addWidget(field)
    box.addStretch(1)
    host.resize(width, height)
    host.show()
    APP.processEvents()
    return field


class Errors(unittest.TestCase):
    def test_the_error_state_of_a_stylesheet_control_and_the_prompt(self):
        edit = QLineEdit()
        field = shown(self, Field('Base url', edit, 'help'))
        field.set_error('網址要以 http:// 或 https:// 開頭')
        self.assertTrue(has_error_state(edit))
        self.assertEqual(field.error(), '網址要以 http:// 或 https:// 開頭')
        self.assertEqual(field.form.prompt_text, '網址要以 http:// 或 https:// 開頭')
        field.set_error(None)
        self.assertFalse(has_error_state(edit))
        self.assertEqual(field.error(), '')
        assert_within(self, lambda: field.form.prompt_text is None, 'the prompt has scaled out')

    def test_the_prompt_sits_right_under_the_control_and_the_hint_below_it(self):
        field = shown(self, Field('Base url', QLineEdit(), 'help'))
        field.set_hint('what the choice means')
        field.set_error('bad')
        assert_within(self, lambda: field.form.prompt_phase() == 'shown', 'the prompt is in')
        form = field.form
        self.assertGreaterEqual(form.prompt_rect().top(), form.input_rect().bottom())
        self.assertGreaterEqual(field.hint_label.y(), form.y() + form.prompt_rect().bottom())

    def test_a_fomantic_control_gets_its_error_through_apply_error_state(self):
        text = TextInput('x')
        field = shown(self, Field('Base url', text))
        field.set_error('bad')
        self.assertTrue(has_error_state(text))
        self.assertTrue(text.error, 'fomantic-qt Input draws its own error colours')
        field.set_error(None)
        self.assertFalse(text.error)


class Help(unittest.TestCase):
    def test_the_description_is_the_tooltip_of_the_label_and_the_control(self):
        edit = QLineEdit()
        field = Field('Label', edit, 'what it does')
        self.addCleanup(field.deleteLater)
        self.assertIn('what it does', edit.toolTip())
        self.assertIn('what it does', field.form.toolTip())      # over the label
        field.set_description('other')
        self.assertIn('other', edit.toolTip())
        self.assertEqual(field.description(), 'other')

    def test_disable_with_reason_keeps_the_value_and_says_why(self):
        edit = QLineEdit('kept')
        field = shown(self, Field('Label', edit, 'help'))
        field.set_enabled_with_reason(False, '只對中文有作用')
        self.assertFalse(edit.isEnabled())
        self.assertFalse(field.form.isEnabled())
        self.assertIn('只對中文有作用', edit.toolTip())
        self.assertIn('只對中文有作用', field.form.toolTip())
        self.assertEqual(edit.text(), 'kept')
        field.set_enabled_with_reason(True)
        self.assertTrue(edit.isEnabled())
        self.assertNotIn('只對中文有作用', edit.toolTip())

    def test_a_disabled_field_greys_its_label(self):
        # fomantic-qt 0.13.0 fades a disabled FormField (field .45, label .2025), so the field
        # adds nothing for the label
        field = shown(self, Field('Label', QLineEdit()))
        rect = field.form.label_rect().toRect()

        def darkest():
            image = field.form.grab(rect).toImage()
            return min(image.pixelColor(x, y).lightness()
                       for x in range(image.width()) for y in range(image.height()))

        enabled = darkest()
        self.assertLess(enabled, 80, 'control: the label has dark ink')
        field.set_enabled_with_reason(False, 'because')
        self.assertGreater(darkest(), enabled + 100)

    def test_the_gate_keeps_the_control_off_while_it_says_so(self):
        edit = QLineEdit()
        field = shown(self, Field('Label', edit))
        gate = {'open': False}
        field.set_control_gate(lambda: gate['open'])
        self.assertFalse(edit.isEnabled())
        field.set_enabled_with_reason(False, 'x')
        field.set_enabled_with_reason(True)
        self.assertFalse(edit.isEnabled(), 'the gate still says no')
        gate['open'] = True
        field.refresh_enabled()
        self.assertTrue(edit.isEnabled())

    def test_the_hint_is_hidden_when_empty(self):
        field = shown(self, Field('Label', QLineEdit()))
        self.assertTrue(field.hint_label.isHidden())
        field.set_hint('says what it means')
        self.assertFalse(field.hint_label.isHidden())
        self.assertEqual(field.hint(), 'says what it means')
        field.set_hint('')
        self.assertTrue(field.hint_label.isHidden())

    def test_notes_and_lines_follow_the_hint_in_call_order(self):
        field = shown(self, Field('Label', QLineEdit()))
        field.set_hint('hint')
        note = field.add_note()
        line = field.add_line(QWidget())
        layout = field.layout()
        order = [layout.itemAt(i).widget() for i in range(layout.count())]
        self.assertEqual(order[1:], [field.hint_label, note, line])


class Strip(unittest.TestCase):
    def test_the_bar_is_a_colour_strip_on_the_left_edge_until_removed(self):
        field = shown(self, Field('Label', QLineEdit(), ''), width=300, height=120)
        self.assertIsNone(field.bar_colour())
        field.set_bar(tokens.ORANGE)
        self.assertEqual(field.bar_colour(), tokens.ORANGE)
        image = field.grab().toImage()
        self.assertEqual(image.pixelColor(0, field.height() // 2).name().upper(),
                         tokens.ORANGE.upper(), 'the bar starts at the left edge')
        field.set_bar(None)
        self.assertIsNone(field.bar_colour())

    def test_the_control_area_is_at_least_min_control_height(self):
        toggle = Toggle('x')
        field = shown(self, Field(None, toggle, '', min_control_height=60, stretch_control=False))
        self.assertGreaterEqual(field.body.height(), 60)
        self.assertGreaterEqual(field.form.input_rect().height(), 60)


class Badge(unittest.TestCase):
    def test_a_labelled_field_shows_the_badge_after_its_title(self):
        field = Field('Input method', QLineEdit())
        self.assertIsNone(field.badge_text())
        field.set_badge('Restart required')
        shown(self, field, width=400, height=120)
        self.assertEqual(field.badge_text(), 'Restart required')
        self.assertEqual(field.form.label_widgets(), [field.badge])
        self.assertIsInstance(field.badge, Label)
        self.assertEqual(field.badge.variant['colour'], 'orange')
        self.assertTrue(field.badge.variant['basic'])
        self.assertLess(field.badge.geometry().bottom(), field.form.input_rect().top() + 1)

    def test_a_toggle_field_shows_it_after_the_switch(self):
        field = Field(None, Toggle('Use API', False), stretch_control=False)
        field.set_badge('Restart required')
        shown(self, field, width=400, height=80)
        self.assertGreater(field.badge.geometry().left(), field.control.geometry().right())
        self.assertEqual(field.form.label_widgets(), [], 'no label row to put it in')

    def test_clearing_it_removes_it(self):
        for label in ('x', None):
            with self.subTest(label=label):
                field = shown(self, Field(label, Toggle('c') if label is None else QLineEdit()))
                field.set_badge('Restart required')
                field.set_badge('')
                self.assertIsNone(field.badge_text())
                self.assertIsNone(field.badge)
                self.assertEqual(field.form.label_widgets(), [])

    def test_it_is_set_again_with_new_text(self):
        field = shown(self, Field('x', QLineEdit()))
        field.set_badge('one')
        badge = field.badge
        field.set_badge('two')
        self.assertIs(field.badge, badge)
        self.assertEqual(field.badge_text(), 'two')


class Companions(unittest.TestCase):
    def test_a_title_companion_is_at_the_right_end_of_the_label_row(self):
        toggle = Toggle('不限')
        field = Field('Max duration', QLineEdit())
        self.assertIs(field.add_title_companion(toggle), toggle)
        shown(self, field, width=420)
        self.assertEqual(field.form.label_widgets(), [toggle])
        self.assertIs(toggle.parentWidget(), field.form)
        self.assertEqual(toggle.geometry().right() + 1, field.form.width())
        self.assertLess(toggle.geometry().top(), field.form.input_rect().top())
        self.assertIn(toggle, field.companions)

    def test_a_title_companion_of_a_field_with_no_title_is_a_plain_companion(self):
        field = Field(None, Toggle('x'), stretch_control=False)
        companion = field.add_title_companion(Toggle('y'))
        shown(self, field)
        self.assertEqual(field.form.label_widgets(), [])
        self.assertGreater(companion.geometry().left(), field.control.geometry().right())

    def test_a_companion_is_greyed_with_the_field_and_shares_its_tooltip(self):
        field = Field('Label', QLineEdit(), 'help')
        companion = field.add_title_companion(Toggle('y'))
        field.add_companion(QWidget())
        shown(self, field)
        field.set_enabled_with_reason(False, 'because')
        self.assertFalse(companion.isEnabled())
        self.assertIn('help', companion.toolTip())
        self.assertIn('because', companion.toolTip())


class Beside(unittest.TestCase):
    def test_the_buttons_follow_the_control_while_both_fit_and_wrap_under_it_when_not(self):
        control = QLineEdit()
        field = Field('Label', control, stretch_control=False)
        button = Button('試聽')
        field.add_action_button(button)
        self.assertEqual(field.action_buttons, [button])
        shown(self, field, width=600)
        self.assertAlmostEqual(button.mapTo(field, button.rect().center()).y(),
                               control.mapTo(field, control.rect().center()).y(), delta=2,
                               msg='one row')
        wide_height = field.height()
        field.window().resize(120, 300)
        APP.processEvents()
        self.assertGreater(button.mapTo(field, button.rect().topLeft()).y(),
                           control.mapTo(field, control.rect().bottomLeft()).y() - 1,
                           'wrapped under the control')
        self.assertLessEqual(button.mapTo(field, button.rect().topRight()).x(), field.width())
        self.assertGreater(field.form.heightForWidth(100), wide_height - 40,
                           'the field is taller when it wraps')

    def test_a_field_with_buttons_never_asks_for_more_than_its_control_or_buttons(self):
        field = Field('Label', QLineEdit(), stretch_control=False)
        field.add_action_button(Button('試聽'))
        alone = Field('Label', QLineEdit(), stretch_control=False)
        self.addCleanup(field.deleteLater)
        self.addCleanup(alone.deleteLater)
        self.assertLess(field.minimumSizeHint().width(),
                        alone.minimumSizeHint().width() + field.action_buttons[0].sizeHint().width())


class ReviewFocus(unittest.TestCase):
    """The checks every family of #16 makes (the plan's Review Focus 1 to 3)."""

    def test_the_field_grows_with_the_app_font(self):
        sizes = []
        for em in (14, 17):
            lines = run_probe(f'''
                import fomantic_qt
                fomantic_qt.configure(em_px={em}.0)
                font = app.font()
                font.setPixelSize({em})
                app.setFont(font)
                from whisperwriter.ui.widgets.form import Field
                from whisperwriter.ui.widgets.inputs import TextInput
                f = Field('Base URL', TextInput('x'))
                print(f.sizeHint().width(), f.sizeHint().height(), f.minimumSizeHint().width())
            ''')
            sizes.append([int(x) for x in lines[0].split()])
        small, large = sizes
        for index, what in enumerate(('width', 'height', 'minimum width')):
            self.assertGreater(large[index], small[index], what)

    def test_the_field_fits_zh_tw_text(self):
        for title in ('最短錄音長度', '錄音裝置（系統預設）'):
            field = shown(self, Field(title, TextInput('x')), width=320)
            lines = field.form.label_lines()
            self.assertEqual(lines, [title], 'one line: not cut and not wrapped')
            metrics = QFontMetricsF(field.form.font())
            self.assertLessEqual(metrics.horizontalAdvance(title), field.form.width() * 1.5)
            self.assertLessEqual(field.form.label_rect().right(), field.form.width())

    def test_the_field_follows_its_layout_width(self):
        field = shown(self, Field('Base URL', TextInput('x')), width=400)
        before = field.form.input_rect().width()
        field.window().resize(900, 300)
        APP.processEvents()
        self.assertAlmostEqual(field.form.input_rect().width() - before, 500, delta=1)
        self.assertAlmostEqual(field.control.width() - before, 500, delta=1)


class Names(unittest.TestCase):
    def test_label_text_is_none_for_a_field_that_carries_its_own_label(self):
        self.assertIsNone(Field(None, Toggle('x')).label_text())
        self.assertEqual(Field('Title', QLineEdit()).label_text(), 'Title')
        self.assertFalse(Field(None, Toggle('x')).has_label())


if __name__ == '__main__':
    unittest.main()
