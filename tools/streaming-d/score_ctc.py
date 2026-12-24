#!/usr/bin/env python3
# Copyright 2026 Iblis Lin <iblis@apache.org>
# SPDX-License-Identifier: Apache-2.0
"""#72 option D: score eval_ctc.py runs. Prints a JSON object per run, numbers only.

  score_ctc.py RUN.jsonl [RUN.jsonl ...]

All texts are compared on letters and digits only (ctc_common.score_key).
  final_cer        the text after the last step against the reference
  shown_cer        live steps: the shown text (committed + provisional) against the best-matching start
                   of the reference, errors / shown characters
  committed_cer    the same for the committed text alone
  flicker          live steps: shown characters that are not in the clip's own final text (best-matching
                   start of it), / shown characters
  retracted        steps whose committed text is not an extension of the step before
  first_text       seconds of sound from the start of speech to the first step that shows anything
                   (speech start: first 10 ms frame within 35 dB of the clip's loudest and above -55 dBFS)
  char_delay       per reference character: sound time of the first step whose shown text covers it,
                   less the time it was spoken (spread evenly over its joined clip's speech); the same for
                   the committed text. Without computing time, and with the step's measured time added.
  step             seconds per step, live and last, and the measured parts
  versus_base      with --base RUN: the final-text CER of this run minus the base run's on the clips both
                   have, with the paired bootstrap 95 % interval (clips resampled 10,000 times, seed 0, as
                   tools/streaming-c/onnx/score.py), and how many clips differ in their error count
"""
import json
import os
import sys
from collections import defaultdict

import numpy as np

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import ctc_common as cc  # noqa: E402

# the shared MER / per-script / term metrics (#176), pure stdlib
sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), '..', '..', 'src'))
from whisperwriter.evalset import mixed_errors  # noqa: E402


def q(values, p):
    return round(float(np.percentile(values, p)), 3) if len(values) else None


def stats(values):
    return dict(n=len(values), median=q(values, 50), p90=q(values, 90), max=round(max(values), 3) if values else None)


def speech_span(x, sr=16000):
    win = sr // 100
    n = len(x) // win
    if not n:
        return 0.0, len(x) / sr
    e = 10 * np.log10(np.mean(x[:n * win].reshape(n, win) ** 2, axis=1) + 1e-12)
    on = np.nonzero((e > e.max() - 35) & (e > -55))[0]
    return (on[0] / 100, (on[-1] + 1) / 100) if len(on) else (0.0, len(x) / sr)


def score(rows, audio_of=None):
    clips = defaultdict(list)
    for r in rows:
        clips[r['clip']].append(r)
    fin_bad = fin_len = 0
    sh_bad = sh_len = co_bad = co_len = fl_bad = 0
    retracted, first, d_show, d_show_c, d_comm, d_comm_c = 0, [], [], [], [], []
    live_s, last_s, parts = [], [], defaultdict(list)
    for clip, steps in clips.items():
        steps.sort(key=lambda r: r['k'])
        ref = cc.score_key(steps[0]['ref'])
        final = cc.score_key(steps[-1]['final'] + steps[-1]['prov'])
        fin_bad += min(cc.edit_distance(ref, final), len(ref))
        fin_len += len(ref)
        spans = steps[0]['spans']
        # where each reference character was spoken: spread over its joined clip's speech
        when = []
        for start, end, text in spans:
            key = cc.score_key(text)
            lo, hi = start, end
            if audio_of is not None:
                x = audio_of(clip)
                a, b = speech_span(x[int(start * 16000):int(end * 16000)])
                lo, hi = start + a, start + b
            when += [lo + (hi - lo) * (i + 0.5) / max(1, len(key)) for i in range(len(key))]
        shown_at, comm_at = [None] * len(ref), [None] * len(ref)
        prev = ''
        for r in steps:
            shown, comm = cc.score_key(r['final'] + r['prov']), cc.score_key(r['final'])
            if not comm.startswith(prev):
                retracted += 1
            prev = comm
            (last_s if r['last'] else live_s).append(r['sec'])
            for n_, v in r['parts'].items():
                parts[n_ + ('_last' if r['last'] else '')].append(v)
            if not r['last']:
                d, _ = cc.prefix_distance(shown, ref)
                sh_bad, sh_len = sh_bad + d, sh_len + len(shown)
                d, _ = cc.prefix_distance(comm, ref)
                co_bad, co_len = co_bad + d, co_len + len(comm)
                fl_bad += cc.prefix_distance(shown, final)[0]
            for text, at in ((shown, shown_at), (comm, comm_at)):
                if not text:
                    continue
                _, j = cc.prefix_distance(text, ref)
                for i in range(min(j, len(ref))):
                    if at[i] is None:
                        at[i] = (r['t_audio'], r['sec'])
        if audio_of is not None:
            on, _ = speech_span(audio_of(clip))
            got = next((r for r in steps if cc.score_key(r['final'] + r['prov'])), None)
            if got:
                first.append(got['t_audio'] - on)
        for i, t in enumerate(when[:len(ref)]):
            if shown_at[i]:
                d_show.append(shown_at[i][0] - t)
                d_show_c.append(shown_at[i][0] + shown_at[i][1] - t)
            if comm_at[i]:
                d_comm.append(comm_at[i][0] - t)
                d_comm_c.append(comm_at[i][0] + comm_at[i][1] - t)
    def pct(b, n):
        return round(100 * b / n, 2) if n else None
    return dict(clips=len(clips), final_cer=pct(fin_bad, fin_len), shown_cer=pct(sh_bad, sh_len),
                committed_cer=pct(co_bad, co_len), flicker=pct(fl_bad, sh_len), shown_chars=sh_len, retracted=retracted,
                first_text=stats(first), char_delay_shown=stats(d_show), char_delay_shown_with_compute=stats(d_show_c),
                char_delay_committed=stats(d_comm), char_delay_committed_with_compute=stats(d_comm_c),
                step_live=stats(live_s), step_last=stats(last_s), parts={k: stats(v) for k, v in sorted(parts.items())})


def final_errors(rows):
    """{clip: (errors, reference length)} of the final text (the last step's final + provisional)."""
    last = {}
    for r in rows:
        if r['clip'] not in last or r['k'] > last[r['clip']]['k']:
            last[r['clip']] = r
    out = {}
    for clip, r in last.items():
        ref = cc.score_key(r['ref'])
        out[clip] = (min(cc.edit_distance(ref, cc.score_key(r['final'] + r['prov'])), len(ref)), len(ref))
    return out


def final_texts(rows):
    """{clip: (reference text, final text)}: the last step's final + provisional text, as final_errors takes it."""
    last = {}
    for r in rows:
        if r['clip'] not in last or r['k'] > last[r['clip']]['k']:
            last[r['clip']] = r
    return {clip: (r['ref'], r['final'] + r['prov']) for clip, r in last.items()}


def mer_block(rows, base_rows, terms, convert=None, boot=10000):
    """#176 numbers of a run (--mer): the mixed error rate (Chinese characters and English words as
    units), MER and CER per script, the term numbers, and with a base run the paired MER difference.
    The CER side aligns the strings ctc_common.score_key returns (with --s2twp applied, as the rest of
    this script does); it is not capped at the reference length like final_cer."""
    cer_key = cc.score_key
    texts = final_texts(rows)
    clips = sorted(texts)
    rep = mixed_errors.report([texts[c] for c in clips], cer_key, terms, convert)

    def side(s):
        return {k: (round(100 * v, 2) if k in ('rate', 'share') and v is not None else v)
                for k, v in s.items() if k in ('ref', 'errors', 'rate', 'share')}
    out = dict(mer=dict(rate=round(100 * rep['mer']['rate'], 2), units=rep['mer']['ref'],
                        zh=side(rep['mer']['zh']), en=side(rep['mer']['en'])),
               cer_by_script=dict(zh=side(rep['cer']['zh']), en=side(rep['cer']['en'])))
    lo, hi = mixed_errors.rate_interval(rep['per_clip_mer'], boot)
    out['mer'].update(lo=round(lo, 2), hi=round(hi, 2))
    if rep['terms'] is not None:
        t = rep['terms']
        out['terms'] = dict(present=len(t['terms']), recall=t['all']['recall'], precision=t['all']['precision'],
                            unit_share=t['unit_share'], error_share=t['error_share'])
    if base_rows is not None:
        base_texts = final_texts(base_rows)
        common = sorted(set(texts) & set(base_texts))
        a = mixed_errors.report([texts[c] for c in common], cer_key, (), convert)
        b = mixed_errors.report([base_texts[c] for c in common], cer_key, (), convert)
        out['versus_base_mer'] = {k: round(v, 2) if isinstance(v, float) else v for k, v in
                                  mixed_errors.paired_bootstrap(a['per_clip_mer'], b['per_clip_mer'], boot).items()}
    return out


def paired_interval(run, base, boot=10000, seed=0):
    """run, base: {clip: (errors, length)}. CER difference run - base in percentage points over the common
    clips, the 2.5 and 97.5 percentiles of that difference over clip resamples, and the clips whose error
    count differs."""
    clips = sorted(set(run) & set(base))
    e = np.array([run[c][0] for c in clips], float)
    eb = np.array([base[c][0] for c in clips], float)
    n = np.array([base[c][1] for c in clips], float)
    idx = np.random.default_rng(seed).integers(0, len(clips), (boot, len(clips)))
    diff = (e[idx].sum(1) - eb[idx].sum(1)) / np.maximum(n[idx].sum(1), 1) * 100
    lo, hi = np.percentile(diff, [2.5, 97.5])
    return dict(clips=len(clips), cer=round(100 * e.sum() / n.sum(), 2), base_cer=round(100 * eb.sum() / n.sum(), 2),
                diff=round(100 * (e.sum() - eb.sum()) / n.sum(), 2), lo=round(float(lo), 2), hi=round(float(hi), 2),
                differing=int((e != eb).sum()))


def main():
    import argparse
    ap = argparse.ArgumentParser()
    ap.add_argument('runs', nargs='+')
    ap.add_argument('--clips', default='', help='the manifest of the run, to find speech in the audio')
    ap.add_argument('--audio', default='')
    ap.add_argument('--long', type=int, default=0)
    ap.add_argument('--s2twp', action='store_true',
                    help='convert every text, reference included, with OpenCC s2twp first (as #71 round 1 dev did): '
                         "Whisper's decoder sometimes writes Simplified characters, the CTC head cannot. Spaces "
                         'between two Chinese characters go before the conversion (since 2026-12-24)')
    ap.add_argument('--base', default='', help='a run to compare the final-text CER with (paired bootstrap)')
    ap.add_argument('--mer', action='store_true',
                    help='add "mer", "cer_by_script", "terms" and (with --base) "versus_base_mer" objects (mixed '
                         'error rate, per-script CER and MER, term numbers, paired MER difference) to each line '
                         '(#176); everything else is unchanged')
    ap.add_argument('--terms', action='append', default=[], metavar='FILE', help='with --mer: a term list (repeatable)')
    ap.add_argument('--config', action='append', default=[], metavar='YAML',
                    help='with --mer: a config file whose model_options.common.hotwords are terms (repeatable)')
    a = ap.parse_args()
    conv = None
    if a.s2twp:
        from opencc import OpenCC
        conv = OpenCC('s2twp').convert
        plain = cc.score_key
        cc.score_key = lambda text: plain(conv(mixed_errors.join_han(text)))
    audio_of = None
    if a.clips:
        import eval_ctc
        items = {it['id']: it['x'] for it in eval_ctc.clip_set(a.clips, a.audio, 0, a.long)}
        audio_of = items.__getitem__
    terms = mixed_errors.load_terms(a.config, a.terms) if a.mer else []
    for path in a.runs:
        rows = [json.loads(line) for line in open(path, encoding='utf-8') if line.strip()]
        extra = {}
        base = None
        if a.base:
            base = [json.loads(line) for line in open(a.base, encoding='utf-8') if line.strip()]
            extra['versus_base'] = dict(base=os.path.basename(a.base), **paired_interval(final_errors(rows), final_errors(base)))
        if a.mer:
            extra.update(mer_block(rows, base, terms, conv))
        print(json.dumps(dict(run=os.path.basename(path), **score(rows, audio_of), **extra)))


if __name__ == '__main__':
    main()
