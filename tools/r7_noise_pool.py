#!/usr/bin/env python3
# Copyright 2026 Iblis Lin <iblis@apache.org>
# SPDX-License-Identifier: Apache-2.0
"""
#177 r7: assemble the background-noise pool that tools/gpu-train/noise_mix.py mixes into the training rows
(and cuts the empty-label non-speech rows from). Licence-clean sources only (maintainer decision
2026-12-20); DEMAND is not used.

  r7_noise_pool.py --out DIR [--fsd50k-pool DIR] [--musan DIR] [--sonyc DIR] [--speech-commands DIR]
                   [--music-hours 2] [--seed 177]

Sources (each already downloaded and unpacked outside the repository; the doc lists URL and date):
  fsd50k           `tools/nonspeech_set.py pool` output: FSD50K dev-split clips, CC0 / CC BY 3.0 per clip,
                   no voice label (Zenodo 4060432)
  musan-noise      MUSAN noise/ (OpenSLR 17, CC BY 4.0 per the OpenSLR page; per-file licence lines from
                   the folder's LICENSE file when present)
  musan-music      MUSAN music/ restricted to the files its ANNOTATIONS mark as WITHOUT vocals, then a
                   seeded subset of --music-hours
  sonyc            SONYC-Backgrounds (Zenodo 5129078, CC BY 4.0), New York street background
  speech-commands  Speech Commands v0.02 _background_noise_ (CC BY 4.0)

Every file becomes mono 16 kHz 16-bit and is cut into consecutive pieces of at most 30 s (a last piece
shorter than 1 s is dropped). Then EVERY piece is scanned with Silero VAD (faster-whisper's copy,
threshold 0.5, minimum speech 250 ms): a piece in which the VAD finds any speech is dropped, whatever
its source, because a noise row must not teach the model to ignore a voice. A piece quieter than -70 dBFS
RMS is dropped as well (scaling it to an SNR would only amplify its quantisation).

Writes DIR/manifest.jsonl (file, id, source, licence, url, author, title, dur_s, rms_dbfs, sha256 of the
int16 samples), DIR/ATTRIBUTION.txt and DIR/summary.json (counts per source and per drop reason).
"""
import argparse
import collections
import glob
import json
import os
import random
import sys

import numpy as np
import soundfile as sf

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
from nonspeech_set import SR, mono_16k, rms_dbfs, sha_of, write_manifest, write_wav  # noqa: E402

MAX_S = 30.0
MIN_S = 1.0
QUIET_DBFS = -70.0
MUSAN_URL = 'https://www.openslr.org/17/'
SONYC_URL = 'https://zenodo.org/records/5129078'
SC_URL = 'http://download.tensorflow.org/data/speech_commands_v0.02.tar.gz'


def pieces(samples, max_s=MAX_S, min_s=MIN_S):
    """Consecutive pieces of at most max_s seconds; a last piece shorter than min_s is dropped."""
    step = int(max_s * SR)
    out = []
    for start in range(0, len(samples), step):
        part = samples[start:start + step]
        if len(part) >= int(min_s * SR):
            out.append(part)
    return out


def silero_vad():
    """speech_seconds(int16 samples) with faster-whisper's Silero VAD."""
    from faster_whisper.vad import VadOptions, get_speech_timestamps
    opts = VadOptions(threshold=0.5, min_speech_duration_ms=250)

    def speech_seconds(samples):
        ts = get_speech_timestamps(samples.astype(np.float32) / 32768.0, opts)
        return sum(t['end'] - t['start'] for t in ts) / float(SR)
    return speech_seconds


def musan_licences(folder):
    """file stem -> licence string from a MUSAN LICENSE file (`<file> <licence...>` lines), if any."""
    out = {}
    path = os.path.join(folder, 'LICENSE')
    if os.path.isfile(path):
        with open(path, encoding='utf-8', errors='replace') as f:
            for line in f:
                parts = line.split(None, 1)
                if len(parts) == 2:
                    out[parts[0].rsplit('.', 1)[0]] = parts[1].strip()
    return out


def musan_without_vocals(music_dir):
    """The stems that MUSAN's music ANNOTATIONS mark with vocals = N (`<stem> <genres> <Y|N> <artist>`)."""
    keep = {}
    for ann in glob.glob(os.path.join(music_dir, '*', 'ANNOTATIONS')):
        with open(ann, encoding='utf-8', errors='replace') as f:
            for line in f:
                parts = line.split()
                if len(parts) >= 3 and parts[2] == 'N':
                    keep[parts[0]] = parts[3] if len(parts) > 3 else None
    return keep


def candidates(args):
    """[(source, path, meta)] in a fixed order."""
    out = []
    if args.fsd50k_pool:
        with open(os.path.join(args.fsd50k_pool, 'manifest.jsonl'), encoding='utf-8') as f:
            for line in f:
                r = json.loads(line)
                out.append(('fsd50k', os.path.join(args.fsd50k_pool, r['file']),
                            {'licence': r['licence'], 'url': r['url'], 'author': r['author'], 'title': r['title']}))
    if args.musan:
        noise = os.path.join(args.musan, 'noise')
        for sub in sorted(glob.glob(os.path.join(noise, '*'))):
            lic = musan_licences(sub)
            for p in sorted(glob.glob(os.path.join(sub, '*.wav'))):
                stem = os.path.basename(p)[:-4]
                out.append(('musan-noise', p, {'licence': lic.get(stem, 'CC-BY-4.0 (MUSAN)'), 'url': MUSAN_URL,
                                               'author': None, 'title': stem}))
        music = os.path.join(args.musan, 'music')
        keep = musan_without_vocals(music)
        chosen = []
        for sub in sorted(glob.glob(os.path.join(music, '*'))):
            lic = musan_licences(sub)
            for p in sorted(glob.glob(os.path.join(sub, '*.wav'))):
                stem = os.path.basename(p)[:-4]
                if stem in keep:
                    chosen.append(('musan-music', p, {'licence': lic.get(stem, 'CC-BY-4.0 (MUSAN)'),
                                                      'url': MUSAN_URL, 'author': keep[stem], 'title': stem}))
        random.Random(args.seed).shuffle(chosen)
        budget, used = args.music_hours * 3600.0, 0.0
        for c in chosen:
            if used >= budget:
                break
            used += sf.info(c[1]).duration
            out.append(c)
    if args.sonyc:
        for p in sorted(glob.glob(os.path.join(args.sonyc, '*', '*.wav'))):
            out.append(('sonyc', p, {'licence': 'CC-BY-4.0', 'url': SONYC_URL,
                                     'author': 'Cramer, Cartwright, Pishdadian, Bello (SONYC)',
                                     'title': os.path.basename(p)}))
    if args.speech_commands:
        for p in sorted(glob.glob(os.path.join(args.speech_commands, '_background_noise_', '*.wav'))):
            out.append(('speech-commands', p, {'licence': 'CC-BY-4.0', 'url': SC_URL,
                                               'author': 'Pete Warden (Speech Commands)',
                                               'title': os.path.basename(p)}))
    return out


def build(args, speech_seconds=None, log=print):
    speech_seconds = speech_seconds or silero_vad()
    os.makedirs(os.path.join(args.out, 'wav'), exist_ok=True)
    rows, counts, seen = [], collections.defaultdict(collections.Counter), set()
    for source, path, meta in candidates(args):
        data, rate = sf.read(path, dtype='float64', always_2d=True)
        stem = os.path.basename(path).rsplit('.', 1)[0]
        for k, part in enumerate(pieces(mono_16k(data, rate))):
            c = counts[source]
            c['pieces'] += 1
            level = rms_dbfs(part)
            if level < QUIET_DBFS:
                c['dropped_quiet'] += 1
                continue
            sp = speech_seconds(part)
            if sp > 0:
                c['dropped_vad_speech'] += 1
                continue
            sha = sha_of(part)
            if sha in seen:
                c['dropped_duplicate'] += 1
                continue
            seen.add(sha)
            cid = '%s-%s-%02d' % (source, stem, k)
            write_wav(os.path.join(args.out, 'wav', cid + '.wav'), part)
            rows.append(dict(meta, id=cid, file='wav/%s.wav' % cid, source=source,
                             dur_s=round(len(part) / float(SR), 3), rms_dbfs=level, sha256=sha))
            c['kept'] += 1
            c['kept_seconds'] += len(part) / float(SR)
        log('%s %s: %s' % (source, stem, dict(counts[source])))
    write_manifest(os.path.join(args.out, 'manifest.jsonl'), rows)
    summary = {s: {k: round(v, 1) if isinstance(v, float) else v for k, v in c.items()} for s, c in counts.items()}
    summary['total'] = {'clips': len(rows), 'hours': round(sum(r['dur_s'] for r in rows) / 3600.0, 2)}
    with open(os.path.join(args.out, 'summary.json'), 'w', encoding='utf-8') as f:
        json.dump(summary, f, indent=1, sort_keys=True)
    with open(os.path.join(args.out, 'ATTRIBUTION.txt'), 'w', encoding='utf-8') as f:
        f.write('Noise pool of whisper-nib r7 (#177). Audio converted to 16 kHz mono 16-bit and cut into pieces;\n'
                'nothing else changed. id | source | licence | title | author | url\n')
        for r in rows:
            f.write('%s | %s | %s | %s | %s | %s\n' % (r['id'], r['source'], r['licence'], r['title'],
                                                       r['author'], r['url']))
    return rows, summary


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument('--out', required=True)
    ap.add_argument('--fsd50k-pool')
    ap.add_argument('--musan', help='the unpacked musan/ folder (noise/ and music/ inside)')
    ap.add_argument('--sonyc', help='the unpacked SONYC-Backgrounds/ folder')
    ap.add_argument('--speech-commands', help='the folder holding _background_noise_/')
    ap.add_argument('--music-hours', type=float, default=2.0)
    ap.add_argument('--seed', type=int, default=177)
    args = ap.parse_args(argv)
    if os.path.realpath(args.out).startswith(os.path.realpath(os.path.dirname(HERE)) + os.sep):
        ap.error('--out must be outside the repository')
    _rows, summary = build(args)
    print(json.dumps(summary, indent=1, sort_keys=True))
    return 0


if __name__ == '__main__':
    sys.exit(main())
