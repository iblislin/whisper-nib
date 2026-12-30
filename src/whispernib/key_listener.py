# Copyright 2026 Iblis Lin <iblis@apache.org>
# SPDX-License-Identifier: Apache-2.0
"""
Global hotkey detection for WhisperWriter.

The module watches keyboard and mouse input outside the app's own windows, tracks whether the
configured activation chord (or one of several alternative chords) is held, and reports the
transitions through callbacks. Two interchangeable input backends feed it:

- ``EvdevBackend`` reads Linux kernel input devices directly;
- ``PynputBackend`` uses pynput (X11 on Linux, native hooks on Windows and macOS).

Importing this module touches no input system: evdev and pynput are imported only when a
backend checks availability or starts. Behaviour is specified in
docs/rewrite-specs/key_listener.md and pinned by tests/rewrite_specs/test_key_listener_spec.py.
"""
import enum
import errno
import select
import signal
import sys
import threading
from abc import ABC, abstractmethod

from whispernib import config_models
from whispernib.utils import ConfigManager
from whispernib.wayland.session import is_wayland


class InputEvent(enum.Enum):
    """Kind of input transition delivered by a backend.

    Only KEY_PRESS / KEY_RELEASE are ever produced; mouse buttons travel as key events carrying
    a MOUSE_* KeyCode (spec quirk, kept). The MOUSE_* members exist for interface stability.
    """
    KEY_PRESS = enum.auto()
    KEY_RELEASE = enum.auto()
    MOUSE_PRESS = enum.auto()
    MOUSE_RELEASE = enum.auto()


# Member names are a persisted format (the activation-key config string) and the declaration
# order is used by key_capture.py to order a recorded chord, so neither may change.
_KEYCODE_NAMES = (
    # modifiers
    'CTRL_LEFT CTRL_RIGHT SHIFT_LEFT SHIFT_RIGHT ALT_LEFT ALT_RIGHT META_LEFT META_RIGHT',
    # function keys
    ' '.join(f'F{n}' for n in range(1, 25)),
    # digit row
    'ONE TWO THREE FOUR FIVE SIX SEVEN EIGHT NINE ZERO',
    # letters
    ' '.join(chr(c) for c in range(ord('A'), ord('Z') + 1)),
    # editing and lock keys
    'SPACE ENTER TAB BACKSPACE ESC INSERT DELETE HOME END PAGE_UP PAGE_DOWN CAPS_LOCK NUM_LOCK '
    'SCROLL_LOCK PAUSE PRINT_SCREEN',
    # arrows
    'UP DOWN LEFT RIGHT',
    # keypad
    ' '.join(f'NUMPAD_{n}' for n in range(10)),
    'NUMPAD_ADD NUMPAD_SUBTRACT NUMPAD_MULTIPLY NUMPAD_DIVIDE NUMPAD_DECIMAL NUMPAD_ENTER',
    # punctuation
    'MINUS EQUALS LEFT_BRACKET RIGHT_BRACKET SEMICOLON QUOTE BACKQUOTE BACKSLASH COMMA PERIOD SLASH',
    # media keys, first naming scheme
    'MUTE VOLUME_DOWN VOLUME_UP PLAY_PAUSE NEXT_TRACK PREV_TRACK',
    # media and application keys, second naming scheme
    'MEDIA_PLAY MEDIA_PAUSE MEDIA_PLAY_PAUSE MEDIA_STOP MEDIA_PREVIOUS MEDIA_NEXT MEDIA_REWIND '
    'MEDIA_FAST_FORWARD AUDIO_MUTE AUDIO_VOLUME_UP AUDIO_VOLUME_DOWN MEDIA_SELECT WWW MAIL '
    'CALCULATOR COMPUTER APP_SEARCH APP_HOME APP_BACK APP_FORWARD APP_STOP APP_REFRESH '
    'APP_BOOKMARKS BRIGHTNESS_DOWN BRIGHTNESS_UP DISPLAY_SWITCH KEYBOARD_ILLUMINATION_TOGGLE '
    'KEYBOARD_ILLUMINATION_DOWN KEYBOARD_ILLUMINATION_UP EJECT SLEEP WAKE EMOJI MENU CLEAR LOCK',
    # pointer buttons
    'MOUSE_LEFT MOUSE_RIGHT MOUSE_MIDDLE MOUSE_BACK MOUSE_FORWARD MOUSE_SIDE1 MOUSE_SIDE2 '
    'MOUSE_SIDE3',
)

#: The app's own, backend-independent key identity (values 1..165 in declaration order).
KeyCode = enum.Enum('KeyCode', ' '.join(_KEYCODE_NAMES), module=__name__)
KeyCode.__qualname__ = 'KeyCode'

#: Side-less modifier names and the pair of sided keys each one stands for.
GENERIC_MODIFIERS = {
    side_less: frozenset({KeyCode[f'{side_less}_LEFT'], KeyCode[f'{side_less}_RIGHT']})
    for side_less in ('CTRL', 'SHIFT', 'ALT', 'META')
}


def parse_key_names(combination_string):
    """Parse one chord such as ``'ctrl+shift+space'``.

    Returns ``(keys, unknown)``: ``keys`` is a set of KeyCode members and, for side-less
    modifiers, frozensets of the two sided codes; ``unknown`` lists the names that matched
    nothing, upper-cased and stripped, in order (an empty name is reported as ``''``).
    Matching ignores case. Commas are not separators here. Never raises.
    """
    keys = set()
    unknown = []
    for name in (part.strip() for part in combination_string.upper().split('+')):
        if name in GENERIC_MODIFIERS:
            keys.add(GENERIC_MODIFIERS[name])
        elif name in KeyCode.__members__:
            keys.add(KeyCode[name])
        else:
            unknown.append(name)
    return keys, unknown


class KeyChord:
    """A set of keys that must all be held together.

    ``keys`` holds KeyCode members (that exact key) and frozensets of KeyCode members (any one
    of them). ``pressed_keys`` is every key currently believed held, chord member or not.
    """

    def __init__(self, keys):
        self.keys = keys
        self.pressed_keys = set()

    def update(self, key, event_type):
        """Track one event and return whether the chord is now complete."""
        if event_type == InputEvent.KEY_PRESS:
            # A None key (an unmapped pynput mouse button) is stored too; it never matches
            # (spec quirk, kept).
            self.pressed_keys.add(key)
        elif event_type == InputEvent.KEY_RELEASE:
            self.pressed_keys.discard(key)
        return self.is_active()

    def is_active(self):
        """True when every element of ``keys`` is satisfied. An empty chord is always active
        (spec quirk, kept)."""
        for element in self.keys:
            if isinstance(element, frozenset):
                if not (element & self.pressed_keys):
                    return False
            elif element not in self.pressed_keys:
                return False
        return True

    def holds(self, key):
        """True when the chord is complete and `key` is one of its own keys."""
        return self.is_active() and any(
            key in element if isinstance(element, frozenset) else key == element for element in self.keys)


class AnyKeyChord:
    """Alternative chords: active while at least one of ``chords`` is active."""

    def __init__(self, chords):
        self.chords = chords

    def update(self, key, event_type):
        """Give the event to every chord so each keeps its own pressed set."""
        for chord in self.chords:
            chord.update(key, event_type)
        return self.is_active()

    def is_active(self):
        return any(chord.is_active() for chord in self.chords)

    def holds(self, key):
        return any(chord.holds(key) for chord in self.chords)


class InputBackend(ABC):
    """Contract shared by the input backends.

    ``on_input_event`` receives ``(KeyCode, InputEvent)`` for every mapped key or button; the
    listener replaces it per instance. ``on_activity``, when set, receives
    ``(kind, key_code, is_press)`` for events, a mouse button also ``point=(x, y)`` on the screen. ``reports_activity`` says whether that happens
    for every key and mouse-button event.
    """
    reports_activity = False
    on_activity = None

    @classmethod
    @abstractmethod
    def is_available(cls):
        """Whether the backend's library can be imported; must not start anything."""

    @abstractmethod
    def start(self):
        """Begin delivering events."""

    @abstractmethod
    def stop(self):
        """Stop delivering events and release resources."""

    @abstractmethod
    def on_input_event(self, event):
        """Receive one ``(KeyCode, InputEvent)`` pair."""


class KeyListener:
    """Turns backend events into activation / deactivation callbacks.

    Callbacks run synchronously on the backend's own thread, never on the Qt GUI thread.
    While ``capture_hook`` is set (the settings window recording a new hotkey), every mapped
    event goes to it instead of the activation chord.
    """
    capture_hook = None
    elsewhere = frozenset()         # see leave_to_desktop()
    _waiting = False                # for the import of evdev, see __init__
    _wanted = False                 # start() was called during that wait

    def __init__(self, on_gui=None):
        """``on_gui(job)`` runs ``job()`` on the main thread, from any thread. With it, an import of evdev
        that is needed is left to import_evdev(), and the backend is chosen and started after that (#426:
        on a slow computer the tray waited for that import). Without it everything happens here."""
        self.callbacks = {'on_activate': [], 'on_deactivate': [], 'on_activity': []}
        self.key_chord = None
        self.active_backend = None
        self.load_activation_keys()
        self.backends = []
        # Module globals are looked up here, at call time, in preference order.
        self._classes = (EvdevBackend, PynputBackend)
        self._settled = threading.Event()
        self._on_gui = on_gui
        if on_gui is not None and sys.platform == 'linux' and self._classes[0] in self._candidates():
            self._waiting = True
        else:
            self._choose_backend()
            self._settled.set()

    # -- backends ---------------------------------------------------------------------------

    def _candidates(self):
        """The backend classes worth asking. Not evdev when the setting names pynput and that is there:
        its import costs time, and nobody would use it (#426)."""
        evdev_class, pynput_class = self._classes
        wanted = ConfigManager.get_config_value('recording_options', 'input_backend')
        if wanted == 'pynput' and pynput_class.is_available():
            return (pynput_class,)
        return (evdev_class, pynput_class)

    def _choose_backend(self):
        found = []
        for backend_class in self._candidates():
            backend = self._instance_of(backend_class)
            if backend is None and backend_class.is_available():
                backend = backend_class()
            if backend is not None:
                found.append(backend)
        self.backends = found
        self.select_backend_from_config()

    def import_evdev(self):
        """Begin the import that the constructor left out; nothing to do when it left none. Called once, after
        the tray is there: beside it, the import would take processor time from it."""
        if self._waiting:
            threading.Thread(target=self._import, name='evdev-import', daemon=True).start()

    def _import(self):
        """Its own thread: only the import. start() sets signal handlers, so it needs the main thread."""
        self._classes[0].is_available()
        if self._waiting:           # stop() ends the wait
            self._on_gui(self._evdev_imported)

    def _evdev_imported(self):
        if not self._waiting:
            return
        self._waiting = False
        try:
            self._choose_backend()
            if self._wanted:
                self.start()
        finally:
            self._settled.set()

    def wait_until_settled(self):
        """Wait until the backend is chosen, or stop() was called. Never on the main thread."""
        self._settled.wait()

    def select_backend_from_config(self):
        """Apply ``recording_options.input_backend``: 'auto', 'evdev' or 'pynput'."""
        wanted = ConfigManager.get_config_value('recording_options', 'input_backend')
        by_name = {'evdev': EvdevBackend, 'pynput': PynputBackend}
        if wanted == 'auto':
            self.select_active_backend()
        elif wanted in by_name:
            backend_class = by_name[wanted]
            if self._instance_of(backend_class) is not None:
                self.set_active_backend(backend_class)
            else:
                print(f"Preferred backend '{wanted}' is not available. "
                      f"Falling back to auto selection.")
                self.select_active_backend()
        else:
            print(f"Unknown backend '{wanted}'. Falling back to auto selection.")
            self.select_active_backend()

    def select_active_backend(self):
        """Make the first available backend active without starting it.

        The previously active backend, if any, is neither stopped nor is the new one started
        (spec quirk, kept).
        """
        if not self.backends:
            raise RuntimeError('No supported input backend found')
        self._wire(self.backends[0])

    def set_active_backend(self, backend_class):
        """Activate and start the instance of ``backend_class``, stopping a different one.

        Called from the constructor for an explicit backend choice, so that backend is
        already running when main.py starts it again (spec quirk, kept).
        """
        backend = self._instance_of(backend_class)
        if backend is None:
            raise ValueError(f'Backend {backend_class.__name__} is not available')
        previous = self.active_backend
        if previous is not None and previous is not backend:
            previous.stop()
        self._wire(backend)
        backend.start()

    def update_backend(self):
        """Re-read the backend choice from the config."""
        self._choose_backend()

    def _instance_of(self, backend_class):
        for backend in self.backends:
            if isinstance(backend, backend_class):
                return backend
        return None

    def _wire(self, backend):
        backend.on_input_event = self.on_input_event
        backend.on_activity = self.on_activity
        self.active_backend = backend

    # -- activation keys --------------------------------------------------------------------

    def load_activation_keys(self):
        """Build ``key_chord`` from ``recording_options.activation_key``.

        The setting is a list of alternative chords (rc.8: a YAML list; a comma-separated string
        is still read). One chord gives a KeyChord; none or several give an AnyKeyChord (none:
        never activates).
        """
        setting = ConfigManager.get_config_value('recording_options', 'activation_key')
        chords = [KeyChord(self.parse_key_combination(part))
                  for part in config_models.list_items(setting) if part not in self.elsewhere]
        self.key_chord = chords[0] if len(chords) == 1 else AnyKeyChord(chords)

    def leave_to_desktop(self, chords):
        """The desktop's portal reports these chords from now on (#49 step 8, only in a Wayland
        session): this listener must not count the same press a second time."""
        self.elsewhere = frozenset(chords)
        self.load_activation_keys()

    def parse_key_combination(self, combination_string):
        """Return the key set of one chord, printing each name that matched nothing.

        Unknown names are dropped rather than rejected (spec quirk, kept).
        """
        keys, unknown = parse_key_names(combination_string)
        for name in unknown:
            print(f'Unknown key: {name}')
        return keys

    def update_activation_keys(self):
        """Reload the activation chords from the config; nothing counts as held afterwards."""
        self.load_activation_keys()

    def set_activation_keys(self, keys):
        """Replace the activation chord with a single chord of ``keys``."""
        self.key_chord = KeyChord(keys)

    # -- events -----------------------------------------------------------------------------

    def on_input_event(self, event):
        """Handle one ``(KeyCode, InputEvent)`` pair from the active backend.

        Callback exceptions are not caught (spec quirk, kept).
        """
        key, event_type = event
        hook = self.capture_hook
        if hook is not None:
            hook(key, event_type)
            return
        if self.key_chord is None or self.active_backend is None:
            return
        was_active = self.key_chord.is_active()
        now_active = self.key_chord.update(key, event_type)
        if now_active and not was_active:
            self._fire('on_activate')
        elif was_active and not now_active:
            self._fire('on_deactivate')

    def on_activity(self, kind, key_code, is_press, point=None):
        """Forward raw activity, adding whether it is a key of the activation chord while that is held. Another
        key does what it always does, whatever is held: Right Ctrl is a hotkey, and Right Ctrl + A selects
        everything (#353). `point`: where a mouse button was used, passed on when there is one."""
        where = {} if point is None else {'point': point}
        activation_active = self.key_chord.holds(key_code) if self.key_chord is not None else False
        for callback in self.callbacks['on_activity']:
            callback(kind, key_code, is_press, activation_active, **where)

    def _fire(self, name):
        for callback in self.callbacks[name]:
            callback()

    # -- callbacks and lifecycle ------------------------------------------------------------

    def add_callback(self, event, callback):
        """Register ``callback`` for one of the known event names; others are ignored."""
        if event in self.callbacks:
            self.callbacks[event].append(callback)

    def start(self):
        if self._waiting:
            self._wanted = True
            return
        if self.active_backend is None:
            raise RuntimeError('No active backend selected')
        self.active_backend.start()

    def stop(self):
        if self._waiting:           # nothing has started, and nothing may start later
            self._waiting = False
            self._settled.set()
        if self.active_backend is not None:
            self.active_backend.stop()


def _evdev_name_table():
    """evdev scan-code constant name -> KeyCode name.

    The nine KeyCodes MUTE, VOLUME_DOWN, VOLUME_UP, PLAY_PAUSE, NEXT_TRACK, PREV_TRACK,
    MEDIA_PLAY, MEDIA_PAUSE and MEDIA_STOP have no entry: their scan codes are taken by the
    AUDIO_* / MEDIA_* / APP_STOP names below, so a config naming one of them never activates
    under evdev (spec quirk, kept).
    """
    table = {
        'KEY_LEFTCTRL': 'CTRL_LEFT', 'KEY_RIGHTCTRL': 'CTRL_RIGHT',
        'KEY_LEFTSHIFT': 'SHIFT_LEFT', 'KEY_RIGHTSHIFT': 'SHIFT_RIGHT',
        'KEY_LEFTALT': 'ALT_LEFT', 'KEY_RIGHTALT': 'ALT_RIGHT',
        'KEY_LEFTMETA': 'META_LEFT', 'KEY_RIGHTMETA': 'META_RIGHT',
        'KEY_SPACE': 'SPACE', 'KEY_ENTER': 'ENTER', 'KEY_TAB': 'TAB',
        'KEY_BACKSPACE': 'BACKSPACE', 'KEY_ESC': 'ESC', 'KEY_INSERT': 'INSERT',
        'KEY_DELETE': 'DELETE', 'KEY_HOME': 'HOME', 'KEY_END': 'END',
        'KEY_PAGEUP': 'PAGE_UP', 'KEY_PAGEDOWN': 'PAGE_DOWN', 'KEY_CAPSLOCK': 'CAPS_LOCK',
        'KEY_NUMLOCK': 'NUM_LOCK', 'KEY_SCROLLLOCK': 'SCROLL_LOCK', 'KEY_PAUSE': 'PAUSE',
        'KEY_SYSRQ': 'PRINT_SCREEN',
        'KEY_UP': 'UP', 'KEY_DOWN': 'DOWN', 'KEY_LEFT': 'LEFT', 'KEY_RIGHT': 'RIGHT',
        'KEY_KPPLUS': 'NUMPAD_ADD', 'KEY_KPMINUS': 'NUMPAD_SUBTRACT',
        'KEY_KPASTERISK': 'NUMPAD_MULTIPLY', 'KEY_KPSLASH': 'NUMPAD_DIVIDE',
        'KEY_KPDOT': 'NUMPAD_DECIMAL', 'KEY_KPENTER': 'NUMPAD_ENTER',
        'KEY_MINUS': 'MINUS', 'KEY_EQUAL': 'EQUALS', 'KEY_LEFTBRACE': 'LEFT_BRACKET',
        'KEY_RIGHTBRACE': 'RIGHT_BRACKET', 'KEY_SEMICOLON': 'SEMICOLON',
        'KEY_APOSTROPHE': 'QUOTE', 'KEY_GRAVE': 'BACKQUOTE', 'KEY_BACKSLASH': 'BACKSLASH',
        'KEY_COMMA': 'COMMA', 'KEY_DOT': 'PERIOD', 'KEY_SLASH': 'SLASH',
        'KEY_MUTE': 'AUDIO_MUTE', 'KEY_VOLUMEDOWN': 'AUDIO_VOLUME_DOWN',
        'KEY_VOLUMEUP': 'AUDIO_VOLUME_UP', 'KEY_PLAYPAUSE': 'MEDIA_PLAY_PAUSE',
        'KEY_NEXTSONG': 'MEDIA_NEXT', 'KEY_PREVIOUSSONG': 'MEDIA_PREVIOUS',
        'KEY_STOP': 'APP_STOP', 'KEY_REWIND': 'MEDIA_REWIND',
        'KEY_FASTFORWARD': 'MEDIA_FAST_FORWARD', 'KEY_MEDIA': 'MEDIA_SELECT',
        'KEY_WWW': 'WWW', 'KEY_MAIL': 'MAIL', 'KEY_CALC': 'CALCULATOR',
        'KEY_COMPUTER': 'COMPUTER', 'KEY_SEARCH': 'APP_SEARCH', 'KEY_HOMEPAGE': 'APP_HOME',
        'KEY_BACK': 'APP_BACK', 'KEY_FORWARD': 'APP_FORWARD', 'KEY_REFRESH': 'APP_REFRESH',
        'KEY_BOOKMARKS': 'APP_BOOKMARKS', 'KEY_BRIGHTNESSDOWN': 'BRIGHTNESS_DOWN',
        'KEY_BRIGHTNESSUP': 'BRIGHTNESS_UP', 'KEY_DISPLAYTOGGLE': 'DISPLAY_SWITCH',
        'KEY_KBDILLUMTOGGLE': 'KEYBOARD_ILLUMINATION_TOGGLE',
        'KEY_KBDILLUMDOWN': 'KEYBOARD_ILLUMINATION_DOWN',
        'KEY_KBDILLUMUP': 'KEYBOARD_ILLUMINATION_UP', 'KEY_EJECTCD': 'EJECT',
        'KEY_SLEEP': 'SLEEP', 'KEY_WAKEUP': 'WAKE', 'KEY_COMPOSE': 'EMOJI',
        'KEY_MENU': 'MENU', 'KEY_CLEAR': 'CLEAR', 'KEY_SCREENLOCK': 'LOCK',
        'BTN_LEFT': 'MOUSE_LEFT', 'BTN_RIGHT': 'MOUSE_RIGHT', 'BTN_MIDDLE': 'MOUSE_MIDDLE',
        'BTN_SIDE': 'MOUSE_BACK', 'BTN_EXTRA': 'MOUSE_FORWARD',
        'BTN_FORWARD': 'MOUSE_SIDE1', 'BTN_BACK': 'MOUSE_SIDE2', 'BTN_TASK': 'MOUSE_SIDE3',
    }
    for n in range(1, 25):
        table[f'KEY_F{n}'] = f'F{n}'
    for digit, word in zip('1234567890', 'ONE TWO THREE FOUR FIVE SIX SEVEN EIGHT NINE ZERO'.split()):
        table[f'KEY_{digit}'] = word
    for n in range(10):
        table[f'KEY_KP{n}'] = f'NUMPAD_{n}'
    for letter in (chr(c) for c in range(ord('A'), ord('Z') + 1)):
        table[f'KEY_{letter}'] = letter
    return table


class EvdevBackend(InputBackend):
    """Reads every Linux input device under /dev/input through python-evdev.

    Never calls ``on_activity``. Devices plugged in after ``start()`` are not seen until the
    next ``start()``.
    """
    reports_activity = False

    def __init__(self):
        self.devices = []
        self.key_map = {}
        self.thread = None
        self._stopping = threading.Event()
        self._evdev = None
        self._previous_handlers = {}        # signal number -> the handler start() replaced

    @classmethod
    def is_available(cls):
        try:
            import evdev  # noqa: F401
        except ImportError:
            return False
        except Exception as error:      # a broken package: the other backend can still listen
            print(f'evdev cannot be used: {error!r}')
            return False
        return True

    def on_input_event(self, event):
        """Replaced per instance by the listener."""

    def start(self):
        """Open every input device, install signal handlers and start the reader thread.

        Calling it again while running opens the devices again and starts a second reader
        without stopping the first (spec quirk, kept).
        """
        import evdev
        self._evdev = evdev
        self.key_map = {getattr(evdev.ecodes, code_name): KeyCode[key_name]
                        for code_name, key_name in _evdev_name_table().items()}
        self.devices = [evdev.InputDevice(device_path) for device_path in evdev.list_devices()]
        # Process-wide side effect, only possible from the main thread (spec quirk, kept). What was
        # there before is kept for the signal to go on to (#180).
        for signum in (signal.SIGTERM, signal.SIGINT):
            previous = signal.signal(signum, self._on_termination_signal)
            if previous != self._on_termination_signal:     # a second start() keeps the first's
                self._previous_handlers[signum] = previous
        self._stopping.clear()
        self.thread = threading.Thread(target=self._listen_loop)
        self.thread.start()

    def _on_termination_signal(self, signum, frame):
        """Stop the reader, then let the signal do what it did before start() (#180): this handler
        used to end at stop(), so a SIGTERM (the window manager, systemd, the session's end) never
        ended the program. The handler from before is put back and the signal sent again; with the
        default one the process ends as it does without this backend."""
        print('Received termination signal. Stopping evdev backend...')
        self.stop()
        previous = self._previous_handlers.get(signum)
        signal.signal(signum, signal.SIG_DFL if previous is None else previous)
        signal.raise_signal(signum)

    def _listen_loop(self):
        while not self._stopping.is_set():
            try:
                readable, _, _ = select.select(self.devices, [], [], 0.1)
            except Exception as error:
                if self._stopping.is_set():
                    break
                print(f'Unexpected error in _listen_loop: {error}')
                continue
            for device in readable:
                self._drain(device)

    def _drain(self, device):
        """Deliver all pending key events of one readable device."""
        ecodes = self._evdev.ecodes
        try:
            for event in device.read():
                if event.type != ecodes.EV_KEY:
                    continue
                key_code = self.key_map.get(event.code)
                if key_code is None:
                    continue
                if event.value in (1, 2):      # down, autorepeat
                    self.on_input_event((key_code, InputEvent.KEY_PRESS))
                elif event.value == 0:         # up
                    self.on_input_event((key_code, InputEvent.KEY_RELEASE))
        except BlockingIOError as error:
            if error.errno != errno.EAGAIN:
                print(f'Unexpected error reading device: {error}')
        except OSError as error:
            if error.errno in (errno.EBADF, errno.ENODEV):
                print(f'Device {device.path} is no longer available. Removing it.')
                if device in self.devices:
                    self.devices.remove(device)
            else:
                print(f'Unexpected error reading device: {error}')
        except Exception as error:
            print(f'Unexpected error reading device: {error}')

    def stop(self):
        """Stop the reader (waiting up to 1 s) and close every device. Safe to repeat."""
        self._stopping.set()
        if self.thread is not None:
            self.thread.join(timeout=1)
            if self.thread.is_alive():
                print('Thread did not terminate in time. Forcing exit.')
        for device in self.devices:
            try:
                device.close()
            except Exception:
                pass
        self.devices = []


# Windows virtual-key numbers of the keys whose character changes with the modifiers held
# (digits, letters and the OEM punctuation keys) -> KeyCode name. The punctuation names are the
# ones PynputBackend maps from the plain character (VK_OEM_1 is ';', VK_OEM_2 is '/', ...).
_WINDOWS_OEM_VK_NAMES = {
    0xBA: 'SEMICOLON', 0xBB: 'EQUALS', 0xBC: 'COMMA', 0xBD: 'MINUS', 0xBE: 'PERIOD',
    0xBF: 'SLASH', 0xC0: 'BACKQUOTE', 0xDB: 'LEFT_BRACKET', 0xDC: 'BACKSLASH',
    0xDD: 'RIGHT_BRACKET', 0xDE: 'QUOTE',
}
_DIGIT_NAMES = 'ZERO ONE TWO THREE FOUR FIVE SIX SEVEN EIGHT NINE'.split()


def _windows_vk_map():
    """Virtual-key number -> KeyCode for digits (0x30-0x39), letters (0x41-0x5A) and the OEM keys.

    The numpad (0x60-0x6F) is not here: its numbers are mapped directly by the backend.
    """
    mapping = {0x30 + n: KeyCode[name] for n, name in enumerate(_DIGIT_NAMES)}
    mapping.update({vk: KeyCode[chr(vk)] for vk in range(0x41, 0x5B)})
    mapping.update({vk: KeyCode[name] for vk, name in _WINDOWS_OEM_VK_NAMES.items()})
    return mapping


class PynputBackend(InputBackend):
    """Keyboard and mouse hooks through pynput.

    Reports activity for every key and mouse-button event, mapped or not (and says so, except in
    a Wayland session). ``start()`` may be
    called repeatedly without ``stop()``: each call replaces the previous listeners.
    """
    reports_activity = True

    #: Upper bound on waiting for one listener to become ready, in seconds.
    READY_TIMEOUT = 2.0

    def __init__(self, platform=None):
        if is_wayland():
            # The X11 listener sees nothing typed or clicked in a Wayland window (#141); on KDE it
            # does see the modifier keys, so the hotkey works and looks like proof of more.
            self.reports_activity = False
        self.keyboard = None
        self.mouse = None
        self.key_map = {}
        #: Windows virtual-key number -> KeyCode, the fallback when the key's character misses.
        self.vk_map = {}
        #: Injectable for tests; only 'win32' enables the virtual-key fallback.
        self.platform = platform or sys.platform
        self.keyboard_listener = None
        self.mouse_listener = None

    @classmethod
    def is_available(cls):
        try:
            import pynput  # noqa: F401
        except ImportError:
            return False
        return True

    def on_input_event(self, event):
        """Replaced per instance by the listener."""

    def start(self):
        """Start a fresh keyboard and mouse listener, then retire the previous ones.

        The old listeners are stopped only after the new ones are ready (or their bounded wait
        ran out), so no keystroke falls into a gap; meanwhile an event may be delivered twice,
        which chord tracking absorbs.
        """
        if self.keyboard is None:
            from pynput import keyboard, mouse
            self.keyboard, self.mouse = keyboard, mouse
            self.key_map = self._build_key_map()
            self.vk_map = _windows_vk_map()
        retired = (self.keyboard_listener, self.mouse_listener)
        keyboard_listener = self.keyboard.Listener(on_press=self._on_keyboard_press,
                                                   on_release=self._on_keyboard_release)
        mouse_listener = self.mouse.Listener(on_click=self._on_mouse_click)
        keyboard_listener.start()
        mouse_listener.start()
        self._wait_until_listening(keyboard_listener)
        self._wait_until_listening(mouse_listener)
        self.keyboard_listener, self.mouse_listener = keyboard_listener, mouse_listener
        for listener in retired:
            if listener is not None:
                listener.stop()

    @staticmethod
    def _wait_until_listening(listener, timeout=READY_TIMEOUT):
        """Wait for ``listener.wait()`` on a helper thread, giving up after ``timeout`` s so a
        listener that never becomes ready cannot hang the caller (the GUI thread)."""
        waiter = threading.Thread(target=listener.wait, daemon=True)
        waiter.start()
        waiter.join(timeout)

    @property
    def listening(self):
        """Whether both listeners are running right now. A listener that was stopped, or whose
        callback raised (that ends the pynput thread, spec quirk), reports nothing: replacing a
        paste on the strength of a monitor that is not there would delete the user's text."""
        return all(listener is not None and listener.running and listener.is_alive()
                   for listener in (self.keyboard_listener, self.mouse_listener))

    def stop(self):
        """Stop both listeners and forget them; harmless when not started."""
        for listener in (self.keyboard_listener, self.mouse_listener):
            if listener is not None:
                listener.stop()
        self.keyboard_listener = None
        self.mouse_listener = None

    def _build_key_map(self):
        """pynput key / button object -> KeyCode."""
        key, key_code, button = self.keyboard.Key, self.keyboard.KeyCode, self.mouse.Button
        named = {
            'ctrl_l': 'CTRL_LEFT', 'ctrl_r': 'CTRL_RIGHT',
            'shift_l': 'SHIFT_LEFT', 'shift_r': 'SHIFT_RIGHT',
            'alt_l': 'ALT_LEFT', 'alt_r': 'ALT_RIGHT',
            'alt_gr': 'ALT_RIGHT',             # Windows reports the right Alt as AltGr
            'cmd_l': 'META_LEFT', 'cmd_r': 'META_RIGHT',
            'space': 'SPACE', 'enter': 'ENTER', 'tab': 'TAB', 'backspace': 'BACKSPACE',
            'esc': 'ESC', 'insert': 'INSERT', 'delete': 'DELETE', 'home': 'HOME', 'end': 'END',
            'page_up': 'PAGE_UP', 'page_down': 'PAGE_DOWN', 'caps_lock': 'CAPS_LOCK',
            'num_lock': 'NUM_LOCK', 'scroll_lock': 'SCROLL_LOCK', 'pause': 'PAUSE',
            'print_screen': 'PRINT_SCREEN',
            'up': 'UP', 'down': 'DOWN', 'left': 'LEFT', 'right': 'RIGHT',
            'media_volume_mute': 'AUDIO_MUTE', 'media_volume_down': 'AUDIO_VOLUME_DOWN',
            'media_volume_up': 'AUDIO_VOLUME_UP', 'media_play_pause': 'MEDIA_PLAY_PAUSE',
            'media_next': 'MEDIA_NEXT', 'media_previous': 'MEDIA_PREVIOUS',
        }
        named.update({f'f{n}': f'F{n}' for n in range(1, 21)})
        mapping = {}
        for attribute, name in named.items():
            # Not every platform defines every Key member; skip the ones it lacks.
            if hasattr(key, attribute):
                mapping[getattr(key, attribute)] = KeyCode[name]

        characters = dict(zip('1234567890',
                              'ONE TWO THREE FOUR FIVE SIX SEVEN EIGHT NINE ZERO'.split()))
        characters.update({chr(c): chr(c).upper() for c in range(ord('a'), ord('z') + 1)})
        characters.update(zip("-=[];'`\\,./",
                              ['MINUS', 'EQUALS', 'LEFT_BRACKET', 'RIGHT_BRACKET', 'SEMICOLON',
                               'QUOTE', 'BACKQUOTE', 'BACKSLASH', 'COMMA', 'PERIOD', 'SLASH']))
        # Only lower-case characters here; a Shift-typed 'A' (and Ctrl+key, which pynput reports
        # as a control character) is resolved by the virtual-key fallback in `_lookup` (#78).
        for char, name in characters.items():
            mapping[key_code.from_char(char)] = KeyCode[name]

        # The default X keymap sends a real F13 key (e.g. a foot pedal) as XF86Tools.
        mapping[key_code.from_vk(0x1008FF81)] = KeyCode.F13
        # Windows virtual-key numbers; on X11 the keypad is unmapped (spec quirk, kept).
        for n in range(10):
            mapping[key_code.from_vk(96 + n)] = KeyCode[f'NUMPAD_{n}']
        for vk, name in ((106, 'NUMPAD_MULTIPLY'), (107, 'NUMPAD_ADD'), (109, 'NUMPAD_SUBTRACT'),
                         (110, 'NUMPAD_DECIMAL'), (111, 'NUMPAD_DIVIDE')):
            mapping[key_code.from_vk(vk)] = KeyCode[name]

        mapping[button.left] = KeyCode.MOUSE_LEFT
        mapping[button.right] = KeyCode.MOUSE_RIGHT
        mapping[button.middle] = KeyCode.MOUSE_MIDDLE
        return mapping

    def _on_keyboard_press(self, key):
        self._on_key(key, True)

    def _on_keyboard_release(self, key):
        self._on_key(key, False)

    def _lookup(self, key):
        """KeyCode of a pynput key, or None.

        The key (its character) is tried first. On Windows, while Ctrl is held pynput reports a
        control character instead (Ctrl+/ is ``'\\x1f'``, Ctrl+A ``'\\x01'``) and Shift+A is
        ``'A'``, so a miss falls back to the key's virtual-key number, which does not depend on
        the modifiers (#78). Other platforms report the plain character and keep the direct
        lookup only.
        """
        key_code = self.key_map.get(key)
        if key_code is None and self.platform == 'win32':
            vk = getattr(key, 'vk', None)
            if vk is not None:
                key_code = self.vk_map.get(vk)
        return key_code

    def _on_key(self, key, is_press):
        """Deliver a mapped key; report every key as activity afterwards.

        An exception from ``on_input_event`` propagates and ends the pynput listener (spec
        quirk, kept); one from ``on_activity`` is printed and swallowed.
        """
        key_code = self._lookup(key)
        if key_code is not None:
            self.on_input_event((key_code, InputEvent.KEY_PRESS if is_press
                                 else InputEvent.KEY_RELEASE))
        self._report_activity('key', key_code, is_press)

    def _on_mouse_click(self, x, y, button, pressed):
        """Deliver a click, even for an unmapped button as ``None`` (spec quirk, kept)."""
        key_code = self.key_map.get(button)
        self.on_input_event((key_code, InputEvent.KEY_PRESS if pressed
                             else InputEvent.KEY_RELEASE))
        self._report_activity('mouse', key_code, pressed, point=(x, y))

    def _report_activity(self, kind, key_code, is_press, **where):
        if self.on_activity is None:
            return
        try:
            self.on_activity(kind, key_code, is_press, **where)
        except Exception as error:
            print(f'activity callback failed: {error!r}')
