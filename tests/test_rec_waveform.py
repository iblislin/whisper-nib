# Copyright 2026 Iblis Lin <iblis@apache.org>
# SPDX-License-Identifier: Apache-2.0
"""
rc.5 item 24: a live scrolling waveform after REC in the floating recording label.

Two halves, joined by one Qt signal:
  - the recorders (`ResultThread`, `ContinuousRecorder`) compute ONE peak per 30 ms block in
    the audio callback and emit it as `levelSignal(float)` (0..1);
  - `RecIndicator.push_level` keeps the last ~3 s of peaks and paints them while recording,
    repainting at most ~30 times a second however fast the levels arrive.

Run:  QT_QPA_PLATFORM=offscreen ~/venv/whisper-writer/bin/python -m unittest tests.test_rec_waveform
"""
import os
import sys
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import sandboxed  # noqa: E402,F401
import os
import sys
import threading
import unittest
from unittest import mock

import numpy as np

REPO = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(REPO, 'src'))
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
os.environ.setdefault('QT_QPA_PLATFORM', 'offscreen')

from PySide6.QtCore import QElapsedTimer, Qt  # noqa: E402
from PySide6.QtGui import QFontInfo, QFontMetrics  # noqa: E402
from PySide6.QtTest import QTest  # noqa: E402
from PySide6.QtWidgets import QApplication  # noqa: E402

APP = QApplication.instance() or QApplication(sys.argv)

from whisperwriter import result_thread as rt_mod  # noqa: E402
from whisperwriter.result_thread import ContinuousRecorder, ResultThread, peak_level  # noqa: E402
from whisperwriter.ui import rec_indicator  # noqa: E402
from whisperwriter.ui.rec_indicator import RecIndicator  # noqa: E402
from whisperwriter.utils import ConfigManager  # noqa: E402

FRAME = 480            # 30 ms at 16 kHz
WAIT = 5.0


# -- the peak -----------------------------------------------------------------------------

class PeakLevel(unittest.TestCase):
    def test_silence_is_zero_and_full_scale_is_one_either_sign(self):
        self.assertEqual(peak_level(np.zeros((FRAME, 1), dtype=np.int16)), 0.0)
        self.assertEqual(peak_level(np.full((FRAME, 1), 32767, dtype=np.int16)), 32767 / 32768)
        self.assertEqual(peak_level(np.full((FRAME, 1), -32768, dtype=np.int16)), 1.0)

    def test_it_is_the_loudest_sample_of_the_first_channel(self):
        block = np.zeros((FRAME, 2), dtype=np.int16)
        block[10, 0] = -8192
        block[20, 0] = 4096
        block[30, 1] = 30000                      # the second channel is never recorded
        self.assertEqual(peak_level(block), 0.25)

    def test_an_empty_block_is_zero(self):
        self.assertEqual(peak_level(np.zeros((0, 1), dtype=np.int16)), 0.0)


# -- the recorders emit it ------------------------------------------------------------------

def blocks_of(values):
    """One 30 ms block per value, every sample = value."""
    return [np.full((FRAME, 1), v, dtype=np.int16) for v in values]


EXPECTED = [v / 32768 for v in (0, 3276, 16384, 1000, 32767)]
LOUDNESS = [0, 3276, 16384, 1000, 32767]


class FakeVad:
    def Vad(self, mode):
        class Vad:
            def is_speech(self, data, rate):
                return True
        return Vad()


class RecorderBase(unittest.TestCase):
    def setUp(self):
        cm = ConfigManager()
        cm.schema = cm.load_config_schema()
        cm.config = cm.load_default_config()
        cm.config['recording_options'].update({
            'recording_mode': 'press_to_toggle', 'silence_duration': 100, 'min_duration': 100})
        for p in (mock.patch.object(ConfigManager, '_instance', cm),
                  mock.patch.object(ConfigManager, 'console_print', lambda m: None),
                  mock.patch.object(rt_mod, 'transcribe', lambda audio, model, context=None: ''),
                  mock.patch.object(rt_mod, 'resolve_input_device', lambda value: None),
                  mock.patch.object(rt_mod, 'webrtcvad', FakeVad())):
            p.start()
            self.addCleanup(p.stop)

    def assertLevels(self, got):
        # the extra tail block (to wake the loop) may add a trailing level
        self.assertEqual([round(v, 6) for v in got[:len(EXPECTED)]],
                         [round(v, 6) for v in EXPECTED], got)

    def wait_done(self, recorder):
        self.assertTrue(recorder.wait(int(WAIT * 1000)), 'the recorder thread did not finish')
        APP.processEvents()


class ResultThreadEmitsLevels(RecorderBase):
    def test_every_audio_block_emits_its_peak_through_levelSignal(self):
        recorder = ResultThread('MODEL')
        levels = []
        recorder.levelSignal.connect(levels.append)

        class Audio:
            def InputStream(self_, **kwargs):
                self_.callback = kwargs['callback']
                return self_

            def __enter__(self_):
                def feed():
                    for block in blocks_of(LOUDNESS):
                        self_.callback(block, len(block), None, None)
                    recorder.stop_recording()
                    block = blocks_of([5])[0]            # wakes the loop so it sees the stop
                    self_.callback(block, len(block), None, None)
                threading.Thread(target=feed, daemon=True).start()
                return self_

            def __exit__(self_, *exc):
                return False

        with mock.patch.object(rt_mod, 'sd', Audio()):
            recorder.start()
            self.wait_done(recorder)
        self.assertLevels(levels)
        self.assertTrue(all(isinstance(v, float) and 0.0 <= v <= 1.0 for v in levels))


class ContinuousRecorderEmitsLevels(RecorderBase):
    def test_every_audio_block_emits_its_peak_through_levelSignal(self):
        recorder = ContinuousRecorder('MODEL')
        levels = []
        recorder.levelSignal.connect(levels.append)

        class Audio:
            def InputStream(self_, **kwargs):
                self_.callback = kwargs['callback']
                return self_

            def __enter__(self_):
                def feed():
                    for block in blocks_of(LOUDNESS):
                        self_.callback(block, len(block), None, None)
                    recorder.stop_recording()
                threading.Thread(target=feed, daemon=True).start()
                return self_

            def __exit__(self_, *exc):
                return False

        with mock.patch.object(rt_mod, 'sd', Audio()):
            recorder.start()
            self.wait_done(recorder)
        self.assertLevels(levels)


class TheCallbackStaysCheap(unittest.TestCase):
    def test_the_callback_only_computes_a_peak_and_emits(self):
        # item 24: "no work in the PortAudio callback beyond computing a peak"
        import inspect
        for name in ('_record_take', '_listen'):
            owner = ResultThread if name == '_record_take' else ContinuousRecorder
            source = inspect.getsource(getattr(owner, name))
            self.assertEqual(source.count('levelSignal.emit(peak_level('), 1, name)


# -- the indicator --------------------------------------------------------------------------

class IndicatorCase(unittest.TestCase):
    def setUp(self):
        # the plain look: a bare RecIndicator reads `misc.playful_status_text` from the loaded
        # configuration, which another test of this process may have loaded (default: on), and the
        # playful font's line is shorter than the plain one the sizes below are computed from
        self.badge = RecIndicator(playful_source=lambda: False)
        self.addCleanup(self.badge.deleteLater)
        self.addCleanup(self.badge.hide)

    def text_only_size(self):
        """The label's size without a waveform: padding + icon + text, from the font alone."""
        from whisperwriter.ui.theme import LABEL_ICON_GAP_EM, LABEL_PADDING_EM
        em = QFontInfo(self.badge.font()).pixelSize()
        metrics = QFontMetrics(self.badge.font())
        pad_v, pad_h = (round(e * em) for e in LABEL_PADDING_EM)
        width = 2 * pad_h + metrics.horizontalAdvance(self.badge.text()) + em + round(LABEL_ICON_GAP_EM * em)
        return width, 2 * pad_v + max(metrics.height(), em)


class Appearance(IndicatorCase):
    def test_the_waveform_is_there_only_while_recording(self):
        self.assertFalse(self.badge.waveform_visible(), 'nothing shown yet')
        self.badge.updateStatus('recording')
        self.assertTrue(self.badge.waveform_visible())
        for status in ('transcribing', 'error', 'idle'):
            self.badge.updateStatus('recording')
            self.badge.updateStatus(status)
            self.assertFalse(self.badge.waveform_visible(), status)
        self.badge.updateStatus('recording')
        self.badge.show_notice('x', '#21BA45', hide_ms=5000)
        self.assertFalse(self.badge.waveform_visible(), 'notice')

    def test_the_label_is_only_wider_never_taller(self):
        self.badge.updateStatus('recording')
        width, height = self.text_only_size()
        self.assertEqual(self.badge.height(), height)
        self.assertGreater(self.badge.width(), width)
        recording_height = self.badge.height()
        self.badge.updateStatus('error')                    # same font, no waveform
        self.assertEqual(self.badge.height(), recording_height)
        self.assertEqual(self.badge.height(), self.text_only_size()[1])

    def test_the_waveform_uses_more_height_than_the_text_but_stays_inside_the_label(self):
        self.badge.updateStatus('recording')
        for _ in range(rec_indicator.WAVE_PEAKS):
            self.badge.push_level(1.0)
        self.badge.pulse.stop()
        image = self.badge.grab().toImage()
        em = QFontInfo(self.badge.font()).pixelSize()
        light = lambda c: c.alpha() >= 200 and c.green() > 150 and c.red() > 200  # noqa: E731
        white = sorted({y for x in range(self.badge.width() - 4 * em, self.badge.width() - em)
                        for y in range(image.height()) if light(image.pixelColor(x, y))})
        self.assertTrue(white, 'control: full-scale bars are painted at this column')
        span = max(white) - min(white) + 1
        text_h = QFontMetrics(self.badge.font()).tightBoundingRect('REC').height()
        self.assertGreater(span, text_h, 'taller than the letters')
        self.assertLess(max(white), image.height() - 1)
        self.assertGreater(min(white), 0)

    def test_bars_are_the_labels_text_colour_on_the_red_label(self):
        # the plan says "REC red", but the recording label's own fill is that red: red bars on
        # it would be invisible, so the bars take the label's white text colour
        self.badge.updateStatus('recording')
        for _ in range(rec_indicator.WAVE_PEAKS):
            self.badge.push_level(0.8)
        self.badge.pulse.stop()
        image = self.badge.grab().toImage()
        x0 = self.badge.width() - 6 * QFontInfo(self.badge.font()).pixelSize()
        whites = sum(1 for x in range(x0, image.width()) for y in range(image.height())
                     if image.pixelColor(x, y).alpha() == 255 and image.pixelColor(x, y).red() > 240
                     and image.pixelColor(x, y).green() > 240)
        self.assertGreater(whites, 200)

    def test_nothing_of_it_is_painted_once_transcribing(self):
        self.badge.updateStatus('recording')
        for _ in range(rec_indicator.WAVE_PEAKS):
            self.badge.push_level(1.0)
        self.badge.updateStatus('transcribing')
        self.assertEqual(self.badge.levels(), [0.0] * rec_indicator.WAVE_PEAKS)
        self.assertEqual(self.badge.size().height(), self.text_only_size()[1])

    def test_sizes_follow_the_font_with_the_waveform_too(self):
        self.badge.updateStatus('recording')
        small = self.badge.size()
        font = self.badge.font()
        font.setPointSize(font.pointSize() * 2)
        self.badge._plain_font = font     # #71: the label picks its font itself on every show
        self.badge.updateStatus('recording')
        big = self.badge.size()
        self.assertAlmostEqual(big.width() / small.width(), 2, delta=0.2)
        self.assertAlmostEqual(big.height() / small.height(), 2, delta=0.15)

    def test_still_inert(self):
        self.badge.updateStatus('recording')
        self.assertTrue(self.badge.windowFlags() & Qt.WindowTransparentForInput)
        self.assertTrue(self.badge.testAttribute(Qt.WA_TransparentForMouseEvents))
        self.assertEqual(self.badge.focusPolicy(), Qt.NoFocus)


class Buffer(IndicatorCase):
    def test_it_holds_the_last_three_seconds_of_30ms_peaks(self):
        self.assertEqual(rec_indicator.WAVE_PEAKS * 30 / 1000, 3.0)
        self.badge.updateStatus('recording')
        for i in range(1, 251):
            self.badge.push_level(i / 250)
        levels = self.badge.levels()
        self.assertEqual(len(levels), rec_indicator.WAVE_PEAKS)
        self.assertEqual(levels, [i / 250 for i in range(151, 251)])

    def test_a_new_recording_starts_from_silence(self):
        self.badge.updateStatus('recording')
        for _ in range(40):
            self.badge.push_level(0.7)
        self.badge.updateStatus('recording')
        self.assertEqual(self.badge.levels(), [0.0] * rec_indicator.WAVE_PEAKS)

    def test_levels_are_clamped_and_ignored_when_not_recording(self):
        self.badge.push_level(0.9)                       # nothing shown yet
        self.assertEqual(self.badge.levels(), [0.0] * rec_indicator.WAVE_PEAKS)
        self.badge.updateStatus('recording')
        self.badge.push_level(7.0)
        self.badge.push_level(-1.0)
        self.assertEqual(self.badge.levels()[-2:], [1.0, 0.0])
        self.badge.updateStatus('transcribing')
        self.badge.push_level(0.9)                       # a late queued level
        self.assertEqual(self.badge.levels(), [0.0] * rec_indicator.WAVE_PEAKS)

    def test_the_signal_slot_is_connectable_from_a_recorder_signal(self):
        recorder = ResultThread('M')
        recorder.levelSignal.connect(self.badge.push_level)
        self.badge.updateStatus('recording')
        recorder.levelSignal.emit(0.5)
        APP.processEvents()
        self.assertEqual(self.badge.levels()[-1], 0.5)


class Coalescing(IndicatorCase):
    def test_a_100_per_second_feed_repaints_at_most_about_30_times_a_second(self):
        painted = []

        class Counting(RecIndicator):
            def paintEvent(widget, event):
                painted.append(1)
                super().paintEvent(event)

        self.badge = Counting()
        self.addCleanup(self.badge.deleteLater)
        self.addCleanup(self.badge.hide)
        self.badge.updateStatus('recording')
        self.badge.pulse.stop()                            # the pulse repaints on its own
        # A flush, not a wait for a result: qWait runs the event loop at least once, which
        # delivers the repaints the show queued; nothing asserted below depends on how long.
        QTest.qWait(150)
        painted.clear()
        clock = QElapsedTimer()
        clock.start()
        for i in range(100):
            self.badge.push_level((i % 10) / 10)
            QTest.qWait(10)
        seconds = clock.elapsed() / 1000
        rate = len(painted) / seconds
        self.assertGreater(len(painted), 10, 'control: the waveform does repaint')
        self.assertLessEqual(rate, 32, f'{len(painted)} repaints in {seconds:.2f} s')

    def test_a_screen_that_went_away_does_not_stop_the_repaints(self):
        """The label remembers the screen it appeared on. When that QScreen's C++ object is gone (a
        monitor unplugged; in the suite a screen another module's tests deleted) the repaint
        timer's slot used to raise at the pointer check on every tick, so a recording label never
        repainted again (the `0 repaints` of test_a_100_per_second_feed_... in a shard that had
        run test_settings_models). It must forget the dead screen and go on."""
        import shiboken6
        from PySide6.QtWidgets import QWidget
        self.badge.updateStatus('recording')
        self.badge.pulse.stop()
        gone = QWidget()                                   # stands in for a deleted QScreen:
        shiboken6.delete(gone)                             # it has geometry(), and raises once deleted
        self.badge._screen = gone
        calls = []
        with mock.patch.object(RecIndicator, 'update', lambda widget, *a: calls.append(1)):
            self.badge.push_level(0.7)
            self.badge._repaint_levels()                   # the timer's slot: must not raise
        self.assertEqual(calls, [1], 'the level that arrived is repainted')
        self.assertIsNone(self.badge._screen, 'the dead screen is forgotten')

    def test_levels_without_an_event_loop_turn_cause_no_repaint(self):
        self.badge.updateStatus('recording')
        self.badge.pulse.stop()
        QTest.qWait(150)            # a flush, as above: the loop runs at least once
        calls = []
        with mock.patch.object(RecIndicator, 'update', lambda widget, *a: calls.append(1)):
            for _ in range(200):
                self.badge.push_level(0.5)
        self.assertEqual(calls, [])

    def test_the_repaint_timer_runs_only_while_the_label_is_shown(self):
        # #11: the same timer also checks the pointer for the fade under it, in every state
        # (Transcribing and Error too), so it runs as long as the label is shown, not only while
        # the waveform is
        self.assertFalse(self.badge._level_timer.isActive())
        self.badge.updateStatus('recording')
        self.assertTrue(self.badge._level_timer.isActive())
        self.assertGreaterEqual(self.badge._level_timer.interval(), 1000 // 30)
        self.badge.updateStatus('transcribing')
        self.assertTrue(self.badge._level_timer.isActive())
        self.badge.updateStatus('idle')
        self.assertFalse(self.badge._level_timer.isActive())
        self.badge.updateStatus('recording')
        self.badge.hide()
        self.assertFalse(self.badge._level_timer.isActive())


class Tokens(unittest.TestCase):
    def test_the_sizes_are_em_tokens_not_pixels(self):
        from whisperwriter.semantic_qt import tokens
        for name in ('REC_WAVE_BAR_EM', 'REC_WAVE_GAP_EM', 'REC_WAVE_INSET_EM'):
            self.assertIsInstance(getattr(tokens, name), float, name)

    def test_the_shared_helper_leaves_the_audio_timeline_waveform_alone(self):
        import inspect
        from whisperwriter.semantic_qt import waveform
        self.assertTrue(callable(waveform.paint_peak_bars))
        self.assertIn('peaks_for_bars(self._peaks, count)', inspect.getsource(waveform.Waveform.paintEvent))


if __name__ == '__main__':
    unittest.main()
