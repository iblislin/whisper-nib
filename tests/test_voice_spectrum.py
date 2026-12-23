# Copyright 2026 Iblis Lin <iblis@apache.org>
# SPDX-License-Identifier: Apache-2.0
"""
#255: the spectrum of the status label.

- BandMeter: a tone shows in its band, a quiet microphone fills the bars as a loud one does, an
  empty room does not;
- both recorders measure it on their own thread, one result per frame, and only when it is wanted;
- the label: the bar shows 13 pairs of bands mirrored, the low ones in the middle; the round styles
  show all 26, low at the top, each lifted by a fixed curve so that ordinary speech fills the ring;
  the pictures of the settings page lay them out as the label does.

Run:  QT_QPA_PLATFORM=offscreen ~/venv/whisper-nib-314/bin/python -m unittest tests.test_voice_spectrum
"""
import os
import sys
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import sandboxed  # noqa: E402,F401
import itertools
import math
import threading
import unittest
from unittest import mock

import numpy as np

os.environ.setdefault('QT_QPA_PLATFORM', 'offscreen')
REPO = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(REPO, 'src'))
sys.path.insert(0, os.path.join(REPO, 'tests'))

from PySide6.QtCore import QPoint, Qt  # noqa: E402
from PySide6.QtGui import QImage  # noqa: E402
from PySide6.QtWidgets import QApplication  # noqa: E402

APP = QApplication.instance() or QApplication([])

import test_continuous_recording as recording  # noqa: E402
from whisperwriter import result_thread as rt_mod  # noqa: E402
from whisperwriter.result_thread import ContinuousRecorder, ResultThread  # noqa: E402
from whisperwriter.ui.label_style import (  # noqa: E402
    SPECTRUM_BANDS, STYLES, USUAL_BANDS, LabelStyle, evened_bands, mirrored_bands)
from whisperwriter.ui.preview_wave import (  # noqa: E402
    InventedBands, speech_like_stream, stressed_speech_stream)
from whisperwriter.ui.rec_indicator import RecIndicator  # noqa: E402
from whisperwriter.ui.round_label import WAVE_BASE  # noqa: E402
from whisperwriter.ui.style_cards import PaintedLabel  # noqa: E402
from whisperwriter.voice_spectrum import BANDS, BandMeter  # noqa: E402

FRAME = 480
SPECTRUM_BAR = LabelStyle(spectrum=True)
SPECTRUM_RING = LabelStyle(round=True, ripples=False, spectrum=True)


def tone(hz, height=8000, frames=8):
    t = np.arange(frames * FRAME) / 16000
    samples = (height * np.sin(2 * np.pi * hz * t)).astype(np.int16)
    return [samples[i:i + FRAME] for i in range(0, len(samples), FRAME)]


def after(frames, meter=None):
    meter = meter or BandMeter()
    return [meter.feed(frame) for frame in frames][-1]


class Measuring(unittest.TestCase):
    def test_a_tone_shows_in_its_band_and_a_higher_one_further_right(self):
        places = []
        for hz in (120, 300, 1000, 3000, 6500):
            heights = after(tone(hz))
            self.assertEqual(len(heights), BANDS)
            self.assertGreater(max(heights), 0.9)
            self.assertLess(sorted(heights)[BANDS // 2], 0.1, hz)     # most bands hear nothing
            places.append(heights.index(max(heights)))
        self.assertEqual(places, sorted(set(places)))
        self.assertEqual((places[0] <= 1, places[-1] >= BANDS - 4), (True, True))

    def test_a_quiet_microphone_fills_the_bars_as_a_loud_one_does(self):
        loud, quiet = after(tone(400, 12000)), after(tone(400, 600))
        self.assertAlmostEqual(max(loud), max(quiet), delta=0.05)

    def test_an_empty_room_stays_low_and_silence_is_nothing(self):
        rng = np.random.default_rng(1)
        hiss = [rng.normal(0, 12, FRAME).astype(np.int16) for _ in range(3000)]
        self.assertLess(max(after(hiss)), 0.35)
        self.assertEqual(after([np.zeros(FRAME, dtype=np.int16)] * 5), (0.0,) * BANDS)

    def test_the_weak_high_sounds_are_lifted(self):
        meter = BandMeter()
        after(tone(500, 2000), meter)
        # 12 dB weaker than the vowel before it: a third of the range lower without the tilt
        self.assertGreater(max(after(tone(5000, 500), meter)[-6:]), 0.75)


class Recording(recording.Base):
    """Both recorders over a scripted microphone (test_continuous_recording's fakes)."""

    def listen(self, recorder):
        heard = []
        recorder.bandsSignal.connect(lambda bands: heard.append((threading.get_ident(), bands)),
                                     Qt.DirectConnection)
        return heard

    def one_take(self, wants):
        self.cm.config['recording_options']['recording_mode'] = 'press_to_toggle'
        stream = recording.Stream()
        recorder = ResultThread('MODEL')
        recorder.wants_bands = wants
        recorder.is_recording = True
        self.callbacks = set()

        def stop():
            self.callbacks.add(threading.get_ident())
            wait = threading.Event()
            for _ in range(200):        # until the loop has taken what was sent
                if len(heard) >= 10 or not wants:
                    break
                wait.wait(0.01)
            recorder.is_recording = False

        heard = self.listen(recorder)
        with mock.patch.object(rt_mod, 'sd', recording.FakeAudio(stream.speech(10) + [stop])):
            take = recorder._record_take()
        return heard, take

    def test_one_take_measures_each_frame_off_the_audio_callback(self):
        heard, take = self.one_take(True)
        self.assertEqual(len(heard), len(take) // FRAME)
        self.assertGreaterEqual(len(heard), 10)
        self.assertFalse(self.callbacks & {thread for thread, _ in heard})
        self.assertTrue(all(len(bands) == BANDS for _, bands in heard))

    def test_nothing_is_measured_unless_the_label_shows_it(self):
        with mock.patch('whisperwriter.voice_spectrum.BandMeter', side_effect=AssertionError('made')):
            heard, _take = self.one_take(False)
        self.assertEqual(heard, [])
        self.assertEqual((ResultThread.wants_bands, ContinuousRecorder.wants_bands), (False, False))

    def test_a_continuous_session_measures_across_its_segments(self):
        for wants in (True, False):
            stream = recording.Stream()
            script = stream.segment() + stream.segment()
            with mock.patch.object(ContinuousRecorder, 'wants_bands', wants):
                made = []
                original = ContinuousRecorder.start

                def start(recorder):
                    made.append(self.listen(recorder))
                    original(recorder)

                with mock.patch.object(ContinuousRecorder, 'start', start):
                    recorder = self.start(script)
                recording.wait_until(lambda: recorder.segments_cut == 2, 'two segments')
                recorder.stop_recording()
                self.finish(recorder)
            self.assertEqual(len(made[0]), len(script) if wants else 0)


class AtTheRateOfTheMicrophone(recording.Base):
    """#247: a microphone may be opened at 48 kHz; the spectrum is still made of 16 kHz frames."""

    def test_a_tone_keeps_its_band_in_both_recorders(self):
        t = np.arange(40 * 1440) / 48000
        samples = (8000 * np.sin(2 * np.pi * 1000 * t)).astype(np.int16)
        blocks = [samples[i:i + 1440].reshape(-1, 1) for i in range(0, len(samples), 1440)]
        wanted = after(tone(1000))
        self.cm.config['recording_options']['recording_mode'] = 'press_to_toggle'
        for make in (ResultThread, ContinuousRecorder):
            recorder = make('MODEL')
            recorder.wants_bands = True
            heard = []
            recorder.bandsSignal.connect(heard.append, Qt.DirectConnection)

            def stop():
                recording.wait_until(lambda: len(heard) >= 35, 'the frames')
                recorder.is_recording = recorder.is_running = False

            recorder.is_recording = True
            audio = recording.FakeAudio(blocks + [stop])
            with mock.patch.object(rt_mod, 'sd', audio), \
                    mock.patch.object(rt_mod, 'capture_rate', lambda device: 48000):
                if make is ResultThread:
                    recorder._record_take()
                else:
                    recorder._listen(self.cm.config['recording_options'])
            self.assertLessEqual(len(heard), len(blocks), make)     # a frame a block, not three
            self.assertEqual(heard[30].index(max(heard[30])), wanted.index(max(wanted)), make)


class Showing(unittest.TestCase):
    def make(self, style):
        badge = RecIndicator(position_source=lambda: 'top', playful_source=lambda: False,
                             opacity_source=lambda: 80, cursor_source=lambda: QPoint(-9, -9),
                             style_source=lambda: style)
        self.addCleanup(badge.deleteLater)
        self.addCleanup(badge.hide)
        badge.updateStatus('recording')
        badge.pulse.stop()
        return badge

    @staticmethod
    def whites(badge, inside):
        image = badge.grab().toImage().convertToFormat(QImage.Format_ARGB32)
        return sum(1 for x in range(image.width()) for y in range(image.height())
                   if inside(x, y) and image.pixelColor(x, y).green() > 200)

    @staticmethod
    def low_or_high(low):
        return [1.0 if (i < 6) == low else 0.0 for i in range(SPECTRUM_BANDS)]

    def push(self, badge, heights):
        for _ in range(6):          # (up fast, down slowly)
            badge.push_bands(heights)

    def bar_heights(self, heights, badge=None):
        """The painted height (px) of each of the bar's bars, left to right."""
        badge = badge or self.make(SPECTRUM_BAR)
        self.push(badge, heights)
        image = badge.grab().toImage().convertToFormat(QImage.Format_ARGB32)
        wave = badge._wave_metrics()[2]
        right = badge.width() - round(0.833 * badge._em())
        runs, run = [], []
        for x in range(round(right - wave) - 1, round(right) + 2):
            white = sum(image.pixelColor(x, y).green() > 200 for y in range(image.height()))
            if white:
                run.append(white)
            elif run:
                runs.append(max(run))
                run = []
        return runs

    def test_the_bar_is_mirrored_with_the_low_sounds_in_the_middle(self):
        self.assertEqual(self.make(SPECTRUM_BAR).size(), self.make(STYLES['bar']).size())
        lowest = self.bar_heights([1.0 if i < 2 else 0.0 for i in range(SPECTRUM_BANDS)])
        self.assertEqual(len(lowest), SPECTRUM_BANDS)
        self.assertEqual(lowest, lowest[::-1])
        self.assertEqual([i for i, h in enumerate(lowest) if h == max(lowest)], [12, 13])
        self.assertGreater(max(lowest), 3 * lowest[0])
        highest = self.bar_heights([1.0 if i >= 24 else 0.0 for i in range(SPECTRUM_BANDS)])
        self.assertEqual(highest, highest[::-1])
        self.assertEqual([i for i, h in enumerate(highest) if h == max(highest)], [0, 25])
        self.assertGreater(max(highest), 3 * highest[12])

    def test_the_mirrored_heights_are_the_means_of_neighbouring_bands(self):
        heights = [i / 100 for i in range(SPECTRUM_BANDS)]
        shown = mirrored_bands(heights)
        self.assertEqual(shown, shown[::-1])
        for pair in range(SPECTRUM_BANDS // 2):
            self.assertAlmostEqual(shown[13 + pair], (heights[2 * pair] + heights[2 * pair + 1]) / 2)

    def test_the_round_label_keeps_silence_and_fills_evenly_at_the_usual_speech(self):
        self.assertEqual(evened_bands([0.0] * SPECTRUM_BANDS), [0.0] * SPECTRUM_BANDS)
        usual = evened_bands(list(USUAL_BANDS))
        self.assertEqual(len(usual), SPECTRUM_BANDS)
        self.assertLess(max(usual) - min(usual), 0.02)
        self.assertAlmostEqual(usual[0], max(USUAL_BANDS), delta=0.02)

    def test_the_round_lift_rises_with_each_band_and_stays_within_one(self):
        steps = [evened_bands([k / 200] * SPECTRUM_BANDS) for k in range(201)]
        for band in range(SPECTRUM_BANDS):
            column = [step[band] for step in steps]
            self.assertTrue(all(a < b or b == 1.0 for a, b in zip(column, column[1:])), band)
            self.assertLessEqual(max(column), 1.0)
            self.assertEqual(column[-1], 1.0)

    def test_the_lift_keeps_the_order_of_the_bands(self):
        for band in range(SPECTRUM_BANDS):
            one = [1.0 if i == band else 0.0 for i in range(SPECTRUM_BANDS)]
            self.assertEqual(evened_bands(one), one, band)

    def ring_length(self, badge, degrees):
        """The white px on the ray from the disc's middle, beyond the bars' start."""
        centre, radius = badge._disc_centre(), badge._disc_radius()
        image = badge.grab().toImage().convertToFormat(QImage.Format_ARGB32)
        dx, dy = math.sin(math.radians(degrees)), -math.cos(math.radians(degrees))
        return sum(image.pixelColor(int(centre.x() + dx * r), int(centre.y() + dy * r)).green() > 200
                   for r in range(int(WAVE_BASE * radius) + 1, int(radius)))

    def test_the_ring_draws_the_usual_speech_evenly(self):
        badge = self.make(SPECTRUM_RING)
        self.push(badge, list(USUAL_BANDS))
        lengths = [self.ring_length(badge, 180 * (i + 0.5) / SPECTRUM_BANDS)
                   for i in range(SPECTRUM_BANDS)]
        self.assertGreater(min(lengths), 0.6 * max(lengths), lengths)

    def test_the_settings_pictures_lay_the_bands_out_as_the_label_does(self):
        card = PaintedLabel(SPECTRUM_BAR, lambda: 0.0, True)
        self.addCleanup(card.deleteLater)
        card.record()
        lowest = self.bar_heights([1.0 if i < 2 else 0.0 for i in range(SPECTRUM_BANDS)], card)
        self.assertEqual(len(lowest), SPECTRUM_BANDS)
        self.assertEqual(lowest, lowest[::-1])
        self.assertEqual([i for i, h in enumerate(lowest) if h == max(lowest)], [12, 13])

    def test_in_the_ring_low_sounds_are_at_the_top_and_both_sides_are_the_same(self):
        badge = self.make(SPECTRUM_RING)
        self.push(badge, self.low_or_high(True))
        centre, far = badge._disc_centre(), 0.7 * badge._disc_radius()

        def ring(x, y, side, top):
            dx, dy = x + 0.5 - centre.x(), y + 0.5 - centre.y()
            return dx * dx + dy * dy > far * far and dx * side > 0 and (dy < 0) == top

        counts = {(side, top): self.whites(badge, lambda x, y: ring(x, y, side, top))
                  for side in (1, -1) for top in (True, False)}
        self.assertGreater(counts[1, True], 4 * counts[1, False] + 20)
        self.assertAlmostEqual(counts[1, True], counts[-1, True], delta=0.1 * counts[1, True] + 5)

    def test_a_bar_rises_fast_and_falls_slowly(self):
        badge = self.make(SPECTRUM_BAR)
        badge.push_bands([1.0] * SPECTRUM_BANDS)
        up = badge.bands()[0]
        badge.push_bands([0.0] * SPECTRUM_BANDS)
        self.assertGreater(up, 0.6)
        self.assertGreater(badge.bands()[0], 0.7 * up)

    def test_bands_reach_no_label_that_does_not_show_them(self):
        badge = self.make(STYLES['bar'])
        badge.push_bands([1.0] * SPECTRUM_BANDS)
        self.assertEqual(badge.bands(), [0.0] * SPECTRUM_BANDS)
        shown = self.make(SPECTRUM_BAR)
        shown.updateStatus('transcribing')
        shown.push_bands([1.0] * SPECTRUM_BANDS)
        self.assertEqual(shown.bands(), [0.0] * SPECTRUM_BANDS)

    def test_the_invented_bands_of_the_pictures_follow_the_level(self):
        voice = InventedBands(SPECTRUM_BANDS, 1)
        loud = [max(voice.next(0.5)) for _ in range(50)]
        quiet = [max(voice.next(0.002)) for _ in range(50)]
        self.assertGreater(min(loud), max(quiet))
        self.assertLessEqual(max(loud), 1.0)

    def test_the_invented_bands_are_shaped_like_real_speech(self):
        """Over a long run, with the levels the cards and the two previews feed them: laid out as
        the label does it, the ring's upper half holds 50 to 58 %, the bar is highest in the middle,
        and now and then an s stands out high up."""
        for name, seed, levels in (('cards', 5, stressed_speech_stream(5)),
                                   ('round preview', 0, stressed_speech_stream(0)),
                                   ('bar preview', 0, speech_like_stream(0))):
            with self.subTest(name):
                voice = InventedBands(SPECTRUM_BANDS, seed)
                frames = [voice.next(level) for level in itertools.islice(levels, 6000)]
                ring = np.mean([evened_bands(frame) for frame in frames], axis=0)
                upper = ring[:SPECTRUM_BANDS // 2].sum() / ring.sum()
                self.assertGreater(upper, 0.50)
                self.assertLess(upper, 0.58)
                bar = np.mean([mirrored_bands(list(frame)) for frame in frames], axis=0)
                self.assertGreaterEqual(bar[12], bar.max())
                voiced = [evened_bands(frame) for frame in frames if max(frame) > 0.2]
                s_like = sum(max(f[19:]) > 2 * np.mean(f[:6]) for f in voiced) / len(voiced)
                self.assertGreater(s_like, 0.08)
                self.assertLess(s_like, 0.3)


if __name__ == '__main__':
    unittest.main()
