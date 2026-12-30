#!/usr/bin/env python3
# Copyright 2026 Iblis Lin <iblis@apache.org>
# SPDX-License-Identifier: Apache-2.0
"""How often the row for a word of the person (#440, #439) is there needlessly, and how often it has the right
name, on PUBLIC sentences with INVENTED names.

THE RULE was written on 2026-12-26 before the first count; the design of the candidate list has it.

The words. Rows of characters drawn with a fixed seed: a quarter of two characters, half of three, a quarter of
  four; half of each length from the 1,000 most common characters, half from places 1,001 to 4,000. Not a word of
  the dictionary, not in any sentence used here. A real person may have such a name by chance.
The wrong text. The name takes the place of a dictionary word of a public sentence. It is then written with the
  characters of the same merged sound that the language model likes best there. **So "the name is found" is nearly
  true by construction**: a real recogniser also writes other sounds. What can fail are the needless rows.
Needless. The row is there and does not put the place right. On right text every row is needless.

    taught_row_measure.py CASES.jsonl --dictionary lexicon-1.bin --lm FILE --draw dev|judge [--json OUT]

CASES: `candidate_measure.py cases`. The limits (`LIMITS`) are our choice; nobody has counted how many words a
person teaches.
"""
import argparse
import collections
import json
import os
import random
import statistics
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.join(os.path.dirname(HERE), 'src'))
sys.path.insert(0, HERE)

from whispernib import homophone_candidates as hc  # noqa: E402
from whispernib.terms import Term, TermSource  # noqa: E402
from whispernib.word_frequency import FrequencyRanker  # noqa: E402
import candidate_hit_rate as chr_tool  # noqa: E402
import candidate_measure as cm  # noqa: E402
import kept_out  # noqa: E402

DRAWS = {'dev': (200, 4390, 439), 'judge': (400, 4391, 440)}    # names, their seed, the seed of the places
TAUGHT = 100, 1000, 5000                # how many words the person has taught; the last is only shown
RIGHT_PLACES = 2000
TIMED = 500
WEIGHT = 1.8                            # of a word added by hand and never used, in the personal dictionary
WAYS = 200                              # of writing a name wrong that the model is asked about
# {question: {taught: the largest share of lists with a needless row}}
LIMITS = {'right click': {100: 0.01, 1000: 0.05}, 'right word': {100: 0.01, 1000: 0.05},
          'error click': {100: 0.02, 1000: 0.10}, 'error word': {100: 0.02, 1000: 0.10}}
FOUND = {'selected': 0.95, 'click': 0.90, 'group': 0.85}


class Words(TermSource):
    def __init__(self, words, weight=0.0):
        self._terms = tuple(Term(w, weight, (), 'user') for w in words)

    def terms(self):
        return self._terms


class WholeWords(hc.CandidateEngine):
    """The second arm of the rule: on a click a piece may not begin or end inside a dictionary word."""

    def _taught_pieces(self, text, start, end):
        spans = super()._taught_pieces(text, start, end)
        if start != end:
            return spans

        def inside(at):
            if not 0 < at < len(text) or not (hc.is_han(text[at - 1]) and hc.is_han(text[at])):
                return False
            return hc.dictionary_word(self.lexicon, text, at)[0] < at
        return [(a, b) for a, b in spans if not inside(a) and not inside(b)]


ARMS = {'plain': hc.CandidateEngine, 'whole words': WholeWords}


# -- the invented words and the wrong text ------------------------------------------------------------

def characters(lexicon):
    """The Han characters of the dictionary that have a reading, the most common first."""
    found = [ch for ch in map(chr, range(0x4e00, 0xa000)) if ch in lexicon and lexicon.readings_of(ch)]
    return sorted(found, key=lambda ch: (-(lexicon.frequency(ch) or 0.0), ch))


def invent(lexicon, count, seed, not_in=''):
    """[(word, 'common' or 'rarer')], all different."""
    chars, rng, out = characters(lexicon), random.Random(seed), {}
    pools = {'common': chars[:1000], 'rarer': chars[1000:4000]}
    kinds = [(n, pool) for n in (2, 3, 3, 4) for pool in pools]
    while len(out) < count:
        length, pool = kinds[len(out) % len(kinds)]
        word = ''.join(rng.choice(pools[pool]) for _ in range(length))
        if word not in lexicon and word not in out and word not in not_in:
            out[word] = pool
    return list(out.items())


def written_wrong(lexicon, ranker, left, name, right):
    """The characters of the same merged sound that the ranker likes best between `left` and `right`, without
    any that is the name; None when there are none. Grown from the left, the WAYS best at each character."""
    ways = ['']
    for ch in name:
        keys = {hc.word_key(r.syllables) for r in lexicon.readings_of(ch)}
        same = sorted({w for key in keys for w in lexicon.words_of(key) if len(w) == 1})
        ways = [way + w for way in ways for w in same]
        scores = ranker.rank(left, '', ways)
        ways = [w for _, w in sorted(zip(scores, ways), key=lambda x: (-x[0], x[1]))[:WAYS]]
    ways = [w for w in ways if w != name]
    if not ways:
        return None
    scores = ranker.rank(left, right, ways)
    return min(zip(scores, ways), key=lambda x: (-x[0], x[1]))[1]


def placed(lexicon, ranker, names, texts, seed):
    """[(name, pool, the text with the name, its start)] and the same text written wrong: one sentence for one
    name, no sentence twice."""
    rng, out = random.Random(seed), []
    texts = sorted(set(texts))
    rng.shuffle(texts)
    texts = iter(texts)
    for name, pool in names:
        for text in texts:
            words = [(a, b) for a, b in {hc.dictionary_word(lexicon, text, i) for i, ch in enumerate(text)
                                         if hc.is_han(ch)} if 2 <= b - a <= 4]
            if not words:
                continue
            start, end = rng.choice(sorted(words))
            a, b = hc.sentence_window(text, start, end)
            wrong = written_wrong(lexicon, ranker, text[a:start], name, text[end:b])
            if wrong is not None:
                out.append({'name': name, 'pool': pool, 'wrong': wrong, 'start': start, 'sentence': text,
                            'text': text[:start] + wrong + text[end:]})
                break
        else:
            raise ValueError('not enough sentences')
    return out


# -- the questions ------------------------------------------------------------------------------------

def right_places(rows, seed, without=()):
    """RIGHT_PLACES (row, index) on characters where nothing is wrong, none of `without`."""
    places = [(r, i) for r, row in enumerate(rows) for i, ch in enumerate(row['written']) if hc.is_han(ch)
              and not any(run['start'] - 1 <= i <= run['end'] for run in row['runs'])]
    return random.Random(seed).sample([p for p in places if p not in set(without)], RIGHT_PLACES)


def questions(lexicon, rows, draw):
    """{question: [(row, run or None, start, end)]}."""
    seed = DRAWS[draw][2]
    places = right_places(rows, seed, right_places(rows, DRAWS['dev'][2]) if draw != 'dev' else ())
    out = {'right click': [(rows[r], None, i, i) for r, i in places],
           'right word': [(rows[r], None, *hc.dictionary_word(lexicon, rows[r]['written'], i)) for r, i in places]}
    cases = [(row, run) for row in rows for run in row['runs'] if run['kind'] == 'case']
    # half of the real errors for each draw, by the recording: no error is in both
    mine = [(row, run) for row, run in cases if (random.Random(row['group']).random() < 0.5) == (draw == 'dev')]
    out['error click'] = [(row, run, i, i) for row, run in mine for i in range(run['start'], run['end'])]
    out['error word'] = [(row, run, *span) for row, run in mine for span in sorted(
        {hc.dictionary_word(lexicon, row['written'], i) for i in range(run['start'], run['end'])})]
    return out


def taught_of(found):
    return next((s for s in found if s.sound == 'taught' and s.rank == hc.CLOSE_RANK), None)


def ask_needless(engine, plain, asked):
    """The counts of one question for an engine with taught words; `plain` is the same one without."""
    out = collections.Counter()
    for row, run, start, end in asked:
        text, earlier = row['written'], row.get('earlier', '')
        found = engine.suggest(text, start, end, earlier=earlier)
        before = plain.suggest(text, start, end, earlier=earlier)
        row_apart = taught_of(found)
        out['lists'] += 1
        out['nine rows differ'] += [s for s in found if s.rank != hc.CLOSE_RANK] != \
            [s for s in before if s.rank != hc.CLOSE_RANK]
        close = next((s for s in before if s.sound == 'close'), None)
        if row_apart is None:
            continue
        if run is not None and cm.is_hit(text, row['runs'], run, row_apart):
            out['right'] += 1
            continue
        out['needless'] += 1
        out[f'needless of {len(row_apart.text)}'] += 1
        exact = {hc.word_key(r.syllables, False) for r in engine.lexicon.span_readings(row_apart.text)} & {
            hc.word_key(r.syllables, False)
            for r in engine.lexicon.span_readings(text[row_apart.start:row_apart.end])}
        out['needless without the mergers'] += bool(exact)
        if close is not None:
            out['took it from a close word'] += 1
            out['and that was right'] += run is not None and cm.is_hit(text, row['runs'], run, close)
    return out


def timing(engine, plain, asked):
    """Milliseconds of TIMED lists of each question, one process: with taught words and without, by turns."""
    ms = []
    for places in asked.values():
        for row, _, start, end in places[::max(1, len(places) // TIMED)]:
            ms.append([hc.timed_suggest(e, row['written'], start, end, earlier=row.get('earlier', ''))[1]
                       for e in (engine, plain)])
    now, was = zip(*ms)
    return {'median': statistics.median(now), 'median without': statistics.median(was),
            'p95': chr_tool.percentile(sorted(now), 95)}


def ask_names(engine, placed_names):
    """How often the right name is in a visible row: ({'selected' / 'click': {group: [share, of]}}, where)."""
    out = {'selected': collections.defaultdict(list), 'click': collections.defaultdict(list)}
    behind = collections.Counter()
    for one in placed_names:
        text, start, end = one['text'], one['start'], one['start'] + len(one['wrong'])
        right = text[:start] + one['name'] + text[end:]
        for name, spans in (('selected', [(start, end)]), ('click', [(i, i) for i in range(start, end)])):
            for a, b in spans:
                found = engine.suggest(text, a, b)
                hits = [s for s in found if text[:s.start] + s.text + text[s.end:] == right]
                for group in ('all', f'{len(one["name"])} characters', one['pool']):
                    out[name][group].append(bool(hits))
                behind[f'{name}: ' + ('row apart' if hits and hits[0].rank == hc.CLOSE_RANK else
                                      'nine rows' if hits else 'not there')] += 1
    return {n: {g: [statistics.mean(v), len(v)] for g, v in groups.items()} for n, groups in out.items()}, behind


def hidden_words(lexicon, make, rows, draw):
    """For information: a word that the person added by hand and that IS in the dictionary, where a recogniser
    wrote another word for it: how often it is behind the nine rows. (asked, not among the nine)."""
    asked = hidden = 0
    for row, run, start, end in questions(lexicon, rows, draw)['error word']:
        right = run['right']
        if not 2 <= len(right) <= 4 or right not in lexicon or (start, end) != (run['start'], run['end']) \
                or cm.sound_of(lexicon, row['written'][start:end], right) not in cm.HOMOPHONES:
            continue
        found = make([right]).suggest(row['written'], start, end, earlier=row.get('earlier', ''))
        asked += 1
        hidden += not any(cm.is_hit(row['written'], row['runs'], run, s) for s in found)
    return asked, hidden


# -- the whole ----------------------------------------------------------------------------------------

def share(n, of):
    return round(n / of, 5) if of else None


def judged(result):
    """{condition: bool} for one arm, by LIMITS and FOUND."""
    needless, names = result['needless'], result['names']
    out = {'A the nine rows are the same': all(c['nine rows differ'] == 0 for q in needless.values()
                                               for c in q.values())}
    for question, limits in LIMITS.items():
        for taught, most in limits.items():
            count = needless[question][taught]
            out[f'{question}, {taught} words'] = count['needless'] <= most * count['lists']
    out['D1 selected'] = names['selected']['all'][0] >= FOUND['selected']
    out['D2 a click'] = names['click']['all'][0] >= FOUND['click']
    out['D3 every group, a click'] = all(v[0] >= FOUND['group'] for v in names['click'].values())
    out['E the time'] = result['ms']['p95'] < hc.LIST_BUDGET_MS \
        and result['ms']['median'] - result['ms']['median without'] <= 5
    return out


_ENGINES = None         # (a function (arm, how many taught words) -> engine, {question: places}); for the workers


def _one_count(job):
    arm, question, taught = job
    make, asked = _ENGINES
    return job, ask_needless(make(arm, taught), make(arm, 0), asked[question])


def measure(lexicon, ranker, rows, draw, arms=ARMS, jobs=1):
    count, seed, _ = DRAWS[draw]
    texts = [row['written'] for row in rows]
    everything = '\n'.join(texts)
    # the names of both draws and the other words are different ones
    names = {d: invent(lexicon, DRAWS[d][0], DRAWS[d][1], everything) for d in DRAWS}
    known = {w for some in names.values() for w, _ in some}
    others = [w for w, _ in invent(lexicon, max(TAUGHT) + len(known), seed + 100, everything) if w not in known]
    clean = [row['written'] for row in rows if not row['runs'] and row['source'].startswith('cv')
             and '\n' not in row['written']]
    if draw != 'dev':       # no sentence of the first draw
        used = {one['sentence'] for one in placed(lexicon, ranker, names['dev'], clean, DRAWS['dev'][1])}
        clean = [t for t in clean if t not in used]
    put = placed(lexicon, ranker, names[draw], clean, seed)
    asked = questions(lexicon, rows, draw)
    with_names = [w for w, _ in names[draw]] + others[:1000 - len(put)]

    def engine(kind, **sources):
        made = kind(lambda: lexicon, lambda: ranker, **sources)
        made.warm()
        return made

    def own(words):
        return engine(hc.CandidateEngine, own=Words(words, WEIGHT))

    global _ENGINES
    _ENGINES = (lambda arm, taught: engine(arms[arm], taught=Words(others[:taught]) if taught else None)), asked
    work = [(arm, question, taught) for question in asked for taught in TAUGHT for arm in arms]
    if jobs > 1:
        import multiprocessing
        with multiprocessing.get_context('fork').Pool(jobs) as pool:
            counts = dict(pool.imap_unordered(_one_count, work))
    else:
        counts = dict(map(_one_count, work))
    result = {'draw': draw, 'order': ranker.name, 'names': len(put), 'arms': {}}
    for arm, kind in arms.items():
        found, where = ask_names(engine(kind, taught=Words(with_names)), put)
        one = {'needless': {q: {n: counts[arm, q, n] for n in TAUGHT} for q in asked}, 'names': found,
               'where': where, 'ms': timing(engine(kind, taught=Words(others[:1000])), engine(kind), asked)}
        one['passed'] = judged(one)
        result['arms'][arm] = one
    result['names of the personal dictionary'], result['and where'] = ask_names(own(with_names), put)
    result['words of the dictionary, added by hand (asked, not among the nine)'] = hidden_words(
        lexicon, own, rows, draw)
    return result


def shown(result):
    """The result as lines of text."""
    lines = [f'{result["names"]} names, draw {result["draw"]}, order: {result["order"]}']
    for arm, one in result['arms'].items():
        lines.append(f'\n== {arm}')
        for question, by_count in one['needless'].items():
            for taught, c in by_count.items():
                rest = {k: v for k, v in sorted(c.items()) if k not in ('lists', 'needless') and v}
                lines.append(f'{question:12} {taught:5} words: needless {c["needless"]} of {c["lists"]} = '
                             f'{share(c["needless"], c["lists"]):.3%}  {rest}')
        for name, groups in one['names'].items():
            lines.append(f'name, {name}: ' + ', '.join(f'{g} {v:.1%} of {n}' for g, (v, n) in groups.items()))
        lines.append(f'where: {dict(one["where"])}')
        lines.append('ms: ' + ', '.join(f'{k} {v:.1f}' for k, v in one['ms'].items()))
        lines += [f'{"pass" if ok else "FAIL"}  {what}' for what, ok in one['passed'].items()]
    for key in ('names of the personal dictionary', 'and where',
                'words of the dictionary, added by hand (asked, not among the nine)'):
        lines.append(f'\n{key}: {result[key]}')
    return '\n'.join(lines)


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__.split('\n\n')[0])
    parser.add_argument('cases')
    parser.add_argument('--dictionary', required=True)
    order = parser.add_mutually_exclusive_group(required=True)
    order.add_argument('--lm')
    order.add_argument('--frequency', action='store_true')
    parser.add_argument('--draw', required=True, choices=DRAWS)
    parser.add_argument('--part', default='dev', choices=cm.PARTS)
    parser.add_argument('--json')
    parser.add_argument('--jobs', type=int, default=1, help='processes for the counts; the time is taken by one')
    a = parser.parse_args(argv)
    kept_out.check(a)
    lexicon = hc.CompactLexicon(a.dictionary)
    ranker = FrequencyRanker(lexicon) if a.frequency else hc.load_ranker(a.lm)
    rows = [row for row in cm.read_jsonl(a.cases) if row['part'] == a.part]
    result = measure(lexicon, ranker, rows, a.draw, jobs=a.jobs)
    if a.json:
        with open(a.json, 'w', encoding='utf-8') as f:
            json.dump(result, f, ensure_ascii=False, indent=1)
    print(shown(result))


if __name__ == '__main__':
    main()
