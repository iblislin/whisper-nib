#!/usr/bin/env python3
# Copyright 2026 Iblis Lin <iblis@apache.org>
# SPDX-License-Identifier: Apache-2.0
"""Round-5 teacher copy of the GPU machine's verify_labels_r31.py: print the token ids and
decoded example labels, and ASSERT the label-construction invariants on the real tokenizer
of --base-model (default MediaTek-Research/Breeze-ASR-25). CPU only.

Differences from verify_labels_r31.py (whose other checks are kept verbatim):
  * its two ROUND-3 HISTORY asserts are dropped: that tokenizer(text) on
    openai/whisper-large-v3-turbo yields [SOT, notimestamps, text..., EOT] (the round-3
    bug that build_label_ids was written to avoid), and that the text tokens equal that
    round-3 output. Breeze-ASR-25's tokenizer honours language/task in its template, so
    tokenizer(text) gives [SOT, zh, transcribe, text...] there; neither assert says
    anything about the labels r5t trains on, which build_label_ids builds from explicit ids.
  * in their place: the text tokens must equal the explicitly-prefixed reference's text
    part (ref[4:-1]), which is what the round-3 assert protected in the first place.

Usage (inside breeze-train:cu124):
  python3 verify_labels_r5t.py [--base-model M] [--mix /work/train/r5tdata/real/train_mix.jsonl]
"""
import argparse
import json
import sys

sys.path.insert(0, "/work/train")
from transformers import AutoConfig, WhisperProcessor  # noqa: E402

import train_lora_r31 as T  # noqa: E402


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--base-model", default="MediaTek-Research/Breeze-ASR-25")
    ap.add_argument("--mix", default=None)
    args = ap.parse_args()

    proc = WhisperProcessor.from_pretrained(args.base_model, language="zh", task="transcribe")
    tok = proc.tokenizer
    cfg = AutoConfig.from_pretrained(args.base_model)
    unk = tok.unk_token_id
    sot = tok.convert_tokens_to_ids("<|startoftranscript|>")
    ids = {k: tok.convert_tokens_to_ids(k) for k in
           ["<|startoftranscript|>", "<|zh|>", "<|transcribe|>", "<|notimestamps|>",
            "<|0.00|>", "<|1.00|>", "<|30.00|>", "<|endoftext|>"]}
    print("token ids:", json.dumps(ids, ensure_ascii=False), "unk_id=", unk)
    for k, v in ids.items():
        assert v is not None and (v != unk or k == "<|endoftext|>"), f"{k} -> {v} (unk={unk})"
    assert ids["<|endoftext|>"] == tok.eos_token_id
    print("model.config.decoder_start_token_id =", cfg.decoder_start_token_id,
          "| <|startoftranscript|> id =", sot)
    assert cfg.decoder_start_token_id == sot
    print("tokenizer prefix_tokens:", tok.prefix_tokens)

    for text in ["今天天氣很好。", "我剛把 Kafka 的 consumer group 重設，然後開了一個 MR。"]:
        ref_tok = WhisperProcessor.from_pretrained(args.base_model, language="zh", task="transcribe").tokenizer
        ref_tok.set_prefix_tokens(language="zh", task="transcribe", predict_timestamps=False)
        ref = ref_tok(text, max_length=448, truncation=True).input_ids
        new = T.build_label_ids(tok, text, 3.0, False)
        assert ref[:4] == [sot, ids["<|zh|>"], ids["<|transcribe|>"], ids["<|notimestamps|>"]]
        assert new == ref[1:], (ref[:6], new[:6])
        text_ids = tok.encode(text, add_special_tokens=False)
        assert text_ids == ref[4:-1], "text tokens differ from the prefixed reference's"
        ts = T.build_label_ids(tok, text, 3.0, True)
        assert ts == [ids["<|zh|>"], ids["<|transcribe|>"], ids["<|0.00|>"]] + text_ids + \
            [tok.convert_tokens_to_ids("<|3.00|>"), tok.eos_token_id]
    assert T.timestamp_token_for(0.0) == "<|0.02|>"
    assert T.timestamp_token_for(3.0) == "<|3.00|>"
    assert T.timestamp_token_for(3.013) == "<|3.02|>"
    assert T.timestamp_token_for(44.2) == "<|30.00|>"
    assert T.timestamp_token_for(12.345) == "<|12.34|>"
    print("invariants OK (SOT stripped, text tokens = prefixed reference, end-timestamp rounding/cap)")

    if args.mix:
        rows = [json.loads(line) for line in open(args.mix, encoding="utf-8") if line.strip()]
        n_ts = sum(T.is_timestamp_row(r["audio"], 0.5, 0) for r in rows)
        print(f"timestamp rows in {args.mix}: {n_ts}/{len(rows)} = {n_ts/len(rows):.4f}")
        n_ts2 = sum(T.is_timestamp_row(r["audio"], 0.5, 0) for r in rows)
        assert n_ts == n_ts2

    # Decoded examples from fixed public strings only, never mix rows.
    examples = [("現在手邊錢多了", 2.856), ("國立雲林科技大學", 3.42),
                ("新草皮耐旱耐寒。", 2.218), ("他畢業於舉世聞名的俄羅斯小丑學校（Licedei）。", 6.525)]
    print("--- notimestamps examples (labels after SOT strip; decoder input is [SOT]+labels[:-1]) ---")
    for text, dur in examples[:2]:
        lab = T.build_label_ids(tok, text, dur, False)
        print(f"ids={lab}")
        print("decoded:", tok.decode([sot] + lab, decode_with_timestamps=True, skip_special_tokens=False))
    print("--- timestamp examples ---")
    for text, dur in examples[2:]:
        lab = T.build_label_ids(tok, text, dur, True)
        print(f"ids={lab}")
        print("decoded:", tok.decode([sot] + lab, decode_with_timestamps=True, skip_special_tokens=False))
    print("VERIFY_LABELS_R31 OK")   # the line pipeline_r5t.sh and its logs look for, as round 4


if __name__ == "__main__":
    main()
