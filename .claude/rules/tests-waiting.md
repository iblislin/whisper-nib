---
paths:
  - "tests/**/*.py"
---

# Waiting in tests (2026-12-16, #135)

Five full runs failed on 2026-12-15 because a test looked at a result after a fixed time while
the process had been held up for a moment. One more looked the same and was a real race in the
program (a210aeb), so a failed test is never retried automatically.

1. **Something HAS happened: wait for it.** `tests/wait_support.py`: `assert_within(self, condition,
   'what is waited for')` or `wait_for(condition)`. Never `QTest.qWait(<constant>)` or
   `time.sleep(<constant>)` before such an assertion.
2. **Something has NOT happened: prove it.** When a timer of known length drives it,
   `wait_out_timers(self, delay_ms)` returns only after every timer of that length started earlier
   has fired. Otherwise a fixed wait is allowed, with a positive control in the same test class
   that shows the event does happen.
3. **The limit stays below the program's own fallback.** A 20 s limit on "the popup is gone" passed
   with the dismissal broken, because the popup removes itself after 10 s.
4. **Time itself under test:** the tolerance is one-sided (a stall only makes things longer).
5. A thread the test started, or made the program start, is joined in a cleanup: a late one writes
   into the next test's state (#136).
6. **A shard that stops answering is not "slow".** The runner ends a shard whose one test passes 300 s
   (`WW_TEST_LIMIT_S`) and writes every thread's stack into `shard-NN.log` (#194): read that log for
   the wait (a lock, a join, a Qt call that `assert_within` cannot reach) and bound or remove it.

Check a changed module with `python tests/stall_helper.py --seed N --gap-min 0 --gap-max 0.25 --
<test command>`: it stops the whole process tree for 150 to 400 ms at random moments, and prints
how many processes it stopped (zero or one means the run proves nothing).
