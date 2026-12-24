# Copyright 2026 Iblis Lin <iblis@apache.org>
# SPDX-License-Identifier: Apache-2.0
"""Rehearsal of notebooks/train_lora_colab.ipynb (#74): the notebook's own code cells are EXECUTED,
in order, against fakes for the things a laptop does not have: the network (the GitHub release of the
newest round, the Hugging Face Hub), a GPU (the trainer, the merge/convert script, the whisper.cpp
tools and the speech recognition of the comparison are replaced by small stand-ins) and Colab's UI.
Everything else is real: the cells, colab_helpers, the training skill's scripts (the round lookup, its
digest check, the mix, the scoring), the label gates.

    python -m unittest -v test_notebook_rehearsal            (in tools/gpu-train)

Needs numpy, soundfile and nbformat; no network, no GPU. It proves the cells fit
together (variable names, order, what each cell leaves for the next), the disconnect/resume path,
and the error messages a first-time user would meet. It does NOT prove that the real packages
install on Colab or that the trainer fits a T4: nothing here can.
"""
import contextlib
import hashlib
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
import tarfile
import unittest
import urllib.request
from unittest import mock

HERE = os.path.dirname(os.path.abspath(__file__))
REPO = os.path.dirname(os.path.dirname(HERE))
NOTEBOOK = os.path.join(REPO, "notebooks", "train_lora_colab.ipynb")
sys.path.insert(0, HERE)
sys.path.insert(0, os.path.join(REPO, "tests"))
import colab_helpers as ch  # noqa: E402
import fake_hf_hub  # noqa: E402  (the in-memory Hugging Face Hub of tests/, shared with tests/test_colab_helpers.py)
import test_data_scripts as td  # noqa: E402  (its make_wav / touch / write_manifest)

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


class FakeGitHub:
    """urllib.request.urlopen for the release of the newest round in this repository's model list."""

    def __init__(self, hf=True):
        self.info = ch.load_skill(HERE, "newest_round").newest(REPO)
        self.urls = []
        self.files = {self.info["prefix"] + n: b"ct2 " + n.encode() for n in ("model.bin", "config.json")}
        if hf:
            self.files.update({self.info["hf_prefix"] + n: b"hf " + n.encode() for n in ("model.safetensors", "config.json")})
        self.files["SHA256SUMS.txt"] = "".join(
            f"{hashlib.sha256(d).hexdigest()}  {n}\n" for n, d in self.files.items()).encode()

    def __call__(self, request, timeout=None):
        url = request.full_url
        self.urls.append(url)
        if url.endswith("/releases/tags/" + self.info["tag"]):
            body = json.dumps({"assets": [{"name": n, "browser_download_url": "https://dl/" + n} for n in self.files]}).encode()
        else:
            body = self.files[url.rsplit("/", 1)[1]]
        return contextlib.closing(io.BytesIO(body))

    def downloads(self, name):
        return [u for u in self.urls if u.endswith(name)]


class Session:
    """One Colab session: a namespace the cells run in, and the stdout they produce."""

    def __init__(self, test, home, mine, cv_test, github, hub=None):
        self.test, self.home, self.mine, self.github = test, home, mine, github
        self.ns = {"__name__": "__main__"}
        self.out = io.StringIO()
        self.calls = []           # every external command a cell started
        self.cells = load_cells()
        self.decoded = []         # (model folder, device) of every fake decode
        # the Hub outlives a session (a disconnect does not delete a repo): the test hands the same one to the next
        self.hub = hub or fake_hf_hub.FakeHub()
        self.hub.dataset_dir = cv_test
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
            if "compare_models.py" in joined and cmd[2] == "decode":       # the only part that needs a model
                rows = td.jlines(cmd[cmd.index("--manifest") + 1])
                self.decoded.append((cmd[cmd.index("--model") + 1], cmd[cmd.index("--device") + 1]))
                good = "-b.jsonl" in cmd[cmd.index("--out") + 1]           # the new model hears everything, the base nothing
                td.write_manifest(cmd[cmd.index("--out") + 1], [{"id": r["id"], "hyp": r["text"] if good else ""} for r in rows])
                return 0, [f"decode: {len(rows)} clips"]
            if "merge_and_convert.sh" in joined:
                self.test.assertEqual(cmd[2], "--best-dev")
                ckpt, merged, ct2, base = cmd[3:]
                self.test.assertTrue(os.path.isfile(os.path.join(ckpt, "best-dev", "adapter_config.json")), ckpt)
                self.test.assertEqual(td.slurp(os.path.join(base, "model.safetensors")), "hf model.safetensors")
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
                self.test.assertTrue(os.path.isdir(cmd[2]), "the converter needs the merged model that step 9 makes")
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
                    f.write(b"ggml-" + cmd[3].encode())
                return 0, ["ggml_common_quantize_0: model size = ..."]
            return real(cmd, log_path, cwd, env, tail)
        return run

    def fake_run_and_watch(self):
        def run(cmd, log_path, progress_path, interval=30, out=print, env=None, tick=None, **_k):
            self.trainer["cmd"] = cmd
            self.test.assertEqual(td.slurp(os.path.join(cmd[cmd.index("--base-model") + 1], "model.safetensors")), "hf model.safetensors")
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
                td.touch(os.path.join(ckpt, "best-dev", "adapter_config.json"), "{}")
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
        """Run cells by their `#@title N.` number; `settings` change form fields of the cell. The recordings folder is
        always filled in (the one field a user must fill in) unless a test gives another value."""
        settings = {"USER_RECORDINGS_DIR": self.mine, **settings}
        for n in numbers:
            src = next(s for s in self.cells if s.startswith(f"#@title {n}."))
            if settings:
                src = override(src, **{k: v for k, v in settings.items() if re.search(rf"^{k} = ", src, re.M)})
            src = src.replace("/tmp/whisper-nib", REPO)        # the clone of step 1 is this repository (every cell names it)
            real = ch.run_logged
            with contextlib.ExitStack() as stack:
                stack.enter_context(mock.patch.dict(os.environ, {"HOME": self.home}))
                stack.enter_context(mock.patch.dict(sys.modules, self.fake_modules))
                stack.enter_context(mock.patch.object(urllib.request, "urlopen", self.github))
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


def make_recordings(folder, n=40, noise=False):
    """The folder a user prepares: `n` clips (40 make a run of 7 steps), 3 evaluation clips, optionally noise.wav."""
    rows, evalset = [], []
    for i in range(n):
        td.make_wav(os.path.join(folder, "wav", f"m{i}.wav"), 0.1, 500 + i)
        rows.append({"audio": f"m{i}.wav", "text": f"{SECRET}{i}", "duration": 4.0})
    td.write_manifest(os.path.join(folder, "user_set.jsonl"), rows)
    for i in range(3):
        td.make_wav(os.path.join(folder, "evalset", f"e{i}.wav"), 0.3, 9000 + i)
        evalset.append({"id": f"e{i}", "wav": f"e{i}.wav", "source_wav": f"s{i}.wav", "ref": f"{SECRET}評估{i}"})
    td.write_manifest(os.path.join(folder, "evalset", "evalset.jsonl"), evalset)
    if noise:
        td.make_wav(os.path.join(folder, ch.NOISE_FILE), 1.0, 77)
    return folder


def make_cv_test(root):
    """What the public test split looks like on the Hub: one TSV and one tar (compare_models.py reads both)."""
    names = [f"common_voice_zh-TW_{i}.mp3" for i in range(4)]
    td.touch(os.path.join(root, "transcript", "zh-TW", "test.tsv"),
             "path\tsentence\n" + "".join(f"{n}\t公開句子{i}\n" for i, n in enumerate(names)))
    os.makedirs(os.path.join(root, "audio", "zh-TW", "test"))
    with tarfile.open(os.path.join(root, "audio", "zh-TW", "test", "zh-TW_test_0.tar"), "w") as t:
        for n in names:
            info = tarfile.TarInfo("zh-TW_test_0/" + n)
            info.size = 3
            t.addfile(info, io.BytesIO(b"mp3"))
    return root


FIRST_RUN = (1, 2, 3, 4, 5, 6, 7)      # step 4 runs against the pip and package stand-ins of Session


class NotebookRehearsal(unittest.TestCase):
    def setUp(self):
        self._stdout = contextlib.redirect_stdout(io.StringIO())   # the helpers' build output is noise
        self._stdout.__enter__()
        self.tmp = tempfile.TemporaryDirectory()
        self.home = os.path.join(self.tmp.name, "home")
        os.makedirs(self.home)
        self.mine = make_recordings(os.path.join(self.tmp.name, "my-recordings"))
        self.cv_test = make_cv_test(os.path.join(self.tmp.name, "cv-test"))
        self.github = FakeGitHub()
        self.hub = fake_hf_hub.FakeHub()          # Hugging Face, in memory: it survives a "disconnect"

    def tearDown(self):
        self._stdout.__exit__(None, None, None)
        self.tmp.cleanup()

    def session(self):
        return Session(self, self.home, self.mine, self.cv_test, self.github, hub=self.hub)

    def paths(self, run="personal"):
        return ch.plan_paths("local", run, home=self.home)

    # --------------------------------------------------------------------------------------
    def test_nbformat_validates(self):
        import nbformat
        nbformat.validate(nbformat.read(NOTEBOOK, as_version=4))

    def test_a_whole_first_run_from_the_top_to_the_downloads(self):
        s = self.session().run(*FIRST_RUN)
        self.assertIn("已取得 GPU：Tesla T4", s.text)
        self.assertIn("全新的一次訓練", s.text)                       # step 3: nothing earlier found
        self.assertIn(f"起點模型 · Starting from: {self.github.info['name']}", s.text)
        self.assertIn("檢查碼全部相符", s.text)
        self.assertIn("找到 40 段錄音與 3 段評估錄音", s.text)
        self.assertIn("訓練 36 段 × 4 ＝ 144 筆，開發集 4 段", s.text)
        self.assertIn("訓練 7 步（暖身 1 步）", s.text)
        self.assertIn("通過 OK  clean_labels.py train_mix.jsonl", s.text)
        self.assertIn("通過 OK  label_norm_r31.py dev.jsonl", s.text)
        self.assertIn("訓練資料清單已存到雲端硬碟", s.text)
        p = self.paths()
        for must in (p.hotwords_file, p.terms_file, os.path.join(p.mix_dir, "train_mix.jsonl"), p.round_file):
            self.assertTrue(os.path.exists(must), must)
        self.assertEqual(self.hub.dataset_calls, [])                     # no public training data is downloaded
        s.run(8, 9, 10, 11, 12)
        names = ch.output_names("personal")
        for key in ("ct2", "ggml_q8"):
            self.assertTrue(os.path.exists(os.path.join(p.outputs_dir, names[key])), key)
        self.assertFalse(os.path.exists(os.path.join(p.outputs_dir, names["ggml_f16"])))      # not requested
        self.assertIn("Windows", s.text)
        self.assertIn("whisper-profile personal", s.text)
        self.assertIn(names["ggml_q8"], s.text)
        self.assertEqual(self.hub.dataset_calls, [ch.CV_TEST_REPO])      # only the scoring set
        # the trainer was started on the fetched round, with the resumable flags on a Drive checkpoint directory
        cmd = s.trainer["cmd"]
        self.assertEqual(cmd[cmd.index("--base-model") + 1], os.path.join(p.base_dir, self.github.info["round"] + "-hf"))
        self.assertEqual(cmd[cmd.index("--resume") + 1], "auto")
        self.assertEqual(cmd[cmd.index("--checkpoint-dir") + 1], p.checkpoint_dir)
        self.assertEqual((cmd[cmd.index("--batch-size") + 1], cmd[cmd.index("--max-steps") + 1]), ("16", "7"))
        self.assertIn("訓練完成", s.text)
        self.assertEqual(len(self.github.downloads("model.safetensors")), 1)       # 1.6 GB, once per runtime
        self.assertNotIn(SECRET, s.text)
        for name in os.listdir(p.logs_dir):
            self.assertNotIn(SECRET, td.slurp(os.path.join(p.logs_dir, name)), name)

    def test_the_comparison_is_with_the_base_round_and_gives_advice(self):
        make_recordings(self.mine, noise=True)
        s = self.session().run(*FIRST_RUN, 8, 9, 10, 11, 12)
        p = self.paths()
        base = os.path.join(p.base_dir, self.github.info["round"] + "-ct2")
        new = os.path.join(p.outputs_dir, ch.output_names("personal")["ct2"])
        self.assertEqual(s.decoded, [(base, "cuda"), (new, "cuda")] * 4)          # own, public, noise at 0 and 5 dB
        results = ch.read_comparison(p)
        self.assertEqual(list(results), ["own", "cv", "noisy0", "noisy5"])
        for name, r in results.items():
            self.assertEqual((r["cer_a"], r["cer_b"], r["verdict"]), (100.0, 0.0, "B better"), name)
        self.assertEqual([r["fillers_removed"] for r in results.values()], [True, False, True, True])
        self.assertIn("可以改用新模型", s.text)
        self.assertNotIn("沒有量（你的資料夾裡沒有", s.text)
        self.assertNotIn(SECRET, s.text + json.dumps(results, ensure_ascii=False))

    def test_a_round_without_hf_weights_stops_the_notebook_at_step_5(self):
        self.github = FakeGitHub(hf=False)
        s = self.session().run(1, 2, 3, 4)
        with self.assertRaises(RuntimeError) as ctx:
            s.run(5)
        self.assertIn("不會改用更舊的一輪或原版 Whisper", str(ctx.exception))
        with self.assertRaises(RuntimeError):
            s.run(8)                                                  # and nothing trains without it
        self.assertFalse([c for c in s.calls if c[0] == "train"])

    def test_a_newer_round_does_not_change_a_run_that_has_started(self):
        s = self.session().run(*FIRST_RUN)
        p = self.paths()
        make_checkpoint(p.checkpoint_dir, 3)
        started = self.github.info["round"]
        finder = ch.load_skill(HERE, "newest_round")
        newer = {**finder.newest(REPO), "round": "r99"}
        real = ch.load_skill

        def load(tools, name):
            module = real(tools, name)
            if name == "newest_round":
                module.newest = lambda source: newer
            return module

        shutil.rmtree(p.work)
        with mock.patch.object(ch, "load_skill", load):
            s = self.session().run(*FIRST_RUN, 8, 9)
        self.assertIn("r99", s.text)
        self.assertIn(started + "-hf", s.trainer["cmd"][s.trainer["cmd"].index("--base-model") + 1])

    def test_a_disconnect_and_run_all_again_resumes(self):
        self.session().run(*FIRST_RUN)
        p = self.paths()
        make_checkpoint(p.checkpoint_dir, 3)                      # the trainer had saved step 3
        first_mix = ch.file_sha256(os.path.join(p.mix_dir, "train_mix.jsonl"))
        # Colab takes the runtime back: the scratch disk is gone, Drive (persist) is not
        shutil.rmtree(p.work)
        second = self.session().run(*FIRST_RUN)
        self.assertIn("在 Drive 找到上次的進度：第 3 步", second.text)
        self.assertIn("不是重頭開始", second.text)
        self.assertIn("訓練資料和上次完全相同，可以接續", second.text)
        self.assertEqual(ch.file_sha256(os.path.join(p.mix_work, "train_mix.jsonl")), first_mix)
        # the vocabulary written the first time was kept, not rewritten
        self.assertIn("沿用既有的詞彙檔", second.text)

    def test_a_mix_that_changed_after_checkpoints_exist_is_refused_before_hours_of_training(self):
        self.session().run(*FIRST_RUN)
        p = self.paths()
        make_checkpoint(p.checkpoint_dir, 3)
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
        s.gpus = [{"name": "GTX 1650", "mib": 4096}]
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
        s.run(9, 10, 11, 12)
        self.assertEqual({device for _model, device in s.decoded}, {"cpu"})
        names = ch.output_names("personal")
        self.assertTrue(os.path.isfile(os.path.join(self.paths().outputs_dir, names["ggml_q8"])))

    def test_the_smoke_test_runs_20_steps_under_its_own_name(self):
        make_recordings(self.mine, n=150)
        s = self.session().run(1, 2, 3, 5, 6, 7, SMOKE_TEST=True)
        self.assertEqual(s.ns["RUN_NAME"], "personal-smoke")
        s.run(8, SMOKE_TEST=True)
        cmd = s.trainer["cmd"]
        self.assertEqual(cmd[cmd.index("--max-steps") + 1], "20")
        self.assertEqual(cmd[cmd.index("--checkpoint-every") + 1], "10")
        self.assertEqual(cmd[cmd.index("--warmup-steps") + 1], "2")
        self.assertTrue(os.path.isdir(self.paths("personal-smoke").persist))
        self.assertFalse(os.path.exists(self.paths().persist))           # the real run's folder is untouched

    def test_without_recordings_it_stops_at_step_3(self):
        s = self.session().run(1, 2)
        with self.assertRaises(RuntimeError) as ctx:
            s.run(3, USER_RECORDINGS_DIR="")
        self.assertIn("USER_RECORDINGS_DIR", str(ctx.exception))

    def test_without_an_evaluation_set_it_stops_at_step_6(self):
        shutil.rmtree(os.path.join(self.mine, "evalset"))
        s = self.session().run(1, 2, 3)
        with self.assertRaises(RuntimeError) as ctx:
            s.run(6)
        self.assertIn("no held-out evaluation set", str(ctx.exception))

    def test_a_broken_recordings_folder_is_explained_without_echoing_labels(self):
        mine = os.path.join(self.tmp.name, "bad")
        os.makedirs(os.path.join(mine, "wav"))
        td.write_manifest(os.path.join(mine, "user_set.jsonl"), [{"audio": "gone.wav", "text": SECRET, "duration": 1.0}])
        s = self.session().run(1, 2, 3, USER_RECORDINGS_DIR=mine)
        with self.assertRaises(RuntimeError) as ctx:
            s.run(6, USER_RECORDINGS_DIR=mine)
        self.assertIn("missing from wav/", str(ctx.exception))
        self.assertNotIn(SECRET, str(ctx.exception) + s.text)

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
        self.assertIn("BATCH_SIZE=8", str(ctx.exception))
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
        s.run(8, 9, 10, 12)
        self.assertIn("還沒有比較（第 11 步）", s.text)
        names = ch.output_names("personal")
        for key in ("ggml_f16", "ggml_q8"):
            self.assertTrue(os.path.isfile(os.path.join(self.paths().outputs_dir, names[key])), key)
        with open(os.path.join(self.paths().outputs_dir, names["ggml_q8"]), "rb") as f:
            self.assertEqual(f.read(), b"ggml-q8_0")
        # a second run of step 10 finds both done and converts nothing
        self.assertNotIn("沒有要做的 ggml 轉換", s.text)
        s.run(10)
        self.assertIn("沒有要做的 ggml 轉換", s.text)

    def builds(self, s):
        return [c for c in s.calls if c[0] == "run" and c[1][0] == "cmake" and "--build" in c[1]]

    def ggml_outputs(self):
        return sorted(n for n in os.listdir(self.paths().outputs_dir) if n.startswith("ggml-"))

    def test_only_q6k(self):
        s = self.session().run(*FIRST_RUN, MAKE_GGML_Q8=False, MAKE_GGML_Q6K=True)
        s.run(8, 9, 10, 12)
        self.assertEqual(self.ggml_outputs(), ["ggml-personal-q6_k.bin"])
        with open(os.path.join(self.paths().outputs_dir, "ggml-personal-q6_k.bin"), "rb") as f:
            self.assertEqual(f.read(), b"ggml-q6_k")
        self.assertEqual(len(self.builds(s)), 1)
        self.assertIn("沒有獨立顯示卡的電腦用", s.text)
        self.assertNotIn("          有獨立顯示卡的電腦用", s.text)       # no q8_0 entry: there is no such file

    def test_all_three_ggml_files_with_one_build(self):
        s = self.session().run(*FIRST_RUN, MAKE_GGML_Q6K=True, MAKE_GGML_F16=True)
        s.run(8, 9, 10, 12)
        self.assertEqual(self.ggml_outputs(),
                         ["ggml-personal-f16.bin", "ggml-personal-q6_k.bin", "ggml-personal-q8_0.bin"])
        self.assertEqual(len(self.builds(s)), 1)
        s.run(10)
        self.assertIn("沒有要做的 ggml 轉換", s.text)
        self.assertEqual(len(self.builds(s)), 1)

    def test_q6k_ticked_after_a_finished_run_adds_only_that_file(self):
        s = self.session().run(*FIRST_RUN)
        s.run(8, 9, 10)
        shutil.rmtree(self.paths().work)                              # disconnect
        # q8_0 unticked: q6_k alone must be reason enough to make the merged model again
        s2 = self.session().run(1, 2, 3, 5, 6, 7, 9, 10, MAKE_GGML_Q8=False, MAKE_GGML_Q6K=True)
        quantized = [c[1][3] for c in s2.calls if c[0] == "run" and c[1][0].endswith("whisper-quantize")]
        self.assertEqual(quantized, ["q6_k"])

    def test_no_ggml_file_ticked(self):
        s = self.session().run(*FIRST_RUN, MAKE_GGML_Q8=False)
        s.run(8, 9, 10, 12)
        self.assertEqual(self.ggml_outputs(), [])
        self.assertEqual(self.builds(s), [])
        self.assertIn("no ggml file was produced", s.text)

    def test_step_9_after_a_reconnect_redoes_only_what_is_missing(self):
        s = self.session().run(*FIRST_RUN)
        s.run(8, 9)                                                   # CT2 done, ggml not yet
        shutil.rmtree(self.paths().work)                              # disconnect
        s2 = self.session().run(1, 2, 3, 5, 6, 7, 9, 10)
        names = ch.output_names("personal")
        self.assertTrue(os.path.isfile(os.path.join(self.paths().outputs_dir, names["ggml_q8"])))
        merges = [c for c in s2.calls if c[0] == "run" and "merge_and_convert.sh" in " ".join(c[1])]
        self.assertEqual(len(merges), 1)                              # the merge is redone because ggml needs it
        self.assertFalse(os.path.exists(os.path.join(self.paths().outputs_dir, names["ct2"] + ".part")))

    # --------------------------------------------------------------------------------------
    # #113: progress in a PRIVATE Hugging Face repo instead of Google Drive
    REPO_ID = "tester/whisper-nib-ckpt"
    HF = {"CHECKPOINT_STORE": "huggingface", "HF_CHECKPOINT_REPO": REPO_ID}
    RUN = "personal"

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
        steps = 7
        p = self.paths()
        first = self.session()
        first.trainer.update(code=1, log="Killed\n", periodic=(3,))
        first.run(*FIRST_RUN, **self.HF)
        self.assertEqual(self.hub.created, [(self.REPO_ID, True)])            # created PRIVATE
        with self.assertRaises(RuntimeError) as ctx:
            first.run(8, **self.HF)                                           # the trainer died after step 3
        self.assertIn("斷線之後", str(ctx.exception))
        # the first run's work reached the repo: the checkpoint, the mix, the vocabulary; nothing half-written
        names = self.hub_names("")
        for must in ("checkpoints/ckpt-3/trainer_state.pt", "checkpoints/ckpt-3/meta.json", "checkpoints/progress.json",
                     "mix/train_mix.jsonl", "mix/dev.jsonl", "vocab/hotwords.txt", "vocab/terms.txt"):
            self.assertIn(must, names)
        self.assertFalse([n for n in names if ".tmp" in n or n.startswith(("outputs/", "logs/", "cache/"))])
        commits_after_first_run = len(self.hub.commits)
        # the second tick of the same minute found nothing new, so it did not make a commit of its own
        step_3_commits = [c for c in self.hub.commits if any(f.endswith("ckpt-3/trainer_state.pt") for f in c[1])]
        self.assertEqual(len(step_3_commits), 1)
        self.assertNotIn(self.hub.token, first.text)
        self.assertFalse([c for c in first.calls if c[0] == "drive.mount"])

        self.disconnect()
        self.assertFalse(os.path.exists(p.persist))
        second = self.session()
        second.trainer.update(periodic=(5,))
        second.run(*FIRST_RUN, **self.HF)
        self.assertIn("在 Hugging Face 找到上次的進度：第 3 步", second.text)
        self.assertIn("不是重頭開始", second.text)
        self.assertIn(("hub_restore", self.REPO_ID), second.calls)
        self.assertIn("訓練資料和上次完全相同，可以接續", second.text)            # the mix from the hub equals the rebuilt one
        self.assertIn("沿用既有的詞彙檔", second.text)                          # the vocabulary came back from the hub too
        second.run(8, **self.HF)
        self.assertEqual(second.trainer["seen_at_start"], [3])              # the trainer found the hub's checkpoint on its disk
        cmd = second.trainer["cmd"]
        self.assertEqual(cmd[cmd.index("--resume") + 1], "auto")
        self.assertEqual(cmd[cmd.index("--checkpoint-dir") + 1], p.checkpoint_dir)
        self.assertIn("訓練完成", second.text)
        # retention is the trainer's (two newest); the repo mirrors it, so it does not grow
        kept = sorted({n.split("/")[1] for n in self.hub_names("checkpoints/ckpt-")})
        self.assertEqual(kept, sorted(["ckpt-5", f"ckpt-{steps}"]))
        self.assertIn("models/personal/final/adapter_config.json", self.hub_names("models/"))
        progress = json.loads(self.hub.repos[self.REPO_ID]["files"][f"{self.RUN}/checkpoints/progress.json"])
        self.assertEqual(progress["state"], "finished")
        self.assertTrue(self.hub.squashes)                                     # the history was squashed after old checkpoints went
        self.assertGreater(len(self.hub.commits), commits_after_first_run)

        # the results are uploaded without touching the resume state, and are not restored
        second.run(9, 10, 11, 12, **self.HF)
        outputs = self.hub_names("outputs/")
        names = ch.output_names("personal")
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
        s.trainer.update(periodic=(3,))
        s.run(*FIRST_RUN, **self.HF)
        self.hub.fail_uploads = 1                # the first upload during training fails, with the token in the error text
        s.run(8, **self.HF)
        self.assertIn("同步到 Hugging Face 失敗", s.text)
        self.assertIn("訓練完成", s.text)
        self.assertNotIn(self.hub.token, s.text)
        self.assertIn("checkpoints/ckpt-3/trainer_state.pt", self.hub_names("checkpoints/"))     # the next look copied it
        self.assertIn(f"checkpoints/ckpt-7/trainer_state.pt", self.hub_names("checkpoints/"))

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
        s.trainer.update(periodic=(3,))
        s.run(*range(1, step + 1), **form)
        self.restart(s)
        for name in ("ch", "PLATFORM", "paths", "store", "TOOLS", "RUN_NAME"):
            self.assertNotIn(name, s.ns)                      # the restart really forgot them
        s.run(*[n for n in range(step + 1, 13) if n != 4])
        return s

    def check_the_whole_chain_finished(self, s):
        names = ch.output_names("personal")
        for key in ("ct2", "ggml_q8"):
            self.assertTrue(os.path.exists(os.path.join(self.paths().outputs_dir, names[key])), key)
        self.assertIn("訓練完成", s.text)
        self.assertIn("whisper-profile personal", s.text)
        self.assertEqual(len([c for c in s.calls if c[0] == "train"]), 1)

    def test_every_cell_after_step_2_survives_a_runtime_restart_with_drive(self):
        for step in (2, 4, 5, 6, 7, 8, 9, 10, 11):
            with self.subTest(restart_after_step=step):
                self.fresh_world()
                self.check_the_whole_chain_finished(self.run_with_a_restart_after(step))

    def test_every_cell_after_step_2_survives_a_runtime_restart_with_huggingface(self):
        for step in (2, 4, 7, 8, 9, 11):
            with self.subTest(restart_after_step=step):
                self.fresh_world()
                s = self.run_with_a_restart_after(step, **self.HF)
                self.check_the_whole_chain_finished(s)
                self.assertEqual(self.hub.created, [(self.REPO_ID, True)])       # the repo was made once, not once per rebuild
                self.assertFalse([c for c in s.calls if c[0] == "drive.mount"])
                self.assertNotIn(self.hub.token, s.text)
                self.assertIn(f"outputs/{ch.output_names('personal')['ct2']}/model.bin", self.hub_names("outputs/"))

    def test_a_restart_in_the_middle_of_hf_training_resumes_from_the_files_that_survived(self):
        s = self.session()
        s.trainer.update(code=1, log="Killed\n", periodic=(3,))
        s.run(*FIRST_RUN, **self.HF)
        with self.assertRaises(RuntimeError):
            s.run(8)
        self.restart(s)                                       # the runtime restarts; the disk (and its checkpoint) stays
        s.trainer.update(code=0, periodic=())
        s.run(8)
        self.assertEqual(s.trainer["seen_at_start"], [3])
        self.assertIn("在 Hugging Face 找到上次的進度：第 3 步", s.text)
        self.assertIn("checkpoints/ckpt-3/trainer_state.pt", self.hub_names("checkpoints/"))

    def test_a_restart_without_step_2_or_3_says_which_step_to_run(self):
        s = self.session().run(1)
        self.restart(s)
        with self.assertRaises(RuntimeError) as ctx:
            s.run(5)
        self.assertIn("第 2 步", str(ctx.exception))

    def test_hf_the_drive_option_never_touches_the_hub(self):
        s = self.session()
        s.trainer.update(periodic=(3,))
        s.run(*FIRST_RUN)
        s.run(8, 9, 10, 11, 12)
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
