# Copyright 2026 Iblis Lin <iblis@apache.org>
# SPDX-License-Identifier: Apache-2.0
"""
Which window each entry of the correction window was dictated in (#289, #296).

In memory only, and never logged: a window's number means nothing after a restart. The system may give the
number of a closed window to a new one, so what kind of window it was (`identity`:
input_simulation.window_identity(), its process and its class) is kept beside it, as it was when the
recording began.
"""
import threading
from typing import NamedTuple, Optional


class EntryWindow(NamedTuple):
    """`window`: as input_simulation.active_window_id() gives it, or None when the desktop did not name one."""
    window: Optional[str]
    identity: Optional[tuple]


class EntryWindows:
    """File name of a kept recording -> EntryWindow. The recorders' threads and the recordings' writer note,
    whoever pastes a correction asks."""

    def __init__(self):
        self._lock = threading.Lock()
        self._windows = {}
        self._newest = ''               # '': no text yet; None: that text has no entry

    def note(self, name, has_text=True, *, window):
        """The recording `name` was for `window` (an EntryWindow). It has a text now, which was pasted there, or
        its recognition failed (`has_text` False): then a text can come later (#296), and that is no newest one.
        `name` None: a text whose recording was not kept, so the newest text is no entry. Segments may arrive
        out of order; names are times."""
        with self._lock:
            if name is None:
                self._newest = None
                return
            self._windows[name] = window
            if has_text and (self._newest is None or name > self._newest):
                self._newest = name

    def get(self, name):
        """The EntryWindow of an entry; None for one from before the start of the program."""
        with self._lock:
            return self._windows.get(name)

    def is_newest(self, name):
        """Is it the entry of the last text that was pasted?"""
        with self._lock:
            return name is not None and name == self._newest

    def is_on_top(self, name):
        """Is no pasted text newer? True for the newest one, and for a later one whose text came late."""
        with self._lock:
            return name is not None and self._newest is not None and name >= self._newest
