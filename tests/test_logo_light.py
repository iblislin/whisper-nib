# Copyright 2026 Iblis Lin <iblis@apache.org>
# SPDX-License-Identifier: Apache-2.0
"""
#273: the status page's logo lit by a lamp over the middle of the screen's upper edge, so that its
shadows turn while the window moves: the angle (ui/logo_light.py), the picture for an angle
(icons._logo_image with `light`, and the blend between two of them), the glide from one angle to the
next, the wish for reduced motion, and that nothing is drawn or repainted without need. It is off in
the program until the maintainer has tried it (tools/try_logo_light.py).

Run:  QT_QPA_PLATFORM=offscreen ~/venv/whisper-nib-314/bin/python -m unittest tests.test_logo_light
"""
import os
import sys
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import sandboxed  # noqa: E402,F401
import importlib.util
import json
import subprocess
import tempfile
import threading
import unittest
from unittest import mock

import numpy as np

REPO = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path[:0] = [os.path.join(REPO, 'src'), os.path.join(REPO, 'tools')]
os.environ.setdefault('QT_QPA_PLATFORM', 'offscreen')

import shiboken6  # noqa: E402
from PySide6.QtCore import QAbstractAnimation, QCoreApplication, QEvent, QObject, QPointF, QRect  # noqa: E402
from PySide6.QtGui import QGuiApplication, QImage  # noqa: E402
from PySide6.QtWidgets import QApplication, QScrollArea, QVBoxLayout, QWidget  # noqa: E402

APP = QApplication.instance() or QApplication([])

from whisperwriter import icons  # noqa: E402
from whisperwriter.ui import app_window as aw, logo_light, motion, tokens  # noqa: E402
from whisperwriter.ui.logo_light import MOST, STEP, light_angle  # noqa: E402
import try_logo_light  # noqa: E402
from wait_support import assert_within, wait_out_timers  # noqa: E402

SCREEN = QRect(0, 0, 1920, 1080)


def load_make_logo():
    spec = importlib.util.spec_from_file_location(
        'make_logo_for_light', os.path.join(REPO, 'assets', 'logo', 'make_logo.py'))
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def largest_difference(a, b):
    a, b = (image.convertToFormat(QImage.Format_ARGB32) for image in (a, b))
    assert a.size() == b.size(), (a.size(), b.size())
    return max(abs(getattr(p, c)() - getattr(q, c)())
               for y in range(a.height()) for x in range(a.width())
               for p, q in ((a.pixelColor(x, y), b.pixelColor(x, y)),)
               for c in ('red', 'green', 'blue', 'alpha'))


def pixels(image):
    """The image's premultiplied bytes as an integer array (height, width, 4)."""
    image = image.convertToFormat(QImage.Format_ARGB32_Premultiplied)
    return np.frombuffer(image.constBits(), np.uint8).reshape(image.height(), image.width(), 4).astype(int)


def answer_reduced_motion(testcase, enabled):
    """`enabled()` answers for the desktop, on motion.py's own worker thread, from no answer at all."""
    def join():
        if motion._asking is not None:
            motion._asking.join(20)
    join()                          # a question an earlier test's window asked
    for name in ('_last_answer', '_asked_at', '_asking'):
        patcher = mock.patch.object(motion, name, None)
        patcher.start()
        testcase.addCleanup(patcher.stop)
    for patcher in (mock.patch.object(motion.sys, 'platform', 'linux'),
                    mock.patch.object(motion, 'client_animations_enabled', enabled)):
        patcher.start()
        testcase.addCleanup(patcher.stop)
    testcase.addCleanup(join)


class Angle(unittest.TestCase):
    def test_a_logo_in_the_middle_is_lit_from_straight_above_at_any_height(self):
        for y in (0, 300, 1079):
            self.assertEqual(light_angle(QPointF(960, y), SCREEN), 0, y)

    def test_a_logo_at_the_left_is_lit_from_the_right_and_the_other_way_round(self):
        # 800 px beside the lamp and 300 + 480 px under it: atan(800 / 780) = 45.7 degrees
        self.assertEqual(light_angle(QPointF(160, 300), SCREEN), -45)
        self.assertEqual(light_angle(QPointF(1760, 300), SCREEN), 45)

    def test_the_angle_goes_in_steps_and_never_past_the_limit(self):
        seen = {light_angle(QPointF(x, y), SCREEN) for x in range(-300, 2300, 10)
                for y in range(-200, 1200, 20)}
        self.assertEqual(seen, set(range(-MOST, MOST + 1, STEP)))
        self.assertEqual((MOST, STEP, len(seen)), (60, 3, 41))

    def test_the_limit_holds_at_the_edges_and_above_the_lamp(self):
        self.assertEqual(light_angle(QPointF(0, 0), SCREEN), -60)       # 63 degrees without it
        self.assertEqual(light_angle(QPointF(1919, 0), SCREEN), 60)
        self.assertEqual(light_angle(QPointF(1919, -2000), SCREEN), 60)

    def test_the_lamp_hangs_over_its_own_screen(self):
        second = QRect(1920, 200, 2560, 1440)
        self.assertEqual(light_angle(QPointF(1920 + 1280, 700), second), 0)
        self.assertLess(light_angle(QPointF(1930, 700), second), -30)
        self.assertGreater(light_angle(QPointF(1910, 700), SCREEN), 30)


class Picture(unittest.TestCase):
    def setUp(self):
        icons._logo_images.clear()
        self.addCleanup(icons._logo_images.clear)

    def test_it_is_the_large_pictures_recipe_at_every_ratio_and_angle(self):
        make_logo = load_make_logo()
        for physical in (96, 144, 192):
            for light in (0, 42, -60):
                drawn = icons._logo_image(physical, 0.0, light)
                self.assertLessEqual(largest_difference(drawn, make_logo.soft_image(physical, light)), 12,
                                     (physical, light))
        self.assertGreater(largest_difference(icons._logo_image(96, 0.0, 42), make_logo.soft_image(96, -42)),
                           100, 'control: the other side is another picture')

    def test_without_a_light_it_is_todays_logo_and_neither_replaces_the_other(self):
        today = icons._logo_image(96).copy()
        lit = icons._logo_image(96, 0.0, 0).copy()
        self.assertGreater(largest_difference(today, lit), 0)
        self.assertEqual(icons._logo_image(96), today)
        self.assertEqual(icons._logo_image(96, 0.0, 0), lit)

    def test_the_turning_nib_has_the_same_light(self):
        rest = icons._logo_image(192, 0.0, 45)
        back = icons._logo_image(192, 180.0, 45)        # the nib from behind looks the same (#75)
        self.assertLessEqual(largest_difference(rest, back), 20)
        self.assertGreater(largest_difference(rest, icons._logo_image(192, 180.0, -45)), 100, 'control')

    def test_drawing_does_not_read_the_artwork_again(self):
        icons._logo_image(96, 0.0, 3)
        icons._logo_image(96, 30.0, 3)
        with mock.patch.object(icons, '_logo_source', side_effect=AssertionError('read again')):
            icons._logo_image(96, 0.0, 6)
            icons._logo_image(96, 30.0, 6)

    def test_a_blend_is_close_to_the_picture_drawn_at_that_angle(self):
        worst = {}
        for physical in (96, 144, 192):
            for below in (-60, -33, -3, 0, 30, 57):
                for part in (0.25, 0.5, 0.75):
                    light = below + part * STEP
                    blend = pixels(icons._logo_image_between(physical, light))
                    exact = pixels(icons._logo_image(physical, 0.0, light))
                    worst[physical] = max(worst.get(physical, 0), abs(blend - exact).max())
            a_step = abs(pixels(icons._logo_image(physical, 0.0, 0)) - pixels(icons._logo_image(physical, 0.0, 3)))
            self.assertGreater(a_step.max(), 2 * worst[physical], 'control: without a blend it is a visible step')
        self.assertLessEqual(max(worst.values()), 5, worst)

    def test_a_blend_is_a_real_mix_also_at_the_half_transparent_corners(self):
        first, second = (pixels(icons._logo_image(96, 0.0, light)) for light in (30, 33))
        half = (first[..., 3] > 0) & (first[..., 3] < 255)
        self.assertGreater(half.sum(), 10, 'control: the corners have such pixels')
        self.assertTrue((first[..., 3] == second[..., 3]).all(), 'control: the light changes no outline')
        for part in (0.1, 0.5, 0.9):
            blend = pixels(icons._logo_image_between(96, 30 + part * STEP))
            self.assertLessEqual(abs(blend - (first * (1 - part) + second * part)).max(), 1.5, part)
            self.assertLessEqual(abs(blend[half] - first[half])[:, 3].max(), 1, part)
            self.assertEqual(blend[48, 48, 3], 255, 'the middle stays opaque')

    def test_a_blend_keeps_only_the_two_pictures_beside_it(self):
        for light in (30.4, 31.0, 32.9, 30, 33.0):
            icons.logo_pixmap(96, 1.0, 0.0, light)
        self.assertEqual(set(icons._logo_images), {(96, 30), (96, 33)})
        self.assertEqual(icons.logo_pixmap(96, 1.0, 0.0, 33.0).toImage(), icons._logo_image(96, 0.0, 33))


class WindowCase(unittest.TestCase):
    """A real window with a logo in a page that scrolls, on the offscreen platform, which moves windows."""

    animations = True           # what the desktop says

    def setUp(self):
        answer_reduced_motion(self, lambda: self.animations)
        icons._logo_images.clear()
        self.addCleanup(icons._logo_images.clear)
        self.window = QWidget()
        self.addCleanup(self.tear_down)
        self.page = QWidget()
        layout = QVBoxLayout(self.page)
        layout.addStretch(1)
        self.logo = aw.add_logo(self.page, spin=True, light=True)
        self.scroll = QScrollArea()
        self.scroll.setWidget(self.page)
        self.scroll.setWidgetResizable(True)
        self.page.setMinimumHeight(3000)
        outer = QVBoxLayout(self.window)
        outer.addWidget(self.scroll)
        self.window.resize(300, 300)
        self.screen = self.window.screen().geometry()
        self.place(self.screen.center().x())
        self.light = self.logo.light
        self.glide = self.light.glide
        self.window.show()
        self.wait_until_painted()

    def tear_down(self):
        if shiboken6.isValid(self.window):
            self.window.close()
            self.window.deleteLater()
        QCoreApplication.sendPostedEvents(None, QEvent.DeferredDelete)

    def wait_until_painted(self):
        assert_within(self, lambda: self.light._seen, 'the logo to be painted')

    def at(self, ms):
        """The angle shown `ms` after the start of the glide."""
        self.glide.animation.pause()
        self.glide.animation.setCurrentTime(ms)
        return self.light.shown()

    def wait_until_at_rest(self):
        assert_within(self, lambda: not self.glide.is_running(), 'the glide to end')

    def place(self, x, y=100):
        """Move the window so that its middle is at `x`."""
        self.window.move(x - self.window.width() // 2, y)

    def drawn(self):
        """[(physical, nib angle, light)] of the pictures that were really drawn, as they come."""
        calls = []
        real = icons._logo_image

        def spy(physical, nib_angle=0.0, light=None):
            if nib_angle or (physical, light) not in icons._logo_images:
                calls.append((physical, nib_angle, light))
            return real(physical, nib_angle, light)
        patcher = mock.patch.object(icons, '_logo_image', spy)
        patcher.start()
        self.addCleanup(patcher.stop)
        return calls

    def paints(self):
        """The logo's repaints as they are asked for."""
        asked = []
        patcher = mock.patch.object(aw.LogoBanner, 'update', lambda logo: asked.append(logo.light.angle))
        patcher.start()
        self.addCleanup(patcher.stop)
        return asked


class Following(WindowCase):
    def test_the_light_follows_the_window(self):
        self.assertEqual(self.logo.light.angle, 0)
        self.place(self.screen.left())
        self.assertLess(self.logo.light.angle, -20)
        self.place(self.screen.right())
        self.assertGreater(self.logo.light.angle, 20)

    def test_the_picture_painted_is_the_one_of_the_angle(self):
        self.place(self.screen.left())
        self.wait_until_at_rest()
        APP.processEvents()
        angle = self.logo.light.angle
        self.assertIn((round(self.logo.width() * self.logo.devicePixelRatioF()), angle), icons._logo_images)
        self.assertEqual(self.logo.logo_pixmap(1.0).toImage(),
                         icons.logo_pixmap(self.logo.width(), 1.0, 0.0, angle).toImage())

    def test_a_move_that_keeps_the_angle_asks_for_no_repaint(self):
        asked = self.paints()
        middle = self.screen.center().x()
        for x in range(middle, middle + 6):
            self.place(x)
        self.assertFalse(self.glide.is_running())
        self.assertEqual(asked, [])
        self.place(self.screen.left())
        assert_within(self, lambda: asked, 'control: a repaint after a move that changes it')

    def test_each_angle_is_drawn_once_and_a_glide_needs_no_others(self):
        calls = self.drawn()
        for _ in range(3):
            for x in range(self.screen.left(), self.screen.right(), 10):
                self.place(x)
                if self.glide.is_running():
                    self.at(100)
                self.logo.repaint()
        self.assertGreater(len(calls), 20, 'control: the angle changed on the way')
        self.assertEqual(len(calls), len(set(calls)), calls)
        self.assertLessEqual(len(calls), 41)
        self.assertLessEqual({light for _, light in icons._logo_images}, set(range(-MOST, MOST + 1, STEP)))

    def test_nothing_happens_while_it_is_hidden_and_the_next_show_catches_up(self):
        for hide, show in ((self.scroll.hide, self.scroll.show), (self.window.hide, self.window.show)):
            self.place(self.screen.center().x())
            APP.processEvents()
            self.assertEqual(self.logo.light.angle, 0)
            hide()
            with mock.patch.object(logo_light, 'light_angle', wraps=light_angle) as asked:
                self.place(self.screen.left())
                APP.processEvents()
                asked.assert_not_called()
                show()
                APP.processEvents()
                asked.assert_called()
            self.assertLess(self.logo.light.angle, -20)

    def test_nothing_happens_while_it_is_minimised_and_it_catches_up_after(self):
        self.window.showMinimized()
        assert_within(self, self.window.isMinimized, 'the window to be minimised')
        # The offscreen platform does not carry out a move of a minimised window, so the screen changes
        other = mock.Mock()
        other.geometry.return_value = QRect(self.screen.center().x(), 0, 4000, 2000)
        with mock.patch.object(logo_light.QGuiApplication, 'screenAt', return_value=other), \
                mock.patch.object(logo_light, 'light_angle', wraps=light_angle) as asked:
            QCoreApplication.sendEvent(self.window, QEvent(QEvent.ScreenChangeInternal))
            self.place(self.screen.center().x() + 1)
            APP.processEvents()
            asked.assert_not_called()
            self.window.showNormal()
            assert_within(self, lambda: self.logo.light.angle < -20, 'the light to catch up')

    def test_a_page_that_scrolls_moves_the_logo_too(self):
        self.place(self.screen.left())
        before = self.logo.light.angle
        bar = self.scroll.verticalScrollBar()
        self.assertGreater(bar.maximum(), 1000, 'control: the page scrolls')
        bar.setValue(150)       # nearer to the lamp's height: lit more from the side
        self.assertLess(self.logo.light.angle, before)

    def test_another_screen_is_noticed_without_a_move(self):
        other = mock.Mock()
        other.geometry.return_value = QRect(self.screen.center().x(), 0, 4000, 2000)
        with mock.patch.object(logo_light.QGuiApplication, 'screenAt', return_value=other):
            QCoreApplication.sendEvent(self.window, QEvent(QEvent.ScreenChangeInternal))
        self.assertLess(self.logo.light.angle, -20)

    def test_on_wayland_the_light_stays_straight_above(self):
        with mock.patch.object(logo_light.QGuiApplication, 'platformName', return_value='wayland'):
            self.place(self.screen.left())
            self.assertEqual(self.logo.light.angle, 0)
        self.place(self.screen.left() + 1)
        self.assertLess(self.logo.light.angle, -20, 'control: elsewhere the same move turns it')

    def test_a_logo_outside_every_screen_uses_its_windows_screen(self):
        self.place(self.screen.left() - 5000)
        self.assertIsNone(QGuiApplication.screenAt(self.logo.mapToGlobal(self.logo.rect().center())))
        self.assertEqual(self.logo.light.angle, -MOST)


class Gliding(WindowCase):
    MS = tokens.LOGO_LIGHT_MS

    def test_it_passes_between_the_steps_and_ends_exactly_at_the_new_angle(self):
        self.assertEqual(self.MS, tokens.DURATION_FAST_MS)
        self.place(self.screen.left())
        to = self.light.angle
        self.assertLess(to, -20)
        way = [self.at(ms) for ms in range(0, self.MS, 16)]
        self.assertEqual(way[0], 0)
        self.assertEqual(way, sorted(way, reverse=True))
        self.assertGreater(len([a for a in way if a % STEP]), 8, way)
        self.assertEqual(self.logo.logo_pixmap(1.0).toImage(),
                         icons.logo_pixmap(self.logo.width(), 1.0, 0.0, way[-1]).toImage())
        self.assertEqual(self.at(self.MS), to)
        self.assertFalse(self.glide.is_running())

    def test_a_new_target_on_the_way_keeps_the_place_and_the_direction(self):
        self.place(self.screen.left())
        self.at(self.MS // 2 - 2)
        here = self.at(self.MS // 2)
        self.place(self.screen.right())
        self.assertGreater(self.light.angle, 20)
        self.assertAlmostEqual(self.at(0), here, delta=0.01)
        self.assertLess(self.at(8), here, 'it bends round, it does not turn on the spot')
        self.assertEqual(self.at(self.MS), self.light.angle)

    def test_a_move_that_keeps_the_target_does_not_start_it_again(self):
        self.place(self.screen.left())
        self.at(100)
        shown = self.light.shown()
        self.place(self.screen.left() + 1)
        self.assertEqual((self.glide.animation.currentTime(), self.light.shown()), (100, shown))

    def test_a_window_system_that_only_tells_the_state_of_the_window(self):
        """Minimised without a hide and restored without a show; offscreen sends those, too."""
        changed = QEvent(QEvent.WindowStateChange)
        self.place(self.screen.left())
        self.at(100)
        self.window.isMinimized = lambda: True
        self.light.eventFilter(self.window, changed)
        self.assertFalse(self.glide.is_running())
        self.place(self.screen.right())
        self.window.isMinimized = lambda: False
        self.light.eventFilter(self.window, changed)
        self.assertGreater(self.light.angle, 20)
        self.assertEqual(self.light.shown(), self.light.angle, 'in place at once')

    def test_it_never_swings_over_the_limit(self):
        self.light.angle = MOST
        self.glide.start(20)
        self.assertEqual(self.light.shown(), MOST)
        self.light.angle = -MOST
        self.glide.start(-20)
        self.assertEqual(self.light.shown(), -MOST)

    def test_a_tick_that_changes_nothing_visible_paints_nothing_but_the_last_one_does(self):
        self.assertLessEqual(logo_light.LEAST, 1, 'not a step that the eye can see')
        self.place(self.screen.left())
        self.at(100)
        self.logo.repaint()
        asked, shown = self.paints(), self.light.shown()
        for past in (logo_light.LEAST / 2, logo_light.LEAST):
            with mock.patch.object(self.light, 'shown', return_value=shown - past):
                self.glide.moved.emit()
            self.assertEqual(len(asked), past >= logo_light.LEAST, past)
        asked.clear()
        self.light._painted = self.light.angle + 0.01
        self.at(self.MS)
        self.assertEqual(len(asked), 1, 'the last tick')

    def test_nothing_runs_and_nothing_is_painted_once_it_is_at_rest(self):
        with mock.patch.object(motion, 'ASK_AGAIN_S', 0.05):
            asked = self.paints()
            self.place(self.screen.left())
            assert_within(self, lambda: len(asked) > 2, 'control: the repaints of the glide')
            self.wait_until_at_rest()
            assert_within(self, lambda: not self.light._look_again.isActive(), 'the last question')
            self.assertEqual(self.glide.animation.state(), QAbstractAnimation.Stopped)
            asked.clear()
            wait_out_timers(self, 200)
            self.assertEqual(asked, [])
            self.assertFalse(self.light._look_again.isActive())

    def test_the_first_show_puts_it_in_place_at_once(self):
        window = QWidget()
        self.addCleanup(window.deleteLater)
        QVBoxLayout(window)
        light = aw.add_logo(window, light=True).light
        window.move(self.screen.left(), 100)
        window.grab()               # a picture nobody saw
        window.show()
        self.assertLess(light.angle, -20)
        self.assertEqual(light.shown(), light.angle)
        window.move(self.screen.right() - window.width(), 100)      # a window manager places it
        self.assertGreater(light.angle, 20)
        self.assertEqual(light.shown(), light.angle)
        assert_within(self, lambda: light._seen, 'the logo to be painted')
        window.move(self.screen.left(), 100)
        self.assertTrue(light.glide.is_running(), 'control: after that it glides')

    def test_hiding_ends_it_and_the_next_show_is_in_place(self):
        for hide, show in ((self.scroll.hide, self.scroll.show), (self.window.hide, self.window.show)):
            self.place(self.screen.center().x())
            self.wait_until_at_rest()
            self.wait_until_painted()
            self.place(self.screen.left())
            APP.processEvents()     # offscreen drops a move while hidden that follows another too closely
            self.assertTrue(self.glide.is_running(), 'control')
            hide()
            self.assertFalse(self.glide.is_running())
            self.assertEqual(self.glide.animation.state(), QAbstractAnimation.Stopped)
            self.assertFalse(self.light._look_again.isActive())
            self.place(self.screen.right())
            glided = []
            self.glide.moved.connect(lambda: glided.append(self.light.shown()))
            APP.processEvents()
            show()
            self.assertGreater(self.light.angle, 20)
            self.assertEqual(self.light.shown(), self.light.angle)
            self.wait_until_painted()
            self.assertEqual(glided, [])

    def test_minimising_ends_it_and_the_old_picture_does_not_come_back(self):
        self.place(self.screen.left())
        self.assertTrue(self.glide.is_running(), 'control')
        asked = self.paints()
        self.window.showMinimized()
        assert_within(self, lambda: not self.glide.is_running(), 'the glide to end')
        self.assertTrue(self.window.isMinimized())
        self.assertEqual(self.glide.animation.state(), QAbstractAnimation.Stopped)
        self.assertTrue(asked, 'the picture of the way is replaced')
        self.assertFalse(self.light._look_again.isActive())
        self.window.showNormal()
        assert_within(self, lambda: not self.window.isMinimized(), 'the window to come back')
        self.assertEqual(self.light.shown(), self.light.angle)

    def test_a_logo_scrolled_out_of_the_view_does_not_glide(self):
        self.scroll.verticalScrollBar().setValue(1000)
        self.assertTrue(self.logo.isVisible())
        self.place(self.screen.left())
        self.assertLess(self.light.angle, -20)
        self.assertFalse(self.glide.is_running())

    def test_the_turning_nib_is_drawn_at_the_exact_angle_and_not_kept(self):
        self.place(self.screen.left())
        shown = self.at(100)
        self.assertTrue(shown % STEP, 'control')
        icons._logo_images.clear()
        self.logo._nib_angle = 40.0
        self.assertEqual(self.logo.logo_pixmap(1.0).toImage(),
                         icons._logo_image(self.logo.width(), 40.0, shown))
        self.assertEqual(icons._logo_images, {})


class ReducedMotion(WindowCase):
    def test_the_light_is_straight_above_wherever_the_window_is(self):
        self.animations = False
        motion._asked_at = None
        motion.ask_for_reduced_motion()
        motion._asking.join(20)
        for x in (self.screen.left(), self.screen.right()):
            self.place(x)
            self.assertEqual((self.light.angle, self.light.shown()), (0, 0))
        self.assertFalse(self.glide.is_running())

    def test_an_answer_that_comes_after_the_show_is_used_without_a_move(self):
        go = threading.Event()
        self.addCleanup(go.set)
        self.window.hide()
        self.place(self.screen.left())
        motion._asking.join(20)
        motion._asking = motion._asked_at = motion._last_answer = None
        with mock.patch.object(motion, 'client_animations_enabled', lambda: go.wait(20) and False):
            self.window.show()
            self.wait_until_painted()
            self.assertLess(self.light.angle, -20, 'control: the answer is not in and nothing waits for it')
            wait_out_timers(self, 3 * motion.ANSWER_LOOK_MS)
            go.set()
            assert_within(self, lambda: self.light.angle == 0, 'the light to go straight above')
            self.assertFalse(self.glide.is_running(), 'without a glide')

    def test_a_change_of_the_setting_is_used_after_the_next_move(self):
        with mock.patch.object(motion, 'ASK_AGAIN_S', 0.3):
            self.place(self.screen.left())
            self.wait_until_at_rest()
            motion._asking.join(20)
            motion._asked_at = motion.time.monotonic()      # asked a moment ago: a move asks nothing
            self.animations = False
            self.place(self.screen.left() + 1)
            self.assertLess(self.light.angle, -20, 'control')
            assert_within(self, lambda: self.light.angle == 0, 'the light to go straight above')
            assert_within(self, lambda: not self.light._look_again.isActive(), 'the last question')
            self.animations = True
            self.place(self.screen.left())
            assert_within(self, lambda: self.light.angle < -20, 'the light to follow the window again')

    def test_a_glide_on_its_way_ends_at_once(self):
        self.place(self.screen.left())
        self.at(100)
        asked = self.paints()
        with mock.patch.object(motion, 'motion_reduced', return_value=True):
            self.light.follow()
        self.assertEqual((self.light.shown(), self.glide.is_running()), (0, False))
        self.assertEqual(asked, [0], 'one repaint')


ALL = set(range(-MOST, MOST + 1, STEP))


class DrawingAhead(WindowCase):
    """The pictures of the other angles are drawn before a move needs them."""

    def setUp(self):
        super().setUp()
        self.window.activateWindow()
        assert_within(self, self.window.isActiveWindow, 'the window to be active')
        APP.processEvents()
        self.ahead = self.light._ahead

    def kept(self, ratio=1.0):
        side = round(self.logo.width() * ratio)
        return {light for size, light in icons._logo_images if size == side and light is not None}

    def tick(self):
        """What the timer does, now."""
        self.ahead.stop()
        self.light._draw_ahead()

    def after_the_pause_of_the_show(self):
        self.light._ahead_from = 0.0

    def test_it_waits_after_the_first_paint_and_after_a_move(self):
        self.assertTrue(self.ahead.isActive())
        self.assertGreater(self.ahead.interval(), 1500)
        self.assertLessEqual(self.ahead.interval(), logo_light.AHEAD_AFTER_SHOW_MS)
        self.place(self.screen.center().x() + 1)
        self.assertGreater(self.ahead.interval(), 1000, 'a window manager placing the window shortens nothing')
        self.after_the_pause_of_the_show()
        self.ahead.start(12345)
        self.logo.repaint()
        self.assertEqual(self.ahead.interval(), 12345, 'a paint does not put it off')
        self.place(self.screen.center().x())
        self.assertEqual(self.ahead.interval(), logo_light.AHEAD_AFTER_MOVE_MS, 'a move does')
        self.assertEqual(self.kept(), {0})

    def test_one_picture_a_tick_the_nearest_first_until_all_are_kept(self):
        self.place(self.screen.left() + 200)
        self.wait_until_at_rest()
        self.logo.repaint()
        here = self.light.angle
        self.assertLess(here, -10)
        icons._logo_images.clear()
        self.logo.repaint()
        calls = self.drawn()
        with mock.patch.object(icons, '_logo_source', side_effect=AssertionError('a file is read')):
            for n in range(1, 41):
                self.assertTrue(self.ahead.isActive(), n)
                self.tick()
                self.assertEqual(len(calls), n)
                self.assertEqual(self.ahead.isActive(), n < 40, n)
                if n < 40:
                    self.assertEqual(self.ahead.interval(), logo_light.AHEAD_GAP_MS)
        self.assertEqual({(size, nib) for size, nib, _ in calls}, {(self.logo.width(), 0.0)})
        self.assertEqual({light - here for _, _, light in calls[:4]}, {-6, -3, 3, 6})
        away = [abs(light - here) for _, _, light in calls]
        self.assertEqual(away, sorted(away))
        self.assertEqual(self.kept(), ALL)
        self.logo.repaint()
        self.place(self.screen.center().x())
        self.wait_until_at_rest()
        self.logo.repaint()
        self.assertFalse(self.ahead.isActive(), 'all are kept: no timer any more')

    def test_the_timer_draws_them_all_and_paints_nothing(self):
        painted = []

        class Paints(QObject):
            def eventFilter(self, watched, event):      # noqa: N802
                if event.type() == QEvent.Paint:
                    painted.append(watched)
                return False
        spy = Paints()
        self.logo.installEventFilter(spy)
        self.window.installEventFilter(spy)
        self.logo.repaint()
        self.assertTrue(painted, 'control')
        painted.clear()
        with mock.patch.object(logo_light, 'AHEAD_AFTER_MOVE_MS', 1), mock.patch.object(logo_light, 'AHEAD_GAP_MS', 1):
            self.after_the_pause_of_the_show()
            self.ahead.stop()
            self.light._plan_ahead()
            assert_within(self, lambda: self.kept() == ALL, 'all the pictures')
        self.assertFalse(self.ahead.isActive())
        APP.processEvents()
        self.assertEqual(painted, [])

    def stopped(self, what):
        """Nothing waits to be drawn, and a tick that is due all the same draws nothing."""
        before = len(self.kept())
        self.assertFalse(self.ahead.isActive(), what)
        self.light._draw_ahead()
        self.assertEqual(len(self.kept()), before, what)
        self.assertFalse(self.ahead.isActive(), what)

    def goes_on(self, what):
        assert_within(self, self.ahead.isActive, f'the drawing ahead to go on after: {what}')
        before = len(self.kept())
        self.tick()
        self.assertEqual(len(self.kept()), before + 1, what)

    def test_it_stops_while_the_logo_cannot_be_seen_and_goes_on_after(self):
        bar = self.scroll.verticalScrollBar()
        self.window.isActiveWindow = self.window.isVisible     # offscreen activates no window a second time
        for what, stop, go in (('the page is hidden', self.scroll.hide, self.scroll.show),
                               ('the window is hidden', self.window.hide, self.window.show),
                               ('scrolled away', lambda: bar.setValue(1000), lambda: bar.setValue(0))):
            with self.subTest(what):
                self.goes_on('the last case')
                stop()
                self.stopped(what)
                self.logo.grab()        # a picture nobody sees is painted all the same
                self.stopped(what)
                go()
                self.goes_on(what)

    def test_it_stops_while_the_window_is_minimised_or_not_active(self):
        for what, state, value, event in (
                ('minimised', 'isMinimized', True, QEvent(QEvent.WindowStateChange)),
                ('not active', 'isActiveWindow', False, QEvent(QEvent.WindowDeactivate))):
            with self.subTest(what):
                self.goes_on('the last case')
                setattr(self.window, state, lambda value=value: value)
                self.light.eventFilter(self.logo, event)
                self.stopped(what)
                self.logo.grab()
                self.stopped(what)
                setattr(self.window, state, lambda value=value: not value)
                back = QEvent.WindowStateChange if what == 'minimised' else QEvent.WindowActivate
                self.light.eventFilter(self.logo, QEvent(back))
                self.logo.repaint()
                self.goes_on(what)

    def test_becoming_active_starts_it_without_a_paint_of_the_logo(self):
        self.window.isActiveWindow = lambda: False
        QCoreApplication.sendEvent(self.logo, QEvent(QEvent.WindowDeactivate))
        self.stopped('not active')
        self.window.isActiveWindow = lambda: True
        QCoreApplication.sendEvent(self.logo, QEvent(QEvent.WindowActivate))
        self.assertTrue(self.ahead.isActive())

    def test_it_stops_during_a_glide_and_goes_on_after(self):
        self.goes_on('the show')
        self.place(self.screen.left())
        self.assertTrue(self.glide.is_running(), 'control')
        self.stopped('a glide')
        self.at(100)
        self.logo.repaint()
        self.stopped('a paint on the way')
        self.at(tokens.LOGO_LIGHT_MS)
        self.goes_on('the glide')

    def test_it_stops_while_the_nib_turns_and_goes_on_after(self):
        self.goes_on('the show')
        self.assertTrue(self.logo.spin())
        self.ahead.stop()
        self.stopped('the turn')
        self.logo._spin.setCurrentTime(100)
        self.logo.repaint()
        self.stopped('a paint during the turn')
        self.logo._spin.setCurrentTime(tokens.LOGO_SPIN_MS)
        self.assertFalse(self.logo.is_spinning(), 'control')
        self.goes_on('the turn')

    def test_another_pixel_ratio_gets_its_own_set_and_the_old_one_stays(self):
        self.goes_on('the show')
        while self.ahead.isActive():
            self.tick()
        self.assertEqual(self.kept(), ALL)
        self.logo.devicePixelRatioF = lambda: 2.0
        self.light._draw_ahead()
        self.assertEqual(self.kept(2.0), set(), 'not before the logo was painted there')
        self.logo.repaint()
        while self.ahead.isActive():
            self.tick()
        self.assertEqual((self.kept(2.0), self.kept()), (ALL, ALL))

    def test_the_wish_for_reduced_motion_ends_it(self):
        self.assertTrue(self.ahead.isActive(), 'control')
        with mock.patch.object(motion, 'motion_reduced', return_value=True):
            self.light._take()
            self.stopped('reduced motion')
        self.light._take()
        self.goes_on('reduced motion')

    def test_a_window_destroyed_before_the_next_tick(self):
        errors = TearingDown.errors(self)
        self.ahead.stop = lambda: None      # the events of the destruction would stop it before its end
        self.ahead.start(1)
        kept = len(icons._logo_images)
        shiboken6.delete(self.window)
        self.assertFalse(shiboken6.isValid(self.ahead), 'the timer goes with the window')
        wait_out_timers(self, 50)
        self.assertEqual((errors, len(icons._logo_images)), ([], kept))


class NothingAhead(WindowCase):
    """Straight above for ever: no timer from the first show on."""

    def nothing_ahead(self):
        self.logo.repaint()
        self.place(self.screen.left())
        self.logo.repaint()
        QCoreApplication.sendEvent(self.logo, QEvent(QEvent.WindowActivate))
        self.assertEqual(self.light.shown(), 0, 'control')
        self.assertFalse(self.light._ahead.isActive())
        self.light._draw_ahead()
        self.assertEqual({light for _, light in icons._logo_images}, {0})


class NothingAheadWithReducedMotion(NothingAhead):
    animations = False

    def setUp(self):
        with mock.patch.object(motion, 'motion_reduced', return_value=True):
            super().setUp()
            motion._asking.join(20)

    def test_nothing_is_drawn_ahead(self):
        self.nothing_ahead()


class NothingAheadOnWayland(NothingAhead):
    def setUp(self):
        patcher = mock.patch.object(logo_light.QGuiApplication, 'platformName', return_value='wayland')
        patcher.start()
        self.addCleanup(patcher.stop)
        super().setUp()

    def test_nothing_is_drawn_ahead(self):
        self.nothing_ahead()


class TearingDown(WindowCase):
    def errors(self):
        """What Python prints for an error in a slot or an event filter."""
        seen = []
        for hook in ('excepthook', 'unraisablehook'):
            patcher = mock.patch.object(sys, hook, lambda *args: seen.append(args))
            patcher.start()
            self.addCleanup(patcher.stop)
        return seen

    def test_the_window_is_destroyed_in_the_middle_of_a_glide(self):
        errors = self.errors()
        self.place(self.screen.left())
        self.at(100)
        self.glide.animation.resume()
        animation = self.glide.animation
        shiboken6.delete(self.window)
        self.assertFalse(shiboken6.isValid(self.logo))
        wait_out_timers(self, 50)
        self.assertFalse(shiboken6.isValid(animation))
        self.assertEqual(errors, [])

    def test_an_event_after_the_end_does_not_raise(self):
        light, move = self.light, QEvent(QEvent.Move)
        shiboken6.delete(self.logo)
        self.assertIs(light.eventFilter(self.window, move), False)      # the light went with the logo

    def test_an_event_after_the_collector_took_its_attributes_does_not_raise(self):
        light = self.light
        light.__dict__.clear()
        self.assertIs(light.eventFilter(self.window, QEvent(QEvent.Move)), False)


class InTheProgram(unittest.TestCase):
    def test_it_is_on(self):
        self.assertIs(logo_light.FOLLOWS_THE_WINDOW, True)

    def test_a_logo_without_it_watches_nothing_and_is_lit_from_straight_above(self):
        logo = aw.LogoBanner(spin=True)
        self.addCleanup(logo.deleteLater)
        self.assertIsNone(logo.light)
        self.assertEqual(logo.findChildren(QObject), [], 'no filter, no Glide, no timer')
        for angle in (0.0, 70.0):       # its shadows fade like those of the one with the light
            shown = logo.logo_pixmap(1.0, angle).toImage()
            self.assertEqual(shown, icons.logo_pixmap(logo.width(), 1.0, angle, 0).toImage(), angle)
            self.assertNotEqual(shown, icons.logo_pixmap(logo.width(), 1.0, angle).toImage(), 'control: hard')

class TwoScreens(unittest.TestCase):
    """Two real screens of different device pixel ratios, in a process of their own."""

    CODE = """
import json, sys
sys.path[:0] = [sys.argv[1] + '/src', sys.argv[1] + '/tools']
from PySide6.QtWidgets import QApplication
app = QApplication([])
import try_logo_light
from whisperwriter import icons
from whisperwriter.ui import motion
motion.client_animations_enabled = lambda: True
window = try_logo_light.build(try_logo_light.TEXTS['en'])
window.show()
seen = []
for x in (0, 1000, 1290, 2500):
    window.move(x, 200)
    app.processEvents()
    seen.append(window.lit.light.angle)
print(json.dumps({'screens': len(app.screens()), 'angles': seen,
                  'sizes': sorted({key[0] for key in icons._logo_images if key[1] is not None}),
                  'side': window.lit.width()}))
window.close()
window.deleteLater()
app.processEvents()
"""

    def test_the_lamp_belongs_to_the_screen_that_shows_the_middle_of_the_logo(self):
        with tempfile.TemporaryDirectory() as folder:
            screens = os.path.join(folder, 'screens.json')
            with open(screens, 'w', encoding='utf-8') as f:
                json.dump({'screens': [
                    {'name': 'one', 'x': 0, 'y': 0, 'width': 1280, 'height': 1024, 'dpr': 1},
                    {'name': 'two', 'x': 1280, 'y': 0, 'width': 1600, 'height': 1200, 'dpr': 2}]}, f)
            run = subprocess.run([sys.executable, '-c', self.CODE, REPO], capture_output=True, text=True,
                                 timeout=120, env=dict(os.environ, QT_QPA_PLATFORM=f'offscreen:configfile={screens}'))
        self.assertEqual(run.returncode, 0, run.stderr)
        seen = json.loads(run.stdout.splitlines()[-1])
        self.assertEqual(seen['screens'], 2, 'control: the platform has two screens')
        one_left, one_right, two_left, two_right = seen['angles']
        self.assertLess(one_left, -20, seen)
        self.assertGreater(one_right, 20, seen)
        self.assertLess(two_left, -20, seen)        # 290 px further right, and lit from the other side
        self.assertGreater(two_right, 20, seen)


class TheTrial(unittest.TestCase):
    def setUp(self):
        answer_reduced_motion(self, lambda: True)

    def test_the_control_for_reduced_motion_puts_the_light_straight_above(self):
        texts = try_logo_light.TEXTS['zh_TW']
        window = try_logo_light.build(texts)
        self.addCleanup(window.deleteLater)
        self.addCleanup(window.close)
        window.show()
        try_logo_light.check(window)
        self.assertGreater(window.lit.light.angle, 0, 'control')
        window.still.setChecked(True)
        self.assertEqual(window.lit.light.shown(), 0)
        self.assertEqual(window.where.text(), texts['reduced'])
        window.still.setChecked(False)
        self.assertGreater(window.lit.light.angle, 0)
        self.assertNotEqual(window.where.text(), texts['reduced'])

    def test_the_check_runs_and_the_switch_shows_todays_logo(self):
        window = try_logo_light.build(try_logo_light.TEXTS['zh_TW'])
        self.addCleanup(window.deleteLater)
        self.addCleanup(window.close)
        window.show()
        angles = try_logo_light.check(window)
        self.assertLess(angles[0], 0)
        self.assertIn(str(abs(angles[2])), window.where.text())
        today = window.today.logo_pixmap(1.0).toImage()
        self.assertNotEqual(window.lit.logo_pixmap(1.0).toImage(), today)
        window.switch.setChecked(False)
        self.assertEqual(window.lit.logo_pixmap(1.0).toImage(), today)
        window.switch.setChecked(True)
        self.assertNotEqual(window.lit.logo_pixmap(1.0).toImage(), today)

    def test_both_languages_have_every_text(self):
        self.assertEqual(set(try_logo_light.TEXTS['en']), set(try_logo_light.TEXTS['zh_TW']))


if __name__ == '__main__':
    unittest.main()
