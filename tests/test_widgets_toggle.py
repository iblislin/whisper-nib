# Copyright 2026 Iblis Lin <iblis@apache.org>
# SPDX-License-Identifier: Apache-2.0
"""
#198 (#16, Task F1): the toggle is fomantic-qt's `Checkbox(variant="toggle")` behind the adapter
`ui/widgets/toggle.py`. fomantic-qt owns the values (colours, sizes, the 300 ms slide, hover and
focus looks, the faded disabled state) and verifies them against Fomantic-UI 2.9.4; these tests
pin what the APP relies on: the call shape, the keys and signals, a disabled toggle, a change made
while hidden, the list editor's toggle cells, and the three review checks of the adoption plan
(the app font, zh-TW text, a window that resizes).

The checks that need a root em of the app's font run in their own interpreter (`run_probe`): the
fomantic-qt configuration is process-wide and frozen by the first widget.

Run: QT_QPA_PLATFORM=offscreen ~/venv/whisper-nib-314/bin/python -m unittest tests.test_widgets_toggle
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

from fomantic_qt.checkbox import Checkbox  # noqa: E402
from PySide6.QtCore import QAbstractAnimation, QPoint, QRectF, Qt  # noqa: E402
from PySide6.QtGui import QColor, QImage, QPainter  # noqa: E402
from PySide6.QtTest import QTest  # noqa: E402
from PySide6.QtWidgets import QApplication, QVBoxLayout, QWidget  # noqa: E402

APP = QApplication.instance() or QApplication(sys.argv)

from test_fomantic_theme import run_probe  # noqa: E402
from whisperwriter.ui.widgets.list_editor import Column, ListEditor, TOGGLE  # noqa: E402
from whisperwriter.ui.widgets.toggle import Toggle, paint_toggle, toggle_size  # noqa: E402


class ToggleCase(unittest.TestCase):
    def make(self, text='Use api', checked=False, show=True):
        toggle = Toggle(text, checked)
        self.addCleanup(toggle.deleteLater)
        self.toggled = []
        toggle.toggled.connect(self.toggled.append)
        if show:
            toggle.show()
            APP.processEvents()
        return toggle

    def click(self, toggle, x=None):
        QTest.mouseClick(toggle, Qt.LeftButton, Qt.NoModifier,
                         QPoint(5 if x is None else x, toggle.height() // 2))


class Keys(ToggleCase):
    def test_space_toggles_and_emits_toggled(self):
        toggle = self.make()
        toggle.setFocus()
        self.assertTrue(toggle.hasFocus(), 'control: the toggle can take the focus')
        QTest.keyClick(toggle, Qt.Key_Space)
        self.assertTrue(toggle.isChecked())
        self.assertEqual(self.toggled, [True])
        QTest.keyClick(toggle, Qt.Key_Space)
        self.assertFalse(toggle.isChecked())
        self.assertEqual(self.toggled, [True, False])

    def test_enter_is_not_taken_so_the_window_default_button_gets_it(self):
        # fomantic-qt's checkbox toggles on Enter too; in the app Enter presses OK (the settings
        # window's spec), as with a QCheckBox
        from PySide6.QtGui import QKeyEvent
        toggle = self.make()
        toggle.setFocus()
        for key in (Qt.Key_Return, Qt.Key_Enter):
            event = QKeyEvent(QKeyEvent.KeyPress, key, Qt.NoModifier)
            event.setAccepted(True)
            APP.sendEvent(toggle, event)
            self.assertFalse(event.isAccepted(), key)
        self.assertFalse(toggle.isChecked())
        self.assertEqual(self.toggled, [])
        QTest.keyClick(toggle, Qt.Key_Space)
        self.assertTrue(toggle.isChecked(), 'control: Space does toggle')

    def test_the_toggle_is_a_tab_stop(self):
        self.assertTrue(self.make().focusPolicy() & Qt.TabFocus)


class Clicks(ToggleCase):
    def test_label_click_toggles(self):
        toggle = self.make('A label that is long enough to click on')
        label_x = toggle.width() - 6                    # far right of the lane: on the label
        self.assertGreater(label_x, toggle_size().width(), 'control: the point is past the lane')
        self.click(toggle, label_x)
        self.assertTrue(toggle.isChecked())
        self.assertEqual(self.toggled, [True])

    def test_a_click_on_the_lane_toggles_and_back(self):
        toggle = self.make()
        self.click(toggle)
        self.click(toggle)
        self.assertEqual(self.toggled, [True, False])

    def test_toggled_comes_once_for_each_way_of_changing_it(self):
        """fomantic-qt #27 (fixed in 0.8.1): a click and a key used to emit `stateChanged` only,
        and every settings field listens to `toggled`."""
        toggle = self.make()
        toggle.setFocus()
        self.click(toggle)
        QTest.keyClick(toggle, Qt.Key_Space)
        toggle.setChecked(True)
        toggle.setChecked(True)                         # no change: no signal
        self.assertEqual(self.toggled, [True, False, True])

    def test_disabled_toggle_takes_no_click(self):
        toggle = self.make(checked=False)
        toggle.setEnabled(False)
        self.click(toggle)
        toggle.setFocus()
        QTest.keyClick(toggle, Qt.Key_Space)
        self.assertFalse(toggle.isChecked())
        self.assertEqual(self.toggled, [])


class CallShape(ToggleCase):
    def test_the_constructor_takes_text_and_checked(self):
        toggle = self.make('Use api', True, show=False)
        self.assertEqual(toggle.text(), 'Use api')
        self.assertTrue(toggle.isChecked())
        self.assertEqual(self.toggled, [], 'the initial state is not a change')
        self.assertFalse(self.make().isChecked(), 'control: unchecked is the default')
        self.assertTrue(Toggle(checked=True).isChecked(), 'checked can be named')

    def test_a_toggle_made_checked_starts_with_the_knob_on_the_right(self):
        on, off = self.make(checked=True, show=False), self.make(show=False)
        self.assertGreater(on.frame_values()['mark-left'], off.frame_values()['mark-left'] + 20)


class Sliding(ToggleCase):
    def running(self, toggle):
        return any(t.anim.state() == QAbstractAnimation.Running for t in toggle.tracks())

    def test_a_change_made_while_hidden_takes_effect_at_once(self):
        toggle = self.make(show=False)
        rest = toggle.frame_values()['mark-left']
        toggle.setChecked(True)
        self.assertFalse(self.running(toggle), 'a hidden toggle has nothing to slide for')
        self.assertGreater(toggle.frame_values()['mark-left'], rest + 20)

    def test_a_change_made_while_shown_slides(self):
        toggle = self.make()
        self.click(toggle)
        self.assertTrue(self.running(toggle), 'control: a shown toggle does slide')
        self.assertEqual(toggle.tracks()[-1].spec['property'], 'left')
        slide = toggle.tracks()[-1].anim
        self.assertEqual(slide.duration(), 300)


def cell_image(editor, row, column):
    """The painted pixels of one cell of the editor's view."""
    view = editor.view
    item = view.topLevelItem(row)
    rect = view.visualItemRect(item)
    x = view.header().sectionViewportPosition(column)
    width = view.header().sectionSize(column)
    return view.viewport().grab().toImage().copy(x, rect.y(), width, rect.height())


class ListEditorCells(unittest.TestCase):
    def editor(self, rows):
        editor = ListEditor(
            columns=[Column('a'), Column('loose', kind=TOGGLE)],
            parse=lambda text: [(part, flag) for part, flag in rows],
            serialise=lambda parsed: ','.join(('~' if flag else '') + a for a, flag in parsed))
        self.addCleanup(editor.deleteLater)
        editor.set_text('x')
        editor.resize(500, 300)
        editor.show()
        APP.processEvents()
        return editor

    def test_list_editor_toggle_cell_paints_on_and_off_differently(self):
        editor = self.editor([('on', True), ('off', False)])
        self.assertEqual(editor.rows(), [('on', True), ('off', False)], 'control: both rows exist')
        on, off = cell_image(editor, 0, 1), cell_image(editor, 1, 1)
        self.assertNotEqual(on, off)
        # the on lane is PRIMARY blue at the left of the lane, away from the knob
        lane = toggle_size()
        cx, cy = on.width() // 2, on.height() // 2
        probe = QPoint(cx - int(lane.width() / 2) + 12, cy)
        blue = on.pixelColor(probe)
        for got, want in zip((blue.red(), blue.green(), blue.blue()), (0x21, 0x85, 0xd0)):
            self.assertAlmostEqual(got, want, delta=4)
        grey = off.pixelColor(QPoint(cx + int(lane.width() / 2) - 12, cy))
        self.assertGreater(grey.red(), 200)         # the off lane is a pale grey

    def test_a_click_on_the_cell_flips_it(self):
        editor = self.editor([('a', False)])
        view = editor.view
        rect = view.visualItemRect(view.topLevelItem(0))
        x = view.header().sectionViewportPosition(1) + view.header().sectionSize(1) // 2
        QTest.mouseClick(view.viewport(), Qt.LeftButton, Qt.NoModifier, QPoint(x, rect.center().y()))
        self.assertEqual(editor.rows(), [('a', True)])

    def test_the_rows_are_taller_than_the_lane(self):
        editor = self.editor([('a', False)])
        self.assertGreaterEqual(editor.row_height(), toggle_size().height() + 6)

    def test_a_disabled_editor_paints_a_faded_lane(self):
        editor = self.editor([('a', True)])
        enabled = cell_image(editor, 0, 1)
        editor.setEnabled(False)
        APP.processEvents()
        disabled = cell_image(editor, 0, 1)
        centre = QPoint(enabled.width() // 2 - int(toggle_size().width() / 2) + 6, enabled.height() // 2)
        self.assertGreater(disabled.pixelColor(centre).red(), enabled.pixelColor(centre).red() + 40)


class PaintToggleIsFomanticQts(unittest.TestCase):
    def test_a_painted_toggle_is_a_lane_of_the_toggle_size(self):
        size = toggle_size()
        image = QImage(int(size.width()) + 8, int(size.height()) + 8, QImage.Format_ARGB32_Premultiplied)
        image.fill(QColor('white'))
        painter = QPainter(image)
        paint_toggle(painter, QRectF(0, 0, image.width(), image.height()), True)
        painter.end()
        self.assertNotEqual(image.pixelColor(image.width() // 2, image.height() // 2), QColor('white'))
        self.assertEqual(image.pixelColor(1, 1), QColor('white'), 'control: the corner is outside the lane')


class TheAppFont(unittest.TestCase):
    """The three review checks of the adoption plan, with the app's font (13 pt, zh-TW fallback)
    given to fomantic-qt by `apply_theme`, against fomantic-qt's own 14 px default."""

    PROBE = '''
        {setup}
        from PySide6.QtGui import QFontMetricsF
        from whisperwriter.ui.widgets.toggle import Toggle
        text = {text!r}
        toggle = Toggle(text)
        hint = toggle.sizeHint()
        toggle.resize(hint)
        advance = QFontMetricsF(toggle.font()).horizontalAdvance(text)
        print(hint.width(), hint.height(), toggle.font().pixelSize(), advance,
              hint.width() - toggle._label_x())
    '''

    def probe(self, themed, text):
        setup = 'from whisperwriter.ui import theme; theme.apply_theme(app)' if themed else ''
        out = run_probe(self.PROBE.format(setup=setup, text=text))
        return [float(v) for v in out[-1].split()]

    def test_toggle_grows_with_the_app_font(self):
        default = self.probe(False, 'Use api')
        themed = self.probe(True, 'Use api')
        self.assertEqual(default[2], 14, 'control: fomantic-qt alone is at its 14 px')
        self.assertGreater(themed[2], 14)
        self.assertGreater(themed[0], default[0])
        self.assertGreater(themed[1], default[1])

    def test_toggle_fits_zh_tw_text(self):
        text = '只用於目前的模型，錄音後自動送出文字'
        width, height, pixel, advance, content = self.probe(True, text)
        self.assertGreater(pixel, 14)
        self.assertGreater(advance, 8 * pixel, 'control: a long Chinese label')
        self.assertLessEqual(advance, content + 1)      # the label rectangle holds the text

    def test_toggle_height_holds_a_line_of_zh_tw_text(self):
        # the label may be taller than the lane (a CJK fallback font): the widget grows with it
        width, height, pixel, advance, content = self.probe(True, '錄音 Beta gy')
        self.assertGreaterEqual(height, pixel * 1.2)

    @unittest.skip('a toggle has an intrinsic width (the lane plus its label): it never stretches '
                   'with its layout, so there is no layout width to follow (review focus 3)')
    def test_toggle_follows_its_layout_width(self):
        pass

    def test_a_toggle_keeps_its_size_when_the_layout_grows(self):
        host = QWidget()
        self.addCleanup(host.deleteLater)
        layout = QVBoxLayout(host)
        toggle = Toggle('Use api')
        layout.addWidget(toggle, 0, Qt.AlignLeft)
        host.resize(400, 100)
        host.show()
        APP.processEvents()
        narrow = toggle.width()
        host.resize(900, 100)
        APP.processEvents()
        self.assertEqual(toggle.width(), narrow)
        top, right, bottom, left = toggle.margins()
        self.assertEqual(toggle.width(), toggle.sizeHint().width() + left + right)


class InkMargin(unittest.TestCase):
    """fomantic-qt 0.12.0 gives a toggle an ink margin (the knob hangs 0.05rem left of the lane
    and has a shadow); the adapter keeps it out of the layouts: the label box lines up with the
    column and the row is as tall as before."""

    def column(self, *fields, width=300):
        host = QWidget()
        self.addCleanup(host.deleteLater)
        layout = QVBoxLayout(host)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(0)
        for field in fields:
            layout.addWidget(field)
        host.resize(width, 10)
        host.show()
        APP.processEvents()
        return host

    def box_left(self, widget, host):
        left = widget.box_rect().left() if hasattr(widget, 'margins') and widget.margins()[3] else 0
        return widget.mapTo(host, QPoint(0, 0)).x() + left

    def test_the_toggle_has_an_ink_margin(self):
        toggle = Toggle('Use api')
        self.addCleanup(toggle.deleteLater)
        self.assertEqual(len(toggle.margins()), 4)
        self.assertGreater(toggle.margins()[3], 0, 'control: fomantic-qt 0.12.0 holds room for the knob')

    def test_the_size_hint_is_the_label_box_not_the_margin(self):
        toggle = Toggle('Use api')
        self.addCleanup(toggle.deleteLater)
        top, right, bottom, left = toggle.margins()
        base = Checkbox.sizeHint(toggle)
        self.assertEqual((toggle.sizeHint().width(), toggle.sizeHint().height()),
                         (base.width() - left - right, base.height() - top - bottom))
        self.assertEqual(toggle.minimumSizeHint(), toggle.sizeHint())

    def test_the_label_box_lines_up_with_the_inputs_above_and_below(self):
        from whisperwriter.ui.widgets.inputs import TextInput
        from whisperwriter.ui.widgets.form import Field
        toggle = Toggle('Use api', True)
        upper, lower = Field('Name', TextInput('abc')), Field('Address', TextInput('x'))
        row = Field(None, toggle)
        host = self.column(upper, row, lower)
        self.assertEqual(self.box_left(toggle, host), upper.control.mapTo(host, QPoint(0, 0)).x())
        self.assertEqual(self.box_left(toggle, host), lower.control.mapTo(host, QPoint(0, 0)).x())

    def test_the_widget_holds_the_ink_margin_around_the_label_box_inside_its_rectangle(self):
        toggle = Toggle('Use api', True)
        host = self.column(toggle)
        top, right, bottom, left = toggle.margins()
        slot = toggle.sizeHint()
        box = toggle.box_rect()
        self.assertEqual((box.width(), box.height()), (toggle.width() - left - right,
                                                       toggle.height() - top - bottom))
        self.assertEqual(toggle.height(), slot.height() + top + bottom)
        at = toggle.mapTo(host, QPoint(0, 0))
        self.assertEqual((at.x(), at.y()), (-left, -top),
                         'the margin hangs left of and above the slot by exactly its size')

    def test_the_slot_height_is_the_label_boxs_not_the_widgets(self):
        a, b = Toggle('one', False), Toggle('two', True)
        host = self.column(a, b)
        top, right, bottom, left = a.margins()
        step = b.mapTo(host, QPoint(0, 0)).y() - a.mapTo(host, QPoint(0, 0)).y()
        self.assertEqual(step, a.sizeHint().height(), 'rows are one label box apart, not box + margin')

    def test_resizing_the_window_does_not_move_the_toggle_again_and_again(self):
        toggle = Toggle('Use api')
        host = self.column(toggle, width=300)
        seen = []
        for width in (300, 500, 300, 700, 300):
            host.resize(width, 80)
            APP.processEvents()
            seen.append((toggle.x(), toggle.y(), toggle.height()))
        self.assertEqual(len(set(seen)), 1, seen)

    def test_a_toggle_in_a_row_leaves_the_next_widget_where_it_was(self):
        from PySide6.QtWidgets import QHBoxLayout, QPushButton
        host = QWidget()
        self.addCleanup(host.deleteLater)
        row = QHBoxLayout(host)
        row.setContentsMargins(0, 0, 0, 0)
        row.setSpacing(0)
        toggle, other = Toggle('Use api'), QPushButton('x')
        row.addWidget(toggle, 0, Qt.AlignLeft)
        row.addWidget(other, 0)
        row.addStretch(1)
        host.resize(300, 60)
        host.show()
        APP.processEvents()
        top, right, bottom, left = toggle.margins()
        self.assertEqual(other.x(), toggle.sizeHint().width(), 'the neighbour starts after the label box')

    def test_a_click_in_the_margin_does_not_toggle_and_one_in_the_box_does(self):
        toggle = Toggle('Use api')
        host = self.column(toggle)
        top, right, bottom, left = toggle.margins()
        QTest.mouseClick(toggle, Qt.LeftButton, Qt.NoModifier, QPoint(1, toggle.height() // 2))
        self.assertFalse(toggle.isChecked(), 'the margin is not part of the toggle')
        QTest.mouseClick(toggle, Qt.LeftButton, Qt.NoModifier, QPoint(left + 5, toggle.height() // 2))
        self.assertTrue(toggle.isChecked())


if __name__ == '__main__':
    unittest.main()
