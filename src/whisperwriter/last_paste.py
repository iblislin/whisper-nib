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
the paste armed (see `on_activity`) are the short, explicit list of events that provably
do not move the caret.

State is touched from three places -- the GUI thread (arm, replace), and the pynput
keyboard and mouse listener threads (disarm) -- so every access is under one lock.
"""
import threading
import time
import unicodedata
from contextlib import contextmanager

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

# Code points that combine with a neighbour into ONE grapheme cluster, which a single
# BackSpace removes whole in most editors: len(text) would then over-count the BackSpaces
# needed, and the surplus deletes the text before the paste.
_COMPOSING_CATEGORIES = frozenset({'Mn', 'Me', 'Mc', 'Cf', 'Cc', 'Cs', 'Co', 'Cn'})
_COMPOSING_RANGES = (
    (0x1F3FB, 0x1F3FF),  # emoji skin-tone modifiers
    (0x1F1E6, 0x1F1FF),  # regional indicators (flags are pairs)
    (0x1100, 0x11FF), (0xA960, 0xA97F), (0xD7B0, 0xD7FF),  # Hangul conjoining jamo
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
    def __init__(self, popup_active=None, monitor_ok=None, clock=time.monotonic):
        # popup_active() -> bool: the correction popup is open (or only just closed), so
        # keys and clicks belong to it. Wired by main.py; default "no popup".
        self.popup_active = popup_active or (lambda: False)
        # monitor_ok() -> bool: something is actually reporting the user's keystrokes to
        # on_activity(). Default False: without a monitor "armed" proves nothing.
        self.monitor_ok = monitor_ok or (lambda: False)
        self._clock = clock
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
        self._meta_down = {}
        # Counts what may have moved the caret, armed or not: the exact replacement (#85) looks whether
        # it changed between its selection and its paste.
        self.moves = 0

    # -- state -----------------------------------------------------------------

    def arm(self, text, target):
        with self._lock:
            self.text, self.target, self.armed, self.disarm_reason = text, target, True, None
            # A fresh paste is a correction of nothing until mark_correction_of() says so.
            self.correction_of = None
            self.session_segments, self.session_id = 1, None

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
    def synthetic(self, guard=None):
        """
        Bracket a burst of our own xdotool keystrokes so their echo does not disarm.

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
        try:
            yield reason
        finally:
            if reason is None:
                with self._lock:
                    self._depth -= 1
                    self._quiet_until = self._clock() + SUPPRESS_MARGIN

    # -- the user's activity ---------------------------------------------------

    def on_activity(self, kind, key_code, is_press, activation_active=False):
        """Fail closed: if the handling below ever raises, the paste is disarmed first."""
        try:
            self._on_activity(kind, key_code, is_press, activation_active)
        except Exception:
            self.disarm('the activity handler failed')
            raise

    def _on_activity(self, kind, key_code, is_press, activation_active):
        """
        Called for EVERY key and mouse-button event the X server shows pynput.

        kind: 'key' or 'mouse'. key_code: a KeyCode, or None for a key we do not map.
        activation_active: the dictation chord (F13 / ctrl+shift+space) is complete.

        Anything not excused below disarms. The excuses, and why each is safe:
        - a release never moves the caret;
        - our own synthetic sends and the echo window after them;
        - the correction popup is open: the keys and clicks are for its text box;
        - a bare modifier, and any key while Super/Meta is held: those are window-manager
          chords (Mod4+q opens the popup; awesome grabs it, but XRecord still sees it);
        - the dictation chord: a new dictation overwrites the last paste anyway.
        """
        now = self._clock()
        with self._lock:
            if kind == 'key' and key_code in META_KEYS:
                if is_press:
                    self._meta_down[key_code] = now
                else:
                    self._meta_down.pop(key_code, None)
            if not is_press:
                return
            if self._depth > 0 or now < self._quiet_until:
                return
            if self.popup_active():
                return
            if kind == 'key':
                if key_code in MODIFIER_KEYS or activation_active:
                    return
                if any(now - t < META_HOLD_TTL for t in self._meta_down.values()):
                    return
                self.moves += 1
                self._disarm_locked('a key was pressed after the paste')
            elif kind == 'mouse':
                self.moves += 1
                self._disarm_locked('the mouse was clicked after the paste')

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
            if expected_text != self.text:
                return f'{TEXT_MISMATCH} (the newest entry is not what was last pasted)'
            if not target or target != self.target:
                return 'target-mismatch (a different window than the last paste)'
            unsafe = backspace_unsafe(self.text)
            if unsafe:
                return f'{unsafe} (BackSpace count would not match the characters)'
            return None
