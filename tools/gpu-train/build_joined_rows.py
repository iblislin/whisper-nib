#!/usr/bin/env python3
# Copyright 2026 Iblis Lin <iblis@apache.org>
# SPDX-License-Identifier: Apache-2.0
"""#145, second probe: append long rows, joined from the short clips of a finished training mix, to that mix.

r7.1's mix has almost no row of 20 s or more, and a model trained on cut encoder windows then left out
text on long inputs. Each joined row here:

  * is 15 to 29 s of clips of ONE speaker: Common Voice by client_id (--cv-tsv-dir), NTUML2021 by lecture
    (the file name before `-clips_`), the user's own clips; the shares of the sources are SHARES;
  * uses only rows that are in the mix already, so only audio that passed the mix's gates and nothing new;
    every clip is used once before any is used again;
  * has pauses drawn from PAUSES: a quarter of almost 0 s, most below 0.8 s, a few up to 3 s. A pause is
    noise at the level of the quietest 100 ms of the clip before it, not digital silence; every clip gets a
    5 ms fade at both ends;
  * has as its text the clips' texts one after the other, as they are. The Common Voice labels mostly carry
    no punctuation, and none is invented; a space is put only between two Latin letters or digits.

The audio of every clip used is compared by hash (decoded samples, as in build_train_mix_r6.py) with the
held-out sets (--heldout, repeatable: NAME=MANIFEST:AUDIO_ROOT). A planted held-out clip must be found and
no clip used may be, or nothing is written. Prints counts only, never a text or a file name.
"""
import argparse
import collections
import json
import multiprocessing
import os
import random
import re
import sys

import numpy as np

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from build_train_mix_r4 import read_jsonl, write_jsonl  # noqa: E402
from build_train_mix_r6 import audio_digests, clip_id, hours, read_speakers  # noqa: E402
from build_train_mix_r7 import check_gates, file_sha256  # noqa: E402

SR = 16000
MIN_S, MAX_S = 15.0, 29.0
SHARES = {"cv17": 0.50, "cv25": 0.34, "ntuml": 0.08, "user": 0.08}
PAUSES = ((0.25, 0.0, 0.05), (0.50, 0.15, 0.8), (0.20, 0.8, 2.0), (0.05, 2.0, 3.0))   # share, from, to (s)
FADE = SR // 200


def draw_pause(rng):
    u = rng.random()
    for share, lo, hi in PAUSES:
        if u < share:
            break
        u -= share
    return rng.uniform(lo, hi)


def join_parts(texts, spaced=False):
    """The texts with the space each needs before it, so that they only have to be written one after the other.
    spaced: also between a Latin letter or digit and a Chinese character, as the program writes them (r8.1)."""
    out = []
    for t in (t.strip() for t in texts):
        last = out[-1][-1] if out else ""
        word = [bool(c) and c.isascii() and c.isalnum() for c in (last, t[0])]
        han = [bool(c) and "\u3400" <= c <= "\u9fff" for c in (last, t[0])]
        gap = all(word) or spaced and (word[0] and han[1] or han[0] and word[1])
        out.append((" " if gap else "") + t)
    return out


def join_texts(texts):
    return "".join(join_parts(texts))


def group_of(row, speakers):
    """Whose voice a row is, as far as the data say."""
    if row["src"] in ("cv17", "cv25"):
        return speakers[clip_id(row["audio"])]
    if row["src"] == "ntuml":                             # 00012_clips_week5_3-clips_547-week5_3.wav.wav
        found = re.fullmatch(r"\d+_clips_(.+?)-clips_.*", os.path.basename(row["audio"]))
        if not found:
            raise SystemExit("an NTUML2021 file name does not say its lecture")
        return found[1]
    return row["src"]


class Pool:
    """The clips of one source: random order, every clip once before any clip again, one speaker per join."""

    def __init__(self, rows, group, rng):
        self.rng = rng
        self.groups = collections.defaultdict(list)
        seen = set()
        for r in rows:                                    # the user's clips are in the mix four times
            if r["audio"] not in seen:
                seen.add(r["audio"])
                self.groups[group(r)].append(r)
        # a speaker who cannot fill the shortest join is left out
        self.groups = {g: v for g, v in self.groups.items() if sum(r["duration"] for r in v) >= MIN_S + 1}
        if not self.groups:
            raise SystemExit("a source has no speaker with enough speech for one joined row")
        self.queue = {g: [] for g in self.groups}
        self.names = sorted(self.groups)
        self.weights = [len(self.groups[g]) for g in self.names]

    def _next(self, g):
        if not self.queue[g]:
            self.queue[g] = self.groups[g][:]
            self.rng.shuffle(self.queue[g])
        return self.queue[g].pop()

    def draw(self):
        """[(row, pause before it in s)] of one join."""
        while True:
            g = self.rng.choices(self.names, self.weights)[0]
            target = self.rng.uniform(MIN_S, MAX_S)
            picked, total, used = [], 0.0, set()
            while total < target:
                row = self._next(g)
                pause = draw_pause(self.rng) if picked else 0.0
                if row["audio"] in used or total + pause + row["duration"] > MAX_S:
                    break
                used.add(row["audio"])
                picked.append((row, pause))
                total += pause + row["duration"]
            if len(picked) >= 2 and total >= MIN_S:
                return picked


def join_audio(clips, pauses, seed):
    """int16 audio of the clips (float arrays) with pauses[i] seconds before clip i."""
    noise = np.random.default_rng(seed)
    parts = []
    for x, pause in zip(clips, pauses):
        x = np.array(x, dtype=np.float32)
        n = int(round(pause * SR))
        if parts and n:
            before = parts[-1]
            w = SR // 10
            frames = before[:len(before) // w * w].reshape(-1, w) if len(before) >= w else before[None, :]
            level = float(np.sqrt((frames ** 2).mean(axis=1)).min())
            parts.append((noise.standard_normal(n) * level).astype(np.float32))
        k = min(FADE, len(x) // 2)
        if k:
            ramp = np.linspace(0.0, 1.0, k, dtype=np.float32)
            x[:k] *= ramp
            x[-k:] *= ramp[::-1]
        parts.append(x)
    return (np.clip(np.concatenate(parts), -1.0, 32767 / 32768) * 32768).astype(np.int16)


def _write_one(job):
    import soundfile as sf
    path, files, pauses, seed = job
    clips = []
    for f in files:
        x, sr = sf.read(f, dtype="float32", always_2d=True)
        if sr != SR:
            import librosa
            x = librosa.resample(x[:, 0], orig_sr=sr, target_sr=SR)[:, None]
        clips.append(x[:, 0])
    y = join_audio(clips, pauses, seed)
    sf.write(path, y, SR, subtype="PCM_16")
    return len(y) / SR, piece_times([len(x) for x in clips], pauses)


def piece_times(samples, pauses):
    """[(start, end) in s] of every clip in the joined sound, as join_audio lays them."""
    out, at = [], 0
    for i, (n, pause) in enumerate(zip(samples, pauses)):
        at += int(round(pause * SR)) if i else 0
        out.append((at / SR, (at + n) / SR))
        at += n
    return out


def heldout_check(used, specs, workers):
    """{set: clips} after checking that no audio in `used` is in a held-out set; the check must find a
    planted held-out clip first."""
    held, counts, first = set(), {}, None
    for spec in specs:
        name, rest = spec.split("=", 1)
        manifest, root = rest.rsplit(":", 1)
        paths = [os.path.join(root, r["audio"]) for r in read_jsonl(manifest)]
        digests = audio_digests(paths, workers)
        if not paths or None in digests.values():
            raise SystemExit(f"held-out set {name}: empty or unreadable")
        held |= set(digests.values())
        counts[name] = len(paths)
        first = first or paths[0]
    if first and not set(audio_digests([first], 1).values()) & held:
        raise SystemExit("the held-out check does not find a planted clip")
    digests = audio_digests(used, workers)
    if None in digests.values():
        raise SystemExit("a clip of a join cannot be read")
    hits = sum(d in held for d in digests.values())
    if hits:
        raise SystemExit(f"{hits} clips of the joins are in a held-out set")
    return counts


def build(args):
    check_gates(args.mix, args.gates)
    rows = read_jsonl(args.mix)
    speech = [r for r in rows if r["text"].strip()]
    speakers = read_speakers(args.cv_tsv_dir)
    n_joined = args.rows or round(len(rows) * args.share / (1 - args.share))
    rng = random.Random(args.seed)
    pools = {s: Pool([r for r in speech if r["src"] == s and r["duration"] <= args.max_piece],
                     lambda r: group_of(r, speakers), rng) for s in SHARES}
    joins = []
    for s, share in SHARES.items():
        joins += [(s, pools[s].draw()) for _ in range(round(n_joined * share))]
    used = sorted({r["audio"] for _, j in joins for r, _ in j})
    counts = heldout_check(used, args.heldout, args.workers)

    os.makedirs(args.wav_dir, exist_ok=True)
    out, jobs = [], []
    for i, (s, j) in enumerate(joins):
        path = os.path.join(args.wav_dir, f"joined-{i:05d}.flac")
        jobs.append((path, [r["audio"] for r, _ in j], [p for _, p in j], args.seed * 100000 + i))
        parts = join_parts([r["text"] for r, _ in j], spaced=args.seams)
        out.append({"audio": path, "text": "".join(parts), "src": "joined", "joined_from": s, "pieces": len(j)})
        if args.seams:
            out[-1].update(segments=parts, first_audio=j[0][0]["audio"])
    with multiprocessing.Pool(args.workers) as pool:
        for row, (seconds, times) in zip(out, pool.imap(_write_one, jobs, chunksize=16)):
            row["duration"] = round(seconds, 3)
            if args.seams:
                row["segments"] = [[round(a, 3), round(b, 3), t] for (a, b), t in zip(times, row["segments"])]
    if not all(MIN_S - 0.01 <= r["duration"] <= MAX_S + 0.1 for r in out):
        raise SystemExit("a joined row has a length outside the range")
    write_jsonl(args.out_mix, rows + out)
    uses = collections.Counter(r["audio"] for _, j in joins for r, _ in j)
    d = sorted(r["duration"] for r in out)
    summary = {"mix_sha256": file_sha256(args.mix), "rows_before": len(rows), "joined_rows": len(out),
               "joined_share_pct": round(100 * len(out) / (len(rows) + len(out)), 2), "seed": args.seed,
               "joined_hours": hours(out), "joined_median_s": d[len(d) // 2],
               "joined_20s_or_more": sum(x >= 20 for x in d),
               "from": dict(collections.Counter(r["joined_from"] for r in out)),
               "pieces_mean": round(sum(r["pieces"] for r in out) / len(out), 2),
               "speakers": {s: len(p.groups) for s, p in pools.items()},
               "clips_used": len(uses), "most_uses_of_a_clip": max(uses.values()),
               "heldout_checked": counts, "heldout_hits": 0}
    with open(args.out_summary, "w", encoding="utf-8") as f:
        json.dump(summary, f, indent=1)
    print(json.dumps(summary, indent=1))
    return summary


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--mix", required=True, help="train_mix.jsonl whose gates passed")
    ap.add_argument("--gates", required=True, help="its GATES_OK")
    ap.add_argument("--cv-tsv-dir", required=True, help="Common Voice's *.tsv with client_id")
    ap.add_argument("--heldout", action="append", default=[], metavar="NAME=MANIFEST:AUDIO_ROOT", required=True)
    ap.add_argument("--share", type=float, default=0.10, help="joined rows as a share of the new mix")
    ap.add_argument("--rows", type=int, default=0, help="this many joined rows instead of --share")
    ap.add_argument("--max-piece", type=float, default=14.0, help="longest clip used in a join, s")
    ap.add_argument("--seams", action="store_true",
                    help="r8.1: each joined row says where its clips begin and end (`segments`, for the inner time "
                         "stamps) and which clip is the first, and has a space between Latin and Chinese at a seam")
    ap.add_argument("--seed", type=int, default=145)
    ap.add_argument("--workers", type=int, default=8)
    ap.add_argument("--wav-dir", required=True)
    ap.add_argument("--out-mix", required=True)
    ap.add_argument("--out-summary", required=True)
    build(ap.parse_args(argv))
    return 0


if __name__ == "__main__":
    sys.exit(main())
