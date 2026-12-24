#!/usr/bin/env python3
# Copyright 2026 Iblis Lin <iblis@apache.org>
# SPDX-License-Identifier: Apache-2.0
"""r8.1 gate, CPU only, no audio read: every decoder example as the trainer builds it.

  --mix M --prompts P      every use of every row: the prompt is the side file's, the label is whole, time stamps
                           never go back, a joined row with time stamps has one pair for every clip, all fits 448
  --same-as OLD.py --mix M --hotwords-file H --terms-file T
                           the trainer without --row-prompts gives, for every row of an older list, the same
                           tokens as OLD.py (the trainer that made that round): r8 can still be built bit for bit

Prints counts only.
"""
import argparse
import collections
import importlib.util
import os
import sys
import types

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from build_train_mix_r4 import read_jsonl  # noqa: E402


def dataset(t, tokenizer, rows, **more):
    return t.WhisperASRDataset(rows, types.SimpleNamespace(tokenizer=tokenizer), label_seed=0, **more)


def check_use(tok, row, dec_in, labels, use_ts, prompt):
    """What one decoder example must be. Returns the number of time-stamp pairs."""
    sot, t0, eot = tok.convert_tokens_to_ids("<|startoftranscript|>"), tok.convert_tokens_to_ids("<|0.00|>"), tok.eos_token_id
    lead = 1 + len(prompt) if prompt else 0
    assert len(dec_in) == len(labels) <= 448
    assert dec_in[:lead] == ([tok.convert_tokens_to_ids("<|startofprev|>"), *prompt] if prompt else [])
    assert all(p < eot for p in prompt), "a special token inside the prompt"
    assert labels[:lead] == [-100] * lead and dec_in[lead] == sot and dec_in[lead + 1:] == labels[lead:-1]
    target = labels[lead:]
    assert target[:2] == [tok.convert_tokens_to_ids("<|zh|>"), tok.convert_tokens_to_ids("<|transcribe|>")] and target[-1] == eot
    body = target[2:-1]
    times = [x for x in body if x >= t0]
    assert tok.decode([x for x in body if x < eot], clean_up_tokenization_spaces=False) == row["text"], "the label is not whole"
    if not use_ts:
        assert not times and body[0] == tok.convert_tokens_to_ids("<|notimestamps|>")
        return 0
    pairs = len(row.get("segments", ())) or 1
    assert len(times) == 2 * pairs and times[0] == t0 and body[0] == t0 and body[-1] == times[-1]
    assert all(a <= b for a, b in zip(times, times[1:])) and all(a < b for a, b in zip(times[::2], times[1::2]))
    return pairs


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--mix", required=True)
    ap.add_argument("--prompts")
    ap.add_argument("--same-as")
    ap.add_argument("--own-draw", action="store_true", help="--prompts is the trainer's own draw (probe_prompts.py control): the same tokens as without it")
    ap.add_argument("--hotwords-file")
    ap.add_argument("--terms-file")
    ap.add_argument("--base-model", default="openai/whisper-large-v3-turbo")
    a = ap.parse_args(argv)
    from transformers import WhisperTokenizerFast
    import train_lora_r32 as t
    import row_prompts
    tok, rows, c = WhisperTokenizerFast.from_pretrained(a.base_model), read_jsonl(a.mix), collections.Counter()
    if a.same_as:
        spec = importlib.util.spec_from_file_location("old_trainer", a.same_as)
        old = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(old)
        sets = [dataset(m, tok, rows, timestamp_fraction=0.5, prompt_fraction=0.5,
                        term_vocab=m.load_term_vocab(a.hotwords_file, a.terms_file), live_text=m.load_live_text(a.hotwords_file))
                for m in (old, t)]
        for i, r in enumerate(rows):
            if sets[0].decoder_example(i, r["duration"]) != sets[1].decoder_example(i, r["duration"]):
                raise SystemExit(f"row {i}: not the tokens of {a.same_as}")
        print(f"SAME AS THE OLD TRAINER: {len(rows)} of {len(rows)} rows, kinds {sets[1].prompt_kind_counts()}")
    if a.own_draw:
        old = dataset(t, tok, rows, timestamp_fraction=0.5, prompt_fraction=0.5, term_vocab=t.load_term_vocab(a.hotwords_file, a.terms_file),
                      live_text=t.load_live_text(a.hotwords_file))
        new = dataset(t, tok, rows, epoch_of=lambda: 0, row_prompts=row_prompts.RowPrompts(a.prompts, rows))
        for i, r in enumerate(rows):
            if old.decoder_example(i, r["duration"]) != new.decoder_example(i, r["duration"]):
                raise SystemExit(f"row {i}: the side file does not give the trainer's own tokens")
        print(f"SAME AS WITHOUT THE SIDE FILE: {len(rows)} of {len(rows)} rows")
    if a.prompts:
        prompts, epoch, longest = row_prompts.RowPrompts(a.prompts, rows), [0], 0
        data = dataset(t, tok, rows, epoch_of=lambda: epoch[0], row_prompts=prompts)
        for epoch[0] in range(prompts.uses):
            for i, r in enumerate(rows):
                use_ts, prompt = prompts.get(i, epoch[0])
                dec_in, labels = data.decoder_example(i, r["duration"])
                pairs = check_use(tok, r, dec_in, labels, use_ts, list(prompt))
                longest = max(longest, len(dec_in))
                c.update(uses=1, prompts=bool(prompt), time_stamps=use_ts, inner_time_stamps=pairs > 1, empty=not r["text"])
        print(f"R81 ITEMS OK: rows {len(rows)} {dict(c)} longest {longest} of 448")
    return 0


if __name__ == "__main__":
    sys.exit(main())
