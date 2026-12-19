#!/usr/bin/env python3
# Copyright 2026 Iblis Lin <iblis@apache.org>
# SPDX-License-Identifier: Apache-2.0
"""
#176: MER, per-script and term numbers of saved eval-set runs, with paired bootstrap intervals.

  mer_report.py --recordings-dir REC --base BASE_RUN.jsonl RUN.jsonl [RUN.jsonl ...]
                [--subset all|blind|assisted|free|read] [--terms FILE] [--config YAML]
                [--per-term] [--boot 10000]

RUN files are the ones `bin/whisper-evalset-score` writes (``{id, hyp, raw}`` per line, under
``<recordings>/evalset/runs/``). References, the filler treatment (both sides, as the primary CER of
the eval-set scorer) and the subsets are the scorer's own, so a CER line printed here matches that
scorer's table. Numbers only: no reference, no hypothesis, and a term is named only when it comes
from a --terms / --config file you pass and --per-term is given.

For the Common Voice and long-input runs of tools/streaming-c and tools/streaming-d use their own
`score.py --mer` / `score_ctc.py --mer`.
"""
import argparse
import os
import sys

REPO = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(REPO, 'src'))

from whisperwriter import label_rules  # noqa: E402
from whisperwriter.evalset import metrics, mixed_errors, score, store  # noqa: E402


def subset_ids(records, subset):
    """Ids of the clips of one row of the scorer's table (free, read, all, blind, assisted)."""
    out = []
    for rec in records:
        if subset == 'all':
            keep = True
        elif subset in score.KINDS:
            keep = rec.get('kind') == subset
        else:
            keep = (subset == 'assisted') == bool(store.is_assisted(rec))
        if keep:
            out.append(rec['id'])
    return out


def pairs_of(records, hyps, ids):
    """[(reference, hypothesis)] with fillers removed from both sides, for the clips of ``ids`` the run has."""
    by_id = {r['id']: r for r in records}
    out = []
    for cid in ids:
        if cid in hyps:
            ref = label_rules.label_text(by_id[cid], 'ref') or ''
            out.append((metrics.strip_fillers(ref), metrics.strip_fillers(hyps[cid])))
    return out


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument('runs', nargs='+')
    ap.add_argument('--recordings-dir', required=True)
    ap.add_argument('--base', required=True)
    ap.add_argument('--subset', default='all', choices=list(score.ROWS))
    ap.add_argument('--terms', action='append', default=[], metavar='FILE')
    ap.add_argument('--config', action='append', default=[], metavar='YAML')
    ap.add_argument('--per-term', action='store_true', help='print recall and precision of each term present')
    ap.add_argument('--terms-from-refs', action='store_true',
                    help='also take every English word (2+ letters or digits) of the references as a term; '
                         'cannot be combined with --per-term, which would print words of the references')
    ap.add_argument('--boot', type=int, default=10000)
    a = ap.parse_args(argv)
    if a.terms_from_refs and a.per_term:
        ap.error('--terms-from-refs with --per-term would print words of the references')

    records = score.load_records(os.path.abspath(a.recordings_dir))
    ids = subset_ids(records, a.subset)
    terms = mixed_errors.load_terms(a.config, a.terms)
    if a.terms_from_refs:
        by_id = {r['id']: r for r in records}
        derived = mixed_errors.terms_from_references(
            metrics.strip_fillers(label_rules.label_text(by_id[i], 'ref') or '') for i in ids)
        known = {t.casefold() for t in terms}
        terms += [t for t in derived if t.casefold() not in known]
    base_hyps, _ = score.read_run(a.base)
    base_ids = [i for i in ids if i in base_hyps]
    base = mixed_errors.report(pairs_of(records, base_hyps, base_ids), metrics.normalise, terms)
    for path in [a.base] + a.runs:
        hyps, _ = score.read_run(path)
        common = [i for i in base_ids if i in hyps]
        rep = mixed_errors.report(pairs_of(records, hyps, common), metrics.normalise, terms)
        print(f'{os.path.basename(path)} [{a.subset}]: clips {rep["clips"]} of {len(ids)}, '
              f'CER {mixed_errors.pct(rep["cer"]["rate"])} ({rep["cer"]["errors"]}/{rep["cer"]["ref"]})')
        if len(common) == len(base_ids):
            lines = mixed_errors.describe(rep, base, a.boot)
        else:
            print('  clip sets differ from the base; paired difference skipped')
            lines = mixed_errors.describe(rep, None, a.boot)
        for line in lines:
            print('  ' + line)
        if a.per_term and rep['terms']:
            for term, c in sorted(rep['terms']['terms'].items(), key=lambda kv: -kv[1]['ref']):
                print(f"    {term}: ref {c['ref']}, hyp {c['hyp']}, hit {c['hit']}, "
                      f"recall {mixed_errors.pct(c['recall'], 0)}, precision {mixed_errors.pct(c['precision'], 0)}")


if __name__ == '__main__':
    main()
