#!/usr/bin/env python3
# Copyright 2026 Iblis Lin <iblis@apache.org>
# SPDX-License-Identifier: Apache-2.0
"""Fetch the NTUML2021 slice of the r3.2 recipe from its ORIGINAL location (#74 step 2).

NTUML2021 (ky552/ML2021_ASR_ST, recordings of the 2021 Machine Learning course at National Taiwan
University) is the one source of the recipe that the project does not redistribute (see
docs/train-data-licences.md), so whoever trains on the public mix downloads it from Hugging Face with
this script.

Round 3.2 used 3,000 of the 17,779 training clips: build_train_mix_r31.py shuffles and samples
the rows of the manifest with random.Random(--seed).sample (seed 0), and its manifest lists the
dataset's rows in dataset order. This script reproduces exactly that choice:

    indices = random.Random(0).sample(range(n_rows), 3000)

(checked on 2026-12-12 against the 3,000 NTUML clips of the real r3.2 mix: the same indices, the
same file names). It downloads the 13 train parquet shards ONE AT A TIME (about 320 MB each,
about 4.2 GB in total), keeps only the selected rows and deletes each shard before fetching the
next, so the disk never holds more than one shard plus the 3,000 clips (about 210 MB).

Output, in the layout build_train_mix_r4.py reads (`--ntuml-train-manifest` / `--ntuml-audio-root`):
  <out>/manifest.jsonl   {"audio": "wavs/<idx>_<file>.wav", "text": <transcription>, "duration": <s>}
  <out>/wavs/*.wav       16 kHz mono 16-bit

Labels are kept exactly as published (they are character-spaced, "好 各 位"); the mix builder's
--clean-cjk-labels removes that. Nothing is printed except counts.

Needs: pyarrow, huggingface_hub, soundfile (Colab and Kaggle have them).
"""
import argparse
import io
import json
import os
import random
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from pcm16 import is_silent, read_pcm16  # noqa: E402

REPO = "ky552/ML2021_ASR_ST"


class HubSource:
    """The real source: the dataset's train shards on the Hugging Face Hub."""

    def __init__(self, repo=REPO, cache_dir=None):
        from huggingface_hub import HfApi, HfFileSystem
        self.repo, self.cache_dir = repo, cache_dir
        self._api, self._fs = HfApi(), HfFileSystem()

    def list_shards(self):
        files = self._api.list_repo_files(self.repo, repo_type="dataset")
        return sorted(f for f in files if f.startswith("data/train-") and f.endswith(".parquet"))

    def num_rows(self, shard):
        import pyarrow.parquet as pq
        with self._fs.open(f"datasets/{self.repo}/{shard}", "rb") as f:   # footer only, a few KB
            return pq.ParquetFile(f).metadata.num_rows

    def fetch(self, shard):
        from huggingface_hub import hf_hub_download
        return hf_hub_download(self.repo, shard, repo_type="dataset", local_dir=self.cache_dir)

    def release(self, path):
        try:
            os.remove(path)
        except OSError:
            pass


class LocalSource:
    """Parquet files in a directory (the tests, or a copy you downloaded yourself)."""

    def __init__(self, directory):
        self.dir = directory

    def list_shards(self):
        return sorted(f for f in os.listdir(self.dir) if f.startswith("train-") and f.endswith(".parquet"))

    def num_rows(self, shard):
        import pyarrow.parquet as pq
        return pq.ParquetFile(os.path.join(self.dir, shard)).metadata.num_rows

    def fetch(self, shard):
        return os.path.join(self.dir, shard)

    def release(self, path):
        pass


def select_indices(n_rows, sample_n, seed):
    """The rows round 3.2 used (sorted: dataset order). Equal to the builder's
    random.Random(seed).sample(<rows in dataset order>, sample_n) as a set."""
    if sample_n >= n_rows:
        return list(range(n_rows))
    return sorted(random.Random(seed).sample(range(n_rows), sample_n))


def wav_name(idx, file_field):
    """The name the GPU machine's copy used: 12623 + clips/week5_3-clips/547-week5_3.wav
    -> 12623_clips_week5_3-clips_547-week5_3.wav.wav"""
    return f"{idx:05d}_{file_field.replace('/', '_')}.wav"


def _write_wav(payload, out_path, text, row):
    """The clip as 16 kHz mono 16-bit; -> seconds. `row` names it in the message."""
    import soundfile as sf
    data, sr = read_pcm16(io.BytesIO(payload), mix=True)   # the published files are float (#284)
    if sr != 16000:
        raise SystemExit(f"expected 16 kHz audio, got {sr} Hz: the dataset changed, stop and look")
    if is_silent(data) and (text or "").strip():
        raise SystemExit(f"{row}: the clip has no sound (every sample is 0) but has a text; stop and look")
    sf.write(out_path, data, sr, subtype="PCM_16")
    return len(data) / float(sr)


def fetch(source, out_dir, sample_n=3000, seed=0, log=print):
    import pyarrow.parquet as pq
    shards = source.list_shards()
    if not shards:
        raise SystemExit("no train shards found in the dataset")
    sizes = [source.num_rows(s) for s in shards]
    n_rows = sum(sizes)
    wanted = set(select_indices(n_rows, sample_n, seed))
    log(f"{len(shards)} train shards, {n_rows} rows; keeping {len(wanted)}")
    wav_dir = os.path.join(out_dir, "wavs")
    os.makedirs(wav_dir, exist_ok=True)
    rows = []
    offset = 0
    for shard, size in zip(shards, sizes):
        mine = [i for i in range(offset, offset + size) if i in wanted]
        if mine:
            path = source.fetch(shard)
            try:
                pf = pq.ParquetFile(path)
                idx = offset
                for batch in pf.iter_batches(batch_size=32, columns=["audio", "transcription", "file"]):
                    cols = batch.to_pydict()
                    for audio, text, file_field in zip(cols["audio"], cols["transcription"], cols["file"]):
                        if idx in wanted:
                            name = wav_name(idx, file_field)
                            dur = _write_wav(audio["bytes"], os.path.join(wav_dir, name), text,
                                             f"row {idx} ({file_field}) of {shard}")
                            rows.append((idx, {"audio": f"wavs/{name}", "text": text,
                                               "duration": round(dur, 3)}))
                        idx += 1
                if idx - offset != size:
                    raise SystemExit(f"{shard}: read {idx - offset} rows, its footer says {size}")
            finally:
                source.release(path)
        log(f"  {shard}: kept {len(mine)} of {size}")
        offset += size
    if len(rows) != len(wanted):
        raise SystemExit(f"kept {len(rows)} rows but wanted {len(wanted)}")
    rows.sort(key=lambda t: t[0])
    with open(os.path.join(out_dir, "manifest.jsonl"), "w", encoding="utf-8") as f:
        for _i, r in rows:
            f.write(json.dumps(r, ensure_ascii=False) + "\n")
    hours = sum(r["duration"] for _i, r in rows) / 3600.0
    log(f"wrote {len(rows)} clips, {hours:.2f} h, to {out_dir}")
    return len(rows), hours


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--out", required=True, help="e.g. <data>/ntuml2021/train")
    ap.add_argument("--sample-n", type=int, default=3000)
    ap.add_argument("--seed", type=int, default=0)
    ap.add_argument("--repo", default=REPO)
    ap.add_argument("--shard-cache", default=None, help="where one shard at a time is downloaded")
    ap.add_argument("--local-shards", default=None, help="read parquet shards from this directory instead")
    args = ap.parse_args(argv)
    src = LocalSource(args.local_shards) if args.local_shards else HubSource(args.repo, args.shard_cache)
    fetch(src, args.out, args.sample_n, args.seed)
    return 0


if __name__ == "__main__":
    sys.exit(main())
