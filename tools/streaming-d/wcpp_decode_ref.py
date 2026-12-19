# Copyright 2026 Iblis Lin <iblis@apache.org>
# SPDX-License-Identifier: Apache-2.0
"""PyTorch reference for whisper.cpp's streaming decoder path (whisper-stream.h with params.decode, #170 M3).

Plays the same takes as the C test program `whisper-stream-decode` (the PCM wcpp_stream_ref.py wav2f32
writes, in the same 30 ms chunks, through the same schedule) and writes the same JSON lines, computed by
the app's own engine: whisper_stream_engine.Model / Piece (the trained encoder, greedy decoding from the
committed tokens, local agreement, rule pad1-e) exactly as PreviewWorker._steps calls Piece.step; a cut is
Piece.step(x[:cut], k, last=True), the end of the take the same over all of the last piece's sound
(u2stream's last step). A piece without sound is not decoded (the C stream has no frames for it).

  make     --base HF --encoder encoder.pt --takes takes.tsv --out ref.jsonl [--device cuda] [--dtype fp16] [--resume]
  compare  ref.jsonl got.jsonl                    step-by-step comparison, one JSON summary
  rows     --refs refs.json in.jsonl out.jsonl    eval_ctc.py-style rows for score_ctc.py (#176 scorer)

takes.tsv: one take per line, name<TAB>path.f32. A JSON line per decode: take, kind (block, cut,
finish), piece, k, committed (the take's committed text), provisional, ctok / ptok (the piece's
committed / provisional tokens), sec (the step's wall time).
"""
import argparse
import json
import os
import sys
import time

import numpy as np

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
sys.path.insert(0, os.path.join(HERE, '..', '..', 'src'))
from wcpp_stream_ref import schedule  # noqa: E402
from whisperwriter.whisper_stream import RULE_DEFAULTS  # noqa: E402


def read_takes(path):
    out = []
    with open(path, encoding='utf-8') as f:
        lines = f.read().splitlines()
    for line in lines:
        if '\t' in line:
            name, pcm = line.split('\t', 1)
            out.append((name, pcm))
    return out


class Reference:
    """The engine side of wcpp_stream_ref.schedule(): Piece.step per step, a JSON line per decode.
    new_piece() returns a whisper_stream_engine.Piece, text(tokens) is Model.text."""

    def __init__(self, new_piece, text, out, sync=lambda: None):
        self.make_piece, self.text, self.out, self.sync = new_piece, text, out, sync
        self.take, self.piece, self.done, self.p = '', -1, '', None

    def start(self, take):
        self.take, self.piece, self.done = take, -1, ''

    def new_piece(self):
        self.piece += 1
        self.p = self.make_piece()

    def write(self, kind, k, committed, provisional, ctok, ptok, sec):
        self.out.write(json.dumps(dict(take=self.take, kind=kind, piece=self.piece, k=k, committed=committed,
                                       provisional=provisional, ctok=list(ctok), ptok=list(ptok),
                                       sec=round(sec, 4)), ensure_ascii=False) + '\n')

    def step(self, x, k):
        t0 = time.perf_counter()
        final, provisional = self.p.step(x, k, False, lambda: False)
        self.sync()
        self.write('block', k, self.done + final, provisional, self.p.committed, self.p.previous,
                   time.perf_counter() - t0)

    def last(self, x, k, end_of_take):
        t0 = time.perf_counter()
        if len(x):
            final, _ = self.p.step(x, k, True, lambda: False)
        else:
            final = self.text(self.p.committed)
        self.sync()
        self.done += final
        self.write('finish' if end_of_take else 'cut', k, self.done, '', self.p.committed, [],
                   time.perf_counter() - t0)


def make(a):
    import torch
    from whisperwriter import whisper_stream_engine as wse
    dtype = {'fp16': torch.float16, 'fp32': torch.float32}[a.dtype]
    if a.device == 'cpu':
        torch.set_num_threads(a.threads)
    model = wse.Model(a.base, device=a.device, dtype=dtype)
    model.load_encoder(a.encoder)
    rule = dict(RULE_DEFAULTS)
    sync = torch.cuda.synchronize if a.device == 'cuda' else (lambda: None)
    takes = read_takes(a.takes)[:a.limit or None]
    done = set()
    if a.resume and os.path.exists(a.out):
        # keep the takes that were finished; a take cut short is run again
        kept = [r for r in load(a.out).values() if r[-1]['kind'] == 'finish']
        done = {r[0]['take'] for r in kept}
        with open(a.out, 'w', encoding='utf-8') as out:
            for steps in kept:
                for r in steps:
                    out.write(json.dumps(r, ensure_ascii=False) + '\n')
    with open(a.out, 'a' if done else 'w', encoding='utf-8') as out:
        ref = Reference(lambda: wse.Piece(model, rule), model.text, out, sync)
        for name, path in takes:
            if name in done:
                continue
            ref.start(name)
            schedule(np.fromfile(path, np.float32), ref, a.chunk, rule['cut_after'], finish=True)
            out.flush()
    print(json.dumps({'out': a.out, 'takes': len(takes), 'resumed_after': len(done)}))


def load(path):
    takes = {}
    with open(path, encoding='utf-8') as f:
        lines = f.read().splitlines()
    for line in lines:
        if line.strip():
            r = json.loads(line)
            takes.setdefault(r['take'], []).append(r)
    return takes


def compare(a):
    """Every step of every take of `got` against `ref`: same schedule (kind, piece, k), same tokens, same
    texts; the final text of each take."""
    ref, got = load(a.ref), load(a.got)
    common = [t for t in ref if t in got]
    n = dict(takes=len(common), steps=0, same_schedule=0, same_step=0, same_committed=0, same_final=0)
    first_diff, diff_takes, final_diffs = [], [], []
    for t in common:
        r, g = ref[t], got[t]
        sched = [(x['kind'], x['piece'], x['k']) for x in r] == [(x['kind'], x['piece'], x['k']) for x in g]
        n['same_schedule'] += sched
        bad = None
        for i, (x, y) in enumerate(zip(r, g)):
            n['steps'] += 1
            same_c = x['ctok'] == y['ctok'] and x['committed'] == y['committed']
            same = same_c and x['ptok'] == y['ptok'] and x['provisional'] == y['provisional']
            n['same_committed'] += same_c
            n['same_step'] += same
            if not same and bad is None:
                bad = i
        n['steps'] += abs(len(r) - len(g))
        if r[-1]['committed'] == g[-1]['committed']:
            n['same_final'] += 1
        else:
            final_diffs.append(dict(take=t, ref=r[-1]['committed'], got=g[-1]['committed']))
        if bad is not None or not sched:
            diff_takes.append(t)
            if bad is not None:
                x, y = r[bad], g[bad]
                first_diff.append(dict(take=t, step=bad, kind=x['kind'], piece=x['piece'], k=x['k'],
                                       ref=[x['committed'], x['provisional']], got=[y['committed'], y['provisional']]))
    print(json.dumps(dict(n, takes_with_a_difference=len(diff_takes), first_differences=first_diff[:a.show],
                          final_differences=final_diffs[:a.show]), ensure_ascii=False))


def rows(a):
    """eval_ctc.py's row format, which score_ctc.py reads: one row per decode, the last one last=True."""
    with open(a.refs, encoding='utf-8') as f:
        refs = json.load(f)
    with open(a.out, 'w', encoding='utf-8') as out:
        for take, steps in load(a.inp).items():
            for i, r in enumerate(steps):
                last = r['kind'] != 'block'
                sec = r.get('sec', (r.get('block_ms', 0) + r.get('ahead_ms', 0) + r.get('decode_ms', 0)) / 1000)
                parts = {p: r[p + '_ms'] / 1000 for p in ('block', 'ahead', 'decode') if p + '_ms' in r}
                out.write(json.dumps(dict(clip=take, k=i + 1, last=i == len(steps) - 1, final=r['committed'],
                                          prov=r['provisional'], ref=refs[take], spans=[[0.0, 0.0, refs[take]]],
                                          t_audio=0.0, sec=sec, parts=parts, piece_last=last),
                                     ensure_ascii=False) + '\n')


def main():
    p = argparse.ArgumentParser()
    sub = p.add_subparsers(dest='cmd', required=True)
    m = sub.add_parser('make')
    m.add_argument('--base', required=True)
    m.add_argument('--encoder', required=True)
    m.add_argument('--takes', required=True)
    m.add_argument('--out', required=True)
    m.add_argument('--device', default='cuda')
    m.add_argument('--dtype', default='fp16', choices=('fp16', 'fp32'))
    m.add_argument('--threads', type=int, default=16)
    m.add_argument('--chunk', type=int, default=480)
    m.add_argument('--limit', type=int, default=0)
    m.add_argument('--resume', action='store_true', help='keep the finished takes of --out and run the rest')
    c = sub.add_parser('compare')
    c.add_argument('ref')
    c.add_argument('got')
    c.add_argument('--show', type=int, default=20)
    r = sub.add_parser('rows')
    r.add_argument('--refs', required=True)
    r.add_argument('inp')
    r.add_argument('out')
    a = p.parse_args()
    {'make': make, 'compare': compare, 'rows': rows}[a.cmd](a)


if __name__ == '__main__':
    main()
