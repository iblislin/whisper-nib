#!/usr/bin/env python3
# Copyright 2026 Iblis Lin <iblis@apache.org>
# SPDX-License-Identifier: Apache-2.0
"""
Make the clip sets of the GPU arm (#41) from Common Voice zh-TW (CC0): nothing else, no private
recording. Standard library only.

    prepare_clips.py --cv300 MANIFEST.jsonl --cv300-root DIR \\
        --test-tsv test.tsv --wav-root DIR --exclude FILE [--exclude FILE ...] --out DIR

Writes DIR/<set>/*.wav (16 kHz mono 16-bit, copied or joined) and DIR/<set>/refs.tsv:

    cv300   the 300 test clips the model rounds are scored on (all under 8 s)
    mid     natural clips of 5 to 15 s from the test split, at most two of a speaker
    joined  clips of ONE speaker joined with 0.3 s of silence, 16 to 28 s (one decoding window)
    long    the same, 40 to 70 s (several windows)

A clip of the test split is used only when neither its id nor its sentence occurs in an --exclude
file (the lists of what the model was trained on). The choice is seeded, so a second run gives the
same sets. Prints counts and seconds, no text.
"""
import argparse
import csv
import json
import os
import random
import re
import wave

GAP_S = 0.3
CLIP_ID = re.compile(r'common_voice_zh-TW_\d+')


def read_pcm(path):
    with wave.open(path, 'rb') as w:
        if (w.getnchannels(), w.getsampwidth(), w.getframerate()) != (1, 2, 16000):
            raise SystemExit('not 16 kHz mono 16-bit: ' + os.path.basename(path))
        return w.readframes(w.getnframes())


def seconds(pcm):
    return len(pcm) / 32000.0


class Writer:
    def __init__(self, out, name):
        self.name, self.folder, self.rows, self.total = name, os.path.join(out, name), [], 0.0
        os.makedirs(self.folder)

    def add(self, clip, pcm, text):
        with wave.open(os.path.join(self.folder, clip + '.wav'), 'wb') as w:
            w.setnchannels(1)
            w.setsampwidth(2)
            w.setframerate(16000)
            w.writeframes(pcm)
        self.rows.append((clip, ' '.join(text.split())))
        self.total += seconds(pcm)

    def close(self):
        with open(os.path.join(self.folder, 'refs.tsv'), 'w', encoding='utf-8') as f:
            f.writelines('%s\t%s\n' % row for row in self.rows)
        print('%s: %d clips, %.0f s' % (self.name, len(self.rows), self.total))


def candidates(args):
    """[(speaker, id, sentence)] of the test split that no training list knows."""
    known = ''
    for path in args.exclude:
        with open(path, encoding='utf-8') as f:
            known += f.read() + '\n'
    ids = set(CLIP_ID.findall(known))
    sentences = set(re.findall(r'"text": "([^"]*)"', known))
    with open(args.test_tsv, encoding='utf-8') as f:
        rows = list(csv.DictReader(f, delimiter='\t', quoting=csv.QUOTE_NONE))
    kept = [(r['client_id'], r['path'].rsplit('.', 1)[0], r['sentence']) for r in rows]
    kept = [r for r in kept if r[1] not in ids and r[2] not in sentences]
    print('test split: %d clips, %d after the exclusions' % (len(rows), len(kept)))
    return sorted(kept)


def joined(writer, by_speaker, rng, count, low, high, used):
    speakers = sorted(by_speaker)
    rng.shuffle(speakers)
    gap = bytes(int(GAP_S * 16000) * 2)
    for speaker in speakers:
        if len(writer.rows) >= count:
            break
        target, parts, texts = rng.uniform(low, high - 8), [], []
        mine = [c for c in by_speaker[speaker] if c[0] not in used]
        rng.shuffle(mine)
        length = 0.0
        while mine and length < target:
            clip, pcm, text = mine.pop()
            parts.append((clip, pcm))
            texts.append(text)
            length += seconds(pcm) + GAP_S
        if low <= length - GAP_S <= high:
            used.update(c for c, _ in parts)
            writer.add('%s-%03d' % (writer.name, len(writer.rows)), gap.join(p for _, p in parts),
                       ' '.join(texts))


def main():
    p = argparse.ArgumentParser()
    p.add_argument('--cv300', required=True)
    p.add_argument('--cv300-root', required=True)
    p.add_argument('--test-tsv', required=True)
    p.add_argument('--wav-root', required=True)
    p.add_argument('--exclude', action='append', default=[])
    p.add_argument('--out', required=True)
    p.add_argument('--mid', type=int, default=200)
    p.add_argument('--joined', type=int, default=80)
    p.add_argument('--long', type=int, default=30)
    p.add_argument('--seed', type=int, default=41)
    args = p.parse_args()
    rng = random.Random(args.seed)

    cv300, used = Writer(args.out, 'cv300'), set()
    with open(args.cv300, encoding='utf-8') as f:
        for row in map(json.loads, f):
            clip = os.path.splitext(os.path.basename(row['audio']))[0]
            used.add(clip)
            cv300.add(clip, read_pcm(os.path.join(args.cv300_root, row['audio'])), row['text'])
    cv300.close()

    by_speaker = {}
    for speaker, clip, text in candidates(args):
        path = os.path.join(args.wav_root, clip + '.wav')
        if clip not in used and os.path.exists(path):
            by_speaker.setdefault(speaker, []).append((clip, read_pcm(path), text))

    mid = Writer(args.out, 'mid')
    pool = []
    for speaker in sorted(by_speaker):
        fits = [c for c in by_speaker[speaker] if 5.0 < seconds(c[1]) <= 15.0]
        pool += rng.sample(fits, min(2, len(fits)))
    for clip, pcm, text in rng.sample(pool, min(args.mid, len(pool))):
        used.add(clip)
        mid.add(clip, pcm, text)
    mid.close()

    for name, count, low, high in (('long', args.long, 40, 70), ('joined', args.joined, 16, 28)):
        writer = Writer(args.out, name)
        joined(writer, by_speaker, rng, count, low, high, used)
        writer.close()


if __name__ == '__main__':
    main()
