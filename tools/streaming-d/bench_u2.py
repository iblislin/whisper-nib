#!/usr/bin/env python3
# Copyright 2026 Iblis Lin <iblis@apache.org>
# SPDX-License-Identifier: Apache-2.0
"""#72 option D, two-pass: time an export_u2.py folder on one execution provider (u2stream.Piece over the
app's step schedule). Runs where tools/streaming-c/onnx/bench.py runs (Linux, Windows B): numpy,
onnxruntime (+ onnxruntime-ep-webgpu for --ep webgpu) and tokenizers.

  bench_u2.py --model DIR --clips MANIFEST --audio DIR --ep webgpu|cuda|cpu [--short-last]
              [--trim S] [--limit N] [--inplace] [--ctc-only] [--max-gpu-mib M] [--out ROWS.jsonl]

Reported (summary JSON on stdout, numbers only):
  steps_live     the live steps (block + CTC head): the step that has the 2 s budget
  steps_last     the last step (rest of the encoder + the decoder once): the wait from Stop to the final text
  parts_live / parts_last   the same by session (front = log-mel and convolutions, block, head, cross, decoder)
  gpu_peak_mib   on NVIDIA: the peak of this process's GPU memory, sampled every 0.5 s (nvidia-smi)
--trim S cuts every clip to its first S seconds (clips shorter than S are left out), for the wait by
take length. --ctc-only loads only u2stream.CTC_FILES (no cross, no decoder session is made) and
the last step is the CTC head's text (the preview without a decoder). --max-gpu-mib stops the run when this process holds more GPU memory than that (to leave
room for whatever else uses the card). A warm-up piece on silence runs first, as the app does.
Rows (texts, with the reference for score_ctc.py) are written 0600.
"""
import argparse
import functools
import json
import os
import sys
import threading
import time

import numpy as np

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
sys.path.insert(0, os.path.join(HERE, '..', 'streaming-c', 'onnx'))
import ortstream as osr  # noqa: E402
import u2stream  # noqa: E402


class GpuSampler(threading.Thread):
    """Peak GPU memory of this process, from nvidia-smi every 0.5 s; None where it cannot be read."""

    def __init__(self, limit_mib=0):
        super().__init__(daemon=True)
        self.peak, self.limit, self.stop_ = None, limit_mib, threading.Event()

    def run(self):
        import bench
        while not self.stop_.wait(0.5):
            try:
                used = bench.gpu_mib()
            except Exception:       # noqa: BLE001 -- e.g. "[N/A]" on WDDM: not readable here
                return
            if used is None:
                continue
            self.peak = max(self.peak or 0, used)
            if self.limit and used > self.limit:
                print(f'GPU memory {used} MiB over --max-gpu-mib {self.limit}: stopping', file=sys.stderr, flush=True)
                os._exit(4)


def stats(xs):
    import bench
    return bench.stats(xs)


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument('--model', required=True)
    ap.add_argument('--clips', required=True)
    ap.add_argument('--audio', required=True)
    ap.add_argument('--ep', default='webgpu')
    ap.add_argument('--limit', type=int, default=0)
    ap.add_argument('--trim', type=float, default=0.0)
    ap.add_argument('--short-last', action='store_true')
    ap.add_argument('--inplace', action='store_true', help='the in-place encoder cache (lost the device on D3D12)')
    ap.add_argument('--host-cache', action='store_true')
    ap.add_argument('--fresh-zeros', action='store_true',
                    help="make every piece's empty caches anew (ortstream.Blocks' way) instead of sharing them")
    ap.add_argument('--ctc-only', action='store_true',
                    help='only the block encoder and the CTC head: no decoder session; the last step is CTC too')
    ap.add_argument('--max-gpu-mib', type=int, default=0)
    ap.add_argument('--out', default='')
    a = ap.parse_args()
    summary_out, sys.stdout = sys.stdout, sys.stderr       # as bench.py: onnxruntime prints its notices
    sampler = GpuSampler(a.max_gpu_mib)
    sampler.start()
    import bench
    # bench.make_runner builds an ortstream.Runner
    osr.Runner = functools.partial(u2stream.Runner, names=u2stream.CTC_FILES) if a.ctc_only else u2stream.Runner
    t = time.perf_counter()
    r = bench.make_runner(argparse.Namespace(model=a.model, ep=a.ep, gpu_gb=3.0, threads=0, profile='', winml=False,
                                             plugin_ep='', device_index=0, host_cache=a.host_cache, inplace=a.inplace))
    load_s = time.perf_counter() - t
    silence = np.zeros(int(osr.need(2) * osr.SAMPLE_RATE), np.float32)
    warm = u2stream.Piece(r, a.short_last, not a.fresh_zeros, a.ctc_only)
    warm.step(silence[:int(osr.need(1) * osr.SAMPLE_RATE)], 1, False)
    warm.step(silence, 2, True)
    del warm
    out = os.fdopen(os.open(a.out, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600), 'w', encoding='utf-8') if a.out else None
    rows = [json.loads(line) for line in open(a.clips, encoding='utf-8') if line.strip()]
    rows = rows[:a.limit] if a.limit else rows
    live, last, parts_live, parts_last, tokens, sound = [], [], {}, {}, [], 0.0
    for row in rows:
        x = osr.read_wav(os.path.join(a.audio, os.path.basename(row['audio'])))
        if a.trim:
            if len(x) < a.trim * osr.SAMPLE_RATE:
                continue
            x = x[:int(a.trim * osr.SAMPLE_RATE)]
        sound += len(x) / osr.SAMPLE_RATE
        piece = u2stream.Piece(r, a.short_last, not a.fresh_zeros, a.ctc_only)
        for k, upto, is_last in osr.schedule(len(x)):
            r.acc = {}
            t = time.perf_counter()
            final, prov = piece.step(x[:upto] if not is_last else x, k, is_last)
            sec = time.perf_counter() - t
            (last if is_last else live).append(sec)
            for name, v in r.acc.items():
                (parts_last if is_last else parts_live).setdefault(name, []).append(v)
            if is_last and not a.ctc_only:
                tokens.append(piece.tokens)
            if out:
                out.write(json.dumps(dict(clip=os.path.basename(row['audio']), k=k, last=is_last,
                                          t_audio=round(upto / osr.SAMPLE_RATE, 3), final=final, prov=prov, sec=round(sec, 4),
                                          parts={n: round(v, 4) for n, v in r.acc.items()}, ref=row.get('text', ''),
                                          spans=[[0.0, len(x) / osr.SAMPLE_RATE, row.get('text', '')]] if k == 1 else None,
                                          **({'tokens': piece.tokens} if is_last else {})), ensure_ascii=False) + '\n')
                out.flush()
    time.sleep(1.0)                 # one more sample after the last step
    sampler.stop_.set()
    summary = {'model': os.path.basename(os.path.normpath(a.model)), 'ep': a.ep, 'providers': r.active,
               'short_last': a.short_last, 'ctc_only': a.ctc_only, 'trim': a.trim, 'inplace': a.inplace, 'fresh_zeros': a.fresh_zeros, 'clips': len(last),
               'sound_s': round(sound, 1), 'load_s': round(load_s, 2), 'gpu_peak_mib': sampler.peak,
               'peak_rss_mib': bench.peak_rss_mib(), 'steps_live': stats(live), 'steps_last': stats(last),
               'parts_live': {n: stats(v) for n, v in sorted(parts_live.items())},
               'parts_last': {n: stats(v) for n, v in sorted(parts_last.items())}, 'tokens_last': stats(tokens)}
    fell = bench.fallback(a.ep, r.active)
    if fell:
        summary['ep_fallback'] = fell
    print(json.dumps(summary), file=summary_out)
    if fell:
        sys.exit(3)


if __name__ == '__main__':
    main()
