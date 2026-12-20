# Copyright 2026 Iblis Lin <iblis@apache.org>
# SPDX-License-Identifier: Apache-2.0
"""
rc.5 item 2 (docs/semantic-gap.md): the states Fomantic defines that the live app was missing,
and the elements it lacked, each pinned by a test that RENDERS the widget (never by reading
the stylesheet text alone):

- input hover: `.ui.input > input:hover:not(:focus)` border rgba(34,36,38,.35) (input.css:106),
  for line edits, number inputs, textareas and plain text boxes; focus and error still win;
- disabled text boxes and lists dim like Fomantic's `opacity: .45`;
- the pressed toggle's label is `.95` black (checkbox.css `input:active ~ label`);
- a dropdown's current item is bold in its list (dropdown.css `.active.item`);
- the waveform dims when disabled (slider.css `.ui.disabled.slider`);
- a loading button (button.css `.ui.loading.button`): the text goes transparent, a ring with a
  rotating arc takes its place;
- the modal dimmer (dimmer.css): rgba(0,0,0,.85), faded in over 0.5 s behind a modal;
- the palette's text colour is Semantic's rgba(0,0,0,.87), not pure black.

Run:  QT_QPA_PLATFORM=offscreen ~/venv/whisper-writer/bin/python -m unittest tests.test_semantic_states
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
sys.path.insert(0, os.path.join(REPO, 'tests'))
os.environ.setdefault('QT_QPA_PLATFORM', 'offscreen')

# The pixel comparisons (e.g. LoadingButton) failed three times on 2026-12-08 only inside a
# loaded parallel run (load ~12) and never alone (13/13): tools/run_tests_parallel.py runs this
# module by itself after the parallel shards.
PARALLEL_SAFE = False

from PySide6.QtCore import QSize, Qt  # noqa: E402
from PySide6.QtGui import QColor, QPalette  # noqa: E402
from PySide6.QtWidgets import (  # noqa: E402
    QApplication, QListWidget, QPlainTextEdit, QPushButton, QWidget, QLineEdit,
)

APP = QApplication.instance() or QApplication(sys.argv)

from whisperwriter import semantic_qt as sq  # noqa: E402
from whisperwriter.ui.widgets.content_modal import ContentModal  # noqa: E402
from whisperwriter.semantic_qt.waveform import Waveform  # noqa: E402
from whisperwriter.semantic_qt import tokens  # noqa: E402
from whisperwriter.semantic_qt.form import qcolor  # noqa: E402
from test_theme import themed  # noqa: E402
from whisperwriter.ui import theme  # noqa: E402


def blend(top, bottom='#FFFFFF'):
    """CSS colour `top` (maybe rgba) over opaque `bottom`, as a QColor."""
    t, b = qcolor(top), qcolor(bottom)
    a = t.alphaF()
    return QColor(*(round(x * a + y * (1 - a)) for x, y in zip(t.getRgb()[:3], b.getRgb()[:3])))


def near(a, b, tolerance=3):
    return all(abs(x - y) <= tolerance for x, y in zip(a.getRgb()[:3], b.getRgb()[:3]))


def image(widget):
    widget.ensurePolished()
    return widget.grab().toImage()


def edge(widget, hovered=False):
    """The colour of the widget's left border, at mid height."""
    widget.setAttribute(Qt.WA_UnderMouse, hovered)
    widget.style().unpolish(widget)
    widget.style().polish(widget)
    img = image(widget)
    return img.pixelColor(0, img.height() // 2)


def darkest(img):
    best = 255 * 3
    for y in range(img.height()):
        for x in range(img.width()):
            c = img.pixelColor(x, y)
            best = min(best, c.red() + c.green() + c.blue())
    return best


class Themed(unittest.TestCase):
    def setUp(self):
        self.base_px = themed(self)

    def keep(self, widget, width=240):
        self.addCleanup(widget.deleteLater)
        widget.setFixedWidth(width)
        if isinstance(widget, QPlainTextEdit):
            widget.setFixedHeight(60)
        return widget


class InputHover(Themed):
    def inputs(self):
        return {
            'QLineEdit': QLineEdit('abc'),
            'NumberInput': sq.NumberInput(0, 10, 1, 5),
            'DecimalInput': sq.DecimalInput(0, 1, 0.1, 0.5, 1),
            'TextArea': sq.TextArea('abc', rows=2),
            'QPlainTextEdit': QPlainTextEdit('abc'),
        }

    def under(self, widget):
        """What the border is laid over: the field's white, except a plain text box's frame, which
        sits on the window colour."""
        if type(widget) is QPlainTextEdit:
            return APP.palette().color(QPalette.Window).name()
        return '#FFFFFF'

    def test_the_border_darkens_under_the_pointer(self):
        for name, widget in self.inputs().items():
            expected = blend(tokens.BORDER_HOVER, self.under(widget))
            self.keep(widget)
            at_rest = edge(widget, hovered=False)
            hovered = edge(widget, hovered=True)
            self.assertFalse(near(at_rest, hovered, 2), f'{name}: no hover look ({at_rest.name()})')
            self.assertTrue(near(hovered, expected), f'{name}: {hovered.name()} != {expected.name()}')

    def test_the_resting_border_is_unchanged(self):
        for name, widget in self.inputs().items():
            self.keep(widget)
            self.assertTrue(near(edge(widget), blend(tokens.BORDER, self.under(widget))), name)

    def test_the_error_look_wins_over_hover(self):
        for name, widget in self.inputs().items():
            self.keep(widget)
            sq.set_error_state(widget, True)
            self.assertTrue(near(edge(widget, hovered=True), blend(tokens.ERROR_BORDER, self.under(widget))), name)

    def test_focus_is_defined_after_hover_so_it_wins(self):
        sheet = theme.build_stylesheet(self.base_px)
        for selector in ('QLineEdit', 'QSpinBox', 'QPlainTextEdit'):
            self.assertIn(f'{selector}:hover', sheet)
            self.assertLess(sheet.index(f'{selector}:hover'), sheet.index(f'{selector}:focus'), selector)


def channel_sum(color):
    return color.red() + color.green() + color.blue()


class DisabledText(Themed):
    """Disabled text is DISABLED_TEXT (the .45 opacity of Fomantic's disabled controls laid over the
    text colour), the same as a disabled line edit, not Fusion's own grey."""

    def test_a_disabled_text_box_uses_the_theme_colour(self):
        box = self.keep(QPlainTextEdit('MMMM'))
        box.setEnabled(False)
        self.assertLess(abs(darkest(image(box)) - channel_sum(blend(tokens.DISABLED_TEXT))), 30)

    def test_a_disabled_list_uses_the_theme_colour(self):
        view = self.keep(QListWidget())
        view.addItem('MMMM')
        view.setFixedHeight(60)
        view.setEnabled(False)
        self.assertLess(abs(darkest(image(view)) - channel_sum(blend(tokens.DISABLED_TEXT))), 30)

    def test_the_line_edit_is_the_control(self):
        line = self.keep(QLineEdit('MMMM'))
        line.setEnabled(False)
        self.assertLess(abs(darkest(image(line)) - channel_sum(blend(tokens.DISABLED_TEXT))), 30)

    def test_list_rows_highlight_under_the_pointer_and_when_selected(self):
        sheet = theme.build_stylesheet(self.base_px)
        self.assertIn('QListWidget::item:hover', sheet)
        self.assertIn('QListWidget::item:selected', sheet)


class Palette(Themed):
    def test_text_is_semantic_black_not_pure_black(self):
        palette = APP.palette()
        want = qcolor(tokens.TEXT)
        for role in (QPalette.WindowText, QPalette.Text, QPalette.ButtonText):
            got = palette.color(role)
            self.assertEqual(got.getRgb(), want.getRgb(), role)

    def test_selected_text_uses_the_selection_colour(self):
        palette = APP.palette()
        self.assertEqual(palette.color(QPalette.Highlight).name(), QColor(tokens.SELECTION_BACKGROUND).name())
        self.assertEqual(palette.color(QPalette.HighlightedText).getRgb(), qcolor(tokens.TEXT).getRgb())


class TogglePressed(Themed):
    def test_the_label_text_is_strong_while_pressed(self):
        toggle = self.keep(sq.Toggle('Use api'))
        self.assertEqual(toggle.text_color(), tokens.TEXT)
        toggle.setDown(True)
        self.assertEqual(toggle.text_color(), tokens.TEXT_STRONG)
        toggle.setDown(False)
        toggle.setChecked(True)
        self.assertEqual(toggle.text_color(), tokens.TEXT_STRONG)

    def test_painting_follows_text_color(self):
        toggle = self.keep(sq.Toggle('MMMM'), width=200)
        rest = darkest(image(toggle))
        toggle.setDown(True)
        pressed = darkest(image(toggle))
        self.assertLess(pressed, rest, 'the pressed label is not darker')


class DropdownCurrentItem(Themed):
    def test_the_current_item_is_bold_in_the_list(self):
        box = self.keep(sq.Dropdown([('a', 'Alpha'), ('b', 'Beta'), ('c', 'Gamma')], 'b'))

        def bold(index):
            font = box.model().index(index, 0).data(Qt.FontRole)
            return bool(font is not None and font.bold())
        self.assertEqual([bold(0), bold(1), bold(2)], [False, True, False])
        box.set_value('c')
        self.assertEqual([bold(0), bold(1), bold(2)], [False, False, True])

    def test_new_items_keep_the_current_one_bold(self):
        box = self.keep(sq.Dropdown([('a', 'Alpha'), ('b', 'Beta')], 'a'))
        box.set_items([('a', 'Alpha'), ('b', 'Beta'), ('c', 'Gamma')])
        self.assertTrue(box.model().index(0, 0).data(Qt.FontRole).bold())
        self.assertFalse(box.model().index(2, 0).data(Qt.FontRole) is not None
                         and box.model().index(2, 0).data(Qt.FontRole).bold())

    def test_an_editable_dropdown_marks_no_item_it_does_not_match(self):
        box = self.keep(sq.Dropdown([('a', 'Alpha')], None, editable=True))
        box.setEditText('typed')
        font = box.model().index(0, 0).data(Qt.FontRole)
        self.assertFalse(font is not None and font.bold())


class DropdownEditableKeepsTyping(Themed):
    def test_marking_the_current_item_does_not_reset_the_typed_text(self):
        box = self.keep(sq.Dropdown([('a', 'Alpha')], 'zzz', editable=True))
        self.assertEqual(box.currentText(), 'zzz')
        self.assertEqual(box.value(), 'zzz')
        box.setEditText('typed')
        self.assertEqual(box.value(), 'typed')


class DropdownListRendering(Themed):
    def test_the_current_row_is_drawn_bolder_in_the_open_list(self):
        box = self.keep(sq.Dropdown([('a', 'MMMMMM'), ('b', 'MMMMMM')], 'b'), width=300)
        view = box.view()
        view.setFixedSize(300, 160)
        view.ensurePolished()

        def ink(row):
            rect = view.visualRect(box.model().index(row, 0))
            img = view.viewport().grab().toImage()
            total = 0
            for y in range(rect.top(), rect.bottom()):
                for x in range(rect.left(), rect.right()):
                    c = img.pixelColor(x, y)
                    total += 255 * 3 - (c.red() + c.green() + c.blue())
            return total
        self.assertGreater(ink(1), ink(0) * 1.05, 'the current row is not bolder')


class WaveformDisabled(Themed):
    def test_a_disabled_waveform_is_dimmed(self):
        wave = self.keep(Waveform(), width=240)
        wave.setPeaks([1.0] * 40)
        wave.setDuration(1000)
        wave.setFixedHeight(40)
        on = darkest(image(wave))
        wave.setEnabled(False)
        off = darkest(image(wave))
        self.assertGreater(off, on, 'the disabled waveform is as dark as the enabled one')


class LoadingButton(Themed):
    def button(self, text='Save'):
        b = QPushButton(text)
        self.addCleanup(b.deleteLater)
        b.setFixedSize(QSize(160, 44))
        return b

    def test_loading_hides_the_text_and_shows_a_spinner(self):
        a = self.button('Save')
        b = self.button('')
        for each in (a, b):
            sq.set_loading(each, True)
            each.show()
            each.findChild(sq.LoadingSpinner).set_phase(0.25)
            each.findChild(sq.LoadingSpinner).stop()
        APP.processEvents()
        self.assertEqual(image(a), image(b), 'the text of a loading button is still visible')
        self.assertTrue(sq.is_loading(a))

    def test_the_spinner_animates_for_600_ms_and_stops_when_loading_ends(self):
        b = self.button()
        sq.set_loading(b, True)
        b.show()
        spinner = b.findChild(sq.LoadingSpinner)
        self.assertEqual(spinner.animation.duration(), tokens.LOADER_MS)
        self.assertEqual(tokens.LOADER_MS, 600)
        self.assertEqual(spinner.animation.loopCount(), -1)
        self.assertEqual(spinner.animation.state(), spinner.animation.State.Running)
        sq.set_loading(b, False)
        APP.processEvents()
        self.assertFalse(sq.is_loading(b))
        self.assertIsNone(b.findChild(sq.LoadingSpinner))

    def test_the_button_keeps_its_size_and_is_not_disabled(self):
        b = QPushButton('Save')
        self.addCleanup(b.deleteLater)
        before = b.sizeHint()
        sq.set_loading(b, True)
        self.assertEqual(b.sizeHint(), before)
        self.assertTrue(b.isEnabled())

    def test_the_ring_is_drawn_in_the_variant_colours(self):
        grey, basic = self.button(), self.button()
        basic.setProperty('semantic', 'basic')
        for each in (grey, basic):
            sq.set_loading(each, True)
            each.show()
        self.assertEqual(grey.findChild(sq.LoadingSpinner).arc_color(), tokens.LOADER_ARC)
        self.assertEqual(basic.findChild(sq.LoadingSpinner).arc_color(), tokens.LOADER_ARC_BASIC)


class ModalDimmer(Themed):
    def window(self):
        w = QWidget()
        self.addCleanup(w.deleteLater)
        w.resize(400, 300)
        w.show()
        APP.processEvents()
        return w

    def dimmers(self, window):
        return window.findChildren(sq.Dimmer)

    def test_a_modal_dims_its_parent_window_and_removes_the_dimmer_on_close(self):
        w = self.window()
        m = ContentModal('標題', '內容', w)
        self.addCleanup(m.deleteLater)
        m.add_action('OK', 'accept', primary=True)
        self.assertEqual(self.dimmers(w), [])
        m.show()
        APP.processEvents()
        [dimmer] = self.dimmers(w)
        self.assertEqual(dimmer.geometry(), w.rect())
        m.close()
        APP.processEvents()
        self.assertEqual(self.dimmers(w), [])

    def test_the_dimmer_fades_in_over_500_ms_to_85_percent_black(self):
        self.assertEqual(tokens.DIMMER_FADE_MS, 500)
        self.assertEqual(tokens.DIMMER_BACKGROUND, 'rgba(0, 0, 0, 0.85)')
        w = self.window()
        m = ContentModal('標題', '', w)
        self.addCleanup(m.deleteLater)
        m.show()
        [dimmer] = self.dimmers(w)
        self.assertEqual(dimmer.animation.duration(), tokens.DIMMER_FADE_MS)
        dimmer.finish()
        self.assertAlmostEqual(dimmer.alpha(), 0.85, places=2)
        shot = w.grab().toImage().pixelColor(5, 5)       # the window's white under 85 % black
        self.assertTrue(near(shot, blend(tokens.DIMMER_BACKGROUND)), shot.name())

    def test_the_dimmer_follows_the_window_size(self):
        w = self.window()
        m = ContentModal('標題', '', w)
        self.addCleanup(m.deleteLater)
        m.show()
        w.resize(500, 350)
        APP.processEvents()
        [dimmer] = self.dimmers(w)
        self.assertEqual(dimmer.size(), w.size())
        m.close()

    def test_a_modal_without_a_parent_has_no_dimmer_and_no_error(self):
        m = ContentModal('標題', '')
        self.addCleanup(m.deleteLater)
        m.show()
        APP.processEvents()
        m.close()

    def test_a_modal_over_a_hidden_window_does_not_dim_it(self):
        w = QWidget()
        self.addCleanup(w.deleteLater)
        m = ContentModal('標題', '', w)
        self.addCleanup(m.deleteLater)
        m.show()
        self.assertEqual(self.dimmers(w), [])
        m.close()


if __name__ == '__main__':
    unittest.main()
