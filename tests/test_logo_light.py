# Copyright 2026 Iblis Lin <iblis@apache.org>
# SPDX-License-Identifier: Apache-2.0
"""
#273: the status page's logo lit by a lamp over the middle of the screen's upper edge, so that its
shadows turn while the window moves: the angle (ui/logo_light.py), the picture for an angle
(icons._logo_image with `light`), and that nothing is drawn or repainted without need. It is off in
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
import unittest
from unittest import mock

REPO = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path[:0] = [os.path.join(REPO, 'src'), os.path.join(REPO, 'tools')]
os.environ.setdefault('QT_QPA_PLATFORM', 'offscreen')

from PySide6.QtCore import QCoreApplication, QEvent, QPointF, QRect  # noqa: E402
from PySide6.QtGui import QGuiApplication, QImage  # noqa: E402
from PySide6.QtWidgets import QApplication, QScrollArea, QVBoxLayout, QWidget  # noqa: E402

APP = QApplication.instance() or QApplication([])

from whisperwriter import icons  # noqa: E402
from whisperwriter.ui import app_window as aw, logo_light  # noqa: E402
from whisperwriter.ui.logo_light import MOST, STEP, light_angle  # noqa: E402
import try_logo_light  # noqa: E402
from wait_support import assert_within  # noqa: E402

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


class Following(unittest.TestCase):
    """A real window with a logo in a page that scrolls, on the offscreen platform, which moves windows."""

    def setUp(self):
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
        self.window.show()
        APP.processEvents()

    def tear_down(self):
        self.window.close()
        self.window.deleteLater()
        QCoreApplication.sendPostedEvents(None, QEvent.DeferredDelete)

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

    def test_the_light_follows_the_window(self):
        self.assertEqual(self.logo.light.angle, 0)
        self.place(self.screen.left())
        self.assertLess(self.logo.light.angle, -20)
        self.place(self.screen.right())
        self.assertGreater(self.logo.light.angle, 20)

    def test_the_picture_painted_is_the_one_of_the_angle(self):
        self.place(self.screen.left())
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
        self.assertEqual(asked, [])
        self.place(self.screen.left())
        self.assertEqual(len(asked), 1, 'control: a move that changes it asks for one')

    def test_each_angle_is_drawn_once(self):
        calls = self.drawn()
        for _ in range(3):
            for x in range(self.screen.left(), self.screen.right(), 20):
                self.place(x)
                APP.processEvents()
        self.assertGreater(len(calls), 5, 'control: the angle changed on the way')
        self.assertEqual(len(calls), len(set(calls)), calls)
        self.assertLessEqual(len(calls), 41)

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


class InTheProgram(unittest.TestCase):
    def test_it_is_off_until_the_maintainer_has_tried_it(self):
        self.assertIs(logo_light.FOLLOWS_THE_WINDOW, False)

    def test_a_logo_without_it_watches_nothing_and_is_todays(self):
        logo = aw.LogoBanner(spin=True)
        self.addCleanup(logo.deleteLater)
        self.assertIsNone(logo.light)
        self.assertEqual(logo.findChildren(logo_light.LogoLight), [])
        self.assertEqual(logo.logo_pixmap(1.0).toImage(), icons.logo_pixmap(logo.width(), 1.0).toImage())


class TwoScreens(unittest.TestCase):
    """Two real screens of different device pixel ratios, in a process of their own."""

    CODE = """
import json, sys
sys.path[:0] = [sys.argv[1] + '/src', sys.argv[1] + '/tools']
from PySide6.QtWidgets import QApplication
app = QApplication([])
import try_logo_light
from whisperwriter import icons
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
