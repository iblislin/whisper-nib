#!/usr/bin/env python3
# Copyright 2026 Iblis Lin <iblis@apache.org>
# SPDX-License-Identifier: Apache-2.0
"""
Compare reports of tools/server_bench.py clip by clip (#41). Standard library only.

    compare.py BASELINE.json CANDIDATE.json [CANDIDATE.json ...]

For every candidate: the corpus CER of both and the difference in points with a 95 % interval from a
paired bootstrap over the clips (10,000 resamples, seeded). The first concurrency level of each
report is used, and the first request of every clip. Negative: the candidate has fewer errors.
"""
import json
import random
import sys

RESAMPLES = 10000


def counts(path):
    """{clip: (edits, reference characters)}"""
    with open(path, encoding='utf-8') as f:
        clips = json.load(f)['levels'][0]['per_clip']
    return {name: (c['edits'][0], c['ref_chars']) for name, c in clips.items() if c.get('edits')}


def paired(base, cand, resamples=RESAMPLES, seed=0):
    """(clips, base CER, candidate CER, difference, low, high), all but the first in points."""
    names = sorted(set(base) & set(cand))
    if not names:
        raise SystemExit('the reports have no scored clip in common')
    rows = [(base[n][0], cand[n][0], base[n][1]) for n in names]
    chars = sum(r[2] for r in rows)
    rng, diffs = random.Random(seed), []
    for _ in range(resamples):
        drawn = rng.choices(rows, k=len(rows))
        diffs.append(100.0 * sum(c - b for b, c, _ in drawn) / sum(n for _, _, n in drawn))
    diffs.sort()
    return (len(names), 100.0 * sum(r[0] for r in rows) / chars, 100.0 * sum(r[1] for r in rows) / chars,
            100.0 * sum(r[1] - r[0] for r in rows) / chars,
            diffs[int(0.025 * resamples)], diffs[int(0.975 * resamples) - 1])


def main(argv):
    if len(argv) < 2:
        raise SystemExit(__doc__)
    base = counts(argv[0])
    for path in argv[1:]:
        n, a, b, diff, low, high = paired(base, counts(path))
        print('%s: %d clips, CER %.2f -> %.2f, %+.2f [%+.2f, %+.2f] points' % (path, n, a, b, diff, low, high))


if __name__ == '__main__':
    main(sys.argv[1:])
