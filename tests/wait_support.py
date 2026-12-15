# Copyright 2026 Iblis Lin <iblis@apache.org>
# SPDX-License-Identifier: Apache-2.0
"""
Wait for a result with an upper limit, instead of looking at it after a fixed time (#135).

A test that does `QTest.qWait(150)` and then asserts that something HAS happened is a race
between the program and the clock: when the whole process stalls for a few hundred milliseconds
(a loaded machine, a debugger, a laptop going to sleep) the wait ends before the event ran, and
the test fails with no fault in the program. Five full runs failed that way on 2026-12-15.

    from wait_support import assert_within, wait_for

    assert_within(self, lambda: popup.phase() == 'hidden', 'the popup to be hidden')
    if wait_for(lambda: len(rows) == 3): ...        # True when it came true

Both keep the Qt event loop running while they wait (`QTest.qWait`, which also delivers deferred
deletes), look at the condition BEFORE the first wait (a condition that already holds costs
nothing), and give up after `timeout_s` (default LIMIT_S). The limit is far above what the thing
needs in a normal run; it exists so that a real fault, which never happens, ends the test with a
message instead of hanging it.

What this is NOT for: an assertion that something has NOT happened. That one cannot be waited
for. When the thing is driven by a timer of known length, `wait_out_timers` makes the absence
a proof instead of a hope: it returns only after a timer started NOW with that length has fired,
and a timer started earlier with the same or a shorter length has always fired before it. For
anything else it needs a fixed wait long enough to have seen the event in a normal run, and a
positive control that shows the event does happen (see the notes at each such wait).

`pump` is what runs between two looks. The default turns the Qt event loop; a test that waits
for a plain thread, with no event loop, passes `pump=sleep_pump`.
"""
import time

LIMIT_S = 20.0      # far above what any wait in the suite needs in a normal run (the longest is
                    # under 1 s), far below the shard timeout; a wait that succeeds never pays it
STEP_MS = 10


def _qt_pump(ms):
    from PySide6.QtTest import QTest
    QTest.qWait(ms)


def sleep_pump(ms):
    """`pump=` for a wait on a plain thread: no event loop to turn."""
    time.sleep(ms / 1000)


def wait_for(condition, timeout_s=LIMIT_S, step_ms=STEP_MS, pump=None):
    """Run the event loop until `condition()` is true, at most `timeout_s` seconds; return
    whether it came true. The last look is made after the limit, so a condition that came true
    during the final step is not reported as a timeout."""
    pump = pump or _qt_pump
    deadline = time.monotonic() + timeout_s
    while not condition():
        if time.monotonic() >= deadline:
            return bool(condition())
        pump(step_ms)
    return True


def wait_out_timers(testcase, delay_ms, what='the pending timers'):
    """Run the event loop until a single-shot timer of `delay_ms`, started now, has fired.

    Qt fires timers in the order of their expiry, and one started earlier with the same delay
    expires earlier: so when this returns, every timer of at most `delay_ms` that the code under
    test started BEFORE this call has run, however long the process stalled in between. Use it
    before asserting that a timer-driven effect did NOT happen (and, for "exactly once", after
    the first one was seen)."""
    from PySide6.QtCore import QTimer
    fired = []
    QTimer.singleShot(delay_ms, lambda: fired.append(True))
    assert_within(testcase, lambda: fired, f'a {delay_ms} ms timer to fire behind {what}')


def assert_within(testcase, condition, what, timeout_s=LIMIT_S, step_ms=STEP_MS, pump=None):
    """Fail `testcase` with a message that says what was waited for and for how long when
    `condition()` is not true within `timeout_s` seconds."""
    started = time.monotonic()
    if not wait_for(condition, timeout_s, step_ms, pump):
        testcase.fail(f'waited {time.monotonic() - started:.1f} s (limit {timeout_s:g} s) '
                      f'for {what}; it did not happen')
