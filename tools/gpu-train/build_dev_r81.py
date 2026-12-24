#!/usr/bin/env python3
# Copyright 2026 Iblis Lin <iblis@apache.org>
# SPDX-License-Identifier: Apache-2.0
"""r8.1 (#293): the set that picks the checkpoint, no longer Common Voice alone.

  cv        the first 288 of the 300 Common Voice dev clips that every round since r3.2 used
  lecture   192 single clips of NTUML2021's training split that are not in the training list (English among Chinese)
  long      32 passages of 15 to 28 s: lecture clips in a row, none of them in the training list, with the
            true time stamps of every clip

Every clip stands twice: `prompt` none, and `prompt` some (row_prompts.py draws one). The parts are whole
batches of 16, so the trainer can print each part's loss. No text of a judging set is taken. A
clip's text is no label of the training list, and it stands in no training prompt either: row_prompts.py gets this set as a judged one.
Prints counts only.
"""
import argparse
import json
import os
import random
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import lecture_case  # noqa: E402
from build_joined_rows import SR, join_parts  # noqa: E402
from build_train_mix_r4 import read_jsonl, write_jsonl  # noqa: E402
from clean_labels import clean_cjk_spacing  # noqa: E402
from label_norm_r31 import normalise_label  # noqa: E402
from one_form import names_right, one_form  # noqa: E402

CV, LECTURE, LONG = 288, 192, 32
MIN_S, MAX_S = 15.0, 28.0


def runs(free, seconds):
    """Every way to lay clips of one lecture in a row to MIN_S..MAX_S, all of them free: {lecture: [[numbers]]}"""
    out = {}
    for lecture, numbers in free.items():
        numbers = sorted(numbers)
        for i, first in enumerate(numbers):
            row, total = [], 0.0
            for n in numbers[i:]:
                if row and n != row[-1] + 1 or total + seconds[lecture, n] > MAX_S:
                    break
                row.append(n)
                total += seconds[lecture, n]
            if total >= MIN_S and len(row) >= 2:
                out.setdefault(lecture, []).append(row)
    return out


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--dev", required=True, help="the 300 Common Voice dev rows")
    ap.add_argument("--mix", required=True)
    ap.add_argument("--lectures", required=True, help="manifest of NTUML2021's whole training split")
    ap.add_argument("--judged", required=True, nargs="+", help="manifests of the judging sets")
    ap.add_argument("--forbidden", nargs="*", default=[], help="JSON with `said` and `decoy`: no clip with a name that judges the model")
    ap.add_argument("--by-sentence", required=True)
    ap.add_argument("--table", required=True)
    ap.add_argument("--seed", type=int, default=0)
    ap.add_argument("--wav-dir", required=True)
    ap.add_argument("--out", required=True)
    a = ap.parse_args(argv)
    import numpy as np
    import soundfile as sf
    from row_prompts import letters, names_kept_out
    rng, tables = random.Random(a.seed), lecture_case.Tables(a.by_sentence, a.table)
    mix = read_jsonl(a.mix)
    taken = {lecture_case.clip_of(r["audio"]) for r in mix if r["src"] == "ntuml"}
    texts = {letters(r["text"]) for r in mix} | {letters(r["text"]) for path in a.judged for r in read_jsonl(path) if r.get("text")}
    root, clips = os.path.dirname(os.path.abspath(a.lectures)), {}
    for r in read_jsonl(a.lectures):
        clip = lecture_case.clip_of(r["audio"])
        text = names_right(one_form(normalise_label(tables.write(clean_cjk_spacing(r["text"].strip()), clip, letters=True))))
        if clip not in taken and text and letters(text) not in texts:
            clips[clip] = dict(audio=os.path.join(root, r["audio"]), text=text, duration=r["duration"])
    free = {}
    for lecture, n in clips:
        free.setdefault(lecture, []).append(n)
    names = [letters(w) for w in names_kept_out(a.forbidden)]
    rows = [dict(audio=r["audio"], text=one_form(r["text"]), duration=r["duration"], src="cv17", part="cv") for r in read_jsonl(a.dev)
            if not any(w in letters(r["text"]) for w in names)][:CV]
    clips = {c: v for c, v in clips.items() if not any(w in letters(v["text"]) for w in names)}
    free = {lecture: [n for n in numbers if (lecture, n) in clips] for lecture, numbers in free.items()}
    os.makedirs(a.wav_dir, exist_ok=True)
    found, used, long = runs(free, {c: v["duration"] for c, v in clips.items()}), set(), []
    order = [(lecture, r) for lecture in sorted(found) for r in found[lecture]]
    rng.shuffle(order)
    for lecture, run in order:
        if len(long) == LONG:
            break
        if used & {(lecture, n) for n in run}:
            continue
        used |= {(lecture, n) for n in run}
        sound = [sf.read(clips[lecture, n]["audio"], dtype="int16") for n in run]
        assert all(rate == SR and x.ndim == 1 for x, rate in sound)
        path = os.path.join(a.wav_dir, f"dev-long-{len(long):02d}.flac")
        sf.write(path, np.concatenate([x for x, _ in sound]), SR, subtype="PCM_16")
        ends = np.cumsum([len(x) for x, _ in sound]) / SR
        parts = join_parts([clips[lecture, n]["text"] for n in run], spaced=True)
        long.append(dict(audio=path, text="".join(parts), duration=round(float(ends[-1]), 3), src="joined", joined_from="ntuml",
                         pieces=len(run), first_audio=clips[lecture, run[0]]["audio"], part="long",
                         segments=[[round(float(s), 3), round(float(e), 3), t] for s, e, t in zip([0.0, *ends], ends, parts)]))
    singles = sorted(set(clips) - used)
    rng.shuffle(singles)
    latin = [c for c in singles if any(ch.isascii() and ch.isalpha() for ch in clips[c]["text"])]
    plain = [c for c in singles if c not in set(latin)]
    rows += [dict(clips[c], src="ntuml", part="lecture") for c in latin[:LECTURE // 2] + plain[:LECTURE - LECTURE // 2]]
    rows += long
    want = {"cv": CV, "lecture": LECTURE, "long": LONG}
    have = {p: sum(r["part"] == p for r in rows) for p in want}
    if have != want:
        raise SystemExit(f"not enough clips: {have}")
    write_jsonl(a.out, [dict(r, prompt=p) for part in want for p in ("none", "some") for r in rows if r["part"] == part])
    print(json.dumps({"rows": 2 * len(rows), "clips": have, "minutes": round(sum(r["duration"] for r in rows) / 60, 1),
                      "free lecture clips": len(clips), "long passages to choose from": len(order)}))
    return 0


if __name__ == "__main__":
    sys.exit(main())
