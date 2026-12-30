#!/usr/bin/env python3
# Copyright 2026 Iblis Lin <iblis@apache.org>
# SPDX-License-Identifier: Apache-2.0
"""#145: one fixed encoder window for a whole micro-batch (`--windows 30:0.5,10:0.25,15:0.125,20:0.125`).
Needs only torch.

`--short-window-share` (short_window.py) gives every clip a window of its own length plus a margin. This is the
other way: every micro-batch holds rows of ONE window, the given shares of the micro-batches, and a row only gets
a window that holds its whole sound. A window of W seconds is W * 50 encoder frames; the mel and the position
table are cut to their first rows exactly as in short_window.encode (the run time does the same).

What the option changes is only WHICH rows stand together in a micro-batch. The row, its use (the pass), its
prompt, its noise and its time-stamp mode are what they are without it, and every row is read once a pass. As
without the option, the rows that do not fill the last micro-batch of a pass (the last len % batch_size places of
the shuffled order) are not read in that pass.

The layout of a pass is a pure function of (seed, pass, row durations, shares, batch size):
  * the shuffled order is the one of resumable_train.EpochSampler;
  * the micro-batches are given their windows in blocks of BLOCK, so that every stretch of the run has the
    asked shares;
  * rows that only the longer windows hold are placed first, each in one of the windows that hold it, drawn in
    proportion to the places still free there. A row with a `pin_window` (seconds) in its manifest line goes to
    that window.
So a resume continues it: the sampler skips the micro-batches that are done.

A row may be longer than its manifest says: train_lora_r32.py compares every clip's real length with its window
and stops with exit code BREACH_EXIT.
"""
import collections
import random

import resumable_train as rt

FRAMES_PER_S = 50
FULL_S = 30.0
BLOCK = 8                    # micro-batches in which the shares are met again
TOLERANCE_S = 1e-3           # a duration in a manifest is rounded to a millisecond
BREACH_EXIT = 6              # exit code of a run that stops because a clip did not fit its window
PIN = "pin_window"


class Breach(Exception):
    """A micro-batch held two windows, or a clip longer than its window."""


def parse(text):
    """'30:0.5,10:0.25' -> [(10.0, 0.25), (30.0, 0.5)], sorted by the window. ValueError says what is wrong."""
    out = []
    for part in text.split(","):
        seconds, _, share = part.partition(":")
        try:
            out.append((float(seconds), float(share)))
        except ValueError:
            raise ValueError(f"'{part}' is not SECONDS:SHARE") from None
    out.sort()
    if len({w for w, _ in out}) != len(out):
        raise ValueError("a window is named twice")
    for window, share in out:
        if not 1.0 <= window <= FULL_S or abs(window * FRAMES_PER_S - round(window * FRAMES_PER_S)) > 1e-9:
            raise ValueError(f"a window of {window} s: 1 to 30 s, in steps of 0.02 s")
        if not share > 0:
            raise ValueError(f"the share of the {window:g} s window must be above 0")
    total = sum(s for _, s in out)
    if abs(total - 1.0) > 1e-6:
        raise ValueError(f"the shares add up to {total:g}, not 1")
    return out


def frames(seconds):
    return int(round(seconds * FRAMES_PER_S))


def schedule(spec, n_batches, rng):
    """The window (index into spec) of each of the n_batches micro-batches of a pass."""
    total = sum(share for _, share in spec)
    credit, done = [0.0] * len(spec), [0] * len(spec)
    order = []
    for _ in range(n_batches):               # smooth weighted round robin: every prefix is within 1 of the shares
        for i, (_, share) in enumerate(spec):
            credit[i] += share / total
        best = max(range(len(spec)), key=lambda i: (credit[i], -done[i]))
        credit[best] -= 1.0
        done[best] += 1
        order.append(best)
    for at in range(0, n_batches, BLOCK):
        block = order[at:at + BLOCK]
        rng.shuffle(block)
        order[at:at + BLOCK] = block
    return order


def layout(order, durations, spec, batch_size, rng, pins=None):
    """[(window index, [row indices])] of one pass over `order`, the shuffled row indices."""
    pins = pins or {}
    used = order[:len(order) // batch_size * batch_size]
    batches = schedule(spec, len(used) // batch_size, rng)
    free = [batches.count(i) * batch_size for i in range(len(spec))]
    place = {}

    def put(row, window):
        if free[window] <= 0:
            raise ValueError(f"the {spec[window][0]:g} s window has no place left for the rows that need it: "
                             "give it a larger share")
        free[window] -= 1
        place[row] = window

    need = {}
    for row in used:
        smallest = next((i for i, (w, _) in enumerate(spec) if durations[row] <= w + TOLERANCE_S), None)
        if smallest is None:
            raise ValueError(f"a row of {durations[row]:g} s is longer than every window")
        if row in pins:
            if pins[row] < smallest:
                raise ValueError(f"a row of {durations[row]:g} s is pinned to a window that does not hold it")
            put(row, pins[row])
        else:
            need[row] = smallest
    for smallest in reversed(range(len(spec))):
        for row in used:
            if need.get(row) != smallest:
                continue
            weights = [free[i] if i >= smallest else 0 for i in range(len(spec))]
            total = sum(weights)
            if not total:
                put(row, smallest)                       # raises: nothing that holds it has a place
            at, window = rng.random() * total, 0
            while at >= weights[window]:
                at -= weights[window]
                window += 1
            put(row, window)
    queues = [collections.deque(row for row in used if place[row] == i) for i in range(len(spec))]
    return [(i, [queues[i].popleft() for _ in range(batch_size)]) for i in batches]


class WindowSampler(rt.EpochSampler):
    """resumable_train.EpochSampler whose order is that of the pass's layout: a DataLoader with this batch size
    and drop_last gives one window's rows in every micro-batch, and skip_next() resumes it as before."""

    def __init__(self, rows, seed, spec, batch_size):
        super().__init__(len(rows), seed=seed)
        self.spec, self.batch_size = spec, batch_size
        self.durations = [float(r["duration"]) for r in rows]
        self.pins = {}
        for i, row in enumerate(rows):
            if PIN in row:
                match = [j for j, (w, _) in enumerate(spec) if w == float(row[PIN])]
                if not match:
                    raise ValueError(f"a row is pinned to a window of {row[PIN]} s, which --windows does not have")
                self.pins[i] = match[0]
        self._made = None                        # (epoch, batches, {row: seconds of its window})

    def _plan(self):
        if self._made is None or self._made[0] != self.epoch:
            rng = random.Random(f"fixed-windows|{self.seed}|{self.epoch}")
            batches = layout(super()._indices(), self.durations, self.spec, self.batch_size, rng, self.pins)
            window_of = {row: self.spec[i][0] for i, rows in batches for row in rows}
            self._made = (self.epoch, batches, window_of)
        return self._made

    def _indices(self):
        return [row for _, rows in self._plan()[1] for row in rows]

    def window_of(self, row):
        return self._plan()[2][row]

    def planned(self):
        """{window seconds: micro-batches} of the current pass."""
        return dict(collections.Counter(self.spec[i][0] for i, _ in self._plan()[1]))


class Count:
    """What the training micro-batches of a run had: per window the micro-batches, rows and longest sound."""

    def __init__(self, spec):
        self.spec = spec
        self.seen = {frames(w): [0, 0, 0.0] for w, _ in spec}
        self.step = []                            # (frames, longest) of the micro-batches of this optimizer step

    def check(self, window, sound):
        """window: (batch,) encoder frames; sound: (batch,) seconds. The frames of the micro-batch."""
        values = set(int(v) for v in window)
        if len(values) != 1:
            raise Breach(f"a micro-batch with the windows {sorted(values)} (encoder frames)")
        ctx = values.pop()
        longest = max(float(s) for s in sound)
        if longest > ctx / FRAMES_PER_S + TOLERANCE_S:
            raise Breach(f"a clip of {longest:.3f} s in a window of {ctx / FRAMES_PER_S:g} s")
        seen = self.seen[ctx]
        seen[0] += 1
        seen[1] += len(window)
        seen[2] = max(seen[2], longest)
        self.step.append((ctx, longest))
        return ctx

    def step_text(self):
        """' win_s=10,30 longest_s=9.81,17.20' of the micro-batches since the last call."""
        if not self.step:
            return ""
        text = (" win_s=" + ",".join(f"{c / FRAMES_PER_S:g}" for c, _ in self.step)
                + " longest_s=" + ",".join(f"{s:.2f}" for _, s in self.step))
        self.step = []
        return text

    def summary(self):
        total = sum(n for n, _, _ in self.seen.values()) or 1
        return "; ".join(f"{c / FRAMES_PER_S:g} s: {n} micro-batches ({100 * n / total:.2f} %), {rows} rows, "
                         f"longest sound {longest:.2f} s" for c, (n, rows, longest) in sorted(self.seen.items()))

    def state(self):
        return {str(c): v[:] for c, v in self.seen.items()}

    def load_state(self, state):
        self.seen = {int(c): v[:] for c, v in state.items()}


def fingerprint(spec, pins):
    """What a resume is compared on (added to the run's fingerprint only when the option is on)."""
    return {"windows": [list(w) for w in spec], "block": BLOCK, "pinned_rows": pins}
