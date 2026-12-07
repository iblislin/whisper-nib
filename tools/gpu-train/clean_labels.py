#!/usr/bin/env python3
# Copyright 2026 Iblis Lin <iblis@apache.org>
# SPDX-License-Identifier: Apache-2.0
"""Round-2 label cleaner: the round-1 defect.

NTUML2021's own transcripts are character-spaced ("字 字 字" -- a space
between every CJK character), and round 1 trained on them verbatim, so the
pilot learned to emit spaced characters (187/300 hypotheses on NTUML2021 vs
turbo's 3/300 -- see docs/PLAN-breeze-turbo-pilot.md's "Post-run audit"). CER
strips ALL whitespace before comparing, so the CER table was completely
blind to this; it only surfaced when the model was run on a real recording.

Fix: for EVERY training/dev label, remove whitespace that sits between two
CJK characters (or between a CJK character and CJK punctuation), while
KEEPING spaces between Latin/ASCII words and at CJK<->Latin boundaries --
"用 Docker 跑" and "GitLab 的 MR" must be left untouched, since those spaces
are meaningful word boundaries, not transcription artefacts.

Implementation: a single re.sub pass using zero-width lookbehind/lookahead,
so overlapping runs like "字 字 字" collapse correctly in one call (each
space is matched independently against the ORIGINAL string's neighbouring
characters, so removing one space cannot make a later match spuriously
succeed or fail -- verified by _selftest case 1, which has two spaces in a
row of three all-CJK characters).
"""
import argparse
import json
import re
import sys

# CJK Unified Ideographs (+ Ext-A) and CJK compatibility ideographs, plus the
# small "iteration mark" / numeral punctuation that behaves like an ideograph
# for spacing purposes.
_CJK_CHAR = r"㐀-䶿一-鿿豈-﫿々〆〡-〩"
# CJK symbols/punctuation block, full-width forms (includes full-width
# ，。：；？！（）等), plus a handful of common marks outside those two
# blocks (curly quotes, ellipsis, em dash, middle dot).
_CJK_PUNCT = r"　-〿＀-￯‘’“”…—·"
_CJK_ADJACENT = _CJK_CHAR + _CJK_PUNCT

_CJK_SPACE_CJK_RE = re.compile(
    f"(?<=[{_CJK_ADJACENT}])\\s+(?=[{_CJK_ADJACENT}])"
)


def clean_cjk_spacing(text: str) -> str:
    """Remove whitespace runs that sit between two CJK-adjacent characters
    (ideograph or CJK punctuation on BOTH sides). A space with a Latin/ASCII
    character on either side is left alone."""
    if text is None:
        return text
    return _CJK_SPACE_CJK_RE.sub("", text)


def has_cjk_space_cjk(text: str) -> bool:
    """True if `text` still contains at least one CJK-space-CJK sequence."""
    if not text:
        return False
    return _CJK_SPACE_CJK_RE.search(text) is not None


def corpus_spaced_share(texts) -> dict:
    """Share of texts (utterances) that contain >=1 CJK-space-CJK sequence --
    a per-utterance flag, not a per-character rate (what both the spacing
    metric and the label-cleaning check want: "does this hypothesis/label
    still look spaced", not "how many spaces does it have")."""
    n = 0
    n_spaced = 0
    for t in texts:
        n += 1
        if has_cjk_space_cjk(t):
            n_spaced += 1
    share = (n_spaced / n) if n else 0.0
    return {"n": n, "n_spaced": n_spaced, "share": share}


_SELFTEST_CASES = [
    # (input, expected_output, note)
    ("這 是 測 試", "這是測試",
     "every gap is CJK-CJK -> all spaces removed (basic case)"),
    ("用 Docker 跑", "用 Docker 跑",
     "both gaps are CJK<->Latin -> unchanged (basic case)"),
    ("GitLab 的 MR", "GitLab 的 MR",
     "both gaps are Latin<->CJK -> unchanged (basic case)"),
    ("你好 ，世 界", "你好，世界",
     "CJK<->CJK-punctuation gap ('好 ，') and CJK<->CJK gap ('，世'... "
     "here across 'world' 世) both collapse -- also exercises two adjacent "
     "spaces in a three-token run, same shape as 字 字 字"),
    ("hello world", "hello world",
     "pure Latin, no CJK anywhere -> unchanged"),
]


def _run_selftest() -> bool:
    print("Running clean_labels.py self-test (5 hand-made strings)...\n")
    all_ok = True
    for text, expected, note in _SELFTEST_CASES:
        got = clean_cjk_spacing(text)
        ok = got == expected
        all_ok = all_ok and ok
        status = "OK" if ok else "FAIL"
        print(f"[{status}] {text!r} -> {got!r} (expected {expected!r})")
        print(f"       note: {note}\n")
    # has_cjk_space_cjk must be False on every cleaned output.
    for _, expected, _ in _SELFTEST_CASES:
        still_spaced = has_cjk_space_cjk(expected)
        ok = not still_spaced
        all_ok = all_ok and ok
        print(f"[{'OK' if ok else 'FAIL'}] has_cjk_space_cjk({expected!r}) == False")
    print("ALL CLEAN_LABELS SELFTEST CASES PASSED" if all_ok else "CLEAN_LABELS SELFTEST FAILURE")
    return all_ok


def main():
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--selftest", action="store_true")
    ap.add_argument("--check-jsonl", default=None,
                     help="report the CJK-space-CJK share of the 'text' field in this jsonl "
                          "file (read-only, does not clean/rewrite anything) -- used to verify "
                          "a mix file is fully clean (share must be 0.0)")
    ap.add_argument("--label", default="")
    args = ap.parse_args()

    if args.selftest:
        sys.exit(0 if _run_selftest() else 1)

    if not args.check_jsonl:
        ap.error("--check-jsonl is required unless --selftest")

    texts = []
    with open(args.check_jsonl, encoding="utf-8") as f:
        for line in f:
            line = line.strip()
            if not line:
                continue
            d = json.loads(line)
            texts.append(d.get("text", ""))
    result = corpus_spaced_share(texts)
    result["label"] = args.label
    print(json.dumps(result, ensure_ascii=False))


if __name__ == "__main__":
    main()
