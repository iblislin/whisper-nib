#!/usr/bin/env python3
# Copyright 2026 Iblis Lin <iblis@apache.org>
# SPDX-License-Identifier: Apache-2.0
"""Generate notebooks/train_lora_colab.ipynb (#74) from the cell texts below.

    build_colab_notebook.py            write the notebook
    build_colab_notebook.py --check    exit 1 when the committed notebook differs from this source

The notebook is a generated file: a hand-edited .ipynb would drift from the tested helpers
(tools/gpu-train/colab_helpers.py), and a notebook's JSON (escaped newlines, cell ids) is a poor
thing to review. Edit the cells HERE, then regenerate; tests/test_colab_notebook.py fails when the
two disagree. Standard library only.

Each cell is explained for a person who has never used Colab: Traditional Chinese (Taiwan) first,
English second. The code cells are short and call colab_helpers for everything that can be
decided without a GPU.
"""
import argparse
import json
import os
import sys
import textwrap

HERE = os.path.dirname(os.path.abspath(__file__))
REPO = os.path.dirname(os.path.dirname(HERE))
NOTEBOOK = os.path.join(REPO, "notebooks", "train_lora_colab.ipynb")

COLAB_URL = "https://colab.research.google.com/github/iblislin/whisper-nib/blob/main/notebooks/train_lora_colab.ipynb"
BADGE = f"[![Open In Colab](https://colab.research.google.com/assets/colab-badge.svg)]({COLAB_URL})"

sys.path.insert(0, HERE)
import colab_helpers as ch  # noqa: E402

# The numbers that follow from the schedule are computed, never typed: they are replaced in every cell
# text (a @@NAME@@ token), so the notebook cannot disagree with colab_helpers and the training skill.
_MIX = ch.load_skill(HERE, "build_personal_mix")


def _example_steps(clips):
    """The steps a run on `clips` labelled clips gets (the sizes of the project's r4 and r6 rounds)."""
    train = clips - max(1, round(_MIX.DEV_SHARE * clips))
    return _MIX.schedule(train * ch.USER_COPIES)[0]


_SMALL, _LARGE = _example_steps(312), _example_steps(846)
SUBS = {
    "@@STEPS_SMALL@@": str(_SMALL), "@@STEPS_LARGE@@": str(_LARGE),
    "@@MIN_LO@@": f"{ch.train_minutes(_SMALL)[0]:.0f}", "@@MIN_HI@@": f"{ch.train_minutes(_LARGE)[1]:.0f}",
    "@@SEC_LO@@": str(ch.SECONDS_PER_STEP[0]), "@@SEC_HI@@": str(ch.SECONDS_PER_STEP[1]),
    "@@V100_SEC@@": str(ch.V100_SECONDS_PER_STEP),
    "@@COPIES@@": str(ch.USER_COPIES), "@@PASSES@@": str(_MIX.PASSES), "@@MIN_CLIPS@@": str(_MIX.MIN_CLIPS),
    "@@KEEP_GB@@": str(ch.KEEP_GB),
    "@@BATCH@@": str(ch.DEFAULT_BATCH_SIZE), "@@ACCUM@@": str(ch.DEFAULT_GRAD_ACCUM),
    "@@NOISE@@": ch.NOISE_FILE,
    "@@REPO_DIR@@": "/tmp/whisper-nib",         # where step 1 clones the repository; every later cell finds colab_helpers there
}

# The first lines of every code cell from step 3 on (#113). Step 4 may make Colab restart the runtime, which forgets every
# Python variable but keeps the files, so a cell cannot rely on what an earlier cell set: it imports colab_helpers again
# and `ch.session(globals())` fills in only what is missing (the platform, the saved settings of steps 2 and 3, the
# store, the paths). Nothing is mounted or downloaded again.
BOOT = '''\
import sys
if "@@REPO_DIR@@/tools/gpu-train" not in sys.path:     # a restarted runtime has forgotten step 1's import
    sys.path.insert(0, "@@REPO_DIR@@/tools/gpu-train")
try:
    import colab_helpers as ch
except ImportError:
    raise RuntimeError("找不到程式碼：請先執行第 1 步。 The code is missing: run step 1 first.")
ch.session(globals()%s)      # after a runtime restart: rebuilds PLATFORM, TOOLS, the settings, store and paths
'''

CELLS = []


def _sub(text):
    for token, value in SUBS.items():
        text = text.replace(token, value)
    assert "@@" not in text, "an unreplaced @@TOKEN@@ in a cell text"
    return text


def md(text):
    CELLS.append(("markdown", _sub(textwrap.dedent(text).strip("\n"))))


def code(text, boot=None):
    """A code cell. `boot` puts BOOT under the `#@title` line: True for a cell that works on the run's paths, "nopaths" for
    step 3, which plans the paths itself from its own form."""
    body = textwrap.dedent(text).strip("\n")
    if boot:
        title, _, rest = body.partition("\n")
        assert title.startswith("#@title"), title
        body = title + "\n" + (BOOT % (", paths=False" if boot == "nopaths" else "")).rstrip("\n") + "\n" + rest
    CELLS.append(("code", _sub(body)))


# =============================================================================================
md(f"""
# 在 Colab 用自己的錄音微調 WhisperNib 的模型 · Fine-tune WhisperNib's newest model on your own recordings

{BADGE}

**這份 notebook 做什麼。** 它從 WhisperNib **最新一輪的建議模型**出發（執行時從專案的模型清單查出是哪一輪，並下載那一輪公開的
權重），用 LoRA 在**你自己標註過的錄音**上再微調一次，讓模型更習慣你的聲音與用詞；然後把結果轉成 WhisperNib 能用的兩種格式
（ggml 與 CTranslate2），並和起點那一輪比較，告訴你值不值得換。訓練資料只有你的錄音，**沒有合成語音**，也不再下載公開語音：
起點的模型已經學過了（它的資料與授權見 [`docs/train-data-licences.md`](https://github.com/iblislin/whisper-nib/blob/main/docs/train-data-licences.md)）。
你**不需要**會寫程式，也**不需要**用過 Colab：照著每一格上面的說明，從上往下按「執行」就好。

**What this does.** It starts from the **newest recommended round** of WhisperNib's own model (looked up when the notebook runs), and
fine-tunes that round's published weights with LoRA on **your own labelled recordings**, so that it fits your voice and words
better. It converts the result to the two formats WhisperNib reads (CTranslate2 and ggml) and compares it with the round it started
from, so you can see whether to keep it. Your recordings are the only training data; no synthetic speech and no public speech is
added (the round already learnt it). You do not need to program or to know Colab: read the note above each cell and run the cells
from top to bottom.

> **隱私：先看這一段。** 用這份 notebook 就是**把你的錄音和文字上傳到 Google（Colab 與雲端硬碟）或 Kaggle**。不想這樣，請改用 WhisperNib
> 「修正」頁的訓練 skill，在你自己的電腦或主機上訓練，錄音不會離開你的機器。完整說明在下面的「隱私」一段。
> *Privacy first: using this notebook UPLOADS your recordings and their text to Google (Colab and Drive) or Kaggle. If you do not want
> that, use the training skill on WhisperNib's Correction page and train on your own machine.*

**打開與儲存副本 · Opening and saving a copy.** 按上面的「Open in Colab」徽章就會在 Colab 開啟。**建議馬上存一份自己的：**
選單 **「檔案 → 在雲端硬碟中儲存副本」**（*File → Save a copy in Drive*），之後從你自己的雲端硬碟打開那份副本，
你填好的設定才會被保留；直接用 GitHub 連結打開的這份，關掉後你的修改不會留下。
*Click the badge to open it in Colab. Then save your own copy right away (File → Save a copy in Drive) and work from that
copy, so your settings are kept; changes made in the copy opened straight from GitHub are not saved.*

## 你需要什麼 · What you need

1. **一個 Google 帳號。** 免費版就夠，不需要另外申請或付費。 *A Google account; the free tier is enough.*
2. **你自己標註過的錄音**，加上一份另外錄的**評估集**（第 6 步說明怎麼準備）。參考點：約 40 分鐘的標註錄音，讓一位說話者自己的字元錯誤率從
   5.98 % 降到 4.07 %（那是專案的 r4，一個人的結果，配方也不同，不是保證）。 *Your own labelled recordings and a separately recorded
   evaluation set (step 6). Reference point: about 40 minutes of labelled speech helped one speaker; not a guarantee.*
3. **雲端硬碟約 @@KEEP_GB@@ GB 的空間**（由檔案大小估計；免費帳號有 15 GB）：存訓練進度與成果。**不想讓 Colab 讀寫你的整個雲端硬碟？** 第 2 步可以改存到
   你自己的 Hugging Face 私人 repo（token 只給那一個 repo 的權限），見第 2 步。 *About @@KEEP_GB@@ GB free on Google Drive (estimated from file sizes).
   If you do not want Colab to have your whole Drive, step 2 can keep progress in your own private Hugging Face repo instead.*
4. **時間。** 訓練的步數由你的錄音量決定：312 段約 @@STEPS_SMALL@@ 步，846 段約 @@STEPS_LARGE@@ 步。在 T4 上我們**估計**每步 @@SEC_LO@@ 到 @@SEC_HI@@ 秒，也就是約 @@MIN_LO@@ 到 @@MIN_HI@@ 分鐘
   （由 V100 實測的每步約 @@V100_SEC@@ 秒推估，**沒有在 T4 上量過**）。免費版的 GPU 可能被中斷；**中斷後會自動從上次的進度接續**（看下面的「斷線之後」）。
   *The number of steps follows from how much you recorded: about @@STEPS_SMALL@@ for 312 clips, @@STEPS_LARGE@@ for 846. ESTIMATED at @@SEC_LO@@ to @@SEC_HI@@ s per step on a T4, so about
   @@MIN_LO@@ to @@MIN_HI@@ minutes; extrapolated from a V100, never measured on a T4. A disconnect resumes where it stopped.*
5. **瀏覽器的這個分頁要一直開著**，電腦不要睡眠。 *Keep this browser tab open and the computer awake.*

## 全部步驟與大約時間 · The steps and how long each takes

時間都是估計，沒有在 Colab 上量過。 *All times are estimates; none was measured on Colab.*

| 步驟 Step | 做什麼 What | 約多久 About |
|---|---|---|
| 1 | 切換到 GPU、檢查真的拿到 GPU *get a GPU and check it* | 1 分鐘 |
| 2 | 選擇進度存哪裡、並連接 *choose where progress is kept, and connect* | 1 分鐘（雲端硬碟要按幾個允許） |
| 3 | 填設定、看有沒有上次的進度 *settings, look for earlier progress* | 幾秒 |
| 4 | 安裝需要的套件 *install packages* | 3 到 5 分鐘 |
| 5 | 下載最新一輪的模型 *download the newest round* | 幾分鐘 |
| 6 | 檢查你的錄音與評估集 *check your recordings and evaluation set* | 幾秒到幾分鐘 |
| 7 | 準備詞彙、組出訓練資料 *vocabulary and the training mix* | 幾秒 |
| 8 | **訓練** *train* | **約 @@MIN_LO@@ 到 @@MIN_HI@@ 分鐘（看錄音量，可分次）** |
| 9 | 合併並轉成 CTranslate2 *merge and convert to CTranslate2* | 約 5 到 15 分鐘 |
| 10 | 轉成 ggml *convert to ggml* | 約 5 到 15 分鐘 |
| 11 | 和起點那一輪比較 *compare with the round it started from* | 沒有估計；沒有 GPU 會慢很多 |
| 12 | 取得成果、在 WhisperNib 裡安裝 *get the files, install in WhisperNib* | 幾分鐘 |

> **第一次用，可以先跑一次「煙霧測試」**：在第 3 步把 `SMOKE_TEST` 打勾，最多只訓練 20 步，確認每一格都通，再把它取消勾選做正式訓練
> （煙霧測試用自己的資料夾 `<RUN_NAME>-smoke`，不會動到正式的進度；它的模型不要拿來用）。
> *First time? Tick `SMOKE_TEST` in step 3: at most 20 training steps, to see that every cell works, in a folder of its own
> (`<RUN_NAME>-smoke`). Do not use its model. Then untick it for the real run.*

## 斷線之後怎麼辦 · After a disconnect

免費版的 Colab 在你離開太久（閒置）、或連續使用滿約 12 小時、或用量超過額度時，會把你的「執行階段」收回去。
收回之後**電腦上暫存的檔案全部消失，但存在雲端硬碟的進度不會**。你要做的只有：

1. 重新打開這個 notebook（從 GitHub 的連結、或你的雲端硬碟裡的副本）。
2. 選單 **「執行階段 → 全部執行」**（快捷鍵 `Ctrl+F9`；Mac 是 `Cmd+F9`）。
3. 第 2 步會再跳出「連接 Google 雲端硬碟」的視窗，按允許（若你在第 2 步選的是 Hugging Face：不會跳視窗，token 從 Colab 的 Secrets 讀）。
4. 到第 8 步會看到一行「在 Drive 找到上次的進度：第 N 步的 checkpoint，訓練會從那裡接續，不是重頭開始」，然後繼續。
   最多損失兩個 checkpoint 之間的步數（約全部步數的八分之一）。

這段期間就算專案發佈了更新的一輪，**已經開始的訓練仍然用原本那一輪做完**（LoRA 只適用於它訓練時的那份權重）；想改用新的一輪，請換新的 `RUN_NAME`。

*Colab takes your runtime back when you are idle for long, after about 12 hours of use, or when the quota is used up.
Files on the temporary disk are gone, but progress saved on Drive is not. Re-open the notebook, choose
Runtime → Run all (Ctrl+F9), allow Drive again (with the Hugging Face option there is nothing to allow: the token is read from
Secrets), and step 8 prints "Found progress from last time ... continue from there". At most about an eighth of the steps is lost.
A run that has started keeps the round it started from, even when a newer one is published meanwhile: a new RUN_NAME starts from the newer one.*

```
示意：重新連線後第 8 步的第一行 · What step 8 prints after you come back
在 Drive 找到上次的進度：第 36 步的 checkpoint。訓練會從那裡接續，不是重頭開始。
Found progress from last time: the checkpoint at step 36. Training will continue from there, not start over.
```

在 Kaggle 上：Kaggle 沒有雲端硬碟，進度存在 `/kaggle/working`；session 結束後要把上次的輸出加為這個 notebook 的 Input，
並在第 3 步填 `KAGGLE_PREVIOUS_OUTPUT`。細節見 [`docs/colab-training.md`](https://github.com/iblislin/whisper-nib/blob/main/docs/colab-training.md)。

**隱私 · Privacy.** 你的錄音和文字會上傳到 **Google**（你的雲端硬碟與這個 Colab 執行階段）或 **Kaggle**；第 2 步選 Hugging Face 的話，訓練資料清單
（**含你的標註文字**，不含聲音）和 checkpoint 也會存進你的 Hugging Face **私人** repo。notebook 不會把它們送到其他地方，也不會印出任何一句文字。
訓練出來的模型可能「記住」錄音裡的字句，所以**請不要公開發佈**這個模型。用完之後請刪掉上傳的錄音資料夾（最後一格有清理的說明）。
*Your recordings and their text are uploaded to Google (your Drive and this Colab runtime) or to Kaggle. With the Hugging Face option of
step 2 the training list, which holds the TEXT of your labels but no audio, and the checkpoints also go to your private Hugging Face repo. They are
sent nowhere else, and no sentence is ever printed. A model trained on private recordings can memorise phrases from them, so do not publish it.
Delete the uploaded folder when you are done.*
""")

# =============================================================================================
md(r"""
## 第 1 步 · 切換到 GPU，並檢查真的拿到了 · Step 1: switch to a GPU and check you got one

Colab 預設是沒有 GPU 的電腦，訓練在它上面跑不完。請先切換：

1. 選單 **「執行階段」→「變更執行階段類型」**（*Runtime → Change runtime type*）。
2. 在「硬體加速器」選 **「T4 GPU」**（*Hardware accelerator → T4 GPU*），按 **「儲存」**。
3. 切換會重新啟動執行階段，所以**請在做其他事之前先做這步**。

然後按下面這一格左邊的 ▶（*Run*）。第一次按時，Colab 可能問你「這個 notebook 不是 Google 撰寫的」——這是正常的，
按「仍要執行」。這一格會下載本專案的程式碼（幾秒）並檢查 GPU；成功的話會印出「已取得 GPU」。

**沒拿到 GPU 怎麼辦？** 如果選單裡的 T4 是灰色、或這一格說沒有偵測到 GPU：代表免費額度暫時用完了。請等幾小時到一天再試，
或改用 Kaggle（每週有一份免費的 GPU 時數），見 [`docs/colab-training.md`](https://github.com/iblislin/whisper-nib/blob/main/docs/colab-training.md) 的「常見問題」。

**訓練已經完成了？那就不需要 GPU。** 只有第 8 步的訓練需要 GPU；第 9 到 12 步（合併、轉成 CTranslate2 與 ggml、比較）在沒有 GPU 的
執行階段也能跑，所以訓練完成後，**請把執行階段改成 CPU 再做轉檔**（這個 notebook 預設要 T4，所以要自己切換：選單 **「執行階段」→「變更執行階段類型」**，
硬體加速器選 **「CPU」**，按「儲存」），把免費的 GPU 額度留給訓練。沒有 GPU 時這一格會說
「沒有 GPU：無法訓練，但訓練完成後的轉檔步驟仍可以執行」並繼續；第 3 步看到訓練已完成就讓你往下做，還沒完成就停下來。

*Colab starts without a GPU. Runtime → Change runtime type → Hardware accelerator → T4 GPU → Save (this restarts the
runtime, so do it first), then run the cell below. Colab may warn that the notebook was not authored by Google;
choose "Run anyway". If T4 is greyed out or no GPU is found, the free quota is used up for now: try again in a few
hours, or use Kaggle (see the FAQ). Once training has finished you do not need a GPU: only step 8 does, and steps 9 to 12
(merge, CTranslate2, ggml, compare) run on a CPU runtime, which keeps the free GPU quota for training. This notebook asks for a T4
by default, so switch yourself: Runtime → Change runtime type → Hardware accelerator → CPU → Save. Without a GPU this
cell says so and goes on; step 3 lets a finished training go on and stops an unfinished one.*
""")

code(r'''
#@title 1. 取得程式碼並檢查 GPU · Get the code and check the GPU
REPO_URL = "https://github.com/iblislin/whisper-nib"  #@param {type:"string"}
REPO_REF = "main"  #@param {type:"string"}

import os, subprocess, sys

REPO_DIR = "@@REPO_DIR@@"
if not os.path.isdir(REPO_DIR):
    subprocess.run(["git", "clone", "--depth", "1", "--branch", REPO_REF, REPO_URL, REPO_DIR], check=True)
TOOLS = os.path.join(REPO_DIR, "tools", "gpu-train")
sys.path.insert(0, TOOLS)
import colab_helpers as ch

PLATFORM = ch.detect_platform()
verdict, zh, en = ch.judge_gpu(ch.query_gpus(), PLATFORM)
print(zh)
print(en)
if verdict != "ok":      # no refusal here (#74): step 3 stops the run unless training has already finished
    print("→ 繼續執行沒關係：第 3 步會查看訓練進度，訓練還沒完成時才停下來。 "
          "Going on is fine: step 3 looks at the progress and stops unless training has finished.")
''')

# =============================================================================================
md(r"""
## 第 2 步 · 選擇進度存哪裡，並連接 · Step 2: choose where progress is kept, and connect

**為什麼需要？** Colab 的電腦是暫時的：斷線後它上面的檔案全部消失。訓練進度（checkpoint）和組好的訓練資料清單（含你的標註文字）
必須放在**斷線後還在的地方**，這樣才能接續。你有兩個選擇（下面這一格的 `CHECKPOINT_STORE`）：

| 選項 | 做法 | 取捨 |
|---|---|---|
| `drive`（預設） | 連接你的 Google 雲端硬碟，進度與成果放在 `我的雲端硬碟/whisper-nib-train/<你的 RUN_NAME>/`。 | 最簡單。**但 Colab 的授權一定是整個雲端硬碟的讀寫，沒辦法只限一個資料夾**；這個 notebook 只動上面那個資料夾，這是它的行為，不是 Google 替你設的限制。 |
| `huggingface` | 不連接雲端硬碟。進度存在你自己的 Hugging Face **私人 repo**，用一個**只對那一個 repo 有寫入權限**的 token 存取。 | 權限最小。要先在 Hugging Face 做一次設定（見下），資料夾 `logs/` 不會備份，你的錄音資料夾也要每次重新上傳。 |

**選 `huggingface` 要先做：**
1. 到 <https://huggingface.co/new> 建立一個**私人**（Private）的 model repo，例如 `你的帳號/whisper-nib-ckpt`（這一格也會在它不存在時建立私人 repo，但只對有「建立 repo」權限的 token 有效，所以建議先自己建）。
2. 到 <https://huggingface.co/settings/tokens> 建立 **Fine-grained** token：在 Repositories 只加入上面那一個 repo、給寫入權限，其他權限都不要勾。
3. 在 Colab 左邊欄的鑰匙圖示（**Secrets**）新增名為 `HF_TOKEN` 的密鑰、貼上 token，並打開「筆記本存取權」。token 不會被印出來，也不要貼進任何一格。
4. 在下面這一格把 `CHECKPOINT_STORE` 選成 `huggingface`、`HF_CHECKPOINT_REPO` 填成你的 repo，再按 ▶。

**另一個更簡單的緩解辦法：** 用一個只拿來訓練的 Google 帳號，不要用放了你個人資料的主帳號；訓練完成後到
<https://myaccount.google.com/permissions> 移除 Colab 對雲端硬碟的存取。完整比較見 [`docs/colab-training.md`](https://github.com/iblislin/whisper-nib/blob/main/docs/colab-training.md)。

**選 `drive` 時按下 ▶ 之後會看到什麼：**
1. 跳出一個視窗「允許這個筆記本存取你 Google 雲端硬碟中的檔案嗎？」（英文：*Permit this notebook to access your Google Drive files?*）→ 按 **「連線到 Google 雲端硬碟」**。
2. 選擇你的 Google 帳號 →（Google 會列出要給的權限）→ 按 **「允許」/「繼續」**。
3. 格子下方印出 `Mounted at /content/drive` 就成功了。

*Why: the Colab machine is temporary, so the training progress (checkpoints) and the mix list must be kept somewhere that survives a
disconnect. Two choices (`CHECKPOINT_STORE` in the cell below). `drive` (the default): mount your Google Drive; progress and results
go to `My Drive/whisper-nib-train/<RUN_NAME>/`. Simplest, but Colab's grant is read/write on the WHOLE Drive and cannot be limited to one
folder; the notebook itself only touches that folder. `huggingface`: Drive is not mounted; progress goes to your own PRIVATE Hugging
Face repo through a fine-grained token that can write to that one repo only. Setup: create a private model repo; create a
Fine-grained token with write access to just that repo; add it in Colab Secrets (key icon) as `HF_TOKEN` with Notebook access on;
choose `huggingface` and fill in `HF_CHECKPOINT_REPO` below. The token is never printed. The simplest mitigation of all: use a
Google account that is only for training, and remove Colab's Drive access afterwards at myaccount.google.com/permissions. For
`drive`: in the pop-up choose "Connect to Google Drive", pick your account and allow; `Mounted at /content/drive` means it worked.*
""")

code(r'''
#@title 2. 選擇進度存哪裡，並連接 · Choose where progress is kept, and connect
CHECKPOINT_STORE = "drive"  #@param ["drive", "huggingface"]
HF_CHECKPOINT_REPO = ""  #@param {type:"string"}

ch.check_store_name(CHECKPOINT_STORE)
if CHECKPOINT_STORE == "huggingface":
    store = ch.HubStore.from_environment(HF_CHECKPOINT_REPO)     # reads the Colab secret inside the helper; nothing here sees or prints it
    print("不連接雲端硬碟；進度存在 Hugging Face 私人 repo。 Drive is not mounted; progress goes to the private Hugging Face repo.")
elif PLATFORM == "colab":
    from google.colab import drive
    drive.mount("/content/drive")
    if not os.path.isdir("/content/drive/MyDrive"):
        raise RuntimeError("沒有連接到雲端硬碟：請再執行一次這一格，並在跳出的視窗按「允許」。 Drive is not mounted: run this cell again and allow access.")
    print("雲端硬碟已連接。 Drive is connected.")
    store = ch.FolderStore()
elif PLATFORM == "kaggle":
    print("Kaggle：進度存在 /kaggle/working（不需要雲端硬碟）。 Kaggle keeps progress in /kaggle/working.")
    store = ch.FolderStore()
else:
    print("本機執行：進度存在你的家目錄。 Running locally: progress goes to your home directory.")
    store = ch.FolderStore()
ch.save_settings(globals())      # the two form values above, for the cells that must run again after a runtime restart
''')

# =============================================================================================
md(r"""
## 第 3 步 · 設定，並看有沒有上次的進度 · Step 3: settings, and look for earlier progress

**一定要填的只有 `USER_RECORDINGS_DIR`**：你的錄音資料夾在 Colab 裡的路徑（資料夾的內容見第 6 步的說明，請先準備好、上傳到雲端硬碟）。其他欄位都有預設值：

| 欄位 | 意思 |
|---|---|
| `RUN_NAME` | 這次訓練的名字，也是雲端硬碟裡的資料夾名。**同一次訓練斷線後重來，請用同一個名字**，才會接續；想重頭開始就換一個新名字。 |
| `USER_RECORDINGS_DIR` | **必填。** 你的錄音資料夾，例如 `/content/drive/MyDrive/my-recordings`。 |
| `SMOKE_TEST` | 打勾＝最多只訓練 20 步來測試整條路。測完請取消勾選。 |
| `BATCH_SIZE` × `GRAD_ACCUM` | 每步的樣本數必須是 32（16×2、8×4、4×8…）。預設 @@BATCH@@×@@ACCUM@@ 是專案訓練時用的，在 V100 上量到的尖峰是 6.64 GB；在 T4 上沒有量過。**若第 8 步說記憶體不足，改成 8×4。** 開始訓練之後再改這兩個，會被拒絕接續（見常見問題）。 |
| `MAKE_GGML_Q8` / `MAKE_GGML_Q6K` / `MAKE_GGML_F16` | 要做哪些 ggml 檔（Windows 版與 Linux AppImage 用），三個可以任意組合。<br>`q8_0`（約 0.9 GB）：有獨立顯示卡的電腦用。<br>`q6_k`（約 0.7 GB）：沒有獨立顯示卡的電腦用。用處理器比較快，準確度目前量不出差別。<br>`f16`（約 1.6 GB）：比較精確。<br>*Which ggml files to make (for the Windows app and the Linux AppImage), in any combination. q8_0: for a computer with a graphics card. q6_k: for one without; faster on the processor, accuracy as good as far as we could measure. f16: more precise.* |
| `KAGGLE_PREVIOUS_OUTPUT` | 只有 Kaggle 的第二次以後才需要，見上面的說明。 |

起點的模型、步數、暖身步數、學習率都**沒有欄位**：起點永遠是最新的建議模型，其餘由你的錄音量依固定的規則算出（第 7 步會印出來），和在自己電腦上訓練的 skill 完全相同。
這些數字是起始值，**沒有人在個人訓練上量過哪一組最好**。

*Only `USER_RECORDINGS_DIR` must be filled in: the folder with your recordings as a path in Colab (step 6 says what goes into it; prepare and
upload it first). `RUN_NAME` names the run and its Drive folder: after a disconnect use the SAME name to resume, a NEW name to start over.
`BATCH_SIZE` x `GRAD_ACCUM` must be 32; the default @@BATCH@@ x @@ACCUM@@ is the project's own (6.64 GB peak measured on a V100, not measured on a T4); use 8 x 4 if
step 8 reports out-of-memory. Changing them after training has started makes the trainer refuse to resume. There is no field for the base model, the steps or
the learning rate: the base is always the newest recommended round, and the rest follows from the amount of your data by the same rules as the
training skill's local route. Those are starting values that nobody has measured on a personal run.*

這一格也會印出：雲端硬碟與暫存硬碟剩多少空間，以及**有沒有找到上次的進度**。
*It also prints the free space and whether earlier progress was found.*
""")

code(r'''
#@title 3. 設定 · Settings
RUN_NAME = "personal"  #@param {type:"string"}
USER_RECORDINGS_DIR = ""  #@param {type:"string"}
SMOKE_TEST = False  #@param {type:"boolean"}
BATCH_SIZE = @@BATCH@@  #@param {type:"integer"}
GRAD_ACCUM = @@ACCUM@@  #@param {type:"integer"}
MAKE_GGML_Q8 = True  #@param {type:"boolean"}
MAKE_GGML_Q6K = False  #@param {type:"boolean"}
MAKE_GGML_F16 = False  #@param {type:"boolean"}
KAGGLE_PREVIOUS_OUTPUT = ""  #@param {type:"string"}
DOWNLOAD_GGML_IN_BROWSER = False  #@param {type:"boolean"}

if SMOKE_TEST:
    RUN_NAME = RUN_NAME if RUN_NAME.endswith("-smoke") else RUN_NAME + "-smoke"
    print("煙霧測試：最多只訓練 20 步，做出來的模型不要拿來用。 Smoke test: at most 20 steps; do not use its model.")
ch.save_settings(globals())      # every form value, for the cells that must run again after a runtime restart

paths = ch.plan_paths(PLATFORM, RUN_NAME, store=CHECKPOINT_STORE)          # also checks the name
ch.check_batch(BATCH_SIZE, GRAD_ACCUM)
paths.make_dirs()
if PLATFORM == "kaggle" and KAGGLE_PREVIOUS_OUTPUT:
    ch.restore_previous_output(KAGGLE_PREVIOUS_OUTPUT, paths)
store.restore(paths)       # Hugging Face option: fetch the progress of an earlier session BEFORE anything is saved; Drive: nothing to do

print(f"成果與進度的資料夾 · Progress and results: {paths.persist}")
free_keep, free_work = ch.free_gb(paths.persist), ch.free_gb(paths.work)
if store.name == "drive":
    print(f"雲端硬碟剩 {free_keep:.0f} GB（估計需要 {ch.KEEP_GB} GB）；暫存硬碟剩 {free_work:.0f} GB（估計需要 {ch.SCRATCH_GB} GB）。")
    if free_keep < ch.KEEP_GB:
        print("⚠ 雲端硬碟空間可能不夠：請先清出空間，或把 MAKE_GGML_F16 取消勾選。 Drive may be too full: free some space or untick MAKE_GGML_F16.")
else:
    print(f"暫存硬碟剩 {free_work:.0f} GB（估計需要 {ch.SCRATCH_GB} GB）。Hugging Face repo 估計需要 {ch.KEEP_GB} GB 的私人儲存空間，請確認你的帳號夠用。 "
          f"Estimated {ch.KEEP_GB} GB of private storage in the Hugging Face repo: check your account has room.")
if free_work < ch.SCRATCH_GB:
    print("⚠ 暫存硬碟空間不足。 Not enough scratch disk.")

status = ch.resume_status(paths, where=store.label)
print(status["zh"])
print(status["en"])
gpu_verdict = ch.judge_gpu(ch.query_gpus(), PLATFORM)[0]
blocked = ch.no_gpu_gate(gpu_verdict, status["kind"])     # #74: without a GPU only a finished training goes on
if blocked:
    raise RuntimeError(" ".join(blocked))
if status["kind"] != "finished" and not USER_RECORDINGS_DIR.strip():
    raise RuntimeError("請把 USER_RECORDINGS_DIR 填成你的錄音資料夾（第 6 步說明資料夾裡要放什麼），再執行這一格：訓練資料就是你自己的錄音。 "
                       "Set USER_RECORDINGS_DIR to the folder with your recordings (step 6 says what goes into it) and run this cell "
                       "again: your own recordings are the training data.")
if gpu_verdict != "ok":
    print("→ 沒有 GPU、訓練已完成：請執行第 4 步，然後直接跳到第 9 步（第 5 到 8 步只是訓練用的）。 "
          "No GPU, training finished: run step 4, then go straight to step 9 (steps 5 to 8 are for training only).")
''', boot="nopaths")

# =============================================================================================
md(r"""
## 第 4 步 · 安裝需要的套件 · Step 4: install the packages

這一格安裝**指定版本**的 `transformers`、`peft`、`ctranslate2`、`faster-whisper`（專案訓練各輪模型時用的版本，結果才可重現）。
約 3 到 5 分鐘，會印出很多文字，**看到最後一行「安裝完成」就好**。若 Colab 跳出「需要重新啟動執行階段」的按鈕，
按它，然後**從第 3 步再往下執行**（第 1、2 步不必重做）。重新啟動會忘掉所有變數，所以第 3 步起的每一格開頭都會自己重新載入程式碼，
並取回你在第 2、3 步填過的設定（存在這台電腦上的一個小檔案，不含 token）；雲端硬碟也不會再被連接一次。

*Pinned versions (the ones the project trains its rounds with) so that the result is reproducible. About 3 to 5 minutes and a lot of
text; the last line says it is done. If Colab asks to restart the runtime, do it and continue from step 3: a restart forgets all
variables, so every cell from step 3 on begins by loading the code again and getting back the settings you filled in at steps 2 and 3
(kept in a small file on this machine, never the token); Drive is not mounted again.*
""")

code(r'''
#@title 4. 安裝套件 · Install packages
import subprocess, sys

pkgs = list(ch.PINNED_PACKAGES) + list(ch.OTHER_PACKAGES)
done = subprocess.run([sys.executable, "-m", "pip", "install", "-q"] + pkgs)
if done.returncode != 0:
    raise RuntimeError("套件安裝失敗：請再執行一次這一格；還是失敗就把上面的錯誤訊息貼到 GitHub issue。 pip failed: run again, or report the error above.")
ch.remove_old_torchao()   # Colab's preinstalled torchao is too old for the pinned peft (#74)
import torch, transformers, peft
print(f"torch {torch.__version__} (cuda {torch.version.cuda}) | transformers {transformers.__version__} | peft {peft.__version__}")
print("安裝完成。 Done.")
''')

# =============================================================================================
md(r"""
## 第 5 步 · 下載最新一輪的模型 · Step 5: download the newest model round

起點不是 OpenAI 的原版 Whisper，而是 WhisperNib **最新一輪的建議模型**：它已經學過大量台灣華語，也練習過在背景噪音裡聽寫。
是哪一輪不寫死在這裡：這一格讀專案的模型清單（和 WhisperNib「模型」頁用的是同一份），**這一格直接下載**那一輪公開的 Hugging Face 權重
（約 1.6 GB，來自 GitHub release），**每個檔案都和 release 的 `SHA256SUMS.txt` 核對**，並印出用的是哪一輪。

如果那一輪沒有公開這種權重，這一格會**停下來說明**：不會改用更舊的一輪，也不會改用原版 Whisper。

*The starting point is not OpenAI's stock Whisper but WhisperNib's newest recommended round, which already learnt a lot of Taiwan Mandarin
and practised with background noise. Which round that is is not written here: this cell reads the project's model list (the one WhisperNib's
Models page uses), downloads that round's public Hugging Face weights (about 1.6 GB) from its GitHub release, checks every file
against the release's `SHA256SUMS.txt`, and prints the round. If the round has no such weights the cell stops and says so; it never falls
back to an older round or to a stock model.*
""")

code(r'''
#@title 5. 下載最新一輪的模型 · Download the newest model round
info, base_dir = ch.fetch_round(TOOLS, paths)
print(f"起點模型 · Starting from: {info['name']}（GitHub release {info['tag']}）")
''', boot=True)

# =============================================================================================
md(r"""
## 第 6 步 · 檢查你的錄音與評估集 · Step 6: check your recordings and your evaluation set

訓練資料就是你自己的錄音，**要由你準備**：在 Google 雲端硬碟建一個資料夾（例如 `我的雲端硬碟/my-recordings`），裡面放：

| 內容 | 說明 |
|---|---|
| `wav/` | 每段一個 **16 kHz 單聲道 wav** 檔，每段**不超過 30 秒** |
| `user_set.jsonl` | 每行一段：`{"audio": "檔名.wav", "text": "這段錄音說了什麼", "duration": 秒數}`（`audio` 只寫檔名，不含資料夾） |
| `evalset/` | **必要。** 另外錄的評估集：把 WhisperNib 錄音資料夾裡的 `evalset/` 整個複製過來（`evalset.jsonl` 和它的 wav）。沒有它就沒辦法知道新模型有沒有比較好，所以沒有就不訓練 |
| `@@NOISE@@` | （選用）一段**沒有人說話**的背景噪音（風扇、街道、辦公室），16 kHz wav，至少 30 秒。有的話，第 11 步會多量「有噪音時」的表現 |

**最簡單的準備方法**是 WhisperNib「修正」頁的訓練 skill：請你的 coding agent 用它、選 Colab／Kaggle，它會從你的修正整理出這個資料夾
（你排除在訓練之外的紀錄不會放進去）。

資料夾準備好、第 3 步也填了 `USER_RECORDINGS_DIR` 之後，執行這一格。它檢查格式、分鐘數，以及**訓練和評估有沒有重疊**（比對檔名與聲音內容）；
**只印筆數，不會印出你的文字內容**。最少要 @@MIN_CLIPS@@ 段；10 分鐘以下太少，約 40 分鐘以上比較有意義。

**隱私：** 這個資料夾含有你的聲音與文字，上傳之後就在 Google（或 Kaggle）的機器上。訓練好的模型可能記住你說過的句子，**不要公開發佈**它。
想更換、增加錄音時請用**新的 `RUN_NAME`** 重新訓練（資料變了，舊的進度就不能接續）。
**第 2 步選了 `huggingface` 的話沒有雲端硬碟**：錄音資料夾要放在 Colab 這台電腦上（用左邊「檔案」面板上傳，例如 `/content/my-recordings`），
而斷線後它會消失，每次重新連線都要再上傳一次（內容必須和第一次完全相同，否則第 7 步會拒絕接續）；不想這麼麻煩就選 `drive`。

*Your own recordings are the training data. Put a folder on Drive with `wav/` (16 kHz mono, at most 30 s each), `user_set.jsonl` (one
`{"audio": "name.wav", "text": "...", "duration": seconds}` per line), `evalset/` (REQUIRED: the evaluation set WhisperNib recorded, copied whole from
its recordings folder; without it nobody can tell whether the new model is better) and, if you like, `@@NOISE@@` (background noise without speech, 16 kHz, at
least 30 s, for the noise check of step 11). The easiest way to make this folder is the training skill on WhisperNib's Correction page. The cell checks
the format, the minutes and that no clip is in both sets, and prints counts, never your text. At least @@MIN_CLIPS@@ clips; under 10 minutes is too little, about 40
minutes and more is a reasonable amount. The folder holds your voice and text and is on Google's (or Kaggle's) machines once uploaded. A model trained on it
can memorise phrases: do not publish it. Changing the recordings needs a new `RUN_NAME`.*
""")

code(r'''
#@title 6. 檢查你的錄音與評估集 · Check your recordings and your evaluation set
folder = USER_RECORDINGS_DIR.strip()
if not folder:
    raise RuntimeError("第 3 步的 USER_RECORDINGS_DIR 是空的：訓練資料就是你自己的錄音。 USER_RECORDINGS_DIR (step 3) is empty: your own recordings are the training data.")
n_rows, problems = ch.check_user_set(folder)
if problems:
    raise RuntimeError("你的錄音資料夾有問題： " + "; ".join(problems))
n_eval, problems = ch.check_eval_set(folder, TOOLS)
if problems:
    raise RuntimeError("你的評估集有問題： " + "; ".join(problems))
print(f"找到 {n_rows} 段錄音與 {n_eval} 段評估錄音，格式都正確，兩邊沒有重疊。 {n_rows} recordings and {n_eval} evaluation clips, format OK, no overlap.")
for line in ch.data_advice(ch.user_minutes(folder), TOOLS):
    print(line)
''', boot=True)

# =============================================================================================
md(r"""
## 第 7 步 · 準備詞彙、組出訓練資料 · Step 7: vocabulary and the training mix

**詞彙檔。** 訓練時模型也會練習「前面帶著提示詞」的情況（WhisperNib 的 hotwords 就是這樣用的）。這一格先在雲端硬碟
建立兩個**範例詞彙檔**（`vocab/hotwords.txt` 與 `vocab/terms.txt`）。想用你自己常說的詞，請**在開始訓練之前**到雲端硬碟打開這兩個檔、改成你的詞，
再執行這一格。**開始訓練之後不要再改它們**（改了就不能接續，原因見常見問題）；檔案已存在時這一格不會覆蓋它們。
格式見 [`tools/gpu-train/README.md`](https://github.com/iblislin/whisper-nib/blob/main/tools/gpu-train/README.md)。

**組出訓練資料。** 只有你的錄音：十分之一留作**開發集**（訓練時用來挑最好的一份結果，不拿來訓練），其餘每段放 @@COPIES@@ 份，
做標點與空白的正規化，並跑兩道檢查，**只印筆數**。訓練步數由資料量算出（看 @@PASSES@@ 輪），錄音少的時候暖身步數也跟著縮短。
清單存一份到第 2 步選的地方（**裡面有你的標註文字**）；斷線重來時會重組並**核對跟上次是否完全相同**（不同就不能接續，這一格會直接告訴你）。

*Vocabulary: two example files are created on Drive (`vocab/hotwords.txt`, `vocab/terms.txt`). To use your own words, edit them BEFORE
training starts; never after (a resume is refused when they change). Existing files are never overwritten. The mix is your recordings only: a tenth is held
out as the dev set that picks the best result, the others go in @@COPIES@@ times, normalised and checked (counts only). The number of steps follows from the amount of data
(@@PASSES@@ passes), with shorter warm-ups for a short run. A copy of the list, which holds the text of your labels, is kept where step 2 keeps the progress, and a
rebuild after a reconnect is compared with it.*
""")

code(r'''
#@title 7. 詞彙與訓練資料 · Vocabulary and the training mix
import json, os, subprocess, sys

# --- vocabulary: written once, never overwritten ---------------------------------------------
hot, terms = ch.default_vocab(TOOLS)
for path, text in ((paths.hotwords_file, hot), (paths.terms_file, terms)):
    if not os.path.isfile(path):
        with open(path, "w", encoding="utf-8") as f:
            f.write(text)
        print(f"已建立範例詞彙檔 · created {path}")
    else:
        print(f"沿用既有的詞彙檔 · keeping {path}")

# --- the mix: your clips only, built by the training skill's own script ------------------------
USER_MANIFEST, USER_AUDIO_ROOT = ch.user_set_paths(USER_RECORDINGS_DIR)
if USER_MANIFEST is None:
    raise RuntimeError("第 3 步的 USER_RECORDINGS_DIR 是空的。 USER_RECORDINGS_DIR (step 3) is empty.")
cmd = ch.mix_command(TOOLS, paths, USER_MANIFEST, USER_AUDIO_ROOT, python=sys.executable)
code_, tail = ch.run_logged(cmd, os.path.join(paths.logs_dir, "build-mix.log"), tail=8)
if code_ != 0:
    print("\n".join(tail))
    raise RuntimeError("組訓練資料失敗，錯誤在上面（也存在 logs/build-mix.log）。 Building the mix failed.")
numbers = ch.parse_numbers(tail)
if SMOKE_TEST:
    numbers = ch.smoke_numbers(numbers)
ch.save_numbers(paths, numbers)
print(f"你的錄音 {numbers['clips']} 段：訓練 {numbers['train_clips']} 段 × {numbers['copies']} ＝ {numbers['rows']} 筆，開發集 {numbers['dev_clips']} 段")
low, high = ch.train_minutes(numbers["steps"])
print(f"訓練 {numbers['steps']} 步（暖身 {numbers['warmup']} 步），在 T4 上估計 {low:.0f} 到 {high:.0f} 分鐘（沒有量過）。 "
      f"{numbers['steps']} steps, an estimated {low:.0f} to {high:.0f} minutes on a T4 (not measured).")

# --- the two label gates of the project's own rounds (counts only) -------------------------------
for script in ("clean_labels.py", "label_norm_r31.py"):
    for name in ("train_mix.jsonl", "dev.jsonl"):
        out = subprocess.run([sys.executable, os.path.join(TOOLS, script), "--check-jsonl",
                              os.path.join(paths.mix_work, name), "--label", name],
                             capture_output=True, text=True)
        report = json.loads(out.stdout.strip().splitlines()[-1]) if out.returncode == 0 and out.stdout.strip() else {}
        passed = (report.get("share") == 0.0) if script == "clean_labels.py" else bool(report.get("gate_ok"))
        print(("通過 OK  " if passed else "未通過 FAILED  ") + f"{script} {name}")
        if not passed:
            raise RuntimeError(f"{script} 的檢查沒通過 ({name})；請把這一格的輸出貼到 GitHub issue。 A label gate failed.")

# --- compare with the copy of an earlier session -------------------------------------------------
verdict = ch.compare_mix(paths.mix_dir, paths.mix_work)
if verdict == "different" and ch.list_checkpoints(paths.checkpoint_dir):
    raise RuntimeError("這次組出來的訓練資料和上次訓練時的不一樣（你的錄音或資料夾的位置變了？）。"
                       "訓練器會拒絕接續。若是你有意更換資料，請在第 3 步用新的 RUN_NAME 重新開始；"
                       "若沒有，請確認第 3 步的設定與上次完全相同。 The mix differs from the one the checkpoints were trained on: "
                       "use a new RUN_NAME for new data, or restore the earlier recordings and settings.")
ch.persist_mix(paths.mix_work, paths.mix_dir)
print({"new": f"訓練資料清單已存到{store.where}。", "same": "訓練資料和上次完全相同，可以接續。",
       "different": f"（沒有進度，已更新{store.where}上的清單。）"}[verdict])
store.sync(paths)      # Hugging Face option: the mix list, the vocabulary and the base round's name go to the repo now; Drive: nothing to do
''', boot=True)

# =============================================================================================
md(r"""
## 第 8 步 · 訓練 · Step 8: train

按 ▶ 之後，這一格會一直「執行中」，直到訓練完成（或被斷線）。它每分鐘更新一行進度，形如：

```
03:41:12  第 40/@@STEPS_LARGE@@ 步 | loss 0.234 | 預計還要 33 分 | （從第 36 步接續） | 最近的 checkpoint：第 36 步
```

* **loss** 會上下跳動，整體應該慢慢下降；若變成 `nan`，請停止並回報。
* **預計還要** 是只看這一次連線算出來的估計。
* 前幾分鐘只有「載入模型與資料」，**沒有進度行是正常的**。
* 每過約八分之一的步數，會用開發集量一次、把目前最好的一份留下，並把完整進度存到雲端硬碟（一份約 0.3 GB，由參數量算出），所以**中途斷線不會從頭來過**。
  （第 2 步選了 `huggingface` 的話，是存到你的私人 repo：新的 checkpoint 一出現就上傳，訓練器刪掉的舊 checkpoint 也會從 repo 刪掉。）
* 想中途**停止**：按這一格左邊的 ■。已存的進度都還在，之後重新執行這一格就會接續。
* 也可以從手機或另一台電腦看進度：雲端硬碟 `whisper-nib-train/<RUN_NAME>/checkpoints/progress.json`。

**斷線了？** 照最上面「斷線之後」的步驟：重新打開 → 「全部執行」→ 允許雲端硬碟，這一格會印出「在 Drive 找到上次的進度」並接續。
訓練結束時這一格會印「訓練完成」，然後才做第 9 步。

*Runs until training finishes or the runtime is cut. One progress line per minute; no line for the first few minutes is
normal. About every eighth of the steps the dev set is scored, the best adapter so far is kept, and a full checkpoint (about 0.3 GB, computed
from the number of parameters) goes to Drive, so a disconnect never restarts from zero. Stop
with the square button; run the cell again to continue. After a disconnect: re-open, Run all, allow Drive.*
""")

code(r'''
#@title 8. 訓練 · Train
import os, sys
from collections import deque
from IPython.display import clear_output

status = ch.resume_status(paths, where=store.label)
print(status["zh"])
print(status["en"])

if status["kind"] == "finished":
    store.sync(paths, strict=True)      # Hugging Face option: make sure the finished state is in the repo (an earlier upload may have failed)
    print("→ 不需要再訓練，請繼續第 9 步。 Nothing to train; go on to step 9.")
else:
    blocked = ch.no_gpu_gate(ch.judge_gpu(ch.query_gpus(), PLATFORM)[0], status["kind"])
    if blocked:      # step 3 stopped this already; a cell run on its own after switching runtimes gets here
        raise RuntimeError(" ".join(blocked))
    info, base_dir = ch.fetch_round(TOOLS, paths)      # step 5 fetched it already; a new runtime fetches the SAME round again
    cmd = ch.train_command(TOOLS, paths, base_dir, ch.read_numbers(paths), batch_size=BATCH_SIZE,
                           grad_accum=GRAD_ACCUM, python=sys.executable)
    env = dict(os.environ, PYTHONUNBUFFERED="1", TOKENIZERS_PARALLELISM="false")
    log_path = os.path.join(paths.logs_dir, f"{RUN_NAME}-train-stdout.log")

    recent = deque(maxlen=12)
    def show(line):
        recent.append(line)
        clear_output(wait=True)
        print(status["zh"])
        print("\n".join(recent))

    # every minute the Hugging Face option copies new checkpoints to the repo (and deletes the ones the trainer pruned); Drive: nothing to do
    code_ = ch.run_and_watch(cmd, log_path, paths.progress_file, interval=60, out=show, env=env,
                             tick=lambda: store.sync(paths))

    prog = ch.read_progress(paths.progress_file) or {}
    if code_ == 0 and prog.get("state") == "finished":
        store.sync(paths, strict=True)
        print(f"\n訓練完成（第 {prog.get('step')} 步，從 {info['name']} 出發）。請繼續第 9 步。 Training finished; go on to step 9.")
    else:
        store.sync(paths)
        tail = ch.log_tail(log_path, 25)
        print("\n".join(tail))
        text = "\n".join(tail)
        if "RESUME REFUSED" in text:
            why = "訓練器拒絕接續：第 3 步的設定（或資料、詞彙檔）和上次不同，上面列出了差異。請改回上次的設定，或用新的 RUN_NAME 重新開始。"
        elif "out of memory" in text.lower():
            why = "GPU 記憶體不足。請把第 3 步改成 BATCH_SIZE=8、GRAD_ACCUM=4（再不行就 4 和 8），並用新的 RUN_NAME 重新開始（這兩個值改了就不能接續舊進度）。"
        else:
            why = f"訓練器結束了（代碼 {code_}），上面是最後幾行輸出。若是連線被收回，照「斷線之後」重新執行即可接續。"
        raise RuntimeError(why)
''', boot=True)

# =============================================================================================
md(r"""
## 第 9 步 · 合併並轉成 CTranslate2 · Step 9: merge and convert to CTranslate2

訓練出來的只是一個小的「LoRA 附加層」。這一格做三件事：

1. 取**開發集上最好的那一份**，**合併回起點那一輪的權重**。
2. 轉成 **CTranslate2** 格式。
3. 實際載入一次，確認它能用。

第 11 步的比較要用 CTranslate2 格式。
從原始碼安裝、用 faster-whisper 的 Linux 版也用它（這個引擎將在 0.5.0 移除）。
約 5 到 15 分鐘（估計）；輸出很長，所以只顯示最後幾行。
完整紀錄在雲端硬碟的 `logs/`。成果放在雲端硬碟的 `outputs/<名字>-ct2/`（約 1.6 GB）。

**沒有 GPU 也可以。** GPU 額度用完、或想把額度留給訓練時，選單 **「執行階段」→「變更執行階段類型」**，硬體加速器選 **「CPU」**，按「儲存」
（這個 notebook 預設要 T4，不會自己換）。合併與轉換本來就在一般記憶體（RAM）裡做，不用 GPU；只有最後的載入檢查會用 GPU，沒有 GPU 時改在 CPU 上以
int8 載入（CTranslate2 在 CPU 上不支援 float16，int8 佔的記憶體也最少）。在 CPU 執行階段上要花多久，我們還沒有實測。
**記憶體：**Google 不公佈免費執行階段有多少 RAM，也不保證（Colab 的常見問題說資源不保證、上限會變動），實際的數字請看右上角的
「RAM／磁碟」指示。合併、轉換、載入檢查與第 10 步是一個接一個的獨立程式，記憶體不會疊加；GPU 執行階段上它們用的也是同一份 RAM，
所以換成 CPU 執行階段，只多了載入檢查這一項。若 Colab 說工作階段因為 RAM 用完而當機：重新執行第 1 到 4 步，再執行這一格；
已經存到 `outputs/` 的成果不會重做。

*Takes the adapter that did best on the dev set, merges it back into the weights of the round it started from, converts the result to
CTranslate2 (needed by the comparison of step 11, and by a Linux source install with faster-whisper, an engine that goes away in 0.5.0) and loads it once as a check. An estimated 5 to 15 minutes. Result: `outputs/<name>-ct2/` on Drive (about 1.6 GB).
No GPU needed: when the GPU quota is gone, or to keep it for training, use
Runtime → Change runtime type → Hardware accelerator → CPU → Save (the notebook asks for a T4 by default and does not switch by itself). Merging and converting already run in system RAM; only the final load check used the GPU, and without one it
loads on the CPU as int8 (CTranslate2 has no float16 on the CPU, and int8 takes the least memory). How long this takes on a CPU
runtime has not been measured yet. Memory: Google does not publish how much RAM a free runtime has and does not guarantee it
(the Colab FAQ says resources are not guaranteed and limits fluctuate); the RAM/Disk meter at the top right shows the real
figure. The merge, the conversion, the check and step 10 are separate programs run one after another, so their memory does not
add up, and on a GPU runtime they use the same system RAM: a CPU runtime adds only the load check. If Colab says the session
crashed after using all available RAM, run steps 1 to 4 again and then this cell; results already in `outputs/` are not redone.*
""")

code(r'''
#@title 9. 合併並轉成 CTranslate2 · Merge and convert to CTranslate2
import os, shutil, sys

if ch.find_final_adapter(paths) is None:
    raise RuntimeError("找不到訓練完成的結果：請先讓第 8 步跑到「訓練完成」。 No finished training found: complete step 8 first.")
names = ch.output_names(RUN_NAME)
ct2_final = os.path.join(paths.outputs_dir, names["ct2"])
merged = os.path.join(paths.merge_work, "merged-hf")
ct2_tmp = os.path.join(paths.merge_work, "ct2")
ct2_done = os.path.isfile(os.path.join(ct2_final, "model.bin"))
need_merged = (MAKE_GGML_Q8 or MAKE_GGML_Q6K or MAKE_GGML_F16) and not os.path.isdir(merged)

if ct2_done and not need_merged:
    print(f"CTranslate2 模型已經在 {ct2_final}。 Already done.")
else:
    shutil.rmtree(paths.merge_work + "/ct2", ignore_errors=True)
    info, base_dir = ch.fetch_round(TOOLS, paths)      # the round the adapter was trained on, not whatever is newest today
    print(f"合併到 {info['name']}、轉換、載入檢查中 … Merging into {info['name']}, converting, checking ...")
    code_, tail = ch.run_logged(ch.merge_command(TOOLS, paths, base_dir, merged, ct2_tmp),
                                os.path.join(paths.logs_dir, "merge-convert.log"), tail=8)
    print("\n".join(tail))
    if code_ != 0 or not any("CT2 model loaded OK" in line for line in tail):
        raise RuntimeError("合併或轉換失敗，錯誤在上面（完整紀錄：logs/merge-convert.log）。 Merge or conversion failed.")
    if not ct2_done:
        shutil.rmtree(ct2_final + ".part", ignore_errors=True)
        shutil.copytree(ct2_tmp, ct2_final + ".part")
        os.replace(ct2_final + ".part", ct2_final)
    print(f"完成：{ct2_final}（{ch.dir_size_gb(ct2_final):.1f} GB）")
store.sync_outputs(paths)      # Hugging Face option: upload the result (a few GB); Drive: nothing to do
''', boot=True)

# =============================================================================================
md(r"""
## 第 10 步 · 轉成 ggml（給 WhisperNib）· Step 10: convert to ggml (for WhisperNib)

Windows 版和 Linux AppImage 用 whisper.cpp，要 **ggml** 格式的單一檔案。

1. 在第 3 步勾要做的檔案。
2. 執行這一格。約 5 到 15 分鐘（估計）。

這一格用 whisper.cpp **v1.9.6** 轉成 f16，再量化成你勾的 `q8_0`、`q6_k`。
三個 `MAKE_GGML_*` 都不勾，這一格什麼都不做。
只有從原始碼安裝、用 faster-whisper 的人不需要 ggml 檔。

*The Windows app and the Linux AppImage use whisper.cpp, which needs one ggml file. Tick the files in step 3 and run this cell
(an estimated 5 to 15 minutes). It converts with whisper.cpp v1.9.6 (the version the project converts its release files with) to f16,
then quantizes to q8_0 and q6_k as ticked. With no `MAKE_GGML_*` ticked it does nothing; only a source install with faster-whisper needs no ggml file.*
""")

code(r'''
#@title 10. 轉成 ggml · Convert to ggml
import glob, os, shutil, subprocess, sys

names = ch.output_names(RUN_NAME)
merged = os.path.join(paths.merge_work, "merged-hf")      # step 9 made it; a restarted runtime has forgotten the variable
wanted = [(MAKE_GGML_F16, "ggml_f16"), (MAKE_GGML_Q8, "ggml_q8"), (MAKE_GGML_Q6K, "ggml_q6k")]
todo = [k for want, k in wanted if want and not os.path.isfile(os.path.join(paths.outputs_dir, names[k]))]
if not todo:
    print("沒有要做的 ggml 轉換（沒勾選，或已經做完）。 Nothing to convert (not requested, or already done).")
else:
    log = os.path.join(paths.logs_dir, "ggml.log")
    cpp = os.path.join(paths.merge_work, "whisper.cpp")
    owh = os.path.join(paths.merge_work, "openai-whisper")
    for url, dest, extra in ((ch.WHISPER_CPP_URL, cpp, ["--branch", ch.WHISPER_CPP_TAG]), (ch.OPENAI_WHISPER_URL, owh, [])):
        if not os.path.isdir(dest):
            c, tail = ch.run_logged(["git", "clone", "--depth", "1"] + extra + [url, dest], log, tail=4)
            if c != 0:
                raise RuntimeError("下載轉換工具失敗： " + "\n".join(tail))
    ggml_dir = os.path.join(paths.merge_work, "ggml")
    os.makedirs(ggml_dir, exist_ok=True)
    f16 = os.path.join(ggml_dir, "ggml-model.bin")
    if not os.path.isfile(f16):
        print("轉成 ggml f16 …（幾分鐘） converting to ggml f16 ...")
        c, tail = ch.run_logged([sys.executable, os.path.join(cpp, "models", "convert-h5-to-ggml.py"), merged, owh, ggml_dir], log, tail=4)
        if c != 0 or not os.path.isfile(f16):
            print("\n".join(tail))
            raise RuntimeError("轉成 ggml 失敗（完整紀錄：logs/ggml.log）。 ggml conversion failed.")
    if "ggml_f16" in todo:
        shutil.copyfile(f16, os.path.join(paths.outputs_dir, names["ggml_f16"] + ".part"))
        os.replace(os.path.join(paths.outputs_dir, names["ggml_f16"] + ".part"), os.path.join(paths.outputs_dir, names["ggml_f16"]))
        print("已存 f16：", names["ggml_f16"])
    quantized = [k for k in todo if k in ch.QUANT_TYPES]
    if quantized:
        print("編譯量化工具 …（約 5 到 10 分鐘） building the quantizer ...")
        c, tail = ch.run_logged(["cmake", "-S", cpp, "-B", os.path.join(cpp, "build"), "-DCMAKE_BUILD_TYPE=Release"], log, tail=4)
        if c == 0:
            c, tail = ch.run_logged(["cmake", "--build", os.path.join(cpp, "build"), "--target", "whisper-quantize", "-j", "4"], log, tail=4)
        found = glob.glob(os.path.join(cpp, "build", "**", "whisper-quantize"), recursive=True)
        if c != 0 or not found:
            print("\n".join(tail))
            raise RuntimeError("編譯量化工具失敗（完整紀錄：logs/ggml.log）。可以先只用 f16。 Building the quantizer failed; f16 still works.")
    for key in quantized:
        kind = ch.QUANT_TYPES[key]
        out = os.path.join(ggml_dir, f"ggml-model-{kind}.bin")
        print(f"量化成 {kind} … quantizing to {kind} ...")
        c, tail = ch.run_logged([found[0], f16, out, kind], log, tail=4)
        if c != 0 or not os.path.isfile(out):
            print("\n".join(tail))
            raise RuntimeError(f"量化成 {kind} 失敗。 Quantization to {kind} failed.")
        shutil.copyfile(out, os.path.join(paths.outputs_dir, names[key] + ".part"))
        os.replace(os.path.join(paths.outputs_dir, names[key] + ".part"), os.path.join(paths.outputs_dir, names[key]))
        print(f"已存 {kind}：", names[key])
    store.sync_outputs(paths)      # Hugging Face option: upload the ggml files; Drive: nothing to do
''', boot=True)

# =============================================================================================
md(r"""
## 第 11 步 · 和起點那一輪比較：要換嗎？· Step 11: compare with the round it started from

微調不保證變好：只用幾百段錄音訓練，模型可能更貼近你，也可能忘掉一些原本會的，或比較不耐噪音。所以這一格把**起點那一輪**和**你的新模型**
放在同樣的錄音上、用同樣的設定各聽寫一次，算出字元錯誤率（CER，越低越好）的差別與 95 % 區間：

* **你的評估集**：你有沒有真的變好。
* **公開測試集**：Common Voice 17.0 台灣華語 test 裡的 300 段（CC0，約 141 MB 的下載；只用來評分，不訓練），看一般的語音有沒有變差。
* **加了噪音的評估集**（資料夾裡有 `@@NOISE@@` 才做）：把噪音以 0 dB 與 5 dB 混進你的評估集，看耐噪音的能力有沒有掉。

最後會給一個建議：**你的評估集沒有證實變好，或在噪音裡退步得比進步還多，就建議保留原本的模型**。要不要換由你決定。
這一格**只印數字，不會印出任何一句文字**；數字存在 `outputs/comparison.json`。沒有 GPU 時會在 CPU 上做，會慢很多（沒有量過）。

*Fine-tuning does not always help: a few hundred clips can make the model fit you better, and can also make it forget or cope worse with noise.
This cell transcribes the same clips with the round you started from (A) and with your new model (B), same settings, and compares the character error rates (CER, lower is
better) with a 95 % interval: your evaluation set, 300 public clips (Common Voice 17.0 zh-TW test, CC0, a download of about 141 MB, used for scoring
only) and, when your folder has `@@NOISE@@`, noisy copies of your evaluation set at 0 and 5 dB. The advice is to keep the old model unless your own set shows a proven
improvement that is larger than any loss in noise. You decide. Numbers only, never a sentence; they are saved in `outputs/comparison.json`.
Without a GPU it runs on the CPU, much slower (not measured).*
""")

code(r'''
#@title 11. 和起點那一輪比較 · Compare with the round it started from
import os, sys

ct2_final = os.path.join(paths.outputs_dir, ch.output_names(RUN_NAME)["ct2"])
if not os.path.isfile(os.path.join(ct2_final, "model.bin")):
    raise RuntimeError("找不到新模型：請先執行第 9 步。 The new model is missing: run step 9 first.")
folder = USER_RECORDINGS_DIR.strip()
n_eval, problems = ch.check_eval_set(folder, TOOLS) if folder else (0, ["USER_RECORDINGS_DIR is empty"])
if problems:
    raise RuntimeError("沒有評估集就不能比較： " + "; ".join(problems))
info, base_ct2 = ch.fetch_round(TOOLS, paths, kind="ct2")
device = "cuda" if ch.judge_gpu(ch.query_gpus(), PLATFORM)[0] == "ok" else "cpu"
print(f"A ＝ {info['name']}（起點 · the base），B ＝ {RUN_NAME}（新模型 · the new model），{device}")
results = ch.compare_with_base(TOOLS, paths, folder, base_ct2, ct2_final, device, python=sys.executable)
print("\n".join(ch.format_comparison(results)))
advice = ch.judge_comparison(results)
print("\n".join([""] + advice["zh"] + advice["en"]))
store.sync_outputs(paths)      # Hugging Face option: upload the numbers; Drive: nothing to do
''', boot=True)

# =============================================================================================
md(r"""
## 第 12 步 · 取得成果，並在 WhisperNib 裡使用 · Step 12: get the files and use them in WhisperNib

下面這一格列出成果、告訴你它們在雲端硬碟的哪裡，再說一次第 11 步的建議，並印出**在 WhisperNib 裡安裝的步驟**。

**怎麼下載：** 打開 <https://drive.google.com>，進入 `我的雲端硬碟 → whisper-nib-train → <你的 RUN_NAME> → outputs`，
在檔案上按右鍵 →「下載」。一般只要下載一個 ggml 檔：

* `ggml-<名字>-q8_0.bin`（約 0.9 GB）：有獨立顯示卡的電腦。
* `ggml-<名字>-q6_k.bin`（約 0.7 GB）：沒有獨立顯示卡的電腦。
* `ggml-<名字>-f16.bin`（約 1.6 GB）：比較精確。

檔案很大，請用電腦的瀏覽器下載，並保持網路穩定。
在第 3 步勾 `DOWNLOAD_GGML_IN_BROWSER`，這一格會叫瀏覽器下載做出來的最小 ggml 檔（只適用於 Colab）。
**第 2 步選了 `huggingface` 的話**，成果在你的私人 repo 的 `<RUN_NAME>/outputs/`：登入 huggingface.co 後從 repo 的「Files」頁下載。

*Lists the results, where they are on Drive, repeats the advice of step 11, and prints the install steps for WhisperNib. Download from drive.google.com →
My Drive → whisper-nib-train → your run → outputs (right click → Download). Usually one ggml file is all you need: q8_0 for a computer with a
graphics card, q6_k for one without, f16 for more precision. Tick `DOWNLOAD_GGML_IN_BROWSER` to have the
browser fetch the smallest ggml file that was made (Colab only).*
""")

code(r'''
#@title 12. 成果與安裝說明 · Results and install steps
import os

names = ch.output_names(RUN_NAME)
if store.name == "drive":
    print(f"成果在雲端硬碟 / Results on Drive: {paths.outputs_dir}\n")
else:
    print(f"成果在這台電腦 {paths.outputs_dir}（斷線就消失），也已上傳到 Hugging Face 私人 repo {store.repo_id} 的 {RUN_NAME}/outputs/。 "
          "Results are on this runtime (gone after a disconnect) and uploaded to the private repo.\n")
ggml_files = []
for key in ch.GGML_KEYS:
    p = os.path.join(paths.outputs_dir, names[key])
    if os.path.isfile(p):
        ggml_files.append(p)
        print(f"  {names[key]}  ({os.path.getsize(p) / 1e9:.2f} GB)")
ct2_final = os.path.join(paths.outputs_dir, names["ct2"])
if os.path.isdir(ct2_final):
    print(f"  {names['ct2']}/  ({ch.dir_size_gb(ct2_final):.2f} GB)")
print()
results = ch.read_comparison(paths)
if results is None:
    print("還沒有比較（第 11 步）：不知道新模型有沒有比原本的好。 Not compared yet (step 11): nobody knows whether the new model is better.")
else:
    advice = ch.judge_comparison(results)
    print("\n".join(advice["zh"] + advice["en"]))
print()
info = ch.base_round(TOOLS, paths)
print(ch.install_text(paths, info["name"], ct2_final, ggml_files, store=store))

if DOWNLOAD_GGML_IN_BROWSER and PLATFORM == "colab" and ggml_files:
    from google.colab import files
    files.download(min(ggml_files, key=os.path.getsize))
''', boot=True)

md(r"""
### 清理（選用）· Clean up (optional)

**先刪你上傳的錄音資料夾**（`USER_RECORDINGS_DIR`）：它含有你的聲音與文字，訓練和比較都做完之後就不需要了。`whisper-nib-train/<RUN_NAME>/mix/` 也含有你的標註文字，一起刪。
成果下載、確認能用之後，訓練進度（`checkpoints/`，估計約 1 GB）也不再需要。**刪掉它們之後這次訓練就不能再接續**，
所以請先確認模型好用再刪。直接在 drive.google.com 刪掉整個 `whisper-nib-train/<RUN_NAME>` 資料夾即可（記得清空「垃圾桶」才會真的刪除並釋出空間）。Kaggle 上則刪掉你上傳的 dataset 與 notebook 的輸出。

*First delete the folder of recordings you uploaded: it holds your voice and your text and is not needed after the comparison. `whisper-nib-train/<RUN_NAME>/mix/` holds the
text of your labels too. Once you have downloaded and tried the model, `checkpoints/` (an estimated 1 GB) is no longer needed either; deleting it ends the possibility
of resuming this run. Delete the folders on drive.google.com and empty the Trash. On Kaggle delete the dataset you uploaded and the notebook's output.*

**用了 Hugging Face 的話：** 到 repo 的 Settings 把整個 repo 刪掉（或只刪 `<RUN_NAME>/` 資料夾）；token 也請到 <https://huggingface.co/settings/tokens> 撤銷，
Colab 那邊的 Secrets 項目可以一併刪除。用了雲端硬碟的話，到 <https://myaccount.google.com/permissions> 可以撤銷 Colab 對雲端硬碟的存取。
*With Hugging Face: delete the repo (or its `<RUN_NAME>/` folder) in its Settings, revoke the token at huggingface.co/settings/tokens and delete the
Colab secret. With Drive: revoke Colab's Drive access at myaccount.google.com/permissions.*

## 常見問題 · FAQ

**「無法連線到 GPU 後端」/ "Cannot connect to GPU backend"** 免費版的 GPU 不保證隨時有。等幾分鐘重試；還是不行就改天，
或在「執行階段 → 變更執行階段類型」確認選的是 T4。長時間不能用時，可改用 Kaggle（見 `docs/colab-training.md`）或付費的 Colab Pro。

**GPU 用量上限 / usage limit** 免費版有每日（與每週）的 GPU 用量上限，用完會被收回、之後一段時間不能再用，上限會浮動、Google 不公佈確切數字。
這就是為什麼訓練被設計成可斷可續：用完就停，隔天回來「全部執行」。

**雲端硬碟空間不足 / Drive is full** 免費帳號只有 15 GB（與 Gmail、相簿共用）。先到 drive.google.com 看用量；清掉不要的檔案並清空垃圾桶；
把 `MAKE_GGML_F16` 取消勾選；成果下載完就刪掉 `checkpoints/`。checkpoint 寫不進去時，第 8 步的 log 會出現 `WARNING: checkpoint ... FAILED`，訓練會繼續，但不會有新的進度可接續。

**第 5 步說最新一輪不能用 / the newest round cannot be used** 那一輪沒有公開可以微調的權重，或檔案的檢查碼不符。notebook 不會改用別的模型；請到 GitHub issue 回報。

**第 8 步說 `RESUME REFUSED`** 你改了不能改的設定（`BATCH_SIZE`、`GRAD_ACCUM`、你的錄音、詞彙檔…），訓練器怕混到兩次不同的訓練。
改回上次的值，或用新的 `RUN_NAME` 重新開始。

**第 8 步說記憶體不足 / out of memory** 改成 `BATCH_SIZE=8`、`GRAD_ACCUM=4`（再不行就 4 和 8），用新的 `RUN_NAME` 重新開始。

**我關掉分頁了 / I closed the tab** 訓練會在幾分鐘到幾十分鐘後被收回。重新打開 notebook、「全部執行」即可接續。

**怎麼知道訓練得好不好？** 看第 11 步：它把新模型和起點那一輪放在同樣的錄音上比較。建議是保留原本的模型時，就不要安裝新的；
可以多修正一些聽寫、累積更多標註之後再訓練一次。
""")


# =============================================================================================
def build():
    """-> the notebook as a dict (nbformat 4.5; deterministic cell ids so a rebuild is byte-identical)."""
    cells = []
    for i, (kind, text) in enumerate(CELLS, 1):
        cell = {"cell_type": kind, "id": f"c{i:02d}-{kind[:4]}", "metadata": {}, "source": text.splitlines(keepends=True)}
        if kind == "code":
            cell["metadata"] = {"cellView": "form"} if "#@param" in text or "#@title" in text else {}
            cell["execution_count"] = None
            cell["outputs"] = []
        cells.append(cell)
    return {
        "cells": cells,
        "metadata": {
            "accelerator": "GPU",
            "colab": {"gpuType": "T4", "provenance": [], "name": "train_lora_colab.ipynb"},
            "kernelspec": {"display_name": "Python 3", "language": "python", "name": "python3"},
            "language_info": {"name": "python"},
        },
        "nbformat": 4,
        "nbformat_minor": 5,
    }


def render():
    return json.dumps(build(), ensure_ascii=False, indent=1) + "\n"


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--check", action="store_true", help="fail when the committed notebook is not what this file generates")
    ap.add_argument("--out", default=NOTEBOOK)
    args = ap.parse_args(argv)
    text = render()
    if args.check:
        try:
            with open(args.out, encoding="utf-8") as f:
                same = f.read() == text
        except OSError:
            same = False
        print("notebook is up to date" if same else f"{args.out} differs from build_colab_notebook.py: regenerate it")
        return 0 if same else 1
    os.makedirs(os.path.dirname(args.out), exist_ok=True)
    with open(args.out, "w", encoding="utf-8") as f:
        f.write(text)
    print(f"wrote {args.out}: {len(CELLS)} cells")
    return 0


if __name__ == "__main__":
    sys.exit(main())
