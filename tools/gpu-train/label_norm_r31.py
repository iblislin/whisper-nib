#!/usr/bin/env python3
# Copyright 2026 Iblis Lin <iblis@apache.org>
# SPDX-License-Identifier: Apache-2.0
"""Round 3.1 label normalisation + the hard gate that proves it worked.

Why: round 3 emitted U+FFFD (a few percent of real dictations) and runs of
doubled punctuation (the CJK comma/full stop/question mark doubled up). The
training labels themselves carried the same artefacts (full-width
exclamation marks on ~3 % of rows, runs of marks on a handful, ...), so the
model learned them.

normalise_label() is applied to EVERY training and dev label AFTER round 3's
CJK-space cleaning (clean_labels.clean_cjk_spacing), in this order:
  1. map the full-width exclamation mark to U+3002 (ideographic full stop)
     and the ASCII exclamation mark to an ASCII full stop;
  2. delete U+FFFD;
  3. collapse any run of >= 2 marks from the set  ，。：；！？、,:;!?  to its
     LAST mark.
After step 1 no exclamation marks remain, so the gate below (which counts
the full-width one) can only fail through a bug in this function.
"""
import argparse
import json
import re
import sys

FFFD = "�"
MARKS = "，。：；！？、,:;!?"
MARK_RUN_RE = re.compile("[" + re.escape(MARKS) + "]{2,}")
FULLWIDTH_EXCL = "！"


def normalise_label(text: str) -> str:
    if text is None:
        return text
    text = text.replace("！", "。").replace("!", ".")
    text = text.replace(FFFD, "")
    text = MARK_RUN_RE.sub(lambda m: m.group(0)[-1], text)
    return text


def count_defects(texts):
    """Counts over a list of labels: labels containing U+FFFD, labels with a
    doubled-mark run, labels containing the full-width exclamation mark.
    The ASCII exclamation mark count is informational only."""
    n = 0
    fffd = run = excl = ascii_excl = 0
    for t in texts:
        n += 1
        if FFFD in t:
            fffd += 1
        if MARK_RUN_RE.search(t):
            run += 1
        if FULLWIDTH_EXCL in t:
            excl += 1
        if "!" in t:
            ascii_excl += 1
    return {
        "n": n,
        "labels_with_fffd": fffd,
        "labels_with_doubled_mark_run": run,
        "labels_with_fullwidth_exclamation": excl,
        "labels_with_ascii_exclamation_info_only": ascii_excl,
    }


def gate_ok(counts) -> bool:
    return (counts["labels_with_fffd"] == 0
            and counts["labels_with_doubled_mark_run"] == 0
            and counts["labels_with_fullwidth_exclamation"] == 0)


_CASES = [
    ("太好了！", "太好了。"),
    ("好!", "好."),
    ("好！！！", "好。"),
    ("好，，嗎？？", "好，嗎？"),
    ("好，。", "好。"),
    ("好�嗎", "好嗎"),
    ("好，�，嗎", "好，嗎"),
    ("3.5 與 10:30", "3.5 與 10:30"),
    ("什麼?!", "什麼?."),
    ("一，二，三。", "一，二，三。"),
    ("", ""),
]


def _selftest():
    ok = True
    for src, want in _CASES:
        got = normalise_label(src)
        good = got == want
        ok = ok and good
        print(f"[{'OK' if good else 'FAIL'}] {src!r} -> {got!r} (want {want!r})")
        # idempotent and gate-clean
        again = normalise_label(got)
        if again != got:
            ok = False
            print(f"[FAIL] not idempotent: {got!r} -> {again!r}")
        if not gate_ok(count_defects([got])):
            ok = False
            print(f"[FAIL] gate fails on normalised {got!r}")
    print("ALL LABEL_NORM SELFTEST CASES PASSED" if ok else "LABEL_NORM SELFTEST FAILURE")
    return ok


def main():
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--selftest", action="store_true")
    ap.add_argument("--check-jsonl", default=None,
                    help="print the three defect counts for the 'text' field of this jsonl")
    ap.add_argument("--label", default="")
    args = ap.parse_args()
    if args.selftest:
        sys.exit(0 if _selftest() else 1)
    if not args.check_jsonl:
        ap.error("--check-jsonl is required unless --selftest")
    texts = []
    with open(args.check_jsonl, encoding="utf-8") as f:
        for line in f:
            line = line.strip()
            if line:
                texts.append(json.loads(line).get("text", ""))
    res = count_defects(texts)
    res["label"] = args.label
    res["gate_ok"] = gate_ok(res)
    print(json.dumps(res, ensure_ascii=False))


if __name__ == "__main__":
    main()
