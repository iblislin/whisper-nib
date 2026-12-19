#!/usr/bin/env python3
# Copyright 2026 Iblis Lin <iblis@apache.org>
# SPDX-License-Identifier: Apache-2.0
"""
#71 ONNX experiment: accuracy of one run against another (e.g. int8 or int4 weights against the
fp16 control), from bench.py / check.py rows.

  score.py --clips MANIFEST --base BASE.jsonl RUN.jsonl [RUN.jsonl ...] [--boot 10000]

Per run, numbers only (the rows hold transcripts):
  - CER (%) of the text at the end (r6: the text; blockcausal: the last step's committed text),
    characters only, as r6_engines.py cer counts it, and the paired bootstrap 95 % interval of
    RUN - BASE (clips resampled with replacement, the same clips for both runs);
  - blockcausal only, over the live steps:
      committed CER: the committed text of each clip's last live step against the best-matching
        start of the reference (edit distance / committed characters), i.e. how wrong the text
        that will no longer change is while the user is still speaking;
      flicker: characters shown at one step (committed + provisional) that the next step no longer
        shows at the same place (shown length - common prefix), summed over the steps and divided
        by the characters of the clip's final text;
      committed retractions: steps whose committed text is not a prefix of the next step's
        (the engine never retracts committed text, so anything but 0 is a bug).
  A manifest without reference texts (the long inputs) gives flicker and retractions only.
"""
import argparse
import json
import os
import sys

import numpy as np

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from r6_engines import edits, norm  # noqa: E402


def best_prefix_edits(ref, hyp):
    """min over j of edits(ref[:j], hyp): how far hyp is from the closest start of ref."""
    p = list(range(len(ref) + 1))          # row for hyp[:0]: edits(ref[:j], '') = j
    for i, u in enumerate(hyp, 1):
        q = [i]
        for j, v in enumerate(ref, 1):
            q.append(min(p[j] + 1, q[-1] + 1, p[j - 1] + (u != v)))
        p = q
    return min(p)


def common_prefix(a, b):
    n = 0
    while n < min(len(a), len(b)) and a[n] == b[n]:
        n += 1
    return n


def per_clip(path, ref):
    """clip -> {'e', 'n'} (and the live-step numbers for blockcausal rows)."""
    with open(path, encoding='utf-8') as f:
        rows = [json.loads(x) for x in f if x.strip()]
    if not rows:
        raise SystemExit(f'{path}: no rows')
    out = {}
    if 'k' not in rows[0]:
        for r in rows:
            gold = norm(ref.get(r['clip'], ''))
            out[r['clip']] = {'e': edits(gold, norm(r['text'])), 'n': len(gold)}
        return out
    by = {}
    for r in rows:
        by.setdefault(r['clip'], []).append(r)
    for clip, steps in by.items():
        steps.sort(key=lambda r: r['k'])
        if not steps[-1]['last']:
            raise SystemExit(f'{path}: {clip} has no last step')
        gold = norm(ref.get(clip, ''))
        final = norm(steps[-1]['final'])
        d = {'e': edits(gold, final), 'n': len(gold), 'final_chars': len(final), 'live': len(steps) - 1,
             'flicker': 0, 'retract': 0}
        for a, b in zip(steps, steps[1:]):
            shown = norm(a['final'] + a['prov'])
            d['flicker'] += len(shown) - common_prefix(shown, norm(b['final'] + b['prov']))
            ca = norm(a['final'])
            d['retract'] += norm(b['final'])[:len(ca)] != ca
        if d['live']:
            committed = norm(steps[-2]['final'])
            d['ce'], d['cn'] = best_prefix_edits(gold, committed), len(committed)
        out[clip] = d
    return out


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument('--clips', required=True)
    ap.add_argument('--base', required=True)
    ap.add_argument('runs', nargs='+')
    ap.add_argument('--boot', type=int, default=10000)
    a = ap.parse_args()
    ref = {r['audio']: r.get('text', '') for r in (json.loads(x) for x in open(a.clips, encoding='utf-8') if x.strip())}
    has_ref = any(ref.values())
    base = per_clip(a.base, ref)
    rng = np.random.default_rng(0)
    for path in [a.base] + a.runs:
        run = per_clip(path, ref)
        clips = sorted(set(run) & set(base))
        if len(clips) != len(base) or len(clips) != len(run):
            print(f'{os.path.basename(path)}: clip sets differ ({len(run)} vs base {len(base)}, common {len(clips)})')
        line = f'{os.path.basename(path)}: clips {len(clips)}'
        if has_ref:
            e = np.array([run[c]['e'] for c in clips], float)
            eb = np.array([base[c]['e'] for c in clips], float)
            n = np.array([run[c]['n'] for c in clips], float)
            idx = rng.integers(0, len(clips), (a.boot, len(clips)))
            diff = (e[idx].sum(1) - eb[idx].sum(1)) / n[idx].sum(1) * 100
            lo, hi = np.percentile(diff, [2.5, 97.5])
            line += (f', CER {100 * e.sum() / n.sum():.2f}%, minus base {100 * (e.sum() - eb.sum()) / n.sum():+.2f} '
                     f'[{lo:+.2f}, {hi:+.2f}], clips with other errors than base {int((e != eb).sum())}')
        if 'live' in run[clips[0]]:
            live = [c for c in clips if run[c]['live']]
            fl = sum(run[c]['flicker'] for c in clips)
            chars = sum(run[c]['final_chars'] for c in clips)
            line += (f'; live steps {sum(run[c]["live"] for c in clips)}, flicker {100 * fl / max(1, chars):.2f}%, '
                     f'committed retractions {sum(run[c]["retract"] for c in clips)}')
            if has_ref and live:
                line += (f', committed CER {100 * sum(run[c]["ce"] for c in live) / max(1, sum(run[c]["cn"] for c in live)):.2f}% '
                         f'over {sum(run[c]["cn"] for c in live)} chars of {len(live)} clips')
        print(line, flush=True)


if __name__ == '__main__':
    main()
