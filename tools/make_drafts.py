#!/usr/bin/env python3
# Copyright 2026 Iblis Lin <iblis@apache.org>
# SPDX-License-Identifier: Apache-2.0
"""Decode every wav in a directory with the round-3 model and this repo's own
post-processing, producing a machine draft for each clip plus the confidence
metrics the review tool sorts on.

Meant to run on the remote GPU machine, inside the `breeze-train:cu124` container,
against a private copy of the user's recordings. See docs/NOTES-zh-TW.md for the
privacy handling around that copy (shred after use).

Decode settings are fixed to match how dictation actually runs right now
(src/whisperwriter/transcription.py:transcribe_local): language="zh", beam_size=5,
vad_filter=True, no initial_prompt, hotwords from config.zh-TW.yaml. The post
-processing mirrors src/whisperwriter/transcription.py:post_process_transcription exactly
for the four steps that are actually live in this user's config -- OpenCC
(convert_keeping), apply_replacements, exclamation_to_period,
collapse_punctuation -- read from the SAME config.zh-TW.yaml this repo tracks,
not from the live (gitignored, machine-local) src/config.yaml. add_trailing_space
is deliberately never applied here, matching the task's instruction, and is a
no-op in the current config anyway (it is already false).

Resumable: a wav whose name is already a "wav" key in --out is skipped, so
re-running after a crash or a GPU preemption costs nothing.
"""
import argparse
import functools
import json
import os
import re
import time

import opencc
import yaml
from faster_whisper import WhisperModel


# --- post-processing, mirrored from src/whisperwriter/transcription.py -------------------

_COLLAPSIBLE_PUNCT = '，。：；！？、,:;!?'
_PUNCT_RUN = re.compile(f'[{re.escape(_COLLAPSIBLE_PUNCT)}]{{2,}}')


def collapse_punctuation(text):
    return _PUNCT_RUN.sub(lambda m: m.group(0)[-1], text)


def exclamation_to_period(text):
    return text.replace('！', '。').replace('!', '.')


def list_items(value):
    """The items of a list setting: a list (config schema 4) as it is, a legacy
    comma-separated string split on its commas, None as empty. Standalone: this script runs in
    a container that has no src/ on its path."""
    if isinstance(value, str):
        return [part.strip() for part in value.split(',') if part.strip()]
    return [item.strip() for item in value or [] if isinstance(item, str) and item.strip()]


def hotwords_text(value):
    """The hotwords as the one string faster-whisper takes (None when there are none)."""
    return ', '.join(list_items(value)) or None


def apply_replacements(text, spec):
    if not spec:
        return text
    for pair in list_items(spec):
        if '=>' not in pair:
            continue
        wrong, right = (part.strip() for part in pair.split('=>', 1))
        if not wrong:
            continue
        pattern = rf'\b{re.escape(wrong)}\b' if wrong.isascii() else re.escape(wrong)
        text = re.sub(pattern, right, text)
    return text


@functools.lru_cache(maxsize=256)
def _opencc_t2s(word):
    return opencc.OpenCC('t2s').convert(word)


@functools.lru_cache(maxsize=8)
def _opencc(config):
    return opencc.OpenCC(config)


def convert_keeping(text, opencc_config, keep_spec):
    """Same shielding trick as src/whisperwriter/transcription.py:convert_keeping, using the
    PyPI opencc package directly (the container has no `opencc` CLI binary,
    same fallback path the real app takes on Windows)."""
    words = list_items(keep_spec)
    variants = {}
    for i, word in enumerate(words):
        for form in {word, _opencc_t2s(word)}:
            variants.setdefault(form, i)
    for form in sorted(variants, key=len, reverse=True):
        text = text.replace(form, chr(0xE000 + variants[form]))
    text = _opencc(opencc_config).convert(text)
    for i, word in enumerate(words):
        text = text.replace(chr(0xE000 + i), word)
    return text


def post_process(text, post_processing):
    opencc_config = post_processing.get('opencc_config', 'off')
    if opencc_config and opencc_config != 'off':
        text = convert_keeping(text, opencc_config, post_processing.get('opencc_keep'))
    text = apply_replacements(text, post_processing.get('replacements'))
    if post_processing.get('exclamation_to_period'):
        text = exclamation_to_period(text)
    if post_processing.get('collapse_punctuation'):
        text = collapse_punctuation(text)
    return text


# --- driver ------------------------------------------------------------

def already_done(out_path):
    done = set()
    if os.path.exists(out_path):
        with open(out_path, encoding='utf-8') as f:
            for line in f:
                line = line.strip()
                if not line:
                    continue
                try:
                    done.add(json.loads(line)['wav'])
                except Exception:
                    pass
    return done


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument('--audio-dir', required=True)
    ap.add_argument('--config', required=True, help='path to config.zh-TW.yaml')
    ap.add_argument('--model', required=True, help='path to the r3-final-ct2 model dir')
    ap.add_argument('--out', required=True)
    ap.add_argument('--device', default='cuda')
    ap.add_argument('--compute-type', default='float16')
    args = ap.parse_args()

    with open(args.config, encoding='utf-8-sig') as f:
        cfg = yaml.safe_load(f)
    hotwords = hotwords_text(cfg.get('model_options', {}).get('common', {}).get('hotwords'))
    post_processing = cfg.get('post_processing', {})

    wavs = sorted(f for f in os.listdir(args.audio_dir) if f.endswith(('.wav', '.flac')))
    done = already_done(args.out)
    todo = [w for w in wavs if w not in done]
    print(f"total={len(wavs)} already_done={len(wavs) - len(todo)} todo={len(todo)}", flush=True)

    if not todo:
        print('nothing to do, exiting', flush=True)
        return

    t0 = time.time()
    model = WhisperModel(args.model, device=args.device, compute_type=args.compute_type)
    print(f"model load took {time.time() - t0:.1f}s", flush=True)

    with open(args.out, 'a', encoding='utf-8') as outf:
        for i, wav in enumerate(todo):
            path = os.path.join(args.audio_dir, wav)
            t1 = time.time()
            segments, info = model.transcribe(
                path,
                language='zh',
                beam_size=5,
                vad_filter=True,
                initial_prompt=None,
                hotwords=hotwords,
            )
            segments = list(segments)
            raw = ''.join(seg.text for seg in segments)
            draft = post_process(raw.strip(), post_processing)

            if segments:
                avg_logprob = sum(seg.avg_logprob for seg in segments) / len(segments)
                compression_ratio = max(seg.compression_ratio for seg in segments)
                no_speech_prob = max(seg.no_speech_prob for seg in segments)
            else:
                avg_logprob = 0.0
                compression_ratio = 0.0
                no_speech_prob = 0.0

            rec = {
                'wav': wav,
                'raw': raw,
                'draft': draft,
                'avg_logprob': avg_logprob,
                'compression_ratio': compression_ratio,
                'no_speech_prob': no_speech_prob,
                'duration': info.duration,
            }
            outf.write(json.dumps(rec, ensure_ascii=False) + '\n')
            outf.flush()
            print(f"[{i+1}/{len(todo)}] {wav} dur={info.duration:.2f}s "
                  f"decode={time.time() - t1:.2f}s avg_logprob={avg_logprob:.3f}", flush=True)


if __name__ == '__main__':
    main()
