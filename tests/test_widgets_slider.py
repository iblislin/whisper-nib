# Copyright 2026 Iblis Lin <iblis@apache.org>
# SPDX-License-Identifier: Apache-2.0
"""
ui/widgets/slider.py (#16, Task F9): the adapter over fomantic_qt.slider.Slider and LabeledSlider.

fomantic-qt's harness owns the look (track, thumb, shadow, the thumb's fade) and is not tested
again here. What stays pinned is behaviour the app relies on (keys, press and release, the wheel,
the application key filter of a hidden slider, disabled), the live read-out, and the three checks
every family has: the widget grows with the app's em, fits zh-TW text and follows its layout.

fomantic-qt's em size is process-wide and frozen by the first widget, so the check that needs a
different em runs in an interpreter of its own (as tests/test_fomantic_theme.py does).

Run:  QT_QPA_PLATFORM=offscreen ~/venv/whisper-nib-314/bin/python -m unittest tests.test_widgets_slider
"""
import os
import sys
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import sandboxed  # noqa: E402,F401
import unittest
from unittest import mock

REPO = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(REPO, 'src'))
os.environ.setdefault('QT_QPA_PLATFORM', 'offscreen')

from PySide6.QtCore import QCoreApplication, QEvent, QPoint, QPointF, Qt  # noqa: E402
from PySide6.QtGui import QEnterEvent, QKeyEvent, QWheelEvent  # noqa: E402
from PySide6.QtTest import QTest  # noqa: E402
from PySide6.QtWidgets import (  # noqa: E402
    QApplication, QLineEdit, QSpinBox, QVBoxLayout, QWidget,
)

APP = QApplication.instance() or QApplication(sys.argv)

from fomantic_qt import slider as fomantic_slider  # noqa: E402
from test_fomantic_theme import run_probe  # noqa: E402
from whisperwriter.ui.widgets.slider import LabeledSlider, Slider  # noqa: E402

LEFT, NONE = Qt.MouseButton.LeftButton, Qt.KeyboardModifier.NoModifier


def _delete_now(widget):
    """Delete a widget at once. `deleteLater` alone never runs without an event loop, so the
    widget lived on, hidden, and could still be sent an enter that made it hold the
    application-wide key filter for every test after it."""
    APP.removeEventFilter(widget)
    widget.deleteLater()
    QCoreApplication.sendPostedEvents(None, QEvent.Type.DeferredDelete)


def make(testcase):
    """The fomantic slider of a shown LabeledSlider (0..10, step 1, at 3)."""
    host = LabeledSlider(0, 10, 1, 3)
    testcase.addCleanup(_delete_now, host)
    host.resize(host.sizeHint().expandedTo(host.minimumSizeHint()))
    host.show()
    testcase.addCleanup(host.hide)
    testcase.addCleanup(_delete_now, host.slider)
    return host.slider


def key_event(key):
    return QKeyEvent(QEvent.Type.KeyPress, key, NONE)


class AdapterShape(unittest.TestCase):
    def test_the_slider_is_the_adapter_over_the_fomantic_class(self):
        """The adapter subclasses fomantic-qt's `Slider` (the semantic-gap walk reports that
        base class); it follows its layout and keeps the app's call shape."""
        w = make(self)
        self.assertIs(type(w), Slider)
        self.assertIsInstance(w, fomantic_slider.Slider)

    def test_the_adapter_call_shape_and_set_value(self):
        w = Slider(2, 12, 5, 3)
        self.addCleanup(_delete_now, w)
        self.assertEqual((w.minimum, w.maximum, w.step, w.value()), (2, 12, 3, 5))
        seen = []
        w.valueChanged.connect(seen.append)
        w.setValue(99)
        self.assertEqual((w.value(), seen), (12, [12.0]))
        self.assertEqual(Slider().maximum, 100)

    def test_the_range_holds_and_only_a_change_is_emitted(self):
        host = LabeledSlider(0, 10, 1, 3)
        self.addCleanup(_delete_now, host)
        seen = []
        host.valueChanged.connect(seen.append)
        for value in (3, 99, -5):
            host.setValue(value)
        self.assertEqual(seen, [10, 0])
        with self.assertRaises(ValueError):
            LabeledSlider(5, 5, 1, 5)


class Input(unittest.TestCase):
    def test_arrow_keys_step_page_keys_two_steps_home_end_nothing(self):
        w = make(self)
        w.setFocus()
        for key, want in ((Qt.Key.Key_Right, 4), (Qt.Key.Key_Up, 5), (Qt.Key.Key_Left, 4),
                          (Qt.Key.Key_Down, 3), (Qt.Key.Key_PageUp, 5), (Qt.Key.Key_PageDown, 3),
                          (Qt.Key.Key_Home, 3), (Qt.Key.Key_End, 3), (Qt.Key.Key_PageDown, 1),
                          (Qt.Key.Key_PageDown, 0), (Qt.Key.Key_Left, 0)):
            QTest.keyClick(w, key)
            self.assertEqual(w.value(), want, key)

    def test_press_does_not_focus_or_move_release_sets(self):
        w = make(self)
        g = w.layout()
        at = QPoint(round(g.track.right() - 1), round(g.track.center().y()))
        QTest.mousePress(w, LEFT, NONE, at)
        self.assertEqual(w.value(), 3)
        self.assertFalse(w.hasFocus())
        QTest.mouseRelease(w, LEFT, NONE, at)
        self.assertEqual(w.value(), 10)
        self.assertFalse(w.hasFocus())

    def test_drag_follows_the_pointer_in_whole_steps(self):
        w = make(self)
        g = w.layout()
        y = round(g.track.center().y())
        start = QPoint(round(g.thumb.center().x()), y)
        QTest.mousePress(w, LEFT, NONE, start)
        along = g.track.x() + g.track.width() * 0.62       # 6.2 of 10 steps: the closest step is 6
        for x, want in ((round(along), 6), (start.x() - 1000, 0)):
            QTest.mouseMove(w, QPoint(x, y))
            self.assertEqual(w.value(), want, x)
        QTest.mouseRelease(w, LEFT, NONE, QPoint(-1000, y))
        self.assertEqual(w.value(), 0)

    def test_disabled_ignores_everything(self):
        w = make(self)
        w.setEnabled(False)
        w.setFocus()
        self.assertFalse(w.hasFocus())
        g = w.layout()
        at = QPoint(round(g.track.right() - 1), round(g.track.center().y()))
        QTest.mousePress(w, LEFT, NONE, at)
        QTest.mouseRelease(w, LEFT, NONE, at)
        QTest.keyClick(w, Qt.Key.Key_Right)
        self.assertEqual(w.value(), 3)

    def test_tab_focuses_it_a_click_does_not(self):
        self.assertEqual(make(self).focusPolicy(), Qt.FocusPolicy.TabFocus)

    def test_wheel_scrolls_the_page(self):
        """The slider leaves the wheel event unaccepted, so Qt hands it to the scroll area
        around it (an unaccepted event goes to the parent when the platform delivers it; the
        test delivers it by hand), and the value never changes."""
        w = make(self)
        w.setFocus()
        wheel = QWheelEvent(QPointF(10, 10), QPointF(10, 10), QPoint(0, 0), QPoint(0, 120),
                            Qt.NoButton, Qt.NoModifier, Qt.NoScrollPhase, False)
        w.wheelEvent(wheel)
        self.assertFalse(wheel.isAccepted())
        self.assertEqual(w.value(), 3)
        # control: the same event, accepted by a widget that does take the wheel
        spin = QSpinBox()
        self.addCleanup(spin.deleteLater)
        accepted = QWheelEvent(QPointF(5, 5), QPointF(5, 5), QPoint(0, 0), QPoint(0, 120),
                               Qt.NoButton, Qt.NoModifier, Qt.NoScrollPhase, False)
        spin.wheelEvent(accepted)
        self.assertTrue(accepted.isAccepted(), 'control: a spin box takes the wheel')

    def test_a_movement_key_over_the_slider_focuses_it_and_steps_once(self):
        w = make(self)
        with mock.patch.object(QApplication, 'focusWidget', return_value=None), \
                mock.patch.object(type(w), 'underMouse', return_value=True), \
                mock.patch.object(type(w), 'setFocus') as focus:
            self.assertTrue(w.eventFilter(w, key_event(Qt.Key.Key_Right)))
        self.assertEqual(w.value(), 4)
        focus.assert_called_once()

    def test_a_text_box_keeps_its_arrow_keys(self):
        w = make(self)
        edit = QLineEdit('abc')
        self.addCleanup(edit.deleteLater)
        with mock.patch.object(type(w), 'underMouse', return_value=True), \
                mock.patch.object(QApplication, 'focusWidget', return_value=edit):
            self.assertFalse(w.eventFilter(w, key_event(Qt.Key.Key_Right)))
        self.assertEqual(w.value(), 3)

    def test_a_visible_slider_takes_the_key_through_the_application_filter(self):
        """Control for the next test: after an enter the filter really is installed, so a key
        sent to another widget reaches the slider."""
        w = make(self)
        other = QWidget()
        self.addCleanup(other.deleteLater)
        QApplication.sendEvent(w, QEnterEvent(QPointF(5, 5), QPointF(5, 5), QPointF(5, 5)))
        with mock.patch.object(type(w), 'underMouse', return_value=True), \
                mock.patch.object(QApplication, 'focusWidget', return_value=None):
            QApplication.sendEvent(other, key_event(Qt.Key.Key_Right))
        self.assertEqual(w.value(), 4)

    def test_a_hidden_slider_never_takes_a_key_even_after_an_enter(self):
        # Qt can send an enter to a slider that is hidden (a stale under-mouse widget). It must
        # not then hold the application-wide key filter and swallow arrows meant for others.
        # (894a0fe fixed it in the app's own slider; fomantic-qt 0.8.0 carries the same fix.)
        w = make(self)
        w.hide()
        other = QWidget()
        self.addCleanup(other.deleteLater)
        QApplication.sendEvent(w, QEnterEvent(QPointF(5, 5), QPointF(5, 5), QPointF(5, 5)))
        right = key_event(Qt.Key.Key_Right)
        with mock.patch.object(type(w), 'underMouse', return_value=True), \
                mock.patch.object(QApplication, 'focusWidget', return_value=None):
            QApplication.sendEvent(other, right)
            self.assertFalse(w.eventFilter(w, right))
        self.assertEqual(w.value(), 3)

    def test_a_hidden_slider_never_takes_a_key_even_after_an_enter_and_a_hide(self):
        """The other order: it was visible and listening, then hidden (no leave comes)."""
        w = make(self)
        other = QWidget()
        self.addCleanup(other.deleteLater)
        QApplication.sendEvent(w, QEnterEvent(QPointF(5, 5), QPointF(5, 5), QPointF(5, 5)))
        w.hide()
        with mock.patch.object(type(w), 'underMouse', return_value=True), \
                mock.patch.object(QApplication, 'focusWidget', return_value=None):
            QApplication.sendEvent(other, key_event(Qt.Key.Key_Right))
        self.assertEqual(w.value(), 3)

    def test_disabled_paints_at_half_opacity_as_one_group(self):
        w = make(self)
        on = w.grab().toImage()
        w.setEnabled(False)
        off = w.grab().toImage()
        fill = w.layout().fill
        at = QPoint(round(fill.x() + fill.width() / 2), round(fill.center().y()))
        # the grab has an opaque page behind it, so half opacity shows as a lighter colour: the
        # disabled fill (#CCCCCC) at .5 over the near-white page is lighter than #CCCCCC
        self.assertLess(on.pixelColor(at).red(), 0x40)             # the enabled fill, #1B1C1D
        self.assertGreater(off.pixelColor(at).red(), 0xCC)


class Labeled(unittest.TestCase):
    def labeled(self, suffix='%', low=1, high=100, value=80):
        w = LabeledSlider(low, high, 1, value, suffix)
        self.addCleanup(_delete_now, w)
        return w

    def test_the_read_out_follows_the_value_with_its_unit(self):
        w = self.labeled()
        self.assertEqual((w.value(), w.text()), (80, '80%'))
        seen = []
        w.valueChanged.connect(seen.append)
        w.setValue(35)
        self.assertEqual((w.value(), w.text(), seen), (35, '35%', [35]))
        w.setValue(0)                                  # the bound that cannot be meant
        self.assertEqual((w.value(), w.text()), (1, '1%'))
        w.setValue(500)
        self.assertEqual((w.value(), w.text()), (100, '100%'))

    def test_the_read_out_keeps_the_width_of_the_widest_value(self):
        w = self.labeled()
        w.show()
        self.addCleanup(w.hide)
        wide = w.readout.minimumWidth()
        self.assertGreaterEqual(wide, w.readout.fontMetrics().horizontalAdvance('100%'))
        w.setValue(5)
        self.assertEqual(w.readout.minimumWidth(), wide)

    def test_the_value_is_an_int(self):
        self.assertIs(type(self.labeled().value()), int)

    def test_the_keys_reach_the_slider_through_the_focus_proxy(self):
        w = self.labeled()
        self.assertIs(w.focusProxy(), w.slider)
        w.show()
        self.addCleanup(w.hide)
        w.slider.setFocus()
        QTest.keyClick(w.slider, Qt.Key.Key_PageDown)
        self.assertEqual((w.value(), w.text()), (78, '78%'))

    def test_disabling_it_disables_the_slider_and_the_read_out(self):
        w = self.labeled()
        w.setEnabled(False)
        self.assertFalse(w.slider.isEnabled())
        self.assertFalse(w.readout.isEnabled())

    def test_the_toolbox_can_put_a_tooltip_on_each_part(self):
        w = self.labeled()
        w.slider.setToolTip('a')
        w.readout.setToolTip('a')
        self.assertEqual((w.slider.toolTip(), w.readout.toolTip()), ('a', 'a'))


class ReviewFocus(unittest.TestCase):
    """The checks every family of #16 makes (the plan's Review Focus 1 to 3)."""

    def test_slider_grows_with_the_app_font(self):
        sizes = []
        for em in (14, 17):
            lines = run_probe(f'''
                import fomantic_qt
                fomantic_qt.configure(em_px={em}.0)
                font = app.font()
                font.setPixelSize({em})
                app.setFont(font)
                from whisperwriter.ui.widgets.slider import LabeledSlider
                s = LabeledSlider(1, 100, 1, 80, '%')
                print(s.sizeHint().width(), s.sizeHint().height(), s.minimumSizeHint().width())
            ''')
            sizes.append([int(x) for x in lines[0].split()])
        small, large = sizes
        self.assertGreater(large[0], small[0], 'width hint')
        self.assertGreater(large[1], small[1], 'height hint')
        self.assertGreater(large[2], small[2], 'minimum width hint')

    def test_labeled_slider_fits_zh_tw_text(self):
        for suffix in ('秒', '％', ' 個字'):
            w = LabeledSlider(1, 100, 1, 80, suffix)
            self.addCleanup(_delete_now, w)
            w.resize(w.sizeHint().expandedTo(w.minimumSizeHint()))
            w.show()
            self.addCleanup(w.hide)
            metrics = w.readout.fontMetrics()
            for value in (1, 8, 80, 100):
                w.setValue(value)
                APP.processEvents()
                self.assertLessEqual(metrics.horizontalAdvance(w.text()), w.readout.width(),
                                     (suffix, value))

    def test_slider_follows_its_layout_width(self):
        host = QWidget()
        self.addCleanup(_delete_now, host)
        box = QVBoxLayout(host)
        labeled = LabeledSlider(1, 100, 1, 80, '%')
        box.addWidget(labeled)
        host.resize(400, 200)
        host.show()
        self.addCleanup(host.hide)
        APP.processEvents()
        before = labeled.slider.box_rect().width()
        host.resize(900, 200)
        APP.processEvents()
        after = labeled.slider.box_rect().width()
        self.assertAlmostEqual(after - before, 500, delta=1)

    def test_the_size_hint_asks_for_the_app_width_and_the_minimum_is_smaller(self):
        w = LabeledSlider(1, 100, 1, 80, '%')
        self.addCleanup(_delete_now, w)
        bare = fomantic_slider.Slider(width=None)
        self.addCleanup(_delete_now, bare)
        self.assertGreater(w.sizeHint().width(), w.minimumSizeHint().width())
        self.assertGreater(w.minimumSizeHint().width(), bare.sizeHint().width())


if __name__ == '__main__':
    unittest.main()
