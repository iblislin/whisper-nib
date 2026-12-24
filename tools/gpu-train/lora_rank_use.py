#!/usr/bin/env python3
# Copyright 2026 Iblis Lin <iblis@apache.org>
# SPDX-License-Identifier: Apache-2.0
"""How much of a LoRA's rank did the training use? Printed after every merge (#293), numpy only.

    python3 lora_rank_use.py <adapter folder, or a run's --checkpoint-dir> [--json FILE]

For each adapted matrix: the smallest number of directions (singular vectors of B times A) that hold 90 % of the
change, as a share of the rank r. The table gives the median for each part of the model.

What the share means, by random matrices of the same size: about 88 % when all directions are alike (it
never reaches 100 %), about 45 % when half of them are used. r7.1 and r8 have 47 to 59 % at r = 32.

- FULL_AT (80 %) or more in any part: a WARNING. The rank may hold the model back; try a larger one in a run of its own.
- LOW_AT (25 %) or less in every part: a note. A smaller rank would do.

A warning, never a gate: the exit status is 0. A full LoRA can be a good model, and a rank that is not used up says
nothing about its quality.
"""
import argparse
import collections
import json
import os
import struct
import sys

import numpy as np

SHARE = 0.90            # of the change (the sum of the squared singular values)
FULL_AT = 0.80
LOW_AT = 0.25
_TYPES = {'F64': '<f8', 'F32': '<f4', 'F16': '<f2'}


def read_safetensors(path):
    """{name: float array} of a safetensors file (an 8-byte length, a JSON header, the numbers)."""
    with open(path, 'rb') as f:
        header = json.loads(f.read(struct.unpack('<Q', f.read(8))[0]))
        start, out = f.tell(), {}
        for name, about in header.items():
            if name == '__metadata__':
                continue
            if about['dtype'] not in _TYPES:
                raise ValueError(f'{name}: numbers of type {about["dtype"]} are not read here')
            begin, end = about['data_offsets']
            f.seek(start + begin)
            values = np.frombuffer(f.read(end - begin), _TYPES[about['dtype']])
            out[name] = values.reshape(about['shape']).astype(np.float64)
    return out


def share_used(a, b):
    """The share of the rank that holds SHARE of B @ A; None when the matrix has not changed at all."""
    # the singular values of B @ A are those of the two small triangles' product
    values = np.linalg.svd(np.linalg.qr(b)[1] @ np.linalg.qr(a.T)[1].T, compute_uv=False)
    energy = values ** 2
    if not energy.sum():
        return None
    held = np.cumsum(energy) / energy.sum()
    return (int((held < SHARE).sum()) + 1) / a.shape[0]


def part_of(name):
    side = 'decoder' if '.decoder.' in name else 'encoder'
    return f'{side}, {"feed-forward" if ".fc" in name else "attention"}'


def measure(folder):
    """(rank, {part: [share of each matrix]}, how many matrices are unchanged)."""
    weights = read_safetensors(os.path.join(folder, 'adapter_model.safetensors'))
    parts, ranks, unchanged = collections.defaultdict(list), set(), 0
    for name, a in weights.items():
        if not name.endswith('lora_A.weight'):
            continue
        share = share_used(a, weights[name.replace('lora_A', 'lora_B')])
        ranks.add(a.shape[0])
        if share is None:
            unchanged += 1
        else:
            parts[part_of(name)].append(share)
    if not ranks:
        raise ValueError(f'{folder}: no LoRA matrices')
    return max(ranks), dict(parts), unchanged


def report(rank, parts, unchanged):
    """The lines to print."""
    medians = {part: float(np.median(shares)) for part, shares in parts.items()}
    lines = [f'LoRA rank {rank}: directions that hold {SHARE:.0%} of the change (median of the matrices)']
    for part in sorted(parts):
        full = sum(s >= FULL_AT for s in parts[part])
        lines.append(f'  {part:22s} {medians[part] * rank:5.1f} of {rank} ({medians[part]:.0%}); '
                     f'{full} of {len(parts[part])} matrices at {FULL_AT:.0%} or more')
    if unchanged:
        lines.append(f'  {unchanged} matrices have not changed at all')
    crowded = sorted(part for part, share in medians.items() if share >= FULL_AT)
    if crowded:
        lines.append(f'WARNING: the rank is nearly used up ({"; ".join(crowded)}). It may hold the model back: '
                     f'try rank {2 * rank} in a run of its own before the next round (#293).')
    elif medians and max(medians.values()) <= LOW_AT:
        lines.append(f'note: rank {max(1, rank // 2)} would hold this training.')
    else:
        lines.append('the rank is not used up')
    return lines


def adapter_folder(path):
    """`path`, or the best-dev adapter of a run's checkpoint folder."""
    for folder in (path, os.path.join(path, 'best-dev')):
        if os.path.exists(os.path.join(folder, 'adapter_model.safetensors')):
            return folder
    raise FileNotFoundError(f'no adapter_model.safetensors in {path} or its best-dev/')


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument('adapter')
    ap.add_argument('--json', metavar='FILE', help='write the medians there too, for the record of the round')
    args = ap.parse_args(argv)
    try:
        rank, parts, unchanged = measure(adapter_folder(args.adapter))
    except (OSError, ValueError, KeyError) as error:
        print(f'lora_rank_use: not measured: {error}')       # never stops a merge
        return 0
    print('\n'.join(report(rank, parts, unchanged)))
    if args.json:
        with open(args.json, 'w', encoding='utf-8') as f:
            json.dump({'rank': rank, 'share_of_change': SHARE, 'unchanged': unchanged,
                       'median_share_used': {p: round(float(np.median(s)), 4) for p, s in sorted(parts.items())}},
                      f, indent=1)
    return 0


if __name__ == '__main__':
    sys.exit(main())
