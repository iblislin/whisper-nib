# Copyright 2026 Iblis Lin <iblis@apache.org>
# SPDX-License-Identifier: Apache-2.0
"""
#289: a correction goes into the window that the text of ITS entry went to, not into that of the newest one.
When that window is closed, or nobody knows it, nothing is pasted: the text is on the clipboard, and the
user is told.

The real correction window, its history files, correction_paste.py and InputSimulator; the desktop is made
up: windows are numbers, and the keys go to the Rig of tests/test_replace_paste.py. All texts are made up.

Run: QT_QPA_PLATFORM=offscreen ~/venv/whisper-nib-314/bin/python -m unittest tests.test_entry_window
"""
import os
import sys
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import sandboxed  # noqa: E402,F401
import shutil
import subprocess
import tempfile
import unittest
from types import SimpleNamespace
from unittest import mock

REPO = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(REPO, 'src'))
sys.path.insert(0, os.path.join(REPO, 'tests'))
os.environ.setdefault('QT_QPA_PLATFORM', 'offscreen')

import numpy as np  # noqa: E402
from PySide6.QtWidgets import QApplication, QWidget  # noqa: E402

APP = QApplication.instance() or QApplication(sys.argv)

from test_correction_popup import FakeStream  # noqa: E402
from test_replace_paste import BACKSPACE, PASTE, FakeClock, Rig  # noqa: E402,F401
from wait_support import assert_within  # noqa: E402
from widget_support import close_and_delete  # noqa: E402
import test_paste_target as paste_target  # noqa: E402
from whispernib import debug_trace, error_log, input_simulation, main, result_thread  # noqa: E402
from whispernib import transcription as tr  # noqa: E402
from whispernib.audio_player import AudioPlayer  # noqa: E402
from whispernib.correction_paste import paste_correction  # noqa: E402
from whispernib.ui import correction_panel as cpn  # noqa: E402
from whispernib.ui import correction_popup as cp  # noqa: E402

# Windows of other programs. Offscreen our own windows are numbered 1, 2, 3 ... through the whole run: with '111' here
# the popup of a late test had that number itself, and was taken for the window in front.
A, B, C = '900000111', '900000222', '900000333'


def wav(number):
    return f'20261225-0900{number:02d}-000.wav'


class Case(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.tmp = tmp.name
        self.rig = Rig(self, FakeClock())
        self.windows = {A: (10, 'editor'), B: (20, 'mail'), C: (30, 'browser')}
        self.stubborn = set()           # windows that do not come to the front
        self.pasted = []                # (the window in front, the text) at each paste key
        self.rig.on_run = self.key
        for patch in (
                mock.patch.dict(os.environ, {cpn.RECORDINGS_DIR_ENV: self.tmp,
                                             'APPDATA': os.path.join(self.tmp, 'appdata')}),
                mock.patch.object(cp, 'active_window_id', lambda: self.rig.active),
                mock.patch.object(input_simulation, 'activate_window', self.activate),
                mock.patch.object(input_simulation, 'window_exists', lambda window: window in self.windows),
                mock.patch.object(input_simulation, 'window_identity', self.windows.get, create=True)):
            patch.start()
            self.addCleanup(patch.stop)
        self.popup = cp.CorrectionPopup(player=AudioPlayer(
            stream_factory=lambda *a, **k: FakeStream(16000, 1, None)))
        self.addCleanup(close_and_delete, self.popup)
        self.corrections, self.reported = 0, []
        self.popup.paste_requested.connect(self.paste)

    def activate(self, window):
        if window in self.windows and window not in self.stubborn:
            self.rig.active = window

    def key(self, argv):
        if argv == PASTE:
            self.pasted.append((self.rig.active, self.on_the_clipboard()))

    def on_the_clipboard(self):
        return next(text for kind, text in reversed(self.rig.events) if kind == 'copy')

    def paste(self, text, target):
        try:
            paste_correction(self.rig.sim, text, target, self.popup.submission, False, self.rig.announce,
                             self.rig.refusals.append)
        except (input_simulation.PasteNotSent, input_simulation.TargetWindowGone) as error:
            self.reported.append(error_log.classify(error))     # (main.py hands it to error_log.report)
        self.corrections += 1

    def dictate(self, number, text, window):
        """A recording that began with `window` in front, was written down, and was pasted there."""
        sim = self.rig.sim
        self.rig.active = window
        sim.remember_target_window()
        sim.entry_windows.note(wav(number), window=sim.window_of_this_take())
        self.written(number, text)
        sim.typewrite(text)
        self.rig.clock.advance(1.0)
        self.rig.events.clear()
        self.pasted.clear()

    def written(self, number, text):
        with open(os.path.join(self.tmp, 'index.tsv'), 'a', encoding='utf-8') as index:
            index.write(f'{wav(number)}\t1.50\t{text}\n')

    def correct(self, row, text, verified=False):
        """Choose the entry in `row` of the open window (0: the newest), type `text`, and send it."""
        self.popup.panel.list.setCurrentRow(row)
        self.popup.edit.setPlainText(text)
        self.popup._last_submit = 0.0
        count = self.corrections
        self.popup.submit(verified)
        assert_within(self, lambda: self.corrections == count + 1, 'the correction to be handed on')


class AnOlderEntry(Case):
    def test_goes_into_its_own_window(self):
        self.dictate(1, 'one', A)
        self.dictate(2, 'two', B)
        self.popup.open_popup()
        self.correct(1, 'one, corrected')
        self.assertEqual(self.pasted, [(A, 'one, corrected')])

    def test_two_corrections_in_both_orders(self):
        self.dictate(1, 'one', A)
        self.dictate(2, 'two', B)
        self.popup.open_popup()
        for rows in ((1, 0), (0, 1)):
            with self.subTest(rows=rows):
                self.pasted.clear()
                for row in rows:
                    self.correct(row, f'corrected {row}')
                window = {1: A, 0: B}
                self.assertEqual(self.pasted, [(window[row], f'corrected {row}') for row in rows])

    def test_two_entries_in_the_same_window(self):
        self.dictate(1, 'one', A)
        self.dictate(2, 'two', A)
        self.popup.open_popup()
        self.correct(1, 'one, corrected')
        self.correct(0, 'two, corrected')
        self.assertEqual(self.pasted, [(A, 'one, corrected'), (A, 'two, corrected')])

    def test_deletes_nothing_with_shift_enter(self):
        self.dictate(1, 'one', A)
        self.dictate(2, 'two', B)
        self.popup.open_popup()
        self.correct(1, 'one, corrected', verified=True)
        self.assertEqual(self.pasted, [(A, 'one, corrected')])
        self.assertEqual([event for event in self.rig.events if event[0] == 'run'], [('run', PASTE)])
        self.assertIn('not-newest-row', self.rig.messages[0])

    def test_is_at_the_top_when_the_newest_one_was_deleted(self):
        self.dictate(1, 'one', A)
        self.dictate(2, 'two', B)
        os.remove(os.path.join(self.tmp, 'index.tsv'))
        self.written(1, 'one')
        self.popup.open_popup()
        self.correct(0, 'one, corrected')
        self.assertEqual(self.pasted, [(A, 'one, corrected')])

    def test_is_at_the_top_when_the_newest_one_was_not_kept(self):
        self.dictate(1, 'one', A)
        self.rig.sim.entry_windows.note(None, window=input_simulation.EntryWindow(B, self.windows[B]))
        self.rig.active = B
        self.popup.open_popup()
        self.correct(0, 'one, corrected')
        self.assertEqual(self.pasted, [(A, 'one, corrected')])

    def test_a_continuous_recording_and_one_segment_of_it(self):
        with open(os.path.join(self.tmp, 'sessions.tsv'), 'w', encoding='utf-8') as sessions:
            for number in (1, 2):
                self.dictate(number, f'part {number} ', A)
                sessions.write(f'{wav(number)}\t20261225-090000-000\t{number}\t\n')
        self.dictate(3, 'later', B)
        self.popup.open_popup()
        row = self.popup.panel._row_of_entry(1)
        self.correct(row, 'part two')
        self.popup.panel._last_submit = 0.0
        self.popup.panel.submit(only_this=True)
        assert_within(self, lambda: self.corrections == 2, 'the segment')
        self.assertEqual([window for window, _text in self.pasted], [A, A])
        self.assertEqual([text.split() for _window, text in self.pasted],
                         [['part', '1', 'part', 'two'], ['part', 'two']])


class NothingToSay(Case):
    def test_the_clipboard_is_left_alone(self):
        # a continuous recording whose segments are all marked "no speech", from before the restart
        paste_correction(self.rig.sim, '', B, cp.Submission(False, 0, 'x', 'a session', 2, False, wav(1)), True,
                         self.rig.announce)
        self.assertEqual((self.rig.events, self.rig.messages), ([], []))


class TheNewestEntryIsAsItWas(Case):
    def setUp(self):
        super().setUp()
        self.dictate(1, 'one', A)
        self.dictate(2, 'two', B)

    def test_shift_enter_replaces_its_text(self):
        self.popup.open_popup()
        self.correct(0, 'corrected', verified=True)
        erase = ['xdotool', 'key', '--clearmodifiers', '--repeat', '3', '--delay', '8', 'BackSpace']
        self.assertEqual([argv for kind, argv in self.rig.events if kind == 'run'], [erase, PASTE])
        self.assertEqual((self.pasted, self.rig.messages),
                         ([(B, 'corrected')], ['[replaced] replaced 3 chars']))

    def test_opened_from_another_window_it_goes_there(self):
        self.rig.active = C
        self.popup.open_popup()
        self.correct(0, 'corrected')
        self.assertEqual(self.pasted, [(C, 'corrected')])

    def test_dictated_while_the_window_was_open_it_goes_into_its_own(self):
        # what the window was opened for is older than the entry
        self.popup.open_popup()
        self.dictate(3, 'three', C)
        self.popup.refresh()
        self.correct(0, 'corrected', verified=True)
        self.assertEqual(self.pasted, [(C, 'corrected')])
        self.assertEqual(self.rig.messages, ['[replaced] replaced 5 chars'])
        # and when the user comes back with the hotkey from another window, that one counts again
        self.rig.active = A
        with mock.patch.object(self.popup, 'isActiveWindow', lambda: False):
            self.popup.toggle()
        self.pasted.clear()
        self.correct(0, 'again')
        self.assertEqual(self.pasted, [(A, 'again')])

    def test_where_no_window_has_a_name(self):
        nameless = input_simulation.EntryWindow(None, None)
        self.rig.sim.entry_windows.note(wav(3), window=nameless)
        self.written(3, 'three')
        self.popup.open_popup()
        self.popup._prev = None
        self.rig.active = C
        self.correct(0, 'corrected')
        self.assertEqual(self.pasted, [(C, 'corrected')])


class OpenedOverAWindowOfOurs(Case):
    """#519: Win+Q with our main window in front. Nobody chose that window for the text: it took the correction's
    Ctrl+V, had no text box for it, and what the user had copied was gone. The text goes where the entry was
    dictated."""

    def setUp(self):
        super().setUp()
        self.ours = QWidget()
        self.addCleanup(close_and_delete, self.ours)
        self.ours.show()
        self.our_window = str(int(self.ours.winId()))
        self.windows[self.our_window] = (os.getpid(), 'ours')

    def test_the_newest_entry_goes_into_its_own_window(self):
        for verified in (False, True):
            with self.subTest(verified=verified):
                self.dictate(1 + verified, 'one', A)
                self.rig.active = self.our_window
                self.popup.open_popup()
                self.correct(0, 'corrected', verified)
                self.assertEqual(self.pasted, [(A, 'corrected')])
                self.popup.close()

    def test_also_when_the_hotkey_comes_from_there_while_it_is_open(self):
        self.dictate(1, 'one', A)
        self.rig.active = C
        self.popup.open_popup()
        self.rig.active = self.our_window
        with mock.patch.object(self.popup, 'isActiveWindow', lambda: False):
            self.popup.toggle()
        self.correct(0, 'corrected')
        self.assertEqual(self.pasted, [(A, 'corrected')])
        self.rig.active = C             # the control: a window that the user can mean
        with mock.patch.object(self.popup, 'isActiveWindow', lambda: False):
            self.popup.toggle()
        self.pasted.clear()
        self.correct(0, 'again')
        self.assertEqual(self.pasted, [(C, 'again')])

    def test_enter_that_pastes_an_unchanged_text_again_goes_there_too(self):
        """There is no hotkey of its own for that: it is Enter in this window, each time anew."""
        self.dictate(1, 'one', A)
        for text in ('one', 'one', 'corrected', 'corrected'):
            self.rig.active = self.our_window       # the user is back in our window
            self.popup.open_popup()
            self.correct(0, text)
            self.popup.close()
        self.assertEqual(self.pasted, [(A, 'one'), (A, 'one'), (A, 'corrected'), (A, 'corrected')])

    def test_what_was_dictated_into_our_window_goes_back_there(self):
        self.dictate(1, 'one', self.our_window)         # into a text box of ours
        self.popup.open_popup()
        self.correct(0, 'corrected')
        self.assertEqual(self.pasted, [(self.our_window, 'corrected')])

    def test_nothing_is_pasted_when_nobody_knows_where_it_was_dictated(self):
        self.written(1, 'from before the restart')
        self.rig.sim.entry_windows.note(wav(2), window=input_simulation.EntryWindow(None, None))
        self.written(2, 'the desktop did not name it')
        self.rig.active = self.our_window
        self.popup.open_popup()
        for row in (1, 0):
            with self.subTest(row=row):
                self.correct(row, 'corrected')
                self.assertEqual((self.pasted, self.on_the_clipboard()), ([], 'corrected'))
                self.assertEqual(self.reported, [('paste', 'window-unknown')])
                self.reported.clear()

    def test_a_hidden_window_of_ours_is_not_meant(self):
        self.ours.hide()
        self.dictate(1, 'one', A)
        self.rig.active = self.our_window       # the system has given its number to another program
        self.popup.open_popup()
        self.correct(0, 'corrected')
        self.assertEqual(self.pasted, [(self.our_window, 'corrected')])


class NothingIsPasted(Case):
    """The text is on the clipboard, no key goes out, and the user is told as for a dictation."""

    CLOSED, UNKNOWN, BEHIND = error_log.TARGET_GONE, 'window-unknown', 'another-window'

    def left_there(self, text, why):
        self.assertEqual(self.pasted, [])
        self.assertEqual([event for event in self.rig.events if event[0] == 'run'], [])
        self.assertEqual(self.on_the_clipboard(), text)
        self.assertEqual((self.reported, self.rig.messages), ([('paste', why)], []))
        self.reported.clear()

    def test_when_the_window_is_closed(self):
        self.dictate(1, 'one', A)
        self.dictate(2, 'two', B)
        del self.windows[A]
        self.popup.open_popup()
        for verified in (False, True):
            with self.subTest(verified=verified):
                self.rig.events.clear()
                self.rig.messages.clear()
                text = f'one, corrected {verified}'     # (Shift+Enter without a change pastes nothing, #519)
                self.correct(1, text, verified)
                self.left_there(text, self.CLOSED)

    def test_when_the_entry_is_from_before_the_restart(self):
        self.written(1, 'one')
        self.written(2, 'two')
        self.rig.active = C
        self.popup.open_popup()
        for row in (1, 0):              # the newest one too: the window in front has nothing to do with it
            with self.subTest(row=row):
                self.rig.events.clear()
                self.rig.messages.clear()
                self.correct(row, 'corrected')
                self.left_there('corrected', self.UNKNOWN)

    def test_when_the_platform_did_not_name_the_window(self):
        # a native window in a Wayland session
        self.rig.sim.entry_windows.note(wav(1), window=input_simulation.EntryWindow(None, None))
        self.written(1, 'one')
        self.dictate(2, 'two', B)
        self.popup.open_popup()
        self.correct(1, 'corrected')
        self.left_there('corrected', self.UNKNOWN)

    def test_when_another_window_has_its_number_now(self):
        self.dictate(1, 'one', A)
        self.dictate(2, 'two', B)
        self.popup.open_popup()
        for process, kind in ((99, 'editor'), (10, 'another class')):
            with self.subTest(process=process, kind=kind):
                self.windows[A] = process, kind
                self.rig.events.clear()
                self.rig.messages.clear()
                self.correct(1, 'corrected')
                self.left_there('corrected', self.CLOSED)

    def test_when_the_window_of_the_newest_one_is_closed(self):
        # opened from the tray: the window comes from the entry, not from the user
        self.dictate(1, 'one', A)
        self.dictate(2, 'two', B)
        del self.windows[B]
        self.rig.active = C
        self.popup.open_popup(B)
        self.correct(0, 'corrected')
        self.left_there('corrected', self.CLOSED)

    def test_when_the_window_does_not_come_to_the_front(self):
        self.dictate(1, 'one', A)
        self.dictate(2, 'two', B)
        self.stubborn.add(A)
        self.popup.open_popup()
        self.rig.sim._type_with_pynput = lambda text, delay, window: self.pasted.append((self.rig.active, text))
        for method in ('clipboard', 'pynput'):
            with self.subTest(method=method):
                self.rig.sim.input_method = method
                self.rig.events.clear()
                self.rig.messages.clear()
                self.correct(1, 'corrected')
                self.left_there('corrected', self.BEHIND)
        self.stubborn.clear()
        self.correct(1, 'corrected')
        self.assertEqual(self.pasted, [(A, 'corrected')], 'control: the same with a window that does')

    def test_nor_is_it_typed_in_a_wayland_session(self):
        # there only the windows of X11 programs have a name, and #353 leaves the session out
        sim, typed = self.rig.sim, []
        sim.input_method, sim._type_with_pynput = 'pynput', lambda text, delay, window: typed.append((self.rig.active, text))
        self.rig.active = B
        self.stubborn.add(A)
        self.assertIsInstance(sim.route, input_simulation.X11Route)     # (chosen now: there is no compositor here)
        with mock.patch.object(input_simulation.wayland_session, 'is_wayland', lambda: True), \
                mock.patch.object(input_simulation, 'blocked_reason', lambda: None):
            own = input_simulation.EntryWindow(A, self.windows[A])
            with self.assertRaises(input_simulation.PasteNotSent) as raised:
                sim.typewrite('corrected', target=A, only_there=own)
            self.assertEqual(raised.exception.paste_blocked, input_simulation.ANOTHER_WINDOW)
            self.assertEqual((typed, self.on_the_clipboard()), ([], 'corrected'))
            self.stubborn.clear()
            sim.typewrite('corrected', target=A, only_there=own)
        self.assertEqual(typed, [(A, 'corrected')], 'control')

    def test_nor_is_it_pasted_in_a_wayland_session(self):
        sim, own = self.rig.sim, input_simulation.EntryWindow(A, self.windows[A])
        self.rig.active = B
        self.stubborn.add(A)
        route = mock.Mock(wraps=sim.route)
        route.press_paste = mock.Mock(return_value=(True, 0, None))
        sim._route = route
        with mock.patch.object(input_simulation.wayland_session, 'is_wayland', lambda: True), \
                mock.patch.object(input_simulation, 'blocked_reason', lambda: None):
            with self.assertRaises(input_simulation.PasteNotSent) as raised:
                sim.typewrite('corrected', target=A, only_there=own)
            self.assertEqual(raised.exception.paste_blocked, input_simulation.ANOTHER_WINDOW)
            route.press_paste.assert_not_called()
            self.stubborn.clear()
            sim.typewrite('corrected', target=A, only_there=own)
        route.press_paste.assert_called_once()


class AReplay(Case):
    def test_leaves_the_clipboard_alone(self):
        # `--replay` pastes nothing beside the program that is in use; its entries have no window
        self.written(1, 'one')
        replay = debug_trace.Replay(SimpleNamespace(input_simulator=self.rig.sim), 'no.wav')
        self.addCleanup(setattr, debug_trace, '_typing_mode', debug_trace._typing_mode)
        with mock.patch.dict(os.environ), mock.patch.object(debug_trace, 'say'):
            replay._suppress_side_effects()
        self.popup.open_popup()
        self.correct(0, 'corrected')
        self.assertEqual((self.rig.events, replay.suppressed), ([], 1))


PROGRAM = '''
import sys
from Xlib import X, display
d = display.Display()
window = d.screen().root.create_window(0, 0, 50, 50, 0, X.CopyFromParent)
if sys.argv[1]:
    window.set_wm_class(sys.argv[1], sys.argv[1])
d.sync()
print('window', window.id, flush=True)
sys.stdin.readline()
window.destroy()
d.sync()
print('closed', 0, flush=True)
sys.stdin.readline()
'''


@unittest.skipUnless(sys.platform.startswith('linux') and shutil.which('Xvfb'), 'needs Xvfb')
class WhichWindowItIsOnX11(unittest.TestCase):
    """window_identity() at a real X server of its own, never the user's display."""

    @classmethod
    def setUpClass(cls):
        read, write = os.pipe()
        cls.server = subprocess.Popen(
            ['Xvfb', '-displayfd', str(write), '-screen', '0', '200x200x24', '-nolisten', 'tcp', '-noreset'],
            pass_fds=[write], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        os.close(write)
        with os.fdopen(read) as pipe:
            cls.name = f':{int(pipe.readline())}'
        cls.addClassCleanup(cls.server.wait)
        cls.addClassCleanup(cls.server.kill)

    def setUp(self):
        patch = mock.patch.dict(os.environ, {'DISPLAY': self.name})
        patch.start()
        self.addCleanup(patch.stop)

    def program(self, kind):
        """Another program with one window. (the process, the window's number)"""
        process = subprocess.Popen([sys.executable, '-c', PROGRAM, kind], stdin=subprocess.PIPE,
                                   stdout=subprocess.PIPE, text=True)
        self.addCleanup(self.end, process)
        return process, self.answer(process, 'window')

    @staticmethod
    def answer(process, word):
        for line in process.stdout:         # (python-xlib may print a warning first)
            if line.startswith(word):
                return line.split()[1]

    @staticmethod
    def end(process):
        process.kill()
        process.wait()
        process.stdin.close()
        process.stdout.close()

    def test_the_process_and_the_class(self):
        for kind in ('Editor', ''):
            process, window = self.program(kind)
            self.assertEqual(input_simulation.window_identity(window), (process.pid, kind.lower()))

    def test_a_closed_window_of_a_program_that_still_runs(self):
        process, window = self.program('Editor')
        process.stdin.write('\n')
        process.stdin.flush()
        self.answer(process, 'closed')
        self.assertIsNone(input_simulation.window_identity(window))

    def test_the_next_program_gets_the_same_number(self):
        first, window = self.program('Editor')
        before = input_simulation.EntryWindow(window, input_simulation.window_identity(window))
        self.assertEqual(before.identity, (first.pid, 'editor'))
        first.kill()
        first.wait()
        assert_within(self, lambda: input_simulation.window_identity(window) is None, 'the server to clean up')
        second, again = self.program('Editor')
        self.assertEqual(again, window, 'control: the server gives the number again')
        self.assertEqual(input_simulation.window_identity(again), (second.pid, 'editor'))
        self.assertNotEqual(input_simulation.window_identity(again), before.identity)

    def test_nobody_can_tell(self):
        for window in (None, '', 'no number'):
            self.assertIsNone(input_simulation.window_identity(window))
        with mock.patch.dict(os.environ, {'DISPLAY': ':no-such-display'}):
            self.assertIsNone(input_simulation.window_identity('1'))


class WhichWindowItIsOnWindows(unittest.TestCase):
    """The same with a user32 that is played."""

    def test_the_process_and_the_class(self):
        processes = {7: 1234}

        class User32:
            @staticmethod
            def GetWindowThreadProcessId(window, process):
                process._obj.value = processes.get(window, 0)
                return 1 if window in processes else 0

            @staticmethod
            def GetClassNameW(window, name, _length):
                name.value = 'Notepad'
        with mock.patch.object(input_simulation.sys, 'platform', 'win32'), \
                mock.patch.object(input_simulation, '_user32', User32):
            self.assertEqual(input_simulation.window_identity('7'), (1234, 'notepad'))
            self.assertIsNone(input_simulation.window_identity('8'))


class TheRecorderSaysWhichFile(paste_target.Case):
    """main.py, the real recorders and the typing worker: each file name gets the window of ITS recording,
    although the next one has begun in another window before the first is written down."""

    def setUp(self):
        super().setUp()
        self.names = [wav(number) for number in range(1, 9)]
        for target, name, value in (
                (result_thread, 'transcribe', self.transcribed),
                (main, 'ContinuousRecorder', self.new_session),
                (main, '_mic_session', lambda *arguments: None)):
            patch = mock.patch.object(target, name, value)
            patch.start()
            self.addCleanup(patch.stop)

    def new_session(self, model):
        recorder = paste_target.Session(model)
        recorder.segments = len(self.texts)
        self.recorders.append(recorder)
        return recorder

    def transcribed(self, audio, model, **kept):
        text = self.texts.pop(0)()
        kept['on_saved'](self.names.pop(0), True)
        return text

    def window(self, number):
        return self.sim.entry_windows.get(wav(number))

    def test_two_dictations(self):
        self.dictate('one', A)
        self.dictate('two', B)
        self.until_pasted(2)
        self.assertEqual([self.window(1), self.window(2)], [(A, ('made of', A)), (B, ('made of', B))])

    def test_every_segment_of_a_session(self):
        self.settings['recording_mode'] = 'continuous'
        for window in (A, B):
            self.front = window
            self.texts += [lambda: 'said ', lambda: 'more ']
            self.press()
            self.assertTrue(self.recorders[-1].wait(paste_target.WITHIN_S * 1000))
        self.until_pasted(2)
        self.assertEqual([self.window(number).window for number in (1, 2, 3, 4)], [A, A, B, B])


class TheNameIsToldBeforeTheRow(unittest.TestCase):
    """The real transcribe(): who sees the row in index.tsv finds the window too."""

    def transcribe(self, text='said', keep=-1, save=lambda *a: wav(1)):
        happened = []
        settings = {'save_recordings': keep, 'use_api': False}
        with mock.patch.object(tr.ConfigManager, 'get_config_value', lambda *keys: settings.get(keys[-1])), \
                mock.patch.object(tr, 'save_recording', save), mock.patch.object(tr, '_say'), \
                mock.patch.object(tr, 'log_recording', lambda name, *rest: happened.append(('row', name))), \
                mock.patch.object(tr, 'transcribe_local', lambda *a, **k: text), \
                mock.patch.object(tr, 'post_process_transcription', lambda raw: raw):
            tr.transcribe(np.zeros(1600, dtype=np.int16),
                          on_saved=lambda name, has_text: happened.append(('told', name)))
            self.assertTrue(tr.finish_recordings(20))
        return happened

    def test_a_dictation(self):
        self.assertEqual(self.transcribe(), [('told', wav(1)), ('row', wav(1))])

    def test_one_without_words_is_no_entry(self):
        self.assertEqual(self.transcribe(' '), [('row', wav(1))])

    def test_one_that_is_not_kept_is_no_entry_but_it_is_the_newest(self):
        self.assertEqual(self.transcribe(keep=0), [('told', None)])

        def full(*_arguments):
            raise OSError('disk full')
        self.assertEqual(self.transcribe(save=full), [('told', None)])


if __name__ == '__main__':
    unittest.main()
