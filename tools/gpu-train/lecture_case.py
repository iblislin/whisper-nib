#!/usr/bin/env python3
# Copyright 2026 Iblis Lin <iblis@apache.org>
# SPDX-License-Identifier: Apache-2.0
"""r8.1 (#293): the English of the lecture labels with its true capitals.

NTUML2021 writes all English in lower case, and it is almost the only English in the mix, so the models
learnt to write "bert" and "gan". Two tables, made by readers, say how a phrase is written:

  --by-sentence   TSV: lecture/clip, phrase, new form, verdict, why        (looked up first)
  --table         TSV: phrase, new form, kind, verdict[, form with other letters]

Step A changes case only: an entry counts when its verdict is `sure`; a phrase that is `unsure` or `depends`
stays as it is and is counted. lower(new) == lower(old) is asserted for every row. Step B (--letters) also
replaces the few phrases that have a fifth column (misspelt words, "cycle gan"); what it changed is listed by phrase.

A phrase is a run of Latin words, as in the tables (PHRASE). Rows of other sources are never touched.
Prints counts and phrases of the public lectures only.

  lecture_case.py --mix MIX --by-sentence T1 --table T2 [--letters] --out MIX2 --summary S.json
"""
import argparse
import collections
import json
import os
import re
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from build_train_mix_r4 import read_jsonl, write_jsonl  # noqa: E402

PHRASE = re.compile(r"[A-Za-z][A-Za-z0-9'\-]*(?: +[A-Za-z0-9][A-Za-z0-9'\-]*)*")
CLIP = re.compile(r"\d+_clips_(.+?)-clips_(\d+)-.*")


def clip_of(audio):
    """(lecture, number) of an NTUML2021 file name: 00012_clips_week5_3-clips_547-week5_3.wav.wav"""
    found = CLIP.fullmatch(os.path.basename(audio))
    if not found:
        raise SystemExit("an NTUML2021 file name does not say its lecture and number")
    return found[1], int(found[2])


def _tsv(path):
    with open(path, encoding="utf-8") as f:
        return [line.rstrip("\n").split("\t") for line in f if line.strip()]


class Tables:
    def __init__(self, by_sentence, table):
        self.sentence, self.phrase, self.letters = {}, {}, {}
        for where, old, new, verdict, *_ in _tsv(by_sentence):
            lecture, number = where.rsplit("/", 1)
            self.sentence[lecture, int(number), old] = (new, verdict)
        for old, new, _kind, verdict, *other in _tsv(table):
            self.phrase[old] = (new, verdict)
            if other and other[0].strip():
                self.letters[old] = other[0].strip()
        for (*_, old), (new, _) in list(self.sentence.items()) + [((k,), v) for k, v in self.phrase.items()]:
            if new.lower() != old.lower():
                raise SystemExit(f"a table changes letters where it may only change case: {old!r}")

    def write(self, text, clip, letters=False, counts=None):
        """`text` of the lecture clip `clip` in its new form. counts: a Counter for (what, phrase)."""
        counts = collections.Counter() if counts is None else counts

        def one(match):
            old = match[0].rstrip("'-")
            rest = match[0][len(old):]
            if letters and old in self.letters:
                counts["letters", old] += 1
                return self.letters[old] + rest
            new, verdict = self.sentence.get((*clip, old), (None, None))
            if new is None:
                new, verdict = self.phrase.get(old, (old, "not in the tables"))
            if verdict != "sure":
                counts[verdict, old] += 1
                return old + rest
            counts["case" if new != old else "right as it is", old] += 1
            return new + rest
        return PHRASE.sub(one, text)


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--mix", required=True)
    ap.add_argument("--by-sentence", required=True)
    ap.add_argument("--table", required=True)
    ap.add_argument("--letters", action="store_true", help="step B: also the phrases with other letters")
    ap.add_argument("--out", required=True)
    ap.add_argument("--summary", required=True)
    a = ap.parse_args(argv)
    tables, rows = Tables(a.by_sentence, a.table), read_jsonl(a.mix)
    if any(r["src"] == "joined" for r in rows):
        raise SystemExit("joined rows are made from the rows that this step has written, not the other way round")
    case, letters, changed, by_letters = collections.Counter(), collections.Counter(), 0, []
    for r in rows:
        if r["src"] != "ntuml":
            continue
        clip = clip_of(r["audio"])
        new = tables.write(r["text"], clip, counts=case)
        if new.lower() != r["text"].lower():
            raise SystemExit("step A changed more than the case")
        if a.letters:
            other = tables.write(r["text"], clip, letters=True, counts=letters)
            if other != new:
                by_letters.append((f"{clip[0]}/{clip[1]:04d}", new, other))
                new = other
        changed += new != r["text"]
        r["text"] = new
    write_jsonl(a.out, rows)
    out = {"rows": len(rows), "lecture_rows": sum(r["src"] == "ntuml" for r in rows), "rows_changed": changed}
    for what in sorted({k[0] for k in case}):
        out[what] = {"places": sum(n for (w, _), n in case.items() if w == what),
                     "phrases": sum(w == what for w, _ in case)}
    out["left small"] = {w: sorted(((p, n) for (v, p), n in case.items() if v == w), key=lambda x: (-x[1], x[0]))
                         for w in ("unsure", "depends", "not in the tables")}
    out["letters changed"] = by_letters
    with open(a.summary, "w", encoding="utf-8") as f:
        json.dump(out, f, ensure_ascii=False, indent=1)
    print(json.dumps({k: v for k, v in out.items() if k not in ("left small", "letters changed")}, indent=1),
          f"\nrows with other letters: {len(by_letters)}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
