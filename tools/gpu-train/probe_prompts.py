#!/usr/bin/env python3
# Copyright 2026 Iblis Lin <iblis@apache.org>
# SPDX-License-Identifier: Apache-2.0
"""Side files for the two probes from r7.1 (#292): the rows, time stamps and steps of the control of 23 December, other prompts.

  probe_prompts.py control|N|H --mix MIX --hotwords-file H --terms-file T --out P [--drawn D]

  control   the control's own prompts, drawn by the trainer's own functions: with this file the trainer must see the very tokens
            that it saw without one (verify_items_r81.py --mix MIX --same-as OLD.py --prompts P --own-draw)
  N         the same, every list taken out: list -> none. The texts before are the old useless ones, those of other rows, ON PURPOSE:
            nobody trains a model on this
  H         the prompts of D, which row_prompts.py has drawn for these rows, with the control's time stamps

One use for each row: 1,200 steps read 38,400 of the 78,347 rows once. The file holds the user's words: mode 600. Prints counts only.
"""
import argparse
import collections
import json
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from build_train_mix_r4 import read_jsonl  # noqa: E402
from row_prompts import check_of  # noqa: E402

SEED, SHARE = 0, 0.5                  # --seed, --prompt-fraction and --timestamp-fraction of every round up to r8


def own_draw(t, tokenizer, rows, vocabulary, live):
    """The line of each row as the trainer `t` draws it without a side file."""
    for i, r in enumerate(rows):
        key, stamps = r["audio"], t.is_timestamp_row(r["audio"], SHARE, SEED)
        x = {"row": i, "use": 0, "check": check_of(r), "ts": stamps, "kind": "none"}
        kind = t.prompt_kind(key, SHARE, SEED)
        if kind == "terms":
            text = t.make_term_list_text(vocabulary, key, SEED, live_text=live)
            x.update(kind="list", list_kind="live" if text == live else "old", list=[w.strip() for w in text.split(",") if w.strip()])
        elif kind == "prev":
            text = rows[t.pick_prev_index(i, rows, SEED)]["text"]
            x.update(kind="text", text_kind="other", text=text)
        if kind != "none":
            room = min(t.MAX_PROMPT_TOKENS, t.MAX_DECODER_LEN - 1 - len(t.build_label_ids(tokenizer, r["text"], r["duration"], stamps)))
            x["ids"] = t.encode_prompt_text(tokenizer, kind, text, key, SEED)[-room:]
        yield x


def without_lists(x):
    if x["kind"] == "list":
        return {k: x[k] for k in ("row", "use", "check", "ts")} | {"kind": "none"}
    assert x["kind"] in ("none", "text"), "the old trainer never had a list and a text together"
    return x


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("arm", choices=("control", "N", "H"))
    ap.add_argument("--mix", required=True)
    ap.add_argument("--hotwords-file", required=True)
    ap.add_argument("--terms-file", required=True)
    ap.add_argument("--drawn")
    ap.add_argument("--base-model", default="openai/whisper-large-v3-turbo")
    ap.add_argument("--out", required=True)
    a = ap.parse_args(argv)
    if (a.arm == "H") != bool(a.drawn):
        ap.error("--drawn goes with H, and only with H")
    from transformers import WhisperTokenizerFast
    import train_lora_r32 as t
    rows = read_jsonl(a.mix)
    if a.arm == "H":
        lines = [x | {"ts": t.is_timestamp_row(r["audio"], SHARE, SEED)} for x, r in zip(read_jsonl(a.drawn), rows, strict=True)]
        if any(x["row"] != i or x["use"] or x["check"] != check_of(r) for i, (x, r) in enumerate(zip(lines, rows))):
            raise SystemExit(f"{a.drawn}: not one use of each of these rows, in their order")
    else:
        lines = own_draw(t, WhisperTokenizerFast.from_pretrained(a.base_model), rows, t.load_term_vocab(a.hotwords_file, a.terms_file), t.load_live_text(a.hotwords_file))
        if a.arm == "N":
            lines = map(without_lists, lines)
    counts = collections.Counter()
    with os.fdopen(os.open(a.out + ".part", os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600), "w", encoding="utf-8") as f:
        for x in lines:
            counts.update([x["kind"], "with time stamps" if x["ts"] else "without"])
            f.write(json.dumps(x, ensure_ascii=False) + "\n")
    os.replace(a.out + ".part", a.out)
    print(f"{a.arm}: {len(rows)} rows, {dict(counts)}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
