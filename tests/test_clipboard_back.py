# Copyright 2026 Iblis Lin <iblis@apache.org>
# SPDX-License-Identifier: Apache-2.0
"""
#387, Windows: the dictated text leaves the clipboard as soon as it safely can. The quiet time counts from the moment
its reader was through, no fixed wait stands before it, and the log says for each paste who was seen and how long it took.

The fake Windows of tests/fake_windows_clipboard.py. No test here measures how FAST something is, because a computer that
stands still would make it red: they look at what was slept for, or at a time that must not be shorter.

Run: QT_QPA_PLATFORM=offscreen ~/venv/whisper-nib-314/bin/python -m unittest tests.test_clipboard_back
"""
import os
import sys
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import sandboxed  # noqa: E402,F401
import re
import threading
import time
import unittest
from unittest import mock

sys.path.insert(0, os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), 'src'))

from fake_windows_clipboard import MANAGER, RDPCLIP, WORD  # noqa: E402
from test_windows_clipboard_bounded import RETURNS_WITHIN_S, Case  # noqa: E402
from wait_support import assert_within  # noqa: E402
from whisperwriter import error_log, input_simulation, win_clipboard  # noqa: E402

THE_FIXED_WAIT = 0.4321         # stands for CLIPBOARD_RESTORE_DELAY: no other wait is so long


class Slept:
    """time.sleep(), which also notes who asked for how long."""

    def __init__(self, test):
        self.real, self.seconds = time.sleep, []
        patch = mock.patch.object(time, 'sleep', self)
        patch.start()
        test.addCleanup(patch.stop)

    def __call__(self, seconds):
        self.seconds.append(seconds)
        self.real(seconds)


class TheQuietTime(Case):
    def setUp(self):
        super().setUp()
        self.windows.programs[WORD] = 'notepad.exe'

    def test_no_fixed_wait_comes_before_it(self):
        slept = Slept(self)
        with mock.patch.object(input_simulation, 'CLIPBOARD_RESTORE_DELAY', THE_FIXED_WAIT):
            self.assertIsNone(self.type()[1])
        self.assertEqual((self.pasted, self.windows.text()), (['NEW'], 'OLD'))
        self.assertNotIn(THE_FIXED_WAIT, slept.seconds)

    def test_it_is_waited_for_after_the_reader(self):
        # the lower bound: a program may read again a moment later
        closed, back = [], []

        def on_v():
            self.pasted.append(self.windows.paste(WORD))
            closed.append(time.monotonic())
        self.on_v = on_v
        self.windows.on_change = lambda: self.windows.text() == 'OLD' and back.append(time.monotonic())
        self.assertIsNone(self.type()[1])
        self.finish()
        self.assertGreaterEqual(back[-1] - closed[0], win_clipboard.QUIET_S - 0.02)     # (the clock's own steps)

    def test_a_second_reading_begins_it_anew(self):
        closed, back = [], []

        def twice():
            for pause in (0, 0.25):
                time.sleep(pause)
                self.pasted.append(self.windows.paste(WORD))
                closed.append(time.monotonic())

        def on_v():
            self.threads.append(input_simulation.threading.Thread(target=twice))
            self.threads[-1].start()
        self.on_v = on_v
        self.windows.on_change = lambda: self.windows.text() == 'OLD' and back.append(time.monotonic())
        with mock.patch.multiple(win_clipboard, QUIET_S=1.0, QUIET_TIMEOUT_S=RETURNS_WITHIN_S / 2):
            self.assertIsNone(self.type()[1])
            self.finish()
        self.assertEqual(self.pasted, ['NEW', 'NEW'])
        self.assertGreaterEqual(back[-1] - closed[1], 1.0 - 0.02)

    def test_a_reader_that_was_through_long_ago_is_not_waited_for_again(self):
        loan = self.clipboard.lend('NEW')
        loan.key_is_next(WORD)
        self.assertEqual(self.windows.paste(WORD), 'NEW')
        time.sleep(win_clipboard.QUIET_S + 0.1)
        slept = Slept(self)
        self.assertEqual(loan.wait_read(RETURNS_WITHIN_S), win_clipboard.READ)
        self.assertLess(sum(slept.seconds), win_clipboard.QUIET_S / 2)
        loan.give_back()


LONG_S = 6.0            # a quiet time that no computer reaches by standing still for a moment
CLOCK_S = 0.02          # the clock's own steps


class Timed(Case):
    """`read_at`: when each reading was over; `back_after()`: how long after the last one the old content was back."""

    def setUp(self):
        super().setUp()
        self.read_at, self.back_at = [], []
        self.windows.on_change = lambda: self.windows.text() == 'OLD' and self.back_at.append(time.monotonic())

    def reads(self, *steps):
        """After the key each (seconds, window, named) reads the clipboard, one behind the other."""
        def run():
            for seconds, window, named in steps:
                time.sleep(seconds)
                text = self.windows.paste(window, named=named, open_for=0.05)
                self.read_at.append(time.monotonic())
                if window == WORD:
                    self.pasted.append(text)

        def on_v():
            self.threads.append(threading.Thread(target=run))
            self.threads[-1].start()
        self.on_v = on_v

    def back_after(self):
        self.assertIsNone(self.type()[1])
        self.finish()
        self.assertEqual(self.windows.text(), 'OLD')
        self.assertLessEqual(set(self.pasted), {'NEW'})
        return self.back_at[-1] - self.read_at[-1]


class TheNextDictation(Timed):
    """The typing worker takes the next text from its queue as soon as the paste returns. A page that has not pasted by
    then gets the next text twice, and the first one is missing. So a paste returns only CLIPBOARD_RESTORE_DELAY after
    the keys when nobody can tell whether the program in front has read, as in 0.4.0."""

    DELAY_S = 1.5           # in place of 0.4 s: room for a computer that stands still for a moment

    def setUp(self):
        super().setUp()
        patch = mock.patch.object(input_simulation, 'CLIPBOARD_RESTORE_DELAY', self.DELAY_S)
        patch.start()
        self.addCleanup(patch.stop)

    def test_a_page_that_pastes_a_moment_after_the_key(self):
        self.windows.classes[WORD] = 'Chrome_WidgetWin_1'
        self.reads((0.01, WORD, False), (0.25, WORD, False))
        for text in ('first', 'second'):
            self.assertIsNone(self.type(text)[1])
        self.finish()
        self.assertEqual((self.pasted, self.windows.text()), (['first', 'first', 'second', 'second'], 'OLD'))

    def returns_after(self, meanwhile):
        """How long after V the paste returns; `meanwhile()` happens at V."""
        downs = []

        def on_v():
            downs.append(time.monotonic())
            meanwhile()
        self.on_v = on_v
        self.type()
        returned = time.monotonic()
        self.finish()
        return returned - downs[0]

    def test_whoever_took_the_text_when_it_was_not_the_program_in_front(self):
        for named in (False, True):
            with self.subTest(named=named), \
                    mock.patch.object(input_simulation, 'WINDOWS_READ_TIMEOUT_S', 0.1):
                self.assertGreaterEqual(self.returns_after(lambda: self.windows.paste(MANAGER, named=named)),
                                        self.DELAY_S - CLOCK_S)

    def test_a_remote_viewer(self):
        self.windows.programs[WORD] = 'vncviewer.exe'
        with mock.patch.object(input_simulation, 'WINDOWS_VIEWER_DELAY_S', 0.05):
            self.assertGreaterEqual(self.returns_after(lambda: None), self.DELAY_S - CLOCK_S)

    def test_an_old_content_that_is_lost(self):
        def meanwhile():
            self.sim._route._loan.saved.lose()
            self.windows.paste(WORD, named=False)
        with mock.patch.object(error_log, 'report', lambda error, stage: None):
            self.assertGreaterEqual(self.returns_after(meanwhile), self.DELAY_S - CLOCK_S)

    def test_a_program_that_gave_its_name_is_not_waited_for_so_long(self):
        self.windows.programs[WORD] = 'notepad.exe'
        with mock.patch.object(input_simulation, 'CLIPBOARD_RESTORE_DELAY', LONG_S):
            self.assertLess(self.returns_after(lambda: self.windows.paste(WORD)), LONG_S)


class WhoReadsAgain(Timed):
    """A program that gives its name, and is known to read twice, does not get the old content sooner than in 0.4.0."""

    def test_not_sooner_than_in_0_4_0(self):
        # there: V and Ctrl were let go, then 0.4 s, and then 0.4 s in which nobody had the clipboard open
        self.assertGreaterEqual(win_clipboard.QUIET_LONG_S, 0.8)
        self.assertGreater(win_clipboard.QUIET_TIMEOUT_S, win_clipboard.QUIET_LONG_S)
        for hold in (0.05, 0.2):            # the default, and the longest that can be chosen
            with self.subTest(hold=hold), mock.patch.object(input_simulation, 'paste_key_hold_s', lambda: hold):
                ups = []
                self.sim.keyboard.release.side_effect = lambda key: ups.append(time.monotonic())
                self.on_v = lambda: self.windows.paste(WORD)        # at V, long before the keys are up
                self.sim.keyboard.press.side_effect = lambda key: key == 'v' and self.on_v()
                self.assertIsNone(self.type()[1])
                self.finish()
                self.assertGreaterEqual(self.back_at[-1] - ups[-1], 0.8 - CLOCK_S)

    def test_who_does_and_who_does_not(self):
        for program, kind, inside, again in (
                ('WINWORD.EXE', 'OpusApp', None, True), ('outlook.exe', 'rctrl_renwnd32', None, True),
                ('chrome.exe', 'Chrome_WidgetWin_1', None, True),       # up to Chromium 146
                ('host.exe', 'HwndWrapper', 'Chrome_WidgetWin_0', True),    # Chromium in another program's window
                ('firefox.exe', 'MozillaWindowClass', None, False), ('notepad.exe', 'Notepad', 'Edit', False)):
            with self.subTest(program), \
                    mock.patch.multiple(win_clipboard, QUIET_LONG_S=LONG_S, QUIET_TIMEOUT_S=LONG_S + 2):
                self.read_at.clear(), self.back_at.clear()
                self.windows.programs.update({WORD: program, 8: program})
                self.windows.classes = {WORD: kind, 8: inside}
                self.windows.inside = {WORD: [8]} if inside else {}
                self.reads((0, WORD, True))
                after = self.back_after()
                (self.assertGreaterEqual if again else self.assertLess)(after, LONG_S - 0.05 - CLOCK_S)


class AnElectronApp(Timed):
    """It gives no name either, but it reads only when the page pastes: resources\\app.asar beside the program tells it from a
    browser. Everybody else without a name waits for the limit, as in 0.4.0."""

    read_timeout_s = RETURNS_WITHIN_S / 2       # (a page of another program than an Electron app waits so long)
    ARCHIVE = 'C:\\Programs\\resources\\app.asar'

    def setUp(self):
        super().setUp()
        self.windows.programs[WORD] = 'Claude.exe'
        self.windows.classes[WORD] = 'Chrome_WidgetWin_1'
        self.windows.files = {self.ARCHIVE}

    def test_a_second_after_its_reading(self):
        self.reads((0.01, WORD, False))
        after = self.back_after()
        self.assertGreaterEqual(after, 1.0 - 0.05 - CLOCK_S)        # (it counts from the asking, 0.05 s before)
        self.assertLess(after, self.read_timeout_s / 2)

    def test_a_page_that_is_held_up_reads_later_and_only_then_it_begins(self):
        self.reads((1.5, WORD, False))
        self.assertGreaterEqual(self.back_after(), 1.0 - 0.05 - CLOCK_S)

    def test_a_look_under_its_own_name_begins_it_anew(self):
        self.reads((0.01, WORD, False), (0.6, WORD, True))
        self.assertGreaterEqual(self.back_after(), 1.0 - CLOCK_S)

    def waits_for_the_limit(self, *steps):
        with mock.patch.object(input_simulation, 'WINDOWS_READ_TIMEOUT_S', 2.0):
            self.reads(*steps or [(0.01, WORD, False)])
            self.assertGreaterEqual(self.back_after(), 2.0 - 0.05 - CLOCK_S)

    def test_a_browser_has_no_such_file(self):
        self.windows.files = set()
        self.waits_for_the_limit()

    def test_nor_when_only_one_of_the_programs_in_the_window_has_it(self):
        # a browser's window inside that of an Electron app may read at the key
        self.windows.inside[WORD] = [8]
        self.windows.programs[8] = 'other\\msedgewebview2.exe'
        self.waits_for_the_limit()

    def test_a_folder_that_cannot_be_looked_into(self):
        def refused(_name):
            raise OSError
        self.windows.is_file = refused
        self.waits_for_the_limit()

    def test_a_manager_that_took_the_text_is_not_the_app(self):
        self.waits_for_the_limit((0.01, MANAGER, True))

    def test_nor_is_one_without_a_name_that_asked_before_the_key(self):
        # that one asks for every new text, so it can be the one that was served after the key
        def look():
            self.windows.on_change = None
            self.threads.append(threading.Thread(target=self.windows.paste, args=(MANAGER,), kwargs={'named': False}))
            self.threads[-1].start()
            self.threads[-1].join()
        noted = self.windows.on_change

        def first():
            look()
            self.windows.on_change = noted
        self.windows.on_change = first
        self.waits_for_the_limit()

    def test_the_file_is_looked_for_once_and_not_by_who_pastes(self):
        looked, real = [], self.windows.is_file

        def is_file(name):
            looked.append((name, threading.current_thread().name))
            return real(name)
        self.windows.is_file = is_file
        for _ in range(2):
            self.reads((0.01, WORD, False))
            self.back_after()
        self.assertEqual(looked, [(self.ARCHIVE, 'clipboard-later')])

    def test_a_correction_on_the_gui_thread(self):
        looked, real = [], self.windows.is_file
        self.windows.is_file = lambda name: looked.append(threading.current_thread()) or real(name)
        self.reads((0.01, WORD, False))
        self.sim.typewrite('NEW')
        self.finish()
        self.assertEqual((self.pasted, self.windows.text()), (['NEW'], 'OLD'))
        self.assertGreaterEqual(self.back_at[-1] - self.read_at[-1], 1.0 - 0.05 - CLOCK_S)
        self.assertEqual(len(looked), 1)
        self.assertNotIn(threading.main_thread(), looked)

    def test_a_second_paste_right_after_the_first(self):
        self.reads((0.01, WORD, False))
        self.assertIsNone(self.type('first')[1])
        self.assertEqual(self.windows.text(), 'first', 'control: it still waits')
        self.reads((0.01, WORD, False))
        self.assertIsNone(self.type('second')[1])
        self.finish()
        self.assertEqual((self.pasted, self.windows.text()), (['first', 'second'], 'OLD'))
        self.assertGreaterEqual(self.back_at[0] - self.read_at[1], 1.0 - 0.05 - CLOCK_S, 'not by the first one')

    def test_what_the_user_copies_within_the_second_stays(self):
        self.reads((0.01, WORD, False))
        self.assertIsNone(self.type()[1])
        assert_within(self, lambda: self.read_at, 'the app has read the text')
        self.windows.copy('COPIED')
        self.finish()
        self.assertEqual((self.pasted, self.windows.text(), self.back_at), (['NEW'], 'COPIED', []))

    def test_one_that_never_reads_keeps_the_text(self):
        self.on_v = lambda: None
        with mock.patch.object(input_simulation, 'WINDOWS_READ_TIMEOUT_S', 0.05):
            self.assertIsInstance(self.type()[1], input_simulation.PasteNotRead)
        self.assertEqual(self.windows.text(), 'NEW')

    def test_the_program_ends_within_the_second(self):
        self.reads((0.01, WORD, False))
        self.assertIsNone(self.type()[1])
        self.assertEqual(self.back_at, [], 'control: it still waits')
        with mock.patch.object(input_simulation, 'WINDOWS_LEAVE_S', RETURNS_WITHIN_S):
            self.sim._route.leave()
        self.assertEqual((self.pasted, self.windows.text(), self.windows.left_behind()), (['NEW'], 'OLD', set()))
        self.assertGreaterEqual(self.back_at[-1] - self.read_at[-1], 1.0 - 0.05 - CLOCK_S)


class NobodyKnowsWhetherItIsThrough(Timed):
    read_timeout_s = 0.5

    def test_the_quiet_time_comes_after_the_limit(self):
        # it may read again at any time; whoever reads in the last moment of the limit is not disturbed
        self.reads((0.01, WORD, False))
        with mock.patch.multiple(win_clipboard, QUIET_S=1.0, QUIET_TIMEOUT_S=3.0):
            self.assertGreaterEqual(self.back_after(), 0.5 + 1.0 - 0.05 - CLOCK_S)


class TheLogLine(Case):
    """One line for each paste: programs by their file name, and numbers. Nothing of a text, no title of a window."""

    def line(self):
        self.finish()
        lines = [line for line in self.printed if line.startswith('Clipboard: ')]
        self.assertEqual(len(lines), 1, f'one line for the paste, in {self.printed}')
        line = lines[0]
        for secret in ('NEW', 'OLD', 'COPIED'):
            self.assertNotIn(secret, line)
        return line

    def test_who_read_it_and_when_the_old_content_was_back(self):
        self.windows.programs[WORD] = 'WINWORD.EXE'
        self.assertIsNone(self.type()[1])
        line = self.line()
        self.assertRegex(line, r'read by winword\.exe \d+ ms after the key')
        at, back = (int(number) for number in re.findall(r'(\d+) ms', line)[:2])
        self.assertIn('the old content is back', line)
        self.assertGreater(back, at)

    def test_one_that_gives_no_name(self):
        self.on_v = lambda: self.pasted.append(self.windows.paste(WORD, named=False))
        with mock.patch.object(input_simulation, 'WINDOWS_READ_TIMEOUT_S', 0.1):
            self.assertIsNone(self.type()[1])
            line = self.line()
        self.assertRegex(line, r'read by a program without a name \d+ ms after the key')
        self.assertIn('the key went to winword.exe', line)

    def test_a_target_that_nobody_knows(self):
        self.windows.programs[WORD] = None
        self.assertIsNone(self.type()[1])
        self.assertNotIn('the key went to', self.line())

    def test_who_was_refused_before_the_key(self):
        def rdpclip():
            self.windows.on_change = None
            self.threads.append(input_simulation.threading.Thread(target=self.windows.paste, args=(RDPCLIP,)))
            self.threads[-1].start()
        self.windows.on_change = rdpclip
        self.assertIsNone(self.type()[1])
        self.assertIn('rdpclip.exe asked before the key', self.line())

    def test_nobody(self):
        self.on_v = lambda: None
        with mock.patch.object(input_simulation, 'WINDOWS_READ_TIMEOUT_S', 0.05):
            self.assertIsInstance(self.type()[1], input_simulation.PasteNotRead)
        line = self.line()
        self.assertIn('nobody read it', line)
        self.assertIn('the text stays on the clipboard', line)

    def test_something_newer(self):
        def on_v():
            self.pasted.append(self.windows.paste(WORD))
            self.windows.copy('COPIED')
        self.on_v = on_v
        self.assertIsNone(self.type()[1])
        self.assertIn('something newer is on the clipboard', self.line())

    def test_something_newer_before_anybody_read(self):
        # copied by the user; and by a program that changes the clipboard all the time (Loan.crowded)
        for crowded in (False, True):
            with self.subTest(crowded=crowded), \
                    mock.patch.object(input_simulation, 'WINDOWS_READ_TIMEOUT_S', 0.05), \
                    mock.patch.object(win_clipboard.Loan, 'pause_before_key',
                                      lambda loan, hold: setattr(loan, 'crowded', crowded)):
                self.printed.clear()
                self.on_v = lambda: self.windows.copy('COPIED')
                self.assertEqual(isinstance(self.type()[1], input_simulation.ClipboardBusy), crowded)
                line = self.line()
                self.assertIn('nobody read it', line)
                self.assertIn('something newer is on the clipboard', line)
                self.assertNotIn('the old content is back', line)

    def test_a_remote_viewer(self):
        self.windows.programs[WORD] = 'vncviewer.exe'
        self.on_v = lambda: None                # (it has read the text before the key)
        with mock.patch.object(input_simulation, 'WINDOWS_VIEWER_DELAY_S', 0.05):
            self.assertIsNone(self.type()[1])
            line = self.line()
        self.assertIn('the key went to vncviewer.exe; given to a remote viewer', line)
        self.assertRegex(line, r'the old content is back after \d+ ms')

    def test_an_old_content_that_is_lost(self):
        rtf = 0xC001

        def not_kept():
            self.sim._route._loan.saved.lose()

        def not_taken_back():
            self.windows.refused = {rtf}
        for lose in (not_kept, not_taken_back):
            with self.subTest(lose.__name__), \
                    mock.patch.object(error_log, 'report', lambda error, stage: None):
                self.printed.clear()
                self.windows.refused = set()
                self.windows.copy_all({rtf: b'OLD'}, {rtf: 'Rich Text Format'})

                def on_v():
                    self.pasted.append(self.windows.paste(WORD))
                    lose()
                self.on_v = on_v
                self.assertIsNone(self.type()[1])
                line = self.line()
                self.assertIn('the text stays on the clipboard', line)
                self.assertNotIn('the old content is back', line)
                self.assertEqual(self.windows.text(), 'NEW')

    def test_a_manager_that_took_it(self):
        self.on_v = lambda: self.windows.paste(MANAGER)
        self.windows.programs[MANAGER] = 'ditto.exe'
        with mock.patch.object(input_simulation, 'WINDOWS_READ_TIMEOUT_S', 0.05):
            self.assertIsNone(self.type()[1])
            self.assertRegex(self.line(), r'read by ditto\.exe \d+ ms after the key')


if __name__ == '__main__':
    unittest.main()
