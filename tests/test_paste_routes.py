# Copyright 2026 Iblis Lin <iblis@apache.org>
# SPDX-License-Identifier: Apache-2.0
"""
The routes of a clipboard paste (#49, docs/wayland-design.md sections 3 and 4): the order in which
InputSimulator asks a route for each step.

What X11Route and WindowsRoute do is pinned by tests/rewrite_specs/test_input_simulation_spec.py.
"""
import os
import sys
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import sandboxed  # noqa: E402,F401
import ast
import threading
import unittest
from types import SimpleNamespace
from unittest import mock

REPO = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(REPO, 'src'))
os.environ.setdefault('QT_QPA_PLATFORM', 'offscreen')

from fake_loan import AtOnce, FakeLoan, no_threads  # noqa: E402
from fake_x11_clipboard import NoX11Clipboard  # noqa: E402
from whispernib import input_simulation as sim_mod  # noqa: E402
from whispernib import x11_loan  # noqa: E402
from whispernib.input_simulation import InputSimulator, PasteNotSent  # noqa: E402
from whispernib.utils import ConfigManager  # noqa: E402
from whispernib.wayland.compositor import Unsupported  # noqa: E402
from whispernib.wayland.data_control import text_content  # noqa: E402
from whispernib.wayland.virtual_keys import KeyboardFailed  # noqa: E402


class RouteCase(unittest.TestCase):
    """Fakes around an InputSimulator; everything that happens is in `events`, in order."""

    def setUp(self):
        self.events, self.reasons = [], [None]

        def blocked():
            self.events.append('blocked?')
            return self.reasons.pop(0) if len(self.reasons) > 1 else self.reasons[0]
        self.patch(sim_mod, 'blocked_reason', blocked)
        self.patch(sim_mod, 'wait_for_modifiers_released', lambda: True)
        self.patch(sim_mod, 'window_class', lambda window: '')
        self.patch(sim_mod.time, 'sleep', lambda s: self.events.append(('sleep', s)))
        self.patch(ConfigManager, 'get_config_value', lambda *keys: {
            'input_method': 'clipboard', 'writing_key_press_delay': 0.0}.get(keys[-1]))
        self.patch(ConfigManager, 'console_print', lambda message: None)
        # what is done behind a paste is done in its place here
        self.patch(sim_mod, 'threading', no_threads)

    def patch(self, target, name, value):
        patcher = mock.patch.object(target, name, value)
        patcher.start()
        self.addCleanup(patcher.stop)

    def simulator(self, route):
        self.patch(sim_mod, 'route_for_session', lambda: route)
        return InputSimulator()


class FakeRoute:
    ending, deleted = None, 0           # as X11Route: what a paste that is refused at once finds there

    def __init__(self, events, window='7', saved='OLD'):
        self.events, self.window, self.saved = events, window, saved

    def target(self):
        self.events.append('target')
        return self.window

    def read_selections(self):
        self.events.append('read')
        return self.saved

    def press_paste(self, typist, text, target, paste_key, erase, replace, note):
        self.events.append(('press', text, target, paste_key, erase))
        return True, 0, note

    def paste_key(self, target):
        return 'some+key'

    over = 0

    def paste_over(self):               # counted apart, so the order of the steps stays readable
        self.over += 1

    def stop_when_over(self):           # only at the end of the program (#496)
        pass

    def __getattr__(self, name):        # prepare, activate, set_selections, settle, restore
        return lambda *args: self.events.append((name, *args))


class TheStepsOfAPaste(RouteCase):
    def test_every_question_goes_to_the_route_in_this_order(self):
        typist = self.simulator(FakeRoute(self.events))
        self.assertTrue(typist.typewrite('你好').pasted)
        self.assertEqual(self.events, [
            'blocked?', ('prepare',), 'read', 'target', ('activate', '7'), ('set_selections', '你好'), ('settle',),
            ('press', '你好', '7', 'some+key', 0), ('sleep', sim_mod.CLIPBOARD_RESTORE_DELAY),
            ('restore', 'OLD')])

    def test_nothing_read_is_nothing_put_back_and_no_window_is_not_activated(self):
        typist = self.simulator(FakeRoute(self.events, window=None, saved=None))
        self.assertTrue(typist.typewrite('你好').pasted)
        self.assertEqual(self.events, ['blocked?', ('prepare',), 'read', 'target', ('set_selections', '你好'),
                                       ('settle',), ('press', '你好', None, 'some+key', 0)])

    def test_a_refused_paste_leaves_the_text_through_the_route(self):
        self.reasons = ['screen-locked']
        with self.assertRaises(PasteNotSent):
            self.simulator(FakeRoute(self.events)).typewrite('你好')
        self.assertEqual(self.events, ['blocked?', ('set_selections', '你好')])

    def test_the_route_hears_when_a_paste_is_over_whatever_came_of_it(self):
        route = FakeRoute(self.events)
        typist = self.simulator(route)
        self.assertTrue(typist.typewrite('你好').pasted)
        self.assertEqual(route.over, 1)
        self.assertFalse(typist.typewrite('  ').pasted)         # nothing was recognised
        self.assertEqual(route.over, 2)
        self.reasons = ['screen-locked']
        with self.assertRaises(PasteNotSent):
            typist.typewrite('你好')
        self.assertEqual(route.over, 3)
        self.reasons = [None]
        typist.paste_into(None, '你好')                          # a continuous session's text
        self.assertEqual(route.over, 4)

    def test_a_take_that_ends_without_a_paste_is_over_for_the_route_too(self):
        # #180: a cancelled or too short take never reaches typewrite, and the session its start
        # opened (GNOME) stayed open until the next dictation
        route = FakeRoute(self.events)
        typist = self.simulator(route)
        take = typist.remember_target_window()
        typist.take_over(take)
        self.assertEqual(route.over, 1)

    def test_a_take_that_ends_after_the_next_one_began_leaves_the_new_session(self):
        route = FakeRoute(self.events)
        typist = self.simulator(route)
        old = typist.remember_target_window()
        new = typist.remember_target_window()
        self.assertNotEqual(old, new)
        typist.take_over(old)
        self.assertEqual(route.over, 0)
        typist.take_over(new)
        self.assertEqual(route.over, 1)

    def test_the_window_a_recording_starts_in_is_the_routes_answer(self):
        typist = self.simulator(FakeRoute(self.events, window='42'))
        typist.remember_target_window()
        self.assertEqual(typist.target_window_id, '42')
        self.assertEqual(self.events, ['target', ('recording_started',)])


class TheRouteOfASession(unittest.TestCase):
    def test_by_platform_and_session(self):
        for platform, wayland, route in (
                ('win32', False, sim_mod.WindowsRoute), ('linux', False, sim_mod.X11Route),
                ('linux', True, sim_mod.WaylandRoute)):
            with mock.patch.object(sim_mod.sys, 'platform', platform), \
                    mock.patch.object(sim_mod, 'Compositor'), \
                    mock.patch.object(sim_mod.remote_keys, 'shared'), \
                    mock.patch.object(sim_mod.wayland_session, 'is_wayland', lambda: wayland):
                self.assertIs(type(sim_mod.route_for_session()), route)


XDOTOOL = ['xdotool', 'key', '--clearmodifiers', 'shift+Insert']


class FakeDesk:
    """A Compositor without the parts named in `broken`; like KWin it has no virtual keyboard unless
    `keys` is set: 'ready', 'broken' (offered, and none can be had) or 'half' (breaks while pressing)."""

    def __init__(self, events, broken=(), keys=None):
        self.events, self.broken, self.keys = events, set(broken), keys

    def _do(self, part, *event):
        if part in self.broken:
            raise Unsupported(part)
        self.events.append(event)

    def prepare_keys(self):
        if self.keys is None:
            raise Unsupported('virtual-keyboard')
        if self.keys == 'broken':
            raise KeyboardFailed('no keymap')
        self.events.append(('prepare keys',))

    def press(self, chord):
        self.events.append(('virtual', chord))
        if self.keys == 'half':
            raise ConnectionError('gone')

    def open(self):
        self.events.append(('open',))

    def read_selections(self, which):
        self._do('clipboard', 'read', tuple(which))
        return dict.fromkeys(which, text_content('OLD'))

    def lend(self, text, kept):
        self._do('clipboard', 'set', text)
        self.kept, self.loan = kept, FakeLoan()
        return self.loan

    def restore(self, saved, loan):
        assert loan is self.loan
        self._do('restore' if 'restore' in self.broken else 'clipboard', 'restore',
                 {which: content['STRING'].decode() for which, content in saved.items()})
        return list(saved)


class FakeRemote:
    """remote_keys.RemoteKeys as the route sees it: a state, and press() that says whether it did."""

    def __init__(self, events, state=None, pressed=True):
        self.events, self.state, self.pressed = events, state, pressed

    def press(self, chord, before=lambda: None):
        self.events.append(('portal waits',))       # for its session, up to 3 s
        before()
        self.events.append(('portal', chord))
        if isinstance(self.pressed, Exception):
            raise self.pressed
        return self.pressed

    def recording_started(self):
        self.events.append(('portal session',))

    over = 0

    def paste_over(self):               # counted apart, like FakeRoute's
        self.over += 1


class WaylandCase(RouteCase):
    """The program in a Wayland session; `broken` are the parts this compositor does not have.
    `portal` is the state of the RemoteDesktop permission (None: not known yet)."""

    def start(self, *broken, window=None, xdotool=0, tools=('xsel',), keys=None, portal=None,
              pressed=True, desktop='sway'):
        environ = mock.patch.dict(sim_mod.os.environ, {'XDG_CURRENT_DESKTOP': desktop})
        environ.start()
        self.addCleanup(environ.stop)
        self.desk = FakeDesk(self.events, broken, keys)
        self.remote = FakeRemote(self.events, portal, pressed)
        self.patch(sim_mod.remote_keys, 'shared', lambda: self.remote)
        self.returncode = xdotool

        def run(argv, **kwargs):
            if argv[0] == 'xdotool' and self.returncode is None:
                raise FileNotFoundError('xdotool')
            self.events.append(argv if argv[0] == 'xdotool' else
                               (*argv, kwargs['input'].decode()) if 'input' in kwargs else tuple(argv))
            return SimpleNamespace(returncode=self.returncode if argv[0] == 'xdotool' else 0, stdout=b'OLD')
        self.patch(sim_mod, 'Compositor', lambda: self.desk)
        self.patch(sim_mod.wayland_session, 'is_wayland', lambda: True)
        self.patch(sim_mod, 'active_window_id', lambda: window)
        self.patch(sim_mod, '_x11_window_class', lambda w: 'xterm')
        self.patch(sim_mod, '_qt_owned_clipboard_text', lambda: None)
        self.patch(sim_mod, '_qt_owned_primary_text', lambda: None)
        # (without a selection of our own; with one: tests/test_x11_loan.py)
        self.patch(sim_mod, '_xwayland_clipboards', dict.fromkeys(('clipboard', 'primary'), NoX11Clipboard()))
        self.patch(sim_mod.x11_clipboard, 'read', lambda *_: None)
        self.patch(sim_mod.subprocess, 'run', run)
        self.patch(sim_mod.shutil, 'which', lambda tool: tool if tool in tools else None)
        self.patch(sim_mod.pyperclip, 'copy', lambda text: self.events.append(('pyperclip', text)))
        self.patch(sim_mod.sys, 'platform', 'linux')
        typist = InputSimulator()
        self.assertEqual(self.events, [('open',)])      # at the start, not at the first paste
        self.events.clear()
        return typist

    def not_sent(self, typist, reason):
        with self.assertRaises(PasteNotSent) as caught:
            typist.typewrite('你好')
        self.assertEqual(caught.exception.paste_blocked, reason)
        self.assertFalse([e for e in self.events if e[0] == 'restore' or 'OLD' in e])


class AWaylandPaste(WaylandCase):
    def test_through_the_compositor_with_no_settle_pause(self):
        self.assertTrue(self.start().typewrite('你好').pasted)
        self.assertEqual(self.events, [
            'blocked?', ('read', ('clipboard', 'primary')), ('set', '你好'), 'blocked?', XDOTOOL,
            ('sleep', 0.4), ('restore', {'clipboard': 'OLD', 'primary': 'OLD'})])

    def test_without_data_control_both_selections_go_through_xwayland(self):
        self.assertTrue(self.start('clipboard').typewrite('你好').pasted)
        self.assertEqual(self.events, [
            'blocked?', ('xclip', '-selection', 'clipboard', '-o'), ('xclip', '-selection', 'primary', '-o'),
            ('xsel', '--clipboard', '--input', '你好'), ('xsel', '--primary', '--input', '你好'),
            ('sleep', 0.15), 'blocked?', XDOTOOL, ('sleep', 0.4),
            ('xsel', '--clipboard', '--input', 'OLD'), ('xsel', '--primary', '--input', 'OLD')])

    def test_what_somebody_copied_right_before_the_key_is_neither_pasted_nor_lost(self):
        # #353: the key went out all the same, and pasted what was copied
        for way in ({}, {'keys': 'ready'}, {'portal': 'allowed'}):
            with self.subTest(way):
                self.events.clear()
                typist = self.start(**way)
                real, contents = self.desk.lend, ['OLD', 'newer']

                def lend(text, kept):
                    loan = real(text, kept)
                    loan.is_ours = len([e for e in self.events if e[0] == 'set']) > 1      # the first is replaced
                    return loan
                self.desk.lend = lend
                self.desk.read_selections = lambda which: dict.fromkeys(which, text_content(contents.pop(0)))
                self.assertTrue(typist.typewrite('你好').pasted)
                keys = [e for e in self.events if e[0] in ('set', 'virtual', 'portal', 'xdotool')]
                self.assertEqual([e[0] for e in keys[:2]], ['set', 'set'], 'our text is there again')
                self.assertEqual(len(keys), 3, 'and then one key')
                self.assertEqual(self.events[-1], ('restore', {'clipboard': 'newer', 'primary': 'newer'}))

    def test_xclip_is_taken_before_xsel_and_pyperclip_when_there_is_neither(self):
        typist = self.start('clipboard', tools=('xsel', 'xclip'))
        typist.route.read_selections()
        self.events.clear()
        typist.route.set_selections('x')
        self.assertEqual(self.events, [('xclip', '-selection', 'clipboard', '-i', 'x'),
                                       ('xclip', '-selection', 'primary', '-i', 'x')])
        self.events.clear()
        self.start('clipboard', tools=()).route.set_selections('x')
        self.assertEqual(self.events[-1], ('pyperclip', 'x'))

    def test_the_old_content_waits_for_a_reader_and_the_next_paste_too(self):
        typist = self.start()
        loan = FakeLoan()
        route, slept = typist.route, []
        loan.read, loan.key_at, clock = False, 0, [0.0]

        def sleep(seconds):
            slept.append(seconds)
            clock[0] += seconds
        self.patch(sim_mod.time, 'sleep', sleep)
        self.patch(sim_mod.time, 'monotonic', lambda: clock[0])
        for read_at in (0.6, 2):
            clock[0], loan.asked_at = 0, 0
            loan.was_read = lambda: clock[0] >= read_at and not setattr(loan, 'asked_at', read_at)
            sim_mod._wait_for_a_read([loan], sim_mod.X11_READ_TIMEOUT_S)
            self.assertAlmostEqual(clock[0], read_at + 0.4, delta=0.02)
        clock[0], loan.was_read = 0, lambda: False
        sim_mod._wait_for_a_read([loan], sim_mod.X11_READ_TIMEOUT_S)
        self.assertAlmostEqual(clock[0], sim_mod.X11_READ_TIMEOUT_S, delta=0.02)
        for change, until in ((lambda: None, sim_mod.X11_READ_TIMEOUT_S + 1),
                              (lambda: setattr(loan, 'is_ours', False), 0),
                              (lambda: (setattr(loan, 'is_ours', True), setattr(loan, 'over', True)), 0)):
            clock[0], route._last = 0, (loan,)
            change()
            route._wait_for_the_last()
            self.assertAlmostEqual(clock[0], until, delta=0.02)

    def test_each_give_back_belongs_to_its_own_paste(self):
        # the next paste may begin while the wait for the last one goes on
        typist, waiting = self.start(), []
        self.patch(sim_mod, 'threading', SimpleNamespace(
            Thread=lambda target, args, name, **_named: AtOnce(target, args) if name == 'xdotool-key' else SimpleNamespace(
                start=lambda: waiting.append((target, args))),
            current_thread=lambda: 1, main_thread=lambda: 1, Lock=threading.Lock))
        typist.typewrite('one')
        first = self.desk.loan
        typist.typewrite('two')
        self.assertIs(waiting[0][1][0][0], first)
        self.assertIs(waiting[1][1][0][0], self.desk.loan)
        self.assertFalse([e for e in self.events if e[0] == 'restore'], 'behind the paste')

    def test_one_line_says_what_became_of_it_and_no_text(self):
        typist, lines = self.start(), []
        self.patch(ConfigManager, 'console_print', lines.append)
        typist.typewrite('你好')
        self.assertRegex(lines[-1], r'^Clipboard: read 0 ms after the key; the old content is back, \d+ ms ')
        self.assertNotIn('你好', ''.join(lines))
        for old, known, said in ((None, True, 'is empty again'), (sim_mod.LOST, True, 'was not kept'),
                                 ({}, False, 'something newer')):
            self.assertIn(said, sim_mod._what_became_on_wayland([FakeLoan()], old, known))

    def test_a_clipboard_that_fails_at_the_end_is_put_back_through_xwayland(self):
        self.assertTrue(self.start('restore').typewrite('你好').pasted)
        self.assertEqual(self.events[-2:], [('xsel', '--clipboard', '--input', 'OLD'),
                                            ('xsel', '--primary', '--input', 'OLD')])

    def test_what_our_own_windows_hold_is_read_from_qt(self):
        typist = self.start()
        self.patch(sim_mod, '_qt_owned_primary_text', lambda: 'marked here')
        typist.typewrite('你好')
        self.assertEqual(self.events[1], ('read', ('clipboard',)))
        self.assertEqual(self.events[-1], ('restore', {'clipboard': 'OLD', 'primary': 'marked here'}))

    def test_a_key_that_cannot_be_sent_leaves_the_text_and_says_so(self):
        for returncode in (1, None):            # it failed; there is no xdotool
            with self.subTest(returncode=returncode):
                self.not_sent(self.start(xdotool=returncode), 'no-paste-key')
                self.assertEqual([e for e in self.events if e[0] == 'set'][-1], ('set', '你好'))
                self.events.clear()

    def test_locked_or_our_own_window_before_the_key(self):
        for broken in ((), ('clipboard',)):
            for reason in ('screen-locked', 'own-window'):
                with self.subTest(broken=broken, reason=reason):
                    self.reasons = [None, reason]
                    self.not_sent(self.start(*broken), reason)
                    self.assertNotIn(XDOTOOL, self.events)
                    self.events.clear()

    def test_a_replace_never_sends_a_backspace(self):
        typist = self.start(window='7')
        result = typist.typewrite('新', replace=sim_mod.ReplaceRequest(3, lambda: None))
        self.assertEqual((result.pasted, result.replaced), (True, 0))
        self.assertEqual([e for e in self.events if e[0] == 'xdotool'], [XDOTOOL])


class TheVirtualKeyboard(WaylandCase):
    def test_it_is_made_ready_first_and_pressed_instead_of_xdotool(self):
        self.assertTrue(self.start(keys='ready').typewrite('你好').pasted)
        self.assertEqual(self.events, [
            'blocked?', ('prepare keys',), ('read', ('clipboard', 'primary')), ('set', '你好'),
            'blocked?', ('virtual', 'shift+Insert'), ('sleep', 0.4),
            ('restore', {'clipboard': 'OLD', 'primary': 'OLD'})])

    def test_no_key_on_it_while_locked_or_into_our_own_window(self):
        for reason in ('screen-locked', 'own-window'):
            for reasons in ([reason], [None, reason]):
                with self.subTest(reasons=reasons):
                    self.reasons = list(reasons)
                    self.not_sent(self.start(keys='ready'), reason)
                    self.assertFalse([e for e in self.events if e[0] == 'virtual'])
                    self.assertEqual(self.events[-1], ('set', '你好'))
                    self.events.clear()

    def test_a_chord_that_broke_is_not_sent_another_way(self):
        self.not_sent(self.start(keys='half', window='7'), 'no-paste-key')
        self.assertNotIn(XDOTOOL, self.events)
        self.assertEqual(self.events[-1], ('set', '你好'))

    def test_one_that_cannot_be_had_leaves_xdotool_for_x11_windows_only(self):
        self.assertTrue(self.start(keys='broken', window='7').typewrite('你好').pasted)
        self.assertIn(XDOTOOL, self.events)
        self.events.clear()
        self.not_sent(self.start(keys='broken', window=None), 'no-paste-key')
        self.assertNotIn(XDOTOOL, self.events)
        self.assertEqual(self.events[-1], ('set', '你好'))


class ThePortal(WaylandCase):
    """The RemoteDesktop portal (#49 steps 6-7): first in the order once the user set it up; while
    its dialog is open or after a no, no other way of pressing keys (docs/wayland-design.md
    section 8); not set up, today's ways."""

    def test_set_up_it_presses_the_key_instead_of_the_others(self):
        for state in ('allowed', 'allowed_once'):
            with self.subTest(state=state):
                self.assertTrue(self.start('clipboard', keys='ready', window='7',
                                           portal=state).typewrite('你好').pasted)
                presses = [e for e in self.events if e[0] in ('portal', 'virtual', 'xdotool')]
                self.assertEqual(presses, [('portal', 'shift+Insert')])
                self.assertIn(('xsel', '--clipboard', '--input', '你好'), self.events)
                self.events.clear()

    def test_asking_or_refused_leaves_the_text_and_tries_no_other_key(self):
        for state in ('asking', 'refused'):
            with self.subTest(state=state):
                self.not_sent(self.start(keys='ready', window='7', portal=state), 'no-paste-key')
                self.assertFalse([e for e in self.events if e[0] in ('portal', 'virtual', 'xdotool')])
                self.assertEqual(self.events[-1], ('set', '你好'))
                self.events.clear()

    def test_not_set_up_it_is_todays_way(self):
        for desktop, state in (('KDE', None), ('KDE', 'unsupported'), ('KDE', 'not_asked'),
                               ('GNOME', None), ('GNOME', 'unsupported')):
            with self.subTest(desktop=desktop, state=state):
                self.assertTrue(self.start(window='7', portal=state,
                                           desktop=desktop).typewrite('你好').pasted)
                self.assertIn(XDOTOOL, self.events)
                self.assertNotIn(('portal', 'shift+Insert'), self.events)
                self.events.clear()

    def test_on_gnome_not_set_up_no_key_is_sent_and_the_text_stays(self):
        # #180: XWayland on GNOME turns xdotool's key into the desktop's own Remote Desktop
        # dialog in the middle of the dictation; the key is lost, and the clipboard used to be put
        # back over the text. GNOME asks again after idle minutes and each login, and nothing
        # tells whether XWayland may send keys now, so before "Set up" no key is tried at all.
        for desktop in ('GNOME', 'ubuntu:GNOME'):
            for keys in (None, 'ready', 'broken'):
                with self.subTest(desktop=desktop, keys=keys):
                    self.not_sent(self.start(window='7', portal='not_asked', keys=keys,
                                             desktop=desktop), 'paste-not-set-up')
                    self.assertFalse([e for e in self.events
                                      if e[0] in ('portal', 'virtual', 'xdotool')])
                    self.assertEqual([e for e in self.events if e[0] == 'set'][-1], ('set', '你好'))
                    self.events.clear()

    def test_a_portal_key_that_did_not_go_out_is_not_sent_another_way(self):
        for pressed in (False, ConnectionError('gone')):
            with self.subTest(pressed=pressed):
                self.not_sent(self.start(keys='ready', window='7', portal='allowed', pressed=pressed),
                              'no-paste-key')
                self.assertNotIn(XDOTOOL, self.events)
                self.assertFalse([e for e in self.events if e[0] == 'virtual'])
                self.events.clear()

    def test_a_recording_opens_the_session(self):
        typist = self.start(portal='allowed')
        typist.remember_target_window()
        self.assertIn(('portal session',), self.events)

    def test_no_key_through_it_while_locked_or_into_our_own_window(self):
        for reason in ('screen-locked', 'own-window'):
            with self.subTest(reason=reason):
                self.reasons = [None, reason]
                self.not_sent(self.start(portal='allowed'), reason)
                self.assertNotIn(('portal', 'shift+Insert'), self.events)
                self.events.clear()

    def test_the_screen_and_our_window_are_looked_at_after_the_wait_for_the_session(self):
        # #353: the look came before a wait of up to 3 s
        self.assertTrue(self.start(portal='allowed').typewrite('你好').pasted)
        key = self.events.index(('portal', 'shift+Insert'))
        self.assertEqual(self.events[key - 2:key], [('portal waits',), 'blocked?'])

    def test_the_portal_hears_when_a_paste_is_over_even_without_a_key(self):
        # GNOME 51 (tools/gnome-test): a dictation that sent no key left its session open
        self.reasons = [None, 'screen-locked']
        self.not_sent(self.start(portal='allowed'), 'screen-locked')
        self.assertEqual(self.remote.over, 1)


class TheWindowInFrontOnWayland(WaylandCase):
    def test_only_a_window_with_a_class_or_a_name_is_one(self):
        route = self.start(window='7').route
        for klass, name, window in (('xterm', None, '7'), ('', 'a title', '7'), ('', '', None), ('', None, None)):
            self.patch(sim_mod, '_x11_window_class', lambda w: klass)
            self.patch(sim_mod, '_xdotool', lambda *a: name)
            self.assertEqual(route.target(), window, (klass, name))

    def test_a_window_that_is_in_front_already_is_not_raised(self):
        route, raised = self.start(window='7').route, []
        self.patch(sim_mod, 'activate_window', raised.append)
        route.activate('7')
        self.assertEqual(raised, [])
        route.activate('8')
        self.assertEqual(raised, ['8'])


class TheWordLostIsAText(unittest.TestCase):
    """The mark was the string 'lost': a copy of that word was not put back with pyperclip, and the user was
    told that it was not kept."""

    def test_pyperclip_puts_the_word_back_and_nothing_is_reported(self):
        route = sim_mod.X11Route.__new__(sim_mod.X11Route)
        route.report = mock.Mock()
        with mock.patch.object(sim_mod.pyperclip, 'copy') as copy:
            route.restore('lost')
        copy.assert_called_once_with('lost')
        route.report.assert_not_called()


class WhenTheClipboardOfOurOwnIsGone(unittest.TestCase):
    """#378: what the user had copied, when the program or its connection to the X server ends."""

    def x11_route(self):
        route = sim_mod.X11Route()
        route.report = mock.Mock()
        copy = mock.patch.object(sim_mod.pyperclip, 'copy')
        self.addCleanup(copy.stop)
        return route, copy.start()

    def test_what_cannot_go_back_is_told(self):
        """A picture: pyperclip puts back a text only."""
        route, copy = self.x11_route()
        route.restore(sim_mod.LOST)
        self.assertIsInstance(route.report.call_args.args[0], sim_mod.ClipboardNotKept)
        copy.assert_not_called()

    def test_an_x_server_that_stops_answering_right_before_the_key(self):
        """The text goes back the way that needs no clipboard of our own."""
        route, copy = self.x11_route()
        route._loan = mock.Mock(**{'ours.return_value': True, 'key_is_next.side_effect': x11_loan.Busy('gone')})
        route._right_before_the_key('NEW', 7)
        route.restore('OLD')
        copy.assert_called_once_with('OLD')

    def test_the_end_of_the_program_on_wayland(self):
        """What is still lent through XWayland would end with the program: a tool takes it."""
        loans = {which: mock.Mock(**{'was_read.return_value': read})
                 for which, read in (('clipboard', False), ('primary', True))}
        for lent, read in ((None, False), (loans, True)):       # (read from one of the two: it is over for both)
            clipboards = {which: mock.Mock(**{'leave.return_value': text})
                          for which, text in (('clipboard', 'copied'), ('primary', None))}
            with self.subTest(read=read), mock.patch.object(sim_mod, '_xwayland_clipboards', clipboards), \
                    mock.patch.object(sim_mod, '_start_a_tool') as start:
                sim_mod.WaylandRoute.leave(mock.Mock(spec=sim_mod.WaylandRoute, _xwayland=lent))
                start.assert_called_once_with('copied', 'clipboard')
                for clipboard in clipboards.values():
                    clipboard.leave.assert_called_once_with(read)


def routes_without_all(source):
    """The stand-ins of a route in `source` (a class with `paste_over` and `target`) that neither come from another class nor
    answer every name: the next step that a route gets is missing in them, and the paste fails in a test
    about something else (0.5.0-rc.4, `stop_when_over`)."""
    found = []
    for node in ast.walk(ast.parse(source)):
        if isinstance(node, ast.ClassDef) and not node.bases:
            names = {part.name for part in node.body if isinstance(part, ast.FunctionDef)}
            if {'paste_over', 'target'} <= names and '__getattr__' not in names:
                found.append(node.name)
    return found


class TheStandIns(unittest.TestCase):
    def test_each_comes_from_a_real_route_or_answers_every_name(self):
        seen, found = 0, {}
        for folder, _dirs, files in os.walk(os.path.join(REPO, 'tests')):
            for name in files:
                if name.endswith('.py'):
                    with open(os.path.join(folder, name), encoding='utf-8') as f:
                        source = f.read()
                    seen += 'def paste_over' in source
                    if wrong := routes_without_all(source):
                        found[name] = wrong
        self.assertGreater(seen, 1, 'control')
        self.assertEqual(found, {}, 'derive it from input_simulation.X11Route')

    def test_a_planted_one_is_seen(self):
        body = '    def target(self):\n        pass\n\n    def paste_over(self):\n        pass\n'
        self.assertEqual(routes_without_all(f'class Route:\n{body}'), ['Route'])
        self.assertEqual(routes_without_all(f'class Route(X11Route):\n{body}'), [])


if __name__ == '__main__':
    unittest.main()
