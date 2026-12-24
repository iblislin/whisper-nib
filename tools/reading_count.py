#!/usr/bin/env python3
# Copyright 2026 Iblis Lin <iblis@apache.org>
# SPDX-License-Identifier: Apache-2.0
"""Counts over a set of texts that one person read aloud: condition 1 of the list of candidates (#275).

The rule is in docs/superpowers/specs/2026-12-24-candidate-list-design.md. The recordings and the texts
are private: this program prints COUNTS only, never a text, a word, the id of a line, a subject or the
name of a file; an error says its kind and a number. It opens no network connection. Run it on the
computer that has the recordings.

    python tools/reading_count.py BATCH... --output r7.1=RUN.jsonl [--output r8=RUN2.jsonl]
        [--subjects 0-6,7-13] [--dictionary lexicon-1.bin --lm TRIGRAM.ngram] [--json OUT] [--final]

BATCH is the folder of one batch. It has
  recordings/      what the recorder of the eval set wrote (whisperwriter.evalset.store reads it: the last
                   version of each clip counts, a withdrawn one does not);
  subjects.txt     the subjects as ranges of `script_line`, both ends in it: `0-6,7-13`. --subjects says
                   the same for a single batch;
  said.jsonl       when there is one: `id` and `text`, what was really said; it takes the place of the
                   reference of that clip.
RUN.jsonl: `id` and what the recogniser wrote, before the program's own changes: `raw`, else `text`,
  else `hyp` (the runs of bin/whisper-evalset-score fit). It gets the conversion of the recommended
  configuration. Every clip needs exactly one. For several batches: one file each, in the order of the
  batches, with commas between them.
A wrong place, a click and a hit are those of tools/candidate_measure.py: one to four Han characters on
  both sides. A place counts the mean over a double click on each of its wrong characters. No learning,
  no personal dictionary.
Only READ clips count, together and per batch. Free speech is shown apart and never added: its reference
  comes from correcting the recogniser's own text, so an error that was overlooked is missing.
Characters: each Han character, and each run of other letters or digits as one, of what was said.
Intervals: 95 %, 10,000 draws of whole subjects (free speech: of whole clips); none for fewer than two.
The lists: the n-gram of --lm, and the order by word frequency beside it. Without --dictionary only the
  wrong places are counted. The digests of the two files and of the code of the list are in the output:
  the judgement holds for that list and no other.
--final: the set is complete, judge. Only the output named r7.1, with the n-gram, is judged: at least half
  of the wrong places have the right word in the first five. Below 100 wrong places there is no verdict
  (exit 3), the counts are printed all the same. Without --final the shares decide nothing.
"""
import argparse
import collections
import hashlib
import json
import os
import re
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
SRC = os.path.join(os.path.dirname(HERE), 'src')
sys.path.insert(0, SRC)
sys.path.insert(0, HERE)

import candidate_measure as cm  # noqa: E402
from whisperwriter import homophone_candidates as hc, label_rules  # noqa: E402
from whisperwriter.evalset import store  # noqa: E402
from whisperwriter.word_frequency import FrequencyRanker  # noqa: E402

JUDGED = 'r7.1'         # the model that the program recommends; the others are shown beside it
LEAST_PLACES = 100
LIMIT = 0.50
ROWS = 5
# the code that decides what a list shows
CODE = ('homophone_candidates', 'word_cutting', 'lexicon', 'char_ngram', 'word_frequency')
LABEL = re.compile(r'[A-Za-z0-9._-]{1,16}')


class SetError(Exception):
    """A fault of the set. The message holds no text, id or name of it."""


def digest(*paths):
    h = hashlib.sha256()
    for path in paths:
        with open(path, 'rb') as f:
            while block := f.read(1 << 20):
                h.update(block)
    return h.hexdigest()


def read_lines(path, what):
    """[dict] of a JSON-lines file, each with an id of its own."""
    try:
        rows = cm.read_jsonl(path)
    except (OSError, ValueError) as error:
        raise SetError(f'{what} cannot be read ({type(error).__name__})') from None
    ids = [row.get('id') for row in rows if isinstance(row, dict)]
    if len(ids) != len(rows) or None in ids or len(set(ids)) != len(ids):
        raise SetError(f'{what}: a line without an id, or two lines with the same one')
    return rows


def ranges(text):
    """[(first, last)] of `0-6,7-13`."""
    out = []
    for part in re.split(r'[,\s]+', text.strip()):
        m = re.fullmatch(r'(\d+)-(\d+)', part)
        if not m or int(m[1]) > int(m[2]) or out and int(m[1]) <= out[-1][1]:
            raise SetError('the subjects are ranges like 0-6,7-13, going up')
        out.append((int(m[1]), int(m[2])))
    return out


def subjects_of(folder, given):
    if given:
        return ranges(given)
    try:
        with open(os.path.join(folder, 'subjects.txt'), encoding='utf-8') as f:
            return ranges(f.read())
    except OSError:
        raise SetError('a batch has no subjects.txt, and --subjects was not given') from None


def read_batch(folder, number, given=None):
    """(the clips of a batch, how many references `said.jsonl` changed). A clip is a dict: id, batch,
    free, subject, said (the reference)."""
    clips = store.saved_clips(os.path.join(folder, 'recordings'))
    if not clips:
        raise SetError(f'batch {number} has no recordings')
    path, instead = os.path.join(folder, 'said.jsonl'), {}
    if os.path.exists(path):
        instead = {row['id']: row.get('text') for row in read_lines(path, 'said.jsonl')}
        if not all(isinstance(text, str) and text.strip() for text in instead.values()):
            raise SetError('said.jsonl: a line without a text')
        unknown = len(set(instead) - {clip.get('id') for clip in clips})
        if unknown:
            raise SetError(f'said.jsonl: {unknown} lines name no recording')
    parts = subjects_of(folder, given) if any(clip.get('kind') == 'read' for clip in clips) else []
    out, outside, changed = [], 0, 0
    for clip in clips:
        ref = label_rules.label_text(clip, 'ref')
        said = instead.get(clip['id'], ref)
        changed += said != ref
        line, free = clip.get('script_line'), clip.get('kind') != 'read'
        at = [i for i, (a, b) in enumerate(parts) if isinstance(line, int) and a <= line <= b]
        outside += not free and not at
        out.append({'id': clip['id'], 'batch': number, 'free': free, 'said': said,
                    'subject': f'{number} clip {len(out)}' if free else f'{number} part {at}'})
    if outside:
        raise SetError(f'batch {number}: {outside} read recordings are in no subject')
    return out, changed


def written_by(path, clips):
    """What the recogniser wrote for each of the clips, in their order."""
    out = {}
    for row in read_lines(path, 'an output'):
        text = next((row[k] for k in ('raw', 'text', 'hyp') if isinstance(row.get(k), str)), None)
        if text is None:
            raise SetError('an output: a line has none of `raw`, `text` and `hyp`')
        out[row['id']] = text
    missing = sum(clip['id'] not in out for clip in clips)
    if missing:
        raise SetError(f'an output: {missing} of {len(clips)} recordings are missing')
    return [out[clip['id']] for clip in clips]


def rows_of(clips, written, convert=cm.as_the_program_writes):
    lines = [{'id': '', 'read': clip['said'], 'written': text, 'group': clip['subject'],
              'part': 'test', 'cond': ''} for clip, text in zip(clips, written, strict=True)]
    rows = list(cm.rows_of('set', lines, convert))
    for number, (row, clip) in enumerate(zip(rows, clips, strict=True)):
        row.update(number=number, batch=clip['batch'], free=clip['free'])
    return rows


def ratio(tops, bases, groups, draws=10_000, seed=275):
    """[sum of tops / sum of bases, low, high]; low and high are None for fewer than two groups."""
    import numpy as np
    if not sum(bases):
        return None
    names, at = np.unique(np.array(groups), return_inverse=True)
    top = np.bincount(at, np.array(tops, float), len(names))
    base = np.bincount(at, np.array(bases, float), len(names))
    whole = float(top.sum() / base.sum())
    if len(names) < 2:
        return [round(whole, 4), None, None]
    pick = np.random.default_rng(seed).multinomial(
        len(names), np.full(len(names), 1 / len(names)), size=draws)
    under = pick @ base
    low, high = np.percentile((pick @ top)[under > 0] / under[under > 0], [2.5, 97.5])
    return [round(x, 4) for x in (whole, float(low), float(high))]


def counted(rows, hits):
    """The counts of some rows. `hits`: {name of the order: {number of the row: [share of its clicks with
    the right word in the first rows, one per wrong place]}}."""
    kinds = collections.Counter(run['kind'] for row in rows for run in row['runs'])
    groups = [row['group'] for row in rows]
    places = [sum(run['kind'] == 'case' for run in row['runs']) for row in rows]
    rate = ratio(places, [row['units'] for row in rows], groups)
    out = {'recordings': len(rows)}
    if not rows[0]['free']:
        out['subjects'] = len(set(groups))
    out |= {'characters': sum(row['units'] for row in rows), 'wrong places': kinds.pop('case', 0),
            'per 100 characters': rate and [x if x is None else round(100 * x, 2) for x in rate],
            'other differences': dict(sorted(kinds.items()))}
    for name, per_row in hits.items():
        got = [sum(per_row[row['number']]) for row in rows]
        out[name] = {'right word in the first five': round(sum(got), 2),
                     'share': ratio(got, places, groups)}
    return out


def first_five(rows, lexicon, ranker):
    engine = hc.CandidateEngine(lambda: lexicon, lambda: ranker)
    engine.ready()
    return {row['number']: [case['click'][f'top{ROWS}']
                            for case in cm.measure_rows(engine, [row], select=False)]
            for row in rows}


def count(rows, lexicon=None, lm=None):
    hits = {}
    if lexicon is not None:
        if lm:
            hits['n-gram'] = first_five(rows, lexicon, hc.load_ranker(lm))
        hits['frequency'] = first_five(rows, lexicon, FrequencyRanker(lexicon))
    read, free = [r for r in rows if not r['free']], [r for r in rows if r['free']]
    out = {}
    if read:
        out['read'] = counted(read, hits)
        for number in sorted({row['batch'] for row in read}):
            out[f'read, batch {number}'] = counted([r for r in read if r['batch'] == number], hits)
    if free:
        out['free speech, not counted in'] = counted(free, hits)
    return out


def the_list(dictionary, lm):
    """What orders the lists, so that a judgement names it."""
    code = [os.path.join(SRC, 'whisperwriter', name + '.py') for name in CODE]
    return {'judged order': hc.load_ranker(lm).name if lm else None,
            'n-gram sha256': digest(lm) if lm else None,
            'dictionary sha256': digest(dictionary), 'code sha256': digest(*code)}


def verdict(counts):
    read = counts.get('read')
    places = read['wrong places'] if read else 0
    if places < LEAST_PLACES:
        return f'no verdict: {places} wrong places, at least {LEAST_PLACES} are needed'
    return 'reached' if read['n-gram']['share'][0] >= LIMIT else 'not reached'


def run(a):
    outputs = {}
    for pair in a.output:
        name, _, paths = pair.partition('=')
        paths = paths.split(',')
        if not LABEL.fullmatch(name) or name in outputs or len(paths) != len(a.batches) \
                or not all(paths):
            raise SetError('--output is NAME=FILE with one file per batch (commas between them), each '
                           'NAME once and of up to 16 letters and digits')
        outputs[name] = paths
    if a.subjects and len(a.batches) > 1:
        raise SetError('--subjects is for a single batch; several have a subjects.txt each')
    if a.lm and not a.dictionary:
        raise SetError('--lm needs --dictionary')
    if a.final and not (a.lm and JUDGED in outputs):
        raise SetError(f'--final needs --dictionary, --lm and an output named {JUDGED}')
    batches = [read_batch(folder, i, a.subjects) for i, folder in enumerate(a.batches, 1)]
    clips = [clip for some, _ in batches for clip in some]
    lexicon = hc.CompactLexicon(a.dictionary) if a.dictionary else None
    result = {'judged output': JUDGED, 'references changed to what was said': sum(n for _, n in batches)}
    if a.dictionary:
        result['list'] = the_list(a.dictionary, a.lm)
    result['outputs'] = {}
    for name, paths in outputs.items():
        written = [text for path, (some, _) in zip(paths, batches) for text in written_by(path, some)]
        result['outputs'][name] = count(rows_of(clips, written), lexicon, a.lm)
    result['verdict'] = verdict(result['outputs'][JUDGED]) if a.final \
        else 'none asked for: these shares decide nothing'
    text = json.dumps(result, indent=1, ensure_ascii=False)
    print(text)
    if a.json:
        with open(a.json, 'w', encoding='utf-8') as f:
            f.write(text + '\n')
    return 3 if a.final and result['verdict'].startswith('no verdict') else 0


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__.split('\n\n')[0])
    parser.add_argument('batches', nargs='+', metavar='BATCH')
    parser.add_argument('--output', action='append', required=True, metavar='NAME=FILE[,FILE...]')
    parser.add_argument('--subjects', help='ranges of script_line, 0-6,7-13 (else subjects.txt)')
    parser.add_argument('--dictionary', help='the compact dictionary that ships')
    parser.add_argument('--lm', help='the n-gram file that ships')
    parser.add_argument('--json', help='also write the counts here')
    parser.add_argument('--final', action='store_true', help='the set is complete: judge')
    a = parser.parse_args(argv)
    try:
        return run(a)
    except SetError as error:
        print(f'error: {error}', file=sys.stderr)
    except Exception as error:      # its message or a traceback could quote a text
        print(f'error: {type(error).__name__}; nothing more is said, a text could be in it',
              file=sys.stderr)
    return 2


if __name__ == '__main__':
    sys.exit(main())
