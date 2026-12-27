# Copyright 2026 Iblis Lin <iblis@apache.org>
# SPDX-License-Identifier: Apache-2.0
"""
#256: win_clipboard.py with a fake Windows (fake_windows_clipboard.py). The user's old clipboard goes
back only after somebody read our text who is not a clipboard manager; the paste key keeps out of the
way of Windows' clipboard service; nothing newer is overwritten; and no call waits without a limit
(#197). The real Windows is measured on a test machine.

Run:  python -m unittest tests.test_win_clipboard -v
"""
import os
import sys
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import sandboxed  # noqa: E402,F401
import ctypes
import functools
import threading
import time
import unittest
from unittest import mock

sys.path.insert(0, os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), 'src'))

from fake_windows_clipboard import MANAGER, RDPCLIP, SERVICE, WORD, FakeWindows  # noqa: E402
from wait_support import assert_within  # noqa: E402
from whispernib import win_clipboard  # noqa: E402
from whispernib.win_clipboard import (CF_UNICODETEXT, READ, UNREAD, UNSURE, Busy,  # noqa: E402
                                         Clipboard, encode)

OLD, NEW = 'what the user had', 'the dictated text'
LONG_S = 20             # a wait that ends by what it waits for, never by this
SHORT_S = 0.05          # a wait that has to run out


class Case(unittest.TestCase):
    def setUp(self):
        self.windows = FakeWindows(OLD)
        self.clipboard = Clipboard(self.windows)
        self.addCleanup(self.windows.end, self.clipboard)

    def later(self, seconds, function, *arguments, **named):
        """`function` on a thread of its own; its value is in the returned list after join()."""
        box = []

        def run():
            time.sleep(seconds)
            box.append(function(*arguments, **named))
        thread = threading.Thread(target=run)
        thread.start()
        self.addCleanup(thread.join)
        return thread, box

    def pressed(self, target=WORD):
        """A Loan whose paste key has just gone out to `target`'s window."""
        loan = self.clipboard.lend(NEW)
        loan.key_is_next(target)
        return loan


class WhoHasReadIt(Case):
    def test_a_slow_program_gets_the_new_text_and_the_old_one_comes_back_after_it(self):
        loan = self.pressed()
        thread, pasted = self.later(0.7, self.windows.paste, WORD)      # more than the former 0.4 s
        self.assertEqual(loan.wait_read(LONG_S), READ)
        self.assertTrue(loan.give_back())
        thread.join()
        self.assertEqual((pasted, self.windows.text()), ([NEW], OLD))

    def test_the_remote_desktop_reads_first_and_hides_nothing(self):
        # rdpclip.exe asks after every change; served, it would be the last we hear of
        loan = self.clipboard.lend(NEW)
        self.assertEqual(self.windows.paste(RDPCLIP), '')
        loan.key_is_next(WORD)
        self.assertEqual(self.windows.paste(RDPCLIP), '')
        self.assertEqual(loan.wait_read(SHORT_S), UNREAD)
        self.assertEqual(self.windows.paste(WORD), NEW)
        self.assertEqual(loan.wait_read(SHORT_S), READ)

    def test_windows_clipboard_history_is_not_the_paste(self):
        loan = self.pressed()
        self.assertEqual(self.windows.paste(SERVICE), '')
        self.assertEqual(loan.wait_read(SHORT_S), UNREAD)

    def test_one_that_does_not_say_who_it_is(self):
        # programs built on Chromium never do: it gets the text, and nobody knows who it was
        loan = self.pressed()
        self.assertEqual(self.windows.paste(WORD, named=False), NEW)
        self.assertEqual(loan.wait_read(SHORT_S), UNSURE)

    def test_a_reader_without_a_name_and_the_target_in_either_order(self):
        # Two are served when the first has closed the clipboard before our text was there: Windows refuses it then
        # (1418) and asks for the next one again. Once somebody without a name was served, a name that comes later
        # proves nothing (#387); what the target has read before that is the proof.
        for first, then, verdict in ((None, WORD * 10, UNSURE), (WORD * 10, None, READ)):
            with self.subTest(first=first):
                loan = self.pressed()
                self.assertTrue(loan.hand_over_to(first))
                self.assertTrue(loan.hand_over_to(then))
                self.assertEqual(loan.wait_read(SHORT_S), verdict)
                loan.give_back()

    def test_the_other_processes_of_the_program(self):
        helper = 8
        for name, prepare in (
                ('a window inside the window: a Store program', lambda: self.windows.inside.update({WORD: [helper]})),
                ('started by it', lambda: self.windows.parents.update({helper * 10: WORD * 10})),
                ('the same program file', lambda: self.windows.programs.update({helper: 'winword.exe'}))):
            with self.subTest(name):
                self.windows.inside, self.windows.parents = {}, {}
                self.windows.programs = {WORD: 'winword.exe'}
                loan = self.pressed()
                self.assertEqual(self.windows.paste(helper), NEW)
                self.assertEqual(loan.wait_read(SHORT_S), UNSURE, 'control: a stranger')
                prepare()
                loan = self.pressed()
                self.assertEqual(self.windows.paste(helper), NEW)
                self.assertEqual(loan.wait_read(SHORT_S), READ)

    def test_what_explorer_started_is_not_explorer(self):
        # the user's programs all are
        self.windows.programs[WORD] = 'explorer.exe'
        self.windows.parents[MANAGER * 10] = WORD * 10
        loan = self.pressed()
        self.windows.paste(MANAGER)
        self.assertEqual(loan.wait_read(SHORT_S), UNSURE)

    def test_the_target_seen_with_the_clipboard_open_after_another_took_the_text(self):
        loan = self.pressed()
        self.assertEqual(self.windows.paste(MANAGER), NEW)
        self.later(0.1, self.windows.paste, WORD, open_for=0.3)
        self.assertEqual(loan.wait_read(LONG_S), READ)
        self.assertIsNone(self.windows.opened)

    def test_who_is_not_sure_need_not_wait(self):
        loan = self.pressed()
        self.windows.paste(MANAGER)
        self.assertEqual(loan.wait_read(LONG_S * 100, sure=False), UNSURE)

    def test_the_target_looks_at_every_new_clipboard_itself(self):
        loan = self.clipboard.lend(NEW)
        self.assertEqual(self.windows.paste(WORD), '', 'before the key nobody gets it')
        loan.key_is_next(WORD)
        self.assertEqual(loan.wait_read(SHORT_S), UNREAD)
        self.assertEqual(self.windows.paste(WORD), NEW)
        self.assertEqual(loan.wait_read(SHORT_S), READ)
        loan.give_back()
        self.assertEqual(self.windows.closed_with, [None, OLD], 'it is no clipboard manager')

    def test_another_program_that_reads_after_the_key_is_not_taken_for_the_paste(self):
        for named, before in ((True, True), (False, True), (True, False), (False, False)):
            with self.subTest(named=named, before=before):
                loan = self.clipboard.lend(NEW)
                if before:
                    self.windows.paste(MANAGER, named=named)
                loan.key_is_next(WORD)
                self.assertEqual(self.windows.paste(MANAGER, named=named), NEW)
                self.assertEqual(loan.wait_read(SHORT_S), UNSURE)
                loan.give_back()

    def test_nobody_reads(self):
        self.assertEqual(self.pressed().wait_read(SHORT_S), UNREAD)

    def test_a_reader_is_left_in_peace_until_it_has_closed_the_clipboard(self):
        loan = self.pressed()
        self.later(0, self.windows.paste, WORD, open_for=0.2)
        self.assertEqual(loan.wait_read(LONG_S), READ)
        self.assertIsNone(self.windows.opened)


class WhenToPressTheKey(Case):
    def test_a_clipboard_somebody_has_open_is_waited_for(self):
        loan = self.clipboard.lend(NEW)
        self.windows.opened = MANAGER
        self.assertFalse(loan.free(SHORT_S))
        self.later(0.2, setattr, self.windows, 'opened', None)
        self.assertTrue(loan.free(LONG_S))

    def test_calm_starts_again_when_somebody_opens_it(self):
        loan = self.clipboard.lend(NEW)
        looks = iter([None] * 3 + [MANAGER] + [None] * 10 ** 6)
        with mock.patch.object(self.windows, 'open_window', lambda: next(looks)):
            began = time.monotonic()
            self.assertTrue(loan.free(LONG_S, calm=0.1))
        self.assertGreaterEqual(time.monotonic() - began, 0.1)

    def test_the_key_does_not_meet_the_clipboard_service(self):
        # it opens the clipboard 200 ms after a change
        for since, hold, meets in ((0.05, 0.05, False), (0.15, 0.05, True), (0.1, 0.1, True),
                                   (0.05, 0.15, True), (0.3, 0.0, False), (0.2, 0.2, False)):
            with self.subTest(since=since, hold=hold):
                down = self.key_goes_down([0], since, hold)
                self.assertEqual(down > since + hold, meets)
                self.assertFalse(0.19 < down < 0.22, down)

    def test_nor_when_the_change_was_another_ones(self):
        # the old text was copied 100 ms before ours came: that one's 200 ms are over at our 100 ms
        down = self.key_goes_down([-0.1, 0], since=0.05, hold=0.05)
        for change in (-0.1, 0):
            self.assertFalse(0.19 < down - change < 0.22, down)

    def test_out_of_the_way_of_one_change_is_not_into_the_way_of_another(self):
        down = self.key_goes_down([-0.05, 0], since=0.1, hold=0.05)
        for change in (-0.05, 0):
            self.assertFalse(0.19 < down - change < 0.22, down)

    def test_a_clipboard_that_never_comes_to_rest_does_not_hold_the_key_up_for_ever(self):
        for every in (0.011, 0.03, 0.08):
            with self.subTest(every=every):
                loan, clock = self.clipboard.lend(NEW), [0.0]

                def sleep(seconds):
                    clock[0] += seconds
                    count = int(clock[0] / every)
                    self.clipboard.changes = tuple(every * n for n in range(count + 1))[-16:]
                self.assertFalse(loan.crowded)
                sleep(1.0)
                began = clock[0]
                with mock.patch.object(win_clipboard.time, 'monotonic', lambda: clock[0]), \
                        mock.patch.object(win_clipboard.time, 'sleep', sleep):
                    loan.pause_before_key(0.05)
                self.assertTrue(loan.crowded)
                first, last = win_clipboard.SERVICE_S
                self.assertLessEqual(clock[0] - began, win_clipboard.PAUSE_S + last - first + 0.01)

    def test_what_has_happened_before_never_reaches_that_limit(self):
        # sixteen changes at any distance: the last of them is over after SERVICE_S[1]
        for every in (0.005, 0.02, 0.07, 0.2):
            with self.subTest(every=every):
                loan = self.clipboard.lend(NEW)
                self.assertLessEqual(self.key_goes_down([-every * n for n in range(16)], 0, 0, loan),
                                     win_clipboard.SERVICE_S[1] + 0.01)
                self.assertFalse(loan.crowded)

    def key_goes_down(self, changes, since, hold, loan=None):
        """When V goes down, if pause_before_key(hold) is called at `since`."""
        loan, clock = loan or self.clipboard.lend(NEW), [since]
        self.clipboard.changes = tuple(changes)
        with mock.patch.object(win_clipboard.time, 'monotonic', lambda: clock[0]), \
                mock.patch.object(win_clipboard.time, 'sleep',
                                  lambda s: clock.__setitem__(0, clock[0] + s)):
            loan.pause_before_key(hold)
        return clock[0] + hold

    def test_it_knows_when_somebody_copied(self):
        self.clipboard.watch().wait(LONG_S)
        before = time.monotonic()
        self.windows.copy('the user')
        self.assertEqual(len(self.clipboard.changes), 1)
        self.assertGreaterEqual(self.clipboard.changes[0], before)
        self.clipboard.lend(NEW)
        self.assertGreater(len(self.clipboard.changes), 1)


class WhatComesBack(Case):
    def test_something_newer_is_not_overwritten(self):
        loan = self.clipboard.lend(NEW)
        self.windows.copy('newer')
        self.assertFalse(loan.ours())
        self.assertFalse(loan.give_back())
        self.assertFalse(loan.keep())
        self.assertEqual(self.windows.text(), 'newer')

    def test_something_copied_while_we_wait_for_the_clipboard_is_not_overwritten(self):
        loan = self.clipboard.lend(NEW)
        real = self.windows.open

        def open_late(window):
            self.windows.copy('newer')
            return real(window)
        with mock.patch.object(self.windows, 'open', open_late):
            self.assertFalse(loan.give_back())
        self.assertEqual(self.windows.text(), 'newer')

    def test_a_text_that_stays_is_a_real_one(self):
        # nobody would answer for an offer after the end of the program
        loan = self.clipboard.lend(NEW)
        self.assertIsNone(self.windows.text(), 'control: only offered so far')
        self.assertTrue(loan.keep())
        self.assertEqual(self.windows.text(), NEW)
        self.clipboard.put('another')
        self.assertEqual(self.windows.text(), 'another')

    def test_the_users_text_survives_a_paste_that_was_never_finished(self):
        self.clipboard.lend('the first')
        loan = self.clipboard.lend(NEW)
        self.assertTrue(loan.give_back())
        self.assertEqual(self.windows.text(), OLD)

    def test_an_earlier_paste_cannot_touch_the_clipboard_of_a_later_one(self):
        first = self.clipboard.lend('the first')
        second = self.clipboard.lend(NEW)
        self.assertFalse(first.give_back())
        self.assertFalse(first.keep())
        second.key_is_next(WORD)
        self.assertEqual(self.windows.paste(WORD), NEW)

    def test_a_clipboard_manager_still_gets_the_text(self):
        with mock.patch.object(win_clipboard, 'MANAGER_S', SHORT_S):
            loan = self.clipboard.lend(NEW)
            self.windows.paste(MANAGER)             # refused: before the key
            loan.key_is_next(WORD)
            self.windows.paste(WORD)
            loan.give_back()
            self.assertEqual(self.windows.closed_with, [None, NEW, OLD])

    def test_without_one_the_clipboard_changes_only_twice(self):
        loan = self.clipboard.lend(NEW)
        self.windows.paste(RDPCLIP)
        loan.key_is_next(WORD)
        self.windows.paste(WORD)
        loan.give_back()
        self.assertEqual(self.windows.closed_with, [None, OLD])


class NobodyHasToAskUsAfterwards(Case):
    """#278: Windows asks the owner's window before anybody else gets the clipboard, and ours is Python."""

    def test_no_window_of_ours_owns_what_stays_there(self):
        def given_back():
            self.assertTrue(self.clipboard.lend(NEW).give_back())

        def kept():
            self.assertTrue(self.clipboard.lend(NEW).keep())

        def for_a_viewer():
            self.assertTrue(self.clipboard.lend(NEW).hand_to_viewer())

        def refused():          # (Windows does not take the old content back: the text stays)
            loan = self.clipboard.lend(NEW)
            loan.saved.formats = {99: b'', **loan.saved.formats}
            self.windows.refused = {99}
            self.assertFalse(loan.give_back())

        for name, way, stays in (('give_back', given_back, OLD), ('keep', kept, NEW),
                                 ('put', lambda: self.clipboard.put(NEW), NEW),
                                 ('hand_to_viewer', for_a_viewer, NEW), ('refused', refused, NEW)):
            with self.subTest(name):
                self.windows.copy(OLD)
                way()
                self.assertEqual(self.windows.text(), stays)
                self.assertEqual(self.windows.left_behind(), set())

    def test_nor_what_a_late_lend_puts_back(self):
        self.windows.hang, closed = threading.Event(), threading.Event()
        self.windows.on_change = closed.set
        with mock.patch.object(win_clipboard, 'ANSWER_S', 0.2), self.assertRaises(Busy):
            self.clipboard.lend(NEW)
        self.windows.hang.set()
        self.assertTrue(closed.wait(LONG_S))
        self.clipboard._ask(lambda given_up: None)      # (a second job: the first is over when it has run)
        self.assertEqual((self.windows.text(), self.windows.left_behind()), (OLD, set()))

    def test_only_an_offer_keeps_its_window(self):
        self.clipboard.lend('the first')
        self.clipboard.lend(NEW)
        self.assertEqual(self.windows.left_behind(), {self.windows.owned_by})

    def test_a_window_that_was_never_needed_goes_too(self):
        self.windows.opened = MANAGER
        with mock.patch.object(win_clipboard, 'OPEN_S', SHORT_S), self.assertRaises(Busy):
            self.clipboard.lend(NEW)
        self.assertEqual((self.windows.made, self.windows.left_behind()), (1, set()))

    def somebody_reads_right_after(self):
        """From our next change of the clipboard on, somebody has it open, until `opened` is None again."""
        def opens():
            self.windows.on_change, self.windows.opened = None, WORD
        self.windows.on_change = opens

    def test_while_somebody_reads_the_window_stays_and_nobody_waits(self):
        # #372: the reader may be another thread of ours, and destroying the window then damages the memory.
        # The fake writes down each window that is destroyed without the clipboard in our own hands; see end().
        self.somebody_reads_right_after()
        began = time.monotonic()
        self.clipboard.put(NEW)
        self.assertLess(time.monotonic() - began, win_clipboard.OPEN_S, 'nobody waits for the reader')
        self.assertEqual((self.windows.text(), self.windows.left_behind()), (NEW, {101}))
        self.assertFalse(self.clipboard.nobody_asks_us())
        self.windows.opened = None
        assert_within(self, self.clipboard.nobody_asks_us, 'the end of the window')
        self.assertEqual((self.windows.text(), self.windows.left_behind()), (NEW, set()))
        self.assertTrue(self.clipboard.is_owner(), 'the text is still known as ours')

    def test_one_that_reads_for_very_long_leaves_it_to_the_next_change(self):
        self.somebody_reads_right_after()
        with mock.patch.object(win_clipboard, 'OPEN_S', SHORT_S):
            self.clipboard.put(NEW)
            self.clipboard._ask(lambda given_up: None)      # (a second job: the first has given up)
        self.assertEqual(self.windows.left_behind(), {101})
        self.windows.opened = None
        self.clipboard.put('next')
        self.assertEqual((self.windows.text(), self.windows.left_behind()), ('next', set()))

    def test_what_stays_is_still_ours(self):
        loan = self.clipboard.lend(NEW)
        loan.keep()
        self.windows.paste(WORD)            # reading a real text changes nothing
        self.assertTrue(self.clipboard.is_owner(), 'known by its number, without a look at the text')
        self.assertTrue(loan.ours())
        self.assertEqual(self.clipboard.lend('next').saved.formats, {CF_UNICODETEXT: encode(OLD)})

    def test_until_somebody_copies(self):
        for newer in ('newer', NEW):        # the same text is the user's as well: its owner is another
            with self.subTest(newer):
                loan = self.clipboard.lend(NEW)
                loan.keep()
                self.windows.copy(newer)
                self.assertFalse(loan.ours())
                self.assertFalse(loan.give_back())
                self.assertEqual(self.windows.text(), newer)

    def test_a_number_that_changes_by_itself_costs_the_user_nothing(self):
        # nobody has measured whether Windows does that
        loan = self.clipboard.lend(NEW)
        loan.keep()
        self.windows.number += 1
        self.assertTrue(loan.ours())
        self.assertTrue(loan.give_back())
        self.assertEqual(self.windows.text(), OLD)

    def test_a_mere_read_that_counts_as_a_change_does_not_keep_the_old_content_away(self):
        # Microsoft says so of an offered text, and nothing of what Windows makes itself (ANSI text)
        real = self.windows.paste

        def paste(window):
            text = real(window)
            self.windows.number += 1
            return text
        self.windows.on_change = lambda: paste(MANAGER)     # it reads the text while it is really there
        with mock.patch.object(win_clipboard, 'MANAGER_S', SHORT_S):
            loan = self.clipboard.lend(NEW)
            loan.key_is_next(WORD)
            paste(WORD)
            self.assertTrue(loan.give_back())
        self.assertEqual(self.windows.closed_with, [None, NEW, OLD])

    def test_another_text_that_nobody_owns_is_not_ours(self):
        loan = self.clipboard.lend(NEW)
        loan.keep()
        self.windows.copy('newer')
        self.windows.owned_by = None
        self.assertFalse(loan.ours())
        self.assertFalse(loan.give_back())
        self.assertEqual(self.windows.text(), 'newer')


class OurOwnWindowTakesTheClipboard(Case):
    """#278: during a loan."""

    def setUp(self):
        super().setUp()
        # Process 20 to 29 is Word here (fake_windows_clipboard), and in a container these tests can have such a
        # number themselves: then the paste went "into our own window", and nobody waited.
        patch = mock.patch.object(win_clipboard.os, 'getpid', lambda: 9990)
        patch.start()
        self.addCleanup(patch.stop)

    def test_the_thread_answers_while_it_waits_for_the_clipboard(self):
        # the GUI thread has it open, and closes it when our thread has answered WM_DESTROYCLIPBOARD
        loan = self.clipboard.lend(NEW)
        self.windows.opened = 'the GUI thread'

        def answered():
            self.windows.opened = None
            self.windows.copy('newer')
        self.later(0.1, self.windows.send, answered)
        with mock.patch.object(win_clipboard, 'OPEN_S', LONG_S), mock.patch.object(win_clipboard, 'ANSWER_S', LONG_S):
            self.assertFalse(loan.give_back())
        self.assertEqual(self.windows.text(), 'newer')

    def test_a_copy_waits_for_the_program_the_text_was_pasted_into(self):
        self.pressed()
        thread, pasted = self.later(0.1, self.windows.paste, WORD)
        self.clipboard.let_it_be_read(LONG_S)
        thread.join()
        self.assertEqual(pasted, [NEW])

    def test_but_not_for_ever(self):
        loan = self.pressed()
        self.clipboard.let_it_be_read(0.1)
        self.assertGreaterEqual(time.monotonic() - loan.key_at, 0.1)

    def test_nor_when_there_is_nothing_to_wait_for(self):
        def ours():
            self.windows.programs[WORD] = 'whispernib.exe'
            with mock.patch.object(win_clipboard.os, 'getpid', lambda: WORD * 10):
                self.clipboard.let_it_be_read(LONG_S * 100)
        wait = functools.partial(self.clipboard.let_it_be_read, LONG_S * 100)
        for name, prepare, wait in (
                ('no paste', lambda: None, wait),
                ('before the key: it is lent again', lambda: self.clipboard.lend(NEW), wait),
                ('read', lambda: (self.pressed(), self.windows.paste(WORD)), wait),
                ('something newer is there', lambda: (self.pressed(), self.windows.copy('newer')), wait),
                ('pasted into our own window', self.pressed, ours)):
            with self.subTest(name):
                prepare()
                wait()                      # (a wait here would last half an hour)


class NoCallWaitsWithoutALimit(Case):
    """#197."""

    def setUp(self):
        super().setUp()
        patch = mock.patch.object(win_clipboard, 'ANSWER_S', 0.2)
        patch.start()
        self.addCleanup(patch.stop)

    def test_a_clipboard_that_stays_open(self):
        self.windows.opened = MANAGER
        with mock.patch.object(win_clipboard, 'OPEN_S', SHORT_S), self.assertRaises(Busy) as caught:
            self.clipboard.lend(NEW)
        self.assertNotIn(NEW, str(caught.exception))
        self.assertEqual(self.windows.text(), OLD)

    def test_an_owner_that_hangs_and_answers_late_costs_the_user_nothing(self):
        self.windows.hang = threading.Event()
        with self.assertRaises(Busy):
            self.clipboard.lend(NEW)
        with self.assertRaises(Busy):               # the thread still hangs in the first call
            self.clipboard.put('another')
        self.windows.hang.set()
        with mock.patch.object(win_clipboard, 'ANSWER_S', LONG_S):
            loan = self.clipboard.lend('the third')     # behind the late ones
        self.assertEqual(loan.saved.formats, {CF_UNICODETEXT: encode(OLD)})
        self.assertNotIn('another', self.windows.closed_with)

    def test_a_late_lend_puts_the_old_text_back_by_itself(self):
        self.windows.hang, closed = threading.Event(), threading.Event()
        self.windows.on_change = closed.set
        with self.assertRaises(Busy):
            self.clipboard.lend(NEW)
        self.windows.hang.set()
        self.assertTrue(closed.wait(LONG_S))
        self.assertEqual(self.windows.closed_with, [OLD])

    def test_a_late_restore_does_not_overwrite_what_was_copied_meanwhile(self):
        loan = self.clipboard.lend(NEW)
        self.windows.hang = threading.Event()
        with self.assertRaises(Busy):
            loan.give_back()
        self.windows.hang.set()
        with mock.patch.object(win_clipboard, 'ANSWER_S', LONG_S):
            self.clipboard.put('newer')             # behind the late one
        self.assertEqual(self.windows.text(), 'newer')

    def test_a_restore_given_up_before_the_clipboard_could_be_opened_changes_nothing(self):
        loan = self.clipboard.lend(NEW)
        self.windows.opened = MANAGER
        with mock.patch.object(win_clipboard, 'OPEN_S', LONG_S):
            with self.assertRaises(Busy):
                loan.give_back()
            self.windows.opened = None
            with mock.patch.object(win_clipboard, 'ANSWER_S', LONG_S):
                self.clipboard.put('newer')         # behind the late one
        self.assertNotIn(OLD, self.windows.closed_with)


class TheHandleOfAFormat(unittest.TestCase):
    """The real Win32.read(), with the calls into Windows played. The handle is Windows' own and dead as soon as the
    clipboard is closed (GetClipboardData's page), and _interrupt() may close it inside that very call (#372)."""

    def setUp(self):
        self.api = win_clipboard.Win32.__new__(win_clipboard.Win32)
        self.api._user, self.api._kernel, self.api._gdi = mock.Mock(), mock.Mock(), mock.Mock()
        self.open = True
        self.data = ctypes.create_string_buffer(b'data', 4)
        self.api._user.GetClipboardData.side_effect = self.owner_gives
        self.api._kernel.GlobalSize.return_value = 4
        self.api._kernel.GlobalLock.return_value = ctypes.addressof(self.data)
        self.gives_up = False

    def owner_gives(self, _number):
        self.open = not self.gives_up
        return 77

    def test_it_is_copied_while_the_clipboard_is_open(self):
        self.assertEqual(self.api.read(CF_UNICODETEXT, 100, lambda: self.open), b'data')

    def test_it_is_not_touched_when_the_clipboard_was_closed_meanwhile(self):
        self.gives_up = True
        for number in (CF_UNICODETEXT, win_clipboard.CF_ENHMETAFILE):
            with self.subTest(number):
                self.open = True
                self.assertIsNone(self.api.read(number, 100, lambda: self.open))
                self.assertEqual((self.api._kernel.mock_calls, self.api._gdi.mock_calls), ([], []))


if __name__ == '__main__':
    unittest.main()
