# Copyright 2026 Iblis Lin <iblis@apache.org>
# SPDX-License-Identifier: Apache-2.0
"""
A whole Windows paste (input_simulation.WindowsRoute) against a fake Windows with other programs on it
(fake_windows_clipboard.py).

#256: a program that reads the clipboard late gets the dictated text and never the user's old one; one
that finds the clipboard open is not sent the key; a text nobody reads stays and is reported.

#197: the paste never waits for the clipboard without a limit. EmptyClipboard and GetClipboardData
send messages to the clipboard's owner and wait for them: when the owner is this program's own GUI
thread and that thread is waiting for something else, the call never returns. In the reported hang the
typing worker sat in the restore. So a paste whose text cannot be set fails, and a restore that gets no
answer leaves the pasted text.

Run:  QT_QPA_PLATFORM=offscreen ~/venv/whisper-nib-314/bin/python -m unittest tests.test_windows_clipboard_bounded
"""
import os
import sys
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import sandboxed  # noqa: E402,F401
import threading
import time
import unittest
from unittest import mock

sys.path.insert(0, os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), 'src'))

from fake_windows_clipboard import MANAGER, RDPCLIP, SERVICE, WORD, FakeWindows  # noqa: E402
from whispernib import error_log, input_simulation, simulate, win_clipboard  # noqa: E402
from whispernib.input_simulation import (ClipboardBusy, InputSimulator, PasteNotRead,  # noqa: E402
                                            PasteNotSent, TargetWindowGone, WindowsRoute)
from whispernib.last_paste import LastPaste  # noqa: E402
from whispernib.typing_worker import OrderedWorker  # noqa: E402

RETURNS_WITHIN_S = 20   # a call that waits forever never gets here; a stalled one may take longer


class Case(unittest.TestCase):
    """An InputSimulator on a fake Windows. `on_v`: what the program in front does at Ctrl+V."""

    read_timeout_s = RETURNS_WITHIN_S

    def setUp(self):
        self.windows = FakeWindows()
        self.clipboard = win_clipboard.Clipboard(self.windows)
        self.addCleanup(self.windows.end, self.clipboard)
        self.threads, self.pasted, self.printed = [], [], []
        self.on_v = lambda: self.pasted.append(self.windows.paste(WORD))
        for target, name, value in (
                (input_simulation, '_windows_clipboard', self.clipboard),
                (input_simulation, 'WINDOWS_READ_TIMEOUT_S', self.read_timeout_s),
                (input_simulation, 'activate_window', lambda window: None),
                (input_simulation, 'active_window_id', lambda: str(WORD)),
                (input_simulation, 'window_class', lambda window: ''),
                (input_simulation, 'blocked_reason', lambda: None),
                (input_simulation, 'wait_for_modifiers_released', lambda: True),
                (input_simulation.ConfigManager, 'get_config_value', lambda *keys: 0),
                (input_simulation.ConfigManager, 'console_print', self.printed.append)):
            patch = mock.patch.object(target, name, value)
            patch.start()
            self.addCleanup(patch.stop)
        self.sim = InputSimulator.__new__(InputSimulator)
        self.sim.input_method, self.sim._route = 'clipboard', WindowsRoute()
        self.sim.target_window_id, self.sim.last_paste = str(WORD), LastPaste(monitor_ok=lambda: True)
        self.sim.keyboard = mock.MagicMock()
        self.sim.keyboard.press.side_effect = lambda key: self.on_v()
        self.addCleanup(self.finish)

    def finish(self):
        """Wait for the readers, and for the thread that gives the clipboard back: left behind, it sleeps
        into the next module's patched time.sleep()."""
        for thread in (*self.threads, *threading.enumerate()):
            if thread in self.threads or thread.name == 'clipboard-later':
                thread.join()

    def reads_after(self, seconds, window=WORD, **how):
        """The program in front reads the clipboard only so long after the key."""
        def later():
            time.sleep(seconds)
            self.pasted.append(self.windows.paste(window, **how))

        def on_v():
            self.threads.append(threading.Thread(target=later))
            self.threads[-1].start()
        self.on_v = on_v

    def type(self, text='NEW'):
        """typewrite() on a worker, as a dictation's; (returned, raised)."""
        box = {}

        def run():
            try:
                box['value'] = self.sim.typewrite(text)
            except BaseException as error:      # noqa: BLE001 -- handed back to the test
                box['error'] = error
        worker = threading.Thread(target=run, name='typing', daemon=True)
        worker.start()
        worker.join(RETURNS_WITHIN_S)
        self.assertFalse(worker.is_alive(), 'the paste waited without a limit')
        return box.get('value'), box.get('error')


class ThePaste(Case):
    def test_a_program_that_opened_it_without_a_window_is_found_by_opening_only(self):
        loan = self.clipboard.lend('NEW')
        self.assertTrue(loan.can_open(0))
        with mock.patch.object(self.windows, 'open_window', lambda: None):      # as GetOpenClipboardWindow
            self.windows.opened = MANAGER
            self.assertTrue(loan.free(0), 'the control: nobody is named')
            self.assertFalse(loan.can_open(0.02))
            self.windows.opened = None
            self.assertTrue(loan.can_open(1))
        self.assertIsNone(self.windows.opened, 'it is closed again')
        self.assertTrue(loan.ours())
        loan.give_back()

    def test_an_ordinary_program(self):
        result, error = self.type()
        self.assertEqual((result.pasted, error), (True, None))
        self.assertEqual((self.pasted, self.windows.text()), (['NEW'], 'OLD'))

    def test_a_program_that_reads_late_never_gets_the_old_text(self):
        self.reads_after(0.9)                       # the old text used to be back after 0.4 s
        _result, error = self.type()
        self.assertIsNone(error)
        self.assertEqual((self.pasted, self.windows.text()), (['NEW'], 'OLD'))

    def test_a_program_that_reads_twice_gets_the_text_twice(self):
        # Word asks for the text, and once more later before it pastes
        def twice():
            time.sleep(0.4)
            self.pasted.append(self.windows.paste(WORD))
            time.sleep(0.17)
            self.pasted.append(self.windows.paste(WORD))

        def on_v():
            self.threads.append(threading.Thread(target=twice))
            self.threads[-1].start()
        self.on_v = on_v
        self.assertGreaterEqual(win_clipboard.QUIET_LONG_S, 0.8)    # as in 0.4.0; seen: 0.17 s, the rest is room
        # and more room here, for a computer that stops the reader in between
        with mock.patch.multiple(win_clipboard, QUIET_LONG_S=1.5, QUIET_TIMEOUT_S=RETURNS_WITHIN_S / 2):
            self.assertIsNone(self.type()[1])
        for thread in self.threads:
            thread.join()
        self.assertEqual((self.pasted, self.windows.text()), (['NEW', 'NEW'], 'OLD'))

    def test_the_same_with_a_remote_desktop_that_reads_every_change_first(self):
        def rdpclip():
            self.threads.append(threading.Thread(target=self.windows.paste, args=(RDPCLIP,)))
            self.threads[-1].start()
        self.windows.on_change = rdpclip
        self.reads_after(0.9)
        self.assertIsNone(self.type()[1])
        self.assertEqual((self.pasted, self.windows.text()), (['NEW'], 'OLD'))

    def test_the_clipboard_service_of_windows_does_not_take_the_paste(self):
        # it has the clipboard open 200 ms after every change, when the key used to come
        def service():
            def look():
                time.sleep(0.2)
                self.windows.paste(SERVICE, open_for=0.02)
            self.threads.append(threading.Thread(target=look))
            self.threads[-1].start()
        self.windows.on_change = service
        with mock.patch.object(input_simulation, 'WINDOWS_SETTLE_DELAY', 0.2):
            self.assertIsNone(self.type()[1])
        self.assertEqual(self.pasted, ['NEW'])

    def test_nor_when_it_comes_for_what_was_copied_before(self):
        # seen on Windows in 3 of 300: the user's copy 100 ms before ours, its 200 ms over at our V
        self.sim._route.recording_started()
        self.clipboard.watch().wait(RETURNS_WITHIN_S)
        self.windows.copy('newer')
        copied, downs = time.monotonic(), []
        time.sleep(0.05)            # and 0.05 s for the window: V, 0.1 s after ours, would come at 0.2 s

        def on_v():
            downs.append(time.monotonic() - copied)
            self.pasted.append(self.windows.paste(WORD))
        self.on_v = on_v
        with mock.patch.object(input_simulation, 'WINDOWS_SETTLE_DELAY', 0.1):
            self.assertIsNone(self.type()[1])
        self.assertEqual(self.pasted, ['NEW'])
        self.assertGreaterEqual(downs[0], win_clipboard.SERVICE_S[1])

    def test_the_key_waits_for_a_clipboard_that_is_open(self):
        def holder():
            def hold():
                self.windows.paste(MANAGER, open_for=0.5)
            self.windows.on_change = None
            self.threads.append(threading.Thread(target=hold))
            self.threads[-1].start()
        self.windows.on_change = holder
        self.assertIsNone(self.type()[1])
        self.assertEqual(self.pasted, ['NEW'])

    def test_what_the_user_copies_right_before_the_key_is_neither_pasted_nor_lost(self):
        real, copies = win_clipboard.Loan.pause_before_key, ['newer']

        def copied(loan, hold):
            if copies:
                self.windows.copy(copies.pop())
            real(loan, hold)
        with mock.patch.object(win_clipboard.Loan, 'pause_before_key', copied):
            _result, error = self.type()
        self.assertIsNone(error)
        self.assertEqual((self.pasted, self.windows.text()), (['NEW'], 'newer'))


class SeveralReadings(Case):

    def reads(self, *steps):
        """After the key each (seconds, window, named) reads the clipboard, one behind the other."""
        def run():
            for seconds, window, named in steps:
                time.sleep(seconds)
                text = self.windows.paste(window, named=named, open_for=0.1)
                if window == WORD:
                    self.pasted.append(text)

        def on_v():
            self.threads.append(threading.Thread(target=run))
            self.threads[-1].start()
        self.on_v = on_v


class WithAnotherProgramThatReads(SeveralReadings):
    """A clipboard manager, a translator: it asks for the text after the key, and Windows then tells us of
    no other reader. The target is slow."""

    read_timeout_s = 2.0

    def test_before_the_target(self):
        for named in (True, False):
            with self.subTest(named=named):
                self.pasted.clear()
                self.reads((0.05, MANAGER, named), (1.0, WORD, True))
                self.assertIsNone(self.type()[1])
                self.assertEqual(self.windows.text(), 'NEW', 'the paste is over, the old text not back')
                self.finish()
                self.assertEqual((self.pasted, self.windows.text()), (['NEW'], 'OLD'))

    def test_after_the_target(self):
        self.reads((0.05, WORD, True), (0.1, MANAGER, True))
        self.assertIsNone(self.type()[1])
        self.assertEqual((self.pasted, self.windows.text()), (['NEW'], 'OLD'))

    def test_when_the_target_never_reads(self):
        # nobody can know: the old text comes back at the limit, and nothing is reported
        self.reads((0.05, MANAGER, True))
        self.assertIsNone(self.type()[1])
        self.finish()
        self.assertEqual(self.windows.text(), 'OLD')

    def test_the_next_dictation_does_not_wait_and_loses_nothing(self):
        self.reads((0.05, MANAGER, True))
        self.type('first')
        said = [line for line in self.printed if 'paste before' in line]
        self.assertEqual(said, [], 'control: nothing waited when the first went out')
        self.reads((0.05, WORD, True))
        self.type('second')
        self.type('third')          # the second was read at once: nothing waits for it
        said = [line for line in self.printed if 'paste before' in line]
        self.assertEqual(len(said), 1)
        self.assertNotIn('second', said[0])
        self.assertEqual(self.pasted.pop(), 'third')
        self.finish()
        self.assertEqual((self.pasted, self.windows.text()), (['second'], 'OLD'))


class AProgramBuiltOnChromium(SeveralReadings):
    """It reads once at Ctrl+V, and again when the page really pastes, which a page that is held up does
    much later. It never says who it is."""

    read_timeout_s = input_simulation.WINDOWS_READ_TIMEOUT_S

    def test_a_page_that_is_held_up(self):
        for seconds in (0.0, 1.0, 2.5):
            with self.subTest(seconds=seconds):
                self.pasted.clear()
                self.reads((0.01, WORD, False), (seconds, WORD, False))
                self.assertIsNone(self.type()[1])
                self.finish()
                self.assertEqual((self.pasted, self.windows.text()), (['NEW', 'NEW'], 'OLD'))

    def test_that_it_asks_where_the_text_came_from_proves_nothing(self):
        # #387: with its name, a moment after the reading without one, long before the page pastes
        self.reads((0.01, WORD, False), (0.03, WORD, True), (1.5, WORD, False))
        self.assertIsNone(self.type()[1])
        self.finish()
        self.assertEqual((self.pasted, self.windows.text()), (['NEW'] * 3, 'OLD'))


class HeldChord(Case):
    """`on_ctrl`: what happens while Ctrl is held; `keys`: what was sent."""

    def setUp(self):
        super().setUp()
        patch = mock.patch.object(input_simulation, 'paste_key_hold_s', lambda: 0.05)
        patch.start()
        self.addCleanup(patch.stop)
        self.keys = []
        self.sim.keyboard.press.side_effect = self.press
        self.sim.keyboard.release.side_effect = lambda key: self.keys.append(('up', key))

    def press(self, key):
        self.keys.append(('down', key))
        if key == 'v':
            self.on_v()
        else:
            self.on_ctrl()


class WhileCtrlIsHeld(HeldChord):
    """The chord holds Ctrl before V (#184), long enough for another program to get in between."""

    def test_v_waits_for_a_program_that_opens_the_clipboard(self):
        def on_ctrl():
            self.windows.opened = MANAGER

            def close():
                time.sleep(0.3)
                self.windows.opened = None
            self.threads.append(threading.Thread(target=close))
            self.threads[-1].start()
        self.on_ctrl = on_ctrl
        with mock.patch.object(input_simulation, 'WINDOWS_FREE_AT_KEY_S', RETURNS_WITHIN_S):
            self.assertIsNone(self.type()[1])
        self.assertEqual((self.pasted, self.windows.text()), (['NEW'], 'OLD'))

    def test_what_the_user_copies_then_is_neither_pasted_nor_lost(self):
        self.on_ctrl = lambda: self.windows.copy('newer')
        self.assertIsNone(self.type()[1])
        self.assertEqual((self.pasted, self.windows.text()), (['NEW'], 'newer'))

    def test_no_v_when_it_stays_open_and_ctrl_comes_up(self):
        def on_ctrl():
            self.windows.opened = MANAGER
        self.on_ctrl = on_ctrl
        self.addCleanup(setattr, self.windows, 'opened', None)
        with mock.patch.object(win_clipboard, 'OPEN_S', 0.05):
            _result, error = self.type()
        self.assertIsInstance(error, ClipboardBusy)
        ctrl = input_simulation.Key.ctrl
        self.assertEqual(self.keys, [('down', ctrl), ('up', ctrl)])


class Busy:
    """In place of `windows.hang`: the next EmptyClipboard waits `seconds` for an owner whose thread is busy,
    and `meanwhile()` happens. Once."""

    def __init__(self, seconds, meanwhile=lambda: None):
        self.seconds, self.todo = seconds, [meanwhile]

    def wait(self, _most):
        while self.todo:
            self.todo.pop()()
            time.sleep(self.seconds)

    def set(self):
        self.todo.clear()


class TheWindowAfterALongWait(HeldChord):
    """The target is brought to the front, then the clipboard is taken, and the owner lets us wait for it. Who
    has gone to another window meanwhile must not get the text there."""

    long_s = 0.4

    def setUp(self):
        super().setUp()
        self.front, self.obeys, self.closed, self.looks = str(WORD), True, False, 0
        self.on_ctrl = lambda: None
        for target, name, value in (
                (win_clipboard, 'ANSWER_S', RETURNS_WITHIN_S), (input_simulation, 'active_window_id', self.look),
                (input_simulation, 'activate_window', self.activate),
                (input_simulation, 'window_exists', lambda window: not self.closed)):
            patch = mock.patch.object(target, name, value)
            patch.start()
            self.addCleanup(patch.stop)
        self.on_v = lambda: self.pasted.append((self.front, self.windows.paste(int(self.front or WORD))))
        self.sim.last_paste.arm('the one before', str(WORD))

    def look(self):
        self.looks += 1
        return self.front

    def activate(self, window):
        self.keys.append('activate')
        if self.obeys or len(self.keys) == 1:       # (Windows may refuse it, but not at the start here)
            self.front = window

    def goes_away(self):
        self.front = str(MANAGER)

    def not_pasted(self, error, kind, keys=('activate', 'activate')):
        self.assertIsInstance(error, kind)
        self.assertNotIn('NEW', str(error))
        self.assertEqual((self.keys, self.pasted), (list(keys), []))
        self.assertFalse(self.sim.last_paste.armed)
        self.assertEqual((self.windows.text(), self.windows.left_behind()), ('NEW', set()))

    def test_it_is_brought_to_the_front_again(self):
        self.windows.hang = Busy(self.long_s, self.goes_away)
        self.assertIsNone(self.type()[1])
        self.assertEqual(self.pasted, [(str(WORD), 'NEW')])
        self.assertEqual(self.keys.count('activate'), 2)
        self.assertEqual(self.windows.text(), 'OLD')

    def test_no_key_when_windows_refuses(self):
        self.obeys, self.windows.hang = False, Busy(self.long_s, self.goes_away)
        error = self.type()[1]
        self.not_pasted(error, PasteNotSent)
        self.assertEqual(error_log.classify(error, 'paste'), ('paste', 'another-window'))
        # and the text stays for good: the next paste brings IT back, not what was there before it
        self.obeys = True
        self.assertIsNone(self.type('next')[1])
        self.assertEqual(self.windows.text(), 'NEW')

    def test_nor_a_backspace(self):
        self.obeys, self.windows.hang = False, Busy(self.long_s, self.goes_away)
        raised = []

        def run():
            try:
                self.sim.typewrite('NEW', input_simulation.ReplaceRequest(3, lambda: None))
            except PasteNotSent as error:
                raised.append(error)
        worker = threading.Thread(target=run)
        worker.start()
        worker.join()
        self.not_pasted(raised[0], PasteNotSent)

    def test_no_key_when_windows_names_no_window(self):
        def nothing():
            self.front = None
        self.obeys, self.windows.hang = False, Busy(self.long_s, nothing)
        self.not_pasted(self.type()[1], PasteNotSent)

    def test_nor_when_the_target_is_closed(self):
        def closed():
            self.closed = True
            self.goes_away()
        self.windows.hang = Busy(self.long_s, closed)
        self.not_pasted(self.type()[1], TargetWindowGone, keys=['activate'])

    def test_when_the_text_cannot_be_put_there_either_everybody_is_offered_it(self):
        def goes_away():
            self.goes_away()
            self.windows.on_change = lambda: setattr(self.windows, 'opened', MANAGER)
        self.obeys, self.windows.hang = False, Busy(self.long_s, goes_away)
        with mock.patch.object(win_clipboard, 'OPEN_S', 0.05):
            self.assertIsInstance(self.type()[1], PasteNotSent)
        self.windows.on_change = self.windows.opened = None
        self.assertEqual(self.windows.paste(MANAGER), 'NEW')

    def test_the_dev_switch_shows_it_once(self):
        simulate.arm('another-window')
        self.addCleanup(simulate.disarm)
        self.not_pasted(self.type()[1], PasteNotSent, keys=['activate'])
        self.assertIsNone(self.type('next')[1])
        self.assertEqual(self.pasted, [(str(WORD), 'next')])

    def test_nothing_happens_when_it_is_still_in_front(self):
        self.windows.hang = Busy(self.long_s)
        self.assertIsNone(self.type()[1])
        self.assertEqual((self.pasted, self.keys.count('activate')), ([(str(WORD), 'NEW')], 1))

    def test_nor_when_nobody_knows_the_target(self):
        self.sim.target_window_id = self.front = None
        self.windows.hang = Busy(self.long_s, self.goes_away)
        self.assertIsNone(self.type()[1])
        self.assertEqual(self.pasted, [(str(MANAGER), 'NEW')])

    def test_it_is_brought_back_without_a_wait_too(self):
        # #353: before, somebody looked only after a long wait
        self.windows.hang = Busy(0, self.goes_away)
        self.assertIsNone(self.type()[1])
        self.assertEqual((self.pasted, self.keys.count('activate')), ([(str(WORD), 'NEW')], 2))

    def test_so_it_is_looked_at_when_the_text_is_lent_once_more_before_the_key(self):
        # as when the exact replacement waited, gave up, and leaves the paste to the ordinary way (#85)
        route = self.sim._route
        self.obeys, self.windows.hang = False, Busy(self.long_s)
        route.prepare()
        for text in ('EXACT', 'NEW'):
            route.read_selections()
            route.set_selections(text)
        self.goes_away()
        self.keys.append('activate')
        with self.assertRaises(PasteNotSent):
            route.press_paste(self.sim, 'NEW', str(WORD), 'ctrl+v', 0, None, None)
        route.paste_over()
        self.assertEqual((self.keys, self.windows.text()), (['activate', 'activate'], 'NEW'))

    # -- with Ctrl down ----------------------------------------------------------------------------

    CTRL = [('down', input_simulation.Key.ctrl), ('up', input_simulation.Key.ctrl)]
    CHORD = [CTRL[0], ('down', 'v'), ('up', 'v'), CTRL[1]]

    def copies_with_ctrl_down(self, *meanwhile):
        """Each time Ctrl is down somebody copies, and the text is lent again with a long wait."""
        meanwhile = list(meanwhile)

        def on_ctrl():
            if meanwhile:
                self.windows.copy('newer')
                self.windows.hang = Busy(self.long_s, meanwhile.pop(0))
        self.on_ctrl = on_ctrl

    def test_ctrl_comes_up_before_the_window_is_brought_back(self):
        self.copies_with_ctrl_down(self.goes_away)
        self.assertIsNone(self.type()[1])
        self.assertEqual(self.keys, ['activate', *self.CTRL, 'activate', *self.CHORD])
        self.assertEqual((self.pasted, self.windows.text()), ([(str(WORD), 'NEW')], 'newer'))

    def test_and_stays_up_when_windows_refuses(self):
        self.obeys = False
        self.copies_with_ctrl_down(self.goes_away)
        self.not_pasted(self.type()[1], PasteNotSent, ['activate', *self.CTRL, 'activate'])

    def test_it_is_brought_back_only_once(self):
        self.copies_with_ctrl_down(self.goes_away, self.goes_away)
        self.not_pasted(self.type()[1], PasteNotSent, ['activate', *self.CTRL, 'activate', *self.CTRL])
        self.assertIsNone(self.type('next')[1])
        self.assertEqual(self.windows.text(), 'NEW', 'it was there for good')

    def test_v_goes_out_when_the_window_is_still_the_same(self):
        self.copies_with_ctrl_down(lambda: None)
        self.assertIsNone(self.type()[1])
        self.assertEqual(self.keys, ['activate', *self.CHORD])

    def test_no_v_over_a_selection_in_another_window(self):
        self.copies_with_ctrl_down(self.goes_away)
        route = self.sim._route
        route.prepare()
        route.read_selections()
        route.set_selections('NEW')
        with self.assertRaises(input_simulation._NotOverTheSelection):
            route.press_over_selection(self.sim, 'NEW', str(WORD), lambda: None)
        self.assertEqual(self.keys, self.CTRL)
        route.paste_over()

    def over_the_selection(self, meanwhile):
        """The keys of a replacement in place; `meanwhile()` happens while it waits with Ctrl down for
        another program that has the clipboard open, after the guard was asked. Nobody copies."""
        route, wait = self.sim._route, self.sim._route._wait_until_free
        self.keys.clear()
        route.prepare()
        route.read_selections()
        route.set_selections('NEW')

        def waits(seconds):
            wait(seconds)
            if self.keys:
                meanwhile()
        try:
            with mock.patch.object(route, '_wait_until_free', waits):
                route.press_over_selection(self.sim, 'NEW', str(WORD), lambda: None)
        finally:
            route.paste_over()

    def test_nor_when_the_window_changes_while_it_waits_for_the_clipboard(self):
        # #389: the window was looked at again only when the text had to be lent once more
        self.over_the_selection(lambda: None)
        self.assertEqual(self.keys, self.CHORD, 'control')

        def nobody():
            self.front = None

        def clicks():
            self.sim.last_paste.moves += 1
        for meanwhile in (self.goes_away, nobody, clicks):
            with self.subTest(meanwhile.__name__):
                self.front = str(WORD)
                with self.assertRaises(input_simulation._NotOverTheSelection):
                    self.over_the_selection(meanwhile)
                self.assertEqual(self.keys, self.CTRL)

    # -- our own window as the target --------------------------------------------------------------

    def our_own(self):
        patch = mock.patch.object(win_clipboard.os, 'getpid', lambda: WORD * 10)
        patch.start()
        self.addCleanup(patch.stop)

    def test_the_worker_does_not_bring_our_own_window_back(self):
        # that needs the GUI thread, which may be waiting for this very paste to end (_TYPING_LOCK)
        self.our_own()
        self.windows.hang = Busy(self.long_s, self.goes_away)
        self.not_pasted(self.type()[1], PasteNotSent, keys=['activate'])

    def test_the_gui_thread_does(self):
        self.our_own()
        self.windows.hang = Busy(self.long_s, self.goes_away)
        self.assertTrue(self.sim.typewrite('NEW').pasted)
        self.assertEqual((self.pasted, self.keys.count('activate')), ([(str(WORD), 'NEW')], 2))

    # -- a second dictation ------------------------------------------------------------------------

    def test_a_dictation_that_begins_meanwhile_neither_overtakes_nor_redirects(self):
        typist = OrderedWorker('typing')
        self.addCleanup(typist.close)

        def second():
            self.goes_away()
            self.sim.remember_target_window()           # as on_activation() does
            typist.submit(self.sim.typewrite, 'second')
        self.windows.hang = Busy(self.long_s, second)
        typist.submit(self.sim.typewrite, 'first')
        self.assertTrue(typist.drain(RETURNS_WITHIN_S * 3))
        self.assertEqual(self.pasted, [(str(WORD), 'first'), (str(MANAGER), 'second')])


class AnOwnerWhoseThreadIsBusy(HeldChord):
    """Excel makes the RTF of a large range on its window's thread, for about 4 s. Until it is through, nobody
    can take the clipboard from it; a paste on the typing worker waits for that. The real limits."""

    def setUp(self):
        super().setUp()
        self.on_ctrl = lambda: None
        self.reported, self.go_on = [], threading.Event()
        self.addCleanup(self.go_on.set)
        patch = mock.patch.object(error_log, 'report', lambda error, stage: self.reported.append(type(error)))
        patch.start()
        self.addCleanup(patch.stop)

    def busy_until(self, go_on, entered=None):
        """The owner is busy until `go_on` is set."""
        class Owner:
            @staticmethod
            def wait(_most):
                if entered is not None:
                    entered.set()
                go_on.wait(RETURNS_WITHIN_S * 3)

            set = go_on.set
        self.windows.hang = Owner

    def test_the_paste_comes_late_and_not_never(self):
        for left in (1.0, 3.0, 5.5):
            with self.subTest(left=left):
                self.pasted.clear()
                self.windows.hang = Busy(left)
                self.assertIsNone(self.type()[1])
                self.assertEqual((self.pasted, self.windows.text()), (['NEW'], 'OLD'))
        self.assertEqual(self.reported, [])

    def test_also_when_the_next_format_is_the_slow_one(self):
        # idle when the paste comes; lend() asks for at least one more format before it looks at the time
        self.windows.copy_all({13: input_simulation.win_clipboard.encode('OLD'),
                               8: self.windows.slow(b'picture', self.go_on, busy=True)})
        timer = threading.Timer(4.2, self.go_on.set)
        timer.start()
        self.addCleanup(timer.join)
        self.assertIsNone(self.type()[1])
        self.assertEqual(self.pasted, ['NEW'])
        self.assertEqual(self.reported, [input_simulation.ClipboardNotKept], 'the content is given up, as before')

    def test_after_the_limit_it_fails_and_the_clipboard_is_put_right_when_the_owner_answers(self):
        for name, there, stays in (('all was read', {13: 'OLD'}, 'OLD'),
                                   ('something could not be kept', {13: 'OLD', 0x201: 'private'}, 'NEW')):
            with self.subTest(name):
                self.keys.clear()
                closed = threading.Event()
                self.windows.copy_all({number: win_clipboard.encode(text) for number, text in there.items()})
                self.windows.on_change = closed.set
                self.windows.hang = Busy(7.0)
                _result, error = self.type()
                self.assertIsInstance(error, ClipboardBusy)
                self.assertEqual(self.keys, [])
                self.assertTrue(closed.wait(RETURNS_WITHIN_S))
                self.clipboard._ask(lambda given_up: None)      # (the late one is over)
                self.assertEqual((self.windows.text(), self.windows.left_behind()), (stays, set()))
                self.windows.on_change = None

    def test_the_gui_thread_does_not_wait_so_long(self):
        self.busy_until(self.go_on)
        began = time.monotonic()
        with self.assertRaises(ClipboardBusy):
            self.sim.typewrite('NEW')
        self.assertLess(time.monotonic() - began, win_clipboard.LEND_S - 1)

    def test_nor_does_any_other_call(self):
        self.busy_until(self.go_on)
        box = []

        def put():
            began = time.monotonic()
            try:
                self.clipboard.put('another')
            except win_clipboard.Busy:
                box.append(time.monotonic() - began)
        worker = threading.Thread(target=put)
        worker.start()
        worker.join()
        self.assertLess(box[0], win_clipboard.LEND_S - 1)

    def test_a_take_that_begins_and_is_cancelled_meanwhile_changes_nothing(self):
        def other():
            self.sim.takes = 7
            self.sim.remember_target_window()
            self.clipboard.forget()             # (take_over() waits for the paste; this is the worst case)
        self.windows.hang = Busy(1.0, other)
        self.assertIsNone(self.type()[1])
        self.assertEqual((self.pasted, self.windows.text(), self.reported), (['NEW'], 'OLD', []))

    # -- the end of the program --------------------------------------------------------------------

    def paste_under_way(self):
        entered, box = threading.Event(), []
        self.busy_until(self.go_on, entered)
        worker = threading.Thread(target=lambda: box.append(self.type()[1]))
        worker.start()
        self.addCleanup(worker.join)
        self.addCleanup(self.go_on.set)
        self.assertTrue(entered.wait(RETURNS_WITHIN_S))
        return worker, box

    def test_the_end_of_the_program_waits_for_it_as_for_any_paste(self):
        worker, box = self.paste_under_way()
        timer = threading.Timer(0.5, self.go_on.set)
        timer.start()
        self.addCleanup(timer.join)
        with mock.patch.object(input_simulation, 'WINDOWS_LEAVE_S', RETURNS_WITHIN_S):
            self.sim._route.leave()
        self.assertEqual((self.pasted, self.windows.text(), self.windows.left_behind()), (['NEW'], 'OLD', set()))
        worker.join()
        self.assertEqual(box, [None])

    def test_an_answer_in_the_last_moment_is_not_overlooked(self):
        real, answered, go_on = self.clipboard.lend, threading.Event(), threading.Event()
        self.addCleanup(go_on.set)

        def lend(text):
            loan = real(text)
            answered.set()
            go_on.wait(RETURNS_WITHIN_S)            # the worker is not awake yet
            return loan
        self.on_v = lambda: None
        with mock.patch.object(self.clipboard, 'lend', lend), \
                mock.patch.object(input_simulation, 'WINDOWS_READ_TIMEOUT_S', 0.05):
            worker = threading.Thread(target=self.type)
            worker.start()
            self.addCleanup(worker.join)
            self.assertTrue(answered.wait(RETURNS_WITHIN_S))
            timer = threading.Timer(0.3, go_on.set)
            timer.start()
            self.addCleanup(timer.join)
            with mock.patch.object(input_simulation, 'WINDOWS_LEAVE_S', 0.05):
                self.sim._route.leave()
            self.assertEqual((self.windows.text(), self.windows.left_behind()), ('NEW', set()))
            worker.join()

    def test_but_no_longer_and_nothing_is_offered_afterwards(self):
        for name, there, stays in (('all was read', {13: 'OLD'}, 'OLD'),
                                   ('something could not be kept', {13: 'OLD', 0x201: 'private'}, 'NEW')):
            with self.subTest(name):
                self.go_on.clear()
                self.windows.copy_all({number: win_clipboard.encode(text) for number, text in there.items()})
                with mock.patch.object(win_clipboard, 'LEND_S', RETURNS_WITHIN_S * 3):
                    worker, box = self.paste_under_way()
                before = self.sim._route._waiting = mock.Mock()     # the paste before, not over yet either
                with mock.patch.object(input_simulation, 'WINDOWS_LEAVE_S', 0.3):
                    self.sim._route.leave()
                self.sim._route._waiting = None
                before.keep.assert_not_called()         # it would only wait behind this one
                worker.join()                   # at once: it does not wait for the owner any more
                self.assertFalse(self.go_on.is_set())
                self.assertIsInstance(box[0], ClipboardBusy)
                self.go_on.set()
                self.clipboard._ask(lambda given_up: None)      # (the late one is over)
                self.assertEqual((self.windows.text(), self.windows.left_behind()), (stays, set()))
        self.assertEqual((self.keys, self.pasted), ([], []))


class AClipboardThatNeverComesToRest(HeldChord):
    """Another program puts something there again and again, faster than the key's 80 ms gap."""

    read_timeout_s = 0.05

    def setUp(self):
        super().setUp()
        self.on_ctrl = lambda: None
        self.reported, over = [], threading.Event()
        patch = mock.patch.object(error_log, 'report', lambda error, stage: self.reported.append(error))
        patch.start()
        self.addCleanup(patch.stop)
        self.pause = threading.Event()      # set: it takes a rest

        def changes():
            while not over.wait(0.02):
                with self.windows.lock:         # (nobody can copy while the clipboard is open)
                    if not self.pause.is_set() and self.windows.opened is None:
                        self.windows.copy('another')
        thread = threading.Thread(target=changes)
        thread.start()
        self.addCleanup(thread.join)
        self.addCleanup(over.set)
        self.clipboard.watch().wait(RETURNS_WITHIN_S)
        while not self.clipboard.changes or (           # for so long that the key is in its way at once
                time.monotonic() - self.clipboard.changes[0] < win_clipboard.SERVICE_S[1]):
            time.sleep(0.01)

    def test_the_key_goes_out_all_the_same_and_the_text_arrives(self):
        def on_v():
            self.pause.set()                # (that the program in front is quicker than the next change)
            self.pasted.append(self.windows.paste(WORD))
        lend = self.clipboard.lend

        def lend_and_rest(text):            # the last one, right before V
            if ('down', input_simulation.Key.ctrl) in self.keys:
                self.pause.set()
                time.sleep(0.05)            # (a change that was under way)
            return lend(text)
        self.on_v = on_v
        with mock.patch.object(self.clipboard, 'lend', lend_and_rest):
            result, error = self.type()
        self.assertEqual((result.pasted, error, self.pasted, self.reported), (True, None, ['NEW'], []))
        self.assertEqual(self.windows.text(), 'another')

    def overtaken(self):
        """Nobody reads the text before the other program's next change. The limit has been reached, which
        is said here: a computer that stalls for 0.1 s makes a real gap."""
        def on_v():
            while self.windows.owned_by != WORD:
                time.sleep(0.001)
        self.on_v = on_v
        patch = mock.patch.object(win_clipboard.Loan, 'pause_before_key',
                                  lambda loan, hold: setattr(loan, 'crowded', True))
        patch.start()
        self.addCleanup(patch.stop)

    def test_a_text_that_was_overtaken_is_told(self):
        # it is gone from the clipboard, so "nobody read it, it is still there" would be wrong
        self.overtaken()
        _result, error = self.type()
        self.assertIsInstance(error, ClipboardBusy)
        self.assertNotIn('NEW', str(error))
        self.assertFalse(self.sim.last_paste.armed, 'nothing to replace')

    def test_also_for_a_correction(self):
        self.overtaken()
        self.sim.typewrite('NEW')           # on this thread, which does not wait
        self.finish()
        self.assertEqual([type(error) for error in self.reported], [ClipboardBusy])
        self.assertFalse(self.sim.last_paste.armed)


class APasteThatBrokeOff(HeldChord):
    """Another program has the clipboard open for longer than every limit, so no V goes out and the text
    cannot really be put there either. It lets go only after the paste has failed."""

    def setUp(self):
        super().setUp()
        patch = mock.patch.object(input_simulation, 'WINDOWS_FREE_TIMEOUT_S', 0.05)
        patch.start()
        self.addCleanup(patch.stop)
        self.on_ctrl = lambda: None
        self.addCleanup(self.let_go)

    def hold(self):
        self.windows.opened = MANAGER

    def let_go(self):
        self.windows.opened = None

    def breaks_off(self, since):
        self.let_go()
        self.windows.on_change = self.hold if since == 'the change' else None
        self.on_ctrl = self.hold if since == 'Ctrl' else lambda: None
        with mock.patch.object(win_clipboard, 'OPEN_S', 0.05):
            _result, error = self.type()
        self.assertIsInstance(error, ClipboardBusy)
        self.assertNotIn(('down', 'v'), self.keys)
        self.windows.on_change = None
        self.on_ctrl = lambda: None

    def test_everybody_can_read_the_text_from_then_on(self):
        for since in ('the change', 'Ctrl'):
            for window in (WORD, MANAGER, RDPCLIP):
                with self.subTest(since=since, window=window):
                    self.breaks_off(since)
                    self.let_go()
                    self.assertEqual([self.windows.paste(window), self.windows.paste(WORD)], ['NEW', 'NEW'])

    def test_already_while_the_paste_is_still_trying(self):
        # the holder lets go and somebody pastes by hand, before the last attempt has given up
        read, real = [], win_clipboard.Loan.keep

        def keep(loan):
            self.let_go()
            read.append(self.windows.paste(WORD))
            self.hold()
            return real(loan)
        with mock.patch.object(win_clipboard.Loan, 'keep', keep):
            self.breaks_off('the change')
        self.assertEqual(read, ['NEW'])

    def test_it_is_there_when_the_program_has_ended(self):
        for since in ('the change', 'Ctrl'):
            with self.subTest(since=since):
                self.breaks_off(since)
                self.let_go()
                self.assertIsNone(self.windows.text(), 'control: only offered, and an offer ends with us')
                self.sim._route.leave()
                self.assertEqual(self.windows.text(), 'NEW')

    def test_the_end_of_the_program_does_not_wait_for_ever(self):
        self.breaks_off('the change')
        self.printed.clear()
        with mock.patch.object(win_clipboard, 'OPEN_S', 0.05):
            self.sim._route.leave()                 # still held
        self.assertTrue(any('clipboard' in line for line in self.printed), self.printed)

    def test_what_somebody_copies_then_stays(self):
        self.breaks_off('the change')
        self.let_go()
        self.windows.copy('newer')
        self.sim._route.leave()
        self.assertEqual(self.windows.text(), 'newer')

    def test_the_next_paste_brings_the_old_content_back(self):
        self.breaks_off('the change')
        self.let_go()
        self.on_v = lambda: self.pasted.append(self.windows.paste(WORD))
        self.assertIsNone(self.type('second')[1])
        self.sim._route.leave()                     # the text that broke off is over
        self.assertEqual((self.pasted, self.windows.text()), (['second'], 'OLD'))


class TheProgramEndsDuringAPaste(Case):
    def test_no_window_of_ours_is_asked_any_more(self):
        # a correction is pasted from this thread, and the program in front has not read it yet (#278)
        self.on_v = lambda: None
        self.sim.typewrite('NEW')
        self.assertIsNone(self.windows.text(), 'control: only offered')
        self.assertEqual(self.windows.left_behind(), {self.windows.owned_by})
        with mock.patch.object(input_simulation, 'WINDOWS_LEAVE_S', 0.05):
            self.sim._route.leave()
        self.assertEqual((self.windows.text(), self.windows.left_behind()), ('NEW', set()))
        self.assertEqual(self.windows.paste(WORD), 'NEW', 'a late reader still gets it')
        self.windows.copy('newer')          # ends the wait of the thread behind the paste

    def test_nobody_waits_when_there_is_nothing_to_wait_for(self):
        with mock.patch.object(input_simulation, 'WINDOWS_LEAVE_S', RETURNS_WITHIN_S * 100):
            self.sim._route.leave()                     # (a wait here would last half an hour)
            self.assertIsNone(self.type()[1])
            self.sim._route.leave()
        self.assertEqual(self.windows.text(), 'OLD')

    def test_a_paste_that_was_proved_is_brought_to_its_end(self):
        # on the typing worker, which only waits until the program in front is through
        read = threading.Event()

        def on_v():
            self.pasted.append(self.windows.paste(WORD))
            read.set()
        self.on_v = on_v
        worker = threading.Thread(target=self.type)
        worker.start()
        self.assertTrue(read.wait(RETURNS_WITHIN_S))
        self.assertIsNone(self.leave_from_the_gui_thread())
        self.assertEqual((self.pasted, self.windows.text(), self.windows.left_behind()), (['NEW'], 'OLD', set()))
        worker.join()

    def leave_from_the_gui_thread(self):
        """This one. It has to go on answering messages, so every wait is the clipboard's own."""
        waits, real = [], self.windows.wait

        def wait(done, seconds):
            waits.append(threading.current_thread())
            return real(done, seconds)
        with mock.patch.object(self.windows, 'wait', wait), \
                mock.patch.object(input_simulation, 'WINDOWS_LEAVE_S', RETURNS_WITHIN_S):
            self.sim._route.leave()
        self.assertIn(threading.main_thread(), waits)

    def test_the_limit_is_long_enough_for_an_ordinary_paste(self):
        # and shorter than the 5 s after which Windows calls a window that does not answer hung
        whole = AProgramBuiltOnChromium.read_timeout_s + win_clipboard.QUIET_S
        self.assertGreater(input_simulation.WINDOWS_LEAVE_S, whole)
        self.assertLess(input_simulation.WINDOWS_LEAVE_S, 5)


class TheProgramEndsWhileAPageIsHeldUp(SeveralReadings):
    """Nobody can tell whether the page has pasted yet: a program built on Chromium."""

    read_timeout_s = 1.5

    def test_the_old_content_is_back_and_the_page_did_not_get_it(self):
        self.reads((0.01, WORD, False), (0.9, WORD, False))
        self.assertIsNone(self.type()[1])
        self.assertEqual(self.windows.text(), 'NEW', 'control: the paste has returned, and still waits')
        with mock.patch.object(input_simulation, 'WINDOWS_LEAVE_S', RETURNS_WITHIN_S):
            self.sim._route.leave()
        self.assertEqual((self.pasted, self.windows.text(), self.windows.left_behind()),
                         (['NEW', 'NEW'], 'OLD', set()))


class ATextNobodyReads(Case):
    read_timeout_s = 0.05

    def test_it_stays_on_the_clipboard_and_is_reported(self):
        self.on_v = lambda: None
        _result, error = self.type()
        self.assertIsInstance(error, PasteNotRead)
        self.assertNotIn('NEW', str(error))
        self.assertEqual(self.windows.text(), 'NEW')
        self.assertFalse(self.sim.last_paste.armed)
        self.assertEqual(error_log.classify(error, 'paste'), ('paste', 'paste-not-read'))

    def test_the_gui_thread_does_not_wait_for_it(self):
        # this test runs on the main thread, where a correction is pasted
        self.on_v = lambda: None
        reported = []
        with mock.patch.object(error_log, 'report', lambda error, stage: reported.append(error)):
            self.assertTrue(self.sim.typewrite('NEW').pasted)
            for thread in threading.enumerate():
                if thread.name == 'clipboard-later':
                    thread.join()
        self.assertEqual([type(error) for error in reported], [PasteNotRead])
        self.assertEqual(self.windows.text(), 'NEW')

    def test_a_key_that_fails_leaves_the_text(self):
        def fails():
            raise OSError('SendInput failed')
        self.on_v = fails
        _result, error = self.type()
        self.assertIsInstance(error, OSError)
        self.assertEqual(self.windows.text(), 'NEW')


class SomebodyHoldsItWhenTheOldContentShouldGoBack(Case):
    """The paste is good; then another program has the clipboard open for longer than one try lasts."""

    def held(self, seconds, meanwhile=lambda: None):
        """From the first give_back() on, for `seconds` (None: until the test ends), and then meanwhile()."""
        real, first = win_clipboard.Loan.give_back, [True]
        let_go = threading.Event()

        def holder():
            let_go.wait(seconds)
            meanwhile()
            self.windows.opened = None

        def give_back(loan):
            if first:
                first.clear()
                self.windows.opened = MANAGER
                self.threads.append(threading.Thread(target=holder))
                self.threads[-1].start()
            return real(loan)
        patch = mock.patch.object(win_clipboard.Loan, 'give_back', give_back)
        patch.start()
        self.addCleanup(patch.stop)
        self.addCleanup(let_go.set)         # (before finish(), which joins the holder)

    def test_it_goes_back_once_the_clipboard_is_free(self):
        self.held(3 * win_clipboard.OPEN_S)
        result, error = self.type()
        self.finish()
        self.assertEqual((result.pasted, error), (True, None))
        self.assertEqual((self.pasted, self.windows.text()), (['NEW'], 'OLD'))

    def test_what_is_copied_meanwhile_stays(self):
        self.held(3 * win_clipboard.OPEN_S, meanwhile=lambda: self.windows.copy('newer'))
        self.assertIsNone(self.type()[1])
        self.finish()
        self.assertEqual(self.windows.text(), 'newer')

    def test_one_that_never_lets_go_is_given_up(self):
        self.held(None)
        with mock.patch.object(input_simulation, 'WINDOWS_GIVE_BACK_S', 2 * win_clipboard.OPEN_S):
            result, error = self.type()
        self.assertEqual((result.pasted, error), (True, None))
        self.assertEqual(self.windows.text(), 'NEW')
        self.assertTrue(any('stays on the clipboard' in line for line in self.printed), self.printed)


class AClipboardThatDoesNotAnswer(Case):
    def setUp(self):
        super().setUp()
        for target, name, value in ((win_clipboard, 'ANSWER_S', 0.2), (win_clipboard, 'LEND_S', 0.2),
                                    (input_simulation, 'WINDOWS_FREE_TIMEOUT_S', 0.05)):
            patch = mock.patch.object(target, name, value)
            patch.start()
            self.addCleanup(patch.stop)

    def test_setting_the_text_fails_the_paste(self):
        self.windows.hang = threading.Event()
        _result, error = self.type()
        self.assertIsInstance(error, ClipboardBusy)
        self.assertNotIn('NEW', str(error))
        self.sim.keyboard.press.assert_not_called()

    def test_the_restore_gives_up(self):
        def on_v():
            self.pasted.append(self.windows.paste(WORD))
            self.windows.hang = threading.Event()
        self.on_v = on_v
        result, error = self.type()
        self.assertEqual((result.pasted, error), (True, None))
        self.assertTrue(any('clipboard' in line for line in self.printed), self.printed)

    def test_no_key_while_somebody_keeps_it_open(self):
        def stays_open():
            self.windows.opened = MANAGER
        self.windows.on_change = stays_open
        self.addCleanup(setattr, self.windows, 'opened', None)
        with mock.patch.object(win_clipboard, 'OPEN_S', 0.05):
            _result, error = self.type()
        self.assertIsInstance(error, ClipboardBusy)
        self.sim.keyboard.press.assert_not_called()

    def test_it_is_usable_again_once_the_hung_call_returns(self):
        self.windows.hang = threading.Event()
        self.type('first')
        self.windows.hang.set()
        with mock.patch.object(win_clipboard, 'ANSWER_S', RETURNS_WITHIN_S):
            _result, error = self.type('second')
        self.assertIsNone(error)
        self.assertEqual((self.pasted, self.windows.text()), (['second'], 'OLD'))


if __name__ == '__main__':
    unittest.main()
