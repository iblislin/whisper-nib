#!/usr/bin/env python3
# Copyright 2026 Iblis Lin <iblis@apache.org>
# SPDX-License-Identifier: Apache-2.0
"""
#71 ONNX experiment: run one engine over a clip set and write every step's text and time, then
compare two such runs.

  check.py run --engine torch|ort --kind blockcausal|full --clips MANIFEST --audio DIR --out OUT.jsonl
               [--model ONNX_FOLDER] [--base HF_FOLDER --encoder encoder.pt] [--ep cpu|cuda|webgpu]
               [--device cpu|cuda] [--limit N]
  check.py compare A.jsonl B.jsonl

blockcausal: each clip goes through the app's step schedule (ortstream.schedule); the torch engine
is src/whisperwriter/whisper_stream_engine.py itself. full (r6): one greedy pass over the 30 s
window; torch is the same greedy loop over transformers' modules.

Rows hold transcripts: the output file is 0600 and compare prints counts only.
"""
import argparse
import json
import os
import sys
import time

import numpy as np

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
import ortstream as osr  # noqa: E402


def gpu_mib():
    """This process's GPU memory as nvidia-smi reports it (None without nvidia-smi)."""
    import subprocess
    try:
        out = subprocess.run(['nvidia-smi', '--query-compute-apps=pid,used_memory', '--format=csv,noheader,nounits'],
                             capture_output=True, text=True, timeout=10).stdout
    except (OSError, subprocess.SubprocessError):
        return None
    mine = [int(line.split(',')[1]) for line in out.splitlines() if line.split(',')[0].strip() == str(os.getpid())]
    return mine[0] if mine else 0


def clips(manifest, audio, limit):
    rows = [json.loads(line) for line in open(manifest, encoding='utf-8') if line.strip()]
    rows = rows[:limit] if limit else rows
    return [(r['audio'], os.path.join(audio, os.path.basename(r['audio']))) for r in rows]


class TorchEngine:
    def __init__(self, kind, base, encoder, device, sdpa=''):
        import torch
        sys.path.insert(0, os.path.join(HERE, '..', '..', '..', 'src'))
        from whisperwriter import whisper_stream_engine as wse
        self.torch, self.wse, self.kind, self.device = torch, wse, kind, device
        if sdpa:
            # the noise floor: the same model with another attention kernel (e.g. math for flash)
            from torch.nn.attention import SDPBackend, sdpa_kernel
            sdpa_kernel(getattr(SDPBackend, sdpa.upper())).__enter__()
        dtype = torch.float16 if device == 'cuda' else torch.float32
        if device == 'cuda':
            free, total = torch.cuda.mem_get_info()
            torch.cuda.set_per_process_memory_fraction(min(1.0, 3.5 * 2 ** 30 / total))
        self.m = wse.Model(base, device=device, dtype=dtype)
        if encoder:
            self.m.load_encoder(encoder)

    def sync(self):
        if self.device == 'cuda':
            self.torch.cuda.synchronize()

    def steps(self, x):
        piece = self.wse.Piece(self.m, osr.RULE)
        for k, upto, last in osr.schedule(len(x)):
            t = time.perf_counter()
            final, prov = piece.step(x[:upto] if not last else x, k, last, lambda: False)
            self.sync()
            yield k, last, final, prov, time.perf_counter() - t

    def full(self, x):
        torch, m = self.torch, self.m
        t = time.perf_counter()
        feats = m.fe(x, sampling_rate=16000, return_tensors='pt').input_features.to(m.device, m.dtype)
        with torch.inference_mode():
            memory = m.encoder(input_features=feats).last_hidden_state
            toks, _ = m.greedy(memory, [], 224, True, lambda: False)
        self.sync()
        return m.text(toks), time.perf_counter() - t


class OrtEngine:
    def __init__(self, folder, ep, threads):
        self.r = osr.Runner(folder, ep, threads=threads, provider_options=osr.cuda_options() if ep == 'cuda' else None)

    def steps(self, x):
        piece = osr.Piece(self.r)
        for k, upto, last in osr.schedule(len(x)):
            t = time.perf_counter()
            final, prov = piece.step(x[:upto] if not last else x, k, last)
            yield k, last, final, prov, time.perf_counter() - t

    def full(self, x):
        t = time.perf_counter()
        text = osr.transcribe_full(self.r, x)
        return text, time.perf_counter() - t


def run(a):
    if a.engine == 'torch':
        eng = TorchEngine(a.kind, a.base, a.encoder, a.device, a.sdpa)
    else:
        eng = OrtEngine(a.model, a.ep, a.threads)
        print('providers', eng.r.active, flush=True)
    fd = os.open(a.out, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    with os.fdopen(fd, 'w', encoding='utf-8') as f:
        for i, (name, path) in enumerate(clips(a.clips, a.audio, a.limit)):
            x = osr.read_wav(path)
            if a.kind == 'blockcausal':
                for k, last, final, prov, sec in eng.steps(x):
                    f.write(json.dumps({'clip': name, 'k': k, 'last': last, 'final': final, 'prov': prov,
                                        'sec': sec}, ensure_ascii=False) + '\n')
            else:
                text, sec = eng.full(x)
                f.write(json.dumps({'clip': name, 'text': text, 'sec': sec, 'dur': len(x) / 16000},
                                   ensure_ascii=False) + '\n')
            if i % 25 == 0:
                print(f'{i} clips; GPU MiB of this process: {gpu_mib()}', flush=True)


def compare(pa, pb):
    A = [json.loads(line) for line in open(pa, encoding='utf-8')]
    B = [json.loads(line) for line in open(pb, encoding='utf-8')]
    assert A and B, 'an empty run'
    key = (lambda r: (r['clip'], r.get('k'))) if 'k' in A[0] else (lambda r: (r['clip'],))
    ia, ib = {key(r): r for r in A}, {key(r): r for r in B}
    common = sorted(set(ia) & set(ib))
    print(f'rows {len(A)} / {len(B)}, common {len(common)}')
    if 'k' in A[0]:
        same_final = sum(ia[c]['final'] == ib[c]['final'] for c in common)
        same_prov = sum(ia[c]['final'] + ia[c]['prov'] == ib[c]['final'] + ib[c]['prov'] for c in common)
        lasts = [c for c in common if ia[c]['last']]
        same_last = sum(ia[c]['final'] == ib[c]['final'] for c in lasts)
        clips_ok = len({c[0] for c in common}) - len({c[0] for c in common if ia[c]['final'] != ib[c]['final']})
        # control: identical empty texts would also "agree"
        print(f'steps with non-empty committed text: {sum(bool(ia[c]["final"]) for c in common)} / '
              f'{sum(bool(ib[c]["final"]) for c in common)}')
        print(f'steps with identical committed text: {same_final}/{len(common)}')
        print(f'steps with identical shown text (committed + provisional): {same_prov}/{len(common)}')
        print(f'last steps identical: {same_last}/{len(lasts)}; clips with every step identical: '
              f'{clips_ok}/{len({c[0] for c in common})}')
        first_bad = [c for c in common if ia[c]['final'] != ib[c]['final']][:5]
        print('first differing (clip, step):', first_bad)
    else:
        same = sum(ia[c]['text'] == ib[c]['text'] for c in common)
        print(f'non-empty texts: {sum(bool(ia[c]["text"]) for c in common)} / {sum(bool(ib[c]["text"]) for c in common)}')
        print(f'clips with identical text: {same}/{len(common)}')
        print('differing:', [c[0] for c in common if ia[c]['text'] != ib[c]['text']][:8])


def main():
    ap = argparse.ArgumentParser()
    sub = ap.add_subparsers(dest='cmd', required=True)
    r = sub.add_parser('run')
    r.add_argument('--engine', choices=('torch', 'ort'), required=True)
    r.add_argument('--kind', choices=('blockcausal', 'full'), required=True)
    r.add_argument('--clips', required=True)
    r.add_argument('--audio', required=True)
    r.add_argument('--out', required=True)
    r.add_argument('--model', default='')
    r.add_argument('--base', default='')
    r.add_argument('--encoder', default='')
    r.add_argument('--ep', default='cpu')
    r.add_argument('--device', default='cuda')
    r.add_argument('--threads', type=int, default=0)
    r.add_argument('--sdpa', default='', help='torch only: force an attention kernel (math, efficient_attention, ...)')
    r.add_argument('--limit', type=int, default=0)
    c = sub.add_parser('compare')
    c.add_argument('a')
    c.add_argument('b')
    a = ap.parse_args()
    run(a) if a.cmd == 'run' else compare(a.a, a.b)


if __name__ == '__main__':
    main()
