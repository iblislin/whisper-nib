# Copyright 2026 Iblis Lin <iblis@apache.org>
# SPDX-License-Identifier: Apache-2.0
"""
The program ends while a finished dictation waits for the paste of the one before (#496): until then it was
dropped. It gets main.WAITING_PASTE_S, all that wait together, and nothing is waited for without one.

The real typing worker, InputSimulator and main's own end of the typing, against fake_windows_clipboard; the
whole program with its ways to end is in test_exit_during_paste.py.

Run:  python -m unittest tests.test_exit_waiting_paste -v
"""
import os
import sys
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import sandboxed  # noqa: E402,F401
import collections
import threading
import time
import types
import unittest
from unittest import mock

sys.path.insert(0, os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), 'src'))

import test_windows_clipboard_bounded as bounded  # noqa: E402
from fake_windows_clipboard import WORD  # noqa: E402
from whispernib import debug_trace, input_simulation, main, sigterm, win_clipboard  # noqa: E402
from whispernib.input_simulation import PasteNotSent, TimeIsOver, WaylandRoute, X11Route  # noqa: E402
from whispernib.typing_worker import OrderedWorker  # noqa: E402

RETURNS_WITHIN_S = bounded.RETURNS_WITHIN_S
LONG = RETURNS_WITHIN_S * 5     # a limit that no test reaches


class TheEnd(bounded.Case):
    def setUp(self):
        super().setUp()
        self.sim.dotool_process = None
        self.errors, self.ran = [], []
        self.typist = OrderedWorker('typing', on_error=self.errors.append)
        self.host = types.SimpleNamespace(typist=self.typist, input_simulator=self.sim)
        self.host._deliver_session = self.deliver
        self.go_on, self.entered = threading.Event(), threading.Event()
        self.addCleanup(self.wait_for_the_worker)
        patch = mock.patch.object(input_simulation, 'window_exists', lambda window: True)
        patch.start()
        self.addCleanup(patch.stop)

    def deliver(self, target, text, *_more):
        self.sim.paste_into(target, text)

    def wait_for_the_worker(self):
        self.go_on.set()
        self.typist.close()
        if self.typist._thread is not None:
            self.typist._thread.join()

    def something_runs(self):
        """What the others wait for."""
        def job():
            self.entered.set()
            self.go_on.wait(RETURNS_WITHIN_S)
        self.typist.submit(job)
        self.assertTrue(self.entered.wait(RETURNS_WITHIN_S))

    def goes_on_after(self, seconds):
        timer = threading.Timer(seconds, self.go_on.set)
        timer.start()
        self.addCleanup(timer.join)

    def end(self, seconds):
        began = time.monotonic()
        main._end_typing(self.host, seconds)
        self.sim.cleanup()
        return time.monotonic() - began

    def keys(self):
        return self.sim.keyboard.mock_calls

    def test_a_dictation_that_waits_is_pasted(self):
        self.something_runs()
        self.typist.submit(self.sim.typewrite, 'SECOND', target=str(WORD))
        self.goes_on_after(0.2)
        self.end(LONG)
        self.assertEqual((self.pasted, self.windows.text(), self.errors), (['SECOND'], 'OLD', []))

    def test_all_that_wait_in_their_order_also_a_session(self):
        self.something_runs()
        self.typist.submit(self.sim.typewrite, 'SECOND')
        self.typist.submit(self.sim.take_over, 1)
        self.typist.submit(self.host._deliver_session, str(WORD), 'SESSION', 2, 'id')
        self.goes_on_after(0.2)
        self.end(LONG)
        self.assertEqual((self.pasted, self.windows.text()), (['SECOND', 'SESSION'], 'OLD'))

    def test_also_while_the_debug_trace_times_the_jobs(self):
        self.addCleanup(debug_trace._originals.clear)
        timing = mock.Mock()
        with mock.patch.object(debug_trace, '_take', lambda text: timing if text == 'SECOND' else None):
            debug_trace._wrap_typing_and_chime(types.SimpleNamespace(typist=self.typist))
            self.something_runs()
            self.typist.submit(self.sim.typewrite, 'SECOND')
        self.goes_on_after(0.2)
        self.end(LONG)
        self.assertEqual(self.pasted, ['SECOND'])
        timing.part_done.assert_called_once()

    def test_without_one_that_waits_there_is_no_wait(self):
        """What else is in the queue does not count: the end of a take, an empty text, a correction."""
        self.something_runs()
        for job in ((self.sim.take_over, 1), (self.sim.typewrite, ''), (self.sim.typewrite, ' \n'),
                    (self.ran.append, 'a correction')):
            self.typist.submit(*job)
        self.assertLess(self.end(LONG), LONG / 2)
        self.wait_for_the_worker()
        self.assertEqual((self.ran, self.keys()), ([], []))

    def test_an_idle_worker_and_none_at_all(self):
        self.assertLess(self.end(LONG), LONG / 2)
        self.host.typist = None
        main._end_typing(self.host, LONG)
        self.host.typist, self.host.input_simulator = self.typist, None
        main._end_typing(self.host, LONG)

    def test_the_limit_is_for_all_together(self):
        """Each of them would be through in a limit of its own."""
        self.something_runs()
        for text in 'ABCDEF':
            self.typist.submit(self.sim.typewrite, text)
        real = self.sim._typewrite_clipboard

        def slow(*args, **kwargs):
            time.sleep(0.3)
            return real(*args, **kwargs)
        self.sim._typewrite_clipboard = slow
        self.goes_on_after(0)
        main._end_typing(self.host, 0.75)
        self.wait_for_the_worker()
        self.assertLess(len(self.pasted), 4)
        self.assertEqual(self.pasted, list('ABC')[:len(self.pasted)])

    def test_a_paste_that_hangs_holds_nothing_up_and_nothing_is_touched_later(self):
        """The one before stands still."""
        self.something_runs()
        self.typist.submit(self.sim.typewrite, 'SECOND')
        self.assertLess(self.end(0.2), RETURNS_WITHIN_S / 2)
        with mock.patch.object(self.clipboard, 'lend') as lend, mock.patch.object(self.clipboard, 'put') as put:
            self.wait_for_the_worker()
        self.assertEqual((self.keys(), self.windows.text()), ([], 'OLD'))
        lend.assert_not_called()
        put.assert_not_called()

    def taken_but_not_at_the_clipboard(self, submit=None):
        """The worker has taken the dictation from the queue and waits for the user to let go of a key."""
        taken, let_go = threading.Event(), threading.Event()

        def modifiers():
            taken.set()
            return let_go.wait(LONG)
        patch = mock.patch.object(input_simulation, 'wait_for_modifiers_released', modifiers)
        patch.start()
        self.addCleanup(patch.stop)
        self.addCleanup(let_go.set)
        (submit or (lambda: self.typist.submit(self.sim.typewrite, 'TAKEN')))()
        self.assertTrue(taken.wait(RETURNS_WITHIN_S))
        return let_go

    def test_one_that_was_just_taken_from_the_queue_is_pasted_too(self):
        """#511: it neither waited nor had the clipboard, so nobody waited for it, and the program ended."""
        self.taken_and_pasted(None)

    def test_a_session_that_was_just_taken_from_the_queue_is_pasted_too(self):
        self.taken_and_pasted(lambda: self.typist.submit(self.host._deliver_session, str(WORD), 'TAKEN', 2, 'id'))

    def taken_and_pasted(self, submit):
        let_go = self.taken_but_not_at_the_clipboard(submit)
        timer = threading.Timer(0.2, let_go.set)
        timer.start()
        self.addCleanup(timer.join)
        self.end(LONG)
        self.assertEqual((self.pasted, self.windows.text(), self.errors), (['TAKEN'], 'OLD', []))

    def test_one_that_was_just_taken_has_the_same_limit(self):
        let_go = self.taken_but_not_at_the_clipboard()
        self.assertLess(self.end(0.2), RETURNS_WITHIN_S / 2)
        with mock.patch.object(self.clipboard, 'lend') as lend, mock.patch.object(self.clipboard, 'put') as put:
            let_go.set()
            self.wait_for_the_worker()
        self.assertEqual((self.keys(), self.windows.text()), ([], 'OLD'))
        lend.assert_not_called()
        put.assert_not_called()
        with mock.patch.object(main.error_log, 'report') as report:
            main._report_paste(*self.errors)
            report.assert_not_called()      # nobody is left to be told
            main._report_paste(PasteNotSent('x'))
            report.assert_called_once()

    def test_a_limit_is_never_put_off(self):
        """SIGTERM ends the typing twice, in _end_paste() and in the clean-up: the second time gave it new seconds."""
        let_go = self.taken_but_not_at_the_clipboard()
        self.end(0.1)
        timer = threading.Timer(0.2, let_go.set)
        timer.start()
        self.addCleanup(timer.join)
        self.assertLess(self.end(LONG), LONG / 2)
        self.wait_for_the_worker()
        self.assertEqual((self.keys(), self.pasted, self.windows.text()), ([], [], 'OLD'))

    def test_a_paste_that_has_the_clipboard_is_left_to_the_clean_up(self):
        """It has the time of a paste there (WINDOWS_LEAVE_S), which on Linux is none (#285)."""
        at_the_key, go_on = threading.Event(), threading.Event()
        self.addCleanup(go_on.set)
        self.on_v = lambda: at_the_key.set() or go_on.wait(LONG)
        self.typist.submit(self.sim.typewrite, 'UNDER WAY')
        self.assertTrue(at_the_key.wait(RETURNS_WITHIN_S))
        began = time.monotonic()
        main._end_typing(self.host, LONG)
        self.assertLess(time.monotonic() - began, LONG / 2)
        self.assertIsNone(self.sim.route.over_at, 'and it has no limit')

    def test_the_owner_of_the_clipboard_hangs(self):
        """The one that waited has its turn, and Windows waits for another program. At the limit it is given up,
        and the end does not wait for WINDOWS_LEAVE_S on top. The limit comes when Windows waits, however slow
        this computer is (#511). That time ends the wait too: test_a_paste_that_hangs_holds_nothing_up..."""
        asked, release = threading.Event(), threading.Event()

        def hangs(seconds=None):
            asked.set()
            return release.wait(seconds)
        self.windows.hang = types.SimpleNamespace(wait=hangs, set=release.set)
        self.addCleanup(release.set)
        self.something_runs()
        self.typist.submit(self.sim.typewrite, 'SECOND')
        route = self.sim.route

        def the_limit(done, seconds):
            self.go_on.set()        # (it still waited when the end began)
            self.assertTrue(asked.wait(RETURNS_WITHIN_S), 'control: it is at the clipboard')
            self.assertFalse(done())
            route.over_at = time.monotonic()
        with mock.patch.object(input_simulation, 'WINDOWS_LEAVE_S', LONG), \
                mock.patch.object(win_clipboard, 'LEND_S', LONG), \
                mock.patch.object(route, 'wait_at_the_end', the_limit):
            self.assertLess(self.end(LONG), LONG / 2)
            self.assertTrue(asked.is_set())
            self.wait_for_the_worker()
        self.assertEqual(self.keys(), [])

    def test_no_key_after_the_limit(self):
        """The text is on the clipboard already when the time is over, before Ctrl and between Ctrl and V."""
        for name, method in (('before Ctrl', '_before_the_chord'), ('before V', '_right_before_v')):
            with self.subTest(name):
                self.sim.keyboard.press.reset_mock()
                self.sim.keyboard.release.reset_mock()
                self.on_v = lambda: None
                real, deadline = getattr(self.sim._route, method), time.monotonic() + 1

                def late(*args, real=real, deadline=deadline):
                    real(*args)
                    while time.monotonic() < deadline:
                        time.sleep(0.01)
                with mock.patch.object(self.sim._route, method, late), \
                        mock.patch.object(input_simulation, 'paste_key_hold_s', lambda: 0.01):
                    self.sim.until(deadline, self.sim.typewrite, 'SECOND')
                pressed = [call.args[0] for call in self.sim.keyboard.press.call_args_list]
                self.assertNotIn('v', pressed)
                self.assertEqual(len(pressed), self.sim.keyboard.release.call_count, 'no key stays down')
                self.assertEqual(len(pressed), int(name == 'before V'))
                self.assertEqual(self.windows.text(), 'SECOND', 'as after any paste that broke off')

    def test_the_next_paste_has_no_limit(self):
        self.sim.until(time.monotonic() - 1, self.sim.typewrite, 'LATE')
        self.assertEqual((self.pasted, self.windows.text()), ([], 'OLD'))
        self.sim.typewrite('NEW')
        self.assertEqual(self.pasted[:1], ['NEW'])

    def test_typed_text_stops_at_the_limit(self):
        self.sim.input_method = 'pynput'
        with mock.patch.object(input_simulation.ConfigManager, 'get_config_value', lambda *keys: 0.01):
            self.sim.until(time.monotonic() + 0.1, self.sim.typewrite, 'x' * 2000)
        self.assertLess(self.sim.keyboard.press.call_count, 2000)
        self.assertEqual(self.sim.keyboard.press.call_count, self.sim.keyboard.release.call_count)
        self.assertEqual(self.windows.text(), 'OLD', 'the clipboard is not touched')

    def test_the_whole_end_is_no_longer_than_before(self):
        """What the waiting has used is taken off the wait for the paste under way (WINDOWS_LEAVE_S)."""
        self.something_runs()
        self.typist.submit(self.sim.typewrite, 'SECOND')
        main._end_typing(self.host, 0.3)
        limits = []
        with mock.patch.object(self.clipboard, 'wait_until', lambda done, seconds=None: limits.append(seconds)):
            self.sim._route.leave()
        self.assertLessEqual(limits[0], input_simulation.WINDOWS_LEAVE_S - 0.3)

    def test_the_gui_thread_answers_windows_meanwhile(self):
        self.something_runs()
        self.typist.submit(self.sim.typewrite, 'SECOND')
        waits, real = [], self.windows.wait

        def wait(done, seconds):
            waits.append(threading.current_thread())
            return real(done, seconds)
        with mock.patch.object(self.windows, 'wait', wait):
            main._end_typing(self.host, 0.1)
        self.assertIn(threading.main_thread(), waits)


class TheQueue(unittest.TestCase):
    """keep_only() against the thread that is just taking a job: it has the job, or keep_only() looks at it."""

    def test_nobody_looks_between_the_taking_and_the_look_at_the_rest(self):
        taking, go_on, ran = threading.Event(), threading.Event(), []

        class Jobs(collections.deque):
            def popleft(self):
                taking.set()
                go_on.wait(RETURNS_WITHIN_S)
                return super().popleft()
        worker = OrderedWorker()
        worker._jobs = Jobs()
        self.addCleanup(worker.close)
        self.addCleanup(go_on.set)
        worker.submit(ran.append, 'taken')
        self.assertTrue(taking.wait(RETURNS_WITHIN_S))
        answers = []
        end = threading.Thread(target=lambda: answers.append(worker.keep_only(lambda work, args: True, print)))
        end.start()
        end.join(0.2)
        self.assertTrue(end.is_alive(), 'it waits until the job is taken')
        go_on.set()
        end.join(RETURNS_WITHIN_S)
        self.assertTrue(worker.drain(RETURNS_WITHIN_S))
        self.assertEqual((ran, answers), (['taken'], [0]))

    def test_no_job_is_taken_while_it_looks(self):
        running, go_on, ran = threading.Event(), threading.Event(), []
        worker = OrderedWorker()
        self.addCleanup(worker.close)

        def first():
            running.set()
            go_on.wait(RETURNS_WITHIN_S)
            ran.append('first')

        def wanted(work, args):
            go_on.set()                 # the thread is free now, and would take the next one
            time.sleep(0.1)
            seen.append(list(ran))
            return args == ('dictation',)
        seen = []
        worker.submit(first)
        self.assertTrue(running.wait(RETURNS_WITHIN_S))
        for text in ('correction', 'dictation'):
            worker.submit(ran.append, text)
        kept = worker.keep_only(wanted, lambda work, text: work(f'{text}, with the limit'))
        worker.submit(ran.append, 'too late')
        self.assertTrue(worker.drain(RETURNS_WITHIN_S))
        self.assertEqual((kept, ran), (1, ['first', 'dictation, with the limit']))
        self.assertEqual(seen, [['first']] * 2)


class OtherRoutes(unittest.TestCase):
    def setUp(self):
        for name, value in (('blocked_reason', lambda: None), ('active_window_id', lambda: '7'),
                            ('number_was_given_away', lambda window: False)):
            patch = mock.patch.object(input_simulation, name, value)
            patch.start()
            self.addCleanup(patch.stop)

    def test_x11_sends_no_key_after_the_limit(self):
        route = X11Route()
        with mock.patch.object(input_simulation, '_press_with_xdotool', return_value=True) as press:
            route.press_paste(mock.MagicMock(), 'TEXT', '7', 'ctrl+v', 0, None, None)
            press.assert_called_once()      # the control
            press.reset_mock()
            route.over_at = time.monotonic() - 1
            with self.assertRaises(TimeIsOver):
                route.press_paste(mock.MagicMock(), 'TEXT', '7', 'ctrl+v', 0, None, None)
            press.assert_not_called()

    def test_wayland_sends_no_key_after_the_limit(self):
        route, keys = WaylandRoute.__new__(WaylandRoute), []
        route._last, route._xwayland = (), None

        def press(chord, before):
            before()
            keys.append(chord)
            return True
        route._press = press
        route.press_paste(mock.MagicMock(), 'TEXT', None, 'shift+Insert', 0, None, None)
        self.assertEqual(keys, ['shift+Insert'], 'the control')
        route.over_at = time.monotonic() - 1
        with self.assertRaises(TimeIsOver):
            route.press_paste(mock.MagicMock(), 'TEXT', None, 'shift+Insert', 0, None, None)
        self.assertEqual(len(keys), 1)
        self.assertTrue(issubclass(TimeIsOver, PasteNotSent), 'or _press_by_portal() would swallow it')

    def test_wayland_waits_until_the_text_is_read(self):
        """What the compositor holds for us ends with this program."""
        route = WaylandRoute.__new__(WaylandRoute)
        loan = mock.Mock(key_at=time.monotonic(), over=False)
        loan.ours.return_value, loan.was_read.return_value = True, False
        route._last = (loan,)
        self.assertTrue(route.not_read_yet())
        loan.was_read.return_value = True
        self.assertFalse(route.not_read_yet())
        self.assertFalse(X11Route().not_read_yet(), 'a tool that stays has it')


class TheLimits(unittest.TestCase):
    def test_how_long(self):
        self.assertEqual(main.WAITING_PASTE_S, 2)
        # nobody promises any time at the end of a session, and SIGTERM has a limit for everything
        self.assertEqual(main.WAITING_PASTE_OUTSIDE_S, 1)
        self.assertLess(main.WAITING_PASTE_OUTSIDE_S + main.DICTATION_EXIT_WAIT_S + main.LATE_EXIT_WAIT_S,
                        sigterm.LIMIT_S - 1)

    def test_which_way_has_which(self):
        for call, *seconds in ((main.WhisperWriterApp.begin_cleanup, main.WAITING_PASTE_S),
                               (main._end_paste, main.WAITING_PASTE_OUTSIDE_S,
                                main.CORRECTION_EXIT_WAIT_OUTSIDE_S)):
            host = mock.MagicMock()
            with mock.patch.object(main, '_end_typing') as end, mock.patch.object(main, '_save_open_text'), \
                    mock.patch.object(main, '_end_late_transcription'), \
                    mock.patch.object(main, '_recognitions_are_cut_off'), \
                    mock.patch.object(main, '_end_recording'), mock.patch.object(main, 'error_log'):
                call(host)
            end.assert_called_once_with(host, *seconds)


if __name__ == '__main__':
    unittest.main()
