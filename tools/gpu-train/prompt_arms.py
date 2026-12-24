#!/usr/bin/env python3
# Copyright 2026 Iblis Lin <iblis@apache.org>
# SPDX-License-Identifier: Apache-2.0
"""The three arms of the probes from the stock model (#292): the same rows, passes and time stamps, only other prompts.

  prompt_arms.py --mix MIX --mixed D.jsonl --helping B.jsonl --none A.jsonl [--steps 1200]

D is the side file of the list itself, B the same draw with `row_prompts.py --lists helping --texts helping`; A is written here: no prompt at all.
Refuses when a line of B or A is about another row, pass or time-stamp mode than D's, when a prompt of B does not help, or when B has lost one
of D's that does. Then tells, for the rows that the first STEPS steps read (seed 0, 32 rows a step), how much is learnt beside which prompt.
Prints counts and digests only.
"""
import argparse
import collections
import hashlib
import json
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from build_train_mix_r4 import read_jsonl  # noqa: E402
from row_prompts import check_of  # noqa: E402

COMMON = ("row", "use", "check", "ts")
HELPS = ("real", "shared")


def without_prompt(x):
    return {k: x[k] for k in COMMON} | {"kind": "none"}


def common(lines):
    """A digest of what must be equal in all arms."""
    out = hashlib.sha256()
    for x in lines:
        out.update(json.dumps([x[k] for k in COMMON]).encode())
    return out.hexdigest()


def check(mixed, helping):
    """Raises on the first line of B that is not D's with the useless part taken out."""
    if len(mixed) != len(helping):
        raise SystemExit(f"{len(mixed)} lines and {len(helping)}")
    for n, (d, b) in enumerate(zip(mixed, helping)):
        why = None
        if any(d[k] != b[k] for k in COMMON):
            why = "another row, pass or time-stamp mode"
        elif b.get("list") and not b.get("said") or "text" in b and b["text_kind"] not in HELPS:
            why = "a prompt that does not help"
        elif d.get("said") and b.get("list") != d["list"] or b.get("list") and not d.get("said"):
            why = "another list"
        elif d.get("text_kind") in HELPS and "text" not in b:
            why = "a text that helps is missing"
        elif b.get("text_kind") in HELPS and "text" not in d:
            why = "a text from nowhere"
        elif (b["kind"] == "none") != ("ids" not in b):
            why = "kind and tokens do not agree"
        if why:
            raise SystemExit(f"line {n + 1}: {why}")


def beside(lines, order, tokens):
    """{what stands before the label: (rows, label tokens)} over the rows that are read."""
    first, out = {x["row"]: x for x in lines if x["use"] == 0}, collections.defaultdict(lambda: [0, 0])
    for i in order:
        x = first[i]
        helps, useless = bool(x.get("said")) or x.get("text_kind") in HELPS, "list" in x and not x["said"] or x.get("text_kind") == "other"
        for what in ("no prompt",) if x["kind"] == "none" else ["a prompt that helps"] * helps + ["a useless prompt"] * useless:
            out[what][0] += 1
            out[what][1] += tokens[i]
    return {k: tuple(v) for k, v in out.items()}


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    for name in ("mix", "mixed", "helping", "none"):
        ap.add_argument(f"--{name}", required=True)
    ap.add_argument("--steps", type=int, default=1200)
    ap.add_argument("--base-model", default="openai/whisper-large-v3-turbo")
    a = ap.parse_args(argv)
    from resumable_train import EpochSampler
    from transformers import WhisperTokenizerFast
    rows, mixed, helping = read_jsonl(a.mix), read_jsonl(a.mixed), read_jsonl(a.helping)
    if any(x["check"] != check_of(rows[x["row"]]) for x in mixed) or len(mixed) % len(rows):
        raise SystemExit(f"{a.mixed}: made for another list")
    check(mixed, helping)
    none = [without_prompt(x) for x in mixed]
    with os.fdopen(os.open(a.none + ".part", os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600), "w", encoding="utf-8") as f:
        f.writelines(json.dumps(x, ensure_ascii=False) + "\n" for x in none)
    os.replace(a.none + ".part", a.none)
    digests = {k: common(v) for k, v in (("D", mixed), ("B", helping), ("A", none))}
    if len(set(digests.values())) != 1:
        raise SystemExit(f"rows, passes or time stamps differ: {digests}")
    tokenizer = WhisperTokenizerFast.from_pretrained(a.base_model)
    order = list(EpochSampler(len(rows), 0))[:32 * a.steps]
    tokens = {i: len(tokenizer.encode(rows[i]["text"], add_special_tokens=False)) + 1 for i in order}
    print(f"SAME ROWS, PASSES AND TIME STAMPS in A, B and D: {len(mixed)} lines, sha256 {digests['D']}")
    print(f"the first {a.steps} steps read {len(order)} of {len(rows)} rows, {sum(tokens.values())} tokens to learn")
    for arm, lines in (("A", none), ("B", helping), ("D", mixed)):
        kinds = collections.Counter(x["kind"] for x in lines)
        print(f"{arm}: all lines {dict(kinds)}; read (rows, tokens) {beside(lines, order, tokens)}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
