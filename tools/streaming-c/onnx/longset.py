#!/usr/bin/env python3
# Copyright 2026 Iblis Lin <iblis@apache.org>
# SPDX-License-Identifier: Apache-2.0
"""
#71 ONNX experiment: long inputs WITH reference texts, made from a short-clip set, so the text the
live preview commits while the user is still speaking can be scored (a 3-4 s Common Voice clip has
at most one live step).

  longset.py --clips MANIFEST --audio DIR --out DIR [--min 24] [--max 29] [--gap 0.3]

Consecutive clips in manifest order are joined with --gap seconds of silence until the input
reaches --min seconds (never more than --max; a run of clips that would pass --max first is
dropped); the reference is the clips' texts joined. Writes
OUT/manifest.jsonl and OUT/wav/long_NN.wav (16 kHz mono 16-bit).
"""
import argparse
import json
import os
import sys
import wave

import numpy as np

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import ortstream as osr  # noqa: E402


def write_wav(path, x):
    with wave.open(path, 'wb') as w:
        w.setnchannels(1)
        w.setsampwidth(2)
        w.setframerate(osr.SAMPLE_RATE)
        w.writeframes((np.clip(x, -1, 1) * 32767).astype(np.int16).tobytes())


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument('--clips', required=True)
    ap.add_argument('--audio', required=True)
    ap.add_argument('--out', required=True)
    ap.add_argument('--min', type=float, default=24.0)
    ap.add_argument('--max', type=float, default=29.0)
    ap.add_argument('--gap', type=float, default=0.3)
    a = ap.parse_args()
    rows = [json.loads(x) for x in open(a.clips, encoding='utf-8') if x.strip()]
    os.makedirs(os.path.join(a.out, 'wav'), exist_ok=True)
    gap = np.zeros(int(a.gap * osr.SAMPLE_RATE), np.float32)
    out, parts, texts, sources = [], [], [], []

    def flush():
        x = np.concatenate(parts)
        name = f'wav/long_{len(out):02d}.wav'
        write_wav(os.path.join(a.out, name), x)
        out.append({'audio': name, 'text': ''.join(texts), 'duration': round(len(x) / osr.SAMPLE_RATE, 3),
                    'sources': list(sources)})

    for r in rows:
        x = osr.read_wav(os.path.join(a.audio, os.path.basename(r['audio'])))
        cur = sum(len(p) for p in parts) / osr.SAMPLE_RATE
        if parts and cur + a.gap + len(x) / osr.SAMPLE_RATE > a.max:
            parts, texts, sources = [], [], []      # cannot reach --min without passing --max: dropped
        if parts:
            parts.append(gap)
        parts.append(x)
        texts.append(r['text'])
        sources.append(r['audio'])
        if sum(len(p) for p in parts) / osr.SAMPLE_RATE >= a.min:
            flush()
            parts, texts, sources = [], [], []
    with open(os.path.join(a.out, 'manifest.jsonl'), 'w', encoding='utf-8') as f:
        for r in out:
            f.write(json.dumps(r, ensure_ascii=False) + '\n')
    print(f'{len(out)} inputs, {sum(r["duration"] for r in out):.1f} s, from {sum(len(r["sources"]) for r in out)} '
          f'of {len(rows)} clips')


if __name__ == '__main__':
    main()
