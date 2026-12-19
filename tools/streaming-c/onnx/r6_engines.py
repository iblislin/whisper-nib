#!/usr/bin/env python3
# Copyright 2026 Iblis Lin <iblis@apache.org>
# SPDX-License-Identifier: Apache-2.0
"""
#71 ONNX experiment, r6 control: the same clips through the app's engines, greedy, so the text
can be compared with the ONNX run (bench.py / check.py rows) clip by clip.

  r6_engines.py ct2 --model CT2_DIR --clips MANIFEST --audio DIR --out OUT.jsonl [--device cuda|cpu]
  r6_engines.py whispercpp --cli whisper-cli --model GGML --clips MANIFEST --audio DIR --out OUT.jsonl
  r6_engines.py cer --clips MANIFEST RUN.jsonl [RUN.jsonl ...]      (numbers only)

Decoding everywhere: language zh, transcribe, no timestamps, greedy (beam 1, best of 1), no
temperature fallback, no prompt, at most 224 new tokens.

ct2: CTranslate2 (faster-whisper's engine) directly, with faster-whisper's feature extractor; the
first token time is taken in generate's per-token callback (from the start of the clip's
features). whispercpp: one whisper-cli process for all clips; whisper.cpp prints only its
cumulative timings, so the real-time factor is (total - load) / sound and the first token time is
an estimate: one encode run plus one decode run (its per-run means).
"""
import argparse
import json
import os
import re
import subprocess
import sys
import tempfile
import time
import unicodedata

import numpy as np

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
import ortstream as osr  # noqa: E402
from bench import clips, gpu_mib, peak_rss_mib, stats  # noqa: E402


def writer(path):
    return os.fdopen(os.open(path, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600), 'w', encoding='utf-8')


def run_ct2(a):
    import ctranslate2
    from faster_whisper.feature_extractor import FeatureExtractor
    from tokenizers import Tokenizer
    t = time.perf_counter()
    model = ctranslate2.models.Whisper(a.model, device=a.device, compute_type='float16' if a.device == 'cuda' else 'int8')
    load_s = time.perf_counter() - t
    tok = Tokenizer.from_file(os.path.join(a.model, 'tokenizer.json'))
    ids = [tok.token_to_id(x) for x in ('<|startoftranscript|>', '<|zh|>', '<|transcribe|>', '<|notimestamps|>')]
    fe = FeatureExtractor(feature_size=model.n_mels)
    eot = tok.token_to_id('<|endoftext|>')

    def features(x):
        feats = fe(x)[:, :3000]
        feats = np.pad(feats, ((0, 0), (0, max(0, 3000 - feats.shape[1]))))[None].astype(np.float32)
        return ctranslate2.StorageView.from_array(feats)

    def gen(enc, n):
        return model.generate(enc, [ids], beam_size=1, num_hypotheses=1, max_length=n + len(ids),
                              suppress_blank=True, suppress_tokens=[-1], return_scores=False)

    def once(x, first=None):
        """(text, seconds). Whisper.generate has no per-token callback in CTranslate2 4.8, so the
        first token is timed in a separate pass: features, encode, and a generate of one token."""
        if first is not None:
            t0 = time.perf_counter()
            gen(model.encode(features(x), to_cpu=False), 1)
            first.append(time.perf_counter() - t0)
        t0 = time.perf_counter()
        r = gen(model.encode(features(x), to_cpu=False), 224)
        toks = [i for i in r[0].sequences_ids[0] if i < eot]
        return tok.decode(toks, skip_special_tokens=True), time.perf_counter() - t0

    once(np.zeros(16000, np.float32))           # warm-up
    out, sound, compute, first = writer(a.out), 0.0, 0.0, []
    for name, path in clips(a.clips, a.audio, a.limit):
        x = osr.read_wav(path)
        text, sec = once(x, first)
        sound += len(x) / 16000
        compute += sec
        out.write(json.dumps({'clip': name, 'text': text, 'sec': sec, 'dur': len(x) / 16000}, ensure_ascii=False) + '\n')
    out.close()
    return {'engine': f'ctranslate2 {ctranslate2.__version__}', 'device': a.device, 'load_s': round(load_s, 2),
            'sound_s': round(sound, 1), 'rtf': round(compute / sound, 4), 'first_token': stats(first),
            'peak_rss_mib': peak_rss_mib(), 'gpu_mib': gpu_mib()}


def run_whispercpp(a):
    rows = list(clips(a.clips, a.audio, a.limit))
    tmp = tempfile.mkdtemp(prefix='r6wcpp-')
    cmd = [a.cli, '-m', a.model, '-l', 'zh', '-bs', '1', '-bo', '1', '-nf', '-nt', '-mc', '0', '-t', str(a.threads),
           '-otxt']
    for i, (_, path) in enumerate(rows):
        cmd += ['-f', path, '-of', os.path.join(tmp, f'{i}')]
    peak = [0]
    t = time.perf_counter()
    p = subprocess.Popen(cmd, stdout=subprocess.DEVNULL, stderr=subprocess.PIPE, text=True, errors='replace')
    import threading

    def watch():
        while p.poll() is None:
            m = gpu_of(p.pid)
            peak[0] = max(peak[0], m or 0)
            time.sleep(0.5)
    w = threading.Thread(target=watch)
    w.start()
    err = p.communicate()[1]
    w.join()
    wall = time.perf_counter() - t
    assert p.returncode == 0, err[-800:]
    timing = {k: float(v) for k, v in re.findall(r'whisper_print_timings:\s+(\w+) time =\s+([\d.]+) ms', err)}
    runs = {k: (float(ms), int(n)) for k, ms, n in
            re.findall(r'whisper_print_timings:\s+(\w+) time =\s+([\d.]+) ms /\s+(\d+) runs', err)}
    out, sound = writer(a.out), 0.0
    for i, (name, path) in enumerate(rows):
        with open(os.path.join(tmp, f'{i}.txt'), encoding='utf-8', errors='replace') as f:
            text = f.read().strip()
        dur = len(osr.read_wav(path)) / 16000
        sound += dur
        out.write(json.dumps({'clip': name, 'text': text, 'dur': dur}, ensure_ascii=False) + '\n')
        os.remove(os.path.join(tmp, f'{i}.txt'))
    out.close()
    os.rmdir(tmp)
    enc = runs['encode'][0] / max(1, runs['encode'][1])
    dec = runs['decode'][0] / max(1, runs['decode'][1])
    return {'engine': 'whisper.cpp', 'cli': os.path.basename(a.cli), 'model': os.path.basename(a.model),
            'sound_s': round(sound, 1), 'load_s': round(timing.get('load', 0) / 1000, 2), 'wall_s': round(wall, 1),
            'rtf': round((timing['total'] - timing.get('load', 0)) / 1000 / sound, 4),
            'first_token_estimate_s': round((enc + dec) / 1000, 4), 'gpu_mib_peak': peak[0]}


def gpu_of(pid):
    try:
        out = subprocess.run(['nvidia-smi', '--query-compute-apps=pid,used_memory', '--format=csv,noheader,nounits'],
                             capture_output=True, text=True, timeout=10).stdout
    except (OSError, subprocess.SubprocessError):
        return None
    mine = [int(line.split(',')[1]) for line in out.splitlines() if line.split(',')[0].strip() == str(pid)]
    return mine[0] if mine else None


def norm(s):
    return [c for c in s.lower() if unicodedata.category(c)[0] in 'LN']


def edits(a, b):
    p = list(range(len(b) + 1))
    for i, u in enumerate(a, 1):
        q = [i]
        for j, v in enumerate(b, 1):
            q.append(min(p[j] + 1, q[-1] + 1, p[j - 1] + (u != v)))
        p = q
    return p[-1]


def cer(a):
    """CER (%) of each run against the manifest's text, characters only (letters and digits; no
    script conversion, so a Simplified character counts as an error)."""
    ref = {r['audio']: r['text'] for r in (json.loads(x) for x in open(a.clips, encoding='utf-8') if x.strip())}
    for path in a.runs:
        rows = [json.loads(x) for x in open(path, encoding='utf-8')]
        if 'k' in rows[0]:
            rows = [dict(r, text=r['final']) for r in rows if r['last']]
        e = n = 0
        for r in rows:
            gold = norm(ref[r['clip']])
            e += edits(gold, norm(r['text']))
            n += len(gold)
        print(f'{os.path.basename(path)}: clips {len(rows)}, CER {100 * e / max(1, n):.2f}%')
        if a.mer:     # #176: the same rows through the shared MER module; the CER line above is unchanged
            sys.path.insert(0, os.path.join(HERE, '..', '..', '..', 'src'))
            from whisperwriter.evalset import mixed_errors
            rep = mixed_errors.report([(ref[r['clip']], r['text']) for r in rows], lambda t: ''.join(norm(t)))
            for line in mixed_errors.describe(rep):
                print('  ' + line)


def main():
    ap = argparse.ArgumentParser()
    sub = ap.add_subparsers(dest='cmd', required=True)
    for name in ('ct2', 'whispercpp'):
        s = sub.add_parser(name)
        s.add_argument('--model', required=True)
        s.add_argument('--clips', required=True)
        s.add_argument('--audio', required=True)
        s.add_argument('--out', required=True)
        s.add_argument('--limit', type=int, default=0)
        s.add_argument('--device', default='cuda')
        s.add_argument('--cli', default='whisper-cli')
        s.add_argument('--threads', type=int, default=4)
    c = sub.add_parser('cer')
    c.add_argument('--clips', required=True)
    c.add_argument('--mer', action='store_true', help='also print the mixed error rate and the per-script CER (#176)')
    c.add_argument('runs', nargs='+')
    a = ap.parse_args()
    if a.cmd == 'cer':
        return cer(a)
    print(json.dumps(run_ct2(a) if a.cmd == 'ct2' else run_whispercpp(a)))


if __name__ == '__main__':
    main()
