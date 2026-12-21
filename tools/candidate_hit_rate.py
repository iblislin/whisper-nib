#!/usr/bin/env python3
# Copyright 2026 Iblis Lin <iblis@apache.org>
# SPDX-License-Identifier: Apache-2.0
"""How often the right fix is among the correction popup's candidates (#242).

Reads the user's labels (`<recordings>/corrections.jsonl`, the last strong row per clip whose action
is "edit"), optionally only the clips that `decode.jsonl` says a given model decoded (#62 measured on
r6), and lines the recognised text (`draft`) up with the correction character by character. Every
replaced span that is Han on both sides, at most four characters long, with lengths within one of
each other, and that SOUNDS like its fix (a same-length word of the same merged reading, or a
one-syllable run-together of #229) is a homophone substitution. For each one the popup is asked as a
user would ask it:

  select   the wrong span exactly as it is;
  click    a click on its first character (the popup then also looks at the two-character
           windows around it).

A hit at rank k means a suggestion whose replacement turns the draft into the draft with exactly
that fix. Reported: top-1 / top-5 / top-9 hit rates, the reachable share (the fix is among ALL
candidates, before the cut to nine), and the time per request.

Only numbers are printed or written; no text of a label leaves the recordings folder.

    python tools/candidate_hit_rate.py RECORDINGS --cedict FILE [--lm MODEL.klm] [--model r6]
        [--json OUT]
"""
import argparse
import difflib
import json
import os
import statistics
import sys

sys.path.insert(0, os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), 'src'))

from whisperwriter import homophone_candidates as hc  # noqa: E402

TOPS = (1, 5, 9)


def labelled_pairs(recordings, model=None):
    """(wav, draft, corrected) for the last strong label per clip, when it is an edit."""
    last = {}
    with open(os.path.join(recordings, 'corrections.jsonl'), encoding='utf-8') as f:
        for line in f:
            try:
                row = json.loads(line)
            except json.JSONDecodeError:
                continue
            if row.get('wav') and row.get('action'):
                last[row['wav']] = row
    models = {}
    if model:
        with open(os.path.join(recordings, 'decode.jsonl'), encoding='utf-8') as f:
            for line in f:
                try:
                    row = json.loads(line)
                except json.JSONDecodeError:
                    continue
                models[row.get('wav')] = str(row.get('model') or '')
    for wav, row in sorted(last.items()):
        if row['action'] != 'edit' or not row.get('draft') or not row.get('corrected'):
            continue
        if model and not models.get(wav, '').rstrip('/').endswith(model):
            continue
        yield wav, row['draft'].strip(), row['corrected'].strip()


def substitutions(draft, corrected):
    """(start, end, fix) of every replaced span of the draft that is Han on both sides, 1 to 4
    characters, lengths within one."""
    ops = difflib.SequenceMatcher(None, draft, corrected, autojunk=False).get_opcodes()
    for tag, i1, i2, j1, j2 in ops:
        if tag != 'replace':
            continue
        old, new = draft[i1:i2], corrected[j1:j2]
        if (all(hc.is_han(c) for c in old + new) and 1 <= len(old) <= 4 and 1 <= len(new) <= 4
                and abs(len(old) - len(new)) <= 1):
            yield i1, i2, new


def sound_relation(lexicon, old, new):
    """'same' (same length, same merged reading), 'fused' (one syllable run together, #229) or
    None (the fix does not sound like the error)."""
    old_r, new_r = lexicon.span_readings(old), lexicon.span_readings(new)
    if len(old) == len(new):
        keys = {hc.word_key(r.syllables) for r in old_r}
        return 'same' if any(hc.word_key(r.syllables) in keys for r in new_r) else None
    short, long_ = (old_r, new_r) if len(old) < len(new) else (new_r, old_r)
    if len(min(old, new, key=len)) != 1 or len(max(old, new, key=len)) != 2:
        return None
    keys = {hc.word_key(r.syllables) for r in short}
    for r in long_:
        if hc.fusable(*r.syllables) and (hc.fuse(*r.syllables),) in keys:
            return 'fused'
    return None


def rank_of(suggestions, draft, target):
    for s in suggestions:
        if draft[:s.start] + s.text + draft[s.end:] == target:
            return s.rank
    return None


def measure(engine, pairs):
    lexicon, _ranker = engine.ready()
    stats = {'clips': 0, 'clips_with_homophone': 0, 'han_substitutions': 0,
             'homophone_substitutions': 0, 'same_length': 0, 'fused': 0}
    hits = {mode: {k: 0 for k in TOPS} | {'reachable': 0} for mode in ('select', 'click')}
    times = {'select': [], 'click': []}
    for _wav, draft, corrected in pairs:
        stats['clips'] += 1
        found = False
        for start, end, fix in substitutions(draft, corrected):
            stats['han_substitutions'] += 1
            relation = sound_relation(lexicon, draft[start:end], fix)
            if relation is None:
                continue
            found = True
            stats['homophone_substitutions'] += 1
            stats['same_length' if relation == 'same' else 'fused'] += 1
            target = draft[:start] + fix + draft[end:]
            for mode, (a, b) in (('select', (start, end)), ('click', (start, start))):
                out, ms = hc.timed_suggest(engine, draft, a, b, limit=10_000)
                times[mode].append(ms)
                rank = rank_of(out, draft, target)
                if rank is not None:
                    hits[mode]['reachable'] += 1
                    for k in TOPS:
                        if rank <= k:
                            hits[mode][k] += 1
        stats['clips_with_homophone'] += found
    n = stats['homophone_substitutions']
    result = {'counts': stats, 'ranker': engine.source}
    for mode in hits:
        result[mode] = {f'top{k}': round(hits[mode][k] / n, 3) if n else None for k in TOPS}
        result[mode]['reachable'] = round(hits[mode]['reachable'] / n, 3) if n else None
        result[mode]['hits'] = {str(k): hits[mode][k] for k in TOPS}
        ts = sorted(times[mode])
        if ts:
            result[mode]['ms_median'] = round(statistics.median(ts), 2)
            result[mode]['ms_p90'] = round(ts[int(0.9 * (len(ts) - 1))], 2)
            result[mode]['ms_max'] = round(ts[-1], 2)
    return result


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__.split('\n\n')[0])
    parser.add_argument('recordings')
    parser.add_argument('--cedict', required=True)
    parser.add_argument('--lm', help='a KenLM model (tools/build_candidate_lm.py); none: by sound')
    parser.add_argument('--model', help='only clips decode.jsonl says this model decoded '
                                        '(the model folder name, e.g. whisper-turbo-zhtw-r6)')
    parser.add_argument('--json', help='also write the result here')
    a = parser.parse_args(argv)
    lexicon = hc.load_cedict(a.cedict)
    ranker = (lambda: hc.KenLMRanker(a.lm)) if a.lm else hc.PriorRanker
    engine = hc.CandidateEngine(lambda: lexicon, ranker)
    result = measure(engine, list(labelled_pairs(a.recordings, a.model)))
    text = json.dumps(result, indent=1)
    print(text)
    if a.json:
        with open(a.json, 'w', encoding='utf-8') as f:
            f.write(text + '\n')


if __name__ == '__main__':
    main()
