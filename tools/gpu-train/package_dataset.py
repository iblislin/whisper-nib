#!/usr/bin/env python3
# Copyright 2026 Iblis Lin <iblis@apache.org>
# SPDX-License-Identifier: Apache-2.0
"""Package the PUBLIC part of the training data as a Hugging Face dataset folder (#74 step 2):
Common Voice 17.0 zh-TW, nothing else.

    package_dataset.py build  --cv-train-manifest M --cv-dev-manifest M --out DIR
    package_dataset.py verify DIR

This script only writes a local folder. It never uploads anything and has no network code: the
maintainer reviews DIR and publishes it by hand (the upload command is in docs/train-data-licences.md).
What goes in, and why the rest does not, is decided in that document.

The BreezyVoice speech of earlier rounds ("synth4") is NOT packaged and is not used any more
(decision of 2026-12-12: the generator contains CosyVoice weights, docs/train-data-licences.md),
and NTUML2021 is not redistributed (fetch_ntuml_subset.py fetches it from its original location).

Input (manifests of 16 kHz mono 16-bit wav; every row {audio (relative to the manifest's folder),
text, duration, speaker = client_id}): the GPU machine's data/cv-zhtw/train and data/cv-zhtw/dev, or
the folders `cv_extra.py manifests` writes (wav/train, wav/dev_loss, wav/dev_extra, wav/other):
  --cv-train-manifest        Common Voice 17.0 zh-TW train
  --cv-dev-manifest          Common Voice 17.0 zh-TW dev (300 are sampled, like the mix does)
  --cv-dev-extra-manifest    optional: the dev clips beyond the 300 (cv_extra.py)
  --cv-other-manifest        optional: the unvalidated clips that passed the read-back check (cv_extra.py)

Output layout (extracting every wav-*.tar next to its manifest recreates that layout, so the
build_train_mix_real.py reads it directly):
  README.md                           the dataset card (licence, attribution, counts)
  SHA256SUMS                          every other file
  packaging-report.json               counts only
  cv-zhtw/train/manifest.jsonl, cv-zhtw/train/wav-00000.tar ...   members "wav/<name>.flac"
  cv-zhtw/dev/, cv-zhtw/dev-extra/, cv-zhtw/other/                the same shape

Decisions made here, each with its reason:
  * FLAC, not wav: lossless (verify decodes every file and compares the samples with the source
    wav), about half the size.
  * Rows whose text matches a personal-data pattern (e-mail address, URL, phone number, national
    ID number) are LEFT OUT by default (--keep-flagged turns that off). The Common Voice
    sentences are a public-domain collection and a hit is rare, but the check is kept for any web
    text a later version of this package might carry.
  * Common Voice speaker ids (client_id hashes) are replaced by cv-0001, cv-0002, ...
"""
import argparse
import hashlib
import io
import json
import os
import random
import re
import sys
import tarfile

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from build_train_mix_r4 import read_jsonl  # noqa: E402
from pcm16 import is_silent, read_pcm16  # noqa: E402

DEFAULT_REPO_ID = "iblislin/whisper-zhtw-train-real"
SHARD_BYTES = 400 * 1000 * 1000

PII_PATTERNS = {
    "email": re.compile(r"[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,}"),
    "url": re.compile(r"(?:https?://|www\.)\S+", re.I),
    # Taiwan mobile 09xx-xxx-xxx and landline (0x)xxxx-xxxx, with or without separators
    "phone": re.compile(r"(?<!\d)(?:09\d{2}[- ]?\d{3}[- ]?\d{3}|\(?0\d{1,2}\)?[- ]?\d{3,4}[- ]?\d{4})(?!\d)"),
    # Taiwan national ID / resident certificate number
    "national_id": re.compile(r"(?<![A-Za-z0-9])[A-Z][12ABCD]\d{8}(?!\d)"),
}


def pii_flags(text):
    return sorted(name for name, rx in PII_PATTERNS.items() if rx.search(text))


def sha256_file(path, chunk=1 << 20):
    h = hashlib.sha256()
    with open(path, "rb") as f:
        for b in iter(lambda: f.read(chunk), b""):
            h.update(b)
    return h.hexdigest()


def _flac_bytes(wav_path, text=""):
    """-> (flac bytes, duration seconds). Refuses anything but 16 kHz mono, and a clip without
    sound whose row has a `text`."""
    import soundfile as sf
    data, sr = read_pcm16(wav_path)
    if sr != 16000 or data.ndim != 1:
        raise SystemExit(f"{os.path.basename(wav_path)}: expected 16 kHz mono, got {sr} Hz, shape {data.shape}")
    if is_silent(data) and text.strip():
        raise SystemExit(f"{os.path.basename(wav_path)}: the clip has no sound (every sample is 0) but has a text")
    buf = io.BytesIO()
    sf.write(buf, data, sr, format="FLAC", subtype="PCM_16")
    return buf.getvalue(), len(data) / float(sr)


class ShardWriter:
    """Writes `wav-NNNNN.tar` files of at most ~shard_bytes into `directory`."""

    def __init__(self, directory, shard_bytes=SHARD_BYTES):
        self.dir, self.limit = directory, shard_bytes
        self.index, self.size, self.tar, self.files = 0, 0, None, []
        os.makedirs(directory, exist_ok=True)

    def _open(self):
        name = f"wav-{self.index:05d}.tar"
        self.files.append(name)
        self.tar = tarfile.open(os.path.join(self.dir, name), "w", format=tarfile.PAX_FORMAT)
        self.size = 0

    def add(self, member_name, payload):
        if self.tar is None or (self.size and self.size + len(payload) > self.limit):
            self.close_current()
            self._open()
            self.index += 1
        info = tarfile.TarInfo(member_name)
        info.size, info.mtime, info.mode = len(payload), 0, 0o644  # fixed: the same input gives the same shard
        self.tar.addfile(info, io.BytesIO(payload))
        self.size += len(payload)

    def close_current(self):
        if self.tar is not None:
            self.tar.close()
            self.tar = None

    def close(self):
        self.close_current()
        return self.files


def _write_subset(out_dir, subdir, rows, audio_root_of, shard_bytes):
    """rows: [{audio (relative to its manifest dir), text, duration, speaker}] -> manifest + shards.
    `audio_root_of(row)` gives the directory the row's audio path is relative to."""
    d = os.path.join(out_dir, subdir)
    writer = ShardWriter(d, shard_bytes)
    out_rows = []
    total_s = 0.0
    for r in rows:
        src = os.path.join(audio_root_of(r), r["audio"])
        payload, dur = _flac_bytes(src, r["text"])
        base = os.path.splitext(os.path.basename(r["audio"]))[0]
        member = f"wav/{base}.flac"
        writer.add(member, payload)
        out_rows.append({"audio": member, "text": r["text"], "duration": round(dur, 3),
                         "speaker": r["speaker"]})
        total_s += dur
    shards = writer.close()
    with open(os.path.join(d, "manifest.jsonl"), "w", encoding="utf-8") as f:
        for r in out_rows:
            f.write(json.dumps(r, ensure_ascii=False) + "\n")
    return {"rows": len(out_rows), "hours": round(total_s / 3600.0, 4), "shards": shards,
            "speakers": len({r["speaker"] for r in out_rows})}


def drop_flagged(rows, keep_flagged=False):
    """Leave out rows whose text matches a personal-data pattern. -> (kept rows, {pattern: n}, n left out)."""
    flagged, kept, n_left_out = {}, [], 0
    for r in rows:
        flags = pii_flags(r.get("text", ""))
        for fl in flags:
            flagged[fl] = flagged.get(fl, 0) + 1
        if flags and not keep_flagged:
            n_left_out += 1
            continue
        kept.append(r)
    return kept, flagged, n_left_out


EXTRA_SUBSETS = ("dev-extra", "other")      # folders cv-zhtw/dev-extra and cv-zhtw/other (cv_extra.py makes them)


def select_cv(train_manifest, dev_manifest, dev_sample_n, seed, keep_flagged=False, extra_manifests=None):
    """Common Voice rows with the client_id replaced by cv-NNNN (one numbering over every subset,
    in the order train, dev, then the extras). The dev sample is drawn like the mix builders draw it
    (random.Random(seed).sample over the manifest rows, BEFORE any row is left out), so the 300 clips
    are the very clips round 3.2 logged its dev loss on. `extra_manifests` = {"dev-extra": path,
    "other": path}, taken whole. -> (train, dev, {name: rows}, counts)."""
    extra_manifests = extra_manifests or {}
    train = read_jsonl(train_manifest)
    dev = read_jsonl(dev_manifest)
    n_train_before, n_dev_before = len(train), len(dev)
    if dev_sample_n is not None and dev_sample_n < len(dev):
        dev = random.Random(seed).sample(dev, dev_sample_n)
    n_dev_sampled = len(dev)
    train, flagged_train, out_train = drop_flagged(train, keep_flagged)
    dev, flagged_dev, out_dev = drop_flagged(dev, keep_flagged)
    counts = {"flagged_by_pattern": {"train": flagged_train, "dev": flagged_dev}}
    left_out = out_train + out_dev
    extras = {}
    for name, path in extra_manifests.items():
        rows = read_jsonl(path)
        counts[f"{name.replace('-', '_')}_rows_in_manifest"] = len(rows)
        rows, flagged, n_out = drop_flagged(rows, keep_flagged)
        counts["flagged_by_pattern"][name] = flagged
        left_out += n_out
        for r in rows:
            r["_root"] = os.path.dirname(os.path.abspath(path))
        extras[name] = rows
    ids = {}

    def anon(r):
        sp = r.get("speaker", "")
        if sp not in ids:
            ids[sp] = f"cv-{len(ids) + 1:04d}"
        return ids[sp]

    for r in train + dev + [r for rows in extras.values() for r in rows]:
        r["speaker"] = anon(r)
    for r in train:
        r["_root"] = os.path.dirname(os.path.abspath(train_manifest))
    for r in dev:
        r["_root"] = os.path.dirname(os.path.abspath(dev_manifest))
    counts.update({"train_rows_in_manifest": n_train_before, "train_rows": len(train),
                   "dev_rows_in_manifest": n_dev_before, "dev_rows_sampled": n_dev_sampled,
                   "dev_rows": len(dev), "speakers": len(ids), "flagged_rows_left_out": left_out})
    return train, dev, extras, counts


def card_text(repo_id, report):
    tr, dv = report["cv-zhtw/train"], report["cv-zhtw/dev"]
    hours = lambda x: f"{x['hours']:.2f}"  # noqa: E731
    extra_rows = ""
    if "cv-zhtw/dev-extra" in report:
        x = report["cv-zhtw/dev-extra"]
        extra_rows += (f"| `cv-zhtw/dev-extra/` | Common Voice 17.0 zh-TW, the dev clips that are not the 300 loss-logging "
                       f"clips (validated; no speaker of CV test) | {x['rows']} | {hours(x)} | {x['speakers']} | CC0 1.0 |\n")
    if "cv-zhtw/other" in report:
        x = report["cv-zhtw/other"]
        extra_rows += (f"| `cv-zhtw/other/` | Common Voice 17.0 zh-TW, unvalidated (\"other\") clips kept after a "
                       f"read-back check (see below; no speaker of CV test) | {x['rows']} | {hours(x)} | {x['speakers']} | CC0 1.0 |\n")
    extra_text = ""
    if "cv-zhtw/other" in report:
        extra_text = """
## How `other` was selected

The unvalidated clips have fewer votes than Common Voice asks for, so their labels are less certain.
They were kept only when a stock OpenAI Whisper model (`large-v3-turbo`, CTranslate2, float16 on a GPU, greedy decoding) reads them back close
to their label; the threshold, the control measurements and the counts are in
`docs/train-data-licences.md` of the repository. Clips of speakers who appear in Common Voice's test split,
and clips whose sentence is a test sentence, were removed from `dev-extra` and `other`, so the test split
stays clean for evaluation.
"""
    return f"""---
license: cc0-1.0
language:
- zh
pretty_name: Common Voice 17.0 zh-TW, training subset for WhisperNib
task_categories:
- automatic-speech-recognition
size_categories:
- 10K<n<100K
viewer: false
---

# {repo_id}

Real Taiwan-Mandarin speech for training [WhisperNib](https://github.com/iblislin/whisper-nib)
models: a repackaging of **Mozilla Common Voice 17.0, zh-TW** (train, 300 dev clips for loss logging, and
the extra dev and "other" clips listed below). The other real-speech source of the
recipe, NTUML2021, is **not** here: `tools/gpu-train/fetch_ntuml_subset.py` fetches it from its original location. There is no
synthetic speech in this dataset.

| Folder | What | Rows | Hours | Speakers | Licence |
|---|---|---|---|---|---|
| `cv-zhtw/train/` | Common Voice 17.0 zh-TW, train | {tr['rows']} | {hours(tr)} | {tr['speakers']} | CC0 1.0 |
| `cv-zhtw/dev/` | Common Voice 17.0 zh-TW, dev (the 300 clips used for loss logging only) | {dv['rows']} | {hours(dv)} | {dv['speakers']} | CC0 1.0 |
{extra_rows}
Format: `manifest.jsonl` (one `{{"audio", "text", "duration", "speaker"}}` per line) and
`wav-NNNNN.tar` shards of lossless FLAC, 16 kHz mono. Extract every shard in the folder of its
manifest (`tar -xf wav-00000.tar`); the manifest's `audio` paths are then correct. `SHA256SUMS`
lists every file.

## Licence and attribution

Mozilla Common Voice 17.0, zh-TW, released under **CC0 1.0**
(<https://creativecommons.org/publicdomain/zero/1.0/>): no conditions, attribution is a courtesy.
Thank you to the Common Voice contributors and to Mozilla. The copy used is the
`fsicoli/common_voice_17_0` mirror (its card states `cc0-1.0`); Mozilla no longer serves this release
from Hugging Face. Speaker ids (`client_id` hashes) were replaced by `cv-0001` ... so the contributors
cannot be looked up; please do not try to identify them. Rows whose text looks like it contains a
personal data pattern (e-mail address, URL, phone number, national ID number) were left out.
{extra_text}
## Takedown

If a sentence here is your text, or you recognise your voice or personal data, open an issue at
<https://github.com/iblislin/whisper-nib/issues> and the row will be removed.

## Intended use and limits

Training and evaluating speech recognition for Taiwan Mandarin. Common Voice is read speech by
volunteers: it covers spontaneous speech, noisy environments and technical vocabulary poorly, and its
sentences carry little punctuation. The recipe is documented in the repository:
`docs/train-data-licences.md` and `docs/colab-training.md`.
"""


def build(args):
    out = os.path.abspath(args.out)
    if os.path.exists(out) and os.listdir(out):
        raise SystemExit(f"{out} exists and is not empty; choose a new --out (nothing is overwritten)")
    os.makedirs(out, exist_ok=True)
    extra_manifests = {name: getattr(args, "cv_" + name.replace("-", "_") + "_manifest") for name in EXTRA_SUBSETS
                       if getattr(args, "cv_" + name.replace("-", "_") + "_manifest")}
    cv_train, cv_dev, cv_extras, cv_counts = select_cv(args.cv_train_manifest, args.cv_dev_manifest,
                                                       args.dev_sample_n, args.seed, keep_flagged=args.keep_flagged,
                                                       extra_manifests=extra_manifests)
    root_of = lambda r: r["_root"]  # noqa: E731
    report = {
        "cv-zhtw/train": _write_subset(out, os.path.join("cv-zhtw", "train"), cv_train, root_of, args.shard_bytes),
        "cv-zhtw/dev": _write_subset(out, os.path.join("cv-zhtw", "dev"), cv_dev, root_of, args.shard_bytes),
    }
    for name, rows in cv_extras.items():
        report[f"cv-zhtw/{name}"] = _write_subset(out, os.path.join("cv-zhtw", name), rows, root_of, args.shard_bytes)
    report["cv_selection"] = cv_counts
    with open(os.path.join(out, "packaging-report.json"), "w", encoding="utf-8") as f:
        json.dump(report, f, ensure_ascii=False, indent=1, sort_keys=True)
    with open(os.path.join(out, "README.md"), "w", encoding="utf-8") as f:
        f.write(card_text(args.repo_id, report))
    write_sums(out)
    print(json.dumps({k: v for k, v in report.items() if k.endswith("selection")}, ensure_ascii=False))
    for k in [k for k in report if k.startswith("cv-zhtw/")]:
        print(f"{k}: {report[k]['rows']} rows, {report[k]['hours']} h, {len(report[k]['shards'])} shard(s)")
    print(f"wrote {out}; review it, then publish by hand (docs/train-data-licences.md). Nothing was uploaded.")
    return 0


def write_sums(out):
    lines = []
    for root, _dirs, files in os.walk(out):
        for name in files:
            p = os.path.join(root, name)
            rel = os.path.relpath(p, out).replace(os.sep, "/")
            if rel != "SHA256SUMS":
                lines.append((rel, sha256_file(p)))
    with open(os.path.join(out, "SHA256SUMS"), "w", encoding="utf-8") as f:
        for rel, digest in sorted(lines):
            f.write(f"{digest}  {rel}\n")


def verify(directory, source_manifests=None):
    """Check SHA256SUMS (and that no file is missing from it), that every manifest row has its FLAC
    in a shard and every shard member has a row, that every FLAC decodes at 16 kHz mono with the
    manifest's duration (and sound, when the row has a text), and, when `source_manifests` maps a subfolder name to a function
    row -> path of the original wav, that the decoded samples equal the source wav."""
    import numpy as np
    import soundfile as sf
    problems = []
    sums = os.path.join(directory, "SHA256SUMS")
    if not os.path.isfile(sums):
        return ["SHA256SUMS missing"]
    listed = set()
    with open(sums, encoding="utf-8") as f:
        for line in f:
            m = re.fullmatch(r"([0-9a-f]{64})  (.+)\n?", line)
            if not m:
                problems.append(f"unreadable SHA256SUMS line {line[:40]!r}")
                continue
            listed.add(m.group(2))
            p = os.path.join(directory, m.group(2))
            if not os.path.isfile(p):
                problems.append(f"missing {m.group(2)}")
            elif sha256_file(p) != m.group(1):
                problems.append(f"checksum differs {m.group(2)}")
    for root, _d, files in os.walk(directory):
        for name in files:
            rel = os.path.relpath(os.path.join(root, name), directory).replace(os.sep, "/")
            if rel != "SHA256SUMS" and rel not in listed:
                problems.append(f"not in SHA256SUMS: {rel}")
    n_rows = 0
    present = [os.path.join("cv-zhtw", n) for n in EXTRA_SUBSETS
               if os.path.isdir(os.path.join(directory, "cv-zhtw", n))]
    for sub in (os.path.join("cv-zhtw", "train"), os.path.join("cv-zhtw", "dev"), *present):
        d = os.path.join(directory, sub)
        mpath = os.path.join(d, "manifest.jsonl")
        if not os.path.isfile(mpath):
            problems.append(f"{sub}/manifest.jsonl missing")
            continue
        rows = {r["audio"]: r for r in read_jsonl(mpath)}
        n_rows += len(rows)
        seen = set()
        for name in sorted(os.listdir(d)):   # one shard at a time, not the whole set in memory
            if not name.endswith(".tar"):
                continue
            with tarfile.open(os.path.join(d, name)) as t:
                for ti in t:
                    r = rows.get(ti.name)
                    if r is None:
                        problems.append(f"{sub}/{name}: member {ti.name} is in no manifest row")
                        continue
                    seen.add(ti.name)
                    try:
                        data, sr = read_pcm16(io.BytesIO(t.extractfile(ti).read()))
                    except (sf.LibsndfileError, RuntimeError) as e:
                        problems.append(f"{sub}/{ti.name}: does not decode ({e})")
                        continue
                    if sr != 16000 or data.ndim != 1:
                        problems.append(f"{sub}/{ti.name}: {sr} Hz shape {data.shape}")
                    elif abs(len(data) / 16000.0 - r["duration"]) > 0.002:
                        problems.append(f"{sub}/{ti.name}: duration differs from the manifest")
                    if is_silent(data) and r["text"].strip():
                        problems.append(f"{sub}/{ti.name}: no sound (every sample is 0) but the row has a text")
                    if source_manifests and sub in source_manifests:
                        src = source_manifests[sub](r)
                        if src and os.path.isfile(src):
                            ref, _ = read_pcm16(src)
                            if not np.array_equal(ref, data):
                                problems.append(f"{sub}/{ti.name}: samples differ from the source wav")
        for audio in sorted(set(rows) - seen):
            problems.append(f"{sub}: no shard member for the manifest row {audio}")
    if n_rows == 0:
        problems.append("no manifest rows at all")
    return problems


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = ap.add_subparsers(dest="cmd", required=True)
    b = sub.add_parser("build", help="write the dataset folder (never uploads)")
    b.add_argument("--cv-train-manifest", required=True)
    b.add_argument("--cv-dev-manifest", required=True)
    b.add_argument("--cv-dev-extra-manifest", default=None, help="cv_extra.py: the dev clips that are not the 300")
    b.add_argument("--cv-other-manifest", default=None, help="cv_extra.py: the unvalidated clips that passed the read-back check")
    b.add_argument("--dev-sample-n", type=int, default=300)
    b.add_argument("--seed", type=int, default=0)
    b.add_argument("--out", required=True, help="a new or empty directory")
    b.add_argument("--repo-id", default=DEFAULT_REPO_ID, help="only written into the card text")
    b.add_argument("--shard-bytes", type=int, default=SHARD_BYTES)
    b.add_argument("--keep-flagged", action="store_true",
                   help="keep rows whose text matches a personal-data pattern (default: leave them out)")
    v = sub.add_parser("verify", help="check a folder written by build")
    v.add_argument("directory")
    args = ap.parse_args(argv)
    if args.cmd == "build":
        return build(args)
    problems = verify(args.directory)
    for p in problems:
        print("PROBLEM:", p)
    print("VERIFY OK" if not problems else f"VERIFY FAILED: {len(problems)} problem(s)")
    return 0 if not problems else 1


if __name__ == "__main__":
    sys.exit(main())
