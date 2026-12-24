#!/usr/bin/env python3
# Copyright 2026 Iblis Lin <iblis@apache.org>
# SPDX-License-Identifier: Apache-2.0
"""What the log of a probe says (#292), for run_probes.sh. Reads logs only; losses and times, no text.

  probe_watch.py same LOG RECORD      are the first 20 steps those of the record? status 0: yes, 1: no
  probe_watch.py well LOGS [--slow S] is this run well? status 0: yes, 1: no, with the reason

How near is "the same", fixed on 2026-12-24 before any step of the probes: the four short runs of 22 and 23 December against the long runs of
the same settings (probe, probe2, r8; steps 1 to 4) agree to 0.0000 in steps 1 and 2 and to 0.0011 in steps 3 and 4, for the card does not add
in the same order each time. So: steps 1 and 2 within 0.0002; steps 3 to 20 each within 0.010 and 0.003 in the mean; the same learning rates.
A run with other prompts must NOT pass this: run_probes.sh asks that too, or the check would say nothing.
"""
import argparse
import math
import os
import re
import sys
import time

STEP = re.compile(r"step=(\d+)/\d+ loss=(\S+) ce=(\S+) ctc=(\S+) lr=(\S+) gnorm=(\S+) elapsed_s=(\S+)")
STEPS, FIRST, EACH, MEAN = 20, 0.0002, 0.010, 0.003
STILL_MIN = 15


def steps(path):
    """{step: (loss, learning rate, seconds since the start)}; the last line of a step counts (a run that was resumed)."""
    out = {}
    if os.path.exists(path):
        with open(path, encoding="utf-8") as f:
            for m in filter(None, map(STEP.search, f)):
                out[int(m[1])] = (float(m[2]), float(m[5]), float(m[7]))
    return out


def same(log, record):
    """(yes or no, what was seen)"""
    a, b, want = steps(log), steps(record), range(1, STEPS + 1)
    if any(i not in x for x in (a, b) for i in want):
        return False, f"not {STEPS} steps in both: {len(a)} and {len(b)}"
    off = [abs(a[i][0] - b[i][0]) for i in want]
    rates = all(math.isclose(a[i][1], b[i][1], rel_tol=1e-6) for i in want)
    ok = rates and max(off[:2]) <= FIRST + 1e-9 and max(off) <= EACH + 1e-9 and sum(off) / STEPS <= MEAN + 1e-9
    return ok, f"steps 1 and 2 off by {max(off[:2]):.4f} (at most {FIRST}), the others by up to {max(off[2:]):.4f} ({EACH}), " \
               f"in the mean {sum(off) / STEPS:.4f} ({MEAN}); learning rates {'the same' if rates else 'DIFFERENT'}"


def well(logs, slow, now=None):
    """(yes or no, why): a loss that is a number, not over `slow` seconds a step, and something written in the last quarter of an hour."""
    files = [os.path.join(d, n) for d, _, names in os.walk(logs) for n in names]
    if not files:
        return True, "no log yet"
    still = ((now or time.time()) - max(map(os.path.getmtime, files))) / 60
    if still > STILL_MIN:
        return False, f"nothing written for {still:.0f} minutes"
    name = os.path.basename(os.path.normpath(logs))
    seen = steps(os.path.join(logs, f"{name}.log"))
    if not seen:
        return True, "no step yet"
    last = max(seen)
    if not all(math.isfinite(x[0]) for x in seen.values()):
        return False, f"a loss that is no number at step {min(i for i, x in seen.items() if not math.isfinite(x[0]))}"
    # the median of the last steps: the pass over the dev set stands between two of them and is no slowness
    took = sorted(seen[i][2] - seen[i - 1][2] for i in range(max(2, last - 19), last + 1) if i in seen and i - 1 in seen and seen[i][2] >= seen[i - 1][2])
    each = took[len(took) // 2] if took else 0
    if len(took) >= 5 and each > slow:
        return False, f"{each:.1f} s a step at step {last}, over {slow}"
    return True, f"step {last}, loss {seen[last][0]}, {each:.1f} s a step"


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = ap.add_subparsers(dest="what")
    sub.required = True                    # not as an argument: the host's own Python is 3.6
    p = sub.add_parser("same")
    p.add_argument("log")
    p.add_argument("record")
    p = sub.add_parser("well")
    p.add_argument("logs")
    p.add_argument("--slow", type=float, default=18.8, help="twice the control's 9.4 s a step")
    a = ap.parse_args(argv)
    ok, words = same(a.log, a.record) if a.what == "same" else well(a.logs, a.slow)
    print(words)
    return 0 if ok else 1


if __name__ == "__main__":
    sys.exit(main())
