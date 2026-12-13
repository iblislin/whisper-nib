#!/usr/bin/env python3
# Copyright 2026 Iblis Lin <iblis@apache.org>
# SPDX-License-Identifier: Apache-2.0
"""Build the REAL-SPEECH training mix (#74, decision of 2026-12-12): round 3.2's real rows, without
the synthetic speech.

Why this exists. Rounds up to r5t trained on BreezyVoice-synthesised speech too (build_train_mix_r31.py
and build_train_mix_r4.py). BreezyVoice's generator keeps CosyVoice's released S3 tokenizer and
flow-matching weights (Alibaba, PRC): the paper says "We train only the LLM" (section 3.2.2), so
speech made with it falls under the rule "no weights made in the PRC" (docs/train-data-licences.md).
Models trained from 2026-12-12 on therefore use real speech only, and this builder is the mix for
them. The older builders are untouched: they still describe how r3.2, r4 and r5t were made.

The rows are exactly the real rows of round 3.2 / round 4, in the same order, with the same
sampling (the mix builder's own random.Random(seed).sample calls):
  * NTUML2021 train, --ntuml-sample-n rows sampled with random.Random(--seed);
  * Common Voice zh-TW train, wholesale;
  * optionally the user's own labelled clips, --user-copies times (round 4's slot, same checks);
  * dev = --dev-sample-n clips sampled from the external dev manifest (loss logging only).
Label treatment is the same as round 3.1 / 3.2: --clean-cjk-labels, --normalise-labels.
test_data_scripts.py proves the equivalence against build_train_mix_r4.py on a fixture.

What is NOT here: oversampling and the multi-sentence concatenation (both existed only to
reshape the synthetic pool). Without synthetic text the labels carry less punctuation, so expect a
model that punctuates less than r3.2 did (docs/train-data-licences.md).

Nothing prints a label: the summary and every error are counts only.
"""
import argparse
import json
import os
import random
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from build_train_mix_r4 import (  # noqa: E402
    _distinct_speaker_count, read_jsonl, read_jsonl_abs, read_user_rows, to_abs, write_jsonl)
from clean_labels import clean_cjk_spacing  # noqa: E402
from label_norm_r31 import count_defects, normalise_label  # noqa: E402


def build(args):
    ntuml_rows = read_jsonl(args.ntuml_train_manifest)
    if args.clean_cjk_labels:
        for r in ntuml_rows:
            r["text"] = clean_cjk_spacing(r.get("text", ""))
    n_ntuml_before = len(ntuml_rows)
    if args.ntuml_sample_n is not None and args.ntuml_sample_n < len(ntuml_rows):
        ntuml_rows = random.Random(args.seed).sample(ntuml_rows, args.ntuml_sample_n)
    ntuml_abs = to_abs(ntuml_rows, args.ntuml_audio_root)

    cv_abs, cv_per_manifest = [], {}
    for path in args.cv_train_manifest:
        rows = read_jsonl_abs(path, clean_labels=args.clean_cjk_labels)
        cv_abs += rows
        cv_per_manifest[os.path.basename(os.path.dirname(os.path.abspath(path)))] = {
            "n": len(rows), "hours": round(sum(r.get("duration", 0.0) for r in rows) / 3600.0, 4)}

    user_abs, n_user_distinct = [], 0
    if args.user_manifest or args.user_audio_root:
        if not (args.user_manifest and args.user_audio_root):
            raise SystemExit("--user-manifest and --user-audio-root must be given together")
        if args.user_copies < 1:
            raise SystemExit("--user-copies must be >= 1")
        once = read_user_rows(args.user_manifest, args.user_audio_root, clean_labels=args.clean_cjk_labels)
        n_user_distinct = len(once)
        for _ in range(args.user_copies):
            user_abs.extend(dict(r) for r in once)
        for r in user_abs:
            r["_is_user"] = True

    dev_rows = read_jsonl_abs(args.dev_manifest, clean_labels=args.clean_cjk_labels)
    n_dev_before = len(dev_rows)
    if args.dev_sample_n is not None and args.dev_sample_n < len(dev_rows):
        dev_rows = random.Random(args.seed).sample(dev_rows, args.dev_sample_n)

    mix = ntuml_abs + cv_abs + user_abs
    if not cv_abs:
        raise SystemExit("the Common Voice train manifest is empty")
    capped = False
    if args.cap_total is not None and args.cap_total < len(mix):
        mix = random.Random(args.cap_seed).sample(mix, args.cap_total)
        capped = True
    n_user_in_mix = sum(1 for r in mix if r.get("_is_user"))
    for r in mix:
        r.pop("_is_user", None)

    label_report = None
    if args.normalise_labels:
        before = {"mix": count_defects([r["text"] for r in mix]), "dev": count_defects([r["text"] for r in dev_rows])}
        changed = {"mix": 0, "dev": 0}
        for key, rows in (("mix", mix), ("dev", dev_rows)):
            for r in rows:
                new = normalise_label(r["text"])
                changed[key] += new != r["text"]
                r["text"] = new
        if any(not r["text"].strip() for r in mix + dev_rows):
            raise SystemExit("normalisation produced an empty label")
        after = {"mix": count_defects([r["text"] for r in mix]), "dev": count_defects([r["text"] for r in dev_rows])}
        label_report = {"before": before, "after": after, "n_labels_changed_mix": changed["mix"],
                        "n_labels_changed_dev": changed["dev"]}

    write_jsonl(args.out_mix, mix)
    write_jsonl(args.out_dev, dev_rows)
    summary = {
        "recipe": "real-speech (round 3.2 real rows, no synthetic speech)",
        "n_total_training_samples": len(mix),
        "n_ntuml_before_sample": n_ntuml_before,
        "n_ntuml_after_sample": len(ntuml_abs),
        "ntuml_hours": round(sum(r.get("duration", 0.0) for r in ntuml_abs) / 3600.0, 4),
        "n_cv_train": len(cv_abs),
        "cv_hours": round(sum(r.get("duration", 0.0) for r in cv_abs) / 3600.0, 4),
        "cv_distinct_speakers": _distinct_speaker_count(cv_abs),
        "cv_per_manifest": cv_per_manifest,
        "n_user_distinct": n_user_distinct,
        "user_copies": args.user_copies if args.user_manifest else 0,
        "n_user_in_mix": n_user_in_mix,
        "capped": capped,
        "cap_total_requested": args.cap_total,
        "n_dev_external_before_sample": n_dev_before,
        "n_dev_rows_written": len(dev_rows),
        "label_normalisation": label_report,
    }
    if args.out_summary:
        with open(args.out_summary, "w", encoding="utf-8") as f:
            json.dump(summary, f, ensure_ascii=False, indent=2)
    print(json.dumps(summary, ensure_ascii=False))
    return summary


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--ntuml-train-manifest", required=True,
                    help="NTUML2021 train manifest (fetch_ntuml_subset.py's output; an EMPTY file = leave NTUML out)")
    ap.add_argument("--ntuml-audio-root", required=True)
    ap.add_argument("--ntuml-sample-n", type=int, default=3000)
    ap.add_argument("--cv-train-manifest", required=True, nargs="+",
                    help="Common Voice zh-TW manifests, each taken wholesale: train, and since 2026-12-12 "
                         "also dev-extra and other (cv_extra.py)")
    ap.add_argument("--dev-manifest", required=True, help="Common Voice zh-TW dev: the loss-logging dev set is sampled from it")
    ap.add_argument("--dev-sample-n", type=int, default=300)
    ap.add_argument("--seed", type=int, default=0)
    ap.add_argument("--clean-cjk-labels", action="store_true")
    ap.add_argument("--normalise-labels", action="store_true")
    ap.add_argument("--user-manifest", default=None)
    ap.add_argument("--user-audio-root", default=None)
    ap.add_argument("--user-copies", type=int, default=1)
    ap.add_argument("--cap-total", type=int, default=None,
                    help="dry run: randomly keep only this many rows")
    ap.add_argument("--cap-seed", type=int, default=0)
    ap.add_argument("--out-mix", required=True)
    ap.add_argument("--out-dev", required=True)
    ap.add_argument("--out-summary", default=None)
    build(ap.parse_args(argv))
    return 0


if __name__ == "__main__":
    sys.exit(main())
