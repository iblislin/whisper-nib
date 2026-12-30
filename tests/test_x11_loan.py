# Copyright 2026 Iblis Lin <iblis@apache.org>
# SPDX-License-Identifier: Apache-2.0
"""
#263: a paste on X11 against a real X server of its own (Xvfb), never the user's display. The program in
front (Program) is a window of another process that asks for the clipboard some time after the paste key,
as one that is busy does; it must get the dictated text, and the user's old clipboard goes back only then.

The whole route is used: InputSimulator, xclip, xdotool's key.

Run:  python -m unittest tests.test_x11_loan -v      (needs Xvfb, xclip and xdotool)
"""
import os
import sys
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import sandboxed  # noqa: E402,F401
import ast
import contextlib
import shutil
import signal
import subprocess
import threading
import time
import unittest
from unittest import mock

REPO = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(REPO, 'src'))
os.environ.setdefault('QT_QPA_PLATFORM', 'offscreen')

import fake_x11_keys  # noqa: E402
import x11_user  # noqa: E402
from wait_support import assert_within, sleep_pump, wait_for  # noqa: E402
from whispernib import input_simulation as sim_mod  # noqa: E402
from whispernib import x11_clipboard, x11_loan  # noqa: E402
from whispernib.input_simulation import (ClipboardNotKept, InputSimulator, PasteNotRead,  # noqa: E402
                                            PasteOvertaken)
from whispernib.utils import ConfigManager  # noqa: E402

OLD, NEW, NEXT = 'what the user had', '口述的文字 one', '口述的文字 two'
LONG_S = 20             # a wait that ends by what it waits for, never by this
REAL_GUARD_S = x11_loan.GUARD_S         # (Case switches it off)

# `program.py DELAY...`: a window with the focus. The n-th Ctrl+V asks for the text after the n-th delay
# (the last one holds for all later ones; "never": not at all) and prints what came, as one repr a line.
# With --twice it also asks at once, each time. With --watch it has no window for keys: it reads after
# every change, as a clipboard manager does. With --echo DELAY it also takes the clipboard so long after
# each change to offer the same text, as a remote desktop client that syncs both ways does; --echo DELAY once: the
# first time only, and then it is an ordinary owner; --echo DELAY LATE: and hands it over only LATE seconds after it
# was asked, as on a busy computer (a word after LATE is printed when it is asked). With --refill it only reads, and
# takes the clipboard with the last text when nobody owns it any more, as seven clipboard managers do (#298). With
# --hang it owns the clipboard and answers nobody. With --again TEXT it owns it, never answers the first who asks,
# takes it anew 0.5 s later, and answers from then on. With --slow TEXT it owns it and needs 0.2 s for each answer.
# With --viewer it is the window of a remote computer, as Remmina's VNC (#299): it reads after every change and sends
# the text over, but not within 1 s after the last one it sent; Ctrl+V prints what has arrived there.
# With --proxy TEXT it has no window for keys, as Vim in tmux: at SIGUSR1 it reads, and then copies TEXT itself.
PROGRAM = r'''
import select, signal, subprocess, sys, time
from Xlib import X, XK, Xatom, display
from Xlib.protocol import event as events
from Xlib.ext import xfixes
d = display.Display()
root = d.screen().root
w = root.create_window(0, 0, 50, 50, 0, X.CopyFromParent, event_mask=X.KeyPressMask | X.StructureNotifyMask)
clipboard, utf8, prop = (d.intern_atom(n) for n in ('CLIPBOARD', 'UTF8_STRING', 'ANSWER'))
incr = d.intern_atom('INCR')
if sys.argv[1] == '--hang':
    w.set_selection_owner(clipboard, X.CurrentTime)
    d.sync()
    print('window', w.id, flush=True)
    time.sleep(1000)
echo, refill, held = sys.argv[1] == '--echo', sys.argv[1] == '--refill', None
once = echo and sys.argv[3:] == ['once']
late = float(sys.argv[3]) if echo and not once and len(sys.argv) > 3 else 0
viewer, sent_at = sys.argv[1] == '--viewer', time.monotonic() - 9
watch = echo or refill or viewer or sys.argv[1] == '--watch'
slow = sys.argv[1] == '--slow'
if slow or sys.argv[1] == '--again':
    w.set_selection_owner(clipboard, X.CurrentTime)
    d.sync()
    print('window', w.id, flush=True)
    ignored = slow
    while True:
        event = d.next_event()
        if event.type != X.SelectionRequest:
            continue
        if not ignored:
            ignored = True
            time.sleep(0.5)
            w.set_selection_owner(clipboard, X.CurrentTime)
            d.sync()
            continue
        if slow:
            time.sleep(0.2)
        targets, place = d.intern_atom('TARGETS'), event.property
        if event.target == targets:
            event.requestor.change_property(place, Xatom.ATOM, 32, [targets, utf8])
        else:
            event.requestor.change_property(place, utf8, 8, sys.argv[2].encode())
        event.requestor.send_event(events.SelectionNotify(
            time=event.time, requestor=event.requestor, selection=event.selection, target=event.target,
            property=place))
        d.flush()
twice = sys.argv[1] == '--twice'
delays = [] if watch else sys.argv[2 if twice else 1:]


def take():
    value = w.get_full_property(prop, X.AnyPropertyType)
    w.delete_property(prop)
    d.flush()
    return value.property_type, value.value if isinstance(value.value, bytes) else b''


def paste():
    w.convert_selection(clipboard, utf8, prop, X.CurrentTime)
    while (event := d.next_event()).type != X.SelectionNotify:
        pass
    if not event.property:
        return 'refused'
    w.change_attributes(event_mask=X.KeyPressMask | X.PropertyChangeMask)
    kind, data = take()
    if kind == incr:
        data = b''
        while True:
            event = d.next_event()
            if event.type == X.PropertyNotify and event.atom == prop and event.state == X.PropertyNewValue:
                piece = take()[1]
                if not piece:
                    break
                data += piece
    w.change_attributes(event_mask=X.KeyPressMask)
    return data.decode()


if watch:
    d.xfixes_query_version()
    d.xfixes_select_selection_input(w, clipboard, xfixes.XFixesSetSelectionOwnerNotifyMask)
    d.sync()
proxy, told = sys.argv[1] == '--proxy', []
signal.signal(signal.SIGUSR1, lambda *_: told.append(True))
if viewer or not watch and not proxy:
    w.map()
    while d.next_event().type != X.MapNotify:
        pass
    w.set_input_focus(X.RevertToParent, X.CurrentTime)
    d.sync()
print('window', w.id, flush=True)
v = d.keysym_to_keycode(XK.XK_v)


def answer(request, text):
    targets, place = d.intern_atom('TARGETS'), request.property
    if request.target == targets:
        request.requestor.change_property(place, Xatom.ATOM, 32, [targets, utf8])
    elif request.target == utf8:
        request.requestor.change_property(place, utf8, 8, text)
    else:
        place = X.NONE
    request.requestor.send_event(events.SelectionNotify(
        time=request.time, requestor=request.requestor, selection=request.selection, target=request.target,
        property=place))
    d.flush()


if proxy:
    while not told:
        time.sleep(0.01)
    print(repr(paste()), flush=True)
    held = sys.argv[2]
    w.set_selection_owner(clipboard, X.CurrentTime)
    d.sync()

while True:
    event = d.next_event()
    if watch and event.type == d.extension_event.SetSelectionOwnerNotify[0]:
        if echo:
            time.sleep(float(sys.argv[2]))
            if d.get_selection_owner(clipboard) in (w, X.NONE):
                continue
        elif refill and d.get_selection_owner(clipboard) in (w, X.NONE):
            if held is not None and d.get_selection_owner(clipboard) == X.NONE:
                w.set_selection_owner(clipboard, X.CurrentTime)
                print(repr('refilled'), flush=True)
            continue
        came = paste()
        if viewer:
            if came != 'refused' and time.monotonic() - sent_at >= 1:
                held, sent_at = came, time.monotonic()
            continue
        print(repr(came), flush=True)
        if came == 'refused':      # there is no text to keep or to offer
            continue
        held = came
        if echo:
            w.set_selection_owner(clipboard, X.CurrentTime)
            watch = echo = not once
    elif event.type == X.SelectionRequest:
        if event.target == utf8:
            if len(sys.argv) > 4:
                print(repr(sys.argv[4]), flush=True)
            time.sleep(late)
        answer(event, held.encode())
    elif event.type == X.KeyPress and event.detail == v and event.state & X.ControlMask:
        if viewer:
            print(repr(held), flush=True)
            continue
        delay = delays.pop(0) if len(delays) > 1 else delays[0]
        if twice:
            print(repr(paste()), flush=True)
        if delay != 'never':
            time.sleep(float(delay))
            print(repr(paste()), flush=True)
'''


class Program:
    def __init__(self, test, *arguments):
        self.process = subprocess.Popen([sys.executable, '-c', PROGRAM, *arguments], text=True,
                                        stdout=subprocess.PIPE)
        # (python-xlib prints a warning first when the display has no key file)
        self.window = next((line.split()[1] for line in self.process.stdout if line.startswith('window')), '')
        self.pasted = []
        self._reader = threading.Thread(target=self._read)
        self._reader.start()
        test.addCleanup(self.end)
        test.assertTrue(self.window, 'the program started')

    def _read(self):
        for line in self.process.stdout:
            self.pasted.append(ast.literal_eval(line))

    def end(self):
        if self.process.returncode is not None:
            return
        self.process.kill()
        self.process.wait()
        self._reader.join()
        self.process.stdout.close()


@unittest.skipUnless(sys.platform.startswith('linux'), 'X11')
class Case(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        # not a skip: nobody would notice that the paste is not tested any more
        missing = [name for name in ('Xvfb', 'xclip', 'xdotool') if not shutil.which(name)]
        assert not missing, f'these tests need {missing}'
        read_end, write_end = os.pipe()
        cls.server = subprocess.Popen(['Xvfb', '-displayfd', str(write_end), '-screen', '0', '200x200x24',
                                       '-nolisten', 'tcp', '-noreset'], pass_fds=[write_end],
                                      stderr=subprocess.DEVNULL)
        os.close(write_end)
        with open(read_end) as pipe:
            number = pipe.readline().strip()
        cls.addClassCleanup(cls.server.wait)
        cls.addClassCleanup(cls.server.kill)
        assert number, 'Xvfb did not start'
        patch = mock.patch.dict(os.environ, {'DISPLAY': f':{number}', 'XAUTHORITY': os.devnull})
        patch.start()
        cls.addClassCleanup(patch.stop)

    def setUp(self):
        self.lines, self.reported = [], []
        for target, name, value in (
                (sim_mod, 'blocked_reason', lambda: None),
                (sim_mod, 'activate_window', lambda window: None),      # there is no window manager,
                (sim_mod, 'active_window_id', lambda: self.typist.target_window_id),    # so nobody tells this
                (sim_mod.wayland_session, 'is_wayland', lambda: False),
                (sim_mod, '_x11_clipboard', x11_loan.Clipboard()),
                (x11_loan, 'GUARD_S', 0),       # (only the tests of it wait for a late echo)
                (InputSimulator, '_report_paste', lambda _typist, error: self.reported.append(error)),
                (ConfigManager, 'get_config_value', lambda *keys: {'input_method': 'clipboard'}.get(keys[-1], 0)),
                (ConfigManager, 'console_print', self.lines.append)):
            patch = mock.patch.object(target, name, value)
            patch.start()
            self.addCleanup(patch.stop)
        self.addCleanup(self.end_the_tools)
        self.addCleanup(self.join)
        self.copy(OLD)
        self.typist = InputSimulator()

    @staticmethod
    def end_the_tools():
        """One that is late would copy into the next test."""
        while sim_mod._tools:
            tool = sim_mod._tools.pop()
            tool.kill()
            tool.wait()

    def join(self):
        for thread in threading.enumerate():
            if thread.name == 'clipboard-later':
                thread.join(LONG_S)

    def copy(self, text, *arguments):
        """The user copies something in another program."""
        x11_user.copy(self, text, *arguments)

    def empty(self):
        """Nobody owns the clipboard any more."""
        other = x11_loan.X11(lambda _target, _process: None, lambda: None)
        self.assertTrue(other.let_go(other.now()))
        other.close()
        self.assertIsNone(x11_user.owner_of())

    @staticmethod
    def on_the_clipboard():
        return subprocess.run(['xclip', '-selection', 'clipboard', '-o'], capture_output=True,
                              timeout=LONG_S).stdout.decode()

    def paste(self, program, text=NEW):
        """On a thread that is not the GUI's, as a dictation is."""
        self.typist.target_window_id = program.window
        thread = threading.Thread(target=self.typist.typewrite, args=(text,))
        thread.start()
        thread.join(LONG_S)
        self.assertFalse(thread.is_alive())

    def within(self, condition, what):
        assert_within(self, condition, what, pump=sleep_pump)

    def verdicts(self):
        return [line for line in self.lines if line.startswith('Clipboard:')]

    def stand_still(self, seconds):
        """The program that has the clipboard answers nobody for so long, as on a busy computer."""
        owner = x11_user.owner_of()
        os.kill(owner, signal.SIGSTOP)
        later = threading.Timer(seconds, os.kill, (owner, signal.SIGCONT))
        later.start()
        self.addCleanup(later.join)

    def echoed_before_the_key(self):
        """The key waits until another program has the clipboard, on a busy computer too: so our text is put
        there a second time, right before the key."""
        return mock.patch.object(sim_mod.X11Route, 'settle', lambda _route: self.within(
            lambda: sim_mod._x11_clipboard.loan() is None, 'the echo'))


class WhatTheProgramGets(Case):
    def slow(self, delay):
        program = Program(self, delay)
        self.paste(program)
        self.within(lambda: program.pasted, 'the paste')
        self.assertEqual(program.pasted, [NEW])
        self.join()
        self.assertEqual(self.on_the_clipboard(), OLD)
        self.assertEqual(self.reported, [])
        [line] = self.verdicts()
        self.assertRegex(line, r'^Clipboard: read by python[\d.]* at \d+ ms; the old content is back, \d+ ms ')
        self.assertGreaterEqual(int(line.split(' at ')[1].split()[0]), float(delay) * 1000)

    def test_after_0_1_s(self):
        self.slow('0.1')

    def test_after_0_6_s_which_is_more_than_the_old_fixed_wait(self):
        self.slow('0.6')

    def test_after_2_s(self):
        self.slow('2')

    def test_never(self):
        program = Program(self, 'never')
        with mock.patch.object(sim_mod, 'X11_READ_TIMEOUT_S', 0.8):
            self.paste(program)
            self.join()
        self.assertEqual([type(error) for error in self.reported], [PasteNotRead])
        self.assertEqual(self.on_the_clipboard(), NEW)
        self.assertIn('nobody read it; the text stays', self.verdicts()[0])
        # what goes back after the next paste is the user's, not the last dictation
        self.paste(Program(self, '0'), NEXT)
        self.join()
        self.assertEqual(self.on_the_clipboard(), OLD)

    def test_a_large_text_goes_in_pieces(self):
        text = '長' * 400_000
        program = Program(self, '0.6')
        self.paste(program, text)
        self.within(lambda: program.pasted, 'the paste')
        self.assertTrue(program.pasted == [text])
        self.join()
        self.assertEqual(self.on_the_clipboard(), OLD)


class OtherReaders(Case):
    def test_a_manager_that_asks_first_is_no_proof(self):
        manager = Program(self, '--watch')
        program = Program(self, '1')
        self.paste(program)
        self.within(lambda: program.pasted, 'the paste')
        self.assertEqual(program.pasted, [NEW])
        self.join()
        self.assertEqual(manager.pasted[0], NEW, 'control: it did read')
        self.assertEqual(self.on_the_clipboard(), OLD)
        self.within(lambda: OLD in manager.pasted, 'the manager to be told of the old text')
        self.assertIn('Clipboard: read by', self.verdicts()[0])

    def test_nor_when_it_is_the_only_one(self):
        manager, program = Program(self, '--watch'), Program(self, 'never')
        with mock.patch.object(sim_mod, 'X11_READ_TIMEOUT_S', 0.8):
            self.paste(program)
            self.join()
        self.assertEqual(manager.pasted, [NEW])
        self.assertEqual([type(error) for error in self.reported], [PasteNotRead])

    def test_a_stranger_after_the_key_is_not_sure_and_nothing_is_reported(self):
        program = Program(self, 'never')
        with mock.patch.object(sim_mod, 'X11_READ_TIMEOUT_S', 1.5):
            self.paste(program)
            self.assertEqual(self.on_the_clipboard(), NEW)      # xclip, as a program in a terminal does
            self.join()
        self.assertEqual((self.reported, self.on_the_clipboard()), ([], OLD))
        self.assertRegex(self.verdicts()[0], 'perhaps read .xclip at .* the old content is back')

    def test_known_managers_need_not_ask_before_the_key(self):
        program = Program(self, 'never')
        with mock.patch.object(sim_mod, 'X11_READ_TIMEOUT_S', 1.0), \
                mock.patch.object(x11_loan, 'MANAGERS', {'xclip'}):
            self.paste(program)
            self.assertEqual(self.on_the_clipboard(), NEW)
            self.join()
        self.assertEqual([type(error) for error in self.reported], [PasteNotRead])

    def test_who_read_before_the_key(self):
        program, watcher, stranger = Program(self, 'never'), 2 ** 22 + 1, 2 ** 22 + 2      # (no such processes)
        for early, late, verdict in (([watcher], [watcher], x11_loan.UNREAD),
                                     ([watcher], [watcher, stranger], x11_loan.UNSURE),
                                     # it may paste what it has kept, and never ask again
                                     ([program.process.pid], [], x11_loan.UNSURE),
                                     ([program.process.pid], [program.process.pid], x11_loan.READ)):
            with self.subTest(early=len(early), late=len(late), verdict=verdict):
                loan = sim_mod._x11_clipboard.lend(NEW, OLD)
                for process in early:
                    loan.asked(process, True)
                loan.key_is_next(program.window)
                for process in late:
                    loan.asked(process, True)
                self.assertEqual(loan.verdict(), verdict)

    def test_who_read_it_before_the_key_and_again_when_it_was_put_there_a_second_time(self):
        program, watcher = Program(self, 'never'), 2 ** 22 + 1      # (no such process)
        for told, verdict in ((True, x11_loan.UNREAD), (False, x11_loan.UNSURE)):       # (False: the control)
            with self.subTest(told=told):
                before = sim_mod._x11_clipboard.lend(NEW, OLD)
                before.asked(watcher, True)
                loan = sim_mod._x11_clipboard.lend(NEW, OLD)
                if told:
                    loan.follows(before)
                loan.key_is_next(program.window)
                loan.asked(watcher, True)
                self.assertEqual(loan.verdict(), verdict)

    def test_the_target_that_read_only_the_first_offer_may_have_pasted_it(self):
        """A remote viewer in front, as Remmina, sends each new clipboard over at once and need not ask again:
        "nobody read it" would be a false message."""
        program = Program(self, 'never')
        for told, verdict in ((True, x11_loan.UNSURE), (False, x11_loan.UNREAD)):       # (False: the control)
            with self.subTest(told=told):
                before = sim_mod._x11_clipboard.lend(NEW, OLD)
                before.asked(program.process.pid, True)
                loan = sim_mod._x11_clipboard.lend(NEW, OLD)
                if told:
                    loan.follows(before)
                loan.key_is_next(program.window)
                self.assertEqual(loan.verdict(), verdict)

    def test_the_first_look_of_a_chromium_browser_is_not_the_paste(self):
        # it reads when Ctrl+V comes, and again when the page, which may be busy, pastes
        me = mock.patch.object(x11_loan, 'BROWSERS', {os.path.basename(os.path.realpath(sys.executable))})
        program = Program(self, '--twice', '1.2')
        with me:
            self.paste(program)
            self.within(lambda: len(program.pasted) == 2, 'both reads')
            self.join()
        self.assertEqual((program.pasted, self.on_the_clipboard()), ([NEW, NEW], OLD))
        self.assertGreaterEqual(int(self.verdicts()[0].split(' at ')[1].split()[0]), 1200, self.verdicts())
        # a page that does not paste: no message, and the old content comes back
        only_looks = Program(self, '0')
        with me, mock.patch.object(sim_mod, 'X11_READ_TIMEOUT_S', 0.8):
            self.paste(only_looks)
            self.join()
        self.assertEqual((self.reported, self.on_the_clipboard()), ([], OLD))
        self.assertIn('perhaps not pasted; the old content is back', self.verdicts()[1])

    def test_asking_which_types_there_are_is_not_reading(self):
        program = Program(self, 'never')
        with mock.patch.object(sim_mod, 'X11_READ_TIMEOUT_S', 1.0):
            self.paste(program)
            types = subprocess.run(['xclip', '-selection', 'clipboard', '-o', '-t', 'TARGETS'],
                                   capture_output=True, text=True).stdout.split()
            self.join()
        self.assertIn('UTF8_STRING', types)
        self.assertEqual([type(error) for error in self.reported], [PasteNotRead])


class TheWindowOfAnotherComputer(Case):
    """#299: Remmina's VNC sends each new clipboard over, but not within 1 s after the last one."""

    def setUp(self):
        super().setUp()
        self.viewer, self.manager = Program(self, '--viewer'), Program(self, '--watch')
        asked, settle, reads, settled = x11_loan.Loan.asked, sim_mod.X11Route.settle, [], []

        def note(loan, process, read):
            asked(loan, process, read)
            if read and process == self.viewer.process.pid:
                reads.append(loan)

        def until_it_has_read(route):       # (the pause alone is too short on a busy computer)
            settle(route)
            settled.append(route._loan)
            self.within(lambda: reads.count(route._loan) >= settled.count(route._loan), 'the window to read it')
        for target, name, value in ((x11_loan.Loan, 'asked', note), (sim_mod.X11Route, 'settle', until_it_has_read)):
            patch = mock.patch.object(target, name, value)
            patch.start()
            self.addCleanup(patch.stop)
        self.copy(OLD)
        self.within(lambda: OLD in self.manager.pasted, 'the others to have the old text')

    def test_a_dictation_right_after_a_copy(self):
        self.paste(self.viewer)
        self.within(lambda: self.viewer.pasted, 'the paste')
        self.join()
        self.assertEqual((self.viewer.pasted, self.reported), ([NEW], []))
        self.assertEqual(self.on_the_clipboard(), OLD)
        self.assertEqual(self.manager.pasted.count(NEW), 2, 'control: it was offered twice')

    def test_two_dictations_in_a_row(self):
        for number, text in enumerate((NEW, NEXT), 1):
            self.paste(self.viewer, text)
            self.within(lambda number=number: len(self.viewer.pasted) == number, 'the paste')
        self.join()
        self.assertEqual((self.viewer.pasted, self.reported), ([NEW, NEXT], []))
        self.assertEqual(self.on_the_clipboard(), OLD)

    def test_what_the_user_copies_while_it_waits_is_not_lost(self):
        def copy():
            self.within(lambda: NEW in self.manager.pasted, 'the first offer')
            self.copy('newer')
        with mock.patch.object(x11_loan, 'SENT_ON_S', 3.0):
            self.typist.target_window_id = self.viewer.window
            thread = threading.Thread(target=self.typist.typewrite, args=(NEW,))
            thread.start()
            copy()
            thread.join(LONG_S)
        self.join()
        self.assertEqual(self.on_the_clipboard(), 'newer')

    def test_no_other_program_waits(self):
        program = Program(self, '0')
        self.paste(program)
        self.within(lambda: program.pasted, 'the paste')
        self.join()
        self.assertEqual((program.pasted, self.on_the_clipboard()), ([NEW], OLD))
        self.within(lambda: self.manager.pasted[-1] == OLD, 'the manager to have the old text again')
        self.assertEqual(self.manager.pasted.count(NEW), 1)

    def test_nor_does_the_window_when_a_correction_comes(self):
        # (on the GUI's thread, which stands still meanwhile)
        self.typist.target_window_id = self.viewer.window
        self.typist.typewrite(NEW)
        self.join()
        self.assertEqual(self.manager.pasted.count(NEW), 1)


class MeanwhileSomethingElse(Case):
    def test_the_next_dictation_during_the_wait(self):
        program = Program(self, '1.5', '0')
        self.paste(program)
        self.assertEqual(program.pasted, [], 'control: it has not read the first yet')
        self.paste(program, NEXT)
        self.within(lambda: len(program.pasted) == 2, 'both pastes')
        self.assertEqual(program.pasted, [NEW, NEXT])
        self.join()
        self.assertEqual(self.on_the_clipboard(), OLD)
        self.assertEqual(self.reported, [])

    def test_the_next_one_does_not_wait_once_the_last_was_read(self):
        program = Program(self, '0')
        with mock.patch.object(x11_loan, 'QUIET_S', LONG_S), \
                mock.patch.object(x11_loan, 'QUIET_TIMEOUT_S', LONG_S):
            self.paste(program)
            self.within(lambda: program.pasted, 'the first paste')
            self.assertEqual(self.typist.route.read_selections(), OLD)
            self.paste(program, NEXT)       # paste() fails when it waits those 20 s
            self.within(lambda: len(program.pasted) == 2, 'both pastes')
            self.assertEqual(program.pasted, [NEW, NEXT])
            self.copy('newer')              # ends the wait
            self.join()

    def test_the_gui_waits_a_moment_for_the_last_one_and_then_sends_no_key(self):
        # #353: a correction. The tests run on the main thread
        self.paste(Program(self, 'never'))
        began = time.monotonic()
        self.assertEqual(self.typist.route.prepare(), sim_mod.PROGRAM_BUSY)
        self.assertLess(time.monotonic() - began, sim_mod.X11_READ_TIMEOUT_S)
        self.copy('newer')

    def test_and_goes_on_when_it_was_read(self):
        program = Program(self, '0.2')
        self.paste(program)
        self.assertIsNone(self.typist.route.prepare())
        self.assertEqual(program.pasted, [NEW])
        self.join()

    def test_copied_while_the_clipboard_is_being_read(self):
        # #353: after the old content was read and before our text takes its place, a few ms
        real, copies = sim_mod.read_clipboard_for_restore, ['newer', 'newest']

        def read():
            found = real()
            if copies:
                self.copy(copies.pop(0))
            return found
        program = Program(self, '0')
        with mock.patch.object(sim_mod, 'read_clipboard_for_restore', read):
            self.paste(program)
        self.join()
        self.assertEqual((program.pasted, self.on_the_clipboard()), ([NEW], 'newest'))

    def test_somebody_who_copies_every_time_does_not_stop_the_paste(self):
        real, count = sim_mod.read_clipboard_for_restore, []

        def read():
            found = real()
            count.append(1)
            self.copy(f'copy {len(count)}')
            return found
        program = Program(self, '0')
        with mock.patch.object(sim_mod, 'read_clipboard_for_restore', read):
            self.paste(program)
        self.join()
        self.assertEqual(program.pasted, [NEW])
        self.assertLess(len(count), 6)

    def test_what_the_user_copies_meanwhile_stays(self):
        self.paste(Program(self, 'never'))
        self.copy('newer')
        self.join()
        self.assertEqual(self.on_the_clipboard(), 'newer')
        self.assertEqual([type(error) for error in self.reported], [PasteOvertaken])     # #301
        self.assertIn('something newer is on the clipboard', self.verdicts()[0])

    def test_copied_once_the_text_was_read_brings_no_notice(self):
        program = Program(self, '0')
        with mock.patch.object(x11_loan, 'QUIET_S', LONG_S), mock.patch.object(x11_loan, 'QUIET_TIMEOUT_S', LONG_S):
            self.paste(program)
            self.within(lambda: program.pasted, 'the paste')
            self.copy('newer')
            self.join()
        self.assertEqual((self.on_the_clipboard(), self.reported), ('newer', []))

    def test_copied_while_the_key_could_not_be_sent(self):
        self.typist.target_window_id = Program(self, 'never').window

        def fails(_chord):
            self.copy('newer')
            self.within(lambda: sim_mod._x11_clipboard.loan() is None, 'us to hear of it')
            return False
        with mock.patch.object(sim_mod, '_press_with_xdotool', fails), self.assertRaises(PasteOvertaken):
            self.typist.typewrite(NEW)
        self.assertEqual(self.on_the_clipboard(), 'newer')

    def test_the_server_refuses_when_we_have_not_heard_of_it_yet(self):
        clipboard = sim_mod._x11_clipboard
        loan = clipboard.lend(NEW, OLD)
        self.copy('newer')
        with mock.patch.object(x11_loan.Clipboard, 'holds', lambda *_: True):
            self.assertFalse(loan.give_back())
        self.assertEqual(self.on_the_clipboard(), 'newer')

    def test_copied_between_our_text_and_the_key(self):
        def settle(_route):
            self.copy('newer')
            self.within(lambda: sim_mod._x11_clipboard.loan() is None, 'us to hear of it')
        program = Program(self, '0')
        with mock.patch.object(sim_mod.X11Route, 'settle', settle):
            self.paste(program)
        self.join()
        self.assertEqual((program.pasted, self.on_the_clipboard()), ([NEW], 'newer'))


class SomebodyEmptiesTheClipboard(Case):
    """#301: a password manager whose time is over, while the program in front is still busy."""

    def setUp(self):
        super().setUp()
        self.other = x11_loan.X11(lambda _target, _process: None, lambda: None)
        self.addCleanup(self.other.close)

    def clear(self):
        """Another client leaves the clipboard without an owner."""
        self.assertTrue(self.other.let_go(self.other.now()))

    def clear_and_wait(self, times):
        self.clear()
        self.within(lambda: sim_mod._x11_clipboard.last().emptied == times, 'the text to be there again')

    def test_a_slow_program_gets_the_text_all_the_same(self):
        program = Program(self, '1.5')
        self.paste(program)
        self.assertEqual(program.pasted, [], 'control: it has not read the text yet')
        self.clear_and_wait(1)
        self.within(lambda: program.pasted, 'the paste')
        self.join()
        self.assertEqual((program.pasted, self.reported), ([NEW], []))
        # what was to be removed (it may be the old content) does not come back
        self.assertEqual(self.on_the_clipboard(), '')
        self.assertIn('another program emptied the clipboard meanwhile', self.verdicts()[0])

    def test_nobody_reads_it(self):
        with mock.patch.object(sim_mod, 'X11_READ_TIMEOUT_S', 1.5):
            self.paste(Program(self, 'never'))
            self.clear_and_wait(1)
            self.join()
        self.assertEqual([type(error) for error in self.reported], [PasteNotRead])
        self.assertEqual(self.on_the_clipboard(), NEW)
        self.paste(Program(self, '0'), NEXT)
        self.join()
        self.assertEqual(self.on_the_clipboard(), '', 'neither the old content nor the dictation')

    def test_one_that_empties_it_again_and_again_is_not_fought(self):
        self.paste(Program(self, 'never'))
        for times in range(1, x11_loan.EMPTIED_TIMES + 1):
            self.clear_and_wait(times)
        self.clear()                        # ends the wait; the text is put there for the user once more
        self.join()
        self.assertEqual([type(error) for error in self.reported], [PasteNotRead])
        self.assertEqual(self.on_the_clipboard(), NEW)

    def test_it_empties_the_clipboard_of_a_program_that_had_echoed_the_text(self):
        real, seen = x11_loan.Clipboard.echo, []

        def echo(clipboard, loan, *given, **named):
            seen.append(real(clipboard, loan, *given, **named))
            return seen[-1]

        Program(self, '--echo', '0.05')
        with mock.patch.object(sim_mod, 'X11_READ_TIMEOUT_S', 2.5), self.echoed_before_the_key(), \
                mock.patch.object(x11_loan.Clipboard, 'echo', echo):
            self.paste(Program(self, 'never'))
            self.within(lambda: any(seen), 'the wait to know of the echo')
            self.clear_and_wait(1)
            self.join()
        self.assertEqual([type(error) for error in self.reported], [PasteNotRead])
        self.assertEqual(self.on_the_clipboard(), NEW)

    def a_manager_loses_our_text_after_the_key(self, how):
        """It has the clipboard with our text while the program in front is still busy, and then nobody has."""
        clipboard = sim_mod._x11_clipboard
        manager, program = Program(self, '--echo', '0'), Program(self, '1.5')
        self.paste(program)
        self.within(lambda: clipboard.last().key_at and clipboard.loan() is None, 'the manager to have our text')
        self.assertEqual(program.pasted, [], 'control: it has not read the text yet')
        how(manager)
        self.within(lambda: clipboard.last().emptied == 1, 'the text to be there again')
        manager.end()
        self.within(lambda: program.pasted, 'the paste')
        self.join()
        self.assertEqual((program.pasted, self.reported), ([NEW], []))

    def test_a_manager_that_only_ended_does_not_cost_the_old_content(self):
        self.a_manager_loses_our_text_after_the_key(Program.end)
        self.assertEqual(self.on_the_clipboard(), OLD)

    def test_what_was_emptied_does_not_come_back_with_a_manager_either(self):
        self.a_manager_loses_our_text_after_the_key(lambda _manager: self.clear())
        self.assertEqual(self.on_the_clipboard(), '')

    def test_nobody_waits_for_a_program_that_has_the_clipboard_no_more(self):
        # it took our text over and stands still. While we wait for its answer somebody empties the clipboard:
        # our text has to be there again before the program in front asks
        clipboard = sim_mod._x11_clipboard
        manager = Program(self, '--echo', '0.4', '30', 'asked')     # (0.4: after the key)
        program = Program(self, '1.5')
        self.paste(program)
        self.within(lambda: 'asked' in manager.pasted, 'the manager to be asked')
        self.assertIsNone(clipboard.loan(), 'control: it has the clipboard')
        self.assertEqual(program.pasted, [], 'control: it has not read the text yet')
        self.clear_and_wait(1)
        self.within(lambda: program.pasted, 'the paste')
        self.join()
        self.assertEqual((program.pasted, self.reported), ([NEW], []))

    def test_a_program_that_took_our_text_over_is_not_the_one_that_pasted(self):
        # as before, but the program in front got nothing: it asked while nobody had the clipboard (#302)
        clipboard = sim_mod._x11_clipboard
        manager = Program(self, '--echo', '0.4', '30', 'asked')
        with mock.patch.object(sim_mod, 'X11_READ_TIMEOUT_S', 2.5):
            self.paste(Program(self, 'never'))
            self.within(lambda: 'asked' in manager.pasted, 'the manager to be asked')
            loan = clipboard.last()
            self.assertIn(manager.process.pid, [process for process, _when in loan.readers], 'control: after the key')
            self.clear_and_wait(1)
            self.join()
        self.assertEqual([type(error) for error in self.reported], [PasteNotRead])
        self.assertEqual(self.on_the_clipboard(), NEW)

    def test_one_that_pasted_and_then_copied_something_else_took_nothing_over(self):
        # Vim in tmux: it reads for the program in front, and then copies what was replaced (#302)
        proxy = Program(self, '--proxy', 'copied')
        with mock.patch.object(sim_mod, 'X11_READ_TIMEOUT_S', 2.5):
            self.paste(Program(self, 'never'))
            self.clear_and_wait(1)
            proxy.process.send_signal(signal.SIGUSR1)
            self.join()
        self.assertEqual(proxy.pasted, [NEW], 'control: it pasted')
        self.assertEqual((self.reported, self.on_the_clipboard()), ([], 'copied'))

    def test_one_that_offers_our_text_and_was_emptied_pasted_nothing(self):
        # the control of the test above: a manager that read OUR text there and took it over is still found
        real, seen = x11_loan.Clipboard.echo, []

        def echo(clipboard, loan, *given, **named):
            seen.append(real(clipboard, loan, *given, **named))
            return seen[-1]

        Program(self, '--echo', '0.4', 'once')
        with mock.patch.object(sim_mod, 'X11_READ_TIMEOUT_S', 2.5), mock.patch.object(x11_loan.Clipboard, 'echo', echo):
            self.paste(Program(self, 'never'))
            self.within(lambda: any(seen), 'the wait to know of the echo')
            self.clear_and_wait(1)
            self.join()
        self.assertEqual([type(error) for error in self.reported], [PasteNotRead])
        self.assertEqual(self.on_the_clipboard(), NEW)

    def test_what_was_deleted_before_a_key_that_failed_is_said(self):
        window = self.typist.target_window_id = Program(self, 'never').window
        keys = []

        def newer():
            self.copy('newer')
            self.within(lambda: sim_mod._x11_clipboard.loan() is None, 'us to hear of it')

        for meanwhile, locks, reason in ((newer, False, sim_mod.PASTE_OVERTAKEN),
                                         (lambda: None, False, sim_mod.NO_PASTE_KEY),
                                         (lambda: None, True, sim_mod.SCREEN_LOCKED)):
            def press(chord, meanwhile=meanwhile):
                keys.append(chord)
                meanwhile()
                return False

            def blocked(locks=locks):
                return sim_mod.SCREEN_LOCKED if locks and keys else None

            keys.clear()
            with self.subTest(reason), mock.patch.object(sim_mod, '_press_with_xdotool', press), \
                    mock.patch.object(sim_mod.x11_keys, 'backspaces', fake_x11_keys.keyboard(
                        lambda _number: keys.append('BackSpace'), lambda: window)), \
                    mock.patch.object(sim_mod, 'active_window_id', lambda: window), \
                    mock.patch.object(sim_mod, 'blocked_reason', blocked):
                with self.assertRaises(sim_mod.PasteNotSent) as caught:
                    self.typist.typewrite(NEW, replace=sim_mod.ReplaceRequest(7, lambda: None, None))
                self.assertEqual(keys[0], 'BackSpace', 'control: something was deleted')
                self.assertEqual((caught.exception.paste_blocked, caught.exception.replaced), (reason, 7))

    def test_nothing_is_taken_from_somebody_who_copied(self):
        loan = sim_mod._x11_clipboard.lend(NEW, OLD)
        self.copy('newer')
        self.assertFalse(loan.take_again())
        with mock.patch.object(x11_loan.X11, 'owner', lambda _x: None):     # copied right after we looked
            moment = loan._api.now
            with mock.patch.object(loan._api, 'now', lambda: moment() - 1000):
                self.assertFalse(loan.take_again())
        self.assertEqual((self.on_the_clipboard(), loan.saved), ('newer', OLD))


class TheOldContent(Case):
    def test_what_cannot_be_read_is_said_and_the_text_stays(self):
        Program(self, '--hang')
        self.paste(Program(self, '0'))
        self.join()
        self.assertRegex(self.verdicts()[0],
                         'read by .* the old content was not kept: its owner gave no answer within 1 s')
        self.assertEqual([type(error) for error in self.reported], [ClipboardNotKept])
        self.assertEqual(self.on_the_clipboard(), NEW)
        # the user has been told once; the next paste does not take the last dictation for the user's
        self.paste(Program(self, '0'), NEXT)
        self.join()
        self.assertEqual((self.on_the_clipboard(), len(self.reported)), ('', 1))

    def test_an_empty_clipboard_is_empty_again(self):
        self.empty()
        self.paste(Program(self, '0.6'))
        self.join()
        self.assertEqual((self.on_the_clipboard(), self.reported), ('', []))
        self.assertIn('the clipboard is empty again', self.verdicts()[0])

    def test_the_word_lost_copied_as_a_text_goes_back(self):
        # the mark for "could not be kept" was the string 'lost': a copy of that word was not put back
        self.copy('lost')
        self.paste(Program(self, '0'))
        self.join()
        self.assertEqual((self.on_the_clipboard(), self.reported), ('lost', []))
        self.assertRegex(self.verdicts()[0], 'the old content is back')

    def test_a_picture_and_three_dictations(self):
        # the maintainer's: the second one took the first for the user's, and the third, slow to be read,
        # was pasted as the first
        picture = b'\x89PNG\r\n\xff' * 50_000
        self.copy(picture, '-t', 'image/png')
        program = Program(self, '0', '0', '0.6')
        for text in ('A', 'B', 'C'):
            self.paste(program, text)
        self.within(lambda: len(program.pasted) == 3, 'three pastes')
        self.assertEqual(program.pasted, ['A', 'B', 'C'])
        self.join()
        found = subprocess.run(['xclip', '-selection', 'clipboard', '-o', '-t', 'image/png'],
                               capture_output=True, timeout=LONG_S).stdout
        self.assertTrue(found == picture)
        self.assertEqual(self.reported, [])

    def test_its_owner_ends_during_the_paste(self):
        # it takes over what is there: OLD. (Not our text too: 18 of 450 runs ended with that taken and gone.)
        owner = Program(self, '--echo', '0', 'once')
        self.copy(OLD)
        self.within(lambda: owner.pasted, 'the owner to have it')

        def settle(_route):
            owner.end()
        with mock.patch.object(sim_mod.X11Route, 'settle', settle):
            self.paste(Program(self, '0'))
        self.join()
        self.assertEqual(self.on_the_clipboard(), OLD)

    def our_text_goes_with(self, manager, how):
        """A clipboard manager takes our text over before the key, and then nobody has the clipboard."""
        program = Program(self, '0')

        def settle(_route):
            self.within(lambda: sim_mod._x11_clipboard.loan() is None, 'the manager to have our text')
            how(manager)
            self.within(sim_mod._x11_clipboard.is_empty, 'an empty clipboard')
        with mock.patch.object(sim_mod.X11Route, 'settle', settle):
            self.paste(program)
        self.join()
        self.assertEqual((program.pasted, self.reported), ([NEW], []))

    def test_a_manager_that_ends_with_our_text_does_not_cost_the_old_content(self):
        # (the test before this one met it by chance on a busy computer, and found nothing on the clipboard)
        self.our_text_goes_with(Program(self, '--echo', '0'), Program.end)
        self.assertEqual(self.on_the_clipboard(), OLD)

    def test_a_manager_that_ends_and_somebody_who_copies_at_the_same_moment(self):
        # #301 and #353 together: the old content is taken from the loan before, and then something newer comes
        clipboard, saved = sim_mod._x11_clipboard, []
        real = clipboard.lend

        def lend(text, old, *more):
            saved.append(old)
            if len(saved) == 2:         # (the first is the paste's, the second right before the key)
                self.copy('newer')
            return real(text, old, *more)
        with mock.patch.object(clipboard, 'lend', lend):
            self.our_text_goes_with(Program(self, '--echo', '0'), Program.end)
        self.assertEqual(saved, [OLD, OLD, 'newer'], 'control: the manager had ended, and it was read again')
        self.assertEqual(self.on_the_clipboard(), 'newer')

    def test_what_somebody_emptied_on_purpose_does_not_come_back(self):
        # as test_a_slow_program_gets_the_text_all_the_same, before the key: OLD may be the password (#301)
        other = x11_loan.X11(lambda _target, _process: None, lambda: None)
        self.addCleanup(other.close)
        self.our_text_goes_with(Program(self, '--echo', '0'),
                                lambda _manager: self.assertTrue(other.let_go(other.now())))
        self.assertEqual(self.on_the_clipboard(), '')

    def test_how_the_clipboard_became_empty(self):
        clipboard = sim_mod._x11_clipboard
        clipboard.lend(NEW, None)
        other = x11_loan.X11(lambda _target, _process: None, lambda: None)
        content = x11_loan.text_content('another')
        for goes, ended in ((lambda: other.let_go(other.now()), False),
                            (lambda: (other.window.destroy(), other.display.sync()), True)):
            self.assertTrue(other.take(content, other.now()))
            self.assertFalse(clipboard.owner_ended(), 'somebody has it')
            goes()
            self.assertTrue(clipboard.is_empty())
            self.assertEqual(clipboard.owner_ended(), ended)
        other.close()
        self.copy('newer')
        self.assertFalse(clipboard.owner_ended())

    def test_xclip_does_not_work(self):
        real = subprocess.run

        def run(command, **named):
            return real(['false'] if command[0] == 'xclip' else command, **named)
        program = Program(self, '0')
        with mock.patch.object(sim_mod.subprocess, 'run', run):
            self.paste(program)
            self.join()
        self.assertEqual((program.pasted, self.on_the_clipboard()), ([NEW], OLD))

    def test_a_text_that_was_not_pasted_is_not_the_users_either(self):
        with mock.patch.object(sim_mod, 'blocked_reason', lambda: sim_mod.SCREEN_LOCKED):
            with self.assertRaises(sim_mod.PasteNotSent):
                self.typist.typewrite(NEW)
        self.assertEqual(self.on_the_clipboard(), NEW)
        self.paste(Program(self, '0'), NEXT)
        self.join()
        self.assertEqual(self.on_the_clipboard(), OLD)

    def test_no_line_has_a_text_in_it(self):
        self.paste(Program(self, '0'))
        self.join()
        self.assertEqual(len(self.lines), 2)
        for text in (OLD, NEW):
            self.assertNotIn(text, ''.join(self.lines))

    def test_a_key_that_was_not_sent(self):
        # #300: xdotool ends with an error, or is not there
        self.typist.target_window_id = Program(self, 'never').window
        real = subprocess.run
        for instead in (['false'], ['no-such-program-300']):
            def run(command, **named):
                return real(instead if command[:2] == ['xdotool', 'key'] else command, **named)
            with self.subTest(instead), mock.patch.object(sim_mod.subprocess, 'run', run):
                self.lines.clear()
                with self.assertRaises(sim_mod.PasteNotSent) as caught:
                    self.typist.typewrite(NEW)
                self.assertEqual(caught.exception.paste_blocked, sim_mod.NO_PASTE_KEY)
                self.join()
                self.assertEqual(self.on_the_clipboard(), NEW)
                self.assertIn('the key could not be sent', self.verdicts()[0])
        # what the user had comes back with the next paste
        self.paste(Program(self, '0'), NEXT)
        self.join()
        self.assertEqual((self.on_the_clipboard(), self.reported), (OLD, []))

    def a_server_that_stands_still(self):
        """In place of subprocess.run, and the event that lets it go on: xdotool has sent Ctrl+V when it is ended,
        but the server only reads that when it goes on, before it answers the xdotool that lifts the keys."""
        real, go_on = subprocess.run, threading.Event()
        self.addCleanup(go_on.set)

        def run(command, timeout=None, **named):
            if command[:2] == ['xdotool', 'key'] and not go_on.wait(timeout):
                raise subprocess.TimeoutExpired(command, timeout)
            if command[:2] == ['xdotool', 'keyup']:
                self.assertEqual(command[1:], ['keyup', 'v', 'keyup', 'Control_L', 'keyup', 'Control_R'])
                go_on.wait(LONG_S)
                real(['xdotool', 'key', 'ctrl+v'])
            return real(command, timeout=timeout, **named)
        return run, go_on

    def test_a_key_that_comes_late(self):
        """#405: the X server does not answer for longer than we wait. The user is told that the text may still
        come; it does, once, and never the old content or the next text in its place."""
        program = Program(self, '0.3')
        self.typist.target_window_id = program.window
        run, go_on = self.a_server_that_stands_still()

        def refused(text):
            with self.assertRaises(sim_mod.PasteNotSent) as caught:
                self.typist.typewrite(text)
            self.assertEqual(caught.exception.paste_blocked, sim_mod.PASTE_KEY_LATE)
            self.join()
            self.assertEqual((self.on_the_clipboard(), program.pasted), (text, []))
        with mock.patch.object(sim_mod.subprocess, 'run', run):
            with mock.patch.object(sim_mod, '_KEY_TIMEOUT_S', 0.3):
                refused(NEW)
                self.assertIn('the key may come later', self.verdicts()[0])
                refused(NEXT)               # no second key while the first one waits
            threading.Timer(0.5, go_on.set).start()
            self.paste(program, 'the third')    # (it waits until the late key has pasted)
        self.join()
        self.within(lambda: len(program.pasted) >= 2, f'both texts; the lines: {self.lines}')
        self.assertEqual(program.pasted, [NEXT, 'the third'])
        self.assertEqual((self.on_the_clipboard(), self.reported), (OLD, []))

    def test_the_program_ends_while_the_key_is_late(self):
        """Its text stays with a tool, so the late key does not paste the old content."""
        program = Program(self, '0')
        self.typist.target_window_id = program.window
        run, go_on = self.a_server_that_stands_still()
        with mock.patch.object(sim_mod.subprocess, 'run', run), mock.patch.object(sim_mod, '_KEY_TIMEOUT_S', 0.3):
            with self.assertRaises(sim_mod.PasteNotSent):
                self.typist.typewrite(NEW)
            self.typist.cleanup()
            self.within(lambda: x11_user.owner_of() != os.getpid(), 'the tool has the clipboard')
            go_on.set()
            self.within(lambda: program.pasted, 'the late paste')
        self.assertEqual(program.pasted, [NEW])

    def test_a_plain_text_goes_back_to_a_tool_that_stays(self):
        # a crash of ours costs nothing then
        self.paste(Program(self, '0'))
        self.join()
        clipboard = sim_mod._x11_clipboard
        self.assertIsNone(clipboard.loan(), 'the tool has it')
        with mock.patch.object(clipboard, '_lend', side_effect=OSError('gone')), \
                self.assertRaises(x11_loan.Busy):
            clipboard.lend('x', None)               # our connection ends
        clipboard._thread.join(LONG_S)
        self.assertEqual(self.on_the_clipboard(), OLD)

    def test_what_a_tool_cannot_hold_stays_with_us(self):
        saved = {'UTF8_STRING': ('UTF8_STRING', 8, b'x'), 'text/html': ('text/html', 8, b'<b>x</b>')}
        with mock.patch.object(sim_mod, 'read_clipboard_for_restore', lambda: saved), \
                mock.patch.object(sim_mod, '_start_a_tool') as start:
            self.paste(Program(self, '0'))
            self.join()
        start.assert_not_called()
        self.assertEqual(sim_mod._x11_clipboard.loan().content, saved)

    def test_the_next_paste_waits_until_the_tool_has_it(self):
        clipboard, order = sim_mod._x11_clipboard, []
        loan = clipboard.lend(NEW, OLD)
        loan.give_back()

        def slow_tool(text):
            thread = threading.Thread(target=lambda: (clipboard.lend(NEXT, OLD), order.append('lent')))
            thread.start()
            self.addCleanup(thread.join)
            time.sleep(0.2)                         # time in which the other thread could go on
            order.append('tool')
            return sim_mod._start_a_tool(text)
        self.assertTrue(clipboard.hand_over(loan, slow_tool))
        self.within(lambda: len(order) == 2, 'both')
        self.assertEqual((order, self.on_the_clipboard()), (['tool', 'lent'], NEXT))

    def late_tool(self, seconds):
        """_start_a_tool() on a computer that is so busy."""
        def start(text):
            tool = subprocess.Popen(['sh', '-c', f'sleep {seconds}; exec xclip -selection clipboard -i -quiet'],
                                    stdin=subprocess.PIPE, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                                    start_new_session=True)
            with tool.stdin as pipe:
                pipe.write(text.encode())
            self.addCleanup(tool.wait)
            self.addCleanup(tool.kill)
            self.tools.append(tool)
            return tool
        self.tools = []
        return start

    def test_a_tool_that_is_late_does_not_take_the_next_text_away(self):
        clipboard = sim_mod._x11_clipboard
        loan = clipboard.lend(NEW, OLD)
        loan.give_back()
        with mock.patch.object(x11_loan, 'ANSWER_S', 0.3):
            self.assertFalse(clipboard.hand_over(loan, self.late_tool(0.6)))
        self.assertEqual(self.on_the_clipboard(), OLD, 'we go on')
        self.assertIsNotNone(self.tools[0].poll(), 'it is ended before anybody goes on')
        clipboard.lend(NEXT, OLD)
        # the control: one that nobody ends comes after its time
        loose = self.late_tool(0.6)('late')
        self.within(lambda: x11_user.owner_of() == loose.pid, 'a tool nobody ends to take the clipboard')

    def test_a_tool_that_somebody_was_faster_than_is_ended(self):
        clipboard = sim_mod._x11_clipboard
        loan = clipboard.lend(NEW, OLD)
        loan.give_back()
        start = self.late_tool(5)

        def and_the_user_copies(text):
            tool = start(text)
            self.copy('newer')
            return tool
        self.assertFalse(clipboard.hand_over(loan, and_the_user_copies))
        self.assertIsNotNone(self.tools[0].poll())
        self.assertEqual(self.on_the_clipboard(), 'newer')

    def test_a_tool_that_gets_it_at_the_very_end(self):
        clipboard = sim_mod._x11_clipboard
        loan = clipboard.lend(NEW, OLD)
        loan.give_back()

        def start(text):
            tool = sim_mod._start_a_tool(text)
            self.within(lambda: x11_user.owner_of() == tool.pid, 'the tool to have it')
            return tool
        with mock.patch.object(clipboard, '_ask', self.first_answer(clipboard, os.getpid())):
            self.assertFalse(clipboard.hand_over(loan, start))
        self.assertEqual(self.on_the_clipboard(), OLD, 'not empty')
        self.assertIsNotNone(clipboard.loan(), 'we have it again')

    @staticmethod
    def first_answer(clipboard, owner):
        """The first look still finds `owner`, and then the tool is ended."""
        real, asked = clipboard._ask, []

        def ask(work, *arguments):
            if not asked:
                asked.append(1)
                sim_mod._tools[-1].kill()
                sim_mod._tools[-1].wait()
                return owner
            return real(work, *arguments)
        return ask

    def test_a_tool_that_fails_or_is_not_there(self):
        clipboard = sim_mod._x11_clipboard
        for start in (lambda text: None,
                      lambda text: subprocess.Popen(['false'], stdout=subprocess.DEVNULL)):
            loan = clipboard.lend(NEW, OLD)
            loan.give_back()
            self.assertFalse(clipboard.hand_over(loan, start))
            self.assertEqual((clipboard.loan(), self.on_the_clipboard()), (loan, OLD))
        with mock.patch.object(sim_mod.shutil, 'which', lambda name: None):
            self.assertIsNone(sim_mod._start_a_tool('x'))

    def test_when_the_program_ends_a_tool_that_stays_gets_it(self):
        with mock.patch.object(sim_mod, '_start_a_tool', lambda text: None):
            self.paste(Program(self, '0'))
            self.join()
        self.assertEqual(sim_mod._x11_clipboard.text_to_leave(), OLD)
        self.typist.cleanup()
        self.within(lambda: sim_mod._x11_clipboard.loan() is None, 'xclip to own the clipboard')
        self.assertEqual(self.on_the_clipboard(), OLD)


class TheProgramEnds(Case):
    """#380: the end hands the text to a tool that stays, and may take long after that (a transcription still
    runs). The thread that waits for the reader took that tool for an echo, and put the old content over it."""
    WAIT_S = 3.0                # (the end has to come before it is over, on a busy computer too)

    def setUp(self):
        super().setUp()
        patch = mock.patch.object(sim_mod, 'X11_READ_TIMEOUT_S', self.WAIT_S)
        patch.start()
        self.addCleanup(patch.stop)

    def end(self, selection='CLIPBOARD'):
        self.typist.cleanup()
        self.within(lambda: x11_user.owner_of(selection) in [tool.pid for tool in sim_mod._tools],
                    'a tool to have the clipboard')

    def test_before_the_text_was_read(self):
        self.paste(Program(self, 'never'))
        self.end()
        self.join()                                         # the end takes longer than the wait for the reader
        self.assertEqual((self.on_the_clipboard(), self.reported), (NEW, []))
        self.assertIn('the program ends; the text stays', self.verdicts()[0])

    def test_a_slow_program_gets_the_text_from_the_tool(self):
        program = Program(self, str(self.WAIT_S + 1))
        self.paste(program)
        self.end()
        self.within(lambda: program.pasted, 'the paste')
        self.assertEqual(program.pasted, [NEW])

    def test_when_that_thread_has_made_up_its_mind(self):
        """It has seen that the time is over, and the end comes before it puts the old content back."""
        decided, go_on, real = threading.Event(), threading.Event(), x11_loan.Loan.give_back
        self.addCleanup(go_on.set)

        def give_back(loan):
            decided.set()
            go_on.wait(LONG_S)
            return real(loan)
        with mock.patch.object(x11_loan.Loan, 'give_back', give_back), \
                mock.patch.object(x11_loan.Loan, 'wait_read', lambda *_: x11_loan.UNSURE):
            self.paste(Program(self, 'never'))
            self.within(decided.is_set, 'the thread to decide')
            self.end()
            go_on.set()
            self.join()
        self.assertEqual((self.on_the_clipboard(), self.reported), (NEW, []))

    def test_when_that_thread_is_just_reading(self):
        """Another program has the clipboard with our text, an echo, and the thread reads it at that moment. There is
        nothing of ours to hand over then, and it goes on as without the end: the old content goes back."""
        reading, go_on, real = threading.Event(), threading.Event(), x11_clipboard.read_text
        self.addCleanup(go_on.set)

        def read_text(*arguments):
            if threading.current_thread().name == 'clipboard-later':
                reading.set()
                go_on.wait(LONG_S)
            return real(*arguments)
        self.paste(Program(self, 'never'))
        with mock.patch.object(x11_clipboard, 'read_text', read_text):
            self.copy(NEW)                                  # xclip as the echo
            self.within(reading.is_set, 'the thread to look at it')
            self.typist.cleanup()
            go_on.set()
            self.join()
        self.assertEqual((self.on_the_clipboard(), self.reported), (OLD, []))

    def test_when_the_text_was_read_the_old_content_goes_back(self):
        # before the thread has got to it: the target is not through yet
        program = Program(self, '0')
        with mock.patch.object(x11_loan, 'QUIET_S', LONG_S), mock.patch.object(x11_loan, 'QUIET_TIMEOUT_S', LONG_S):
            self.paste(program)
            self.within(lambda: program.pasted, 'the paste')
            self.end()
            self.join()
        self.assertEqual((program.pasted, self.on_the_clipboard(), self.reported), ([NEW], OLD, []))

    def given_back(self):
        """(the Clipboard, a Loan whose old content is back, a list of what is asked to hold it)."""
        clipboard, asked, real = sim_mod._x11_clipboard, [], sim_mod._start_a_tool
        loan = clipboard.lend(NEW, OLD)
        loan.give_back()
        patch = mock.patch.object(sim_mod, '_start_a_tool', lambda text: asked.append(text) or real(text))
        patch.start()
        self.addCleanup(patch.stop)
        return clipboard, loan, asked

    def test_a_tool_that_is_on_its_way_is_not_followed_by_a_second_one(self):
        """#528: the second one had the clipboard, the first took it from there, and hand_over() ended the first:
        what the user had copied was gone with the program."""
        clipboard, loan, asked = self.given_back()

        def start(text):
            ending.start()                  # the end comes when the tool is about to be started ...
            ending.join(0.2)
            return sim_mod._start_a_tool(text)
        ending = threading.Thread(target=self.typist.cleanup)
        self.assertTrue(clipboard.hand_over(loan, start))
        ending.join(LONG_S)                 # ... and goes on when it is there
        self.assertFalse(ending.is_alive())
        self.assertEqual((asked, self.on_the_clipboard()), ([OLD], OLD))

    def test_after_the_end_has_started_one_the_other_thread_starts_none(self):
        clipboard, loan, asked = self.given_back()
        text = clipboard.leave()
        self.assertEqual(text, OLD)
        self.assertFalse(clipboard.hand_over(loan, sim_mod._start_a_tool))
        self.assertEqual(asked, [])

    def test_what_goes_back_only_after_an_end_that_had_nothing_to_leave(self):
        """The control of the one before: nobody else has started a tool for it."""
        clipboard, loan, asked = self.given_back()
        self.copy('for a moment')
        self.within(lambda: clipboard.loan() is None, 'us to hear of it')
        self.assertIsNone(clipboard.leave())
        self.empty()
        self.assertTrue(clipboard._ask(clipboard._give_back, loan, clipboard.moment()))
        self.assertTrue(clipboard.hand_over(loan, sim_mod._start_a_tool))
        self.assertEqual((asked, self.on_the_clipboard()), ([OLD], OLD))

    def test_our_own_tool_is_not_read(self):
        """xclip dies when who asks it is gone before the answer, and we may be (#528)."""
        clipboard, loan, _asked = self.given_back()
        self.assertTrue(clipboard.hand_over(loan, sim_mod._start_a_tool))
        with mock.patch.object(x11_clipboard, 'read_text', return_value=NEW) as read:
            self.assertIsNone(clipboard.echo(loan))
            read.assert_not_called()
            self.copy(NEW)                  # the control: somebody else's
            self.assertIsNotNone(clipboard.echo(loan))
            read.assert_called_once()

    def test_the_tool_of_the_end_is_not_read_either(self):
        clipboard, loan, _asked = self.given_back()
        self.end()
        with mock.patch.object(x11_clipboard, 'read_text', return_value=NEW) as read:
            self.assertIsNone(clipboard.echo(loan))
        read.assert_not_called()

    def test_what_the_user_copied_meanwhile_stays(self):
        self.paste(Program(self, 'never'))
        self.copy('newer')
        self.typist.cleanup()
        self.join()
        self.assertEqual(self.on_the_clipboard(), 'newer')

    def test_twice(self):
        self.paste(Program(self, 'never'))
        self.end()
        self.end()
        self.join()
        self.assertEqual(self.on_the_clipboard(), NEW)

    def test_without_a_paste_no_x_server_is_asked(self):
        # in a Wayland session that connection could start XWayland, and a server that hangs would hold the end up
        made = []

        def connect(*arguments):
            made.append(1)
            return x11_loan.X11(*arguments)
        clipboard = x11_loan.Clipboard(connect)
        self.assertIsNone(clipboard.leave())
        self.assertEqual(made, [])
        clipboard.lend(NEW, OLD)
        self.assertEqual((clipboard.leave(), made), (NEW, [1]), 'control')


class AnOwnerThatGivesNothing(Case):
    """An owner that lists types and refuses each of them (a remote desktop client for a picture on the other
    computer): nobody could have pasted anything from it, so nothing is lost by the paste."""

    TEXT_TYPES = 'UTF8_STRING,STRING'

    def paste_and_look(self, text=NEW):
        program = Program(self, '0')
        with mock.patch.object(sim_mod, '_read_x11_selection', wraps=sim_mod._read_x11_selection) as second:
            self.paste(program, text)
            self.join()
        self.within(lambda: program.pasted, 'the paste')
        self.assertEqual(program.pasted, [text])
        return second

    def assert_nothing_lost(self):
        # empty again, which is: we own it and offer nothing (#298)
        self.assertEqual((self.reported, x11_user.owner_of(), self.on_the_clipboard()), ([], os.getpid(), ''))
        for line in self.verdicts():
            self.assertNotIn('not kept', line)

    def test_text_types_that_are_all_refused(self):
        x11_user.own(self, self.TEXT_TYPES)
        second = self.paste_and_look()
        self.assert_nothing_lost()
        self.assertIn('the clipboard is empty, the owner before gave nothing', self.verdicts()[0])
        second.assert_not_called()      # xclip is not asked: it would cost up to a second more

    def test_a_picture_and_text_that_are_all_refused(self):
        x11_user.own(self, 'image/png,text/html,UTF8_STRING')
        second = self.paste_and_look()
        self.assert_nothing_lost()
        second.assert_not_called()

    def test_refused_text_with_a_picture_that_comes(self):
        picture = b'\x89PNG\r\n\xff' * 100
        x11_user.own(self, 'image/png,UTF8_STRING', {'image/png': picture})
        self.paste_and_look()
        found = subprocess.run(['xclip', '-selection', 'clipboard', '-o', '-t', 'image/png'],
                               capture_output=True, timeout=LONG_S).stdout
        self.assertEqual((found, self.reported), (picture, []))

    def test_one_text_type_refused_and_the_other_given(self):
        x11_user.own(self, self.TEXT_TYPES, {'STRING': b'other'})
        self.paste_and_look()
        self.assertEqual((self.on_the_clipboard(), self.reported), ('other', []))

    def test_refused_once_and_then_given_it_comes_back(self):
        x11_user.own(self, self.TEXT_TYPES, {'UTF8_STRING': '對方的字'.encode()}, busy=2)
        self.paste_and_look()
        self.assertEqual((self.on_the_clipboard(), self.reported), ('對方的字', []))
        self.assertIn('the old content is back', self.verdicts()[0])

    def test_an_answer_that_comes_late_is_a_loss(self):
        x11_user.own(self, self.TEXT_TYPES, {'UTF8_STRING': b'x'}, late=1.5)
        self.paste(Program(self, '0'))
        self.join()
        self.assertEqual([type(error) for error in self.reported], [ClipboardNotKept])
        self.assertIn('not kept: its owner gave no answer within 1 s', self.verdicts()[0])

    def test_bytes_that_are_no_text_are_a_loss_beside_a_refused_type(self):
        x11_user.own(self, self.TEXT_TYPES, {'UTF8_STRING': b'\xff\xfe'})
        self.paste(Program(self, '0'))
        self.join()
        self.assertEqual([type(error) for error in self.reported], [ClipboardNotKept])
        self.assertIn('not kept: it was no readable text', self.verdicts()[0])

    def test_an_owner_that_lists_nothing_is_as_before(self):
        for listed in ('', '-'):        # an empty list; the list itself refused
            with self.subTest(listed=listed):
                self.reported.clear()
                x11_user.own(self, listed)
                self.paste(Program(self, '0'))
                self.join()
                self.assertEqual([type(error) for error in self.reported], [ClipboardNotKept])

    def test_it_takes_the_clipboard_again_and_again_during_the_paste(self):
        owner = x11_user.own(self, self.TEXT_TYPES, retake=0.2)
        program = Program(self, '0.5')
        self.paste(program)
        self.join()
        self.within(lambda: program.pasted, 'the paste')
        self.assertNotIn(ClipboardNotKept, [type(error) for error in self.reported])
        self.assertNotIn('not kept', ''.join(self.verdicts()))
        self.assertEqual(x11_user.owner_of(), owner.pid, 'what it took again stays')

    def test_two_dictations_in_a_row(self):
        x11_user.own(self, self.TEXT_TYPES)
        self.paste_and_look()
        self.paste_and_look(NEXT)
        self.assert_nothing_lost()
        x11_user.own(self, self.TEXT_TYPES)     # it took the clipboard again in between
        self.paste_and_look()
        self.assert_nothing_lost()

    def waits(self):
        return [line for line in self.lines if line.startswith('Clipboard read:')]

    def test_only_the_first_paste_after_it_took_the_clipboard_waits(self):
        for delay in ('0', 'never'):        # read, and not read: our text stays then
            with self.subTest(delay=delay), mock.patch.object(sim_mod, 'X11_READ_TIMEOUT_S', 0.3):
                self.lines.clear()
                x11_user.own(self, self.TEXT_TYPES)
                program = Program(self, delay)
                for text in ('A', 'B', 'C'):
                    self.paste(program, text)
                    self.join()
                self.assertEqual(len(self.waits()), 1, self.lines)
                self.assertRegex(self.waits()[0], r'refused for 0\.\d s in 5 askings, taken for empty')
                x11_user.own(self, self.TEXT_TYPES)     # it takes the clipboard again
                self.paste(program)
                self.join()
                self.assertEqual(len(self.waits()), 2, self.lines)

    def test_a_correction_asks_once(self):
        x11_user.own(self, self.TEXT_TYPES)
        route = sim_mod.X11Route()
        route.set_selections('A')       # no paste: the text is there for the user
        route.set_selections('B')
        self.assertEqual(len(self.waits()), 1, self.lines)

    def test_it_is_not_our_echo(self):
        loan = sim_mod._x11_clipboard.lend(NEW, OLD)
        loan.key_is_next(None)
        x11_user.own(self, self.TEXT_TYPES)
        self.assertIsNone(sim_mod._x11_clipboard.echo(loan))
        self.assertFalse(loan.give_back())


class AnEcho(Case):
    """A remote desktop client takes the clipboard to offer the text that is there."""

    def client(self, delay):
        client = Program(self, '--echo', delay)
        self.copy(OLD)
        self.within(lambda: client.pasted == [OLD], 'the client to have the old text')
        return client

    def test_during_the_paste(self):
        for delay in ('0', '0.05', '0.3'):
            with self.subTest(delay=delay):
                client, program = self.client(delay), Program(self, '0.1')
                self.paste(program)
                self.join()
                self.within(lambda: client.pasted[-1] == OLD, 'the client to have the old text again')
                self.assertEqual((program.pasted, self.on_the_clipboard(), self.reported), ([NEW], OLD, []))
                self.assertIn(NEW, client.pasted, 'control: it took ours')
                client.end()

    def test_one_that_answers_late(self):
        """Its text is ours all the same. Taken for a copy of the user's, it cost the old content without a word:
        before the key (it had ours by then), or after the paste. With the real GUARD_S: on a busy computer it may
        take the clipboard only when the old content is back already (8 of 65 runs with stalls, 0 of 63 so)."""
        for before_the_key in (True, False):
            with self.subTest(before_the_key=before_the_key), \
                    mock.patch.object(x11_loan, 'GUARD_S', REAL_GUARD_S):
                self.reported.clear()
                self.lines.clear()
                self.copy(OLD)
                # (0.3: it takes the clipboard only after the key, and after the program in front has read)
                client = Program(self, '--echo', '0' if before_the_key else '0.3', '0.7')
                program = Program(self, '0')
                with self.echoed_before_the_key() if before_the_key else contextlib.nullcontext():
                    self.paste(program)
                self.join()
                self.assertEqual((program.pasted, self.reported), ([NEW], []))
                self.assertIn(NEW, client.pasted, 'control: it took ours')
                self.within(lambda: client.pasted[-1] == OLD, 'the client to have the old text again')
                self.assertEqual(self.on_the_clipboard(), OLD)
                self.assertIn('the old content is back', self.verdicts()[0])
                client.end()

    def test_after_the_old_content_went_back(self):
        # it asked for our text in time, and offers it late
        clipboard, looked = sim_mod._x11_clipboard, []
        echo = clipboard.echo

        def echo_and_say_so(loan, *more):
            tool = loan.back and x11_user.owner_of() in [each.pid for each in sim_mod._tools]
            found = echo(loan, *more)
            if tool:                        # (it is not read, #528)
                looked.append(1)
            return found
        with mock.patch.object(x11_loan, 'GUARD_S', LONG_S), mock.patch.object(clipboard, 'echo', echo_and_say_so):
            self.paste(Program(self, '0'))
            self.within(lambda: looked, 'a tool to have the old text, and to have been looked at')
            self.copy(NEW)                  # xclip as that client
            self.within(lambda: self.on_the_clipboard() == OLD, 'the old text once more')
            self.join()
        self.assertIn('back once more', self.verdicts()[1])

    def test_a_new_owner_is_looked_at_once(self):
        read, looked, clipboard = x11_clipboard.read_text, [], sim_mod._x11_clipboard
        with mock.patch.object(x11_loan, 'GUARD_S', 1.0), \
                mock.patch.object(x11_clipboard, 'read_text', lambda *a: looked.append(1) or read(*a)):
            self.paste(Program(self, '0'))
            self.within(lambda: clipboard.last().back and not clipboard.loan(), 'a tool to have the old text')
            self.copy('newer')
            self.join()
        self.assertGreaterEqual(len(looked), 1, 'control')
        self.assertLessEqual(len(looked), 3, 'the tool and the user, and a tool that is heard of twice')
        self.assertEqual(self.on_the_clipboard(), 'newer')

    def test_the_next_paste_does_not_take_it_for_the_users(self):
        self.paste(Program(self, '0'))
        self.join()
        self.copy(NEW)
        self.paste(Program(self, '0'), NEXT)
        self.join()
        self.assertEqual(self.on_the_clipboard(), OLD)

    def test_nor_when_it_stood_still_for_longer_than_the_first_look(self):
        self.paste(Program(self, '0'))
        self.join()
        self.copy(NEW)
        self.stand_still(x11_loan.ECHO_FIRST_READ_S + 0.4)
        self.paste(Program(self, '0'), NEXT)
        self.join()
        self.assertEqual((self.on_the_clipboard(), self.reported), (OLD, []))

    def test_how_long_the_first_look_may_take(self):
        """A correction is pasted from the GUI thread: the window stands still meanwhile."""
        self.paste(Program(self, '0'))
        self.join()
        self.copy(NEW)
        looks, real = [], x11_loan.Clipboard.echo

        def echo(clipboard, loan, seconds=None, found=None):
            if found is None:
                looks.append((threading.current_thread() is threading.main_thread(), seconds))
            return real(clipboard, loan, seconds, found)
        with mock.patch.object(x11_loan.Clipboard, 'echo', echo):
            for read in (self.typist.route.read_selections, lambda: sim_mod._read_through_xwayland('clipboard')):
                with self.subTest(read=read), mock.patch.dict(
                        sim_mod._xwayland_clipboards, clipboard=sim_mod._x11_clipboard):
                    looks.clear()
                    read()                          # the tests run on the main thread
                    other = threading.Thread(target=read)
                    other.start()
                    other.join(LONG_S)
                    self.assertEqual(looks, [(True, 0.5), (False, 1.0)])

    def test_one_that_stood_still_during_a_correction(self):
        # what is read after the first look still tells whose text it is
        self.paste(Program(self, '0'))
        self.join()
        self.copy(NEW)
        self.stand_still(x11_loan.ECHO_GUI_READ_S + 0.4)
        self.assertEqual(self.typist.route.read_selections(), OLD)      # (on the main thread)

    def test_but_the_same_text_much_later_is_a_copy(self):
        self.paste(Program(self, '0'))
        self.join()
        self.copy(NEW)
        with mock.patch.object(x11_loan, 'ECHO_S', 0):
            self.paste(Program(self, '0'), NEXT)
            self.join()
        self.assertEqual(self.on_the_clipboard(), NEW)

    def test_and_so_is_one_in_the_program_the_text_went_to(self):
        client = self.client('0')
        loan = sim_mod._x11_clipboard.lend(NEW, OLD)
        loan.key_is_next(client.window)
        self.within(lambda: client.pasted[-1] == NEW and not loan.ours(), 'the client to take it')
        self.assertIsNone(sim_mod._x11_clipboard.echo(loan))
        loan._target = x11_loan.Target(loan._api, None)
        self.assertIsNotNone(sim_mod._x11_clipboard.echo(loan), 'control: another target')


class AnAnswerThatComesTooLate(Case):
    """#386: the first look gives up while the owner stands still, and the second reading asks again. The late answer
    to the first question must neither end the owner nor pass for the answer to the second."""

    def setUp(self):
        super().setUp()
        self.paste(Program(self, '0'))
        self.join()

    def correct(self, between, seconds=LONG_S):
        """What a correction finds (it reads on the main thread) when the owner stands still from its first look on.
        between(the owner's process) comes before the second reading."""
        owner, real, asked = x11_user.owner_of(), x11_clipboard.read, []
        os.kill(owner, signal.SIGSTOP)

        def read(*arguments):
            time.sleep(0.05)            # (for the old fault: the X server sees that the first look has closed)
            asked.append(1)
            between(owner)
            return real(*arguments)
        with mock.patch.object(x11_clipboard, 'read', read), \
                mock.patch.object(sim_mod, 'CLIPBOARD_READ_TIMEOUT_S', seconds):
            found = self.typist.route.read_selections()
        self.assertEqual(asked, [1], 'control: the first look gave up')
        return found

    def soon(self, owner, number):
        """The signal comes when the second reading has asked."""
        later = threading.Timer(0.3, os.kill, (owner, number))
        later.start()
        self.addCleanup(later.join)

    def another_client(self):
        """It gets the numbers of the connection that was closed last, as on a desktop, where programs come and go."""
        from Xlib import display
        other = display.Display()
        self.addCleanup(other.close)

    def test_a_program_that_an_x_error_ends_keeps_what_the_user_copied(self):
        for text, wanted in (('newer', 'newer'), (NEW, OLD)):
            with self.subTest(text):
                self.copy(text)
                owner = x11_user.owner_of()
                found = self.correct(lambda owner: (self.another_client(), self.soon(owner, signal.SIGCONT)))
                self.assertEqual((found, self.on_the_clipboard()), (wanted, text))
                self.assertEqual(x11_user.owner_of(), owner, 'it has not ended')

    def test_a_program_that_goes_on_after_one_is_read_right(self):
        # (nobody connects in between: the second reading had the window number of the first then)
        Program(self, '--slow', 'newer')
        self.assertEqual(self.correct(lambda owner: self.soon(owner, signal.SIGCONT)), 'newer')

    def test_a_program_that_ends_while_it_is_read(self):
        """It had our text, so what the last paste kept is still the user's. One that was emptied stays empty."""
        def ends(owner):
            os.kill(owner, signal.SIGKILL)
            self.within(lambda: x11_user.owner_of() is None, 'its end')
        for name, between, wanted in (('before the question', ends, OLD),
                                      ('after it', lambda owner: self.soon(owner, signal.SIGKILL), OLD),
                                      ('emptied', lambda _owner: self.empty(), None)):
            with self.subTest(name):
                self.copy(NEW)
                self.assertEqual(self.correct(between, seconds=1), wanted)

    def test_a_program_that_gives_our_text_and_is_gone(self):
        """It answered, so what was read is our own text; nobody is there any more who could be looked at."""
        def ends(owner):
            os.kill(owner, signal.SIGKILL)
        for route, wanted in ((self.typist.route.read_selections, OLD),
                              (lambda: sim_mod._read_through_xwayland('clipboard'), sim_mod._from_x11(OLD))):
            for name, goes, left in (('ended', ends, wanted), ('emptied', lambda _owner: self.empty(), None)):
                # (both ways ask the one clipboard of this test)
                with self.subTest(name, wanted=wanted), mock.patch.object(
                        sim_mod, '_xwayland_clipboards', {'clipboard': sim_mod._x11_clipboard}):
                    self.copy(NEW)
                    owner, real, gave = x11_user.owner_of(), x11_clipboard.read, []
                    os.kill(owner, signal.SIGSTOP)      # the first look gives up

                    def read(*arguments, owner=owner, real=real, gave=gave, goes=goes):
                        os.kill(owner, signal.SIGCONT)
                        gave.append(real(*arguments))
                        goes(owner)
                        self.within(lambda: x11_user.owner_of() is None, 'its end')
                        return gave[0]
                    with mock.patch.object(x11_clipboard, 'read', read):
                        found = route()
                    self.assertEqual(gave, [NEW], 'control: it gave our text')
                    self.assertEqual(found, left)

    def test_a_program_that_ended_before_or_long_after_the_paste_had_the_users_text(self):
        for name, before, echo_s in (('before', True, x11_loan.ECHO_S), ('long after', False, 0)):
            with self.subTest(name), mock.patch.object(x11_loan, 'ECHO_S', echo_s):
                self.copy('newer')
                owner, real = x11_user.owner_of(), x11_clipboard.read

                def end(owner=owner):
                    os.kill(owner, signal.SIGKILL)
                    self.within(lambda: x11_user.owner_of() is None, 'its end')

                def read(*arguments, before=before, end=end, real=real):
                    if not before:
                        end()
                    return real(*arguments)
                if before:
                    end()
                with mock.patch.object(x11_clipboard, 'read', read):
                    self.assertIsNone(self.typist.route.read_selections())


class TheReadingForAnEcho(Case):
    """It lasts as long as the same program has the clipboard, and no longer."""

    def standing_still(self):
        owner = self.owner = Program(self, '--echo', '0', '30', 'asked')
        self.loan = sim_mod._x11_clipboard.lend(NEW, OLD)
        self.loan.key_is_next(None)
        self.within(lambda: not self.loan.ours(), 'it to have our text')
        return owner

    def echo_while(self, change):
        """(what echo() says, how long it took after `change`), which comes in the middle of it."""
        changed = []

        def later():
            wait_for(lambda: 'asked' in self.owner.pasted, pump=sleep_pump)     # (now it stands still)
            change()
            changed.append(time.monotonic())
        thread = threading.Thread(target=later)
        thread.start()
        found, ended = sim_mod._x11_clipboard.echo(self.loan, LONG_S), time.monotonic()
        thread.join()
        return found, ended - changed[0]

    def test_it_ends_when_nobody_has_it_any_more(self):
        owner = self.standing_still()
        found, seconds = self.echo_while(owner.process.kill)
        self.assertIsNone(found)
        self.assertLess(seconds, LONG_S / 4)

    def test_it_looks_at_the_next_owner_too(self):
        # a second program that offers our text is one like the first; and a copy of the user's is none
        for text, is_one in ((NEW, True), ('newer', False)):
            with self.subTest(text):
                owner = self.standing_still()
                found, seconds = self.echo_while(lambda text=text: self.copy(text))
                self.assertEqual(found is not None, is_one)
                self.assertLess(seconds, LONG_S / 4)
                owner.end()

    def test_a_program_that_takes_it_anew_is_asked_anew(self):
        # the window is the same, and what it was asked before may never be answered
        self.loan = sim_mod._x11_clipboard.lend(NEW, OLD)
        self.loan.key_is_next(None)
        Program(self, '--again', NEW)
        started = time.monotonic()
        self.assertIsNotNone(sim_mod._x11_clipboard.echo(self.loan, 5))
        self.assertLess(time.monotonic() - started, 4)

    def test_control_the_same_program_gets_its_time(self):
        self.standing_still()
        started = time.monotonic()
        self.assertIsNone(sim_mod._x11_clipboard.echo(self.loan, 1))
        self.assertGreaterEqual(time.monotonic() - started, 1)


class AnEmptyClipboard(Case):
    """#298: seven clipboard managers fill a clipboard that nobody owns with their last text, which was the
    dictation. So we stay its owner and offer nothing. Everything that asks "is it empty, and why" has to go on
    meaning the same."""

    def setUp(self):
        super().setUp()
        self.empty()

    def dictate(self, text=NEW, delay='0'):
        program = Program(self, delay)
        self.paste(program, text)
        self.join()
        self.assertEqual((program.pasted, self.reported), ([text], []))
        return sim_mod._x11_clipboard.last()

    def another(self):
        other = x11_loan.X11(lambda _target, _process: None, lambda: None)
        self.addCleanup(other.close)
        return other

    def test_a_manager_does_not_put_the_dictation_there_again(self):
        manager = Program(self, '--refill')
        loan = self.dictate()
        self.within(lambda: manager.pasted[-1:] == ['refused'], 'the manager to have looked at the empty clipboard')
        self.assertIn(NEW, manager.pasted, 'control: it knows the dictation')
        self.assertTrue(loan.back and loan.ours())
        self.assertEqual((self.on_the_clipboard(), x11_user.owner_of()), ('', os.getpid()))
        # control: it does fill one that nobody owns
        other = self.another()
        other.let_go(other.now())
        self.within(lambda: manager.pasted[-1:] == ['refilled'], 'the manager to fill it')
        self.assertEqual(self.on_the_clipboard(), NEW)

    def test_it_offers_no_type_and_reads_as_empty(self):
        self.dictate()
        listed = subprocess.run(['xclip', '-selection', 'clipboard', '-o', '-t', 'TARGETS'],
                                capture_output=True, timeout=LONG_S).stdout.split()
        self.assertEqual(listed, [b'TARGETS', b'TIMESTAMP'])
        self.assertIsNone(x11_clipboard.read(1))

    def test_the_second_dictation_does_not_take_it_for_something_the_user_had(self):
        for text in (NEW, NEXT):
            self.assertIsNone(self.dictate(text).saved)
            self.assertEqual(self.on_the_clipboard(), '')
        self.assertNotIn('not kept', ' '.join(self.verdicts()))

    def test_our_empty_one_is_neither_emptied_nor_left_by_its_owner(self):
        loan, clipboard = self.dictate(), sim_mod._x11_clipboard
        self.assertFalse(clipboard.owner_ended())
        self.assertFalse(loan.take_again(), 'the dictation is over')
        self.assertEqual((loan.emptied, self.on_the_clipboard()), (0, ''))

    def test_what_the_user_copies_then_is_the_users(self):
        self.dictate()
        self.copy('newer')
        self.assertEqual(self.dictate(NEXT).saved, 'newer')
        self.assertEqual(self.on_the_clipboard(), 'newer')

    def test_a_copy_that_ended_leaves_nothing_of_ours(self):
        # the user's program is gone, and with it the copy: there is nothing that could go back
        self.dictate()
        other, clipboard = self.another(), sim_mod._x11_clipboard
        self.assertTrue(other.take(x11_loan.text_content('newer'), other.now()))
        other.window.destroy()
        other.display.sync()
        self.assertTrue(clipboard.owner_ended())
        self.assertIsNone(self.dictate(NEXT).saved)
        self.assertEqual(self.on_the_clipboard(), '')

    def test_emptied_while_a_slow_program_waits(self):
        # as SomebodyEmptiesTheClipboard, with an empty one of ours from the dictation before
        self.dictate()
        other, program = self.another(), Program(self, '1.5')
        self.paste(program, NEXT)
        self.assertTrue(other.let_go(other.now()))
        self.within(lambda: program.pasted, 'the paste')
        self.join()
        self.assertEqual((program.pasted, self.reported, self.on_the_clipboard()), ([NEXT], [], ''))
        self.assertEqual(sim_mod._x11_clipboard.last().emptied, 1)

    def test_nothing_is_left_for_the_end_of_the_program(self):
        self.dictate()
        self.assertIsNone(sim_mod._x11_clipboard.text_to_leave())
        with mock.patch.object(sim_mod, '_start_a_tool') as tool:
            self.typist.route.leave()
        tool.assert_not_called()

    def test_behind_xwayland_nobody_owns_it(self):
        # a compositor would hand an owner without types on to Wayland's programs
        clipboard = x11_loan.Clipboard(anybody=True)
        self.assertTrue(clipboard.lend(NEW, None).give_back())
        self.assertIsNone(x11_user.owner_of())


class ThroughXWayland(Case):
    """#267: a Wayland session without data-control (GNOME). Nobody can tell who reads, so anybody who does
    after the key has pasted; the X server here has no compositor behind it."""

    def setUp(self):
        super().setUp()
        x11_user.copy(self, OLD, selection='PRIMARY')

        class NoCompositor:
            def __init__(self):
                self.open = lambda: None

            def __getattr__(self, name):
                raise OSError('no data-control')
        for target, name, value in (
                (sim_mod.wayland_session, 'is_wayland', lambda: True),
                (sim_mod.wayland_session, 'is_gnome', lambda: False),
                (sim_mod, 'Compositor', NoCompositor),
                (sim_mod.remote_keys, 'shared', lambda: mock.Mock(state=None)),
                (sim_mod, 'WAYLAND_PASTE_KEY', 'ctrl+v'),
                (sim_mod, '_xwayland_clipboards', {
                    'clipboard': x11_loan.Clipboard(anybody=True),
                    'primary': x11_loan.Clipboard(selection='PRIMARY', anybody=True)})):
            patch = mock.patch.object(target, name, value)
            patch.start()
            self.addCleanup(patch.stop)
        self.typist = InputSimulator()

    def on_primary(self):
        return subprocess.run(['xclip', '-selection', 'primary', '-o'], capture_output=True,
                              timeout=LONG_S).stdout.decode()

    def test_a_slow_program(self):
        for delay in ('0.1', '0.6', '2'):
            with self.subTest(delay=delay):
                self.lines.clear()
                program = Program(self, delay)
                self.paste(program)
                self.within(lambda: program.pasted, 'the paste')
                self.join()
                self.assertEqual((program.pasted, self.on_the_clipboard(), self.on_primary()), ([NEW], OLD, OLD))
                self.assertRegex(self.verdicts()[0], r'read \d+ ms after the key; the old content is back')

    def test_an_echo_that_stood_still_is_not_the_users(self):
        self.paste(Program(self, '0'))
        self.join()
        self.copy(NEW)
        self.stand_still(x11_loan.ECHO_FIRST_READ_S + 0.4)
        self.paste(Program(self, '0'), NEXT)
        self.join()
        self.assertEqual((self.on_the_clipboard(), self.on_primary()), (OLD, OLD))

    def test_a_program_that_ends_with_our_text_while_it_is_read(self):
        # (#386, as in AnAnswerThatComesTooLate)
        self.paste(Program(self, '0'))
        self.join()
        for name, end, wanted in (('ended', lambda owner: os.kill(owner, signal.SIGKILL), sim_mod._from_x11(OLD)),
                                  ('emptied', lambda _owner: self.empty(), None)):
            self.copy(NEW)
            owner, real = x11_user.owner_of(), x11_clipboard.read
            os.kill(owner, signal.SIGSTOP)

            def read(*arguments, end=end, owner=owner, real=real):
                end(owner)
                self.within(lambda: x11_user.owner_of() is None, 'its end')
                return real(*arguments)
            with self.subTest(name), mock.patch.object(x11_clipboard, 'read', read):
                self.assertEqual(sim_mod._read_through_xwayland('clipboard'), wanted)

    def test_the_word_lost_copied_as_a_text_goes_back_through_xwayland(self):
        # the mark was the string 'lost' here too: _from_x11() handed the word on as the mark
        self.copy('lost')
        program = Program(self, '0')
        self.paste(program)
        self.within(lambda: program.pasted, 'the paste')
        self.join()
        self.assertEqual((program.pasted, self.on_the_clipboard(), self.on_primary(), self.reported),
                         ([NEW], 'lost', OLD, []))
        self.assertRegex(self.verdicts()[0], 'the old content is back')

    def test_the_program_ends_before_the_text_was_read(self):
        # (#380; here that thread did not even wait: another owner ended its wait)
        self.paste(Program(self, 'never'))
        self.typist.cleanup()
        self.join()
        self.assertEqual((self.on_the_clipboard(), self.on_primary(), self.reported), (NEW, NEW, []))

    def test_the_program_ends_after_the_text_was_read(self):
        # before the thread has got to it: the target is not through yet
        program = Program(self, '0')
        with mock.patch.object(x11_loan, 'QUIET_S', LONG_S), mock.patch.object(x11_loan, 'QUIET_TIMEOUT_S', LONG_S):
            self.paste(program)
            self.within(lambda: program.pasted, 'the paste')
            # (what the tools get: that thread may put the old content back after them, and hide a wrong one)
            with mock.patch.object(sim_mod, '_start_a_tool', wraps=sim_mod._start_a_tool) as start:
                self.typist.cleanup()
            self.join()
        self.assertEqual([call.args[0] for call in start.call_args_list][:2], [OLD, OLD])
        self.assertEqual((program.pasted, self.on_the_clipboard(), self.on_primary()), ([NEW], OLD, OLD))

    def test_both_old_texts_go_back_to_tools_that_stay(self):
        self.paste(Program(self, '0'))
        self.join()
        self.assertEqual([x11_user.owner_of(name) for name in ('CLIPBOARD', 'PRIMARY')],
                         [tool.pid for tool in sim_mod._tools])

    def test_nobody_reads_and_nothing_is_reported(self):
        with mock.patch.object(sim_mod, 'X11_READ_TIMEOUT_S', 0.8):
            self.paste(Program(self, 'never'))
            self.join()
        self.assertEqual((self.on_the_clipboard(), self.reported), (OLD, []))
        self.assertIn('nobody read it; the old content is back', self.verdicts()[0])

    def test_one_that_reads_every_new_text_is_no_paste_before_the_key(self):
        # Mutter keeps a copy of each
        watcher, program = Program(self, '--watch'), Program(self, '1')
        self.paste(program)
        self.within(lambda: program.pasted, 'the paste')
        self.join()
        self.assertEqual((program.pasted, watcher.pasted[0], self.on_the_clipboard()), ([NEW], NEW, OLD))

    def test_a_picture_and_three_dictations(self):
        picture = b'\x89PNG\r\n\xff' * 50_000
        self.copy(picture, '-t', 'image/png')
        program = Program(self, '0', '0', '0.6')
        for text in ('A', 'B', 'C'):
            self.paste(program, text)
        self.within(lambda: len(program.pasted) == 3, 'three pastes')
        self.join()
        self.assertEqual(program.pasted, ['A', 'B', 'C'])
        found = subprocess.run(['xclip', '-selection', 'clipboard', '-o', '-t', 'image/png'],
                               capture_output=True, timeout=LONG_S).stdout
        self.assertTrue(found == picture)

    def test_the_next_dictation_during_the_wait(self):
        program = Program(self, '1.5', '0')
        self.paste(program)
        self.paste(program, NEXT)
        self.within(lambda: len(program.pasted) == 2, 'both pastes')
        self.join()
        self.assertEqual((program.pasted, self.on_the_clipboard()), ([NEW, NEXT], OLD))

    def test_copied_while_the_clipboard_is_being_read(self):
        # #353, as on X11
        real, copies = sim_mod._read_through_xwayland, ['newer', 'newest']

        def read(which):
            found = real(which)
            if which == 'clipboard' and copies:
                self.copy(copies.pop(0))
            return found
        program = Program(self, '0')
        with mock.patch.object(sim_mod, '_read_through_xwayland', read):
            self.paste(program)
        self.within(lambda: program.pasted, 'the paste')
        self.join()
        self.assertEqual((program.pasted, self.on_the_clipboard(), self.on_primary()), ([NEW], 'newest', OLD))

    def test_what_the_user_copies_meanwhile_stays(self):
        self.paste(Program(self, 'never'))
        self.copy('newer')
        self.join()
        self.assertEqual(self.on_the_clipboard(), 'newer')
        self.assertIn('something newer', self.verdicts()[0])

    def test_an_owner_that_gives_nothing_is_no_loss(self):
        x11_user.own(self, 'image/png,UTF8_STRING')
        program = Program(self, '0')
        self.paste(program)
        self.within(lambda: program.pasted, 'the paste')
        self.join()
        self.assertEqual((program.pasted, self.reported, x11_user.owner_of(), self.on_primary()),
                         ([NEW], [], None, OLD))

    def test_each_of_the_two_selections_is_waited_for_once(self):
        x11_user.own(self, 'UTF8_STRING')
        x11_user.own(self, 'UTF8_STRING', selection='PRIMARY')
        program = Program(self, '0')
        for text in ('A', 'B', 'C'):
            self.paste(program, text)
            self.join()
        self.assertEqual(len([line for line in self.lines if line.startswith('Clipboard read:')]), 2, self.lines)
        self.assertEqual(self.reported, [])


class WithoutOwnership(Case):
    def test_it_goes_as_before_and_the_log_says_so(self):
        with mock.patch.object(x11_loan.X11, 'take', lambda *_: False):
            program = Program(self, '0')
            self.paste(program)
        self.within(lambda: self.on_the_clipboard() == OLD, 'the old text')
        self.within(lambda: program.pasted, 'the paste')
        self.assertEqual(program.pasted, [NEW])
        self.assertRegex(self.verdicts()[0], 'another program keeps the clipboard, so nobody can tell')

    def test_a_lost_connection_is_made_again(self):
        clipboard = sim_mod._x11_clipboard
        clipboard.lend(NEW, OLD)
        thread = clipboard._thread
        with mock.patch.object(clipboard, '_lend', side_effect=OSError('gone')), \
                self.assertRaises(x11_loan.Busy):
            clipboard.lend(NEW, OLD)
        thread.join(LONG_S)
        self.assertIsNone(clipboard.loan())
        clipboard.lend(NEXT, OLD)
        self.assertEqual(self.on_the_clipboard(), NEXT)

    def test_no_display(self):
        with mock.patch.dict(os.environ, {'DISPLAY': ':94321'}), self.assertRaises(x11_loan.Busy):
            x11_loan.Clipboard().lend(NEW, OLD)


if __name__ == '__main__':
    unittest.main()
