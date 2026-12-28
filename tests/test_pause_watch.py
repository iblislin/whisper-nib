# Copyright 2026 Iblis Lin <iblis@apache.org>
# SPDX-License-Identifier: Apache-2.0
"""
The quiet watch for pauses of the window (#332, src/whispernib/pause_watch.py).

- the timer runs only while one of our windows has the keyboard and something happens in it;
- a pause over 200 ms is one line with page, length and time; a shorter one, a suspend of the
  computer and the start of the program are none;
- after three lines in a minute, one line with the sum.

The clocks are the test's, except where the real timer or the real clocks are under test.

Run: QT_QPA_PLATFORM=offscreen ~/venv/whisper-nib-314/bin/python -m unittest tests.test_pause_watch
"""
import os
import sys
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import sandboxed  # noqa: E402,F401
import gc
import logging
import threading
import time
import unittest
from unittest import mock

REPO = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(REPO, 'src'))
os.environ.setdefault('QT_QPA_PLATFORM', 'offscreen')

import shiboken6  # noqa: E402
from PySide6.QtCore import QEvent, QObject, Qt, Signal  # noqa: E402
from PySide6.QtTest import QTest  # noqa: E402
from PySide6.QtWidgets import QApplication, QWidget  # noqa: E402

APP = QApplication.instance() or QApplication(sys.argv)

from whispernib import main, pause_watch  # noqa: E402
from whispernib.gc_hold import collector_held  # noqa: E402
from wait_support import assert_within  # noqa: E402

ACTIVE = Qt.ApplicationState.ApplicationActive
INACTIVE = Qt.ApplicationState.ApplicationInactive


class FakeApp(QObject):
    applicationStateChanged = Signal(Qt.ApplicationState)
    focusWindowChanged = Signal(QObject)
    aboutToQuit = Signal()

    def __init__(self, state):
        super().__init__()
        self.state = state
        self.window = None

    def focusWindow(self):
        return self.window

    def applicationState(self):
        return self.state

    def become(self, state):
        self.state = state
        self.applicationStateChanged.emit(state)


class Lines(logging.Handler):
    def __init__(self):
        super().__init__()
        self.lines = []

    def emit(self, record):
        self.lines.append(record.getMessage())


class Base(unittest.TestCase):
    def watch(self, state=ACTIVE, **real):
        self.now = [100.0, 500.0]
        self.app = FakeApp(state)
        self.handler = Lines()
        logger = logging.Logger('test')
        logger.addHandler(self.handler)
        self.cpu = 0.0
        given = {'clocks': lambda: tuple(self.now), 'cpu': lambda: self.cpu, 'wall': lambda: 1_800_000_000.0, **real}
        watch = pause_watch.PauseWatch(self.app, lambda: 'Model', logger=logger, **given)
        self.addCleanup(watch._collector.close)
        self.addCleanup(watch._timer.stop)
        self.w = watch
        return watch

    @property
    def lines(self):
        return self.handler.lines

    def after(self, ms, asleep_s=0.0):
        """The next beat comes `ms` after the last one; the computer slept meanwhile."""
        self.now[0] += ms / 1000
        self.now[1] += ms / 1000 + asleep_s
        self.w._beat()


class RunsOnlyWithTheKeyboard(Base):
    def test_in_the_tray_there_is_no_timer(self):
        watch = self.watch(INACTIVE)
        self.assertFalse(watch.running())
        self.app.become(ACTIVE)
        self.assertTrue(watch.running())            # the control
        self.app.become(INACTIVE)
        self.assertFalse(watch.running())

    def test_the_time_without_the_keyboard_is_no_pause(self):
        self.watch()
        self.app.become(INACTIVE)
        self.now[0] += 30
        self.now[1] += 30
        self.app.become(ACTIVE)
        self.after(100)
        self.assertEqual(self.lines, [])

    def test_the_end_of_the_program(self):
        watch = self.watch()
        self.app.aboutToQuit.emit()
        self.assertFalse(watch.running())
        self.app.become(ACTIVE)
        self.assertFalse(watch.running())


class RestsWhileNothingHappens(Base):
    def resting(self):
        watch = self.watch()
        self.app.window = QObject()         # stands for the QWindow that has the keyboard
        for _ in range(pause_watch.IDLE_BEATS):
            self.after(100)
        return watch

    def test_an_idle_window_has_no_timer(self):
        self.assertFalse(self.resting().running())

    def test_work_keeps_it_awake(self):
        watch = self.watch()
        self.app.window = QObject()
        for _ in range(3 * pause_watch.IDLE_BEATS):
            self.cpu += 0.01                # 10 % of the time
            self.after(100)
        self.assertTrue(watch.running())

    def test_the_next_event_is_measured_from_its_beginning(self):
        watch = self.resting()
        self.now[0] += 60
        self.now[1] += 60                   # the rest itself is no pause
        APP.sendEvent(self.app.window, QEvent(QEvent.Type.UpdateRequest))
        self.assertTrue(watch.running())
        self.after(740)                     # what that event took
        self.assertEqual(len(self.lines), 1)
        self.assertIn('at least 640 ms', self.lines[0])

    def test_another_window_of_ours_ends_the_rest(self):
        watch = self.resting()
        self.app.focusWindowChanged.emit(QObject())
        self.assertTrue(watch.running())

    def test_no_event_wakes_it_in_the_tray(self):
        watch = self.resting()
        self.app.become(INACTIVE)
        APP.sendEvent(self.app.window, QEvent(QEvent.Type.UpdateRequest))
        self.assertFalse(watch.running())


class WhileTheEdgeIsDragged(Base):
    """Windows lets the timer wait while the window follows the mouse."""
    def drag(self, kind):
        self.watch()
        self.app.window = QObject()
        self.app.focusWindowChanged.emit(self.app.window)
        for _ in range(8):
            self.now[0] += 0.1
            self.now[1] += 0.1
            APP.sendEvent(self.app.window, QEvent(kind))
        self.after(50)
        return self.lines

    def test_a_window_that_follows_the_mouse_does_not_stand_still(self):
        self.assertEqual(self.drag(QEvent.Type.Resize), [])

    def test_another_event_is_no_beat(self):
        self.assertEqual(len(self.drag(QEvent.Type.MouseMove)), 1)      # the control

    def test_a_pause_between_two_sizes(self):
        self.drag(QEvent.Type.Resize)
        self.now[0] += 0.74
        self.now[1] += 0.74
        APP.sendEvent(self.app.window, QEvent(QEvent.Type.Resize))
        self.assertIn('at least 640 ms', self.lines[0])


class ALine(Base):
    def test_a_rest_does_not_end_the_minute(self):
        watch = self.watch()
        self.app.window = QObject()
        for _ in range(7):                      # 7 pauses, a rest after each
            APP.sendEvent(self.app.window, QEvent(QEvent.Type.UpdateRequest))
            self.after(600)
            for _ in range(2 * pause_watch.IDLE_BEATS):
                if watch.running():
                    self.after(100)
            self.assertFalse(watch.running())
        self.assertEqual(len(self.lines), pause_watch.LINES)
        self.now[0] += 60
        self.now[1] += 60
        APP.sendEvent(self.app.window, QEvent(QEvent.Type.UpdateRequest))
        self.after(100)
        self.assertEqual(len(self.lines), pause_watch.LINES + 1)
        self.assertIn('4 more times', self.lines[-1])

    def test_a_pause(self):
        self.watch()
        self.cpu += 0.61
        self.after(740)
        at = time.strftime('%H:%M:%S', time.localtime(1_800_000_000.0 - 0.64))
        self.assertEqual(self.lines, [f'ui: the window stood still for at least 640 ms at {at} '
                                      "(page 'Model', computing 610 ms)"])
        self.after(740)
        self.assertIn('computing 0 ms', self.lines[-1])     # it waited, or the computer stood still

    def test_a_short_one_is_none(self):
        self.watch()
        for ms in (100, 105, 299):
            self.after(ms)
        self.assertEqual(self.lines, [])

    def test_a_suspend_is_none(self):
        self.watch()
        self.after(900, asleep_s=3600)
        self.assertEqual(self.lines, [])
        self.after(900)                             # the control: the same gap, awake
        self.assertEqual(len(self.lines), 1)

    def test_a_slow_computer_does_not_fill_the_log(self):
        self.watch()
        for _ in range(50):
            self.after(600)                         # 30 s of nothing but pauses
        self.assertEqual(len(self.lines), pause_watch.LINES)
        self.after(100)
        for _ in range(320):
            self.after(100)
        self.assertEqual(len(self.lines), pause_watch.LINES + 1)
        self.assertEqual(self.lines[-1], 'ui: the window stood still 47 more times in that minute, '
                                         "23500 ms together, the longest 500 ms (computing 0 ms); pages: 'Model' 23500 ms")
        self.after(600)                             # a new minute has lines of its own again
        self.assertIn('at least 500 ms', self.lines[-1])

    def test_the_sum_says_how_much_of_the_longest_one_was_computing(self):
        """0.4.0-rc.11 on a user's computer: 4505 ms in a sum line, and nobody could tell whether it computed or waited."""
        self.watch()
        for ms, computing_s in ((600, 0),) * 3 + ((700, 0.5), (4605, 0.9), (800, 0.7)):
            self.cpu += computing_s
            self.w._page = lambda ms=ms: 'Model' if ms < 4000 else 'Updates'
            self.after(ms)
        self.app.become(INACTIVE)
        self.assertEqual(self.lines[-1], 'ui: the window stood still 3 more times in that minute, '
                                         '5805 ms together, the longest 4505 ms (computing 900 ms); '
                                         "pages: 'Model' 1300 ms, 'Updates' 4505 ms")      # #409: which pages

    def test_the_sum_is_not_lost_when_the_window_loses_the_keyboard(self):
        self.watch()
        for _ in range(4):
            self.after(600)
        self.app.become(INACTIVE)
        self.assertIn('1 more times', self.lines[-1])


class TheCollector(Base):
    """#516: a pass of Python's collector can come in anything the window does, and be most of a pause."""

    def collects(self, seconds):
        for callback in list(gc.callbacks):
            callback('start', {'generation': 2})
        self.cpu += seconds
        for callback in list(gc.callbacks):
            callback('stop', {'generation': 2})

    def setUp(self):
        self.enterContext(collector_held())         # only the passes of the test

    def test_a_pause_says_how_much_of_it_was_the_collector(self):
        self.watch()
        self.collects(0.3)                          # before the pause: not of it
        self.after(100)
        self.collects(0.4)
        self.cpu += 0.1
        self.collects(0.1)
        self.after(740)
        self.assertIn("(page 'Model', computing 600 ms, 500 ms of it freeing memory)", self.lines[0])
        self.cpu += 0.6
        self.after(740)
        self.assertIn("(page 'Model', computing 600 ms)", self.lines[1])

    def test_what_happened_during_a_rest_is_not_of_the_pause(self):
        self.watch()
        self.app.become(INACTIVE)
        self.collects(0.5)
        self.app.become(ACTIVE)
        self.after(740)
        self.assertIn('computing 0 ms)', self.lines[0])

    def test_the_longest_one_of_the_sum_says_it_too(self):
        self.watch()
        for _ in range(3):
            self.after(600)
        self.collects(0.7)
        self.after(1100)
        self.app.become(INACTIVE)
        self.assertIn('the longest 1000 ms (computing 700 ms, 700 ms of it freeing memory)', self.lines[-1])

    def test_a_pass_on_another_thread_is_not_of_the_window(self):
        self.watch()
        worker = threading.Thread(target=self.collects, args=(0.5,))
        worker.start()
        worker.join(20)
        self.after(740)
        self.assertIn('computing 500 ms)', self.lines[0])

    def test_a_real_pass_is_counted_and_the_end_takes_it_away(self):
        before = list(gc.callbacks)
        watch = self.watch(cpu=time.perf_counter)
        gc.collect()
        self.assertGreater(watch._collector.seconds, 0)
        self.app.aboutToQuit.emit()
        self.assertEqual(gc.callbacks, before)


class TheRealThing(Base):
    def test_a_blocked_gui_thread_is_seen(self):
        """The real timer and the real clocks."""
        watch = self.watch(clocks=pause_watch._clocks())
        self.assertTrue(watch.running())
        time.sleep(0.6)         # the pause itself, not a wait for something
        assert_within(self, lambda: self.lines, 'the line about the pause')
        self.assertIn('stood still', self.lines[0])

    def test_a_click_into_a_window_at_rest(self):
        """The real application and a real window: the press ends the rest before the program handles it."""
        class Slow(QWidget):
            def mousePressEvent(self, _event):
                time.sleep(0.6)     # the pause itself

        window = Slow()
        self.addCleanup(lambda: APP.sendPostedEvents(None, QEvent.Type.DeferredDelete))
        self.addCleanup(window.deleteLater)
        window.show()
        window.activateWindow()
        assert_within(self, lambda: APP.focusWindow() is window.windowHandle(), 'the keyboard')
        handler = Lines()
        logger = logging.Logger('test')
        logger.addHandler(handler)
        watch = pause_watch.PauseWatch(APP, lambda: 'Model', cpu=lambda: 0.0, logger=logger)
        self.addCleanup(watch.stop)
        assert_within(self, lambda: not watch.running(), 'the rest')
        handler.lines.clear()
        QTest.mouseClick(window.windowHandle(), Qt.MouseButton.LeftButton)
        assert_within(self, lambda: handler.lines, 'the line about the pause')

    def test_the_clock_of_windows(self):
        """QueryUnbiasedInterruptTime counts 100 ns and stops during a suspend."""
        import ctypes

        def unbiased(pointer):
            pointer._obj.value = 1_234_000_000
            return 1
        dll = mock.MagicMock()
        dll.QueryUnbiasedInterruptTime = unbiased
        with mock.patch.object(sys, 'platform', 'win32'), \
                mock.patch.object(ctypes, 'WinDLL', lambda _name: dll, create=True):
            awake, _total = pause_watch._clocks()()
        self.assertAlmostEqual(awake, 123.4)

    def test_the_logger_reaches_the_log(self):
        from whispernib import app_logging
        self.assertIn(pause_watch.log.name, app_logging.APP_LOGGERS)


class InTheProgram(unittest.TestCase):
    def test_it_starts_when_the_start_is_over(self):
        """The deferred build is the last step of the start (#69); nothing watches before it."""
        order = []

        class Host:
            _build_deferred = main.WhisperWriterApp._build_deferred
            app = FakeApp(INACTIVE)
        host = Host()
        with mock.patch.object(main, '_watch_pauses', lambda h: order.append('watch')), \
                mock.patch.object(main, '_start_idle_queue', lambda h: order.append('quiet work')):
            host._build_deferred()
            for _ in range(5):
                APP.processEvents()
        self.assertEqual(order, ['watch', 'quiet work'])

    def test_the_page_named_is_the_one_in_view(self):
        window = mock.MagicMock()
        window.isVisible.return_value = True
        window.tabs.currentIndex.return_value = 3
        window.tabs.tabText.side_effect = lambda index: f'page {index}'
        host = mock.MagicMock(app=FakeApp(INACTIVE), settings_window=window)
        watch = main._watch_pauses(host)
        self.addCleanup(watch.stop)
        self.assertEqual(watch._page(), 'page 3')
        window.isVisible.return_value = False       # the correction popup alone
        self.assertEqual(watch._page(), '-')

    def test_a_window_that_has_been_deleted_has_no_page(self):
        """The watch notes a pause inside an event filter, which must not raise. The program never deletes
        its window; a watch that a test had left behind made a test of another module fail."""
        window = QWidget()
        window.show()
        handler, clock = Lines(), [100.0, 500.0]
        host = mock.MagicMock(app=FakeApp(ACTIVE), settings_window=window)
        watch = main._watch_pauses(host)
        self.addCleanup(watch.stop)
        watch._log = logging.Logger('test')
        watch._log.addHandler(handler)
        watch._read = lambda: tuple(clock)
        watch._timer.stop()
        watch._wake()
        shiboken6.delete(window)
        with self.assertRaises(RuntimeError):       # the control
            watch._page()
        clock[:] = [101.0, 501.0]
        self.assertFalse(watch.eventFilter(None, QEvent(QEvent.Type.Resize)))
        line, = handler.lines
        self.assertIn("page '-'", line)


if __name__ == '__main__':
    unittest.main()
