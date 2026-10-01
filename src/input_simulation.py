import subprocess
import os
import signal
import sys
import time
import pyperclip
from pynput.keyboard import Controller as PynputController
from pynput.keyboard import Key

from utils import ConfigManager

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


def active_window_id():
    """Return the id of the currently focused window, or None."""
    return _xdotool('getactivewindow') or None


def window_class(window_id):
    """Return the lower-cased class name of a window, or an empty string."""
    if not window_id:
        return ''
    return (_xdotool('getwindowclassname', window_id) or '').lower()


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

    def typewrite(self, text):
        """
        Simulate typing the given text with the specified interval between keystrokes.

        Args:
            text (str): The text to type.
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
            return

        interval = ConfigManager.get_config_value('post_processing', 'writing_key_press_delay')
        if self.input_method == 'pynput':
            self._typewrite_pynput(text, interval)
        elif self.input_method == 'ydotool':
            self._typewrite_ydotool(text, interval)
        elif self.input_method == 'dotool':
            self._typewrite_dotool(text, interval)
        elif self.input_method == 'clipboard':
            self._typewrite_clipboard(text)

    def _typewrite_clipboard(self, text):
        """
        Insert text by putting it on the clipboard and sending Ctrl+V via xdotool.

        Character-by-character simulation goes through XTest keysym remapping, which
        is unreliable for CJK and can be intercepted by an input method such as
        fcitx5. Pasting sidesteps both problems and is instant for long passages.
        The previous clipboard contents are restored afterwards.

        Args:
            text (str): The text to insert.
        """
        # The clipboard may hold something that is not text — a screenshot is a PNG, and
        # pyperclip decodes whatever xclip returns as UTF-8, raising UnicodeDecodeError on
        # its first byte (0x89). Uncaught, that aborted the whole app with a core dump on
        # every dictation until the image was replaced (2026-10-01, three restarts in a
        # row). A non-text clipboard is simply not restored afterwards.
        try:
            previous_clipboard = pyperclip.paste()
        except (pyperclip.PyperclipException, UnicodeDecodeError):
            previous_clipboard = None

        # Use the window that was focused when recording started, not whatever holds
        # focus now -- see remember_target_window() for why those differ.
        target = self.target_window_id or active_window_id()
        if target:
            _xdotool('windowactivate', '--sync', target)
            time.sleep(0.05)
        paste_key = paste_key_for_window(target)
        ConfigManager.console_print(
            f'Pasting into window {target} (class {window_class(target) or "unknown"}) with {paste_key}.'
        )

        pyperclip.copy(text)
        time.sleep(CLIPBOARD_SETTLE_DELAY)

        if sys.platform == 'win32':
            # No xdotool on Windows. The paste is a Ctrl chord, which a Chinese IME
            # passes through, whereas pynput's per-character typing sends ASCII as real
            # key presses that the IME composes into pinyin. Same approach as d701bc9 on
            # the GitHub fork's zh-tw-fixes branch.
            with self.keyboard.pressed(Key.ctrl):
                self.keyboard.press('v')
                self.keyboard.release('v')
        else:
            # --clearmodifiers drops any modifier still physically held from the
            # activation hotkey, which would otherwise combine with the paste shortcut.
            subprocess.run(['xdotool', 'key', '--clearmodifiers', paste_key], check=False)

        if previous_clipboard is not None:
            time.sleep(CLIPBOARD_RESTORE_DELAY)
            pyperclip.copy(previous_clipboard)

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
