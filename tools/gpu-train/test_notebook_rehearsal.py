# Copyright 2026 Iblis Lin <iblis@apache.org>
# SPDX-License-Identifier: Apache-2.0
"""Rehearsal of notebooks/train_lora_colab.ipynb (#74): the notebook's own code cells are EXECUTED,
in order, against fakes for the three things a laptop does not have: the Hugging Face Hub, a GPU
(the trainer, the merge/convert script and the whisper.cpp tools are replaced by small stand-ins)
and Colab's UI. Everything else is real: the cells, colab_helpers, the mix builder, the NTUML
fetch (from local parquet shards), the label gates, checksums, tar extraction.

    python -m unittest -v test_notebook_rehearsal            (in tools/gpu-train)

Needs numpy, soundfile, pyarrow and nbformat; no network, no GPU. It proves the cells fit
together (variable names, order, what each cell leaves for the next), the disconnect/resume path,
and the error messages a first-time user would meet. It does NOT prove that the real packages
install on Colab or that the trainer fits a T4: nothing here can.
"""
import contextlib
import io
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
import traceback
import types
import unittest
from unittest import mock

HERE = os.path.dirname(os.path.abspath(__file__))
REPO = os.path.dirname(os.path.dirname(HERE))
NOTEBOOK = os.path.join(REPO, "notebooks", "train_lora_colab.ipynb")
sys.path.insert(0, HERE)
sys.path.insert(0, os.path.join(REPO, "tests"))
import colab_helpers as ch  # noqa: E402
import fake_hf_hub  # noqa: E402  (the in-memory Hugging Face Hub of tests/, shared with tests/test_colab_helpers.py)
import package_dataset as pk  # noqa: E402
import test_data_scripts as td  # noqa: E402

SECRET = "SENTINEL-私密文字"


def load_cells():
    with open(NOTEBOOK, encoding="utf-8") as f:
        nb = json.load(f)
    return [("".join(c["source"])) for c in nb["cells"] if c["cell_type"] == "code"]


def override(src, **values):
    """Change a `NAME = value  #@param` setting the way a user does in the form."""
    for name, value in values.items():
        new, n = re.subn(rf"^{name} = .*?(  #@param.*)?$", lambda m: f"{name} = {value!r}" + (m.group(1) or ""),
                         src, flags=re.M)
        if n != 1:
            raise AssertionError(f"{name} is not a form setting of this cell")
        src = new
    return src


class Session:
    """One Colab session: a namespace the cells run in, and the stdout they produce."""

    def __init__(self, test, home, package_dir, shards_dir, hub=None):
        self.test, self.home, self.package_dir, self.shards_dir = test, home, package_dir, shards_dir
        self.ns = {"__name__": "__main__"}
        self.out = io.StringIO()
        self.calls = []           # every external command a cell started
        self.cells = load_cells()
        # the Hub outlives a session (a disconnect does not delete a repo): the test hands the same one to the next
        self.hub = hub or fake_hf_hub.FakeHub()
        self.hub.dataset_dir = package_dir
        self.secrets = {"HF_TOKEN": self.hub.token}      # Colab Secrets: name -> value (a missing name is "not added")
        # periodic: steps the trainer saves mid-run (it keeps the two newest); seen_at_start: what was on disk when it started
        self.trainer = {"code": 0, "log": "", "write_progress": True, "cmd": None, "periodic": (), "seen_at_start": None}
        self.fake_modules = self._fake_modules()
        # distribution -> installed version. A fresh Colab image preinstalls torchao 0.10.0 (#74); step 4
        # reads it through colab_helpers.installed_version and pip uninstall removes it.
        self.installed = {"torchao": "0.10.0"}

    # --- the fakes -------------------------------------------------------------------------
    def _fake_modules(self):
        hub = self.hub.module()
        served = hub.snapshot_download

        def snapshot_download(repo_id, repo_type=None, **kwargs):
            self.calls.append(("snapshot_download" if repo_type == "dataset" else "hub_restore", repo_id))
            return served(repo_id, repo_type=repo_type, **kwargs)

        hub.snapshot_download = snapshot_download
        ipy, disp = types.ModuleType("IPython"), types.ModuleType("IPython.display")
        disp.clear_output = lambda wait=False: None
        ipy.display = disp

        # Colab's own modules: the Secrets store (`userdata`) and the Drive mount
        class SecretNotFoundError(Exception):
            pass

        class NotebookAccessError(Exception):
            pass

        google, colab = types.ModuleType("google"), types.ModuleType("google.colab")
        userdata, drive = types.ModuleType("google.colab.userdata"), types.ModuleType("google.colab.drive")

        def get(name):
            value = self.secrets.get(name)
            if isinstance(value, Exception):
                raise value
            if value is None:
                raise SecretNotFoundError(f"Secret {name} does not exist.")
            return value

        userdata.get, userdata.SecretNotFoundError, userdata.NotebookAccessError = get, SecretNotFoundError, NotebookAccessError
        drive.mount = lambda path, **_k: self.calls.append(("drive.mount", path))
        google.colab, colab.userdata, colab.drive = colab, userdata, drive
        self.errors = types.SimpleNamespace(SecretNotFoundError=SecretNotFoundError, NotebookAccessError=NotebookAccessError)
        return {"huggingface_hub": hub, "IPython": ipy, "IPython.display": disp, "google": google,
                "google.colab": colab, "google.colab.userdata": userdata, "google.colab.drive": drive}

    def fake_run_logged(self, real):
        def run(cmd, log_path, cwd=None, env=None, tail=20):
            cmd = [str(c) for c in cmd]
            joined = " ".join(cmd)
            self.calls.append(("run", cmd))
            if "fetch_ntuml_subset.py" in joined:
                cmd = [c for i, c in enumerate(cmd) if not (c == "--shard-cache" or cmd[i - 1] == "--shard-cache")]
                return real(cmd + ["--local-shards", self.shards_dir], log_path, cwd, env, tail)
            if "merge_and_convert.sh" in joined:
                adapter, merged, ct2 = cmd[2], cmd[3], cmd[4]
                self.test.assertTrue(os.path.isfile(os.path.join(adapter, "adapter_config.json")), adapter)
                os.makedirs(merged, exist_ok=True)
                os.makedirs(ct2, exist_ok=True)
                with open(os.path.join(ct2, "model.bin"), "wb") as f:
                    f.write(b"ct2")
                return 0, ["== verifying CT2 model loads with faster-whisper ==", f"CT2 model loaded OK from {ct2}",
                           f"== DONE: {ct2} is ready for faster-whisper =="]
            if cmd[:2] == ["git", "clone"]:
                dest = cmd[-1]
                if dest.endswith("whisper.cpp"):
                    os.makedirs(os.path.join(dest, "models"), exist_ok=True)
                    with open(os.path.join(dest, "models", "convert-h5-to-ggml.py"), "w") as f:
                        f.write("# fake")
                else:
                    os.makedirs(dest, exist_ok=True)
                self.test.assertIn(ch.WHISPER_CPP_TAG if "whisper.cpp" in dest else "--depth", cmd)
                return 0, ["Cloning ..."]
            if "convert-h5-to-ggml.py" in joined:
                with open(os.path.join(cmd[-1], "ggml-model.bin"), "wb") as f:
                    f.write(b"ggml-f16")
                return 0, ["Done. Output file:  ggml-model.bin"]
            if cmd[0] == "cmake" and "--build" in cmd:
                bin_dir = os.path.join(cmd[cmd.index("--build") + 1], "bin")
                os.makedirs(bin_dir, exist_ok=True)
                with open(os.path.join(bin_dir, "whisper-quantize"), "w") as f:
                    f.write("fake")
                return 0, ["[100%] Built target whisper-quantize"]
            if cmd[0] == "cmake":
                return 0, ["-- Configuring done"]
            if cmd[0].endswith("whisper-quantize"):
                with open(cmd[2], "wb") as f:
                    f.write(b"ggml-q8")
                return 0, ["ggml_common_quantize_0: model size = ..."]
            return real(cmd, log_path, cwd, env, tail)
        return run

    def fake_run_and_watch(self):
        def run(cmd, log_path, progress_path, interval=30, out=print, env=None, tick=None, **_k):
            self.trainer["cmd"] = cmd
            self.calls.append(("train", cmd))
            ckpt = os.path.join(cmd[cmd.index("--checkpoint-dir") + 1])
            self.trainer["seen_at_start"] = [step for step, _name, _why in ch.list_checkpoints(ckpt)]
            os.makedirs(os.path.dirname(log_path), exist_ok=True)
            with open(log_path, "w", encoding="utf-8") as f:
                f.write(self.trainer["log"])
            out("00:00:01  " + ch.format_progress({"step": 1, "max_steps": 20, "state": "running"}))
            for step in self.trainer["periodic"]:       # the trainer saves, prunes to the newest two, and the watcher looks
                make_checkpoint(ckpt, step)
                prune_checkpoints(ckpt)
                td.touch(progress_path, json.dumps({"state": "running", "step": step, "max_steps": 99999}))
                if tick:
                    tick()
                    tick()                              # a quiet minute: nothing new to copy
            if self.trainer["code"] == 0:
                steps = int(cmd[cmd.index("--max-steps") + 1])
                make_checkpoint(ckpt, steps, reason="final")
                prune_checkpoints(ckpt)
                final = os.path.join(cmd[cmd.index("--models-dir") + 1], cmd[cmd.index("--run-name") + 1], "final")
                os.makedirs(final, exist_ok=True)
                td.touch(os.path.join(final, "adapter_config.json"), "{}")
                td.touch(progress_path, json.dumps({"state": "finished", "step": steps, "max_steps": steps,
                                                    "stop_reason": "max_steps"}))
            if tick:
                tick()                                  # run_and_watch looks once more after the trainer exits
            return self.trainer["code"]
        return run

    def fake_pip(self):
        """Step 4 runs `pip install`, then `colab_helpers.remove_old_torchao`, then imports torch,
        transformers and peft. None of pip is run here: every call is recorded, and an uninstall
        removes the distribution from `self.installed`."""
        def run(argv, *args, **kwargs):
            self.calls.append(("pip", list(argv)))
            if "uninstall" in argv:
                self.test.assertEqual(argv[-2:], ["-y", "torchao"])
                self.installed.pop("torchao", None)
            return subprocess.CompletedProcess(argv, 0)
        return run

    def fake_packages(self):
        """Stand-ins for what step 4 imports after pip: only the version strings are printed."""
        torch = types.ModuleType("torch")
        torch.__version__, torch.version = "2.6.0+cu124", types.SimpleNamespace(cuda="12.4")
        transformers = types.ModuleType("transformers")
        transformers.__version__ = "4.57.6"
        peft = types.ModuleType("peft")
        peft.__version__ = "0.21.0"
        return {"torch": torch, "transformers": transformers, "peft": peft}

    # --- running cells ---------------------------------------------------------------------
    def run(self, *numbers, **settings):
        """Run cells by their `#@title N.` number; `settings` change form fields of the cell."""
        for n in numbers:
            src = next(s for s in self.cells if s.startswith(f"#@title {n}."))
            if settings:
                src = override(src, **{k: v for k, v in settings.items() if re.search(rf"^{k} = ", src, re.M)})
            src = src.replace("/tmp/whisper-nib", REPO)        # the clone of step 1 is this repository (every cell names it)
            real = ch.run_logged
            with contextlib.ExitStack() as stack:
                stack.enter_context(mock.patch.dict(os.environ, {"HOME": self.home}))
                stack.enter_context(mock.patch.dict(sys.modules, self.fake_modules))
                stack.enter_context(mock.patch.object(ch, "query_gpus", lambda *a, **k: self.gpus))
                stack.enter_context(mock.patch.object(ch, "detect_platform", lambda *a, **k: self.platform))
                stack.enter_context(mock.patch.object(ch, "run_logged", self.fake_run_logged(real)))
                stack.enter_context(mock.patch.object(ch, "run_and_watch", self.fake_run_and_watch()))
                if n == 4:      # pip and the package imports are stand-ins; subprocess.run stays real elsewhere
                    stack.enter_context(mock.patch.dict(sys.modules, self.fake_packages()))
                    stack.enter_context(mock.patch.object(subprocess, "run", self.fake_pip()))
                    stack.enter_context(mock.patch.object(
                        ch, "installed_version", lambda name: self.installed.get(name)))
                stack.enter_context(contextlib.redirect_stdout(self.out))
                exec(compile(src, f"<cell {n}>", "exec"), self.ns)
        return self

    gpus = [{"name": "Tesla T4", "mib": 15360}]
    platform = "local"       # the paths of a local run live under HOME; the Colab ones are fixed absolute paths

    @property
    def text(self):
        return self.out.getvalue()


def make_checkpoint(root, step, reason="periodic"):
    """What resumable_train leaves: ckpt-<step>/ with meta.json, trainer_state.pt and adapter/."""
    d = os.path.join(root, f"ckpt-{step}")
    td.touch(os.path.join(d, "meta.json"), json.dumps({"step": step, "reason": reason}))
    td.touch(os.path.join(d, "trainer_state.pt"), "x")
    td.touch(os.path.join(d, "adapter", "adapter_config.json"), "{}")


def prune_checkpoints(root, keep=2):
    """resumable_train's `--keep-checkpoints 2`: only the newest `keep` complete checkpoints stay."""
    for _step, name, _why in ch.list_checkpoints(root)[:-keep]:
        shutil.rmtree(os.path.join(root, name))


def make_world(test, tmp):
    """Source data -> the hosted package -> local NTUML shards: what the internet would serve."""
    src = os.path.join(tmp, "src")
    td.make_source_tree(src, extras=True)
    package = os.path.join(tmp, "package")
    rc = pk.main(["build",
                  "--cv-train-manifest", os.path.join(src, "cv-zhtw", "train", "manifest.jsonl"),
                  "--cv-dev-manifest", os.path.join(src, "cv-zhtw", "dev", "manifest.jsonl"),
                  "--cv-dev-extra-manifest", os.path.join(src, "cv-zhtw", "dev-extra", "manifest.jsonl"),
                  "--cv-other-manifest", os.path.join(src, "cv-zhtw", "other", "manifest.jsonl"),
                  "--out", package])
    test.assertEqual(rc, 0)
    shards = os.path.join(tmp, "shards")
    td.make_ntuml_parquet(shards, [5, 5, 5])
    return package, shards


FIRST_RUN = (1, 2, 3, 4, 5, 6, 7)      # step 4 runs against the pip and package stand-ins of Session


@unittest.skipIf(td.pa is None, "pyarrow is required")
class NotebookRehearsal(unittest.TestCase):
    def setUp(self):
        self._stdout = contextlib.redirect_stdout(io.StringIO())   # the helpers' build output is noise
        self._stdout.__enter__()
        self.tmp = tempfile.TemporaryDirectory()
        self.home = os.path.join(self.tmp.name, "home")
        os.makedirs(self.home)
        self.package, self.shards = make_world(self, self.tmp.name)
        self.hub = fake_hf_hub.FakeHub()          # Hugging Face, in memory: it survives a "disconnect"

    def tearDown(self):
        self._stdout.__exit__(None, None, None)
        self.tmp.cleanup()

    def session(self):
        return Session(self, self.home, self.package, self.shards, hub=self.hub)

    def paths(self, run="real-large-v3"):
        return ch.plan_paths("local", run, home=self.home)

    # --------------------------------------------------------------------------------------
    def test_nbformat_validates(self):
        import nbformat
        nbformat.validate(nbformat.read(NOTEBOOK, as_version=4))

    def test_a_whole_first_run_from_the_top_to_the_downloads(self):
        s = self.session().run(*FIRST_RUN)
        self.assertIn("已取得 GPU：Tesla T4", s.text)
        self.assertIn("全新的一次訓練", s.text)                       # step 3: nothing earlier found
        self.assertIn("檢查碼全部相符", s.text)
        self.assertIn("從原作者的位置下載 NTUML2021", s.text)
        self.assertIn("已存一份到雲端硬碟", s.text)
        self.assertIn("沒有使用自己的錄音", s.text)
        self.assertIn("cv-zhtw/dev-extra: 解壓縮", s.text)
        self.assertIn("cv-zhtw/other: 解壓縮", s.text)
        self.assertIn("train 5, dev-extra 3, other 3", s.text)          # the three subsets reached the mix
        self.assertNotIn("資料集裡沒有", s.text)                          # no "subset missing" warning
        self.assertRegex(s.text, r"步 × 32 ＝ 看完整份資料 \d+\.\d 輪")
        self.assertIn("通過 OK  clean_labels.py train_mix.jsonl", s.text)
        self.assertIn("通過 OK  label_norm_r31.py dev.jsonl", s.text)
        self.assertIn("訓練資料清單已存到雲端硬碟", s.text)
        p = self.paths()
        for must in (p.hotwords_file, p.terms_file, os.path.join(p.mix_dir, "train_mix.jsonl"),
                     os.path.join(p.cache_dir, "ntuml2021-subset.tar"),
                     os.path.join(p.data, "cv-zhtw", "train", "wav"), os.path.join(p.data, "ntuml2021", "train", "wavs")):
            self.assertTrue(os.path.exists(must), must)
        self.assertEqual(ch.verify_sha256sums(p.data)[1], [])
        s.run(8, 9, 10, 11)
        names = ch.output_names("real-large-v3")
        for key in ("ct2", "ggml_q8"):
            self.assertTrue(os.path.exists(os.path.join(p.outputs_dir, names[key])), key)
        self.assertFalse(os.path.exists(os.path.join(p.outputs_dir, names["ggml_f16"])))      # not requested
        self.assertIn("Windows", s.text)
        self.assertIn("whisper-profile real-large-v3", s.text)
        self.assertIn(names["ggml_q8"], s.text)
        self.assertEqual([c for c in s.calls if c[0] == "snapshot_download"], [("snapshot_download", ch.DEFAULT_DATASET_REPO)])
        # the trainer was started with the resumable flags on a Drive checkpoint directory
        cmd = s.trainer["cmd"]
        self.assertEqual(cmd[cmd.index("--resume") + 1], "auto")
        self.assertEqual(cmd[cmd.index("--checkpoint-dir") + 1], p.checkpoint_dir)
        self.assertEqual(cmd[cmd.index("--batch-size") + 1], "4")
        self.assertIn("訓練完成", s.text)

    def test_a_disconnect_and_run_all_again_resumes_without_downloading_ntuml_twice(self):
        first = self.session().run(*FIRST_RUN)
        p = self.paths()
        make_checkpoint(p.checkpoint_dir, 100)                    # the trainer had saved step 100
        first_mix = ch.file_sha256(os.path.join(p.mix_dir, "train_mix.jsonl"))
        # Colab takes the runtime back: the scratch disk is gone, Drive (persist) is not
        shutil.rmtree(p.work)
        second = self.session().run(*FIRST_RUN)
        self.assertIn("在 Drive 找到上次的進度：第 100 步", second.text)
        self.assertIn("不是重頭開始", second.text)
        self.assertIn("從雲端硬碟的暫存還原 NTUML2021", second.text)
        self.assertFalse(any("fetch_ntuml_subset.py" in " ".join(c[1]) for c in second.calls if c[0] == "run"))
        self.assertIn("訓練資料和上次完全相同，可以接續", second.text)
        self.assertEqual(ch.file_sha256(os.path.join(p.mix_work, "train_mix.jsonl")), first_mix)
        # the vocabulary written the first time was kept, not rewritten
        self.assertIn("沿用既有的詞彙檔", second.text)
        self.assertEqual([c[0] for c in first.calls if c[0] != "pip"][0], "snapshot_download")   # step 4's pip comes first

    def test_a_mix_that_changed_after_checkpoints_exist_is_refused_before_hours_of_training(self):
        self.session().run(*FIRST_RUN)
        p = self.paths()
        make_checkpoint(p.checkpoint_dir, 100)
        with open(os.path.join(p.mix_dir, "train_mix.jsonl"), "a", encoding="utf-8") as f:
            f.write("\n")                                         # the persisted copy no longer matches a rebuild
        shutil.rmtree(p.work)
        with self.assertRaises(RuntimeError) as ctx:
            self.session().run(*FIRST_RUN)
        self.assertIn("新的 RUN_NAME", str(ctx.exception))

    def test_changed_mix_without_checkpoints_just_updates_the_copy(self):
        self.session().run(*FIRST_RUN)
        p = self.paths()
        with open(os.path.join(p.mix_dir, "train_mix.jsonl"), "a", encoding="utf-8") as f:
            f.write("\n")
        shutil.rmtree(p.work)
        s = self.session().run(*FIRST_RUN)
        self.assertIn("沒有進度，已更新", s.text)

    def test_no_gpu_is_told_at_step_1_and_an_unfinished_training_stops_at_step_3(self):
        # #74: step 1 no longer refuses (the conversion needs no GPU); step 3 knows the progress and stops
        s = self.session()
        s.gpus, s.platform = [], "colab"
        s.run(1)
        self.assertIn("執行階段 → 變更執行階段類型 → 硬體加速器 → T4 GPU", s.text)
        self.assertIn("Runtime -> Change runtime type", s.text)
        self.assertIn("沒有 GPU：無法訓練", s.text)
        s = self.session()                                            # the default platform's step 2 needs no Drive dialog
        s.gpus = []
        s.run(1, 2)
        with self.assertRaises(RuntimeError) as ctx:
            s.run(3)
        self.assertIn("沒有可用的 GPU，而訓練還沒完成", str(ctx.exception))

    def test_a_gpu_that_is_too_small_cannot_train(self):
        s = self.session()
        s.gpus = [{"name": "Tesla K80", "mib": 11441}]
        s.run(1, 2)
        self.assertIn("記憶體不足", s.text)
        with self.assertRaises(RuntimeError):
            s.run(3)

    def test_step_8_does_not_train_without_a_gpu(self):
        s = self.session().run(*FIRST_RUN)
        s.gpus = []                                                   # e.g. the runtime was switched after step 3
        with self.assertRaises(RuntimeError) as ctx:
            s.run(8)
        self.assertIn("訓練還沒完成", str(ctx.exception))
        self.assertFalse([c for c in s.calls if c[0] == "train"])

    def test_a_finished_training_converts_without_a_gpu(self):
        s = self.session().run(*FIRST_RUN)
        s.run(8)
        s.gpus = []                                                   # a new CPU runtime for steps 9 to 11
        s.run(1, 2, 3, 4)
        self.assertIn("直接跳到第 9 步", s.text)
        s.run(9, 10, 11)
        names = ch.output_names("real-large-v3")
        self.assertTrue(os.path.isfile(os.path.join(self.paths().outputs_dir, names["ggml_q8"])))

    def test_the_smoke_test_runs_20_steps_on_a_capped_mix_under_its_own_name(self):
        s = self.session().run(1, 2, 3, 5, 6, 7, SMOKE_TEST=True)
        self.assertEqual(s.ns["RUN_NAME"], "real-large-v3-smoke")
        self.assertEqual((s.ns["MAX_STEPS"], s.ns["CHECKPOINT_EVERY"], s.ns["CAP_TOTAL"]), (20, 10, 400))
        s.run(8, SMOKE_TEST=True)
        cmd = s.trainer["cmd"]
        self.assertEqual(cmd[cmd.index("--max-steps") + 1], "20")
        self.assertEqual(cmd[cmd.index("--checkpoint-every") + 1], "10")
        self.assertEqual(cmd[cmd.index("--warmup-steps") + 1], "2")
        self.assertTrue(os.path.isdir(self.paths("real-large-v3-smoke").persist))
        self.assertFalse(os.path.exists(self.paths().persist))           # the real run's folder is untouched

    def test_skipping_ntuml_builds_the_mix_without_it(self):
        s = self.session().run(1, 2, 3, 5, 6, 7, USE_NTUML=False)
        self.assertIn("沒有使用 NTUML2021", s.text)
        summary = td.jload(os.path.join(self.paths().mix_work, "mix_summary.json"))
        self.assertEqual(summary["n_ntuml_after_sample"], 0)
        self.assertFalse(any("fetch_ntuml_subset.py" in " ".join(c[1]) for c in s.calls if c[0] == "run"))

    def test_own_recordings_are_checked_and_mixed_in_and_no_label_is_ever_printed(self):
        mine = os.path.join(self.tmp.name, "my-recordings")
        rows = []
        for i in range(3):
            td.make_wav(os.path.join(mine, "wav", f"m{i}.wav"), 1.5, 500 + i)
            rows.append({"audio": f"m{i}.wav", "text": f"{SECRET}{i}", "duration": 1.5})
        td.write_manifest(os.path.join(mine, "user_set.jsonl"), rows)
        s = self.session().run(1, 2, 3, 5, USER_RECORDINGS_DIR=mine, USER_COPIES=4)
        s.run(6, USER_RECORDINGS_DIR=mine, USER_COPIES=4)
        self.assertIn("找到 3 段錄音，格式都正確", s.text)
        s.run(7, USER_RECORDINGS_DIR=mine)
        summary = td.jload(os.path.join(self.paths().mix_work, "mix_summary.json"))
        self.assertEqual(summary["n_user_in_mix"], 12)
        self.assertNotIn(SECRET, s.text)

    def test_a_broken_recordings_folder_is_explained_without_echoing_labels(self):
        mine = os.path.join(self.tmp.name, "bad")
        os.makedirs(os.path.join(mine, "wav"))
        td.write_manifest(os.path.join(mine, "user_set.jsonl"), [{"audio": "gone.wav", "text": SECRET, "duration": 1.0}])
        s = self.session().run(1, 2, 3, USER_RECORDINGS_DIR=mine)
        with self.assertRaises(RuntimeError) as ctx:
            s.run(6, USER_RECORDINGS_DIR=mine)
        self.assertIn("missing from wav/", str(ctx.exception))
        self.assertNotIn(SECRET, str(ctx.exception) + s.text)

    def test_corrupted_download_is_caught_by_the_checksums(self):
        shard = os.path.join(self.package, "cv-zhtw", "train", "wav-00000.tar")
        with open(shard, "r+b") as f:
            f.seek(700)
            b = f.read(1)
            f.seek(700)
            f.write(bytes([b[0] ^ 0xFF]))
        with self.assertRaises(RuntimeError) as ctx:
            self.session().run(1, 2, 3, 5)
        self.assertIn("檢查碼不符", str(ctx.exception))

    def test_a_dataset_that_is_not_published_yet_is_explained(self):
        s = self.session().run(1, 2, 3)
        s.fake_modules["huggingface_hub"].snapshot_download = mock.Mock(side_effect=OSError("404 not found"))
        with self.assertRaises(RuntimeError) as ctx:
            s.run(5)
        self.assertIn("DATASET_REPO", str(ctx.exception))
        self.assertIn("OSError", str(ctx.exception))

    def test_step_8_explains_a_refused_resume_and_an_out_of_memory(self):
        s = self.session().run(*FIRST_RUN)
        s.trainer.update(code=3, log="...\nRESUME REFUSED: batch_size differs (saved 4, now 8)\n")
        with self.assertRaises(RuntimeError) as ctx:
            s.run(8)
        self.assertIn("拒絕接續", str(ctx.exception))
        self.assertIn("RESUME REFUSED", s.text)                       # the tail of the log is shown too
        s.trainer.update(code=1, log="torch.OutOfMemoryError: CUDA out of memory. Tried to allocate 2 GiB\n")
        with self.assertRaises(RuntimeError) as ctx:
            s.run(8)
        self.assertIn("BATCH_SIZE=2", str(ctx.exception))
        s.trainer.update(code=1, log="Killed\n")
        with self.assertRaises(RuntimeError) as ctx:
            s.run(8)
        self.assertIn("斷線之後", str(ctx.exception))

    def test_step_8_skips_training_that_already_finished(self):
        s = self.session().run(*FIRST_RUN)
        s.run(8)
        n_trains = len([c for c in s.calls if c[0] == "train"])
        s.run(8)                                                      # run again, e.g. by "Run all"
        self.assertEqual(len([c for c in s.calls if c[0] == "train"]), n_trains)
        self.assertIn("不需要再訓練", s.text)

    def test_a_wrong_batch_split_stops_at_step_3(self):
        with self.assertRaises(ValueError):
            self.session().run(1, 2, 3, BATCH_SIZE=4, GRAD_ACCUM=4)

    def test_step_9_needs_a_finished_training_and_step_10_can_be_skipped(self):
        s = self.session().run(1, 2, 3)
        with self.assertRaises(RuntimeError) as ctx:
            s.run(9)
        self.assertIn("找不到訓練完成的結果", str(ctx.exception))
        s = self.session().run(*FIRST_RUN, MAKE_GGML_Q8=False)       # step 3 is where the form is
        s.run(8, 9, 10)
        self.assertIn("沒有要做的 ggml 轉換", s.text)
        self.assertFalse(any("whisper-quantize" in " ".join(c[1]) for c in s.calls if c[0] == "run"))

    def test_both_ggml_files_when_asked(self):
        s = self.session().run(*FIRST_RUN, MAKE_GGML_F16=True)
        s.run(8, 9, 10, 11)
        names = ch.output_names("real-large-v3")
        for key in ("ggml_f16", "ggml_q8"):
            self.assertTrue(os.path.isfile(os.path.join(self.paths().outputs_dir, names[key])), key)
        with open(os.path.join(self.paths().outputs_dir, names["ggml_q8"]), "rb") as f:
            self.assertEqual(f.read(), b"ggml-q8")
        # a second run of step 10 finds both done and converts nothing
        self.assertNotIn("沒有要做的 ggml 轉換", s.text)
        s.run(10)
        self.assertIn("沒有要做的 ggml 轉換", s.text)

    def test_step_9_after_a_reconnect_redoes_only_what_is_missing(self):
        s = self.session().run(*FIRST_RUN)
        s.run(8, 9)                                                   # CT2 done, ggml not yet
        shutil.rmtree(self.paths().work)                              # disconnect
        s2 = self.session().run(1, 2, 3, 5, 6, 7, 9, 10)
        names = ch.output_names("real-large-v3")
        self.assertTrue(os.path.isfile(os.path.join(self.paths().outputs_dir, names["ggml_q8"])))
        merges = [c for c in s2.calls if c[0] == "run" and "merge_and_convert.sh" in " ".join(c[1])]
        self.assertEqual(len(merges), 1)                              # the merge is redone because ggml needs it
        self.assertFalse(os.path.exists(os.path.join(self.paths().outputs_dir, names["ct2"] + ".part")))

    # --------------------------------------------------------------------------------------
    # #113: progress in a PRIVATE Hugging Face repo instead of Google Drive
    REPO_ID = "tester/whisper-nib-ckpt"
    HF = {"CHECKPOINT_STORE": "huggingface", "HF_CHECKPOINT_REPO": REPO_ID}
    RUN = "real-large-v3"

    def hub_names(self, prefix):
        """The file names the repo holds under `<run>/<prefix>`, without the run folder."""
        return [f[len(self.RUN) + 1:] for f in self.hub.files(self.REPO_ID, f"{self.RUN}/{prefix}")]

    def disconnect(self):
        """Colab takes the runtime back: with the Hugging Face option NOTHING is on Drive, so the persistent
        folder is on the same disk as the scratch data and both are gone."""
        p = self.paths()
        shutil.rmtree(p.work)
        shutil.rmtree(p.persist)

    def test_hf_a_killed_run_is_resumed_from_the_hub_after_a_disconnect(self):
        steps = ch.RECIPE["max_steps"]
        p = self.paths()
        first = self.session()
        first.trainer.update(code=1, log="Killed\n", periodic=(100,))
        first.run(*FIRST_RUN, **self.HF)
        self.assertEqual(self.hub.created, [(self.REPO_ID, True)])            # created PRIVATE
        with self.assertRaises(RuntimeError) as ctx:
            first.run(8, **self.HF)                                           # the trainer died after step 100
        self.assertIn("斷線之後", str(ctx.exception))
        # the first run's work reached the repo: the checkpoint, the mix, the vocabulary; nothing half-written
        names = self.hub_names("")
        for must in ("checkpoints/ckpt-100/trainer_state.pt", "checkpoints/ckpt-100/meta.json", "checkpoints/progress.json",
                     "mix/train_mix.jsonl", "mix/dev.jsonl", "vocab/hotwords.txt", "vocab/terms.txt"):
            self.assertIn(must, names)
        self.assertFalse([n for n in names if ".tmp" in n or n.startswith(("outputs/", "logs/", "cache/"))])
        commits_after_first_run = len(self.hub.commits)
        # the second tick of the same minute found nothing new, so it did not make a commit of its own
        step_100_commits = [c for c in self.hub.commits if any(f.endswith("ckpt-100/trainer_state.pt") for f in c[1])]
        self.assertEqual(len(step_100_commits), 1)
        self.assertNotIn(self.hub.token, first.text)
        self.assertFalse([c for c in first.calls if c[0] == "drive.mount"])

        self.disconnect()
        self.assertFalse(os.path.exists(p.persist))
        second = self.session()
        second.trainer.update(periodic=(200,))
        second.run(*FIRST_RUN, **self.HF)
        self.assertIn("在 Hugging Face 找到上次的進度：第 100 步", second.text)
        self.assertIn("不是重頭開始", second.text)
        self.assertIn(("hub_restore", self.REPO_ID), second.calls)
        self.assertIn("從原作者的位置下載 NTUML2021", second.text)             # the NTUML cache was not on the hub: downloaded again
        self.assertIn("訓練資料和上次完全相同，可以接續", second.text)            # the mix from the hub equals the rebuilt one
        self.assertIn("沿用既有的詞彙檔", second.text)                          # the vocabulary came back from the hub too
        second.run(8, **self.HF)
        self.assertEqual(second.trainer["seen_at_start"], [100])              # the trainer found the hub's checkpoint on its disk
        cmd = second.trainer["cmd"]
        self.assertEqual(cmd[cmd.index("--resume") + 1], "auto")
        self.assertEqual(cmd[cmd.index("--checkpoint-dir") + 1], p.checkpoint_dir)
        self.assertIn("訓練完成", second.text)
        # retention is the trainer's (two newest); the repo mirrors it, so it does not grow
        kept = sorted({n.split("/")[1] for n in self.hub_names("checkpoints/ckpt-")})
        self.assertEqual(kept, sorted(["ckpt-200", f"ckpt-{steps}"]))
        self.assertIn("models/real-large-v3/final/adapter_config.json", self.hub_names("models/"))
        progress = json.loads(self.hub.repos[self.REPO_ID]["files"][f"{self.RUN}/checkpoints/progress.json"])
        self.assertEqual(progress["state"], "finished")
        self.assertTrue(self.hub.squashes)                                     # the history was squashed after old checkpoints went
        self.assertGreater(len(self.hub.commits), commits_after_first_run)

        # the results are uploaded without touching the resume state, and are not restored
        second.run(9, 10, 11, **self.HF)
        outputs = self.hub_names("outputs/")
        names = ch.output_names("real-large-v3")
        self.assertIn(f"outputs/{names['ct2']}/model.bin", outputs)
        self.assertIn(f"outputs/{names['ggml_q8']}", outputs)
        self.assertIn(self.REPO_ID, second.text)
        self.assertNotIn("成果在雲端硬碟", second.text)
        self.assertNotIn(self.hub.token, second.text)
        self.assertEqual(sorted({n.split("/")[1] for n in self.hub_names("checkpoints/ckpt-")}), kept)

        # a third session, after another disconnect: the finished training is found on the hub and not repeated
        self.disconnect()
        third = self.session()
        third.run(*FIRST_RUN, **self.HF)
        n_trains = len([c for c in third.calls if c[0] == "train"])
        third.run(8, **self.HF)
        self.assertIn("訓練已經完成", third.text)
        self.assertIn("不需要再訓練", third.text)
        self.assertEqual(len([c for c in third.calls if c[0] == "train"]), n_trains)

    def test_hf_the_drive_is_not_mounted_and_the_drive_option_still_mounts_it(self):
        hf = self.session()
        hf.gpus, hf.platform = [{"name": "Tesla T4", "mib": 15360}], "colab"
        hf.run(1, 2, **self.HF)
        self.assertFalse([c for c in hf.calls if c[0] == "drive.mount"])
        self.assertIn("不連接雲端硬碟", hf.text)
        # the control: the default store on Colab does reach drive.mount (the fake mounts nothing, so the cell then complains)
        drive = self.session()
        drive.platform = "colab"
        with self.assertRaises(RuntimeError) as ctx:
            drive.run(1, 2)
        self.assertIn("沒有連接到雲端硬碟", str(ctx.exception))
        self.assertEqual([c for c in drive.calls if c[0] == "drive.mount"], [("drive.mount", "/content/drive")])

    def test_hf_the_colab_paths_keep_the_run_off_drive(self):
        p = ch.plan_paths("colab", "r1", store="huggingface")
        self.assertEqual(p.persist, "/content/whisper-nib-train/r1")
        self.assertNotIn("drive", p.persist.lower())
        self.assertIn("/content/drive/MyDrive/", ch.plan_paths("colab", "r1").persist)

    def test_hf_a_missing_token_is_explained_and_nothing_is_created(self):
        s = self.session()
        s.secrets = {}
        with self.assertRaises(RuntimeError) as ctx:
            s.run(1, 2, **self.HF)
        for words in ("HF_TOKEN", "Fine-grained", "Secrets", "Notebook access", "筆記本存取權"):
            self.assertIn(words, str(ctx.exception))
        self.assertEqual(self.hub.repos, {})
        s.secrets = {"HF_TOKEN": s.errors.NotebookAccessError("Notebook does not have access to secret HF_TOKEN")}
        with self.assertRaises(RuntimeError) as ctx:
            s.run(2, **self.HF)
        self.assertIn("NotebookAccessError", str(ctx.exception))
        self.assertEqual(self.hub.repos, {})

    def test_hf_a_wrong_token_is_reported_without_the_token(self):
        wrong = "hf_WRONGWRONGWRONG0123456789"
        s = self.session()
        s.secrets = {"HF_TOKEN": wrong}
        with self.assertRaises(RuntimeError) as ctx:
            s.run(1, 2, **self.HF)
        self.assertNotIn(wrong, str(ctx.exception) + s.text)
        # the original error (which carries the token) is not chained into the traceback Colab prints
        self.assertIsNone(ctx.exception.__cause__)
        self.assertTrue(ctx.exception.__suppress_context__)
        shown = "".join(traceback.format_exception(ctx.exception))
        self.assertNotIn(wrong, shown)
        self.assertIn("HF_CHECKPOINT_REPO", str(ctx.exception))

    def test_hf_a_public_repo_is_refused(self):
        self.hub.repos[self.REPO_ID] = {"private": False, "files": {}}
        with self.assertRaises(RuntimeError) as ctx:
            self.session().run(1, 2, **self.HF)
        self.assertIn("公開", str(ctx.exception))
        self.assertIn("PUBLIC", str(ctx.exception))
        self.assertEqual(self.hub.created, [])

    def test_hf_a_token_that_cannot_create_repos_works_when_the_repo_exists(self):
        self.hub.repos[self.REPO_ID] = {"private": True, "files": {}}
        self.hub.cannot_create = True
        s = self.session().run(1, 2, **self.HF)
        self.assertIn("可以使用", s.text)
        self.hub.repos.clear()                   # ...and says so when it does not
        with self.assertRaises(RuntimeError):
            self.session().run(1, 2, **self.HF)

    def test_hf_a_failed_upload_is_a_warning_that_does_not_stop_training_and_is_retried(self):
        s = self.session()
        s.trainer.update(periodic=(100,))
        s.run(*FIRST_RUN, **self.HF)
        self.hub.fail_uploads = 1                # the first upload during training fails, with the token in the error text
        s.run(8, **self.HF)
        self.assertIn("同步到 Hugging Face 失敗", s.text)
        self.assertIn("訓練完成", s.text)
        self.assertNotIn(self.hub.token, s.text)
        self.assertIn("checkpoints/ckpt-100/trainer_state.pt", self.hub_names("checkpoints/"))     # the next look copied it
        self.assertIn(f"checkpoints/ckpt-{ch.RECIPE['max_steps']}/trainer_state.pt", self.hub_names("checkpoints/"))

    def test_hf_a_second_run_name_shares_the_repo_without_touching_the_first(self):
        self.session().run(*FIRST_RUN, **self.HF)
        before = self.hub.files(self.REPO_ID, f"{self.RUN}/")
        self.assertTrue(before)
        self.session().run(1, 2, 3, 5, 6, 7, RUN_NAME="another-run", **self.HF)
        self.assertEqual(self.hub.files(self.REPO_ID, f"{self.RUN}/"), before)
        self.assertTrue(self.hub.files(self.REPO_ID, "another-run/mix/"))

    # --------------------------------------------------------------------------------------
    # a runtime RESTART (step 4 asks for one) forgets every Python variable but keeps the files; the cells from step 3
    # on must not depend on a variable an earlier cell set
    def fresh_world(self):
        shutil.rmtree(self.home)
        os.makedirs(self.home)
        self.hub = fake_hf_hub.FakeHub()

    def restart(self, session):
        session.ns.clear()
        session.ns["__name__"] = "__main__"

    def run_with_a_restart_after(self, step, **form):
        """Cells 1..`step` in one runtime, a restart, then every later cell (step 4 is not run again: it is the one that
        asks for the restart, and it needs step 1's `ch`)."""
        s = self.session()
        s.trainer.update(periodic=(100,))
        s.run(*range(1, step + 1), **form)
        self.restart(s)
        for name in ("ch", "PLATFORM", "paths", "store", "TOOLS", "RUN_NAME"):
            self.assertNotIn(name, s.ns)                      # the restart really forgot them
        s.run(*[n for n in range(step + 1, 12) if n != 4])
        return s

    def check_the_whole_chain_finished(self, s):
        names = ch.output_names("real-large-v3")
        for key in ("ct2", "ggml_q8"):
            self.assertTrue(os.path.exists(os.path.join(self.paths().outputs_dir, names[key])), key)
        self.assertIn("訓練完成", s.text)
        self.assertIn("whisper-profile real-large-v3", s.text)
        self.assertEqual(len([c for c in s.calls if c[0] == "train"]), 1)

    def test_every_cell_after_step_2_survives_a_runtime_restart_with_drive(self):
        for step in (2, 4, 5, 6, 7, 8, 9, 10):
            with self.subTest(restart_after_step=step):
                self.fresh_world()
                self.check_the_whole_chain_finished(self.run_with_a_restart_after(step))

    def test_every_cell_after_step_2_survives_a_runtime_restart_with_huggingface(self):
        for step in (2, 4, 7, 8, 9):
            with self.subTest(restart_after_step=step):
                self.fresh_world()
                s = self.run_with_a_restart_after(step, **self.HF)
                self.check_the_whole_chain_finished(s)
                self.assertEqual(self.hub.created, [(self.REPO_ID, True)])       # the repo was made once, not once per rebuild
                self.assertFalse([c for c in s.calls if c[0] == "drive.mount"])
                self.assertNotIn(self.hub.token, s.text)
                self.assertIn(f"outputs/{ch.output_names('real-large-v3')['ct2']}/model.bin", self.hub_names("outputs/"))

    def test_a_restart_in_the_middle_of_hf_training_resumes_from_the_files_that_survived(self):
        s = self.session()
        s.trainer.update(code=1, log="Killed\n", periodic=(100,))
        s.run(*FIRST_RUN, **self.HF)
        with self.assertRaises(RuntimeError):
            s.run(8)
        self.restart(s)                                       # the runtime restarts; the disk (and its checkpoint) stays
        s.trainer.update(code=0, periodic=())
        s.run(8)
        self.assertEqual(s.trainer["seen_at_start"], [100])
        self.assertIn("在 Hugging Face 找到上次的進度：第 100 步", s.text)
        self.assertIn("checkpoints/ckpt-100/trainer_state.pt", self.hub_names("checkpoints/"))

    def test_a_restart_without_step_2_or_3_says_which_step_to_run(self):
        s = self.session().run(1)
        self.restart(s)
        with self.assertRaises(RuntimeError) as ctx:
            s.run(5)
        self.assertIn("第 2 步", str(ctx.exception))

    def test_hf_the_drive_option_never_touches_the_hub(self):
        s = self.session()
        s.trainer.update(periodic=(100,))
        s.run(*FIRST_RUN)
        s.run(8, 9, 10, 11)
        self.assertEqual((self.hub.repos, self.hub.commits, self.hub.created), ({}, [], []))
        self.assertFalse([c for c in s.calls if c[0] == "hub_restore"])
        self.assertIn("成果在雲端硬碟", s.text)

    # --------------------------------------------------------------------------------------
    # step 4: the torchao that Colab preinstalls and the pinned peft refuses (#74)
    def uninstalls(self, s):
        return [c[1] for c in s.calls if c[0] == "pip" and "uninstall" in c[1]]

    def test_step_4_removes_the_torchao_that_colabs_image_preinstalls(self):
        s = self.session().run(1, 4)              # a new session starts with Colab's torchao 0.10.0
        self.assertEqual(self.uninstalls(s), [[sys.executable, "-m", "pip", "uninstall", "-y", "torchao"]])
        self.assertNotIn("torchao", s.installed)
        self.assertIn("移除 torchao 0.10.0", s.text)
        self.assertIn("Removing torchao 0.10.0", s.text)
        self.assertIn("安裝完成", s.text)           # the cell still reaches its last line

    def test_step_4_leaves_an_absent_torchao_alone(self):
        s = self.session()
        s.installed = {}
        s.run(1, 4)
        self.assertEqual(self.uninstalls(s), [])
        self.assertNotIn("移除 torchao", s.text)
        self.assertIn("安裝完成", s.text)

    def test_step_4_leaves_a_torchao_that_peft_accepts_alone(self):
        s = self.session()
        s.installed = {"torchao": "0.16.1"}
        s.run(1, 4)
        self.assertEqual(self.uninstalls(s), [])
        self.assertEqual(s.installed, {"torchao": "0.16.1"})
        self.assertNotIn("移除 torchao", s.text)


if __name__ == "__main__":
    unittest.main()
