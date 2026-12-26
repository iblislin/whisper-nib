#!/usr/bin/env python3
# Copyright 2026 Iblis Lin <iblis@apache.org>
# SPDX-License-Identifier: Apache-2.0
"""Compare the starting model and the new one on the same clips (whisper-personal-training, #68).

    compare_models.py evalset-manifest --recordings DIR [--evalset-dir DIR ...] --out FILE
    compare_models.py cv-test-manifest --tsv test.tsv --tar T.tar [...] --audio-dir DIR --out FILE
    compare_models.py noisy-manifest --manifest FILE --noise WAV --snr DB --release SRC --audio-dir DIR --out FILE
    compare_models.py decode --model CT2_DIR --manifest FILE --out HYPS [--device cuda] [--hotwords TEXT]
    compare_models.py score --manifest FILE --hyps-a HYPS --hyps-b HYPS --src REPO/src [--fillers]

* `evalset-manifest` writes the user's held-out evaluation set (recordings/evalset/evalset.jsonl,
  latest version of each clip, withdrawn ones left out, plus any --evalset-dir) as a manifest:
  one {"id", "audio" (absolute path), "text"} per line, mode 600. It holds the user's text: keep
  it on the training machine and shred it afterwards.
* `cv-test-manifest` takes the public check set: a sample of `--n` clips (random.Random(0) over the
  sorted names) of the Common Voice 17.0 zh-TW TEST split (CC0; its speakers and sentences are
  kept out of the public training data), written from the split's tar file(s) by bare file name
  only, never by a path inside the tar.
* `noisy-manifest` copies a manifest with background noise mixed into every clip at one SNR (dB),
  with the release's own mixer (`tools/gpu-train/noise_mix.py`, `--release` is the cloned source),
  so the same `decode` and `score` lines then measure the noisy-speech result of both models. The
  clips and the noise file may have any sample rate (the release's `whisperwriter.audio_clip` reads
  them as 16 kHz mono, as the app does); the noise offset is the same for every clip, so both models hear the same mix. Needs numpy and soundfile (the training
  environment has them). The noisy clips hold the user's voice: private, mode 600, shredded
  afterwards.
* `decode` transcribes every clip of a manifest with faster-whisper as the model cards measured:
  beam 5, language zh, no VAD (`--hotwords` adds the user's hotwords, as the app does). It writes
  {"id", "hyp"} per line, mode 600.
* `score` computes the CER of both hypothesis files against the manifest's text with the app's
  own metric (whisperwriter.evalset.metrics from the release's source, `--src`: NFKC, lower case,
  punctuation and spaces removed; `--fillers` also removes filler words, as the app scores its
  evaluation set), applies OpenCC s2twp to both sides when the `opencc` package is there (the
  model cards do), and a paired bootstrap of the difference (2,000 resamples by clip, seed 0).
  It prints numbers only, never a transcript. A difference counts only when its 95 % interval
  leaves out 0: "B better", "B WORSE", or "no proven difference".
"""
import argparse
import importlib
import json
import os
import random
import sys

RESAMPLES = 2000
SEED = 0
OFFSET = 0.0            # where in the noise file every clip's noise starts (fraction of its length)
# the program's package in the release's source, and its name in releases before 0.5.0 (#377)
PACKAGES = ('whispernib', 'whisperwriter')


def release_module(src, name):
    """The module `name` (without the package) of the release whose src/ folder is `src`."""
    package = next((p for p in PACKAGES if os.path.isfile(os.path.join(src, p, '__init__.py'))), None)
    if package is None:
        raise SystemExit(f"{src} is not the src/ folder of a release's source")
    sys.path.insert(0, os.path.abspath(src))
    return importlib.import_module(f'{package}.{name}')


def _write_private(path, rows):
    fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    with os.fdopen(fd, 'w', encoding='utf-8') as f:
        for row in rows:
            f.write(json.dumps(row, ensure_ascii=False) + '\n')


def _read_jsonl(path):
    with open(path, encoding='utf-8') as f:
        return [json.loads(line) for line in f if line.strip()]


# -- evalset-manifest ---------------------------------------------------------------------------

def evalset_rows(folder):
    """[(id, absolute wav path, reference)] of the active clips of an evalset/ folder."""
    latest, order = {}, []
    path = os.path.join(folder, 'evalset.jsonl')
    with open(path, encoding='utf-8', errors='replace') as f:
        for line in f:
            try:
                obj = json.loads(line)
            except ValueError:
                continue
            cid = obj.get('id') if isinstance(obj, dict) else None
            if isinstance(cid, str) and cid:
                if cid not in latest:
                    order.append(cid)
                latest[cid] = obj
    out = []
    for cid in order:
        obj = latest[cid]
        wav, ref = obj.get('wav'), obj.get('ref_normalized') or obj.get('ref')
        if obj.get('withdrawn') is True or not isinstance(wav, str) or not isinstance(ref, str):
            continue
        audio = os.path.join(folder, wav)
        if os.path.isfile(audio):
            out.append((cid, os.path.abspath(audio), ref))
    return out


def cmd_evalset_manifest(args):
    folders = []
    if os.path.isfile(os.path.join(args.recordings, 'evalset', 'evalset.jsonl')):
        folders.append(os.path.join(args.recordings, 'evalset'))
    for d in args.evalset_dir:
        folders.append(os.path.join(d, 'evalset') if os.path.isdir(os.path.join(d, 'evalset')) else d)
    rows = []
    for n, folder in enumerate(folders):
        rows += [{'id': f'{n}:{cid}', 'audio': audio, 'text': ref}
                 for cid, audio, ref in evalset_rows(folder)]
    if not rows:
        print('evalset-manifest: no clip found', file=sys.stderr)
        return 2
    _write_private(args.out, rows)
    print(f'evalset-manifest: {len(rows)} clips from {len(folders)} folder(s)')
    return 0


# -- cv-test-manifest ----------------------------------------------------------------------------

def read_cv_tsv(path):
    """{clip file name: sentence} of a Common Voice split's TSV (columns `path`, `sentence`)."""
    import csv
    with open(path, encoding='utf-8', newline='') as f:
        reader = csv.DictReader(f, delimiter='\t', quoting=csv.QUOTE_NONE)
        return {row['path']: row['sentence'] for row in reader
                if row.get('path') and row.get('sentence')}


def sample_names(names, n, seed=SEED):
    """`n` clip names drawn with random.Random(seed) from the sorted list (all when fewer)."""
    names = sorted(names)
    return sorted(random.Random(seed).sample(names, min(n, len(names))))


def cmd_cv_test_manifest(args):
    import tarfile
    sentences = read_cv_tsv(args.tsv)
    chosen = set(sample_names(sentences, args.n))
    os.makedirs(args.audio_dir, exist_ok=True)
    found = {}
    for tar_path in args.tar:
        with tarfile.open(tar_path) as tar:
            for member in tar.getmembers():
                name = os.path.basename(member.name)
                if name in chosen and member.isfile() and name not in found:
                    data = tar.extractfile(member).read()
                    dest = os.path.join(args.audio_dir, name)     # a bare name: never a path from the tar
                    with open(dest, 'wb') as f:
                        f.write(data)
                    found[name] = dest
    rows = [{'id': name, 'audio': os.path.abspath(found[name]), 'text': sentences[name]}
            for name in sorted(found)]
    if not rows:
        print('cv-test-manifest: none of the sampled clips is in the tar file(s)', file=sys.stderr)
        return 2
    _write_private(args.out, rows)
    print(f'cv-test-manifest: {len(rows)} of {len(chosen)} sampled clips '
          f'({len(sentences)} in the split)')
    return 0


# -- noisy-manifest ---------------------------------------------------------------------------

def cmd_noisy_manifest(args):
    import numpy as np          # the training environment has both; the other subcommands need neither
    import soundfile as sf
    sys.path.insert(0, os.path.join(args.release, 'tools', 'gpu-train'))
    from noise_mix import SR, mix_at_snr
    audio_clip = release_module(os.path.join(args.release, 'src'), 'audio_clip')

    def read(path):
        return audio_clip.read_model(path).astype(np.float32) / 32768
    noise = read(args.noise)
    os.makedirs(args.audio_dir, mode=0o700, exist_ok=True)
    rows = []
    for item in _read_jsonl(args.manifest):
        mixed, added = mix_at_snr(read(item['audio']), noise, args.snr, OFFSET)
        if added is None:
            print(f'noisy-manifest: clip {item["id"]} or the noise has no energy', file=sys.stderr)
            return 2
        dest = os.path.join(args.audio_dir, f'{len(rows):05d}.wav')
        sf.write(dest, np.asarray(mixed, dtype=np.float32), SR, subtype='PCM_16')
        os.chmod(dest, 0o600)
        rows.append({**item, 'audio': os.path.abspath(dest)})
    if not rows:
        print('noisy-manifest: the manifest has no clip', file=sys.stderr)
        return 2
    _write_private(args.out, rows)
    print(f'noisy-manifest: {len(rows)} clips at {args.snr:g} dB')
    return 0


# -- decode ----------------------------------------------------------------------------------

def cmd_decode(args):
    from faster_whisper import WhisperModel     # only this subcommand needs it
    compute = args.compute_type or ('float16' if args.device == 'cuda' else 'int8')
    model = WhisperModel(args.model, device=args.device, compute_type=compute)
    rows = []
    for item in _read_jsonl(args.manifest):
        segments, _info = model.transcribe(item['audio'], language='zh', beam_size=5,
                                           vad_filter=False, hotwords=args.hotwords or None)
        rows.append({'id': item['id'], 'hyp': ''.join(s.text for s in segments).strip()})
    _write_private(args.out, rows)
    print(f'decode: {len(rows)} clips with {os.path.basename(os.path.normpath(args.model))}')
    return 0


# -- score -----------------------------------------------------------------------------------

def load_metrics(src):
    return release_module(src, 'evalset.metrics')


def opencc_converter():
    try:
        import opencc
    except ImportError:
        return None
    try:
        return opencc.OpenCC('s2twp')
    except Exception:
        try:
            return opencc.OpenCC('s2twp.json')
        except Exception:
            return None


def clip_counts(refs, hyps_a, hyps_b, metric, convert=None):
    """[(edits A, edits B, reference length)] for the clips both files decoded."""
    out = []
    for cid, ref in refs.items():
        if cid not in hyps_a or cid not in hyps_b:
            continue
        a, b = hyps_a[cid], hyps_b[cid]
        if convert is not None:
            ref, a, b = convert(ref), convert(a), convert(b)
        ea, n = metric(ref, a)
        eb, _n = metric(ref, b)
        if n:
            out.append((ea, eb, n))
    return out


def pooled(counts, which):
    total = sum(c[2] for c in counts)
    return 100.0 * sum(c[which] for c in counts) / total if total else 0.0


def paired_bootstrap(counts, resamples=RESAMPLES, seed=SEED):
    """95 % interval of CER(B) - CER(A) in points, resampling clips with replacement."""
    rng = random.Random(seed)
    diffs = []
    for _ in range(resamples):
        sample = [counts[rng.randrange(len(counts))] for _ in counts]
        diffs.append(pooled(sample, 1) - pooled(sample, 0))
    diffs.sort()
    return diffs[int(0.025 * resamples)], diffs[int(0.975 * resamples) - 1]


def verdict(low, high):
    if high < 0:
        return 'B better'
    if low > 0:
        return 'B WORSE'
    return 'no proven difference'


def cmd_score(args):
    metrics = load_metrics(args.src)
    metric = metrics.cer_without_fillers if args.fillers else metrics.cer
    refs = {r['id']: r['text'] for r in _read_jsonl(args.manifest)}
    hyps_a = {r['id']: r['hyp'] for r in _read_jsonl(args.hyps_a)}
    hyps_b = {r['id']: r['hyp'] for r in _read_jsonl(args.hyps_b)}
    converter = opencc_converter()
    counts = clip_counts(refs, hyps_a, hyps_b, metric, converter.convert if converter else None)
    if not counts:
        print('score: no clip with a reference and both hypotheses', file=sys.stderr)
        return 2
    low, high = paired_bootstrap(counts)
    a, b = pooled(counts, 0), pooled(counts, 1)
    result = {'clips': len(counts), 'missing': len(refs) - len(counts), 'cer_a': round(a, 2),
              'cer_b': round(b, 2), 'diff': round(b - a, 2), 'ci95': [round(low, 2), round(high, 2)],
              'verdict': verdict(low, high), 'opencc_s2twp': converter is not None,
              'fillers_removed': bool(args.fillers)}
    print(json.dumps(result, ensure_ascii=False))
    return 0


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__.split('\n\n')[0])
    sub = ap.add_subparsers(dest='cmd', required=True)
    p = sub.add_parser('evalset-manifest')
    p.add_argument('--recordings', required=True)
    p.add_argument('--evalset-dir', action='append', default=[])
    p.add_argument('--out', required=True)
    p = sub.add_parser('cv-test-manifest')
    p.add_argument('--tsv', required=True, help="the split's TSV, e.g. transcript/zh-TW/test.tsv")
    p.add_argument('--tar', required=True, nargs='+', help="the split's audio tar file(s)")
    p.add_argument('--n', type=int, default=300)
    p.add_argument('--audio-dir', required=True, help='where the sampled clips are written')
    p.add_argument('--out', required=True)
    p = sub.add_parser('noisy-manifest')
    p.add_argument('--manifest', required=True)
    p.add_argument('--noise', required=True, help='a 16 kHz recording of background noise without speech')
    p.add_argument('--snr', required=True, type=float, help='speech-to-noise ratio in dB, e.g. 0 or 5')
    p.add_argument('--release', required=True, help="the release's source folder (step 4 of SKILL.md)")
    p.add_argument('--audio-dir', required=True, help='where the noisy clips are written')
    p.add_argument('--out', required=True)
    p = sub.add_parser('decode')
    p.add_argument('--model', required=True)
    p.add_argument('--manifest', required=True)
    p.add_argument('--out', required=True)
    p.add_argument('--device', default='cuda')
    p.add_argument('--compute-type', default=None)
    p.add_argument('--hotwords', default=None)
    p = sub.add_parser('score')
    p.add_argument('--manifest', required=True)
    p.add_argument('--hyps-a', required=True, help='the starting model')
    p.add_argument('--hyps-b', required=True, help='the new model')
    p.add_argument('--src', required=True, help="the release's src/ folder")
    p.add_argument('--fillers', action='store_true', help='remove filler words (the evaluation set)')
    args = ap.parse_args(argv)
    return {'evalset-manifest': cmd_evalset_manifest, 'cv-test-manifest': cmd_cv_test_manifest,
            'noisy-manifest': cmd_noisy_manifest, 'decode': cmd_decode, 'score': cmd_score}[args.cmd](args)


if __name__ == '__main__':
    sys.exit(main())
