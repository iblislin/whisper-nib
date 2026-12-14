# Copyright 2026 Iblis Lin <iblis@apache.org>
# SPDX-License-Identifier: Apache-2.0
"""
semantic_qt.Slider / LabeledSlider (#10): Fomantic's `ui slider` geometry, the value mapping and
the slider module's input rules (keys, press / drag / release, disabled), and the read-out.

Run:  QT_QPA_PLATFORM=offscreen ~/venv/whisper-writer/bin/python -m unittest discover -s tests -p test_semantic_slider.py
"""
import os
import sys
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import sandboxed  # noqa: E402,F401
import os
import sys
import unittest
from unittest import mock

REPO = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(REPO, 'src'))
os.environ.setdefault('QT_QPA_PLATFORM', 'offscreen')

from PySide6.QtCore import QCoreApplication, QEvent, QPoint, QPointF, Qt  # noqa: E402
from PySide6.QtGui import QEnterEvent, QKeyEvent, QWheelEvent  # noqa: E402
from PySide6.QtTest import QTest  # noqa: E402
from PySide6.QtWidgets import QApplication, QLineEdit, QWidget  # noqa: E402

APP = QApplication.instance() or QApplication(sys.argv)

from whisperwriter.semantic_qt import LabeledSlider, Slider, tokens  # noqa: E402
from whisperwriter.semantic_qt import slider  # noqa: E402

LEFT, MIDDLE = Qt.MouseButton.LeftButton, Qt.KeyboardModifier.NoModifier


def _delete_now(widget):
    """Delete a widget at once. `deleteLater` alone never runs without an event loop, so the
    widget lived on, hidden, and could still be sent an enter that made it hold the
    application-wide key filter for every test after it."""
    widget.deleteLater()
    QCoreApplication.sendPostedEvents(None, QEvent.Type.DeferredDelete)


def make(testcase, **kw):
    w = Slider(0, 10, 3, 1, **kw)
    testcase.addCleanup(_delete_now, w)
    w.resize(368, w.sizeHint().height())
    w.show()
    testcase.addCleanup(w.hide)
    return w


class Geometry(unittest.TestCase):
    """The numbers slider.css gives at its own 14 px rem (thumb 21 px, track 5.6 px at 7.7 px)."""

    def test_the_numbers_chromium_gives(self):
        g = slider.layout(368, 40, 0, 10, 3, 14)
        self.assertEqual(g.thumb.width(), 21.0)
        self.assertEqual(g.inner.width(), 368 - 21)                       # the thumb's radius each side
        self.assertAlmostEqual(g.track.y() - g.inner.y(), 7.6875)         # .55rem in 1/64 px
        self.assertAlmostEqual(g.track.height(), 5.59375)                 # .4rem in 1/64 px
        self.assertAlmostEqual(g.fill.width(), 347 * 0.3, delta=1 / 64)   # to the thumb's centre
        self.assertAlmostEqual(g.thumb.center().x(), g.inner.x() + 347 * 0.3)

    def test_the_thumb_and_the_track_share_a_centre_line(self):
        g = slider.layout(368, 40, 0, 10, 3, 14)
        self.assertAlmostEqual(g.thumb.center().y(), g.track.center().y(), delta=0.1)

    def test_the_thumb_stays_inside_the_widget_at_both_ends(self):
        lo = slider.layout(368, 40, 0, 10, 0, 14).thumb
        hi = slider.layout(368, 40, 0, 10, 10, 14).thumb
        self.assertGreaterEqual(lo.left(), 0)
        self.assertLessEqual(hi.right(), 368)

    def test_lengths_follow_the_base_font(self):
        small, big = slider.layout(368, 60, 0, 10, 5, 14), slider.layout(368, 60, 0, 10, 5, 28)
        self.assertAlmostEqual(big.thumb.width(), 2 * small.thumb.width())
        self.assertAlmostEqual(big.track.height(), 2 * small.track.height(), delta=0.1)


class ValueFromPosition(unittest.TestCase):
    def v(self, x, step=1):
        return slider.value_from_position(x, 23.0, 354.0, 0, 10, step)

    def test_rounds_to_the_closest_step_and_halves_go_up(self):
        self.assertEqual(self.v(23 + 354 * 0.34), 3)
        self.assertEqual(self.v(23 + 354 * 0.351), 4)
        self.assertEqual(slider.value_from_position(20.0, 0.0, 40.0, 0, 10, 5), 5)   # 2.5 / 5 = .5 -> 1 step
        self.assertEqual(self.v(23 + 354 * 0.45), 5)

    def test_beyond_the_track_is_an_end_value(self):
        self.assertEqual(self.v(-100), 0)
        self.assertEqual(self.v(23 - 0.01), 0)
        self.assertEqual(self.v(23 + 354 + 0.01), 10)
        self.assertEqual(self.v(10_000), 10)

    def test_step_zero_does_not_round(self):
        self.assertAlmostEqual(self.v(23 + 354 * 0.123, step=0), 1.23)


class Input(unittest.TestCase):
    def test_arrow_and_page_keys_step_and_clamp_and_home_end_do_nothing(self):
        w = make(self)
        w.setFocus()
        for key, want in ((Qt.Key.Key_Right, 4), (Qt.Key.Key_Up, 5), (Qt.Key.Key_Left, 4),
                          (Qt.Key.Key_Down, 3), (Qt.Key.Key_PageUp, 5), (Qt.Key.Key_PageDown, 3),
                          (Qt.Key.Key_Home, 3), (Qt.Key.Key_End, 3), (Qt.Key.Key_PageDown, 1),
                          (Qt.Key.Key_PageDown, 0), (Qt.Key.Key_Left, 0)):
            QTest.keyClick(w, key)
            self.assertEqual(w.value(), want, key)

    def test_a_press_neither_moves_nor_focuses_but_the_release_sets_the_value(self):
        w = make(self)
        g = w.geometry_parts()
        at = QPoint(round(g.inner.right() - 1), round(g.track.center().y()))
        QTest.mousePress(w, LEFT, MIDDLE, at)
        self.assertEqual(w.value(), 3)
        self.assertFalse(w.hasFocus())
        QTest.mouseRelease(w, LEFT, MIDDLE, at)
        self.assertEqual(w.value(), 10)
        self.assertFalse(w.hasFocus())

    def test_drag_follows_the_pointer_in_whole_steps(self):
        w = make(self)
        g = w.geometry_parts()
        y = round(g.track.center().y())
        start = QPoint(round(g.thumb.center().x()), y)
        QTest.mousePress(w, LEFT, MIDDLE, start)
        for x, want in ((start.x() + 100, 6), (start.x() - 1000, 0)):   # 100 px of 347 = 2.9 steps from 3
            QTest.mouseMove(w, QPoint(x, y))
            self.assertEqual(w.value(), want, x)
        QTest.mouseRelease(w, LEFT, MIDDLE, QPoint(-1000, y))
        self.assertEqual(w.value(), 0)
        QTest.mouseMove(w, QPoint(200, y))                               # no button: nothing follows
        self.assertEqual(w.value(), 0)

    def test_disabled_ignores_everything(self):
        w = make(self)
        w.setEnabled(False)
        w.setFocus()
        self.assertFalse(w.hasFocus())
        g = w.geometry_parts()
        at = QPoint(round(g.inner.right() - 1), round(g.track.center().y()))
        QTest.mousePress(w, LEFT, MIDDLE, at)
        QTest.mouseRelease(w, LEFT, MIDDLE, at)
        QTest.keyClick(w, Qt.Key.Key_Right)
        self.assertEqual(w.value(), 3)

    def test_tab_focuses_it_a_click_does_not(self):
        self.assertEqual(make(self).focusPolicy(), Qt.FocusPolicy.TabFocus)

    def test_the_wheel_is_left_to_the_page(self):
        w = make(self)
        w.setFocus()
        wheel = QWheelEvent(QPointF(10, 10), QPointF(10, 10), QPoint(0, 0), QPoint(0, 120),
                            Qt.NoButton, Qt.NoModifier, Qt.NoScrollPhase, False)
        w.wheelEvent(wheel)
        self.assertFalse(wheel.isAccepted())
        self.assertEqual(w.value(), 3)

    def test_the_thumb_is_hovered_only_inside_its_circle(self):
        w = make(self)
        self.assertTrue(w._over_thumb(w.thumb_rect().center()))
        self.assertFalse(w._over_thumb(w.thumb_rect().topLeft()))     # inside the square, outside the circle

    def test_the_thumb_lights_on_hover_and_focus_and_never_when_disabled(self):
        w = make(self)
        self.assertFalse(w.thumb_lit())
        w._hover_thumb = True
        self.assertTrue(w.thumb_lit())
        w.setEnabled(False)
        self.assertFalse(w.thumb_lit())

    def test_the_thumb_colour_fades_over_the_fomantic_duration_and_settles_on_the_lit_colour(self):
        w = make(self)
        self.assertEqual(w._fade.duration(), 300)
        w._hover_thumb = True
        w._restyle()
        self.assertEqual(w._fade.state(), w._fade.State.Running)
        w._fade.setCurrentTime(300)
        self.assertEqual(w.thumb_colour().name().upper(), tokens.SLIDER_THUMB_HOVER)

    def test_a_movement_key_over_the_slider_focuses_it_and_steps_once(self):
        w = make(self)
        key = QKeyEvent(QEvent.Type.KeyPress, Qt.Key.Key_Right, Qt.KeyboardModifier.NoModifier)
        with mock.patch.object(Slider, 'underMouse', return_value=True), \
                mock.patch.object(slider.QApplication, 'focusWidget', return_value=None), \
                mock.patch.object(Slider, 'setFocus') as focus:
            self.assertTrue(w.eventFilter(w, key))
        self.assertEqual(w.value(), 4)
        focus.assert_called_once()

    def test_other_keys_and_a_pointer_elsewhere_do_nothing(self):
        w = make(self)
        right = QKeyEvent(QEvent.Type.KeyPress, Qt.Key.Key_Right, Qt.KeyboardModifier.NoModifier)
        home = QKeyEvent(QEvent.Type.KeyPress, Qt.Key.Key_Home, Qt.KeyboardModifier.NoModifier)
        with mock.patch.object(slider.QApplication, 'focusWidget', return_value=None):
            with mock.patch.object(Slider, 'underMouse', return_value=True):
                self.assertFalse(w.eventFilter(w, home))
            with mock.patch.object(Slider, 'underMouse', return_value=False):
                self.assertFalse(w.eventFilter(w, right))
        self.assertEqual(w.value(), 3)

    def test_a_hidden_slider_never_takes_a_key_even_after_an_enter(self):
        # Qt can send an enter to a slider that is hidden (a stale under-mouse widget). It must
        # not then hold the application-wide key filter and swallow arrows meant for others.
        w = make(self)
        w.hide()
        self.addCleanup(w._stop_listening)
        other = QWidget()
        self.addCleanup(other.deleteLater)
        enter = QEnterEvent(QPointF(5, 5), QPointF(5, 5), QPointF(5, 5))
        QApplication.sendEvent(w, enter)
        right = QKeyEvent(QEvent.Type.KeyPress, Qt.Key.Key_Right, Qt.KeyboardModifier.NoModifier)
        with mock.patch.object(Slider, 'underMouse', return_value=True), \
                mock.patch.object(slider.QApplication, 'focusWidget', return_value=None):
            QApplication.sendEvent(other, right)
            self.assertFalse(w.eventFilter(w, right))
        self.assertEqual(w.value(), 3)

    def test_a_text_box_keeps_its_arrow_keys(self):
        w = make(self)
        edit = QLineEdit('abc')
        self.addCleanup(edit.deleteLater)
        right = QKeyEvent(QEvent.Type.KeyPress, Qt.Key.Key_Right, Qt.KeyboardModifier.NoModifier)
        with mock.patch.object(Slider, 'underMouse', return_value=True), \
                mock.patch.object(slider.QApplication, 'focusWidget', return_value=edit):
            self.assertFalse(w.eventFilter(w, right))
        self.assertEqual(w.value(), 3)

    def test_value_changed_fires_only_on_a_change_and_the_range_is_enforced(self):
        w = make(self)
        seen = []
        w.valueChanged.connect(seen.append)
        w.setValue(3)
        w.setValue(99)
        w.setValue(-5)
        self.assertEqual(seen, [10.0, 0.0])
        with self.assertRaises(ValueError):
            Slider(5, 5)

    def test_a_disabled_slider_paints_as_one_half_opaque_group(self):
        w = make(self)
        on = w.grab().toImage()
        w.setEnabled(False)
        off = w.grab().toImage()
        fill = w.geometry_parts().fill
        at = QPoint(round(fill.x() + fill.width() / 2), round(fill.center().y()))
        # the grab has an opaque page behind it, so the half opacity shows as a lighter colour:
        # the disabled fill (#CCCCCC) at .5 over the near-white page is lighter than #CCCCCC
        self.assertLess(on.pixelColor(at).red(), 0x40)             # the enabled fill, #1B1C1D
        self.assertGreater(off.pixelColor(at).red(), 0xCC)


class Labeled(unittest.TestCase):
    def test_the_read_out_follows_the_value_with_its_unit(self):
        w = LabeledSlider(1, 100, 1, 80, '%')
        self.addCleanup(w.deleteLater)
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
        w = LabeledSlider(1, 100, 1, 80, '%')
        self.addCleanup(w.deleteLater)
        w.show()
        self.addCleanup(w.hide)
        wide = w.readout.minimumWidth()
        self.assertGreaterEqual(wide, w.readout.fontMetrics().horizontalAdvance('100%'))
        w.setValue(5)
        self.assertEqual(w.readout.minimumWidth(), wide)

    def test_the_value_is_an_int(self):
        w = LabeledSlider(1, 100, 1, 80, '%')
        self.addCleanup(w.deleteLater)
        self.assertIs(type(w.value()), int)

    def test_the_package_exports_it(self):
        import whisperwriter.semantic_qt as package
        self.assertIn('Slider', package.__all__)
        self.assertIn('LabeledSlider', package.__all__)

    def test_the_component_imports_nothing_of_the_app(self):
        with open(slider.__file__, encoding='utf-8') as f:
            source = f.read()
        self.assertNotIn('whisperwriter', source.replace('from . import', ''))


if __name__ == '__main__':
    unittest.main()
