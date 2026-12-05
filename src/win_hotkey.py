# Copyright 2026 Iblis Lin <iblis@apache.org>
# SPDX-License-Identifier: Apache-2.0
"""
Windows global hotkey for the correction popup (correction_popup.hotkey, default Win+Q).

On Linux the window manager binds a key to `bin/whisper-correct`. Windows shortcut hotkeys
cannot use the Win key, so the app registers the hotkey itself with RegisterHotKey.
Explorer owns Win+Q (Search) and RegisterHotKey fails while it does. Then:

- the app falls back to Ctrl+Alt+Q (FALLBACK_HOTKEY) and says so in a tray notification
  (choose_hotkey);
- the tray action 「啟用 Win+Q」 frees Win+Q for good, without admin rights: it MERGES "Q"
  into the per-user Explorer value

      HKCU\\Software\\Microsoft\\Windows\\CurrentVersion\\Explorer\\Advanced
          DisabledHotkeys (REG_SZ)

  (enable_win_letter; any letters already there are kept), restarts Explorer on the
  user's say-so (restart_explorer), and registers Win+Q again. Windows Search stays on
  Win+S. The MSI never touches the registry; only that explicit action does.

Receiving WM_HOTKEY also grants this process the right to take the foreground, so the
popup comes to the front.

The parsing, fallback and registry-merge logic are pure functions (winreg is passed in),
so they are tested on Linux; only WinHotkey and restart_explorer call Windows.
"""
import ctypes
import subprocess
from ctypes import wintypes

from PySide6.QtCore import QAbstractNativeEventFilter

MOD_ALT = 0x0001
MOD_CONTROL = 0x0002
MOD_SHIFT = 0x0004
MOD_WIN = 0x0008
MOD_NOREPEAT = 0x4000
WM_HOTKEY = 0x0312
HOTKEY_ID = 0x5757  # any id unique within this thread

DEFAULT_HOTKEY = 'win+q'
FALLBACK_HOTKEY = 'ctrl+alt+q'

EXPLORER_ADVANCED_KEY = r'Software\Microsoft\Windows\CurrentVersion\Explorer\Advanced'
DISABLED_HOTKEYS_VALUE = 'DisabledHotkeys'

# Order is the display order: Ctrl+Alt+Shift+Win+<key>.
_MODIFIERS = (
    ('ctrl', MOD_CONTROL, 'Ctrl'),
    ('alt', MOD_ALT, 'Alt'),
    ('shift', MOD_SHIFT, 'Shift'),
    ('win', MOD_WIN, 'Win'),
)
_MODIFIER_ALIASES = {'control': 'ctrl', 'super': 'win', 'windows': 'win', 'cmd': 'win', 'meta': 'win'}


def _key_vk(name):
    """Virtual-key code of a letter, digit or F1-F24 (the keys a popup hotkey sensibly uses)."""
    if len(name) == 1 and name.isascii() and name.isalnum():
        return ord(name.upper())            # VK_A..VK_Z = 'A'..'Z', VK_0..VK_9 = '0'..'9'
    if name.startswith('f') and name[1:].isdigit() and 1 <= int(name[1:]) <= 24:
        return 0x70 + int(name[1:]) - 1     # VK_F1 = 0x70
    raise ValueError(f'unsupported hotkey key {name!r} (use a letter, a digit or F1-F24)')


def parse_hotkey(spec):
    """
    Parse 'win+q' / 'Ctrl+Alt+Q' into RegisterHotKey's (modifiers, virtual key).

    Raises:
        ValueError: empty, no modifier, unknown name, or not exactly one non-modifier key.
    """
    parts = [p.strip().lower() for p in (spec or '').split('+')]
    if not spec or any(not p for p in parts):
        raise ValueError(f'malformed hotkey {spec!r}')
    mods, key = 0, None
    table = {name: bit for name, bit, _ in _MODIFIERS}
    for part in parts:
        part = _MODIFIER_ALIASES.get(part, part)
        if part in table:
            mods |= table[part]
        elif key is None:
            key = part
        else:
            raise ValueError(f'hotkey {spec!r} has more than one non-modifier key')
    if key is None:
        raise ValueError(f'hotkey {spec!r} has no key besides the modifiers')
    if not mods:
        raise ValueError(f'hotkey {spec!r} needs at least one modifier')
    return mods, _key_vk(key)


def display_hotkey(spec):
    """'win+q' -> 'Win+Q', 'ctrl+alt+q' -> 'Ctrl+Alt+Q' (modifiers in a fixed order)."""
    mods, vk = parse_hotkey(spec)
    names = [label for _, bit, label in _MODIFIERS if mods & bit]
    key = chr(vk) if vk < 0x70 else f'F{vk - 0x70 + 1}'
    return '+'.join(names + [key])


def same_hotkey(a, b):
    """True when two specs name the same chord ('Win+Q' == 'win + q')."""
    try:
        return parse_hotkey(a) == parse_hotkey(b)
    except ValueError:
        return False


def choose_hotkey(configured, try_register, fallback=FALLBACK_HOTKEY):
    """
    Register the configured hotkey, or the fallback if that fails.

    Args:
        configured (str): correction_popup.hotkey ('' or None means DEFAULT_HOTKEY).
        try_register (callable): spec -> bool, True if RegisterHotKey succeeded.
        fallback (str): tried only when the configured one fails and is a different chord.

    Returns:
        tuple[str | None, list[tuple[str, str]]]: the active spec (None if nothing could be
        registered) and the failures as (spec, reason) pairs, in the order tried.
    """
    configured = (configured or '').strip() or DEFAULT_HOTKEY
    failures = []
    candidates = [configured]
    if not same_hotkey(configured, fallback):
        candidates.append(fallback)
    for spec in candidates:
        try:
            parse_hotkey(spec)
        except ValueError as e:
            failures.append((spec, str(e)))
            continue
        if try_register(spec):
            return spec, failures
        failures.append((spec, 'already registered by another program'))
    return None, failures


def merge_disabled_hotkeys(existing, letter):
    """
    The DisabledHotkeys value with `letter` added, keeping every letter already there.

    Explorer reads the value as a set of characters, one per disabled Win+<key>; another
    tool or the user may have put letters there before us, so it is merged, never replaced.
    """
    letter = letter.upper()
    existing = existing or ''
    if letter in existing.upper():
        return existing
    return existing + letter


def read_disabled_hotkeys(winreg):
    """The current DisabledHotkeys string ('' if absent). Raises ValueError for a non-string."""
    try:
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, EXPLORER_ADVANCED_KEY, 0, winreg.KEY_READ) as key:
            value, kind = winreg.QueryValueEx(key, DISABLED_HOTKEYS_VALUE)
    except FileNotFoundError:
        return ''
    if kind not in (winreg.REG_SZ, winreg.REG_EXPAND_SZ):
        raise ValueError(f'{DISABLED_HOTKEYS_VALUE} has registry type {kind}, not a string; '
                         'leaving it alone')
    return value or ''


def enable_win_letter(letter='Q', winreg=None):
    """
    Merge `letter` into HKCU ...\\Explorer\\Advanced\\DisabledHotkeys (REG_SZ).

    Takes effect after Explorer restarts. Needs no admin rights (HKCU only).

    Returns:
        tuple[bool, str]: (whether the value was written, the value now in effect).
    """
    if winreg is None:
        import winreg  # noqa: PLC0415 - Windows-only module
    current = read_disabled_hotkeys(winreg)
    merged = merge_disabled_hotkeys(current, letter)
    if merged == current:
        return False, current
    with winreg.CreateKeyEx(winreg.HKEY_CURRENT_USER, EXPLORER_ADVANCED_KEY, 0,
                            winreg.KEY_READ | winreg.KEY_SET_VALUE) as key:
        winreg.SetValueEx(key, DISABLED_HOTKEYS_VALUE, 0, winreg.REG_SZ, merged)
    return True, merged


def restart_explorer(run=subprocess.run, popen=subprocess.Popen):
    """Stop and restart explorer.exe (taskbar and desktop blink; open folder windows close)."""
    no_window = getattr(subprocess, 'CREATE_NO_WINDOW', 0)
    run(['taskkill', '/f', '/im', 'explorer.exe'], capture_output=True, creationflags=no_window)
    # Detached: the new shell must not be tied to this app's lifetime.
    flags = getattr(subprocess, 'DETACHED_PROCESS', 0) | getattr(subprocess, 'CREATE_NEW_PROCESS_GROUP', 0)
    popen(['explorer.exe'], creationflags=flags, close_fds=True)


class WinHotkey(QAbstractNativeEventFilter):
    def __init__(self, callback, user32=None):
        super().__init__()
        self.callback = callback
        self.registered = None       # the active spec
        self._user32 = user32
        self._filter_installed = False

    def _api(self):
        return self._user32 or ctypes.windll.user32

    def register(self, app, spec):
        """Register `spec` on the GUI thread; return False if something else holds it."""
        if not self._filter_installed:
            app.installNativeEventFilter(self)
            self._filter_installed = True
        self.unregister()
        mods, vk = parse_hotkey(spec)
        # hwnd NULL posts WM_HOTKEY to this thread's queue, which Qt's dispatcher reads.
        if self._api().RegisterHotKey(None, HOTKEY_ID, mods | MOD_NOREPEAT, vk):
            self.registered = spec
            return True
        return False

    def unregister(self):
        if self.registered:
            self._api().UnregisterHotKey(None, HOTKEY_ID)
            self.registered = None

    def nativeEventFilter(self, event_type, message):
        # PySide6 passes eventType as a QByteArray and the MSG pointer as an int, and reads
        # the return value as a 2-sequence (filtered: bool, result: qintptr) -- see
        # PySide6/glue/qtcore.cpp "return-native-eventfilter-conversion". A bare bool is not
        # a sequence and would silently count as "not filtered", so always return the pair.
        if bytes(event_type) == b'windows_generic_MSG':
            msg = wintypes.MSG.from_address(int(message))
            if msg.message == WM_HOTKEY and msg.wParam == HOTKEY_ID:
                self.callback()
                return True, 0
        return False, 0
