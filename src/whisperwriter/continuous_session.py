# Copyright 2026 Iblis Lin <iblis@apache.org>
# SPDX-License-Identifier: Apache-2.0
"""
What a continuous-mode session has said so far (#75), kept until the session ends.

Continuous mode no longer types each segment into whatever window has the focus: the segments pile
up here (and on the floating label) and are pasted once, when the user stops, into the window that
had the focus when the session STARTED. `SessionBuffer` is that pile: pure data, no Qt, no window
calls; main.py owns one per session.

Stitching is plain concatenation in the order the segments were spoken. Each segment already
carries the spacing `post_processing` gave it (a trailing space with `add_trailing_space`), and
pasting the segments one by one glued them exactly like this, so the one paste is the text the
separate pastes used to add up to. A pair of marks such as 「」 can span two segments and cannot
be torn apart by a paste, because there is only one.

Behaviour is pinned by tests/test_session_paste.py and tests/test_paste_target.py.
"""
from typing import NamedTuple


def stitch(segments):
    """The text of a whole session: its finished segments in the order they were spoken, blank ones
    (an error's empty result) left out. The correction window joins the corrected segments with this
    too (#321), so an unchanged session gives exactly the text that was pasted."""
    return ''.join(text for text in segments if text and text.strip())


class SessionBuffer:
    """The finished segments of one session, and the window the session pastes into."""

    def __init__(self, target):
        # the window that had the focus when recording started (an id as input_simulation reads
        # it, or None when the platform would not say)
        self.target = target
        # the id its recordings carry in sessions.tsv; the recorder says it when it starts (#321)
        self.session_id = None
        self._segments = []

    def set_session_id(self, session_id):
        self.session_id = session_id

    def add(self, text):
        """Append one finished segment; a blank one (an error's empty result) adds nothing."""
        if text and text.strip():
            self._segments.append(text)

    def text(self):
        """Every segment, stitched in the order it was added."""
        return stitch(self._segments)

    @property
    def segment_count(self):
        """How many segments the text is made of (blank ones were never kept)."""
        return len(self._segments)

    def __bool__(self):
        return bool(self._segments)


class OfSession(NamedTuple):
    """What a recorder reports (`what`: a segment's text; or at the end, whether the session failed), and the
    buffer of ITS session: when the report arrives, the next session may have begun (#287)."""
    session: SessionBuffer
    what: object
