#!/usr/bin/env python3
# Copyright 2026 Iblis Lin <iblis@apache.org>
# SPDX-License-Identifier: Apache-2.0
"""How often the right fix is in the correction box's list of candidates (#242).

Replays the user's labels (`<recordings>/corrections.jsonl`, the last strong row per clip, the
records excluded from training left out) in the order they were made. The recognised text (`draft`)
of each edit is lined up with the correction character by character. Every replaced span that is Han
on both sides, at most four characters long, with lengths within one of each other, and that SOUNDS
like its fix (a same-length word of the same merged reading, or a one-syllable run-together of #229)
is a homophone substitution. For each one the list is asked for as a user would:

  word     a double click on the first wrong character: the engine finds the word;
  select   the wrong span exactly as it is, selected with the mouse;
  loose    the wrong span with the correct character on either side selected too.

The engine learns only from the corrections made BEFORE the clip (`--no-learning`: from none), as it
would have on that day. A hit at rank k means a suggestion that turns the draft into the draft with
exactly that fix. Reported: top-1 / 3 / 5 / 9 hit rates, the reachable share (the fix is among
ALL candidates, before the cut to nine), the time per list, and the estimated user actions (clicks
and keys) per correction, `actions`:

  typed    1 to select the wrong characters, KEYS_PER_HAN keys for each character of the fix, 1 to
           take the input method's result;
  list     2 when the fix is in the nine rows (double click, then a digit, Enter or a click); else
           the double click and the typing of the word it selected.

With `--node NODE` also what a double click selects in a CORRECT text (the corrections themselves),
against the word a browser selects there (`selection`): NODE is a Node.js program, whose
Intl.Segmenter is ICU's, the one Chromium uses.

Only numbers are printed or written; no text of a label leaves the recordings folder.

    python tools/candidate_hit_rate.py RECORDINGS --cedict FILE [--lm MODEL.klm] [--no-learning]
        [--model r6] [--node node] [--json OUT]
"""
import argparse
import bisect
import difflib
import itertools
import json
import os
import random
import statistics
import subprocess
import sys

import kept_out

sys.path.insert(0, os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), 'src'))

from whisperwriter import homophone_candidates as hc  # noqa: E402
from whisperwriter import learned_corrections  # noqa: E402

TOPS = (1, 3, 5, 9)
MODES = ('word', 'select', 'loose')
# A Zhuyin syllable is one to three symbols and mostly a tone key: an assumption, not measured.
KEYS_PER_HAN = 3


def clips_of_model(recordings, model):
    """The wav names decode.jsonl says `model` (the end of its folder name) decoded."""
    models = {}
    with open(os.path.join(recordings, 'decode.jsonl'), encoding='utf-8') as f:
        for line in f:
            try:
                row = json.loads(line)
            except json.JSONDecodeError:
                continue
            models[row.get('wav')] = str(row.get('model') or '')
    return {wav for wav, name in models.items() if name.rstrip('/').endswith(model)}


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


def percentile(ordered, share):
    """The smallest of the sorted values that at least `share` percent of them do not exceed."""
    return ordered[-(-share * len(ordered) // 100) - 1]


def typed_actions(characters):
    return 1 + KEYS_PER_HAN * characters + 1


def measure(rows, lexicon, ranker, learning=True, wanted=None):
    """`rows`: strong labels in time order (learned_corrections.read_rows). `wanted`: the wavs to
    measure (None: all); the others are still learned from."""
    learned = learned_corrections.Learned()
    engine = hc.CandidateEngine(lambda: lexicon, lambda: ranker,
                                (lambda: learned) if learning else None)
    engine.ready()
    stats = {'clips': 0, 'clips_with_homophone': 0, 'han_substitutions': 0,
             'homophone_substitutions': 0, 'same_length': 0, 'fused': 0}
    hits = {mode: {k: 0 for k in TOPS} | {'reachable': 0} for mode in MODES}
    times = {mode: [] for mode in MODES}
    typed, listed = [], []
    for row in rows:
        draft, corrected = (row.get('draft') or '').strip(), (row.get('corrected') or '').strip()
        now = learned_corrections.timestamp(row.get('ts'))
        if row['action'] == 'edit' and draft and corrected \
                and (wanted is None or row['wav'] in wanted):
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
                for mode, (a, b) in (
                        ('word', (start, start)), ('select', (start, end)),
                        ('loose', (max(0, start - 1), min(len(draft), end + 1)))):
                    out, ms = hc.timed_suggest(engine, draft, a, b, limit=10_000, now=now)
                    times[mode].append(ms)
                    rank = rank_of(out, draft, target)
                    if rank is not None:
                        hits[mode]['reachable'] += 1
                        for k in TOPS:
                            hits[mode][k] += rank <= k
                    if mode == 'word':
                        typed.append(typed_actions(len(fix)))
                        word = max(len(fix), out[0].end - out[0].start) if out else len(fix)
                        listed.append(2 if rank is not None and rank <= max(TOPS)
                                      else typed_actions(word))
            stats['clips_with_homophone'] += found
        learned.add(row)
    n = stats['homophone_substitutions']
    result = {'counts': stats, 'ranker': engine.source, 'learning': learning}
    if n:
        result['actions'] = {'typed': round(statistics.mean(typed), 2),
                             'list': round(statistics.mean(listed), 2)}
    for mode in MODES:
        result[mode] = {f'top{k}': round(hits[mode][k] / n, 3) if n else None for k in TOPS}
        result[mode]['reachable'] = round(hits[mode]['reachable'] / n, 3) if n else None
        result[mode]['hits'] = {str(k): hits[mode][k] for k in TOPS}
        ts = sorted(times[mode])
        if ts:
            result[mode]['ms_median'] = round(statistics.median(ts), 2)
            result[mode]['ms_p90'] = round(percentile(ts, 90), 2)
            result[mode]['ms_p95'] = round(percentile(ts, 95), 2)
            result[mode]['ms_max'] = round(ts[-1], 2)
    return result


SEGMENTER_JS = """
const words = new Intl.Segmenter('zh-TW', {granularity: 'word'});
const texts = JSON.parse(require('fs').readFileSync(0, 'utf8'));
console.log(JSON.stringify(texts.map(t => [...words.segment(t)].map(w => [...w.segment].length))));
"""


def icu_lengths(texts, node):
    """For each text the lengths, in characters, of the pieces ICU cuts it into."""
    done = subprocess.run([node, '-e', SEGMENTER_JS], input=json.dumps(texts), text=True,
                          capture_output=True, check=True)
    return json.loads(done.stdout)


def selection(engine, texts, lengths, clicks=2500):
    """What a double click selects, against the pieces in `lengths` (icu_lengths), for `clicks` Han
    characters drawn evenly (a fixed seed). The shares are of the clicks."""
    places = [(t, i) for t, text in enumerate(texts) for i, c in enumerate(text) if hc.is_han(c)]
    if len(places) > clicks:
        places = random.Random(5).sample(places, clicks)
    ends = [list(itertools.accumulate(row)) for row in lengths]
    same = one = longer = shorter = 0
    for t, i in places:
        start, end = engine.word_at(texts[t], i)
        at = bisect.bisect_right(ends[t], i)
        theirs = ends[t][at] - lengths[t][at], ends[t][at]
        same += (start, end) == theirs
        one += end - start == 1 < lengths[t][at]
        shorter += end - start < lengths[t][at]
        longer += end - start > lengths[t][at]
    n = len(places)
    return {'clicks': n} | {name: round(count / n, 3) if n else None for name, count in (
        ('same', same), ('one_character_of_more', one), ('shorter', shorter), ('longer', longer))}


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__.split('\n\n')[0])
    parser.add_argument('recordings')
    parser.add_argument('--cedict', required=True)
    parser.add_argument('--lm', help='a KenLM model (tools/build_candidate_lm.py); none: by sound')
    parser.add_argument('--no-learning', action='store_true',
                        help='do not learn from the earlier corrections')
    parser.add_argument('--model', help='only clips decode.jsonl says this model decoded '
                                        '(the model folder name, e.g. whisper-turbo-zhtw-r6)')
    parser.add_argument('--node', help='also compare a double click with ICU, through this Node.js')
    parser.add_argument('--json', help='also write the result here')
    a = parser.parse_args(argv)
    kept_out.check(a)
    rows, lexicon = learned_corrections.read_rows(a.recordings), hc.load_cedict(a.cedict)
    ranker = hc.KenLMRanker(a.lm) if a.lm else hc.PriorRanker()
    result = measure(rows, lexicon, ranker, not a.no_learning,
                     clips_of_model(a.recordings, a.model) if a.model else None)
    if a.node:
        learned = learned_corrections.Learned()
        for row in rows:
            learned.add(row)
        texts = sorted({(row.get('corrected') or '').strip() for row in rows} - {''})
        result['selection'] = selection(
            hc.CandidateEngine(lambda: lexicon, lambda: ranker,
                               None if a.no_learning else lambda: learned),
            texts, icu_lengths(texts, a.node))
    text = json.dumps(result, indent=1)
    print(text)
    if a.json:
        with open(a.json, 'w', encoding='utf-8') as f:
            f.write(text + '\n')


if __name__ == '__main__':
    main()
