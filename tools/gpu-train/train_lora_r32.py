#!/usr/bin/env python3
# Copyright 2026 Iblis Lin <iblis@apache.org>
# SPDX-License-Identifier: Apache-2.0
"""ROUND 3.2 COPY of train_lora_r31.py. Round 3.2 = round 3.1 + PROMPT
CONDITIONING. Why: on real dictation r3 is destabilised by ANY text in the
<|startofprev|> region (faster-whisper puts both `hotwords` and
`initial_prompt` there) and rounds 3 / 3.1 never trained with a prompt.

faster-whisper 1.2.1 (Whisper.get_prompt, transcribe.py ~L1532) builds
  [<|startofprev|>] + tokenizer.encode(" " + hotwords.strip())   (hotwords)
                    + previous_tokens[-223:]   (initial_prompt str ->
                        tokenizer.encode(" " + initial_prompt.strip()))
  + sot_sequence [<|startoftranscript|>, <|zh|>, <|transcribe|>]
  (+ <|notimestamps|> when without_timestamps)
and the decoder input is exactly that list. For ~--prompt-fraction of rows
(deterministic per row, md5 coin with its own salt) this script now builds
  decoder_input_ids = [<|startofprev|>] + prompt_ids + [<|startoftranscript|>]
                      + r31_label[:-1]            (r31 label = SOT-stripped,
                                                   ends in EOT)
  labels            = [-100] * (1 + len(prompt_ids)) + r31_label
i.e. every position up to and including the one whose NEXT token is
<|startoftranscript|> has no loss; the rest are round 3.1's targets. Both
tensors are passed explicitly (HF's shift-right cannot build this). Rows
without a prompt keep round 3.1's exact behaviour: decoder_input_ids =
[SOT] + label[:-1] (what HF's shift_tokens_right would give), labels =
r31 label.
Prompt kinds (split evenly among prompted rows, md5 coin "ptype"):
  terms : 25 % of these rows (md5 coin "r32-verbatim"): the live hotwords
          string VERBATIM (the --hotwords-file, fixed order); the rest:
          ", ".join of 5-60 seeded-sampled terms from live hotwords +
          the --terms-file (round 3.2 amendment; originally 5-45, no
          verbatim rows). Encoded with a leading space (hotwords path)
  prev  : the (normalised) text of another, deterministically chosen row,
          with a leading space for half of the rows (initial_prompt path)
          and without for the other half (previous-segment tokens path)
Prompts are truncated from the LEFT to <= 223 tokens (and so that the total
decoder length stays <= 448).

Round 3.1 header (kept for the record) --
ROUND 3.1 COPY of train_lora.py (round 3's original is untouched). Changes:
  * labels no longer start with <|startoftranscript|> (HF's reference Whisper
    fine-tune strips it; the model prepends decoder_start_token_id itself when
    it shifts the labels right, so keeping it trained a doubled SOT);
  * ~--timestamp-fraction of rows (deterministic per row, md5 of seed+audio
    path) are trained in TIMESTAMP mode:
      <|startoftranscript|> <|zh|> <|transcribe|> <|0.00|> text <|T|> <|endoftext|>
    with T = clip duration rounded to 0.02 s and capped at 30.00 (then the SOT
    is stripped like every other row). faster-whisper decodes in timestamp
    mode by default and decodes each timestamp-delimited segment separately,
    so a model that only ever saw <|notimestamps|> labels could place a
    timestamp between the bytes of one character -> U+FFFD.
  * the other rows keep round 3's exact sequence (minus the SOT).

LoRA fine-tuning of openai/whisper-large-v3-turbo (HF transformers weights)
on one or more manifest.jsonl files.

The target GPU (Volta, sm_70) has no bf16 tensor cores and no FlashAttention-2
support, so this trains in fp16 with AMP + GradScaler (loss scaling) and the default
("eager" / "sdpa") attention implementation, never bf16 or flash-attention-2.

Manifest line schema (same as prepare_eval_sets.py / baseline_eval.py):
  {"audio": "<path relative to --audio-root>", "text": "<reference>", "duration": <sec>}

LoRA (peft) target modules: q_proj, k_proj, v_proj, out_proj, fc1, fc2, in
BOTH the encoder and decoder (transformers' WhisperForConditionalGeneration
names these identically in encoder.layers.*.self_attn.* and
decoder.layers.*.self_attn.* / encoder_attn.* / fc1 / fc2 -- peft's
target_modules match by suffix across the whole model, so listing the bare
names covers both stacks and both self_attn/encoder_attn automatically).
"""
import argparse
import hashlib
import json
import os
import random
import sys
import time

import torch
import torch.distributed as dist
import torch.nn.functional as F
from torch.nn.parallel import DistributedDataParallel as DDP
from torch.utils.data import Dataset, DataLoader
import soundfile as sf
import librosa

from transformers import (
    WhisperForConditionalGeneration,
    WhisperProcessor,
)
from peft import LoraConfig, get_peft_model

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import best_dev            # noqa: E402  (--keep-best-dev: the lowest-dev-loss adapter)
import ctc_aux             # noqa: E402  (CTC auxiliary loss, #91)
import distill             # noqa: E402  (--distill-teacher: online logit distillation, #111)
import init_adapter        # noqa: E402  (--init-adapter: a new run from a finished adapter, #548)
import spec_augment        # noqa: E402  (--spec-augment: SpecAugment on the training features)
import noise_mix           # noqa: E402  (--noise-pool: background-noise augmentation, #177)
import short_window        # noqa: E402  (--short-window-share: encoder windows below 30 s, #145)
import fixed_windows       # noqa: E402  (--windows: one encoder window for a whole micro-batch, #145)
import resumable_train as rt   # noqa: E402  (checkpoint / resume machinery, next to this script)


TARGET_MODULES = ["q_proj", "k_proj", "v_proj", "out_proj", "fc1", "fc2"]

# Round 2, 2-GPU DDP: torchrun sets these env vars for every rank; a plain
# `python3 train_lora.py` (round 1's invocation, still supported unchanged)
# never sets them, so WORLD_SIZE defaults to 1 and every DDP-specific branch
# below is skipped entirely -- this is the "small, contained change" the
# dispatch asked for, not a rewrite of the training loop.
WORLD_SIZE = int(os.environ.get("WORLD_SIZE", "1"))
RANK = int(os.environ.get("RANK", "0"))
LOCAL_RANK = int(os.environ.get("LOCAL_RANK", "0"))
IS_DISTRIBUTED = WORLD_SIZE > 1
IS_MAIN = (RANK == 0)


def load_manifest_rows(manifest_paths):
    rows = []
    for mp in manifest_paths:
        audio_root = os.path.dirname(os.path.abspath(mp))
        with open(mp, encoding="utf-8") as f:
            for line in f:
                line = line.strip()
                if not line:
                    continue
                d = json.loads(line)
                d["_audio_root"] = audio_root
                rows.append(d)
    return rows


def is_timestamp_row(audio_key, fraction, seed):
    """Deterministic per-row coin: md5(seed|audio path) -> [0, 1). The same
    row is ALWAYS a timestamp row or ALWAYS not, in every epoch and on every
    rank (no RNG state involved)."""
    if fraction <= 0:
        return False
    h = hashlib.md5(f"{seed}|{audio_key}".encode("utf-8")).hexdigest()
    return (int(h[:8], 16) / 0x100000000) < fraction


MAX_PROMPT_TOKENS = 223        # faster-whisper: max_length // 2 - 1
MAX_DECODER_LEN = 448          # whisper max_target_positions


def _md5_unit(salt, seed, key):
    """Deterministic coin in [0, 1): md5(salt|seed|key). A different salt gives
    an independent coin; no RNG state, same answer on every rank and epoch."""
    h = hashlib.md5(f"{salt}|{seed}|{key}".encode("utf-8")).hexdigest()
    return int(h[:8], 16) / 0x100000000


def _md5_int(salt, seed, key):
    h = hashlib.md5(f"{salt}|{seed}|{key}".encode("utf-8")).hexdigest()
    return int(h[:16], 16)


def prompt_kind(audio_key, prompt_fraction, seed):
    """'none' | 'terms' | 'prev'. Own salts, independent of the timestamp coin
    (which uses md5(f"{seed}|{audio_key}") with no salt)."""
    if prompt_fraction <= 0:
        return "none"
    if _md5_unit("r32-prompt", seed, audio_key) >= prompt_fraction:
        return "none"
    return "terms" if _md5_unit("r32-ptype", seed, audio_key) < 0.5 else "prev"


def load_term_vocab(hotwords_file, terms_file):
    """Vocabulary = the live hotwords (comma-separated, one line) + the extra
    terms (one per line, '#' comments allowed). De-duplicated, order kept."""
    vocab = []
    with open(hotwords_file, encoding="utf-8") as f:
        vocab += [t.strip() for t in f.read().replace("\n", " ").split(",") if t.strip()]
    with open(terms_file, encoding="utf-8") as f:
        for line in f:
            line = line.strip()
            if line and not line.startswith("#"):
                vocab.append(line)
    seen, out = set(), []
    for t in vocab:
        if t not in seen:
            seen.add(t)
            out.append(t)
    return out


VERBATIM_LIVE_FRACTION = 0.25


def load_live_text(hotwords_file):
    """The live hotwords string exactly as stored in the file (fixed order,
    only surrounding whitespace stripped)."""
    with open(hotwords_file, encoding="utf-8") as f:
        return f.read().strip()


def make_term_list_text(vocab, audio_key, seed, min_terms=5, max_terms=60, live_text=None):
    """Seeded per-row term list. 25 % of rows (md5 coin "r32-verbatim") get the
    live hotwords string VERBATIM (fixed order; the leading space is added at
    encoding time like faster-whisper's get_prompt). The rest: n ~ U{5..60}
    distinct terms in random order, joined with ', '."""
    if live_text and _md5_unit("r32-verbatim", seed, audio_key) < VERBATIM_LIVE_FRACTION:
        return live_text
    rng = random.Random(_md5_int("r32-terms", seed, audio_key))
    n = min(rng.randint(min_terms, max_terms), len(vocab))
    return ", ".join(rng.sample(vocab, n))


def pick_prev_index(idx, rows, seed):
    """Deterministic index of ANOTHER row whose text becomes this row's prompt
    (never the row itself, never a row with identical text, never a row with an empty text: a
    non-speech row of #177 would give an empty prompt). A mix without empty rows picks what it
    always picked."""
    n = len(rows)
    key = rows[idx]["audio"]
    j = _md5_int("r32-prev", seed, key) % n
    for _ in range(n):
        if j != idx and rows[j]["text"].strip() and rows[j]["text"].strip() != rows[idx]["text"].strip():
            return j
        j = (j + 1) % n
    return (idx + 1) % n


def encode_prompt_text(tokenizer, kind, text, audio_key, seed):
    """Prompt token ids exactly as faster-whisper would encode them.
    terms -> hotwords path: encode(" " + hotwords.strip()).
    prev  -> leading space for half of the rows (initial_prompt string path,
             encode(" " + prompt.strip())), none for the other half (tokens of
             a previous decoded segment start without a space)."""
    text = text.strip()
    if kind == "terms" or _md5_unit("r32-pspace", seed, audio_key) < 0.5:
        text = " " + text
    return tokenizer.encode(text, add_special_tokens=False)


def assemble_decoder_example(label_ids, prompt_ids, sot_id, sop_id):
    """(decoder_input_ids, labels), equal length.

    label_ids: round-3.1 label WITHOUT the leading SOT, ending in EOT.
    prompt_ids empty -> exactly HF's shift-right of the label.
    Otherwise the prompt is truncated from the LEFT to the token budget."""
    label_ids = list(label_ids)
    if prompt_ids:
        budget = min(MAX_PROMPT_TOKENS, MAX_DECODER_LEN - 1 - len(label_ids))
        prompt_ids = list(prompt_ids)[-budget:] if budget > 0 else []
    if not prompt_ids:
        return [sot_id] + label_ids[:-1], label_ids
    dec_in = [sop_id] + prompt_ids + [sot_id] + label_ids[:-1]
    labels = [-100] * (1 + len(prompt_ids)) + label_ids
    assert len(dec_in) == len(labels) <= MAX_DECODER_LEN
    return dec_in, labels


def timestamp_token_for(duration_s):
    """Token string for the end timestamp: duration rounded to the nearest
    0.02 s, at least 0.02, capped at 30.00."""
    k = int(round(duration_s / 0.02))
    k = max(1, min(k, 1500))
    return f"<|{k * 2 / 100:.2f}|>"


def build_label_ids(tokenizer, text, duration_s, use_timestamps, max_label_len=448):
    """Label ids WITHOUT the leading <|startoftranscript|> (HF reference).

    notimestamps row : [zh, transcribe, notimestamps, text..., eot]
    timestamp row    : [zh, transcribe, <|0.00|>, text..., <|T|>, eot]

    Built from explicit token ids, not from tokenizer(text): round 3 called
    tokenizer(text) on a WhisperTokenizerFast whose post-processor template
    ignores the processor's language/task kwargs, so round 3's labels were
    really [SOT, notimestamps, text, EOT] -- WITHOUT <|zh|> <|transcribe|>
    (measured 2026-10-22, transformers 4.57.6). faster-whisper prompts
    [SOT, zh, transcribe(, notimestamps)], and HF's reference fine-tune sets
    the prefix tokens explicitly, so round 3.1 trains the full prefix.
    """
    unk = tokenizer.unk_token_id
    sot = tokenizer.convert_tokens_to_ids("<|startoftranscript|>")
    lang = tokenizer.convert_tokens_to_ids("<|zh|>")
    task = tokenizer.convert_tokens_to_ids("<|transcribe|>")
    eot = tokenizer.eos_token_id
    text_ids = tokenizer.encode(text, add_special_tokens=False)
    if not use_timestamps:
        nots = tokenizer.convert_tokens_to_ids("<|notimestamps|>")
        head, tail = [sot, lang, task, nots], [eot]
    else:
        t0 = tokenizer.convert_tokens_to_ids("<|0.00|>")
        t_end_str = timestamp_token_for(duration_s)
        t_end = tokenizer.convert_tokens_to_ids(t_end_str)
        head, tail = [sot, lang, task, t0], [t_end, eot]
    for tid in head + tail:
        assert tid is not None and tid != unk or tid == eot, f"label token resolved to unk/None ({tid})"
    text_ids = text_ids[: max_label_len - len(head) - len(tail)]
    ids = head + text_ids + tail
    # HF reference: the model prepends decoder_start_token_id itself.
    assert ids[0] == sot
    return ids[1:]


class WhisperASRDataset(Dataset):
    def __init__(self, rows, processor, max_label_len=448, timestamp_fraction=0.0, label_seed=0,
                 prompt_fraction=0.0, term_vocab=None, live_text=None, charset=None,
                 with_valid_frames=False, noise=None, epoch_of=None, windows=None):
        self.rows = rows
        # --noise-pool (#177): a noise_mix.NoiseMixer and a callable giving the sampler's current
        # pass (the loader runs in this process, num_workers=0, so it is read at fetch time)
        self.noise = noise
        self.epoch_of = epoch_of
        assert noise is None or epoch_of is not None, "noise mixing needs the pass number"
        # --short-window-share (#145): callable (key, seconds) -> (encoder frames of the row's
        # window, the coin in [0, 1) that decides for a micro-batch when the row is its first), or None
        self.windows = windows
        # --windows (#145): callable (row index) -> seconds of the window of the micro-batch the row is in
        # (fixed_windows.WindowSampler.window_of), or None
        self.window_of = None
        self.charset = charset      # ctc_aux.Charset when the CTC auxiliary loss is on, else None
        self.with_valid_frames = with_valid_frames   # SpecAugment on: each item says how many frames are audio
        self.processor = processor
        self.max_label_len = max_label_len
        self.timestamp_fraction = timestamp_fraction
        self.label_seed = label_seed
        self.prompt_fraction = prompt_fraction
        self.term_vocab = term_vocab or []
        self.live_text = live_text
        tok = processor.tokenizer
        self.sot_id = tok.convert_tokens_to_ids("<|startoftranscript|>")
        self.sop_id = tok.convert_tokens_to_ids("<|startofprev|>")
        assert self.sop_id is not None and self.sop_id != tok.unk_token_id, "<|startofprev|> resolved to unk"
        if prompt_fraction > 0:
            assert self.term_vocab, "prompt_fraction > 0 needs a term vocabulary"

    def n_timestamp_rows(self):
        return sum(1 for r in self.rows
                   if is_timestamp_row(r["audio"], self.timestamp_fraction, self.label_seed))

    def kind_of(self, idx):
        return prompt_kind(self.rows[idx]["audio"], self.prompt_fraction, self.label_seed)

    def prompt_kind_counts(self):
        c = {"none": 0, "terms": 0, "prev": 0}
        for i in range(len(self.rows)):
            c[self.kind_of(i)] += 1
        return c

    def prompt_text(self, idx):
        """The prompt STRING (before tokenisation) for row idx, or None."""
        kind = self.kind_of(idx)
        key = self.rows[idx]["audio"]
        if kind == "terms":
            return make_term_list_text(self.term_vocab, key, self.label_seed, live_text=self.live_text)
        if kind == "prev":
            return self.rows[pick_prev_index(idx, self.rows, self.label_seed)]["text"]
        return None

    def decoder_example(self, idx, duration_s):
        """(decoder_input_ids, labels) as plain int lists for row idx."""
        row = self.rows[idx]
        tok = self.processor.tokenizer
        use_ts = is_timestamp_row(row["audio"], self.timestamp_fraction, self.label_seed)
        label_ids = build_label_ids(tok, row["text"], duration_s, use_ts,
                                    max_label_len=self.max_label_len)
        kind = self.kind_of(idx)
        prompt_ids = []
        if kind != "none":
            prompt_ids = encode_prompt_text(tok, kind, self.prompt_text(idx), row["audio"], self.label_seed)
        return assemble_decoder_example(label_ids, prompt_ids, self.sot_id, self.sop_id)

    def __len__(self):
        return len(self.rows)

    def __getitem__(self, idx):
        row = self.rows[idx]
        wav_path = os.path.join(row["_audio_root"], row["audio"])
        audio, sr = sf.read(wav_path, dtype="float32")
        if audio.ndim > 1:
            audio = audio.mean(axis=-1)
        if sr != 16000:
            audio = librosa.resample(audio, orig_sr=sr, target_sr=16000)
        if self.noise is not None:
            # the key holds the row index: the user's copies of one clip get noise of their own
            audio = self.noise(audio, f"{idx}|{row['audio']}", self.epoch_of(), row["text"])
        input_features = self.processor.feature_extractor(
            audio, sampling_rate=16000
        ).input_features[0]

        # NOTE: as_target_processor() was removed from recent transformers
        # WhisperProcessor versions; call the tokenizer directly instead.
        dec_in, labels = self.decoder_example(idx, len(audio) / 16000.0)
        assert len(dec_in) == len(labels)

        item = {
            "input_features": torch.tensor(input_features, dtype=torch.float32),
            "decoder_input_ids": torch.tensor(dec_in, dtype=torch.long),
            "labels": torch.tensor(labels, dtype=torch.long),
        }
        if self.charset is not None:
            item["ctc_ids"] = torch.tensor(self.charset.encode(row["text"]), dtype=torch.long)
        if self.with_valid_frames:
            # 10 ms per feature frame; Whisper pads every clip to 3000 frames (30 s)
            n_frames = item["input_features"].shape[-1]
            item["valid_frames"] = torch.tensor(min(n_frames, max(1, -(-len(audio) // 160))),
                                                dtype=torch.long)
        if self.windows is not None:
            item["window"], item["window_coin"] = self.windows(f"{idx}|{row['audio']}", len(audio) / 16000.0)
        if self.window_of is not None:
            # the real length, not the manifest's: it is what the window is checked against
            item["fixed_window"] = torch.tensor(fixed_windows.frames(self.window_of(idx)), dtype=torch.long)
            item["sound_s"] = len(audio) / 16000.0
        return item


def make_collate_fn(pad_token_id):
    """decoder_input_ids are right-padded with pad_token_id (== <|endoftext|>),
    labels with -100 (no loss on padded positions; the decoder is causal, so a
    padded tail cannot influence any real position). Rows that carry `ctc_ids` (CTC
    auxiliary loss on) also give `ctc_targets` (padded with ctc_aux.PAD) and `ctc_lengths`; rows
    that carry `valid_frames` (SpecAugment on) also give the stacked `valid_frames`, and rows with a
    `window` (#145) their windows and the first row's coin."""
    def collate(batch):
        input_features = torch.stack([b["input_features"] for b in batch])
        for b in batch:
            assert len(b["decoder_input_ids"]) == len(b["labels"])
        max_len = max(len(b["labels"]) for b in batch)
        dec_in = torch.full((len(batch), max_len), pad_token_id, dtype=torch.long)
        labels = torch.full((len(batch), max_len), -100, dtype=torch.long)
        for i, b in enumerate(batch):
            n = len(b["labels"])
            dec_in[i, :n] = b["decoder_input_ids"]
            labels[i, :n] = b["labels"]
        out = {"input_features": input_features, "decoder_input_ids": dec_in, "labels": labels}
        if "ctc_ids" in batch[0]:
            lengths = torch.tensor([len(b["ctc_ids"]) for b in batch], dtype=torch.long)
            targets = torch.full((len(batch), max(int(lengths.max()), 1)), ctc_aux.PAD, dtype=torch.long)
            for i, b in enumerate(batch):
                targets[i, :len(b["ctc_ids"])] = b["ctc_ids"]
            out.update(ctc_targets=targets, ctc_lengths=lengths)
        if "valid_frames" in batch[0]:
            out["valid_frames"] = torch.stack([b["valid_frames"] for b in batch])
        if "window" in batch[0]:
            out["window"] = torch.tensor([b["window"] for b in batch], dtype=torch.long)
            out["window_coin"] = batch[0]["window_coin"]
        if "fixed_window" in batch[0]:
            out["fixed_window"] = torch.stack([b["fixed_window"] for b in batch])
            out["sound_s"] = [b["sound_s"] for b in batch]
        return out
    return collate


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--manifests", nargs="+", required=True, help="one or more manifest.jsonl files")
    ap.add_argument("--base-model", default="openai/whisper-large-v3-turbo")
    ap.add_argument("--run-name", required=True)
    ap.add_argument("--models-dir", default="/work/models")
    ap.add_argument("--log-dir", default="/work/logs/train")
    ap.add_argument("--batch-size", type=int, default=4)
    ap.add_argument("--grad-accum", type=int, default=4)
    ap.add_argument("--lr", type=float, default=1e-4)
    ap.add_argument("--max-steps", type=int, default=60,
                     help="hard cap on step count; combined with --deadline-epoch if both given "
                          "(whichever is reached first stops training)")
    ap.add_argument("--deadline-epoch", type=float, default=None,
                     help="Unix epoch seconds (float); training stops once time.time() reaches "
                          "this, checked once per optimizer step. This is the P3 pipeline's "
                          "primary stop condition (wall-clock-bounded, not step-count-bounded) -- "
                          "produced by deadline_util.parse_deadline() from an explicit-offset ISO "
                          "string, never a naive one (see deadline_util.py's docstring for why).")
    ap.add_argument("--warmup-steps", type=int, default=0,
                     help="linear LR warmup from 0 to --lr over this many steps, then held constant "
                          "unless --lr-decay is given (without a decay there is no natural endpoint "
                          "under a wall-clock deadline)")
    ap.add_argument("--lr-decay", choices=rt.DECAY_KINDS, default="none",
                     help="LR after the warmup: none (default, held constant -- what every run before "
                          "this option did), or linear / cosine down to ~0 at --max-steps. One curve "
                          "over the whole run: a resume continues it (the step counter is in the "
                          "checkpoint), it never restarts. --max-steps is then part of what a resume "
                          "is compared on. With --deadline-epoch the decay still ends at --max-steps, "
                          "so a run stopped earlier by the deadline stops above 0")
    ap.add_argument("--weight-decay", type=float, default=None,
                     help="AdamW weight decay on the LoRA parameters (and the CTC head). Default: not "
                          "passed, so torch's AdamW default applies, which is 0.01 -- what every run "
                          "before this option trained with. `--weight-decay 0.01` is therefore "
                          "bit-identical to leaving it out; 0 switches the decay off")
    ap.add_argument("--eval-every", type=int, default=20,
                     help="legacy/back-compat alias: if --checkpoint-every is not given, checkpoints "
                          "save on this cadence instead (matches the original P2 smoke-test behaviour)")
    ap.add_argument("--checkpoint-every", type=int, default=None,
                     help="save a checkpoint every N steps; defaults to --eval-every if not given")
    ap.add_argument("--dev-manifest", default=None,
                     help="optional single manifest.jsonl (rows may use absolute audio paths) used "
                          "to log dev loss on a schedule; it never stops the run early. Without "
                          "--keep-best-dev it also never selects a checkpoint")
    ap.add_argument("--keep-best-dev", action="store_true",
                     help="after every dev-loss evaluation, when it is the lowest so far, save the "
                          "adapter (and the CTC head) to <checkpoint-dir>/best-dev/ with best.json "
                          "(step, value). With the CTC loss on the dev CE is compared (dev_ce), "
                          "not the weighted total. Needs --dev-manifest. A resume takes the best "
                          "back from best.json. Merge it with merge_and_convert.sh --best-dev. "
                          "Default off: nothing is written")
    ap.add_argument("--dev-loss-every", type=int, default=250,
                     help="compute+log mean dev loss every N steps when --dev-manifest is given")
    ap.add_argument("--lora-r", type=int, default=32)
    ap.add_argument("--lora-alpha", type=int, default=64)
    ap.add_argument("--lora-dropout", type=float, default=0.05)
    ap.add_argument("--gradient-checkpointing", action="store_true", default=True)
    ap.add_argument("--no-gradient-checkpointing", dest="gradient_checkpointing", action="store_false")
    ap.add_argument("--seed", type=int, default=0)
    ap.add_argument("--timestamp-fraction", type=float, default=0.5,
                     help="round 3.1: share of rows (deterministic per row) trained with timestamp labels")
    ap.add_argument("--prompt-fraction", type=float, default=0.5,
                     help="round 3.2: share of rows (deterministic per row) trained with a "
                          "<|startofprev|> prompt (half term list, half previous text)")
    # The two vocabulary lists are the maintainer's personal terms and are NOT in
    # the repository; see tools/gpu-train/README.md for the file formats.
    ap.add_argument("--ctc-weight", type=float, default=0.0,
                     help="#91: weight of the CTC auxiliary loss on the encoder, total loss = "
                          "(1 - w) * CE + w * CTC. 0 (default) = off: the run is exactly what it was "
                          "without this option. 0.1 to 0.3 is the range to try")
    ap.add_argument("--ctc-targets", choices=["chars"], default="chars",
                     help="what the CTC head spells: chars = the characters of the training texts "
                          "(CJK, letters, digits, punctuation). Only used when --ctc-weight > 0")
    ap.add_argument("--spec-augment", action="store_true",
                     help="SpecAugment on the log-mel input of the TRAINING batches only (never the "
                          "dev loss): zero out random mel bands and time bands, per sample, drawn from "
                          "the run's seeded RNG (a resume replays it). Time bands stay inside the "
                          "clip's real frames, not the 30 s padding. Default off")
    ap.add_argument("--freq-mask-param", type=int, default=None,
                     help="--spec-augment: each frequency band is up to this many mel bins wide "
                          "(default 15 of 128)")
    ap.add_argument("--num-freq-masks", type=int, default=None,
                     help="--spec-augment: frequency bands per sample (default 2)")
    ap.add_argument("--time-mask-param", type=int, default=None,
                     help="--spec-augment: each time band is up to this many 10 ms frames wide "
                          "(default 50 = 0.5 s)")
    ap.add_argument("--num-time-masks", type=int, default=None,
                     help="--spec-augment: time bands per sample (default 2)")
    ap.add_argument("--ctc-norm", choices=ctc_aux.NORMS, default="target",
                     help="how the CTC loss is normalised (needs --ctc-weight > 0 when not the default): "
                          "target (default, what every CTC run so far used) = each utterance's summed "
                          "NLL divided by its text length; a fresh head starts around 1700, so even at "
                          "weight 0.1 it swamps the CE (v3t2, 2026-12-14). frames = divided by the "
                          "number of encoder input frames, which are the full padded window (the "
                          "padding is trained as blank), then the batch mean; a fresh head starts "
                          "around ln(classes), about 8")
    ap.add_argument("--ctc-warmup-steps", type=int, default=0,
                     help="the CTC weight ramps linearly from 0 to --ctc-weight over the first N "
                          "optimizer steps (step k uses weight * min(1, k / N)); 0 (default) = the "
                          "full weight from step 1. Needs --ctc-weight > 0. A resume continues the "
                          "ramp. The dev loss always uses the full weight")
    ap.add_argument("--max-grad-norm", type=float, default=None,
                     help="clip the global gradient norm to this value (after the GradScaler "
                          "unscales); the step line then also shows gnorm=<norm before clipping>. "
                          "Default: no clipping, as before")
    ap.add_argument("--distill-teacher", default=None,
                     help="#111: directory of a merged plain Whisper model (merge_adapter.py's output) "
                          "with the same vocabulary and mel bins. With --distill-weight > 0 it runs "
                          "frozen next to the student on every training batch and the total loss "
                          "becomes the ordinary loss + weight * T^2 * KL(teacher || student)")
    ap.add_argument("--distill-weight", type=float, default=0.0,
                     help="weight of the distillation term, added to the unchanged ordinary loss. "
                          "0 (default) = off: the teacher is not even loaded and the run is exactly "
                          "what it was without these options")
    ap.add_argument("--distill-temperature", type=float, default=1.0,
                     help="both logits are divided by T before the softmax; the term is scaled by T^2")
    ap.add_argument("--distill-teacher-input", choices=distill.TEACHER_INPUTS, default="clean",
                     help="what the teacher hears when --spec-augment is on: clean (default) = the "
                          "batch before masking, augmented = the student's own masked features")
    ap.add_argument("--noise-pool", default=None,
                    help="#177: manifest.jsonl of a noise pool (noise_mix.py); training rows with a text "
                         "get background noise mixed in (dev rows never do)")
    ap.add_argument("--noise-prob", type=float, default=0.5,
                    help="share of (row, pass) that gets noise (needs --noise-pool)")
    ap.add_argument("--noise-snr-min", type=float, default=0.0, help="lowest SNR in dB (uniform in dB)")
    ap.add_argument("--noise-snr-max", type=float, default=30.0, help="highest SNR in dB")
    ap.add_argument("--short-window-share", type=float, default=0.0,
                    help="#145: share of the micro-batches computed on encoder windows cut to each clip's "
                         "length plus a margin (short_window.py) instead of 30 s. 0 (default) = off: the "
                         "run is exactly what it was without this option. With --dev-manifest the dev loss "
                         "is then also computed on short windows (clip + 2 s, at least 5 s) and "
                         "--keep-best-dev compares the mean of the two")
    ap.add_argument("--windows", default=None, metavar="SECONDS:SHARE,...",
                    help="#145: one encoder window for a whole micro-batch, e.g. "
                         "30:0.5,10:0.25,15:0.125,20:0.125 (the shares are of the micro-batches and add up to 1). "
                         "A row only gets a window that holds its whole sound; a row with `pin_window` in the "
                         "manifest gets that one. Rows, prompts and noise are those of a run without it, only "
                         "their grouping changes. Exit code 6 when a clip does not fit its window. Not with "
                         "--short-window-share. Default: off, the run is exactly what it was without this option. "
                         "The dev loss stays on the full window")
    ap.add_argument("--stop-at-step", type=int, default=None,
                     help="stop, with a final checkpoint, once this many steps are done, without "
                          "touching --max-steps (which fixes the LR curve): for a pilot that must see "
                          "the real run's first steps. A later run with the same command continues")
    ap.add_argument("--checkpoint-dir", default=None,
                     help="where the full resumable checkpoints (ckpt-<step>/) and progress.json go "
                          "(default: <models-dir>/<run-name>/checkpoints). Point it at Google Drive "
                          "on Colab. See tools/gpu-train/README.md")
    ap.add_argument("--resume", default="auto",
                     help="auto: continue from the latest complete checkpoint in --checkpoint-dir "
                          "(start fresh if there is none); none: start fresh (refused if the "
                          "directory already holds checkpoints); or a ckpt-<step> directory. A "
                          "checkpoint made with a different base model, data or key "
                          "hyperparameters is refused, with the differences listed")
    ap.add_argument("--keep-checkpoints", type=int, default=2,
                     help="keep the newest N periodic checkpoints (the final one is always kept)")
    ap.add_argument("--keep-adapters-every", type=int, default=None, metavar="N",
                     help="also keep the adapter (and the CTC head) of every N-th step in "
                          "<checkpoint-dir>/adapter-<step>/, without the optimizer state and never "
                          "pruned, e.g. to average them. Default off: nothing is written")
    ap.add_argument("--init-adapter", default=None, metavar="FOLDER",
                     help="#548: begin this run from the LoRA weights of a finished adapter of this trainer "
                          "(ckpt-<step>/adapter, best-dev or adapter-<step>), and with --ctc-weight > 0 "
                          "from the CTC head that belongs to it. Everything else is a new run: step 0, "
                          "optimizer, LR curve, data order. An adapter of another kind, base shape or "
                          "character set is refused (exit code 3). Not --resume, which continues a run")
    ap.add_argument("--hotwords-file", default=os.environ.get("WW_HOTWORDS_FILE"),
                     help="the live hotwords string: one line, terms separated by commas "
                          "(default: $WW_HOTWORDS_FILE; required)")
    ap.add_argument("--terms-file", default=os.environ.get("WW_TERMS_FILE"),
                     help="extra prompt terms: one term per line, '#' starts a comment line "
                          "(default: $WW_TERMS_FILE; required)")
    args = ap.parse_args()
    for flag, env, value in (("--hotwords-file", "WW_HOTWORDS_FILE", args.hotwords_file),
                             ("--terms-file", "WW_TERMS_FILE", args.terms_file)):
        if not value:
            ap.error(f"{flag} is required (or set ${env}); see tools/gpu-train/README.md")
        if not os.path.isfile(value):
            ap.error(f"{flag}: no such file: {value} (see tools/gpu-train/README.md)")
    if not 0.0 <= args.ctc_weight <= 1.0:
        ap.error(f"--ctc-weight must be between 0 and 1, got {args.ctc_weight}")
    if args.ctc_warmup_steps < 0:
        ap.error(f"--ctc-warmup-steps must not be negative, got {args.ctc_warmup_steps}")
    if (args.ctc_norm != "target" or args.ctc_warmup_steps) and not args.ctc_weight > 0:
        ap.error("--ctc-norm / --ctc-warmup-steps need --ctc-weight > 0 (they would do nothing)")
    if args.max_grad_norm is not None and not args.max_grad_norm > 0:
        ap.error(f"--max-grad-norm must be positive, got {args.max_grad_norm}")
    if args.distill_weight < 0:
        ap.error(f"--distill-weight must not be negative, got {args.distill_weight}")
    if not args.distill_temperature > 0:
        ap.error(f"--distill-temperature must be positive, got {args.distill_temperature}")
    if args.distill_weight > 0 and not args.distill_teacher:
        ap.error("--distill-weight needs --distill-teacher")
    if args.distill_teacher and not os.path.isdir(args.distill_teacher):
        ap.error(f"--distill-teacher: no such directory: {args.distill_teacher}")
    noise_given = [f for f, v, d in (("--noise-prob", args.noise_prob, 0.5),
                                     ("--noise-snr-min", args.noise_snr_min, 0.0),
                                     ("--noise-snr-max", args.noise_snr_max, 30.0)) if v != d]
    if noise_given and not args.noise_pool:
        ap.error(f"{', '.join(noise_given)} given without --noise-pool (they would do nothing)")
    if args.noise_pool and not os.path.isfile(args.noise_pool):
        ap.error(f"--noise-pool: no such file: {args.noise_pool}")
    if args.noise_pool and not 0.0 < args.noise_prob <= 1.0:
        ap.error(f"--noise-prob must be in (0, 1], got {args.noise_prob}")
    if args.noise_pool and not args.noise_snr_min <= args.noise_snr_max:
        ap.error(f"--noise-snr-min {args.noise_snr_min} is above --noise-snr-max {args.noise_snr_max}")
    if not 0.0 <= args.short_window_share <= 1.0:
        ap.error(f"--short-window-share must be between 0 and 1, got {args.short_window_share}")
    if args.short_window_share > 0 and args.distill_weight > 0:
        ap.error("--short-window-share with --distill-weight is not supported (the teacher reads 30 s)")
    window_spec = None
    if args.windows is not None:
        try:
            window_spec = fixed_windows.parse(args.windows)
        except ValueError as e:
            ap.error(f"--windows: {e}")
        if args.short_window_share > 0:
            ap.error("--windows with --short-window-share: two ways of shortening the window, take one")
        if args.distill_weight > 0:
            ap.error("--windows with --distill-weight is not supported (the teacher reads 30 s)")
        if IS_DISTRIBUTED:
            ap.error("--windows runs on one card only")
    if args.stop_at_step is not None and args.stop_at_step < 1:
        ap.error(f"--stop-at-step must be at least 1, got {args.stop_at_step}")
    if args.keep_adapters_every is not None and args.keep_adapters_every < 1:
        ap.error(f"--keep-adapters-every must be at least 1, got {args.keep_adapters_every}")
    if args.init_adapter and not init_adapter.is_adapter_folder(args.init_adapter):
        ap.error(f"--init-adapter: no {init_adapter.CONFIG_FILE} and {init_adapter.WEIGHTS_FILE} in "
                 f"{args.init_adapter}")
    if args.keep_best_dev and not args.dev_manifest:
        ap.error("--keep-best-dev needs --dev-manifest (the dev loss it compares)")
    if args.weight_decay is not None and args.weight_decay < 0:
        ap.error(f"--weight-decay must not be negative, got {args.weight_decay}")
    if args.lr_decay != "none" and args.max_steps <= args.warmup_steps:
        ap.error(f"--lr-decay {args.lr_decay} needs --max-steps ({args.max_steps}) larger than "
                 f"--warmup-steps ({args.warmup_steps})")
    spec_given = [f for f, v in (("--freq-mask-param", args.freq_mask_param),
                                 ("--num-freq-masks", args.num_freq_masks),
                                 ("--time-mask-param", args.time_mask_param),
                                 ("--num-time-masks", args.num_time_masks)) if v is not None]
    if spec_given and not args.spec_augment:
        ap.error(f"{', '.join(spec_given)} given without --spec-augment (they would do nothing)")
    spec_cfg = None
    if args.spec_augment:
        spec_cfg = {"freq_mask_param": 15 if args.freq_mask_param is None else args.freq_mask_param,
                    "num_freq_masks": 2 if args.num_freq_masks is None else args.num_freq_masks,
                    "time_mask_param": 50 if args.time_mask_param is None else args.time_mask_param,
                    "num_time_masks": 2 if args.num_time_masks is None else args.num_time_masks}
        if min(spec_cfg.values()) < 0:
            ap.error(f"--spec-augment settings must not be negative: {spec_cfg}")
        if spec_cfg["time_mask_param"] > 3000:
            ap.error(f"--time-mask-param {spec_cfg['time_mask_param']} is wider than Whisper's 3000 frames")
        if not spec_augment.is_enabled(**spec_cfg):
            ap.error(f"--spec-augment with these settings masks nothing: {spec_cfg}")

    if args.checkpoint_every is None:
        args.checkpoint_every = args.eval_every

    torch.manual_seed(args.seed)

    if IS_DISTRIBUTED:
        torch.cuda.set_device(LOCAL_RANK)
        dist.init_process_group(backend="nccl")

    out_dir = os.path.join(args.models_dir, args.run_name)
    os.makedirs(out_dir, exist_ok=True)
    os.makedirs(args.log_dir, exist_ok=True)
    log_path = os.path.join(args.log_dir, f"{args.run_name}.log")
    # Only rank 0 writes the shared log file (concurrent writers would
    # interleave lines); every rank still prints to its own stdout (captured
    # separately per-rank by torchrun) so a non-main rank's crash is visible.
    log_f = open(log_path, "a", encoding="utf-8") if IS_MAIN else None

    def log(msg):
        line = f"[{time.strftime('%Y-%m-%d %H:%M:%S')}] rank{RANK}: {msg}"
        print(line, flush=True)
        if log_f is not None:
            log_f.write(line + "\n")
            log_f.flush()

    log(f"args={vars(args)} world_size={WORLD_SIZE} distributed={IS_DISTRIBUTED}")
    log(f"torch.cuda.is_available()={torch.cuda.is_available()}")
    if torch.cuda.is_available():
        log(f"cuda device: {torch.cuda.get_device_name(LOCAL_RANK)}")

    # Full-state checkpoints (resumable_train.py). Every rank decides identically, so a refusal
    # makes all ranks exit together.
    ckpt_root = args.checkpoint_dir or os.path.join(out_dir, "checkpoints")
    manager = rt.CheckpointManager(ckpt_root, keep_last=args.keep_checkpoints, rank=RANK,
                                   world=WORLD_SIZE, barrier=dist.barrier if IS_DISTRIBUTED else None,
                                   log=log)
    manager.remove_stale_tmp()
    try:
        resume_dir = rt.resolve_resume(args.resume, manager)
    except rt.ResumeRefused as e:
        log(f"RESUME REFUSED: {e}")
        if log_f is not None:
            log_f.close()
        sys.exit(3)
    log(f"checkpoint dir: {ckpt_root} (keep {args.keep_checkpoints}); "
        f"resume: {resume_dir or 'no, starting from step 0'}")

    log("loading processor + base model (fp16)...")
    processor = WhisperProcessor.from_pretrained(args.base_model, language="zh", task="transcribe")
    model = WhisperForConditionalGeneration.from_pretrained(args.base_model, torch_dtype=torch.float16)
    model.generation_config.language = "zh"
    model.generation_config.task = "transcribe"
    model.generation_config.forced_decoder_ids = None
    model.config.forced_decoder_ids = None

    if args.gradient_checkpointing:
        # use_reentrant=False: reentrant checkpointing (this call's old
        # default) re-enters autograd in a way that DDP's gradient-sync
        # reducer cannot always see cleanly -- measured here (2-GPU DDP
        # smoke test): every parameter came back "did not receive grad" on
        # the 2nd rank with reentrant checkpointing, and switching to the
        # non-reentrant implementation (the modern default upstream) fixed
        # it outright. No effect on the undistributed (round-1) path other
        # than switching which checkpointing implementation runs.
        model.gradient_checkpointing_enable(gradient_checkpointing_kwargs={"use_reentrant": False})
        model.config.use_cache = False

    lora_config = LoraConfig(
        r=args.lora_r,
        lora_alpha=args.lora_alpha,
        lora_dropout=args.lora_dropout,
        target_modules=TARGET_MODULES,
        bias="none",
    )
    model = get_peft_model(model, lora_config)
    if IS_MAIN:
        model.print_trainable_parameters()
    # Recorded in every meta.json, for a later --init-adapter; a resume is not compared on it
    base_sha256 = init_adapter.base_digest(args.base_model)
    log(f"base model: {args.base_model} (sha256 of the weights {base_sha256})")
    # What a resume is compared on (resumable_train.COMPAT_KEYS plus these). The architecture is
    # read from the loaded model, so a different checkpoint of the same name is caught too.
    base_cfg = model.config
    fingerprint = rt.build_fingerprint(
        args, WORLD_SIZE,
        arch=[base_cfg.encoder_layers, base_cfg.decoder_layers, base_cfg.num_mel_bins,
              base_cfg.d_model, base_cfg.vocab_size],
        data_sha256=rt.files_digest(args.manifests),
        hotwords_sha256=rt.file_sha256(args.hotwords_file),
        terms_sha256=rt.file_sha256(args.terms_file))
    # What a resume is also compared on, added ONLY when the option is on: a run without these
    # options keeps the fingerprint it always had, so its old checkpoints still resume.
    if args.weight_decay is not None:
        fingerprint["weight_decay"] = args.weight_decay
    if args.max_grad_norm is not None:
        fingerprint["max_grad_norm"] = args.max_grad_norm
        log(f"gradient clipping: global norm <= {args.max_grad_norm} (step lines show gnorm)")
    if args.lr_decay != "none":
        fingerprint["lr_decay"] = {"kind": args.lr_decay, "total_steps": args.max_steps}
    if spec_cfg is not None:
        if spec_cfg["freq_mask_param"] > base_cfg.num_mel_bins:
            ap.error(f"--freq-mask-param {spec_cfg['freq_mask_param']} is wider than the model's "
                     f"{base_cfg.num_mel_bins} mel bins")
        fingerprint["spec_augment"] = dict(spec_cfg)
        log(f"spec-augment: freq_mask_param={spec_cfg['freq_mask_param']} "
            f"num_freq_masks={spec_cfg['num_freq_masks']} time_mask_param={spec_cfg['time_mask_param']} "
            f"num_time_masks={spec_cfg['num_time_masks']} (training batches only; time bands inside the "
            f"clip's real frames; seeded by --seed={args.seed})")
    if args.lr_decay != "none":
        log(f"lr schedule: warmup {args.warmup_steps} steps, then {args.lr_decay} decay to ~0 at step "
            f"{args.max_steps}" + ("; --deadline-epoch may stop the run before the decay is finished"
                                   if args.deadline_epoch is not None else ""))
    if args.weight_decay is not None:
        log(f"AdamW weight decay: {args.weight_decay}")

    def refuse_init(e):
        log(f"INIT ADAPTER REFUSED: {e}")
        if log_f is not None:
            log_f.close()
        sys.exit(3)

    # --init-adapter (#548): the weights of a finished adapter in place of the new LoRA's. A resume of
    # this run overwrites them with its own checkpoint; the digests in the fingerprint refuse a
    # checkpoint that began elsewhere.
    if args.init_adapter:
        try:
            digest, source_base, warning = init_adapter.load_adapter(
                model, args.init_adapter, r=args.lora_r, alpha=args.lora_alpha,
                target_modules=TARGET_MODULES, arch=fingerprint["arch"],
                base_model=args.base_model, base_sha256=base_sha256)
        except init_adapter.InitRefused as e:
            refuse_init(e)
        fingerprint["init_adapter"] = {"adapter_sha256": digest, "ctc_head_sha256": None}
        log(f"init adapter: {args.init_adapter} (sha256 {digest[:16]}, trained on {source_base}); "
            f"optimizer, LR curve and data order are new")
        if warning:
            log(warning)
    model.cuda(LOCAL_RANK)
    if IS_DISTRIBUTED:
        # find_unused_parameters=False: every LoRA + frozen-base parameter is
        # exercised on every forward pass (no conditional branches skip a
        # module), so the cheaper static graph assumption holds.
        model = DDP(model, device_ids=[LOCAL_RANK], find_unused_parameters=False)

    rows = load_manifest_rows(args.manifests)
    log(f"loaded {len(rows)} training rows from {args.manifests}")

    # CTC auxiliary loss (#91): the character set comes from the training texts, the head is a
    # Linear on the encoder output kept OUTSIDE the Whisper module (so it can never be exported
    # with it) and trained by the same optimizer. Off (weight 0): none of this exists.
    charset = ctc_head = None
    if args.ctc_weight > 0:
        charset = ctc_aux.Charset.build(r["text"] for r in rows)
        ctc_head = ctc_aux.make_head(base_cfg.d_model, charset).cuda(LOCAL_RANK)
        if args.init_adapter:
            try:
                digest = init_adapter.load_head(ctc_head, args.init_adapter, charset)
            except init_adapter.InitRefused as e:
                refuse_init(e)
            fingerprint["init_adapter"]["ctc_head_sha256"] = digest
            log(f"init CTC head: the one of {args.init_adapter} (sha256 {digest[:16]}, the same "
                f"{charset.num_classes - 1} characters)")
        if IS_DISTRIBUTED:
            ctc_aux.sync_head_grads(ctc_head, WORLD_SIZE, dist)
        fingerprint["ctc"] = {"weight": args.ctc_weight, "targets": args.ctc_targets,
                              "classes": charset.num_classes, "charset_sha256": charset.sha256()}
        # added only when not the default, so the fingerprint of an older CTC run is unchanged
        if args.ctc_norm != "target":
            fingerprint["ctc"]["norm"] = args.ctc_norm
        if args.ctc_warmup_steps:
            fingerprint["ctc"]["warmup_steps"] = args.ctc_warmup_steps
        log(f"CTC auxiliary loss: weight={args.ctc_weight} targets={args.ctc_targets} "
            f"classes={charset.num_classes} (characters + blank), head {base_cfg.d_model} -> "
            f"{charset.num_classes}")
        if args.ctc_norm != "target":
            log(f"CTC normalisation: {args.ctc_norm} (each utterance's summed NLL / the "
                f"{base_cfg.max_source_positions} encoder input frames, then the batch mean)")
        if args.ctc_warmup_steps:
            log(f"CTC weight warm-up: 0 -> {args.ctc_weight} linearly over the first "
                f"{args.ctc_warmup_steps} optimizer steps (the dev loss uses the full weight)")

    # Online distillation (#111, arm B): the frozen teacher lives OUTSIDE the student (not in peft, DDP,
    # the optimizer or any checkpoint). Off (weight 0): it is not loaded and nothing below exists.
    teacher = None
    if args.distill_weight > 0:
        teacher = distill.load_teacher(args.distill_teacher, base_cfg)
        teacher.cuda(LOCAL_RANK)
        fingerprint["distill"] = {"teacher_sha256": distill.teacher_digest(args.distill_teacher),
                                  "weight": args.distill_weight, "temperature": args.distill_temperature,
                                  "teacher_input": args.distill_teacher_input}
        log(f"distillation: teacher {args.distill_teacher} ({teacher.config.decoder_layers} decoder layers, "
            f"sha256 {fingerprint['distill']['teacher_sha256'][:16]}) weight={args.distill_weight} "
            f"temperature={args.distill_temperature} teacher_input={args.distill_teacher_input} "
            "(training batches only; the dev loss stays the ordinary one)")
    elif args.distill_teacher:
        log("distillation: --distill-weight is 0, the teacher is not loaded")

    dev_rows = None
    if args.dev_manifest and IS_MAIN:
        # Dev-loss logging is IS_MAIN-only: it is forward-only (no .backward()
        # call), so it never touches DDP's gradient-sync reducer hooks and
        # needs no participation from the other rank(s).
        dev_rows = load_manifest_rows([args.dev_manifest])
        log(f"loaded {len(dev_rows)} dev rows from {args.dev_manifest} "
            + ("(its dev loss picks the adapter kept in best-dev/; --keep-best-dev)" if args.keep_best_dev
               else "(logging only -- never used for checkpoint selection)"))

    # Round 3.1 sanity: the model must prepend the SOT itself, and the
    # timestamp ids must be real (not unk).
    tok = processor.tokenizer
    sot_id = tok.convert_tokens_to_ids("<|startoftranscript|>")
    dec_start = (model.module if IS_DISTRIBUTED else model).config.decoder_start_token_id
    assert dec_start == sot_id, f"decoder_start_token_id={dec_start} != SOT id {sot_id}"
    log(f"label ids: SOT={sot_id} decoder_start_token_id={dec_start} "
        f"<|0.00|>={tok.convert_tokens_to_ids('<|0.00|>')} <|1.00|>={tok.convert_tokens_to_ids('<|1.00|>')} "
        f"<|30.00|>={tok.convert_tokens_to_ids('<|30.00|>')} <|notimestamps|>={tok.convert_tokens_to_ids('<|notimestamps|>')} "
        f"unk={tok.unk_token_id}")
    term_vocab = load_term_vocab(args.hotwords_file, args.terms_file)
    live_text = load_live_text(args.hotwords_file)
    log(f"prompt term vocabulary: {len(term_vocab)} terms "
        f"(hotwords file {args.hotwords_file}, terms file {args.terms_file})")
    # --noise-pool (#177): the sampler is made first so the dataset can read its pass number
    sampler = rt.EpochSampler(len(rows), seed=args.seed, rank=RANK, world=WORLD_SIZE)
    # --windows (#145): another order of the same rows, so that one micro-batch is one window
    count = switch = None
    if window_spec is not None:
        try:
            sampler = fixed_windows.WindowSampler(rows, args.seed, window_spec, args.batch_size)
            planned = sampler.planned()
        except ValueError as e:
            log(f"WINDOWS REFUSED: {e}")
            if log_f is not None:
                log_f.close()
            sys.exit(3)
        count = fixed_windows.Count(window_spec)
        switch = short_window.ShortWindow(model.get_base_model().model)
        fingerprint["windows"] = fixed_windows.fingerprint(window_spec, len(sampler.pins))
        log(f"fixed windows: {fingerprint['windows']}; micro-batches of pass 0 by window (s): "
            f"{dict(sorted(planned.items()))}; the dev loss is on the full window")
    mixer = None
    if args.noise_pool:
        mixer = noise_mix.NoiseMixer(args.noise_pool, args.seed, args.noise_prob,
                                     args.noise_snr_min, args.noise_snr_max)
        # added only when on: a run without it keeps the fingerprint it always had
        fingerprint["noise"] = mixer.fingerprint()
        log(f"noise mixing: pool {args.noise_pool} ({len(mixer.rows)} clips, sha256 "
            f"{mixer.manifest_sha256[:16]}) prob={args.noise_prob} SNR U({args.noise_snr_min}, "
            f"{args.noise_snr_max}) dB; {sum(not r['text'].strip() for r in rows)} empty-text rows "
            f"are never mixed; dev rows are never mixed")
    windows = short = None
    if args.short_window_share > 0:
        short = short_window.ShortWindow((model.module if IS_DISTRIBUTED else model).get_base_model().model)
        fingerprint["short_window"] = short_window.fingerprint(args.short_window_share)

        def windows(key, seconds):
            return (short_window.draw_window(seconds, args.seed, key, sampler.epoch),
                    short_window.batch_coin(args.seed, key, sampler.epoch))
        log(f"short encoder windows: {fingerprint['short_window']}")
    dataset = WhisperASRDataset(rows, processor, timestamp_fraction=args.timestamp_fraction,
                                label_seed=args.seed, prompt_fraction=args.prompt_fraction,
                                term_vocab=term_vocab, live_text=live_text, charset=charset,
                                with_valid_frames=spec_cfg is not None, noise=mixer,
                                epoch_of=lambda: sampler.epoch, windows=windows)
    if count is not None:
        dataset.window_of = sampler.window_of
    log(f"timestamp-label rows: {dataset.n_timestamp_rows()}/{len(rows)} "
        f"(fraction requested {args.timestamp_fraction})")
    log(f"prompt rows: {dataset.prompt_kind_counts()} (fraction requested {args.prompt_fraction}); "
        f"<|startofprev|>={dataset.sop_id}")
    collate = make_collate_fn(processor.tokenizer.pad_token_id)
    # num_workers=0 (main-process loading) deliberately: num_workers>0 needs
    # /dev/shm for its worker IPC, and this container's default docker-run
    # shm-size (64MB) is too small -- measured here as a DataLoader worker
    # dying with "Bus error" partway through the smoke run. The dataset is
    # tiny for this pilot, so single-process loading costs nothing.
    # The sampler (one per rank, a pure function of seed/epoch/rank) and a DataLoader with its own
    # generator make "epoch + batches consumed" a complete description of the data position, which
    # is what lets a resumed run see exactly the batches the uninterrupted run would have.
    assert sampler.n == len(dataset)
    loader = rt.make_loader(dataset, sampler, args.batch_size, collate)

    # weight_decay is passed only when --weight-decay is given: otherwise AdamW applies its own
    # default (0.01), which is what every run before the option trained with.
    optimizer = torch.optim.AdamW(
        [p for p in model.parameters() if p.requires_grad]
        + ([] if ctc_head is None else list(ctc_head.parameters())), lr=args.lr,
        **({} if args.weight_decay is None else {"weight_decay": args.weight_decay})
    )
    scaler = torch.cuda.amp.GradScaler()
    # Linear warmup from 0 -> args.lr over --warmup-steps steps (the step about to run, 1-indexed,
    # uses lr * min(1, step / warmup)), then held constant, or with --lr-decay decayed to ~0 at
    # --max-steps; a scheduler object so that its state goes into the checkpoint.
    scheduler = rt.make_scheduler(optimizer, args.warmup_steps, args.lr_decay, args.max_steps)

    dev_loader = None
    if dev_rows is not None:
        dev_dataset = WhisperASRDataset(dev_rows, processor, timestamp_fraction=args.timestamp_fraction,
                                        label_seed=args.seed, prompt_fraction=args.prompt_fraction,
                                        term_vocab=term_vocab, live_text=live_text, charset=charset,
                                        windows=None if short is None else
                                        lambda key, seconds: (short_window.window(seconds, 2.0, 5.0), 0.0))
        dev_loader = DataLoader(
            dev_dataset,
            batch_size=args.batch_size,
            shuffle=False,
            collate_fn=collate,
            num_workers=0,
            drop_last=False,
        )

    def run_dev_loss():
        """dev_pass() on the full window; with --short-window-share also on short windows, whose parts
        are added as `<part>_short` (`loss_short` when the CTC loss is off)."""
        loss, parts = dev_pass(short_windows=False)
        if short is not None:
            loss_s, parts_s = dev_pass(short_windows=True)
            parts = {**parts, **{f"{name}_short": v for name, v in (parts_s or {"loss": loss_s}).items()}}
        return loss, parts

    def dev_pass(short_windows):
        """(mean loss, {part: mean}) over the full dev set, no_grad, model restored to train()
        mode afterward. The parts (CE and CTC) are empty when the CTC loss is off. Logged, and with
        --keep-best-dev it picks the adapter kept in best-dev/; it never stops a run early.
        SpecAugment is never applied here. IS_MAIN-only when distributed -- see the dev_rows
        load-guard above."""
        model.eval()
        total_loss = 0.0
        part_sums = {}
        total_batches = 0
        with torch.no_grad():
            for batch in dev_loader:
                input_features = batch["input_features"].cuda(LOCAL_RANK).half()
                labels = batch["labels"].cuda(LOCAL_RANK)
                dec_in = batch["decoder_input_ids"].cuda(LOCAL_RANK)
                ctx = batch["window"].cuda(LOCAL_RANK) if short_windows else None
                if short is not None:
                    short.set(ctx)
                if switch is not None:
                    switch.set(None)        # the last training micro-batch may have left a short window
                with torch.autocast(device_type="cuda", dtype=torch.float16):
                    out = model(input_features=input_features, decoder_input_ids=dec_in, labels=labels)
                    result = ctc_aux.loss_from_output(out, batch, ctc_head, args.ctc_weight,
                                                      norm=args.ctc_norm, windows=ctx)
                if isinstance(result, tuple):
                    result, parts = result
                    for name, value in parts.items():
                        part_sums[name] = part_sums.get(name, 0.0) + value.item()
                total_loss += result.item()
                total_batches += 1
        model.train()
        base_model = model.module if IS_DISTRIBUTED else model
        if args.gradient_checkpointing:
            base_model.config.use_cache = False
        n = max(total_batches, 1)
        return total_loss / n, {name: total / n for name, total in part_sums.items()}

    def dev_loss_text(loss, parts):
        """`dev_loss=0.1234`; with CTC on, plus `dev_ce=` and `dev_ctc=` (dev_loss is then the
        weighted total, dev_ce the number to compare with a run without CTC)."""
        return f"dev_loss={loss:.4f}" + "".join(f" dev_{name}={v:.4f}" for name, v in parts.items())

    model.train()
    unwrapped = model.module if IS_DISTRIBUTED else model

    # --keep-best-dev: with the CTC loss on the dev CE is compared (the weighted total also holds
    # the CTC term, which keeps falling after the decoder has started to overfit).
    keeper = None
    if args.keep_best_dev and dev_loader is not None:
        metric = "dev_ce" if ctc_head is not None else "dev_loss"
        keeper = best_dev.BestDev(ckpt_root, metric=metric if short is None else metric + "_both_windows")

    def extra_state():
        """What a checkpoint holds beside the trainer's own state: the CTC head, and with --windows the count."""
        state = {} if ctc_head is None else {"ctc_head": ctc_head.state_dict()}
        if count is not None:
            state["windows_seen"] = count.state()
        return state

    def restore_extra(state):
        if ctc_head is not None:
            ctc_head.load_state_dict(state["ctc_head"])
        if count is not None:
            count.load_state(state["windows_seen"])

    # Resume: put the checkpoint into the live objects (adapter, optimizer, scheduler, scaler,
    # data position, and last of all the RNG states).
    start, resumed_final = (0, 0, 0), False
    if resume_dir:
        loaded = rt.load_checkpoint(resume_dir, rank=RANK)
        try:
            rt.check_compatible(loaded["meta"], fingerprint)
        except rt.ResumeRefused as e:
            log(f"RESUME REFUSED: {e}")
            if log_f is not None:
                log_f.close()
            sys.exit(3)
        start = rt.apply_resume(loaded, peft_model=unwrapped, optimizer=optimizer,
                                scheduler=scheduler, scaler=scaler, sampler=sampler,
                                batch_size=args.batch_size, log=log,
                                extra_restore=None if ctc_head is None and count is None else restore_extra)
        resumed_final = loaded["meta"].get("reason") == "final"
        log(f"RESUMED from {resume_dir}: step={start[0]} epoch={start[1]} "
            f"batches_in_epoch={start[2]} (checkpoint written {loaded['meta'].get('saved_at')})")
        del loaded
        if keeper is not None:
            try:
                keeper.load()
            except ValueError as e:
                log(f"RESUME REFUSED: {e}")
                if log_f is not None:
                    log_f.close()
                sys.exit(3)
            if keeper.best is not None:
                log(f"restored best-dev: step={keeper.best['step']} {keeper.metric}={keeper.best['value']:.4f} "
                    f"({keeper.dir})")

    torch.cuda.reset_peak_memory_stats()

    def deadline_reached():
        """True once args.deadline_epoch has passed. Undistributed: a plain
        wall-clock check. Distributed: ONLY rank 0 reads the clock and
        broadcasts the yes/no to every rank, so all ranks break the training
        loop on the exact same iteration -- independent per-rank clock
        checks would risk one rank breaking early while another still calls
        backward() expecting its DDP gradient-sync collective to be
        matched, i.e. a hang."""
        if args.deadline_epoch is None:
            return False
        if not IS_DISTRIBUTED:
            return time.time() >= args.deadline_epoch
        flag = torch.zeros(1, dtype=torch.uint8, device=f"cuda:{LOCAL_RANK}")
        if IS_MAIN and time.time() >= args.deadline_epoch:
            flag[0] = 1
        dist.broadcast(flag, src=0)
        return bool(flag.item())

    ctc_weight_now = {"w": args.ctc_weight}      # --ctc-warmup-steps moves it before each step

    def forward_loss(batch):
        features = batch["input_features"]
        if spec_cfg is not None:
            # TRAINING batches only (run_dev_loss does not come through here); the masks come from
            # the global torch RNG, seeded by --seed and restored by --resume
            features = spec_augment.spec_augment(features, valid_frames=batch["valid_frames"], **spec_cfg)
        input_features = features.cuda(LOCAL_RANK).half()
        labels = batch["labels"].cuda(LOCAL_RANK)
        dec_in = batch["decoder_input_ids"].cuda(LOCAL_RANK)
        ctx = None
        if short is not None:
            if batch["window_coin"] < args.short_window_share:
                ctx = batch["window"].cuda(LOCAL_RANK)
            short.set(ctx)          # stays until the next batch: checkpointed layers run again in backward
        if count is not None:
            # one window for the micro-batch; a full one takes the stock path, as without the option
            if count.check(batch["fixed_window"], batch["sound_s"]) < short_window.MAX_CTX:
                ctx = batch["fixed_window"].cuda(LOCAL_RANK)
            switch.set(ctx)
        with torch.autocast(device_type="cuda", dtype=torch.float16):
            out = model(input_features=input_features, decoder_input_ids=dec_in, labels=labels)
            result = ctc_aux.loss_from_output(out, batch, ctc_head, ctc_weight_now["w"],
                                              norm=args.ctc_norm, windows=ctx)
            if teacher is None:
                return result
            heard = input_features
            if args.distill_teacher_input == "clean" and spec_cfg is not None:
                heard = batch["input_features"].cuda(LOCAL_RANK).half()
            kd = distill.distill_loss(out.logits, distill.teacher_logits(teacher, heard, dec_in),
                                      labels, args.distill_temperature)
            return distill.add_distill_loss(result, out.loss, kd, args.distill_weight)

    def before_step(step):
        """The CTC weight of the step about to run (--ctc-warmup-steps): a function of the step
        counter, which a checkpoint holds, so a resume continues the ramp."""
        ctc_weight_now["w"] = ctc_aux.ctc_weight_at(step, args.ctc_weight, args.ctc_warmup_steps)

    def save_adapter(path):
        unwrapped.save_pretrained(path)
        processor.save_pretrained(path)

    def save_adapter_and_head(path):
        save_adapter(path)
        if ctc_head is not None:
            torch.save(ctc_head.state_dict(), os.path.join(path, init_adapter.HEAD_FILE))

    def keep_adapter(step):
        """--keep-adapters-every. A failed write (disk full) is logged and the run goes on."""
        path = os.path.join(ckpt_root, f"adapter-{step}")
        try:
            rt.write_folder(path, save_adapter_and_head)
        except OSError as e:
            log(f"WARNING: keeping the adapter of step {step} FAILED ({e!r}); training continues without it")
            return
        log(f"kept adapter -> {path}")

    def consider_best_dev(step, dev_loss, dev_parts):
        """--keep-best-dev: keep this adapter when it has the lowest dev loss so far. A failed
        write (disk full) is logged and the run goes on with the previous best-dev."""
        if keeper is None:
            return
        value = dev_parts["ce"] if "ce" in dev_parts else dev_loss
        if short is not None:       # the run has two goals: judge the checkpoint on both windows
            value = (value + dev_parts["ce_short" if "ce" in dev_parts else "loss_short"]) / 2

        extra = {"dev_loss": dev_loss, **{f"dev_{name}": v for name, v in dev_parts.items()}}
        try:
            saved = keeper.consider(step, value, save_adapter_and_head, extra=extra)
        except OSError as e:
            log(f"WARNING: best-dev save at step {step} FAILED ({e!r}); training continues, "
                f"the previous best-dev is kept")
            return
        if saved:
            log(f"best-dev: step={step} {keeper.metric}={value:.4f} saved -> {keeper.dir}")

    def on_step(step, _loss, _lr):
        if dev_loader is not None and step % args.dev_loss_every == 0:
            dev_loss, dev_parts = run_dev_loss()
            log(f"step={step} DEV_LOSS {dev_loss_text(dev_loss, dev_parts)}")
            consider_best_dev(step, dev_loss, dev_parts)
        if IS_MAIN and args.keep_adapters_every is not None and step % args.keep_adapters_every == 0:
            keep_adapter(step)

    # The step loop, checkpointing and progress.json live in resumable_train.run_training (also
    # what test_resumable_train.py drives on a tiny CPU model).
    try:
        step, stop_reason = rt.run_training(
            forward_loss=forward_loss, optimizer=optimizer, scheduler=scheduler, scaler=scaler,
            loader=loader, sampler=sampler, grad_accum=args.grad_accum, batch_size=args.batch_size,
            max_steps=args.max_steps, manager=manager, checkpoint_every=args.checkpoint_every,
            fingerprint=fingerprint,
            args_for_meta={**vars(args), init_adapter.BASE_KEY: base_sha256}, save_adapter=save_adapter, log=log,
            deadline_reached=deadline_reached, on_step=on_step, start=start,
            resumed_final=resumed_final, is_main=IS_MAIN,
            extra_state=None if ctc_head is None and count is None else extra_state,
            progress_path=os.path.join(ckpt_root, rt.PROGRESS_FILE),
            step_suffix=lambda: (f" peak_vram_gb={torch.cuda.max_memory_allocated() / (1024 ** 3):.2f}"
                                 + ("" if count is None else count.step_text())),
            before_step=before_step if args.ctc_warmup_steps else None,
            max_grad_norm=args.max_grad_norm, stop_at_step=args.stop_at_step)
    except fixed_windows.Breach as e:
        log(f"WINDOW BREACH: {e}. The run is VOID and stops here.")
        if log_f is not None:
            log_f.close()
        sys.exit(fixed_windows.BREACH_EXIT)

    # Final dev loss at the stop point, regardless of whether it lands on a
    # --dev-loss-every boundary, so the report always has one to cite.
    final_dev_loss = None
    if dev_loader is not None:
        final_dev_loss, final_dev_parts = run_dev_loss()
        log(f"step={step} FINAL_DEV_LOSS {dev_loss_text(final_dev_loss, final_dev_parts)}")
        consider_best_dev(step, final_dev_loss, final_dev_parts)

    if IS_MAIN:
        final_dir = os.path.join(out_dir, "final")
        to_save = model.module if IS_DISTRIBUTED else model
        to_save.save_pretrained(final_dir)
        processor.save_pretrained(final_dir)
        if count is not None:
            log(f"windows of the training micro-batches, {step} steps, no breach: {count.summary()}")
        log(f"TRAINING DONE. stop_reason={stop_reason} steps_completed={step} "
            f"final adapter -> {final_dir}")
        log(f"peak_vram_gb_overall={torch.cuda.max_memory_allocated()/(1024**3):.2f}")

    if IS_DISTRIBUTED:
        # Every rank must reach the barrier -- a non-main rank has no files
        # to save but still needs to wait so the process group tears down
        # cleanly instead of one rank exiting while another is mid-save.
        dist.barrier()
        dist.destroy_process_group()

    if log_f is not None:
        log_f.close()


if __name__ == "__main__":
    main()
