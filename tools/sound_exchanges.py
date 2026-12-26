#!/usr/bin/env python3
# Copyright 2026 Iblis Lin <iblis@apache.org>
# SPDX-License-Identifier: Apache-2.0
"""Which sounds a model exchanges, counted on PUBLIC speech (#406).

The candidate list offers a word whose sound is only close. Which sounds are close is counted here, from
what a model wrote against what was read, and not taken from an idea of the accent.

THE RULE (written on 2026-12-26 before the first count; it is on issue #406)

A run. Both texts are converted as the program does it and aligned (`candidate_measure`). A longest row of wrong
  units is used when it is Han on both sides, one to four characters, with the same number of characters.
Its sound. A character is read as in the dictionary word it stands in. A syllable has an initial, a medial and a
  rime (`close_sounds.parts`), after the mergers that the list has anyway.
A case. Exactly one part of one syllable differs, everything else in the run sounds the same. One reading with
  the same sound makes it no case; readings that name two exchanges make it `ambiguous`. The same pair of words
  counts once in a corpus.
Chance. The right sides are dealt out anew among the runs of the same length, `--deals` times.
An exchange comes in with at least MIN_CASES cases, in at least MIN_CORPORA corpora, when at most MAX_REACHED of
  the deals reach its count: for every model that is counted.
Its price, in nats: how much rarer it is than an error of the same sound (`price`).

    sound_exchanges.py --dictionary lexicon.bin --model NAME=ROWS.jsonl [--model ...] [--json OUT]

ROWS: JSON lines with `corpus`, `read` and `written`. Public recordings only: examples are printed.
"""
import argparse
import collections
import functools
import itertools
import json
import math
import os
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.join(os.path.dirname(HERE), 'src'))
sys.path.insert(0, HERE)

from whisperwriter import close_sounds as cs  # noqa: E402
from whisperwriter import homophone_candidates as hc  # noqa: E402
from whisperwriter.evalset import mixed_errors as me  # noqa: E402
from whisperwriter.word_cutting import segment  # noqa: E402
import candidate_measure as cm  # noqa: E402
import kept_out  # noqa: E402

PARTS = ('initial', 'medial', 'rime')
MIN_CASES, MIN_CORPORA, MAX_REACHED = 5, 2, 0.001
LONGEST = 4


def syllables(lexicon, text):
    """For each character of `text` (Han only) its possible merged keys, a tuple, the usual one first."""
    out, at = [], 0
    for length in segment(lexicon, text):
        word = text[at:at + length]
        readings = lexicon.readings_of(word)
        if readings:
            out += [tuple(dict.fromkeys(hc.accent_key(r.syllables[i]) for r in readings))
                    for i in range(length)]
        else:
            out += [tuple(dict.fromkeys(hc.accent_key(r.syllables[0]) for r in lexicon.readings_of(ch)))
                    for ch in word]
        at += length
    return out


def keys_of(lexicon, text, start, end):
    return syllables(lexicon, text)[start:end]


@functools.lru_cache(maxsize=None)
def exchange(right, wrong):
    """One place: 'same', 'unknown', 'more', 'ambiguous', or (part, said, written)."""
    if not right or not wrong:
        return 'unknown'
    if set(right) & set(wrong):
        return 'same'
    found = set()
    for a, b in itertools.product(right, wrong):
        differ = [(name, x, y) for name, x, y in zip(PARTS, cs.parts(a), cs.parts(b)) if x != y]
        if len(differ) == 1:
            found.add(differ[0])
    if not found:
        return 'more'
    return found.pop() if len(found) == 1 else 'ambiguous'


def classify(right, wrong):
    """A whole run, given the keys of its characters on both sides."""
    places = [exchange(a, b) for a, b in zip(right, wrong)]
    for kind in ('unknown', 'more', 'ambiguous'):
        if kind in places:
            return kind
    other = [p for p in places if p != 'same']
    return 'same' if not other else other[0] if len(other) == 1 else 'more'


def _keys_by_unit(lexicon, units):
    """{number of a Han unit: its keys}; a row of Han units is cut into words as one text."""
    out = {}
    for han, row in itertools.groupby(enumerate(units), lambda x: hc.is_han(x[1][0])):
        row = list(row)
        if han:
            out.update(zip((i for i, _ in row), syllables(lexicon, ''.join(u for _, u in row))))
    return out


def runs_of(lexicon, read, written):
    """(the keys of the reference by unit, [(right units, wrong units, right keys, wrong keys)])."""
    ref, hyp = ([u for u, _, _ in cm.units(t)] for t in (read, written))
    right, wrong = _keys_by_unit(lexicon, ref), _keys_by_unit(lexicon, hyp)
    runs, now = [], None
    for op, i, j in me.align([cm.folded(u) for u in ref], [cm.folded(u) for u in hyp]):
        if op == me.MATCH:
            now = None
            continue
        if now is None:
            now = [], []
            runs.append(now)
        if i is not None:
            now[0].append(i)
        if j is not None:
            now[1].append(j)
    return right, [([ref[i] for i in a], [hyp[j] for j in b],
                    [right.get(i) for i in a], [wrong.get(j) for j in b]) for a, b in runs]


def _chance(runs, wanted, deals, seed):
    """{exchange: (mean, share of the deals that reach its count)}."""
    import numpy as np
    rng = np.random.default_rng(seed)
    number = {e: n for n, e in enumerate(wanted, 1)}
    counts = np.zeros((deals, len(wanted) + 1), int)
    for length in range(1, LONGEST + 1):
        some = [r for r in runs if len(r['right']) == length]
        if not some:
            continue
        # per place: 0 the same sound, n the exchange n, -1 anything else
        tables = [np.array([[{'same': 0}.get(e, number.get(e, -1))
                             for e in (exchange(a['right'][at], b['wrong'][at]) for a in some)]
                            for b in some]) for at in range(length)]
        rows = np.arange(len(some))
        for deal in range(deals):
            order = rng.permutation(len(some))
            places = np.stack([t[rows, order] for t in tables])
            one = (places != 0).sum(0) == 1
            at = places.sum(0)[one]             # the only place that is not 0
            np.add.at(counts[deal], at[at > 0], 1)
    return {e: (float(counts[:, n].mean()), float((counts[:, n] >= wanted[e]).mean()))
            for e, n in number.items()}


def count(lexicon, rows, deals=10_000, seed=406):
    """Everything about one model. `rows`: (corpus, read, written), converted."""
    said, kinds = collections.Counter(), collections.Counter()
    seen, total = {}, 0
    for corpus, read, written in rows:
        keys, runs = runs_of(lexicon, read, written)
        for some in keys.values():
            if some:
                total += 1
                for name, x in zip(PARTS, cs.parts(some[0])):
                    said[name, x] += 1
        for a, b, right, wrong in runs:
            if not a or not b or not all(hc.is_han(u[0]) for u in a + b):
                kinds['left out, added, or not Han'] += 1
            elif len(a) != len(b):
                kinds['other length'] += 1
            elif len(a) > LONGEST:
                kinds['longer'] += 1
            else:
                seen.setdefault((corpus, ''.join(a), ''.join(b)), {'right': right, 'wrong': wrong})
    cases = {}
    for (corpus, a, b), run in seen.items():
        kind = classify(run['right'], run['wrong'])
        if isinstance(kind, str):
            kinds[kind] += 1
            continue
        kinds['case'] += 1
        case = cases.setdefault(kind, {'n': 0, 'corpora': collections.Counter(), 'words': []})
        case['n'] += 1
        case['corpora'][corpus] += 1
        case['words'].append((corpus, a, b))
    chance = _chance(list(seen.values()), {e: c['n'] for e, c in cases.items()}, deals, seed)
    for e, case in cases.items():
        case['corpora'] = dict(case['corpora'])
        case['chance'], case['reached'] = chance[e]
    return {'cases': cases, 'runs': dict(kinds), 'said': dict(said), 'syllables': total,
            'same': kinds['same']}


def comes_in(case):
    return (case['n'] >= MIN_CASES and len(case['corpora']) >= MIN_CORPORA
            and case['reached'] <= MAX_REACHED)


def price(models, e):
    """The mean over the models (`count`) of ln(rate of the exchange / rate of the same-sound errors)."""
    part, said, _ = e
    out = [math.log((m['cases'][e]['n'] - m['cases'][e]['chance']) / m['said'][part, said]
                    / (m['same'] / m['syllables'])) for m in models]
    return min(hc.PRIOR['tw-near'], sum(out) / len(out))


def retroflex(lexicon, words):
    """Of cases with the merged z / c / s: how many are of zh / ch / sh on both sides, by the usual reading."""
    n = 0
    for _, a, b in words:
        for x, y in zip(a, b):
            first = [hc.split_syllable(lexicon.readings_of(ch)[0].syllables[0])[0] for ch in (x, y)]
            if first[0] != first[1] and all(i in ('zh', 'ch', 'sh') for i in first):
                n += 1
                break
    return n


def load(path):
    rows = cm.read_jsonl(path)
    out = {}
    for side in ('read', 'written'):
        lines = [' '.join(r[side].split()) for r in rows]
        out[side] = cm.as_the_program_writes('\n'.join(lines)).split('\n')
        if len(out[side]) != len(rows):
            raise SystemExit('the conversion lost a line')
    return [(r['corpus'], a, b) for r, a, b in zip(rows, out['read'], out['written'])]


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__.split('\n\n')[0])
    parser.add_argument('--dictionary', required=True, help='a .bin of tools/build_lexicon.py')
    parser.add_argument('--model', action='append', required=True, help='NAME=ROWS.jsonl')
    parser.add_argument('--deals', type=int, default=10_000)
    parser.add_argument('--json')
    a = parser.parse_args(argv)
    files = dict(m.split('=', 1) for m in a.model)
    a.files = list(files.values())
    kept_out.check(a)
    lexicon = hc.CompactLexicon(a.dictionary)
    models = {name: count(lexicon, load(path), a.deals) for name, path in files.items()}
    for name, m in models.items():
        print(name, 'syllables', m['syllables'], json.dumps(m['runs']))
    table = []
    for e in sorted({e for m in models.values() for e in m['cases']}):
        of = {name: m['cases'].get(e, {'n': 0, 'corpora': {}, 'chance': None, 'reached': None, 'words': []})
              for name, m in models.items()}
        ok = {name: c['n'] > 0 and comes_in(c) for name, c in of.items()}
        table.append({'part': e[0], 'said': e[1], 'written': e[2], 'in': all(ok.values()), 'ok': ok,
                      'price': round(price(list(models.values()), e), 2) if all(ok.values()) else None,
                      'models': {name: {**c, 'retroflex': retroflex(lexicon, c['words'])
                                        if e[0] == 'initial' else None} for name, c in of.items()}})
    table.sort(key=lambda r: -sum(c['n'] for c in r['models'].values()))
    for r in table:
        if max(c['n'] for c in r['models'].values()) >= 3:
            print('IN ' if r['in'] else '-- ', r['part'], f"{r['said'] or '0'}>{r['written'] or '0'}", r['price'],
                  *(f"{n}: {c['n']} (chance {c['chance'] or 0:.2f}, {c['reached']}) {c['corpora']}"
                    f" zh/ch/sh {c['retroflex']}" for n, c in r['models'].items()), sep='\t')
    if a.json:
        with open(a.json, 'w', encoding='utf-8') as f:
            json.dump({'files': {n: os.path.basename(p) for n, p in files.items()}, 'table': table,
                       'models': {n: {k: m[k] for k in ('runs', 'syllables', 'same')}
                                  | {'said': {' '.join(k): v for k, v in m['said'].items()}}
                                  for n, m in models.items()}}, f, ensure_ascii=False, indent=1)


if __name__ == '__main__':
    main()
