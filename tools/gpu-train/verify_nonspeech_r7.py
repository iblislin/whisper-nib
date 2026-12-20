#!/usr/bin/env python3
# Copyright 2026 Iblis Lin <iblis@apache.org>
# SPDX-License-Identifier: Apache-2.0
"""#177 r7 gate, CPU only, no audio read: the decoder examples of an r7 mix as the trainer builds them.

  * every empty-text row's labels are exactly the prefix and the end: [zh, transcribe, notimestamps, eot]
    or [zh, transcribe, <|0.00|>, <|T|>, eot] (the form of #186's 「這段沒有說話」 rows);
  * no row's previous-text prompt is empty (a speech row never takes a non-speech row's empty text);
  * there are as many empty rows as --expect-empty.

Run inside breeze-train:cu124 from the r7 directory (it imports this directory's train_lora_r32.py):
  python3 verify_nonspeech_r7.py --mix M --base-model B --hotwords-file H --terms-file T --expect-empty N
Prints counts only.
"""
import argparse
import collections
import json
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))


def check(ds, tok, expect_empty):
    lang, task = tok.convert_tokens_to_ids("<|zh|>"), tok.convert_tokens_to_ids("<|transcribe|>")
    nots, t0 = tok.convert_tokens_to_ids("<|notimestamps|>"), tok.convert_tokens_to_ids("<|0.00|>")
    eot = tok.eos_token_id
    c = collections.Counter()
    for i, row in enumerate(ds.rows):
        empty = not row["text"].strip()
        kind = ds.kind_of(i)
        if kind == "prev" and not ds.prompt_text(i).strip():
            raise SystemExit(f"row {i}: an empty previous-text prompt")
        if not empty:
            continue
        _dec, labels = ds.decoder_example(i, float(row["duration"]))
        target = [t for t in labels if t != -100]
        ts = target[2] == t0
        want = [lang, task, t0, target[3], eot] if ts else [lang, task, nots, eot]
        if target != want or (ts and not tok.convert_ids_to_tokens(target[3]).startswith("<|")):
            raise SystemExit(f"row {i}: the labels of an empty row are not prefix + end")
        c["empty"] += 1
        c["empty_timestamp" if ts else "empty_notimestamps"] += 1
        c[f"empty_prompt_{kind}"] += 1
    c["rows"] = len(ds.rows)
    if c["empty"] != expect_empty:
        raise SystemExit(f"{c['empty']} empty rows, expected {expect_empty}")
    return dict(c)


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--mix", required=True)
    ap.add_argument("--base-model", default="openai/whisper-large-v3-turbo")
    ap.add_argument("--hotwords-file", required=True)
    ap.add_argument("--terms-file", required=True)
    ap.add_argument("--expect-empty", type=int, required=True)
    ap.add_argument("--seed", type=int, default=0)
    ap.add_argument("--timestamp-fraction", type=float, default=0.5)
    ap.add_argument("--prompt-fraction", type=float, default=0.5)
    args = ap.parse_args(argv)
    from transformers import WhisperProcessor
    import train_lora_r32 as T
    proc = WhisperProcessor.from_pretrained(args.base_model, language="zh", task="transcribe")
    rows = []
    with open(args.mix, encoding="utf-8") as f:
        for line in f:
            if line.strip():
                d = json.loads(line)
                d["_audio_root"] = "/"
                rows.append(d)
    ds = T.WhisperASRDataset(rows, proc, timestamp_fraction=args.timestamp_fraction, label_seed=args.seed,
                             prompt_fraction=args.prompt_fraction,
                             term_vocab=T.load_term_vocab(args.hotwords_file, args.terms_file),
                             live_text=T.load_live_text(args.hotwords_file))
    out = check(ds, proc.tokenizer, args.expect_empty)
    print(json.dumps(out, sort_keys=True))
    print("NONSPEECH CHECK OK")
    return 0


if __name__ == "__main__":
    sys.exit(main())
