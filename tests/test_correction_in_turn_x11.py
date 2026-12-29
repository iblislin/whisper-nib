# Copyright 2026 Iblis Lin <iblis@apache.org>
# SPDX-License-Identifier: Apache-2.0
"""
X11, `input_method: clipboard`: a correction is pasted by the typing worker, as on Windows (#528). On the GUI
thread the window stood still for as long as the old text was being deleted, 8.6 ms for each character.

What the standstill gave for free has to stay true: the program does not end in the middle of a deletion, with
half of the old text gone and the new one nowhere.

The real main.paste_correction, correction_paste, OrderedWorker, InputSimulator and main's end of the typing; the
keys and the clipboard are those of test_replace_paste.Rig.

Run:  python -m unittest tests.test_correction_in_turn_x11
"""
import os
import sys
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import sandboxed  # noqa: E402,F401
import threading
import time
import types
import unittest
from unittest import mock

sys.path.insert(0, os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), 'src'))

import fake_x11_keys  # noqa: E402
from test_replace_paste import NEWEST, PASTE, Rig  # noqa: E402
from whispernib import error_log, input_simulation, main  # noqa: E402
from whispernib.input_simulation import InputSimulator, WaylandRoute, X11Route  # noqa: E402
from whispernib.typing_worker import OrderedWorker  # noqa: E402
from whispernib.ui.correction_panel import Submission  # noqa: E402

WITHIN_S = 20
LONG = WITHIN_S * 5     # a limit that no test reaches
ORIGINAL = NEWEST.rstrip()      # (the Rig's settings add no space behind a text)
BACKSPACES = fake_x11_keys.deleted(len(ORIGINAL))


@unittest.skipIf(sys.platform == 'win32', 'the X11 route')
class Case(unittest.TestCase):
    """This thread is the GUI's. The deletion stops at its third BackSpace until `go_on` is set."""

    def setUp(self):
        self.rig = Rig(self)
        self.sim = self.rig.sim
        self.sim._route = X11Route()
        self.gui_jobs, self.reported, self.threads = [], [], set()
        self.go_on, self.deleting = threading.Event(), threading.Event()
        self.rig.on_run = self.a_key
        patches = [mock.patch.object(error_log, 'report', lambda error, stage: self.reported.append(
                       (type(error).__name__, stage))),
                   mock.patch.object(input_simulation, 'window_class', lambda window: 'some-terminal'),
                   mock.patch.object(input_simulation, 'window_exists', lambda window: True)]
        for patch in patches:
            patch.start()
            self.addCleanup(patch.stop)
        self.typist = OrderedWorker('typing', on_error=main._report_paste)
        self.addCleanup(self.the_worker_ends)
        self.app = main.WhisperWriterApp.__new__(main.WhisperWriterApp)
        main.QObject.__init__(self.app)
        self.app.input_simulator, self.app.typist = self.sim, self.typist
        self.app.correction_popup = types.SimpleNamespace(submission=None)
        self.app._on_gui = self.gui_jobs.append
        self.announced = []
        self.app.announce_paste = lambda kind, message: self.announced.append(kind)
        self.sim.typewrite(ORIGINAL)
        self.rig.clock.advance(1.0)
        self.rig.events.clear()

    def the_worker_ends(self):
        self.go_on.set()
        self.typist.close()
        if self.typist._thread is not None:
            self.typist._thread.join(WITHIN_S)

    def a_key(self, argv):
        if argv[-1] == 'BackSpace':
            self.threads.add(threading.current_thread().name)
        if argv[-1] == 'BackSpace' and self.rig.events[-1][1][4] == '3':
            self.deleting.set()
            self.go_on.wait(WITHIN_S)

    def correct(self, text='fixed text', original=ORIGINAL):
        """Shift+Enter over the newest entry; it returns as the GUI thread would go on."""
        self.app.correction_popup.submission = Submission(True, 0, original)
        try:
            self.app.paste_correction(text, '111')
        finally:
            self.app.correction_popup.submission = None         # as the popup does

    def half_way(self):
        self.correct()
        self.assertTrue(self.deleting.wait(WITHIN_S))

    def keys(self):
        return [event[1] for event in self.rig.events if event[0] == 'run']

    def end(self, seconds=0.0, **more):
        main._end_typing(types.SimpleNamespace(typist=self.typist, input_simulator=self.sim), seconds, **more)


class TheWindowGoesOn(Case):
    def test_the_call_returns_while_the_old_text_is_being_deleted(self):
        caller = threading.Thread(target=self.half_way)
        with mock.patch.object(threading, 'main_thread', return_value=caller):      # (it plays the GUI thread)
            caller.start()
            caller.join(WITHIN_S / 2)
            back = not caller.is_alive()
            self.go_on.set()
            caller.join(WITHIN_S)
        self.assertTrue(back, 'the GUI thread waited for the deletion')
        self.assertTrue(self.typist.drain(WITHIN_S))
        self.assertEqual(self.keys(), [BACKSPACES, PASTE])
        self.assertEqual(self.threads, {'typing'})

    def test_what_it_says_comes_on_the_gui_thread(self):
        self.go_on.set()
        self.correct()
        self.assertTrue(self.typist.drain(WITHIN_S))
        self.assertEqual(self.announced, [])
        for job in self.gui_jobs:
            job()
        self.assertEqual(self.announced, ['replaced'])

    def test_a_dictation_that_ends_meanwhile_comes_behind_it(self):
        self.half_way()
        self.typist.submit(self.sim.typewrite, 'a new dictation', target='111')
        self.go_on.set()
        self.assertTrue(self.typist.drain(WITHIN_S))
        self.assertEqual(self.keys(), [BACKSPACES, PASTE, PASTE])
        copied = [event[1] for event in self.rig.events if event[0] == 'copy' and event[1] != 'OLD']
        self.assertEqual(copied, ['fixed text', 'a new dictation'])

    def test_one_behind_a_dictation_replaces_nothing_of_that(self):
        """The dictation is the last paste when its turn comes, and the correction is of an older one."""
        self.typist.submit(self.sim.typewrite, 'a new dictation', target='111')
        self.go_on.set()
        self.correct()
        self.assertTrue(self.typist.drain(WITHIN_S))
        self.assertEqual(self.keys(), [PASTE, PASTE], 'nothing is deleted')


class TheProgramEnds(Case):
    def after(self, seconds):
        timer = threading.Timer(seconds, self.go_on.set)
        timer.start()
        self.addCleanup(timer.join)

    def test_in_the_middle_of_a_deletion_the_end_waits_for_the_new_text(self):
        self.half_way()
        self.after(0.5)
        self.end()
        self.sim.cleanup()
        self.assertEqual(self.keys(), [BACKSPACES, PASTE])

    def test_one_that_waits_behind_a_dictation_is_not_dropped(self):
        entered = threading.Event()
        self.typist.submit(lambda: (entered.set(), self.go_on.wait(WITHIN_S)))
        self.assertTrue(entered.wait(WITHIN_S))
        self.correct()
        self.after(0.3)
        self.end(LONG)
        self.assertEqual(self.keys(), [BACKSPACES, PASTE])

    def test_one_that_waited_and_is_deleting_when_the_time_is_over_is_waited_for_too(self):
        free = threading.Event()
        self.typist.submit(lambda: free.wait(WITHIN_S))
        self.correct()
        ending = threading.Thread(target=self.end, args=(1.0,))
        ending.start()
        free.set()
        self.assertTrue(self.deleting.wait(WITHIN_S))
        ending.join(1.5)
        self.assertTrue(ending.is_alive(), 'the time for the dictations is over, the deletion is not')
        self.go_on.set()
        ending.join(WITHIN_S)
        self.assertEqual(self.keys(), [BACKSPACES, PASTE])

    def test_the_time_that_is_over_stops_nothing_half_way(self):
        """A dictation that waits gets no key after its time; here half of the old text would be gone."""
        self.half_way()
        self.sim.route.over_at = time.monotonic() - 1
        self.go_on.set()
        self.assertTrue(self.typist.drain(WITHIN_S))
        self.assertEqual(self.keys(), [BACKSPACES, PASTE])
        self.assertEqual(self.reported, [])

    def test_its_limit(self):
        self.half_way()
        with mock.patch.object(main, 'CORRECTION_EXIT_WAIT_S', 0.3):
            began = time.monotonic()
            self.end()
        self.assertLess(time.monotonic() - began, WITHIN_S / 2)

    def test_from_outside_it_fits_into_the_limit_of_a_sigterm(self):
        from whispernib import sigterm
        self.assertLess(main.CORRECTION_EXIT_WAIT_OUTSIDE_S + main.WAITING_PASTE_OUTSIDE_S,
                        sigterm.LIMIT_S * sigterm.SAY_AT)
        # 200 characters, the most that is usual, at the pace of the deletion
        self.assertGreater(main.CORRECTION_EXIT_WAIT_OUTSIDE_S, 200 * 0.0086)

    def test_without_a_correction_there_is_no_wait(self):
        entered = threading.Event()
        self.typist.submit(lambda: (entered.set(), self.go_on.wait(WITHIN_S)))
        self.assertTrue(entered.wait(WITHIN_S))
        began = time.monotonic()
        self.end()
        self.assertLess(time.monotonic() - began, WITHIN_S / 4)


class WhoPastesWhere(unittest.TestCase):
    def test_where_a_correction_would_hold_the_window_up(self):
        for route, method, worker in ((X11Route, 'clipboard', True), (X11Route, 'pynput', False),
                                      (WaylandRoute, 'clipboard', False)):
            with self.subTest(route=route.__name__, method=method):
                sim = InputSimulator.__new__(InputSimulator)
                sim.input_method = method
                sim._route = route.__new__(route)
                with mock.patch.object(input_simulation.sys, 'platform', 'linux'):
                    self.assertIs(sim.corrects_on_the_worker(), worker)
                    self.assertIs(sim.waits_for_the_clipboard(), False, 'the exact replacement is for Windows')


if __name__ == '__main__':
    unittest.main()
