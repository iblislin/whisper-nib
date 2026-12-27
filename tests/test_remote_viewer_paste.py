# Copyright 2026 Iblis Lin <iblis@apache.org>
# SPDX-License-Identifier: Apache-2.0
"""
#256: dictating into the window of a remote viewer or a VM console on Windows. Such a program reads the
local clipboard when it CHANGES, sends the text to the other computer, and the paste key then pastes what is
there. An offer that is refused before the key sends nothing, so the other computer pasted the dictation
before this one. No real viewer: the fake Windows (fake_windows_clipboard.py) plays one.

Run:  python -m unittest tests.test_remote_viewer_paste -v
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

from fake_windows_clipboard import WORD  # noqa: E402
from test_windows_clipboard_bounded import Case as RouteCase  # noqa: E402
from whispernib import error_log, input_simulation, win_clipboard  # noqa: E402
from whispernib.input_simulation import ClipboardNotKept, Key, PasteNotRead, ReplaceRequest  # noqa: E402
from whispernib.win_clipboard import CF_UNICODETEXT, encode  # noqa: E402

VIEWER = 6
RTF, DIB = 0xC001, 8
REAL_DELAY_S = getattr(input_simulation, 'WINDOWS_VIEWER_DELAY_S', 0)      # Case shortens it


class Case(RouteCase):
    """The program in front is a viewer. `remote`: every text that reached the other computer; `pasted`:
    what a Ctrl+V pasted there."""

    read_timeout_s = 1.0    # of an ordinary program
    delay_s = 0.3           # after the key; the real one is asserted once, by its value
    program = 'vncviewer.exe'

    def setUp(self):
        super().setUp()
        self.windows.programs[VIEWER] = self.program
        self.remote, self.reported = ['REMOTE-OLD'], []
        self.front = self.sim.target_window_id = str(VIEWER)
        self.windows.on_change = self.viewer_reads
        self.on_v = lambda: self.pasted.append(self.remote[-1])
        # cleared: the old content does not go back before finish(), however long the machine stalls
        self.may_go_back = threading.Event()
        self.may_go_back.set()
        self.addCleanup(self.may_go_back.set)
        later = input_simulation.WindowsRoute._take_back_later

        def take_back_later(route, *arguments):
            self.may_go_back.wait()
            later(route, *arguments)
        for target, name, value in (
                (input_simulation, 'active_window_id', lambda: self.front),
                (input_simulation, 'WINDOWS_VIEWER_DELAY_S', self.delay_s),
                (input_simulation.WindowsRoute, '_take_back_later', take_back_later),
                (error_log, 'report', lambda error, stage: self.reported.append(type(error)))):
            patch = mock.patch.object(target, name, value, create=True)
            patch.start()
            self.addCleanup(patch.stop)

    def viewer_reads(self):
        """As UltraVNC 1.8: once at each change, and it does not say which window it is."""
        def read():
            text = self.windows.paste(VIEWER, named=False, open_for=0)
            if text:
                self.remote.append(text)
        self.threads.append(threading.Thread(target=read))
        self.threads[-1].start()

    def finish(self):
        """Until the old content is back, or is known not to come."""
        self.may_go_back.set()
        for thread in threading.enumerate():
            if thread.name == 'clipboard-later':
                thread.join()
        for thread in list(self.threads):
            thread.join()


class IntoAViewer(Case):
    def test_three_dictations(self):
        errors = []
        for text in ('first', 'second', 'third'):
            errors.append(self.type(text)[1])
            self.finish()
        self.assertEqual(self.pasted, ['first', 'second', 'third'])
        self.assertEqual(errors, [None] * 3)
        self.assertEqual((self.windows.text(), self.reported), ('OLD', []))

    def test_no_notice_when_nobody_read_it(self):
        self.windows.on_change = None
        result, error = self.type()
        self.finish()
        self.assertEqual((result.pasted, error, self.reported), (True, None, []))
        self.assertTrue(self.sim.last_paste.armed)
        self.assertEqual(self.windows.text(), 'OLD')

    def test_a_picture_and_all_its_formats_come_back(self):
        there = {RTF: b'{rtf}', DIB: b'pixels'}
        self.windows.copy_all(there, {RTF: 'Rich Text Format'})
        self.type()
        self.finish()
        self.assertEqual((self.pasted, self.windows.formats), (['NEW'], there))

    def test_what_cannot_be_kept_is_told_once(self):
        self.windows.copy_all({0x201: b'private'})
        self.may_go_back.clear()
        self.type('first')
        self.type('second')
        self.finish()
        self.assertEqual((self.pasted, self.windows.text()), (['first', 'second'], 'second'))
        self.assertEqual(self.reported, [ClipboardNotKept])

    def test_two_quick_dictations(self):
        self.may_go_back.clear()
        self.type('first')
        self.assertEqual(self.windows.text(), 'first', 'control: the first is still there')
        self.type('second')
        self.assertEqual(self.windows.text(), 'second')
        self.finish()
        self.assertEqual((self.pasted, self.windows.text()), (['first', 'second'], 'OLD'))

    def test_the_program_ends_before_the_old_content_is_back(self):
        self.may_go_back.clear()
        self.type()
        with mock.patch.object(input_simulation, 'WINDOWS_LEAVE_S', 0.05):
            self.sim._route.leave()
        self.assertEqual((self.windows.text(), self.windows.left_behind()), ('NEW', set()), 'not in time')
        self.may_go_back.set()
        with mock.patch.object(input_simulation, 'WINDOWS_LEAVE_S', 20):
            self.sim._route.leave()
        self.assertEqual((self.pasted, self.windows.text(), self.windows.left_behind()), (['NEW'], 'OLD', set()))

    def test_what_somebody_copies_meanwhile_stays(self):
        self.may_go_back.clear()
        self.type()
        self.windows.copy('newer')
        self.finish()
        self.assertEqual((self.pasted, self.windows.text()), (['NEW'], 'newer'))

    def test_what_is_copied_while_ctrl_is_down_is_neither_pasted_nor_lost(self):
        def press(key):
            if key == Key.ctrl:
                self.windows.copy('newer')
            else:
                self.on_v()
        self.sim.keyboard.press.side_effect = press
        with mock.patch.object(input_simulation, 'paste_key_hold_s', lambda: 0.05):
            self.assertIsNone(self.type()[1])
        self.finish()
        self.assertEqual((self.pasted, self.windows.text()), (['NEW'], 'newer'))

    def test_the_other_computer_sends_the_text_back(self):
        # some servers do: the clipboard is the viewer's then, with our text in the other line ends
        self.may_go_back.clear()
        self.type('one\ntwo')
        self.windows.copy('one\r\ntwo')
        self.type('three')          # keeps what the user had, not what came back
        self.windows.copy('three')
        self.finish()
        self.assertEqual((self.pasted, self.windows.text()), (['one\ntwo', 'three'], 'OLD'))

    def test_a_formatted_copy_with_the_same_text_stays_when_the_clipboard_was_held(self):
        # #493 takes such a copy for the viewer's echo: a second try would put the old content over it
        real, first = win_clipboard.Loan.give_back, [True]
        let_go = threading.Event()

        def holder():
            let_go.wait(3 * win_clipboard.OPEN_S)
            self.windows.opened = None
            self.windows.copy_all({CF_UNICODETEXT: encode('NEW'), RTF: b'{rtf}'}, {RTF: 'Rich Text Format'})

        def give_back(loan):
            if first:
                first.clear()
                self.windows.opened = VIEWER
                self.threads.append(threading.Thread(target=holder))
                self.threads[-1].start()
            return real(loan)
        with mock.patch.object(win_clipboard.Loan, 'give_back', give_back):
            self.addCleanup(let_go.set)
            self.type()
            self.finish()
        self.assertEqual((first, self.windows.formats),
                         ([], {CF_UNICODETEXT: encode('NEW'), RTF: b'{rtf}'}))

    def test_what_comes_back_before_the_key_is_no_copy(self):
        changes = []

        def press(key):
            if key == Key.ctrl:
                self.windows.copy('NEW')
                self.windows.on_change = lambda: changes.append(self.windows.text())
            else:
                self.on_v()
        self.sim.keyboard.press.side_effect = press
        with mock.patch.object(input_simulation, 'paste_key_hold_s', lambda: 0.05):
            self.assertIsNone(self.type()[1])
        self.finish()
        self.assertEqual((self.pasted, changes), (['NEW'], ['OLD']), 'the text was not lent again')

    def test_a_correction(self):
        # on the main thread, as the correction window's: BackSpaces, then the paste
        self.may_go_back.clear()
        self.type('wrong')
        keys, on_v = [], self.on_v

        def press(key):
            keys.append(key)
            if key == 'v':
                on_v()
        self.sim.keyboard.press.side_effect = press
        with mock.patch.object(input_simulation, 'paste_key_hold_s', lambda: 0.01):
            result = self.sim.typewrite('right', ReplaceRequest(5, lambda: None))
        self.finish()
        self.assertEqual((result.replaced, keys), (5, [Key.backspace] * 5 + [Key.ctrl, 'v']))
        self.assertEqual((self.pasted, self.windows.text(), self.reported), (['wrong', 'right'], 'OLD', []))


class HowLong(Case):
    delay_s = 0.8

    def test_the_text_is_there_long_enough_before_and_after_the_key(self):
        changes, keys, counted_from = [], [], []

        def changed():
            changes.append((self.windows.text(), time.monotonic()))
            self.windows.paste(VIEWER, named=False, open_for=0)     # refused at the offer
        self.windows.on_change = changed

        def press(key):
            keys.append((key, time.monotonic()))
            counted_from.append(self.sim._route._loan.key_at)
        self.sim.keyboard.press.side_effect = press
        with mock.patch.object(input_simulation, 'paste_key_hold_s', lambda: 0.05):
            self.type()
        self.finish()
        self.assertEqual([text for text, _when in changes], [None, 'NEW', 'OLD'])
        self.assertEqual([key for key, _when in keys], [Key.ctrl, 'v'])
        # 0.3.6: 0.15 s before Ctrl and 0.05 s more before V; 0.4 s after it
        self.assertGreaterEqual(keys[0][1] - changes[1][1], 0.15)
        # The program counts from the moment before V goes out, so measured from V itself some tenths of a
        # millisecond can be missing (0.79955 s instead of 0.8 on 2026-12-24).
        self.assertIsNone(counted_from[0], 'Ctrl is not the key')
        self.assertGreaterEqual(changes[2][1] - counted_from[1], self.delay_s)
        self.assertGreaterEqual(keys[1][1], counted_from[1])

    def test_the_real_delay(self):
        self.assertGreaterEqual(REAL_DELAY_S, 5)


class WhoIsInFront(Case):
    """The window that has the keyboard when V goes out decides, by its program."""

    def was_offered(self):
        """The paste went the usual way: nobody could read the text before the key."""
        self.windows.on_change, there = None, []
        self.on_v = lambda: (there.append(self.windows.text()), self.windows.paste(WORD))
        self.assertIsNone(self.type()[1])
        self.finish()
        self.assertEqual(self.windows.text(), 'OLD')
        return there == [None]

    def test_an_ordinary_program(self):
        self.front = self.sim.target_window_id = str(WORD)
        self.assertTrue(self.was_offered())

    def test_a_viewer_control(self):
        self.assertFalse(self.was_offered())

    def test_when_the_window_of_the_start_is_not_known(self):
        self.sim.target_window_id = None
        self.assertFalse(self.was_offered())
        self.front = str(WORD)
        self.assertTrue(self.was_offered())

    def test_the_window_that_comes_to_the_front_while_ctrl_is_down(self):
        self.front = self.sim.target_window_id = None       # (a known one gets the paste, or nobody: #353)

        def press(key):
            if key == Key.ctrl:
                self.front = str(VIEWER)
            else:
                self.on_v()
        self.sim.keyboard.press.side_effect = press
        with mock.patch.object(input_simulation, 'paste_key_hold_s', lambda: 0.05):
            self.type()
        self.finish()
        self.assertEqual((self.pasted, self.windows.text()), (['NEW'], 'OLD'))

    def test_when_windows_names_no_window_there_is_no_key(self):
        self.front = None               # (#353: it may be any window; before, the text was pasted there)
        self.assertIsNotNone(self.type()[1])
        self.finish()
        self.assertEqual((self.pasted, self.windows.text()), ([], 'NEW'))

    def test_a_program_that_cannot_be_found(self):
        self.windows.programs[VIEWER] = None
        self.assertTrue(self.was_offered())

    def test_names(self):
        for name, viewer in (('VNCVIEWER.EXE', True), ('vncviewer64-1.15.0.exe', True), ('AnyDesk.exe', True),
                             ('VirtualBoxVM.exe', True), ('VMConnect.exe', True), ('mstsc.exe', False),
                             ('rdpclip.exe', False), ('notvncviewer.exe', False), ('winvnc.exe', False)):
            with self.subTest(name):
                self.windows.programs[VIEWER] = name
                self.assertEqual(self.was_offered(), not viewer)

    def test_an_ordinary_program_that_does_not_read_is_still_reported(self):
        self.front = self.sim.target_window_id = str(WORD)
        self.on_v = self.windows.on_change = lambda: None
        with mock.patch.object(input_simulation, 'WINDOWS_READ_TIMEOUT_S', 0.05):
            self.assertIsInstance(self.type()[1], PasteNotRead)


class AnEchoIsOnlyAViewers(Case):
    def test_the_same_text_copied_in_an_ordinary_program_is_the_users(self):
        self.front = self.sim.target_window_id = str(WORD)
        self.windows.on_change = None
        loan = self.clipboard.lend('NEW')
        self.windows.copy('NEW')
        self.assertFalse(loan.ours())
        self.assertFalse(loan.give_back())
        self.assertEqual(self.windows.text(), 'NEW')

    def test_nor_does_the_next_paste_take_it_for_ours(self):
        self.windows.on_change = None
        self.clipboard.lend('NEW')
        there = {RTF: b'{rtf}', CF_UNICODETEXT: encode('NEW')}
        self.windows.copy_all(there, {RTF: 'Rich Text Format'})
        self.assertTrue(self.clipboard.lend('next').give_back())
        self.assertEqual(self.windows.formats, there)


if __name__ == '__main__':
    unittest.main()
