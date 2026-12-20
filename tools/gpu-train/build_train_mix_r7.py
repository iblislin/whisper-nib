#!/usr/bin/env python3
# Copyright 2026 Iblis Lin <iblis@apache.org>
# SPDX-License-Identifier: Apache-2.0
"""Build an r7 training mix (#177) from r6's finished mix, for one of the two arms:

  r7-noaug   r6's train_mix.jsonl, in its order, minus the rows whose decoded audio is listed in
             --drop-audio-sha (the NTUML rows that share a text with the NTUML300 eval set; maintainer
             decision 2026-12-20). Nothing else changes: no noise, no non-speech rows.
  r7         the same rows, then --nonspeech-rows empty-text rows (noise_mix.make_nonspeech_rows: the
             form of #186's 「這段沒有說話」 rows) appended at the end. The noise is mixed into the
             speech rows at training time (train_lora_r32.py --noise-pool), not here.

r6's mix is used only if it is the file r6's gates passed (--r6-gates, its GATES_OK). Every listed
audio hash must be found exactly once among the rows of --drop-src (default ntuml), or nothing is
written. The dev set is r6's, unchanged. Prints counts only, never a text or a file name.
"""
import argparse
import collections
import hashlib
import json
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from build_train_mix_r4 import read_jsonl, write_jsonl  # noqa: E402
from build_train_mix_r6 import EFFECTIVE_BATCH, audio_digests, hours  # noqa: E402
import noise_mix  # noqa: E402


def file_sha256(path):
    h = hashlib.sha256()
    with open(path, "rb") as f:
        for block in iter(lambda: f.read(1 << 20), b""):
            h.update(block)
    return h.hexdigest()


def check_gates(mix_path, gates_path):
    """GATES_OK lines are `<sha256>  <name>`; the mix's line must match the file as it is now."""
    want = {}
    with open(gates_path, encoding="utf-8") as f:
        for line in f:
            parts = line.split()
            if len(parts) == 2:
                want[os.path.basename(parts[1])] = parts[0]
    name = os.path.basename(mix_path)
    if want.get(name) != file_sha256(mix_path):
        raise SystemExit(f"{name} is not the file its gates passed ({gates_path})")


def read_shas(path):
    with open(path, encoding="utf-8") as f:
        shas = [line.strip() for line in f if line.strip() and not line.startswith("#")]
    if len(set(shas)) != len(shas):
        raise SystemExit("--drop-audio-sha lists a hash twice")
    return shas


def build(args):
    check_gates(args.r6_mix, args.r6_gates)
    rows = read_jsonl(args.r6_mix)
    dev = read_jsonl(args.r6_dev)
    if any(not (r.get("text") or "").strip() for r in rows):
        raise SystemExit("r6's mix has a row with an empty text: it is not the mix this script expects")

    shas = read_shas(args.drop_audio_sha) if args.drop_audio_sha else []
    candidates = [r["audio"] for r in rows if r.get("src") == args.drop_src]
    digests = audio_digests(candidates, args.workers) if shas else {}
    if any(d is None for d in digests.values()):
        raise SystemExit(f"a {args.drop_src} clip cannot be read")
    wanted = set(shas)
    found = collections.Counter(digests[r["audio"]] for r in rows
                                if r.get("src") == args.drop_src and digests.get(r["audio"]) in wanted)
    if set(found) != wanted or any(n != 1 for n in found.values()):
        raise SystemExit(f"--drop-audio-sha: {len(wanted - set(found))} hashes not found, "
                         f"{sum(n > 1 for n in found.values())} found more than once")
    kept = [r for r in rows if not (r.get("src") == args.drop_src and digests.get(r["audio"]) in wanted)]
    if len(rows) - len(kept) != len(shas):
        raise SystemExit("dropped a different number of rows than listed")

    nonspeech = []
    if args.nonspeech_rows:
        nonspeech = noise_mix.make_nonspeech_rows(args.nonspeech_pool, args.nonspeech_dir,
                                                  args.nonspeech_rows, args.seed,
                                                  log=lambda m: print(m, file=sys.stderr))
    mix = kept + nonspeech
    if any(r["text"] for r in nonspeech) or any(not r["text"].strip() for r in kept):
        raise SystemExit("an empty text outside the non-speech rows, or a text inside them")

    n = len(mix)
    steps = round(args.passes * n / EFFECTIVE_BATCH)
    by_src = collections.Counter(r.get("src", "?") for r in mix)
    summary = {
        "recipe": "r7 (#177): r6's mix minus the NTUML rows sharing a text with NTUML300"
                  + (f", plus {len(nonspeech)} empty-text non-speech rows" if nonspeech else ""),
        "r6_mix_sha256": file_sha256(args.r6_mix), "r6_rows": len(rows),
        "dropped": {"src": args.drop_src, "rows": len(rows) - len(kept)},
        "rows": n, "dev_rows": len(dev), "passes": args.passes, "max_steps": steps,
        "hours": hours(mix), "speech_hours": hours(kept),
        "mix": {k: {"rows": v, "share_pct": round(100.0 * v / n, 2)} for k, v in sorted(by_src.items())},
        "nonspeech": {"rows": len(nonspeech), "seed": args.seed,
                      "pool_sha256": file_sha256(args.nonspeech_pool) if nonspeech else None,
                      "kinds": dict(collections.Counter(r["kind"] for r in nonspeech)),
                      "hours": hours(nonspeech)},
    }
    write_jsonl(args.out_mix, mix)
    write_jsonl(args.out_dev, dev)
    with open(args.out_steps, "w", encoding="utf-8") as f:
        f.write(f"{steps}\n")
    with open(args.out_summary, "w", encoding="utf-8") as f:
        json.dump(summary, f, indent=1)
    print(json.dumps(summary, indent=1))
    return summary


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--r6-mix", required=True, help="r6's train_mix.jsonl")
    ap.add_argument("--r6-dev", required=True, help="r6's dev.jsonl (copied unchanged)")
    ap.add_argument("--r6-gates", required=True, help="r6's GATES_OK (sha256 of the mix that passed)")
    ap.add_argument("--drop-audio-sha", help="file: one decoded-audio sha256 per line, rows to drop")
    ap.add_argument("--drop-src", default="ntuml", help="the `src` the dropped rows must have")
    ap.add_argument("--nonspeech-rows", type=int, default=0, help="empty-text rows to append (r7 arm)")
    ap.add_argument("--nonspeech-pool", help="noise pool manifest.jsonl the non-speech rows come from")
    ap.add_argument("--nonspeech-dir", help="where the non-speech clips are written")
    ap.add_argument("--seed", type=int, default=177)
    ap.add_argument("--passes", type=float, default=1.5)
    ap.add_argument("--workers", type=int, default=8)
    ap.add_argument("--out-mix", required=True)
    ap.add_argument("--out-dev", required=True)
    ap.add_argument("--out-steps", required=True)
    ap.add_argument("--out-summary", required=True)
    args = ap.parse_args(argv)
    if args.nonspeech_rows < 0:
        ap.error("--nonspeech-rows must not be negative")
    if args.nonspeech_rows and not (args.nonspeech_pool and args.nonspeech_dir):
        ap.error("--nonspeech-rows needs --nonspeech-pool and --nonspeech-dir")
    build(args)
    return 0


if __name__ == "__main__":
    sys.exit(main())
