# Copyright 2026 Iblis Lin <iblis@apache.org>
# SPDX-License-Identifier: Apache-2.0
"""Helpers of notebooks/train_lora_colab.ipynb (#74): everything the notebook does that can be
decided WITHOUT a GPU, so that it can be unit tested (tests/test_colab_helpers.py).

Standard library only: the notebook imports this file straight after cloning the repository,
before a single package is installed, and the tests run in the application's venv.

What is here
  * platform and paths: Colab (Google Drive), Kaggle (/kaggle/working) or a local machine;
    which directory is on the fast local disk (the data) and which survives a disconnect (the
    checkpoints, the mix, the results);
  * the GPU check and its verdict;
  * the exact command lines of the data mix and of train_lora_r32.py, so the recipe lives in one
    place (the round 3.2 hyper-parameters of tools/gpu-train/pipeline_r4.sh on a REAL-speech mix:
    no BreezyVoice speech, see build_train_mix_real.py; with an optional user-recordings slot);
  * where progress is kept (#113): the default is the Google Drive folder, the least-privilege option is a
    PRIVATE Hugging Face repo reached with a fine-grained token (`FolderStore`, `HubStore`);
  * `session()` and the saved form values: every cell from step 3 on rebuilds what a runtime restart forgets (#113);
  * resume status and progress.json formatting, and `run_and_watch`, which runs the trainer and
    prints a progress line while it works;
  * integrity checks (SHA256SUMS of the hosted dataset, the layout of a user's recordings folder,
    whether the rebuilt mix equals the one the checkpoints were trained on);
  * the text that tells the user how to install the finished model in WhisperNib;
  * step 4's package fix-up: removing the preinstalled torchao that the pinned peft refuses
    (remove_old_torchao).

Nothing here prints a label or a transcript: counts and file names only.
"""
import hashlib
import importlib
import importlib.metadata
import json
import os
import re
import shutil
import subprocess
import sys
import tarfile
import time
import types

# ---------------------------------------------------------------------------------------------
# What the recipe is (round 3.2's hyper-parameters, pipeline_r4.sh, on real speech) and what it is pinned to
# ---------------------------------------------------------------------------------------------

DEFAULT_BASE_MODEL = "openai/whisper-large-v3"
# Common Voice zh-TW only (CC0): the synthetic speech of earlier rounds is not used any more
DEFAULT_DATASET_REPO = "iblislin/whisper-zhtw-train-real"
DEFAULT_REPO_URL = "https://github.com/iblislin/whisper-nib"
NTUML_REPO = "ky552/ML2021_ASR_ST"

# The versions the r3.2 / r5t training image ran with (docs/PLAN-breeze-turbo-pilot.md, P2 row:
# transformers 4.57.6, peft 0.21.0, ctranslate2 4.8.2) and the faster-whisper that
# merge_and_convert.sh loads the result with. torch is deliberately NOT pinned: Colab and Kaggle
# ship a build that matches their driver, and replacing it costs several GB and minutes.
PINNED_PACKAGES = (
    "transformers==4.57.6",
    "peft==0.21.0",
    "ctranslate2==4.8.2",
    "faster-whisper==1.2.1",
)
OTHER_PACKAGES = ("soundfile", "librosa", "pyarrow", "huggingface_hub")
# The pinned peft raises ImportError for an installed torchao older than this, instead of treating
# it as absent. Colab preinstalls an older torchao, so step 4 calls remove_old_torchao() (#74).
TORCHAO_MIN = (0, 16)

WHISPER_CPP_TAG = "v1.9.6"  # the converter the shipped r3.2 ggml files were made with (96ec4d9)
WHISPER_CPP_URL = "https://github.com/ggml-org/whisper.cpp"
OPENAI_WHISPER_URL = "https://github.com/openai/whisper"  # only for assets/mel_filters.npz

# A fingerprint field of resumable_train.COMPAT_KEYS: change any of these after the first start and
# the trainer refuses to resume, so the notebook shows them once and then leaves them alone.
RECIPE = {
    "lr": "1e-4",
    "warmup_steps": 200,
    "lora_r": 32,
    "lora_alpha": 64,
    "lora_dropout": 0.05,
    "seed": 0,
    "timestamp_fraction": 0.5,
    "prompt_fraction": 0.5,
    "dev_loss_every": 250,
    "max_steps": None,       # filled below from the size of the mix (steps_for)
}
# Common Voice zh-TW subsets of the real-speech mix, in the order the notebook passes them to
# build_train_mix_real.py (cv_extra.py makes the last two).
CV_SUBSETS = ("train", "dev-extra", "other")

# Rows of the real-speech mix (counted 2026-12-12 with cv_extra.py, docs/train-data-licences.md):
# Common Voice train, the NTUML2021 sample, the dev clips beyond the 300 loss-logging ones, and the
# unvalidated "other" clips that passed the read-back check.
MIX_ROWS = {"cv_train": 7113, "ntuml": 3000, "dev_extra": 4682, "other": 29302}
PASSES = 3.6        # round 3.2: 1,793 steps x 32 over 15,931 rows
DATASET_GB = 2.0    # size of the hosted Common Voice dataset (FLAC), measured with package_dataset.py


def steps_for(rows, passes=PASSES, batch=32):
    """Optimizer steps for `passes` passes over `rows` training rows at an effective batch of `batch`."""
    return round(passes * rows / batch)


RECIPE["max_steps"] = steps_for(sum(MIX_ROWS.values()))

SECONDS_PER_STEP = (20, 35)     # estimated for a T4 from the V100's ~11 s (16 x 2 on Breeze); not measured on a T4


def train_hours(steps, seconds=SECONDS_PER_STEP):
    """(low, high) hours for `steps` optimizer steps at the estimated seconds per step."""
    return steps * seconds[0] / 3600.0, steps * seconds[1] / 3600.0

# Round 3.2's effective batch is 32 sequences per optimizer step. 4 x 8 is the default that is
# expected to fit a 15 GB T4 with the 32-layer large-v3 decoder; it is an estimate, not a
# measurement on a T4 (the V100 runs used 16 x 2 on a different base).
EFFECTIVE_BATCH = 32
DEFAULT_BATCH_SIZE = 4
DEFAULT_GRAD_ACCUM = 8

MIN_GPU_MIB = 14000  # a 16 GB card reports 15360 (T4) or 16384 (P100); smaller will not fit


# ---------------------------------------------------------------------------------------------
# Platform and paths
# ---------------------------------------------------------------------------------------------

def detect_platform(environ=None, modules=None, isdir=os.path.isdir):
    """'colab', 'kaggle' or 'local'."""
    environ = os.environ if environ is None else environ
    modules = sys.modules if modules is None else modules
    if "google.colab" in modules or environ.get("COLAB_RELEASE_TAG") or environ.get("COLAB_GPU"):
        return "colab"
    if environ.get("KAGGLE_KERNEL_RUN_TYPE") or environ.get("KAGGLE_URL_BASE") \
            or isdir("/kaggle/working"):
        return "kaggle"
    return "local"


class Paths:
    """Every directory the notebook uses.

    `work` is the fast local disk of the runtime: the downloaded data and the merge/convert scratch.
    It is empty again after a disconnect and is rebuilt (the mix is deterministic).
    `persist` survives: Google Drive on Colab, /kaggle/working on Kaggle (until the session ends;
    see docs/colab-training.md for resuming a Kaggle run in a new session).
    """

    def __init__(self, platform, run_name, work, persist):
        self.platform = platform
        self.run_name = run_name
        self.work = work
        self.persist = persist
        self.data = os.path.join(work, "data")
        self.mix_work = os.path.join(work, "mix")
        self.merge_work = os.path.join(work, "merge")
        self.checkpoint_dir = os.path.join(persist, "checkpoints")
        self.models_dir = os.path.join(persist, "models")
        self.logs_dir = os.path.join(persist, "logs")
        self.mix_dir = os.path.join(persist, "mix")
        self.vocab_dir = os.path.join(persist, "vocab")
        self.cache_dir = os.path.join(persist, "cache")
        self.outputs_dir = os.path.join(persist, "outputs")

    @property
    def progress_file(self):
        return os.path.join(self.checkpoint_dir, "progress.json")

    @property
    def final_adapter(self):
        return os.path.join(self.models_dir, self.run_name, "final")

    @property
    def hotwords_file(self):
        return os.path.join(self.vocab_dir, "hotwords.txt")

    @property
    def terms_file(self):
        return os.path.join(self.vocab_dir, "terms.txt")

    def make_dirs(self):
        for d in (self.work, self.data, self.mix_work, self.persist, self.checkpoint_dir,
                  self.models_dir, self.logs_dir, self.mix_dir, self.vocab_dir, self.cache_dir,
                  self.outputs_dir):
            os.makedirs(d, exist_ok=True)


CHECKPOINT_STORES = ("drive", "huggingface")


def check_store_name(store):
    """CHECKPOINT_STORE of the notebook's form: 'drive' (the default) or 'huggingface' (#113)."""
    if store not in CHECKPOINT_STORES:
        raise ValueError(f"CHECKPOINT_STORE {store!r}: choose 'drive' or 'huggingface' · "
                         f"請在第 2 步的 CHECKPOINT_STORE 選 'drive' 或 'huggingface'，你填的是 {store!r}")
    return store


def plan_paths(platform, run_name, home=None, store="drive"):
    """The directories of a run. With store='huggingface' on Colab the persistent folder is NOT on
    Drive: it is on the runtime's own disk (gone after a disconnect) and `HubStore` keeps the copy."""
    if not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9._-]{0,63}", run_name or ""):
        raise ValueError(f"RUN_NAME {run_name!r}: use letters, digits, '.', '_' and '-' only "
                         "(1-64 characters, starting with a letter or digit)")
    check_store_name(store)
    home = home or os.path.expanduser("~")
    if platform == "colab" and store == "huggingface":
        return Paths(platform, run_name, "/content/work", f"/content/whisper-nib-train/{run_name}")
    if platform == "colab":
        return Paths(platform, run_name, "/content/work",
                     f"/content/drive/MyDrive/whisper-nib-train/{run_name}")
    if platform == "kaggle":
        return Paths(platform, run_name, "/kaggle/temp/work",
                     f"/kaggle/working/whisper-nib-train/{run_name}")
    return Paths(platform, run_name, os.path.join(home, "whisper-nib-work"),
                 os.path.join(home, "whisper-nib-train", run_name))


def free_gb(path):
    """Free space in GB of the filesystem holding `path` (or its nearest existing parent)."""
    p = os.path.abspath(path)
    while not os.path.exists(p) and os.path.dirname(p) != p:
        p = os.path.dirname(p)
    return shutil.disk_usage(p).free / 1e9


def restore_previous_output(previous_dir, paths, log=print):
    """Kaggle: a new session starts with an empty /kaggle/working. The previous session's saved
    output (added to the notebook as an input) holds whisper-nib-train/<run>/; copy its
    checkpoints, mix and vocabulary back so the trainer can resume. Does nothing when
    `previous_dir` is empty or `paths.checkpoint_dir` already holds checkpoints.
    Returns the number of checkpoints found afterwards."""
    if previous_dir and not list_checkpoints(paths.checkpoint_dir):
        src = os.path.join(previous_dir, "whisper-nib-train", paths.run_name)
        if not os.path.isdir(src):
            src = previous_dir
        if os.path.isdir(os.path.join(src, "checkpoints")):
            for sub in ("checkpoints", "models", "mix", "vocab", "cache"):
                s = os.path.join(src, sub)
                if os.path.isdir(s):
                    shutil.copytree(s, os.path.join(paths.persist, sub), dirs_exist_ok=True)
                    log(f"restored {sub}/ from {src}")
        else:
            log(f"{previous_dir}: no checkpoints/ folder found there; starting from step 0")
    return len(list_checkpoints(paths.checkpoint_dir))


# ---------------------------------------------------------------------------------------------
# Where progress is kept: a Drive folder (the default) or a private Hugging Face repo (#113)
# ---------------------------------------------------------------------------------------------
#
# Colab's drive.mount() always grants read/write to the WHOLE Drive. The notebook only needs a place
# that outlives a disconnect, so the least-privilege alternative is a private Hugging Face repo that a
# fine-grained token (write on that one repo, nothing else) can reach. Both stores answer the same
# three calls, so the notebook cells do not branch on which one is in use:
#
#   restore(paths)        once, before anything is written: fetch what an earlier session saved
#   sync(paths, strict)   copy the resume state (checkpoints, final adapter, mix, vocabulary) out
#   sync_outputs(paths)   copy the finished models out (no deletion on the other side)

HF_TOKEN_SECRET = "HF_TOKEN"        # the name of the Colab secret that holds the token
HF_SYNC_DIRS = ("checkpoints", "models", "mix", "vocab")     # the resume state, mirrored both ways
HF_OUTPUT_DIRS = ("outputs",)       # the results: uploaded, never deleted from the repo, never restored
# `ckpt-<step>.tmp` is a checkpoint the trainer is still writing; `progress.json.tmp` likewise
_HF_IGNORE_PATTERNS = ["*.tmp", "*.tmp/*"]

HF_TOKEN_HELP = (
    "找不到名為 HF_TOKEN 的 Hugging Face token。請照下面做，之後重新執行這一格：\n"
    "  1. 打開 https://huggingface.co/settings/tokens → 建立新的 token → 類型選「Fine-grained」。\n"
    "  2. 在「Repositories」的權限只加入你要放進度的那一個私人 repo，並給它「寫入」(write) 權限；其他權限都不要勾。\n"
    "  3. 回到 Colab：左邊欄的鑰匙圖示（Secrets）→「新增密鑰」→ 名稱填 HF_TOKEN、值貼上 token →\n"
    "     把這個密鑰的「筆記本存取權」(Notebook access) 開關打開。\n"
    "  token 只存在 Secrets 裡，不會被印出來，也不要貼進任何一格的程式碼。\n"
    "HF_TOKEN was not found. Do this, then run this cell again: (1) open https://huggingface.co/settings/tokens and "
    "create a token of type Fine-grained; (2) under Repositories add ONLY your private checkpoint repo and give it write "
    "access, nothing else; (3) in Colab open the key icon (Secrets), add a secret named HF_TOKEN with the token as its value "
    "and switch Notebook access on. The token stays in Secrets and is never printed; never paste it into a cell.")


def mask_secret(text, *secrets):
    """`text` with every given secret, and anything shaped like a Hugging Face token, replaced by ***.
    An error message from the hub library can echo a request header; this is what keeps it out of the
    notebook's output."""
    text = "" if text is None else str(text)
    for s in secrets:
        if s:
            text = text.replace(s, "***")
    return re.sub(r"hf_[A-Za-z0-9]{6,}", "***", text)


def read_hf_token(environ=None, importer=None):
    """The Hugging Face token, WITHOUT ever printing it: Colab Secrets (`google.colab.userdata`,
    name HF_TOKEN), or the environment variable of the same name when that module does not exist
    (a laptop, Kaggle). Raises RuntimeError with the bilingual how-to when it is not there."""
    environ = os.environ if environ is None else environ
    importer = importlib.import_module if importer is None else importer
    try:
        userdata = importer("google.colab.userdata")
    except ImportError:
        userdata = None
    if userdata is not None:
        try:
            token = userdata.get(HF_TOKEN_SECRET)
        except Exception as e:  # noqa: BLE001 - SecretNotFoundError, NotebookAccessError, ...
            kind = type(e).__name__
            extra = ("\n\n（Colab 回報：" + kind + "。若是 NotebookAccessError，代表密鑰存在但「筆記本存取權」沒開。 "
                     "Colab reported " + kind + "; NotebookAccessError means the secret exists but Notebook access is off.）")
            raise RuntimeError(HF_TOKEN_HELP + extra) from None
    else:
        token = environ.get(HF_TOKEN_SECRET)
    token = token.strip() if isinstance(token, str) else ""
    if not token:
        raise RuntimeError(HF_TOKEN_HELP)
    return token


def check_hf_repo_id(repo_id):
    if not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9._-]{0,95}/[A-Za-z0-9][A-Za-z0-9._-]{0,95}", (repo_id or "").strip()):
        raise ValueError(f"HF_CHECKPOINT_REPO {repo_id!r}: 請填 <你的 Hugging Face 帳號>/<repo 名稱>，例如 yourname/whisper-nib-ckpt · "
                         "write <your Hugging Face user name>/<repo name>, for example yourname/whisper-nib-ckpt")
    return repo_id.strip()


class FolderStore:
    """The default: progress lives in the persistent folder itself (Drive, /kaggle/working or the home
    directory), so there is nothing to copy."""
    name = "drive"
    label = "Drive"
    where = "雲端硬碟"

    def restore(self, paths):
        return None

    def sync(self, paths, strict=False):
        return False

    def sync_outputs(self, paths, strict=False):
        return False


class HubStore:
    """Progress in a PRIVATE Hugging Face model repo, laid out as `<RUN_NAME>/checkpoints|models|mix|vocab|outputs`
    (one repo can hold several runs). `hub` is the huggingface_hub module (resolved when first used: step 4
    may install a different version than the one Colab starts with); tests pass a fake.

    The order matters and is enforced: `restore` first, `sync` only afterwards. A sync mirrors deletions
    (the trainer keeps two checkpoints; the repo must not keep every old one), so a sync from a fresh,
    empty disk BEFORE the restore would erase the very checkpoints that make the resume possible.
    Nothing here ever prints or raises the token: errors are masked and raised `from None`."""
    name = "huggingface"
    label = "Hugging Face"
    where = "Hugging Face 的私人 repo"

    def __init__(self, repo_id, token, hub=None, log=print):
        self.repo_id = check_hf_repo_id(repo_id)
        if not token:
            raise ValueError("an empty token")
        self._token = token
        self._hub_module = hub
        self.log = log
        self._restored = False
        self._synced = {}           # (dirs, include_progress) -> the file listing the repo is known to hold

    def __repr__(self):
        return f"HubStore({self.repo_id!r})"

    @classmethod
    def from_environment(cls, repo_id, environ=None, importer=None, hub=None, log=print):
        """Read the token from Colab Secrets, make sure the repo exists AND is private, report. -> HubStore"""
        repo_id = check_hf_repo_id(repo_id)
        store = cls(repo_id, read_hf_token(environ, importer), hub=hub, log=log)
        store.ensure_private_repo()
        return store

    # --- plumbing -------------------------------------------------------------------------------
    def _hub(self):
        if self._hub_module is None:
            self._hub_module = importlib.import_module("huggingface_hub")
        return self._hub_module

    def _api(self):
        return self._hub().HfApi(token=self._token)

    def _fail(self, what_zh, what_en, error):
        """The RuntimeError for a hub failure: the exception's type and its text with the token masked."""
        detail = mask_secret(error, self._token)[:300]
        return RuntimeError(f"{what_zh}（{type(error).__name__}：{detail}）。 {what_en} ({type(error).__name__}: {detail})")

    def ensure_private_repo(self):
        api = self._api()
        try:
            api.create_repo(repo_id=self.repo_id, repo_type="model", private=True, exist_ok=True)
        except Exception as e:  # noqa: BLE001 - a token without create rights is fine when the repo exists
            try:
                api.repo_info(repo_id=self.repo_id, repo_type="model")
            except Exception:  # noqa: BLE001
                raise self._fail(
                    f"無法建立或讀取 Hugging Face repo {self.repo_id}：請確認 HF_CHECKPOINT_REPO 拼對、token 對這個 repo 有寫入權限",
                    f"Cannot create or read the repo {self.repo_id}: check HF_CHECKPOINT_REPO and that the token has write access to it", e) from None
        try:
            info = api.repo_info(repo_id=self.repo_id, repo_type="model")
        except Exception as e:  # noqa: BLE001
            raise self._fail("讀不到 repo 的資訊", "Cannot read the repo's information", e) from None
        if getattr(info, "private", None) is False:
            raise RuntimeError(
                f"Hugging Face repo {self.repo_id} 是公開的：checkpoint 與詞彙檔會被所有人看到。請到 repo 的 Settings 把它改成 Private，"
                "或換一個新的名字（這一格會建立私人 repo）。 "
                f"The repo {self.repo_id} is PUBLIC, so everyone would see your checkpoints: make it Private in the repo's "
                "Settings, or pick a new name (this cell creates a private repo).")
        self.log(f"Hugging Face 私人 repo {self.repo_id} 可以使用；token 沒有被印出。 "
                 f"The private repo {self.repo_id} is ready; the token is not printed.")
        return info

    def _check_layout(self, paths):
        if os.path.basename(paths.persist) != paths.run_name:
            raise RuntimeError(f"unexpected layout: {paths.persist} is not named after the run {paths.run_name!r}")

    # --- the three calls ------------------------------------------------------------------------
    def restore(self, paths):
        """Fetch what an earlier session saved into `paths.persist` (once, at the start, before any sync).
        Skipped when this disk already holds checkpoints (the same session, a cell run twice).
        -> the number of complete checkpoints on disk afterwards."""
        self._check_layout(paths)
        have = list_checkpoints(paths.checkpoint_dir)
        if have:
            self._restored = True
            self.log(f"這台電腦上已經有 checkpoint（最新第 {have[-1][0]} 步），不從 Hugging Face 下載。 "
                     "Checkpoints are already on this disk; nothing is downloaded.")
            return len(have)
        try:
            self._hub().snapshot_download(
                repo_id=self.repo_id, repo_type="model", local_dir=os.path.dirname(paths.persist),
                allow_patterns=[f"{paths.run_name}/{d}/*" for d in HF_SYNC_DIRS], token=self._token)
        except Exception as e:  # noqa: BLE001
            raise self._fail(
                f"從 Hugging Face repo {self.repo_id} 取回上次的進度失敗：請確認網路與 token 後重新執行這一格",
                f"Fetching the earlier progress from {self.repo_id} failed: check the network and the token, then run this cell again", e) from None
        self._restored = True
        found = list_checkpoints(paths.checkpoint_dir)
        for key in ((HF_SYNC_DIRS, False), (HF_SYNC_DIRS, True)):
            self._synced[key] = self._listing(paths, *key)
        self.log(f"已從 Hugging Face 取回 {len(found)} 個 checkpoint。 Fetched {len(found)} checkpoint(s) from Hugging Face.")
        return len(found)

    def _listing(self, paths, dirs, include_progress):
        """(relative path, size, whole-second mtime) of every settled file under `dirs`. Files the trainer
        is still writing (`*.tmp`) are not in it; progress.json changes every minute and is left out
        unless asked for, so a quiet minute does not make a commit."""
        found = []
        for d in dirs:
            for here, subdirs, files in os.walk(os.path.join(paths.persist, d)):
                subdirs[:] = [s for s in subdirs if not s.endswith(".tmp")]
                for name in files:
                    if name.endswith(".tmp") or (name == "progress.json" and not include_progress):
                        continue
                    p = os.path.join(here, name)
                    try:
                        st = os.stat(p)
                    except OSError:
                        continue
                    found.append((os.path.relpath(p, paths.persist), st.st_size, int(st.st_mtime)))
        return tuple(sorted(found))

    def _upload(self, paths, dirs, mirror, strict, include_progress):
        self._check_layout(paths)
        key = (dirs, include_progress)
        now = self._listing(paths, dirs, include_progress)
        before = self._synced.get(key)
        if now == before:
            return False
        try:
            self._api().upload_folder(
                repo_id=self.repo_id, repo_type="model", folder_path=paths.persist, path_in_repo=paths.run_name,
                allow_patterns=[f"{d}/*" for d in dirs], ignore_patterns=list(_HF_IGNORE_PATTERNS),
                delete_patterns=[f"{d}/*" for d in dirs] if mirror else None,
                commit_message=f"{paths.run_name}: {', '.join(dirs)}")
        except Exception as e:  # noqa: BLE001
            err = self._fail("同步到 Hugging Face 失敗", "Sync to Hugging Face failed", e)
            if strict:
                raise err from None
            self.log("⚠ " + str(err) + "。下一輪會再試；訓練沒有受影響。 It is tried again next round; training is not affected.")
            return False
        self._synced[key] = now
        self.log("已同步到 Hugging Face 私人 repo。 Synced to the private Hugging Face repo.")
        if mirror and before is not None and not {f[0] for f in before} <= {f[0] for f in now}:
            self._squash()
        return True

    def _squash(self):
        """Old checkpoints are deleted from the repo's files, but a git history still points at them. Squashing
        the history to one commit is what lets the Hub drop them; best effort, never fatal."""
        try:
            self._api().super_squash_history(repo_id=self.repo_id, repo_type="model")
        except Exception as e:  # noqa: BLE001
            self.log("（沒有壓縮 repo 的歷史紀錄：" + type(e).__name__ + "；舊的 checkpoint 仍佔著 repo 的儲存空間。） "
                     "(Could not squash the repo history: " + type(e).__name__ + "; old checkpoints still count against its storage.)")

    def sync(self, paths, strict=False):
        """Mirror the resume state (checkpoints, final adapter, mix, vocabulary) into the repo: new files up,
        files the trainer pruned deleted, all in ONE commit. `strict` raises on failure; otherwise a failure is a
        printed warning (a flaky minute must not kill a training that is working). -> True when it uploaded."""
        if not self._restored:
            raise RuntimeError("請先執行第 3 步（它會先從 Hugging Face 取回上次的進度，再開始同步）。 "
                               "Run step 3 first: it fetches the earlier progress before anything is synced.")
        return self._upload(paths, HF_SYNC_DIRS, mirror=True, strict=strict, include_progress=strict)

    def sync_outputs(self, paths, strict=False):
        """Upload the finished models (outputs/). Additive: nothing already in the repo is deleted."""
        return self._upload(paths, HF_OUTPUT_DIRS, mirror=False, strict=strict, include_progress=False)


# ---------------------------------------------------------------------------------------------
# Surviving a runtime restart (#113)
# ---------------------------------------------------------------------------------------------
#
# Step 4 may ask Colab to restart the runtime. A restart forgets every Python variable and keeps every file, so a cell
# from step 3 on cannot rely on what an earlier cell set. Steps 2 and 3 therefore write their form values to a small
# settings file (never the token: only the names below), and every later cell begins with `ch.session(globals())`,
# which fills in only what is MISSING from the cell namespace: PLATFORM, TOOLS, the settings, `store` and `paths`.
# On a runtime that was not restarted nothing is missing and nothing is rebuilt, so it costs nothing.

SETTING_NAMES = (
    "CHECKPOINT_STORE", "HF_CHECKPOINT_REPO",                                         # the form of step 2
    "RUN_NAME", "SMOKE_TEST", "BASE_MODEL", "MAX_STEPS", "BATCH_SIZE", "GRAD_ACCUM",   # the form of step 3
    "CHECKPOINT_EVERY", "CTC_WEIGHT", "DATASET_REPO", "USE_NTUML", "USER_RECORDINGS_DIR", "USER_COPIES",
    "MAKE_GGML_Q8", "MAKE_GGML_F16", "KAGGLE_PREVIOUS_OUTPUT", "DOWNLOAD_Q8_IN_BROWSER",
    "CAP_TOTAL",                                                                       # step 3's smoke-test cap
)


def settings_file(platform, home=None):
    """Where steps 2 and 3 keep the form values. It is on the runtime's own disk, so a disconnect (a new runtime) clears
    it, as it should: a new runtime starts again from step 1."""
    home = home or os.path.expanduser("~")
    if platform == "colab":
        return "/content/whisper-nib-settings.json"
    if platform == "kaggle":
        return "/kaggle/temp/whisper-nib-settings.json"
    return os.path.join(home, "whisper-nib-work", "settings.json")


def load_settings(platform, home=None):
    """The saved form values ({} when there are none or the file is unreadable); only names of SETTING_NAMES."""
    try:
        with open(settings_file(platform, home), encoding="utf-8") as f:
            data = json.load(f)
    except (OSError, ValueError):
        return {}
    return {k: v for k, v in data.items() if k in SETTING_NAMES} if isinstance(data, dict) else {}


def save_settings(ns, platform=None, home=None, log=print):
    """Merge the form values that exist in `ns` (the notebook's globals()) into the settings file. Nothing but the
    names of SETTING_NAMES is ever written: no token, no path to one. A file that cannot be written is a warning, not
    an error: only a runtime restart would then not be remembered. -> the file's path, or None."""
    platform = platform or ns.get("PLATFORM") or detect_platform()
    path = settings_file(platform, home)
    data = load_settings(platform, home)
    data.update({name: ns[name] for name in SETTING_NAMES if name in ns})
    try:
        os.makedirs(os.path.dirname(path), exist_ok=True)
        tmp = path + ".tmp"
        with open(tmp, "w", encoding="utf-8") as f:
            json.dump(data, f, ensure_ascii=False, indent=1)
        os.replace(tmp, path)
    except OSError as e:
        log(f"⚠ 沒辦法記住你的設定（{type(e).__name__}）：若 Colab 要你重新啟動執行階段，之後要從第 2 步重新執行。 "
            f"Could not save the settings ({type(e).__name__}): after a runtime restart, run again from step 2.")
        return None
    return path


def user_set_paths(folder):
    """(manifest, audio root) of the optional folder of the user's own recordings, or (None, None) when it is not used."""
    folder = (folder or "").strip()
    if not folder:
        return None, None
    return os.path.join(folder, "user_set.jsonl"), os.path.join(folder, "wav")


def session(ns, paths=True, log=print, isdir=os.path.isdir):
    """Make the namespace `ns` (a cell's globals()) complete again after a runtime restart. Only names that are MISSING
    are filled in, so a runtime that was not restarted is left exactly as it is:
      PLATFORM, TOOLS                  detected / located again
      the settings of SETTING_NAMES    from the file steps 2 and 3 wrote
      store                            rebuilt from CHECKPOINT_STORE (Drive is NOT mounted again; the Hugging Face token
                                       is read again, once, because that is the only place it lives); a rebuilt Hub store
                                       also restores, so that a later sync cannot erase what is in the repo
      paths                            planned again from RUN_NAME (skipped with paths=False: step 3 plans its own)
    -> SimpleNamespace(platform, tools, store, paths)"""
    platform = ns.get("PLATFORM")
    if not platform:
        platform = ns["PLATFORM"] = detect_platform()
    ns.setdefault("TOOLS", os.path.dirname(os.path.abspath(__file__)))
    for name, value in load_settings(platform).items():
        ns.setdefault(name, value)
    rebuilt = "store" not in ns
    if rebuilt:
        ns["store"] = _rebuild_store(ns, platform, log, isdir)
    if paths and "paths" not in ns:
        if "RUN_NAME" not in ns:
            raise RuntimeError("找不到第 3 步的設定（執行階段重新啟動過？）：請先執行第 3 步。 The settings of step 3 are missing "
                               "(was the runtime restarted?): run step 3 first.")
        ns["paths"] = plan_paths(platform, ns["RUN_NAME"], store=ns["CHECKPOINT_STORE"])
    if rebuilt and ns.get("paths") is not None:
        ns["store"].restore(ns["paths"])
    return types.SimpleNamespace(platform=platform, tools=ns["TOOLS"], store=ns["store"], paths=ns.get("paths"))


def _rebuild_store(ns, platform, log, isdir):
    kind = ns.get("CHECKPOINT_STORE")
    if kind is None:
        raise RuntimeError("找不到第 2 步的設定（執行階段重新啟動過？）：請先執行第 2 步，再執行第 3 步。 The settings of step 2 are "
                           "missing (was the runtime restarted?): run step 2, then step 3.")
    check_store_name(kind)
    if kind == "huggingface":
        return HubStore.from_environment(ns.get("HF_CHECKPOINT_REPO"), log=log)
    if platform == "colab" and not isdir("/content/drive/MyDrive"):
        raise RuntimeError("雲端硬碟沒有連接（執行階段重新啟動過？）：請先執行第 2 步。 Drive is not mounted: run step 2 first.")
    return FolderStore()


# ---------------------------------------------------------------------------------------------
# GPU
# ---------------------------------------------------------------------------------------------

def parse_nvidia_smi(csv_text):
    """`nvidia-smi --query-gpu=name,memory.total --format=csv,noheader,nounits` -> [{name, mib}]."""
    gpus = []
    for line in (csv_text or "").splitlines():
        parts = [p.strip() for p in line.rsplit(",", 1)]
        if len(parts) == 2 and parts[1].isdigit():
            gpus.append({"name": parts[0], "mib": int(parts[1])})
    return gpus


def query_gpus(run=subprocess.run):
    try:
        out = run(["nvidia-smi", "--query-gpu=name,memory.total", "--format=csv,noheader,nounits"],
                  capture_output=True, text=True, timeout=30)
    except (OSError, subprocess.SubprocessError):
        return []
    return parse_nvidia_smi(out.stdout) if out.returncode == 0 else []


def judge_gpu(gpus, platform="colab"):
    """-> (verdict, zh, en). verdict: 'ok' | 'low_memory' | 'none'."""
    if not gpus:
        if platform == "colab":
            how_zh = ("請從上方選單：「執行階段 → 變更執行階段類型 → 硬體加速器 → T4 GPU」，按「儲存」，"
                      "再從第一格重新執行。")
            how_en = ("Menu: Runtime -> Change runtime type -> Hardware accelerator -> T4 GPU, "
                      "Save, then run from the first cell again.")
        elif platform == "kaggle":
            how_zh = "請在右側 Settings 的 Accelerator 選 GPU T4 x2 或 GPU P100，再重新執行。"
            how_en = "In the right-hand Settings pane choose Accelerator: GPU T4 x2 or GPU P100, then run again."
        else:
            how_zh = "這台電腦沒有可用的 NVIDIA GPU（nvidia-smi 沒有回應）。"
            how_en = "This machine has no usable NVIDIA GPU (nvidia-smi did not answer)."
        return ("none",
                "沒有 GPU：無法訓練，但訓練完成後的轉檔步驟（第 9 到 11 步）仍可以執行。"
                "若還要訓練：" + how_zh +
                "若選單裡的 GPU 是灰色的，代表目前免費額度用完了：請等一天，或見 docs/colab-training.md 的「常見問題」。",
                "No GPU: training is not possible, the conversion steps (9 to 11) still are, once training has finished. "
                "To train: " + how_en +
                " If the GPU options are greyed out, the free quota is used up for now: wait a day, "
                "or see the FAQ in docs/colab-training.md.")
    best = max(gpus, key=lambda g: g["mib"])
    names = ", ".join(f"{g['name']} ({g['mib'] / 1024:.0f} GB)" for g in gpus)
    if best["mib"] < MIN_GPU_MIB:
        return ("low_memory",
                f"偵測到 {names}，但記憶體不足（至少需要約 15 GB）：large-v3 放不下，無法訓練；"
                "訓練完成後的轉檔步驟（第 9 到 11 步）仍可以執行。若還要訓練，請改用 T4 或更大的 GPU。",
                f"Found {names}, but the memory is too small (about 15 GB needed): large-v3 will not fit, so training "
                "is not possible; the conversion steps (9 to 11) still are, once training has finished. "
                "To train, use a T4 or a larger GPU.")
    return ("ok", f"已取得 GPU：{names}。可以繼續。", f"GPU found: {names}. You can continue.")


def no_gpu_gate(verdict, status_kind):
    """Whether the notebook may go on without a usable GPU (#74). The free GPU quota is for training only:
    merging and converting (steps 9 to 11) run on the CPU, so a runtime without a GPU may go on once the
    training has finished. `verdict` is judge_gpu's, `status_kind` resume_status's.
    -> None to go on, or (zh, en): why to stop."""
    if verdict == "ok" or status_kind == "finished":
        return None
    return ("這個執行階段沒有可用的 GPU，而訓練還沒完成：無法在這裡訓練。請照第 1 步的說明切換到 T4 GPU，"
            "再從第 1 步重新執行；訓練完成後，轉檔（第 9 到 11 步）就可以在沒有 GPU 的執行階段做。",
            "No usable GPU on this runtime and the training has not finished: it cannot train here. Switch to a T4 GPU "
            "as step 1 explains and run again from step 1; once training has finished, the conversion (steps 9 to 11) "
            "can run on a runtime without a GPU.")


# ---------------------------------------------------------------------------------------------
# Packages: the preinstalled torchao that the pinned peft refuses (step 4, #74)
# ---------------------------------------------------------------------------------------------

def installed_version(name):
    """The installed version of the distribution `name`, or None when it is not installed."""
    try:
        return importlib.metadata.version(name)
    except importlib.metadata.PackageNotFoundError:
        return None


def release_tuple(version):
    """'0.10.0' -> (0, 10, 0). Only the leading numeric release counts ('+cu121' and '.dev1' are
    ignored). None when the string has no numeric release at all."""
    m = re.match(r"\s*(\d+(?:\.\d+)*)", version or "")
    return tuple(int(n) for n in m.group(1).split(".")) if m else None


def remove_old_torchao(lookup=None, run=None, log=print):
    """Uninstall an installed torchao older than TORCHAO_MIN. Colab preinstalls torchao 0.10.0, and the
    pinned peft raises ImportError for it when LoRA is injected (step 8). The trainer never imports
    torchao, so removing it changes nothing else. Nothing is done when torchao is absent, at
    TORCHAO_MIN or newer, or has a version string without a numeric release.

    `lookup(name)` returns the installed version or None, and `run(argv)` returns an object with a
    `returncode`. Both default to the real ones, resolved at call time so a test can replace them.
    -> the version that was removed, or None."""
    found = (installed_version if lookup is None else lookup)("torchao")
    release = release_tuple(found)
    if release is None or release >= TORCHAO_MIN:
        return None
    minimum = ".".join(str(n) for n in TORCHAO_MIN)
    log(f"移除 torchao {found}：Colab 預設的版本太舊，peft 拒絕 {minimum} 以下的版本；"
        "訓練程式不使用 torchao，所以移除它不影響結果。 "
        f"Removing torchao {found}: Colab's preinstalled version is too old for peft (it rejects "
        f"anything below {minimum}); the trainer does not use torchao, so nothing changes.")
    runner = subprocess.run if run is None else run
    if runner([sys.executable, "-m", "pip", "uninstall", "-y", "torchao"]).returncode != 0:
        raise RuntimeError("移除 torchao 失敗，請再執行一次這一格。 Could not remove torchao: run this cell again.")
    return found


# ---------------------------------------------------------------------------------------------
# Commands
# ---------------------------------------------------------------------------------------------

def mix_command(repo_tools, paths, python="python3", user_manifest=None, user_audio_root=None,
                user_copies=1, cap_total=None, cv_subsets=CV_SUBSETS):
    """build_train_mix_real.py: the REAL rows of round 3.2's mix (no synthetic speech), with its
    sampling and label treatment, plus the extra Common Voice subsets (`cv_subsets`: train, and
    since 2026-12-12 dev-extra and other, see cv_extra.py). No label is printed.

    The builder always wants an NTUML2021 manifest; a user who skips that download gets an EMPTY
    manifest file (a valid input: the slice is then simply absent)."""
    d = paths.data
    cmd = [python, os.path.join(repo_tools, "build_train_mix_real.py"),
           "--clean-cjk-labels", "--normalise-labels",
           "--ntuml-train-manifest", os.path.join(d, "ntuml2021", "train", "manifest.jsonl"),
           "--ntuml-audio-root", os.path.join(d, "ntuml2021", "train"),
           "--ntuml-sample-n", "3000",
           "--cv-train-manifest", *[os.path.join(d, "cv-zhtw", s, "manifest.jsonl") for s in cv_subsets],
           "--dev-manifest", os.path.join(d, "cv-zhtw", "dev", "manifest.jsonl"),
           "--dev-sample-n", "300", "--seed", "0",
           "--out-mix", os.path.join(paths.mix_work, "train_mix.jsonl"),
           "--out-dev", os.path.join(paths.mix_work, "dev.jsonl"),
           "--out-summary", os.path.join(paths.mix_work, "mix_summary.json")]
    if user_manifest:
        cmd += ["--user-manifest", user_manifest, "--user-audio-root", user_audio_root,
                "--user-copies", str(int(user_copies))]
    if cap_total:
        cmd += ["--cap-total", str(int(cap_total)), "--cap-seed", "0"]
    return cmd


def train_command(repo_tools, paths, *, base_model=DEFAULT_BASE_MODEL, max_steps=RECIPE["max_steps"],
                  batch_size=DEFAULT_BATCH_SIZE, grad_accum=DEFAULT_GRAD_ACCUM,
                  checkpoint_every=100, python="python3", warmup_steps=None, ctc_weight=0.0):
    """train_lora_r32.py, round 3.2's hyper-parameters, resumable (`--resume auto`).
    `ctc_weight` > 0 adds the CTC auxiliary loss (#91); 0 leaves the command line as it always was."""
    if batch_size * grad_accum != EFFECTIVE_BATCH:
        raise ValueError(f"BATCH_SIZE x GRAD_ACCUM must be {EFFECTIVE_BATCH} (round 3.2's effective "
                         f"batch), got {batch_size} x {grad_accum} = {batch_size * grad_accum}")
    if not 0 <= ctc_weight <= 1:
        raise ValueError(f"CTC_WEIGHT must be between 0 and 1, got {ctc_weight}")
    if warmup_steps is None:
        warmup_steps = RECIPE["warmup_steps"] if max_steps >= 400 else max(1, max_steps // 10)
    ctc_args = ["--ctc-weight", f"{ctc_weight:g}", "--ctc-targets", "chars"] if ctc_weight else []
    return [python, os.path.join(repo_tools, "train_lora_r32.py"),
            "--manifests", os.path.join(paths.mix_work, "train_mix.jsonl"),
            "--dev-manifest", os.path.join(paths.mix_work, "dev.jsonl"),
            "--base-model", base_model,
            "--run-name", paths.run_name,
            "--models-dir", paths.models_dir,
            "--log-dir", paths.logs_dir,
            "--checkpoint-dir", paths.checkpoint_dir,
            "--resume", "auto",
            "--keep-checkpoints", "2",
            "--checkpoint-every", str(int(checkpoint_every)),
            "--batch-size", str(batch_size), "--grad-accum", str(grad_accum),
            "--lr", RECIPE["lr"],
            "--warmup-steps", str(warmup_steps),
            "--dev-loss-every", str(RECIPE["dev_loss_every"]),
            "--max-steps", str(int(max_steps)),
            "--lora-r", str(RECIPE["lora_r"]), "--lora-alpha", str(RECIPE["lora_alpha"]),
            "--lora-dropout", str(RECIPE["lora_dropout"]),
            "--gradient-checkpointing",
            "--seed", str(RECIPE["seed"]),
            "--timestamp-fraction", str(RECIPE["timestamp_fraction"]),
            "--prompt-fraction", str(RECIPE["prompt_fraction"]),
            "--hotwords-file", paths.hotwords_file,
            "--terms-file", paths.terms_file] + ctc_args


# ---------------------------------------------------------------------------------------------
# Checkpoints, progress
# ---------------------------------------------------------------------------------------------

_CKPT_RE = re.compile(r"^ckpt-(\d+)$")


def list_checkpoints(ckpt_dir):
    """[(step, name, reason)] ascending, by the trainer's own rule of a COMPLETE checkpoint
    (resumable_train.CheckpointManager.list_complete): a `ckpt-<step>` directory (no `.tmp`
    suffix) with a readable meta.json and a trainer_state.pt."""
    out = []
    if not os.path.isdir(ckpt_dir):
        return out
    for name in os.listdir(ckpt_dir):
        m = _CKPT_RE.match(name)
        if not m:
            continue
        p = os.path.join(ckpt_dir, name)
        try:
            with open(os.path.join(p, "meta.json"), encoding="utf-8") as f:
                meta = json.load(f)
        except (OSError, ValueError):
            continue
        if not os.path.isfile(os.path.join(p, "trainer_state.pt")):
            continue
        out.append((int(m.group(1)), name, meta.get("reason", "")))
    return sorted(out)


def read_progress(path):
    try:
        with open(path, encoding="utf-8") as f:
            data = json.load(f)
    except (OSError, ValueError):
        return None
    return data if isinstance(data, dict) else None


def resume_status(paths, where="Drive"):
    """What starting the training cell now will do. `where` names the place the progress was found
    ('Drive', or 'Hugging Face' when HubStore restored it).
    -> {'kind': 'fresh' | 'resume' | 'finished', 'step': int|None, 'zh': str, 'en': str}"""
    cks = list_checkpoints(paths.checkpoint_dir)
    prog = read_progress(paths.progress_file) or {}
    if prog.get("state") == "finished" and os.path.isdir(paths.final_adapter):
        return {"kind": "finished", "step": prog.get("step"),
                "zh": f"訓練已經完成（第 {prog.get('step')} 步），不需要再訓練；請往下執行「合併與轉換」。",
                "en": f"Training already finished (step {prog.get('step')}); skip to merge and convert."}
    if cks:
        step = cks[-1][0]
        return {"kind": "resume", "step": step,
                "zh": f"在 {where} 找到上次的進度：第 {step} 步的 checkpoint。訓練會從那裡接續，不是重頭開始。",
                "en": f"Found progress from last time: the checkpoint at step {step}. "
                      "Training will continue from there, not start over."}
    return {"kind": "fresh", "step": None,
            "zh": "沒有找到先前的 checkpoint：這是全新的一次訓練，從第 0 步開始。",
            "en": "No earlier checkpoint found: a brand-new run, starting at step 0."}


def format_duration(seconds):
    if seconds is None:
        return "?"
    seconds = int(max(0, seconds))
    h, rem = divmod(seconds, 3600)
    m = rem // 60
    return f"{h} 小時 {m} 分" if h else f"{m} 分"


def format_progress(p):
    """One readable line from a progress.json dict (see tools/gpu-train/README.md)."""
    if not p:
        return "（還沒有進度檔：訓練剛開始，載入模型與資料需要幾分鐘）"
    step, total = p.get("step"), p.get("max_steps")
    pct = f" ({100.0 * step / total:.1f}%)" if step is not None and total else ""
    parts = [f"第 {step}/{total} 步{pct}"]
    if p.get("loss") is not None:
        parts.append(f"loss {p['loss']:.3f}")
        if p.get("ce_loss") is not None and p.get("ctc_loss") is not None:
            parts[-1] += f"（CE {p['ce_loss']:.3f}、CTC {p['ctc_loss']:.3f}）"
    if p.get("state") == "finished":
        parts.append(f"已結束（{p.get('stop_reason', '?')}）")
    elif p.get("eta_s") is not None:
        parts.append(f"預計還要 {format_duration(p['eta_s'])}")
    if p.get("resumed_from_step"):
        parts.append(f"（從第 {p['resumed_from_step']} 步接續）")
    last = p.get("last_checkpoint")
    if last:
        parts.append(f"最近的 checkpoint：第 {last.get('step')} 步")
    return " | ".join(parts)


def run_and_watch(cmd, log_path, progress_path, interval=30, out=print, sleep=time.sleep,
                  popen=subprocess.Popen, env=None, clock=time.time, tick=None):
    """Run the trainer with its output going to `log_path` (appended), and every `interval`
    seconds print the progress line (only when it changed). Returns the exit code. A
    KeyboardInterrupt (the stop button) terminates the child and is re-raised.

    `tick()`, when given, runs at every look at the trainer, the last one after it exited: the
    notebook uses it to copy new checkpoints to the Hugging Face repo (#113). An exception from it
    stops the trainer too, rather than leaving it running unwatched."""
    os.makedirs(os.path.dirname(os.path.abspath(log_path)), exist_ok=True)
    last_line = None
    with open(log_path, "ab") as log:
        proc = popen(cmd, stdout=log, stderr=subprocess.STDOUT, env=env)
        try:
            while True:
                code = proc.poll()
                line = format_progress(read_progress(progress_path))
                if line != last_line:
                    out(time.strftime("%H:%M:%S", time.localtime(clock())) + "  " + line)
                    last_line = line
                if tick is not None:
                    tick()
                if code is not None:
                    return code
                sleep(interval)
        except BaseException:   # the stop button, or tick() failing: never leave the trainer running
            proc.terminate()
            try:
                proc.wait(timeout=60)
            except Exception:  # noqa: BLE001 - the child is being abandoned either way
                proc.kill()
            raise


def run_logged(cmd, log_path, cwd=None, env=None, tail=20):
    """Run a command with stdout and stderr appended to `log_path`. -> (exit code, last lines).
    The notebook uses it for the steps that print a lot (merge, conversion, build) so the cell's
    own output stays short; the full log is on Drive."""
    os.makedirs(os.path.dirname(os.path.abspath(log_path)), exist_ok=True)
    with open(log_path, "ab") as log:
        log.write(("$ " + " ".join(cmd) + "\n").encode("utf-8"))
        log.flush()
        code = subprocess.run(cmd, stdout=log, stderr=subprocess.STDOUT, cwd=cwd, env=env).returncode
    return code, log_tail(log_path, tail)


def log_tail(path, n=25):
    try:
        with open(path, "rb") as f:
            f.seek(0, os.SEEK_END)
            size = f.tell()
            f.seek(max(0, size - 20000))
            lines = f.read().decode("utf-8", "replace").splitlines()
    except OSError:
        return []
    return lines[-n:]


# ---------------------------------------------------------------------------------------------
# Integrity
# ---------------------------------------------------------------------------------------------

def file_sha256(path, chunk=1 << 20):
    h = hashlib.sha256()
    with open(path, "rb") as f:
        while True:
            b = f.read(chunk)
            if not b:
                break
            h.update(b)
    return h.hexdigest()


def verify_sha256sums(root, sums_name="SHA256SUMS"):
    """Check `root/SHA256SUMS` ("<hex>  <relative path>" per line). -> (n_ok, [problems])."""
    sums = os.path.join(root, sums_name)
    if not os.path.isfile(sums):
        return 0, [f"{sums_name} is missing in {root}"]
    ok, problems = 0, []
    with open(sums, encoding="utf-8") as f:
        for line in f:
            line = line.rstrip("\n")
            if not line:
                continue
            m = re.fullmatch(r"([0-9a-f]{64})  (.+)", line)
            if not m:
                problems.append(f"unreadable line in {sums_name}: {line[:60]!r}")
                continue
            digest, rel = m.groups()
            p = os.path.join(root, rel)
            if not os.path.isfile(p):
                problems.append(f"missing: {rel}")
            elif file_sha256(p) != digest:
                problems.append(f"checksum differs: {rel}")
            else:
                ok += 1
    return ok, problems


def check_user_set(folder, max_seconds=30.0):
    """The optional folder of the user's OWN recordings (build_train_mix_r4.py's --user-manifest):
    `user_set.jsonl` with one {"audio": "<bare wav name>", "text": ..., "duration": <s>} per
    line and the wavs in `wav/`. -> (n_rows, [problems]). Counts only: never a label."""
    manifest = os.path.join(folder, "user_set.jsonl")
    wavs = os.path.join(folder, "wav")
    if not os.path.isfile(manifest):
        return 0, [f"user_set.jsonl not found in {folder}"]
    if not os.path.isdir(wavs):
        return 0, [f"the wav/ folder not found in {folder}"]
    rows, bad, not_bare, missing, too_long = 0, 0, 0, 0, 0
    with open(manifest, encoding="utf-8") as f:
        for line in f:
            if not line.strip():
                continue
            rows += 1
            try:
                r = json.loads(line)
                audio, text, dur = r["audio"], r["text"], r["duration"]
                if not isinstance(audio, str) or not isinstance(text, str) or not text.strip() \
                        or not isinstance(dur, (int, float)) or dur <= 0:
                    raise ValueError
            except (ValueError, KeyError, TypeError):
                bad += 1
                continue
            if os.path.basename(audio) != audio:
                not_bare += 1
            elif not os.path.isfile(os.path.join(wavs, audio)):
                missing += 1
            elif dur > max_seconds:
                too_long += 1
    problems = []
    if rows == 0:
        problems.append("user_set.jsonl has no rows")
    for n, what in ((bad, "malformed rows (need audio, text, duration)"),
                    (not_bare, "rows whose audio is not a bare file name"),
                    (missing, "rows whose wav is missing from wav/"),
                    (too_long, f"rows longer than {max_seconds:.0f} s")):
        if n:
            problems.append(f"{n} {what}")
    return rows, problems


def compare_mix(persisted_dir, rebuilt_dir):
    """After a disconnect the mix is rebuilt on the fresh disk. The trainer refuses to resume when
    its sha256 differs from the one the checkpoints were made with, so say so BEFORE two hours of
    nothing. -> 'new' (nothing persisted yet) | 'same' | 'different'."""
    a = os.path.join(persisted_dir, "train_mix.jsonl")
    b = os.path.join(rebuilt_dir, "train_mix.jsonl")
    if not os.path.isfile(a):
        return "new"
    return "same" if file_sha256(a) == file_sha256(b) else "different"


def persist_mix(rebuilt_dir, persisted_dir):
    os.makedirs(persisted_dir, exist_ok=True)
    for name in ("train_mix.jsonl", "dev.jsonl", "mix_summary.json"):
        src = os.path.join(rebuilt_dir, name)
        if os.path.isfile(src):
            shutil.copy2(src, os.path.join(persisted_dir, name))


# ---------------------------------------------------------------------------------------------
# Archives (the hosted dataset's shards, the cached NTUML slice)
# ---------------------------------------------------------------------------------------------

def safe_extract(tar_path, dest):
    """Extract a tar after checking that no member escapes `dest` and that all are plain files or
    directories (a downloaded archive is untrusted data)."""
    with tarfile.open(tar_path) as t:
        members = t.getmembers()
        for m in members:
            parts = m.name.replace("\\", "/").split("/")
            if m.name.startswith("/") or ".." in parts or not (m.isfile() or m.isdir()):
                raise ValueError(f"unsafe member {m.name!r} in {tar_path}")
        try:
            t.extractall(dest, members=members, filter="data")
        except TypeError:   # Python without extraction filters: the members were checked above
            t.extractall(dest, members=members)
    return len(members)


def extract_shards(folder):
    """Extract every wav-*.tar of `folder` into `folder` once (a `.extracted` marker records it)."""
    marker = os.path.join(folder, ".extracted")
    if os.path.isfile(marker):
        return 0
    n = 0
    for name in sorted(os.listdir(folder)):
        if re.fullmatch(r"wav-\d{5}\.tar", name):
            n += safe_extract(os.path.join(folder, name), folder)
    with open(marker, "w", encoding="utf-8") as f:
        f.write(f"{n} members\n")
    return n


def pack_dir(src_dir, tar_path):
    """tar `src_dir` (members relative to it) to `tar_path`, atomically: a disconnect in the middle
    leaves no half-written cache that a later run would trust."""
    os.makedirs(os.path.dirname(os.path.abspath(tar_path)), exist_ok=True)
    tmp = tar_path + ".part"
    with tarfile.open(tmp, "w") as t:
        t.add(src_dir, arcname=".")
    os.replace(tmp, tar_path)


def dir_size_gb(path):
    total = 0
    for root, _dirs, files in os.walk(path):
        for name in files:
            try:
                total += os.path.getsize(os.path.join(root, name))
            except OSError:
                pass
    return total / 1e9


# ---------------------------------------------------------------------------------------------
# After training: names and install instructions
# ---------------------------------------------------------------------------------------------

def find_final_adapter(paths):
    """The adapter to merge: models/<run>/final, else the adapter inside a checkpoint whose reason
    is "final" (the trainer writes both; a disconnect can interrupt the copy to models/)."""
    if os.path.isfile(os.path.join(paths.final_adapter, "adapter_config.json")):
        return paths.final_adapter
    finals = [t for t in list_checkpoints(paths.checkpoint_dir) if t[2] == "final"]
    if finals:
        cand = os.path.join(paths.checkpoint_dir, finals[-1][1], "adapter")
        if os.path.isfile(os.path.join(cand, "adapter_config.json")):
            return cand
    return None


def model_slug(run_name):
    return re.sub(r"[^a-z0-9]+", "-", run_name.lower()).strip("-") or "model"


def output_names(run_name):
    """File and folder names of the results in <persist>/outputs/."""
    slug = model_slug(run_name)
    return {"ct2": f"{slug}-ct2", "ggml_f16": f"ggml-{slug}-f16.bin", "ggml_q8": f"ggml-{slug}-q8_0.bin"}


def profile_yaml(profile_name, ct2_path, base_model):
    """The same shape as profiles/whisper-turbo-zhtw-r3.2.yaml."""
    return (f"# {profile_name}: LoRA fine-tune of {base_model}, trained with notebooks/train_lora_colab.ipynb\n"
            "model_options:\n"
            "  local:\n"
            f"    model_path: {ct2_path}\n"
            "  common:\n"
            "    initial_prompt: null\n")


def install_text(paths, base_model, ct2_dir, ggml_files, store=None):
    """Bilingual instructions printed at the end of the notebook (WhisperNib on Windows uses the
    ggml file; WhisperNib on Linux uses the CTranslate2 folder through a profile). `store` is the
    HubStore when the results were uploaded to a Hugging Face repo instead of Drive (#113)."""
    slug = model_slug(paths.run_name)
    if store is not None and store.name == "huggingface":
        get_zh = (f"從 Hugging Face 私人 repo {store.repo_id} 的 {paths.run_name}/outputs/ 下載（網頁上登入後點檔案的下載鈕），"
                  "或趁這個 Colab 還連著時從下面的路徑取得")
        get_en = (f"Download from the private repo {store.repo_id}, folder {paths.run_name}/outputs/ (sign in on the web and "
                  "click the file's download button), or take it from these paths while this Colab is still connected")
    else:
        get_zh, get_en = "從 Google Drive", "from Google Drive"
    lines = [
        "=== 在 WhisperNib 裡使用這個模型 / Using the model in WhisperNib ===",
        "",
        "A. Windows（whisper.cpp 後端 / ggml 檔）",
        f"   1. {get_zh} 把下面其中一個 .bin 下載到你的電腦（q8_0 較小、較快，建議先用它）：",
        f"      Download one of these .bin files {get_en} to your PC (q8_0 is smaller and faster):",
    ]
    lines += [f"        {f}" for f in ggml_files] or ["        （本次沒有產生 ggml 檔 / no ggml file was produced）"]
    lines += [
        "   2. 複製到 / Copy it into:   %LOCALAPPDATA%\\WhisperNib\\models\\",
        "      （檔名要以 ggml- 開頭、副檔名 .bin；資料夾裡「最新的」ggml-*.bin 會被使用）",
        "      (the name must start with ggml- and end with .bin; the NEWEST ggml-*.bin there is the one used)",
        "   3. 重新啟動 WhisperNib；「狀態」頁會顯示目前使用的模型。",
        "      Restart WhisperNib; the Status page shows which model is in use.",
        "",
        "B. Linux（CTranslate2 資料夾 + profile）",
        f"   1. 把整個資料夾 / Copy the whole folder:  {ct2_dir}",
        f"      到 WhisperNib 資料夾底下的 models/{slug}-ct2/ / into models/{slug}-ct2/ of your WhisperNib folder",
        "   2. 建立 profile 檔 / Create the profile file ~/.config/whisperwriter/profiles/"
        f"{slug}.yaml:",
        "",
    ]
    lines += ["      " + ln for ln in profile_yaml(slug, f"models/{slug}-ct2", base_model).splitlines()]
    lines += ["", f"   3. 執行 / Run:   whisper-profile {slug}", "",
              "注意 / Note: 這是 large-v3（32 層 decoder），比 turbo 慢很多；沒有 GPU 的電腦會很慢。",
              "This is large-v3 (a 32-layer decoder): much slower than turbo, and slow without a GPU."]
    return "\n".join(lines)


def default_vocab(repo_tools):
    """(hotwords_text, terms_text) of the neutral example vocabulary shipped next to the scripts."""
    out = []
    for name in ("example_hotwords.txt", "example_terms.txt"):
        with open(os.path.join(repo_tools, name), encoding="utf-8") as f:
            out.append(f.read())
    return tuple(out)
