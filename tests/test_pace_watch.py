# Copyright 2026 Iblis Lin <iblis@apache.org>
# SPDX-License-Identifier: Apache-2.0
"""
The line in the log when a movement was not smooth (#407, src/whisperwriter/pace_watch.py).

The clocks are the test's: the time of a paint is what it says, never how long this computer took. One
test runs a real bar in a real event loop, and says nothing about the times it got.

Run:  QT_QPA_PLATFORM=offscreen ~/venv/whisper-nib-314/bin/python -m unittest tests.test_pace_watch
"""
import os
import sys
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import sandboxed  # noqa: E402,F401
import logging
import unittest
from unittest import mock

REPO = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(REPO, 'src'))
os.environ.setdefault('QT_QPA_PLATFORM', 'offscreen')

import shiboken6  # noqa: E402
from PySide6.QtCore import QAbstractAnimation, QEvent, QRect  # noqa: E402
from PySide6.QtGui import QPaintEvent  # noqa: E402
from PySide6.QtWidgets import QApplication, QWidget  # noqa: E402

APP = QApplication.instance() or QApplication(sys.argv)

from frame_time import on_screen  # noqa: E402
from wait_support import assert_within  # noqa: E402
from whisperwriter import app_logging, main, pace_watch  # noqa: E402
from whisperwriter.ui.widgets.live_animation import live_animation  # noqa: E402


class Lines(logging.Handler):
    def __init__(self):
        super().__init__()
        self.lines = []

    def emit(self, record):
        self.lines.append(record.getMessage())


class Case(unittest.TestCase):
    def setUp(self):
        self.now, self.cpu = 50.0, 7.0
        handler, logger = Lines(), logging.Logger('test')
        logger.addHandler(handler)
        self.lines = handler.lines
        self.watch = pace_watch.PaceWatch(clock=lambda: self.now, cpu=lambda: self.cpu, logger=logger)
        self.watch.start()
        self.addCleanup(self.watch.stop)
        self.widget = widget = QWidget()
        self.addCleanup(lambda: shiboken6.isValid(widget) and widget.deleteLater())
        on_screen(self.widget, 60)
        self.animation = live_animation(self.widget)
        self.animation.setDuration(10 ** 6)
        self.follower = pace_watch.follow('bar', self.widget, self.animation)

    def paint(self):
        APP.sendEvent(self.widget, QPaintEvent(QRect(0, 0, 1, 1)))

    def run_with(self, gaps_ms, busy=0.0):
        """A movement whose paints have these gaps; `busy`: the share of the time that we computed."""
        self.animation.start()
        self.paint()
        for gap in gaps_ms:
            self.now += gap / 1000
            self.cpu += busy * gap / 1000
            self.paint()
        self.animation.stop()


class Judging(Case):
    def test_the_bar_of_407_is_a_line_with_its_numbers(self):
        self.run_with([33] * 50 + [47] * 10, busy=0.12)
        self.assertEqual(self.lines, ["ui: 'bar' was not smooth: 2.1 s, 61 frames, gap median 33 ms, "
                                      '95 % below 47 ms (17 wanted), computing 12 %'])

    def test_a_smooth_one_writes_nothing(self):
        self.run_with([17, 16] * 60)
        self.run_with([17] * 90 + [33] * 4)         # four frames of a hundred came late
        self.run_with([16] * 110 + [150])           # the block of the bar was outside for a moment
        self.assertEqual(self.lines, [])

    def test_many_late_frames_are_bad_although_the_median_is_good(self):
        self.run_with([17] * 90 + [60] * 10)
        self.assertEqual(len(self.lines), 1)
        self.assertIn('median 17 ms, 95 % below 60 ms', self.lines[0])

    def test_the_screen_says_what_is_good(self):
        """25 ms is the limit at 60 Hz, 21 at 144 (72 frames)."""
        for refresh, gap, bad in ((60, 25, 0), (60, 26, 1), (144, 20, 0), (144, 21, 1), (0, 25, 0), (0, 26, 1)):
            with self.subTest(refresh=refresh, gap=gap):
                self.lines.clear()
                self.watch._minute = None
                on_screen(self.widget, refresh)
                self.run_with([gap] * 20)
                self.assertEqual(len(self.lines), bad)

    def test_a_pause_is_not_its_matter(self):
        self.run_with([17] * 3 + [5000, 201] * 20 + [17] * 3)
        self.assertEqual(self.lines, [])
        self.run_with([200] * 6)                    # the control: at the limit it counts
        self.assertEqual(len(self.lines), 1)

    def test_a_few_frames_say_nothing(self):
        self.run_with([90] * 4)
        self.assertEqual(self.lines, [])
        self.run_with([90] * 5)
        self.assertEqual(len(self.lines), 1)

    def test_three_lines_a_minute_and_one_for_the_rest(self):
        for _ in range(10):
            self.run_with([40] * 10)
        self.assertEqual(len(self.lines), pace_watch.LINES)
        self.now += pace_watch.MINUTE_S
        self.run_with([40] * 10)
        self.assertEqual(self.lines[pace_watch.LINES], 'ui: 7 more movements in that minute were not smooth')
        self.assertEqual(len(self.lines), pace_watch.LINES + 2)
        self.assertTrue(all('not smooth' in line for line in self.lines))

    def test_the_end_of_the_program_writes_the_rest(self):
        for _ in range(5):
            self.run_with([40] * 10)
        self.watch.stop()
        self.assertEqual(self.lines[-1], 'ui: 2 more movements in that minute were not smooth')


class Following(Case):
    def test_nothing_is_there_while_nothing_moves(self):
        with mock.patch.object(self.widget, 'installEventFilter', wraps=self.widget.installEventFilter) as on, \
                mock.patch.object(self.widget, 'removeEventFilter', wraps=self.widget.removeEventFilter) as off:
            self.paint()
            self.assertEqual((on.call_count, off.call_count), (0, 0))
            self.run_with([40] * 10)
            self.assertEqual((on.call_count, off.call_count), (1, 1))
        self.assertIsNone(self.follower._judge)
        self.assertEqual(len(self.lines), 1, 'control: it was noted')

    def test_without_a_watch_nothing_is_noted(self):
        self.watch.stop()
        with mock.patch.object(self.widget, 'installEventFilter') as on:
            self.run_with([40] * 10)
            on.assert_not_called()
        self.assertEqual(self.lines, [])

    def test_a_watch_that_ends_in_the_middle(self):
        self.animation.start()
        self.paint()
        self.watch.stop()
        self.now += 0.04
        self.paint()
        self.animation.stop()
        self.run_with([40] * 10)
        self.assertEqual(self.lines, [])

    def test_the_memory_does_not_grow_with_the_time(self):
        self.animation.start()
        for _ in range(500):
            self.now += 0.04
            self.paint()
        self.assertEqual(len(self.follower._gaps), pace_watch.PAUSE_MS + 1)
        self.animation.stop()

    def test_the_widget_goes_in_the_middle(self):
        self.animation.start()
        self.paint()
        shiboken6.delete(self.widget)
        self.animation.stop()               # (no error, and no line)
        APP.sendPostedEvents(None, QEvent.Type.DeferredDelete)
        self.assertEqual(self.lines, [])

    def test_a_filter_takes_no_event(self):
        self.animation.start()
        self.assertFalse(self.follower.eventFilter(self.widget, QEvent(QEvent.Type.Paint)))
        self.assertFalse(self.follower.eventFilter(self.widget, QEvent(QEvent.Type.Close)))
        self.animation.stop()


class InTheProgram(unittest.TestCase):
    def test_the_update_bar_is_followed_from_its_start_to_its_end(self):
        """A real bar in the real event loop."""
        from whisperwriter.ui.update_steps import UpdateSteps
        watch = pace_watch.PaceWatch()
        judged = []
        watch.judge = lambda name, gaps, *rest: judged.append((name, sum(gaps)))
        watch.start()
        self.addCleanup(watch.stop)
        steps = UpdateSteps()
        self.addCleanup(steps.deleteLater)
        steps.resize(700, 200)
        steps.bar.loop_animation().stop()       # (it began before the watch: from here on)
        steps.bar.loop_animation().start()
        steps.show()
        follower, = steps.bar.findChildren(pace_watch._Follower)
        assert_within(self, lambda: sum(follower._gaps) > 5, 'six frames of the bar')
        steps.bar.set_indeterminate(None)
        self.assertEqual(steps.bar.loop_animation().state(), QAbstractAnimation.Stopped)
        self.assertEqual([name for name, _gaps in judged], ['update bar'])
        steps.close()

    def test_main_starts_it_and_the_end_of_the_program_stops_it(self):
        host = mock.MagicMock()
        watch = main._watch_pace(host)
        self.addCleanup(watch.stop)
        self.assertIs(pace_watch._watch, watch)
        host.app.aboutToQuit.connect.assert_called_once_with(watch.stop)
        watch.stop()
        self.assertIsNone(pace_watch._watch)

    def test_its_lines_reach_the_programs_log(self):
        self.assertIn(pace_watch.log.name, app_logging.APP_LOGGERS)


if __name__ == '__main__':
    unittest.main()
