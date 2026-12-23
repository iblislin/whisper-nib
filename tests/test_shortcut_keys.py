# Copyright 2026 Iblis Lin <iblis@apache.org>
# SPDX-License-Identifier: Apache-2.0
"""
The recording hotkey through the GlobalShortcuts portal (#49 step 8, whisperwriter/wayland/shortcut.py)
against a fake portal: which chord goes which way on each desktop, "asked once, by the button", one
press counted once, a key that repeats, a release that never comes, a portal that goes away; what
the program does with a press; and that X11 and Windows get nothing of it.

The answers of the fake are the ones measured on GNOME 51.2 (tools/gnome-test) or read in the sources
of xdg-desktop-portal-kde and -hyprland (docs/research/wayland-shortcuts.md).
"""
import os
import sys
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import sandboxed  # noqa: E402,F401
import json
import queue
import select
import subprocess
import tempfile
import threading
import unittest
from types import SimpleNamespace
from unittest import mock

REPO = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(REPO, 'src'))
os.environ.setdefault('QT_QPA_PLATFORM', 'offscreen')

from PySide6.QtWidgets import QApplication  # noqa: E402

APP = QApplication.instance() or QApplication(sys.argv)

from wait_support import sleep_pump, wait_for  # noqa: E402
from whisperwriter import key_listener, main  # noqa: E402
from whisperwriter.key_listener import InputEvent, KeyCode  # noqa: E402
from whisperwriter.utils import ConfigManager  # noqa: E402
from whisperwriter.wayland import shortcut  # noqa: E402
from whisperwriter.wayland.portal import PortalError, Refused  # noqa: E402
from whisperwriter.wayland.shortcut import (  # noqa: E402
    ASKING, BOUND, KEY_CHANGED, LISTENER, LOST, NO_ENTRY, NO_KEY, NOT_ASKED, NOT_POSSIBLE, REFUSED,
    TAKEN, UNKNOWN_PROGRAM, UNSUPPORTED, ShortcutKeys, plan, trigger)


class Desktop:
    """The portal, the desktop's memory and the user. `answers`: what the user does with each dialog
    (ADD, or a response code); a dialog opens only for ids the desktop does not know."""
    ADD = 'add'

    def __init__(self, version=2, known=False, answers=(), words='Press {}'):
        self.version, self.known, self.answers = version, known, list(answers)
        self.words = words              # trigger_description of a bound key
        self.stored = {}                # id -> trigger
        self.dialogs, self.portals, self.configured = [], [], 0
        self.create_code = 0            # CreateSession's answer
        self.wrong_code = None          # GNOME 48.0: what BindShortcuts answers although it worked
        self.reachable = True
        # The clock of the code under test moves when a signal is taken, not when it is sent.
        self.now = self.sent = 100.0

    def wait(self, seconds):
        self.sent += seconds

    def factory(self):
        if not self.reachable:
            raise ConnectionError('no session bus')
        portal = FakePortal(self)
        self.portals.append(portal)
        return portal

    @property
    def open(self):
        return [p for p in self.portals if p.session and not p.closed]

    def send(self, member, *body, path='/other'):
        portal = self.open[-1]
        portal.signals.put((self.sent, (member, path, body)))
        portal.poke()

    def press(self, name='record-Control_R'):
        self.send('Activated', self.open[-1].session, name, 1, {})

    def release(self, name='record-Control_R'):
        self.send('Deactivated', self.open[-1].session, name, 1, {})


class FakePortal:
    def __init__(self, desktop):
        self.desktop, self.registered = desktop, desktop.known
        self.session, self.closed = None, False
        self.signals = queue.SimpleQueue()
        self._read, self._write = os.pipe()

    def poke(self):
        os.write(self._write, b'.')

    def next_signal(self, wake=None, timeout=None):
        if self._read in select.select([self._read] + [wake] * (wake is not None), [], [], timeout)[0]:
            os.read(self._read, 1)
            self.desktop.now, signal = self.signals.get()
            if isinstance(signal, Exception):
                raise signal
            return signal
        return None

    def properties(self, interface):
        if self.desktop.version is None:
            raise PortalError('no such interface')
        return {'version': self.desktop.version}

    def create_session(self, interface):
        if not self.registered:
            raise PortalError('An app id is required', 'org.freedesktop.portal.Error.NotAllowed')
        if self.desktop.create_code:
            raise Refused('CreateSession', self.desktop.create_code)
        self.session = f'/session/{len(self.desktop.portals)}'
        return self.session

    def request(self, interface, member, signature, session, shortcuts, parent, slow=None):
        desktop = self.desktop
        wanted = {name: data.get('preferred_trigger', ('s', ''))[1] for name, data in shortcuts}
        if set(wanted) - set(desktop.stored):
            desktop.dialogs.append(wanted)
            answer = desktop.answers.pop(0)
            if isinstance(answer, tuple):       # (Event to wait for, the answer after it)
                gate, answer = answer
                if slow is not None and not gate.wait(0.05):
                    slow[1]()
                gate.wait()
            if answer != Desktop.ADD:
                # another program's keys changed meanwhile: no yes for us
                desktop.send('ShortcutsChanged', '/session/else',
                             [(name, {'trigger_description': ('s', words)})
                              for name, words in wanted.items()])
                raise Refused(member, answer)
        desktop.stored = {name: desktop.stored.get(name, words) for name, words in wanted.items()}
        shortcuts = [(name, {'trigger_description': ('s', desktop.words.format(words))})
                     for name, words in desktop.stored.items()]
        if desktop.wrong_code is not None:
            desktop.send('ShortcutsChanged', '/session/else', shortcuts)
            desktop.send('ShortcutsChanged', session, shortcuts)
            raise Refused(member, desktop.wrong_code)
        return {'shortcuts': shortcuts}

    def call(self, interface, member, signature, session, *body):
        self.desktop.configured += member == 'ConfigureShortcuts'

    def close_session(self, session):
        pass

    def close(self):
        self.closed = True


class Entry:
    """desktop_entry: after install() the portal knows the program."""

    def __init__(self, desktop, error=None, works=True):
        self.desktop, self.error, self.works, self.installed = desktop, error, works, 0

    def install(self):
        if self.error:
            raise self.error
        new = not self.desktop.known
        self.installed += 1
        self.desktop.known = self.desktop.known or self.works
        return new

    def refresh(self):
        pass


class Case(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.path = os.path.join(folder.name, shortcut.FILE_NAME)
        self.events, self.held = [], []
        patcher = mock.patch.object(shortcut, 'KNOWN_WITHIN_S', 0)
        patcher.start()
        self.addCleanup(patcher.stop)

    def make(self, desktop, name='gnome', chords=('ctrl_right',), kept=None, entry=None, **more):
        if kept is not None:
            with open(self.path, 'w', encoding='utf-8') as file:
                json.dump(kept, file)
        self.entry = entry or Entry(desktop)
        keys = ShortcutKeys(self.path, name, chords, on_press=lambda chord: self.events.append(chord),
                            on_release=lambda: self.events.append('release'),
                            on_held=self.held.append, entry=self.entry,
                            portal_factory=desktop.factory, clock=lambda: desktop.now, **more)
        self.addCleanup(keys.close)
        keys.start()
        self.until(keys, lambda: keys.status.state is not None, 'the desktop has answered')
        return keys

    def until(self, keys, condition, what):
        self.assertTrue(wait_for(condition, pump=sleep_pump), f'{what}: {keys.status}')

    def state(self, keys, state, reason=None):
        self.until(keys, lambda: (keys.status.state, keys.status.reason) == (state, reason),
                   f'{state} ({reason})')

    def bound(self, desktop=None, **more):
        """A desktop that knows the hotkey, and the keys bound to it."""
        desktop = desktop or Desktop(known=True)
        desktop.stored = desktop.stored or {'record-Control_R': 'Control_R'}
        keys = self.make(desktop, kept={'bound': sorted(desktop.stored)}, **more)
        self.state(keys, BOUND)
        return desktop, keys

    def told(self, keys, *events):
        self.until(keys, lambda: self.events == list(events), f'{events}, was {self.events}')

    def kept(self):
        with open(self.path, encoding='utf-8') as file:
            return json.load(file)


class Triggers(unittest.TestCase):
    def test_chords_in_the_words_of_the_specification(self):
        for chord, words in (('ctrl_right', 'Control_R'), ('f9', 'F9'), ('f13', 'XF86Tools'),
                             ('ctrl+shift+space', 'CTRL+SHIFT+space'), ('meta_left+q', 'LOGO+q'),
                             ('ctrl_right+slash', 'CTRL+slash'), ('alt+numpad_1', 'ALT+KP_1'),
                             ('Left', 'Left')):
            with self.subTest(chord=chord):
                self.assertEqual(trigger(chord), words)

    def test_what_the_portal_cannot_be_told(self):
        for chord in ('mouse_back', 'a+b', 'ctrl', 'ctrl_left+shift_left', 'bogus', ''):
            with self.subTest(chord=chord):
                self.assertIsNone(trigger(chord))

    def test_every_key_it_knows_is_a_key_of_ours(self):
        named = set(shortcut._KEYS) | set(shortcut._ALONE)
        self.assertEqual(named - set(KeyCode.__members__), set())


class Plan(unittest.TestCase):
    CHORDS = ['ctrl_right', 'f9', 'mouse_back']

    def test_gnome_gets_every_chord_it_can_be_told(self):
        wanted, other = plan('gnome', self.CHORDS)
        self.assertEqual([w.id for w in wanted], ['record-Control_R', 'record-F9'])
        self.assertEqual(other, ['mouse_back'])

    def test_kde_leaves_modifiers_to_the_listener(self):
        wanted, other = plan('kde', self.CHORDS + ['ctrl_left+shift_left'])
        self.assertEqual([w.id for w in wanted], ['record-F9'])
        self.assertEqual(other, ['mouse_back'], 'modifiers are not "seen only sometimes" there')

    def test_hyprland_has_one_id_that_a_configuration_can_name(self):
        wanted, other = plan('hyprland', self.CHORDS)
        self.assertEqual([(w.id, w.chords) for w in wanted], [('dictate', tuple(self.CHORDS))])
        self.assertEqual(other, [])

    def test_two_chords_with_one_trigger_are_one_shortcut(self):
        wanted, _other = plan('gnome', ['ctrl_left+slash', 'ctrl_right+slash'])
        self.assertEqual([w.chords for w in wanted], [('ctrl_left+slash', 'ctrl_right+slash')])

    def test_the_line_for_the_configuration(self):
        line = shortcut.configuration_line
        self.assertEqual(line('hyprland', 'LOGO+q', None),
                         'hl.bind("SUPER + q", hl.dsp.global("io.github.iblislin.whispernib:dictate"))')
        self.assertEqual(line('sway', 'Control_R', '/a b/W'),
                         "bindsym Control_R exec '/a b/W' --record toggle")
        self.assertEqual(line('', 'Control_R', '/W'), '/W --record toggle')
        self.assertIsNone(line('sway', 'Control_R', None))


class Asking(Case):
    def test_nothing_is_asked_by_itself(self):
        desktop = Desktop(known=True)
        keys = self.make(desktop)
        self.assertEqual(keys.status.state, NOT_ASKED)
        self.assertEqual((desktop.dialogs, self.entry.installed), ([], 0))

    def test_the_button_makes_the_program_known_and_asks(self):
        desktop, names = Desktop(answers=[Desktop.ADD]), []
        keys = self.make(desktop, on_new_name=lambda: names.append(True))
        keys.set_up()
        self.state(keys, BOUND)
        self.assertEqual(desktop.dialogs, [{'record-Control_R': 'Control_R'}])
        self.assertEqual(keys.status.keys, ('Press Control_R',))
        self.until(keys, lambda: names == [True], 'permissions without a name are asked again')
        self.assertEqual(self.kept(), {'bound': ['record-Control_R'], 'seen': []})

    def test_a_known_program_gets_no_new_name(self):
        names = []
        keys = self.make(Desktop(known=True, answers=[Desktop.ADD]),
                         on_new_name=lambda: names.append(True))
        keys.set_up()
        self.state(keys, BOUND)
        keys.close()
        self.assertEqual(names, [])

    def test_after_a_restart_it_is_bound_without_a_question(self):
        desktop, _keys = self.bound()
        self.assertEqual((desktop.dialogs, self.entry.installed), ([], 0))

    def test_no_is_kept_whatever_code_the_desktop_gives_it(self):
        for code in (1, 2):             # KDE, GNOME
            with self.subTest(code=code):
                keys = self.make(Desktop(known=True, answers=[code]), kept={})
                keys.set_up()
                self.state(keys, REFUSED)
                self.assertEqual(self.kept(), {'refused': True})

    def test_a_kept_no_is_shown_and_the_button_asks_again(self):
        desktop = Desktop(known=True, answers=[Desktop.ADD])
        keys = self.make(desktop, kept={'refused': True})
        self.assertEqual((keys.status.state, desktop.dialogs), (REFUSED, []))
        keys.set_up()
        self.state(keys, BOUND)

    def test_while_the_dialog_is_open(self):
        gate = threading.Event()
        self.addCleanup(gate.set)
        keys = self.make(Desktop(known=True, answers=[(gate, Desktop.ADD)]))
        keys.set_up()
        self.state(keys, ASKING)
        gate.set()
        self.state(keys, BOUND)

    def test_a_desktop_that_forgot_says_that_it_asks(self):
        gate = threading.Event()
        self.addCleanup(gate.set)
        desktop = Desktop(known=True, answers=[(gate, 2)])
        desktop.stored = {}
        keys = self.make(desktop, kept={'bound': ['record-Control_R']})
        self.state(keys, ASKING)
        gate.set()
        self.state(keys, REFUSED)

    def test_a_program_the_desktop_still_does_not_know(self):
        desktop = Desktop()
        keys = self.make(desktop, entry=Entry(desktop, works=False))
        keys.set_up()
        self.state(keys, NOT_ASKED, UNKNOWN_PROGRAM)

    def test_a_file_that_cannot_be_written(self):
        desktop = Desktop()
        keys = self.make(desktop, entry=Entry(desktop, error=PermissionError('read-only')))
        keys.set_up()
        self.state(keys, NOT_ASKED, NO_ENTRY)

    def test_the_desktops_own_page_for_the_key(self):
        desktop, keys = self.bound()
        self.assertTrue(keys.status.configure)
        keys.configure()
        self.until(keys, lambda: desktop.configured == 1, 'ConfigureShortcuts')

    def test_version_1_has_no_such_page(self):
        desktop, keys = self.bound(Desktop(version=1, known=True))
        self.assertFalse(keys.status.configure)
        keys.configure()
        keys.close()
        self.assertEqual(desktop.configured, 0)


class Gnome48(Case):
    """xdg-desktop-portal-gnome 48.0 binds the keys and answers with a random code (Debian 13)."""

    def test_the_signal_says_that_it_worked(self):
        for code in (1, 2, 21845):
            with self.subTest(code=code):
                desktop = Desktop(version=1, known=True, answers=[Desktop.ADD])
                desktop.wrong_code = code
                keys = self.make(desktop, kept={})
                keys.set_up()
                self.state(keys, BOUND)
                self.assertEqual(keys.status.keys, ('Press Control_R',))
                self.events.clear()
                desktop.press()
                self.told(keys, 'ctrl_right')
                keys.close()

    def test_at_the_next_start_too(self):
        desktop = Desktop(version=1, known=True)
        desktop.wrong_code = 2
        desktop, keys = self.bound(desktop)
        self.assertEqual(desktop.dialogs, [])

    def test_a_no_stays_a_no(self):
        desktop = Desktop(version=1, known=True, answers=[2])
        desktop.wrong_code = 2
        keys = self.make(desktop)
        keys.set_up()
        self.state(keys, REFUSED)

    def test_a_signal_without_a_key_is_no_yes(self):
        desktop = Desktop(version=1, known=True, answers=[Desktop.ADD], words='')
        desktop.wrong_code = 2
        keys = self.make(desktop)
        keys.set_up()
        self.state(keys, REFUSED)

    def test_other_desktops_mean_the_code_they_give(self):
        desktop = Desktop(known=True, answers=[Desktop.ADD])
        desktop.wrong_code = 1
        keys = self.make(desktop, name='kde', chords=('f9',))
        keys.set_up()
        self.state(keys, REFUSED)


class KeysOfTheDesktop(Case):
    """F13 is "Tools", which opens the settings of GNOME and KDE: accepted, and never delivered."""

    def test_it_is_said_before_and_after_the_set_up(self):
        for name in ('gnome', 'kde'):
            with self.subTest(desktop=name):
                keys = self.make(Desktop(known=True, answers=[Desktop.ADD]), name=name,
                                 chords=('f13',), kept={})
                self.assertEqual(keys.status.state, NOT_ASKED)
                self.assertEqual(keys.status.taken, (('f13', shortcut.SETTINGS),))
                self.assertTrue(keys.status.only_taken)
                keys.set_up()
                self.state(keys, TAKEN)
                keys.close()

    def test_a_press_that_arrives_proves_that_the_user_gave_it_free(self):
        desktop = Desktop(known=True, answers=[Desktop.ADD])
        keys = self.make(desktop, chords=('f13',))
        keys.set_up()
        self.state(keys, TAKEN)
        desktop.press('record-XF86Tools')
        self.state(keys, BOUND)
        self.assertEqual((self.events, keys.status.taken), (['f13'], ()))
        keys.close()
        keys = self.make(desktop, chords=('f13',))      # and it is remembered
        self.state(keys, BOUND)

    def test_beside_another_key_the_other_one_is_ready(self):
        keys = self.make(Desktop(known=True, answers=[Desktop.ADD]), chords=('f13', 'ctrl_right'))
        keys.set_up()
        self.state(keys, BOUND)
        self.assertEqual(keys.status.taken, (('f13', shortcut.SETTINGS),))
        self.assertFalse(keys.status.only_taken)
        self.assertTrue(keys.status.no_release)

    def test_hyprland_and_the_keys_beside_it_are_free(self):
        self.assertEqual(self.make(Desktop(known=True), name='hyprland',
                                   chords=('f13',)).status.taken, ())
        for chord in ('f14', 'f15', 'f16', 'f17', 'f18', 'ctrl_right'):
            for name in ('gnome', 'kde'):
                self.assertNotIn(trigger(chord), shortcut.USED[name])

    def test_every_key_in_the_list_can_be_a_chord_of_ours(self):
        ours = {trigger(chord) for chord in ('f13', 'print_screen', 'alt+print_screen',
                                             'shift+print_screen', 'meta+print_screen',
                                             'shift+meta+print_screen', 'ctrl+meta+print_screen',
                                             'meta+i')}
        for name, used in shortcut.USED.items():
            self.assertEqual(set(used) - ours, set(), name)


class WhereItIsNotOffered(Case):
    def test_no_interface(self):
        self.assertEqual(self.make(Desktop(version=None)).status.state, UNSUPPORTED)

    def test_no_session_bus(self):
        desktop = Desktop()
        desktop.reachable = False
        self.assertEqual(self.make(desktop).status.state, UNSUPPORTED)

    def test_announced_but_refused_as_on_sway(self):
        desktop = Desktop(known=True)
        desktop.create_code = 2
        self.assertEqual(self.make(desktop, name='sway').status.state, UNSUPPORTED)

    def test_announced_but_refused_is_found_out_by_the_button_at_the_latest(self):
        desktop = Desktop()
        desktop.create_code = 2
        keys = self.make(desktop, name='sway')
        self.assertEqual(keys.status.state, NOT_ASKED)
        keys.set_up()
        self.state(keys, UNSUPPORTED)

    def test_nothing_to_set_up_with_the_default_key_on_kde(self):
        desktop = Desktop(known=True)
        keys = self.make(desktop, name='kde')
        self.assertEqual(keys.status.state, LISTENER)
        self.assertEqual(self.held, [], 'the listener keeps the key')

    def test_nothing_to_set_up_where_the_listener_reads_the_keyboard(self):
        desktop = Desktop(known=True)
        self.assertEqual(self.make(desktop, direct=lambda: True).status.state, LISTENER)
        self.assertEqual(desktop.portals, [])

    def test_a_key_the_portal_cannot_be_told(self):
        keys = self.make(Desktop(known=True), chords=('mouse_back',))
        self.assertEqual((keys.status.state, keys.status.reason), (NOT_ASKED, NOT_POSSIBLE))


class Presses(Case):
    def test_the_listener_leaves_the_chord_alone_while_it_is_bound(self):
        desktop, keys = self.bound(chords=('ctrl_right', 'mouse_back'))
        self.assertEqual(self.held, [{'ctrl_right'}])
        self.assertEqual(keys.status.other, ('mouse_back',))

    def test_a_press_and_a_release(self):
        desktop, keys = self.bound()
        desktop.press()
        desktop.release()
        self.told(keys, 'ctrl_right', 'release')

    def test_a_key_held_down_is_one_press(self):
        desktop, keys = self.bound()
        for pause in (0, 0.5, 0.03, 0.03, 0.69):
            desktop.wait(pause)
            desktop.press()
        desktop.release()
        self.told(keys, 'ctrl_right', 'release')

    def test_gnome_never_reports_the_release_and_the_next_press_counts(self):
        desktop, keys = self.bound()
        self.assertTrue(keys.status.no_release)
        desktop.press()
        self.told(keys, 'ctrl_right')
        desktop.wait(0.8)
        desktop.press()
        self.told(keys, 'ctrl_right', 'ctrl_right')

    def test_two_quick_presses_with_releases_are_two(self):
        desktop, keys = self.bound()
        for _ in range(2):
            desktop.press()
            desktop.release()
        self.told(keys, *['ctrl_right', 'release'] * 2)
        self.until(keys, lambda: not keys.status.no_release, 'this desktop does report releases')

    def test_a_longer_keyboard_delay_with_a_key_that_reports_its_release(self):
        desktop = Desktop(known=True)
        desktop.stored = {'record-F9': 'F9'}
        desktop, keys = self.bound(desktop, chords=('f9',))
        self.assertFalse(keys.status.no_release)
        for pause in (0, 1.5):
            desktop.wait(pause)
            desktop.press('record-F9')
        desktop.release('record-F9')
        self.told(keys, 'f9', 'release')

    def test_other_sessions_and_ids_are_not_ours(self):
        desktop, keys = self.bound()
        desktop.send('Activated', '/session/else', 'record-Control_R', 1, {})
        desktop.send('Activated', desktop.open[-1].session, 'another', 1, {})
        desktop.wait(5)                 # or our own press would pass for a repeat of theirs
        desktop.press()
        self.told(keys, 'ctrl_right')

    def test_a_key_changed_in_the_desktops_settings_is_shown(self):
        desktop, keys = self.bound()
        desktop.send('ShortcutsChanged', desktop.open[-1].session,
                     [('record-Control_R', {'trigger_description': ('s', 'Press F8')})])
        self.until(keys, lambda: keys.status.keys == ('Press F8',), 'the new key')

    def test_a_key_taken_away_there_goes_back_to_the_listener(self):
        desktop, keys = self.bound()
        desktop.send('ShortcutsChanged', desktop.open[-1].session,
                     [('record-Control_R', {'trigger_description': ('s', '')})])
        self.state(keys, NO_KEY)
        self.assertEqual(self.held[-1], frozenset())

    def test_hyprland_names_no_key_so_the_first_press_proves_it(self):
        desktop = Desktop(known=True, words='', answers=[Desktop.ADD])
        keys = self.make(desktop, name='hyprland')
        keys.set_up()
        self.state(keys, NO_KEY)
        self.assertEqual(self.held, [], 'the listener still answers in front of X11 programs')
        desktop.press('dictate')
        self.state(keys, BOUND)
        self.assertEqual(self.held, [{'ctrl_right'}])
        self.assertFalse(keys.status.no_release)
        self.assertEqual(self.kept()['seen'], ['dictate'])


class Changes(Case):
    def test_another_key_in_our_settings_needs_the_button(self):
        desktop, keys = self.bound()
        keys.chords_changed(['f9'])
        self.state(keys, NOT_ASKED, KEY_CHANGED)
        self.assertEqual((desktop.dialogs, desktop.open, self.held[-1]), ([], [], frozenset()))
        desktop.answers = [Desktop.ADD]
        keys.set_up()
        self.state(keys, BOUND)
        self.assertEqual(desktop.dialogs, [{'record-F9': 'F9'}])

    def test_back_to_the_key_the_desktop_knows_needs_nothing(self):
        desktop, keys = self.bound()
        keys.chords_changed(['f9'])
        keys.chords_changed(['ctrl_right'])
        self.until(keys, lambda: len(desktop.open) == 1 and keys.status.state == BOUND, 'bound')
        self.assertEqual(desktop.dialogs, [])

    def test_a_portal_that_dies_is_bound_again_later(self):
        desktop, keys = self.bound()
        with mock.patch.object(shortcut, 'RETRY_S', 0):
            keys._retry_s = 0.01
            desktop.press()
            desktop.send('NameOwnerChanged', 'org.freedesktop.portal.Desktop', ':1.5', '')
            self.until(keys, lambda: len(desktop.portals) >= 3 and keys.status.state == BOUND,
                       'bound again')
        self.assertEqual(self.events, ['ctrl_right', 'release'], 'a held key is let go')
        self.assertIn(frozenset(), self.held, 'the listener takes over meanwhile')
        self.assertEqual(desktop.dialogs, [])

    def test_a_service_that_only_starts_is_no_loss(self):
        desktop, keys = self.bound()
        desktop.send('NameOwnerChanged', 'org.freedesktop.portal.Desktop', '', ':1.5')
        desktop.press()
        self.told(keys, 'ctrl_right')
        self.assertEqual(keys.status.state, BOUND)

    def test_a_lost_bus_is_said(self):
        desktop, keys = self.bound()
        keys._retry_s = 60
        desktop.reachable = False
        desktop.open[-1].signals.put((desktop.now, ConnectionError('gone')))
        desktop.portals[-1].poke()
        self.state(keys, NOT_ASKED, LOST)
        self.assertEqual(self.held[-1], frozenset())

    def test_the_end_gives_the_session_back(self):
        desktop, keys = self.bound()
        keys.close()
        self.assertEqual(desktop.open, [])


class Listener(unittest.TestCase):
    def test_a_chord_left_to_the_desktop_fires_once_only(self):
        with mock.patch.object(ConfigManager, 'get_config_value',
                               side_effect=lambda *keys: ['ctrl_right', 'f9']
                               if keys[-1] == 'activation_key' else 'pynput'), \
                mock.patch.object(key_listener.PynputBackend, 'start'):
            listener, fired = key_listener.KeyListener(), []
            listener.add_callback('on_activate', lambda: fired.append(True))

            def tap(key):
                for event in (InputEvent.KEY_PRESS, InputEvent.KEY_RELEASE):
                    listener.on_input_event((key, event))
            tap(KeyCode.CTRL_RIGHT)
            self.assertEqual(len(fired), 1)
            listener.leave_to_desktop(['ctrl_right'])
            tap(KeyCode.CTRL_RIGHT)
            self.assertEqual(len(fired), 1, 'the portal reports this one')
            tap(KeyCode.F9)
            self.assertEqual(len(fired), 2)
            listener.leave_to_desktop([])
            tap(KeyCode.CTRL_RIGHT)
            self.assertEqual(len(fired), 3)


class Program(unittest.TestCase):
    """main.py: what a press does, and where the portal is used at all."""

    def host(self, mode='press_to_toggle', running=False):
        host = SimpleNamespace(key_listener=mock.Mock(capture_hook=None),
                               result_thread=mock.Mock(), on_activation=mock.Mock())
        host.result_thread.isRunning.return_value = running
        patcher = mock.patch.object(main, '_recording_mode', lambda: mode)
        patcher.start()
        self.addCleanup(patcher.stop)
        return host

    def test_a_press_is_the_listeners_press(self):
        host = self.host(running=True)
        main.WhisperWriterApp.on_shortcut_pressed(host, 'ctrl_right')
        host.on_activation.assert_called_once_with()

    def test_in_hold_a_press_during_a_recording_ends_it(self):
        host = self.host('hold_to_record', running=True)
        main.WhisperWriterApp.on_shortcut_pressed(host, 'ctrl_right')
        host.result_thread.stop_recording.assert_called_once_with()
        host.on_activation.assert_not_called()

    def test_in_hold_a_press_starts_one_when_none_runs(self):
        host = self.host('hold_to_record')
        main.WhisperWriterApp.on_shortcut_pressed(host, 'ctrl_right')
        host.on_activation.assert_called_once_with()

    def test_while_the_settings_window_records_a_key_it_gets_the_key(self):
        host, seen = self.host(), []
        host.key_listener.capture_hook = lambda key, event: seen.append((key, event))
        main.WhisperWriterApp.on_shortcut_pressed(host, 'ctrl_right')
        self.assertEqual(seen, [(KeyCode.CTRL_RIGHT, InputEvent.KEY_PRESS),
                                (KeyCode.CTRL_RIGHT, InputEvent.KEY_RELEASE)])
        host.on_activation.assert_not_called()

    def start(self, platform, environ, guest=False):
        host = SimpleNamespace(key_listener=mock.Mock(), guest=guest, on_deactivation=None,
                               on_shortcut_pressed=None)
        with mock.patch.object(main.sys, 'platform', platform), \
                mock.patch.dict(os.environ, environ), \
                mock.patch.object(main, '_activation_chords', lambda: ['ctrl_right']), \
                mock.patch.object(shortcut, 'start') as started:
            main.WhisperWriterApp.start_shortcut_keys(host)
        return host, started

    def test_only_in_a_wayland_session_on_linux(self):
        wayland = {'XDG_SESSION_TYPE': 'wayland'}
        _host, started = self.start('linux', wayland)
        self.assertEqual(started.call_count, 1)
        for platform, environ, guest in (('linux', {'XDG_SESSION_TYPE': 'x11'}, False),
                                         ('win32', wayland, False), ('linux', wayland, True)):
            with self.subTest(platform=platform, environ=environ, guest=guest):
                host, started = self.start(platform, environ, guest)
                self.assertEqual(started.call_count, 0)
                self.assertIsNone(host.shortcut_keys)
                self.assertEqual(host.key_listener.mock_calls, [], 'the listener is not touched')

    def test_the_program_loads_nothing_of_it_at_import(self):
        # what an X11 session and Windows run: importing main must not bring the portal in
        code = ('import sys, whisperwriter.main; print([m for m in sys.modules if m in '
                "('jeepney', 'whisperwriter.wayland.shortcut', 'whisperwriter.desktop_entry')])")
        out = subprocess.run([sys.executable, '-c', code], capture_output=True, text=True,
                             env=dict(os.environ, PYTHONPATH=os.path.join(REPO, 'src')), timeout=120)
        self.assertEqual(out.stdout.strip().splitlines()[-1:], ['[]'], out.stderr[-500:])


if __name__ == '__main__':
    unittest.main()
