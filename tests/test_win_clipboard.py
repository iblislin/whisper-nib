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
import threading
import time
import unittest
from unittest import mock

sys.path.insert(0, os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), 'src'))

from fake_windows_clipboard import MANAGER, RDPCLIP, SERVICE, WORD, FakeWindows  # noqa: E402
from whisperwriter import win_clipboard  # noqa: E402
from whisperwriter.win_clipboard import (CF_UNICODETEXT, READ, UNREAD, UNSURE, Busy,  # noqa: E402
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
        # programs built on Chromium never do; from any other target it is somebody unknown
        for window_class, verdict in (('Chrome_WidgetWin_1', READ), ('Notepad', UNSURE)):
            with self.subTest(window_class):
                self.windows.classes[WORD] = window_class
                loan = self.pressed()
                self.assertEqual(self.windows.paste(WORD, named=False), NEW)
                self.assertEqual(loan.wait_read(SHORT_S), verdict)

    def test_nor_when_somebody_nameless_reads_every_change(self):
        self.windows.classes[WORD] = 'Chrome_WidgetWin_1'
        loan = self.clipboard.lend(NEW)
        self.windows.paste(MANAGER, named=False)
        loan.key_is_next(WORD)
        self.assertEqual(self.windows.paste(MANAGER, named=False), NEW)
        self.assertEqual(loan.wait_read(SHORT_S), UNSURE)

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

    def key_goes_down(self, changes, since, hold):
        """When V goes down, if pause_before_key(hold) is called at `since`."""
        loan, clock = self.clipboard.lend(NEW), [since]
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

        def open_late():
            self.windows.copy('newer')
            return real()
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


if __name__ == '__main__':
    unittest.main()
