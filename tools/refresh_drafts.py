#!/bin/sh
# Copyright 2026 Iblis Lin <iblis@apache.org>
# SPDX-License-Identifier: Apache-2.0
# Launcher and program in one file: sh runs the next line, which replaces it with the venv's
# Python ($WHISPERWRITER_PYTHON, else $WHISPERNIB_VENV; docs/dev-setup.md); to Python that line
# is a string that does nothing. So the module docstring is assigned to __doc__ below.
"exec" "${WHISPERWRITER_PYTHON:-${WHISPERNIB_VENV:-$HOME/venv/whisper-nib-314}/bin/python}" "$0" "$@"
__doc__ = """Daily incremental decode: find wavs in recordings/ that have no row yet in
drafts.jsonl, decode only those with the round-3 model, exactly the way
tools/make_drafts.py does it (same decode settings, same post-processing --
reused directly from that module, not reimplemented), and rewrite
drafts.jsonl atomically so bin/whisper-review-web never reads a half-written
file.

Unlike make_drafts.py (meant for a batch run on the GPU box against a private
copy of the recordings), this is meant to run LOCALLY, in place, on this
workstation's own recordings/ -- there is no copying, no shredding step, and
no container. It is small and incremental by design: a handful of new clips a
day, not a bulk backlog. See docs/NOTES-zh-TW.md's "Draft review" section.

Also prunes rows whose wav file no longer exists (misc.save_recordings keeps
a fixed-size pool, so old recordings fall off the back of it over time), and
takes an exclusive file lock so an overrunning run and the next timer tick can
never race on the same drafts.jsonl.

Device: CUDA when this workstation's GPU has at least GPU_FREE_MIN_MIB free,
otherwise CPU int8. The threshold exists so this script never crowds the GPU
memory the already-resident whispernib.service depends on -- this script
must never restart or compete that service off the card; if there isn't
enough headroom, it just decodes slower on CPU instead.

    tools/refresh_drafts.py        run once; this is what whisper-drafts.timer
                                    invokes daily at 03:00 (see systemd/)

Env overrides, for a self-test against a throwaway copy without touching the
real recordings/ (same convention as bin/whisper-review and
bin/whisper-review-web's WHISPER_REVIEW_* variables):
    WHISPER_REFRESH_AUDIO_DIR   directory to scan for *.wav (default: recordings/)
    WHISPER_REFRESH_DRAFTS      drafts.jsonl path to read and rewrite
    WHISPER_REFRESH_CONFIG      config.zh-TW.yaml path (hotwords + post_processing)
    WHISPER_REFRESH_MODEL       round-3 model directory
    WHISPER_REFRESH_LOCK        lock file path
"""
import fcntl
import json
import os
import subprocess
import sys
import sysconfig
import tempfile
import time

# CTranslate2 dlopen()s libcublas.so.12 / libcudnn.so.9 at inference time, from
# inside the pip nvidia wheels in this venv's site-packages (same gotcha
# bin/whisperwriter works around). LD_LIBRARY_PATH has to be in the process's
# environment before the dynamic linker is first consulted -- setting
# os.environ after faster_whisper/ctranslate2 is already imported is too late
# -- so if it is missing, re-exec this same interpreter once with it set,
# exactly like bin/whisperwriter's `export` + `exec` does for the shell case.
# The site-packages of the interpreter running this file, whichever venv the first line chose.
_SITE = sysconfig.get_paths()['purelib']
_CUDA_LIBS = f"{_SITE}/nvidia/cublas/lib:{_SITE}/nvidia/cudnn/lib"
if _CUDA_LIBS not in os.environ.get('LD_LIBRARY_PATH', ''):
    _ld = os.environ.get('LD_LIBRARY_PATH', '')
    os.environ['LD_LIBRARY_PATH'] = _CUDA_LIBS + (':' + _ld if _ld else '')
    os.execv(sys.executable, [sys.executable] + sys.argv)

import yaml
from faster_whisper import WhisperModel

# tools/make_drafts.py lives next to this script; reuse its post_process()
# (and the OpenCC/replacement/punctuation helpers it calls) unchanged, rather
# than re-deriving the same four post-processing steps a second time.
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import make_drafts  # noqa: E402

REPO = os.path.join(os.path.expanduser('~'), 'git', 'whisper-writer')
AUDIO_DIR = os.environ.get('WHISPER_REFRESH_AUDIO_DIR') or os.path.join(REPO, 'recordings')
DRAFTS = os.environ.get('WHISPER_REFRESH_DRAFTS') or os.path.join(REPO, 'recordings', 'drafts.jsonl')
CONFIG = os.environ.get('WHISPER_REFRESH_CONFIG') or os.path.join(REPO, 'config.zh-TW.yaml')
MODEL = os.environ.get('WHISPER_REFRESH_MODEL') or os.path.join(
    os.path.expanduser('~'), '.local', 'share', 'whisper-models', 'breeze-turbo-r3')
LOCK = os.environ.get('WHISPER_REFRESH_LOCK') or os.path.join(
    REPO, 'recordings', '.refresh_drafts.lock')

GPU_FREE_MIN_MIB = 3072  # ~3 GB; below this, fall back to CPU rather than
                          # crowd the GPU memory whispernib.service already holds.


def gpu_free_mib():
    """Free VRAM in MiB on this workstation's GPU, or None if nvidia-smi is
    missing or its output can't be parsed."""
    try:
        proc = subprocess.run(
            ['nvidia-smi', '--query-gpu=memory.free', '--format=csv,noheader,nounits'],
            capture_output=True, text=True, timeout=10, check=True)
        return int(proc.stdout.strip().splitlines()[0])
    except (OSError, subprocess.SubprocessError, ValueError, IndexError):
        return None


def pick_device():
    """Returns (device, compute_type, gpu_free_mib_or_None)."""
    free = gpu_free_mib()
    if free is not None and free >= GPU_FREE_MIN_MIB:
        return 'cuda', 'float16', free
    return 'cpu', 'int8', free


def load_jsonl_rows(path):
    rows = []
    if not os.path.exists(path):
        return rows
    with open(path, encoding='utf-8') as f:
        for line in f:
            line = line.strip()
            if not line:
                continue
            try:
                rows.append(json.loads(line))
            except json.JSONDecodeError:
                continue
    return rows


def atomic_write_jsonl(path, rows):
    """Write every row to a temp file in drafts.jsonl's own directory, then
    rename over the target. A reader (bin/whisper-review-web) polling that
    path always sees either the complete old file or the complete new one --
    never a partial write mid-append."""
    d = os.path.dirname(path) or '.'
    os.makedirs(d, exist_ok=True)
    fd, tmp_path = tempfile.mkstemp(dir=d, prefix='.drafts-', suffix='.tmp')
    try:
        with os.fdopen(fd, 'w', encoding='utf-8') as f:
            for row in rows:
                f.write(json.dumps(row, ensure_ascii=False) + '\n')
            f.flush()
            os.fsync(f.fileno())
        os.replace(tmp_path, path)
    except BaseException:
        try:
            os.unlink(tmp_path)
        except OSError:
            pass
        raise


def acquire_lock(lock_path):
    """Exclusive, non-blocking flock on lock_path. Returns the open (and
    therefore locked) file object to keep alive for the process lifetime, or
    None if another run already holds it."""
    os.makedirs(os.path.dirname(lock_path), exist_ok=True)
    lf = open(lock_path, 'w', encoding='utf-8')
    try:
        fcntl.flock(lf, fcntl.LOCK_EX | fcntl.LOCK_NB)
    except BlockingIOError:
        lf.close()
        return None
    lf.write(f"{os.getpid()} {time.strftime('%Y-%m-%dT%H:%M:%S')}\n")
    lf.flush()
    return lf


def main():
    lf = acquire_lock(LOCK)
    if lf is None:
        print(f"another refresh_drafts.py run already holds {LOCK}; exiting", flush=True)
        sys.exit(1)

    try:
        wavs_present = ({f for f in os.listdir(AUDIO_DIR) if f.endswith(('.wav', '.flac'))}
                         if os.path.isdir(AUDIO_DIR) else set())
        existing_rows = load_jsonl_rows(DRAFTS)
        existing_by_wav = {r['wav']: r for r in existing_rows if 'wav' in r}

        # Retention pruned these wavs out from under us; drop their rows too.
        kept_rows = [r for r in existing_rows if r.get('wav') in wavs_present]
        dropped = len(existing_rows) - len(kept_rows)

        new_wavs = sorted(w for w in wavs_present if w not in existing_by_wav)

        print(f"wavs_found={len(wavs_present)} drafts_existing={len(existing_by_wav)} "
              f"new={len(new_wavs)} dropped_stale={dropped}", flush=True)

        if not new_wavs:
            if dropped:
                atomic_write_jsonl(DRAFTS, kept_rows)
            print("nothing new to decode", flush=True)
            return

        device, compute_type, gpu_free = pick_device()
        if device == 'cuda':
            print(f"device=cuda compute_type=float16 "
                  f"(gpu_free={gpu_free}MiB >= {GPU_FREE_MIN_MIB}MiB threshold)", flush=True)
        else:
            free_desc = f"{gpu_free}MiB" if gpu_free is not None else "unknown (nvidia-smi unavailable)"
            print(f"device=cpu compute_type=int8 "
                  f"(gpu_free={free_desc} < {GPU_FREE_MIN_MIB}MiB threshold)", flush=True)

        with open(CONFIG, encoding='utf-8-sig') as f:
            cfg = yaml.safe_load(f)
        hotwords = make_drafts.hotwords_text(
            cfg.get('model_options', {}).get('common', {}).get('hotwords'))
        post_processing = cfg.get('post_processing', {})

        t0 = time.time()
        model = WhisperModel(MODEL, device=device, compute_type=compute_type)
        print(f"model load took {time.time() - t0:.1f}s", flush=True)

        decoded_rows = []
        for i, wav in enumerate(new_wavs):
            path = os.path.join(AUDIO_DIR, wav)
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
            draft = make_drafts.post_process(raw.strip(), post_processing)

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
            decoded_rows.append(rec)
            print(f"[{i + 1}/{len(new_wavs)}] {wav} dur={info.duration:.2f}s "
                  f"decode={time.time() - t1:.2f}s avg_logprob={avg_logprob:.3f}", flush=True)

        # A recording that the user deleted during the decoding: its text must not come back (#354).
        rows = [r for r in kept_rows + decoded_rows
                if os.path.exists(os.path.join(AUDIO_DIR, r['wav']))]
        atomic_write_jsonl(DRAFTS, rows)
        print(f"decoded={len(decoded_rows)} dropped_stale={dropped} device={device} "
              f"drafts_total={len(rows)}", flush=True)
    finally:
        try:
            fcntl.flock(lf, fcntl.LOCK_UN)
        except OSError:
            pass
        lf.close()


if __name__ == '__main__':
    main()
