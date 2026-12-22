#!/usr/bin/env python3
# Copyright 2026 Iblis Lin <iblis@apache.org>
# SPDX-License-Identifier: Apache-2.0
"""Build the training mix and the dev set of a personal LoRA from the user's clips alone (whisper-personal-training, #68).

    build_personal_mix.py --release SRC --user-manifest user_set.jsonl --audio-root DIR
                          --out-mix train_mix.jsonl --out-dev dev.jsonl [--copies 4]

The personal run fine-tunes the newest round's published weights, which already hold the public
speech and the noise robustness, so its data is the user's own clips and nothing else (no public
download). Two things the project's mix builders did with public data have to come from the user's
clips here, and this script does both:

* **A dev set.** Every tenth distinct clip (chosen by the md5 of its file name, so the same clips
  come out every time) goes to `--out-dev` and is NOT in the training mix; the trainer logs the dev
  loss on it and keeps the adapter with the lowest one (`--keep-best-dev`). It is not the user's
  held-out evaluation set (`recordings/evalset/`, which `build_r4_user_set.py` already kept out of
  the user's clips by name and by audio hash); the evaluation set stays untouched for step 6.
* **Copies.** The remaining clips go into the mix `--copies` times (4, as every round with the
  user's clips used), after the labels get the treatment of the release's own mix builder:
  `clean_cjk_spacing` and `normalise_label`, imported from the release's `tools/gpu-train`.

Reading the clips is the release's `read_user_rows` (bare file names, audio present, 30 s at most,
no empty text), so a bad row stops the run with counts only.

It prints counts and the numbers the training command needs, as `key=value` lines: `rows` (mix
rows), `steps` (the recipe's 1.5 passes at an effective batch of 32), `warmup` (the recipe's 200
steps when the run is longer than 600 steps, else a tenth of it: a run of a few dozen steps never
leaves a 200-step warm-up), `ctc_warmup` (the recipe's 300-step CTC ramp, cut the same way) and
`every` (dev loss and checkpoint interval). Never a label.
"""
import argparse
import hashlib
import json
import os
import sys

PASSES = 1.5
EFFECTIVE_BATCH = 32
RECIPE_WARMUP = 200
RECIPE_CTC_WARMUP = 300
MIN_CLIPS = 10
DEV_SHARE = 0.1


def dev_split(rows):
    """(train_rows, dev_rows): about a tenth of the clips (at least one), picked by md5 of the name."""
    ranked = sorted(rows, key=lambda r: hashlib.md5(os.path.basename(r['audio']).encode()).hexdigest())
    n_dev = max(1, round(DEV_SHARE * len(rows)))
    dev_names = {r['audio'] for r in ranked[:n_dev]}
    return [r for r in rows if r['audio'] not in dev_names], [r for r in rows if r['audio'] in dev_names]


def schedule(rows):
    """(steps, warm-up, CTC warm-up, dev/checkpoint interval) for a mix of `rows` rows."""
    steps = max(1, round(PASSES * rows / EFFECTIVE_BATCH))
    short = steps <= 6 * RECIPE_WARMUP
    warmup = max(1, steps // 10) if short else RECIPE_WARMUP
    ctc_warmup = max(1, steps // 10) if short else RECIPE_CTC_WARMUP
    return steps, warmup, ctc_warmup, max(1, steps // 8)


def write_private(path, rows):
    fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    with os.fdopen(fd, 'w', encoding='utf-8') as f:
        for row in rows:
            f.write(json.dumps(row, ensure_ascii=False) + '\n')


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__.split('\n\n')[0])
    ap.add_argument('--release', required=True, help="the release's source folder (step 4 of SKILL.md)")
    ap.add_argument('--user-manifest', required=True, help='user_set.jsonl of build_r4_user_set.py')
    ap.add_argument('--audio-root', required=True, help='the folder with the clips (labeled/ of the private copy)')
    ap.add_argument('--out-mix', required=True)
    ap.add_argument('--out-dev', required=True)
    ap.add_argument('--copies', type=int, default=4)
    args = ap.parse_args(argv)
    if args.copies < 1:
        ap.error('--copies must be >= 1')
    sys.path.insert(0, os.path.join(args.release, 'tools', 'gpu-train'))
    from build_train_mix_r4 import read_user_rows
    from clean_labels import clean_cjk_spacing
    from label_norm_r31 import normalise_label

    rows = read_user_rows(args.user_manifest, args.audio_root, clean_labels=False)
    for row in rows:
        row['text'] = normalise_label(clean_cjk_spacing(row['text']))
    if any(not r['text'].strip() for r in rows):
        print('build_personal_mix: normalisation emptied a label', file=sys.stderr)
        return 2
    if len(rows) < MIN_CLIPS:
        print(f'build_personal_mix: {len(rows)} clips; fewer than {MIN_CLIPS} leave nothing to train or '
              'to hold out', file=sys.stderr)
        return 2
    train, dev = dev_split(rows)
    mix = [dict(r) for _ in range(args.copies) for r in train]
    steps, warmup, ctc_warmup, every = schedule(len(mix))
    write_private(args.out_mix, mix)
    write_private(args.out_dev, dev)
    print(f'clips={len(rows)} train_clips={len(train)} dev_clips={len(dev)} copies={args.copies}')
    print(f'rows={len(mix)}')
    print(f'steps={steps}')
    print(f'warmup={warmup}')
    print(f'ctc_warmup={ctc_warmup}')
    print(f'every={every}')
    return 0


if __name__ == '__main__':
    sys.exit(main())
