#!/usr/bin/env python3
# Copyright 2026 Iblis Lin <iblis@apache.org>
# SPDX-License-Identifier: Apache-2.0
"""Build the r6 training mix (#111), the same file for arm A and arm B. Real speech only:

  ntuml, cv17   the public rows of the large-v3 teacher's mix (--base-mix; build_train_mix_real.py's
                output), in their order. Its user rows are dropped: the user set is given anew
  cv25          Common Voice 25 zh-TW clips on which two teachers agree (--cv25-agreed, #70), minus
                CV 25's own dev and test splits and the clips cv17 already has (those keep their human
                label, one copy)
  user          the user's own labelled clips, --user-copies times; --user-dir can be repeated, a
                later one is appended at the end and leaves every earlier row as it was

Held-out data. Unlike the teacher's mix, a row is dropped when it touches an evaluation set, and the
finished mix is then checked again and must give 0 everywhere:

  --heldout-cv M    (the FULL Common Voice test split, not only the clips evaluated) by clip id, by
                    sentence (letters and digits only, so punctuation does not hide a match), by
                    speaker and by decoded audio
  --heldout M ROOT  (any other evaluation set) by sentence and by decoded audio
  --dev             by clip id, sentence and decoded audio (speakers overlap, as for the teacher)

Speakers come from Common Voice's own client_id in --cv25-tsv-dir: the published cv17 manifests carry
renumbered speakers. A cv row whose speaker is unknown is an error, not a pass. Audio is compared as
sha256 over the decoded 16-bit samples, so a FLAC and a WAV of the same clip are equal. Before anything
is trusted, every check is run on a row planted from the held-out data and must find it.

Prints counts only, never a text, a file name or a speaker.
"""
import argparse
import collections
import csv
import hashlib
import json
import multiprocessing
import os
import sys
import unicodedata

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from build_train_mix_r4 import read_jsonl, read_user_rows, write_jsonl  # noqa: E402
from clean_labels import clean_cjk_spacing  # noqa: E402
from label_norm_r31 import count_defects, gate_ok, normalise_label  # noqa: E402
from pcm16 import read_pcm16  # noqa: E402

MAX_SECONDS = 30.0
EFFECTIVE_BATCH = 32
csv.field_size_limit(10 ** 7)


def label(text):
    return normalise_label(clean_cjk_spacing((text or "").strip()))


def sentence_key(text):
    """What two sentences are compared on: NFKC, lower case, letters and digits only."""
    folded = unicodedata.normalize("NFKC", text or "").lower()
    return "".join(ch for ch in folded if unicodedata.category(ch)[0] in "LN")


def clip_id(path):
    return os.path.basename(path).rsplit(".", 1)[0]


def audio_digest(path):
    """sha256 of the decoded samples (16-bit, first channel) at 16 kHz; None when the file cannot be
    read. A clip at another rate (a recording kept in its original quality, #247) counts as the 16 kHz
    mono sound the app gives a model, so it equals its own 16 kHz copy; that needs the checkout's
    src/whisperwriter/audio_clip.py, and without it such a clip stops the build."""
    try:
        data, rate = read_pcm16(path, always_2d=True)
    except (RuntimeError, OSError):
        return None
    if rate != 16000:
        src = os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "..", "src")
        if src not in sys.path:
            sys.path.append(src)
        from whisperwriter import audio_clip
        return hashlib.sha256(audio_clip.read_model(path).tobytes()).hexdigest()
    return hashlib.sha256(data[:, 0].tobytes()).hexdigest()


def audio_digests(paths, workers):
    paths = list(dict.fromkeys(paths))
    if workers <= 1:
        found = map(audio_digest, paths)
        return dict(zip(paths, found))
    with multiprocessing.Pool(workers) as pool:
        return dict(zip(paths, pool.imap(audio_digest, paths, chunksize=64)))


def read_speakers(tsv_dir):
    """clip id -> client_id, from every split file that is there."""
    out = {}
    for name in ("validated", "other", "invalidated"):
        path = os.path.join(tsv_dir, f"{name}.tsv")
        if os.path.isfile(path):
            with open(path, encoding="utf-8", newline="") as f:
                for row in csv.DictReader(f, delimiter="\t", quoting=csv.QUOTE_NONE):
                    out[clip_id(row["path"])] = row["client_id"]
    return out


class HeldOut:
    """What the training rows must not touch. `hits(row, digest)` names every rule a row breaks."""

    def __init__(self):
        self.ids, self.sentences, self.speakers, self.audio = set(), set(), set(), set()

    def add(self, rows, digests, *, speakers=None, ids=False):
        for r in rows:
            key = sentence_key(r["text"])
            if key:
                self.sentences.add(key)
            digest = digests[r["audio"]]
            if digest is None:
                raise SystemExit("a held-out clip cannot be read: the audio check would be incomplete")
            self.audio.add(digest)
            if ids:
                self.ids.add(clip_id(r["audio"]))
            if speakers is not None:
                speaker = speakers.get(clip_id(r["audio"]))
                if speaker is None:
                    raise SystemExit("a held-out Common Voice clip has no speaker in the TSV files")
                self.speakers.add(speaker)

    def hits(self, row, digest, speaker=None, texts=()):
        out = set()
        if clip_id(row["audio"]) in self.ids:
            out.add("id")
        if any(sentence_key(t) in self.sentences for t in (row["text"], *texts)):
            out.add("sentence")
        if speaker is not None and speaker in self.speakers:
            out.add("speaker")
        if digest in self.audio:
            out.add("audio")
        return out


def positive_control(held, sample, digest, speaker):
    """Every rule must fire on a row that breaks only that rule; none may fire on a clean row."""
    clean = {"audio": "/planted/none.wav", "text": "planted control sentence 0"}
    planted = {"id": (dict(clean, audio=f"/elsewhere/{clip_id(sample['audio'])}.flac"), "x", None),
               "sentence": (dict(clean, text="，" + sample["text"] + "！"), "x", None),
               "speaker": (clean, "x", speaker),
               "audio": (clean, digest, None)}
    found = {}
    for rule, (row, d, s) in planted.items():
        if rule == "id" and not held.ids or rule == "speaker" and not held.speakers:
            continue
        if held.hits(row, d, s) != {rule}:
            raise SystemExit(f"positive control FAILED: the {rule} check did not find its planted row")
        found[rule] = 1
    if held.hits(clean, "x", "nobody"):
        raise SystemExit("positive control FAILED: a clean row was reported")
    return found


def hours(rows):
    return round(sum(r["duration"] for r in rows) / 3600.0, 2)


def absolute(rows, root):
    return [dict(r, audio=os.path.normpath(os.path.join(root, r["audio"]))) for r in rows]


def build(args):
    speakers = read_speakers(args.cv25_tsv_dir)
    if not speakers:
        raise SystemExit("--cv25-tsv-dir holds no clip")

    # ---- candidates
    sources = collections.OrderedDict((k, []) for k in ("ntuml", "cv17", "cv25", "user"))
    dropped_user = 0
    for r in read_jsonl(args.base_mix):
        if args.ntuml_mark in r["audio"]:
            sources["ntuml"].append(r)
        elif args.cv17_mark in r["audio"]:
            sources["cv17"].append(r)
        else:
            dropped_user += 1
    have = {clip_id(r["audio"]) for r in sources["cv17"]}
    skipped = collections.Counter()
    refs = {}
    for r in absolute(read_jsonl(args.cv25_agreed), args.cv25_root):
        if r["cv25_split"] not in ("none", "train"):
            skipped["cv25_own_dev_or_test"] += 1
        elif r["id"] in have:
            skipped["already_in_cv17"] += 1
        elif not 0 < r["duration"] <= MAX_SECONDS or not label(r["text"]):
            skipped["empty_or_too_long"] += 1
        else:
            refs[r["audio"]] = r.get("cv_ref_text") or ""
            sources["cv25"].append({"audio": r["audio"], "text": r["text"], "duration": r["duration"]})
    user_sets = []
    for d in args.user_dir or ():
        rows = read_user_rows(os.path.join(d, "user_set.jsonl"), os.path.join(d, "wav"))
        user_sets.append(rows)
        sources["user"] += rows
    for name, rows in sources.items():
        for r in rows:
            r["text"], r["src"] = label(r["text"]), name
    dev = [dict(r, text=label(r["text"])) for r in read_jsonl(args.dev)]

    # ---- held-out sets and every decoded-audio digest
    cv_test = [r for m in args.heldout_cv for r in absolute(read_jsonl(m), os.path.dirname(os.path.abspath(m)))]
    others = {m: absolute(read_jsonl(m), root) for m, root in args.heldout or ()}
    everything = [r["audio"] for rows in (*sources.values(), dev, cv_test, *others.values()) for r in rows]
    digests = audio_digests(everything, args.workers)
    unreadable = sum(digests[r["audio"]] is None for rows in (*sources.values(), dev) for r in rows)
    if unreadable:
        raise SystemExit(f"{unreadable} training or dev clips cannot be read")

    held = HeldOut()
    held.add(cv_test, digests, speakers=speakers, ids=True)
    control = {"cv_test": positive_control(held, cv_test[0], digests[cv_test[0]["audio"]],
                                           speakers[clip_id(cv_test[0]["audio"])])}
    for i, (m, rows) in enumerate(others.items()):
        alone = HeldOut()
        alone.add(rows, digests)
        control[f"heldout_{i + 1}"] = positive_control(alone, rows[0], digests[rows[0]["audio"]], None)
        held.add(rows, digests)
    dev_held = HeldOut()
    dev_held.add(dev, digests, ids=True)
    control["dev"] = positive_control(dev_held, dev[0], digests[dev[0]["audio"]], None)

    def speaker_of(row):
        if row["src"] not in ("cv17", "cv25"):
            return None
        s = speakers.get(clip_id(row["audio"]))
        if s is None:
            raise SystemExit("a Common Voice training clip has no speaker in the TSV files")
        return s

    def broken(row):
        texts = (refs.get(row["audio"], ""),)
        return held.hits(row, digests[row["audio"]], speaker_of(row), texts) \
            | {f"dev_{h}" for h in dev_held.hits(row, digests[row["audio"]], None, texts)}

    report = {}
    kept = {}
    for name, rows in sources.items():
        rules = collections.Counter()
        good = []
        for r in rows:
            found = broken(r)
            rules.update(found)
            if not found:
                good.append(r)
        kept[name] = good
        report[name] = {"candidates": len(rows), "candidate_hours": hours(rows), "hits_by_rule": dict(rules),
                        "dropped": len(rows) - len(good), "kept": len(good), "hours": hours(good)}
    # A short phrase of the user's can be a held-out sentence by chance: such a clip is dropped like any
    # other row. The same AUDIO cannot be chance: the user set was meant to be proven clean before.
    same_audio = sum(n for rule, n in report["user"]["hits_by_rule"].items() if "audio" in rule)
    if same_audio:
        raise SystemExit(f"{same_audio} user clips have the audio of an evaluation or dev clip")

    mix = kept["ntuml"] + kept["cv17"] + kept["cv25"]
    clean_user = {r["audio"] for r in kept["user"]}
    for rows in user_sets:
        mix += [dict(r) for _ in range(args.user_copies) for r in rows if r["audio"] in clean_user]

    # ---- the finished mix once more, and the label gates
    again = collections.Counter(h for r in mix for h in broken(r))
    if again:
        raise SystemExit(f"the finished mix still touches held-out data: {dict(again)}")
    defects = count_defects([r["text"] for r in mix + dev])
    if not gate_ok(defects) or any(not r["text"].strip() for r in mix):
        raise SystemExit(f"label gate failed: {defects}")
    seen = collections.defaultdict(set)
    for name, rows in kept.items():
        for r in rows:
            seen[digests[r["audio"]]].add(r["audio"])
    dev_speakers = {speakers.get(clip_id(r["audio"])) for r in dev}

    n = len(mix)
    shares = {name: {"rows": sum(r["src"] == name for r in mix)} for name in sources}
    for s in shares.values():
        s["share_of_steps_pct"] = round(100.0 * s["rows"] / n, 2)
    steps = round(args.passes * n / EFFECTIVE_BATCH)
    cv25_by_speaker = collections.Counter()
    for r in kept["cv25"]:
        cv25_by_speaker[speaker_of(r)] += r["duration"]
    summary = {
        "recipe": "r6 (#111): real speech, clean of the full CV test split",
        "rows": n, "dev_rows": len(dev), "passes": args.passes, "max_steps": steps,
        "user_copies": args.user_copies, "user_sets": [len(u) for u in user_sets],
        "sources": report, "mix": shares, "cv25_not_candidates": dict(skipped),
        "base_mix_user_rows_replaced": dropped_user,
        "heldout": {"cv_test_clips": len(cv_test), "cv_test_speakers": len(held.speakers),
                    "others": [len(v) for v in others.values()], "sentences": len(held.sentences),
                    "audio_digests": len(held.audio)},
        "positive_control": control,
        "hits_in_the_finished_mix": sum(again.values()),
        "training_clips_hashed": sum(len(v) for v in kept.values()),
        "same_audio_under_two_names": sum(len(v) - 1 for v in seen.values()),
        "rows_by_a_dev_speaker": sum(r["src"] in ("cv17", "cv25") and speaker_of(r) in dev_speakers for r in mix),
        "cv25_max_speaker_share_pct": round(100.0 * max(cv25_by_speaker.values(), default=0.0)
                                            / max(sum(cv25_by_speaker.values()), 1e-9), 2),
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
    ap.add_argument("--base-mix", required=True, help="the teacher's train_mix.jsonl (absolute audio paths)")
    ap.add_argument("--ntuml-mark", default="/ntuml2021/", help="path part that marks an NTUML row of --base-mix")
    ap.add_argument("--cv17-mark", default="/cv-real/", help="path part that marks a Common Voice 17 row of it")
    ap.add_argument("--cv25-agreed", required=True, help="agreed.jsonl of the two-teacher labelling (#70)")
    ap.add_argument("--cv25-root", required=True, help="the directory its audio paths are relative to")
    ap.add_argument("--cv25-tsv-dir", required=True, help="Common Voice 25's validated / other / invalidated .tsv")
    ap.add_argument("--user-dir", action="append",
                    help="a directory with user_set.jsonl and wav/ (tools/build_r4_user_set.py's format); repeatable")
    ap.add_argument("--user-copies", type=int, default=4)
    ap.add_argument("--dev", required=True, help="the teacher's dev.jsonl (absolute audio paths)")
    ap.add_argument("--heldout-cv", action="append", required=True, help="manifest of a Common Voice test split")
    ap.add_argument("--heldout", action="append", nargs=2, metavar=("MANIFEST", "AUDIO_ROOT"),
                    help="another evaluation set; repeatable")
    ap.add_argument("--passes", type=float, default=1.5)
    ap.add_argument("--workers", type=int, default=8, help="processes that decode audio for the digests")
    ap.add_argument("--out-mix", required=True)
    ap.add_argument("--out-dev", required=True)
    ap.add_argument("--out-steps", required=True)
    ap.add_argument("--out-summary", required=True)
    args = ap.parse_args(argv)
    if args.user_copies < 1:
        ap.error("--user-copies must be at least 1")
    build(args)
    return 0


if __name__ == "__main__":
    sys.exit(main())
