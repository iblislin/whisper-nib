#!/usr/bin/env python3
# Copyright 2026 Iblis Lin <iblis@apache.org>
# SPDX-License-Identifier: Apache-2.0
"""r8.1 (#293): the clips with a said Latin term stand in the training list more often, so that such a term meets a list more often.

  more_rows.py --mix MIX --word-counts C --cedict D --list-words W --forbidden N... --out MIX2

Only 887 lecture clips and 523 of the user's have one, and no Common Voice clip. In 1.5 passes a row is used 1.5 times, so two more
rows for a lecture clip are three more uses, and four more for three clips of the user's (they stand there four times already) are two
more uses for each. The new rows have `again`: row_prompts.py gives each of their uses a list of its own, of which not every one helps.
They come last, so the numbers of the other rows stay. Prints counts only.
"""
import argparse
import collections
import hashlib
import sys

from build_train_mix_r4 import read_jsonl, write_jsonl
from row_prompts import bare_label, make_words


def more(audio, src):
    """How many rows more for this clip."""
    if src == "ntuml":
        return 2
    return 1 + (int(hashlib.md5(f"again|{audio}".encode("utf-8")).hexdigest(), 16) % 3 == 0)


def more_rows(rows, words):
    words.learn([r["text"] for r in rows if r["src"] in ("cv17", "cv25", "ntuml") and r["text"].strip()])
    out, seen = [], set()
    for r in rows:
        if r["src"] not in ("ntuml", "user") or r["audio"] in seen:
            continue
        seen.add(r["audio"])
        if any(k == "Latin" and w != bare_label(r["text"]) for w, k in words.listable(r["text"])):
            out += [dict(r, again=True)] * more(r["audio"], r["src"])
    return out


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--mix", required=True)
    ap.add_argument("--word-counts", required=True)
    ap.add_argument("--cedict", required=True)
    ap.add_argument("--list-words", required=True)
    ap.add_argument("--forbidden", nargs="*", default=[])
    ap.add_argument("--out", required=True)
    a = ap.parse_args(argv)
    rows = read_jsonl(a.mix)
    if any(r.get("again") for r in rows):
        raise SystemExit("this list has such rows already")
    extra = more_rows(rows, make_words(a))
    write_jsonl(a.out, rows + extra)
    for src in ("ntuml", "user"):
        mine = [r for r in extra if r["src"] == src]
        print(f"{src}: {len(mine)} rows more for {len({r['audio'] for r in mine})} clips, {sum(r['duration'] for r in mine) / 3600:.2f} h; "
              f"rows of the source {collections.Counter(r['src'] for r in rows)[src]}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
