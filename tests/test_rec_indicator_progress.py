# Copyright 2026 Iblis Lin <iblis@apache.org>
# SPDX-License-Identifier: Apache-2.0
"""
The floating label's transcription progress bar (0.3.0): a Fomantic `ui tiny progress` painted
inside the label's bottom padding. The label's height is measured in pixels with and without it,
at 1.0 and 1.5 device pixels per logical pixel; the opacity setting, the fade under the pointer and
the width morph keep working. Where the numbers come from is tests/test_transcribe_progress.py.

Run:  QT_QPA_PLATFORM=offscreen ~/venv/whisper-writer/bin/python -m unittest tests.test_rec_indicator_progress

Synthetic only; the label is never given real dictation.
"""
import inspect
import os
import re
import sys
import unittest
from unittest import mock

os.environ.setdefault('QT_QPA_PLATFORM', 'offscreen')
sys.path.insert(0, os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), 'src'))

from PySide6.QtCore import QPoint, QTimer, QVariantAnimation  # noqa: E402
from PySide6.QtGui import QColor, QFontInfo, QImage  # noqa: E402
from PySide6.QtWidgets import QApplication  # noqa: E402

app = QApplication.instance() or QApplication([])

from whisperwriter import transcribe_progress  # noqa: E402
from whisperwriter.ui import rec_indicator  # noqa: E402
from whisperwriter.ui.rec_indicator import RecIndicator  # noqa: E402
from whisperwriter.ui.theme import LABEL_HOVER_OPACITY, LABEL_PADDING_EM, PRIMARY  # noqa: E402

SCALES = (1.0, 1.5)
FAR_AWAY = QPoint(-5000, -5000)


class Clock:
    def __init__(self):
        self.now = 100.0

    def __call__(self):
        return self.now


class Base(unittest.TestCase):
    def label(self, dpr=1.0, opacity=80, status='transcribing', clock=None):
        badge = RecIndicator(playful_source=lambda: False, opacity_source=lambda: opacity,
                             cursor_source=lambda: FAR_AWAY, clock=clock)
        self.addCleanup(badge.deleteLater)
        self.addCleanup(badge.hide)
        patch = mock.patch.object(RecIndicator, 'devicePixelRatioF', return_value=dpr)
        patch.start()
        self.addCleanup(patch.stop)
        badge.updateStatus(status)
        return badge

    @staticmethod
    def render(badge, dpr):
        """The label as a device-pixel image at `dpr` (a widget grab() ignores the mocked ratio)."""
        image = QImage(round(badge.width() * dpr), round(badge.height() * dpr),
                       QImage.Format_ARGB32_Premultiplied)
        image.setDevicePixelRatio(dpr)
        image.fill(0)
        badge.render(image)
        return image

    @staticmethod
    def blue_pixels(image):
        """Device-pixel (x, y) of the bar: the PRIMARY blue, clearly bluer than red."""
        target = QColor(PRIMARY)
        found = []
        for y in range(image.height()):
            for x in range(image.width()):
                c = image.pixelColor(x, y)
                if c.alpha() > 0 and abs(c.red() - target.red()) < 12 and \
                        abs(c.green() - target.green()) < 12 and abs(c.blue() - target.blue()) < 12:
                    found.append((x, y))
        return found

    @staticmethod
    def painted_rows(image):
        rows = [y for y in range(image.height())
                if any(image.pixelColor(x, y).alpha() > 0 for x in range(image.width()))]
        return min(rows), max(rows)

    def pad_v(self, badge):
        return round(LABEL_PADDING_EM[0] * QFontInfo(badge.font()).pixelSize())


class SameHeight(Base):
    """Acceptance 1: the label (the whole window) is exactly as tall with the bar as without."""

    def test_the_window_is_as_tall_with_and_without_the_bar_at_every_scale(self):
        for dpr in SCALES:
            badge = self.label(dpr)
            without = (badge.height(), badge.sizeHint().height(), badge.geometry())
            image_without = self.render(badge, dpr)
            badge.set_progress(0.4)
            badge._progress_shown = 0.4
            with_bar = (badge.height(), badge.sizeHint().height(), badge.geometry())
            image_with = self.render(badge, dpr)
            self.assertEqual(without, with_bar, dpr)
            self.assertEqual(image_without.height(), image_with.height(), dpr)
            self.assertEqual(self.painted_rows(image_without), self.painted_rows(image_with), dpr)
            self.assertEqual(self.painted_rows(image_with)[1] + 1, image_with.height(), dpr)

    def test_the_bar_is_really_in_the_picture(self):
        """Control for the test above: it would pass vacuously if the bar were never painted."""
        for dpr in SCALES:
            badge = self.label(dpr)
            self.assertEqual(self.blue_pixels(self.render(badge, dpr)), [], dpr)
            badge.set_progress(0.4)
            badge._progress_shown = 0.4
            self.assertGreater(len(self.blue_pixels(self.render(badge, dpr))), 20, dpr)

    def test_every_bar_pixel_lies_in_the_bottom_padding(self):
        for dpr in SCALES:
            badge = self.label(dpr)
            badge.set_progress(0.6)
            badge._progress_shown = 0.6
            image = self.render(badge, dpr)
            band_top = (badge.height() - self.pad_v(badge)) * dpr
            ys = [y for _x, y in self.blue_pixels(image)]
            self.assertGreaterEqual(min(ys), band_top - 1, dpr)
            self.assertLessEqual(max(ys), image.height() - 1, dpr)
            track = badge.progress_rect()
            self.assertGreaterEqual(track.top(), badge.height() - self.pad_v(badge), dpr)
            self.assertLessEqual(track.bottom(), badge.height(), dpr)

    def test_the_bar_is_thin_and_never_taller_than_the_padding(self):
        for dpr in SCALES:
            badge = self.label(dpr)
            badge.set_progress(0.5)
            self.assertLessEqual(badge.progress_rect().height(), self.pad_v(badge) / 2, dpr)
            self.assertGreater(badge.progress_rect().height(), 2, dpr)

    def test_the_height_is_the_one_every_state_has(self):
        """REC, Transcribing with a bar and Error are one height, as before the bar existed."""
        badge = self.label(status='recording')
        height = badge.height()
        badge.updateStatus('transcribing')
        badge.set_progress(0.9)
        self.assertEqual(badge.height(), height)
        badge.updateStatus('error')
        self.assertEqual(badge.height(), height)


class WhenItShows(Base):
    def test_there_is_no_bar_until_a_value_arrives(self):
        badge = self.label()
        self.assertIsNone(badge.progress())
        self.assertIsNone(badge.progress_rect())

    def test_a_value_shows_it_and_none_takes_it_away(self):
        badge = self.label()
        badge.set_progress(0.4)
        self.assertEqual(badge.progress(), 0.4)
        self.assertIsNotNone(badge.progress_rect())
        badge.set_progress(None)
        self.assertIsNone(badge.progress())
        self.assertIsNone(badge.progress_rect())

    def test_a_value_is_stored_clamped(self):
        badge = self.label()
        badge.set_progress(7)
        self.assertEqual(badge.progress(), 1.0)
        badge.set_progress(-1)
        self.assertEqual(badge.progress(), 0.0)

    def test_only_a_transcribing_label_takes_one(self):
        for status in ('recording', 'error'):
            badge = self.label(status=status)
            badge.set_progress(0.5)
            self.assertIsNone(badge.progress(), status)

    def test_a_label_that_is_not_transcribing_repaints_nothing_when_asked_for_a_bar(self):
        """REC repaints at WAVE_FPS and no faster: a stray value, or a stray 'no bar', that
        changes nothing must not request a repaint of its own."""
        for status in ('recording', 'error'):
            badge = self.label(status=status)
            calls = []
            with mock.patch.object(RecIndicator, 'update', lambda widget, *a: calls.append(1)):
                for value in (0.5, None, None, 0.9):
                    badge.set_progress(value)
                for _ in range(5):
                    badge._repaint_levels()
            self.assertEqual(calls, [], status)

    def test_a_transcribing_label_with_no_bar_repaints_nothing_on_the_tick(self):
        badge = self.label()
        calls = []
        with mock.patch.object(RecIndicator, 'update', lambda widget, *a: calls.append(1)):
            badge.set_progress(None)
            for _ in range(5):
                badge._repaint_levels()
        self.assertEqual(calls, [])

    def test_a_late_value_after_the_label_went_is_dropped(self):
        badge = self.label()
        badge.set_progress(0.5)
        badge.updateStatus('idle')
        badge.set_progress(0.7)
        self.assertIsNone(badge.progress())

    def test_idle_error_and_a_new_label_clear_the_bar(self):
        for next_status in ('idle', 'error', 'recording'):
            badge = self.label()
            badge.set_progress(0.5)
            badge.updateStatus(next_status)
            self.assertIsNone(badge.progress(), next_status)
        badge = self.label()
        badge.set_progress(0.5)
        badge.show_notice('x', rec_indicator.RED)
        self.assertIsNone(badge.progress())

    def test_a_hidden_label_forgets_it(self):
        badge = self.label()
        badge.set_progress(0.5)
        badge.hide()
        self.assertIsNone(badge.progress())
        badge.updateStatus('transcribing')
        self.assertIsNone(badge.progress_rect(), 'the next transcription starts without a bar')


class TheGuiOnlyStoresIt(Base):
    def test_the_widget_does_no_estimating_and_does_not_know_the_engine(self):
        source = inspect.getsource(rec_indicator)
        self.assertIsNone(re.search(r'^\s*(from|import)\s.*transcribe_progress', source, re.M))
        self.assertNotIn('transcribe_progress', vars(rec_indicator))
        self.assertNotIn('estimate', source.split('def set_progress')[1].split('def _tick_progress')[0])
        boom = mock.Mock(side_effect=AssertionError('the GUI thread computed an estimate'))
        with mock.patch.object(transcribe_progress, 'estimate_fraction', boom), \
                mock.patch.object(transcribe_progress.Progress, 'estimate', boom):
            badge = self.label()
            badge.set_progress(0.3)
            badge._progress_shown = 0.3
            self.render(badge, 1.0)
        boom.assert_not_called()

    def test_storing_a_value_starts_no_timer_and_no_animation(self):
        badge = self.label()
        timers = len(badge.findChildren(QTimer))
        animations = len(badge.findChildren(QVariantAnimation))
        for value in (0.0, 0.2, 0.9, None, 0.5):
            badge.set_progress(value)
        self.assertEqual(len(badge.findChildren(QTimer)), timers)
        self.assertEqual(len(badge.findChildren(QVariantAnimation)), animations)
        self.assertEqual(timers, 2, 'the hide timer and the one repaint timer, as before')

    def test_the_fill_follows_the_value_on_the_repaint_timers_clock(self):
        clock = Clock()
        badge = self.label(clock=clock)
        badge.set_progress(0.5)
        self.assertEqual(badge.progress_shown(), 0.0)
        clock.now += rec_indicator.PROGRESS_FILL_MS / 2000
        badge._repaint_levels()
        self.assertTrue(0.0 < badge.progress_shown() < 0.5)
        clock.now += 1.0
        badge._repaint_levels()
        self.assertEqual(badge.progress_shown(), 0.5)
        badge.set_progress(0.8)
        self.assertEqual(badge.progress_shown(), 0.5, 'it starts from where it is')


class WithTheRestOfTheLabel(Base):
    def test_the_bar_is_the_width_of_the_labels_inside_whatever_the_width(self):
        """The morph resizes the label on every frame: the bar follows, the height does not."""
        badge = self.label()
        badge.set_progress(0.5)
        pad_h = round(LABEL_PADDING_EM[1] * QFontInfo(badge.font()).pixelSize())
        height = badge.height()
        for width in (badge.width(), badge.width() + 80, badge.width() + 300):
            badge._place(width)
            track = badge.progress_rect()
            self.assertEqual((track.left(), track.width()), (pad_h, width - 2 * pad_h), width)
            self.assertEqual(badge.height(), height)

    def test_a_bar_does_not_move_the_label_off_its_screen_or_anchor(self):
        badge = self.label()
        before = (badge.geometry(), badge._anchor, badge._screen)
        badge.set_progress(0.7)
        badge._repaint_levels()
        self.assertEqual((badge.geometry(), badge._anchor, badge._screen), before)

    def test_the_background_opacity_setting_still_applies_and_the_bar_stays_solid(self):
        alphas = {}
        for opacity in (30, 100):
            badge = self.label(opacity=opacity)
            badge.set_progress(0.5)
            badge._progress_shown = 0.5
            image = self.render(badge, 1.0)
            alphas[opacity] = (image.pixelColor(4, image.height() // 2).alpha(),
                               max(image.pixelColor(x, y).alpha() for x, y in self.blue_pixels(image)))
        self.assertLess(alphas[30][0], alphas[100][0], 'the label fill follows the setting')
        self.assertEqual(alphas[30][1], 255, 'the bar is not part of the fill: opaque at 30 %')
        self.assertEqual(alphas[100][1], 255)

    def test_the_bar_fades_with_the_label_under_the_pointer(self):
        badge = self.label()
        badge.set_progress(0.5)
        badge._progress_shown = 0.5
        solid = max(self.render(badge, 1.0).pixelColor(x, y).alpha()
                    for x, y in self.blue_pixels(self.render(badge, 1.0)))
        badge._hover = 1.0
        faded_image = QImage(badge.size(), QImage.Format_ARGB32_Premultiplied)
        faded_image.fill(0)
        badge.render(faded_image)
        faded = max(faded_image.pixelColor(x, y).alpha() for x, y in self.blue_pixels(faded_image))
        self.assertEqual(solid, 255)
        self.assertAlmostEqual(faded / 255, LABEL_HOVER_OPACITY, delta=0.05)


class Fill(Base):
    def test_the_fill_is_the_value_times_the_track(self):
        for dpr in SCALES:
            badge = self.label(dpr)
            for value in (0.25, 0.5, 1.0):
                badge.set_progress(value)
                badge._progress_shown = value
                image = self.render(badge, dpr)
                xs = [x for x, _y in self.blue_pixels(image)]
                track = badge.progress_rect()
                width = (max(xs) - min(xs) + 1) / dpr
                self.assertAlmostEqual(width, track.width() * value, delta=2.0 / dpr + 1, msg=(dpr, value))
                self.assertAlmostEqual(min(xs) / dpr, track.left(), delta=1.5, msg=(dpr, value))

    def test_an_empty_bar_draws_only_the_track(self):
        badge = self.label()
        badge.set_progress(0.0)
        self.assertEqual(self.blue_pixels(self.render(badge, 1.0)), [])
        self.assertIsNotNone(badge.progress_rect())


if __name__ == '__main__':
    unittest.main()
