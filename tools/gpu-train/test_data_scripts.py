# Copyright 2026 Iblis Lin <iblis@apache.org>
# SPDX-License-Identifier: Apache-2.0
"""Tests of package_dataset.py and fetch_ntuml_subset.py (#74), on tiny synthetic data.

Needs numpy, soundfile and pyarrow (and huggingface_hub is NOT needed: the Hub source is not
exercised, a local one stands in). No network, no GPU, no real recording:

    python -m unittest -v test_data_scripts            (in tools/gpu-train)

The last test runs the real build_train_mix_r4.py with the notebook's own command line over the
extracted packages, which is what proves the hosted layout and the fetched NTUML layout fit the
recipe.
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
import colab_helpers as ch  # noqa: E402
import fetch_ntuml_subset as fn  # noqa: E402
import package_dataset as pk  # noqa: E402

try:
    import pyarrow as pa
    import pyarrow.parquet as pq
except ImportError:      # pragma: no cover - reported loudly by the missing-dependency test
    pa = pq = None

SR = 16000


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
    with open(path, "w", encoding="utf-8") as f:
        for r in rows:
            f.write(json.dumps(r, ensure_ascii=False) + "\n")


SYNTH_TEXTS = {
    "a": "今天天氣很好。",
    "b": "他畢業於舉 世聞名的學校。",       # spaced CJK, cleaned by the mix builder too
    "c": "請寄信到 someone@example.com 詢問。",   # personal-data pattern: left out
    "d": "今天天氣很好。",                 # duplicate text of "a"
    "e": "我們明天開會討論計畫。",
    "f": "這個函式回傳一個字串。",
    "g": "請打電話 0912-345-678 預約。",     # personal-data pattern: left out
    "h": "天氣預報說明天會下雨。",
}


def make_source_tree(root):
    """The GPU machine's data/ layout in miniature."""
    synth = os.path.join(root, "synth4")
    rows = []
    for i, (key, text) in enumerate(SYNTH_TEXTS.items()):
        make_wav(os.path.join(synth, "wav", f"{key}.wav"), 1.0 + 0.1 * i, i)
        rows.append({"audio": f"wav/{key}.wav", "text": text, "duration": round(1.0 + 0.1 * i, 3),
                     "speaker": f"spk{i:03d}", "sent_idx": i})
    for j in range(2):   # old single-speaker seed rows: carry "source" and must be dropped
        make_wav(os.path.join(root, "synth", "wav", f"s{j}.wav"), 1.0, 90 + j)
        rows.append({"audio": f"../synth/wav/s{j}.wav", "text": f"舊的句子{j}。", "duration": 1.0,
                     "speaker": "spk900", "source": "synth3"})
    write_manifest(os.path.join(synth, "manifest.jsonl"), rows)
    cv_ids = ["a" * 128, "b" * 128, "c" * 128]
    for split, n in (("train", 6), ("dev", 9)):
        d = os.path.join(root, "cv-zhtw", split)
        crows = []
        for i in range(n):
            make_wav(os.path.join(d, "wav", f"cv_{split}_{i}.wav"), 1.2, 200 + i)
            crows.append({"audio": f"wav/cv_{split}_{i}.wav", "text": f"第{i}句話。", "duration": 1.2,
                          "speaker": cv_ids[i % 3]})
        write_manifest(os.path.join(d, "manifest.jsonl"), crows)
    return cv_ids


def extract_all(package_dir, target_root):
    """What the notebook does after downloading: untar every shard next to its manifest."""
    for sub in ("synth4", os.path.join("cv-zhtw", "train"), os.path.join("cv-zhtw", "dev")):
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

    def build(self, *extra):
        argv = ["build",
                "--synth4-manifest", os.path.join(self.root, "synth4", "manifest.jsonl"),
                "--cv-train-manifest", os.path.join(self.root, "cv-zhtw", "train", "manifest.jsonl"),
                "--cv-dev-manifest", os.path.join(self.root, "cv-zhtw", "dev", "manifest.jsonl"),
                "--dev-sample-n", "4", "--out", self.out, *extra]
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

    def test_synth_selection_matches_the_mix_pool_minus_personal_data(self):
        self.build()
        rows = self.read_manifest("synth4")
        texts = [r["text"] for r in rows]
        # 8 real rows - 1 duplicate ("d") - 2 personal-data rows ("c" e-mail, "g" phone) = 5; the
        # two "source" rows are gone; spaced CJK is cleaned
        self.assertEqual(len(rows), 5, texts)
        self.assertIn("他畢業於舉世聞名的學校。", texts)
        self.assertEqual(texts.count("今天天氣很好。"), 1)
        self.assertFalse(any("@" in t or "0912" in t for t in texts))
        self.assertFalse(any(r["speaker"] == "spk900" for r in rows))
        report = jload(os.path.join(self.out, "packaging-report.json"))
        sel = report["synth4_selection"]
        self.assertEqual((sel["manifest_rows"], sel["after_dropping_source_rows"], sel["duplicates_by_text_dropped"],
                          sel["flagged_rows_left_out"], sel["packaged"]), (10, 8, 1, 2, 5))
        self.assertEqual(sel["flagged_by_pattern"], {"email": 1, "phone": 1})

    def test_keep_flagged_keeps_them(self):
        self.build("--keep-flagged")
        self.assertEqual(len(self.read_manifest("synth4")), 7)

    def test_flac_is_lossless_and_the_package_verifies(self):
        self.build()
        src = {"synth4": lambda r: os.path.join(self.root, "synth4", "wav",
                                                  os.path.basename(r["audio"]).replace(".flac", ".wav")),
               os.path.join("cv-zhtw", "train"): lambda r: os.path.join(
                   self.root, "cv-zhtw", "train", "wav", os.path.basename(r["audio"]).replace(".flac", ".wav")),
               os.path.join("cv-zhtw", "dev"): lambda r: os.path.join(
                   self.root, "cv-zhtw", "dev", "wav", os.path.basename(r["audio"]).replace(".flac", ".wav"))}
        problems = pk.verify(self.out, source_manifests=src)
        self.assertEqual(problems, [])
        # a control that the sample comparison can fail: point one source at different audio
        bad = dict(src)
        bad["synth4"] = lambda r: os.path.join(self.root, "cv-zhtw", "train", "wav", "cv_train_0.wav")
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
        report = jload(os.path.join(self.out, "packaging-report.json"))
        self.assertEqual(report["cv_selection"]["speakers"], 3)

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
        shards = [n for n in os.listdir(os.path.join(self.out, "synth4")) if n.endswith(".tar")]
        self.assertGreater(len(shards), 1)
        target = os.path.join(self.tmp.name, "extracted")
        extract_all(self.out, target)
        for r in self.read_manifest("synth4"):
            self.assertTrue(os.path.isfile(os.path.join(target, "synth4", r["audio"])), r["audio"])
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
        shard = os.path.join(self.out, "synth4", "wav-00000.tar")
        with open(shard, "r+b") as f:
            f.seek(700)
            b = f.read(1)
            f.seek(700)
            f.write(bytes([b[0] ^ 0xFF]))
        self.assertTrue(any("checksum differs" in p for p in pk.verify(self.out)))
        touch(os.path.join(self.out, "stray.txt"), "x")
        self.assertTrue(any("not in SHA256SUMS: stray.txt" in p for p in pk.verify(self.out)))

    def test_card_carries_the_attribution_the_licences_require(self):
        self.build()
        card = slurp(os.path.join(self.out, "README.md"))
        self.assertIn("license: odc-by", card)
        self.assertIn("Contains information from FineWeb2", card)       # ODC-By 1.0 section 4.3 wording
        self.assertIn("https://opendatacommons.org/licenses/by/1-0/", card)
        self.assertIn("CC0", card)
        self.assertIn("BreezyVoice", card)
        self.assertIn("Takedown", card)

    def test_pii_patterns_positive_and_negative_controls(self):
        self.assertEqual(pk.pii_flags("寫信到 a.b@c.org"), ["email"])
        self.assertEqual(pk.pii_flags("見 https://example.com/x"), ["url"])
        self.assertEqual(pk.pii_flags("電話 02-2345-6789"), ["phone"])
        self.assertEqual(pk.pii_flags("身分證 A123456789"), ["national_id"])
        for clean in ("今天天氣很好。", "在 2026 年 12 月 12 日開會", "價格是 1234567 元", "BERT-large 340M"):
            self.assertEqual(pk.pii_flags(clean), [], clean)


def make_ntuml_parquet(directory, n_per_shard, seed=0):
    """Two shards that look like ky552/ML2021_ASR_ST: audio {bytes, path}, transcription, translation, file."""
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

    def test_manifest_works_as_input_of_the_mix_builder_path_and_is_in_dataset_order(self):
        self.run_fetch(10)
        rows = jlines(os.path.join(self.out, "manifest.jsonl"))
        idxs = [int(r["audio"].split("/")[-1].split("_")[0]) for r in rows]
        self.assertEqual(idxs, sorted(idxs))

    def test_a_sample_larger_than_the_data_takes_everything(self):
        _src, n = self.run_fetch(100)
        self.assertEqual(n, self.n)


@unittest.skipIf(pa is None, "pyarrow is required")
class EndToEndMixTest(unittest.TestCase):
    """package -> extract -> fetch NTUML -> the notebook's mix command -> the real builder."""

    def test_the_notebook_command_builds_a_mix_from_the_extracted_data(self):
        with tempfile.TemporaryDirectory() as tmp:
            src_root = os.path.join(tmp, "src")
            make_source_tree(src_root)
            package = os.path.join(tmp, "package")
            rc = pk.main(["build",
                          "--synth4-manifest", os.path.join(src_root, "synth4", "manifest.jsonl"),
                          "--cv-train-manifest", os.path.join(src_root, "cv-zhtw", "train", "manifest.jsonl"),
                          "--cv-dev-manifest", os.path.join(src_root, "cv-zhtw", "dev", "manifest.jsonl"),
                          "--out", package])
            self.assertEqual(rc, 0)
            paths = ch.plan_paths("local", "e2e", home=os.path.join(tmp, "home"))
            paths.make_dirs()
            extract_all(package, paths.data)
            shards = os.path.join(tmp, "shards")
            make_ntuml_parquet(shards, [4, 4])
            fn.fetch(fn.LocalSource(shards), os.path.join(paths.data, "ntuml2021", "train"), 5, 0,
                     log=lambda *_: None)
            cmd = ch.mix_command(HERE, paths, python=sys.executable)
            done = subprocess.run(cmd, capture_output=True, text=True)
            self.assertEqual(done.returncode, 0, done.stderr[-2000:])
            summary = jload(os.path.join(paths.mix_work, "mix_summary.json"))
            self.assertEqual(summary["n_synth_snapshot"], 5)            # 5 packaged synthetic rows
            self.assertEqual(summary["n_ntuml_after_sample"], 5)
            self.assertEqual(summary["n_extra_real_total"], 6)          # all CV train rows
            self.assertEqual(summary["n_dev_rows_written"], 9)          # --dev-sample-n 300 > 9 dev rows
            self.assertEqual(summary["n_multi_in_mix"], summary["n_multi_planned"])
            self.assertGreater(summary["n_multi_in_mix"], 0)
            # every audio path of the mix exists on disk (the multi-sentence clips were rendered)
            for row in jlines(os.path.join(paths.mix_work, "train_mix.jsonl")):
                self.assertTrue(os.path.isfile(row["audio"]))
            # the mix is deterministic: building it again gives the same bytes
            first = ch.file_sha256(os.path.join(paths.mix_work, "train_mix.jsonl"))
            self.assertEqual(subprocess.run(cmd, capture_output=True).returncode, 0)
            self.assertEqual(ch.file_sha256(os.path.join(paths.mix_work, "train_mix.jsonl")), first)
            # and the user who skips NTUML hands the builder an empty manifest: it still works
            touch(os.path.join(paths.data, "ntuml2021", "train", "manifest.jsonl"))
            self.assertEqual(subprocess.run(cmd, capture_output=True).returncode, 0)
            summary = jload(os.path.join(paths.mix_work, "mix_summary.json"))
            self.assertEqual(summary["n_ntuml_after_sample"], 0)


class DependencyTest(unittest.TestCase):
    def test_pyarrow_is_installed(self):
        # a missing dependency must FAIL, not silently skip the fetch tests above
        self.assertIsNotNone(pa, "install pyarrow to run these tests")


if __name__ == "__main__":
    unittest.main()
