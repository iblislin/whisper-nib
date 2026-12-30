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
   `time.sleep(<constant>)` before such an assertion. The message of a failed wait says two times: far
   more real time than counted time means that the machine stalled; about the same means that the
   thing did not happen.
2. **Something has NOT happened: prove it.** When a timer of known length drives it,
   `wait_out_timers(self, delay_ms)` returns only after every timer of that length started earlier
   has fired. Otherwise a fixed wait is allowed, with a positive control in the same test class
   that shows the event does happen.
3. **The limit stays below the program's own fallback.** A 20 s limit on "the popup is gone" passed
   with the dismissal broken, because the popup removes itself after 10 s. The limit counts at most 1 s
   for each step, so that a machine that stalls does not fail a test; in real time a wait can last
   5 times its limit (240 s at most). So a limit below the fallback finds the fault in every run that
   does not stall, but a pass after a long stall proves nothing. A test that must be sure also asserts
   the cause (a signal, a state, the time that the program noted), not only that the thing is gone.
4. **Time itself under test:** the tolerance is one-sided (a stall only makes things longer).
5. A thread the test started, or made the program start, is joined in a cleanup: a late one writes
   into the next test's state (#136).
6. **A shard that stops answering is not "slow".** The runner ends a shard whose one test passes 300 s
   (`WW_TEST_LIMIT_S`) and writes every thread's stack into `shard-NN.log` (#194): read that log for
   the wait (a lock, a join, a Qt call that `assert_within` cannot reach) and bound or remove it.

7. **Never `mock.patch.dict(sys.modules)` around code that runs the program.** Its end also takes out what was
   imported meanwhile, but the package keeps the old module as an attribute. A later test then has two classes of
   one name, and equal objects are "not equal" (2026-12-30: 41 such modules after the tray's tests, one red test two
   modules later, only in that order). Take out and put back the one name that is meant.

Check a changed module with `python tests/stall_helper.py --seed N --gap-min 0 --gap-max 0.25 --
<test command>`: it stops the whole process tree for 150 to 400 ms at random moments, and prints
how many processes it stopped (zero or one means the run proves nothing).

**Before a push that changes windows or tests: `tools/remote_suite.sh --as-github`**, which puts the same modules
into one process in the same order as GitHub, with its fonts (2026-12-27: a test was red only there, after a
module that left the pointer over a chip). It has not GitHub's processors, so what depends on speed, like a picture
in the middle of an animation, can still be red only there.

**X11 tests that run beside each other, or beside somebody else's, go through `tools/isolated-x.sh <test
command>`** whenever their result is counted ("red in 3 of 60"), above all those of the clipboard: they
start more X servers, and two runs can meet on one (#380, #386: counts wrong in both directions). A
display number of its own for each run is not enough. `tools/isolated-x.sh --check` is the control.

**A commit that adds or renames a test module also runs the modules that read ALL of them** (2026-12-30: a new module
without `import sandboxed` was red on main, because only "its own" tests had been run): `test_user_dirs_bootstrap
test_user_dirs_guard test_module_names test_licensing test_no_private_paths test_old_names test_item_at_scan
test_detached_widgets_show_no_window test_ci_lfs`. For a new file in `tools/` or `src/` also `test_reading_count`,
`test_cache_scan`, `test_worker_scan`, `test_semantic_gap`, `test_i18n_coverage` and `test_copy_paths`; for a changed
guide or README `test_check_short_sentences`.
