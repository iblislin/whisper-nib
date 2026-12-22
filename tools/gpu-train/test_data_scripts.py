# Copyright 2026 Iblis Lin <iblis@apache.org>
# SPDX-License-Identifier: Apache-2.0
"""Tests of package_dataset.py, fetch_ntuml_subset.py and build_train_mix_real.py (#74), on tiny
synthetic fixtures.

Needs numpy, soundfile and pyarrow (huggingface_hub is NOT needed: the Hub source is not exercised,
a local one stands in). No network, no GPU, no real recording:

    python -m unittest -v test_data_scripts            (in tools/gpu-train)

The last tests run the real mix builder over the extracted
package, which proves the hosted layout and the fetched NTUML layout fit the recipe, and that the
real-speech mix is the real rows of the round-3.2/round-4 builder (build_train_mix_r4.py), row for
row.
"""
import io
import json
import os
import random
import subprocess
import sys
import tarfile
import tempfile
import unittest

import numpy as np
import soundfile as sf

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
import fetch_ntuml_subset as fn  # noqa: E402
import package_dataset as pk  # noqa: E402

try:
    import pyarrow as pa
    import pyarrow.parquet as pq
except ImportError:      # pragma: no cover - reported loudly by the missing-dependency test
    pa = pq = None

SR = 16000
FLAGGED_TEXT = "請寄信到 someone@example.com 詢問。"       # a personal-data pattern: left out of the package


def make_wav(path, seconds, seed):
    rng = np.random.default_rng(seed)
    data = (rng.standard_normal(int(SR * seconds)) * 3000).astype("int16")
    os.makedirs(os.path.dirname(path), exist_ok=True)
    sf.write(path, data, SR, subtype="PCM_16")
    return data


def slurp(path):
    with open(path, encoding="utf-8") as f:
        return f.read()


def jload(path):
    return json.loads(slurp(path))


def jlines(path):
    return [json.loads(l) for l in slurp(path).splitlines() if l.strip()]


def touch(path, text=""):
    os.makedirs(os.path.dirname(os.path.abspath(path)), exist_ok=True)
    with open(path, "w", encoding="utf-8") as f:
        f.write(text)


def write_manifest(path, rows):
    os.makedirs(os.path.dirname(os.path.abspath(path)), exist_ok=True)
    with open(path, "w", encoding="utf-8") as f:
        for r in rows:
            f.write(json.dumps(r, ensure_ascii=False) + "\n")


def make_source_tree(root, extras=False):
    """The Common Voice part of the GPU machine's data/ layout, in miniature: 6 train rows (the last
    carries a personal-data pattern, row 2 a doubled full-width mark) and 9 dev rows. With
    `extras`, also what cv_extra.py adds: 3 dev-extra rows and 4 "other" rows (one with a URL), by
    two further speakers."""
    cv_ids = ["a" * 128, "b" * 128, "c" * 128]
    if extras:
        for name, n, ids in (("dev-extra", 3, ["d" * 128]), ("other", 4, ["e" * 128, "f" * 128])):
            d = os.path.join(root, "cv-zhtw", name)
            rows = []
            for i in range(n):
                make_wav(os.path.join(d, "wav", f"cv_{name}_{i}.wav"), 1.2, 300 + i)
                text = f"額外的第{i}句話。" if not (name == "other" and i == 3) else "請看 https://example.com/x 這一頁。"
                rows.append({"audio": f"wav/cv_{name}_{i}.wav", "text": text, "duration": 1.2, "speaker": ids[i % len(ids)]})
            write_manifest(os.path.join(d, "manifest.jsonl"), rows)
        cv_ids += ["d" * 128, "e" * 128, "f" * 128]
    for split, n in (("train", 6), ("dev", 9)):
        d = os.path.join(root, "cv-zhtw", split)
        crows = []
        for i in range(n):
            make_wav(os.path.join(d, "wav", f"cv_{split}_{i}.wav"), 1.2, 200 + i)
            text = f"第{i}句話。"
            if i == 2:
                text = "第2句話！！"
            if split == "train" and i == 5:
                text = FLAGGED_TEXT
            crows.append({"audio": f"wav/cv_{split}_{i}.wav", "text": text, "duration": 1.2,
                          "speaker": cv_ids[i % 3]})
        write_manifest(os.path.join(d, "manifest.jsonl"), crows)
    return cv_ids


def make_old_synth(root):
    """Only for the equivalence test against the old builder, which still wants a synthetic pool:
    a few clips of an arbitrary tone-like noise (this fixture is not BreezyVoice and not data)."""
    synth = os.path.join(root, "synth4")
    rows = []
    for i, text in enumerate(("今天天氣很好。", "他畢業於舉 世聞名的學校。", "我們明天開會討論計畫。", "這個函式回傳一個字串。")):
        make_wav(os.path.join(synth, "wav", f"s{i}.wav"), 1.0 + 0.1 * i, 900 + i)
        rows.append({"audio": f"wav/s{i}.wav", "text": text, "duration": round(1.0 + 0.1 * i, 3), "speaker": f"spk{i:03d}"})
    write_manifest(os.path.join(synth, "manifest.jsonl"), rows)
    return os.path.join(synth, "manifest.jsonl")


def extract_all(package_dir, target_root):
    """What a user of the package does after downloading: untar every shard next to its manifest."""
    subs = [os.path.join("cv-zhtw", n) for n in ("train", "dev", "dev-extra", "other")
            if os.path.isdir(os.path.join(package_dir, "cv-zhtw", n))]
    for sub in subs:
        src = os.path.join(package_dir, sub)
        dst = os.path.join(target_root, sub)
        os.makedirs(dst, exist_ok=True)
        with open(os.path.join(src, "manifest.jsonl"), "rb") as f, \
                open(os.path.join(dst, "manifest.jsonl"), "wb") as g:
            g.write(f.read())
        for name in sorted(os.listdir(src)):
            if name.endswith(".tar"):
                with tarfile.open(os.path.join(src, name)) as t:
                    t.extractall(dst, filter="data")


class PackageDatasetTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = os.path.join(self.tmp.name, "data")
        self.cv_ids = make_source_tree(self.root)
        self.out = os.path.join(self.tmp.name, "package")

    def tearDown(self):
        self.tmp.cleanup()

    def build(self, *extra, extras=False):
        argv = ["build",
                "--cv-train-manifest", os.path.join(self.root, "cv-zhtw", "train", "manifest.jsonl"),
                "--cv-dev-manifest", os.path.join(self.root, "cv-zhtw", "dev", "manifest.jsonl"),
                "--dev-sample-n", "4", "--out", self.out, *extra]
        if extras:
            argv += ["--cv-dev-extra-manifest", os.path.join(self.root, "cv-zhtw", "dev-extra", "manifest.jsonl"),
                     "--cv-other-manifest", os.path.join(self.root, "cv-zhtw", "other", "manifest.jsonl")]
        buf = io.StringIO()
        old, sys.stdout = sys.stdout, buf
        try:
            rc = pk.main(argv)
        finally:
            sys.stdout = old
        self.assertEqual(rc, 0)
        return buf.getvalue()

    def read_manifest(self, sub):
        return jlines(os.path.join(self.out, sub, "manifest.jsonl"))

    def test_only_common_voice_goes_in_and_a_personal_data_row_is_left_out(self):
        self.build()
        self.assertEqual(sorted(os.listdir(self.out)),
                         ["README.md", "SHA256SUMS", "cv-zhtw", "packaging-report.json"])     # no synth4/ folder
        train = self.read_manifest(os.path.join("cv-zhtw", "train"))
        self.assertEqual(len(train), 5)
        self.assertFalse(any("@" in r["text"] for r in train))
        report = jload(os.path.join(self.out, "packaging-report.json"))
        sel = report["cv_selection"]
        self.assertEqual((sel["train_rows_in_manifest"], sel["train_rows"], sel["dev_rows_in_manifest"],
                          sel["dev_rows_sampled"], sel["dev_rows"], sel["flagged_rows_left_out"]), (6, 5, 9, 4, 4, 1))
        self.assertEqual(sel["flagged_by_pattern"], {"train": {"email": 1}, "dev": {}})
        self.assertNotIn("synth4", " ".join(report))

    def test_keep_flagged_keeps_it(self):
        self.build("--keep-flagged")
        self.assertEqual(len(self.read_manifest(os.path.join("cv-zhtw", "train"))), 6)

    def test_there_is_no_way_to_package_synthetic_speech(self):
        with self.assertRaises(SystemExit):
            pk.main(["build", "--synth4-manifest", "x", "--cv-train-manifest", "x", "--cv-dev-manifest", "x",
                     "--out", self.out])

    def test_flac_is_lossless_and_the_package_verifies(self):
        self.build()
        src = {sub: (lambda r, sub=sub: os.path.join(self.root, sub, "wav",
                                                      os.path.basename(r["audio"]).replace(".flac", ".wav")))
               for sub in (os.path.join("cv-zhtw", "train"), os.path.join("cv-zhtw", "dev"))}
        self.assertEqual(pk.verify(self.out, source_manifests=src), [])
        # a control that the sample comparison can fail: point one source at different audio
        bad = dict(src)
        bad[os.path.join("cv-zhtw", "dev")] = lambda r: os.path.join(self.root, "cv-zhtw", "train", "wav", "cv_train_0.wav")
        self.assertTrue(any("samples differ" in p for p in pk.verify(self.out, source_manifests=bad)))

    def test_common_voice_speaker_ids_are_anonymised_everywhere(self):
        self.build()
        for sub in (os.path.join("cv-zhtw", "train"), os.path.join("cv-zhtw", "dev")):
            for r in self.read_manifest(sub):
                self.assertRegex(r["speaker"], r"^cv-\d{4}$")
        for root, _d, files in os.walk(self.out):
            for name in files:
                if name.endswith(".tar"):
                    continue
                text = slurp(os.path.join(root, name))
                for cid in self.cv_ids:
                    self.assertNotIn(cid, text, f"{name} leaks a client_id")
        self.assertEqual(jload(os.path.join(self.out, "packaging-report.json"))["cv_selection"]["speakers"], 3)

    def test_dev_sample_is_the_one_the_mix_builder_would_draw(self):
        self.build()
        dev_src = jlines(os.path.join(self.root, "cv-zhtw", "dev", "manifest.jsonl"))
        expect = [r["audio"].replace(".wav", ".flac") for r in random.Random(0).sample(dev_src, 4)]
        self.assertEqual([r["audio"] for r in self.read_manifest(os.path.join("cv-zhtw", "dev"))], expect)

    def test_refuses_a_non_empty_output_directory(self):
        os.makedirs(self.out)
        touch(os.path.join(self.out, "keep.txt"), "x")
        with self.assertRaises(SystemExit):
            self.build()
        self.assertTrue(os.path.isfile(os.path.join(self.out, "keep.txt")))

    def test_small_shards_roll_over_and_extract_into_the_original_layout(self):
        self.build("--shard-bytes", "30000")
        sub = os.path.join("cv-zhtw", "train")
        shards = [n for n in os.listdir(os.path.join(self.out, sub)) if n.endswith(".tar")]
        self.assertGreater(len(shards), 1)
        target = os.path.join(self.tmp.name, "extracted")
        extract_all(self.out, target)
        for r in self.read_manifest(sub):
            self.assertTrue(os.path.isfile(os.path.join(target, sub, r["audio"])), r["audio"])
        self.assertEqual(pk.verify(self.out), [])

    def test_shards_are_reproducible(self):
        self.build()
        first = slurp(os.path.join(self.out, "SHA256SUMS"))
        out2 = os.path.join(self.tmp.name, "package2")
        self.out = out2
        self.build()
        self.assertEqual(slurp(os.path.join(out2, "SHA256SUMS")), first)

    def test_verify_catches_corruption_and_stray_files(self):
        self.build()
        self.assertEqual(pk.verify(self.out), [])
        shard = os.path.join(self.out, "cv-zhtw", "train", "wav-00000.tar")
        with open(shard, "r+b") as f:
            f.seek(700)
            b = f.read(1)
            f.seek(700)
            f.write(bytes([b[0] ^ 0xFF]))
        self.assertTrue(any("checksum differs" in p for p in pk.verify(self.out)))
        touch(os.path.join(self.out, "stray.txt"), "x")
        self.assertTrue(any("not in SHA256SUMS: stray.txt" in p for p in pk.verify(self.out)))

    def test_card_is_cc0_real_speech_with_a_takedown_channel(self):
        self.build()
        card = slurp(os.path.join(self.out, "README.md"))
        self.assertIn("license: cc0-1.0", card)
        self.assertIn("There is no synthetic speech in this dataset", " ".join(card.split()))   # the card wraps lines
        self.assertIn("Takedown", card)
        self.assertIn("https://github.com/iblislin/whisper-nib/issues", card)
        self.assertIn("client_id", card)
        for gone in ("odc-by", "ODC-By", "FineWeb", "BreezyVoice", "synth4"):
            self.assertNotIn(gone, card, gone)

    def test_pii_patterns_positive_and_negative_controls(self):
        self.assertEqual(pk.pii_flags("寫信到 a.b@c.org"), ["email"])
        self.assertEqual(pk.pii_flags("見 https://example.com/x"), ["url"])
        self.assertEqual(pk.pii_flags("電話 02-2345-6789"), ["phone"])
        self.assertEqual(pk.pii_flags("身分證 A123456789"), ["national_id"])
        for clean in ("今天天氣很好。", "在 2026 年 12 月 12 日開會", "價格是 1234567 元", "BERT-large 340M"):
            self.assertEqual(pk.pii_flags(clean), [], clean)


class PackageExtrasTests(unittest.TestCase):
    """The extra subsets of cv_extra.py: cv-zhtw/dev-extra and cv-zhtw/other."""

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = os.path.join(self.tmp.name, "data")
        make_source_tree(self.root, extras=True)
        self.out = os.path.join(self.tmp.name, "package")
        cv = os.path.join(self.root, "cv-zhtw")
        buf, old = io.StringIO(), sys.stdout
        sys.stdout = buf
        try:
            rc = pk.main(["build", "--cv-train-manifest", os.path.join(cv, "train", "manifest.jsonl"),
                          "--cv-dev-manifest", os.path.join(cv, "dev", "manifest.jsonl"),
                          "--cv-dev-extra-manifest", os.path.join(cv, "dev-extra", "manifest.jsonl"),
                          "--cv-other-manifest", os.path.join(cv, "other", "manifest.jsonl"),
                          "--dev-sample-n", "4", "--out", self.out])
        finally:
            sys.stdout = old
        self.assertEqual(rc, 0)

    def tearDown(self):
        self.tmp.cleanup()

    def test_the_extra_folders_are_there_verified_and_listed(self):
        for name, rows in (("dev-extra", 3), ("other", 3)):                   # other: 4 minus the URL row
            self.assertEqual(len(jlines(os.path.join(self.out, "cv-zhtw", name, "manifest.jsonl"))), rows, name)
        self.assertEqual(pk.verify(self.out), [])
        report = jload(os.path.join(self.out, "packaging-report.json"))
        self.assertEqual(report["cv_selection"]["flagged_by_pattern"]["other"], {"url": 1})
        self.assertEqual(report["cv_selection"]["flagged_rows_left_out"], 2)     # one train row and one other row
        # a stray folder in the package is caught by the checksums
        touch(os.path.join(self.out, "cv-zhtw", "other", "extra.txt"), "x")
        self.assertTrue(any("not in SHA256SUMS" in p for p in pk.verify(self.out)))

    def test_one_anonymous_numbering_over_every_subset(self):
        ids = {}
        for sub in ("train", "dev", "dev-extra", "other"):
            for r in jlines(os.path.join(self.out, "cv-zhtw", sub, "manifest.jsonl")):
                self.assertRegex(r["speaker"], r"^cv-\d{4}$")
                ids.setdefault(r["speaker"], set()).add(sub)
        self.assertEqual(jload(os.path.join(self.out, "packaging-report.json"))["cv_selection"]["speakers"], 6)
        for root, _d, files in os.walk(self.out):
            for name in files:
                if not name.endswith(".tar"):
                    for cid in ("d" * 128, "e" * 128, "f" * 128):
                        self.assertNotIn(cid, slurp(os.path.join(root, name)))

    def test_the_card_lists_the_extras_and_explains_how_other_was_chosen(self):
        card = slurp(os.path.join(self.out, "README.md"))
        self.assertIn("cv-zhtw/dev-extra/", card)
        self.assertIn("cv-zhtw/other/", card)
        self.assertIn("How `other` was selected", card)
        self.assertIn("test split", card)
        self.assertIn("license: cc0-1.0", card)

    def test_without_the_extras_the_package_is_the_old_one(self):
        out = os.path.join(self.tmp.name, "plain")
        cv = os.path.join(self.root, "cv-zhtw")
        old, sys.stdout = sys.stdout, io.StringIO()
        try:
            pk.main(["build", "--cv-train-manifest", os.path.join(cv, "train", "manifest.jsonl"),
                     "--cv-dev-manifest", os.path.join(cv, "dev", "manifest.jsonl"), "--dev-sample-n", "4", "--out", out])
        finally:
            sys.stdout = old
        self.assertEqual(sorted(os.listdir(os.path.join(out, "cv-zhtw"))), ["dev", "train"])
        self.assertNotIn("How `other` was selected", slurp(os.path.join(out, "README.md")))


def make_ntuml_parquet(directory, n_per_shard, seed=0):
    """Shards that look like ky552/ML2021_ASR_ST: audio {bytes, path}, transcription, translation, file."""
    os.makedirs(directory, exist_ok=True)
    idx = 0
    for s, n in enumerate(n_per_shard):
        audios, texts, trans, files = [], [], [], []
        for _ in range(n):
            buf = io.BytesIO()
            rng = np.random.default_rng(1000 + idx)
            sf.write(buf, (rng.standard_normal(SR // 2 + idx * 100) * 2000).astype("int16"), SR,
                     format="WAV", subtype="PCM_16")
            audios.append({"bytes": buf.getvalue(), "path": f"x{idx}.wav"})
            texts.append(f"這 是 第 {idx} 句 test")
            trans.append("t")
            files.append(f"clips/week1_1-clips/{idx:03d}-week1_1.wav")
            idx += 1
        table = pa.table({"audio": pa.array(audios, type=pa.struct([("bytes", pa.binary()), ("path", pa.string())])),
                          "transcription": texts, "translation": trans, "file": files})
        pq.write_table(table, os.path.join(directory, f"train-{s:05d}-of-{len(n_per_shard):05d}-abc.parquet"))
    return idx


class CountingSource(fn.LocalSource):
    """A local source that records how many shards were fetched and held at the same time."""

    def __init__(self, directory):
        super().__init__(directory)
        self.held, self.max_held, self.fetched = 0, 0, []

    def fetch(self, shard):
        self.held += 1
        self.max_held = max(self.max_held, self.held)
        self.fetched.append(shard)
        return super().fetch(shard)

    def release(self, path):
        self.held -= 1


@unittest.skipIf(pa is None, "pyarrow is required for the NTUML fetch tests")
class FetchNtumlTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.shards = os.path.join(self.tmp.name, "shards")
        self.n = make_ntuml_parquet(self.shards, [7, 5, 6])      # 18 rows over 3 shards
        self.out = os.path.join(self.tmp.name, "ntuml2021", "train")

    def tearDown(self):
        self.tmp.cleanup()

    def run_fetch(self, sample_n, seed=0):
        src = CountingSource(self.shards)
        n, hours = fn.fetch(src, self.out, sample_n, seed, log=lambda *_: None)
        return src, n

    def test_selection_is_exactly_what_the_mix_builder_samples(self):
        src, n = self.run_fetch(8)
        rows = jlines(os.path.join(self.out, "manifest.jsonl"))
        self.assertEqual(n, 8)
        self.assertEqual(len(rows), 8)
        # the builder: random.Random(seed).sample(<rows in dataset order>, k)
        expect = sorted(random.Random(0).sample(list(range(self.n)), 8))
        got = [int(os.path.basename(r["audio"]).split("_")[0]) for r in rows]
        self.assertEqual(got, expect)
        for r in rows:
            self.assertTrue(os.path.isfile(os.path.join(self.out, r["audio"])), r["audio"])

    def test_file_names_follow_the_gpu_machine_convention(self):
        self.assertEqual(fn.wav_name(12623, "clips/week5_3-clips/547-week5_3.wav"),
                         "12623_clips_week5_3-clips_547-week5_3.wav.wav")

    def test_labels_are_kept_verbatim_and_durations_are_measured(self):
        self.run_fetch(18)
        rows = jlines(os.path.join(self.out, "manifest.jsonl"))
        self.assertEqual(rows[3]["text"], "這 是 第 3 句 test")          # still character-spaced
        for r in rows:
            info = sf.info(os.path.join(self.out, r["audio"]))
            self.assertEqual((info.samplerate, info.channels, info.subtype), (SR, 1, "PCM_16"))
            self.assertAlmostEqual(info.duration, r["duration"], places=3)

    def test_one_shard_at_a_time_and_skips_shards_with_no_selected_row(self):
        src, _ = self.run_fetch(3, seed=1)
        self.assertEqual(src.max_held, 1)
        self.assertEqual(src.held, 0)
        wanted = fn.select_indices(self.n, 3, 1)
        sizes = [7, 5, 6]
        needed = {s for s, (lo, size) in enumerate(zip([0, 7, 12], sizes)) if any(lo <= i < lo + size for i in wanted)}
        self.assertEqual(len(src.fetched), len(needed))

    def test_manifest_is_in_dataset_order(self):
        self.run_fetch(10)
        rows = jlines(os.path.join(self.out, "manifest.jsonl"))
        idxs = [int(r["audio"].split("/")[-1].split("_")[0]) for r in rows]
        self.assertEqual(idxs, sorted(idxs))

    def test_a_sample_larger_than_the_data_takes_everything(self):
        _src, n = self.run_fetch(100)
        self.assertEqual(n, self.n)


def run(cmd):
    done = subprocess.run(cmd, capture_output=True, text=True)
    return done.returncode, done.stderr[-2000:]


@unittest.skipIf(pa is None, "pyarrow is required")
class RealMixTests(unittest.TestCase):
    """build_train_mix_real.py: the real rows of the old builder, and the builder over the package."""

    def test_the_real_mix_is_the_real_rows_of_the_round_3_2_and_round_4_builder_row_for_row(self):
        with tempfile.TemporaryDirectory() as tmp:
            data = os.path.join(tmp, "data")
            make_source_tree(data)
            synth_manifest = make_old_synth(data)
            shards = os.path.join(tmp, "shards")
            make_ntuml_parquet(shards, [6, 6, 6])
            ntuml = os.path.join(data, "ntuml2021", "train")
            fn.fetch(fn.LocalSource(shards), ntuml, 12, 0, log=lambda *_: None)       # 12 clips on disk
            mine = os.path.join(tmp, "user")                                             # the round-4 slot
            for i in range(2):
                make_wav(os.path.join(mine, "wav", f"u{i}.wav"), 1.5, 500 + i)
            write_manifest(os.path.join(mine, "user_set.jsonl"),
                           [{"audio": f"u{i}.wav", "text": f"我的第{i}句 test！！", "duration": 1.5} for i in range(2)])
            common = ["--clean-cjk-labels", "--normalise-labels",
                      "--ntuml-train-manifest", os.path.join(ntuml, "manifest.jsonl"), "--ntuml-audio-root", ntuml,
                      "--ntuml-sample-n", "5", "--dev-sample-n", "4", "--seed", "0",
                      "--user-manifest", os.path.join(mine, "user_set.jsonl"), "--user-audio-root", os.path.join(mine, "wav"),
                      "--user-copies", "3"]
            cv_train = os.path.join(data, "cv-zhtw", "train", "manifest.jsonl")
            cv_dev = os.path.join(data, "cv-zhtw", "dev", "manifest.jsonl")
            old = [sys.executable, os.path.join(HERE, "build_train_mix_r4.py"),
                   "--synth-manifests-drop-source", synth_manifest, "--dedupe-synth-by-text", "--no-oversample",
                   "--extra-real-manifests-raw", cv_train, "--dev-manifest-external", cv_dev, "--dev-holdout", "0",
                   "--out-mix", os.path.join(tmp, "old-mix.jsonl"), "--out-dev", os.path.join(tmp, "old-dev.jsonl")] + common
            new = [sys.executable, os.path.join(HERE, "build_train_mix_real.py"),
                   "--cv-train-manifest", cv_train, "--dev-manifest", cv_dev,
                   "--out-mix", os.path.join(tmp, "new-mix.jsonl"), "--out-dev", os.path.join(tmp, "new-dev.jsonl")] + common
            self.assertEqual(run(old), (0, ""))
            self.assertEqual(run(new), (0, ""))
            old_mix, new_mix = jlines(os.path.join(tmp, "old-mix.jsonl")), jlines(os.path.join(tmp, "new-mix.jsonl"))
            old_real = [r for r in old_mix if "/synth4/" not in r["audio"]]
            self.assertEqual(len(old_real), 5 + 6 + 2 * 3)                     # NTUML sample + CV train + user x3
            self.assertEqual(len(old_mix) - len(old_real), 4)                  # the control: the old mix had synthetic rows
            self.assertEqual(new_mix, old_real)                                # same rows, same order, same labels
            self.assertEqual(jlines(os.path.join(tmp, "new-dev.jsonl")), jlines(os.path.join(tmp, "old-dev.jsonl")))
            self.assertFalse(any("！！" in r["text"] for r in new_mix))        # normalised, as before
            self.assertTrue(any(r["text"].startswith("我的第0句 test") for r in new_mix))

    def test_the_builder_makes_a_mix_from_the_extracted_package(self):
        with tempfile.TemporaryDirectory() as tmp:
            src_root = os.path.join(tmp, "src")
            make_source_tree(src_root, extras=True)
            package = os.path.join(tmp, "package")
            rc = pk.main(["build",
                          "--cv-train-manifest", os.path.join(src_root, "cv-zhtw", "train", "manifest.jsonl"),
                          "--cv-dev-manifest", os.path.join(src_root, "cv-zhtw", "dev", "manifest.jsonl"),
                          "--cv-dev-extra-manifest", os.path.join(src_root, "cv-zhtw", "dev-extra", "manifest.jsonl"),
                          "--cv-other-manifest", os.path.join(src_root, "cv-zhtw", "other", "manifest.jsonl"),
                          "--out", package])
            self.assertEqual(rc, 0)
            data, out = os.path.join(tmp, "data"), os.path.join(tmp, "mix")
            os.makedirs(out)
            extract_all(package, data)
            shards = os.path.join(tmp, "shards")
            make_ntuml_parquet(shards, [4, 4])
            fn.fetch(fn.LocalSource(shards), os.path.join(data, "ntuml2021", "train"), 5, 0,
                     log=lambda *_: None)
            cmd = [sys.executable, os.path.join(HERE, "build_train_mix_real.py"), "--clean-cjk-labels", "--normalise-labels",
                   "--ntuml-train-manifest", os.path.join(data, "ntuml2021", "train", "manifest.jsonl"),
                   "--ntuml-audio-root", os.path.join(data, "ntuml2021", "train"), "--ntuml-sample-n", "3000",
                   "--cv-train-manifest", *[os.path.join(data, "cv-zhtw", n, "manifest.jsonl") for n in ("train", "dev-extra", "other")],
                   "--dev-manifest", os.path.join(data, "cv-zhtw", "dev", "manifest.jsonl"), "--dev-sample-n", "300", "--seed", "0",
                   "--out-mix", os.path.join(out, "train_mix.jsonl"), "--out-dev", os.path.join(out, "dev.jsonl"),
                   "--out-summary", os.path.join(out, "mix_summary.json")]
            self.assertEqual(run(cmd), (0, ""))
            summary = jload(os.path.join(out, "mix_summary.json"))
            self.assertEqual(summary["n_cv_train"], 5 + 3 + 3)          # train 6-1, dev-extra 3, other 4-1 (personal-data rows out)
            self.assertEqual({k: v["n"] for k, v in summary["cv_per_manifest"].items()},
                             {"train": 5, "dev-extra": 3, "other": 3})
            self.assertEqual(summary["n_ntuml_after_sample"], 5)
            self.assertEqual(summary["n_user_in_mix"], 0)
            self.assertEqual(summary["n_total_training_samples"], 16)
            self.assertEqual(summary["n_dev_rows_written"], 9)          # --dev-sample-n 300 > 9 dev rows
            for row in jlines(os.path.join(out, "train_mix.jsonl")):
                self.assertTrue(os.path.isfile(row["audio"]))
            # the mix is deterministic: building it again gives the same bytes
            first = slurp(os.path.join(out, "train_mix.jsonl"))
            self.assertEqual(run(cmd), (0, ""))
            self.assertEqual(slurp(os.path.join(out, "train_mix.jsonl")), first)
            # a user who skips NTUML hands the builder an empty manifest: it still works
            touch(os.path.join(data, "ntuml2021", "train", "manifest.jsonl"))
            self.assertEqual(run(cmd), (0, ""))
            self.assertEqual(jload(os.path.join(out, "mix_summary.json"))["n_ntuml_after_sample"], 0)
            # and an empty Common Voice manifest is refused, not silently trained on NTUML alone
            for name in ("train", "dev-extra", "other"):
                touch(os.path.join(data, "cv-zhtw", name, "manifest.jsonl"))
            code, err = run(cmd)
            self.assertNotEqual(code, 0)
            self.assertIn("Common Voice train manifest is empty", err)

    def test_the_cap_is_a_dry_run_option(self):
        with tempfile.TemporaryDirectory() as tmp:
            data = os.path.join(tmp, "data")
            make_source_tree(data)
            shards = os.path.join(tmp, "shards")
            make_ntuml_parquet(shards, [8])
            ntuml = os.path.join(data, "ntuml2021", "train")
            fn.fetch(fn.LocalSource(shards), ntuml, 8, 0, log=lambda *_: None)
            out = os.path.join(tmp, "m.jsonl")
            cmd = [sys.executable, os.path.join(HERE, "build_train_mix_real.py"),
                   "--ntuml-train-manifest", os.path.join(ntuml, "manifest.jsonl"), "--ntuml-audio-root", ntuml,
                   "--cv-train-manifest", os.path.join(data, "cv-zhtw", "train", "manifest.jsonl"),
                   "--dev-manifest", os.path.join(data, "cv-zhtw", "dev", "manifest.jsonl"),
                   "--out-mix", out, "--out-dev", os.path.join(tmp, "d.jsonl"), "--cap-total", "7"]
            self.assertEqual(run(cmd), (0, ""))
            self.assertEqual(len(jlines(out)), 7)


class DependencyTest(unittest.TestCase):
    def test_pyarrow_is_installed(self):
        # a missing dependency must FAIL, not silently skip the fetch tests above
        self.assertIsNotNone(pa, "install pyarrow to run these tests")


if __name__ == "__main__":
    unittest.main()
