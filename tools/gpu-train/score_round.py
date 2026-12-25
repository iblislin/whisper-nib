#!/usr/bin/env python3
# Copyright 2026 Iblis Lin <iblis@apache.org>
# SPDX-License-Identifier: Apache-2.0
"""One program for every number of a training round (#288, #293): finished texts in, one JSON file out.

    python3 score_round.py JOB.json --out evaluate.json [--weights merge.json]

It decodes nothing. JOB.json (README.md, "Scoring a round", describes every field):

  {"round": "r8.1", "run": "r8.1", "base": "r8", "models": ["r8.1", "r8", "r7.1"],
   "texts": "/runs/r8.1/texts/{model}/{file}.jsonl",
   "sets": {"cv300": {"refs": "cv300.jsonl", "id": ["clip"], "field": "ref"}},
   "measures": [{"key": "cv300", "kind": "mer", "set": "cv300", "file": "cv300-full"}]}

Each measure gives a result for each model and the difference run minus base. With "minus" (another file of the same
clips) the number is a gain inside each model, and the difference is that of the two gains. What a kind counts, for each clip:

  mer          wrong units of all units, mixed_errors with OpenCC s2twp, marks left out (percent)
  ends_early   clips whose last 8 units or more are missing             twice  clips that hold a passage of 10 units or more twice
  with_words   clips for which a letter or a digit comes out (non-speech)
  latin        clips that are written with Latin letters although the reference has none
  found        clips in which the word `name` of the reference row is written (percent)
  unsaid       clips in which a word of the row's list ("listed": the field that holds it) is written that is not said (percent)
  pauses       pauses of 0.3 s or more between the parts of a sound with a segment end in them (percent)
  segments     segments for each sound
  marks        punctuation marks for 100 letters, digits and characters
  capitals     words with a sure capital that are written so, of those found (percent); small: the same for ordinary words

"without": F in a measure leaves out the clips whose reference row has a true field F, for example those whose sentence stands
in a training list. "only": {F: value} counts the clips alone whose reference row has that value. "also_against": more models that `run` is compared with, in the same way.

"numbers_in_one_form": true gives every error rate a second time, KEY/numbers, with digits read out in Chinese characters on both
sides (number_form.py). A comparison with the stock model needs it: that model mostly writes digits, ours mostly do not.

"combined": [{"key", "kind", "of": [keys]}] puts measures together: "mean" is the mean of their differences with one range (parts
with the same clips are drawn together, parts with other clips apart), "count" the clips that all of them count.

All ranges are 95 % bootstrap intervals: clips drawn with replacement, or groups of clips ("group": a field of the
reference row), 10,000 times, seed 0, the same draws for every model. Texts, names and clip ids are never printed or
written into the output: numbers only. --answers FILE (mode 600) gets each answer of `run` with a listed word that nobody said, word
for word: it stays beside the texts.
"""
import argparse
import collections
import hashlib
import importlib.metadata
import json
import os
import re
import sys

import numpy as np

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path[:0] = [HERE, os.path.join(HERE, '..', '..', 'src')]
import number_form  # noqa: E402
import private_file  # noqa: E402
from whisperwriter.evalset import mixed_errors as me  # noqa: E402

BOOT, SEED = 10000, 0
TAIL = 8                # units missing at the end: the text stopped early
PASSAGE, MORE = 10, 3   # units: a passage written twice, and by how much longer than any in the reference
PAUSE, NEAR = 0.3, 0.6  # seconds
MARKS = frozenset('，。？！、；：,.?!;:')
COUNTS = ('ends_early', 'twice', 'with_words', 'latin')     # numbers of clips, no rate and no range
SCALE = {'segments': 1}
NUMBERS = 'numbers'     # the key of an error rate with numbers in one form (number_form.py)


class Wrong(ValueError):
    """The job or its files do not fit. The words never hold a text or a clip's name."""


def read_jsonl(path):
    with open(path, encoding='utf-8', errors='replace') as f:
        return [json.loads(line) for line in f if line.strip()]


def by_id(rows, fields, what):
    out = {}
    for r in rows:
        key = tuple(os.path.basename(r[f]) if f == 'wav' else r[f] for f in fields)
        if key in out:
            raise Wrong(f'{what}: a clip is there twice')
        out[key] = r
    if not out:
        raise Wrong(f'{what}: no rows')
    return out


def last_steps(rows):
    """A file of the live decoder has several steps `k` for a clip: the last one counts. Other files as they are."""
    if not rows or 'k' not in rows[0]:
        return rows
    last = {}
    for r in rows:
        if r['clip'] not in last or r['k'] > last[r['clip']]['k']:
            last[r['clip']] = r
    return list(last.values())


def read_texts(path, spec, what):
    """{id: row with 'said'} of one model's file."""
    where = spec.get('where', {})
    rows = last_steps([r for r in read_jsonl(path) if all(r.get(k) == v for k, v in where.items())])
    if rows and 'k' in rows[0]:
        rows = [{**r, 'said': r['final'] + r['prov']} for r in rows]
    else:
        rows = [{**r, 'said': r[spec.get('output_field', 'text')]} for r in rows]
    return by_id(rows, spec['id'], what)


def equal_forms(path):
    """([(pattern, form)], [(old, form)]) of a file with lines `cycle gan = CycleGAN`: two ways to write one word. The second list
    are the lines with Han characters. They are looked for after the conversion to Traditional characters and without the
    spaces between characters, single characters first: a word is written there as it is after those."""
    out, han = [], []
    with open(path, encoding='utf-8') as f:
        for line in f:
            if line.strip() and not line.startswith('#'):
                old, _, new = (x.strip() for x in line.partition('='))
                if not old or not new:
                    raise Wrong(f'{os.path.basename(path)}: a line is not `one form = other form`')
                if any(map(me.is_han, old)):
                    han.append((old, new))
                    continue
                words = r'\s+'.join(map(re.escape, old.split()))
                out.append((re.compile(rf'(?<![A-Za-z0-9]){words}(?![A-Za-z0-9])', re.I), new))
    for old, new in han:
        if any(other in new for other, _ in han):
            raise Wrong(f'{os.path.basename(path)}: a form that a line leads to is changed by another line')
        if len(old) > 1 and any(other in old for other, _ in han if len(other) == 1):
            raise Wrong(f'{os.path.basename(path)}: a word is never found, a single character of it is changed before')
    return out, sorted(han, key=lambda x: len(x[0]))


def capital_words(paths):
    """(words whose capitals are sure, ordinary words that are small) from the tables `phrase, form, kind, verdict`."""
    right, small = {}, set()
    for path in paths:
        with open(path, encoding='utf-8') as f:
            for old, new, kind, verdict, *_ in (line.rstrip('\n').split('\t') for line in f if line.strip()):
                if verdict != 'sure':
                    continue
                if new != old and len(old.split()) == len(new.split()):
                    right.update((a, b) for a, b in zip(old.split(), new.split()) if a != b and len(a) > 1)
                elif new == old and kind != 'variable':
                    small |= {w for w in old.split() if len(w) > 2}
    return right, small - set(right)


def longest_twice(units):
    """The longest passage that stands at two places without overlap."""
    n, best, before = len(units), 0, [0] * (len(units) + 1)
    for i in range(1, n + 1):
        now = [0] * (n + 1)
        for j in range(i + 1, n + 1):
            if units[i - 1] == units[j - 1] and before[j - 1] < j - i:
                now[j] = before[j - 1] + 1
                best = max(best, now[j])
        before = now
    return best


class Counter:
    """(number, of how many) for one clip, by kind."""

    def __init__(self, forms=None, capitals=({}, set())):
        self.forms, self.capitals, self.cache = forms or {}, capitals, {}          # forms: {name of a table: equal_forms(its file)}

    def units(self, text, table=None):
        if (text, table) not in self.cache:
            words, han = self.forms[table] if table else ((), ())
            changed = text
            for pattern, new in words:
                changed = pattern.sub(lambda _: new, changed)

            def one_spelling(x):
                x = me.to_traditional(x)
                for old, new in han:
                    x = x.replace(old, new)
                return x
            self.cache[text, table] = me.mer_tokens(changed, one_spelling)
        return self.cache[text, table]

    def count(self, kind, ref, row, field, table=None, listed='listed'):
        said = row['said']
        if table == NUMBERS:
            return number_form.count(ref[field], said)
        if kind in ('mer', 'ends_early'):
            a, b = self.units(ref[field], table), self.units(said, table)
            ops = [op for op, *_ in me.align(a, b)]
            if kind == 'mer':
                return sum(op != me.MATCH for op in ops), len(a)
            tail = next((i for i, op in enumerate(reversed(ops)) if op != me.DEL), len(ops))
            return int(tail >= TAIL), 1
        if kind == 'twice':
            here = longest_twice(self.units(said))
            return int(here >= PASSAGE and here > longest_twice(self.units(ref[field])) + MORE), 1
        if kind == 'with_words':
            return int(any(ch.isalnum() for ch in said)), 1
        if kind == 'latin':
            return int(bool(re.search('[A-Za-z]', said)) and not re.search('[A-Za-z]', ref[field])), 1
        if kind == 'found':
            return int(bool(me.find_runs(self.units(said), self.units(ref['name'])))), 1
        if kind == 'unsaid':
            return int(any(me.find_runs(self.units(said), u) and not me.find_runs(self.units(ref[field]), u)
                           for u in map(self.units, ref[listed]) if u)), 1
        if kind == 'segments':
            return len(row['segments']), 1
        if kind == 'pauses':
            gaps = [(a['end'], b['onset']) for a, b in zip(ref['clips'], ref['clips'][1:]) if b['start'] - a['end'] >= PAUSE]
            return sum(any(end - NEAR <= s[1] <= onset + NEAR for s in row['segments']) for end, onset in gaps), len(gaps)
        if kind == 'marks':
            return sum(ch in MARKS for ch in said), sum(ch.isalnum() for ch in said)
        if kind in ('capitals', 'small'):
            return self.capital(ref[field], said, kind)
        raise Wrong(f'unknown kind {kind}')

    def capital(self, ref, said, kind):
        right, small = self.capitals
        written = collections.defaultdict(collections.Counter)
        for w in re.findall(r'[A-Za-z][A-Za-z0-9\-]*', said):
            written[w.lower()][w] += 1
        good = found = 0
        for w, n in collections.Counter(re.findall(r'[a-z][a-z0-9\-]*', ref.lower())).items():
            form = right.get(w) if kind == 'capitals' else w if w in small else None
            if form is not None:
                k = min(n, sum(written[w].values()))
                found, good = found + k, good + min(k, written[w][form])
        return good, found


def draws(groups, seed=SEED):
    """BOOT rows of clip counts: how often each clip is drawn. Clips of one group are drawn together."""
    names = {g: i for i, g in enumerate(dict.fromkeys(groups))}
    index = np.array([names[g] for g in groups])
    drawn = np.random.default_rng(seed).integers(0, len(names), (BOOT, len(names)))
    times = np.zeros((BOOT, len(names)), np.int32)
    np.add.at(times, (np.arange(BOOT)[:, None], drawn), 1)
    return times[:, index].astype(float)


def spread_of(terms, times, scale):
    """(value, BOOT values) of a sum of rates: terms = [(sign, array of (number, of how many))]."""
    value, spread = 0.0, np.zeros(BOOT)
    for sign, a in terms:
        if not a[:, 1].sum():
            raise Wrong('nothing to divide by')
        value += sign * scale * a[:, 0].sum() / a[:, 1].sum()
        below = times @ a[:, 1]
        spread += sign * scale * (times @ a[:, 0]) / np.where(below == 0, np.nan, below)
    return value, spread


def summary(terms, times, scale):
    """A group without anything to count gives no figure: `value` is null and `nothing_to_count` says why. Whoever needs the figure
    has to refuse that; a mean over such a group (`combined`) is an error here."""
    if any(not a[:, 1].sum() for _, a in terms):
        return {'value': None, 'nothing_to_count': True}
    return number_of(*spread_of(terms, times, scale))


def number_of(value, spread):
    # + 0.0 makes 0.0 of -0.0
    return {'value': round(float(value), 2) + 0.0, 'range': [round(float(x), 2) + 0.0 for x in np.nanpercentile(spread, [2.5, 97.5])]}


def made_by(path, what):
    """What decode_round.py wrote down beside a file of texts: the settings, the engine and the weights."""
    try:
        with open(path + '.meta.json', encoding='utf-8') as f:
            return json.load(f)
    except FileNotFoundError:
        raise Wrong(f'{what}: nobody knows whose texts these are, there is no .meta.json') from None


def one_engine(metas, run, weights, what):
    """The texts of `run` must come from the weights that are judged, and those of all models from one engine with one request."""
    if metas[run].get('model_sha256') not in weights.values():
        raise Wrong(f'{what}: the texts are not from the weights of the round')
    same = [{k: v for k, v in about.items() if k != 'model_sha256'} for about in metas.values()]
    differ = sorted({k for about in same for k in about.keys() | same[0].keys() if about.get(k) != same[0].get(k)})
    if differ:
        raise Wrong(f'{what}: the models were not decoded in the same way: {", ".join(differ)}')
    return {k: v for k, v in same[0].items() if k in ('server_sha256', 'server_libs_sha256', 'vad_sha256')}


def score(job, folder='.', weights=None, answers=None, engines=None):
    """(results, differences) of a job; paths are relative to `folder`. With `weights` the texts of `run` must be theirs and
    all models decoded in one way; `engines` then gets {file: digests of the engine}."""
    at = lambda p: os.path.join(folder, p)      # noqa: E731
    run, base, models = job['run'], job['base'], job['models']
    bases = [base, *job.get('also_against', [])]
    if not {run, *bases} <= set(models) or len(set(models)) != len(models):
        raise Wrong('`models` must hold `run`, `base` and `also_against`, each once')
    tables = job.get('equal_forms') or {}
    counter = Counter({name: equal_forms(at(path)) for name, path in ({'equal-forms': tables} if isinstance(tables, str) else tables).items()},
                      capital_words(map(at, job['capitals'])) if job.get('capitals') else ({}, set()))
    refs = {name: by_id(last_steps(read_jsonl(at(s['refs']))), s['id'], f'references of {name}') for name, s in job['sets'].items()}
    results, differences, keys, kept, decoded = [], [], set(), {}, {} if engines is None else engines
    for m in job['measures']:
        kind, spec = m['kind'], {**job['sets'][m['set']], **m}
        wanted, field = refs[m['set']], spec.get('field', 'text')
        if 'at_least' in spec:
            wanted = {k: r for k, r in wanted.items() if r[spec['at_least'][0]] >= spec['at_least'][1]}
        if 'without' in spec:
            if any(spec['without'] not in r for r in wanted.values()):
                raise Wrong(f'{m["key"]}: a reference row does not say whether it is `{spec["without"]}`')
            wanted = {k: r for k, r in wanted.items() if not r[spec['without']]}
        if 'only' in spec:
            wanted = {k: r for k, r in wanted.items() if all(r.get(f) == v for f, v in spec['only'].items())}
            if not wanted:
                raise Wrong(f'{m["key"]}: no reference row is as `only` says')
        times = None if kind in COUNTS else draws([r[spec['group']] if spec.get('group') else k for k, r in wanted.items()])

        if weights is not None:
            names = [m['key']] if 'files' in spec else dict.fromkeys([spec['file'], m.get('minus', {}).get('file', spec['file'])])
            for file in names:
                what = f'{m["key"]}, {file}'
                metas = {n: made_by(at(spec['files'][n] if 'files' in spec else job['texts'].format(model=n, file=file)), what) for n in models}
                decoded[file] = one_engine(metas, run, weights, what)

        def arrays(model, table, spec=spec, wanted=wanted, field=field, kind=kind, m=m):
            out = []
            for sign, part in ((1, spec), (-1, {**spec, **m['minus']} if 'minus' in m else None)):
                if part is None:
                    continue
                what = f'{m["key"]}, {model}'
                path = part['files'][model] if 'files' in part else job['texts'].format(model=model, file=part['file'])
                rows = read_texts(at(path), part, what)
                missing = len(wanted.keys() - rows.keys())
                if missing:
                    raise Wrong(f'{what}: {missing} of {len(wanted)} clips have no text')
                out.append((sign, np.array([counter.count(kind, r, rows[k], field, table, spec.get('listed', 'listed')) for k, r in wanted.items()], float)))
                if answers is not None and kind == 'unsaid' and model == run:
                    answers.extend(f'{m["key"]}\tsaid: {r[field]}\twritten: {rows[k]["said"]}' for (k, r), hit in zip(wanted.items(), out[-1][1][:, 0]) if hit)
            return out

        for table in (None, *counter.forms, *([NUMBERS] if job.get('numbers_in_one_form') else [])) if kind == 'mer' else (None,):
            key, scale = m['key'] + (f'/{table}' if table else ''), SCALE.get(kind, 100)
            if key in keys:
                raise Wrong(f'two measures have the key {key}')
            keys.add(key)
            terms = {model: arrays(model, table) for model in models}
            about = {'set': m['set'], 'kind': kind, 'judge': ('mer-s2twp-numbers@1' if table == NUMBERS else 'mer-s2twp@2') if kind == 'mer' else f'{kind}@1',
                     **{k: spec.get(k, 'not said') for k in ('context', 'prompt', 'engine')}, 'clips': len(wanted)}
            for model, t in terms.items():
                counts = [[int(a[:, 0].sum()), int(a[:, 1].sum())] for _, a in t]
                number = {'value': sum(s * c[0] for (s, _), c in zip(t, counts))} if kind in COUNTS else summary(t, times, scale)
                results.append({'key': f'{key}/{model}', 'model': model, **about, **number, 'counts': counts})
            both = {b: terms[run] + [(-s, a) for s, a in terms[b]] for b in bases}
            for b, t in both.items():
                number = {'value': sum(int(s * a[:, 0].sum()) for s, a in t)} if kind in COUNTS else summary(t, times, scale)
                differences.append({'key': f'{key}/against-{b}', 'set': m['set'], 'kind': kind, **number})
            kept[key] = terms, both, [r[spec['group']] if spec.get('group') else k for k, r in wanted.items()], scale
    for c in job.get('combined', []):
        if c['key'] in keys or not set(c['of']) <= kept.keys():
            raise Wrong(f'{c["key"]}: the key is there already, or one of its parts is not measured')
        keys.add(c['key'])
        parts = [kept[k] for k in c['of']]
        if c['kind'] == 'mean':         # of the differences run minus base
            if len({tuple(p[2]) for p in parts}) not in (1, len(parts)):
                raise Wrong(f'{c["key"]}: some of its parts have the same clips and some have not')
            # the same clips are drawn together; clips of different sets one set at a time
            apart = len({tuple(p[2]) for p in parts}) > 1
            times = [draws(p[2], SEED + i if apart else SEED) for i, p in enumerate(parts)]
            for b in bases:
                drawn = [spread_of(p[1][b], t, p[3]) for p, t in zip(parts, times)]
                differences.append({'key': f'{c["key"]}/against-{b}', 'kind': 'mean', 'of': c['of'], **number_of(*(sum(x) / len(parts) for x in zip(*drawn)))})
        elif c['kind'] == 'count':      # clips of all the parts together
            total = {model: sum(int(p[0][model][0][1][:, 0].sum()) for p in parts) for model in models}
            results += [{'key': f'{c["key"]}/{m}', 'model': m, 'kind': 'count', 'of': c['of'], 'value': n, 'clips': sum(len(p[2]) for p in parts)} for m, n in total.items()]
            differences += [{'key': f'{c["key"]}/against-{b}', 'kind': 'count', 'of': c['of'], 'value': total[run] - total[b]} for b in bases]
        else:
            raise Wrong(f'{c["key"]}: unknown kind {c["kind"]}')
    return results, differences


def sha256(path):
    with open(path, 'rb') as f:
        return hashlib.sha256(f.read()).hexdigest()


def opencc_version():
    for name in ('opencc', 'opencc-python-reimplemented'):
        try:
            return f'{name} {importlib.metadata.version(name)}'
        except importlib.metadata.PackageNotFoundError:
            pass
    return 'not known'


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument('job')
    ap.add_argument('--out', required=True)
    ap.add_argument('--weights', help='merge.json of the round: its digests go into the output, and the texts of `run` must be from them')
    ap.add_argument('--answers', help='a private file for the answers of `run` with a listed word that nobody said')
    args = ap.parse_args(argv)
    with open(args.job, encoding='utf-8') as f:
        job = json.load(f)
    weights = None
    if args.weights:
        with open(args.weights, encoding='utf-8') as f:
            weights = {k: v for k, v in json.load(f).items() if k.endswith('_sha256')}
    try:
        answers, engines = [] if args.answers else None, {}
        results, differences = score(job, os.path.dirname(os.path.abspath(args.job)), weights, answers, engines)
        if args.answers:
            private_file.write(args.answers, ''.join(line + '\n' for line in answers))
            print(f'{len(answers)} answers with a listed word that nobody said: {args.answers}')
    except (Wrong, OSError, KeyError) as error:
        print(f'score_round: {type(error).__name__}: {error}', file=sys.stderr)
        return 1
    out = {'format': 1, 'stage': 'evaluate', 'round': job['round'], 'weights': weights or {},
           'scorer': {'score_round_sha256': sha256(os.path.abspath(__file__)), 'mixed_errors_sha256': sha256(me.__file__),
                      **({'number_form_sha256': sha256(number_form.__file__)} if job.get('numbers_in_one_form') else {}),
                      'opencc': opencc_version(), 'draws': BOOT, 'seed': SEED},
           'engines': engines,         # with --weights: which engine wrote each file
           'results': results, 'differences': differences, 'warnings': []}
    with open(args.out, 'w', encoding='utf-8') as f:
        json.dump(out, f, ensure_ascii=False, indent=1)
    for r in results + differences:
        print(f'{r["key"]:44s} {"nothing to count" if r["value"] is None else r["value"]:>8}' + (f'  [{r["range"][0]:+.2f}, {r["range"][1]:+.2f}]' if 'range' in r else ''))
    return 0


if __name__ == '__main__':
    sys.exit(main())
