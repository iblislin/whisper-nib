# Copyright 2026 Iblis Lin <iblis@apache.org>
# SPDX-License-Identifier: Apache-2.0
"""
#407: everything that moves has the pace of its screen, evenly (`.claude/rules/ui-design.md`, "Animation
frames: the screen decides"). The bar of the update page slid with 27 frames a second: no storm of
repaints and no pause, so no test saw it.

- `EveryTimerIsKnown` reads src/: what can slow a movement down is a repeating timer of our own that
  drives a picture, or a lower rate that somebody asks fomantic-qt for. Each one stands in a list with its
  reason, and a new one fails here. (An animation is made by `live_animation` alone, which gives it the
  screen's pace: tests/test_live_animation.py.)
- `ThePace` moves some of the program's widgets for a while on a screen of a given rate, with a time that
  only the test moves, and looks at each gap between the repaints that they ask for. An average would hide
  gaps of 31 and 47 ms by turns.

Run:  QT_QPA_PLATFORM=offscreen ~/venv/whisper-nib-314/bin/python -m unittest tests.test_pace
"""
import os
import sys
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import sandboxed  # noqa: E402,F401
import ast
import pathlib
import unittest
from unittest import mock

REPO = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(REPO, 'src'))
os.environ.setdefault('QT_QPA_PLATFORM', 'offscreen')

from PySide6.QtCore import QPoint  # noqa: E402
from PySide6.QtGui import QIcon, QPixmap  # noqa: E402
from PySide6.QtWidgets import QApplication, QWidget  # noqa: E402

APP = QApplication.instance() or QApplication(sys.argv)

from frame_time import FrameTime, on_screen  # noqa: E402
from test_theme import themed  # noqa: E402
from whispernib.ui import capture_block, motion, rec_indicator, tokens, update_steps  # noqa: E402
from whispernib.ui.label_style import STYLES  # noqa: E402
from whispernib.ui.ratio_bar import RatioBar  # noqa: E402
from whispernib.ui.widgets.screen_beat import ScreenBeat  # noqa: E402
from whispernib.ui.widgets.vertical_tabs import VerticalTabs  # noqa: E402

SRC = pathlib.Path(REPO, 'src', 'whispernib')

# Every timer that fires again and again: where it is, and why it is not a movement with a pace of its own.
NOTHING_MOVES = 'looks at something or writes; no picture moves with it'
REPEATING = {
    'appimage_update_ui.py:_watch_timer': NOTHING_MOVES,
    'cursor_trace.py:_sample_timer': NOTHING_MOVES,
    'debug_trace.py:_timer': NOTHING_MOVES,
    'debug_trace.py:timer': NOTHING_MOVES,
    'event_counter.py:_timer': NOTHING_MOVES,
    'main.py:elevated_timer': NOTHING_MOVES,
    'main.py:key_timer': NOTHING_MOVES,
    'pause_watch.py:_timer': NOTHING_MOVES,
    'transcripts/live_session.py:_timer': NOTHING_MOVES,
    'ui/app_window.py:timer': 'a text that counts seconds',
    'ui/preview_wave.py:timer': 'the levels of an invented voice, one each 30 ms, as a microphone gives them',
    'ui/status_page.py:timer': 'the figures of the page',
    'ui/widgets/screen_beat.py:_slow': 'the pace while nothing moves; what moves has the screen\'s',
    'update_ui.py:_look_timer': NOTHING_MOVES,
    'update_ui.py:timer': NOTHING_MOVES,
}
# Fewer frames on purpose, with the reason that the rule asks for: a soft change without an edge that
# moves, or something that follows its data and not the time.
ON_PURPOSE = {
    'ui/rec_indicator.py:WAVE_FPS': 'the live waveform follows its data: a level comes each 30 ms; the wave '
                                      'of a recorded window (ui/capture_block.py) goes with it, #544',
    'ui/tokens.py:WATER_FPS': 'the join of the label and its box: a soft fade that drifts 4 px a second',
}
OTHER_CLOCKS = {'QBasicTimer', 'QChronoTimer', 'QTimeLine', 'startTimer', 'timerEvent', 'set_soft_rate'}


def _name(node):
    return node.attr if isinstance(node, ast.Attribute) else getattr(node, 'id', '')


def repeating(source):
    """The names of the QTimers in `source` that nothing makes a single shot."""
    tree = ast.parse(source)
    made = {_name(target) for node in ast.walk(tree) if isinstance(node, ast.Assign)
            and isinstance(node.value, ast.Call) and _name(node.value.func) == 'QTimer'
            for target in node.targets}
    single = {_name(node.func.value) for node in ast.walk(tree) if isinstance(node, ast.Call)
              and _name(node.func) == 'setSingleShot'}
    single |= {_name(target) for node in ast.walk(tree) if isinstance(node, ast.Assign)
               and isinstance(node.value, ast.Call)
               and any(word.arg == 'singleShot' for word in node.value.keywords)
               for target in node.targets}
    return made - single


def rates(source):
    """The constants of `source` that say frames a second."""
    return {_name(target) for node in ast.parse(source).body if isinstance(node, ast.Assign)
            for target in node.targets if _name(target).endswith('_FPS')}


def other_clocks(source):
    tree = ast.parse(source)
    return OTHER_CLOCKS & {getattr(node, 'attr', None) or getattr(node, 'id', None) or getattr(node, 'name', None)
                           for node in ast.walk(tree)}


class EveryTimerIsKnown(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.files = {path.relative_to(SRC).as_posix(): path.read_text(encoding='utf-8')
                     for path in SRC.rglob('*.py')}

    def test_every_repeating_timer_has_its_reason(self):
        found = {f'{name}:{timer}' for name, text in self.files.items() for timer in repeating(text)}
        self.assertEqual(found - set(REPEATING), set(),
                         'a movement takes live_animation or ScreenBeat; anything else says here what it is')
        self.assertEqual(set(REPEATING) - found, set(), 'gone: take it out of the list')

    def test_every_lower_rate_has_its_reason(self):
        found = {f'{name}:{rate}' for name, text in self.files.items() for rate in rates(text)}
        self.assertEqual(found, set(ON_PURPOSE))
        self.assertEqual({name: clocks for name, text in self.files.items()
                          if (clocks := other_clocks(text))}, {})

    def test_control_the_scan_sees_them(self):
        self.assertGreater(len(self.files), 100)
        self.assertEqual(repeating('self.a = QTimer(self)\nself.b = QTimer(self)\nself.b.setSingleShot(True)\n'
                                   'c = QTimer(x, singleShot=True)'), {'a'})
        self.assertEqual(rates('BLINK_FPS = 5\nOTHER = 3'), {'BLINK_FPS'})
        self.assertEqual(other_clocks('class A:\n    def timerEvent(self, e):\n        pass'), {'timerEvent'})
        self.assertEqual(other_clocks('bar.loop.set_soft_rate(20)'), {'set_soft_rate'})


class ThePace(unittest.TestCase):
    def setUp(self):
        themed(self)
        less = mock.patch.object(motion, 'motion_reduced', return_value=False)
        less.start()
        self.addCleanup(less.stop)
        self.time = FrameTime(self)

    def shown(self, widget, size=None):
        self.addCleanup(widget.deleteLater)
        self.addCleanup(widget.close)
        if size is not None:
            widget.resize(*size)
        widget.show()
        return widget

    def asked(self, widget, seconds):
        """When `widget` asked for a repaint in the next `seconds`, each time once."""
        at = []

        def update(*_region):
            if not at or at[-1] != self.time.now:
                at.append(self.time.now)
        with mock.patch.object(widget, 'update', update):
            self.time.run(seconds)
        return at

    def assert_even(self, at, refresh, rate, seconds, least=0.75):
        """No gap is shorter than a frame, and `least` of the frames of that time are there with one frame
        between them. (What moves by less than a pixel, at the ends of a curve, asks for nothing.)"""
        gaps = [b - a for a, b in zip(at, at[1:])]
        even = [gap for gap in gaps if abs(gap - 1 / rate) < 0.0011]
        self.assertGreater(len(even), least * (seconds * rate - 2), f'{refresh} Hz: {len(at)} frames, gaps '
                           f'{sorted({round(gap * 1000) for gap in gaps})} ms')
        self.assertGreater(min(gaps), 1 / rate - 0.0011)

    def each_screen(self):
        for refresh, rate in ((60, 60), (144, 72), (165, 82.5)):
            with self.subTest(refresh=refresh):
                yield refresh, rate

    def bar(self, refresh):
        steps = self.shown(update_steps.UpdateSteps(), (700, 200))
        on_screen(steps.bar, refresh)
        self.time.run(0.1)
        return steps.bar

    def test_the_update_bar(self):
        for refresh, rate in self.each_screen():
            self.assert_even(self.asked(self.bar(refresh), 2.0), refresh, rate, 2.0)

    def test_control_the_bar_of_407_is_found(self):
        """The fault put back: the block had the rate of the sheen."""
        bar = self.bar(60)
        bar.loop_animation().set_soft_rate(30)
        at = self.asked(bar, 2.0)
        self.assertGreater(len(at), 45)
        with self.assertRaises(AssertionError):
            self.assert_even(at, 60, 60, 2.0)

    def test_the_marker_of_the_pages(self):
        for refresh, rate in self.each_screen():
            tabs, icon = VerticalTabs(), QPixmap(16, 16)
            icon.fill()
            for i in range(8):
                tabs.addTab(QWidget(), f'Page {i}', QIcon(icon))
            self.shown(tabs, (600, 600))
            on_screen(tabs._highlight, refresh)
            tabs.setCurrentIndex(0)
            self.time.run(1.0)
            tabs._select(7, glide=True)     # as a click does
            self.assertTrue(tabs._highlight.glide.is_running(), 'control: it glides')
            seconds = tokens.VTAB_GLIDE_MS / 1000
            self.assert_even(self.asked(tabs._highlight, seconds), refresh, rate, seconds)

    def test_the_bar_of_two_shares(self):
        for refresh, rate in self.each_screen():
            bar = self.shown(RatioBar((tokens.BLUE, tokens.GREEN)), (700, 20))
            on_screen(bar, refresh)
            bar.set_counts(1, 99)
            bar.set_counts(99, 1)
            seconds = tokens.PROGRESS_FILL_MS / 1000
            self.assert_even(self.asked(bar, seconds), refresh, rate, seconds)

    def test_the_arc_of_the_round_label(self):
        for refresh, rate in self.each_screen():
            label = rec_indicator.RecIndicator(
                platform_name='xcb', compositor_probe=lambda: True, position_source=lambda: 'top',
                playful_source=lambda: False, opacity_source=lambda: 80,
                cursor_source=lambda: QPoint(-5000, -5000), clock=lambda: self.time.now,
                style_source=lambda: STYLES['ring'])
            self.addCleanup(label.deleteLater)
            on_screen(label, refresh)
            label.updateStatus('transcribing')
            self.assert_even(self.asked(label, 1.0), refresh, rate, 1.0)
            label.hide()

    def test_the_wave_of_a_recording(self):
        """#544: it moved 4 times a second, with each report. Now it has the pace of the voice on the status
        label, whatever the screen, and not the screen's own."""
        for refresh, _rate in self.each_screen():
            label = rec_indicator.RecIndicator(
                platform_name='xcb', compositor_probe=lambda: True, position_source=lambda: 'top',
                playful_source=lambda: False, opacity_source=lambda: 80,
                cursor_source=lambda: QPoint(-5000, -5000), style_source=lambda: STYLES['bar'])
            self.addCleanup(label.deleteLater)
            on_screen(label, refresh)
            label.updateStatus('recording')
            wave = self.shown(capture_block.LevelBars(), (600, 40))
            on_screen(wave, refresh).geometry = APP.primaryScreen().geometry
            wave.push(-10.0)
            self.assertEqual((wave.beat.isActive(), wave.beat.moving()), (True, False))
            self.assertEqual(wave.beat.rate(), label._level_timer.rate())
            self.assertAlmostEqual(wave.beat.rate(), rec_indicator.WAVE_FPS, delta=0.5)
            label.hide()
            wave.hide()

    def test_what_a_widget_draws_from_its_own_clock(self):
        for refresh, rate in self.each_screen():
            widget, at = QWidget(), []
            self.addCleanup(widget.deleteLater)
            on_screen(widget, refresh)
            beat = ScreenBeat(widget, slow_ms=33)
            beat.timeout.connect(lambda: at.append(self.time.now))
            beat.start()
            self.time.run(0.5)
            self.assertEqual(at, [], 'nothing moves: that is a QTimer, which this time does not move')
            beat.set_moving(True)
            self.time.run(1.0)
            self.assert_even(at, refresh, rate, 1.0, least=0.95)
            beat.stop()
            number = len(at)
            self.time.run(1.0)
            self.assertEqual((len(at), beat.isActive()), (number, False))

    def test_the_label_follows_its_window_to_another_screen(self):
        bar = self.bar(60)
        screen = on_screen(bar, 60)
        self.asked(bar, 0.5)
        screen.rate = 144
        self.asked(bar, 0.1)
        self.assert_even(self.asked(bar, 2.0), 144, 72, 2.0)


if __name__ == '__main__':
    unittest.main()
