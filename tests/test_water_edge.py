# Copyright 2026 Iblis Lin <iblis@apache.org>
# SPDX-License-Identifier: Apache-2.0
"""
#192: the join between the REC label and the transcript box is a water-like edge instead of a
straight fade (maintainer 2026-12-20, variant E): the fade's boundary drifts as the mean of three
slow sines, the box colour stays whole on the shared edge, REC's colour is reached a run-on past the
boundary.

- the maths (`water_edge`): alpha is 1 on the edge, 1/2 at the boundary, 0 at the run-on's end; the
  boundary stays in its band and is the same value the three sines give;
- the image: at t = 0 and at any t it is the box colour on the shared edge and REC's beyond the
  boundary plus the run-on, both arrangements (box above / below), at 1x and 2x, and moves with t;
- the label: animates only while the box is shown and the label visible, from its own repaint
  timer (no timer of its own), and stands still at t = 0 when less motion is asked for; masked
  (no compositor) as unmasked.

Run:  QT_QPA_PLATFORM=offscreen ~/venv/whisper-nib-314/bin/python -m unittest tests.test_water_edge
"""
import math
import os
import sys
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import sandboxed  # noqa: E402,F401
import unittest
from unittest import mock

os.environ.setdefault('QT_QPA_PLATFORM', 'offscreen')
REPO = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(REPO, 'src'))
sys.path.insert(0, os.path.join(REPO, 'tests'))

from PySide6.QtCore import QAbstractAnimation, QPoint, QRect, Qt  # noqa: E402
from PySide6.QtGui import QColor, QImage, QPainter, QRegion  # noqa: E402
from PySide6.QtWidgets import QApplication  # noqa: E402

APP = QApplication.instance() or QApplication(sys.argv)

from whisperwriter.ui import motion, tokens, water_edge  # noqa: E402
from whisperwriter.ui.rec_indicator import RecIndicator  # noqa: E402
from whisperwriter.ui.theme import LABEL_BACKGROUND, RED  # noqa: E402
from whisperwriter.ui.water_edge import Geometry, WaterEdge, alpha_at, band_rect, wave  # noqa: E402
from whisperwriter.ui.widgets.colour import qcolor  # noqa: E402

BOX = QColor(224, 225, 226, 204)
LABEL = QColor(219, 40, 40, 204)
TEXT = '今天下午三點開會'


def straight(box, label, a):
    """The mix of the two colours at `a`, as a straight (not premultiplied) RGBA tuple."""
    alpha = box.alphaF() * a + label.alphaF() * (1 - a)
    channels = []
    for name in ('redF', 'greenF', 'blueF'):
        value = getattr(box, name)() * box.alphaF() * a + getattr(label, name)() * label.alphaF() * (1 - a)
        channels.append(value / alpha * 255)
    return tuple(channels) + (alpha * 255,)


def box_share(colour):
    """How much of the mix is the box colour, 0..1, from the green channel (alpha is the same in both)."""
    return (colour.green() - LABEL.green()) / (BOX.green() - LABEL.green())


def close(colour, expected, tolerance=3):
    got = (colour.red(), colour.green(), colour.blue(), colour.alpha())
    return all(abs(g - e) <= tolerance for g, e in zip(got, expected))


def setUpModule():  # noqa: N802
    """The tolerances in rows are those of the label at its reference size (#253)."""
    from label_scale_support import reference_label_size
    reference_label_size()


class FakeScreen:
    def __init__(self, rect):
        self.rect = rect

    def availableGeometry(self):    # noqa: N802
        return self.rect

    def geometry(self):
        return self.rect

    def refreshRate(self):    # noqa: N802
        return 60.0


class A_Maths(unittest.TestCase):
    def test_alpha_is_one_on_the_edge_half_at_the_boundary_and_zero_at_the_end_of_the_run_on(self):
        for boundary, run_on in ((5.5, 19.8), (11.0, 19.8), (16.5, 40.0)):
            with self.subTest(boundary=boundary):
                self.assertAlmostEqual(alpha_at(0.0, boundary, run_on), 1.0)
                self.assertAlmostEqual(alpha_at(boundary, boundary, run_on), 0.5)
                self.assertEqual(alpha_at(boundary + run_on, boundary, run_on), 0.0)
                self.assertEqual(alpha_at(boundary + run_on + 10, boundary, run_on), 0.0)

    def test_alpha_between_the_edge_and_the_end_is_the_one_sided_run_on_curve(self):
        # alpha(d) = 1 - smoothstep((d / (b + s)) ** p), p = ln 2 / ln((b + s) / b), worked by hand
        # for b = 11, s = 19.8 (the endpoints alone do not tell it from a symmetric smoothstep)
        self.assertAlmostEqual(alpha_at(5.5, 11.0, 19.8), 0.7667, places=4)
        self.assertAlmostEqual(alpha_at(20.0, 11.0, 19.8), 0.1588, places=4)

    def test_alpha_only_falls_with_the_distance_from_the_edge(self):
        values = [alpha_at(d / 4, 11.0, 19.8) for d in range(0, 4 * 32)]
        self.assertTrue(all(a >= b for a, b in zip(values, values[1:])))

    def test_the_wave_is_the_mean_of_three_sines_within_minus_one_and_one(self):
        self.assertEqual(len(tokens.WATER_WAVELENGTHS), 3)
        self.assertEqual(tokens.WATER_PERIODS_S, (6.0, -8.5, 11.0))
        seen = [wave(x / 50, t / 4) for x in range(0, 100) for t in range(0, 200)]
        self.assertLessEqual(max(seen), 1.0)
        self.assertGreaterEqual(min(seen), -1.0)
        self.assertGreater(max(seen), 0.7)          # it really swings, both ways
        self.assertLess(min(seen), -0.7)

    def test_the_lengths_are_fractions_of_the_labels_height(self):
        geometry = Geometry(87, 1.0)
        self.assertEqual(geometry.band, 22)                     # the 25 % of the straight fade of #93
        self.assertAlmostEqual(geometry.run_on, 19.8)           # the prototype's E on the 87 px label
        self.assertAlmostEqual(geometry.half_swing, 5.5)        # peak to peak 50 % of the band
        double = Geometry(87, 2.0)
        self.assertEqual(double.band, 44)
        self.assertAlmostEqual(double.run_on, 39.6)

    def test_the_boundary_stays_inside_its_band_and_is_centred_in_it(self):
        geometry = Geometry(87, 1.0)
        values = [geometry.boundary(x / 40, t / 2) for x in range(0, 80) for t in range(0, 120)]
        self.assertGreaterEqual(min(values), geometry.band / 2 - geometry.half_swing)
        self.assertLessEqual(max(values), geometry.band / 2 + geometry.half_swing)
        self.assertAlmostEqual(sum(values) / len(values), geometry.band / 2, delta=0.6)

    def test_the_cached_column_sines_give_the_same_boundary_as_the_sines(self):
        # _boundary_steps never calls sin() per frame (sin(a - wt) = sin a cos wt - cos a sin wt)
        edge = WaterEdge()
        for dpr in (1.0, 2.0):
            geometry = Geometry(87, dpr)
            width, w_dev = 489, round(489 * dpr)
            for t in (0.0, 0.05, 3.7, 12.5, 61.0):
                steps = edge._boundary_steps(t, width, w_dev, dpr, geometry)
                for x in range(0, w_dev, 7):
                    expected = geometry.boundary((x + 0.5) / dpr / width, t) * water_edge.BOUNDARY_STEPS_PER_PX
                    self.assertAlmostEqual(steps[x], expected, delta=0.51, msg=(dpr, t, x))


class B_Image(unittest.TestCase):
    def band(self, t, edge, dpr=1.0, width=489, height=87):
        return WaterEdge().band_image(t, width, height, dpr, edge, BOX, LABEL)

    def test_at_t_0_the_shared_edge_is_the_box_colour_and_beyond_the_fade_it_is_rec(self):
        for edge in ('top', 'bottom'):
            for dpr in (1.0, 2.0):
                with self.subTest(edge=edge, dpr=dpr):
                    image = self.band(0.0, edge, dpr)
                    geometry = Geometry(87, dpr)
                    shared = 0 if edge == 'top' else image.height() - 1
                    last_row = image.height() - 1 - shared if edge == 'top' else 0
                    for x in range(0, image.width(), 13):
                        # the first row is half a pixel in: nearly all box colour (the fade is steep
                        # at the edge, d ** p with p < 1), and it is the most box-coloured row
                        self.assertGreater(box_share(image.pixelColor(x, shared)), 0.8, x)
                        self.assertGreaterEqual(
                            box_share(image.pixelColor(x, shared)),
                            box_share(image.pixelColor(x, shared + (1 if edge == 'top' else -1))))
                    # the last row of the image is past band / 2 + swing / 2 + run-on: REC's colour
                    self.assertGreaterEqual(image.height(), geometry.rows)
                    for x in range(0, image.width(), 13):
                        self.assertTrue(close(image.pixelColor(x, last_row), straight(BOX, LABEL, 0.0)))

    def test_every_pixel_is_the_mix_the_formula_gives_for_its_column(self):
        for edge in ('top', 'bottom'):
            with self.subTest(edge=edge):
                edge_maker = WaterEdge()
                geometry = Geometry(87, 1.0)
                width = 489
                image = edge_maker.band_image(1.7, width, 87, 1.0, edge, BOX, LABEL)
                for x in range(0, width, 17):
                    boundary = round(geometry.boundary((x + 0.5) / width, 1.7) * 8) / 8
                    for i in range(image.height()):
                        row = i if edge == 'top' else image.height() - 1 - i
                        a = round(255 * alpha_at(i + 0.5, boundary, geometry.run_on)) / 255
                        self.assertTrue(close(image.pixelColor(x, row), straight(BOX, LABEL, a), 4),
                                        (edge, x, i, image.pixelColor(x, row).getRgb(),
                                         [round(v) for v in straight(BOX, LABEL, a)]))

    def test_the_two_arrangements_are_mirror_images(self):
        top = self.band(2.3, 'top')
        bottom = self.band(2.3, 'bottom')
        self.assertEqual(top.size(), bottom.size())
        self.assertEqual(top.flipped(water_edge.Qt.Vertical), bottom)

    def test_the_boundary_moves_with_time_and_comes_back_to_the_same_edge_at_the_same_time(self):
        edge = WaterEdge()
        first = edge.band_image(0.0, 489, 87, 1.0, 'top', BOX, LABEL)
        later = edge.band_image(3.0, 489, 87, 1.0, 'top', BOX, LABEL)
        again = edge.band_image(0.0, 489, 87, 1.0, 'top', BOX, LABEL)
        self.assertNotEqual(first, later)
        self.assertEqual(first, again)
        different_columns = sum(
            1 for x in range(first.width())
            if any(first.pixel(x, y) != later.pixel(x, y) for y in range(first.height())))
        self.assertGreater(different_columns, first.width() // 2)
        steps = [WaterEdge()._boundary_steps(t / 4, 489, 489, 1.0, Geometry(87, 1.0))[200] for t in range(0, 48)]
        self.assertGreater(max(steps) - min(steps), 8 * 4)      # one column swings by several px

    def test_the_brush_covers_the_whole_label_in_rec_colour_beyond_the_band(self):
        brush = WaterEdge().brush(0.0, 489, 87, 2.0, 'top', BOX, LABEL)
        image = brush.textureImage()
        self.assertEqual((image.width(), image.height()), (978, 174))
        self.assertTrue(close(image.pixelColor(100, 173), straight(BOX, LABEL, 0.0)))
        self.assertTrue(close(image.pixelColor(100, 0), straight(BOX, LABEL, 1.0)))
        bottom = WaterEdge().brush(0.0, 489, 87, 2.0, 'bottom', BOX, LABEL).textureImage()
        self.assertTrue(close(bottom.pixelColor(100, 0), straight(BOX, LABEL, 0.0)))
        self.assertTrue(close(bottom.pixelColor(100, 173), straight(BOX, LABEL, 1.0)))

    def test_a_new_label_colour_is_used_at_once(self):
        # the label's colour moves during its morph: the cached profiles must not keep the old one
        edge = WaterEdge()
        edge.band_image(0.0, 100, 87, 1.0, 'top', BOX, LABEL)
        grey = QColor(120, 120, 120, 204)
        image = edge.band_image(0.0, 100, 87, 1.0, 'top', BOX, grey)
        self.assertTrue(close(image.pixelColor(10, image.height() - 1), straight(BOX, grey, 0.0)))

    def test_a_label_shorter_than_the_fade_still_draws(self):
        # at REC's fractions the fade is always shorter than the label; a 2 px label is the
        # degenerate case where the rows it needs (3) are cut to what fits
        self.assertGreater(Geometry(2, 1.0).rows, 2)
        image = WaterEdge().band_image(0.0, 120, 2, 1.0, 'bottom', BOX, LABEL)
        self.assertEqual(image.height(), 2)
        self.assertGreater(box_share(image.pixelColor(5, 1)), 0.5)      # the edge row is mostly the box's


class Case(unittest.TestCase):
    position = 'bottom'          # REC at the bottom of the screen: the box above it, the shared edge on top
    masked = False

    def setUp(self):
        self.now = 100.0
        self.badge = RecIndicator(platform_name='xcb' if self.masked else None,
                                  compositor_probe=lambda: False,
                                  position_source=lambda: self.position, playful_source=lambda: False,
                                  transcript_font_source=lambda: 'label', transcript_typing_source=lambda: 0,
                                  opacity_source=lambda: 80, clock=lambda: self.now)
        self.badge._screen_for_label = lambda: FakeScreen(QRect(0, 0, 1600, 900))
        self.addCleanup(self.badge.deleteLater)
        self.addCleanup(self.badge.hide)
        self.addCleanup(self.badge.transcript_box().hide)
        patcher = mock.patch.object(motion, 'motion_reduced', return_value=False)
        self.reduced = patcher.start()
        self.addCleanup(patcher.stop)

    def open(self):
        self.badge.updateStatus('recording')
        self.badge.set_session_text(TEXT)

    def grab(self):
        return self.badge.grab().toImage()


class C_TheLabel(Case):
    def test_it_animates_only_while_the_box_is_shown_and_the_label_visible(self):
        self.badge.updateStatus('recording')
        self.assertFalse(self.badge.water_animating())          # no box
        self.badge.set_session_text(TEXT)
        self.assertTrue(self.badge.water_animating())
        self.badge.end_session_text()
        self.assertFalse(self.badge.water_animating())          # box closed
        self.badge.set_session_text(TEXT)
        self.assertTrue(self.badge.water_animating())
        self.badge.hide()
        self.assertFalse(self.badge.water_animating())          # label hidden

    def test_while_the_icon_pulses_the_tick_repaints_the_edge_unless_new_levels_do(self):
        # #260: the pulse repaints the icon alone, so it no longer carries the edge
        self.open()
        self.assertEqual(self.badge.pulse.state(), QAbstractAnimation.Running)    # control: it pulses
        with mock.patch.object(self.badge, 'update') as update:
            self.badge._levels_dirty = False
            self.badge._water_tick = None
            self.badge._repaint_levels()
            update.assert_called_once_with(self.badge.water_band_rect())
            update.reset_mock()
            self.badge.push_level(0.5)
            self.badge._water_tick = None
            self.badge._repaint_levels()
            update.assert_called_once_with()                    # the whole label, the edge with it
        self.badge.updateStatus('transcribing')
        self.assertNotEqual(self.badge.pulse.state(), QAbstractAnimation.Running)
        with mock.patch.object(self.badge, 'update') as update:
            self.badge._repaint_levels()
            update.assert_called()                              # nothing else repaints: the tick does

    def test_the_repaint_tick_asks_for_a_frame_only_while_it_animates(self):
        self.badge.updateStatus('transcribing')                 # no pulse: the tick is the only repaint
        with mock.patch.object(self.badge, 'update') as update:
            self.badge._repaint_levels()
            update.assert_not_called()                          # no box: nothing to repaint
            self.badge.set_session_text(TEXT)
            update.reset_mock()
            self.badge._repaint_levels()
            update.assert_called()                              # box shown: a frame a tick
            self.badge.end_session_text()
            update.reset_mock()
            self.badge._repaint_levels()
            update.assert_not_called()                          # box closed: stops

    def test_nothing_ticks_once_the_label_is_hidden(self):
        self.open()
        self.assertTrue(self.badge._level_timer.isActive())
        self.badge.hide()
        self.assertFalse(self.badge._level_timer.isActive())    # the one repaint timer is the only one
        with mock.patch.object(self.badge, 'update') as update:
            self.badge._repaint_levels()
            update.assert_not_called()

    def test_it_adds_no_timer_of_its_own(self):
        from PySide6.QtCore import QTimer
        before = {id(t) for t in self.badge.findChildren(QTimer)}
        self.assertIn(id(self.badge._level_timer._slow), before)    # control: the search finds timers
        self.open()
        self.badge.updateStatus('transcribing')
        after = {id(t) for t in self.badge.findChildren(QTimer)}
        self.assertEqual(after, before)                         # showing the box creates none
        self.assertFalse(any('water' in name for name in vars(self.badge) if 'timer' in name))

    def test_the_edge_moves_with_the_clock(self):
        self.open()
        first = self.grab()
        self.assertEqual(first, self.grab())                    # same time: the same picture
        self.now += 3.0
        self.assertNotEqual(first, self.grab())

    def test_paints_inside_one_frame_reuse_the_brush_and_the_next_frame_builds_a_new_one(self):
        self.open()
        with mock.patch.object(self.badge._water, 'brush', wraps=self.badge._water.brush) as brush:
            self.grab()
            self.grab()
            self.now += 0.01                                    # inside the same frame
            self.grab()
            self.assertEqual(brush.call_count, 1)
            self.now += 0.2                                     # several frames later
            self.grab()
            self.assertEqual(brush.call_count, 2)

    def test_the_edge_starts_from_t_0_whenever_the_box_opens(self):
        self.open()
        start = self.grab()
        self.now += 7.0
        self.badge.end_session_text()
        self.now += 5.0
        self.badge.set_session_text(TEXT)
        self.assertEqual(self.badge.water_time(), 0.0)
        self.assertEqual(self.grab(), start)

    def test_with_less_motion_asked_for_the_edge_stands_still_at_t_0(self):
        self.open()
        at_start = self.grab()
        self.reduced.return_value = True
        self.now += 4.2
        self.assertFalse(self.badge.water_animating())
        self.assertEqual(self.badge.water_time(), 0.0)
        self.assertEqual(self.grab(), at_start)
        with mock.patch.object(self.badge, 'update') as update:
            self.badge._repaint_levels()
            update.assert_not_called()
        self.reduced.return_value = False                       # and it drifts again when allowed
        self.assertNotEqual(self.grab(), at_start)

    def test_box_above_shared_edge_is_the_box_colour_and_far_end_is_rec(self):
        for position, edge in (('bottom', 'top'), ('top', 'bottom')):
            for t in (0.0, 2.5, 5.0):
                with self.subTest(position=position, t=t):
                    self.position = position
                    self.badge.hide()
                    self.badge.end_session_text()
                    self.now = 100.0
                    self.open()
                    self.assertEqual(self.badge.join_edge().edge, edge)
                    self.now += t
                    image = self.grab()
                    shared = 0 if edge == 'top' else image.height() - 1
                    far = image.height() - 1 - shared
                    reach = Geometry(self.badge.height(), self.badge.devicePixelRatioF()).rows
                    self.assertGreater(image.height(), reach + 2)
                    for x in (image.width() // 4, image.width() // 2, 3 * image.width() // 4):
                        self.assertLessEqual(max(abs(a - b) for a, b in zip(
                            image.pixelColor(x, shared).getRgb()[:3], qcolor(LABEL_BACKGROUND).getRgb()[:3])), 12)
                        self.assertLessEqual(max(abs(a - b) for a, b in zip(
                            image.pixelColor(x, far).getRgb()[:3], qcolor(RED).getRgb()[:3])), 12)

    def test_the_picture_shows_the_drifting_boundary_in_the_rendered_label(self):
        self.open()
        columns = range(10, self.badge.width() - 10, 40)

        def profile(image):
            # per column, the first row below the shared edge that is nearer REC's red than the box colour
            red, box = qcolor(RED).red(), qcolor(LABEL_BACKGROUND).red()
            return [next(y for y in range(image.height()) if abs(image.pixelColor(x, y).red() - red)
                         < abs(image.pixelColor(x, y).red() - box)) for x in columns]
        before = profile(self.grab())
        self.now += 3.0
        after = profile(self.grab())
        self.assertNotEqual(before, after)
        geometry = Geometry(self.badge.height(), 1.0)
        for rows in (before, after):                            # inside the band, beside the run-on
            self.assertTrue(all(geometry.band / 2 - geometry.half_swing - 2 <= r <= geometry.band / 2
                                + geometry.half_swing + geometry.run_on for r in rows), rows)


class D_Masked(C_TheLabel):
    """Without a compositor the window is opaque and cut to its shape: the same edge, drawn opaque."""
    masked = True

    def test_the_masked_label_is_opaque_and_still_drifts(self):
        self.open()
        image = self.grab()
        self.assertEqual(image.pixelColor(image.width() // 2, 0).alpha(), 255)
        first = self.grab()
        self.now += 3.0
        self.assertNotEqual(first, self.grab())


class BandRepaint:
    """The edge repaints only the band it lives in (#192), at WATER_FPS, and that is enough."""

    def stand_in_transcribing(self):
        self.open()
        self.badge.updateStatus('transcribing')         # the icon does not pulse: only the tick repaints
        self.assertNotEqual(self.badge.pulse.state(), QAbstractAnimation.Running)

    def test_the_tick_repaints_the_band_only_and_at_most_water_fps_a_second(self):
        self.stand_in_transcribing()
        rects = []
        with mock.patch.object(self.badge, 'update', side_effect=lambda *a: rects.append(a)):
            frames = 0
            for _ in range(60):                         # 2 s of the 30 Hz repaint timer
                self.now += 1 / 30
                before = len(rects)
                self.badge._repaint_levels()
                frames += len(rects) - before
        self.assertTrue(rects)                          # control: it does ask for frames
        self.assertTrue(all(len(a) == 1 and a[0] == self.badge.water_band_rect() for a in rects))
        self.assertLessEqual(frames, 2 * tokens.WATER_FPS + 1)
        self.assertGreaterEqual(frames, 2 * tokens.WATER_FPS - 2)

    def test_the_band_is_a_strip_along_the_shared_edge_and_not_the_whole_label(self):
        self.open()
        band, label = self.badge.water_band_rect(), self.badge.rect()
        self.assertEqual(band.width(), label.width())
        self.assertLess(band.height(), label.height() * 0.6)
        self.assertEqual(band.top() if self.position == 'bottom' else band.bottom(),
                         label.top() if self.position == 'bottom' else label.bottom())

    def test_nothing_outside_the_band_changes_from_one_frame_to_the_next(self):
        self.open()
        band = self.badge.water_band_rect()
        start = self.grab()
        for seconds in (1.7, 4.0, 6.3, 9.1):
            self.now = 100.0 + seconds
            frame = self.grab()
            self.assertNotEqual(frame, start)           # control: the edge moved
            for y in range(frame.height()):
                if band.top() <= y <= band.bottom():
                    continue
                for x in range(0, frame.width(), 7):
                    self.assertEqual(frame.pixel(x, y), start.pixel(x, y), (seconds, x, y))

    def test_repainting_only_the_band_gives_the_same_picture_as_repainting_everything(self):
        self.open()
        band = self.badge.water_band_rect()
        screen = self.grab()
        self.now += 2.5
        whole = self.grab()
        self.assertNotEqual(screen, whole)
        # what the window system does with a partial update: the exposed rectangle is cleared to
        # transparent, then painted; the rest of the window keeps the last picture
        painter = QPainter(screen)
        painter.setCompositionMode(QPainter.CompositionMode_Clear)
        painter.fillRect(band, Qt.transparent)
        painter.end()
        self.badge.render(screen, QPoint(band.x(), band.y()), QRegion(band))
        self.assertEqual(screen, whole)


class G_BandRepaintAbove(BandRepaint, Case):
    position = 'bottom'


class H_BandRepaintBelow(BandRepaint, Case):
    position = 'top'


class I_BandRect(unittest.TestCase):
    def test_it_covers_the_rows_the_fade_needs_at_every_scale(self):
        for dpr in (1.0, 1.25, 1.5, 2.0):
            geometry = Geometry(82, dpr)
            top = band_rect(489, 82, dpr, 'top')
            bottom = band_rect(489, 82, dpr, 'bottom')
            self.assertGreaterEqual(top.height() * dpr, geometry.rows)
            self.assertEqual((top.top(), bottom.bottom()), (0, 81))
            self.assertEqual((top.width(), bottom.height()), (489, top.height()))

    def test_a_label_shorter_than_the_fade_gives_the_whole_label(self):
        self.assertEqual(band_rect(100, 3, 1.0, 'top'), QRect(0, 0, 100, 3))
        self.assertEqual(band_rect(100, 3, 1.0, 'bottom'), QRect(0, 0, 100, 3))
        self.assertLess(band_rect(100, 10, 1.0, 'top').height(), 10)        # control: a taller one is cut


class E_Scale(Case):
    def test_the_edge_is_the_same_fraction_of_the_height_at_2x(self):
        self.open()
        one = Geometry(self.badge.height(), 1.0)
        two = Geometry(self.badge.height(), 2.0)
        self.assertEqual(two.band, 2 * one.band)
        self.assertAlmostEqual(two.run_on, 2 * one.run_on)
        self.assertAlmostEqual(math.fsum([two.rows]), 2 * one.rows, delta=2)


if __name__ == '__main__':
    unittest.main(verbosity=2)
