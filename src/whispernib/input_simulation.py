# Copyright 2026 Iblis Lin <iblis@apache.org>
# SPDX-License-Identifier: Apache-2.0
"""
Deliver a finished transcription to the application the user was working in.

Four delivery methods are supported, chosen by `post_processing.input_method`:

- ``clipboard``: put the text on the clipboard, send the paste shortcut to the window that was
  focused when recording started, then put the user's previous clipboard back. This is the only
  method that can replace the previous paste in place (a BackSpace burst, on X11 and on Windows).
- ``pynput``: synthesise one key press/release per character.
- ``ydotool`` / ``dotool``: hand the text to the respective uinput tool.

No method sends a key while the screen is locked, nor, in a Wayland session, while a window of this
program has the focus (#141, #142): the text goes to the clipboard and PasteNotSent is raised.

Every OS-facing name (``subprocess``, ``pyperclip``, ``time``, ``sys``, ``os``, ``_xdotool``,
``_user32``, ``PynputController``, ``blocked_reason`` ...) is looked up as a module global at call
time, so tests can replace any of them with ``mock.patch.object``.

Behavioural contract: docs/rewrite-specs/input_simulation.md.
"""
import ctypes
import os
import shutil
import signal
import subprocess
import sys
import threading
import time
from typing import Callable, NamedTuple, Optional

import pyperclip
from pynput.keyboard import Controller as PynputController, Key

from whispernib import postprocess, session_lock, simulate, win_clipboard, x11_clipboard, x11_keys, x11_loan
from whispernib.click_place import X11Desktop
from whispernib.clipboard_types import LOST, TEXT
from whispernib.entry_windows import EntryWindow, EntryWindows
from whispernib.key_listener import KeyCode
from whispernib.last_paste import LastPaste
from whispernib.utils import ConfigManager
from whispernib.wayland import data_control, remote_keys, session as wayland_session
from whispernib.wayland.compositor import Compositor
from whispernib.wayland.data_control import CLIPBOARD, PRIMARY
from whispernib.wayland.virtual_keys import KeyboardFailed

# Windows API handle; only resolved on Windows so that no Win32 symbol is touched elsewhere.
_user32 = ctypes.windll.user32 if sys.platform == 'win32' else None

# Held for the whole of one insertion (typewrite); module-level because tests build the
# simulator with __new__.
_TYPING_LOCK = threading.RLock()

# --- tunables -------------------------------------------------------------------------------

# Longest we wait (s) for an external clipboard reader before giving up on restoring it.
CLIPBOARD_READ_TIMEOUT_S = 1.0
# Longest we wait (s) for the user to let go of Ctrl/Shift/Alt/Super before pasting.
MODIFIER_RELEASE_TIMEOUT_S = 1.5
# How often (s) the held-modifier state is sampled while waiting.
MODIFIER_POLL_S = 0.02
# Gap (ms) between the BackSpaces of a replace burst.
BACKSPACE_DELAY_MS = 8
# When the program ends, the pause is chosen to be through so long (s) before the last moment for a deletion: a key
# takes time beside its pause (0.6 ms, several on a busy computer).
DELETE_AHEAD_S = 0.5
# Pause (s) between writing the clipboard and sending the paste shortcut.
CLIPBOARD_SETTLE_DELAY = 0.15
# Pause (s) between the paste shortcut and putting the old clipboard back (on X11: and looking whether the
# text has been read; on Windows only the least time until the next text when nobody knows who has read, #387).
CLIPBOARD_RESTORE_DELAY = 0.4
# X11 (#263): how long after the shortcut the program in front may take to read the text before we say
# that it was not pasted; as on Windows.
X11_READ_TIMEOUT_S = 3.4
# Windows (#256): the pause before the shortcut; how long somebody else may keep the clipboard open
# before the paste fails; and how long after the shortcut the program in front may take to
# read the text (Word took 1.7 s) before we say that it was not pasted.
WINDOWS_SETTLE_DELAY = 0.05
WINDOWS_FREE_TIMEOUT_S = 2.0
WINDOWS_READ_TIMEOUT_S = 3.4
WINDOWS_FREE_AT_KEY_S = 0.3         # the wait for a free clipboard again, with Ctrl already down
# Windows, the paste into a remote viewer (win_clipboard.VIEWERS): how long the text is on the clipboard
# before Ctrl goes down (0.3.6: 0.15 s; this is also past the visit of Windows' clipboard service), and how
# long it stays after V. The old content travels behind the key on the same connection, and a program there
# that reads later pastes it: 1.7 s for a slow program (Word), and some 3 s for a connection that has to send
# a lost packet several times (0.2 + 0.4 + 0.8 + 1.6 s). Nobody waits for it.
WINDOWS_VIEWER_SETTLE_S = 0.25
WINDOWS_VIEWER_DELAY_S = 5.0
# Windows (#278): how long after V a copy in our own window waits for the program in front to read the text
# first. Longer than an ordinary program takes, and short enough for a window that stands still meanwhile.
WINDOWS_OWN_COPY_WAITS_S = 0.5
# Windows: how long the old content is tried again after a paste, while another program keeps the clipboard open.
# Each try waits for it for win_clipboard.OPEN_S; a copy that is made meanwhile stays (Loan.give_back).
WINDOWS_GIVE_BACK_S = 5.0
# Windows: how long the end of the program waits for a paste, so that the user's old content goes back by the
# same rules as ever: WINDOWS_READ_TIMEOUT_S, and 0.4 s until the reader is through
# (win_clipboard.QUIET_S), with some room. Shorter than the 5 s after which Windows calls a window hung.
WINDOWS_LEAVE_S = 4.0

# Paste shortcut in xdotool key syntax, and per-window-class exceptions (lower-case class).
# urxvt pastes the CLIPBOARD selection on Ctrl+Meta+V; Meta_L is spelled out because on the
# keyd setup in use 'alt' produces a keycode that is not bound to Mod1, which urxvt ignores.
DEFAULT_PASTE_KEY = 'ctrl+v'
PASTE_KEY_BY_WINDOW_CLASS = {'urxvt': 'ctrl+Meta_L+v'}
# In a Wayland session the program in front is unknown; this one worked in all 13 programs tried
# (docs/research/wayland-input.md, "Which paste key").
WAYLAND_PASTE_KEY = 'shift+Insert'

# X11 (#353): when somebody copies while the clipboard is being read, it is read again, at most so many times.
COPIES_IN_A_ROW = 3
# X11 (#353): so long the GUI thread waits for the program in front to take the text before (a correction).
X11_GUI_WAITS_S = 0.5
# X11 (#353): an answer to "which window is in front?" right before the key that took so long counts for none.
# Usual are 2 ms, and 69 ms was the longest ever measured on a loaded computer.
X11_LOOK_S = 0.5

# Seconds allowed for each short xdotool query/command.
_XDOTOOL_TIMEOUT_S = 3
# So long the paste waits for one that sends keys (#300). Then it is ended, its keys are lifted, and the user
# is told (_XdotoolKey): an X server that hangs must not hold up every later dictation.
_KEY_TIMEOUT_S = 10
# Pause (s) after raising the target window, before reading focus back or pasting.
_ACTIVATE_SETTLE_S = 0.05
# Windows focus wait: number of foreground checks and the pause (s) between them.
_WIN_FOCUS_POLLS = 20
_WIN_FOCUS_POLL_S = 0.01
_SW_RESTORE = 9
# While a text is typed key by key, how often (s) blocked_reason() is asked again.
_TYPING_CHECK_S = 0.25

# Why no key may be sent now (PasteNotSent.paste_blocked; error_log.py has the sentences).
SCREEN_LOCKED = 'screen-locked'
OWN_WINDOW = 'own-window'
# The target of a take that began while a window of InputSimulator.own_targets had the keyboard
# (#254): no window's id is this, and that window is gone when the text arrives
OWN_TARGET = 'own-target'
NO_PASTE_KEY = 'no-paste-key'       # Linux: no way to press the paste key worked (#49, #300)
PASTE_KEY_LATE = 'paste-key-late'   # X11: xdotool is still at it after _KEY_TIMEOUT_S; the key may come yet (#405)
NOT_TYPED = 'not-typed'             # ydotool did not type the text, or not all of it (#300)
# GNOME on Wayland before "Set up" (#180): no key is tried, see WaylandRoute.prepare
PASTE_NOT_SET_UP = 'paste-not-set-up'
# X11 and Windows (#263, #256): the keys went out, and nobody read the text
PASTE_NOT_READ = 'paste-not-read'
# X11 (#301): nor could anybody, because something else was put on the clipboard first
PASTE_OVERTAKEN = 'paste-overtaken'
# Another window than the target is in front, and the target does not come back
ANOTHER_WINDOW = 'another-window'
# That, a locked screen or a window of our own, while a text was being typed key by key: a part of it is in the
# window that it was for (#448)
TYPING_STOPPED = 'typing-stopped'
# Nobody knows which window the text is for (NO_WINDOW, #399)
WINDOW_UNKNOWN = 'window-unknown'
# While old text was being deleted (#353): the user clicked, or held Ctrl, Alt or the Windows key
INTERRUPTED = 'interrupted'
# X11 (#353): the program in front has not taken the text before from the clipboard yet
PROGRAM_BUSY = 'program-busy'


class PasteResult(NamedTuple):
    """Outcome of one insertion.

    pasted   -- whether the insertion keystrokes were sent
    replaced -- number of characters removed by BackSpace before the paste (0 for an insert)
    note     -- None, or a short reason why a requested replace did not happen
    exact    -- None; EXACT_DONE: the old text itself was replaced (#85); EXACT_CARET_BEHIND: that too,
                but the caret could not go back to where it was and is behind the new text;
                EXACT_UNKNOWN: that was begun, and nobody can tell what is on the screen now; the text
                is on the clipboard
    ending   -- None, or the Ending of a replacement that nobody knows yet: the keys went out
    """
    pasted: bool
    replaced: int
    note: Optional[str]
    exact: Optional[str] = None
    ending: Optional['Ending'] = None


class Ending:
    """How a replacement ended (#352). typewrite() may be back before the program in front has read the
    text, and until then nobody may say that it was replaced: the old text is gone, the new one perhaps
    not there."""

    def __init__(self):
        self.expected = False       # a thread is looking, and will settle it
        self._lock = threading.Lock()
        self._known, self._error, self._then = False, None, []

    def settle(self, error=None):
        """`error`: why the text did not arrive; None: it did, as far as anybody can tell. The first
        answer holds."""
        with self._lock:
            if self._known:
                return
            self._known, self._error = True, error
        for callback in self._then:
            callback(error)

    def then(self, callback):
        """`callback(error)` once it is known, on whichever thread that is; now, when it is known now."""
        with self._lock:
            if not self._known:
                self._then.append(callback)
                return
        callback(self._error)


EXACT_DONE, EXACT_CARET_BEHIND, EXACT_UNKNOWN = 'done', 'caret-behind', 'unknown'


class TargetWindowGone(Exception):
    """The window a continuous session was started in no longer exists when its text is pasted
    (#75). The text has been put on the clipboard instead; error_log reports it as a paste
    failure with its own code (the exception says what it is, `target_gone`)."""

    target_gone = True

    def __init__(self, target=None):
        self.target = target
        super().__init__(f'the window {target} the dictation started in is gone; '
                         f'the text is on the clipboard')


class PasteNotSent(Exception):
    """A key would have gone to the lock screen or into a window of our own (`paste_blocked`:
    SCREEN_LOCKED or OWN_WINDOW), so none was sent (#141, #142); or none could be sent (NO_PASTE_KEY:
    Wayland #49, X11 #300; NOT_TYPED: ydotool, #300); or GNOME's paste permission is not set up
    (PASTE_NOT_SET_UP, #180); or it would have gone somewhere else than meant (ANOTHER_WINDOW, INTERRUPTED,
    PROGRAM_BUSY, #353), or nobody knows where (WINDOW_UNKNOWN, #399). TYPING_STOPPED is the one with keys
    that went out: a part was typed. The text is on the clipboard; error_log reports this as a paste failure
    with its own code."""

    text_gone = False       # is the text not even on the clipboard

    def __init__(self, reason):
        self.paste_blocked = reason
        super().__init__(f'no key was sent ({reason}); the text is on the clipboard')


class ClipboardNotKept(RuntimeError):
    """The text was pasted, but what the user had on the clipboard could not be kept (#257): too large,
    too slow to read, or a format that only its own program can use. It says nothing of the content."""

    clipboard_not_kept = True

    def __init__(self):
        super().__init__('the content of the clipboard could not be kept; the pasted text is there now')


class PasteNotRead(PasteNotSent):
    """The paste keys went out on X11 or Windows, and no program read the text from the clipboard within
    X11_READ_TIMEOUT_S or WINDOWS_READ_TIMEOUT_S (#263, #256): it was not pasted, as far as anybody can
    tell. It stays on the clipboard, and no second paste key is sent: a program that is only slow would
    paste it twice."""

    def __init__(self):
        super().__init__(PASTE_NOT_READ)
        self.args = ('no program read the text after the paste keys; it is on the clipboard',)


class PasteOvertaken(PasteNotSent):
    """X11 (#301): something else came onto the clipboard before the program in front had read the text. That
    stays, because the user may have copied it; the text is in the correction window only. On Windows only the
    message of a correction uses it (#353)."""

    text_gone = True

    def __init__(self):
        super().__init__(PASTE_OVERTAKEN)
        self.args = ('something else was put on the clipboard before a program had read the text',)


class TimeIsOver(PasteNotSent):
    """The program ends, and a dictation that waited for its paste did not get its key within the limit (#496,
    InputSimulator.until, where this stays: nobody is left to be told). A PasteNotSent, because that is what
    the ways of pressing a key let through."""

    def __init__(self):
        super().__init__(INTERRUPTED)
        self.args = ('the program ended before the paste',)


class ReplaceRequest(NamedTuple):
    """Ask the clipboard paste to first erase `chars` characters with BackSpace.

    `guard` takes no arguments and returns None to allow the erase or a reason string to
    refuse it; it is consulted at the last moment, inside LastPaste.synthetic().

    `old` is the text itself, when it may be looked for and replaced where it is (#85,
    LastPaste.exact_blocker); the BackSpaces are then only what is left when nothing is known about it.
    """
    chars: int
    guard: Optional[Callable[[], Optional[str]]]
    old: Optional[str] = None


class _NotOverTheSelection(Exception):
    """Something changed between the selection and V: no V went out. Its text is a fixed reason."""


class _AnotherWindow(Exception):
    """After a long wait with Ctrl down the target is not in front any more: no V went out."""


# --- X11 / Windows helpers ------------------------------------------------------------------

def _xdotool(*args):
    """Run one short xdotool command; return its stripped stdout, or None if it failed."""
    try:
        done = subprocess.run(['xdotool', *args], capture_output=True, text=True,
                              timeout=_XDOTOOL_TIMEOUT_S, check=True)
    except (subprocess.SubprocessError, OSError):
        return None
    return done.stdout.strip()


# The window classes where Shift+BackSpace is known to delete one character, whatever runs inside. Measured on
# 2026-12-29: urxvt sends the same byte in every keyboard mode; xterm and WezTerm send another sequence once the
# program inside has asked for it (modifyOtherKeys), and it would not be deleted. No other one was tried.
SHIFT_BACKSPACE_DELETES = frozenset({'urxvt'})


def held_modifier_keycodes():
    """Keycodes of modifier keys the X server currently reports as pressed.

    Returns an empty set whenever the answer cannot be obtained (python-xlib missing, no X
    server, Wayland, any read error); never raises.
    """
    try:
        from Xlib.display import Display
        disp = Display()
    except Exception:
        return set()
    try:
        keymap = disp.query_keymap()
        down = set()
        for group in disp.get_modifier_mapping():
            for keycode in group:
                # keycode 0 only pads the modifier table; it is not a key.
                if keycode and (keymap[keycode // 8] >> (keycode % 8)) & 1:
                    down.add(keycode)
        return down
    except Exception:
        return set()
    finally:
        try:
            disp.close()
        except Exception:
            pass


def paste_key_hold_s():
    """Seconds each step of the Windows Ctrl+V is held (`post_processing.paste_key_hold_ms`,
    #184); 0 when the setting is missing or not a number, which is the old, instant chord."""
    try:
        return int(ConfigManager.get_config_value('post_processing', 'paste_key_hold_ms')) / 1000
    except (TypeError, ValueError):
        return 0


def wait_for_modifiers_released(timeout=MODIFIER_RELEASE_TIMEOUT_S):
    """Block until no modifier is held; True on success, False if `timeout` ran out first.

    A paste that starts while a modifier is still down is risky: xdotool --clearmodifiers
    lifts the modifier, sends the key and presses the modifier again, and if the user let go
    in the meantime the modifier is left logically stuck. Windows has no such step.
    """
    if sys.platform == 'win32':
        return True
    return _wait_until_up(lambda: held_modifier_keycodes(), timeout)


def wait_for_keys_before_deletion(timeout=MODIFIER_RELEASE_TIMEOUT_S):
    """The same before the BackSpaces of a replacement in a window of SHIFT_BACKSPACE_DELETES: Shift is still down
    after Shift+Enter, and the old text stood there until the user let it go."""
    return _wait_until_up(lambda: x11_keys.keys_in_the_way(), timeout)


def _wait_until_up(held, timeout):
    deadline = time.monotonic() + timeout
    while held():
        if time.monotonic() >= deadline:
            return False
        time.sleep(MODIFIER_POLL_S)
    return True


def _qt_owned_clipboard_text():
    """The clipboard text if this process's Qt application owns the clipboard, else None.

    Asking an external tool for a clipboard we own would wait on our own (busy) event loop.
    Only the GUI (main) thread may touch QClipboard; the typing worker (rc.6 item 17) is not
    it, and its GUI thread is free, so there the external read is served in time.
    """
    if threading.current_thread() is not threading.main_thread():
        return None
    try:
        from PySide6.QtWidgets import QApplication
        if QApplication.instance() is None:
            return None
        board = QApplication.clipboard()
        if board.ownsClipboard():
            return board.text()
    except Exception:
        pass
    return None


def _qt_owned_primary_text():
    """The same for the primary selection (a text marked in one of our own windows)."""
    if threading.current_thread() is not threading.main_thread():
        return None
    try:
        from PySide6.QtGui import QClipboard
        from PySide6.QtWidgets import QApplication
        if QApplication.instance() is not None and QApplication.clipboard().ownsSelection():
            return QApplication.clipboard().text(QClipboard.Mode.Selection)
    except Exception:
        pass
    return None


def read_clipboard_for_restore():
    """What to put back after a paste: a text (str), everything a richer copy offers (#257, a dict of
    x11_clipboard.py), LOST when that cannot be kept, or None when there is nothing. An empty dict: the
    owner lists types and refuses each, and xclip is not asked again. (X11; Windows has
    win_clipboard.py.)

    Bounded in time: each external read is cut off after CLIPBOARD_READ_TIMEOUT_S.
    """
    owned = _qt_owned_clipboard_text()
    if owned is not None:
        return owned
    content = x11_clipboard.read(CLIPBOARD_READ_TIMEOUT_S)
    _say_how_it_was_asked()
    if content is not None:
        return content
    return _read_x11_selection('clipboard')


def _first_look_s():
    """How long the first look at the clipboard may wait for an echo of our last text."""
    if threading.current_thread() is threading.main_thread():
        return x11_loan.ECHO_GUI_READ_S
    return x11_loan.ECHO_FIRST_READ_S


def _got_no_answer(content):
    """`content` was just read from the clipboard: is it empty, or was its owner silent?"""
    return content is None or content is LOST and x11_clipboard.lost_because.startswith(x11_clipboard.NO_ANSWER)


def _without_our_text(clipboard, last, content, had_ended):
    """(`content`, whether what the paste `last` kept is still what the user had): `content` was just read after the
    first look had found no echo. It can be one all the same: one that needed longer than that look, or one that
    has ended since. An echo that is gone leaves None. `had_ended`: nobody had the clipboard before the look."""
    if last is None:
        return content, False
    if isinstance(content, str):
        if clipboard.echo(last, found=content) is not None:
            return content, True
        if clipboard.is_gone(last, content):
            content = None
    return content, not had_ended and _got_no_answer(content) and clipboard.echo_ended(last)


def _say_how_it_was_asked():
    """A line of its own when x11_clipboard.read() had to ask again: an owner that is still fetching may be
    taken for empty, and that must be found in the log later."""
    if x11_clipboard.asked_again:
        ConfigManager.console_print(f'Clipboard read: {x11_clipboard.asked_again}.')


class ClipboardBusy(pyperclip.PyperclipException):
    """The Windows clipboard did not answer in time, or another program keeps it open (#197, #256)."""


# The program's one owner of the Windows clipboard: its thread starts with the first paste.
_windows_clipboard = win_clipboard.Clipboard()
# The same for X11: its thread starts with the first paste too.
_x11_clipboard = x11_loan.Clipboard()
# The two selections through XWayland, where the compositor has no data-control (GNOME, #267).
_xwayland_clipboards = {CLIPBOARD: x11_loan.Clipboard(anybody=True),
                        PRIMARY: x11_loan.Clipboard(selection='PRIMARY', anybody=True)}
# Why _read_x11_selection() last had nothing to give (for the log line of a paste).
_not_read_because = ''
# Why there is nothing to put back although the clipboard had an owner (for the same line).
_OWNER_GAVE_NOTHING = 'its owner gave nothing'


def let_the_paste_arrive():
    """GUI thread: our own window is about to put something newer on the clipboard (#278)."""
    if sys.platform == 'win32':
        _windows_clipboard.let_it_be_read(WINDOWS_OWN_COPY_WAITS_S)


def _read_x11_selection(selection):
    """The text of 'clipboard' or 'primary', or None (and then _not_read_because says why)."""
    global _not_read_because
    reader = ['xclip', '-selection', selection, '-o']
    bundled_xsel = getattr(sys, 'frozen', False) and not shutil.which('xclip')
    if bundled_xsel:
        # #33: the AppImage carries xsel, which says "nothing there" with an empty output
        reader = ['xsel', f'--{selection}', '--output']
    try:
        done = subprocess.run(reader, capture_output=True, timeout=CLIPBOARD_READ_TIMEOUT_S)
    except subprocess.TimeoutExpired:
        _not_read_because = f'its owner gave no answer within {CLIPBOARD_READ_TIMEOUT_S:g} s'
        return None
    except OSError:
        _not_read_because = f'{reader[0]} could not be started'
        return None
    if done.returncode != 0 or (bundled_xsel and not done.stdout):
        _not_read_because = 'it offers no text'
        return None   # nothing on the clipboard, or nothing offered as text
    try:
        return done.stdout.decode('utf-8')
    except UnicodeDecodeError:
        _not_read_because = 'it was no text'
        return None   # binary content such as an image; leave it alone


def _set_x11_selections(texts):
    """Set 'clipboard' and 'primary' (a dict) through XWayland; raises when no tool does it.

    Not pyperclip, whose first choice in a Wayland session is wl-copy: without data-control that
    opens a window and takes the focus from the target (measured on GNOME).
    """
    for selection, text in texts.items():
        for writer in (['xclip', '-selection', selection, '-i'], ['xsel', f'--{selection}', '--input']):
            if shutil.which(writer[0]):
                # the tool goes on in the background and would keep a captured output open
                subprocess.run(writer, input=text.encode('utf-8', 'surrogatepass'), check=True,
                               stdout=subprocess.DEVNULL, timeout=CLIPBOARD_READ_TIMEOUT_S)
                break
        else:
            pyperclip.copy(text)        # knows more tools, or says what is missing
            return


def active_window_id():
    """Identifier of the focused window as a string, or None when it cannot be determined."""
    if sys.platform == 'win32':
        hwnd = _user32.GetForegroundWindow()
        return str(hwnd) if hwnd else None
    return _xdotool('getactivewindow') or None


def window_exists(window_id):
    """Whether `window_id` (as active_window_id() gave it) is still a window: False for nothing,
    and for a window that has been closed since (#75), also when another one has its number now. The one
    platform seam of that check."""
    if not window_id or number_was_given_away(window_id):
        return False
    if sys.platform == 'win32':
        return bool(_user32.IsWindow(int(window_id)))
    # xdotool fails for an id the X server no longer knows; an empty name is still a window
    return _xdotool('getwindowname', window_id) is not None


def window_class(window_id):
    """Lower-case class name of `window_id`, or '' when unknown."""
    if not window_id:
        return ''
    if sys.platform == 'win32':
        buf = ctypes.create_unicode_buffer(256)
        _user32.GetClassNameW(int(window_id), buf, 256)
        return buf.value.lower()
    return _x11_window_class(window_id).strip().lower()


def _x11_window_class(window_id):
    """The class part of WM_CLASS, or '' when the window has none or cannot be asked; never raises.

    Not `xdotool getwindowclassname` (#140): 3.20211022.1, the AppImage's, frees an uninitialised
    pointer when the window has no class and crashes (4.20251130.1 does not), and on KDE such a
    window has the X11 focus while any native Wayland program is in front. Debian's and Ubuntu's
    3.20160805 does not know the command at all.
    """
    try:
        from Xlib.display import Display
        disp = Display()
    except Exception:
        return ''
    try:
        found = disp.create_resource_object('window', int(window_id, 0)).get_wm_class()
        return found[1] if found else ''
    except Exception:
        return ''   # the window is gone, or the id is not a number
    finally:
        try:
            disp.close()
        except Exception:
            pass


def window_identity(window_id):
    """(process, class) of a window, or None when there is no such window or nobody can tell; never raises.
    A window that got the number of a closed one is found out by it (#289), unless both the process and the
    class are the same."""
    try:
        number = int(window_id, 0)
        if sys.platform == 'win32':
            process = ctypes.c_ulong()
            if not _user32.GetWindowThreadProcessId(number, ctypes.byref(process)) or not process.value:
                return None
            return process.value, window_class(window_id)
        return _x11_window_identity(number)
    except Exception:
        return None


class TargetWindow(str):
    """A window's number, as active_window_id() gives it, with the window_identity() it had then: the system may
    give the number to a new window once this one is closed. Whoever only wants the number has a str."""

    def __new__(cls, window_id, identity):
        made = super().__new__(cls, window_id)
        made.identity = identity
        return made


def number_was_given_away(window_id):
    """Is the window of this number another one than the TargetWindow `window_id` was? False when nobody can
    tell: then, now, or for a plain number."""
    was = getattr(window_id, 'identity', None)
    now = None if was is None else window_identity(window_id)
    return now is not None and now != was


def _x11_window_identity(number):
    from Xlib.display import Display
    disp = Display()
    try:
        # (asks the window itself: the server names the program also for a window that is closed)
        found = disp.create_resource_object('window', number).get_wm_class()
        return X11Desktop._process_of(disp, number), found[1].lower() if found else ''
    finally:
        disp.close()


def activate_window(window_id):
    """Give `window_id` the keyboard focus and wait for it to arrive; failures are ignored."""
    if sys.platform == 'win32':
        hwnd = int(window_id)
        if _user32.IsIconic(hwnd):
            _user32.ShowWindow(hwnd, _SW_RESTORE)
        _user32.SetForegroundWindow(hwnd)
        for _ in range(_WIN_FOCUS_POLLS):
            if _user32.GetForegroundWindow() == hwnd:
                break
            time.sleep(_WIN_FOCUS_POLL_S)
        return
    _xdotool('windowactivate', '--sync', window_id)


def own_window_has_focus():
    """Whether a window of this program has the keyboard now; never raises.

    Qt knows, but only as of the last event the GUI thread handled, and a correction is pasted ON
    the GUI thread. So the X server is asked as well: our windows are X11 windows in a Wayland
    session too (AppRun). Either "yes" counts.
    """
    try:
        from PySide6.QtCore import Qt
        from PySide6.QtGui import QGuiApplication
        # a plain value, safe to read from the typing worker (focusWindow() would be an object)
        if QGuiApplication.applicationState() == Qt.ApplicationState.ApplicationActive:
            return True
    except Exception:
        pass
    return _x11_focus_is_ours()


def _x11_focus_is_ours():
    try:
        from Xlib import X
        from Xlib.display import Display
        disp = Display()
    except Exception:
        return False
    try:
        window = disp.get_input_focus().focus
        pid = disp.intern_atom('_NET_WM_PID')
        while hasattr(window, 'query_tree'):        # not None / PointerRoot, which are numbers
            owner = window.get_full_property(pid, X.AnyPropertyType)
            if owner is not None:
                return owner.value[0] == os.getpid()
            window = window.query_tree().parent
        return False
    except Exception:
        return False
    finally:
        try:
            disp.close()
        except Exception:
            pass


def blocked_reason():
    """None when keys may be sent now, else why not: SCREEN_LOCKED, or OWN_WINDOW (Wayland
    sessions only: elsewhere the target window is activated first). An unknown lock state does not
    block."""
    if simulate.take(SCREEN_LOCKED) or session_lock.is_locked():
        return SCREEN_LOCKED
    if simulate.take(OWN_WINDOW) or (wayland_session.is_wayland() and own_window_has_focus()):
        return OWN_WINDOW
    return None


def _wait_for_the_paste_key():
    if not wait_for_modifiers_released():
        ConfigManager.console_print(
            'A modifier key is still held after 1.5 s; pasting anyway.')


def _stop_if_blocked(text, route):
    """Directly before a key: raise PasteNotSent, with the whole `text` on the clipboard, when no
    key may be sent."""
    reason = blocked_reason()
    if reason is not None:
        route.set_selections(text)
        raise PasteNotSent(reason)


def _still_in_front(guard, target):
    """`guard` (a ReplaceRequest's, or None), and then: is the target window in front now? No answer counts
    as no."""
    def both():
        refusal = guard() if guard else None
        if refusal is None and active_window_id() != target:
            return 'the target window lost the focus'
        return refusal
    return both


def windows_modifiers_down():
    """Windows: is Ctrl, Alt or the Windows key down? With one of them BackSpace is another command: a word is
    deleted, or something is undone. (Shift changes nothing, and Shift+Enter has just been pressed.)"""
    if _user32 is None:
        return False
    return any(_user32.GetAsyncKeyState(key) & 0x8000 for key in (0x11, 0x12, 0x5B, 0x5C))


def _windows_modifiers_let_go():
    """Wait for that, at most MODIFIER_RELEASE_TIMEOUT_S; whether they are."""
    deadline = time.monotonic() + MODIFIER_RELEASE_TIMEOUT_S
    while windows_modifiers_down():
        if time.monotonic() >= deadline:
            return False
        time.sleep(MODIFIER_POLL_S)
    return True


def paste_key_for_window(window_id):
    """The xdotool key chord that pastes the clipboard in `window_id`."""
    return PASTE_KEY_BY_WINDOW_CLASS.get(window_class(window_id), DEFAULT_PASTE_KEY)


def run_command(command):
    """Run argv `command`; whether it could be started and ended well. A failure is printed.

    Until #300 a failure called sys.exit(1). On the typing worker that ended only the worker's thread, without
    a word: this dictation and every later one were lost.
    """
    # (the name only: the arguments of a typing command are the dictated text, #310)
    try:
        subprocess.run(command, check=True)
    except subprocess.CalledProcessError as err:
        print(f'Error running command: {command[0]} exited with status {err.returncode}')
        return False
    except OSError as err:
        print(f'Error running command: {command[0]} could not be started ({type(err).__name__})')
        return False
    return True


class X11Route:
    """How one clipboard paste is done on this desktop: which window is in front, the clipboard,
    and the keys. InputSimulator decides the order of the steps and asks one route for each
    (docs/wayland-design.md section 3). This one is an X server's; the others say what differs.

    The clipboard is lent to the program in front and taken back once it has read the text (#263,
    x11_loan.py); where that cannot be had, `pyperclip` sets it and the old text goes back after
    CLIPBOARD_RESTORE_DELAY, read or not."""

    _lending = False        # the next set_selections() is a paste's: it lends
    _loan = None            # the text of the paste under way
    _saved = _why = None    # what the user had, and for LOST the reason
    _since = None           # x11_loan.Clipboard.moment() from before that was read
    report = staticmethod(lambda error: None)       # InputSimulator sets it for each paste
    deleted = 0             # how many characters of the old text the paste under way has deleted
    ending = None           # the Ending of the paste under way
    over_at = None          # the paste under way has waited until the program ended (#496): no key after this moment
    _end_began = None       # when the end of the program began to wait for such ones
    delete_by = None        # the program ends: the old text of a correction has to be deleted by this moment (#528)

    def pause_before_the_next(self, left):
        """Between two BackSpaces, with `left` still to come: BACKSPACE_DELAY_MS, and less only when the end of the
        program would come before the last one. Half of an old text helps nobody, and no program that was tried lost
        a BackSpace without any pause (#528)."""
        pause = BACKSPACE_DELAY_MS / 1000
        if self.delete_by is None or not left:
            return pause
        return min(pause, max(0, self.delete_by - DELETE_AHEAD_S - time.monotonic()) / left)

    def has_to_paste_now(self):
        """The program ends, and the rest of the time is for the paste: on a busy computer a BackSpace takes several
        ms by itself."""
        return self.delete_by is not None and time.monotonic() >= self.delete_by

    def begin_the_end(self):
        """The program ends and waits for the texts that still wait for their paste; leave() comes afterwards."""
        self._end_began = time.monotonic()

    def is_over(self):
        return self.over_at is not None and time.monotonic() >= self.over_at

    def stop_when_over(self):
        """Before the clipboard is taken, and before a key."""
        if self.is_over():
            raise TimeIsOver

    def not_read_yet(self):
        """At the end of the program: is there a text that would be gone with it? leave() sees to it here."""
        return False

    def has_the_clipboard(self):
        """Has the paste under way lent its text, so that leave() knows of it? Any thread."""
        return self._loan is not None

    @staticmethod
    def wait_at_the_end(done, seconds):
        end = time.monotonic() + seconds
        while not done() and time.monotonic() < end:
            time.sleep(x11_loan.POLL_S)

    def recording_started(self):
        """A recording began (on the key listener's thread): what must be ready for its paste."""

    def prepare(self):
        """Before anything else of a paste. A program that has not read the last text yet would paste this
        one twice, so it gets the rest of its time. A paste on the GUI thread waits for
        X11_GUI_WAITS_S only (the program makes none since #528): then PROGRAM_BUSY, and no key may be sent (#353)."""
        if threading.current_thread() is not threading.main_thread():
            _x11_clipboard.wait_for_the_last(X11_READ_TIMEOUT_S + 1)
            return None
        end = time.monotonic() + X11_GUI_WAITS_S
        while _x11_clipboard.not_read_yet():
            if time.monotonic() >= end:
                return PROGRAM_BUSY
            time.sleep(x11_loan.POLL_S)
        return None

    def paste_over(self):
        """After a paste, whatever came of it (nothing to paste, refused, sent, failed)."""
        self._lending = False
        if self._loan is not None and self._loan.sent:
            self.restore(None)      # there was nothing to put back; whether it was read counts all the same
        self._loan = None           # one that broke off leaves its text on the clipboard

    def leave(self):
        """The program ends, and with it what it holds on the clipboard: a tool that stays gets it. No key of a
        deletion stays down either (#405). An xdotool that is still at a paste key goes on without us, and the
        tool that stays has its text. The typing worker may still be at a correction whose deletion ends here: what
        it puts on the clipboard from now on goes to a tool as well (#528)."""
        self._program_ends = True
        x11_keys.leave(X11_LOOK_S)
        text = _x11_clipboard.leave()       # (after the keys: the text may be read while we wait for them)
        if text is not None and _start_a_tool(text) is None:
            ConfigManager.console_print('Clipboard: there is no tool to take it over; it ends with the program.')

    def target(self):
        """The window in front, or None when the desktop does not say."""
        return active_window_id()

    def activate(self, target):
        activate_window(target)
        time.sleep(_ACTIVATE_SETTLE_S)

    def paste_key(self, target):
        return paste_key_for_window(target)

    def read_selections(self):
        """What the user had copied, for restore(); None when there is nothing to put back. LOST: there
        is something, and it cannot be kept. Our own last text is never it (#263): then what that paste
        kept is still what the user had. So it is when the program that had the clipboard ends while it is read
        (#386), but not when somebody empties it (_right_before_the_key)."""
        self._since = _x11_clipboard.moment()       # (first: what is copied from now on is newer)
        self._lending, last = True, _x11_clipboard.last()
        had_ended = last is None or self._since is None or _x11_clipboard.owner_ended()
        ours = last is not None and (
            last.ours() or _x11_clipboard.echo(last, _first_look_s()) is not None)
        if not ours:
            self._saved, self._why = read_clipboard_for_restore(), x11_clipboard.lost_because
            self._saved, ours = _without_our_text(_x11_clipboard, last, self._saved, had_ended)
        if ours:
            self._saved, self._why = last.saved, last.why
            if last.told:           # it is gone, and the user knows
                self._saved = None
            return self._saved
        if self._saved == {}:       # an owner that gives nothing: there is nothing to put back
            self._saved, self._why = None, _OWNER_GAVE_NOTHING
        elif self._saved is None and not _x11_clipboard.is_empty():
            self._saved, self._why = LOST, _not_read_because
        return self._saved

    _program_ends = False

    def set_selections(self, text):
        if self._program_ends:
            self._loan, self._lending = None, False
            if _start_a_tool(text) is None:
                pyperclip.copy(text)
            return
        self._loan, lending = None, self._lending
        if not lending:                # no paste: the text is there for the user, and is still ours
            self.read_selections()
        try:
            for _ in range(COPIES_IN_A_ROW):
                try:
                    loan = _x11_clipboard.lend(text, self._saved, self._why, self._since)
                    break
                except x11_loan.Newer:      # copied since it was read (#353)
                    self.read_selections()
            else:
                loan = _x11_clipboard.lend(text, self._saved, self._why)
            self._lending = False
            if lending:
                self._loan = loan
            return
        except x11_loan.Busy as error:
            self._lending = False
            ConfigManager.console_print(f'Clipboard: {error}, so nobody can tell who reads the text' + (
                f'; the old content goes back after {CLIPBOARD_RESTORE_DELAY:g} s.' if lending else '.'))
        pyperclip.copy(text)

    def _right_before_the_key(self, text, target):
        if self._loan is None:
            return
        if not self._loan.ours():       # copied just now; that one goes back afterwards
            before = self._loan
            self.read_selections()
            if self._saved is None and _x11_clipboard.owner_ended():
                # A clipboard manager had taken our text over and has ended: what the user had is not on the
                # clipboard, but we still have it. Not when somebody EMPTIED the clipboard: a password
                # manager does that to remove what may be in `saved` (#301).
                self._saved, self._why = before.saved, before.why
            self.set_selections(text)
            if self._loan is not None:
                self._loan.follows(before)
        if self._loan is not None:
            try:
                self._loan.key_is_next(target)
            except x11_loan.Busy:       # the X server is gone, or hangs
                self._loan = None

    # The time of settle() passes while it deletes, and Shift may be down then (SHIFT_BACKSPACE_DELETES):
    # press_paste() waits for the rest of both before the paste key.
    WAITS_WHILE_DELETING = True

    def settle(self):
        """Wait until other programs can see what set_selections() set."""
        time.sleep(CLIPBOARD_SETTLE_DELAY)

    def _send_on(self, target):
        """The window of another computer may have left our text out (x11_loan.Loan.offer_again, #299). A correction,
        on the GUI thread, does not wait for that: the window would stand still for up to 1.2 s."""
        if self._loan is None or not target or threading.current_thread() is threading.main_thread():
            return
        try:
            if self._loan.offer_again(target):
                X11Route.settle(self)
        except x11_loan.Busy:           # (_right_before_the_key() sees to it)
            pass

    def restore(self, saved):
        """Take the text off the clipboard once the target has read it, on a thread of its own: neither
        the next dictation nor the GUI waits for other programs. `report` hears when nobody did, or when
        what was there could not be kept."""
        loan, self._loan = self._loan, None
        if loan is not None:
            ending = self.ending or Ending()
            ending.expected = True
            threading.Thread(target=self._take_back, args=(loan, self.report, ending),
                             name='clipboard-later', daemon=True).start()
        elif isinstance(saved, str) and saved is not LOST:
            pyperclip.copy(saved)
        elif saved is not None:         # (without a clipboard of our own only a text can go back)
            self.report(ClipboardNotKept())

    @staticmethod
    def _take_back(loan, report, ending):
        try:
            verdict = loan.wait_read(X11_READ_TIMEOUT_S)
            unread = verdict == x11_loan.UNREAD
            back = not unread and loan.give_back()
            # (not when somebody has copied something else meanwhile)
            ours = loan.still_there() if unread else (
                loan.ours() or not back and _x11_clipboard.echo(loan) is not None)
            if loan.left:           # (asked last: it may have come at any time before)
                ConfigManager.console_print(_LEFT)
                return
            loan.told = ours and not unread and loan.saved is LOST
            loan.over = True
            ConfigManager.console_print(_what_became_of(loan, verdict, back, ours))
            error = (PasteNotRead() if ours else PasteOvertaken()) if unread else None
            ending.settle(error)
            if unread:
                report(error)
            elif loan.told:
                report(ClipboardNotKept())
            if back:
                _x11_clipboard.hand_over(loan, _start_a_tool)
                if loan.guard(x11_loan.GUARD_S):
                    ConfigManager.console_print('Clipboard: another program had put the text there again; '
                                                'the old content is back once more.')
                    _x11_clipboard.hand_over(loan, _start_a_tool)
        except x11_loan.Busy as error:
            ConfigManager.console_print(f'Clipboard: {error}; the pasted text stays there.')
        finally:
            ending.settle()
            loan.over = True

    def only_into(self, target, text, again=True):
        """Right before a key: raise, with the text on the clipboard, unless `target` is in front (#353).
        `again`: ask it to the front once more first. An answer that took X11_LOOK_S may be old by now: it
        counts for none, and nothing else is asked."""
        if number_was_given_away(target):       # (first: the look has to be the last thing before the key)
            self.set_selections(text)
            raise TargetWindowGone(target)

        def look():
            begun = time.monotonic()
            front = active_window_id()
            return front == target, time.monotonic() - begun < X11_LOOK_S
        in_front, at_once = look()
        if in_front and at_once:
            return
        there = not at_once or window_exists(target)
        if there and again and at_once:
            self.activate(target)
            if all(look()):
                return
        self.set_selections(text)
        raise PasteNotSent(ANOTHER_WINDOW) if there else TargetWindowGone(target)

    def press_paste(self, typist, text, target, paste_key, erase, replace, note):
        """Optional BackSpace burst, then the paste chord; returns (pasted, replaced, note). When the chord
        cannot be sent, the text stays on the clipboard and PasteNotSent says so (#300).

        Both keystroke runs happen inside LastPaste.synthetic() so the tracker does not take
        our own keys for user activity. Arming also happens inside the bracket, so only a
        later real keystroke can disarm it.

        The screen may have locked since typewrite() asked (the settle pause alone is long
        enough), so each run asks again right before it. So it does whether the target is still in front
        (#343, #353): a click on the panel in that pause is no reason to disarm, but the BackSpaces, and
        then the text, would go to another window. Before each BackSpace x11_keys looks for that and for a
        click or a key of the user; either ends the replacement, also when the target is in front again.
        """
        self._send_on(target)           # (first: it may wait, and nothing is deleted yet)
        replaced = 0
        burst_failed = False
        moves, ended = typist.last_paste.moves, None
        if erase:
            begun = time.monotonic()
            _stop_if_blocked(text, self)
            # (asked before the bracket, whose lock everybody waits for: xdotool takes its time)
            there = active_window_id() == target
            with typist.last_paste.synthetic(
                    replace.guard if there else lambda: 'the target window lost the focus',
                    only=KeyCode.BACKSPACE) as refusal:
                if refusal:
                    note = f'the guard changed before the first BackSpace: {refusal}'
                else:
                    late = []       # the end of the program stopped it, and not the user (#528)

                    def may_go_on():
                        if typist.last_paste.moves == moves and self.deleted and self.has_to_paste_now():
                            late.append(True)
                        return typist.last_paste.moves == moves and not late
                    try:
                        why = x11_keys.backspaces(
                            erase, target, may_go_on,
                            lambda sent: setattr(self, 'deleted', sent), self.pause_before_the_next, X11_LOOK_S)
                    except x11_keys.Failed as error:
                        why, burst_failed = None, True
                        note = 'the BackSpaces could not be sent'
                        ConfigManager.console_print(f'BackSpace: {error}; {error.sent} of {erase} were sent.')
                    replaced = self.deleted
                    if burst_failed and replaced:       # half of the old text and the new one behind it: no
                        ended = NO_PASTE_KEY
                    elif late:                  # the same, but nobody could paste it later
                        print(f'Exit: the new text stands behind {erase - replaced} characters of the old one; there '
                              'was no time to delete them.')
                    elif why is not None and replaced:
                        ended = ANOTHER_WINDOW if why == x11_keys.OTHER_WINDOW else INTERRUPTED
                    elif why is not None:       # nothing is gone: a plain paste, as after a refusal
                        note = ('the target window lost the focus' if why == x11_keys.OTHER_WINDOW
                                else 'a key is held down, or came just now')
            if not ended:
                _wait_for_the_paste_key()
                time.sleep(max(0, begun + CLIPBOARD_SETTLE_DELAY - time.monotonic()))

        try:
            if ended:
                self.set_selections(text)
                raise PasteNotSent(ended)
            self._right_before_the_key(text, target)
            _stop_if_blocked(text, self)
            if target:
                self.only_into(target, text, again=not erase)
            if replaced and typist.last_paste.moves != moves:       # a click only now
                self.set_selections(text)
                raise PasteNotSent(INTERRUPTED)
            if not replaced:            # (else the old text is gone already: the new one goes in, over or not)
                self.stop_when_over()
        except Exception:
            if replaced or burst_failed:
                typist.last_paste.disarm('the paste did not go out cleanly')
            raise
        with typist.last_paste.synthetic():
            pasted = _press_with_xdotool(paste_key)
            if pasted and not burst_failed:
                typist.last_paste.arm(text, target)
            else:
                typist.last_paste.disarm('the paste did not go out cleanly')
        if not pasted:
            # #300: the text stays where the user can paste it, as after _stop_if_blocked()
            there, reason = self._loan is None or self._loan.still_there(), _why_no_key(target)
            # (a late key pastes what is on the clipboard then, so the old content does not come back before it)
            ConfigManager.console_print('Clipboard: ' + (
                'the X server does not answer, so the key may come later; ' if reason == PASTE_KEY_LATE else
                'the key could not be sent; ') + (
                'the text stays on the clipboard.' if there else 'something newer is on the clipboard.'))
            raise PasteNotSent(reason) if there else PasteOvertaken()
        if self._loan is not None:
            self._loan.sent = True
        return True, replaced, note


# The tools that hold a clipboard text for us now; kept until they end, when somebody else copies.
_tools = []
_LEFT = 'Clipboard: the program ends; the text stays on the clipboard, nobody is known to have read it.'


def _start_a_tool(text, selection=CLIPBOARD):
    """Let xclip or xsel hold `text`, also when this program has ended; its process, or None when there is
    neither. Not pyperclip: it comes back before the tool has the clipboard (xclip in 134 of 200 runs), and
    nobody could end one that is late (x11_loan.Clipboard.hand_over)."""
    _tools[:] = [tool for tool in _tools if tool.poll() is None]
    for command in (['xclip', '-selection', selection, '-i', '-quiet'],
                    ['xsel', f'--{selection}', '--input', '--nodetach']):
        if not shutil.which(command[0]):
            continue
        try:
            # in memory, not on a disk; and nobody waits for a tool that does not read
            with open(os.memfd_create('clipboard'), 'w+b') as file:
                file.write(text.encode('utf-8', 'surrogatepass'))
                file.seek(0)
                tool = subprocess.Popen(command, stdin=file, stdout=subprocess.DEVNULL,
                                        stderr=subprocess.DEVNULL, start_new_session=True)
        except OSError as error:
            ConfigManager.console_print(f'Clipboard: {command[0]} did not start ({type(error).__name__}).')
            continue
        _tools.append(tool)
        return tool
    return None


def _what_became_of(loan, verdict, back, ours):
    """The log line of one X11 paste (#263): who read the text and what is on the clipboard now. Nothing
    of any content."""
    passed = f'{(time.monotonic() - loan.key_at) * 1000:.0f} ms after the key'
    reader = loan.reader()
    who = '{} at {:.0f} ms'.format(reader[0], reader[1] * 1000) if reader else ''
    if verdict == x11_loan.READ:
        read = f'read by {who}'
    elif verdict == x11_loan.LOOKED:
        read = f'looked at by {who}, perhaps not pasted'
    elif verdict == x11_loan.UNSURE:
        read = f'perhaps read ({who or "by the program in front, before the key"})'
    else:
        read = 'nobody read it'
    if loan.emptied:
        read += ', and another program emptied the clipboard meanwhile'
    if back:
        if loan.saved is not None:
            now = f'the old content is back, {passed}'
        elif loan.why == _OWNER_GAVE_NOTHING:
            now = f'the clipboard is empty, the owner before gave nothing, {passed}'
        else:
            now = f'the clipboard is empty again, {passed}'
    elif not ours:
        now = f'something newer is on the clipboard, {passed}'
    elif loan.saved is LOST:
        now = f'the text stays on the clipboard, the old content was not kept: {loan.why}'
    else:
        now = f'the text stays on the clipboard, {passed}'
    return f'Clipboard: {read}; {now}.'


class WindowsRoute(X11Route):
    """The same steps on Windows (the functions they call ask for the platform); the keys differ, and
    the clipboard is lent to the program in front and taken back once it has read the text (#256,
    win_clipboard.py). No clipboard call waits without a limit (#197)."""

    WAITS_WHILE_DELETING = False

    def prepare(self):
        """The wait for the last text is in restore()."""

    def leave(self):
        """Windows keeps the clipboard, but for an offer that nobody has read. A paste that is not over gets
        the time it would have had, up to WINDOWS_LEAVE_S, and then the old content is back: never earlier,
        because the program in front would paste that. When the time is not enough, or the paste broke off,
        its text is really put there now; one that still waits for the clipboard is given up. Also because no window of ours may own the clipboard while Python
        shuts down: its thread gets the GIL no more, and whoever copies then would wait for it (#278).

        A paste whose time is over (#496) gets no clipboard any more. What the end has waited for such ones
        is taken off the limit here, so that the whole is no longer than without them."""
        if self._taking and self.is_over():
            _windows_clipboard.give_up_lending()
        waited = 0 if self._end_began is None else time.monotonic() - self._end_began
        # (in this order: _lend() sets `_loan` before it clears `_taking`, restore() `_waiting` before `_loan`)
        _windows_clipboard.wait_until(
            lambda: not self._taking and self._loan is None and self._waiting is None,
            max(WINDOWS_LEAVE_S - waited, 0))
        if self._taking:
            if _windows_clipboard.give_up_lending():
                # The owner is still busy. Nothing of ours is there; another call would only wait behind it.
                return
            _windows_clipboard.wait_until(lambda: not self._taking, 1)      # it has just been answered
        self._keep(self._loan or self._waiting or self._broken)     # (the newest: only that one can be there)
        # (its window goes a moment later when somebody is just reading, #372)
        _windows_clipboard.wait_until(_windows_clipboard.nobody_asks_us, win_clipboard.OPEN_S)

    @staticmethod
    def wait_at_the_end(done, seconds):
        """On the GUI thread, which has to answer Windows: the worker brings a window to the front meanwhile."""
        end = time.monotonic() + seconds
        _windows_clipboard.watch().wait(seconds)    # (text that is typed has never needed its thread)
        _windows_clipboard.wait_until(done, max(end - time.monotonic(), 0))

    _lending = False        # the next set_selections() is a paste's: it lends
    _loan = None            # the text of the paste under way
    _waiting = None        # that of a paste whose keys are out, while its old content is not back yet
    _broken = None          # that of a paste that broke off, only on offer: somebody kept the clipboard open
    _taking = False         # it is waiting for it now

    def has_the_clipboard(self):
        return self._taking or self._loan is not None       # (in this order, see leave())

    def recording_started(self):
        # while the user speaks: a picture or a large table takes time to read (#257)
        _windows_clipboard.read_ahead()

    @staticmethod
    def _clipboard(call, *arguments):
        try:
            return call(*arguments)
        except win_clipboard.Busy as error:
            raise ClipboardBusy(str(error)) from None

    def read_selections(self):
        """What is there is kept by the same call that puts our text in its place."""
        self._lending = True
        return True

    def set_selections(self, text):
        # No answer: ClipboardBusy goes on, and the paste fails as any clipboard failure does.
        if self._lending:
            self._lending = False
            if self._waiting is not None:
                # said for its frequency (#256): a page held up now pastes this text twice, the other never
                ConfigManager.console_print('Pasting while the paste before may still be read.')
            self._lend(text)
            self._waiting = None
        else:
            self._loan = None
            self._clipboard(_windows_clipboard.put, text)

    def _lend(self, text):
        self._taking = True
        try:
            self._loan = self._clipboard(_windows_clipboard.lend, text)
        finally:
            self._taking = False

    def _back_to_the_target(self, text, target):
        """No key is down. When the target is not in front (Windows refused it at the start of the paste, #353,
        or the user has gone to another window since): bring it there. When that does not work, raise,
        with the text on the clipboard for good: it must not go to a window it was not dictated into.

        A window of our own is not brought back from the worker: that needs the GUI thread, which may be
        waiting for this very paste to end (a correction, _TYPING_LOCK)."""
        if simulate.take(ANOTHER_WINDOW):       # (the dev switch: any paste, as if Windows had refused)
            self._leave_there(text)
            raise PasteNotSent(ANOTHER_WINDOW)
        if number_was_given_away(target):
            self._leave_there(text)
            raise TargetWindowGone(target)
        if not target or active_window_id() == target:
            return
        there = window_exists(target)
        if there and (threading.current_thread() is threading.main_thread()
                      or not self._loan.is_our_own(target)):
            self.activate(target)
            if active_window_id() == target:
                return
        self._leave_there(text)
        raise PasteNotSent(ANOTHER_WINDOW) if there else TargetWindowGone(target)

    def _leave_there(self, text):
        loan = self._loan
        try:
            self.set_selections(text)
        except ClipboardBusy:
            self._loan = loan           # paste_over() lets everybody read the offer

    def settle(self):
        time.sleep(WINDOWS_SETTLE_DELAY)

    def _hand_to_a_viewer(self, target):
        """When the window in front now (`target`: when Windows names none) is a remote viewer's, really
        put the text on the clipboard and give it time to travel; whether that was done."""
        loan = self._loan
        if loan.viewer or not loan.goes_to_viewer(active_window_id() or target):
            return False
        if not self._clipboard(loan.hand_to_viewer):
            return False                # copied just now: _right_before_v() sees to it
        time.sleep(WINDOWS_VIEWER_SETTLE_S)
        return True

    def _before_the_chord(self, hold, target):
        """The long waits, with no key down yet: V goes down `hold` seconds after this, when nobody
        should have the clipboard open, nor Windows' clipboard service be about to."""
        if self._loan is not None:
            self._hand_to_a_viewer(target)
            self._loan.pause_before_key(hold)
            self._wait_until_free(WINDOWS_FREE_TIMEOUT_S)

    def _wait_until_free(self, seconds):
        if not self._loan.free(seconds):
            raise ClipboardBusy('another program keeps the clipboard open')

    def _right_before_v(self, text, target):
        """Ctrl is down, V is next. Somebody may have opened the clipboard or copied something while
        Ctrl was held: nothing would be pasted, or what was copied."""
        if self._loan is None:
            return
        self._loan.pause_before_key(0)          # a change while Ctrl was held, or V is later than planned
        self._wait_until_free(WINDOWS_FREE_AT_KEY_S)
        if not self._loan.ours():       # copied just now; that one goes back afterwards
            crowded = self._loan.crowded
            self._lend(text)
            self._loan.crowded = crowded
            if target and active_window_id() != target:
                raise _AnotherWindow
        if self._hand_to_a_viewer(target):      # it came to the front only now, or the text is lent again
            self._loan.pause_before_key(0)
            self._wait_until_free(WINDOWS_FREE_AT_KEY_S)
        self._loan.key_is_next(target)

    def restore(self, saved):
        """Take the text off the clipboard once it has been read. Raises PasteNotRead when nobody did:
        the text stays there; or ClipboardBusy when a program that changes the clipboard all the time
        (Loan.crowded) took it away before that. A correction is pasted on the GUI thread, which does not wait for other
        programs: all this is done behind it, and `report` hears of a failure. So is the wait when
        another program than the target has read the text, for example a clipboard manager: with one of
        those it would come after every paste, and hold up the next dictation.

        What cannot be kept (#257) is not put back in part: the text stays, and `report` hears of it.

        After a paste into a remote viewer nobody can tell whether the text was read: the old content goes
        back after WINDOWS_VIEWER_DELAY_S, behind the caller too, and no PasteNotRead comes.

        The typing worker sends the next text as soon as this returns. A page that has not pasted by then would paste
        that one, and later once more, and this one would be missing (#387). So it returns not before
        CLIPBOARD_RESTORE_DELAY, as in 0.4.0, unless the program in front is known to have read the text."""
        loan = self._loan
        if loan is None:
            return
        begun = time.monotonic()
        on_gui = threading.current_thread() is threading.main_thread()
        report = self.report
        ending = self.ending or Ending()
        self._waiting, later = loan, False      # (before `_loan` is cleared: see leave())
        self._loan = None
        try:
            later = on_gui or loan.viewer or not self._take_back(loan, report, ending, sure=False)
        finally:
            if not later:
                self._waiting = None
        if later:
            ending.expected = True
            threading.Thread(target=self._take_back_later, args=(loan, report, ending),
                             name='clipboard-later', daemon=True).start()
        # (after the start: that thread's own limit runs meanwhile. Not on the GUI thread, where the program pastes
        # nothing on Windows. `lost`: _take_back() did not wait, there is nothing to give back.)
        if (later or loan.lost) and not on_gui:
            time.sleep(max(begun + CLIPBOARD_RESTORE_DELAY - time.monotonic(), 0))

    @staticmethod
    def _take_back(loan, report, ending, sure=True):
        """False: only with `sure` False, and nothing is done yet; nobody knows whether the target has
        read the text."""
        try:
            if loan.viewer:
                time.sleep(max(loan.key_at + WINDOWS_VIEWER_DELAY_S - time.monotonic(), 0))
                # lost: said once, by the last of several pastes, whose text stays
                lost = loan.lost
                back = not lost and WindowsRoute._give_back(loan)
                stays = loan.keep() if lost else not back and loan.lost     # (it can get lost at that moment)
                WindowsRoute._say(loan, back, stays)
                if stays:
                    report(ClipboardNotKept())
                return True
            verdict = loan.wait_read(WINDOWS_READ_TIMEOUT_S, sure)
            if verdict == win_clipboard.UNSURE and not sure and not loan.lost:
                return False
            if verdict != win_clipboard.UNREAD:
                back = WindowsRoute._give_back(loan)
                stays = not back and loan.lost and loan.ours()
                WindowsRoute._say(loan, back, stays)
                if stays:
                    report(ClipboardNotKept())
                return True
            stays = loan.keep()         # (not when somebody has copied something else meanwhile)
            WindowsRoute._say(loan, False, stays)
            if stays:
                raise PasteNotRead
            if loan.crowded:            # that was no user: the text went before anybody could read it
                error = ClipboardBusy('another program changes the clipboard all the time')
                error.text_gone = True
                raise error
            # somebody has: no failure to report, but the text did not arrive (#353)
            ending.settle(PasteOvertaken())
        except win_clipboard.Busy as error:
            ConfigManager.console_print(f'{error}; the pasted text stays on the clipboard.')
        return True

    @staticmethod
    def _give_back(loan):
        """Loan.give_back(), tried again for WINDOWS_GIVE_BACK_S while another program keeps the clipboard open;
        then Busy. Each try looks first whether the clipboard is still ours. A remote viewer's loan is tried once:
        there "ours" is partly guessed from the text (the viewer sends it back), and a user's formatted copy of
        the same text would be taken for that (#493)."""
        end = time.monotonic() + WINDOWS_GIVE_BACK_S
        while True:
            try:
                return loan.give_back()
            except win_clipboard.Busy:
                if loan.viewer or time.monotonic() >= end:
                    raise

    @staticmethod
    def _say(loan, back, stays):
        """One line for each paste (#387): how long the text was on the clipboard, and for whom."""
        there = ('the old content is back' if back else 'the text stays on the clipboard' if stays else
                 'something newer is on the clipboard')
        ConfigManager.console_print(loan.line(there, since_key=back))

    def _take_back_later(self, loan, report, ending):
        try:
            self._take_back(loan, report, ending)
        except (PasteNotRead, ClipboardBusy) as error:
            ending.settle(error)
            report(error)
        finally:
            ending.settle()
            if self._waiting is loan:
                self._waiting = None

    def paste_over(self):
        """A paste that broke off leaves its text on the clipboard, as a real one. A take that is never
        pasted leaves nothing of the clipboard in memory, and lets go of it at once."""
        _windows_clipboard.forget()
        self._lending = False
        loan = self._loan
        if loan is not None:
            loan.for_everybody = True       # when it cannot be put there, the offer has to do
            try:
                self._keep(loan)
            finally:
                self._loan = None           # (only now: see leave())

    def _keep(self, loan):
        """Really put the text of `loan` (None: nothing to do) there, if it still is what is on the
        clipboard. While somebody has that open it cannot be done, and leave() tries again."""
        self._broken = None
        if loan is not None:
            try:
                loan.keep()
            except win_clipboard.Busy as error:
                self._broken = loan
                ConfigManager.console_print(f'{error}.')

    def press_paste(self, typist, text, target, paste_key, erase, replace, note):
        """Optional BackSpace burst, then Ctrl+V, through pynput; returns (pasted, replaced, note).
        `paste_key` is only logged: Windows always gets Ctrl+V (spec quirk, kept).

        Same shape as X11Route.press_paste: every key we send is inside LastPaste.synthetic(), because
        the keyboard hook that watches the user reports our own SendInput keys too, and the
        paste is armed inside the bracket. The target must be in front as there; here each BackSpace is a
        key of its own, so that is asked before each, and so are a click of the user and a key that would
        make another command of it (#353, may_go_on).

        Nothing is deleted before the clipboard is free and holds our text (#352).
        """
        replaced, last = 0, typist.last_paste
        if erase:           # (not below: when this fails no key went out, and the user can try again)
            self._ready_to_paste(text, target)
        moves = last.moves

        def may_go_on():
            """Between two keys of a replacement: raise when the next one would go somewhere else. Ctrl is not
            waited for here: with it the user may have selected everything meanwhile."""
            reason = (ANOTHER_WINDOW if active_window_id() != target else
                      INTERRUPTED if windows_modifiers_down() or last.moves != moves else None)
            if reason is not None:
                self._leave_there(text)
                raise PasteNotSent(reason)

        try:
            self._back_to_the_target(text, target)
            if erase:
                # (before the bracket, whose lock everybody waits for)
                let_go = _windows_modifiers_let_go()
                with last.synthetic(_still_in_front(replace.guard, target) if let_go else
                                    lambda: 'Ctrl, Alt or the Windows key is held down',
                                    only=KeyCode.BACKSPACE) as refusal:
                    if refusal:
                        note = f'the guard changed before the first BackSpace: {refusal}'
                    else:
                        for sent in range(erase):
                            if sent:
                                may_go_on()
                            typist.keyboard.press(Key.backspace)
                            replaced = self.deleted = sent + 1
                            typist.keyboard.release(Key.backspace)
                            time.sleep(BACKSPACE_DELAY_MS / 1000)

            # The sleeps of a held chord (#184) stay inside the bracket: the hook that reports
            # the user's keys sees ours at every step, and the echo margin starts only when the
            # last key (Ctrl up) has gone.
            clicked = (lambda: last.moves != moves) if replaced else (lambda: False)
            try:
                self._press_the_chord(typist, text, target, clicked)
            except _AnotherWindow:              # Ctrl is up again
                if erase:                       # (#343: a replacement ends here, nothing is brought back)
                    self._leave_there(text)
                    raise PasteNotSent(ANOTHER_WINDOW) from None
                self._back_to_the_target(text, target)
                try:
                    self._press_the_chord(typist, text, target, clicked)
                except _AnotherWindow:          # and again: the user wants to be there
                    self._leave_there(text)
                    raise PasteNotSent(ANOTHER_WINDOW) from None
        except BaseException:
            # A key that would not send leaves the caret anywhere: nothing may stay armed.
            typist.last_paste.disarm('the paste did not go out cleanly')
            raise
        return True, replaced, note

    def _ready_to_paste(self, text, target):
        """Before anything is deleted: wait until V could go down now, or raise ClipboardBusy. The same is
        asked again for the key itself, because the BackSpaces take their time."""
        self._before_the_chord(max(paste_key_hold_s(), 0), target)
        if self._loan is not None and not self._loan.ours():        # copied just now: that goes back later
            self._lend(text)
            self._before_the_chord(max(paste_key_hold_s(), 0), target)
        # `free` believes a program that opened the clipboard without naming a window: then nobody has it
        if self._loan is not None and not self._loan.can_open(WINDOWS_FREE_TIMEOUT_S):
            raise ClipboardBusy('another program keeps the clipboard open')

    def _press_the_chord(self, typist, text, target, clicked):
        """No V when another window than the target is in front, or nobody can tell which (#353; before, only
        for a replacement). `clicked()`: the user has clicked since old text was deleted, no V either."""
        def right_before_v():
            self._right_before_v(text, target)
            if target and active_window_id() != target:
                raise _AnotherWindow
            if clicked():
                self._leave_there(text)
                raise PasteNotSent(INTERRUPTED)
            self.stop_when_over()
        hold = paste_key_hold_s()
        self._before_the_chord(max(hold, 0), target)
        self.stop_when_over()
        with typist.last_paste.synthetic():
            self._press_ctrl_v(typist.keyboard, hold, right_before_v)
            typist.last_paste.arm(text, target)

    def press_over_selection(self, typist, text, target, guard):
        """Ctrl+V over a selected text (#85). `guard()`: None, or why not; asked with Ctrl already down,
        and then nothing is sent: _NotOverTheSelection."""
        def right_before_v():
            moves = typist.last_paste.moves
            refusal = guard()
            if refusal:
                raise _NotOverTheSelection(refusal)
            try:
                self._right_before_v(text, target)
                # that may have waited for the clipboard (#389). Not the whole guard once more: it asks
                # the other program, which takes time
                if active_window_id() != target:
                    raise _AnotherWindow
            except _AnotherWindow:      # the ordinary paste, which comes now, brings the target back
                raise _NotOverTheSelection('the target window lost the focus') from None
            if typist.last_paste.moves != moves:
                raise _NotOverTheSelection('a key or a click came while the paste waited')
        hold = paste_key_hold_s()
        self._before_the_chord(max(hold, 0), target)
        with typist.last_paste.synthetic():
            self._press_ctrl_v(typist.keyboard, hold, right_before_v)

    @staticmethod
    def _press_ctrl_v(keyboard, hold, right_before_v):
        """Ctrl down, wait `hold`, V down, wait, V up, wait, Ctrl up (#184): a program that reads
        the keyboard once per frame sees a chord that spans a frame. The keys themselves are
        pynput's, as before (the virtual key plus the layout's scan code). `hold` 0 is the old
        chord, sent without any pause. When `right_before_v()` raises, no V goes out."""
        if hold <= 0:
            with keyboard.pressed(Key.ctrl):
                right_before_v()
                keyboard.press('v')
                keyboard.release('v')
            return
        keyboard.press(Key.ctrl)
        try:
            time.sleep(hold)
            right_before_v()
            keyboard.press('v')
            try:
                time.sleep(hold)
            finally:
                keyboard.release('v')
            time.sleep(hold)
        finally:
            keyboard.release(Key.ctrl)


class WaylandRoute(X11Route):
    """A Wayland session (docs/wayland-design.md section 4): the program in front is unknown, so one
    key has to fit every program. Shift+Insert does, with the text on the clipboard AND on the
    primary selection (terminals paste either).

    Clipboard: the compositor's data-control protocol, else the X tools through XWayland. Keys: the
    RemoteDesktop portal once the user has set it up (GNOME, KDE), else the compositor's virtual
    keyboard, else xdotool. No BackSpace is ever sent here: nobody can check where it would go.
    """

    WAITS_WHILE_DELETING = False

    _by_compositor = False      # who holds the text set last
    _xwayland = None            # or the Loans of XWayland's two selections
    _last = ()                  # the Loans of the last paste, the clipboard's first
    _saved = None               # what read_selections() found
    _since_which = {}           # selection -> the server's time before it was read through XWayland

    def __init__(self):
        self.compositor = Compositor()
        self.compositor.open()          # on a thread of its own; nobody waits for it here
        self.remote = remote_keys.shared()      # asks the portal on a thread of its own
        self._press = None              # prepare()'s choice: presses a chord, returns whether it did
        self._not_sent = NO_PASTE_KEY   # prepare()'s reason when it chose no way at all

    def recording_started(self):
        self.remote.recording_started()         # GNOME: the session opens while the user speaks

    def paste_over(self):
        self._lending = False
        self.remote.paste_over()                # GNOME: and ends with the paste, key or no key

    def leave(self):
        """What is set through the compositor ends with this program (data_control.py). A text that is still
        lent through XWayland goes to a tool that stays."""
        # (a program pastes from one of the two selections, and the other one is over then as well)
        read = any(loan.was_read() for loan in (self._xwayland or {}).values())
        for which, clipboard in _xwayland_clipboards.items():
            text = clipboard.leave(read)
            if text is not None:
                _start_a_tool(text, which)

    def _wait_for_the_last(self):
        """A program that has not read the last text yet would paste the next one twice."""
        while self.not_read_yet():
            time.sleep(x11_loan.POLL_S)

    def not_read_yet(self):
        """What the compositor holds for us ends with this program, so its end asks this too."""
        loans = self._last
        return bool(loans) and loans[0].key_at is not None and not loans[0].over and loans[0].ours() \
            and not any(loan.was_read() for loan in loans) \
            and time.monotonic() < loans[0].key_at + X11_READ_TIMEOUT_S + 1

    def prepare(self):
        if threading.current_thread() is not threading.main_thread():
            self._wait_for_the_last()
        state = self.remote.state
        self._not_sent = NO_PASTE_KEY
        if state in remote_keys.PASTES:
            self._press = self._press_by_portal
            return
        if state == remote_keys.NOT_ASKED and wayland_session.is_gnome():
            # #180, docs/wayland-design.md section 8: XWayland runs with -enable-ei-portal there, so
            # an xdotool key becomes GNOME's own Remote Desktop dialog in the middle of the
            # dictation and is lost. GNOME asks again after ~10 idle minutes and at each login, and
            # nothing tells whether XWayland may send keys now: before "Set up", no key at all.
            self._press, self._not_sent = None, PASTE_NOT_SET_UP
            return
        if state in (remote_keys.ASKING, remote_keys.REFUSED):
            # the desktop's dialog is open, or the user said no: going around either with another
            # way of pressing keys would be wrong (docs/wayland-design.md section 8)
            self._press = None
            return
        try:
            self.compositor.prepare_keys()
            self._press = self._press_virtually
        except KeyboardFailed as error:
            # This compositor takes keys from the virtual keyboard only: xdotool reaches X11 windows,
            # and reports success when a Wayland window is in front and gets nothing.
            ConfigManager.console_print(f'Wayland: no virtual keyboard ({error}).')
            self._press = self._press_by_xdotool if self.target() else None
        except Exception:               # not offered here, or no connection at all
            self._press = self._press_by_xdotool

    # `before()`: the last look (press_paste), right before the first key; it may raise PasteNotSent.

    def _press_by_portal(self, chord, before):
        try:
            if self.remote.press(chord, before=before):
                return True
            ConfigManager.console_print('Wayland: the portal sent no paste key.')
        except PasteNotSent:
            raise
        except Exception as error:      # perhaps half of it arrived, so no other way is tried
            ConfigManager.console_print(f'Wayland: the paste key failed ({error!r}).')
        return False

    @staticmethod
    def _press_by_xdotool(chord, before):
        before()
        return _press_with_xdotool(chord)

    def _press_virtually(self, chord, before):
        before()
        try:
            self.compositor.press(chord)
            return True
        except Exception as error:      # perhaps half of it arrived, so no other way is tried
            ConfigManager.console_print(f'Wayland: the paste key failed ({error!r}).')
            return False

    def target(self):
        """As on X11, but None for the window that stands for "some Wayland window" (KDE): it has
        no class and no name, and neither raising it nor looking whether it is gone means anything."""
        window = active_window_id()
        if window and (_x11_window_class(window) or _xdotool('getwindowname', window)):
            return window
        return None

    def activate(self, target):
        if active_window_id() != target:
            super().activate(target)

    def paste_key(self, target):
        return WAYLAND_PASTE_KEY

    def read_selections(self):
        """{'clipboard': ..., 'primary': ...}, each what set it, None or LOST. Our own last text is never
        it: then what that paste kept."""
        self._lending, self._since_which = True, {}
        # asked through the compositor, our own Qt could not answer while this thread waits
        own = {CLIPBOARD: _qt_owned_clipboard_text(), PRIMARY: _qt_owned_primary_text()}
        others = [which for which in own if own[which] is None]
        saved = {which: data_control.text_content(text)
                 for which, text in own.items() if text is not None}
        try:
            saved.update(self.compositor.read_selections(others))
        except Exception as error:
            self._without_compositor('read the clipboard', error)
            for which in others:
                self._since_which[which] = _xwayland_clipboards[which].moment()
                saved[which] = _read_through_xwayland(which)
        self._saved = saved
        return saved

    def set_selections(self, text):
        if not self._lending:           # no paste: the text is there for the user, and is still ours
            self.read_selections()
        self._lending, self._last, self._xwayland = False, (), None
        try:
            self._last = (self.compositor.lend(text, self._saved),)
            self._by_compositor = True
            return
        except Exception as error:
            self._without_compositor('set the clipboard', error)
            self._by_compositor = False
        try:
            self._xwayland = {which: self._lend_through_xwayland(which, text) for which in (CLIPBOARD, PRIMARY)}
            self._last = tuple(self._xwayland.values())
        except x11_loan.Busy as error:
            ConfigManager.console_print(f'Clipboard: {error}, so the old content goes back after '
                                        f'{CLIPBOARD_RESTORE_DELAY:g} s.')
            self._xwayland = None
            _set_x11_selections({CLIPBOARD: text, PRIMARY: text})

    def _lend_through_xwayland(self, which, text):
        """As X11Route.set_selections(): what is copied after the reading is read again (#353)."""
        clipboard, since = _xwayland_clipboards[which], self._since_which.get(which)
        for _ in range(COPIES_IN_A_ROW):
            try:
                return clipboard.lend(text, _for_x11(self._saved[which]), since=since)
            except x11_loan.Newer:
                since = clipboard.moment()
                self._saved[which] = _read_through_xwayland(which)
        return clipboard.lend(text, _for_x11(self._saved[which]))

    def settle(self):
        if not self._by_compositor:     # the compositor's answer was: it is in place
            super().settle()

    def restore(self, saved):
        """Put back what was there once somebody has read the text (#267), on a thread of its own. Nobody can
        tell WHO has: the compositor does not say. So when nobody has, it goes back all the same after
        X11_READ_TIMEOUT_S, and nothing is reported."""
        loans, saved = self._last, self._saved      # (read again when somebody copied right before the key)
        if loans:
            threading.Thread(target=self._take_back, args=(loans, self._xwayland, saved, self.report),
                             name='clipboard-later', daemon=True).start()
            return
        if saved[CLIPBOARD] is LOST:            # (of a marked text nobody expects to be told)
            self.report(ClipboardNotKept())
        self._put_texts_back(saved)

    def _take_back(self, loans, xwayland, saved, report):
        """`loans` are those of one paste; when the next one has begun meanwhile, its text stays."""
        try:
            _wait_for_a_read(loans, X11_READ_TIMEOUT_S)
            ours = loans[0].ours()
            for loan in loans:
                loan.over = True
            back = self._give_xwayland_back(xwayland) if xwayland else self._give_back(loans[0], saved)
            if any(loan.left for loan in (xwayland or {}).values()):
                ConfigManager.console_print(_LEFT)
                return
            lost = saved[CLIPBOARD] is LOST and ours
            if lost:
                report(ClipboardNotKept())
            ConfigManager.console_print(_what_became_on_wayland(loans, saved[CLIPBOARD], back or lost))
        finally:
            for loan in loans:
                loan.over = True

    def _give_back(self, loan, saved):
        """Is the clipboard as it was?"""
        try:
            return CLIPBOARD in self.compositor.restore(saved, loan)
        except Exception as error:
            self._without_compositor('put the clipboard back', error)
            self._put_texts_back(saved)
            return True

    @staticmethod
    def _give_xwayland_back(loans):
        back = False
        for which, loan in loans.items():
            try:
                loan.told = loan.saved is LOST
                if loan.give_back():
                    back = back or which == CLIPBOARD
                    _xwayland_clipboards[which].hand_over(
                        loan, lambda text, which=which: _start_a_tool(text, which))
            except x11_loan.Busy as error:      # no X server any more
                ConfigManager.console_print(f'Clipboard: {error!r}')
        return back

    @staticmethod
    def _put_texts_back(saved):
        texts = {which: content[data_control.TEXT_TYPES[0]] for which, content in saved.items()
                 if content is not None and content is not LOST and data_control.TEXT_TYPES[0] in content}
        _set_x11_selections({which: data.decode('utf-8', 'replace') for which, data in texts.items()})

    @staticmethod
    def _without_compositor(what, error):
        ConfigManager.console_print(f'Wayland: cannot {what} through the compositor ({error!r}); '
                                    'using XWayland.')

    def press_paste(self, typist, text, target, paste_key, erase, replace, note):
        """Shift+Insert into whatever is in front; returns (pasted, replaced, note). When it cannot
        be sent the text stays on the clipboard and PasteNotSent says so.

        Nobody can tell which window that is, unless it is one of ours. What can be looked at is looked at
        right before the key, behind the wait for a portal session (#353): the lock, our own windows, and
        whether our text is still on the clipboard."""
        def before():
            _stop_if_blocked(text, self)
            if not all(loan.ours() for loan in self._last):     # copied just now; that goes back afterwards
                self.read_selections()
                self.set_selections(text)
                self.settle()
            self.stop_when_over()
            for loan in self._last:
                loan.key_is_next()

        if self._press is None:
            _stop_if_blocked(text, self)
        with typist.last_paste.synthetic():
            if self._press is None or not self._press(paste_key, before):
                # again: the selections end with a connection that was lost
                self.set_selections(text)
                raise PasteNotSent(self._not_sent if self._press is None else _why_no_key())
            for loan in (self._xwayland or {}).values():
                loan.sent = True        # text_to_leave() asks; it was never said here (#380)
            typist.last_paste.arm(text, target)
        return True, 0, note


def _wait_for_a_read(loans, seconds):
    """Until anybody has read one of `loans` since the key, at most `seconds`, and then until nobody has asked
    for x11_loan.QUIET_S; ends when somebody has copied something else."""
    end = loans[0].key_at + seconds
    while loans[0].ours() and time.monotonic() < end:
        if any(loan.was_read() for loan in loans):
            break
        time.sleep(x11_loan.POLL_S)
    else:
        return
    end = time.monotonic() + x11_loan.QUIET_TIMEOUT_S
    while loans[0].ours() and time.monotonic() < min(end, max(loan.asked_at for loan in loans) + x11_loan.QUIET_S):
        time.sleep(x11_loan.POLL_S)


def _what_became_on_wayland(loans, old, known):
    """_what_became_of(), where nobody knows who has read the text. `known`: nothing newer is there."""
    key_at = loans[0].key_at
    read = [at for loan in loans if (at := loan.first_read()) is not None]
    who = f'read {(min(read) - key_at) * 1000:.0f} ms after the key' if read else 'nobody read it'
    if loans[0].followed:
        now = 'the next text is on the clipboard, and will put the old content back'
    elif not known:
        now = 'something newer is on the clipboard'
    elif old is LOST:
        now = 'the text stays on the clipboard, the old content was not kept'
    else:
        now = 'the clipboard is empty again' if old is None else 'the old content is back'
    return f'Clipboard: {who}; {now}, {(time.monotonic() - key_at) * 1000:.0f} ms after the key.'


def _read_through_xwayland(which):
    """A content in data-control's form, None or LOST; what our own last paste kept, when that is there."""
    clipboard = _xwayland_clipboards[which]
    last = clipboard.last()
    had_ended = last is None or clipboard.owner_ended()
    if last is not None and (last.ours() or clipboard.echo(last, _first_look_s()) is not None):
        return None if last.told else _from_x11(last.saved)
    content = x11_clipboard.read(CLIPBOARD_READ_TIMEOUT_S, which.upper())
    _say_how_it_was_asked()
    content, ours = _without_our_text(clipboard, last, content, had_ended)
    if content is None and not ours:
        content, ours = _without_our_text(clipboard, last, _read_x11_selection(which), had_ended)
        if content is None and not ours and not clipboard.is_empty():
            return LOST
    if ours:
        return None if last.told else _from_x11(last.saved)
    return None if content == {} else _from_x11(content)        # ({}: an owner that gives nothing)


def _from_x11(content):
    if isinstance(content, str) and content is not LOST:
        return data_control.text_content(content)
    return {name: data for name, (_kind, _size, data) in content.items()} if isinstance(content, dict) else content


def _for_x11(content):
    """The other way round: a plain text is a str there."""
    if not isinstance(content, dict):
        return content
    if set(content) <= TEXT:
        return next(iter(content.values())).decode('utf-8', 'replace')
    return {name: (name, 8, data) for name, data in content.items()}


class _XdotoolKey:
    """One xdotool that presses `chord`, waited for on a thread of its own (#405). After _KEY_TIMEOUT_S it is
    ended, or its key would come whenever the X server goes on, into whatever window is in front then (9 of 30
    times into another one). But the server may have read the press of Ctrl and not its release, and Ctrl or V
    would stay down for good (117 of 150 times). So a second xdotool lifts them; that one is never ended, and
    does its work when the server goes on."""

    # --clearmodifiers may press the right one again, when the user held that
    SIDES = {'ctrl': ('Control_L', 'Control_R'), 'shift': ('Shift_L', 'Shift_R')}

    def __init__(self, chord):
        self.code = self.ended_at = None
        self.lifted = False                         # it was ended; `code` is that of the xdotool that lifts
        self.late, self.target = False, None        # was the user told so, and the window it was meant for
        self._thread = threading.Thread(target=self._press, args=(chord,), name='xdotool-key', daemon=True)
        self._thread.start()

    def _press(self, chord):
        try:
            self.code = subprocess.run(['xdotool', 'key', '--clearmodifiers', chord],
                                       timeout=_KEY_TIMEOUT_S).returncode
        except subprocess.TimeoutExpired:
            self.lifted = True
            # (V first: without Ctrl it would be typed)
            up = [side for name in reversed(chord.split('+')) for side in self.SIDES.get(name, (name,))]
            try:
                self.code = subprocess.run(['xdotool', *(word for key in up for word in ('keyup', key))]).returncode
            except OSError:
                pass
        except OSError:
            pass
        self.ended_at = time.monotonic()

    def is_through(self, seconds):
        self._thread.join(seconds)
        if self._thread.is_alive():
            return False
        return True

    def takes(self, loan):
        """What is on the clipboard now is what the late key will paste."""
        try:
            loan.key_is_next(self.target)
        except x11_loan.Busy:
            pass


_pressing = None        # the last _XdotoolKey, until it has ended


def _xdotool_is_through(seconds):
    global _pressing
    key = _pressing
    if key is None:
        return True
    if not key.is_through(seconds):
        return False
    _pressing, loan = None, _x11_clipboard.last()
    if key.late and key.code == 0 and loan is not None:
        loan.key_came_late(key.ended_at)        # the next paste waits until its text is read
    return True


def _press_with_xdotool(chord):
    """Whether xdotool sent `chord`. It does not when it is missing, ends with an error (the X server has no
    room for another program, for example), or does not end within _KEY_TIMEOUT_S (_why_no_key says which). In
    the last case the key may have been sent and come later, and until its keys are lifted there is no other."""
    global _pressing
    if not _xdotool_is_through(_KEY_TIMEOUT_S):
        return False
    key = _pressing = _XdotoolKey(chord)
    return _xdotool_is_through(_KEY_TIMEOUT_S) and key.code == 0 and not key.lifted


def _why_no_key(target=None):
    """After _press_with_xdotool failed; `target`: the window that the key was for."""
    if _xdotool_is_through(0):
        return NO_PASTE_KEY
    _pressing.late, _pressing.target = True, target
    return PASTE_KEY_LATE


def route_for_session():
    """The route of this platform and session."""
    if sys.platform == 'win32':
        return WindowsRoute()
    return WaylandRoute() if wayland_session.is_wayland() else X11Route()


# typewrite()'s `target` when it is the window that remember_target_window() saw
REMEMBERED = object()
# ... and when nobody knows which window it is for: no key is sent, the text goes to the clipboard (#296)
NO_WINDOW = object()


class TakeText(str):
    """The text of one take on its way from the recorder to the paste, with the window that was in front when
    that take began (`target`; None: the desktop did not name one)."""

    def __new__(cls, text, target):
        made = super().__new__(cls, text)
        made.target = target
        return made


class InputSimulator:
    """Inserts transcribed text using the configured `post_processing.input_method`."""

    _route = None
    # (class level: tests build with __new__)
    _key_lock = threading.Lock()    # held while a key of _type_with_pynput is down
    _ended = False                  # cleanup() was called

    @property
    def route(self):
        """Chosen once; here and not only in __init__, because tests build with __new__."""
        if self._route is None:
            self._route = route_for_session()
        return self._route

    def __init__(self):
        self._route = route_for_session()
        self.input_method = ConfigManager.get_config_value('post_processing', 'input_method')
        # Window focused when the newest recording began; see remember_target_window(), which alone sets it.
        self.target_window_id = None
        # Tracks the most recent paste so it can be replaced; main.py wires it up further.
        self.last_paste = LastPaste()
        if wayland_session.is_wayland():
            self.last_paste.mark_unsupported('a Wayland session does not tell which window is in front')
        self.dotool_process = None
        needs_keyboard = (self.input_method == 'pynput'
                          or (self.input_method == 'clipboard' and sys.platform == 'win32'))
        if needs_keyboard:
            self.keyboard = PynputController()
        elif self.input_method == 'dotool':
            # One long-lived dotool reading commands from our pipe.
            self.dotool_process = subprocess.Popen('dotool', stdin=subprocess.PIPE, text=True)

    # How many recordings have started; take_over() compares it (class level: tests build with
    # __new__)
    takes = 0
    # #254: windows of this program that are never a paste's target (the view that places the
    # status label), as ids; set on the GUI thread as a whole, read when a recording starts
    own_targets = frozenset()
    target_window_id = None     # (the class's too: tests build with __new__)

    def remember_target_window(self):
        """Record the focused window, before our own status window can take the focus.

        Called when recording starts; the value is kept until the next call. Returns the number
        of this take, for take_over().
        """
        self.takes += 1
        take = self.takes
        window = self.route.target()
        if window and window not in self.own_targets:
            window = TargetWindow(window, window_identity(window))
        self.target_window_id = self.target_for(window)
        # Windows: text that is typed never takes the clipboard, so nobody is asked for what is there
        if self.input_method == 'clipboard' or not isinstance(self.route, WindowsRoute):
            self.route.recording_started()
        return take

    def target_for(self, window):
        """What to note as the target of a later paste while `window` has the focus: `window`, or
        OWN_TARGET for one of own_targets. Marked now: that window is gone before the paste."""
        return OWN_TARGET if window in self.own_targets else window

    _entry_windows = None

    @property
    def entry_windows(self):
        """Which window each entry of the correction window was dictated in (#289); see `route` for why here."""
        if self._entry_windows is None:
            self._entry_windows = EntryWindows()
        return self._entry_windows

    def window_of_this_take(self):
        """The EntryWindow of the recording that has just begun (remember_target_window())."""
        window = self.target_window_id
        return EntryWindow(window, window.identity if isinstance(window, TargetWindow) else window_identity(window))

    def take_over(self, take):
        """Take number `take` has ended, pasted or not (#180): a cancelled or too short take never
        reaches typewrite(), so this is where the route hears that it is over. Nothing when a newer
        take has begun meanwhile: what the route holds is that take's. On the typing worker,
        behind the take's own paste."""
        with _TYPING_LOCK:
            if take == self.takes:
                self.route.paste_over()

    def until(self, deadline, work, *args, **kwargs):
        """On the typing worker, for a text that waited when the program ended (#496): `work(...)`, one of the
        two below, sends no key and takes no clipboard after `deadline` (time.monotonic())."""
        self.route.over_at = deadline
        try:
            self.route.stop_when_over()
            work(*args, **kwargs)
        except TimeIsOver:
            ConfigManager.console_print('Exit: a dictation that waited was not pasted in time.')
        finally:
            self.route.over_at = None

    _has_begun = False      # the text under way is on the clipboard, or its characters are being typed

    def limit_what_has_not_begun(self, deadline):
        """The program ends while the typing worker has a dictation (#511). True when nothing of it is anywhere
        yet, because a key of the user's is still down or a window comes to the front: then it is like one that
        waits, sends no key and takes no clipboard after `deadline`, and somebody has to wait for it. One that
        has begun is cleanup()'s. One that has its limit already keeps it, and has been waited for: at SIGTERM the
        end of the typing comes twice."""
        if self._has_begun or self.route.has_the_clipboard() or self.route.over_at is not None:
            return False
        self.route.over_at = deadline       # (it may begin at this moment: then it has this limit too)
        return True

    def typewrite(self, text, replace=None, target=REMEMBERED, only_there=None):
        """Insert `text`; with a ReplaceRequest, first erase the previous paste if allowed.

        Returns a PasteResult. Only the clipboard method can honour `replace` (X11 and Windows).

        `target`: the window `text` is for (None: the one in front). Without it, the one that
        remember_target_window() saw last, which may be that of a newer recording by now. NO_WINDOW: nobody
        knows it, so this is PasteNotSent(WINDOW_UNKNOWN).

        `only_there`: the EntryWindow that `target` is of (#289). TargetWindowGone when that window is closed,
        also when another one has its number now; PasteNotSent(ANOTHER_WINDOW) when it does not come to the
        front, also in a Wayland session, where a window that has a name is an X11 one.

        Callable from any thread (rc.6 item 17: dictation results are typed by a worker; so is a
        correction where corrects_on_the_worker(), else it comes from the GUI thread). One insertion at a
        time, so the keystrokes of two never interleave.

        Raises PasteNotSent, with the text on the clipboard, when blocked_reason() forbids keys, or when they
        could not be sent; so does TargetWindowGone.
        """
        with _TYPING_LOCK:
            try:
                # #424: a blank text is left to _typewrite(), which skips it: the clipboard stays as it is
                if target is NO_WINDOW and text and text.strip():
                    self.route.set_selections(text)
                    raise PasteNotSent(WINDOW_UNKNOWN)
                if target is REMEMBERED:
                    return self._typewrite(text, replace)
                return self._typewrite(text, replace, target, only_there)
            finally:
                self._has_begun = False
                self.route.paste_over()
                ending, self.route.ending = self.route.ending, None
                if ending is not None and not ending.expected:
                    ending.settle()         # nobody looks: the keys going out is all that is known

    def paste_into(self, target, text):
        """Insert a whole continuous session's `text` into `target`, the window that had the focus
        when the session started (#75); returns the PasteResult.

        When that window is gone nothing is typed: `text` goes to the clipboard and
        TargetWindowGone is raised (the typing worker reports it). A `target` of None (the
        platform would not name the window) cannot be checked and is pasted to the focus, as
        every dictation was before.
        """
        with _TYPING_LOCK:
            try:
                # (--simulate-error target-gone spends its kind here: a live window counts as
                # closed)
                if text and text.strip() and target and target != OWN_TARGET \
                        and (simulate.take('target-gone') or not window_exists(target)):
                    self.route.set_selections(text)
                    raise TargetWindowGone(target)
                return self._typewrite(text, None, target)
            finally:
                self._has_begun = False
                self.route.paste_over()

    def _typewrite(self, text, replace, target=REMEMBERED, only_there=None):
        if not text or not text.strip():
            ConfigManager.console_print('Nothing to insert; skipping.')
            return PasteResult(False, 0, None)
        simulate.fire('paste')      # #69: the dev switch's failed paste (a no-op without it)
        meant = self.target_window_id if target is REMEMBERED else target
        if meant == OWN_TARGET or meant in self.own_targets:
            # #254: it would go to a sample, or to whatever is in front once that is gone
            self.route.set_selections(text)
            raise PasteNotSent(OWN_WINDOW)
        _stop_if_blocked(text, self.route)
        if (number_was_given_away(meant) if only_there is None else
                window_identity(target) != only_there.identity):
            self.route.set_selections(text)
            raise TargetWindowGone(meant)

        delay = ConfigManager.get_config_value('post_processing', 'writing_key_press_delay')
        method = self.input_method
        if method == 'clipboard':
            return self._typewrite_clipboard(text, replace, target, only_there)
        window = getattr(self, 'target_window_id', None) if target is REMEMBERED else target
        # (in a Wayland session most windows have no name)
        if window and (only_there is not None or not wayland_session.is_wayland()):
            # #353: these type into the window in front, whichever that is
            self.route.activate(window)
            self.route.only_into(window, text, again=False)
        else:
            window = None
        self.route.stop_when_over()
        self._has_begun = True
        if method == 'pynput':
            self._type_with_pynput(text, delay, window)
        elif method == 'ydotool':
            if not run_command(['ydotool', 'type', '--key-delay', str(delay * 1000), '--', text]):
                self.route.set_selections(text)
                raise PasteNotSent(NOT_TYPED)
        elif method == 'dotool':
            self._type_with_dotool(text, delay)
        # Any other method value sends nothing yet still reports success (spec quirk, kept).

        self.last_paste.mark_unsupported(f'input_method {method} cannot be replaced')
        note = f'input_method is {method}, not clipboard' if replace is not None else None
        return PasteResult(True, 0, note)

    def _type_with_pynput(self, text, delay, window):
        """`window`: the one that has to stay in front, or None when nobody can tell which one is. Whatever
        stops it after the first character, a part of the text is there: TYPING_STOPPED."""
        checked = time.monotonic()
        for typed, char in enumerate(text):
            self.route.stop_when_over()
            if time.monotonic() - checked >= _TYPING_CHECK_S:       # a long text takes seconds
                reason = blocked_reason()
                if reason is None and window and active_window_id() not in (window, None):  # (None: no answer)
                    reason = ANOTHER_WINDOW
                if reason is not None:
                    self.route.set_selections(text)
                    if reason == ANOTHER_WINDOW and not window_exists(window):
                        raise TargetWindowGone(window)
                    raise PasteNotSent(TYPING_STOPPED if typed else reason)
                checked = time.monotonic()
            with self._key_lock:
                if self._ended:
                    return
                self.keyboard.press(char)
                self.keyboard.release(char)
            time.sleep(delay)

    def _type_with_dotool(self, text, delay):
        # A line is a command: what stands behind a line end in the text would be the next one.
        text = postprocess.one_line(text)
        pipe = self.dotool_process.stdin
        pipe.write(f'typedelay {delay * 1000}\n')
        pipe.write(f'type {text}\n')
        pipe.flush()

    def _typewrite_clipboard(self, text, replace=None, target=REMEMBERED, only_there=None):
        """Paste `text` through the clipboard into the target window, then restore it."""
        route = self.route
        deletes = replace is not None and route.WAITS_WHILE_DELETING
        shift_may_stay = deletes and window_class(
            self.target_window_id if target is REMEMBERED else target) in SHIFT_BACKSPACE_DELETES
        if shift_may_stay:
            wait_for_keys_before_deletion()     # (one that stays down is seen before the first BackSpace)
        else:
            _wait_for_the_paste_key()
        # #405: the key of the paste before may still come. It would paste this text, and ours would do so again.
        on_the_gui = threading.current_thread() is threading.main_thread()
        not_now = (route.prepare() if _xdotool_is_through(X11_GUI_WAITS_S if on_the_gui else _KEY_TIMEOUT_S)
                   else PASTE_KEY_LATE)
        route.stop_when_over()
        if not_now:
            route.set_selections(text)
            late, loan = _pressing, _x11_clipboard.last()
            if not_now == PASTE_KEY_LATE and late is not None and loan is not None:
                late.takes(loan)
            raise PasteNotSent(not_now)
        saved = route.read_selections()

        target = (self.target_window_id if target is REMEMBERED else target) or route.target()
        if target:
            route.activate(target)

        exact = self._exact_replacer()
        why_not = None
        if exact is not None and replace is not None and replace.old is not None:
            result, replace, why_not = self._replace_exactly(exact, route, text, replace, target)
            if result is not None:
                return result

        erase, note = self._replace_plan(replace, target)
        note = note or why_not

        paste_key = route.paste_key(target)
        ConfigManager.console_print(
            f'Pasting into window {target} (class {window_class(target) or "unknown"}) '
            f'with {paste_key}.')

        route.stop_when_over()
        route.set_selections(text)
        self._has_begun = True
        if not (deletes and erase):
            if shift_may_stay:                  # refused: what waits for Shift is a plain paste now
                _wait_for_the_paste_key()
            route.settle()
        if only_there is not None and wayland_session.is_wayland():     # (elsewhere press_paste() looks itself)
            route.only_into(target, text)
        route.report = self._report_paste
        route.deleted, route.ending = 0, Ending()

        def ended(error):       # (on any thread, perhaps after the next paste)
            if error is not None and self.last_paste.text == text:
                self.last_paste.disarm('no program read the pasted text')
        route.ending.then(ended)
        try:
            pasted, replaced, note = route.press_paste(self, text, target, paste_key, erase, replace, note)
            route.deleted = replaced or route.deleted
            self._after_the_keys(exact, route, text, target, saved)
        except Exception as error:
            # The one place that all ways go through (#352): whoever hears of the failure must know what is
            # gone.
            error.replaced = route.deleted
            if route.deleted:
                self.last_paste.disarm('the paste did not go out cleanly')
            raise
        return PasteResult(pasted, replaced, note, ending=route.ending if replaced and pasted else None)

    def _after_the_keys(self, exact, route, text, target, saved):
        if exact is not None:
            # on its own thread it looks for the text in the field, for a correction later (#85)
            if target:
                exact.pasted(text, int(target))
            else:
                exact.forget()

        if saved is not None:
            if not isinstance(route, WindowsRoute):     # (there restore() counts from the reading itself, #387)
                time.sleep(CLIPBOARD_RESTORE_DELAY)
            try:
                route.restore(saved)
            except (PasteNotRead, ClipboardBusy):
                self.last_paste.disarm('no program read the pasted text')
                raise
            if simulate.take('clipboard-not-kept'):
                self._report_paste(ClipboardNotKept())

    # -- the exact replacement of a correction (#85, whispernib/accessibility) ------------------

    _replacer = None

    def waits_for_the_clipboard(self):
        """Does a paste here wait for other programs: for the clipboard's owner, for the one that reads the
        text, and for the paste before it? Then the GUI thread does not paste (corrects_on_the_worker)."""
        return sys.platform == 'win32' and self.input_method == 'clipboard'

    def corrects_on_the_worker(self):
        """Would a correction hold our windows up (main.paste_correction)? On Windows because it waits for other
        programs, on X11 because the old text is deleted key by key, 8.6 ms for each character (#528)."""
        return self.waits_for_the_clipboard() or (
            self.input_method == 'clipboard' and self.route.WAITS_WHILE_DELETING)

    def exact_replace_on(self):
        """Is the setting on, and does it mean anything here? Reads the setting only."""
        return (self.waits_for_the_clipboard()
                and ConfigManager.get_config_value('post_processing', 'exact_replace') is True)

    def _exact_replacer(self):
        """The Replacer while the setting is on, else None. With the setting off its package is never
        imported, and switching it off ends its thread and forgets the last paste."""
        if not self.exact_replace_on():
            replacer, self._replacer = self._replacer, None
            if replacer is not None:
                replacer.close()
        elif self._replacer is None:
            from whispernib.accessibility.replacer import Replacer
            self._replacer = Replacer()
        return self._replacer

    def _replace_exactly(self, exact, route, text, replace, target):
        """Select the old text where it is, and paste `text` over it. Returns (result, replace, reason):
        a PasteResult when that is the end of it; else None, the ReplaceRequest the ordinary paste may
        still honour (None: no BackSpace may be sent), and why the exact way was not taken."""
        from whispernib.accessibility import rules
        if not target or active_window_id() != target:
            return None, replace, None                  # _replace_plan() says the same
        try:
            new = rules.wanted(text)
        except rules.Refused as error:                  # nothing, or several lines
            return None, replace, error.reason
        last, moves = self.last_paste, self.last_paste.moves
        answer = exact.select(replace.old, int(target))
        if answer.action == rules.BACKSPACE:
            return None, replace, answer.reason
        if answer.action == rules.PLAIN:
            return None, None, answer.reason
        if answer.action == rules.NOTIFY:
            # no key: the text waits on the clipboard (paste_over() leaves it there), and the user looks
            route.set_selections(text)
            last.disarm(answer.reason)
            return PasteResult(False, 0, answer.reason, EXACT_UNKNOWN), None, None

        def guard():
            if active_window_id() != target:
                return 'the target window lost the focus'
            if last.moves != moves or not last.monitor_ok():
                return 'a key or a click came after the old text was selected'
            if not exact.still_selected():
                return 'the old text is not selected any more'
            return None

        ConfigManager.console_print(f'Replacing the last paste in window {target} where it is.')
        route.set_selections(new)
        route.settle()
        route.report = self._report_paste
        try:
            route.press_over_selection(self, new, target, guard)
        except _NotOverTheSelection as error:
            exact.cancel()
            route.read_selections()         # the next set_selections() takes this one's place
            return None, None, str(error)
        except BaseException:
            last.disarm('the paste did not go out cleanly')
            exact.forget()
            raise
        seen = exact.arrived(new, lambda: last.moves == moves)
        if not seen:
            # as above; and no Ctrl+Z either (docs/research/accessibility-replace.md, section 7)
            last.disarm('nobody saw whether the correction arrived')
            reason = 'the new text was not seen after the paste'
            return PasteResult(False, 0, reason, EXACT_UNKNOWN), None, None
        last.replaced_in_place(text, target)
        try:
            route.restore(True)
        except (PasteNotRead, ClipboardBusy):       # the text is there, so somebody has read it
            pass
        done = EXACT_CARET_BEHIND if seen == rules.CARET_BEHIND else EXACT_DONE
        return PasteResult(True, len(replace.old), None, done), None, None

    def _report_paste(self, error):
        """What typewrite() does not raise (any thread): a PasteNotRead or ClipboardBusy that became known
        after it had returned, or a ClipboardNotKept, after which the paste is as good as any."""
        from whispernib import error_log
        if isinstance(error, (PasteNotRead, PasteOvertaken, ClipboardBusy)):
            self.last_paste.disarm('no program read the pasted text')
        error_log.report(error, stage='paste')

    @staticmethod
    def _replace_plan(replace, target):
        """Decide how many characters to erase first: returns (count, reason-if-refused)."""
        if replace is None:
            return 0, None
        if not target:
            return 0, 'no target window is known'
        if wayland_session.is_wayland():
            # every Wayland window looks the same from here (or like no window at all)
            return 0, 'a Wayland session does not tell which window is in front'
        # Focus is read back after activation: erasing in the wrong window destroys text.
        if active_window_id() != target:
            return 0, 'the target window did not take focus'
        return replace.chars, None

    def cleanup(self):
        """The program ends: leave the clipboard to somebody who stays, and stop the dotool child, if one
        is running. Safe to call more than once.

        The child is signalled but not waited for (spec quirk, kept).
        """
        # #405: a character that is being typed: its key goes up again, and no other one goes down
        self._ended = True
        if self._key_lock.acquire(timeout=X11_LOOK_S):
            self._key_lock.release()
        self.route.leave()
        if self._replacer is not None:
            self._replacer.close()
        if self.dotool_process:
            os.kill(self.dotool_process.pid, signal.SIGINT)
            self.dotool_process = None
