# Copyright 2026 Iblis Lin <iblis@apache.org>
# SPDX-License-Identifier: Apache-2.0
"""
Recording a hotkey for the settings window with the app's own key-listener backend.

Qt's key-sequence widget cannot tell left from right modifiers and has no name for F13, so
the settings window records through the same backend that later listens for the hotkey; the
names it produces are therefore exactly the config format (`ctrl_right`, `f13`,
`scroll_lock`, `ctrl+shift+space`).

- ChordRecorder: the pure "largest set held at once" logic. Keys are pressed and released;
  the recording finishes when every key is up, keeping the largest set that was ever held
  together, so a lone right Ctrl, a foot pedal's F13 and Ctrl+Shift+Space are all capturable.
- chord_name / win_hotkey_name: turn a recorded set into the activation_key format, or into
  correction_popup.hotkey's Windows format (`win+q`).
- ListenerCaptureSource: routes a live KeyListener's events to a recorder (on the backend's
  thread) and suspends the live hotkeys meanwhile.
"""
from whisperwriter.i18n import QT_TRANSLATE_NOOP, translate
from whisperwriter.key_listener import KeyCode, parse_key_names

# Display / storage order of modifiers, matching the shipped default 'ctrl+shift+space'
# (sided: ctrl_left+shift_left+space).
_MODIFIER_ORDER = ('CTRL', 'SHIFT', 'ALT', 'META')
_SIDED = {
    KeyCode.CTRL_LEFT: 'CTRL', KeyCode.CTRL_RIGHT: 'CTRL',
    KeyCode.SHIFT_LEFT: 'SHIFT', KeyCode.SHIFT_RIGHT: 'SHIFT',
    KeyCode.ALT_LEFT: 'ALT', KeyCode.ALT_RIGHT: 'ALT',
    KeyCode.META_LEFT: 'META', KeyCode.META_RIGHT: 'META',
}
_MOUSE = {k for k in KeyCode if k.name.startswith('MOUSE_')}
_KEY_ORDER = {k: i for i, k in enumerate(KeyCode)}


class ChordRecorder:
    """Feed press/release events; `done` turns True when all keys are up again."""

    def __init__(self):
        self.held = set()
        self.largest = frozenset()
        self.done = False

    def press(self, key):
        if self.done or key in _MOUSE:
            return
        self.held.add(key)
        if len(self.held) > len(self.largest):
            self.largest = frozenset(self.held)

    def release(self, key):
        if self.done or key not in self.held:
            return        # e.g. the release of the key that started the recording
        self.held.discard(key)
        if not self.held and self.largest:
            self.done = True

    def current(self):
        """What to show while recording: the keys held now, else the largest so far."""
        return frozenset(self.held) or self.largest


def chord_name(keys):
    """A recorded key set in the activation_key format.

    Every modifier keeps the side that was pressed, alone or with other keys (#7, user
    2026-12-09): right Ctrl+/ is 'ctrl_right+slash', left Ctrl+Shift+Space is
    'ctrl_left+shift_left+space'. Someone who wants either side records a second chord. The
    side-less form ('ctrl+shift+space') is no longer written, but the parser still reads it
    (either side), so stored configs keep working unchanged.
    """
    keys = [k for k in keys if k not in _MOUSE]
    modifiers = sorted((k for k in keys if k in _SIDED),
                       key=lambda k: (_MODIFIER_ORDER.index(_SIDED[k]), _KEY_ORDER[k]))
    others = sorted((k for k in keys if k not in _SIDED), key=_KEY_ORDER.get)
    return '+'.join(k.name.lower() for k in modifiers + others)


_DIGITS = {KeyCode.ZERO: '0', KeyCode.ONE: '1', KeyCode.TWO: '2', KeyCode.THREE: '3',
           KeyCode.FOUR: '4', KeyCode.FIVE: '5', KeyCode.SIX: '6', KeyCode.SEVEN: '7',
           KeyCode.EIGHT: '8', KeyCode.NINE: '9'}
_WIN_MODIFIER = {'CTRL': 'ctrl', 'ALT': 'alt', 'SHIFT': 'shift', 'META': 'win'}
_WIN_ORDER = ('ctrl', 'alt', 'shift', 'win')    # win_hotkey.display_hotkey's order


def win_hotkey_name(keys):
    """A recorded key set in correction_popup.hotkey's format ('win+q', 'ctrl+alt+f9'), or
    the activation-key name of what was pressed when it has no such form (the caller
    validates with win_hotkey.parse_hotkey and shows why)."""
    keys = [k for k in keys if k not in _MOUSE]
    mods = sorted({_WIN_MODIFIER[_SIDED[k]] for k in keys if k in _SIDED}, key=_WIN_ORDER.index)
    rest = []
    for k in sorted((k for k in keys if k not in _SIDED), key=_KEY_ORDER.get):
        if len(k.name) == 1:
            rest.append(k.name.lower())                      # A..Z
        elif k in _DIGITS:
            rest.append(_DIGITS[k])
        elif k.name.startswith('F') and k.name[1:].isdigit():
            rest.append(k.name.lower())                      # F1..F24
        else:
            rest.append(k.name.lower())
    return '+'.join(mods + rest)


_DIGIT_NAMES = {k.name.lower(): v for k, v in _DIGITS.items()}
# The punctuation keys read as the character engraved on the keycap, as the digits do.
_PUNCTUATION_NAMES = {'minus': '-', 'equals': '=', 'left_bracket': '[', 'right_bracket': ']',
                      'semicolon': ';', 'quote': "'", 'backquote': '`', 'backslash': '\\',
                      'comma': ',', 'period': '.', 'slash': '/'}
_MODIFIER_LABELS = {'ctrl': 'Ctrl', 'shift': 'Shift', 'alt': 'Alt'}
_SIDE_LABELS = {'left': QT_TRANSLATE_NOOP('key_capture', 'Left {key}'),
                'right': QT_TRANSLATE_NOOP('key_capture', 'Right {key}')}


def key_label(name, platform=None):
    """A key name of the activation-key format as people read it on a keycap:
    'ctrl' -> 'Ctrl', 'ctrl_right' -> 'Right Ctrl' (「右 Ctrl」 in zh_TW), 'f13' -> 'F13', 'scroll_lock' -> 'Scroll Lock',
    'seven' -> '7', 'slash' -> '/', 'meta' -> 'Win' (Windows) / 'Super' (elsewhere)."""
    import sys
    platform = platform or sys.platform
    name = (name or '').strip().lower()
    meta = 'Win' if platform == 'win32' else 'Super'
    base, _, side = name.rpartition('_')
    if side in _SIDE_LABELS and base in ('ctrl', 'shift', 'alt', 'meta'):
        word = meta if base == 'meta' else _MODIFIER_LABELS[base]
        return translate('key_capture', _SIDE_LABELS[side]).format(key=word)
    if name == 'meta':
        return meta
    if name in _MODIFIER_LABELS:
        return _MODIFIER_LABELS[name]
    if name in _DIGIT_NAMES:
        return _DIGIT_NAMES[name]
    if name in _PUNCTUATION_NAMES:
        return _PUNCTUATION_NAMES[name]
    if len(name) == 1 or (name[:1] == 'f' and name[1:].isdigit()):
        return name.upper()
    return ' '.join(word.capitalize() for word in name.split('_'))


def chord_labels(chord, platform=None):
    """One activation-key chord as the keycap labels of its keys, in stored order."""
    return [key_label(part, platform) for part in (chord or '').split('+') if part.strip()]


def chord_text(chord, platform=None):
    """One chord as one line of readable text: 'ctrl_right+slash' -> 'Right Ctrl + /'
    (「右 Ctrl ＋ /」 in zh_TW). The live line shown while recording."""
    separator = translate('key_capture', ' + ', 'between the keys of a key combination')
    return separator.join(chord_labels(chord, platform))


def unknown_key_names(chord):
    """Names in one activation-key chord that match no key ([] when all are known)."""
    if not chord.strip():
        return ['']
    _keys, unknown = parse_key_names(chord)
    return unknown


class ListenerCaptureSource:
    """A capture source over a live KeyListener.

    begin(callback) makes every key event call callback(key_code, is_press) on the backend's
    thread and runs each `suspend` callable (e.g. unregistering the Windows popup hotkey);
    end() restores the listener and runs each `resume` callable.
    """

    def __init__(self, key_listener, suspend=(), resume=()):
        self.key_listener = key_listener
        self.suspend = list(suspend)
        self.resume = list(resume)

    def begin(self, callback):
        from whisperwriter.key_listener import InputEvent

        def hook(key, event_type):
            if event_type == InputEvent.KEY_PRESS:
                callback(key, True)
            elif event_type == InputEvent.KEY_RELEASE:
                callback(key, False)
        for fn in self.suspend:
            fn()
        self.key_listener.capture_hook = hook

    def end(self):
        self.key_listener.capture_hook = None
        # Keys pressed or released during the recording never reached the activation chord;
        # forget what it believes is held, so a stale key cannot complete it later.
        chord = getattr(self.key_listener, 'key_chord', None)
        for c in getattr(chord, 'chords', [chord] if chord is not None else []):
            if hasattr(c, 'pressed_keys'):
                c.pressed_keys.clear()
        for fn in self.resume:
            fn()
