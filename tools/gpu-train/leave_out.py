#!/usr/bin/env python3
# Copyright 2026 Iblis Lin <iblis@apache.org>
# SPDX-License-Identifier: Apache-2.0
"""r8.1 (#293): takes rows out of a training list before anything is made from it, those that hold a judged sentence.

  leave_out.py --mix MIX --checks FILE --out MIX2

FILE has one `row_prompts.check_of` for each line, a digest of sound and text, so the file tells nothing. A digest that
fits no row is an error: the file was made for another list. No copy of a sound that goes may stay. Prints counts only.
"""
import argparse
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from build_train_mix_r4 import read_jsonl, write_jsonl  # noqa: E402
from row_prompts import check_of  # noqa: E402


def leave_out(rows, checks):
    found = [check_of(r) for r in rows]
    if not checks or checks - set(found):
        raise SystemExit(f"{len(checks - set(found))} of {len(checks)} digests fit no row: made for another list")
    out = [r for r, c in zip(rows, found) if c not in checks]
    if {r["audio"] for r in out} & {r["audio"] for r, c in zip(rows, found) if c in checks}:
        raise SystemExit("a copy of a sound that goes would stay")
    return out


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--mix", required=True)
    ap.add_argument("--checks", required=True)
    ap.add_argument("--out", required=True)
    a = ap.parse_args(argv)
    rows = read_jsonl(a.mix)
    with open(a.checks, encoding="utf-8") as f:
        out = leave_out(rows, set(f.read().split()))
    write_jsonl(a.out, out)
    print(f"left out {len(rows) - len(out)} of {len(rows)} rows")
    return 0


if __name__ == "__main__":
    sys.exit(main())
