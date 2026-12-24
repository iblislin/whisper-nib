#!/usr/bin/env python3
# Copyright 2026 Iblis Lin <iblis@apache.org>
# SPDX-License-Identifier: Apache-2.0
"""How good the correction window's list of candidates is, on PUBLIC recordings (#275).

`candidate_hit_rate.py` replays the user's own corrections. This program needs none: it takes public
speech that one of our recognisers has written down, compares it with what was read or said, and asks
the list about every wrong place, as a person would who sees that something is wrong there.

THE RULE (written before the first result; a change of it is a change of this text)

A case. The recognised text is converted as the program does it (OpenCC `s2tw` with the program's own list of
  words to keep); what was read stays as it was written. Both are cut into units: a Han character, or a
  run of other letters and digits. (Changed on 2026-12-24 after the first results: before, both texts went
  through `s2twp`, which also exchanges words, 支持 for 支援. No user sees that, and it hid errors in such words.) Levenshtein over the units; two forms of one character (the same Simplified
  form) are equal. A RUN is a longest row of units that are not equal. A run is a CASE when it is Han on
  both sides, one to four characters each, and the lengths differ by one at the most. The other runs
  (left out, added, with Latin letters or digits, longer) are counted and shown, never asked. A run
  that is the whole recognised text is a case too.
Its sound. `same tone`, `other tone`, `accent` (only the mergers of the engine make them equal),
  `fused` (two syllables run together) or `other`. The first four together are the HOMOPHONES, the
  errors that `candidate_hit_rate.py` counts.
The question. `click` (the main one): a double click on ONE wrong character. The person knows that the
  character is wrong, not how far the error goes, so the engine finds the span itself. Every character
  of the run is clicked, and the case counts the mean over its characters. `select`: exactly the
  wrong characters are selected. That uses the end of the error, which a person has to find, so it is an
  upper limit for the list alone.
A hit at k. One of the first k suggestions puts this run right and harms nothing: the text becomes the
  recognised one with this run corrected, or with this run and other runs inside the replaced span
  corrected. Two forms of one character count as equal here too.
The sample. The speaker, or the lecture, or the recording where no speaker is given (`group`); 95 %
  intervals from 10,000 draws of whole groups. One clip with several noises stays one group.
The parts. Every group is in `dev` or in `test`, given with the data, never in both. Everything is
  chosen on `dev`. `test` is for a finished list; every look at it is written down.
Time. One `suggest` of a click on one core, the dictionary and the model loaded; median and 95th
  percentile. The number of rows is not cut for the measurement.
Learning. None: no corrections and no personal words. So this is the first day of a new user.

GOOD ENOUGH FOR EVERYBODY, on `test`, `click`; every condition has to hold:
  1. Never slower than typing: the mean time saved per case (all cases, homophones or not) is above
     zero with its whole interval (`seconds_saved`).
  2. Useful: of the homophones at least 60 % have the right word in the first three, by the lower end of the
     interval.
  3. Quick: 95 % of the lists below 50 ms on one core of a test host, and below 100 ms on the slowest
     computer that is supported (`homophone_candidates.LIST_BUDGET_MS`).
  4. Harmless: of the clicks on a RIGHT character at most 2 % select more than its word (`too_wide`).

The time saved uses the keystroke-level model of Card, Moran and Newell (1980): a key takes 0.28 s, a
decision 1.35 s. After the double click a person who types needs KEYS_PER_HAN keys per character, one
key and one decision for the input method's own list; a person who picks needs one decision and one key.
Who does not find the word in the first five rows has lost one decision and types. This is a model of the
hands, not a measurement of people.

    cases    OUT.jsonl IN.jsonl...           find the cases (needs `opencc`)
    measure  CASES.jsonl --part dev --cedict FILE [--lm MODEL.klm] [--json OUT]

IN: JSON lines with `id`, `read`, `written`, `group`, `part` (dev or test) and `cond`; the name of the
file is the source. `earlier`, when it is there, is the recognised text of the segments before the clip, one
on a line, for a ranker that uses it. The files hold texts, so public recordings only. `measure` prints numbers only.
"""
import argparse
import collections
import functools
import itertools
import json
import os
import random
import statistics
import sys
import time

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.join(os.path.dirname(HERE), 'src'))
sys.path.insert(0, HERE)

from whisperwriter import homophone_candidates as hc  # noqa: E402
from whisperwriter.evalset import mixed_errors as me  # noqa: E402
from whisperwriter.word_frequency import FrequencyRanker  # noqa: E402
import candidate_hit_rate as chr_tool  # noqa: E402
import kept_out  # noqa: E402

PARTS = ('dev', 'test')
TOPS = (1, 3, 5, 9)
SOUNDS = ('same tone', 'other tone', 'accent', 'fused', 'other')
HOMOPHONES = SOUNDS[:-1]
KEY_S, DECIDE_S = 0.28, 1.35
READ_ROWS = 5           # nobody is assumed to read further
RIGHT_CLICKS = 2000     # clicks on right characters


# -- the runs ---------------------------------------------------------------------------------------

@functools.lru_cache(maxsize=None)
def _simplified():
    import opencc
    return opencc.OpenCC('t2s').convert


@functools.lru_cache(maxsize=None)
def folded(unit):
    """A unit without the difference between two forms of one character."""
    return _simplified()(unit) if hc.is_han(unit[0]) else unit.lower()


def fold(text):
    return ''.join(folded(ch) for ch in text)


def units(text):
    """[(unit, start, end)]: each Han character, each run of other letters and digits."""
    out = []
    for i, ch in enumerate(text):
        if hc.is_han(ch):
            out.append((ch, i, i + 1))
        elif ch.isalnum():
            if out and out[-1][2] == i and not hc.is_han(out[-1][0][-1]):
                out[-1] = out[-1][0] + ch, out[-1][1], i + 1
            else:
                out.append((ch, i, i + 1))
    return out


def runs_of(read, written):
    """The runs of the rule, as dicts: `start`, `end` in `written`, `right` (what stands there in
    `read`), `kind`: 'case', 'left out', 'added', 'latin or number' or 'longer'."""
    ref, hyp = units(read), units(written)
    runs, now, at = [], None, 0
    for op, i, j in me.align([folded(u) for u, _, _ in ref], [folded(u) for u, _, _ in hyp]):
        if op == me.MATCH:
            now, at = None, hyp[j][2]
            continue
        if now is None:
            now = {'start': None, 'end': at, 'right': [], 'wrong': []}
            runs.append(now)
        if i is not None:
            now['right'].append(ref[i][0])
        if j is not None:
            now['wrong'].append(hyp[j][0])
            if now['start'] is None:
                now['start'] = hyp[j][1]
            now['end'] = at = hyp[j][2]
    return [{'start': r['end'] if r['start'] is None else r['start'], 'end': r['end'],
             'right': _joined(r['right']), 'kind': _kind(r, written)} for r in runs]


def _joined(parts):
    """Units side by side, with a space between two that are not Han."""
    out = ''
    for unit in parts:
        out += (' ' if out and not hc.is_han(out[-1]) and not hc.is_han(unit[0]) else '') + unit
    return out


def _kind(run, written):
    right, wrong = run['right'], run['wrong']
    if not wrong:
        return 'left out'
    if not right:
        return 'added'
    if not all(hc.is_han(u[0]) for u in right + wrong):
        return 'latin or number'
    whole = run['end'] - run['start'] == len(wrong)     # no mark or space inside
    if len(right) <= 4 and len(wrong) <= 4 and abs(len(right) - len(wrong)) <= 1 and whole:
        return 'case'
    return 'longer'


def as_the_program_writes(text):
    """The conversion of the recommended configuration (`opencc_config: s2tw`), line by line."""
    from whisperwriter.postprocess import convert_keeping
    return convert_keeping(text, 's2tw', None)


def rows_of(source, lines, convert=as_the_program_writes):
    """One row per clip, with its text as recognised and its runs."""
    for line in lines:
        if line['part'] not in PARTS:
            raise ValueError(f'{source}: the part of a clip is neither dev nor test')
    # in one call: where the `opencc` program is installed, each call starts it
    one_line = [' '.join(line['written'].split('\n')) for line in lines]
    recognised = convert('\n'.join(one_line)).split('\n') if lines else []
    if len(recognised) != len(lines):
        raise ValueError(f'{source}: the conversion lost a line')
    for line, written in zip(lines, recognised):
        read, written = line['read'].strip(), written.strip()
        yield {'source': source, 'id': line['id'], 'group': line['group'], 'part': line['part'],
               'cond': line['cond'], 'written': written, 'units': len(units(read)),
               'earlier': convert(line['earlier']) if line.get('earlier') else '',
               'runs': runs_of(read, written)}


def check_parts(rows):
    """Raises ValueError when a group is in both parts."""
    parts = {}
    for row in rows:
        if parts.setdefault(row['group'], row['part']) != row['part']:
            raise ValueError('a group (speaker, lecture) is in dev and in test')


# -- one case ------------------------------------------------------------------------------------------

def sound_of(lexicon, wrong, right):
    """One of SOUNDS: the nearest relation between any two readings."""
    if len(wrong) == len(right):
        pairs = list(itertools.product(lexicon.span_readings(wrong), lexicon.span_readings(right)))
        if any(a == b for a, b in pairs):
            return 'same tone'
        if any(hc.word_key(a.syllables, False) == hc.word_key(b.syllables, False)
               for a, b in pairs):
            return 'other tone'
    return {'same': 'accent', 'fused': 'fused', None: 'other'}[
        chr_tool.sound_relation(lexicon, wrong, right)]


def corrected(text, runs):
    """`text` with every run of `runs` replaced by what is right there."""
    for run in sorted(runs, key=lambda r: (r['start'], r['end']), reverse=True):
        text = text[:run['start']] + run['right'] + text[run['end']:]
    return text


def is_hit(text, runs, run, suggestion):
    """Whether the suggestion puts `run` right and harms nothing."""
    start, end = suggestion.start, suggestion.end
    if not (start <= run['start'] and run['end'] <= end):
        return False
    new = fold(text[:start] + suggestion.text + text[end:])
    others = [r for r in runs if r is not run and start <= r['start'] and r['end'] <= end]
    return any(fold(corrected(text, (run,) + more)) == new
               for n in range(len(others) + 1) for more in itertools.combinations(others, n))


def ask(engine, row, run, start, end):
    """(rank of the first suggestion that is a hit or None, characters the list replaces, ms)."""
    text, runs = row['written'], row['runs']
    found, ms = hc.timed_suggest(engine, text, start, end, limit=10_000,
                                 earlier=row.get('earlier', ''))
    rank = next((s.rank for s in found if is_hit(text, runs, run, s)), None)
    if found:
        length = found[0].end - found[0].start
    elif start != end:
        length = end - start
    else:
        a, b = hc.dictionary_word(engine.lexicon, text, start)
        length = b - a
    return rank, length, ms


def seconds_saved(rank, typed):
    """What the list saves against typing `typed` characters over the same selection."""
    if rank is None or rank > READ_ROWS:
        return -DECIDE_S
    typing = DECIDE_S + KEY_S * (chr_tool.KEYS_PER_HAN * typed + 1)
    return typing - (DECIDE_S + KEY_S)


def measure_rows(engine, rows, select=True):
    """One dict per case: its figures under `click` and `select`, means over the clicks."""
    out = []
    for row in rows:
        text, runs = row['written'], row['runs']
        for run in runs:
            if run['kind'] != 'case':
                continue
            longer = len(run['right']) - (run['end'] - run['start'])
            case = {'source': row['source'], 'group': row['group'], 'cond': row['cond'],
                    'sound': sound_of(engine.lexicon, text[run['start']:run['end']], run['right'])}
            questions = {'click': [(at, at) for at in range(run['start'], run['end'])]}
            if select:
                questions['select'] = [(run['start'], run['end'])]
            for name, spans in questions.items():
                asked = [ask(engine, row, run, a, b) for a, b in spans]
                ranks = [rank for rank, _, _ in asked]
                case[name] = {
                    **{f'top{k}': statistics.mean(r is not None and r <= k for r in ranks)
                       for k in TOPS},
                    'anywhere': statistics.mean(r is not None for r in ranks),
                    'saved': statistics.mean(seconds_saved(r, max(1, n + longer))
                                             for r, n, _ in asked),
                    'ms': [ms for _, _, ms in asked]}
            out.append(case)
    return out


def too_wide(engine, rows, clicks=RIGHT_CLICKS, seed=275):
    """(clicks on right characters, those that selected more than the dictionary word although no
    error is in the selection), for `clicks` characters drawn evenly."""
    places = [(row, i) for row in rows for i, ch in enumerate(row['written']) if hc.is_han(ch)
              and not any(r['start'] <= i < r['end'] for r in row['runs'])]
    if len(places) > clicks:
        places = random.Random(seed).sample(places, clicks)
    n = wide = 0
    for row, at in places:
        text = row['written']
        start, end = engine.word_at(text, at, earlier=row.get('earlier', ''))
        if any(r['start'] < end and start < r['end'] or start < r['start'] == r['end'] < end
               for r in row['runs']):
            continue
        n += 1
        wide += (start, end) != hc.dictionary_word(engine.lexicon, text, at)
    return n, wide


# -- the figures -----------------------------------------------------------------------------------------

def interval(values, groups, draws=10_000, seed=0):
    """[mean, low, high]: 95 %, whole groups drawn with replacement."""
    import numpy as np
    names, at = np.unique(np.array(groups), return_inverse=True)
    top = np.bincount(at, np.array(values, float), len(names))
    base = np.bincount(at, minlength=len(names)).astype(float)
    pick = np.random.default_rng(seed).multinomial(
        len(names), np.full(len(names), 1 / len(names)), size=draws)
    low, high = np.percentile((pick @ top) / (pick @ base), [2.5, 97.5])
    return [round(float(x), 4) for x in (top.sum() / base.sum(), low, high)]


def figures(cases, name):
    """The figures of one table row for the question `name`."""
    if not cases:
        return {'cases': 0}
    groups = [c['group'] for c in cases]
    ms = sorted(x for c in cases for x in c[name]['ms'])
    out = {'cases': len(cases), 'groups': len(set(groups))}
    for key in [f'top{k}' for k in TOPS] + ['anywhere', 'saved']:
        out[key] = interval([c[name][key] for c in cases], groups)
    out['ms_median'] = round(statistics.median(ms), 1)
    out['ms_p95'] = round(chr_tool.percentile(ms, 95), 1)
    return out


def summary(engine, rows, cases):
    """Everything `measure` prints."""
    kinds = collections.defaultdict(collections.Counter)
    for row in rows:
        kinds[row['source']]['clips'] += 1
        kinds[row['source']]['units'] += row['units']
        for run in row['runs']:
            kinds[row['source']][run['kind']] += 1
    slices = {'all cases': cases, 'homophones': [c for c in cases if c['sound'] in HOMOPHONES]}
    for sound in SOUNDS:
        slices[f'sound: {sound}'] = [c for c in cases if c['sound'] == sound]
    for source in sorted(kinds):
        here = [c for c in cases if c['source'] == source]
        slices[f'{source}: all'] = here
        slices[f'{source}: homophones'] = [c for c in here if c['sound'] in HOMOPHONES]
    for cond in sorted({c['cond'] for c in cases}):
        slices[f'cond {cond}: homophones'] = [c for c in slices['homophones']
                                              if c['cond'] == cond]
    clicks, wide = too_wide(engine, rows)
    result = {'ranker': engine.source, 'runs': {s: dict(k) for s, k in kinds.items()},
              'right_clicks': clicks, 'too_wide': round(wide / clicks, 4) if clicks else None}
    for name in ('click', 'select'):
        if cases and name in cases[0]:
            result[name] = {title: figures(some, name) for title, some in slices.items()}
    return result


def verdict(result, select='click'):
    """The conditions of GOOD ENOUGH that this program can judge: {condition: bool}."""
    of = result[select]
    return {'1 never slower than typing': of['all cases']['saved'][1] > 0,
            '2 useful': bool(of['homophones']['cases']) and of['homophones']['top3'][1] >= 0.60,
            '3 quick (this computer)': of['all cases']['ms_p95'] < 50,
            '4 harmless': (result['too_wide'] or 0) <= 0.02}


def read_jsonl(path):
    with open(path, encoding='utf-8') as f:
        return [json.loads(line) for line in f if line.strip()]


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__.split('\n\n')[0])
    sub = parser.add_subparsers(dest='cmd', required=True)
    c = sub.add_parser('cases')
    c.add_argument('out')
    c.add_argument('inputs', nargs='+')
    m = sub.add_parser('measure')
    m.add_argument('cases')
    m.add_argument('--part', required=True, choices=PARTS)
    m.add_argument('--cedict', required=True,
                   help='the dictionary: a CC-CEDICT file, or a .bin of tools/build_lexicon.py')
    order = m.add_mutually_exclusive_group()
    order.add_argument('--lm', help='an n-gram file, ours or KenLM\'s; none: by sound')
    order.add_argument('--frequency', action='store_true',
                       help='by how common the words are (a .bin that was built with counts)')
    m.add_argument('--source', nargs='+', help='only these sources')
    m.add_argument('--json', help='also write the result here')
    a = parser.parse_args(argv)
    kept_out.check(a)
    if a.cmd == 'cases':
        rows = [row for path in a.inputs for row in rows_of(
            os.path.splitext(os.path.basename(path))[0], read_jsonl(path))]
        check_parts(rows)
        with open(a.out, 'w', encoding='utf-8') as f:
            f.writelines(json.dumps(row, ensure_ascii=False) + '\n' for row in rows)
        count = collections.Counter((row['source'], row['part'], run['kind'])
                                    for row in rows for run in row['runs'])
        for key, n in sorted(count.items()):
            print(*key, n, sep='\t')
        return
    rows = read_jsonl(a.cases)
    check_parts(rows)
    rows = [r for r in rows if r['part'] == a.part and (not a.source or r['source'] in a.source)]
    if not any(run['kind'] == 'case' for row in rows for run in row['runs']):
        parser.error('no case in this part')
    compact = a.cedict.endswith('.bin')
    if a.frequency and not compact:
        parser.error('--frequency needs a .bin of tools/build_lexicon.py')
    lexicon = (hc.CompactLexicon if compact else hc.load_cedict)(a.cedict)
    ranker = (FrequencyRanker(lexicon) if a.frequency else
              hc.load_ranker(a.lm) if a.lm else hc.PriorRanker())
    engine = hc.CandidateEngine(lambda: lexicon, lambda: ranker)
    engine.ready()
    started = time.monotonic()
    result = {'part': a.part, 'dictionary': type(lexicon).__name__, 'lm': os.path.basename(a.lm or ''),
              **summary(engine, rows, measure_rows(engine, rows))}
    result['good_enough'] = verdict(result)
    result['minutes'] = round((time.monotonic() - started) / 60, 1)
    text = json.dumps(result, indent=1, ensure_ascii=False)
    print(text)
    if a.json:
        with open(a.json, 'w', encoding='utf-8') as f:
            f.write(text + '\n')


if __name__ == '__main__':
    main()
