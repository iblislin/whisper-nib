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

The limit counts the time that this process had, as far as that can be seen from inside: one step (a
look and a pump) counts as at most STEP_COUNTS_S. A process that got no CPU for 100 s inside one step
has used 1 s of its limit, and what it waits for has its turn before the test gives up. So a limit of
1 s or less gains nothing. In real time a wait ends at HARD_END_FACTOR times its limit, or at
HARD_END_MAX_S if that is sooner: a test that really hangs ends with its own message, before the
runner ends the whole shard. The hard end is looked at between two steps: nothing here ends a step.
After ONE step that is longer than the hard end, the wait goes on for one more counted second: the
answer of a worker may need some more turns of the event loop.
A modal that opens inside a step does not hold it: tests/modal_guard.py refuses it, and the wait fails.

When the program does the same thing by itself later (a popup that removes itself after 10 s), a limit
below that shows on a machine that does not stall that the thing was done in time. After a stall it
does NOT show it any more: the wait may come true in real time after the program's own fallback, up to
the hard end and even later, when the stall is one long step. (It was never sure: the last look after
a long step passed before too.) So such a limit finds a broken program in every normal run, and a pass
in a run that stalled proves nothing about it. A test that must be sure looks at the cause as well (a
signal, a state, a time that the program noted).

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

try:
    from .modal_guard import fail_on_unexpected     # imported as tests.wait_support
except ImportError:
    from modal_guard import fail_on_unexpected      # a top-level module, tests/ on sys.path

LIMIT_S = 20.0      # far above what any wait in the suite needs in a normal run (the longest is
                    # under 1 s), far below the shard timeout; a wait that succeeds never pays it
STEP_MS = 10
STEP_COUNTS_S = 1.0         # the most that one step takes from the limit
HARD_END_FACTOR = 5         # the end in real time, in limits: 100 s for LIMIT_S ...
HARD_END_MAX_S = 240.0      # ... and never above this: the runner ends a shard whose test takes 300 s
                            # (TEST_LIMIT_S of tools/run_tests_parallel.py)


def _qt_pump(ms):
    from PySide6.QtTest import QTest
    QTest.qWait(ms)


def sleep_pump(ms):
    """`pump=` for a wait on a plain thread: no event loop to turn."""
    time.sleep(ms / 1000)


def _hard_end_s(timeout_s):
    return max(timeout_s, min(HARD_END_FACTOR * timeout_s, HARD_END_MAX_S))


def _wait(condition, timeout_s, step_ms, pump):
    """(whether it came true, the seconds counted, the seconds in real time)."""
    pump = pump or _qt_pump
    hard_end_s = _hard_end_s(timeout_s)
    started = before = time.monotonic()
    counted = 0.0
    give_up_at = None           # the counted time that ends the wait after a step above the hard end
    while not condition():
        now = time.monotonic()
        step, before = now - before, now
        counted += min(step, STEP_COUNTS_S)
        if give_up_at is None and step >= hard_end_s:
            give_up_at = counted + STEP_COUNTS_S
        ended = now - started >= hard_end_s if give_up_at is None else counted >= give_up_at
        if counted >= timeout_s or ended:
            return bool(condition()), counted, now - started
        pump(step_ms)
        fail_on_unexpected()
    return True, counted, time.monotonic() - started


def wait_for(condition, timeout_s=LIMIT_S, step_ms=STEP_MS, pump=None):
    """Run the event loop until `condition()` is true, at most `timeout_s` seconds, of which one step
    takes at most STEP_COUNTS_S (see the module's text for a machine that stalls, and for the hard
    end); return whether it came true. The last look is made after the limit, so a condition that
    came true during the final step is not reported as a timeout."""
    return _wait(condition, timeout_s, step_ms, pump)[0]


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


def picture_at_rest(testcase, widget, looks=20):
    """The QImage of `widget` when nothing in it fades or moves any more: the same at `looks` looks in a row,
    0.2 s with STEP_MS (a Fomantic button fades for 0.1 s when it is greyed). Show one window at a time: of
    two, only one is the active one, and that is seen in the picture."""
    seen = [None, 0]

    def still():
        now = widget.grab().toImage()
        seen[:] = now, seen[1] + 1 if now == seen[0] else 0
        return seen[1] >= looks
    assert_within(testcase, still, 'a picture that does not change')
    return seen[0]


def assert_within(testcase, condition, what, timeout_s=LIMIT_S, step_ms=STEP_MS, pump=None):
    """Fail `testcase` with a message that says what was waited for and for how long, counted and in
    real time, when `condition()` is not true within `timeout_s` seconds as `wait_for` counts them."""
    came_true, counted, real = _wait(condition, timeout_s, step_ms, pump)
    if not came_true:
        testcase.fail(f'waited {counted:.1f} s of the limit of {timeout_s:g} s ({real:.1f} s in real '
                      f'time, hard end {_hard_end_s(timeout_s):g} s) for {what}; it did not happen')
