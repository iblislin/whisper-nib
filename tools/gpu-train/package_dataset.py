#!/usr/bin/env python3
# Copyright 2026 Iblis Lin <iblis@apache.org>
# SPDX-License-Identifier: Apache-2.0
"""Package the PUBLIC part of the r3.2 training data as a Hugging Face dataset folder (#74 step 2).

    package_dataset.py build  --synth4-manifest M --cv-train-manifest M --cv-dev-manifest M --out DIR
    package_dataset.py verify DIR

This script only writes a local folder. It never uploads anything and has no network code: the
maintainer reviews DIR and publishes it by hand (the upload command is in docs/train-data-licences.md).
What goes in, and why the rest does not, is decided in that document.

Input layout (the layout of the GPU machine's data/ directory, 16 kHz mono 16-bit wav):
  data/synth4/manifest.jsonl          BreezyVoice speech of FineWeb2 sentences
  data/synth4/wav/*.wav               (the manifest also carries "source" rows: old single-speaker
                                      clips from earlier rounds, which round 3.2 dropped)
  data/cv-zhtw/train/manifest.jsonl   Common Voice 17.0 zh-TW train, speaker = client_id
  data/cv-zhtw/dev/manifest.jsonl     Common Voice 17.0 zh-TW dev (300 are sampled, like the mix does)

Output layout (extracting every wav-*.tar next to its manifest recreates the layout above, so
the notebook calls build_train_mix_r4.py with the same arguments as pipeline_r4.sh):
  README.md                           the dataset card (licences, attribution, counts)
  SHA256SUMS                          every other file
  packaging-report.json               counts only
  synth4/manifest.jsonl, synth4/wav-00000.tar ...        members "wav/<name>.flac"
  cv-zhtw/train/manifest.jsonl, cv-zhtw/train/wav-00000.tar ...
  cv-zhtw/dev/manifest.jsonl,   cv-zhtw/dev/wav-00000.tar ...

Decisions made here, each with its reason:
  * FLAC, not wav: lossless (verify decodes every file and compares the samples with the source
    wav), about half the size.
  * The synthetic sentences get the same treatment the training mix gives them (rows with a
    "source" key dropped, CJK-space-CJK whitespace removed, duplicates by text removed), so the
    hosted set IS the pool the mix draws from.
  * Rows whose text matches a personal-data pattern (e-mail address, URL, phone number, national
    ID number) are LEFT OUT by default (--keep-flagged turns that off). FineWeb2 anonymises only
    e-mails and public IPs and says PII remains (its card, "Personal and Sensitive Information").
  * Common Voice speaker ids (client_id hashes) are replaced by cv-0001, cv-0002, ...; the
    synthetic speakers are already anonymous (spk000 ...).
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
from build_train_mix_r4 import dedupe_by_text, read_jsonl  # noqa: E402
from clean_labels import clean_cjk_spacing  # noqa: E402

DEFAULT_REPO_ID = "iblislin/whisper-turbo-zhtw-train-r32"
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


def _flac_bytes(wav_path):
    """-> (flac bytes, duration seconds). Refuses anything but 16 kHz mono."""
    import numpy as np  # noqa: F401  (soundfile needs it for array I/O)
    import soundfile as sf
    data, sr = sf.read(wav_path, dtype="int16")
    if sr != 16000 or data.ndim != 1:
        raise SystemExit(f"{os.path.basename(wav_path)}: expected 16 kHz mono, got {sr} Hz, shape {data.shape}")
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
        payload, dur = _flac_bytes(src)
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


def select_synth(manifest_path, keep_flagged=False):
    """The pool build_train_mix_r4.py draws its synthetic rows from, minus rows with personal-data
    patterns. -> (rows, counts)."""
    root = os.path.dirname(os.path.abspath(manifest_path))
    rows = read_jsonl(manifest_path)
    counts = {"manifest_rows": len(rows)}
    rows = [r for r in rows if "source" not in r]
    counts["after_dropping_source_rows"] = len(rows)
    for r in rows:
        r["text"] = clean_cjk_spacing(r.get("text", ""))
        r["_root"] = root
    rows, n_dup = dedupe_by_text(rows)
    counts["duplicates_by_text_dropped"] = n_dup
    counts["after_dedupe"] = len(rows)
    flagged = {}
    kept = []
    n_left_out = 0
    for r in rows:
        flags = pii_flags(r["text"])
        for fl in flags:
            flagged[fl] = flagged.get(fl, 0) + 1
        if flags and not keep_flagged:
            n_left_out += 1
            continue
        kept.append(r)
    counts["flagged_by_pattern"] = flagged
    counts["flagged_rows_left_out"] = n_left_out
    counts["packaged"] = len(kept)
    return kept, counts


def select_cv(train_manifest, dev_manifest, dev_sample_n, seed):
    """Common Voice rows with the client_id replaced by cv-NNNN. The dev sample is drawn like
    build_train_mix_r4.py draws it (random.Random(seed).sample over the manifest rows), so the
    300 clips are the very clips round 3.2 logged its dev loss on."""
    train = read_jsonl(train_manifest)
    dev = read_jsonl(dev_manifest)
    n_dev_before = len(dev)
    if dev_sample_n is not None and dev_sample_n < len(dev):
        dev = random.Random(seed).sample(dev, dev_sample_n)
    ids = {}

    def anon(r):
        sp = r.get("speaker", "")
        if sp not in ids:
            ids[sp] = f"cv-{len(ids) + 1:04d}"
        return ids[sp]

    for r in train + dev:
        r["speaker"] = anon(r)
    for r in train:
        r["_root"] = os.path.dirname(os.path.abspath(train_manifest))
    for r in dev:
        r["_root"] = os.path.dirname(os.path.abspath(dev_manifest))
    return train, dev, {"train_rows": len(train), "dev_rows_before_sample": n_dev_before,
                        "dev_rows": len(dev), "speakers": len(ids)}


def card_text(repo_id, report):
    s, tr, dv = report["synth4"], report["cv-zhtw/train"], report["cv-zhtw/dev"]
    hours = lambda x: f"{x['hours']:.2f}"  # noqa: E731
    return f"""---
license: odc-by
language:
- zh
pretty_name: whisper-turbo-zhtw r3.2 training data (public part)
task_categories:
- automatic-speech-recognition
size_categories:
- 10K<n<100K
viewer: false
---

# {repo_id}

The **public** part of the training data of the r3.2 Taiwan-Mandarin speech-recognition recipe of
[WhisperNib](https://github.com/iblislin/whisper-nib): synthetic speech plus Common Voice zh-TW.
It is what `notebooks/train_lora_colab.ipynb` downloads. A third source of the recipe, NTUML2021,
is **not** here: the notebook fetches it from its original location.

| Folder | What | Rows | Hours | Speakers | Licence |
|---|---|---|---|---|---|
| `synth4/` | speech synthesised by BreezyVoice from FineWeb2 `cmn_Hani` sentences | {s['rows']} | {hours(s)} | {s['speakers']} (synthetic) | ODC-By 1.0 (the sentences), see below |
| `cv-zhtw/train/` | Common Voice 17.0 zh-TW, train | {tr['rows']} | {hours(tr)} | {tr['speakers']} | CC0 1.0 |
| `cv-zhtw/dev/` | Common Voice 17.0 zh-TW, dev (the 300 clips used for loss logging only) | {dv['rows']} | {hours(dv)} | {dv['speakers']} | CC0 1.0 |

Format: `manifest.jsonl` (one `{{"audio", "text", "duration", "speaker"}}` per line) and
`wav-NNNNN.tar` shards of lossless FLAC, 16 kHz mono. Extract every shard in the folder of its
manifest (`tar -xf wav-00000.tar`); the manifest's `audio` paths are then correct. `SHA256SUMS`
lists every file.

## Licence and attribution

**The dataset as a whole is offered under the Open Data Commons Attribution License (ODC-By) v1.0**
(<https://opendatacommons.org/licenses/by/1-0/>), because of the sentences in `synth4/`. The
`cv-zhtw/` folders are additionally CC0 1.0 and may be taken on their own under CC0.

* **FineWeb2.** `synth4/` sentences are excerpts of web pages from FineWeb2
  (<https://huggingface.co/datasets/HuggingFaceFW/fineweb-2>, `cmn_Hani`), which is released under
  ODC-By 1.0 and "subject to CommonCrawl's Terms of Use". *Contains information from FineWeb2
  (<https://huggingface.co/datasets/HuggingFaceFW/fineweb-2>), which is made available under the
  ODC Attribution License (<https://opendatacommons.org/licenses/by/1-0/>).* The ODC-By licence
  covers the database, not the copyright of the individual pages the sentences come from
  (ODC-By 1.0, section 2.4); those remain with their authors. The pages were filtered per
  document for explicit content before any sentence was used, short sentences (8 to 60
  characters) were taken, and rows that look like they contain a personal data pattern
  (e-mail address, URL, phone number, national ID number) were left out.
* **BreezyVoice.** The audio was generated with MediaTek Research's BreezyVoice
  (<https://huggingface.co/MediaTek-Research/BreezyVoice>, Apache-2.0; partially derived from
  CosyVoice, Apache-2.0). Neither project's licence text restricts the generated audio. The
  voice prompts were clips from Common Voice zh-TW (CC0), one per speaker; the synthetic speakers
  are named `spk000`, `spk001`, ... and carry no identifier of the person.
* **Common Voice.** Mozilla Common Voice 17.0, zh-TW, released under CC0 1.0
  (<https://creativecommons.org/publicdomain/zero/1.0/>). The copy used is the
  `fsicoli/common_voice_17_0` mirror (its card states `cc0-1.0`); Mozilla no longer serves this
  release from Hugging Face. Speaker ids (`client_id` hashes) were replaced by `cv-0001` ... so the
  contributors cannot be looked up; please do not try to identify them.

## Takedown

If a sentence here is your text, or you recognise your voice or personal data, open an issue at
<https://github.com/iblislin/whisper-nib/issues> and the row will be removed.

## Intended use and limits

Training and evaluating speech recognition for Taiwan Mandarin with English code-switching.
`synth4/` is synthetic speech of web text: it carries the punctuation style of web prose and a
text-to-speech voice, not natural conversation. Common Voice is read speech. Neither covers noisy
environments or spontaneous speech well. The recipe is documented in the repository:
`docs/train-data-licences.md` and `docs/colab-training.md`.
"""


def build(args):
    out = os.path.abspath(args.out)
    if os.path.exists(out) and os.listdir(out):
        raise SystemExit(f"{out} exists and is not empty; choose a new --out (nothing is overwritten)")
    os.makedirs(out, exist_ok=True)
    synth_rows, synth_counts = select_synth(args.synth4_manifest, keep_flagged=args.keep_flagged)
    cv_train, cv_dev, cv_counts = select_cv(args.cv_train_manifest, args.cv_dev_manifest,
                                            args.dev_sample_n, args.seed)
    root_of = lambda r: r["_root"]  # noqa: E731
    report = {
        "synth4": _write_subset(out, "synth4", synth_rows, root_of, args.shard_bytes),
        "cv-zhtw/train": _write_subset(out, os.path.join("cv-zhtw", "train"), cv_train, root_of, args.shard_bytes),
        "cv-zhtw/dev": _write_subset(out, os.path.join("cv-zhtw", "dev"), cv_dev, root_of, args.shard_bytes),
    }
    report["synth4_selection"] = synth_counts
    report["cv_selection"] = cv_counts
    with open(os.path.join(out, "packaging-report.json"), "w", encoding="utf-8") as f:
        json.dump(report, f, ensure_ascii=False, indent=1, sort_keys=True)
    with open(os.path.join(out, "README.md"), "w", encoding="utf-8") as f:
        f.write(card_text(args.repo_id, report))
    write_sums(out)
    print(json.dumps({k: v for k, v in report.items() if k.endswith("selection")}, ensure_ascii=False))
    for k in ("synth4", "cv-zhtw/train", "cv-zhtw/dev"):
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
    manifest's duration, and, when `source_manifests` maps a subfolder name to a function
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
    for sub in ("synth4", os.path.join("cv-zhtw", "train"), os.path.join("cv-zhtw", "dev")):
        d = os.path.join(directory, sub)
        mpath = os.path.join(d, "manifest.jsonl")
        if not os.path.isfile(mpath):
            problems.append(f"{sub}/manifest.jsonl missing")
            continue
        rows = {r["audio"]: r for r in read_jsonl(mpath)}
        n_rows += len(rows)
        seen = set()
        for name in sorted(os.listdir(d)):   # one shard at a time: the synthetic set is ~1 GB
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
                        data, sr = sf.read(io.BytesIO(t.extractfile(ti).read()), dtype="int16")
                    except (sf.LibsndfileError, RuntimeError) as e:
                        problems.append(f"{sub}/{ti.name}: does not decode ({e})")
                        continue
                    if sr != 16000 or data.ndim != 1:
                        problems.append(f"{sub}/{ti.name}: {sr} Hz shape {data.shape}")
                    elif abs(len(data) / 16000.0 - r["duration"]) > 0.002:
                        problems.append(f"{sub}/{ti.name}: duration differs from the manifest")
                    if source_manifests and sub in source_manifests:
                        src = source_manifests[sub](r)
                        if src and os.path.isfile(src):
                            ref, _ = sf.read(src, dtype="int16")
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
    b.add_argument("--synth4-manifest", required=True)
    b.add_argument("--cv-train-manifest", required=True)
    b.add_argument("--cv-dev-manifest", required=True)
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
