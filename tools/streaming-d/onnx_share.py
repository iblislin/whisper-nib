#!/usr/bin/env python3
# Copyright 2026 Iblis Lin <iblis@apache.org>
# SPDX-License-Identifier: Apache-2.0
"""#72 option D: how blockcausal1's step splits between the encoder and the decoder under ONNX Runtime.

The #71 ONNX experiment (tools/streaming-c/onnx on branch cp-71-onnx) measured whole steps; a CTC head
keeps only the part that finishes the new block. This runs ortstream.Piece over a clip set and times
every session call by what it is for:
  front        log-mel and convolutions (every step)
  block_add    blocks finished for good (the CTC path needs these, and nothing else of the encoder)
  block_pad    the look-ahead and 1 s of silence encoded for the decoder only (rule pad1-e)
  decoder      cross-attention keys and values plus the greedy loop
Each call ends with an output copied to the host, so wall-clock time per call is the call's time.

  onnx_share.py --ortstream DIR_OF_ortstream.py --model ONNX_FOLDER --ep webgpu|cuda \
                --clips MANIFEST --audio DIR --out ROWS.jsonl
"""
import argparse
import json
import os
import sys
import time


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument('--ortstream', required=True)
    ap.add_argument('--model', required=True)
    ap.add_argument('--ep', default='webgpu')
    ap.add_argument('--clips', required=True)
    ap.add_argument('--audio', required=True)
    ap.add_argument('--limit', type=int, default=0)
    ap.add_argument('--out', required=True)
    a = ap.parse_args()
    sys.path.insert(0, a.ortstream)
    import ortstream as osr
    acc, where = {}, ['add']

    original_run = osr.Runner.run

    def run(self, name, inputs, device_outputs=(), bound=None):
        t0 = time.perf_counter()
        try:
            return original_run(self, name, inputs, device_outputs, bound)
        finally:
            part = {'front': 'front', 'block': 'block_' + where[0]}.get(name, 'decoder')
            acc[part] = acc.get(part, 0.0) + time.perf_counter() - t0
    osr.Runner.run = run
    original_ahead = osr.Blocks.ahead

    def ahead(self, conv):
        where[0] = 'pad'
        try:
            return original_ahead(self, conv)
        finally:
            where[0] = 'add'
    osr.Blocks.ahead = ahead

    # the runner as bench.py makes it (a plugin EP such as WebGPU is registered first)
    import bench
    r = bench.make_runner(argparse.Namespace(model=a.model, ep=a.ep, gpu_gb=4.0, threads=0, profile='', winml=False,
                                             plugin_ep='', device_index=0, host_cache=False, inplace=False))
    rows = [json.loads(line) for line in open(a.clips, encoding='utf-8') if line.strip()]
    rows = rows[:a.limit] if a.limit else rows
    out = open(a.out, 'w', encoding='utf-8')
    for n, row in enumerate([rows[0]] + rows):          # the first clip once more first, to warm up
        x = osr.read_wav(os.path.join(a.audio, os.path.basename(row['audio'])))
        piece = osr.Piece(r)
        for k, upto, last in osr.schedule(len(x)):
            acc.clear()
            t0 = time.perf_counter()
            piece.step(x[:upto] if not last else x, k, last)
            sec = time.perf_counter() - t0
            if n:
                out.write(json.dumps(dict(clip=os.path.basename(row['audio']), k=k, last=last, sec=round(sec, 4),
                                          parts={p: round(v, 4) for p, v in acc.items()})) + '\n')
    out.close()


if __name__ == '__main__':
    main()
