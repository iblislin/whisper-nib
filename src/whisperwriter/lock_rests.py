# Copyright 2026 Iblis Lin <iblis@apache.org>
# SPDX-License-Identifier: Apache-2.0
"""
A worker thread that computes in Python lets the window go on (#373).

Such a worker keeps the interpreter lock. The GUI thread needs that lock anew for every event, and waited
5 ms and more each time: with the dictionary of the candidates being read beside it (homophone_candidates),
the first opening of 「修正」 stood still for 1.3 to 1.5 s in all, and the GUI thread computed 50 to 90 ms of
it. So a worker works for a moment, then sleeps for a moment, and the lock is free meanwhile.

    with beside_a_window():                 # on the worker: from here on `with_rests` rests
        for line in with_rests(lines):
            ...

Outside `beside_a_window` (a tool, a test, the GUI thread) `with_rests(items)` is `items` and costs nothing.

Measured on a busy workstation, 500 events beside the reading of 124,000 lines: they waited 1000 to 1400 ms
without rests, 50 to 70 ms with the CALM pace, 110 to 200 ms with the URGENT one. The reading takes about
twice as long with the first and 1.3 times with the second. It imports nothing of the app.
"""
import contextlib
import threading
import time

# (work, rest) in seconds
CALM = 0.001, 0.002         # nobody waits for the result yet
URGENT = 0.002, 0.001       # somebody does, and still uses the window

_here = threading.local()   # .rests: the _Rests of this thread, inside `beside_a_window`


class _Rests:
    def __init__(self, urgent):
        self._urgent = urgent
        self._since = time.perf_counter()

    def look(self):
        work, rest = URGENT if self._urgent() else CALM
        if time.perf_counter() - self._since >= work:
            time.sleep(rest)
            self._since = time.perf_counter()


@contextlib.contextmanager
def beside_a_window(urgent=lambda: True):
    """Inside it, `with_rests` on this thread rests. `urgent()`: whether somebody waits for the result."""
    before = getattr(_here, 'rests', None)
    _here.rests = _Rests(urgent)
    try:
        yield
    finally:
        _here.rests = before


def with_rests(items, every=16):
    """`items`, with a rest now and then inside `beside_a_window`. `every`: how many items between two looks
    at the clock."""
    rests = getattr(_here, 'rests', None)
    return items if rests is None else _resting(items, rests, every)


def _resting(items, rests, every):
    for n, item in enumerate(items):
        if n % every == 0:
            rests.look()
        yield item
