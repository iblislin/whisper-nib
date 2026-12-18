# Copyright 2026 Iblis Lin <iblis@apache.org>
# SPDX-License-Identifier: Apache-2.0
"""
Windows global hotkey for the correction popup (correction_popup.hotkey, default Win+Q).

On Linux the window manager binds a key to `bin/whisper-correct`. Windows shortcut hotkeys
cannot use the Win key, so the app registers the hotkey itself with RegisterHotKey.
Explorer owns Win+Q (Search) and RegisterHotKey fails while it does. Then:

- the app falls back to Ctrl+Alt+Q (FALLBACK_HOTKEY) and says so in a tray notification
  (choose_hotkey);
- Settings → Correction popup (HotkeyController + settings_widgets.WinHotkeyPanel; rc.4,
  before that a tray action) says which hotkey is in use and why, and its button
  「讓 Win+<letter> 可以使用…」 frees a Win+letter for good, without admin rights: it MERGES
  the letter into the per-user Explorer value

      HKCU\\Software\\Microsoft\\Windows\\CurrentVersion\\Explorer\\Advanced
          DisabledHotkeys (REG_SZ)

  (enable_win_letter; any letters already there are kept), restarts Explorer on the
  user's say-so (restart_explorer), and registers the hotkey again. 「還原」 takes the
  letter out again (disable_win_letter). For Q, Windows Search stays on Win+S. The MSI
  never touches the registry; only that explicit action does.

Receiving WM_HOTKEY also grants this process the right to take the foreground, so the
popup comes to the front.

The parsing, fallback and registry-merge logic are pure functions (winreg is passed in),
so they are tested on Linux; only WinHotkey and restart_explorer call Windows.
"""
import ctypes
import subprocess
import sys
from ctypes import wintypes

from PySide6.QtCore import QAbstractNativeEventFilter, QObject, Signal

from whisperwriter.i18n import translate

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


# The punctuation keys a popup hotkey may use, by the key names of the activation-key format
# (key_listener.KeyCode) -> the character engraved on the keycap. key_capture shows the same
# characters (a test keeps the two equal).
PUNCTUATION_KEYS = {'minus': '-', 'equals': '=', 'left_bracket': '[', 'right_bracket': ']',
                    'semicolon': ';', 'quote': "'", 'backquote': '`', 'backslash': '\\',
                    'comma': ',', 'period': '.', 'slash': '/'}
_PUNCTUATION_BY_CHAR = {char: name for name, char in PUNCTUATION_KEYS.items()}
# The US layout's virtual keys (VK_OEM_1 .. VK_OEM_7, VK_OEM_PLUS/COMMA/MINUS/PERIOD): the
# answer where there is no Windows layout to ask (Linux tests, config checks).
_US_PUNCTUATION_VK = {';': 0xBA, '=': 0xBB, ',': 0xBC, '-': 0xBD, '.': 0xBE, '/': 0xBF,
                      '`': 0xC0, '[': 0xDB, '\\': 0xDC, ']': 0xDD, "'": 0xDE}


def layout_vk(char, user32=None):
    """The virtual-key code that types `char` WITHOUT Shift on the current keyboard layout, or
    None when the layout has no such key (VkKeyScanExW, layout of the calling thread).

    A punctuation key's code depends on the layout ('/' is VK_OEM_2 on US, but ',' is the M key
    on AZERTY), so it is asked at registration, never hard-coded. Off Windows (no `user32`)
    the US layout answers.
    """
    if user32 is None:
        if sys.platform != 'win32':
            return _US_PUNCTUATION_VK.get(char)
        user32 = _layout_api()
    scan = user32.VkKeyScanExW(char, user32.GetKeyboardLayout(0)) & 0xFFFF
    if scan == 0xFFFF:                  # -1: the layout cannot type it
        return None
    if scan >> 8:                       # needs Shift / Ctrl / Alt: not a key of its own
        return None
    return scan & 0xFF


def _layout_api():
    """user32 with the two layout functions typed (a private handle, so the types do not leak
    into ctypes.windll.user32, which the rest of the app shares)."""
    api = ctypes.WinDLL('user32')
    api.GetKeyboardLayout.argtypes = [wintypes.DWORD]
    api.GetKeyboardLayout.restype = ctypes.c_void_p     # an HKL is pointer-sized
    api.VkKeyScanExW.argtypes = [ctypes.c_wchar, ctypes.c_void_p]
    api.VkKeyScanExW.restype = ctypes.c_short
    return api


def _key_name(name):
    """A hotkey's key part, normalised: a letter, digit or F1-F24 as written, a punctuation key
    by its name ('/' -> 'slash'). Raises ValueError for any other key."""
    name = _PUNCTUATION_BY_CHAR.get(name, name)
    if name in PUNCTUATION_KEYS:
        return name
    if len(name) == 1 and name.isascii() and name.isalnum():
        return name
    if name.startswith('f') and name[1:].isdigit() and 1 <= int(name[1:]) <= 24:
        return name
    raise ValueError(f'unsupported hotkey key {name!r} (use a letter, a digit, F1-F24 or one of '
                     f'{" ".join(PUNCTUATION_KEYS.values())})')


def _key_vk(name, vk_of_char=None):
    """Virtual-key code of a key name from _key_name; a punctuation key is looked up on the
    keyboard layout (`vk_of_char`: char -> vk or None, default layout_vk)."""
    if name in PUNCTUATION_KEYS:
        char = PUNCTUATION_KEYS[name]
        vk = (vk_of_char or layout_vk)(char)
        if vk is None:
            raise ValueError(f'{char!r} is not a key of its own on this keyboard layout '
                             '(it needs a modifier), so it cannot be a hotkey here')
        return vk
    if len(name) == 1:
        return ord(name.upper())            # VK_A..VK_Z = 'A'..'Z', VK_0..VK_9 = '0'..'9'
    return 0x70 + int(name[1:]) - 1         # VK_F1 = 0x70


def hotkey_parts(spec):
    """Split 'win+q' / 'Ctrl+/' into RegisterHotKey's modifier bits and the key's name
    (layout independent; parse_hotkey adds the layout's virtual key).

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
    return mods, _key_name(key)


def parse_hotkey(spec, vk_of_char=None):
    """
    Parse 'win+q' / 'Ctrl+Alt+Q' / 'ctrl+slash' into RegisterHotKey's (modifiers, virtual key).

    Raises:
        ValueError: as hotkey_parts, or a punctuation key the keyboard layout lacks.
    """
    mods, key = hotkey_parts(spec)
    return mods, _key_vk(key, vk_of_char)


def display_hotkey(spec):
    """'win+q' -> 'Win+Q', 'ctrl+alt+q' -> 'Ctrl+Alt+Q', 'ctrl+slash' -> 'Ctrl+/' (modifiers in
    a fixed order, a punctuation key as the character on its keycap)."""
    mods, key = hotkey_parts(spec)
    names = [label for _, bit, label in _MODIFIERS if mods & bit]
    return '+'.join(names + [PUNCTUATION_KEYS.get(key, key.upper())])


def same_hotkey(a, b):
    """True when two specs name the same chord ('Win+Q' == 'win + q')."""
    try:
        return hotkey_parts(a) == hotkey_parts(b)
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


def remove_disabled_hotkey(existing, letter):
    """The DisabledHotkeys value without `letter` (any case); every other letter is kept."""
    return ''.join(c for c in (existing or '') if c.upper() != letter.upper())


def disable_win_letter(letter='Q', winreg=None):
    """Take `letter` out of DisabledHotkeys again (the reverse of enable_win_letter): after
    Explorer restarts, Win+<letter> is Windows' own again.

    Returns:
        tuple[bool, str]: (whether the value was written, the value now in effect).
    """
    if winreg is None:
        import winreg  # noqa: PLC0415 - Windows-only module
    current = read_disabled_hotkeys(winreg)
    reduced = remove_disabled_hotkey(current, letter)
    if reduced == current:
        return False, current
    with winreg.CreateKeyEx(winreg.HKEY_CURRENT_USER, EXPLORER_ADVANCED_KEY, 0,
                            winreg.KEY_READ | winreg.KEY_SET_VALUE) as key:
        winreg.SetValueEx(key, DISABLED_HOTKEYS_VALUE, 0, winreg.REG_SZ, reduced)
    return True, reduced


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
        mods, vk = parse_hotkey(spec, lambda char: layout_vk(char, self._user32))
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


# Explorer needs a moment after its restart before it has read DisabledHotkeys again.
EXPLORER_SETTLE_MS = 3000


class HotkeyController(QObject):
    """The correction popup's hotkey as the app runs it: which spec is registered, why the
    configured one is not, and freeing / restoring a Win+<letter> that Explorer holds.

    Shared by main.py (registration at start, suspend while recording a hotkey) and the
    settings window's Correction popup block, which shows `explain()` and offers
    `free_letter()` / `restore_letter()`. Everything Windows-specific is injected (the
    WinHotkey, winreg, the Explorer restart, the timer), so it is tested on Linux.
    """

    changed = Signal()

    def __init__(self, hotkey, app=None, winreg=None, restart=None, later=None, parent=None):
        super().__init__(parent)
        self.hotkey = hotkey
        self.app = app
        self._winreg = winreg
        self._restart = restart or restart_explorer
        self._later = later or self._qt_later
        self.configured = DEFAULT_HOTKEY
        self.failures = []

    @staticmethod
    def _qt_later(ms, fn):
        from PySide6.QtCore import QTimer
        QTimer.singleShot(ms, fn)

    def _registry(self):
        if self._winreg is None:
            import winreg  # noqa: PLC0415 - Windows-only module
            return winreg
        return self._winreg

    @property
    def registered(self):
        return self.hotkey.registered

    def apply(self, configured):
        """Register `configured` (falling back to Ctrl+Alt+Q) and say so through `changed`."""
        self.configured = (configured or '').strip() or DEFAULT_HOTKEY
        _active, self.failures = choose_hotkey(
            self.configured, lambda spec: self.hotkey.register(self.app, spec))
        self.changed.emit()
        return self.registered

    def win_letter(self):
        """The letter of a configured Win+<letter> (nothing else held), else None."""
        try:
            mods, key = hotkey_parts(self.configured)
        except ValueError:
            return None
        # By the key's name, not its virtual key: a punctuation key can sit on a letter's VK.
        if mods == MOD_WIN and len(key) == 1 and key.isascii() and key.isalpha():
            return key.upper()
        return None

    def letter_freed(self):
        """True when the configured Win+letter is in DisabledHotkeys (Explorer gave it up)."""
        letter = self.win_letter()
        if letter is None:
            return False
        try:
            return letter in read_disabled_hotkeys(self._registry()).upper()
        except (OSError, ValueError, ImportError):
            return False

    def in_use_as_configured(self):
        return bool(self.registered) and same_hotkey(self.registered, self.configured)

    def explain(self):
        """(sentence in the interface language: the hotkey in use and why it is not the
        configured one, Message variant)."""
        if self.in_use_as_configured():
            return translate('win_hotkey', 'Using {hotkey}').format(
                hotkey=display_hotkey(self.registered)), 'positive'
        try:
            wanted = display_hotkey(self.configured)
        except ValueError:
            wanted = self.configured
        if self.win_letter() and not self.letter_freed():
            why = translate('win_hotkey', '{hotkey} is held by Explorer').format(hotkey=wanted)
        else:
            why = translate('win_hotkey', '{hotkey} is held by another program').format(
                hotkey=wanted)
        if not self.registered:
            return translate('win_hotkey',
                             'No hotkey available: {reason}, and Ctrl+Alt+Q cannot be used '
                             'either').format(reason=why), 'warning'
        return translate('win_hotkey', 'Using {hotkey}: {reason}').format(
            hotkey=display_hotkey(self.registered), reason=why), 'warning'

    def free_letter(self):
        """Add the configured Win+letter to DisabledHotkeys, reload Explorer, and register
        again once it has started. Raises OSError / ValueError from the registry or the
        restart (the caller shows it)."""
        letter = self.win_letter()
        if letter is None:
            return
        enable_win_letter(letter, self._registry())
        self._restart()
        self._later(EXPLORER_SETTLE_MS, lambda: self.apply(self.configured))
        self.changed.emit()

    def restore_letter(self):
        """Take the configured Win+letter out of DisabledHotkeys again and reload Explorer."""
        letter = self.win_letter()
        if letter is None:
            return
        disable_win_letter(letter, self._registry())
        self._restart()
        self._later(EXPLORER_SETTLE_MS, lambda: self.apply(self.configured))
        self.changed.emit()
