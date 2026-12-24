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
  * the base (#68): the newest recommended round's published Hugging Face weights, found and
    digest-checked by the training skill's own newest_round.py, and pinned per run (`fetch_round`);
  * the exact command lines of the personal mix (the skill's build_personal_mix.py) and of
    train_lora_r32.py: the same data, recipe and schedule as the skill's local route
    (skill/whisper-personal-training/references/training-run.md, step 6);
  * the comparison of the new model with its base round (the skill's compare_models.py) and the
    keep-or-reject advice drawn from it;
  * where progress is kept (#113): the default is the Google Drive folder, the least-privilege option is a
    PRIVATE Hugging Face repo reached with a fine-grained token (`FolderStore`, `HubStore`);
  * `session()` and the saved form values: every cell from step 3 on rebuilds what a runtime restart forgets (#113);
  * resume status and progress.json formatting, and `run_and_watch`, which runs the trainer and
    prints a progress line while it works;
  * integrity checks (the layout of the user's recordings folder and its held-out evaluation set,
    whether the rebuilt mix equals the one the checkpoints were trained on);
  * the text that tells the user how to install the finished model in WhisperNib;
  * step 4's package fix-up: removing the preinstalled torchao that the pinned peft refuses
    (remove_old_torchao).

Nothing here prints a label or a transcript: counts and file names only.
"""
import hashlib
import http.client
import importlib
import importlib.metadata
import importlib.util
import json
import os
import re
import shutil
import subprocess
import sys
import time
import types

# ---------------------------------------------------------------------------------------------
# What the recipe is (the newest round's, as the training skill runs it) and what it is pinned to
# ---------------------------------------------------------------------------------------------

DEFAULT_REPO_URL = "https://github.com/iblislin/whisper-nib"
# The training skill's scripts: the notebook imports or runs them, it has no copy of their logic (#68)
SKILL_SCRIPTS = os.path.join("skill", "whisper-personal-training", "scripts")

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
# opencc: compare_models.py applies s2twp to both sides, as the model cards do (the app's own pin)
OTHER_PACKAGES = ("soundfile", "librosa", "pyarrow", "huggingface_hub", "numpy", "opencc==1.4.2")
# The pinned peft raises ImportError for an installed torchao older than this, instead of treating
# it as absent. Colab preinstalls an older torchao, so step 4 calls remove_old_torchao() (#74).
TORCHAO_MIN = (0, 16)

WHISPER_CPP_TAG = "v1.9.6"  # the converter the shipped r3.2 ggml files were made with (96ec4d9)
WHISPER_CPP_URL = "https://github.com/ggml-org/whisper.cpp"
OPENAI_WHISPER_URL = "https://github.com/openai/whisper"  # only for assets/mel_filters.npz

# The fixed training flags: references/training-run.md step 6 of the training skill, which are the
# newest released round's own pipeline script (r7.1: pipeline_r7.sh) without the noise options (the
# base already learnt noise). tests/test_colab_helpers.py compares this list with both files.
RECIPE_FLAGS = (
    "--lr", "1e-4", "--lr-decay", "cosine",
    "--resume", "auto", "--keep-checkpoints", "2", "--keep-best-dev",
    "--lora-r", "32", "--lora-alpha", "64", "--lora-dropout", "0.1", "--weight-decay", "0.05",
    "--ctc-weight", "0.1", "--ctc-targets", "chars", "--ctc-norm", "frames",
    "--max-grad-norm", "1.0",
    "--spec-augment", "--freq-mask-param", "15", "--num-freq-masks", "2", "--time-mask-param", "50", "--num-time-masks", "2",
    "--gradient-checkpointing", "--seed", "0", "--timestamp-fraction", "0.5", "--prompt-fraction", "0.5",
)
USER_COPIES = 4     # the user's clips in the mix, as in every round that had them

# Seconds per step at 16 x 2: about 9 on a V100 (measured, the r6 round). The T4 range is an ESTIMATE
# (the V100 figure times 1.8 to 3.2); nobody measured a T4.
V100_SECONDS_PER_STEP = 9
SECONDS_PER_STEP = (16, 29)


def train_minutes(steps, seconds=SECONDS_PER_STEP):
    """(low, high) minutes for `steps` optimizer steps at the ESTIMATED seconds per step."""
    return steps * seconds[0] / 60.0, steps * seconds[1] / 60.0


# The recipe's effective batch is 32 sequences per optimizer step, run as 16 x 2 (peak 6.64 GB on a
# 16 GB V100, measured in the r6 round; not measured on a T4 or a P100).
EFFECTIVE_BATCH = 32
DEFAULT_BATCH_SIZE = 16
DEFAULT_GRAD_ACCUM = 2

MIN_GPU_MIB = 7680   # detect_gpu.py's MIN_GB (7.5): the measured peak plus some room, an estimate

# Free space the run needs, added up from file sizes (the released r7.1 files and the size of the
# adapter), not measured on a run. Kept: the results (CTranslate2 1.6 GB, q8_0 0.9 GB, optional
# q6_k 0.7 GB, optional f16 1.6 GB) and at most three checkpoints and two adapters (about 1.3 GB).
# Scratch: the base in two formats, the merged model, the CTranslate2 and ggml files.
KEEP_GB = 7
SCRATCH_GB = 12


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

    `work` is the fast local disk of the runtime: the base round and the merge/convert/compare scratch.
    It is empty again after a disconnect and is rebuilt (the mix is deterministic).
    `persist` survives: Google Drive on Colab, /kaggle/working on Kaggle (until the session ends;
    see docs/colab-training.md for resuming a Kaggle run in a new session).
    """

    def __init__(self, platform, run_name, work, persist):
        self.platform = platform
        self.run_name = run_name
        self.work = work
        self.persist = persist
        self.base_dir = os.path.join(work, "base")
        self.compare_work = os.path.join(work, "compare")
        self.mix_work = os.path.join(work, "mix")
        self.merge_work = os.path.join(work, "merge")
        self.checkpoint_dir = os.path.join(persist, "checkpoints")
        self.models_dir = os.path.join(persist, "models")
        self.logs_dir = os.path.join(persist, "logs")
        self.mix_dir = os.path.join(persist, "mix")
        self.vocab_dir = os.path.join(persist, "vocab")
        self.outputs_dir = os.path.join(persist, "outputs")

    @property
    def progress_file(self):
        return os.path.join(self.checkpoint_dir, "progress.json")

    @property
    def round_file(self):
        """Which round this run is based on. In mix/, so every place that keeps the mix keeps it too."""
        return os.path.join(self.mix_dir, "base_round.json")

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
        for d in (self.work, self.base_dir, self.mix_work, self.persist, self.checkpoint_dir,
                  self.models_dir, self.logs_dir, self.mix_dir, self.vocab_dir, self.outputs_dir):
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
            for sub in ("checkpoints", "models", "mix", "vocab"):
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
    "RUN_NAME", "SMOKE_TEST", "BATCH_SIZE", "GRAD_ACCUM", "USER_RECORDINGS_DIR",       # the form of step 3
    "MAKE_GGML_Q8", "MAKE_GGML_Q6K", "MAKE_GGML_F16", "KAGGLE_PREVIOUS_OUTPUT", "DOWNLOAD_GGML_IN_BROWSER",
)

# A settings file written by an earlier copy of the notebook: its names that changed (#313), and the form values it
# does not have yet (their form defaults).
RENAMED_SETTINGS = {"DOWNLOAD_Q8_IN_BROWSER": "DOWNLOAD_GGML_IN_BROWSER"}
ADDED_SETTINGS = {"MAKE_GGML_Q6K": False, "DOWNLOAD_GGML_IN_BROWSER": False}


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
    """The saved form values ({} when there are none or the file is unreadable); only names of SETTING_NAMES.
    A value saved under an old name (RENAMED_SETTINGS) is returned under the new one."""
    try:
        with open(settings_file(platform, home), encoding="utf-8") as f:
            data = json.load(f)
    except (OSError, ValueError):
        return {}
    if not isinstance(data, dict):
        return {}
    for old, new in RENAMED_SETTINGS.items():
        if old in data:
            data.setdefault(new, data[old])
    return {k: v for k, v in data.items() if k in SETTING_NAMES}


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
    """(manifest, audio root) of the folder of the user's own recordings, or (None, None) when it is not set."""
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
    if "RUN_NAME" in ns:                # step 3 has run, perhaps in an earlier copy of the notebook
        for name, value in ADDED_SETTINGS.items():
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
                "沒有 GPU：無法訓練，但訓練完成後的轉檔步驟（第 9 到 12 步）仍可以執行。"
                "若還要訓練：" + how_zh +
                "若選單裡的 GPU 是灰色的，代表目前免費額度用完了：請等一天，或見 docs/colab-training.md 的「常見問題」。",
                "No GPU: training is not possible, the conversion steps (9 to 12) still are, once training has finished. "
                "To train: " + how_en +
                " If the GPU options are greyed out, the free quota is used up for now: wait a day, "
                "or see the FAQ in docs/colab-training.md.")
    best = max(gpus, key=lambda g: g["mib"])
    names = ", ".join(f"{g['name']} ({g['mib'] / 1024:.0f} GB)" for g in gpus)
    if best["mib"] < MIN_GPU_MIB:
        return ("low_memory",
                f"偵測到 {names}，但記憶體不足（估計至少需要 7.5 GB），無法訓練；"
                "訓練完成後的轉檔步驟（第 9 到 12 步）仍可以執行。若還要訓練，請改用 T4 或更大的 GPU。",
                f"Found {names}, but the memory is too small (an estimated 7.5 GB is needed), so training "
                "is not possible; the conversion steps (9 to 12) still are, once training has finished. "
                "To train, use a T4 or a larger GPU.")
    return ("ok", f"已取得 GPU：{names}。可以繼續。", f"GPU found: {names}. You can continue.")


def no_gpu_gate(verdict, status_kind):
    """Whether the notebook may go on without a usable GPU (#74). The free GPU quota is for training only:
    merging and converting (steps 9 to 12) run on the CPU, so a runtime without a GPU may go on once the
    training has finished. `verdict` is judge_gpu's, `status_kind` resume_status's.
    -> None to go on, or (zh, en): why to stop."""
    if verdict == "ok" or status_kind == "finished":
        return None
    return ("這個執行階段沒有可用的 GPU，而訓練還沒完成：無法在這裡訓練。請照第 1 步的說明切換到 T4 GPU，"
            "再從第 1 步重新執行；訓練完成後，轉檔（第 9 到 12 步）就可以在沒有 GPU 的執行階段做。",
            "No usable GPU on this runtime and the training has not finished: it cannot train here. Switch to a T4 GPU "
            "as step 1 explains and run again from step 1; once training has finished, the conversion (steps 9 to 12) "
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

def repo_root(repo_tools):
    """The repository's root, given its tools/gpu-train."""
    return os.path.dirname(os.path.dirname(os.path.abspath(repo_tools)))


def skill_script(repo_tools, name):
    return os.path.join(repo_tools, SKILL_SCRIPTS, name + ".py")


def load_skill(repo_tools, name):
    """A script of the training skill as a module (standard library only, like this file)."""
    spec = importlib.util.spec_from_file_location("personal_training_" + name, skill_script(repo_tools, name))
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


# --- the base: the newest recommended round (#68) ----------------------------------------------

ROUND_FIELDS = ("round", "key", "name", "tag", "prefix", "hf_prefix")


def training_started(paths):
    """Whether this run already has an adapter that belongs to one particular base."""
    return bool(list_checkpoints(paths.checkpoint_dir)) or find_final_adapter(paths) is not None


def base_round(repo_tools, paths, log=print):
    """Which round this run is based on: the newest recommended one of the app's model list
    (newest_round.newest), written to `paths.round_file` when the run starts. A LoRA only fits the
    weights it was trained on, so a run that has started KEEPS its round when a newer one is
    published in between (a new RUN_NAME starts on the newer one). -> newest_round's info dict"""
    finder = load_skill(repo_tools, "newest_round")
    try:
        newest = finder.newest(repo_root(repo_tools))
    except finder.RoundError as exc:
        raise RuntimeError(f"找不到最新一輪的模型：{exc}。 Cannot find the newest model round: {exc}.") from None
    if training_started(paths):
        try:
            with open(paths.round_file, encoding="utf-8") as f:
                pinned = json.load(f)
        except (OSError, ValueError):
            pinned = None
        if not isinstance(pinned, dict) or not all(isinstance(pinned.get(k), str) for k in ROUND_FIELDS):
            raise RuntimeError("這個 RUN_NAME 已有訓練進度，但沒有記錄起點是哪一輪模型（可能是舊版 notebook 訓練的，起點不同）。"
                               "請在第 3 步用新的 RUN_NAME 重新開始。 This RUN_NAME has training progress but no record of the round it "
                               "started from (an older notebook, with another base?): choose a new RUN_NAME in step 3.")
        if pinned["round"] != newest["round"]:
            log(f"這次訓練從 {pinned['round']} 開始，會用同一輪做完；現在最新的是 {newest['round']}，想改用它請換新的 RUN_NAME。 "
                f"This run started from {pinned['round']} and keeps it; the newest round is now {newest['round']}: use a new "
                "RUN_NAME to start from that one.")
        return pinned
    os.makedirs(os.path.dirname(paths.round_file), exist_ok=True)
    tmp = paths.round_file + ".tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(newest, f)
    os.replace(tmp, paths.round_file)
    return newest


def fetch_round(repo_tools, paths, kind="hf", log=print):
    """The files of the run's base round on this disk, downloaded once: `kind` "hf" is what the
    training starts from, "ct2" what the result is compared with. newest_round.fetch checks every
    file against the release's SHA256SUMS.txt. There is no fallback: a round without these files
    stops the notebook. -> (info, folder)"""
    info = base_round(repo_tools, paths, log)
    finder = load_skill(repo_tools, "newest_round")
    folder = os.path.join(paths.base_dir, f"{info['round']}-{kind}")
    verified = folder + ".verified"        # written after the last file, so a broken download is not taken for a whole one
    if os.path.isfile(verified) and os.path.isfile(os.path.join(folder, finder.WEIGHTS[kind])):
        return info, folder
    log(f"下載 {info['name']}（{kind}，約 1.6 GB）並核對 SHA-256 … Downloading {info['name']} and checking its SHA-256 ...")
    try:
        names = finder.fetch(info, folder, kind)
    except finder.RoundError as exc:
        raise RuntimeError(f"無法使用最新一輪模型 {info['round']}，在這裡停止（不會改用更舊的一輪或原版 Whisper）：{exc}。"
                           "請到 GitHub issue 回報。 "
                           f"The newest round {info['round']} cannot be used, so the notebook stops here (it never falls back to "
                           f"an older round or to a stock model): {exc}. Please report it in a GitHub issue.") from None
    except (OSError, http.client.HTTPException, ValueError) as exc:     # HTTPError and URLError are OSErrors
        raise RuntimeError(f"從 GitHub 下載 {info['round']} 失敗（{type(exc).__name__}：{exc}）。請過幾分鐘再執行一次這一格；"
                           "403 或 429 代表 GitHub 暫時限制了這個網路位址的查詢次數，請等一小時。 "
                           f"Downloading {info['round']} from GitHub failed ({type(exc).__name__}: {exc}). Run this cell again in a "
                           "few minutes; 403 or 429 means GitHub's rate limit for this address: wait an hour.") from None
    with open(verified, "w", encoding="utf-8") as f:
        f.write("\n".join(names) + "\n")
    log(f"{len(names)} 個檔案的檢查碼全部相符。 All {len(names)} checksums match.")
    return info, folder


# --- the mix and its schedule ---------------------------------------------------------------------

NUMBERS_FILE = "numbers.json"
NUMBER_NAMES = ("clips", "train_clips", "dev_clips", "copies", "rows", "steps", "warmup", "ctc_warmup", "every")


def mix_command(repo_tools, paths, user_manifest, user_audio_root, python="python3"):
    """build_personal_mix.py of the training skill: the user's clips and nothing else, a tenth held
    out as the dev set, the rest USER_COPIES times. It prints counts, never a label."""
    return [python, skill_script(repo_tools, "build_personal_mix"),
            "--release", repo_root(repo_tools),
            "--user-manifest", user_manifest, "--audio-root", user_audio_root,
            "--copies", str(USER_COPIES),
            "--out-mix", os.path.join(paths.mix_work, "train_mix.jsonl"),
            "--out-dev", os.path.join(paths.mix_work, "dev.jsonl")]


def parse_numbers(lines):
    """The key=value words build_personal_mix.py prints -> {name: int}; the last run in the log wins."""
    numbers = {}
    for line in lines:
        for key, value in re.findall(r"\b([a-z_]+)=(\d+)\b", line):
            if key in NUMBER_NAMES:
                numbers[key] = int(value)
    missing = [n for n in NUMBER_NAMES if n not in numbers]
    if missing:
        raise RuntimeError(f"build_personal_mix.py did not print: {', '.join(missing)}")
    return numbers


def smoke_numbers(numbers):
    """At most 20 steps, to test the whole chain; the warm-ups are cut the way build_personal_mix.py cuts them."""
    steps = min(20, numbers["steps"])
    return dict(numbers, steps=steps, warmup=max(1, steps // 10), ctc_warmup=max(1, steps // 10), every=max(1, steps // 2))


def save_numbers(paths, numbers):
    with open(os.path.join(paths.mix_work, NUMBERS_FILE), "w", encoding="utf-8") as f:
        json.dump(numbers, f)


def read_numbers(paths):
    try:
        with open(os.path.join(paths.mix_work, NUMBERS_FILE), encoding="utf-8") as f:
            return json.load(f)
    except (OSError, ValueError):
        raise RuntimeError("找不到訓練資料：請先執行第 5 到 7 步。 The training data is missing: run steps 5 to 7 first.") from None


def check_batch(batch_size, grad_accum):
    if batch_size * grad_accum != EFFECTIVE_BATCH:
        raise ValueError(f"BATCH_SIZE x GRAD_ACCUM must be {EFFECTIVE_BATCH} (the recipe's effective "
                         f"batch), got {batch_size} x {grad_accum} = {batch_size * grad_accum}")


def train_command(repo_tools, paths, base_model, numbers, *, batch_size=DEFAULT_BATCH_SIZE,
                  grad_accum=DEFAULT_GRAD_ACCUM, python="python3"):
    """train_lora_r32.py as the training skill runs it: the recipe's flags, the schedule of the
    personal mix (`numbers`) and `base_model`, the folder fetch_round() returned. Resumable."""
    check_batch(batch_size, grad_accum)
    return [python, os.path.join(repo_tools, "train_lora_r32.py"),
            "--manifests", os.path.join(paths.mix_work, "train_mix.jsonl"),
            "--dev-manifest", os.path.join(paths.mix_work, "dev.jsonl"),
            "--base-model", base_model,
            "--run-name", paths.run_name,
            "--models-dir", paths.models_dir,
            "--log-dir", paths.logs_dir,
            "--checkpoint-dir", paths.checkpoint_dir,
            "--batch-size", str(batch_size), "--grad-accum", str(grad_accum),
            "--max-steps", str(numbers["steps"]),
            "--warmup-steps", str(numbers["warmup"]), "--ctc-warmup-steps", str(numbers["ctc_warmup"]),
            "--dev-loss-every", str(numbers["every"]), "--checkpoint-every", str(numbers["every"]),
            "--hotwords-file", paths.hotwords_file,
            "--terms-file", paths.terms_file, *RECIPE_FLAGS]


def merge_command(repo_tools, paths, base_model, merged, ct2):
    """merge_and_convert.sh with the adapter of the lowest dev loss, as the local route merges it."""
    return ["bash", os.path.join(repo_tools, "merge_and_convert.sh"), "--best-dev", paths.checkpoint_dir,
            merged, ct2, base_model]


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


def check_user_set(folder, max_seconds=30.0):
    """The folder of the user's OWN recordings (what build_personal_mix.py reads):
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


def user_minutes(folder):
    """Minutes of audio in user_set.jsonl (its `duration` fields; check_user_set has checked them)."""
    with open(os.path.join(folder, "user_set.jsonl"), encoding="utf-8") as f:
        return sum(json.loads(line)["duration"] for line in f if line.strip()) / 60.0


def data_advice(minutes, repo_tools):
    """(zh, en): the training skill's reading of the amount of data (check_data.py's reference points)."""
    cd = load_skill(repo_tools, "check_data")
    if minutes < cd.TOO_LITTLE_MINUTES:
        return (f"{minutes:.0f} 分鐘：太少。{cd.R4_MINUTES} 分鐘以下沒有量過，重複幾分鐘的錄音大多只是讓模型背下那些句子。",
                f"{minutes:.0f} minutes: too little. Nothing below {cd.R4_MINUTES} minutes was measured.")
    if minutes < cd.R4_MINUTES:
        return (f"{minutes:.0f} 分鐘：偏少，可能有幫助，但有多少幫助沒有量過（量過的最少是 {cd.R4_MINUTES} 分鐘，只有一位說話者）。",
                f"{minutes:.0f} minutes: borderline; it may help, how much was not measured.")
    return (f"{minutes:.0f} 分鐘：足夠（量過的參考點是一位說話者的 {cd.R4_MINUTES} 分鐘；那是一個人的結果，不是保證）。",
            f"{minutes:.0f} minutes: enough (the reference point is one speaker's {cd.R4_MINUTES} minutes, not a guarantee).")


def check_eval_set(folder, repo_tools):
    """The held-out evaluation set `folder`/evalset/ (evalset.jsonl and its WAV files, as the app
    records it). Without one nobody can tell whether the new model is better, so, as in the training
    skill, it is required, and no clip may be in both sets, by name or by audio.
    -> (n_clips, [problems]). Counts only."""
    cd = load_skill(repo_tools, "check_data")
    evalset = os.path.join(folder, "evalset")
    if not os.path.isfile(os.path.join(evalset, "evalset.jsonl")):
        return 0, [f"no held-out evaluation set: evalset/evalset.jsonl not found in {folder}"]
    clips, names, hashes = cd.read_eval_set(evalset)
    n = sum(os.path.isfile(os.path.join(evalset, wav)) for wav, text in clips if text)
    problems = [] if n else ["the evaluation set has no usable clip"]
    with open(os.path.join(folder, "user_set.jsonl"), encoding="utf-8") as f:
        wavs = {json.loads(line)["audio"] for line in f if line.strip()}
    shared = sum(w in names or file_sha256(os.path.join(folder, "wav", w)) in hashes for w in wavs)
    if shared:
        problems.append(f"{shared} training clips are also in the evaluation set: remove them from user_set.jsonl")
    return n, problems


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
    for name in ("train_mix.jsonl", "dev.jsonl", NUMBERS_FILE):
        src = os.path.join(rebuilt_dir, name)
        if os.path.isfile(src):
            shutil.copy2(src, os.path.join(persisted_dir, name))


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
# Keep or reject: the new model against its base round (the training skill's step 6)
# ---------------------------------------------------------------------------------------------

CV_TEST_REPO = "fsicoli/common_voice_17_0"     # the public check set: CC0, scored only, never trained on
CV_TEST_FILES = ("audio/zh-TW/test/*", "transcript/zh-TW/test.tsv")
NOISE_FILE = "noise.wav"                       # optional, in the user's folder: background noise without speech
NOISE_LEVELS = (0, 5)                          # dB
COMPARISON_FILE = "comparison.json"


def compare_with_base(repo_tools, paths, user_dir, base_ct2, new_ct2, device, python="python3", log=print):
    """Decode the user's evaluation set, 300 public clips and (when `user_dir`/noise.wav is there)
    noisy copies of the evaluation set with both models, and score them in pairs. All of it is
    compare_models.py; the manifests and transcripts stay on the scratch disk, only numbers are
    kept (outputs/comparison.json). -> {set: score}, A = the base round, B = the new model"""
    script, root, work = skill_script(repo_tools, "compare_models"), repo_root(repo_tools), paths.compare_work
    shutil.rmtree(work, ignore_errors=True)
    os.makedirs(work, mode=0o700)

    def run(*args):
        code, tail = run_logged([python, script, *args], os.path.join(paths.logs_dir, "compare.log"), tail=12)
        if code != 0:
            raise RuntimeError("比較失敗（完整紀錄：logs/compare.log）。 The comparison failed:\n" + "\n".join(tail))
        return tail

    def at(name):
        return os.path.join(work, name)

    run("evalset-manifest", "--recordings", user_dir, "--out", at("own.jsonl"))
    cv = at("cv17-test")
    try:
        importlib.import_module("huggingface_hub").snapshot_download(
            repo_id=CV_TEST_REPO, repo_type="dataset", local_dir=cv, allow_patterns=list(CV_TEST_FILES))
    except Exception as e:  # noqa: BLE001 - every failure of the hub library means the same here
        raise RuntimeError(f"下載公開測試集失敗（{type(e).__name__}）：請確認網路後再執行一次這一格。 "
                           f"Downloading the public test set failed ({type(e).__name__}): run this cell again.") from None
    tar_dir = os.path.join(cv, "audio", "zh-TW", "test")
    tars = sorted(os.path.join(tar_dir, n) for n in os.listdir(tar_dir) if n.endswith(".tar"))
    run("cv-test-manifest", "--tsv", os.path.join(cv, "transcript", "zh-TW", "test.tsv"), "--tar", *tars,
        "--audio-dir", at("cv-test"), "--out", at("cv.jsonl"))
    sets = ["own", "cv"]
    noise = os.path.join(user_dir, NOISE_FILE)
    if os.path.isfile(noise):
        for db in NOISE_LEVELS:
            run("noisy-manifest", "--manifest", at("own.jsonl"), "--noise", noise, "--snr", str(db), "--release", root,
                "--audio-dir", at(f"own-noisy{db}"), "--out", at(f"noisy{db}.jsonl"))
            sets.append(f"noisy{db}")
    results = {}
    for name in sets:
        for side, model in (("a", base_ct2), ("b", new_ct2)):
            log(f"  {name}: {'起點模型 base' if side == 'a' else '新模型 new'} …")
            run("decode", "--model", model, "--manifest", at(name + ".jsonl"), "--out", at(f"{name}-{side}.jsonl"),
                "--device", device)
        fillers = [] if name == "cv" else ["--fillers"]        # the user's own speech: filler words removed
        tail = run("score", "--manifest", at(name + ".jsonl"), "--hyps-a", at(name + "-a.jsonl"),
                   "--hyps-b", at(name + "-b.jsonl"), "--src", os.path.join(root, "src"), *fillers)
        results[name] = json.loads([line for line in tail if line.startswith("{")][-1])
    with open(os.path.join(paths.outputs_dir, COMPARISON_FILE), "w", encoding="utf-8") as f:
        json.dump(results, f, indent=1)
    return results


def read_comparison(paths):
    """The numbers of step 11, or None when it has not run."""
    return read_progress(os.path.join(paths.outputs_dir, COMPARISON_FILE))


def judge_comparison(results):
    """The training skill's advice (SKILL.md step 6) from the scores of compare_with_base.
    -> {'keep': 'new' | 'base', 'zh': [lines], 'en': [lines]}. The user decides; this only advises."""
    own, cv = results["own"], results["cv"]
    noisy = [results[k] for k in results if k.startswith("noisy")]
    worse_in_noise = [r["diff"] for r in noisy if r["verdict"] == "B WORSE"]
    keep, zh, en = "new", [], []
    if own["verdict"] != "B better":
        keep = "base"
        zh.append("你自己的評估集沒有證實變好：建議保留起點那一輪的模型。")
        en.append("Your own evaluation set shows no proven improvement: keep the round you started from.")
    elif worse_in_noise and -own["diff"] < max(worse_in_noise):
        keep = "base"
        zh.append("你自己的評估集變好了，但在噪音裡退步得更多：建議保留起點那一輪的模型。")
        en.append("Your own set improved, but it lost more in noise than it gained: keep the round you started from.")
    else:
        zh.append("你自己的評估集變好了：可以改用新模型。")
        en.append("Your own evaluation set improved: the new model is worth using.")
    if cv["verdict"] == "B WORSE":
        zh.append("公開測試集變差了：新模型更貼近你，但對一般語音比較不準。")
        en.append("The public set got WORSE: the new model is more personal and less general.")
    if worse_in_noise:
        zh.append("噪音裡變差了：新模型比較不耐背景噪音。")
        en.append("Noisy speech got WORSE: the new model is less robust to background noise.")
    if not noisy:
        zh.append(f"噪音下的表現沒有量（你的資料夾裡沒有 {NOISE_FILE}）。")
        en.append(f"Noisy speech was NOT measured (no {NOISE_FILE} in your folder).")
    zh.append("「no proven difference」是看不出差異，不是證明沒有退步：評估集只有幾十段，只看得出大的差別。")
    en.append("'no proven difference' is not proof of no loss: with a few dozen clips only a large loss shows.")
    return {"keep": keep, "zh": zh, "en": en}


def format_comparison(results):
    """One line per set: both error rates, the difference, its 95 % interval and the verdict."""
    names = {"own": "你的評估集 own", "cv": "公開測試集 public"}
    lines = []
    for key, r in results.items():
        name = names.get(key) or f"你的評估集＋噪音 own + noise {key[len('noisy'):]} dB"
        lines.append(f"{name}（{r['clips']}）: CER {r['cer_a']:.2f} % → {r['cer_b']:.2f} %, {r['diff']:+.2f} "
                     f"[{r['ci95'][0]:+.2f}, {r['ci95'][1]:+.2f}], {r['verdict']}")
    return lines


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
    return {"ct2": f"{slug}-ct2", "ggml_f16": f"ggml-{slug}-f16.bin", "ggml_q8": f"ggml-{slug}-q8_0.bin",
            "ggml_q6k": f"ggml-{slug}-q6_k.bin"}


# The ggml files of output_names, in the order they are listed.
GGML_KEYS = ("ggml_q8", "ggml_q6k", "ggml_f16")
QUANT_TYPES = {"ggml_q8": "q8_0", "ggml_q6k": "q6_k"}    # what whisper-quantize makes from the f16 file

# For whom each file is, by the end of its name (install_text).
_GGML_WHOM = (
    ("-q8_0.bin", "有獨立顯示卡的電腦用（約 0.9 GB）。", "For a computer with a graphics card (about 0.9 GB)."),
    ("-q6_k.bin", "沒有獨立顯示卡的電腦用（約 0.7 GB）：用處理器比較快，準確度目前量不出差別。",
     "For a computer without a graphics card (about 0.7 GB): faster on the processor, accuracy as good as far as we could measure."),
    ("-f16.bin", "比較大（約 1.6 GB），比較精確。", "Larger (about 1.6 GB), more precise."),
)


def profile_yaml(profile_name, ct2_path, base_model):
    """The same shape as profiles/whisper-turbo-zhtw-r3.2.yaml."""
    return (f"# {profile_name}: LoRA fine-tune of {base_model}, trained with notebooks/train_lora_colab.ipynb\n"
            "model_options:\n"
            "  local:\n"
            f"    model_path: {ct2_path}\n"
            "  common:\n"
            "    initial_prompt: null\n")


def install_text(paths, base_model, ct2_dir, ggml_files, store=None):
    """Bilingual instructions printed at the end of the notebook (the Windows app and the Linux AppImage use a
    ggml file; a Linux source install with faster-whisper uses the CTranslate2 folder through a profile). `store` is the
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
        "A. Windows 版與 Linux AppImage（whisper.cpp / ggml 檔） · Windows app and Linux AppImage",
        f"   1. {get_zh} 下載一個 .bin 到你的電腦。",
        f"      Download one .bin file {get_en} to your PC.",
    ]
    for f in ggml_files:
        lines.append(f"        {f}")
        for suffix, zh, en in _GGML_WHOM:
            if f.endswith(suffix):
                lines += [f"          {zh}", f"          {en}"]
    if not ggml_files:
        lines.append("        （本次沒有產生 ggml 檔 / no ggml file was produced）")
    lines += [
        "   2. 複製到模型資料夾 / Copy it into the models folder:",
        "        Windows:        %LOCALAPPDATA%\\WhisperNib\\models\\",
        "        Linux AppImage: ~/.config/WhisperNib-AppImage/models/",
        "      檔名要以 ggml- 開頭、副檔名 .bin。資料夾裡「最新的」ggml-*.bin 會被使用。",
        "      The name must start with ggml- and end with .bin; the NEWEST ggml-*.bin there is the one used.",
        "      資料夾裡放了兩個檔案時，自己選一個：打開「設定 › 模型」，在「模型路徑」按「瀏覽」，再按「套用」。",
        "      With two files there, choose one yourself: Settings > Model, Browse at Model path, then Apply.",
        "   3. 重新啟動 WhisperNib；「狀態」頁會顯示目前使用的模型。",
        "      Restart WhisperNib; the Status page shows which model is in use.",
        "",
        "B. Linux 原始碼安裝，用 faster-whisper（CTranslate2 資料夾 + profile） · Linux source install with faster-whisper",
        "   faster-whisper 將在 0.5.0 移除。改用 whisper.cpp 的人，在「模型路徑」選 A 的 ggml 檔。",
        "   faster-whisper goes away in 0.5.0; with whisper.cpp, choose a ggml file of A at Model path.",
        f"   1. 把整個資料夾 / Copy the whole folder:  {ct2_dir}",
        f"      到 WhisperNib 資料夾底下的 models/{slug}-ct2/ / into models/{slug}-ct2/ of your WhisperNib folder",
        "   2. 建立 profile 檔 / Create the profile file ~/.config/whisperwriter/profiles/"
        f"{slug}.yaml:",
        "",
    ]
    lines += ["      " + ln for ln in profile_yaml(slug, f"models/{slug}-ct2", base_model).splitlines()]
    lines += ["", f"   3. 執行 / Run:   whisper-profile {slug}", "",
              "注意 / Note: 架構和起點那一輪相同（whisper-large-v3-turbo，4 層 decoder），同一種格式的檔案大小也一樣。",
              "要換回原本的模型：ggml 檔就移出模型資料夾，或把「模型路徑」改回原本的值，再重新啟動。profile 就執行 whisper-profile none。",
              "Same architecture (whisper-large-v3-turbo, a 4-layer decoder) as the round it started from, and the same file size in "
              "the same format. To go back: move the ggml file out of the models folder, or set Model path back, and restart; "
              "with the profile run whisper-profile none.",
              "這個模型可能記住你說過的句子，請不要公開。 It may have memorised sentences you said: do not publish it."]
    return "\n".join(lines)


def default_vocab(repo_tools):
    """(hotwords_text, terms_text) of the neutral example vocabulary shipped next to the scripts."""
    out = []
    for name in ("example_hotwords.txt", "example_terms.txt"):
        with open(os.path.join(repo_tools, name), encoding="utf-8") as f:
            out.append(f.read())
    return tuple(out)
