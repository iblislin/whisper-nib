# Copyright 2026 Iblis Lin <iblis@apache.org>
# SPDX-License-Identifier: Apache-2.0
"""
The recording hotkey through the GlobalShortcuts portal (#49 step 8, docs/wayland-design.md
section 5): the desktop watches the key and tells us, whichever window is in front.

Which chord goes which way is plan(). A chord the portal holds is taken from the key listener
(`Status.held`), so one press never counts twice; every other chord stays with the listener.

- The desktop asks the user once, for shortcut ids it has not seen, and remembers the answer with the
  key the USER chose there; the key we propose counts only for a new id. So each chord has an id of
  its own: another key in our settings is a new question, and only the "Set up" button asks it.
- The portal needs a program it knows: desktop_entry.py writes the file, on "Set up" only.
- GNOME (measured on 50.1 and 51.2) reports the press of a modifier alone and never its release.
  `Status.no_release` says so to the settings page; main.py then lets the next press end a "hold".
- A key that is held down repeats `Activated`; _activated() keeps the first.
- A key that the desktop uses itself is accepted like any other and never arrives. The portal has no
  way to say so, hence the list TAKEN; a press that does arrive (the user gave the key free) ends it.

One thread owns the connection and does everything here; other threads leave commands for it. Which
ids the desktop knows is kept in one file of the data folder.
"""
import json
import os
import queue
import re
import select
import socket
import threading
import time
from collections import namedtuple

from whisperwriter.wayland import portal as portal_module
from whisperwriter.wayland.portal import APP_ID, PortalError, Refused

INTERFACE = 'GlobalShortcuts'
FILE_NAME = 'wayland-shortcut.json'

# The states. None: the desktop has not answered yet.
UNSUPPORTED = 'unsupported'     # no such portal here: a command bound in the desktop's settings
LISTENER = 'listener'           # nothing to set up: the key listener sees the key everywhere
NOT_ASKED, ASKING, REFUSED = 'not_asked', 'asking', 'refused'
BOUND = 'bound'                 # the desktop has the shortcut, and a key for it
NO_KEY = 'no_key'               # the desktop has the shortcut and names no key for it
TAKEN = 'taken'                 # bound, but every key of it is one the desktop uses itself

# Why, where the state alone does not say it
KEY_CHANGED = 'key_changed'     # another key in our settings than the one the desktop knows
UNKNOWN_PROGRAM = 'unknown_program'     # the desktop does not know which program we are
NO_ENTRY = 'no_entry'           # the .desktop file could not be written
NOT_POSSIBLE = 'not_possible'   # no chord the portal could be told
LOST = 'lost'                   # the portal went away; it is tried again

# state, reason; keys: the desktop's own words for the bound keys; held: the chords (as in the
# setting) the listener must leave alone; no_release: see the module text; configure: the desktop
# can open its page for the key; other: chords that only the listener can see; taken: ((chord, use),
# ...) of the keys the desktop uses itself; only_taken: there is no other chord.
Status = namedtuple('Status', 'state reason keys held no_release configure other taken only_taken',
                    defaults=(None, None, (), frozenset(), False, False, (), (), False))

# An `Activated` that follows another this soon (s), with no release between, is the key repeating:
# desktops start that after 0.5 s by default. A key that is no modifier does report its release, so
# there the time may be longer, for a user who set a longer delay.
REPEAT_S, REPEAT_WITH_RELEASE_S = 0.7, 2.0
# A bind that asks nothing answers in about 10 ms; later than this (s) a dialog is open.
ASKING_AFTER_S = 1.5
# The portal learns of a new .desktop file about a second after it was written.
KNOWN_WITHIN_S = 5.0
# How long after a wrong "no" of GNOME 48 the signal that says the opposite may take (s).
CHANGED_WITHIN_S = 0.5
RETRY_S, RETRY_MOST_S = 2.0, 60.0

_MODIFIERS = {'CTRL': 'CTRL', 'SHIFT': 'SHIFT', 'ALT': 'ALT', 'META': 'LOGO'}
_ALONE = {'CTRL_LEFT': 'Control_L', 'CTRL_RIGHT': 'Control_R', 'SHIFT_LEFT': 'Shift_L',
          'SHIFT_RIGHT': 'Shift_R', 'ALT_LEFT': 'Alt_L', 'ALT_RIGHT': 'Alt_R',
          'META_LEFT': 'Super_L', 'META_RIGHT': 'Super_R'}
# KeyCode name -> xkb key symbol, which the shortcuts specification uses. F13 to F18 are what
# xkeyboard-config makes of those keys. A key that is not here cannot be given to the portal.
_KEYS = {
    'SPACE': 'space', 'ENTER': 'Return', 'TAB': 'Tab', 'BACKSPACE': 'BackSpace', 'ESC': 'Escape',
    'INSERT': 'Insert', 'DELETE': 'Delete', 'HOME': 'Home', 'END': 'End', 'PAGE_UP': 'Page_Up',
    'PAGE_DOWN': 'Page_Down', 'CAPS_LOCK': 'Caps_Lock', 'NUM_LOCK': 'Num_Lock',
    'SCROLL_LOCK': 'Scroll_Lock', 'PAUSE': 'Pause', 'PRINT_SCREEN': 'Print',
    'UP': 'Up', 'DOWN': 'Down', 'LEFT': 'Left', 'RIGHT': 'Right',
    'MINUS': 'minus', 'EQUALS': 'equal', 'LEFT_BRACKET': 'bracketleft',
    'RIGHT_BRACKET': 'bracketright', 'SEMICOLON': 'semicolon', 'QUOTE': 'apostrophe',
    'BACKQUOTE': 'grave', 'BACKSLASH': 'backslash', 'COMMA': 'comma', 'PERIOD': 'period',
    'SLASH': 'slash',
    'NUMPAD_ADD': 'KP_Add', 'NUMPAD_SUBTRACT': 'KP_Subtract', 'NUMPAD_MULTIPLY': 'KP_Multiply',
    'NUMPAD_DIVIDE': 'KP_Divide', 'NUMPAD_DECIMAL': 'KP_Decimal', 'NUMPAD_ENTER': 'KP_Enter',
    'F13': 'XF86Tools', 'F14': 'XF86Launch5', 'F15': 'XF86Launch6', 'F16': 'XF86Launch7',
    'F17': 'XF86Launch8', 'F18': 'XF86Launch9', 'F19': 'F19',
    **{f'F{n}': f'F{n}' for n in range(1, 13)},
    **{f'NUMPAD_{n}': f'KP_{n}' for n in range(10)},
    **{chr(c): chr(c).lower() for c in range(ord('A'), ord('Z') + 1)},
    **{word: digit for digit, word in zip(
        '1234567890', 'ONE TWO THREE FOUR FIVE SIX SEVEN EIGHT NINE ZERO'.split())},
}


# What the desktop does with a key of its own (the settings page has the words)
SETTINGS, SCREENSHOT = 'settings', 'screenshot'
# The keys the desktops use by default, as trigger() writes them; read in their sources on 2026-12-23,
# and XF86Tools (F13) seen on GNOME 51.2 and KDE 6.8.4. Only keys somebody may choose for dictating:
# the window managers' own chords are many, and well known to their users.
#   GNOME  gnome-settings-daemon, data/org.gnome.settings-daemon.plugins.media-keys.gschema.xml.in
#          (control-center-static); gnome-shell, data/org.gnome.shell.gschema.xml.in (show-screenshot-ui,
#          screenshot-window, screenshot)
#   KDE    X-KDE-Shortcuts of systemsettings, app/systemsettings.desktop, and of spectacle,
#          desktop/org.kde.spectacle.desktop.cmake
USED = {
    'gnome': {'XF86Tools': SETTINGS,
              'Print': SCREENSHOT, 'ALT+Print': SCREENSHOT, 'SHIFT+Print': SCREENSHOT},
    'kde': {'XF86Tools': SETTINGS, 'LOGO+i': SETTINGS,
            'Print': SCREENSHOT, 'SHIFT+Print': SCREENSHOT, 'LOGO+Print': SCREENSHOT,
            'SHIFT+LOGO+Print': SCREENSHOT, 'CTRL+LOGO+Print': SCREENSHOT},
}


def trigger(chord):
    """A chord of the settings ('ctrl_right+slash') in the words of the shortcuts specification
    ('CTRL+slash'), or None when it has none: a mouse button, two keys at once, several modifiers
    alone, a side-less modifier alone. In a chord the side of a modifier is lost."""
    names = [name.strip().upper() for name in chord.split('+')]
    if len(names) == 1 and names[0] in _ALONE:
        return _ALONE[names[0]]
    modifiers, keys = [], []
    for name in names:
        modifier = _MODIFIERS.get(re.sub('_(LEFT|RIGHT)$', '', name))
        (modifiers if modifier else keys).append(modifier or name)
    if len(keys) != 1 or keys[0] not in _KEYS:
        return None
    order = list(_MODIFIERS.values())
    return '+'.join(sorted(set(modifiers), key=order.index) + [_KEYS[keys[0]]])


def modifier_alone(chord):
    return chord.strip().upper() in _ALONE


def only_modifiers(chord):
    return all(re.sub('_(LEFT|RIGHT)$', '', name.strip().upper()) in _MODIFIERS
               for name in chord.split('+'))


def desktop_of(environ):
    """'gnome', 'kde', 'hyprland', 'sway' or ''."""
    names = (environ.get('XDG_CURRENT_DESKTOP') or '').lower().split(':')
    return next((name for name in ('gnome', 'kde', 'hyprland', 'sway') if name in names), '')


Wanted = namedtuple('Wanted', 'id chords trigger')


def plan(desktop, chords):
    """([Wanted], [chords that stay with the listener although it sees them only sometimes]).

    KDE: chords of modifiers alone stay with the listener, which sees them everywhere (KWin hands
    modifiers to XWayland), while the portal would turn the right Ctrl into any Ctrl. Hyprland: one
    id for all, since the user writes it into the configuration beside the key."""
    chords = list(chords)
    if desktop == 'hyprland':
        first = next((t for t in map(trigger, chords) if t), None)
        return ([Wanted('dictate', tuple(chords), first)] if chords else []), []
    if desktop == 'kde':
        chords = [chord for chord in chords if not only_modifiers(chord)]
    wanted, other = {}, []
    for chord in chords:
        words = trigger(chord)
        if words is None:
            other.append(chord)
        elif words in wanted:           # they differ in the side of a modifier only
            same = wanted[words]
            wanted[words] = same._replace(chords=same.chords + (chord,))
        else:
            wanted[words] = Wanted(id_of(words), (chord,), words)
    return list(wanted.values()), other


def id_of(words):
    return 'record-' + re.sub('[^A-Za-z0-9_]', '-', words)


def configuration_line(desktop, words, program):
    """The line a user puts into the configuration of sway or Hyprland, or the command to bind in
    the settings of any other desktop. None without a program file (sway, others)."""
    parts = words.split('+') if words else []
    if desktop == 'hyprland':
        key = ' + '.join('SUPER' if part == 'LOGO' else part for part in parts) or 'F9'
        return f'hl.bind("{key}", hl.dsp.global("{APP_ID}:dictate"))'
    if program is None:
        return None
    import shlex
    command = f'{shlex.quote(program)} --record toggle'
    if desktop == 'sway':
        names = {'CTRL': 'Ctrl', 'SHIFT': 'Shift', 'ALT': 'Mod1', 'LOGO': 'Mod4'}
        return f'bindsym {"+".join(names.get(part, part) for part in parts) or "F9"} exec {command}'
    return command


_shared = None


def shared():
    """The program's one ShortcutKeys, or None (no Wayland session, or before start())."""
    return _shared


def start(environ=None, **arguments):
    """Make the shared ShortcutKeys and let it ask the desktop, on its own thread."""
    global _shared
    from whisperwriter import app_paths
    environ = os.environ if environ is None else environ
    _shared = ShortcutKeys(os.path.join(app_paths.user_data_dir(environ), FILE_NAME),
                           desktop_of(environ), **arguments)
    return _shared.start()


class ShortcutKeys:
    def __init__(self, path, desktop, chords, on_press, on_release, on_held=None, direct=None,
                 description='Start or stop dictation', entry=None, on_new_name=None,
                 portal_factory=None, clock=time.monotonic):
        """chords: the setting, a list. on_press(chord) / on_release() run on this object's thread
        and must return at once. on_held(chords): the listener must leave these alone from now on. direct():
        whether the listener reads the keyboard itself (evdev), so that no portal is needed.
        entry: desktop_entry's install and refresh. on_new_name: the desktop knows the program
        by a name it did not have before, so permissions given without one are gone."""
        if entry is None:
            from whisperwriter import desktop_entry as entry
        self.path, self.desktop = path, desktop
        self.on_press, self.on_release = on_press, on_release
        self.on_held, self.on_new_name = on_held, on_new_name
        self.direct = direct or (lambda: False)
        self.description, self.entry = description, entry
        self._factory = portal_factory or (lambda: portal_module.Portal(listen=(INTERFACE,)))
        self._clock = clock
        self._chords = tuple(chords)
        self._offered = 0               # the portal's version, 0: none
        self._portal = self._session = None
        self._wanted = {}               # id -> Wanted, of the open session
        self._keys = {}                 # id -> the desktop's words, of the open session
        self._down, self._last = set(), {}
        self._released = False          # a release was reported in this run
        self._retry_at, self._retry_s = None, RETRY_S
        self.status = Status()
        self.listeners = []             # called with a Status, on any thread
        self._commands = queue.SimpleQueue()
        self._wake, self._waker = socket.socketpair()
        self._thread = threading.Thread(target=self._run, daemon=True, name='global-shortcuts')
        self._ended = threading.Event()

    # -- from any thread -------------------------------------------------------------------------

    def start(self):
        self._thread.start()
        self._tell(self._detect)
        return self

    def set_up(self):
        """The user pressed "Set up" or "Ask again"."""
        if self.status.state in (NOT_ASKED, REFUSED):
            self._tell(self._open, True)

    def configure(self):
        """The user wants another key: the desktop opens its own page for it."""
        self._tell(self._configure)

    def first_trigger(self):
        """The first chord that has one, in the portal's words; None when none has."""
        return next(filter(None, map(trigger, self._chords)), None)

    def chords_changed(self, chords):
        self._tell(self._take_chords, tuple(chords))

    def close(self, timeout=1.0):
        """The program ends: give the keys back. Not waited for while a dialog is open (the
        desktop closes it, and the session, when the connection ends with the process)."""
        self._tell(None)
        if self._thread.is_alive() and self.status.state != ASKING:
            self._ended.wait(timeout)

    def _tell(self, what, *arguments):
        self._commands.put((what, arguments))
        try:
            self._waker.send(b'.')
        except OSError:
            pass

    # -- the thread ------------------------------------------------------------------------------

    def _run(self):
        try:
            while True:
                what, arguments = self._next_command()
                if what is None:
                    break
                try:
                    what(*arguments)
                except Exception as error:
                    print(f'Global shortcuts: {error!r}')
                    self._lost()
        finally:
            self._drop()
            self._wake.close()
            self._waker.close()
            self._ended.set()

    def _next_command(self):
        """Serve the open session until another thread wants something."""
        while True:
            if self._portal is not None:
                try:
                    signal = self._portal.next_signal(self._wake)
                    if signal is not None:
                        self._signal(*signal)
                        continue
                except Exception as error:
                    print(f'Global shortcuts: {error!r}')
                    self._lost()
                    continue
            else:
                left = None if self._retry_at is None else max(0, self._retry_at - self._clock())
                if not select.select([self._wake], [], [], left)[0]:
                    self._retry_at = None
                    return self._settle, ()     # binds only what the desktop knows already
            self._wake.recv(1)
            return self._commands.get()

    def _set(self, state, reason=None, **more):
        held = frozenset(chord for name in self._keys if self._is_ours(name)
                         for chord in self._wanted[name].chords)
        other, taken = (), ()
        if state != LISTENER:
            other, taken = tuple(plan(self.desktop, self._chords)[1]), self._taken()
        status = Status(state, reason, tuple(filter(None, self._keys.values())), held,
                        configure=self._offered >= 2, other=other, taken=taken,
                        only_taken=0 < len(taken) == len(self._chords), **more)
        if status == self.status:
            return
        if held != self.status.held and self.on_held is not None:
            self.on_held(held)
        self.status = status
        for listener in list(self.listeners):
            try:
                listener(status)
            except Exception:
                pass

    def _is_ours(self, name):
        """Whether the portal, not the listener, answers for this shortcut: the desktop has a key
        for it. Hyprland never says so; there the first press proves it, and is remembered."""
        return bool(self._keys.get(name)) or (self.desktop == 'hyprland' and name in self._seen())

    def _seen(self):
        """The ids of which a press has arrived, in this run or an earlier one."""
        seen = self._read().get('seen')
        return seen if isinstance(seen, list) else []

    def _taken(self):
        """((chord, use), ...): the chords the desktop uses itself, unless a press has arrived."""
        used, seen = USED.get(self.desktop, {}), self._seen()
        words = [(chord, trigger(chord)) for chord in self._chords]
        return tuple((chord, used[word]) for chord, word in words
                     if word in used and id_of(word) not in seen)

    def _show_bound(self):
        ours = [name for name in self._keys if self._is_ours(name)]
        chords = [chord for name in ours for chord in self._wanted[name].chords]
        if not ours:
            self._set(NO_KEY)
        elif {chord for chord, _use in self._taken()} >= set(chords):
            self._set(TAKEN)
        else:
            self._set(BOUND, no_release=(any(map(modifier_alone, chords)) and not self._released
                                         and self.desktop != 'hyprland'))

    # -- the file --------------------------------------------------------------------------------

    def _read(self):
        try:
            with open(self.path, encoding='utf-8') as file:
                data = json.load(file)
            return data if isinstance(data, dict) else {}
        except (OSError, ValueError):
            return {}

    def _write(self, **data):
        from whisperwriter.credentials import write_private_json
        try:
            write_private_json(self.path, data)
        except OSError as error:            # asked again after a restart, nothing worse
            print(f'Global shortcuts: {error!r}')

    # -- sessions --------------------------------------------------------------------------------

    def _detect(self):
        if self.direct():
            self._set(LISTENER)
            return
        try:
            self.entry.refresh()
        except (OSError, ValueError) as error:
            print(f'Desktop entry: {error!r}')
        try:
            portal = self._factory()
        except Exception:
            self._set(UNSUPPORTED)
            return
        try:
            self._offered = portal.properties(INTERFACE).get('version', 0)
            if self._offered and portal.registered:
                # sway with Hyprland's portal installed announces the interface and refuses here
                portal.close_session(portal.create_session(INTERFACE))
        except PortalError:
            self._offered = 0
        finally:
            portal.close()
        self._settle()

    def _settle(self):
        """What the chords and the file say, without a question to the user."""
        wanted, other = plan(self.desktop, self._chords)
        kept = self._read()
        names = {want.id for want in wanted}
        if not wanted and not other:
            self._drop()
            self._set(LISTENER)
        elif not self._offered:
            self._set(UNSUPPORTED)
        elif not wanted:
            self._drop()
            self._set(NOT_ASKED, NOT_POSSIBLE)
        elif names <= set(kept.get('bound', ())):
            if names != set(self._keys):
                self._open(False)
        else:
            self._drop()
            self._set(REFUSED if kept.get('refused') else NOT_ASKED,
                      KEY_CHANGED if kept.get('bound') else None)

    def _take_chords(self, chords):
        if chords == self._chords:
            return
        self._chords = chords
        if self.status.state is not None and not self.direct():
            if self._read().get('refused'):
                self._write()               # the no was for the other key
            self._settle()

    def _open(self, asked):
        """Bind the shortcuts in a new session (a session can do it once). asked: the user pressed
        the button, so the program may introduce itself to the desktop and a dialog may open."""
        self._drop()
        self._retry_at = None
        named = False
        if asked:
            try:
                named = self.entry.install()
            except (OSError, ValueError) as error:
                print(f'Desktop entry: {error!r}')
                self._set(NOT_ASKED, NO_ENTRY)
                return
            self._set(ASKING)
        dialog = []

        def slow():
            dialog.append(True)
            self._set(ASKING)
        try:
            portal = self._registered_portal(KNOWN_WITHIN_S if asked else 0)
        except Exception as error:
            print(f'Global shortcuts: {error!r}')
            self._lost()
            return
        bound = False
        try:
            session = portal.create_session(INTERFACE)
            wanted, _other = plan(self.desktop, self._chords)
            shortcuts = [(want.id, {'description': ('s', self.description),
                                    **({'preferred_trigger': ('s', want.trigger)}
                                       if want.trigger else {})}) for want in wanted]
            try:
                results = portal.request(INTERFACE, 'BindShortcuts', 'oa(sa{sv})sa{sv}', session,
                                         shortcuts, '', slow=(ASKING_AFTER_S, slow))
            except Refused:
                results = self._bound_all_the_same(portal, session, {want.id for want in wanted})
                if results is None:
                    raise
            self._portal, self._session, bound = portal, session, True
            self._wanted = {want.id: want for want in wanted}
            self._keep_keys(results.get('shortcuts', []))
            self._write(bound=sorted(self._wanted),
                        seen=[name for name in self._seen() if name in self._wanted])
            self._retry_s = RETRY_S
            self._show_bound()
        except Refused as refusal:
            if refusal.member == 'CreateSession':
                self._offered = 0
                self._set(UNSUPPORTED)
            elif asked or dialog:           # GNOME ends a cancelled dialog with 2, KDE with 1
                self._write(refused=True)
                self._set(REFUSED)
            else:
                self._lost()
        except PortalError as error:
            if (error.name or '').endswith('.NotAllowed'):
                self._set(NOT_ASKED, UNKNOWN_PROGRAM)
            else:
                print(f'Global shortcuts: {error!r}')
                self._lost()
        finally:
            if not bound:
                portal.close()
            if named and self.on_new_name is not None:
                self.on_new_name()

    def _bound_all_the_same(self, portal, session, names):
        """xdg-desktop-portal-gnome 48.0 (Debian 13) binds the keys and then answers with a random
        code (its commit 27511907, 2025-08-02, repaired it). What it does say is ShortcutsChanged
        with our keys, which a cancelled dialog does not. The results in that case, else None."""
        if self.desktop != 'gnome':
            return None
        deadline = time.monotonic() + CHANGED_WITHIN_S
        while (left := deadline - time.monotonic()) > 0:
            signal = portal.next_signal(timeout=left)
            if signal is None:
                break
            member, _path, body = signal
            if member == 'ShortcutsChanged' and body[0] == session and any(
                    name in names and data.get('trigger_description', ('s', ''))[1]
                    for name, data in body[1]):
                return {'shortcuts': body[1]}
        return None

    def _registered_portal(self, patience):
        """A connection the portal knows our name on, if that happens within `patience` seconds.
        Each try needs a connection of its own: a name can be told once, before any other call."""
        deadline = time.monotonic() + patience
        while True:
            portal = self._factory()
            if portal.registered or time.monotonic() >= deadline:
                return portal
            portal.close()
            time.sleep(0.2)

    def _drop(self):
        portal, session = self._portal, self._session
        self._portal = self._session = None
        self._wanted, self._keys = {}, {}
        self._down.clear()
        if portal is not None:
            portal.close_session(session)
            portal.close()

    def _lost(self):
        """The portal or its session went away: the listener takes over what it can see, and the
        same shortcuts are bound again later, which asks nothing."""
        portal, self._portal, self._session = self._portal, None, None
        if portal is not None:
            portal.close()
        if self._down:
            self._down.clear()
            self.on_release()               # no release will come for a key that is held
        self._wanted, self._keys = {}, {}
        self._set(NOT_ASKED, LOST)
        self._retry_at = self._clock() + self._retry_s
        self._retry_s = min(self._retry_s * 2, RETRY_MOST_S)

    def _configure(self):
        if self._portal is not None and self._offered >= 2:
            try:
                self._portal.call(INTERFACE, 'ConfigureShortcuts', 'osa{sv}', self._session, '', {})
            except PortalError as error:
                print(f'Global shortcuts: {error!r}')

    # -- signals ---------------------------------------------------------------------------------

    def _keep_keys(self, shortcuts):
        self._keys = {name: data.get('trigger_description', ('s', ''))[1]
                      for name, data in shortcuts if name in self._wanted}

    def _signal(self, member, path, body):
        if member == 'NameOwnerChanged':        # (name, old owner, new owner)
            if body[1]:                         # none before: we have just started the service
                self._lost()
        elif member == 'Closed' and path == self._session:
            self._lost()
        elif member in ('Activated', 'Deactivated', 'ShortcutsChanged') and body[0] == self._session:
            if member == 'ShortcutsChanged':
                self._keep_keys(body[1])
                self._show_bound()
            elif body[1] in self._wanted:
                (self._activated if member == 'Activated' else self._deactivated)(body[1])

    def _activated(self, name):
        now, before = self._clock(), self._last.get(name, float('-inf'))
        self._last[name] = now
        alone = any(modifier_alone(chord) for chord in self._wanted[name].chords)
        if name in self._down and now - before < (REPEAT_S if alone else REPEAT_WITH_RELEASE_S):
            return
        self._down.add(name)
        self.on_press(self._wanted[name].chords[0])
        used = USED.get(self.desktop, {})
        proof = self.desktop == 'hyprland' or self._wanted[name].trigger in used
        if proof and name not in (seen := self._seen()):
            self._write(bound=sorted(self._wanted), seen=sorted([*seen, name]))
            self._show_bound()

    def _deactivated(self, name):
        if name in self._down:
            self._down.discard(name)
            self.on_release()
            if not self._released:
                self._released = True
                self._show_bound()
