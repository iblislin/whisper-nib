#!/usr/bin/env python3
# Copyright 2026 Iblis Lin <iblis@apache.org>
# SPDX-License-Identifier: Apache-2.0
"""Is anything of an evaluation list already in a finished training mix? Run it before a measurement (#261).

build_train_mix_r6.py keeps the evaluation sets it is GIVEN out of a mix. A set that is chosen after the
mix was built was never given to it, and the name of a public split says nothing: one release's dev or
test clips can be another release's train clips. This compares clip by clip:

  id    the file name without folder and extension ("id" of an evaluation row, else its "audio")
  text  the sentence, letters and digits only, in one script: it is a whole row of the mix, or, with 6
        characters or more, a part of a longer row, or it shares 20 characters in a row with one
        (the rule is in text_overlap.py)

    check_eval_against_mix.py --mix train_mix.jsonl --eval list.jsonl [--eval other.jsonl]

One evaluation row is one clip with "text" and "id" or "audio". For an input joined from several clips,
give one row for each clip. Before anything is counted, rows planted from the mix itself must be found.

What it does NOT find:
  - the same sound under another name (build_train_mix_r6.py and build_joined_rows.py compare the sound);
  - a sentence of fewer than 6 characters inside a longer row;
  - a sentence with one character changed, unless 20 in a row are still the same;
  - a text that stands only in a prompt of the training, and the same speaker.
A hit is not always a leak: some sentences are said by everybody. Read the hits of a public set.

Exit status: 0 nothing found, 1 something of a list is in the mix, 2 the check could not be made.
Prints counts only, never a text or a file name.
"""
import argparse
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import text_overlap  # noqa: E402
from build_train_mix_r4 import read_jsonl  # noqa: E402
from build_train_mix_r6 import clip_id  # noqa: E402


def keys(row):
    """(id, plain sentence) of a row; an empty string where the row has nothing to compare."""
    name = str(row.get("id") or row.get("audio") or "")
    return clip_id(name) if name else "", text_overlap.plain(row.get("text") or "")


class Mix:
    def __init__(self, rows):
        pairs = [keys(row) for row in rows]
        self.ids = {name for name, _ in pairs if name}
        self.texts = text_overlap.Texts(text for _, text in pairs)
        if not self.ids or not self.texts.all:
            raise ValueError("the mix has no clip names or no texts")

    def count(self, rows):
        """by_text: a whole row is the same; inside: only a part of a longer row is."""
        out = dict(rows=len(rows), by_id=0, by_text=0, inside=0, either=0)
        for row in rows:
            name, text = keys(row)
            by_id, found = name in self.ids, self.texts.holding(text)
            out["by_id"] += by_id
            out["by_text"] += text in found
            out["inside"] += bool(found) and text not in found
            out["either"] += by_id or bool(found)
        return out

    def control(self):
        """A row of the mix, written another way, must be found by each rule alone; a made-up one must not."""
        name, text = min(self.ids), min(self.texts.all)
        planted = [({"audio": f"/elsewhere/{name}.flac", "text": "planted control 0"}, (1, 0, 0)),
                   ({"id": "planted-control-0", "text": f"，{text.upper()}！"}, (0, 1, 0)),
                   ({"id": "planted-control-0", "text": "planted control 0"}, (0, 0, 0))]
        part = max(self.texts.all, key=lambda t: (len(t), t))[1:]
        if len(part) >= text_overlap.SENTENCE and part not in self.texts.all:
            planted.append(({"id": "planted-control-0", "text": part}, (0, 0, 1)))
        for row, want in planted:
            got = self.count([row])
            if (got["by_id"], got["by_text"], got["inside"]) != want:
                raise ValueError("positive control failed: a planted row was not judged right")


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--mix", action="append", required=True, help="a training mix (JSONL); repeatable")
    ap.add_argument("--eval", action="append", required=True, help="an evaluation list (JSONL); repeatable")
    args = ap.parse_args(argv)
    try:
        mix = Mix([row for path in args.mix for row in read_jsonl(path)])
        mix.control()
        found = 0
        for number, path in enumerate(args.eval, 1):
            rows = read_jsonl(path)
            if not rows:
                raise ValueError(f"evaluation list {number} is empty")
            if any("" in keys(row) for row in rows):
                raise ValueError(f"evaluation list {number} has a row without text, or without id and audio")
            c = mix.count(rows)
            print(f"evaluation list {number}: {c['rows']} rows; in the mix by id {c['by_id']}, "
                  f"by text {c['by_text']}, inside a longer row {c['inside']}, by either {c['either']}")
            found += c["either"]
    except (OSError, ValueError, ImportError) as e:
        print(f"the check could not be made: {e}", file=sys.stderr)
        return 2
    return 1 if found else 0


if __name__ == "__main__":
    sys.exit(main())
