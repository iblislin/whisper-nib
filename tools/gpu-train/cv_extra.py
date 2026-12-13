#!/usr/bin/env python3
# Copyright 2026 Iblis Lin <iblis@apache.org>
# SPDX-License-Identifier: Apache-2.0
"""More real speech from Common Voice 17.0 zh-TW for the real-speech recipe (#74, 2026-12-12).

Two extra sources beyond the 7,113 train clips round 3.2 used, both CC0 and both from the
fsicoli/common_voice_17_0 mirror (docs/train-data-licences.md):

  dev-extra   the dev clips that are NOT the 300 loss-logging clips (the 300 are drawn exactly as
              build_train_mix_r4.py draws them, random.Random(0).sample over the manifest order)
  other       the unvalidated clips ("other": fewer than the votes needed to be validated). They
              are kept only when an independent model reads them back close to their label.

Rules for BOTH (the point of this file):
  * a clip is dropped when its client_id appears in CV zh-TW TEST, so the test set stays clean;
  * a clip is dropped when its sentence is a sentence of CV test or of the 300 dev-loss clips;
  * an optional private list of sentences (--exclude-texts, the maintainer's own evaluation set)
    drops every clip with that sentence; only counts are printed.

The consistency filter for "other": clips are packed into 30-second windows (a CPU decode of one
short clip costs a whole 30-second encoder pass, so packing six at a time makes a 28-hour
set possible on CPU), the window is transcribed by a stock, non-PRC Whisper model, and the
hypothesis is aligned to the concatenated labels so that every error is charged to the clip it
falls in. The drop threshold is NOT a guess: it is a quantile of the same measurement taken on
validated clips (CV train), packed and decoded the same way, and it is cross-checked against a
decode of each clip alone and against mismatched labels. See docs/train-data-licences.md.

    cv_extra.py select    --tsv-dir D --out W [--exclude-texts FILE]
    cv_extra.py decode    --subset NAME --raw R --out W [--workers 4]
    cv_extra.py score     --subset NAME --out W --model CT2_DIR [--shard I/N] [--max-clips N]
    cv_extra.py report    --out W
    cv_extra.py finalize  --out W --threshold T
    cv_extra.py manifests --out W        (then package_dataset.py build ...)

Standard library plus numpy and soundfile; opencc, faster-whisper and ffmpeg only for the steps
that use them. Nothing here uses a GPU.
"""
import argparse
import csv
import json
import os
import random
import re
import subprocess
import sys
import tarfile
import unicodedata

DEV_SAMPLE_N = 300          # the loss-logging clips of every round since 3.2
SEED = 0
CALIBRATION_N = 1500        # validated CV train clips measured the same way as "other"
MAX_WINDOW_S = 28.0         # Whisper reads 30 s
GAP_S = 1.0                 # silence between two packed clips
MAX_CLIPS_PER_WINDOW = 8
TARGET_GOOD_DROP = 0.05     # the threshold drops this share of VALIDATED clips (see choose_threshold)

csv.field_size_limit(10 ** 7)


# ---------------------------------------------------------------------------------------------
# transcripts and selection
# ---------------------------------------------------------------------------------------------

def read_tsv(path):
    with open(path, encoding="utf-8", newline="") as f:
        return list(csv.DictReader(f, delimiter="\t", quoting=csv.QUOTE_NONE))


def read_durations(path):
    """clip_durations.tsv: `clip` and `duration[ms]` -> {clip file name: seconds}."""
    out = {}
    with open(path, encoding="utf-8") as f:
        next(f)
        for line in f:
            parts = line.rstrip("\n").split("\t")
            if len(parts) >= 2:
                try:
                    out[parts[0]] = float(parts[1]) / 1000.0
                except ValueError:
                    pass
    return out


def norm_text(text):
    """NFKC, lower case, no punctuation or white space: what a CER is computed on (the same rule
    as whisperwriter.evalset.metrics.normalise)."""
    folded = unicodedata.normalize("NFKC", text).lower()
    return "".join(ch for ch in folded if not ch.isspace() and not unicodedata.category(ch).startswith("P"))


_T2S = None


def fold(text):
    """Normalise and fold Traditional to Simplified characters (OpenCC t2s), on both sides of a
    comparison: a model that answers in the other script is not an error, and a character-level
    fold cannot rewrite a word the way s2twp does."""
    global _T2S
    if _T2S is None:
        import opencc
        _T2S = opencc.OpenCC("t2s")
    return norm_text(_T2S.convert(text))


def _row(r, durations, subset):
    return {"path": r["path"], "client_id": r["client_id"], "sentence": r["sentence"],
            "duration": durations.get(r["path"], 0.0), "up_votes": r.get("up_votes", ""),
            "down_votes": r.get("down_votes", ""), "subset": subset}


def _hours(rows):
    return round(sum(r["duration"] for r in rows) / 3600.0, 2)


def select(tsv_dir, exclude_texts=(), dev_sample_n=DEV_SAMPLE_N, seed=SEED, calibration_n=CALIBRATION_N):
    """-> (subsets, report). subsets: {'dev_loss', 'dev_extra', 'other', 'calibration'} lists of rows;
    report: every exclusion step with its clip count and hours (counts only, no text)."""
    dur = read_durations(os.path.join(tsv_dir, "clip_durations.tsv"))
    train, dev, test, other = (read_tsv(os.path.join(tsv_dir, f"{n}.tsv")) for n in ("train", "dev", "test", "other"))
    test_clients = {r["client_id"] for r in test}
    test_sentences = {r["sentence"] for r in test}
    # the 300 loss-logging clips: exactly the sample build_train_mix_r4.py / package_dataset.py draw
    dev300 = random.Random(seed).sample(dev, dev_sample_n)
    dev300_paths = {r["path"] for r in dev300}
    dev300_sentences = {r["sentence"] for r in dev300}
    private = {fold(t) for t in exclude_texts if t.strip()}
    report = {"test_clips": len(test), "test_clients": len(test_clients),
              "train_clients_in_test": len({r["client_id"] for r in train} & test_clients),
              "dev_clients_in_test": len({r["client_id"] for r in dev} & test_clients),
              "private_sentences_given": len(private)}

    def pipeline(name, rows):
        steps = [("clips in the mirror", len(rows), _hours([_row(r, dur, name) for r in rows]))]
        rows = [r for r in rows if fold(r["sentence"])]
        steps.append(("with a sentence", len(rows), None))
        for label, keep in (
                ("client_id not in CV test", lambda r: r["client_id"] not in test_clients),
                ("sentence not a CV test sentence", lambda r: r["sentence"] not in test_sentences),
                ("sentence not one of the 300 dev-loss sentences", lambda r: r["sentence"] not in dev300_sentences),
                ("sentence not in the private evaluation list", lambda r: fold(r["sentence"]) not in private)):
            rows = [r for r in rows if keep(r)]
            steps.append((label, len(rows), _hours([_row(r, dur, name) for r in rows])))
        return rows, [{"step": s, "clips": n, "hours": h} for s, n, h in steps]

    dev_extra, report["dev_extra_steps"] = pipeline("dev_extra", [r for r in dev if r["path"] not in dev300_paths])
    other_rows, report["other_steps"] = pipeline("other", other)
    # calibration: validated clips (CV train) measured with the same method as "other"
    cal_pool = [r for r in train if fold(r["sentence"])]
    calibration = random.Random(seed + 1).sample(cal_pool, min(calibration_n, len(cal_pool)))
    subsets = {
        "train": [_row(r, dur, "train") for r in train if fold(r["sentence"])],
        "dev_loss": [_row(r, dur, "dev_loss") for r in dev300],
        "dev_extra": [_row(r, dur, "dev_extra") for r in dev_extra],
        "other": [_row(r, dur, "other") for r in other_rows],
        "calibration": [_row(r, dur, "calibration") for r in calibration],
    }
    report["hours"] = {k: _hours(v) for k, v in subsets.items()}
    report["clips"] = {k: len(v) for k, v in subsets.items()}
    report["speakers"] = {k: len({r["client_id"] for r in v}) for k, v in subsets.items()}
    return subsets, report


# ---------------------------------------------------------------------------------------------
# audio
# ---------------------------------------------------------------------------------------------

def index_tars(raw_dir, subset_dir):
    """{clip file name: (tar path, data offset, size)} for every mp3 in raw/audio/<subset_dir>/*.tar.
    The offset lets a clip be read with one seek: looking a member up by name scans every header of
    the tar, which makes 30,000 lookups quadratic."""
    index = {}
    d = os.path.join(raw_dir, "audio", subset_dir)
    for name in sorted(os.listdir(d)):
        if name.endswith(".tar"):
            with tarfile.open(os.path.join(d, name)) as t:
                for m in t.getmembers():
                    if m.isfile() and m.name.endswith(".mp3"):
                        index[os.path.basename(m.name)] = (os.path.join(d, name), m.offset_data, m.size)
    return index


def decode_clip(tar_path, offset, size, out_wav):
    """An mp3 inside a tar (by offset and size) -> 16 kHz mono 16-bit wav through ffmpeg. -> seconds."""
    with open(tar_path, "rb") as f:
        f.seek(offset)
        data = f.read(size)
    done = subprocess.run(["ffmpeg", "-v", "error", "-y", "-i", "pipe:0", "-ar", "16000", "-ac", "1",
                           "-acodec", "pcm_s16le", "-f", "wav", out_wav], input=data, capture_output=True)
    if done.returncode != 0:
        raise RuntimeError(f"ffmpeg failed on {os.path.basename(out_wav)}: {done.stderr.decode('utf-8', 'replace')[:200]}")
    import soundfile as sf
    return sf.info(out_wav).duration


# ---------------------------------------------------------------------------------------------
# the measurement: windows, alignment, thresholds
# ---------------------------------------------------------------------------------------------

def pack_windows(clips, max_seconds=MAX_WINDOW_S, gap=GAP_S, max_clips=MAX_CLIPS_PER_WINDOW):
    """Greedy windows over `clips` (dicts with 'duration', in the given order: sort by speaker
    first so that a window sounds like one conversation). A clip longer than a window is alone."""
    windows, cur, used = [], [], 0.0
    for c in clips:
        need = c["duration"] + (gap if cur else 0.0)
        if cur and (used + need > max_seconds or len(cur) >= max_clips):
            windows.append(cur)
            cur, used, need = [], 0.0, c["duration"]
        cur.append(c)
        used += need
    if cur:
        windows.append(cur)
    return windows


def align_errors(refs, hyp):
    """Levenshtein-align `hyp` to ''.join(refs) and charge every error to the reference piece it
    falls in. A substitution or deletion belongs to the piece of its reference character, an
    insertion to the piece of the reference character before it (the first one for a leading
    insertion). -> [(errors, ref_len)] per piece."""
    ref = "".join(refs)
    owner = [i for i, r in enumerate(refs) for _ in r]
    n, m = len(ref), len(hyp)
    prev = list(range(m + 1))
    rows = [prev]
    for i in range(1, n + 1):
        cur = [i] + [0] * m
        for j in range(1, m + 1):
            cur[j] = min(prev[j - 1] + (ref[i - 1] != hyp[j - 1]), prev[j] + 1, cur[j - 1] + 1)
        rows.append(cur)
        prev = cur
    errors = [0] * len(refs)
    i, j = n, m
    while i > 0 or j > 0:
        here = rows[i][j]
        if i > 0 and j > 0 and here == rows[i - 1][j - 1] + (ref[i - 1] != hyp[j - 1]):
            errors[owner[i - 1]] += ref[i - 1] != hyp[j - 1]
            i, j = i - 1, j - 1
        elif i > 0 and here == rows[i - 1][j] + 1:
            errors[owner[i - 1]] += 1
            i -= 1
        else:
            errors[owner[i - 1] if i > 0 else (owner[0] if owner else 0)] += 1
            j -= 1
    return [(e, len(r)) for e, r in zip(errors, refs)]


def quantile(values, q):
    v = sorted(values)
    if not v:
        raise ValueError("no values")
    pos = q * (len(v) - 1)
    lo = int(pos)
    hi = min(lo + 1, len(v) - 1)
    return v[lo] + (v[hi] - v[lo]) * (pos - lo)


def choose_threshold(good_cers, share=TARGET_GOOD_DROP):
    """The drop threshold: the CER that only `share` of the VALIDATED clips exceed when they are
    measured the same way. A clip of "other" above it is more discrepant than (1 - share) of the
    clips that two or more contributors confirmed."""
    return quantile(good_cers, 1.0 - share)


def window_id(window):
    return f"{window[0]['path']}+{len(window)}"


def load_done(path):
    done = set()
    if os.path.isfile(path):
        with open(path, encoding="utf-8") as f:
            for line in f:
                try:
                    done.add(json.loads(line)["window"])
                except (ValueError, KeyError):
                    pass          # a torn last line of a killed run: that window is simply redone
    return done


def score_windows(windows, load_audio, transcribe, out_path, log=print):
    """For every window not yet in `out_path`: concatenate the clips (GAP_S of silence between),
    transcribe, align, append one JSON line per clip. `load_audio(clip) -> float32 mono 16 kHz`,
    `transcribe(audio) -> text`. Resumable: re-running skips finished windows."""
    import numpy as np
    done = load_done(out_path)
    gap = np.zeros(int(GAP_S * 16000), dtype="float32")
    os.makedirs(os.path.dirname(os.path.abspath(out_path)), exist_ok=True)
    n_new = 0
    if os.path.isfile(out_path) and os.path.getsize(out_path):
        with open(out_path, "rb") as f:             # a killed run can leave a line without its newline:
            f.seek(-1, os.SEEK_END)                 # end it, or the next record would be glued onto it
            torn = f.read(1) != b"\n"
        if torn:
            with open(out_path, "ab") as f:
                f.write(b"\n")
    with open(out_path, "a", encoding="utf-8") as out:
        for w in windows:
            wid = window_id(w)
            if wid in done:
                continue
            parts = []
            for k, c in enumerate(w):
                if k:
                    parts.append(gap)
                parts.append(load_audio(c))
            hyp = fold(transcribe(np.concatenate(parts)))
            refs = [fold(c["sentence"]) for c in w]
            for k, (c, (err, n)) in enumerate(zip(w, align_errors(refs, hyp))):
                row = {"window": wid, "path": c["path"], "errors": err, "ref_len": n,
                       "cer": err / n if n else None, "n_clips": len(w)}
                if k == 0:
                    row["hyp"] = hyp        # the window's hypothesis, kept once: the mismatch control re-aligns it
                out.write(json.dumps(row, ensure_ascii=False) + "\n")
            out.flush()
            n_new += 1
            if n_new % 50 == 0:
                log(f"{n_new} windows done")
    return n_new


def read_scores(path):
    rows = []
    with open(path, encoding="utf-8") as f:
        for line in f:
            try:
                rows.append(json.loads(line))
            except ValueError:
                pass
    return rows


def describe(values):
    return {"n": len(values), "mean": round(sum(values) / len(values), 4),
            **{f"p{int(q * 100)}": round(quantile(values, q), 4) for q in (0.5, 0.75, 0.9, 0.95, 0.97, 0.99)}}


class CT2Transcriber:
    """Greedy decode of one 30-second window with a CTranslate2 Whisper model (CPU int8 by default;
    `device="cuda", compute_type="float16"` for a GPU, one process at a time)."""

    def __init__(self, model_dir, threads=8, device="cpu", compute_type=None):
        from faster_whisper import WhisperModel
        compute_type = compute_type or ("float16" if device == "cuda" else "int8")
        self.model = WhisperModel(model_dir, device=device, compute_type=compute_type, cpu_threads=threads)

    def __call__(self, audio):
        # With timestamps ON: without them the model often stops after the first clip of a window
        # (measured: 6 clips packed, an end-of-text after the first, the other five "deleted").
        segments, _info = self.model.transcribe(audio, language="zh", task="transcribe", beam_size=1,
                                                temperature=0.0, condition_on_previous_text=False,
                                                without_timestamps=False, vad_filter=False)
        return "".join(s.text for s in segments)


# ---------------------------------------------------------------------------------------------
# command line
# ---------------------------------------------------------------------------------------------

def _write_jsonl(path, rows):
    os.makedirs(os.path.dirname(os.path.abspath(path)), exist_ok=True)
    with open(path, "w", encoding="utf-8") as f:
        for r in rows:
            f.write(json.dumps(r, ensure_ascii=False) + "\n")


def _read_jsonl(path):
    with open(path, encoding="utf-8") as f:
        return [json.loads(l) for l in f if l.strip()]


def wav_path(work, subset, clip):
    subset = "train" if subset == "calibration" else subset      # the calibration clips ARE train clips
    return os.path.join(work, "wav", subset, clip[:-4] + ".wav")


def cmd_select(a):
    texts = []
    if a.exclude_texts:
        with open(a.exclude_texts, encoding="utf-8") as f:
            texts = [l.strip() for l in f if l.strip()]
    subsets, report = select(a.tsv_dir, texts)
    for name, rows in subsets.items():
        _write_jsonl(os.path.join(a.out, "selection", f"{name}.jsonl"), rows)
    with open(os.path.join(a.out, "selection", "report.json"), "w", encoding="utf-8") as f:
        json.dump(report, f, indent=1, sort_keys=True)
    print(json.dumps(report, indent=1, sort_keys=True))
    return 0


AUDIO_DIR = {"dev_extra": "dev", "dev_loss": "dev", "other": "other", "train": "train", "calibration": "train"}


def cmd_decode(a):
    from concurrent.futures import ThreadPoolExecutor
    rows = _read_jsonl(os.path.join(a.out, "selection", f"{a.subset}.jsonl"))
    index = index_tars(a.raw, AUDIO_DIR[a.subset])
    os.makedirs(os.path.dirname(wav_path(a.out, a.subset, "x.mp3")), exist_ok=True)
    todo = [r for r in rows if not os.path.isfile(wav_path(a.out, a.subset, r["path"]))]
    missing = [r["path"] for r in todo if r["path"] not in index]
    if missing:
        raise SystemExit(f"{len(missing)} clips of {a.subset} are not in the tars")
    print(f"{len(todo)} of {len(rows)} clips to decode")

    def one(r):
        tmp = wav_path(a.out, a.subset, r["path"]) + ".part"
        decode_clip(*index[r["path"]], tmp)
        os.replace(tmp, wav_path(a.out, a.subset, r["path"]))
    with ThreadPoolExecutor(a.workers) as ex:
        for i, _ in enumerate(ex.map(one, todo), 1):
            if i % 2000 == 0:
                print(f"{i} decoded")
    return 0


def cmd_score(a):
    import soundfile as sf
    rows = _read_jsonl(os.path.join(a.out, "selection", f"{a.subset}.jsonl"))
    if a.sample:
        rows = random.Random(5).sample(rows, a.sample)
    for r in rows:
        if r["duration"] <= 0:
            r["duration"] = sf.info(wav_path(a.out, a.subset, r["path"])).duration
    rows.sort(key=lambda r: (r["client_id"], r["path"]))
    windows = pack_windows(rows, max_clips=a.max_clips)
    i, n = (int(x) for x in a.shard.split("/"))
    windows = windows[i::n]
    tag = f"{a.subset}-m{a.max_clips}" + (f"-{a.tag}" if a.tag else "")
    out_path = os.path.join(a.out, "scores", f"{tag}.{i}of{n}.jsonl")
    tr = CT2Transcriber(a.model, a.threads, a.device)
    load = lambda c: sf.read(wav_path(a.out, a.subset, c["path"]), dtype="float32")[0]  # noqa: E731
    print(f"{len(windows)} windows of this shard -> {out_path}")
    score_windows(windows, load, tr, out_path)
    return 0


def _scores_for(work, tag):
    d = os.path.join(work, "scores")
    rows = []
    for name in sorted(os.listdir(d)) if os.path.isdir(d) else []:
        if name.startswith(tag + ".") and name.endswith(".jsonl"):
            rows += read_scores(os.path.join(d, name))
    return rows


def mismatch_cers(windows, hyp_by_window):
    """The negative control: every window's labels scored against the NEXT window's hypothesis. If
    the filter works these clips look wrong (CER near 1); the threshold must sit far below them."""
    out = []
    ids = [window_id(w) for w in windows if window_id(w) in hyp_by_window]
    by_id = {window_id(w): w for w in windows}
    for k, wid in enumerate(ids):
        w, hyp = by_id[wid], hyp_by_window[ids[(k + 1) % len(ids)]]
        for err, n in align_errors([fold(c["sentence"]) for c in w], hyp):
            if n:
                out.append(err / n)
    return out


def cmd_report(a):
    tag = "m%d" % a.max_clips
    cal = _scores_for(a.out, f"calibration-{tag}")
    good = [r["cer"] for r in cal if r["cer"] is not None]
    other_rows = _scores_for(a.out, f"other-{tag}")
    other = [r["cer"] for r in other_rows if r["cer"] is not None]
    if not good:
        raise SystemExit("no calibration scores yet")
    t = choose_threshold(good)
    print("validated clips (calibration, CV train), packed:", describe(good))
    print(f"threshold = the {1 - TARGET_GOOD_DROP:.0%} quantile of the validated clips = {t:.4f}")
    # negative control: mismatched labels
    cal_rows = _read_jsonl(os.path.join(a.out, "selection", "calibration.jsonl"))
    durs = {r["path"]: r["duration"] for r in cal_rows}
    for r in cal_rows:
        r["duration"] = durs[r["path"]]
    cal_rows.sort(key=lambda r: (r["client_id"], r["path"]))
    windows = pack_windows(cal_rows, max_clips=a.max_clips)
    hyps = {r["window"]: r["hyp"] for r in cal if "hyp" in r}
    wrong = mismatch_cers(windows, hyps)
    if wrong:
        print("mismatched labels (negative control):", describe(wrong),
              f"-> {sum(c > t for c in wrong) / len(wrong):.1%} of them are above the threshold")
    if other:
        print("other, packed:", describe(other))
        for x in (t, 0.2, 0.3, 0.5, 0.8):
            print(f"  CER > {x:.3f}: drops {sum(c > x for c in other) / len(other):.3%} of other "
                  f"and {sum(c > x for c in good) / len(good):.3%} of the validated clips")
    single = {r["path"]: r["cer"] for r in _scores_for(a.out, "other-m1-s") if r["cer"] is not None}
    packed = {r["path"]: r["cer"] for r in other_rows if r["cer"] is not None}
    both = sorted(set(single) & set(packed))
    if both:
        agree = sum((single[p] > t) == (packed[p] > t) for p in both)
        diff = [packed[p] - single[p] for p in both]
        print(f"packed vs alone, {len(both)} clips of other: same keep/drop decision for {agree} "
              f"({agree / len(both):.1%}); mean CER packed - alone = {sum(diff) / len(diff):+.4f}; "
              f"alone would drop {sum(single[p] > t for p in both)}, packed drops {sum(packed[p] > t for p in both)}")
    return 0


def cmd_finalize(a):
    scores = {r["path"]: r for r in _scores_for(a.out, "other-m%d" % a.max_clips)}
    rows = _read_jsonl(os.path.join(a.out, "selection", "other.jsonl"))
    kept, dropped, unscored = [], [], []
    for r in rows:
        s = scores.get(r["path"])
        if s is None or s["cer"] is None:
            unscored.append(r)
        elif s["cer"] > a.threshold:
            dropped.append(r)
        else:
            kept.append(r)
    _write_jsonl(os.path.join(a.out, "selection", "other-kept.jsonl"), kept)
    h = lambda rs: round(sum(r["duration"] for r in rs) / 3600.0, 2)  # noqa: E731
    summary = {"threshold": a.threshold, "other_candidates": len(rows), "kept": len(kept), "kept_hours": h(kept),
               "dropped": len(dropped), "dropped_hours": h(dropped), "unscored": len(unscored)}
    with open(os.path.join(a.out, "selection", "other-filter-summary.json"), "w", encoding="utf-8") as f:
        json.dump(summary, f, indent=1)
    print(json.dumps(summary, indent=1))
    return 0 if not unscored else 1


def cmd_manifests(a):
    """manifest.jsonl next to the wavs of every subset, in the shape package_dataset.py reads."""
    import soundfile as sf
    for name, src in (("train", "train"), ("dev_loss", "dev_loss"), ("dev_extra", "dev_extra"), ("other", "other-kept")):
        path = os.path.join(a.out, "selection", f"{src}.jsonl")
        if not os.path.isfile(path):
            print(f"{name}: {src}.jsonl is missing (run finalize first)" if name == "other" else f"{name}: missing")
            return 1
        rows = _read_jsonl(path)
        out = [{"audio": r["path"][:-4] + ".wav", "text": r["sentence"], "speaker": r["client_id"],
                "duration": round(sf.info(wav_path(a.out, name, r["path"])).duration, 3)} for r in rows]
        _write_jsonl(os.path.join(os.path.dirname(wav_path(a.out, name, "x.mp3")), "manifest.jsonl"), out)
        print(f"{name}: {len(out)} clips, {sum(r['duration'] for r in out) / 3600:.2f} h")
    return 0


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = ap.add_subparsers(dest="cmd", required=True)
    s = sub.add_parser("select")
    s.add_argument("--tsv-dir", required=True)
    s.add_argument("--out", required=True)
    s.add_argument("--exclude-texts", default=None, help="private: one sentence per line, never printed")
    d = sub.add_parser("decode")
    d.add_argument("--subset", required=True, choices=sorted(AUDIO_DIR))
    d.add_argument("--raw", required=True)
    d.add_argument("--out", required=True)
    d.add_argument("--workers", type=int, default=4)
    c = sub.add_parser("score")
    c.add_argument("--subset", required=True, choices=sorted(AUDIO_DIR))
    c.add_argument("--out", required=True)
    c.add_argument("--model", required=True)
    c.add_argument("--threads", type=int, default=8)
    c.add_argument("--device", default="cpu", choices=("cpu", "cuda"))
    c.add_argument("--shard", default="0/1")
    c.add_argument("--max-clips", type=int, default=MAX_CLIPS_PER_WINDOW)
    c.add_argument("--sample", type=int, default=0, help="score only this many randomly chosen clips")
    c.add_argument("--tag", default="")
    r = sub.add_parser("report")
    r.add_argument("--out", required=True)
    r.add_argument("--max-clips", type=int, default=MAX_CLIPS_PER_WINDOW)
    f = sub.add_parser("finalize")
    f.add_argument("--out", required=True)
    f.add_argument("--threshold", type=float, required=True)
    f.add_argument("--max-clips", type=int, default=MAX_CLIPS_PER_WINDOW)
    m = sub.add_parser("manifests")
    m.add_argument("--out", required=True)
    a = ap.parse_args(argv)
    return {"select": cmd_select, "decode": cmd_decode, "score": cmd_score, "report": cmd_report,
            "finalize": cmd_finalize, "manifests": cmd_manifests}[a.cmd](a)


if __name__ == "__main__":
    sys.exit(main())
