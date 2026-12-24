# Copyright 2026 Iblis Lin <iblis@apache.org>
# SPDX-License-Identifier: Apache-2.0
"""
#75: clicking the logo of the 狀態, 診斷 or 關於 page spins the pen nib one turn (an easter egg) about the VERTICAL
axis through its own centre -- the microphone stands upright, its Z axis is the screen's up-down
line -- so the nib narrows to edge-on and widens again, like a turntable, in perspective.

The logo is split at render time into the microphone and the nib group of assets/logo/logo.svg;
the nib is painted under a QTransform Y-axis rotation, the engraving (light from above) is
applied to the union. Pinned here: the SVG change draws the same, the logo at rest is untouched,
the nib's centre comes from the artwork, 1200 ms with CSS ease-in-out, the nib's width follows
the turn (full at 0 and 180, nothing at 90 and 270) and never leaves its own horizontal extent,
the microphone stays, the turn ends exactly at rest, a click during a turn is ignored, and the
system's reduced-motion setting wins.

Run:  QT_QPA_PLATFORM=offscreen ~/venv/whisper-nib-314/bin/python -m unittest tests.test_logo_spin
"""
import os
import sys
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import sandboxed  # noqa: E402,F401
import math
import os
import re
import sys
import unittest
from unittest import mock

REPO = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(REPO, 'src'))
sys.path.insert(0, os.path.join(REPO, 'tests'))
os.environ.setdefault('QT_QPA_PLATFORM', 'offscreen')
from i18n_support import zh_tw_module  # noqa: E402
zh_tw_module(globals())

from PySide6.QtCore import QAbstractAnimation, QByteArray, QEasingCurve, QPoint, QRectF, Qt  # noqa: E402
from PySide6.QtGui import QImage, QPainter  # noqa: E402
from PySide6.QtSvg import QSvgRenderer  # noqa: E402
from PySide6.QtTest import QTest  # noqa: E402
from PySide6.QtWidgets import QApplication  # noqa: E402

APP = QApplication.instance() or QApplication([])

from whisperwriter import icons  # noqa: E402
from whisperwriter.ui import motion, tokens  # noqa: E402
from whisperwriter.ui import app_window as aw  # noqa: E402
from test_app_window import build  # noqa: E402

LOGO_SVG = os.path.join(REPO, 'assets', 'logo', 'logo.svg')


def argb(image):
    return image.convertToFormat(QImage.Format_ARGB32)


def render_svg(svg_bytes, px):
    out = QImage(px, px, QImage.Format_ARGB32_Premultiplied)
    out.fill(Qt.transparent)
    painter = QPainter(out)
    painter.setRenderHint(QPainter.Antialiasing, True)
    QSvgRenderer(QByteArray(svg_bytes)).render(painter, QRectF(0, 0, px, px))
    painter.end()
    return out


def reference_bezier(x1, y1, x2, y2, x):
    """CSS cubic-bezier(x1, y1, x2, y2) at progress x, solved by bisection on the x polynomial
    (an implementation independent of QEasingCurve)."""
    def point(t, a, b):
        return 3 * (1 - t) ** 2 * t * a + 3 * (1 - t) * t ** 2 * b + t ** 3
    lo, hi = 0.0, 1.0
    for _ in range(80):
        mid = (lo + hi) / 2
        if point(mid, x1, x2) < x:
            lo = mid
        else:
            hi = mid
    return point((lo + hi) / 2, y1, y2)


def rows_differ(a, b, top, bottom):
    """Whether two same-sized images differ anywhere in rows [top, bottom)."""
    a, b = argb(a), argb(b)
    return any(a.pixel(x, y) != b.pixel(x, y)
               for y in range(top, bottom) for x in range(a.width()))


class LogoSource(unittest.TestCase):
    def test_the_nib_group_changes_nothing_that_is_drawn(self):
        with open(LOGO_SVG, encoding='utf-8') as f:
            grouped = f.read()
        self.assertEqual(grouped.count('<g id="nib">'), 1, 'control: the group is there')
        # the same file without the group's tags: what logo.svg drew before #75
        bare = grouped.replace('<g id="nib">', '').replace('    </g>\n  </g>', '  </g>')
        self.assertNotIn('id="nib"', bare)
        self.assertEqual(bare.count('<g'), 1)
        for px in (96, 256):
            self.assertEqual(argb(render_svg(grouped.encode(), px)),
                             argb(render_svg(bare.encode(), px)), px)
        self.assertTrue(argb(render_svg(grouped.encode(), 96)).pixelColor(48, 10).alpha() > 0,
                        'control: the render is not empty')

    def test_the_nib_is_a_group_with_the_nib_the_breather_hole_and_the_slit(self):
        with open(LOGO_SVG, encoding='utf-8') as f:
            text = f.read()
        group = re.search(r'<g id="nib">(.*?)</g>', text, flags=re.S).group(1)
        self.assertEqual(len(re.findall(r'<path ', group)), 3)

    def test_the_centre_is_the_middle_of_the_nib_groups_own_bounding_box(self):
        mic, nib, centre = icons._logo_split()
        px = 2048
        image = argb(render_svg(nib, px))
        xs, ys = [], []
        for y in range(px):
            for x in range(px):
                if image.pixelColor(x, y).alpha() > 0:
                    xs.append(x)
                    ys.append(y)
        self.assertTrue(xs, 'control: the nib alone is drawn')
        scale = 256 / px
        measured = ((min(xs) + max(xs) + 1) / 2 * scale, (min(ys) + max(ys) + 1) / 2 * scale)
        self.assertAlmostEqual(icons.logo_nib_centre()[0], measured[0], delta=0.1)
        self.assertAlmostEqual(icons.logo_nib_centre()[1], measured[1], delta=0.1)
        # and the microphone part holds none of the nib's rows
        mic_image = argb(render_svg(mic, 256))
        self.assertFalse(any(mic_image.pixelColor(x, y).alpha() > 0
                             for y in range(190, 256) for x in range(256)))

    def test_the_logo_at_rest_is_the_one_piece_render_to_the_pixel(self):
        # a turn of ~0 takes the split path (mic, then the turned nib, the same paint order)
        for px in (96, 192):
            rest = argb(icons._logo_image(px))
            split = argb(icons._logo_image(px, 1e-9))
            self.assertEqual(rest, split, px)
            self.assertEqual(argb(icons.logo_pixmap(96, px / 96).toImage()), rest)


class Easing(unittest.TestCase):
    def test_ease_in_out_is_the_css_keyword_not_qts_in_out_cubic(self):
        self.assertEqual(tokens.EASE_IN_OUT, (0.42, 0.0, 0.58, 1.0))
        curve = motion.cubic_bezier_curve(*tokens.EASE_IN_OUT)
        self.assertEqual(curve.type(), QEasingCurve.BezierSpline)
        worst = 0.0
        for i in range(1, 20):
            x = i / 20
            worst = max(worst, abs(curve.valueForProgress(x)
                                   - reference_bezier(*tokens.EASE_IN_OUT, x)))
        self.assertLess(worst, 1e-3)
        control = QEasingCurve(QEasingCurve.InOutCubic)
        self.assertGreater(abs(control.valueForProgress(0.25)
                               - reference_bezier(*tokens.EASE_IN_OUT, 0.25)), 0.02,
                           'control: InOutCubic is a measurably different curve')
        self.assertEqual((curve.valueForProgress(0.0), curve.valueForProgress(1.0)), (0.0, 1.0))


class Reduced(unittest.TestCase):
    def test_the_platform_answer_is_read_where_the_platform_has_one(self):
        with mock.patch.object(motion.sys, 'platform', 'win32'), \
                mock.patch.object(motion, '_windows_client_animations', return_value=False), \
                mock.patch.object(motion, '_gnome_animations', side_effect=AssertionError):
            self.assertIs(motion.client_animations_enabled(), False)
            self.assertTrue(motion.animations_reduced())
        with mock.patch.object(motion.sys, 'platform', 'linux'), \
                mock.patch.object(motion, '_gnome_animations', return_value=True):
            self.assertFalse(motion.animations_reduced())
        with mock.patch.object(motion.sys, 'platform', 'linux'), \
                mock.patch.object(motion, '_gnome_animations', return_value=None):
            self.assertFalse(motion.animations_reduced(), 'unknown animates')
        with mock.patch.object(motion.sys, 'platform', 'linux'), \
                mock.patch.object(motion, '_gnome_animations', side_effect=RuntimeError):
            self.assertFalse(motion.animations_reduced(), 'a failing probe never breaks a click')

    def test_gsettings_false_means_reduced(self):
        done = mock.Mock(returncode=0, stdout='false\n')
        with mock.patch.object(motion.shutil, 'which', return_value='/usr/bin/gsettings'), \
                mock.patch.object(motion.subprocess, 'run', return_value=done):
            self.assertIs(motion._gnome_animations(), False)
        done.stdout = 'true\n'
        with mock.patch.object(motion.shutil, 'which', return_value='/usr/bin/gsettings'), \
                mock.patch.object(motion.subprocess, 'run', return_value=done):
            self.assertIs(motion._gnome_animations(), True)
        with mock.patch.object(motion.shutil, 'which', return_value=None):
            self.assertIsNone(motion._gnome_animations())


class Spin(unittest.TestCase):
    def setUp(self):
        patcher = mock.patch.object(motion, 'animations_reduced', return_value=False)
        self.reduced = patcher.start()
        self.addCleanup(patcher.stop)
        self.w = build(self)
        self.status = self.w.status_page.layout().itemAt(0).widget()
        self.diagnostics = self.w.diagnostics_page.layout().itemAt(0).widget()
        self.about = self.w.about_page.layout().itemAt(0).widget()
        self.side = self.status.width()

    def click(self, banner, pos=None, button=Qt.LeftButton):
        # QTest treats a null QPoint (0, 0) as "the middle of the widget", so never pass one
        QTest.mouseClick(banner, button, Qt.NoModifier,
                         banner.rect().center() if pos is None else pos)

    def test_the_turn_is_1200_ms_eased_in_out_from_0_to_360(self):
        animation = self.status._spin
        self.assertEqual(animation.duration(), tokens.DURATION_SLOW_MS)
        self.assertEqual(animation.duration(), 1200)
        self.assertEqual((animation.startValue(), animation.endValue()), (0.0, 360.0))
        self.assertEqual(animation.easingCurve().type(), QEasingCurve.BezierSpline)
        self.assertEqual(animation.loopCount(), 1)
        self.click(self.status)
        self.assertTrue(self.status.is_spinning())
        for ms in (0, 120, 300, 600, 900, 1100):
            animation.setCurrentTime(ms)
            expected = 360.0 * reference_bezier(*tokens.EASE_IN_OUT, ms / 1200)
            self.assertAlmostEqual(self.status.nib_angle(), expected, delta=0.5, msg=ms)
        animation.setCurrentTime(600)
        self.assertAlmostEqual(self.status.nib_angle(), 180.0, delta=0.5)

    def test_it_ends_exactly_at_rest(self):
        rest = argb(self.status.grab().toImage())
        self.click(self.status)
        self.status._spin.setCurrentTime(700)
        self.assertNotEqual(self.status.nib_angle(), 0.0)
        self.status._spin.setCurrentTime(1200)
        self.assertEqual(self.status._spin.state(), QAbstractAnimation.Stopped)
        self.assertFalse(self.status.is_spinning())
        self.assertEqual(self.status.nib_angle(), 0.0)
        self.assertEqual(argb(self.status.grab().toImage()), rest)
        self.assertEqual(argb(self.status.logo_pixmap(1.0).toImage()),
                         argb(icons.logo_pixmap(self.side, 1.0, 0.0, self.status.light.shown()).toImage()))

    def nib_extent(self, dpr, angle):
        """(left, right) pixel columns the nib occupies, measured under the stem (grid rows
        187..245, columns 60..196, clear of the square's rounded corners), or None when the
        surface colour is all there is."""
        image = argb(self.status.logo_pixmap(dpr, angle).toImage())
        unit = image.width() / 256
        xs = [x for y in range(int(187 * unit), int(245 * unit))
              for x in range(int(60 * unit), int(196 * unit))
              if image.pixelColor(x, y).name() != '#dff0ff']
        return (min(xs), max(xs)) if xs else None

    def test_the_nib_turns_about_the_vertical_axis_its_width_follows_the_angle(self):
        for dpr in (1.0, 2.0):
            unit = round(96 * dpr) / 256
            left, right = self.nib_extent(dpr, 0.0)
            full = right - left + 1
            self.assertGreater(full, 50 * unit, 'control: the nib at rest is as wide as the nib')
            self.assertLess(full, 80 * unit)
            widths = {}
            for angle in (30.0, 60.0, 80.0, 89.0, 100.0, 120.0, 150.0, 180.0, 210.0, 240.0, 300.0):
                extent = self.nib_extent(dpr, angle)
                widths[angle] = 0 if extent is None else extent[1] - extent[0] + 1
            for angle in (30.0, 60.0):          # cos() of the angle, within the fringe pixels
                self.assertAlmostEqual(widths[angle] / full, math.cos(math.radians(angle)),
                                       delta=0.08, msg=(dpr, angle))
            self.assertLess(widths[89.0], 0.2 * full, 'edge-on: a line of stroke width')
            self.assertLess(widths[89.0], widths[80.0])
            self.assertGreater(widths[60.0], widths[80.0])
            self.assertGreater(widths[30.0], widths[60.0])
            for angle in (90.0, 270.0):         # exactly edge-on: nothing is left of the nib
                extent = self.nib_extent(dpr, angle)
                self.assertTrue(extent is None or extent[1] - extent[0] + 1 <= 2, (dpr, angle))
            # the back, from 90 to 270, grows again: 180 is as wide as the front, 120 as 60
            self.assertAlmostEqual(widths[180.0], full, delta=2)
            self.assertAlmostEqual(widths[120.0], widths[60.0], delta=0.06 * full)
            self.assertAlmostEqual(widths[240.0], widths[120.0], delta=0.06 * full)
            self.assertAlmostEqual(widths[300.0], widths[60.0], delta=0.06 * full)

    def test_the_nib_never_leaves_its_own_horizontal_extent(self):
        # no sweep through the stem and the yoke as an in-plane rotation had: the perspective
        # growth of the near edge is below 0.1 %, so one fringe pixel of room is all it gets
        for dpr in (1.0, 2.0):
            left, right = self.nib_extent(dpr, 0.0)
            for angle in range(5, 360, 5):
                extent = self.nib_extent(dpr, float(angle))
                if extent is None:
                    continue
                self.assertGreaterEqual(extent[0], left - 1, (dpr, angle))
                self.assertLessEqual(extent[1], right + 1, (dpr, angle))
            self.assertIsNotNone(self.nib_extent(dpr, 45.0), 'control: the nib is measured')

    def test_the_lit_microphone_stays_too_but_for_the_steps_of_its_softness(self):
        # a turning picture is on the screen for one frame: three steps, not five (icons, #273)
        self.assertIsNotNone(self.status.light, 'control')
        for dpr in (1.0, 2.0):
            rest = argb(self.status.logo_pixmap(dpr, 0.0).toImage())
            rows = int(170 * rest.width() / 256)
            for angle in (10, 60, 90, 180, 300):
                turned = argb(self.status.logo_pixmap(dpr, float(angle)).toImage())
                self.assertLessEqual(max(
                    abs(p - q) for y in range(rows) for x in range(rest.width())
                    for p, q in zip(rest.pixelColor(x, y).getRgb(), turned.pixelColor(x, y).getRgb())), 5, (dpr, angle))

    def test_the_microphone_stays_while_the_nib_turns(self):
        for dpr in (1.0, 2.0):
            rest = self.diagnostics.logo_pixmap(dpr, 0.0).toImage()
            unit = rest.width() / 256
            # everything above the nib: the capsule, the whole yoke and the stem's upper end
            # (the yoke's lower edge and rim end at 170.7 on the grid, the nib starts below)
            mic_rows = (0, int(170 * unit))
            nib_rows = (int(176 * unit), rest.height())
            for angle in range(10, 360, 10):
                turned = self.diagnostics.logo_pixmap(dpr, float(angle)).toImage()
                self.assertFalse(rows_differ(rest, turned, *mic_rows), (dpr, angle, 'mic'))
            quarter = self.diagnostics.logo_pixmap(dpr, 60.0).toImage()
            self.assertTrue(rows_differ(rest, quarter, *nib_rows), (dpr, 'nib'))
            self.assertFalse(rows_differ(rest, rest, *nib_rows), 'control: equal images agree')
            self.assertTrue(rows_differ(rest, quarter, 0, rest.height()))

    def test_the_light_stays_above_the_screen(self):
        # the nib turned by 180 degrees is its own mirror image (it is symmetric), and the
        # highlight is shifted down on the screen, not with the nib: so it matches the rest
        # image to within the anti-aliasing of two separate renders
        rest = argb(self.status.logo_pixmap(2.0, 0.0).toImage())
        back = argb(self.status.logo_pixmap(2.0, 180.0).toImage())
        worst = max(abs(getattr(rest.pixelColor(x, y), channel)() - getattr(back.pixelColor(x, y), channel)())
                    for y in range(rest.height()) for x in range(rest.width())
                    for channel in ('red', 'green', 'blue'))
        self.assertLessEqual(worst, 16)
        # control: a highlight that moved with the turn (up instead of down) would differ a lot
        flipped = rest.flipped(Qt.Vertical)
        self.assertGreater(max(abs(rest.pixelColor(x, y).red() - flipped.pixelColor(x, y).red())
                               for y in range(rest.height()) for x in range(rest.width())), 100)

    def test_a_click_during_the_turn_is_ignored(self):
        starts = []
        self.status._spin.stateChanged.connect(
            lambda new, old: starts.append(new) if new == QAbstractAnimation.Running else None)
        self.click(self.status)
        self.status._spin.setCurrentTime(500)
        angle = self.status.nib_angle()
        self.click(self.status)
        self.assertEqual(self.status._spin.currentTime(), 500, 'not restarted')
        self.assertEqual(self.status.nib_angle(), angle)
        self.assertEqual(len(starts), 1)
        self.assertFalse(self.status.spin())
        self.status._spin.setCurrentTime(1200)
        self.click(self.status)
        self.assertEqual(len(starts), 2, 'control: after the turn a click starts the next one')

    def test_only_a_left_click_on_the_logo_spins_it(self):
        self.click(self.status, button=Qt.RightButton)
        self.assertFalse(self.status.is_spinning())
        self.click(self.status, QPoint(1, 1))               # the transparent rounded corner
        self.assertFalse(self.status.is_spinning())
        QTest.mousePress(self.status, Qt.LeftButton, Qt.NoModifier, self.status.rect().center())
        self.assertFalse(self.status.is_spinning(), 'a press alone is not a click')
        QTest.mouseRelease(self.status, Qt.LeftButton, Qt.NoModifier, self.status.rect().center())
        self.assertTrue(self.status.is_spinning())

    def test_there_is_no_hover_cue(self):
        for banner in (self.status, self.diagnostics, self.about):
            self.assertEqual(banner.cursor().shape(), Qt.ArrowCursor)
            self.assertEqual(banner.toolTip(), '')
            self.assertFalse(banner.hasMouseTracking())
            self.assertFalse(banner.testAttribute(Qt.WA_Hover))

    def test_the_logo_of_the_diagnostics_and_about_pages_spins_by_itself(self):
        for name, index in (('diagnostics', self.w.diagnostics_index), ('about', self.w.about_index)):
            with self.subTest(page=name):
                banner = getattr(self, name)
                self.w.tabs.setCurrentIndex(index)
                self.click(banner)
                self.assertTrue(banner.is_spinning())
                self.assertFalse(self.status.is_spinning(), 'only the logo that was clicked')
                banner._spin.setCurrentTime(600)
                self.assertAlmostEqual(banner.nib_angle(), 180.0, delta=0.5)
                banner._spin.setCurrentTime(1200)
                self.assertFalse(banner.is_spinning())
                self.assertEqual(banner.nib_angle(), 0.0)

    def test_a_banner_without_the_easter_egg_lets_the_click_through(self):
        banner = aw.LogoBanner()
        self.addCleanup(banner.deleteLater)
        self.assertTrue(banner.testAttribute(Qt.WA_TransparentForMouseEvents))
        self.assertFalse(banner.spin())

    def test_with_reduced_motion_it_does_not_turn(self):
        self.reduced.return_value = True
        self.click(self.status)
        self.assertFalse(self.status.is_spinning())
        self.assertEqual(self.status.nib_angle(), 0.0)
        self.reduced.return_value = False
        self.click(self.status)
        self.assertTrue(self.status.is_spinning(), 'control: the same click turns it otherwise')


if __name__ == '__main__':
    unittest.main()
