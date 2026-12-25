# Copyright 2026 Iblis Lin <iblis@apache.org>
# SPDX-License-Identifier: Apache-2.0
"""
Remembers the last text WhisperWriter pasted, and decides whether it can be replaced.

Why this exists: Shift+Enter in the correction popup should swap the dictation that was
just pasted for its corrected text, in place -- N BackSpaces, then the new paste. That is
only right if the caret still sits directly after the pasted text. If the user has typed,
clicked or navigated since, the same N BackSpaces delete something else, and that is
text nobody can get back. So the replace is allowed only while the last paste is "armed",
and the whole module is built around one-sided errors:

- a wrong "disarm" costs a plain paste (what the popup did before this existed);
- a wrong "stay armed" costs the user's text.

Every doubtful case is therefore resolved toward disarming, and the exceptions that keep
the paste armed (see `_on_key`) are the short, explicit list of events that provably
do not move the caret. Where a click went is asked of click_place.py (#343); no answer disarms.

State is touched from three places -- the GUI thread (arm, replace), and the pynput
keyboard and mouse listener threads (disarm) -- so every access is under one lock.
"""
import threading
import time
import unicodedata
from contextlib import contextmanager

from whisperwriter.click_place import OWN, TASKBAR, UnknownDesktop
from whisperwriter.key_listener import KeyCode

# How long after one of OUR OWN xdotool sends (paste key, BackSpace burst) keystrokes are
# still taken to be echoes of it. XRecord delivers synthetic keys to pynput just like real
# ones, so without this the paste would disarm itself.
#
# Measured 2026-10-23 on a private Xvfb with pynput 1.8.2 and xdotool: for a Ctrl+V and for
# 30, 100 and 300 BackSpaces at --delay 8, the LAST synthetic press had reached the pynput
# callback 8 to 22 ms BEFORE `xdotool` returned, on an idle machine and again with 40
# busy-loop processes on 20 cores. So the echo is over by the time the send returns, and
# 100 ms is more than ten times the measured worst case. It is deliberately not larger
# (the suggested 300 ms): a real keystroke inside this window is invisible to us, and that
# is the direction in which an error destroys text, whereas a synthetic key arriving late
# merely disarms.
SUPPRESS_MARGIN = 0.10

# A Super/Meta press counts as "held" only this long. The key listener is restarted after
# every dictation and a release lost in that restart would otherwise leave Super "held"
# forever, which would make every later keystroke an exemption.
META_HOLD_TTL = 3.0

# After Alt has been let go, another window must be in front within this time (seconds), or the Alt+Tab went
# to the target window itself (a remote desktop, a window manager that has no Alt+Tab). Short, because a
# pointer that wanders gives the focus away too where the focus follows it.
SWITCH_LIMIT = 0.3
SWITCH_POLL = 0.02

# Refuse to BackSpace over more than this many characters; a dictation is a sentence or two.
MAX_REPLACE_CHARS = 1000

# The start of replace_blocker()'s answer when the input method can never replace a paste;
# correction_paste.py turns it into the one plain sentence the user is shown.
NOT_SUPPORTED = 'not-supported'
# The same for a whole session (#321) that is not, or not completely, what was pasted last.
SESSION_MISMATCH = 'session-mismatch'
TEXT_MISMATCH = 'text-mismatch'

MODIFIER_KEYS = frozenset({
    KeyCode.CTRL_LEFT, KeyCode.CTRL_RIGHT, KeyCode.SHIFT_LEFT, KeyCode.SHIFT_RIGHT,
    KeyCode.ALT_LEFT, KeyCode.ALT_RIGHT, KeyCode.META_LEFT, KeyCode.META_RIGHT,
})
META_KEYS = frozenset({KeyCode.META_LEFT, KeyCode.META_RIGHT})
ALT_KEYS = frozenset({KeyCode.ALT_LEFT, KeyCode.ALT_RIGHT})
CTRL_KEYS = frozenset({KeyCode.CTRL_LEFT, KeyCode.CTRL_RIGHT})
SWITCH_KEYS = frozenset({KeyCode.TAB, KeyCode.ESC})      # with Alt: to another window
TASKBAR_BUTTONS = frozenset({KeyCode.MOUSE_LEFT, KeyCode.MOUSE_RIGHT})

# Code points that combine with a neighbour into ONE grapheme cluster, which a single
# BackSpace removes whole in most editors: len(text) would then over-count the BackSpaces
# needed, and the surplus deletes the text before the paste.
_COMPOSING_CATEGORIES = frozenset({'Mn', 'Me', 'Mc', 'Cf', 'Cc', 'Cs', 'Co', 'Cn'})
_COMPOSING_RANGES = (
    (0x1F3FB, 0x1F3FF),  # emoji skin-tone modifiers
    (0x1F1E6, 0x1F1FF),  # regional indicators (flags are pairs)
    (0x1100, 0x11FF), (0xA960, 0xA97F), (0xD7B0, 0xD7FF),  # Hangul conjoining jamo
    # Letters by category that join a neighbour all the same (#353; found by asking Qt for all of Unicode, as
    # tests/test_replace_paste.py does):
    (0xFF9E, 0xFF9F),  # the voiced marks of halfwidth katakana
    (0x0E33, 0x0E33), (0x0EB3, 0x0EB3),  # Thai and Lao "am"
    (0x0D4E, 0x0D4E), (0x111C2, 0x111C3), (0x113D1, 0x113D1), (0x1193F, 0x1193F), (0x11941, 0x11941),
    (0x11A84, 0x11A89), (0x11D46, 0x11D46), (0x11F02, 0x11F02),  # Indic letters that lean on the next one
    (0x16D63, 0x16D63), (0x16D67, 0x16D6A),  # Kirat Rai vowels
)


def backspace_unsafe(text):
    """Why len(text) BackSpaces might not delete exactly `text`, or None if they will."""
    if len(text) > MAX_REPLACE_CHARS:
        return 'too-long'
    for ch in text:
        cp = ord(ch)
        if unicodedata.category(ch) in _COMPOSING_CATEGORIES or any(
                lo <= cp <= hi for lo, hi in _COMPOSING_RANGES):
            return 'unsafe-text'
    return None


class LastPaste:
    def __init__(self, popup_active=None, monitor_ok=None, clock=time.monotonic, desktop=None,
                 sleep=time.sleep):
        # popup_active() -> bool: the correction popup is open (or only just closed), so
        # keys and clicks belong to it. Wired by main.py; default "no popup".
        self.popup_active = popup_active or (lambda: False)
        # monitor_ok() -> bool: something is actually reporting the user's keystrokes to
        # on_activity(). Default False: without a monitor "armed" proves nothing.
        self.monitor_ok = monitor_ok or (lambda: False)
        self._clock = clock
        self._sleep = sleep
        # Whose window a click landed on, and which one is in front (click_place.py). Wired by main.py;
        # by default nobody can tell, and every click counts.
        self.desktop = desktop or UnknownDesktop()
        self._lock = threading.RLock()
        self.text = None
        self.target = None
        self.correction_of = None
        self.armed = False
        self.disarm_reason = 'nothing pasted yet'
        # Why this input method can never replace (set once, by the simulator), else None.
        self.unsupported = None
        # How many dictations the last paste held: more than one is a continuous session's.
        self.session_segments = 1
        # That session's id as sessions.tsv has it (#321), None for a dictation or when nobody said.
        self.session_id = None
        self._depth = 0
        self._quiet_until = 0.0
        self._only = None           # the one key that the last burst of ours sends, see synthetic()
        self._meta_down = {}
        self._held = {}             # Alt and Ctrl keys that are down -> since when
        self._pressed = {}          # mouse buttons whose press was excused -> where that was
        # An Alt+Tab that has not been seen to change the window yet: a number of its own, else None.
        self._switch = None
        self._switches = 0
        self._in_question = 0       # presses that are being judged now
        self._presses = 0           # how many there were
        # Counts what may have moved the caret, armed or not: the exact replacement (#85) looks whether
        # it changed between its selection and its paste.
        self.moves = 0
        self._moves_before = 0      # what it was when the running burst of ours began

    # -- state -----------------------------------------------------------------

    def arm(self, text, target):
        with self._lock:
            self.text, self.target, self.armed, self.disarm_reason = text, target, True, None
            # A fresh paste is a correction of nothing until mark_correction_of() says so.
            self.correction_of = None
            self.session_segments, self.session_id = 1, None
            self._switch = None
            if self._depth and self.moves != self._moves_before:
                self._disarm_locked('a click or a key came while the text was pasted')

    def replaced_in_place(self, text, target):
        """`text` was put in the place of the last paste (#85), wherever that is: it is the last paste
        now, and no BackSpace may be sent for it, because the caret need not be behind it."""
        with self._lock:
            self.arm(text, target)
            self._disarm_locked('the last correction was put in its place, not at the caret')

    def mark_unsupported(self, reason):
        """The input method in use can never replace a paste (it types or hands the text to
        another tool, and there is no BackSpace burst): say so instead of "nothing pasted"."""
        with self._lock:
            self.unsupported = reason
            self._disarm_locked(reason)

    def note_session_paste(self, segments, session_id=None):
        """The paste just made was a whole continuous session of `segments` dictations.

        One dictation is never what Shift+Enter would delete then: only a correction of the
        whole session `session_id` may replace it (#321). A session of one segment is an
        ordinary dictation.
        """
        if segments > 1:
            with self._lock:
                self.session_segments, self.session_id = segments, session_id

    def mark_correction_of(self, original, session_id=None, segments=1):
        """Record that the text just pasted was a correction of the dictation `original`, or of
        the whole session `session_id` of `segments` dictations whose text was `original` (#321).

        Without it, correcting the same entry a second time compared the ORIGINAL dictation
        against the previous correction now on screen, failed text-mismatch, and pasted a
        second copy next to the first (2026-10-23).
        """
        with self._lock:
            self.correction_of = original
            self.session_segments, self.session_id = segments, session_id

    def expected_for(self, original, plain_expected):
        """The text Shift+Enter would delete for the newest entry `original`: the previous
        correction if the last paste corrected this same entry, else the dictation."""
        with self._lock:
            if self.correction_of is not None and self.correction_of == original:
                return self.text
            return plain_expected

    def disarm(self, reason):
        with self._lock:
            self._disarm_locked(reason)

    def _disarm_locked(self, reason):
        # Keep the first cause: it is the one that explains why the replace was refused.
        if self.armed:
            self.armed, self.disarm_reason = False, reason

    @contextmanager
    def synthetic(self, guard=None, only=None):
        """
        Bracket a burst of our own xdotool keystrokes so their echo does not disarm.

        `only`: the one key the burst sends. Then any other key is the user's, and counts as ever (#353:
        Ctrl + A between two BackSpaces selects everything, and the next one deletes it). None: a burst whose
        keys are not told apart.

        Yields None when the burst may proceed. If `guard` is given it is evaluated
        atomically with entering the bracket and returns None (go) or a reason (refuse);
        a refused bracket yields that reason and the body must send nothing. The atomic
        check is what closes the gap between "decided to replace" and "first BackSpace":
        a key typed in that gap must still win.
        """
        with self._lock:
            reason = guard() if guard else None
            if reason is None:
                self._depth += 1
                self._moves_before, self._only = self.moves, only
        try:
            yield reason
        finally:
            if reason is None:
                with self._lock:
                    self._depth -= 1
                    self._quiet_until = self._clock() + SUPPRESS_MARGIN

    # -- the user's activity ---------------------------------------------------

    def on_activity(self, kind, key_code, is_press, activation_active=False, point=None):
        """Fail closed: if the handling below ever raises, the paste is disarmed first."""
        try:
            with self._looking():
                if kind == 'mouse':
                    self._on_mouse(key_code, is_press, point)
                else:
                    self._on_key(key_code, is_press, activation_active)
        except Exception:
            self.disarm('the activity handler failed')
            raise

    # Called for EVERY key and mouse-button event the system shows pynput. key_code: a KeyCode, or None for
    # a key or button we do not map. Anything not excused below disarms. The excuses, and why each is safe:
    # - a release never moves the caret (one exception: what was dragged out of an excused press);
    # - our own synthetic sends and the echo window after them (keys only: we never click; and only BackSpace
    #   while that is all we send);
    # - the correction popup has the keyboard: the keys are for its text box;
    # - a bare modifier, and any key while Super/Meta is held: those are window-manager chords (Mod4+q
    #   opens the popup; awesome grabs it, but XRecord still sees it);
    # - the keys of the dictation chord, and no other key while it is held (#353): a new dictation overwrites
    #   the last paste anyway;
    # - Alt+Tab and Alt+Esc that did change the window: the system took them, not the target;
    # - a click on a window of ours, or a left or right click on the taskbar: another program gets it. (A
    #   menu that this opens is a window of its own, and a click in it is judged by whose it is.)

    def _on_key(self, key_code, is_press, activation_active):
        """activation_active: this is a key of the dictation chord (F13 / ctrl+shift+space), which is complete."""
        now = self._clock()
        with self._lock:
            for keys, down in ((META_KEYS, self._meta_down), (ALT_KEYS | CTRL_KEYS, self._held)):
                if key_code in keys:
                    if is_press:
                        down[key_code] = now
                    else:
                        down.pop(key_code, None)
            if not is_press:
                if key_code in ALT_KEYS and not self._alt_held() and self._switch is not None:
                    self._start_watch(self._switch)
                return
            if (self._depth > 0 or now < self._quiet_until) and self._only in (None, key_code):
                return
            switching = key_code in SWITCH_KEYS and self._alt_held(now)
            target = self.target
            self._presses += 1
            this, alone = self._presses, self._in_question == 1
        # Nothing is asked while the lock is held: on X11 it is a question to the server, and everybody else
        # would wait with us.
        if self._popup_has_keyboard(target):
            return
        front = self.desktop.foreground() if switching and self.armed else None
        unseen = switching and self.armed and self.desktop.unseen_input()
        with self._lock:
            if switching:
                # for the exact replacement (#85) the window must stay the same, so this counts
                self.moves += 1
                for key in ALT_KEYS & self._held.keys():
                    self._held[key] = now           # Alt stays down for as long as one looks for a window
            elif key_code in MODIFIER_KEYS or activation_active:
                pass
            elif not any(now - t < META_HOLD_TTL for t in self._meta_down.values()):
                self.moves += 1
                self._disarm_locked('a key was pressed after the paste')
            if not switching:
                if key_code not in MODIFIER_KEYS - META_KEYS:
                    self._not_switched_locked()
            elif front is None or unseen:
                self._disarm_locked('a key was pressed after the paste')
            elif not alone or self._presses != this:
                # a click is judged at the same time, or came meanwhile, on the other listener's thread: it
                # may be what brings another window to the front
                self._disarm_locked('Alt+Tab was not seen to change the window')
            elif front == target:
                self._switches += 1
                self._switch = self._switches

    @contextmanager
    def _looking(self):
        """A key or a click is being judged. Until it is, no replacement may begin (replace_blocker): it may
        have moved the caret already."""
        with self._lock:
            self._in_question += 1
        try:
            yield
        finally:
            with self._lock:
                self._in_question -= 1

    def _popup_has_keyboard(self, target):
        """popup_active() goes on for a moment after the popup has lost the keyboard, so the window in front
        is asked as well: a key pressed in the target in that moment is the target's."""
        return self.popup_active() and self.desktop.foreground() not in (None, target)

    def _not_switched_locked(self):
        """A press while nobody has seen yet that the Alt+Tab changed the window: it may be this press that
        brings another window to the front, so what is seen from now on proves nothing."""
        if self._switch is not None:
            self._disarm_locked('Alt+Tab was not seen to change the window')

    def _alt_held(self, now=None):
        """Alt alone, without Ctrl (AltGr is both). With `now`: a key that is down for so long that its
        release must have been lost does not count."""
        down = {key for key, t in self._held.items() if now is None or now - t < META_HOLD_TTL}
        return bool(ALT_KEYS & down) and not CTRL_KEYS & down

    def _start_watch(self, switch):
        threading.Thread(target=self._watch_switch, args=(switch,), name='alt-tab', daemon=True).start()

    def _watch_switch(self, switch):
        """Look whether the Alt+Tab `switch` brings another window to the front; if not, the target window
        may have got the keys. It must be seen twice: on X11 a click can bring a window to the front a moment
        before the listener tells us of the click."""
        limit, seen = self._clock() + SWITCH_LIMIT, 0
        while self._switch == switch:
            try:
                front = self.desktop.foreground()
            except Exception:
                front = None
            seen = seen + 1 if front is not None and front != self.target else 0
            left = seen >= 2
            if left or self._clock() >= limit:
                with self._lock:
                    if self._switch == switch:
                        self._switch = None
                        if not left:
                            self._disarm_locked('Alt+Tab did not change the window')
                return
            self._sleep(SWITCH_POLL)

    def _on_mouse(self, button, is_press, point):
        """point: where it was, on the screen; None when nobody said."""
        if not is_press and button not in self._pressed:
            return
        with self._lock:
            target = self.target
            if is_press:
                self._presses += 1
                self._not_switched_locked()
        # (nothing is asked under the lock, see _on_key)
        place = None if point is None else self.desktop.at(*point, target)
        why = None
        if is_press:
            why = self._why_a_press_counts(button, place, target)
            if why is None:
                self._pressed[button] = place
        else:
            pressed = self._pressed.pop(button)
            if place is None and (pressed != OWN or self.desktop.dragging()):
                why = 'something was dragged to another window after the paste'
        if why is not None:
            with self._lock:
                self.moves += 1
                self._disarm_locked(why)

    def _why_a_press_counts(self, button, place, target):
        """None: it is excused. (Our own burst is no excuse: it is keys, so a click is always the user's.)"""
        if place is not None:
            # The popup having the keyboard says nothing about where a click goes: one into the target's text
            # moves the caret and takes the keyboard back there. That is why `place` comes first.
            if self._popup_has_keyboard(target):
                return None
            if ((place == OWN or place == TASKBAR and button in TASKBAR_BUTTONS)
                    and not self.desktop.unseen_input()):
                return None
        return 'the mouse was clicked after the paste'

    # -- the decision ----------------------------------------------------------

    def _session_blocker(self, session_id):
        """None if the last paste is of the kind the correction is: one dictation (`session_id`
        None), or that very session as a whole (#321)."""
        if session_id is None:
            if self.session_segments > 1:
                return (f'session-paste (the last paste was a whole session of '
                        f'{self.session_segments} dictations, not one)')
        elif session_id != self.session_id:
            return f'{SESSION_MISMATCH} (the last paste is not this continuous recording)'
        return None

    def exact_blocker(self, expected_text, target, row, session_id=None):
        """The same for the exact replacement (#85): None, or the name of the failed guard. That one finds
        the text again and looks at it, so the caret may have moved and the text may be of any kind. What
        stays: it must be the last paste, in the same window, and somebody must report the user's keys
        (`moves`)."""
        with self._lock:
            if self.unsupported:
                return f'{NOT_SUPPORTED} ({self.unsupported})'
            if row != 0:
                return 'not-newest-row'
            if not self.monitor_ok():
                return 'no-activity-monitor'
            if (self.text is None or self._session_blocker(session_id) is not None
                    or expected_text != self.text):
                return 'text-mismatch'
            if not target or target != self.target:
                return 'target-mismatch'
            return None

    def replace_blocker(self, expected_text, target, row, session_id=None):
        """
        None if the last paste may be replaced; otherwise the name of the failed guard.

        expected_text: what the popup's newest entry would have been pasted as (trailing
        space included). row: the popup row the correction came from. target: the window
        the corrected text will go to. session_id: the continuous session whose whole text
        `expected_text` is, None for one dictation; row is then the row of its newest segment.
        """
        with self._lock:
            if self.unsupported:
                # first: for any row and whatever else is true, this is the real reason
                return f'{NOT_SUPPORTED} ({self.unsupported})'
            if row != 0:
                return 'not-newest-row (only the newest dictation can be replaced)'
            if self.text is None:
                return 'nothing-pasted (no dictation has been pasted since start)'
            if not self.monitor_ok():
                return 'no-activity-monitor (the key backend cannot see keystrokes)'
            wrong_kind = self._session_blocker(session_id)
            if wrong_kind is not None:
                return wrong_kind
            if not self.armed:
                return f'disarmed ({self.disarm_reason})'
            if self._switch is not None:
                return 'disarmed (Alt+Tab was not seen to change the window)'
            if self._in_question:
                return 'disarmed (a key or a click came just now)'
            if expected_text != self.text:
                return f'{TEXT_MISMATCH} (the newest entry is not what was last pasted)'
            if not target or target != self.target:
                return 'target-mismatch (a different window than the last paste)'
            unsafe = backspace_unsafe(self.text)
            if unsafe:
                return f'{unsafe} (BackSpace count would not match the characters)'
            return None
