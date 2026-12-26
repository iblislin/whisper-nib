# Copyright 2026 Iblis Lin <iblis@apache.org>
# SPDX-License-Identifier: Apache-2.0
"""
#409: work that waits for a quiet moment after the start (idle_queue.py), and the first layout of a page
that is done in it (ui/prepared_page.py).

- a piece runs only when nobody touched a key or the mouse for a while and nothing is under way;
- whatever begins between two pieces stops the queue before the next one;
- a failed or a stopped job costs nothing: the page is made when it is opened;
- a prepared page is laid out: its first opening gives no widget another size, it looks the same, and what
  was changed in between is shown.

Run:  QT_QPA_PLATFORM=offscreen ~/venv/whisper-nib-314/bin/python -m unittest tests.test_idle_queue
"""
import os
import sys
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import sandboxed  # noqa: E402,F401
import logging
import unittest
from unittest import mock

os.environ.setdefault('QT_QPA_PLATFORM', 'offscreen')
REPO = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(REPO, 'src'))

from PySide6.QtCore import QEvent, QObject, QSize, Qt  # noqa: E402
from PySide6.QtTest import QTest  # noqa: E402
from PySide6.QtWidgets import QApplication, QLabel, QPushButton, QScrollArea, QVBoxLayout, QWidget  # noqa: E402

APP = QApplication.instance() or QApplication(sys.argv)

from whisperwriter import idle_queue, main  # noqa: E402
from whisperwriter.ui import correction_panel, prepared_page  # noqa: E402
from whisperwriter.ui.widgets.vertical_tabs import VerticalTabs  # noqa: E402
from test_theme import themed  # noqa: E402


class Queue(unittest.TestCase):
    """The queue's timer is driven by hand: `look()` is one of its ticks."""

    def setUp(self):
        self.now, self.busy, self.done = 0.0, False, []
        self.widget = QWidget()
        self.addCleanup(self.widget.deleteLater)

    def queue(self, *jobs):
        queue = idle_queue.IdleQueue(APP, lambda: self.busy, jobs, clock=lambda: self.now)
        self.addCleanup(queue.stop)
        queue._timer.stop()
        return queue

    def look(self, queue, after=0.1):
        self.now += after
        queue._look()

    def pieces(self, name, number):
        def work():
            for n in range(number):
                self.done.append(f'{name}{n}')
                yield
        return name, work

    def test_nothing_runs_before_the_quiet_time_is_over(self):
        queue = self.queue(self.pieces('a', 1))
        self.look(queue, idle_queue.QUIET_S - 0.5)
        self.assertEqual(self.done, [])
        self.assertAlmostEqual(queue._timer.interval() / 1000, 0.5, places=2)

    def test_one_piece_at_each_look_and_the_jobs_in_their_order(self):
        queue = self.queue(self.pieces('a', 2), ('plain', lambda: self.done.append('plain')),
                           self.pieces('b', 1))
        self.now = 10
        for expected in ([], ['a0'], ['a0', 'a1'], ['a0', 'a1'], ['a0', 'a1', 'plain']):
            self.look(queue)        # the first look makes the generator, the last finds it at its end
            self.assertEqual(self.done, expected)
        for _ in range(4):
            self.look(queue)
        self.assertEqual(self.done, ['a0', 'a1', 'plain', 'b0'])
        self.assertFalse(queue.running())
        self.assertIsNone(queue._app, 'the event filter is still there')

    def test_a_key_the_mouse_and_the_wheel_begin_the_quiet_time_again(self):
        button = QPushButton('x', self.widget)
        self.widget.show()
        for act in (lambda: QTest.keyClick(button, Qt.Key.Key_A), lambda: QTest.mouseMove(button),
                    lambda: QTest.mouseClick(button, Qt.MouseButton.LeftButton)):
            queue = self.queue(self.pieces('a', 3))
            self.now += 10
            self.look(queue)
            self.look(queue)
            before = len(self.done)
            self.assertGreater(before, 0)
            act()
            APP.processEvents()
            self.look(queue)
            self.assertEqual(len(self.done), before)
            self.look(queue, idle_queue.QUIET_S)
            self.assertEqual(len(self.done), before + 1)
            queue.stop()

    def test_the_events_of_a_piece_itself_do_not_go_through_the_filter(self):
        """#409: a piece makes widgets, and each event of theirs was a call of Python."""
        seen = []

        def work():
            with mock.patch.object(idle_queue.IdleQueue, 'eventFilter',
                                   lambda _queue, _obj, event: bool(seen.append(event.type()))):
                APP.sendEvent(self.widget, QEvent(QEvent.Type.User))
        queue = self.queue(('widgets', work), self.pieces('a', 1))
        self.now = 10
        self.look(queue)
        self.assertEqual(seen, [])
        QTest.keyClick(self.widget, Qt.Key.Key_A)       # the control: between the pieces it listens again
        self.assertEqual(queue._touched, self.now)

    def test_what_begins_between_two_pieces_stops_the_next_one(self):
        """A dictation, a load, a question: main names them (update_blockers)."""
        queue = self.queue(self.pieces('a', 3))
        self.now = 10
        self.look(queue)
        self.look(queue)
        self.assertEqual(self.done, ['a0'])
        self.busy = True
        for _ in range(3):
            self.look(queue, 5)
        self.assertEqual(self.done, ['a0'])
        self.busy = False
        self.look(queue)                                # it is over, but only just
        self.assertEqual(self.done, ['a0'])
        self.look(queue, idle_queue.QUIET_S)
        self.assertEqual(self.done, ['a0', 'a1'])

    def test_a_job_that_fails_leaves_the_others(self):
        def broken():
            yield
            raise ValueError('/home/somebody')
        queue = self.queue(('broken', broken), self.pieces('b', 1))
        self.now = 10
        with self.assertLogs(idle_queue.log, logging.INFO) as logged:
            for _ in range(8):
                if queue._app is not None:
                    self.look(queue)
        self.assertEqual(self.done, ['b0'])
        self.assertIn('ValueError', logged.output[0])
        self.assertNotIn('somebody', ''.join(logged.output))
        self.assertIn("ui: 'b' prepared in", logged.output[1])

    def test_a_queue_that_is_stopped_closes_the_work_under_way(self):
        closed = []

        def work():
            try:
                yield
                yield
            finally:
                closed.append(True)
        queue = self.queue(('a', work))
        self.now = 10
        self.look(queue)
        self.look(queue)
        queue.stop()
        self.assertEqual(closed, [True])
        self.assertFalse(queue.running())
        queue.stop()

    def test_the_first_job_can_begin_without_the_quiet_time_and_the_others_keep_it(self):
        queue = idle_queue.IdleQueue(APP, lambda: self.busy, [self.pieces('a', 2), self.pieces('b', 1)],
                                     clock=lambda: self.now, first_at_once=True)
        self.addCleanup(queue.stop)
        self.assertEqual(queue._timer.interval(), idle_queue.GAP_MS)
        queue._timer.stop()
        self.busy = True
        self.look(queue)                    # what the user is in the middle of still comes first
        self.assertIsNone(queue._work)
        self.busy = False
        for _ in range(4):
            self.look(queue)
        self.assertEqual(self.done, ['a0', 'a1'])
        for _ in range(3):
            self.look(queue)
        self.assertEqual(self.done, ['a0', 'a1'])
        self.now += idle_queue.QUIET_S
        for _ in range(2):
            self.look(queue)
        self.assertEqual(self.done, ['a0', 'a1', 'b0'])

    def test_a_first_job_that_fails_gives_the_others_no_right_to_begin_at_once(self):
        def broken():
            raise ValueError
        queue = idle_queue.IdleQueue(APP, lambda: self.busy, [('a', broken), self.pieces('b', 1)],
                                     clock=lambda: self.now, first_at_once=True)
        self.addCleanup(queue.stop)
        for _ in range(4):
            self.look(queue)
        self.assertEqual(self.done, [])
        self.assertTrue(queue._jobs)

    def test_a_piece_that_ends_the_program_is_closed_after_it(self):
        """Exit chosen while a piece runs: a generator that runs cannot be closed (ValueError)."""
        closed = []

        def work():
            try:
                yield
                queue.stop()
                self.done.append('the rest of the piece')
                yield
                self.done.append('never')
            finally:
                closed.append(True)
        queue = self.queue(('a', work), self.pieces('b', 1))
        self.now = 10
        for _ in range(3):
            self.look(queue)
        self.assertEqual((self.done, closed), (['the rest of the piece'], [True]))
        self.assertFalse(queue.running())

    def test_a_job_that_ends_the_program_as_it_begins(self):
        queue = self.queue(('a', lambda: queue.stop()), self.pieces('b', 1))
        self.now = 10
        self.look(queue)
        self.assertEqual(self.done, [])
        self.assertFalse(queue.running())
        self.assertIsNone(queue._work)


class InTheProgram(unittest.TestCase):
    def host(self, **more):
        host = mock.MagicMock(app=APP, _shutting_down=False, **more)
        host.settings_window.quiet_jobs.return_value = [('page', lambda: None)]
        return host

    def test_the_window_comes_first_then_the_correction_popup_and_then_the_pages(self):
        host = self.host()
        queue = main._start_idle_queue(host)
        self.addCleanup(queue.stop)
        self.assertEqual([name for name, _job in queue._jobs], ['settings window', 'correction popup'])
        self.assertEqual(queue._timer.interval(), idle_queue.GAP_MS)        # the window does not wait
        self.assertIsNone(queue._jobs[1][1]())
        host._ensure_correction_popup.assert_called_once_with()
        self.assertEqual([name for name, _job in queue._jobs][2:],
                         ['page', 'transcripts', 'dictionary of the candidates'])

    def test_the_candidates_are_read_last_and_on_their_own_worker(self):
        """#373: the job itself only hands the reading over, so it is one short piece."""
        queue = main._start_idle_queue(self.host())
        self.addCleanup(queue.stop)
        queue._jobs[1][1]()
        with mock.patch.object(correction_panel, 'candidates_enabled', lambda: True), \
                mock.patch.object(correction_panel, 'default_candidate_engine') as engine, \
                mock.patch.object(correction_panel, '_candidate_pool') as pool:
            self.assertIsNone(queue._jobs[-1][1]())
        pool().submit.assert_called_once_with(correction_panel.CorrectionPanel._warm_work, engine())
        engine().warm.assert_not_called()

    def test_it_waits_while_the_user_is_in_the_middle_of_something_and_ends_with_the_program(self):
        host = self.host()
        queue = main._start_idle_queue(host)
        self.addCleanup(queue.stop)
        with mock.patch.object(main.update_blockers, 'find', return_value=['dictation']):
            self.assertTrue(queue._busy())
        with mock.patch.object(main.update_blockers, 'find', return_value=[]):
            self.assertFalse(queue._busy())
        host._shutting_down = True
        queue._touched = -100
        queue._look()
        self.assertFalse(queue.running())
        host._ensure_correction_popup.assert_not_called()


class Sizes(QObject):
    """Every new size that a widget of a page gets."""

    def __init__(self, page):
        super().__init__()
        self.count = 0
        self.widgets = [page, *page.findChildren(QWidget)]
        for widget in self.widgets:
            widget.installEventFilter(self)

    def eventFilter(self, _watched, event):     # noqa: N802
        self.count += event.type() == QEvent.Type.Resize and event.size() != event.oldSize()
        return False


class Page(unittest.TestCase):
    def setUp(self):
        themed(self)

    def tabs(self):
        tabs = VerticalTabs()
        self.addCleanup(tabs.deleteLater)
        self.addCleanup(tabs.hide)
        area, body = QScrollArea(), QWidget()
        area.setWidgetResizable(True)
        layout = QVBoxLayout(body)
        for n in range(30):
            label = QLabel(f'{n}: some words that wrap in a narrow window, ' * 3)
            label.setWordWrap(True)
            layout.addWidget(label)
        area.setWidget(body)
        tabs.addTab(QLabel('first'), 'First')
        tabs.addTab(area, 'Second')
        tabs.resize(700, 400)
        tabs.show()
        APP.processEvents()
        area.verticalScrollBar().setRange(0, 0)     # as a page that was filled after setWidget()
        return tabs, area

    @staticmethod
    def opened(tabs):
        tabs.setCurrentIndex(1)
        for _ in range(5):
            APP.processEvents()
        return tabs.widget(1).grab().toImage()

    def test_a_prepared_page_is_laid_out_when_it_is_opened(self):
        tabs, area = self.tabs()
        list(prepared_page.pieces(area, tabs.page_room()))
        self.assertFalse(area.isVisible())
        self.assertEqual(area.verticalScrollBarPolicy(), Qt.ScrollBarPolicy.ScrollBarAsNeeded)
        sizes = Sizes(area.widget())        # (the scroll bar itself gets its size when it is shown)
        self.opened(tabs)
        self.assertEqual(sizes.count, 0)
        other, plain = self.tabs()
        control = Sizes(plain.widget())
        self.opened(other)
        self.assertGreater(control.count, 30)

    def test_it_looks_like_a_page_that_was_not_prepared_and_shows_what_changed_since(self):
        tabs, area = self.tabs()
        list(prepared_page.pieces(area, tabs.page_room()))
        other, plain = self.tabs()
        for page in (area, plain):
            page.findChildren(QLabel)[3].setText('something else, on one line')
        self.assertEqual(self.opened(tabs), self.opened(other))

    def test_a_page_that_is_opened_half_way_is_an_ordinary_page(self):
        tabs, area = self.tabs()
        work = prepared_page.pieces(area, tabs.page_room(), clock=iter(range(10 ** 6)).__next__)
        for _ in range(4):          # with this clock every widget is a piece
            next(work)
        self.opened(tabs)
        self.assertEqual(list(work), [])
        picture = area.grab().toImage()
        self.assertEqual(area.verticalScrollBarPolicy(), Qt.ScrollBarPolicy.ScrollBarAsNeeded)
        other, _plain = self.tabs()
        self.assertEqual(picture, self.opened(other))

    def test_a_page_that_is_gone_ends_the_work(self):
        area = QScrollArea()
        area.setWidget(QLabel('x'))
        work = prepared_page.pieces(area, QSize(100, 100), clock=iter(range(10 ** 6)).__next__)
        next(work)
        import shiboken6
        shiboken6.delete(area)
        self.assertEqual(list(work), [])


if __name__ == '__main__':
    unittest.main()
