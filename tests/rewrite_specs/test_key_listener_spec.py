# Copyright 2026 Iblis Lin <iblis@apache.org>
# SPDX-License-Identifier: Apache-2.0
"""
Characterization tests for src/whisperwriter/key_listener.py (clean-room rewrite, issue #2).

They pin the behaviour described in docs/rewrite-specs/key_listener.md through the public
interface. No real input device is read:

- KeyListener is built with fake backend classes patched in as the module's EvdevBackend /
  PynputBackend globals, and a fake ConfigManager.get_config_value.
- EvdevBackend runs its real reader thread over fake devices whose fileno() is a pipe, fed with
  real `evdev.InputEvent` objects; evdev.list_devices / InputDevice and signal.signal are faked.
  (Linux-only: skipped where python-evdev is not importable.)
- PynputBackend runs with pynput's keyboard/mouse Listener classes replaced by fakes; the
  callbacks it registers are driven with real pynput Key / KeyCode / Button objects.

Run:  QT_QPA_PLATFORM=offscreen ~/venv/whisper-nib-314/bin/python -m unittest \
          discover -s tests -p 'test_key_listener_spec.py'
"""
import os
import sys
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
import sandboxed  # noqa: E402,F401
import contextlib
import errno
import io
import os
import signal
import sys
import threading
import time
import unittest
from unittest import mock

REPO = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
sys.path.insert(0, os.path.join(REPO, 'src'))

from wait_support import assert_within, sleep_pump  # noqa: E402
from whisperwriter import key_listener as kl  # noqa: E402
from whisperwriter.key_listener import (  # noqa: E402
    GENERIC_MODIFIERS, AnyKeyChord, InputBackend, InputEvent, KeyChord, KeyCode, KeyListener,
    parse_key_names,
)
from whisperwriter.utils import ConfigManager  # noqa: E402

K = KeyCode
PRESS, RELEASE = InputEvent.KEY_PRESS, InputEvent.KEY_RELEASE

try:
    import evdev
except ImportError:  # pragma: no cover - non-Linux
    evdev = None

# The exact names and declaration order of KeyCode (a persisted format; key_capture sorts by it).
KEYCODE_ORDER = (
    'CTRL_LEFT CTRL_RIGHT SHIFT_LEFT SHIFT_RIGHT ALT_LEFT ALT_RIGHT META_LEFT META_RIGHT '
    'F1 F2 F3 F4 F5 F6 F7 F8 F9 F10 F11 F12 F13 F14 F15 F16 F17 F18 F19 F20 F21 F22 F23 F24 '
    'ONE TWO THREE FOUR FIVE SIX SEVEN EIGHT NINE ZERO '
    'A B C D E F G H I J K L M N O P Q R S T U V W X Y Z '
    'SPACE ENTER TAB BACKSPACE ESC INSERT DELETE HOME END PAGE_UP PAGE_DOWN CAPS_LOCK NUM_LOCK '
    'SCROLL_LOCK PAUSE PRINT_SCREEN '
    'UP DOWN LEFT RIGHT '
    'NUMPAD_0 NUMPAD_1 NUMPAD_2 NUMPAD_3 NUMPAD_4 NUMPAD_5 NUMPAD_6 NUMPAD_7 NUMPAD_8 NUMPAD_9 '
    'NUMPAD_ADD NUMPAD_SUBTRACT NUMPAD_MULTIPLY NUMPAD_DIVIDE NUMPAD_DECIMAL NUMPAD_ENTER '
    'MINUS EQUALS LEFT_BRACKET RIGHT_BRACKET SEMICOLON QUOTE BACKQUOTE BACKSLASH COMMA PERIOD SLASH '
    'MUTE VOLUME_DOWN VOLUME_UP PLAY_PAUSE NEXT_TRACK PREV_TRACK '
    'MEDIA_PLAY MEDIA_PAUSE MEDIA_PLAY_PAUSE MEDIA_STOP MEDIA_PREVIOUS MEDIA_NEXT MEDIA_REWIND '
    'MEDIA_FAST_FORWARD AUDIO_MUTE AUDIO_VOLUME_UP AUDIO_VOLUME_DOWN MEDIA_SELECT WWW MAIL '
    'CALCULATOR COMPUTER APP_SEARCH APP_HOME APP_BACK APP_FORWARD APP_STOP APP_REFRESH '
    'APP_BOOKMARKS BRIGHTNESS_DOWN BRIGHTNESS_UP DISPLAY_SWITCH KEYBOARD_ILLUMINATION_TOGGLE '
    'KEYBOARD_ILLUMINATION_DOWN KEYBOARD_ILLUMINATION_UP EJECT SLEEP WAKE EMOJI MENU CLEAR LOCK '
    'MOUSE_LEFT MOUSE_RIGHT MOUSE_MIDDLE MOUSE_BACK MOUSE_FORWARD MOUSE_SIDE1 MOUSE_SIDE2 MOUSE_SIDE3'
).split()

# evdev scan-code name -> KeyCode name (the complete map).
EVDEV_MAP = {
    'KEY_LEFTCTRL': 'CTRL_LEFT', 'KEY_RIGHTCTRL': 'CTRL_RIGHT', 'KEY_LEFTSHIFT': 'SHIFT_LEFT',
    'KEY_RIGHTSHIFT': 'SHIFT_RIGHT', 'KEY_LEFTALT': 'ALT_LEFT', 'KEY_RIGHTALT': 'ALT_RIGHT',
    'KEY_LEFTMETA': 'META_LEFT', 'KEY_RIGHTMETA': 'META_RIGHT',
    **{f'KEY_F{i}': f'F{i}' for i in range(1, 25)},
    **{f'KEY_{d}': n for d, n in zip('1234567890', KEYCODE_ORDER[32:42])},
    **{f'KEY_{c}': c for c in 'ABCDEFGHIJKLMNOPQRSTUVWXYZ'},
    'KEY_SPACE': 'SPACE', 'KEY_ENTER': 'ENTER', 'KEY_TAB': 'TAB', 'KEY_BACKSPACE': 'BACKSPACE',
    'KEY_ESC': 'ESC', 'KEY_INSERT': 'INSERT', 'KEY_DELETE': 'DELETE', 'KEY_HOME': 'HOME',
    'KEY_END': 'END', 'KEY_PAGEUP': 'PAGE_UP', 'KEY_PAGEDOWN': 'PAGE_DOWN',
    'KEY_CAPSLOCK': 'CAPS_LOCK', 'KEY_NUMLOCK': 'NUM_LOCK', 'KEY_SCROLLLOCK': 'SCROLL_LOCK',
    'KEY_PAUSE': 'PAUSE', 'KEY_SYSRQ': 'PRINT_SCREEN',
    'KEY_UP': 'UP', 'KEY_DOWN': 'DOWN', 'KEY_LEFT': 'LEFT', 'KEY_RIGHT': 'RIGHT',
    **{f'KEY_KP{i}': f'NUMPAD_{i}' for i in range(10)},
    'KEY_KPPLUS': 'NUMPAD_ADD', 'KEY_KPMINUS': 'NUMPAD_SUBTRACT', 'KEY_KPASTERISK': 'NUMPAD_MULTIPLY',
    'KEY_KPSLASH': 'NUMPAD_DIVIDE', 'KEY_KPDOT': 'NUMPAD_DECIMAL', 'KEY_KPENTER': 'NUMPAD_ENTER',
    'KEY_MINUS': 'MINUS', 'KEY_EQUAL': 'EQUALS', 'KEY_LEFTBRACE': 'LEFT_BRACKET',
    'KEY_RIGHTBRACE': 'RIGHT_BRACKET', 'KEY_SEMICOLON': 'SEMICOLON', 'KEY_APOSTROPHE': 'QUOTE',
    'KEY_GRAVE': 'BACKQUOTE', 'KEY_BACKSLASH': 'BACKSLASH', 'KEY_COMMA': 'COMMA', 'KEY_DOT': 'PERIOD',
    'KEY_SLASH': 'SLASH',
    'KEY_MUTE': 'AUDIO_MUTE', 'KEY_VOLUMEDOWN': 'AUDIO_VOLUME_DOWN', 'KEY_VOLUMEUP': 'AUDIO_VOLUME_UP',
    'KEY_PLAYPAUSE': 'MEDIA_PLAY_PAUSE', 'KEY_NEXTSONG': 'MEDIA_NEXT',
    'KEY_PREVIOUSSONG': 'MEDIA_PREVIOUS', 'KEY_STOP': 'APP_STOP', 'KEY_REWIND': 'MEDIA_REWIND',
    'KEY_FASTFORWARD': 'MEDIA_FAST_FORWARD', 'KEY_MEDIA': 'MEDIA_SELECT', 'KEY_WWW': 'WWW',
    'KEY_MAIL': 'MAIL', 'KEY_CALC': 'CALCULATOR', 'KEY_COMPUTER': 'COMPUTER',
    'KEY_SEARCH': 'APP_SEARCH', 'KEY_HOMEPAGE': 'APP_HOME', 'KEY_BACK': 'APP_BACK',
    'KEY_FORWARD': 'APP_FORWARD', 'KEY_REFRESH': 'APP_REFRESH', 'KEY_BOOKMARKS': 'APP_BOOKMARKS',
    'KEY_BRIGHTNESSDOWN': 'BRIGHTNESS_DOWN', 'KEY_BRIGHTNESSUP': 'BRIGHTNESS_UP',
    'KEY_DISPLAYTOGGLE': 'DISPLAY_SWITCH', 'KEY_KBDILLUMTOGGLE': 'KEYBOARD_ILLUMINATION_TOGGLE',
    'KEY_KBDILLUMDOWN': 'KEYBOARD_ILLUMINATION_DOWN', 'KEY_KBDILLUMUP': 'KEYBOARD_ILLUMINATION_UP',
    'KEY_EJECTCD': 'EJECT', 'KEY_SLEEP': 'SLEEP', 'KEY_WAKEUP': 'WAKE', 'KEY_COMPOSE': 'EMOJI',
    'KEY_MENU': 'MENU', 'KEY_CLEAR': 'CLEAR', 'KEY_SCREENLOCK': 'LOCK',
    'BTN_LEFT': 'MOUSE_LEFT', 'BTN_RIGHT': 'MOUSE_RIGHT', 'BTN_MIDDLE': 'MOUSE_MIDDLE',
    'BTN_SIDE': 'MOUSE_BACK', 'BTN_EXTRA': 'MOUSE_FORWARD', 'BTN_FORWARD': 'MOUSE_SIDE1',
    'BTN_BACK': 'MOUSE_SIDE2', 'BTN_TASK': 'MOUSE_SIDE3',
}

NEVER_FROM_EVDEV = {'MUTE', 'VOLUME_DOWN', 'VOLUME_UP', 'PLAY_PAUSE', 'NEXT_TRACK', 'PREV_TRACK',
                    'MEDIA_PLAY', 'MEDIA_PAUSE', 'MEDIA_STOP'}


class Silence:
    """Capture what the module prints."""

    def __enter__(self):
        self._cm = contextlib.redirect_stdout(io.StringIO())
        self.out = self._cm.__enter__()
        return self

    def __exit__(self, *exc):
        return self._cm.__exit__(*exc)

    def lines(self):
        return self.out.getvalue().splitlines()


# --------------------------------------------------------------------------------------------
# Data model
# --------------------------------------------------------------------------------------------

class DataModelSpec(unittest.TestCase):
    def test_keycode_names_and_order(self):
        self.assertEqual([k.name for k in KeyCode], KEYCODE_ORDER)
        self.assertEqual(len(KEYCODE_ORDER), 165)

    def test_input_event_members(self):
        self.assertEqual([e.name for e in InputEvent],
                         ['KEY_PRESS', 'KEY_RELEASE', 'MOUSE_PRESS', 'MOUSE_RELEASE'])

    def test_generic_modifiers(self):
        self.assertEqual(GENERIC_MODIFIERS, {
            'CTRL': frozenset({K.CTRL_LEFT, K.CTRL_RIGHT}),
            'SHIFT': frozenset({K.SHIFT_LEFT, K.SHIFT_RIGHT}),
            'ALT': frozenset({K.ALT_LEFT, K.ALT_RIGHT}),
            'META': frozenset({K.META_LEFT, K.META_RIGHT}),
        })

    def test_input_backend_is_abstract(self):
        with self.assertRaises(TypeError):
            InputBackend()
        self.assertFalse(InputBackend.reports_activity)
        self.assertIsNone(InputBackend.on_activity)

    def test_importing_the_module_does_not_import_backends(self):
        # A fresh interpreter: importing key_listener must not pull in evdev or pynput.
        import subprocess
        code = ('import sys; sys.path.insert(0, %r); from whisperwriter import key_listener; '
                'print("evdev" in sys.modules, "pynput" in sys.modules)') % os.path.join(REPO, 'src')
        out = subprocess.run([sys.executable, '-c', code], capture_output=True, text=True, timeout=60)
        self.assertEqual(out.stdout.split(), ['False', 'False'], out.stderr)


class ParseKeyNamesSpec(unittest.TestCase):
    def test_generic_and_specific_names_case_insensitive(self):
        keys, unknown = parse_key_names(' Ctrl + Shift + space ')
        self.assertEqual(keys, {GENERIC_MODIFIERS['CTRL'], GENERIC_MODIFIERS['SHIFT'], K.SPACE})
        self.assertEqual(unknown, [])
        self.assertEqual(parse_key_names('ctrl_right'), ({K.CTRL_RIGHT}, []))
        self.assertEqual(parse_key_names('F13'), ({K.F13}, []))
        self.assertEqual(parse_key_names('scroll_lock+META'),
                         ({K.SCROLL_LOCK, GENERIC_MODIFIERS['META']}, []))

    def test_every_keycode_name_round_trips(self):
        for k in KeyCode:
            self.assertEqual(parse_key_names(k.name.lower()), ({k}, []), k)

    def test_unknown_names_are_collected_upper_cased_in_order(self):
        keys, unknown = parse_key_names('ctrl_left+alt+foo+ bar ')
        self.assertEqual(keys, {K.CTRL_LEFT, GENERIC_MODIFIERS['ALT']})
        self.assertEqual(unknown, ['FOO', 'BAR'])

    def test_empty_names(self):
        self.assertEqual(parse_key_names(''), (set(), ['']))
        self.assertEqual(parse_key_names('ctrl+'), ({GENERIC_MODIFIERS['CTRL']}, ['']))
        self.assertEqual(parse_key_names('a++b'), ({K.A, K.B}, ['']))

    def test_duplicates_collapse_and_commas_are_not_separators(self):
        self.assertEqual(parse_key_names('a+A'), ({K.A}, []))
        self.assertEqual(parse_key_names('f13, a')[1], ['F13, A'])


class KeyChordSpec(unittest.TestCase):
    def test_all_keys_must_be_held(self):
        c = KeyChord({K.F13})
        self.assertEqual(c.keys, {K.F13})
        self.assertEqual(c.pressed_keys, set())
        self.assertFalse(c.is_active())
        self.assertTrue(c.update(K.F13, PRESS))
        self.assertTrue(c.update(K.F13, PRESS))        # autorepeat is idempotent
        self.assertFalse(c.update(K.F13, RELEASE))
        self.assertEqual(c.pressed_keys, set())

    def test_generic_modifier_accepts_either_side(self):
        c = KeyChord(parse_key_names('ctrl+shift+space')[0])
        c.update(K.CTRL_RIGHT, PRESS)
        c.update(K.SHIFT_LEFT, PRESS)
        self.assertFalse(c.is_active())
        self.assertTrue(c.update(K.SPACE, PRESS))
        c.update(K.CTRL_RIGHT, RELEASE)
        self.assertFalse(c.is_active())
        self.assertTrue(c.update(K.CTRL_LEFT, PRESS))

    def test_extra_keys_do_not_prevent_activation_and_all_keys_are_tracked(self):
        c = KeyChord({K.A})
        c.update(K.ALT_LEFT, PRESS)
        self.assertTrue(c.update(K.A, PRESS))
        self.assertEqual(c.pressed_keys, {K.ALT_LEFT, K.A})

    def test_release_of_unpressed_key_and_other_event_types_are_harmless(self):
        c = KeyChord({K.A})
        self.assertFalse(c.update(K.B, RELEASE))
        self.assertFalse(c.update(K.A, InputEvent.MOUSE_PRESS))
        self.assertEqual(c.pressed_keys, set())
        c.update(K.A, PRESS)
        self.assertTrue(c.update(K.A, InputEvent.MOUSE_RELEASE))

    def test_quirk_empty_chord_is_always_active(self):
        self.assertTrue(KeyChord(set()).is_active())

    def test_quirk_none_key_is_stored(self):
        c = KeyChord({K.A})
        self.assertFalse(c.update(None, PRESS))
        self.assertEqual(c.pressed_keys, {None})


class AnyKeyChordSpec(unittest.TestCase):
    def test_active_while_any_alternative_is_active(self):
        pedal = KeyChord({K.F13})
        combo = KeyChord(parse_key_names('ctrl+space')[0])
        any_ = AnyKeyChord([pedal, combo])
        self.assertEqual(any_.chords, [pedal, combo])
        self.assertTrue(any_.update(K.F13, PRESS))
        self.assertFalse(any_.update(K.F13, RELEASE))
        any_.update(K.CTRL_LEFT, PRESS)
        self.assertTrue(any_.update(K.SPACE, PRESS))

    def test_every_chord_sees_every_event(self):
        a, b = KeyChord({K.A}), KeyChord({K.B})
        any_ = AnyKeyChord([a, b])
        any_.update(K.A, PRESS)
        any_.update(K.B, PRESS)
        self.assertEqual(a.pressed_keys, {K.A, K.B})
        self.assertEqual(b.pressed_keys, {K.A, K.B})

    def test_no_chords_is_never_active(self):
        self.assertFalse(AnyKeyChord([]).is_active())
        self.assertFalse(AnyKeyChord([]).update(K.A, PRESS))


# --------------------------------------------------------------------------------------------
# KeyListener with fake backends
# --------------------------------------------------------------------------------------------

def fake_backend_class(name, log, available=True, reports=False):
    class Fake(InputBackend):
        reports_activity = reports

        @classmethod
        def is_available(cls):
            return available

        def start(self):
            log.append(('start', name))

        def stop(self):
            log.append(('stop', name))

        def on_input_event(self, event):
            log.append(('unwired-event', name))
    Fake.__name__ = name
    return Fake


class ListenerBase(unittest.TestCase):
    def setUp(self):
        self.log = []
        self.cfg = {'activation_key': 'ctrl+shift+space', 'input_backend': 'auto'}
        self.evdev_available = True
        self.pynput_available = True

        def get(*keys):
            self.log.append(('config', keys))
            return self.cfg[keys[-1]]
        p = mock.patch.object(ConfigManager, 'get_config_value', get)
        p.start()
        self.addCleanup(p.stop)

    def make(self):
        self.Evdev = fake_backend_class('EvdevBackend', self.log, self.evdev_available)
        self.Pynput = fake_backend_class('PynputBackend', self.log, self.pynput_available, True)
        with mock.patch.object(kl, 'EvdevBackend', self.Evdev), \
                mock.patch.object(kl, 'PynputBackend', self.Pynput), Silence() as s:
            listener = KeyListener()
        self.printed = s.lines()
        self.events_log = []
        for name in ('on_activate', 'on_deactivate'):
            listener.add_callback(name, lambda n=name: self.events_log.append(n))
        listener.add_callback('on_activity', lambda *a: self.events_log.append(('activity',) + a))
        return listener

    def feed(self, listener, *events):
        for key, kind in events:
            listener.on_input_event((key, kind))


class ListenerConstructionSpec(ListenerBase):
    def test_auto_prefers_evdev_and_does_not_start_it(self):
        listener = self.make()
        self.assertEqual([type(b).__name__ for b in listener.backends],
                         ['EvdevBackend', 'PynputBackend'])
        self.assertIsInstance(listener.active_backend, self.Evdev)
        self.assertNotIn(('start', 'EvdevBackend'), self.log)
        self.assertEqual(listener.active_backend.on_input_event, listener.on_input_event)
        self.assertEqual(listener.active_backend.on_activity, listener.on_activity)
        self.assertIn(('config', ('recording_options', 'activation_key')), self.log)
        self.assertIn(('config', ('recording_options', 'input_backend')), self.log)
        self.assertIsNone(listener.capture_hook)
        self.assertEqual(set(listener.callbacks), {'on_activate', 'on_deactivate', 'on_activity'})

    def test_auto_without_evdev_uses_pynput(self):
        self.evdev_available = False
        listener = self.make()
        self.assertEqual([type(b).__name__ for b in listener.backends], ['PynputBackend'])
        self.assertIsInstance(listener.active_backend, self.Pynput)

    def test_no_backend_at_all_raises(self):
        self.evdev_available = self.pynput_available = False
        with self.assertRaisesRegex(RuntimeError, 'No supported input backend found'):
            self.make()

    def test_explicit_backend_is_selected_and_started(self):
        self.cfg['input_backend'] = 'pynput'
        listener = self.make()
        self.assertIsInstance(listener.active_backend, self.Pynput)
        self.assertEqual([e for e in self.log if e[0] in ('start', 'stop')], [('start', 'PynputBackend')])
        self.assertEqual(listener.active_backend.on_input_event, listener.on_input_event)

    def test_an_explicit_backend_delivers_chords_before_main_calls_start(self):
        # WhisperWriter #50: both shipped config templates say `input_backend: pynput`, so the
        # listener is live from KeyListener() on -- main.py's own start() call is not the moment
        # keys begin to arrive. main.py therefore has on_activation's state (local_model among
        # it) in place before it builds the listener.
        self.cfg['input_backend'] = 'pynput'
        self.cfg['activation_key'] = 'f13'
        listener = self.make()
        backend = listener.active_backend
        backend.on_input_event((K.F13, PRESS))          # what the started backend's thread does
        self.assertEqual(self.events_log, ['on_activate'])
        self.assertEqual([e for e in self.log if e[0] == 'start'], [('start', 'PynputBackend')])

    def test_unavailable_explicit_backend_falls_back_to_auto(self):
        self.cfg['input_backend'] = 'evdev'
        self.evdev_available = False
        listener = self.make()
        self.assertIsInstance(listener.active_backend, self.Pynput)
        self.assertEqual(self.printed,
                         ["Preferred backend 'evdev' is not available. Falling back to auto selection."])
        self.assertNotIn(('start', 'PynputBackend'), self.log)

    def test_unknown_backend_name_falls_back_to_auto(self):
        self.cfg['input_backend'] = 'xinput'
        listener = self.make()
        self.assertIsInstance(listener.active_backend, self.Evdev)
        self.assertEqual(self.printed, ["Unknown backend 'xinput'. Falling back to auto selection."])

    def test_set_active_backend_switches_stopping_the_old_one(self):
        listener = self.make()
        self.log.clear()
        listener.set_active_backend(self.Pynput)
        self.assertEqual([e for e in self.log if e[0] in ('start', 'stop')],
                         [('stop', 'EvdevBackend'), ('start', 'PynputBackend')])
        self.assertEqual(listener.active_backend.on_activity, listener.on_activity)

    def test_set_active_backend_unavailable_raises(self):
        self.evdev_available = False
        listener = self.make()
        with self.assertRaisesRegex(ValueError, 'Backend EvdevBackend is not available'):
            listener.set_active_backend(self.Evdev)

    def test_update_backend_rereads_config(self):
        listener = self.make()
        self.cfg['input_backend'] = 'pynput'
        with mock.patch.object(kl, 'EvdevBackend', self.Evdev), \
                mock.patch.object(kl, 'PynputBackend', self.Pynput):
            listener.update_backend()
        self.assertIsInstance(listener.active_backend, self.Pynput)
        self.assertIn(('stop', 'EvdevBackend'), self.log)

    def test_quirk_reselecting_auto_neither_stops_nor_starts(self):
        self.cfg['input_backend'] = 'pynput'
        listener = self.make()
        self.cfg['input_backend'] = 'auto'
        self.log.clear()
        listener.update_backend()
        self.assertIsInstance(listener.active_backend, self.Evdev)
        self.assertEqual([e for e in self.log if e[0] in ('start', 'stop')], [])

    def test_start_and_stop_delegate_to_the_active_backend(self):
        listener = self.make()
        self.log.clear()
        listener.start()
        listener.stop()
        self.assertEqual(self.log, [('start', 'EvdevBackend'), ('stop', 'EvdevBackend')])

    def test_start_without_backend_raises_and_stop_is_silent(self):
        listener = self.make()
        listener.active_backend = None
        with self.assertRaisesRegex(RuntimeError, 'No active backend selected'):
            listener.start()
        listener.stop()


class ActivationKeysSpec(ListenerBase):
    def test_single_chord_is_a_key_chord(self):
        listener = self.make()
        self.assertIsInstance(listener.key_chord, KeyChord)
        self.assertEqual(listener.key_chord.keys,
                         {GENERIC_MODIFIERS['CTRL'], GENERIC_MODIFIERS['SHIFT'], K.SPACE})

    def test_comma_separated_alternatives(self):
        self.cfg['activation_key'] = 'f13, ctrl+shift+space , '
        listener = self.make()
        self.assertIsInstance(listener.key_chord, AnyKeyChord)
        self.assertEqual([c.keys for c in listener.key_chord.chords],
                         [{K.F13}, {GENERIC_MODIFIERS['CTRL'], GENERIC_MODIFIERS['SHIFT'], K.SPACE}])

    def test_blank_setting_never_activates(self):
        self.cfg['activation_key'] = ' , '
        listener = self.make()
        self.assertIsInstance(listener.key_chord, AnyKeyChord)
        self.assertEqual(listener.key_chord.chords, [])
        self.feed(listener, (K.A, PRESS))
        self.assertEqual(self.events_log, [])

    def test_parse_key_combination_prints_unknown_names(self):
        listener = self.make()
        with Silence() as s:
            keys = listener.parse_key_combination('ctrl+bogus+')
        self.assertEqual(keys, {GENERIC_MODIFIERS['CTRL']})
        self.assertEqual(s.lines(), ['Unknown key: BOGUS', 'Unknown key: '])

    def test_quirk_unknown_names_are_dropped_from_the_chord(self):
        self.cfg['activation_key'] = 'ctrl+bogus'
        listener = self.make()
        self.assertEqual(self.printed, ['Unknown key: BOGUS'])
        self.feed(listener, (K.CTRL_LEFT, PRESS))
        self.assertEqual(self.events_log, ['on_activate'])

    def test_quirk_entirely_unknown_chord_is_always_active(self):
        self.cfg['activation_key'] = 'bogus'
        listener = self.make()
        self.feed(listener, (K.A, PRESS), (K.A, RELEASE))
        self.assertEqual(self.events_log, [])          # active from the start: no transition
        listener.on_activity('key', K.A, True)         # (#353: but A is no key of it)
        self.assertEqual(self.events_log, [('activity', 'key', K.A, True, False)])

    def test_update_activation_keys_reloads_with_nothing_held(self):
        listener = self.make()
        self.feed(listener, (K.CTRL_LEFT, PRESS))
        self.cfg['activation_key'] = 'f13'
        listener.update_activation_keys()
        self.assertEqual(listener.key_chord.keys, {K.F13})
        self.assertEqual(listener.key_chord.pressed_keys, set())

    def test_set_activation_keys(self):
        listener = self.make()
        listener.set_activation_keys({K.F9})
        self.assertIsInstance(listener.key_chord, KeyChord)
        self.feed(listener, (K.F9, PRESS))
        self.assertEqual(self.events_log, ['on_activate'])


class ListenerEventsSpec(ListenerBase):
    def test_activate_on_completion_deactivate_on_first_release(self):
        listener = self.make()
        self.feed(listener, (K.CTRL_LEFT, PRESS), (K.SHIFT_RIGHT, PRESS))
        self.assertEqual(self.events_log, [])
        self.feed(listener, (K.SPACE, PRESS))
        self.assertEqual(self.events_log, ['on_activate'])
        self.feed(listener, (K.SPACE, PRESS), (K.ALT_LEFT, PRESS))     # repeat / extra key
        self.assertEqual(self.events_log, ['on_activate'])
        self.feed(listener, (K.SHIFT_RIGHT, RELEASE))
        self.assertEqual(self.events_log, ['on_activate', 'on_deactivate'])
        self.feed(listener, (K.SPACE, RELEASE), (K.CTRL_LEFT, RELEASE))
        self.assertEqual(self.events_log, ['on_activate', 'on_deactivate'])

    def test_switching_between_alternatives_while_held_is_no_transition(self):
        self.cfg['activation_key'] = 'f13,f14'
        listener = self.make()
        self.feed(listener, (K.F13, PRESS), (K.F14, PRESS), (K.F13, RELEASE))
        self.assertEqual(self.events_log, ['on_activate'])
        self.feed(listener, (K.F14, RELEASE))
        self.assertEqual(self.events_log, ['on_activate', 'on_deactivate'])

    def test_callbacks_run_in_registration_order_without_arguments(self):
        listener = self.make()
        order = []
        listener.add_callback('on_activate', lambda: order.append(1))
        listener.add_callback('on_activate', lambda: order.append(2))
        listener.set_activation_keys({K.A})
        self.feed(listener, (K.A, PRESS))
        self.assertEqual(order, [1, 2])

    def test_unknown_callback_names_are_ignored(self):
        listener = self.make()
        listener.add_callback('on_whatever', lambda: None)
        self.assertNotIn('on_whatever', listener.callbacks)

    def test_events_are_ignored_without_an_active_backend(self):
        listener = self.make()
        listener.active_backend = None
        listener.set_activation_keys({K.A})
        self.feed(listener, (K.A, PRESS))
        self.assertEqual(self.events_log, [])
        self.assertEqual(listener.key_chord.pressed_keys, set())

    def test_events_are_ignored_without_a_chord(self):
        listener = self.make()
        listener.key_chord = None
        self.feed(listener, (K.A, PRESS))
        self.assertEqual(self.events_log, [])

    def test_quirk_callback_exceptions_propagate(self):
        listener = self.make()
        listener.set_activation_keys({K.A})
        listener.add_callback('on_activate', mock.Mock(side_effect=RuntimeError('boom')))
        with self.assertRaises(RuntimeError):
            self.feed(listener, (K.A, PRESS))

    def test_activity_carries_whether_the_chord_is_held(self):
        listener = self.make()
        listener.set_activation_keys({K.F13})
        self.events_log.clear()
        for key, kind, is_press in ((K.F13, PRESS, True), (K.F13, RELEASE, False),
                                    (None, PRESS, True)):
            if key is not None:
                listener.on_input_event((key, kind))
            listener.on_activity('key', key, is_press)
        listener.on_activity('mouse', K.MOUSE_LEFT, True)
        self.assertEqual(self.events_log, [
            'on_activate', ('activity', 'key', K.F13, True, True),
            'on_deactivate', ('activity', 'key', K.F13, False, False),
            ('activity', 'key', None, True, False),
            ('activity', 'mouse', K.MOUSE_LEFT, True, False)])

    def test_only_a_key_of_the_chord_is_part_of_the_activation(self):
        listener = self.make()
        listener.set_activation_keys({GENERIC_MODIFIERS['CTRL']})
        self.events_log.clear()
        for key in (K.CTRL_RIGHT, K.A, K.CTRL_LEFT):
            listener.on_input_event((key, PRESS))
            listener.on_activity('key', key, True)
        self.assertEqual(self.events_log, [
            'on_activate', ('activity', 'key', K.CTRL_RIGHT, True, True), ('activity', 'key', K.A, True, False),
            ('activity', 'key', K.CTRL_LEFT, True, True)])

    def test_activity_without_a_chord_is_not_activation(self):
        listener = self.make()
        listener.key_chord = None
        listener.on_activity('key', K.A, True)
        self.assertEqual(self.events_log, [('activity', 'key', K.A, True, False)])


class CaptureHookSpec(ListenerBase):
    def test_capture_hook_takes_every_event_and_suspends_the_chord(self):
        listener = self.make()
        listener.set_activation_keys({K.F13})
        seen = []
        listener.capture_hook = lambda key, kind: seen.append((key, kind))
        self.feed(listener, (K.F13, PRESS), (K.F13, RELEASE), (K.MOUSE_LEFT, PRESS))
        self.assertEqual(seen, [(K.F13, PRESS), (K.F13, RELEASE), (K.MOUSE_LEFT, PRESS)])
        self.assertEqual(self.events_log, [])
        self.assertEqual(listener.key_chord.pressed_keys, set())
        listener.capture_hook = None
        self.feed(listener, (K.F13, PRESS))
        self.assertEqual(self.events_log, ['on_activate'])

    def test_capture_hook_works_without_a_backend_and_does_not_touch_activity(self):
        listener = self.make()
        listener.active_backend = None
        seen = []
        listener.capture_hook = lambda key, kind: seen.append(key)
        self.feed(listener, (K.A, PRESS))
        self.assertEqual(seen, [K.A])
        listener.on_activity('key', K.A, True)
        self.assertEqual(self.events_log, [('activity', 'key', K.A, True, False)])

    def test_capture_hook_class_default_is_none(self):
        self.assertIsNone(KeyListener.capture_hook)


# --------------------------------------------------------------------------------------------
# EvdevBackend (Linux; fake devices, real reader thread)
# --------------------------------------------------------------------------------------------

class FakeDevice:
    def __init__(self, path):
        self.path = path
        self._r, self._w = os.pipe()
        self._queue = []
        self.closed = False
        self.lock = threading.Lock()

    def fileno(self):
        return self._r

    def push(self, item):
        """item: a list of evdev events, or an exception to raise from read()."""
        with self.lock:
            self._queue.append(item)
        os.write(self._w, b'x')

    def read(self):
        os.read(self._r, 1)
        with self.lock:
            item = self._queue.pop(0)
        if isinstance(item, BaseException):
            raise item
        return iter(item)

    def close(self):
        if not self.closed:
            self.closed = True

    def release_fds(self):
        for fd in (self._r, self._w):
            try:
                os.close(fd)
            except OSError:
                pass


def ev(code_name, value, etype=None):
    code = getattr(evdev.ecodes, code_name)
    return evdev.InputEvent(0, 0, evdev.ecodes.EV_KEY if etype is None else etype, code, value)


@unittest.skipIf(evdev is None, 'python-evdev not importable (Linux only)')
class EvdevBackendSpec(unittest.TestCase):
    def setUp(self):
        self.devices = {p: FakeDevice(p) for p in ('/dev/input/event0', '/dev/input/event1')}
        self.handlers = {}
        # what the app had before start(); signal.signal answers with it, as the real one does
        self.before = {signal.SIGTERM: signal.SIG_DFL, signal.SIGINT: signal.default_int_handler}
        self.raised = []
        self.received = []
        self.cond = threading.Condition()
        patches = [
            mock.patch.object(evdev, 'list_devices', lambda: list(self.devices)),
            mock.patch.object(evdev, 'InputDevice', lambda path: self.devices[path]),
            mock.patch.object(signal, 'signal', self.fake_signal),
            # #180: the handler sends the signal again once the backend has stopped
            mock.patch.object(signal, 'raise_signal', self.raised.append),
        ]
        for p in patches:
            p.start()
            self.addCleanup(p.stop)
        self.backend = kl.EvdevBackend()
        self.backend.on_input_event = self.on_event
        self.addCleanup(self.cleanup)

    def fake_signal(self, sig, handler):
        previous = self.handlers.get(sig, self.before.get(sig))
        self.handlers[sig] = handler
        return previous

    def cleanup(self):
        with Silence():
            self.backend.stop()
        for d in self.devices.values():
            d.release_fds()

    def on_event(self, event):
        with self.cond:
            self.received.append(event)
            self.cond.notify_all()

    def wait_for(self, n, timeout=20.0):
        deadline = time.monotonic() + timeout
        with self.cond:
            while len(self.received) < n:
                left = deadline - time.monotonic()
                if left <= 0:
                    break
                self.cond.wait(left)
        return list(self.received)

    def start(self):
        with Silence() as s:
            self.backend.start()
        return s

    def test_class_facts(self):
        self.assertTrue(kl.EvdevBackend.is_available())
        self.assertFalse(kl.EvdevBackend.reports_activity)

    def test_is_available_false_without_evdev(self):
        with mock.patch.dict(sys.modules, {'evdev': None}):
            self.assertFalse(kl.EvdevBackend.is_available())

    def test_construction_and_stop_before_start_are_harmless(self):
        b = kl.EvdevBackend()
        b.stop()
        b.stop()

    def test_press_hold_release_from_any_device(self):
        self.start()
        dev0, dev1 = self.devices.values()
        dev0.push([ev('KEY_F13', 1), ev('KEY_F13', 2)])
        dev1.push([ev('KEY_F13', 0)])
        got = self.wait_for(3)
        self.assertEqual(sorted(got[:2], key=lambda e: e[1].value), [(K.F13, PRESS), (K.F13, PRESS)])
        self.assertEqual(got[2], (K.F13, RELEASE))

    def test_unmapped_codes_and_non_key_events_are_dropped(self):
        self.start()
        dev0 = self.devices['/dev/input/event0']
        dev0.push([ev('KEY_PROG1', 1), ev('REL_X', 5, etype=evdev.ecodes.EV_REL),
                   ev('KEY_A', 1)])
        self.assertEqual(self.wait_for(1), [(K.A, PRESS)])
        time.sleep(0.2)
        self.assertEqual(self.received, [(K.A, PRESS)])

    def test_mouse_buttons_arrive_as_key_events(self):
        self.start()
        self.devices['/dev/input/event0'].push([ev('BTN_LEFT', 1), ev('BTN_LEFT', 0)])
        self.assertEqual(self.wait_for(2), [(K.MOUSE_LEFT, PRESS), (K.MOUSE_LEFT, RELEASE)])

    def test_complete_key_map(self):
        self.start()
        names = list(EVDEV_MAP)
        self.devices['/dev/input/event0'].push([ev(n, 1) for n in names])
        got = self.wait_for(len(names))
        self.assertEqual([k.name for k, _ in got], [EVDEV_MAP[n] for n in names])
        self.assertEqual(set(k.name for k in KeyCode) - set(EVDEV_MAP.values()), NEVER_FROM_EVDEV)

    def test_activity_is_never_reported(self):
        activity = []
        self.backend.on_activity = lambda *a: activity.append(a)
        self.start()
        self.devices['/dev/input/event0'].push([ev('KEY_A', 1)])
        self.wait_for(1)
        self.assertEqual(activity, [])

    def test_vanished_device_is_removed_others_keep_working(self):
        self.start()
        dev0, dev1 = self.devices.values()
        with Silence() as s:
            dev0.push(OSError(errno.ENODEV, 'No such device'))
            assert_within(self, lambda: dev0 not in self.backend.devices,
                          'the backend to drop the device that vanished', pump=sleep_pump)
            dev1.push([ev('KEY_B', 1)])
            self.assertEqual(self.wait_for(1), [(K.B, PRESS)])
        self.assertIn('Device /dev/input/event0 is no longer available. Removing it.', s.lines())
        self.assertNotIn(dev0, self.backend.devices)

    def test_eagain_is_silent_and_other_errors_keep_the_device(self):
        self.start()
        dev0 = self.devices['/dev/input/event0']
        with Silence() as s:
            dev0.push(BlockingIOError(errno.EAGAIN, 'again'))
            dev0.push(OSError(errno.EIO, 'io'))
            dev0.push([ev('KEY_C', 1)])
            self.assertEqual(self.wait_for(1), [(K.C, PRESS)])
        lines = s.lines()
        self.assertEqual(len(lines), 1, lines)
        self.assertTrue(lines[0].startswith('Unexpected error reading device: '))

    def test_start_installs_sigterm_and_sigint_handlers_that_stop(self):
        self.start()
        self.assertEqual(set(self.handlers), {signal.SIGTERM, signal.SIGINT})
        thread_alive = [t for t in threading.enumerate() if t is not threading.current_thread()]
        self.assertTrue(thread_alive)
        with Silence() as s:
            self.handlers[signal.SIGTERM](signal.SIGTERM, None)
        self.assertEqual(s.lines()[0], 'Received termination signal. Stopping evdev backend...')
        self.assertTrue(all(d.closed for d in self.devices.values()))
        self.assertEqual(self.backend.devices, [])

    def test_after_stopping_the_signal_does_what_it_did_before_start(self):
        # #180: the handler used to swallow SIGTERM, and the program never ended (measured in
        # tools/gnome-test: still running 30 s after the window manager's SIGTERM)
        self.start()
        for sig in (signal.SIGTERM, signal.SIGINT):
            with Silence():
                self.handlers[sig](sig, None)
            self.assertIs(self.handlers[sig], self.before[sig])
            self.assertEqual(self.raised[-1], sig)
        self.assertEqual(self.raised, [signal.SIGTERM, signal.SIGINT])

    def test_stop_ends_the_thread_and_closes_devices(self):
        before = set(threading.enumerate())
        self.start()
        started = set(threading.enumerate()) - before
        self.assertEqual(len(started), 1)
        reader = started.pop()
        self.assertFalse(reader.daemon)
        self.backend.stop()
        self.assertFalse(reader.is_alive())
        self.assertTrue(all(d.closed for d in self.devices.values()))
        self.backend.stop()  # twice is fine


# --------------------------------------------------------------------------------------------
# PynputBackend (fake pynput listeners, real pynput key objects)
# --------------------------------------------------------------------------------------------

class FakeListener:
    instances = []

    def __init__(self, **callbacks):
        self.callbacks = callbacks
        self.log = []
        FakeListener.instances.append(self)

    def start(self):
        self.log.append('start')

    def wait(self):
        self.log.append('wait')

    def stop(self):
        self.log.append('stop')


class PynputBackendSpec(unittest.TestCase):
    def setUp(self):
        from pynput import keyboard, mouse
        self.keyboard, self.mouse = keyboard, mouse
        FakeListener.instances = []
        for p in (mock.patch.object(keyboard, 'Listener', FakeListener),
                  mock.patch.object(mouse, 'Listener', FakeListener)):
            p.start()
            self.addCleanup(p.stop)
        self.events, self.activity = [], []
        self.backend = kl.PynputBackend()
        self.backend.on_input_event = self.events.append
        self.backend.on_activity = lambda *a, **where: self.activity.append((*a, where) if where else a)
        self.backend.start()
        self.kb, self.ms = FakeListener.instances[-2:]

    def press(self, key):
        self.kb.callbacks['on_press'](key)

    def release(self, key):
        self.kb.callbacks['on_release'](key)

    def click(self, button, pressed):
        self.ms.callbacks['on_click'](10, 20, button, pressed)

    def test_class_facts(self):
        self.assertTrue(kl.PynputBackend.is_available())
        self.assertTrue(kl.PynputBackend.reports_activity)
        with mock.patch.dict(sys.modules, {'pynput': None}):
            self.assertFalse(kl.PynputBackend.is_available())

    def test_start_creates_starts_and_waits_for_two_listeners(self):
        self.assertEqual(set(self.kb.callbacks), {'on_press', 'on_release'})
        self.assertEqual(set(self.ms.callbacks), {'on_click'})
        for listener in (self.kb, self.ms):
            self.assertEqual(listener.log, ['start', 'wait'])

    def test_restart_replaces_listeners_stopping_old_ones_after_new_ones_wait(self):
        old_kb, old_ms = self.kb, self.ms
        order = []
        for l, name in ((old_kb, 'old-kb'), (old_ms, 'old-ms')):
            l.stop = lambda n=name: order.append(('stop', n))
        orig_wait = FakeListener.wait

        def wait(listener):
            order.append(('wait', 'new'))
            orig_wait(listener)
        with mock.patch.object(FakeListener, 'wait', wait):
            self.backend.start()
        new_kb, new_ms = FakeListener.instances[-2:]
        self.assertIsNot(new_kb, old_kb)
        self.assertEqual(order, [('wait', 'new'), ('wait', 'new'), ('stop', 'old-kb'), ('stop', 'old-ms')])

    def test_a_listener_that_never_gets_ready_does_not_hang_start_forever(self):
        def never(listener):
            threading.Event().wait(10)
        with mock.patch.object(FakeListener, 'wait', never):
            t0 = time.monotonic()
            self.backend.start()
            elapsed = time.monotonic() - t0
        self.assertLess(elapsed, 6.0)          # bounded: about 2 s per listener
        self.assertGreater(elapsed, 1.5)

    def test_stop_stops_both_and_is_repeatable(self):
        self.backend.stop()
        self.assertEqual(self.kb.log[-1], 'stop')
        self.assertEqual(self.ms.log[-1], 'stop')
        self.backend.stop()
        self.assertEqual(self.kb.log.count('stop'), 1)
        kl.PynputBackend().stop()   # never started

    def test_mapped_key_press_and_release_then_activity(self):
        order = []
        self.backend.on_input_event = lambda e: order.append(('event', e))
        self.backend.on_activity = lambda *a: order.append(('activity',) + a)
        self.press(self.keyboard.Key.f13)
        self.release(self.keyboard.Key.f13)
        self.assertEqual(order, [('event', (K.F13, PRESS)), ('activity', 'key', K.F13, True),
                                 ('event', (K.F13, RELEASE)), ('activity', 'key', K.F13, False)])

    def test_unmapped_key_is_not_an_event_but_is_activity(self):
        self.press(self.keyboard.KeyCode.from_char('é'))
        self.press(self.keyboard.KeyCode.from_char('A'))     # upper case is unmapped
        self.assertEqual(self.events, [])
        self.assertEqual(self.activity, [('key', None, True), ('key', None, True)])

    def test_mouse_clicks(self):
        self.click(self.mouse.Button.left, True)
        self.click(self.mouse.Button.left, False)
        self.click(self.mouse.Button.button8, True)
        self.assertEqual(self.events, [(K.MOUSE_LEFT, PRESS), (K.MOUSE_LEFT, RELEASE),
                                       (None, PRESS)])     # quirk: unmapped button delivered
        self.assertEqual([each[:3] for each in self.activity], [
            ('mouse', K.MOUSE_LEFT, True), ('mouse', K.MOUSE_LEFT, False), ('mouse', None, True)])
        self.assertTrue(all(set(each[3]) == {'point'} for each in self.activity))      # #343

    def test_activity_errors_are_printed_and_swallowed(self):
        self.backend.on_activity = mock.Mock(side_effect=RuntimeError('boom'))
        with Silence() as s:
            self.press(self.keyboard.Key.f13)
            self.click(self.mouse.Button.left, True)
        self.assertEqual(s.lines(), ["activity callback failed: RuntimeError('boom')"] * 2)
        self.assertEqual(self.events, [(K.F13, PRESS), (K.MOUSE_LEFT, PRESS)])

    def test_no_activity_callback_is_fine(self):
        self.backend.on_activity = None
        self.press(self.keyboard.Key.f13)
        self.assertEqual(self.events, [(K.F13, PRESS)])

    def test_quirk_event_handler_exceptions_propagate(self):
        self.backend.on_input_event = mock.Mock(side_effect=RuntimeError('boom'))
        with self.assertRaises(RuntimeError):
            self.press(self.keyboard.Key.f13)

    def test_key_map(self):
        kb, ms = self.keyboard, self.mouse
        Key, KC = kb.Key, kb.KeyCode
        expected = {
            Key.ctrl_l: K.CTRL_LEFT, Key.ctrl_r: K.CTRL_RIGHT, Key.shift_l: K.SHIFT_LEFT,
            Key.shift_r: K.SHIFT_RIGHT, Key.alt_l: K.ALT_LEFT, Key.alt_r: K.ALT_RIGHT,
            Key.alt_gr: K.ALT_RIGHT, Key.cmd_l: K.META_LEFT, Key.cmd_r: K.META_RIGHT,
            KC.from_vk(0x1008FF81): K.F13,
            Key.space: K.SPACE, Key.enter: K.ENTER, Key.tab: K.TAB, Key.backspace: K.BACKSPACE,
            Key.esc: K.ESC, Key.insert: K.INSERT, Key.delete: K.DELETE, Key.home: K.HOME,
            Key.end: K.END, Key.page_up: K.PAGE_UP, Key.page_down: K.PAGE_DOWN,
            Key.caps_lock: K.CAPS_LOCK, Key.num_lock: K.NUM_LOCK, Key.scroll_lock: K.SCROLL_LOCK,
            Key.pause: K.PAUSE, Key.print_screen: K.PRINT_SCREEN,
            Key.up: K.UP, Key.down: K.DOWN, Key.left: K.LEFT, Key.right: K.RIGHT,
            KC.from_vk(107): K.NUMPAD_ADD, KC.from_vk(109): K.NUMPAD_SUBTRACT,
            KC.from_vk(106): K.NUMPAD_MULTIPLY, KC.from_vk(111): K.NUMPAD_DIVIDE,
            KC.from_vk(110): K.NUMPAD_DECIMAL,
            Key.media_volume_mute: K.AUDIO_MUTE, Key.media_volume_down: K.AUDIO_VOLUME_DOWN,
            Key.media_volume_up: K.AUDIO_VOLUME_UP, Key.media_play_pause: K.MEDIA_PLAY_PAUSE,
            Key.media_next: K.MEDIA_NEXT, Key.media_previous: K.MEDIA_PREVIOUS,
        }
        expected.update({getattr(Key, f'f{i}'): KeyCode[f'F{i}'] for i in range(1, 21)})
        expected.update({KC.from_char(d): KeyCode[n] for d, n in zip('1234567890', KEYCODE_ORDER[32:42])})
        expected.update({KC.from_char(c): KeyCode[c.upper()] for c in 'abcdefghijklmnopqrstuvwxyz'})
        expected.update({KC.from_vk(96 + i): KeyCode[f'NUMPAD_{i}'] for i in range(10)})
        expected.update({KC.from_char(c): KeyCode[n] for c, n in zip(
            "-=[];'`\\,./", ['MINUS', 'EQUALS', 'LEFT_BRACKET', 'RIGHT_BRACKET', 'SEMICOLON',
                             'QUOTE', 'BACKQUOTE', 'BACKSLASH', 'COMMA', 'PERIOD', 'SLASH'])})
        for key, code in expected.items():
            self.events.clear()
            self.press(key)
            self.assertEqual(self.events, [(code, PRESS)], key)
        for button, code in ((ms.Button.left, K.MOUSE_LEFT), (ms.Button.right, K.MOUSE_RIGHT),
                             (ms.Button.middle, K.MOUSE_MIDDLE)):
            self.events.clear()
            self.click(button, True)
            self.assertEqual(self.events, [(code, PRESS)], button)
        # nothing else: an unlisted key is unmapped
        for key in (Key.f21 if hasattr(Key, 'f21') else KC.from_char('§'), Key.menu, KC.from_char('A')):
            self.events.clear()
            self.press(key)
            self.assertEqual(self.events, [], key)


class PynputWindowsVkFallbackSpec(unittest.TestCase):
    """WhisperWriter #78: on Windows pynput reports a control character while Ctrl is held
    (Ctrl+/ is '\\x1f', Ctrl+A '\\x01') and the shifted character for Shift+letter; the key is
    then found by its virtual-key number. Fake pynput KeyCode objects carry (char, vk)."""

    PLATFORM = 'win32'

    def setUp(self):
        from pynput import keyboard, mouse
        self.keyboard = keyboard
        FakeListener.instances = []
        for p in (mock.patch.object(keyboard, 'Listener', FakeListener),
                  mock.patch.object(mouse, 'Listener', FakeListener)):
            p.start()
            self.addCleanup(p.stop)
        self.events = []
        self.backend = kl.PynputBackend(platform=self.PLATFORM)
        self.backend.on_input_event = self.events.append
        self.backend.start()
        self.kb = FakeListener.instances[-2]

    def press(self, char, vk):
        self.kb.callbacks['on_press'](self.keyboard.KeyCode(vk=vk, char=char))

    def mapped(self, char, vk):
        self.events.clear()
        self.press(char, vk)
        return [code for code, _ in self.events]

    def test_ctrl_slash_is_slash(self):
        self.assertEqual(self.mapped('\x1f', 0xBF), [K.SLASH])

    def test_ctrl_letter_is_the_letter(self):
        self.assertEqual(self.mapped('\x01', 0x41), [K.A])

    def test_shift_letter_is_the_letter(self):
        self.assertEqual(self.mapped('A', 0x41), [K.A])

    def test_every_vk_in_the_table(self):
        names = {0xBA: K.SEMICOLON, 0xBB: K.EQUALS, 0xBC: K.COMMA, 0xBD: K.MINUS,
                 0xBE: K.PERIOD, 0xBF: K.SLASH, 0xC0: K.BACKQUOTE, 0xDB: K.LEFT_BRACKET,
                 0xDC: K.BACKSLASH, 0xDD: K.RIGHT_BRACKET, 0xDE: K.QUOTE}
        names.update({0x30 + n: KeyCode[w] for n, w in enumerate(
            'ZERO ONE TWO THREE FOUR FIVE SIX SEVEN EIGHT NINE'.split())})
        names.update({vk: KeyCode[chr(vk)] for vk in range(0x41, 0x5B)})
        for vk, code in names.items():
            self.assertEqual(self.mapped('\x00', vk), [code], hex(vk))

    def test_the_vk_table_agrees_with_the_character_map(self):
        # The same key reached by its character and by its virtual-key number must agree.
        for char, vk in zip("-=[];'`\\,./", (0xBD, 0xBB, 0xDB, 0xDD, 0xBA, 0xDE, 0xC0, 0xDC,
                                              0xBC, 0xBE, 0xBF)):
            self.assertEqual(self.mapped('\x00', vk), self.mapped(char, 0x00), char)
            self.assertEqual(len(self.mapped(char, 0x00)), 1, char)

    def test_a_direct_hit_wins_over_the_vk(self):
        # A character that maps is used as it is, whatever the vk says.
        self.assertEqual(self.mapped('a', 0x42), [K.A])

    def test_the_numpad_keeps_its_own_numbers(self):
        self.events.clear()
        self.kb.callbacks['on_press'](self.keyboard.KeyCode.from_vk(96))
        self.assertEqual(self.events, [(K.NUMPAD_0, PRESS)])

    def test_unrelated_vks_and_keys_without_a_vk_stay_unmapped(self):
        self.assertEqual(self.mapped('\x00', 0x07), [])
        self.assertEqual(self.mapped('é', 0x100), [])
        self.events.clear()
        self.kb.callbacks['on_press'](self.keyboard.KeyCode.from_char('A'))   # no vk at all
        self.assertEqual(self.events, [])
        self.kb.callbacks['on_press'](self.keyboard.Key.menu)                  # a Key member
        self.assertEqual(self.events, [])

    def test_a_configured_ctrl_slash_activates_on_the_ctrl_event_sequence(self):
        chord = KeyChord(parse_key_names('ctrl+slash')[0])
        state = []

        def feed(code_event):
            state.append(chord.update(*code_event))
        self.backend.on_input_event = feed
        self.kb.callbacks['on_press'](self.keyboard.Key.ctrl_l)
        self.press('\x1f', 0xBF)
        self.kb.callbacks['on_release'](self.keyboard.KeyCode(vk=0xBF, char='\x1f'))
        self.assertEqual(state, [False, True, False])

    def test_capture_of_ctrl_slash_round_trips_to_the_config_string(self):
        from whisperwriter.key_capture import ChordRecorder, chord_name
        recorder = ChordRecorder()
        self.backend.on_input_event = lambda ev: (recorder.press(ev[0]) if ev[1] == PRESS
                                                  else recorder.release(ev[0]))
        self.kb.callbacks['on_press'](self.keyboard.Key.ctrl_l)
        self.press('\x1f', 0xBF)
        self.kb.callbacks['on_release'](self.keyboard.KeyCode(vk=0xBF, char='\x1f'))
        self.kb.callbacks['on_release'](self.keyboard.Key.ctrl_l)
        self.assertTrue(recorder.done)
        name = chord_name(recorder.largest)
        # #7: the side actually pressed is kept in every chord (was the side-less 'ctrl+slash')
        self.assertEqual(name, 'ctrl_left+slash')
        keys, unknown = parse_key_names(name)
        self.assertEqual((keys, unknown), ({K.CTRL_LEFT, K.SLASH}, []))


class PynputNonWindowsUnchangedSpec(PynputWindowsVkFallbackSpec):
    """The same fake events on another platform keep the old behaviour: no vk fallback.

    Only the fixture is inherited; every test of the Windows class is replaced below.
    """

    PLATFORM = 'linux'

    def test_the_same_events_stay_unmapped(self):
        for char, vk in (('\x1f', 0xBF), ('\x01', 0x41), ('A', 0x41), ('\x00', 0x30)):
            self.assertEqual(self.mapped(char, vk), [], (char, vk))

    def test_plain_characters_still_map(self):
        self.assertEqual(self.mapped('/', 0xBF), [K.SLASH])
        self.assertEqual(self.mapped('a', 0x41), [K.A])

    test_ctrl_slash_is_slash = test_ctrl_letter_is_the_letter = test_shift_letter_is_the_letter = None
    test_every_vk_in_the_table = test_the_vk_table_agrees_with_the_character_map = None
    test_a_direct_hit_wins_over_the_vk = test_the_numpad_keeps_its_own_numbers = None
    test_unrelated_vks_and_keys_without_a_vk_stay_unmapped = None
    test_a_configured_ctrl_slash_activates_on_the_ctrl_event_sequence = None
    test_capture_of_ctrl_slash_round_trips_to_the_config_string = None


if __name__ == '__main__':
    unittest.main()
