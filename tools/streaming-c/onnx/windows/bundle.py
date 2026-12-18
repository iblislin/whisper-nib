#!/usr/bin/env python3
# Copyright 2026 Iblis Lin <iblis@apache.org>
# SPDX-License-Identifier: Apache-2.0
"""
#71 ONNX experiment: assemble the self-contained folder for the Windows bench
(run_windows_b.ps1). Copies, never moves:

  OUT/tools/          ortstream, bench, check, whispercpp_server, winml_eps, windows/run_windows_b.ps1
  OUT/models/         bc1-fp16, bc1-fp32, r6-fp16, r6-fp32 (export.py folders), the r6 ggml f16 file
  OUT/clips/          manifest.jsonl + wav/ (16 kHz mono 16-bit)
  OUT/reference/      bc1-torch-cuda.jsonl, r6-torch-cuda.jsonl (check.py rows from the Linux run)
  OUT/SHA256SUMS.txt  every file, so the copy on the other machine can be checked

  bundle.py --models DIR --ggml FILE --clips MANIFEST --audio DIR --reference DIR --out OUT
            [--only bc1-fp32,r6-fp32]   (a smaller bundle, e.g. for a CPU-only test machine)
"""
import argparse
import hashlib
import json
import os
import shutil

HERE = os.path.dirname(os.path.abspath(__file__))
TOOLS = ['ortstream.py', 'bench.py', 'check.py', 'whispercpp_server.py', 'winml_eps.py']
MODELS = ['bc1-fp16', 'bc1-fp32', 'r6-fp16', 'r6-fp32']


def sha256(path):
    h = hashlib.sha256()
    with open(path, 'rb') as f:
        for chunk in iter(lambda: f.read(1 << 20), b''):
            h.update(chunk)
    return h.hexdigest()


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument('--models', required=True)
    ap.add_argument('--ggml', default='')
    ap.add_argument('--clips', required=True)
    ap.add_argument('--audio', required=True)
    ap.add_argument('--reference', required=True)
    ap.add_argument('--out', required=True)
    ap.add_argument('--only', default='', help='comma list of model folders (default: all four)')
    ap.add_argument('--limit', type=int, default=0, help='first N clips only')
    a = ap.parse_args()
    os.makedirs(os.path.join(a.out, 'tools', 'windows'), exist_ok=True)
    for f in TOOLS:
        shutil.copy2(os.path.join(HERE, '..', f), os.path.join(a.out, 'tools', f))
    shutil.copy2(os.path.join(HERE, 'run_windows_b.ps1'), os.path.join(a.out, 'tools', 'windows'))
    for m in (a.only.split(',') if a.only else MODELS):
        src = os.path.join(a.models, m)
        meta = json.load(open(os.path.join(src, 'meta.json'), encoding='utf-8'))
        dst = os.path.join(a.out, 'models', m)
        os.makedirs(dst, exist_ok=True)
        for name in os.listdir(src):
            keep = name.endswith(('.onnx', '.onnx.data', '.json', '.npy'))
            if keep and (not name.endswith(('.onnx', '.onnx.data')) or name.split('.')[0] in meta['files']):
                shutil.copy2(os.path.join(src, name), dst)
        loose = [n for n in os.listdir(src) if not n.endswith(('.onnx', '.onnx.data', '.json', '.npy'))]
        if loose:
            raise SystemExit(f'{src} has loose external tensors ({len(loose)}); run export.py consolidate first')
    if a.ggml:
        shutil.copy2(a.ggml, os.path.join(a.out, 'models'))
    rows = [line for line in open(a.clips, encoding='utf-8') if line.strip()]
    rows = rows[:a.limit] if a.limit else rows
    os.makedirs(os.path.join(a.out, 'clips', 'wav'), exist_ok=True)
    with open(os.path.join(a.out, 'clips', 'manifest.jsonl'), 'w', encoding='utf-8') as f:
        f.writelines(rows)
    for line in rows:
        name = os.path.basename(json.loads(line)['audio'])
        shutil.copy2(os.path.join(a.audio, name), os.path.join(a.out, 'clips', 'wav', name))
    os.makedirs(os.path.join(a.out, 'reference'), exist_ok=True)
    for f in ('bc1-torch-cuda.jsonl', 'r6-torch-cuda.jsonl'):
        shutil.copy2(os.path.join(a.reference, f), os.path.join(a.out, 'reference', f))
    sums = []
    for d, _, files in sorted(os.walk(a.out)):
        for f in sorted(files):
            if f != 'SHA256SUMS.txt':
                p = os.path.join(d, f)
                sums.append(f'{sha256(p)}  {os.path.relpath(p, a.out).replace(os.sep, "/")}')
    with open(os.path.join(a.out, 'SHA256SUMS.txt'), 'w', encoding='utf-8') as f:
        f.write('\n'.join(sums) + '\n')
    total = sum(os.path.getsize(os.path.join(d, f)) for d, _, fs in os.walk(a.out) for f in fs)
    print(f'{a.out}: {len(sums)} files, {total / 2 ** 30:.2f} GiB')


if __name__ == '__main__':
    main()
