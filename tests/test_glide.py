# Copyright 2026 Iblis Lin <iblis@apache.org>
# SPDX-License-Identifier: Apache-2.0
"""
ui/motion.py's gliding things (#146, #147): `Glide` (a distance that runs out), `glide_to` /
`ScrollGlide` (a page scrolled by the program), and `motion_reduced` (the desktop's wish for less
motion, asked without waiting).

The clock is the tests' own: the animation is paused and put at a time with `setCurrentTime`.

Run:  QT_QPA_PLATFORM=offscreen ~/venv/whisper-nib-314/bin/python -m unittest tests.test_glide
"""
import os
import sys
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import sandboxed  # noqa: E402,F401
import threading
import unittest
from unittest import mock

REPO = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(REPO, 'src'))
os.environ.setdefault('QT_QPA_PLATFORM', 'offscreen')

from PySide6.QtCore import QEvent, QPoint, QPointF, Qt  # noqa: E402
from PySide6.QtGui import QWheelEvent  # noqa: E402
from PySide6.QtTest import QTest  # noqa: E402
from PySide6.QtWidgets import (  # noqa: E402
    QApplication, QLineEdit, QListWidget, QScrollArea, QStyle, QStyleOptionSlider, QVBoxLayout,
    QWidget,
)

APP = QApplication.instance() or QApplication(sys.argv)

from easing_support import reference_bezier  # noqa: E402
from wait_support import assert_within  # noqa: E402
from whisperwriter.ui import motion, tokens  # noqa: E402

MS = tokens.SCROLL_GLIDE_MS


def delete_now(thing):
    thing.deleteLater()
    APP.sendPostedEvents(None, QEvent.Type.DeferredDelete)


def eased(ms, duration=MS):
    return reference_bezier(*tokens.EASE_IN_OUT, ms / duration)


class Distance(unittest.TestCase):
    def setUp(self):
        self.glide = motion.Glide(MS, tokens.EASE_IN_OUT)
        self.addCleanup(delete_now, self.glide)

    def at(self, ms):
        self.glide.animation.pause()
        self.glide.animation.setCurrentTime(ms)
        return self.glide.remaining()

    def test_it_runs_out_along_the_curve(self):
        self.assertEqual(self.glide.remaining(), 0.0)
        self.glide.start(-400)
        for ms in (0, 60, 150, 300, 450, 590):
            self.assertAlmostEqual(self.at(ms), -400 * (1 - eased(ms)), delta=1.0, msg=ms)
        self.assertTrue(self.glide.is_running())
        self.assertEqual(self.at(MS), 0.0)
        self.assertFalse(self.glide.is_running())

    def test_a_new_start_on_the_way_keeps_the_place_and_the_speed(self):
        self.glide.start(400)
        # px per ms around the middle, seen from outside
        speed = (self.at(310) - self.at(290)) / 20
        here = self.at(300)
        self.glide.start(here + 300)            # another place, 300 px further back
        self.assertAlmostEqual(self.at(0), here + 300, delta=0.01)
        self.assertAlmostEqual((self.at(5) - self.at(0)) / 5, speed, delta=abs(speed) * 0.1)
        self.assertEqual(self.at(MS), 0.0)

    def test_stopping_drops_the_rest(self):
        self.glide.start(100)
        self.at(200)
        self.glide.stop()
        self.assertEqual((self.glide.remaining(), self.glide.is_running()), (0.0, False))


class Page(unittest.TestCase):
    """A page 400 px high in view: a list, then the detail the glide goes to."""
    ABOVE = 17

    def setUp(self):
        patcher = mock.patch.object(motion, 'motion_reduced', return_value=False)
        self.reduced = patcher.start()
        self.addCleanup(patcher.stop)
        self.area = QScrollArea()
        self.addCleanup(self.drop_area)
        self.area.setWidgetResizable(True)
        content = QWidget()
        layout = QVBoxLayout(content)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(0)
        self.list, self.detail, self.after = QListWidget(), QListWidget(), QLineEdit()
        for index in range(60):
            self.detail.addItem(str(index))
        for widget, height in ((self.list, 700), (self.detail, 300), (self.after, 900)):
            widget.setFixedHeight(height)
            layout.addWidget(widget)
        self.area.setWidget(content)
        self.area.resize(300, 400)
        self.area.show()
        APP.processEvents()
        self.bar = self.area.verticalScrollBar()

    def drop_area(self):
        if self.area is not None:
            self.area.hide()
            delete_now(self.area)

    def go(self, widget=None):
        motion.glide_to(self.area, widget or self.detail, MS, tokens.EASE_IN_OUT, above=self.ABOVE)
        return self.area.findChild(motion.ScrollGlide)

    def at(self, scroll, ms):
        scroll.glide.animation.pause()
        scroll.glide.animation.setCurrentTime(ms)
        return self.bar.value()

    def jump(self, widget):
        """Where the bar belongs from where it is: Qt's own `ensureWidgetVisible` for a widget
        that fits the view, ABOVE px over its top for a higher one."""
        if widget.height() > self.area.viewport().height():
            return min(widget.y() - self.ABOVE, self.bar.maximum())
        before = self.bar.value()
        self.area.ensureWidgetVisible(widget, 0, 0)
        value = self.bar.value()
        self.bar.setValue(before)
        return value


class Scrolling(Page):
    def test_it_goes_where_the_jump_went_along_the_curve(self):
        target = self.jump(self.detail)
        self.assertGreater(target, 500)
        scroll = self.go()
        self.assertEqual(self.bar.value(), 0, 'nothing moves before the first frame')
        for ms in (60, 150, 300, 450, 590):
            self.assertAlmostEqual(self.at(scroll, ms), target * eased(ms), delta=1.5, msg=ms)
        self.assertEqual(self.at(scroll, MS), target)
        self.assertFalse(scroll.is_running())

    def test_the_place_is_the_same_gliding_and_jumping_from_everywhere(self):
        view = self.area.viewport().height()
        for height in (120, view - 1, view, view + 1, 700):     # shorter, as high, higher
            self.detail.setFixedHeight(height)
            for _ in range(3):
                APP.processEvents()
            for origin in (0, 330, 650, 720, self.bar.maximum()):
                for reduced in (False, True):
                    with self.subTest(height=height, origin=origin, reduced=reduced):
                        self.reduced.return_value = reduced
                        self.bar.setValue(origin)
                        target = self.jump(self.detail)
                        scroll = self.go()
                        if scroll is not None and scroll.is_running():
                            self.at(scroll, MS)
                        self.assertEqual(self.bar.value(), target)
                        top = self.detail.y() - self.bar.value()
                        if height > view:
                            self.assertEqual(top, self.ABOVE, 'its first line whole, under a gap')
                        else:
                            self.assertTrue(0 <= top <= view - height, 'all of it')

    def test_it_really_runs_by_itself(self):
        target = self.jump(self.detail)
        seen = []
        self.bar.valueChanged.connect(seen.append)
        self.go()
        assert_within(self, lambda: self.bar.value() == target, 'the page to arrive')
        self.assertEqual(seen, sorted(seen), 'one way, never back')

    def test_a_detail_that_grows_on_the_way_is_still_reached(self):
        scroll = self.go()
        first = scroll.target()
        here = self.at(scroll, 300)
        self.detail.setFixedHeight(600)         # its lines are in now: higher than the view
        for _ in range(3):                      # the list's layout, then the page's, then the range
            APP.processEvents()
        self.assertAlmostEqual(self.at(scroll, 301), here, delta=4, msg='no jump when it grows')
        arrived = self.at(scroll, MS)
        self.assertFalse(scroll.is_running())
        self.bar.setValue(0)
        self.assertEqual(arrived, self.jump(self.detail), 'the place the jump finds now')
        self.assertNotEqual(arrived, first)

    def test_another_widget_on_the_way_turns_the_glide_round(self):
        scroll = self.go()
        here = self.at(scroll, 300)
        self.assertGreater(here, 100)
        self.list.setFixedHeight(200)           # something small at the top to go back to
        self.assertIs(self.go(self.list), scroll, 'one glide per page')
        self.assertAlmostEqual(self.at(scroll, 0), here, delta=1.5)
        self.assertEqual(self.at(scroll, MS), 0)

    def test_with_less_motion_it_jumps(self):
        self.reduced.return_value = True
        target = self.jump(self.detail)
        self.assertIsNone(self.go())
        self.assertEqual(self.bar.value(), target)

    def test_with_less_motion_asked_for_meanwhile_the_old_glide_ends(self):
        scroll = self.go()
        self.at(scroll, 200)
        self.reduced.return_value = True
        self.go()
        self.assertFalse(scroll.is_running())


class TheUserTakesOver(Page):
    def start(self):
        scroll = self.go()
        self.at(scroll, 250)
        self.assertGreater(self.bar.value(), 50)
        self.assertTrue(scroll.is_running())
        return scroll

    def assert_left_alone(self, scroll):
        self.assertFalse(scroll.is_running())
        here = self.bar.value()
        scroll.glide.animation.resume()
        QTest.qWait(50)                 # positive control: Scrolling.test_it_really_runs_by_itself
        self.assertEqual(self.bar.value(), here)

    def wheel(self, widget, down=True):
        middle = QPointF(widget.rect().center())
        event = QWheelEvent(middle, QPointF(widget.mapToGlobal(middle.toPoint())), QPoint(),
                            QPoint(0, -120 if down else 120), Qt.NoButton, Qt.NoModifier,
                            Qt.ScrollPhase.NoScrollPhase, False)
        APP.sendEvent(widget, event)

    def test_a_wheel_turn_over_the_page_scrolls_from_where_it_is(self):
        scroll = self.start()
        here = self.bar.value()
        self.wheel(self.area.viewport(), down=False)
        self.assertLess(self.bar.value(), here)
        self.assert_left_alone(scroll)

    def test_a_wheel_turn_that_a_list_inside_keeps_for_itself(self):
        scroll = self.start()
        here = self.bar.value()
        self.wheel(self.detail.viewport())
        self.assertGreater(self.detail.verticalScrollBar().value(), 0, 'the list took it')
        self.assertEqual(self.bar.value(), here)
        self.assert_left_alone(scroll)

    def test_a_key_ends_it_and_a_modifier_alone_does_not(self):
        scroll = self.start()
        QTest.keyPress(self.after, Qt.Key_Control)
        self.assertTrue(scroll.is_running())
        QTest.keyPress(self.after, Qt.Key_A)
        self.assert_left_alone(scroll)

    def test_a_press_on_the_scroll_bar_ends_it(self):
        scroll = self.start()
        option = QStyleOptionSlider()
        self.bar.initStyleOption(option)
        handle = self.bar.style().subControlRect(QStyle.CC_ScrollBar, option,
                                                 QStyle.SC_ScrollBarSlider, self.bar)
        here = self.bar.value()
        QTest.mousePress(self.bar, Qt.LeftButton, Qt.NoModifier, handle.center())
        self.addCleanup(QTest.mouseRelease, self.bar, Qt.LeftButton)
        self.assertTrue(self.bar.isSliderDown(), 'control: the handle itself is held')
        self.assertEqual(self.bar.value(), here)
        self.assert_left_alone(scroll)

    def test_anything_else_that_scrolls_the_page_wins(self):
        scroll = self.start()
        self.bar.setValue(5)
        self.assert_left_alone(scroll)

    def test_the_events_of_the_application_are_watched_only_on_the_way(self):
        seen = []

        class Watched(motion.ScrollGlide):
            def eventFilter(self, obj, event):
                seen.append(event.type())
                return super().eventFilter(obj, event)
        scroll = Watched(self.area, MS, tokens.EASE_IN_OUT)
        self.assertIs(self.start(), scroll)
        QTest.keyPress(self.after, Qt.Key_Control)
        self.assertIn(QEvent.Type.KeyPress, seen, 'control: on the way it sees the key')
        self.at(scroll, MS)
        seen.clear()
        QTest.keyPress(self.after, Qt.Key_Control)
        self.assertEqual(seen, [])


class Deleted(Page):
    def test_the_detail_deleted_on_the_way_ends_it(self):
        scroll = self.go()
        here = self.at(scroll, 250)
        delete_now(self.detail)
        self.assertAlmostEqual(self.at(scroll, 300), here, delta=0)
        self.assertFalse(scroll.is_running())

    def test_the_page_deleted_on_the_way_ends_it(self):
        scroll = self.go()
        self.at(scroll, 250)
        scroll.glide.animation.resume()
        gone = []
        scroll.destroyed.connect(lambda: gone.append(True))
        del scroll
        self.drop_area()
        self.area = None
        self.assertEqual(gone, [True])
        box = QLineEdit()               # the application's events go on as before
        self.addCleanup(delete_now, box)
        QTest.keyClick(box, Qt.Key_A)
        QTest.qWait(50)
        self.assertEqual(box.text(), 'a')


class ReducedMotionWithoutWaiting(unittest.TestCase):
    def setUp(self):
        if motion._asking is not None:      # a question an earlier test's window asked
            motion._asking.join(20)
        for name in ('_last_answer', '_asked_at', '_asking'):
            patcher = mock.patch.object(motion, name, None)
            patcher.start()
            self.addCleanup(patcher.stop)
        patcher = mock.patch.object(motion.sys, 'platform', 'linux')
        patcher.start()
        self.addCleanup(patcher.stop)

    def test_the_question_is_asked_on_a_thread_and_its_answer_used_the_next_time(self):
        go, asked_on = threading.Event(), []

        def slow_desktop():
            asked_on.append(threading.current_thread())
            go.wait(20)
            return False
        with mock.patch.object(motion, '_gnome_animations', side_effect=slow_desktop):
            self.assertFalse(motion.motion_reduced(), 'no answer yet: it animates, and at once')
            thread = motion._asking
            self.addCleanup(thread.join, 20)
            self.addCleanup(go.set)
            self.assertFalse(motion.motion_reduced(), 'still waiting, still no second question')
            go.set()
            thread.join(20)
            self.assertTrue(motion.motion_reduced())
        self.assertEqual(asked_on, [thread])
        self.assertIsNot(thread, threading.main_thread())

    def test_windows_is_asked_directly(self):
        with mock.patch.object(motion.sys, 'platform', 'win32'), \
                mock.patch.object(motion, '_windows_client_animations', return_value=False):
            self.assertTrue(motion.motion_reduced())
        self.assertIsNone(motion._asking)


if __name__ == '__main__':
    unittest.main()
