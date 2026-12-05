import subprocess
import os
import signal
import sys
import time
from collections import namedtuple
import pyperclip
from pynput.keyboard import Controller as PynputController
from pynput.keyboard import Key

from last_paste import LastPaste
from utils import ConfigManager

# Upper bound on reading the clipboard before a paste. Reading CLIPBOARD on X11 asks the
# selection's OWNER to answer; with no bound, a silent owner blocks the GUI thread forever.
CLIPBOARD_READ_TIMEOUT_S = 1.0


# How long to wait for the user to let go of Shift/Ctrl/Alt/Super before sending keys.
MODIFIER_RELEASE_TIMEOUT_S = 1.5
MODIFIER_POLL_S = 0.02


def held_modifier_keycodes():
    """Keycodes of modifier keys the X server currently reports as down (empty off X11)."""
    try:
        from Xlib import display
        d = display.Display()
        try:
            keymap = d.query_keymap()
            mods = {kc for group in d.get_modifier_mapping() for kc in group if kc}
        finally:
            d.close()
    except Exception:
        return set()
    return {kc for kc in mods if keymap[kc // 8] & (1 << (kc % 8))}


def wait_for_modifiers_released(timeout=MODIFIER_RELEASE_TIMEOUT_S):
    """Block until no modifier key is held, or `timeout` passes. Returns True if released.

    Why (2026-10-23): Shift+Enter in the correction popup starts the paste ~150 ms later,
    usually with Shift still down. `xdotool key --clearmodifiers` lifts held modifiers
    before its keys and PRESSES THEM AGAIN afterwards; if the user let go of Shift in the
    meantime, xdotool re-pressed a Shift nobody was holding, it stayed logically down,
    and the user's next Enter arrived as Shift+Enter. With nothing held when xdotool
    starts, it has nothing to restore.
    """
    if sys.platform == 'win32':
        return True
    deadline = time.monotonic() + timeout
    while held_modifier_keycodes():
        if time.monotonic() >= deadline:
            return False
        time.sleep(MODIFIER_POLL_S)
    return True


def read_clipboard_for_restore():
    """The current clipboard text, to restore after pasting; None if unreadable.

    Deadlock found 2026-10-23 (stack dumped via SIGUSR1): the GUI thread sat in
    pyperclip.paste() -> `xclip -o` with no timeout, and the clipboard owner was this very
    process (the correction popup is a Qt text box, so a Ctrl+C there makes Qt the owner).
    xclip waited for Qt to answer the selection request; Qt could not, because its thread
    was the one waiting. So: ask Qt directly when it owns the clipboard, and otherwise
    bound the xclip read so a hung owner costs a second, not the whole app.
    """
    try:
        from PySide6.QtWidgets import QApplication
        app = QApplication.instance()
        if app is not None and app.clipboard().ownsClipboard():
            return app.clipboard().text()
    except Exception:
        pass
    if sys.platform != 'win32':
        try:
            out = subprocess.run(['xclip', '-selection', 'clipboard', '-o'],
                                 capture_output=True, timeout=CLIPBOARD_READ_TIMEOUT_S)
        except (subprocess.TimeoutExpired, OSError):
            return None
        if out.returncode != 0:
            return None  # empty clipboard, or no text target
        try:
            # A screenshot on the clipboard is a PNG; decoding it raised UnicodeDecodeError
            # and aborted the app on every dictation (2026-10-01). Not text: not restored.
            return out.stdout.decode('utf-8')
        except UnicodeDecodeError:
            return None
    try:
        return pyperclip.paste()
    except (pyperclip.PyperclipException, UnicodeDecodeError):
        return None

# Milliseconds between the BackSpaces of a replace. 8 ms is xdotool's own neighbourhood
# (its default is 12) and fast enough that a sentence goes in well under a second.
BACKSPACE_DELAY_MS = 8

# What typewrite() did. `replaced` is how many characters were BackSpaced away (0 for a
# plain paste); `note` says why a requested replace was downgraded to a plain paste.
PasteResult = namedtuple('PasteResult', 'pasted replaced note')

# ReplaceRequest.guard is evaluated atomically right before the first BackSpace and returns
# None to go ahead or the name of the guard that now forbids it.
ReplaceRequest = namedtuple('ReplaceRequest', 'chars guard')

# Seconds to wait after putting text on the clipboard before sending the paste
# keystroke. pyperclip hands off to xclip, which forks a process that owns the X
# selection; pasting before it is ready yields the previous clipboard contents.
CLIPBOARD_SETTLE_DELAY = 0.15

# Seconds to wait after the paste keystroke before restoring the previous clipboard.
# The target application fetches the selection asynchronously once it sees the paste
# keystroke, so restoring too eagerly makes it paste the restored text instead.
CLIPBOARD_RESTORE_DELAY = 0.4

DEFAULT_PASTE_KEY = 'ctrl+v'

# Applications whose paste shortcut is not Ctrl+V, keyed by the class name that
# `xdotool getwindowclassname` reports (compared case-insensitively).
#
# urxvt has no Ctrl+V binding at all. Its manual, under "Pasting", gives Shift+Insert
# for the PRIMARY selection and Ctrl+Meta+V for CLIPBOARD. Sending Ctrl+V there does
# nothing at all and reports no error, which is exactly how this was discovered.
#
# Meta_L is named explicitly rather than using xdotool's `alt` alias, and that detail
# is load-bearing. `alt` resolves to Alt_L, and keyd remaps this keyboard's left Alt
# to Super (`leftalt = layer(meta)` in /etc/keyd/default.conf), which leaves Alt_L
# bound to no keycode in the X modifier map:
#
#     mod1    Alt_R (0x6c),  Meta_L (0xcd)
#     mod4    Super_L (0x85),  Super_R (0x86),  Super_L (0xce)
#
# xdotool then binds Alt_L to a spare keycode that belongs to no modifier, so the
# synthetic keystroke never sets the Mod1 bit that urxvt tests for, and the paste is
# silently dropped. Meta_L is in mod1, so it produces a real Mod1. Verified by
# sending each candidate to a urxvtc client and checking what arrived: ctrl+alt+v
# delivered nothing, ctrl+Meta_L+v delivered the text cleanly.
#
# Add an entry here for any other application that turns out to swallow the paste.
PASTE_KEY_BY_WINDOW_CLASS = {
    'urxvt': 'ctrl+Meta_L+v',
}


def _xdotool(*args, timeout=3):
    """Run xdotool and return its stripped stdout, or None if the call failed."""
    try:
        result = subprocess.run(
            ['xdotool', *args], capture_output=True, text=True, timeout=timeout, check=True,
        )
    except (subprocess.SubprocessError, OSError):
        return None
    return result.stdout.strip()


if sys.platform == 'win32':
    import ctypes
    _user32 = ctypes.windll.user32


def active_window_id():
    """Return the id of the currently focused window, or None."""
    if sys.platform == 'win32':
        return str(_user32.GetForegroundWindow() or '') or None
    return _xdotool('getactivewindow') or None


def window_class(window_id):
    """Return the lower-cased class name of a window, or an empty string."""
    if not window_id:
        return ''
    if sys.platform == 'win32':
        buf = ctypes.create_unicode_buffer(256)
        _user32.GetClassNameW(int(window_id), buf, 256)
        return buf.value.lower()
    return (_xdotool('getwindowclassname', window_id) or '').lower()


def activate_window(window_id):
    """Give `window_id` keyboard focus, as `xdotool windowactivate --sync` does on X11."""
    if sys.platform == 'win32':
        # Windows only lets the foreground process hand focus on; the correction popup is
        # in the foreground when its paste runs, so this is allowed.
        hwnd = int(window_id)
        if _user32.IsIconic(hwnd):
            _user32.ShowWindow(hwnd, 9)  # SW_RESTORE
        _user32.SetForegroundWindow(hwnd)
        for _ in range(20):  # --sync: wait until it really has focus
            if _user32.GetForegroundWindow() == hwnd:
                break
            time.sleep(0.01)
        return
    _xdotool('windowactivate', '--sync', window_id)


def paste_key_for_window(window_id):
    """
    Return the keystroke that pastes the clipboard into the given window.

    Falls back to DEFAULT_PASTE_KEY whenever the window cannot be identified, which
    is the right guess for the overwhelming majority of applications.
    """
    return PASTE_KEY_BY_WINDOW_CLASS.get(window_class(window_id), DEFAULT_PASTE_KEY)

def run_command_or_exit_on_failure(command):
    """
    Run a shell command and exit if it fails.

    Args:
        command (list): The command to run as a list of strings.
    """
    try:
        subprocess.run(command, check=True)
    except subprocess.CalledProcessError as e:
        print(f"Error running command: {e}")
        exit(1)

class InputSimulator:
    """
    A class to simulate keyboard input using various methods.
    """

    def __init__(self):
        """
        Initialize the InputSimulator with the specified configuration.
        """
        self.input_method = ConfigManager.get_config_value('post_processing', 'input_method')
        self.dotool_process = None
        self.target_window_id = None
        # What was pasted last, and whether it can still be replaced in place. Kept here
        # because only this class knows when a paste actually went out.
        self.last_paste = LastPaste()

        if self.input_method == 'pynput' or (self.input_method == 'clipboard' and sys.platform == 'win32'):
            self.keyboard = PynputController()
        elif self.input_method == 'dotool':
            self._initialize_dotool()

    def remember_target_window(self):
        """
        Record which window the transcription should be inserted into.

        This has to happen when the hotkey is pressed, not when the text is ready.
        The status window is a Qt.Tool window shown without WA_ShowWithoutActivating,
        so it takes focus while recording; whether it still holds focus at paste time
        depends on pointer position and timing under a focus-follows-mouse window
        manager. Reading the focused window at paste time is therefore a race, and
        losing it sends the paste to the status window instead of the editor.
        """
        self.target_window_id = active_window_id()

    def _initialize_dotool(self):
        """
        Initialize the dotool process for input simulation.
        """
        self.dotool_process = subprocess.Popen("dotool", stdin=subprocess.PIPE, text=True)
        assert self.dotool_process.stdin is not None

    def _terminate_dotool(self):
        """
        Terminate the dotool process if it's running.
        """
        if self.dotool_process:
            os.kill(self.dotool_process.pid, signal.SIGINT)
            self.dotool_process = None

    def typewrite(self, text, replace=None):
        """
        Simulate typing the given text with the specified interval between keystrokes.

        Args:
            text (str): The text to type.
            replace (ReplaceRequest, optional): BackSpace over the previous paste first.
                Honoured only by the clipboard method, and only if its guard still
                passes at the last moment; otherwise this is a plain paste and the
                returned PasteResult.note says why.

        Returns:
            PasteResult: whether anything was inserted, and whether it replaced text.
        """
        # A recording that was too short, or one the VAD filter emptied out, still
        # reaches here with nothing in it. Inserting nothing is not harmless for the
        # clipboard method: it clears the clipboard, sends the paste keystroke, then
        # restores the previous contents 0.4 s later. X11 selection fetches are
        # asynchronous, so a target that reads the selection after the restore pastes
        # whatever was on the clipboard beforehand -- an unrelated fragment appearing
        # out of nowhere. Nothing to insert means nothing to do.
        if not text.strip():
            ConfigManager.console_print('Nothing to insert; skipping.')
            return PasteResult(False, 0, None)

        interval = ConfigManager.get_config_value('post_processing', 'writing_key_press_delay')
        if self.input_method == 'clipboard':
            return self._typewrite_clipboard(text, replace)
        if self.input_method == 'pynput':
            self._typewrite_pynput(text, interval)
        elif self.input_method == 'ydotool':
            self._typewrite_ydotool(text, interval)
        elif self.input_method == 'dotool':
            self._typewrite_dotool(text, interval)
        # Typed, not pasted: nothing is tracked for these, so nothing may stay armed.
        self.last_paste.disarm(f'input_method {self.input_method} cannot be replaced')
        note = f'input_method is {self.input_method}, not clipboard' if replace else None
        return PasteResult(True, 0, note)

    def _typewrite_clipboard(self, text, replace=None):
        """
        Insert text by putting it on the clipboard and sending Ctrl+V via xdotool.

        Character-by-character simulation goes through XTest keysym remapping, which
        is unreliable for CJK and can be intercepted by an input method such as
        fcitx5. Pasting sidesteps both problems and is instant for long passages.
        The previous clipboard contents are restored afterwards.

        Args:
            text (str): The text to insert.
            replace (ReplaceRequest, optional): see typewrite().

        Returns:
            PasteResult
        """
        # The clipboard may hold something that is not text — a screenshot is a PNG, and
        # pyperclip decodes whatever xclip returns as UTF-8, raising UnicodeDecodeError on
        # its first byte (0x89). Uncaught, that aborted the whole app with a core dump on
        # every dictation until the image was replaced (2026-10-01, three restarts in a
        # row). A non-text clipboard is simply not restored afterwards.
        if not wait_for_modifiers_released():
            ConfigManager.console_print('A modifier key is still held after '
                                        f'{MODIFIER_RELEASE_TIMEOUT_S} s; pasting anyway.')
        previous_clipboard = read_clipboard_for_restore()

        # Use the window that was focused when recording started, not whatever holds
        # focus now -- see remember_target_window() for why those differ.
        target = self.target_window_id or active_window_id()
        if target:
            activate_window(target)
            time.sleep(0.05)

        # A replace sends BackSpaces, and BackSpaces go to whatever has focus. Pasting into
        # the wrong window is a nuisance; deleting in it is a loss. So the focus is read
        # back after the activation and the replace is given up unless it is the target.
        replace_chars = 0
        note = None
        if replace:
            if sys.platform == 'win32':
                note = 'replace needs xdotool, which Windows lacks'
            elif not target:
                note = 'no target window is known'
            elif active_window_id() != target:
                note = 'the target window did not take focus'
            else:
                replace_chars = replace.chars

        paste_key = paste_key_for_window(target)
        ConfigManager.console_print(
            f'Pasting into window {target} (class {window_class(target) or "unknown"}) with {paste_key}.'
        )

        pyperclip.copy(text)
        time.sleep(CLIPBOARD_SETTLE_DELAY)

        replaced = 0
        sent = False
        if sys.platform == 'win32':
            # No xdotool on Windows. The paste is a Ctrl chord, which a Chinese IME
            # passes through, whereas pynput's per-character typing sends ASCII as real
            # key presses that the IME composes into pinyin. Same approach as d701bc9 on
            # the GitHub fork's zh-tw-fixes branch.
            with self.keyboard.pressed(Key.ctrl):
                self.keyboard.press('v')
                self.keyboard.release('v')
            sent = True
            self.last_paste.disarm('replace is not supported on Windows')
        else:
            burst_failed = False
            if replace_chars:
                # The guard is re-checked inside synthetic(), atomically with starting the
                # burst: a key typed since the caller's own check must still win.
                with self.last_paste.synthetic(replace.guard) as refused:
                    if refused is not None:
                        note = f'the guard changed before the first BackSpace: {refused}'
                    else:
                        done = subprocess.run(
                            ['xdotool', 'key', '--clearmodifiers', '--repeat', str(replace_chars),
                             '--delay', str(BACKSPACE_DELAY_MS), 'BackSpace'],
                            check=False,
                        )
                        if done.returncode == 0:
                            replaced = replace_chars
                        else:
                            burst_failed = True
                            note = 'the BackSpace burst failed part-way'

            # --clearmodifiers drops any modifier still physically held from the
            # activation hotkey, which would otherwise combine with the paste shortcut.
            # The paste is armed INSIDE the bracket: a key typed after it must disarm it,
            # and once the bracket has closed only a real key can.
            with self.last_paste.synthetic():
                done = subprocess.run(['xdotool', 'key', '--clearmodifiers', paste_key], check=False)
                sent = done.returncode == 0
                if sent and not burst_failed:
                    self.last_paste.arm(text, target)
                else:
                    self.last_paste.disarm('the paste did not go out cleanly')

        if previous_clipboard is not None:
            time.sleep(CLIPBOARD_RESTORE_DELAY)
            pyperclip.copy(previous_clipboard)
        return PasteResult(sent, replaced, note)

    def _typewrite_pynput(self, text, interval):
        """
        Simulate typing using pynput.

        Args:
            text (str): The text to type.
            interval (float): The interval between keystrokes in seconds.
        """
        for char in text:
            self.keyboard.press(char)
            self.keyboard.release(char)
            time.sleep(interval)

    def _typewrite_ydotool(self, text, interval):
        """
        Simulate typing using ydotool.

        Args:
            text (str): The text to type.
            interval (float): The interval between keystrokes in seconds.
        """
        cmd = "ydotool"
        run_command_or_exit_on_failure([
            cmd,
            "type",
            "--key-delay",
            str(interval * 1000),
            "--",
            text,
        ])

    def _typewrite_dotool(self, text, interval):
        """
        Simulate typing using dotool.

        Args:
            text (str): The text to type.
            interval (float): The interval between keystrokes in seconds.
        """
        assert self.dotool_process and self.dotool_process.stdin
        self.dotool_process.stdin.write(f"typedelay {interval * 1000}\n")
        self.dotool_process.stdin.write(f"type {text}\n")
        self.dotool_process.stdin.flush()

    def cleanup(self):
        """
        Perform cleanup operations, such as terminating the dotool process.
        """
        if self.input_method == 'dotool':
            self._terminate_dotool()
