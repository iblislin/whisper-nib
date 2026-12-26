# Copyright 2026 Iblis Lin <iblis@apache.org>
# SPDX-License-Identifier: Apache-2.0
"""
#353: rare moments in which a key would go somewhere else than the user meant. The rule is always the same:
rather no key, the text on the clipboard and a line that says so, than text in the wrong place.

The real InputSimulator and routes. Windows is fake_windows_clipboard.py with a made-up window in front; X11 is
the Rig of tests/test_replace_paste.py, which records the calls of xdotool. Nothing reaches the desktop.

Run: QT_QPA_PLATFORM=offscreen ~/venv/whisper-nib-314/bin/python -m unittest tests.test_paste_where_meant
"""
import os
import sys
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import sandboxed  # noqa: E402,F401
import itertools
import threading
import unittest
from unittest import mock

sys.path.insert(0, os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), 'src'))
os.environ.setdefault('QT_QPA_PLATFORM', 'offscreen')

from fake_windows_clipboard import MANAGER, WORD  # noqa: E402
from test_replace_paste import NEWEST, PASTE, Rig  # noqa: E402
from test_windows_clipboard_bounded import RETURNS_WITHIN_S, HeldChord  # noqa: E402
from whisperwriter import input_simulation, x11_keys  # noqa: E402
from whisperwriter.continuous_session import SessionBuffer  # noqa: E402
from whisperwriter.input_simulation import PasteNotSent, ReplaceRequest, TargetWindowGone  # noqa: E402
from whisperwriter.key_listener import (  # noqa: E402
    AnyKeyChord, InputEvent, KeyChord, KeyCode, KeyListener, parse_key_names)
from whisperwriter.last_paste import LastPaste  # noqa: E402

Key = input_simulation.Key
A, B = '111', '222'


def click(last):
    """The user clicks where nothing excuses it (no desktop is wired here, so nobody can tell where)."""
    last.on_activity('mouse', KeyCode.MOUSE_LEFT, True, point=(5, 5))


class Field:
    """A text field that does what the keys say."""

    def __init__(self, old):
        self.text, self.selected = 'the text of the user, ' + old, False

    def backspace(self, count=1):
        for _ in range(count):
            self.text, self.selected = '' if self.selected else self.text[:-1], False

    def select_all(self, last):
        """Ctrl + A, by the user."""
        self.selected = True
        last.on_activity('key', KeyCode.CTRL_LEFT, True)
        last.on_activity('key', KeyCode.A, True)
        last.on_activity('key', KeyCode.A, False)
        last.on_activity('key', KeyCode.CTRL_LEFT, False)


class OnWindows(HeldChord):
    """`obeys`: does the target come to the front when it is asked to?"""

    def setUp(self):
        super().setUp()
        self.front, self.obeys, self.closed, self.held = str(WORD), True, False, set()
        self.on_ctrl, self.on_backspace = lambda: None, lambda count: None
        for target, name, value in (
                (input_simulation, 'active_window_id', lambda: self.front),
                (input_simulation, 'activate_window', self.activate),
                (input_simulation, 'window_exists', lambda window: not self.closed),
                (input_simulation, 'windows_modifiers_down', lambda: bool(self.held))):
            patch = mock.patch.object(target, name, value, create=True)
            patch.start()
            self.addCleanup(patch.stop)
        self.on_v = lambda: self.pasted.append((self.front, self.windows.paste(int(self.front))))

    def activate(self, window):
        if self.obeys and not self.closed:
            self.front = window

    def press(self, key):
        self.keys.append(('down', key))
        if key == 'v':
            self.on_v()
        elif key == Key.backspace:
            self.on_backspace(self.keys.count(('down', key)))
        else:
            self.on_ctrl()

    def replace(self, count=5):
        """A correction over `count` characters, on the typing worker; what it raised or returned."""
        self.sim.last_paste.arm('x' * count, str(WORD))
        box = []

        def run():
            try:
                box.append(self.sim.typewrite('NEW', ReplaceRequest(count, lambda: None), str(WORD)))
            except Exception as error:
                box.append(error)
        worker = threading.Thread(target=run)
        worker.start()
        worker.join(RETURNS_WITHIN_S)
        self.assertFalse(worker.is_alive())
        return box[0]

    def deleted(self):
        return self.keys.count(('down', Key.backspace))

    def not_pasted(self, error, kind=PasteNotSent):
        self.assertIsInstance(error, kind)
        self.assertNotIn(('down', 'v'), self.keys)
        self.assertEqual((self.pasted, self.windows.text()), ([], 'NEW'))
        self.assertFalse(self.sim.last_paste.armed)


class ADictationOnWindows(OnWindows):
    def test_its_window_refuses_the_focus(self):
        self.front, self.obeys = str(MANAGER), False
        error = self.type()[1]
        self.not_pasted(error)
        self.assertEqual(error.paste_blocked, input_simulation.ANOTHER_WINDOW)

    def test_its_window_was_closed(self):
        self.front, self.closed = str(MANAGER), True
        self.not_pasted(self.type()[1], TargetWindowGone)

    def test_another_window_has_its_number_now(self):
        for at_the_paste in (False, True):
            with self.subTest(during_the_paste=at_the_paste):
                kinds = {str(WORD): (10, 'word')}
                with mock.patch.object(input_simulation, 'window_identity', kinds.get):
                    self.sim.remember_target_window()

                    def settle():
                        kinds[str(WORD)] = (99, 'terminal')
                    if not at_the_paste:
                        settle()
                    with mock.patch.object(self.sim.route, 'settle', settle):
                        self.not_pasted(self.type()[1], TargetWindowGone)

    def test_another_window_comes_while_ctrl_is_held(self):
        def once():
            self.on_ctrl = lambda: None
            self.front = str(MANAGER)
        self.on_ctrl = once
        self.assertIsNone(self.type()[1])
        self.assertEqual(self.pasted, [(str(WORD), 'NEW')], 'the target was brought back')
        self.assertEqual(self.windows.text(), 'OLD')

    def test_the_user_leaves_the_window_while_another_program_has_the_clipboard(self):
        # an ordinary paste into a window that the caller names, as a correction of an older entry is (#289)
        real, box = input_simulation.WindowsRoute._wait_until_free, []

        def wait(route, seconds):
            real(route, seconds)
            self.front, self.obeys = str(MANAGER), False
        self.sim.target_window_id = str(MANAGER)

        def paste():
            try:
                box.append(self.sim.typewrite('NEW', target=str(WORD)))
            except PasteNotSent as error:
                box.append(error)
        with mock.patch.object(input_simulation.WindowsRoute, '_wait_until_free', wait):
            worker = threading.Thread(target=paste)
            worker.start()
            worker.join(RETURNS_WITHIN_S)
        self.not_pasted(box[0])

    def test_without_a_known_window_it_goes_to_the_one_in_front(self):
        self.sim.target_window_id, self.front = None, str(MANAGER)
        self.assertIsNone(self.type()[1])
        self.assertEqual(self.pasted, [(str(MANAGER), 'NEW')])


class AReplacementOnWindows(OnWindows):
    def test_a_click_ends_it(self):
        self.on_backspace = lambda count: count == 2 and click(self.sim.last_paste)
        error = self.replace()
        self.not_pasted(error)
        self.assertEqual((self.deleted(), error.replaced), (2, 2))
        self.assertEqual(error.paste_blocked, input_simulation.INTERRUPTED)

    def test_a_click_after_the_last_backspace_and_before_v(self):
        self.on_ctrl = lambda: click(self.sim.last_paste)
        error = self.replace()
        self.not_pasted(error)
        self.assertEqual(error.replaced, 5)

    def test_ctrl_that_is_held_is_waited_for(self):
        self.held = {'ctrl'}
        looks = []

        def down():
            looks.append(self.deleted())
            if len(looks) > 3:
                self.held.clear()
            return bool(self.held)
        with mock.patch.object(input_simulation, 'windows_modifiers_down', down):
            result = self.replace()
        self.assertEqual((result.pasted, result.replaced), (True, 5))
        self.assertEqual(looks[:4], [0] * 4, 'no BackSpace while it was down')

    def test_and_when_it_stays_down_nothing_is_deleted(self):
        self.held = {'ctrl'}
        with mock.patch.object(input_simulation, 'MODIFIER_RELEASE_TIMEOUT_S', 0.05):
            result = self.replace()
        self.assertEqual((self.deleted(), result.replaced, result.pasted), (0, 0, True))
        self.assertIn('Ctrl', result.note)

    def test_ctrl_that_goes_down_in_the_middle(self):
        self.on_backspace = lambda count: count == 2 and self.held.add('ctrl')
        with mock.patch.object(input_simulation, 'MODIFIER_RELEASE_TIMEOUT_S', 0.05):
            error = self.replace()
        self.not_pasted(error)
        self.assertEqual((self.deleted(), error.replaced), (2, 2))

    def test_nobody_waits_for_ctrl_in_the_middle(self):
        # Ctrl + A, and both are up again: everything is selected, and the next BackSpace would delete it
        up = threading.Timer(0.03, self.held.clear)

        def select_all(count):
            if count == 2:
                self.held.add('ctrl')
                up.start()
        self.addCleanup(up.join)
        self.on_backspace = select_all
        error = self.replace()
        self.not_pasted(error)
        self.assertEqual((self.deleted(), error.replaced), (2, 2))

    def test_a_key_of_the_user_in_the_middle(self):
        # so fast that Ctrl is up again when we look
        for key in (KeyCode.A, KeyCode.LEFT, None):
            with self.subTest(key):
                self.keys.clear()
                self.on_backspace = lambda count, key=key: (
                    self.sim.last_paste.on_activity('key', KeyCode.BACKSPACE, True),        # our own, told to us
                    count == 2 and self.sim.last_paste.on_activity('key', key, True))
                error = self.replace()
                self.not_pasted(error)
                self.assertEqual((self.deleted(), error.replaced), (2, 2))
                self.assertEqual(error.paste_blocked, input_simulation.INTERRUPTED)

    def test_what_is_left_after_ctrl_a(self):
        field = Field('x' * 5)

        def backspace(count):
            field.backspace()
            if count == 2:
                field.select_all(self.sim.last_paste)
        self.on_backspace = backspace
        self.not_pasted(self.replace())
        self.assertEqual(field.text, 'the text of the user, xxx')

    def test_control_our_own_keys_do_not_end_it(self):
        self.on_backspace = lambda count: self.sim.last_paste.on_activity('key', KeyCode.BACKSPACE, True)
        self.on_ctrl = lambda: self.sim.last_paste.on_activity('key', KeyCode.CTRL_LEFT, True)
        result = self.replace()
        self.assertEqual((result.pasted, result.replaced), (True, 5))
        self.assertTrue(self.sim.last_paste.armed)


class OnX11(unittest.TestCase):
    def setUp(self):
        self.rig = Rig(self)
        self.obeys, self.closed = True, False
        for name, value in (('activate_window', self.activate), ('window_exists', lambda window: not self.closed)):
            patch = mock.patch.object(input_simulation, name, value)
            patch.start()
            self.addCleanup(patch.stop)

    def activate(self, window):
        if self.obeys and not self.closed:
            self.rig.active = window

    def deleted(self):
        """How many BackSpaces went out."""
        return sum(int(event[1][4]) for event in self.rig.events if event[0] == 'run' and event[1][-1] == 'BackSpace')

    def not_pasted(self, error, text):
        self.assertNotIn(('run', PASTE), self.rig.events)
        self.assertEqual([event for event in self.rig.events if event[0] == 'copy'][-1], ('copy', text))
        self.assertFalse(self.rig.sim.last_paste.armed)
        return error.paste_blocked if isinstance(error, PasteNotSent) else None


class ADictationOnX11(OnX11):
    def test_its_window_refuses_the_focus(self):
        self.rig.active, self.obeys = B, False
        with self.assertRaises(PasteNotSent) as caught:
            self.rig.sim.typewrite('text')
        self.assertEqual(self.not_pasted(caught.exception, 'text'), input_simulation.ANOTHER_WINDOW)

    def test_its_window_was_closed(self):
        self.rig.active, self.closed = B, True
        with self.assertRaises(TargetWindowGone) as caught:
            self.rig.sim.typewrite('text')
        self.not_pasted(caught.exception, 'text')

    def test_an_answer_that_takes_long_is_no_answer(self):
        # the X server stands still: what it said may be old by now, and nothing else is asked
        def slow():
            asked.append(1)
            threading.Event().wait(0.05)
            return A
        asked, begun = [], []
        real = self.rig.sim.route.only_into

        def only_into(*arguments, **named):
            begun.append(len(asked))
            return real(*arguments, **named)
        with mock.patch.object(input_simulation, 'active_window_id', slow), \
                mock.patch.object(input_simulation, 'X11_LOOK_S', 0.01), \
                mock.patch.object(self.rig.sim.route, 'only_into', only_into):
            with self.assertRaises(PasteNotSent) as caught:
                self.rig.sim.typewrite('text')
        self.assertEqual(self.not_pasted(caught.exception, 'text'), input_simulation.ANOTHER_WINDOW)
        self.assertEqual(len(asked) - begun[0], 1)

    def test_the_other_methods_type_into_its_window_or_nowhere(self):
        typed = []
        self.rig.sim._type_with_pynput = lambda text, delay, window: typed.append((self.rig.active, text))
        self.rig.sim.input_method, self.rig.active = 'pynput', B
        self.rig.sim.typewrite('one')
        self.assertEqual(typed, [(A, 'one')])
        self.rig.active, self.obeys = B, False
        with self.assertRaises(PasteNotSent) as caught:
            self.rig.sim.typewrite('two')
        self.assertEqual(self.not_pasted(caught.exception, 'two'), input_simulation.ANOTHER_WINDOW)
        self.assertEqual(len(typed), 1)


class KeyByKey(OnX11):
    """`input_method: pynput` (#448): the user goes to another window while a text is being typed."""
    TEXT = 'abcdefghij'

    def setUp(self):
        super().setUp()
        self.typed, self.on_char = {A: '', B: '', None: ''}, lambda count: None
        sim = self.rig.sim
        sim.input_method, sim.keyboard = 'pynput', mock.Mock(press=self.press)
        patch = mock.patch.object(input_simulation, '_TYPING_CHECK_S', 0)      # (looks before each character)
        patch.start()
        self.addCleanup(patch.stop)

    def press(self, char):
        self.typed[self.rig.active] += char
        self.on_char(sum(map(len, self.typed.values())))

    def leave_after(self, count, window=B):
        def on_char(typed):
            if typed == count:
                self.rig.active = window
        self.on_char = on_char

    def test_the_rest_does_not_go_into_the_new_window(self):
        self.leave_after(5)
        with self.assertRaises(PasteNotSent) as caught:
            self.rig.sim.typewrite(self.TEXT)
        self.assertEqual((self.typed[A], self.typed[B]), ('abcde', ''))
        self.assertEqual(self.not_pasted(caught.exception, self.TEXT), input_simulation.TYPING_STOPPED)

    def test_no_key_may_be_sent_any_more(self):
        """A locked screen, or a window of ours: a part is there only when a character has gone out."""
        for reason, count in itertools.product((input_simulation.SCREEN_LOCKED, input_simulation.OWN_WINDOW), (0, 5)):
            with self.subTest(reason=reason, typed=count):
                self.typed[A], asked = '', []

                def blocked():
                    asked.append(self.typed[A])
                    # (the first question comes before the loop)
                    return reason if len(asked) > 1 and len(self.typed[A]) >= count else None
                with mock.patch.object(input_simulation, 'blocked_reason', blocked), \
                        self.assertRaises(PasteNotSent) as caught:
                    self.rig.sim.typewrite(self.TEXT)
                self.assertEqual(self.typed[A], self.TEXT[:count])
                self.assertEqual(self.not_pasted(caught.exception, self.TEXT),
                                 input_simulation.TYPING_STOPPED if count else reason)

    def test_the_program_ends(self):
        """No failure: nobody is there to be told, and no key follows (#405)."""
        def on_char(typed):
            self.rig.sim._ended = typed == 5
        self.on_char = on_char
        self.rig.sim.typewrite(self.TEXT)
        self.assertEqual(self.typed[A], 'abcde')

    def test_nor_that_of_a_continuous_recording(self):
        self.leave_after(5)
        with self.assertRaises(PasteNotSent):
            self.rig.sim.paste_into(A, self.TEXT)
        self.assertEqual((self.typed[A], self.typed[B]), ('abcde', ''))

    def test_its_window_is_closed_meanwhile(self):
        def on_char(typed):
            if typed == 5:
                self.rig.active, self.closed = B, True
        self.on_char = on_char
        with self.assertRaises(TargetWindowGone) as caught:
            self.rig.sim.typewrite(self.TEXT)
        self.assertEqual(self.typed[B], '')
        self.not_pasted(caught.exception, self.TEXT)

    def test_no_answer_does_not_end_it(self):
        self.leave_after(5, None)
        self.assertTrue(self.rig.sim.typewrite(self.TEXT).pasted)
        self.assertEqual(self.typed, {A: 'abcde', B: '', None: 'fghij'})

    def test_a_wayland_session_is_as_it_was(self):
        self.assertIsInstance(self.rig.sim.route, input_simulation.X11Route)    # (chosen now: no compositor here)
        self.leave_after(5)
        with mock.patch.object(input_simulation.wayland_session, 'is_wayland', lambda: True), \
                mock.patch.object(input_simulation, 'blocked_reason', lambda: None):
            self.assertTrue(self.rig.sim.typewrite(self.TEXT).pasted)
        self.assertEqual((self.typed[A], self.typed[B]), ('abcde', 'fghij'))

    def test_control_the_user_stays(self):
        self.assertTrue(self.rig.sim.typewrite(self.TEXT).pasted)
        self.assertEqual(self.typed[A], self.TEXT)


class AnotherWindowHasItsNumber(OnX11):
    """The window was closed while the user spoke, and a program opened since got its number (#448)."""

    def setUp(self):
        super().setUp()
        self.windows = {A: (10, 'editor'), B: (20, 'mail')}
        self.typed, sim = [], self.rig.sim
        sim._type_with_pynput = lambda text, delay, window: self.typed.append(text)
        patch = mock.patch.object(input_simulation, 'window_identity', self.windows.get)
        patch.start()
        self.addCleanup(patch.stop)
        sim.remember_target_window()
        self.rig.events.clear()

    def refused(self, paste, *arguments):
        self.rig.events.clear()
        with self.assertRaises(TargetWindowGone) as caught:
            paste(*arguments)
        self.not_pasted(caught.exception, 'text')
        self.assertEqual(self.typed, [])

    def test_a_dictation(self):
        self.windows[A] = (99, 'terminal')
        for method in ('clipboard', 'pynput'):
            with self.subTest(method):
                self.rig.sim.input_method = method
                self.refused(self.rig.sim.typewrite, 'text')

    def test_a_dictation_whose_text_comes_when_the_next_one_has_begun(self):
        take = input_simulation.TakeText('text', self.rig.sim.target_window_id)
        self.windows[A], self.rig.active = (99, 'terminal'), B
        self.rig.sim.remember_target_window()
        self.refused(lambda: self.rig.sim.typewrite(str(take), target=take.target))

    def test_a_continuous_recording(self):
        session = SessionBuffer(self.rig.sim.target_window_id)
        self.windows[A] = (99, 'terminal')
        self.refused(self.rig.sim.paste_into, session.target, 'text')

    def test_the_same_program_with_a_window_of_another_kind(self):
        self.windows[A] = (10, 'dialog')
        self.refused(self.rig.sim.typewrite, 'text')

    def test_it_is_closed_only_during_the_paste(self):
        def settle():
            self.windows[A] = (99, 'terminal')
        with mock.patch.object(self.rig.sim.route, 'settle', settle):
            self.refused(self.rig.sim.typewrite, 'text')

    def test_an_identity_that_cannot_be_read_now_is_no_reason(self):
        del self.windows[A]
        self.rig.sim.typewrite('text')
        self.assertIn(('run', PASTE), self.rig.events)

    def test_nor_one_that_could_not_be_read_at_the_start(self):
        del self.windows[A]
        self.rig.sim.remember_target_window()
        self.windows[A] = (99, 'terminal')
        self.rig.sim.typewrite('text')
        self.assertIn(('run', PASTE), self.rig.events)

    def test_control_the_same_window(self):
        self.rig.sim.typewrite('text')
        self.rig.sim.paste_into(self.rig.sim.target_window_id, 'text')
        self.assertEqual(self.rig.events.count(('run', PASTE)), 2)


class AReplacementOnX11(OnX11):
    """What the route makes of the answers of x11_keys.py; that one is asked itself in tests/test_x11_keys.py."""
    LONG = 'x' * 34

    def setUp(self):
        super().setUp()
        self.rig.dictate(self.LONG)

    def correct(self, after):
        """The correction; `after(n)` happens with the n-th BackSpace."""
        count = [0]

        def on_run(argv):
            if argv[-1] == 'BackSpace':
                count[0] += 1
                after(count[0])
        self.rig.on_run = on_run
        self.rig.correct(original=self.LONG, add_space=False)

    def test_it_goes_one_by_one(self):
        numbers = []
        self.correct(numbers.append)
        self.assertEqual((numbers, self.deleted()), (list(range(1, 35)), len(self.LONG)))
        self.assertEqual(self.rig.messages, [f'[replaced] replaced {len(self.LONG)} chars'])

    def test_another_window_in_the_middle_ends_it(self):
        def after(n):
            if n == 2:
                self.rig.active = B
        with self.assertRaises(PasteNotSent) as caught:
            self.correct(after)
        self.assertEqual(self.not_pasted(caught.exception, 'fixed text'), input_simulation.ANOTHER_WINDOW)
        self.assertEqual((self.deleted(), caught.exception.replaced), (2, 2))
        self.assertIn('deleted 2 chars', self.rig.messages[0])

    def test_it_ends_also_when_the_window_is_back_at_once(self):
        looks = []

        def front():
            looks.append(1)
            return B if len(looks) == 9 else A          # one look in the middle sees it
        with mock.patch.object(input_simulation, 'active_window_id', front):
            with self.assertRaises(PasteNotSent) as caught:
                self.correct(lambda n: None)
        self.not_pasted(caught.exception, 'fixed text')
        self.assertIn(self.deleted(), range(1, 9))

    def test_a_click_in_the_middle_ends_it(self):
        with self.assertRaises(PasteNotSent) as caught:
            self.correct(lambda n: n == 1 and click(self.rig.sim.last_paste))
        self.assertEqual(self.not_pasted(caught.exception, 'fixed text'), input_simulation.INTERRUPTED)
        self.assertEqual((self.deleted(), caught.exception.replaced), (1, 1))

    def test_a_key_of_the_user_in_the_middle_ends_it(self):
        last = self.rig.sim.last_paste

        def after(n):
            last.on_activity('key', KeyCode.BACKSPACE, True)        # our own, told to us
            if n == 2:
                last.on_activity('key', KeyCode.CTRL_LEFT, True)
                last.on_activity('key', KeyCode.A, True)
        with self.assertRaises(PasteNotSent) as caught:
            self.correct(after)
        self.assertEqual(self.not_pasted(caught.exception, 'fixed text'), input_simulation.INTERRUPTED)
        self.assertEqual((self.deleted(), caught.exception.replaced), (2, 2))

    def test_a_key_before_the_first_backspace_makes_it_a_plain_paste(self):
        # x11_keys sees a key that is held, and nothing is gone yet
        with mock.patch.object(input_simulation.x11_keys, 'backspaces', lambda *_a: x11_keys.USER):
            self.correct(lambda n: None)
        self.assertEqual(self.deleted(), 0)
        self.assertIn(('run', PASTE), self.rig.events)
        self.assertIn('plain paste (reason: a key is held down', self.rig.messages[0])

    def test_what_is_left_after_ctrl_a(self):
        field = Field(self.LONG)

        def after(n):
            field.backspace()
            if n == 2:
                field.select_all(self.rig.sim.last_paste)
        with self.assertRaises(PasteNotSent):
            self.correct(after)
        self.assertEqual(field.text, 'the text of the user, ' + 'x' * (34 - 2))

    def test_a_click_with_the_last_backspace(self):
        with self.assertRaises(PasteNotSent) as caught:
            self.correct(lambda n: n == 34 and click(self.rig.sim.last_paste))
        self.not_pasted(caught.exception, 'fixed text')
        self.assertEqual(caught.exception.replaced, len(self.LONG))

    def test_a_click_between_the_last_backspace_and_the_paste_key(self):
        def blocked():
            if self.deleted() == len(self.LONG):
                click(self.rig.sim.last_paste)
        with mock.patch.object(input_simulation, 'blocked_reason', blocked):
            with self.assertRaises(PasteNotSent) as caught:
                self.correct(lambda n: None)
        self.assertEqual(self.not_pasted(caught.exception, 'fixed text'), input_simulation.INTERRUPTED)
        self.assertEqual(caught.exception.replaced, len(self.LONG))


class TheProgramIsStillBusyWithTheLastPaste(OnX11):
    """A correction on the GUI thread: the program in front has not taken the dictation from the clipboard. It
    would get the correction for it, and the BackSpaces would reach what stood before."""

    def setUp(self):
        super().setUp()
        self.rig.dictate(NEWEST)
        self.waited = []
        clipboard = input_simulation._x11_clipboard
        clipboard.wait_for_the_last = self.waited.append
        clipboard.not_read_yet = lambda: self.busy

    def test_no_key(self):
        self.busy = True
        with self.assertRaises(PasteNotSent) as caught:
            self.rig.correct()
        self.assertEqual(caught.exception.paste_blocked, input_simulation.PROGRAM_BUSY)
        self.assertEqual([event for event in self.rig.events if event[0] == 'run'], [])
        self.assertEqual(self.rig.sends(), [('copy', 'fixed text ')])

    def test_control_it_has_read_it(self):
        self.busy = False
        self.rig.correct()
        self.assertIn(('run', PASTE), self.rig.events)


class AKeyWhileTheHotkeyIsHeld(unittest.TestCase):
    """The hotkey itself keeps the last paste: it goes to no text. Another key does not become harmless
    because the hotkey is down: Right Ctrl, the hotkey on Windows, and A select everything in the editor."""

    def setUp(self):
        self.paste = LastPaste(monitor_ok=lambda: True)
        self.paste.arm('text ', A)
        self.listener = KeyListener.__new__(KeyListener)
        self.listener.active_backend = object()
        self.listener.callbacks = {'on_activate': [], 'on_deactivate': [], 'on_activity': [self.paste.on_activity]}

    def hotkey(self, *chords):
        chords = [KeyChord(parse_key_names(chord)[0]) for chord in chords]
        self.listener.key_chord = chords[0] if len(chords) == 1 else AnyKeyChord(chords)

    def press(self, *keys):
        for key in keys:
            if key is not None:
                self.listener.on_input_event((key, InputEvent.KEY_PRESS))
            self.listener.on_activity('key', key, True)

    def refused(self):
        return self.paste.replace_blocker('text ', A, 0) is not None and self.paste.moves > 0

    def test_right_ctrl_and_another_key(self):
        for key in (KeyCode.A, KeyCode.BACKSPACE, KeyCode.LEFT, None):      # (None: a key without a name here)
            with self.subTest(key):
                self.setUp()
                self.hotkey('ctrl_right')
                self.press(KeyCode.CTRL_RIGHT, key)
                self.assertTrue(self.refused())

    def test_the_hotkey_alone_keeps_the_paste_as_long_as_it_is_held(self):
        for chord, keys in (('ctrl_right', [KeyCode.CTRL_RIGHT]), ('f13', [KeyCode.F13]),
                            ('ctrl+shift+space', [KeyCode.CTRL_LEFT, KeyCode.SHIFT_RIGHT, KeyCode.SPACE])):
            with self.subTest(chord):
                self.setUp()
                self.hotkey(chord)
                self.press(*keys, keys[-1], keys[-1])       # (a held key repeats)
                self.assertFalse(self.refused())

    def test_a_key_of_another_hotkey_that_is_not_complete(self):
        self.hotkey('ctrl_right', 'ctrl+shift+space')
        self.press(KeyCode.CTRL_RIGHT, KeyCode.SPACE)
        self.assertTrue(self.refused())

    def test_either_of_two_hotkeys_keeps_the_paste(self):
        self.hotkey('ctrl_right', 'f13')
        self.press(KeyCode.F13)
        self.assertFalse(self.refused())


if __name__ == '__main__':
    unittest.main()
