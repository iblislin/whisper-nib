# Copyright 2026 Iblis Lin <iblis@apache.org>
# SPDX-License-Identifier: Apache-2.0
"""
A worker thread that computes in Python lets the window go on (#373; .claude/rules/pyside-pitfalls.md, rule 12).

Such a worker keeps the interpreter lock. The GUI thread needs that lock anew for each event and waits up to a
switch interval (5 ms) every time, so a second of Python on a worker is a window that stands still. So a worker
works for a moment, then sleeps for a moment, and the lock is free meanwhile.

    with beside_a_window():                 # on the worker: from here on `with_rests` rests
        for line in with_rests(lines):
            ...

Outside `beside_a_window` (a tool, a test, the GUI thread) `with_rests(items)` is `items` and costs nothing.
It imports nothing of the app.
"""
import contextlib
import threading
import time

# (work, rest) in seconds
CALM = 0.001, 0.002         # nobody waits for the result yet
URGENT = 0.002, 0.001       # somebody does, and still uses the window

_here = threading.local()   # .rests: the _Rests of this thread, inside `beside_a_window`


class _Rests:
    def __init__(self, urgent, window_goes_on):
        self._urgent, self._window_goes_on = urgent, window_goes_on
        self._since = time.perf_counter()

    def look(self):
        work, rest = URGENT if self._urgent() else CALM
        if time.perf_counter() - self._since >= work and self._window_goes_on():
            time.sleep(rest)
            self._since = time.perf_counter()


@contextlib.contextmanager
def beside_a_window(urgent=lambda: True, window_goes_on=lambda: True):
    """Inside it, `with_rests` on this thread rests. `urgent()`: whether somebody waits for the result.
    `window_goes_on()`: False while the window itself waits for it, when a rest would only make it wait longer."""
    before = getattr(_here, 'rests', None)
    _here.rests = _Rests(urgent, window_goes_on)
    try:
        yield
    finally:
        _here.rests = before


def handed_on():
    """For a thread that this one starts: what it calls for the `with` block in which it rests as this one does."""
    rests = getattr(_here, 'rests', None)
    if rests is None:
        return contextlib.nullcontext
    return lambda: beside_a_window(rests._urgent, rests._window_goes_on)


def with_rests(items, every=16):
    """`items`, with a rest now and then inside `beside_a_window`. `every`: how many items between two looks
    at the clock; 1 where one item can take a millisecond."""
    rests = getattr(_here, 'rests', None)
    return items if rests is None else _resting(items, rests, every)


def _resting(items, rests, every):
    for n, item in enumerate(items):
        if n % every == 0:
            rests.look()
        yield item
