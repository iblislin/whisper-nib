# Copyright 2026 Iblis Lin <iblis@apache.org>
# SPDX-License-Identifier: Apache-2.0
"""
Hold Python's cycle collector off, from any thread, without ever leaving it off (#71).

Two places turn the collector off for a stretch: the widget lists (ui/widgets/widget_lists.py,
GUI thread) and the model load of the live preview (whisper_stream.py, a preload thread). Each
used to do "remember `gc.isenabled()`, `gc.disable()`, ..., enable again if it was on". With two
threads that is a race: the GUI thread remembers True and disables, the load remembers False,
the GUI thread enables, the load disables, and the load ends having remembered False, so nothing
turns the collector back on and the process runs without cycle collection for good.

`collector_held()` is the one place that does it. A lock and a count of the holders inside:
the first holder remembers the state that was there and disables, the last one to leave puts that
state back. The collector is therefore off while any holder is inside and back as it was when none
is. It imports nothing of the app, so both callers (one of them without Qt) can use it.
"""
import contextlib
import gc
import threading

_lock = threading.Lock()
_holders = 0
_was_enabled = False        # gc.isenabled() before the first holder came in


@contextlib.contextmanager
def collector_held():
    """The collector is off inside the `with`, and restored to what it was before the first
    holder when the last holder leaves. Holders may nest and may be on different threads."""
    global _holders, _was_enabled
    with _lock:
        if _holders == 0:
            _was_enabled = gc.isenabled()
            gc.disable()
        _holders += 1
    try:
        yield
    finally:
        with _lock:
            _holders -= 1
            if _holders == 0 and _was_enabled:
                gc.enable()
