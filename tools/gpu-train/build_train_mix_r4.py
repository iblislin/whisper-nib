#!/usr/bin/env python3
# Copyright 2026 Iblis Lin <iblis@apache.org>
# SPDX-License-Identifier: Apache-2.0
"""ROUND 4 COPY of build_train_mix_r31.py (which round 3.2 ran unchanged; the
r31 file is untouched). One addition, opt-in by flag, so that an invocation
without it is the round-3.2 mix exactly (same rows, same order, same seeds):
  --user-manifest PATH --user-audio-root DIR [--user-copies N] : the user's
      own labelled clips (written by whisper-writer's
      tools/build_r4_user_set.py: one {"audio": <bare wav name>,
      "duration": <s>, "text": <normalised label>} per line) are appended
      to the REAL rows, N times (default 1). Their labels go through the
      same --clean-cjk-labels / --normalise-labels passes as every other row
      (both are idempotent, and the local builder already applied them).
      Refused: a manifest path with a "dry" component (the local builder's
      --dry-run output, not proven disjoint from the eval set), a row whose
      audio is not a bare name or is missing under DIR, a row over 30 s.
      Error messages carry counts only, never label text.

Round 3.1 docstring follows.

ROUND 3.1 COPY of build_train_mix.py (round 3's original is untouched).
Additions over round 3, all opt-in by flag so the round-3 invocation is
bit-identical when none is given:
  --normalise-labels : label_norm_r31.normalise_label on every training and
      dev label (after the CJK-space cleaning), with before/after defect
      counts over the FINAL mix and dev written into the summary.
  --multi-fraction F : turn round(F * n_synth_rows) of the synthetic rows
      into multi-sentence rows: 2-3 clips from the synth pool concatenated
      with --multi-gap-seconds of silence, total <= --multi-max-seconds,
      label = texts joined with no separator. The synth row count (and so the
      total row count) is unchanged: the singles are the first
      n_synth - n_multi rows of a seeded shuffle of the pool, and the
      concatenation parts are drawn from the WHOLE pool (a clip can be both a
      single and part of a concatenation; a pool of 5.8k clips cannot supply
      both 4k singles and ~4.3k parts without reuse). New wavs (16 kHz mono,
      PCM_16) go under --multi-wav-dir and are rendered only for rows that
      survive --cap-total.

Original docstring follows.

Build the P3 training mix: the synthetic snapshot manifest, oversampled to
~--synth-fraction of samples, combined with NTUML2021-train minus a randomly
held-out dev split.

Every row's "audio" field is rewritten to an ABSOLUTE path so the combined
manifest can live in one place while its rows point at audio under two
different mounted directories: train_lora.py's WhisperASRDataset does
`os.path.join(row["_audio_root"], row["audio"])`, and os.path.join with an
absolute second argument returns that absolute path unchanged, discarding the
root entirely (stdlib-documented behaviour, checked in _selftest() below) --
so the per-manifest-file audio_root assigned by load_manifest_rows() is
simply never used once "audio" is already absolute.

Round 3 additions (all additive -- round 1's --synth-manifest/--synth-audio-root
path and round 2's --synth-manifests-raw/--synth-manifests-drop-source path
are both completely untouched):
  --extra-real-manifests-raw : one or more REAL (non-NTUML) manifests included
      WHOLESALE, each resolved relative to its OWN directory (e.g.
      data/cv-zhtw/train/manifest.jsonl) -- never dev-held-out or sampled here.
  --ntuml-sample-n : after removing --dev-holdout rows, randomly sample this
      many NTUML2021 train rows (seed=--seed) instead of using all of them --
      round 3 uses NTUML only as a minority real source.
  --no-oversample : force synth copies=1 regardless of --synth-fraction /
      --min-synth-fraction-for-oversample -- round 3's "no oversampling" rule.
  --dev-manifest-external / --dev-sample-n : write --out-dev from THIS
      manifest (own directory as audio root), sampled to --dev-sample-n rows
      with --seed, instead of the NTUML dev-holdout rows (round 3's dev set
      is 300 CV zh-TW dev clips, for loss logging only -- never used for
      checkpoint selection, same as round 1/2's NTUML dev).
"""
import argparse
import json
import math
import os
import random
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from clean_labels import clean_cjk_spacing  # noqa: E402
from label_norm_r31 import normalise_label, count_defects  # noqa: E402


def read_jsonl(path):
    rows = []
    with open(path, encoding="utf-8") as f:
        for line in f:
            line = line.strip()
            if line:
                rows.append(json.loads(line))
    return rows


def write_jsonl(path, rows):
    os.makedirs(os.path.dirname(os.path.abspath(path)), exist_ok=True)
    with open(path, "w", encoding="utf-8") as f:
        for r in rows:
            f.write(json.dumps(r, ensure_ascii=False) + "\n")


def to_abs(rows, root):
    out = []
    for r in rows:
        r2 = dict(r)
        r2["audio"] = os.path.join(root, r["audio"])
        out.append(r2)
    return out


def read_jsonl_abs(path, clean_labels=False):
    """Read one manifest and rewrite every row's "audio" to an absolute path
    under that manifest's OWN directory (each synth manifest lives beside its
    own wav/ subdir, seed rows' "../other/wav/..." paths resolve correctly
    through the extra ".." component since os.path.join never collapses
    them -- the OS resolves it fine at open() time). Round 2 only: mixes
    several synth manifests with DIFFERENT roots, unlike round 1's single
    --synth-manifest/--synth-audio-root pair. Round 3 reuses this unchanged
    for extra real manifests (e.g. cv-zhtw) and the external dev manifest,
    which have exactly the same "own directory as root" shape."""
    root = os.path.dirname(os.path.abspath(path))
    rows = []
    for r in read_jsonl(path):
        r2 = dict(r)
        r2["audio"] = os.path.join(root, r["audio"])
        if clean_labels:
            r2["text"] = clean_cjk_spacing(r2.get("text", ""))
        rows.append(r2)
    return rows


def build_r2_synth_pool(raw_manifests, drop_source_manifests, clean_labels=False):
    """Round 2 synthetic pool: `raw_manifests` (e.g. synth/, synth2/)
    included wholesale; `drop_source_manifests` (e.g. synth3/, or round 3's
    synth4/) with any row carrying a "source" key DROPPED first (those are
    seed rows that duplicate clips already present in an earlier round --
    see docs/PLAN-breeze-turbo-pilot.md's "Refilter done" / "Round 3 phase A
    audit" sections). Returns (pool_rows, per_manifest_counts) -- the caller
    still has to dedupe the concatenated pool by text, since a raw manifest
    can ALSO carry its own seed duplicates (round 2's synth2 did) and this
    function does NOT filter those out of a raw_manifests entry (per the
    dispatch's literal recipe: a raw manifest is included wholesale;
    dedup-by-text is the safety net for exactly this case)."""
    pool = []
    per_manifest = {}
    for mp in raw_manifests:
        rows = read_jsonl_abs(mp, clean_labels=clean_labels)
        per_manifest[mp] = {"n_before": len(rows), "n_dropped_source": 0, "n_kept": len(rows)}
        pool.extend(rows)
    for mp in drop_source_manifests:
        rows_all = read_jsonl_abs(mp, clean_labels=clean_labels)
        kept = [r for r in rows_all if "source" not in r]
        per_manifest[mp] = {
            "n_before": len(rows_all),
            "n_dropped_source": len(rows_all) - len(kept),
            "n_kept": len(kept),
        }
        pool.extend(kept)
    return pool, per_manifest


USER_MAX_SECONDS = 30.0


def refuse_dry_path(path):
    """A manifest under any directory named "dry" is the local builder's
    --dry-run output, which was NOT proven disjoint from the eval set."""
    parts = os.path.normpath(os.path.abspath(path)).split(os.sep)
    if "dry" in parts:
        raise SystemExit(f"refusing --user-manifest under a dry/ directory: {path}")


def read_user_rows(manifest, audio_root, clean_labels=False):
    """Round 4: the user's labelled clips. Returns rows with absolute audio
    paths. Every failure message is counts-only (the labels are private)."""
    refuse_dry_path(manifest)
    rows = read_jsonl(manifest)
    if not rows:
        raise SystemExit("--user-manifest is empty")
    out = []
    n_not_bare = n_missing = n_too_long = n_bad = 0
    for r in rows:
        audio, text, dur = r.get("audio"), r.get("text"), r.get("duration")
        if not isinstance(audio, str) or not isinstance(text, str) or not text.strip() \
                or not isinstance(dur, (int, float)) or dur <= 0:
            n_bad += 1
            continue
        if os.path.basename(audio) != audio:
            n_not_bare += 1
            continue
        path = os.path.join(os.path.abspath(audio_root), audio)
        if not os.path.isfile(path):
            n_missing += 1
            continue
        if dur > USER_MAX_SECONDS:
            n_too_long += 1
            continue
        r2 = {"audio": path, "text": text, "duration": float(dur)}
        if clean_labels:
            r2["text"] = clean_cjk_spacing(r2["text"])
        out.append(r2)
    if n_bad or n_not_bare or n_missing or n_too_long:
        raise SystemExit(f"--user-manifest rejected: rows={len(rows)} malformed={n_bad} "
                         f"not_bare_name={n_not_bare} missing_audio={n_missing} "
                         f"over_{USER_MAX_SECONDS:.0f}s={n_too_long}")
    return out


def dedupe_by_text(rows):
    """Keep the FIRST occurrence of each distinct "text" value, in input
    order. Returns (deduped_rows, n_duplicates_dropped)."""
    seen = set()
    out = []
    n_dup = 0
    for r in rows:
        t = r.get("text", "")
        if t in seen:
            n_dup += 1
            continue
        seen.add(t)
        out.append(r)
    return out, n_dup


def _distinct_speaker_count(rows):
    """Number of distinct "speaker" values among rows that carry one, or
    None if no row in this list has a "speaker" key at all (e.g. NTUML2021's
    manifest schema is {audio, text, duration} -- no speaker id)."""
    speakers = {r["speaker"] for r in rows if "speaker" in r}
    return len(speakers) if speakers else None


def draw_multi_group(pool, rng, max_s, gap_s):
    """Pick 2 or 3 DISTINCT pool rows whose total duration (+ gaps) is
    <= max_s. Deterministic given rng. Falls back from 3 to 2 clips."""
    k = rng.choice([2, 3])
    for kk in ([k, 2] if k == 3 else [2]):
        tries = 40 if kk == 3 else 2000
        for _ in range(tries):
            idxs = rng.sample(range(len(pool)), kk)
            total = sum(pool[i].get("duration", 0.0) for i in idxs) + gap_s * (kk - 1)
            if total <= max_s:
                return idxs, total
    raise RuntimeError("could not draw a multi-sentence group within the duration limit")


def render_multi_wav(parts, out_path, gap_s):
    """Concatenate part wavs (mono, 16 kHz) with gap_s of silence between
    them; returns the actual duration in seconds."""
    import numpy as np
    import soundfile as sf
    chunks = []
    gap = np.zeros(int(round(gap_s * 16000)), dtype="float32")
    for i, part in enumerate(parts):
        audio, sr = sf.read(part, dtype="float32")
        if audio.ndim > 1:
            audio = audio.mean(axis=-1)
        if sr != 16000:
            import librosa
            audio = librosa.resample(audio, orig_sr=sr, target_sr=16000)
        if i > 0:
            chunks.append(gap)
        chunks.append(audio.astype("float32"))
    wav = np.clip(np.concatenate(chunks), -1.0, 1.0)
    os.makedirs(os.path.dirname(os.path.abspath(out_path)), exist_ok=True)
    sf.write(out_path, wav, 16000, subtype="PCM_16")
    return len(wav) / 16000.0


def _selftest():
    ok = True
    v1 = os.path.join("/work/data/synth", "/etc/passwd")
    ok = ok and (v1 == "/etc/passwd")
    print(f"[{'OK' if v1 == '/etc/passwd' else 'FAIL'}] os.path.join discards root for an "
          f"absolute 2nd arg: got {v1!r}")
    v2 = os.path.join("/work/data/synth", "wav/0000000.wav")
    expect2 = "/work/data/synth/wav/0000000.wav"
    ok = ok and (v2 == expect2)
    print(f"[{'OK' if v2 == expect2 else 'FAIL'}] os.path.join joins a relative 2nd arg normally: "
          f"got {v2!r}")

    # Round 2: drop-source filtering + text dedup, on a tiny synthetic fixture.
    dedup_in = [
        {"text": "A", "audio": "/x/a.wav"},
        {"text": "B", "audio": "/x/b.wav"},
        {"text": "A", "audio": "/y/a-dup.wav"},  # duplicate text, different audio -> dropped
        {"text": "C", "audio": "/x/c.wav", "source": "seed"},
    ]
    deduped, n_dup = dedupe_by_text(dedup_in)
    ok3 = (len(deduped) == 3) and (n_dup == 1) and (deduped[0]["audio"] == "/x/a.wav")
    ok = ok and ok3
    print(f"[{'OK' if ok3 else 'FAIL'}] dedupe_by_text keeps first occurrence, drops 1 duplicate: "
          f"got {len(deduped)} rows, n_dup={n_dup}")

    # Round 3: distinct-speaker counting.
    spk_rows = [{"speaker": "a"}, {"speaker": "b"}, {"speaker": "a"}]
    n_spk = _distinct_speaker_count(spk_rows)
    ok4 = n_spk == 2
    ok = ok and ok4
    print(f"[{'OK' if ok4 else 'FAIL'}] _distinct_speaker_count counts distinct ids: "
          f"got {n_spk} (expected 2)")
    no_spk_rows = [{"audio": "/x/a.wav"}, {"audio": "/x/b.wav"}]
    n_none = _distinct_speaker_count(no_spk_rows)
    ok5 = n_none is None
    ok = ok and ok5
    print(f"[{'OK' if ok5 else 'FAIL'}] _distinct_speaker_count returns None when no row has a "
          f"'speaker' key (e.g. NTUML2021): got {n_none!r}")

    print("ALL BUILD_MIX SELFTEST CASES PASSED" if ok else "BUILD_MIX SELFTEST FAILURE")
    return ok


def main():
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--selftest", action="store_true")
    # Round 1 (legacy) single-manifest mode -- unchanged, still used verbatim
    # by train/pipeline.sh (the P3 pilot run).
    ap.add_argument("--synth-manifest")
    ap.add_argument("--synth-audio-root")
    # Round 2: one or more synth manifests, each mixed under its OWN directory
    # as its audio root (see read_jsonl_abs) rather than a single shared root.
    ap.add_argument("--synth-manifests-raw", nargs="+", default=None,
                     help="round 2/3: synth manifests included WHOLESALE (e.g. synth/, synth2/) -- "
                          "text-dedup after concatenation is relied on to remove any internal "
                          "seed duplicates (synth2 itself carries source=synth1 seed rows)")
    ap.add_argument("--synth-manifests-drop-source", nargs="+", default=None,
                     help="round 2/3: synth manifests where any row carrying a 'source' key is "
                          "DROPPED before inclusion (e.g. synth3's 913 seed rows, or round 3's "
                          "synth4's 7,176 seed rows -- see build_r2_synth_pool's docstring)")
    ap.add_argument("--dedupe-synth-by-text", action="store_true", default=False,
                     help="round 2/3: after combining all synth manifests, keep only the FIRST "
                          "row for each distinct 'text' value")
    ap.add_argument("--clean-cjk-labels", action="store_true", default=False,
                     help="round 2/3: remove CJK-space-CJK whitespace (clean_labels.clean_cjk_spacing) "
                          "from every row's 'text' field -- synthetic AND real, train AND dev -- "
                          "before building anything else. Fixes the round-1 defect: NTUML2021's "
                          "own transcripts are character-spaced and round 1 trained on them "
                          "verbatim (see clean_labels.py's module docstring).")
    ap.add_argument("--min-synth-fraction-for-oversample", type=float, default=None,
                     help="round 2: oversample synthetic data ONLY if its fraction of the mix "
                          "(before oversampling) is BELOW this threshold; at or above it, "
                          "copies=1 (no oversampling). Omitted (None) preserves round 1's "
                          "unconditional oversample-to-target-fraction behaviour. Ignored "
                          "entirely if --no-oversample is given.")
    ap.add_argument("--no-oversample", action="store_true", default=False,
                     help="round 3: force synth copies=1 UNCONDITIONALLY, regardless of "
                          "--synth-fraction / --min-synth-fraction-for-oversample. Round 3's "
                          "requirement is no oversampling at all, full stop.")
    ap.add_argument("--ntuml-train-manifest")
    ap.add_argument("--ntuml-audio-root")
    ap.add_argument("--ntuml-sample-n", type=int, default=None,
                     help="round 3: after removing --dev-holdout rows, randomly sample this many "
                          "NTUML2021 train rows (seed=--seed) instead of using all remaining "
                          "rows -- round 3 uses NTUML only as a capped MINORITY real source, not "
                          "the bulk real source rounds 1/2 used it as.")
    ap.add_argument("--extra-real-manifests-raw", nargs="+", default=None,
                     help="round 3: one or more additional REAL (non-NTUML) manifests included "
                          "WHOLESALE, each resolved relative to its own directory (e.g. "
                          "data/cv-zhtw/train/manifest.jsonl) -- never dev-held-out or sampled "
                          "here; use --dev-manifest-external for a separate real dev source")
    ap.add_argument("--dev-holdout", type=int, default=200)
    ap.add_argument("--dev-manifest-external", default=None,
                     help="round 3: write --out-dev from THIS manifest (own directory as audio "
                          "root) instead of the NTUML dev-holdout rows -- sampled to "
                          "--dev-sample-n rows with --seed. For loss logging only, exactly like "
                          "the NTUML dev holdout it replaces -- never used for checkpoint "
                          "selection (train_lora.py's --dev-manifest contract).")
    ap.add_argument("--dev-sample-n", type=int, default=None)
    ap.add_argument("--seed", type=int, default=0)
    ap.add_argument("--synth-fraction", type=float, default=0.30)
    ap.add_argument("--cap-total", type=int, default=None,
                     help="dry-run only: randomly subsample the final mix down to this many rows "
                          "(after oversampling, so the ~synth-fraction ratio is preserved in "
                          "expectation), to exercise the pipeline quickly")
    ap.add_argument("--cap-seed", type=int, default=0)
    ap.add_argument("--normalise-labels", action="store_true", default=False,
                     help="round 3.1: label_norm_r31.normalise_label on every training and dev label")
    ap.add_argument("--multi-fraction", type=float, default=0.0)
    ap.add_argument("--multi-wav-dir", default=None)
    ap.add_argument("--multi-max-seconds", type=float, default=28.0)
    ap.add_argument("--multi-gap-seconds", type=float, default=0.3)
    ap.add_argument("--multi-seed", type=int, default=31)
    ap.add_argument("--user-manifest", default=None,
                     help="round 4: the user's labelled clips (see module docstring); "
                          "refused under a dry/ directory")
    ap.add_argument("--user-audio-root", default=None,
                     help="round 4: directory holding the wavs named in --user-manifest")
    ap.add_argument("--user-copies", type=int, default=1,
                     help="round 4: how many times the user rows enter the mix (default 1)")
    ap.add_argument("--out-mix", required=False)
    ap.add_argument("--out-dev", required=False)
    ap.add_argument("--out-summary", required=False,
                     help="write the JSON summary here too (avoids passing a JSON blob through a "
                          "shell variable)")
    args = ap.parse_args()

    if args.selftest:
        sys.exit(0 if _selftest() else 1)

    r2_synth_mode = bool(args.synth_manifests_raw or args.synth_manifests_drop_source)

    if r2_synth_mode:
        for req in ("ntuml_train_manifest", "ntuml_audio_root", "out_mix", "out_dev"):
            if getattr(args, req) is None:
                ap.error(f"--{req.replace('_', '-')} is required unless --selftest")
    else:
        for req in ("synth_manifest", "synth_audio_root", "ntuml_train_manifest",
                    "ntuml_audio_root", "out_mix", "out_dev"):
            if getattr(args, req) is None:
                ap.error(f"--{req.replace('_', '-')} is required unless --selftest")

    per_manifest_stats = None
    n_dup_dropped = 0
    if r2_synth_mode:
        synth_abs, per_manifest_stats = build_r2_synth_pool(
            args.synth_manifests_raw or [],
            args.synth_manifests_drop_source or [],
            clean_labels=args.clean_cjk_labels,
        )
        n_pool_before_dedup = len(synth_abs)
        pool_hours_before_dedup = sum(r.get("duration", 0.0) for r in synth_abs) / 3600.0
        if args.dedupe_synth_by_text:
            synth_abs, n_dup_dropped = dedupe_by_text(synth_abs)
        n_synth = len(synth_abs)
        synth_hours = sum(r.get("duration", 0.0) for r in synth_abs) / 3600.0
    else:
        synth_rows = read_jsonl(args.synth_manifest)
        if args.clean_cjk_labels:
            for r in synth_rows:
                r["text"] = clean_cjk_spacing(r.get("text", ""))
        synth_abs = to_abs(synth_rows, args.synth_audio_root)
        n_synth = len(synth_abs)
        n_pool_before_dedup = n_synth
        pool_hours_before_dedup = sum(r.get("duration", 0.0) for r in synth_abs) / 3600.0
        synth_hours = pool_hours_before_dedup

    ntuml_rows = read_jsonl(args.ntuml_train_manifest)
    if args.clean_cjk_labels:
        for r in ntuml_rows:
            r["text"] = clean_cjk_spacing(r.get("text", ""))

    rng = random.Random(args.seed)
    idx = list(range(len(ntuml_rows)))
    rng.shuffle(idx)
    dev_idx = set(idx[: args.dev_holdout])
    dev_rows = [ntuml_rows[i] for i in range(len(ntuml_rows)) if i in dev_idx]
    train_real_rows = [ntuml_rows[i] for i in range(len(ntuml_rows)) if i not in dev_idx]

    # Round 3: cap NTUML down to a minority sample (seed=--seed, independent
    # random draw from the post-dev-holdout pool -- for round 3 dev_holdout=0
    # so this samples from ALL of NTUML train).
    n_ntuml_before_sample = len(train_real_rows)
    if args.ntuml_sample_n is not None and args.ntuml_sample_n < len(train_real_rows):
        sample_rng = random.Random(args.seed)
        train_real_rows = sample_rng.sample(train_real_rows, args.ntuml_sample_n)
    n_ntuml_after_sample = len(train_real_rows)
    ntuml_sample_hours = round(sum(r.get("duration", 0.0) for r in train_real_rows) / 3600.0, 4)

    # Round 3: additional real (non-NTUML) sources, included wholesale.
    extra_real_abs = []
    extra_real_per_manifest = {}
    for mp in (args.extra_real_manifests_raw or []):
        rows = read_jsonl_abs(mp, clean_labels=args.clean_cjk_labels)
        extra_real_abs.extend(rows)
        extra_real_per_manifest[mp] = {
            "n": len(rows),
            "hours": round(sum(r.get("duration", 0.0) for r in rows) / 3600.0, 4),
            "n_distinct_speakers": _distinct_speaker_count(rows),
        }

    # Round 4: the user's own clips (placeholder slot; absent -> round 3.2 mix).
    user_abs = []
    if args.user_manifest or args.user_audio_root:
        if not (args.user_manifest and args.user_audio_root):
            raise SystemExit("--user-manifest and --user-audio-root must be given together")
        if args.user_copies < 1:
            raise SystemExit("--user-copies must be >= 1")
        user_once = read_user_rows(args.user_manifest, args.user_audio_root,
                                   clean_labels=args.clean_cjk_labels)
        for _ in range(args.user_copies):
            user_abs.extend(dict(r) for r in user_once)
        n_user_distinct = len(user_once)
        user_hours = round(sum(r["duration"] for r in user_once) / 3600.0, 4)
    else:
        n_user_distinct = 0
        user_hours = 0.0

    n_real = len(train_real_rows) + len(extra_real_abs)
    if n_synth == 0:
        raise SystemExit("synth manifest(s) empty after filtering -- cannot build a synthetic training mix")
    if n_real == 0:
        raise SystemExit("no real training rows left (NTUML sample + extra real manifests are both empty)")

    frac = args.synth_fraction
    pre_oversample_fraction = n_synth / (n_synth + n_real) if (n_synth + n_real) else 0.0
    if args.no_oversample:
        copies = 1
    elif args.min_synth_fraction_for_oversample is not None and \
            pre_oversample_fraction >= args.min_synth_fraction_for_oversample:
        copies = 1
    else:
        # want: n_synth*copies / (n_synth*copies + n_real) ~= synth_fraction
        # => copies = ceil( synth_fraction/(1-synth_fraction) * n_real / n_synth )
        target_synth_total = (frac / (1.0 - frac)) * n_real
        copies = max(1, math.ceil(target_synth_total / n_synth))

    real_abs = to_abs(train_real_rows, args.ntuml_audio_root) + extra_real_abs
    for r in user_abs:
        r["_is_user"] = True
    real_abs = real_abs + user_abs
    dev_abs = to_abs(dev_rows, args.ntuml_audio_root)
    dev_source = "ntuml_holdout"
    if args.dev_manifest_external:
        dev_rows_ext = read_jsonl_abs(args.dev_manifest_external, clean_labels=args.clean_cjk_labels)
        n_dev_ext_before_sample = len(dev_rows_ext)
        if args.dev_sample_n is not None and args.dev_sample_n < len(dev_rows_ext):
            dev_rng = random.Random(args.seed)
            dev_rows_ext = dev_rng.sample(dev_rows_ext, args.dev_sample_n)
        dev_abs = dev_rows_ext
        dev_source = f"external:{args.dev_manifest_external}"
    else:
        n_dev_ext_before_sample = None

    # Round 3.1: multi-sentence synthetic rows (plan only; wavs are rendered
    # after the optional cap so a dry run does not write thousands of files).
    n_multi_planned = 0
    multi_k_hist = {}
    if args.multi_fraction and args.multi_fraction > 0:
        if not args.multi_wav_dir:
            raise SystemExit("--multi-wav-dir is required with --multi-fraction")
        pool = list(synth_abs)
        n_target = len(pool)
        n_multi_planned = int(round(args.multi_fraction * n_target))
        mrng = random.Random(args.multi_seed)
        order = list(range(n_target))
        mrng.shuffle(order)
        singles = [pool[i] for i in order[: n_target - n_multi_planned]]
        multi_rows = []
        for mi in range(n_multi_planned):
            idxs, total = draw_multi_group(pool, mrng, args.multi_max_seconds, args.multi_gap_seconds)
            parts = [pool[i] for i in idxs]
            multi_k_hist[len(parts)] = multi_k_hist.get(len(parts), 0) + 1
            multi_rows.append({
                "audio": os.path.join(args.multi_wav_dir, f"m{mi:05d}.wav"),
                "text": "".join(p["text"] for p in parts),
                "duration": round(total, 3),
                "parts": [p["audio"] for p in parts],
                "_multi": True,
            })
        synth_abs = singles + multi_rows

    for r in synth_abs:
        r["_is_synth"] = True
    for r in real_abs:
        r["_is_synth"] = False

    mix_rows = list(real_abs)
    for _ in range(copies):
        mix_rows.extend(synth_abs)

    n_synth_in_mix_before_cap = len(synth_abs) * copies
    n_total_before_cap = len(mix_rows)

    capped = False
    if args.cap_total is not None and args.cap_total < len(mix_rows):
        cap_rng = random.Random(args.cap_seed)
        mix_rows = cap_rng.sample(mix_rows, args.cap_total)
        capped = True

    n_total = len(mix_rows)
    # copies>1 means the SAME synth row dict objects are referenced multiple
    # times in mix_rows (extend(), not a copy) -- use .get (never mutates) to
    # count, then a separate idempotent pop(..., None) pass to strip the tag
    # before writing (a plain .pop in the counting step would KeyError on the
    # second reference to an already-popped shared dict).
    n_synth_in_mix = sum(1 for r in mix_rows if r.get("_is_synth"))
    n_real_in_mix = n_total - n_synth_in_mix
    actual_fraction = (n_synth_in_mix / n_total) if n_total else 0.0
    for r in mix_rows:
        r.pop("_is_synth", None)
    # Round 4: user rows are separate dicts (one per copy), so pop is safe.
    n_user_in_mix = sum(1 for r in mix_rows if r.pop("_is_user", None))

    # Round 3.1: render the multi-sentence wavs that survived the cap.
    n_multi_in_mix = 0
    multi_hours = 0.0
    for r in mix_rows:
        if r.pop("_multi", None):
            actual = render_multi_wav(r["parts"], r["audio"], args.multi_gap_seconds)
            r["duration"] = round(actual, 3)
            n_multi_in_mix += 1
            multi_hours += actual / 3600.0

    # Round 3.1: label normalisation with before/after defect counts over the
    # FINAL mix and dev (the gate in the pipeline re-checks the written files).
    label_norm_report = None
    if args.normalise_labels:
        before = {
            "mix": count_defects([r["text"] for r in mix_rows]),
            "dev": count_defects([r["text"] for r in dev_abs]),
        }
        n_changed_mix = n_changed_dev = 0
        for r in mix_rows:
            new_t = normalise_label(r["text"])
            if new_t != r["text"]:
                n_changed_mix += 1
            r["text"] = new_t
        for r in dev_abs:
            new_t = normalise_label(r["text"])
            if new_t != r["text"]:
                n_changed_dev += 1
            r["text"] = new_t
        if any(not r["text"].strip() for r in mix_rows) or any(not r["text"].strip() for r in dev_abs):
            raise SystemExit("normalisation produced an empty label")
        after = {
            "mix": count_defects([r["text"] for r in mix_rows]),
            "dev": count_defects([r["text"] for r in dev_abs]),
        }
        label_norm_report = {
            "before": before, "after": after,
            "n_labels_changed_mix": n_changed_mix, "n_labels_changed_dev": n_changed_dev,
        }

    write_jsonl(args.out_mix, mix_rows)
    write_jsonl(args.out_dev, dev_abs)

    summary = {
        "n_synth_snapshot": n_synth,
        "n_synth_distinct_speakers": _distinct_speaker_count(synth_abs),
        "synth_copies": copies,
        "n_synth_in_mix_before_cap": n_synth_in_mix_before_cap,
        "n_total_before_cap": n_total_before_cap,
        "capped": capped,
        "cap_total_requested": args.cap_total,
        "n_synth_in_mix": n_synth_in_mix,
        "n_real_in_mix": n_real_in_mix,
        "n_real_train_rows": n_real,
        "n_dev_holdout": len(dev_rows),
        "n_dev_rows_written": len(dev_abs),
        "dev_source": dev_source,
        "n_dev_external_before_sample": n_dev_ext_before_sample,
        "n_total_training_samples": n_total,
        "target_synth_fraction": frac,
        "actual_synth_fraction": actual_fraction,
        "pre_oversample_synth_fraction": pre_oversample_fraction,
        "oversampled": copies > 1,
        "no_oversample_forced": args.no_oversample,
        "r2_synth_pool_before_dedup": n_pool_before_dedup,
        "r2_synth_pool_hours_before_dedup": round(pool_hours_before_dedup, 4),
        "r2_synth_n_duplicates_dropped": n_dup_dropped,
        "r2_synth_hours_after_dedup": round(synth_hours, 4),
        "r2_per_manifest_stats": per_manifest_stats,
        # Round 3 fields (None / empty for round 1/2 invocations).
        "n_ntuml_before_sample": n_ntuml_before_sample,
        "n_ntuml_after_sample": n_ntuml_after_sample,
        "ntuml_sample_n_requested": args.ntuml_sample_n,
        "ntuml_sample_hours": ntuml_sample_hours,
        "n_extra_real_total": len(extra_real_abs),
        "extra_real_per_manifest": extra_real_per_manifest if extra_real_per_manifest else None,
        # Round 3.1 fields.
        "multi_fraction_requested": args.multi_fraction,
        "n_multi_planned": n_multi_planned,
        "n_multi_in_mix": n_multi_in_mix,
        "multi_parts_histogram_planned": multi_k_hist,
        "multi_hours_in_mix": round(multi_hours, 4),
        "n_singles_synth_in_mix": n_synth_in_mix - n_multi_in_mix,
        "label_normalisation": label_norm_report,
        # Round 4 fields (counts only; the user's labels are private).
        "user_manifest_given": bool(args.user_manifest),
        "n_user_distinct": n_user_distinct,
        "user_copies": args.user_copies if args.user_manifest else 0,
        "n_user_in_mix": n_user_in_mix,
        "user_hours_distinct": user_hours,
    }
    if args.out_summary:
        with open(args.out_summary, "w", encoding="utf-8") as f:
            json.dump(summary, f, ensure_ascii=False, indent=2)
    print(json.dumps(summary, ensure_ascii=False))


if __name__ == "__main__":
    main()
