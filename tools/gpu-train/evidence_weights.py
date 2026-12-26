#!/usr/bin/env python3
# Copyright 2026 Iblis Lin <iblis@apache.org>
# SPDX-License-Identifier: Apache-2.0
"""The weight of a pair "A was written, B was meant" (#224), for the jobs of decoder_evidence/evidence_decode.cpp.

    S+, S- = sum of (days since the event + 1)^-0.5 over the events for the pair and against it
    p      = (S+ + 1) / (S+ + S- + 4)
    weight = p * n / (n + 2)            n = number of events, both kinds

Long-term: at least 3 events for it on 3 different days, and no more than one against for four of them. While that
holds, an event does not get older than it was on the day from which it has held; a later one has no age.
"""
import collections

Event = collections.namedtuple('Event', 'day good')     # a datetime.date; False: the user kept or restored A


def is_long_term(events):
    good = [e for e in events if e.good]
    return len({e.day for e in good}) >= 3 and 4 * (len(events) - len(good)) <= len(good)


def long_term_since(events):
    """The day from which the pair has been long-term without a break, or None."""
    since = None
    for day in sorted({e.day for e in events}):
        if not is_long_term([e for e in events if e.day <= day]):
            since = None
        elif since is None:
            since = day
    return since


def weight(events, today):
    """0 without an event for the pair. Events after `today` are not known yet."""
    events = [e for e in events if e.day <= today]
    if not any(e.good for e in events):
        return 0.0
    until = long_term_since(events) or today
    good, bad = (sum((max(0, (until - e.day).days) + 1) ** -0.5 for e in events if e.good == kind) for kind in (True, False))
    return (good + 1) / (good + bad + 4) * len(events) / (len(events) + 2)


def evidence(rows, today):
    """The `evidence` of a job from rows (A, B, day, good), sorted by the pair."""
    events = collections.defaultdict(list)
    for a, b, day, good in rows:
        events[a, b].append(Event(day, good))
    weights = {pair: weight(found, today) for pair, found in events.items()}
    return [{'from': a, 'to': b, 'weight': w} for (a, b), w in sorted(weights.items()) if w > 0]
