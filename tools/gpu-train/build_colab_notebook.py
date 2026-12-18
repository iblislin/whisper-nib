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

# The numbers that follow from the size of the mix are computed, never typed: they are replaced in
# every cell text (a @@NAME@@ token), so the notebook cannot disagree with colab_helpers.
_STEPS = ch.RECIPE["max_steps"]
_LO, _HI = ch.train_hours(_STEPS)
_ROWS = sum(ch.MIX_ROWS.values())
SUBS = {
    "@@STEPS@@": f"{_STEPS:,}", "@@STEPS_RAW@@": str(_STEPS),
    "@@HOURS@@": f"{_LO:.0f} 到 {_HI:.0f}", "@@HOURS_EN@@": f"{_LO:.0f} to {_HI:.0f}",
    "@@ROWS@@": f"{_ROWS:,}", "@@ROWS_APPROX@@": f"{round(_ROWS, -2):,}",
    "@@OTHER@@": f"{ch.MIX_ROWS['other']:,}", "@@DEV_EXTRA@@": f"{ch.MIX_ROWS['dev_extra']:,}",
    "@@CV_TRAIN@@": f"{ch.MIX_ROWS['cv_train']:,}", "@@NTUML@@": f"{ch.MIX_ROWS['ntuml']:,}",
    "@@PASSES@@": str(ch.PASSES),
    "@@PCT640@@": f"{100 * 640 / _STEPS:.1f}",
    "@@DL_GB@@": f"{ch.DATASET_GB:.1f}",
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
# 在 Colab 訓練 WhisperNib 的 large-v3 模型 · Train a WhisperNib large-v3 model on Colab

{BADGE}

**這份 notebook 做什麼。** 它用 LoRA 把 OpenAI 的 `whisper-large-v3` 微調成「台灣華語＋中英夾雜」的聽寫模型
（WhisperNib 的 **r3.2 訓練設定**，資料只用公開的**真人語音**：Common Voice 台灣華語加臺大機器學習課程錄音，
**沒有合成語音，也沒有任何你不知道的人的私人聲音**），訓練完把結果轉成
WhisperNib 能用的兩種格式（CTranslate2 與 ggml），存在你的 Google 雲端硬碟。你**不需要**會寫程式，
也**不需要**用過 Colab：照著每一格上面的說明，從上往下按「執行」就好。

**What this does.** It fine-tunes OpenAI's `whisper-large-v3` with LoRA into a Taiwan-Mandarin (with English
code-switching) dictation model with WhisperNib's *r3.2 training settings* on public real speech only (Common Voice
zh-TW and the NTU machine-learning course recordings; no synthetic speech, and no private voice unless you add your
own), converts it to the two formats WhisperNib reads (CTranslate2 and ggml) and saves them to your Google
Drive. You do not need to program, and you do not need any Colab experience: read the note above each cell and
run the cells from top to bottom.

**打開與儲存副本 · Opening and saving a copy.** 按上面的「Open in Colab」徽章就會在 Colab 開啟。**建議馬上存一份自己的：**
選單 **「檔案 → 在雲端硬碟中儲存副本」**（*File → Save a copy in Drive*），之後從你自己的雲端硬碟打開那份副本，
你填好的設定才會被保留；直接用 GitHub 連結打開的這份，關掉後你的修改不會留下。
*Click the badge to open it in Colab. Then save your own copy right away (File → Save a copy in Drive) and work from that
copy, so your settings are kept; changes made in the copy opened straight from GitHub are not saved.*

## 你需要什麼 · What you need

1. **一個 Google 帳號。** 免費版就夠，不需要另外申請或付費。 *A Google account; the free tier is enough.*
2. **雲端硬碟至少約 12 GB 的空間**（免費帳號有 15 GB）：存訓練進度與成果。**不想讓 Colab 讀寫你的整個雲端硬碟？** 第 2 步可以改存到
   你自己的 Hugging Face 私人 repo（token 只給那一個 repo 的權限），見第 2 步。 *About 12 GB free on Google Drive. If you do not want
   Colab to have your whole Drive, step 2 can keep progress in your own private Hugging Face repo instead.*
3. **時間與耐心。** 我們**預估**（尚未在 T4 上實測）每個訓練步驟約 20 到 35 秒，全部 @@STEPS@@ 步約 @@HOURS@@ 小時。
   免費版的 GPU 會被中斷、也有每日用量上限，所以通常要分成好幾次、好幾天完成；**每次中斷後都會自動從上次的進度接續**
   （看下面的「斷線之後」）。 *Estimated, not yet measured on a T4: 20 to 35 s per step, @@HOURS_EN@@ hours for the @@STEPS@@ steps. The free
   tier disconnects and has a daily quota, so it takes several sessions; every disconnect resumes where it stopped.*
4. **瀏覽器的這個分頁要一直開著**，電腦不要睡眠。 *Keep this browser tab open and the computer awake.*

## 全部步驟與大約時間 · The steps and how long each takes

| 步驟 Step | 做什麼 What | 約多久 About |
|---|---|---|
| 1 | 切換到 GPU、檢查真的拿到 GPU *get a GPU and check it* | 1 分鐘 |
| 2 | 選擇進度存哪裡、並連接 *choose where progress is kept, and connect* | 1 分鐘（雲端硬碟要按幾個允許） |
| 3 | 填設定、看有沒有上次的進度 *settings, look for earlier progress* | 幾秒 |
| 4 | 安裝需要的套件 *install packages* | 3 到 5 分鐘 |
| 5 | 下載訓練資料 *download the data* | 5 到 15 分鐘 |
| 6 | （選用）你自己的錄音 *optional: your own recordings* | 幾秒 |
| 7 | 準備詞彙、組出訓練資料 *vocabulary and the training mix* | 2 到 5 分鐘 |
| 8 | **訓練** *train* | **@@HOURS@@ 小時（可分次）** |
| 9 | 合併並轉成 CTranslate2 *merge and convert to CTranslate2* | 10 到 20 分鐘 |
| 10 | 轉成 ggml *convert to ggml* | 10 到 15 分鐘 |
| 11 | 取得成果、在 WhisperNib 裡安裝 *get the files, install in WhisperNib* | 幾分鐘 |

> **第一次用，建議先跑一次「煙霧測試」**：在第 3 步把 `SMOKE_TEST` 打勾，整條路只訓練 20 步（估計約 1 小時，大部分是下載與轉換），
> 確認每一格都通，再把它取消勾選、換一個 `RUN_NAME` 做正式訓練。
> *First time? Tick `SMOKE_TEST` in step 3: the whole chain runs with only 20 training steps (estimated at about an hour, mostly downloads and conversion).
> Once everything works, untick it and use a new `RUN_NAME` for the real run.*

## 斷線之後怎麼辦 · After a disconnect

免費版的 Colab 在你離開太久（閒置）、或連續使用滿約 12 小時、或用量超過額度時，會把你的「執行階段」收回去。
收回之後**電腦上暫存的檔案全部消失，但存在雲端硬碟的進度不會**。你要做的只有：

1. 重新打開這個 notebook（從 GitHub 的連結、或你的雲端硬碟裡的副本）。
2. 選單 **「執行階段 → 全部執行」**（快捷鍵 `Ctrl+F9`；Mac 是 `Cmd+F9`）。
3. 第 2 步會再跳出「連接 Google 雲端硬碟」的視窗，按允許（若你在第 2 步選的是 Hugging Face：不會跳視窗，token 從 Colab 的 Secrets 讀）。
4. 到第 8 步會看到一行「在 Drive 找到上次的進度：第 N 步的 checkpoint，訓練會從那裡接續，不是重頭開始」，然後繼續。
   最多損失一個 checkpoint 之間的步數（預設 100 步，約 40 分鐘）。

*Colab takes your runtime back when you are idle for long, after about 12 hours of use, or when the quota is used up.
Files on the temporary disk are gone, but progress saved on Drive is not. Re-open the notebook, choose
Runtime → Run all (Ctrl+F9), allow Drive again (with the Hugging Face option there is nothing to allow: the token is read from
Secrets), and step 8 prints "Found progress from last time ... continue from there". At most one checkpoint interval
(default 100 steps, about 40 minutes) is lost.*

```
示意：重新連線後第 8 步的第一行 · What step 8 prints after you come back
在 Drive 找到上次的進度：第 900 步的 checkpoint。訓練會從那裡接續，不是重頭開始。
Found progress from last time: the checkpoint at step 900. Training will continue from there, not start over.
```

在 Kaggle 上：Kaggle 沒有雲端硬碟，進度存在 `/kaggle/working`；session 結束後要把上次的輸出加為這個 notebook 的 Input，
並在第 3 步填 `KAGGLE_PREVIOUS_OUTPUT`。細節見 [`docs/colab-training.md`](https://github.com/iblislin/whisper-nib/blob/main/docs/colab-training.md)。

**隱私 · Privacy.** 預設的資料全部是公開的。若你在第 6 步加入自己的錄音，它們只會留在你自己的雲端硬碟與這個
Colab 執行階段（Google 的機器），不會上傳到別處；但訓練出來的模型可能「記住」錄音裡的字句，所以**請不要公開發佈**含有私人錄音的模型。
*The default data is public. Your own recordings, if you add them in step 6, stay in your Drive and
in this Google-run Colab runtime; they are uploaded nowhere else. A model trained on private recordings can memorise
phrases from them, so do not publish it.*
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

**訓練已經完成了？那就不需要 GPU。** 只有第 8 步的訓練需要 GPU；第 9 到 11 步（合併、轉成 CTranslate2 與 ggml）在沒有 GPU 的
執行階段也能跑，所以訓練完成後，**請把執行階段改成 CPU 再做轉檔**（這個 notebook 預設要 T4，所以要自己切換：選單 **「執行階段」→「變更執行階段類型」**，
硬體加速器選 **「CPU」**，按「儲存」），把免費的 GPU 額度留給訓練。沒有 GPU 時這一格會說
「沒有 GPU：無法訓練，但訓練完成後的轉檔步驟仍可以執行」並繼續；第 3 步看到訓練已完成就讓你往下做，還沒完成就停下來。

*Colab starts without a GPU. Runtime → Change runtime type → Hardware accelerator → T4 GPU → Save (this restarts the
runtime, so do it first), then run the cell below. Colab may warn that the notebook was not authored by Google;
choose "Run anyway". If T4 is greyed out or no GPU is found, the free quota is used up for now: try again in a few
hours, or use Kaggle (see the FAQ). Once training has finished you do not need a GPU: only step 8 does, and steps 9 to 11
(merge, CTranslate2, ggml) run on a CPU runtime, which keeps the free GPU quota for training. This notebook asks for a T4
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

**為什麼需要？** Colab 的電腦是暫時的：斷線後它上面的檔案全部消失。訓練進度（checkpoint）和組好的訓練資料清單
必須放在**斷線後還在的地方**，這樣才能接續。你有兩個選擇（下面這一格的 `CHECKPOINT_STORE`）：

| 選項 | 做法 | 取捨 |
|---|---|---|
| `drive`（預設） | 連接你的 Google 雲端硬碟，進度與成果放在 `我的雲端硬碟/whisper-nib-train/<你的 RUN_NAME>/`。 | 最簡單。**但 Colab 的授權一定是整個雲端硬碟的讀寫，沒辦法只限一個資料夾**；這個 notebook 只動上面那個資料夾，這是它的行為，不是 Google 替你設的限制。 |
| `huggingface` | 不連接雲端硬碟。進度存在你自己的 Hugging Face **私人 repo**，用一個**只對那一個 repo 有寫入權限**的 token 存取。 | 權限最小。要先在 Hugging Face 做一次設定（見下），資料夾 `logs/`、NTUML 暫存不會備份，斷線後要重新下載。 |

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

下面這一格的欄位都有預設值，**第一次不用改任何東西**（除非要打勾 `SMOKE_TEST` 先試跑）。每個欄位的意思：

| 欄位 | 意思 |
|---|---|
| `RUN_NAME` | 這次訓練的名字，也是雲端硬碟裡的資料夾名。**同一次訓練斷線後重來，請用同一個名字**，才會接續；想重頭開始就換一個新名字。 |
| `SMOKE_TEST` | 打勾＝只訓練 20 步來測試整條路，估計約 1 小時。測完請取消勾選並換新的 `RUN_NAME`。 |
| `BASE_MODEL` | 起點模型，預設 `openai/whisper-large-v3`（Apache-2.0 授權，美國）。 |
| `MAX_STEPS` | 總共訓練幾步，預設 @@STEPS@@：資料約 @@ROWS_APPROX@@ 筆，@@STEPS@@ 步讓每筆資料被看的次數和 r3.2 一樣（約 @@PASSES@@ 輪）。**想少花時間可以調小**：每少 100 步約少 0.6 到 1 小時，只是看的輪數變少；這個值可以在續訓時改（它不在不能改的清單裡）。 |
| `BATCH_SIZE` × `GRAD_ACCUM` | 每步的樣本數必須是 32（4×8、8×4、16×2…）。**T4 的記憶體小，預設 4×8；若第 8 步說記憶體不足，改成 2×16。** 注意：開始訓練之後再改這兩個，會被拒絕接續（見常見問題）。 |
| `CHECKPOINT_EVERY` | 每幾步存一次進度到雲端硬碟，預設 100（約 40 分鐘）。 |
| `CTC_WEIGHT` | （實驗用）CTC 輔助 loss 的權重，0 到 1，預設 **0＝關閉**，訓練和以前完全一樣。大於 0（例如 0.1 到 0.3）時，encoder 後面多接一層只在訓練時用的字元 CTC 頭，總 loss ＝ (1 − 權重)×CE ＋ 權重×CTC；匯出的模型不含這一層，和一般模型完全相同。開始訓練之後再改它會被拒絕接續。 |
| `DATASET_REPO` | 公開資料的位置（Hugging Face）。 |
| `USE_NTUML` | 是否下載臺大機器學習課程錄音（真人、中英夾雜，約 4 GB 下載、只保留 3,000 段）。取消勾選會少掉這份真人語音。 |
| `USER_RECORDINGS_DIR` | （選用）你自己的錄音所在的雲端硬碟資料夾，見第 6 步。留空＝不用。 |
| `MAKE_GGML_Q8` / `MAKE_GGML_F16` | 要不要產生給 Windows 版 WhisperNib 用的 ggml 檔（q8_0 較小，f16 較大較精確）。雲端硬碟空間緊時只留 q8_0。 |
| `KAGGLE_PREVIOUS_OUTPUT` | 只有 Kaggle 的第二次以後才需要，見上面的說明。 |

*Every field has a sensible default; the first time you can leave all of them. `RUN_NAME` names the run and its Drive
folder: after a disconnect use the SAME name to resume, a NEW name to start over. `BATCH_SIZE` x `GRAD_ACCUM` must be 32; a T4
is small, so the default is 4 x 8 (use 2 x 16 if step 8 reports out-of-memory). Changing them after training has
started makes the trainer refuse to resume. `SMOKE_TEST` runs 20 steps to test the whole chain.*

這一格也會印出：雲端硬碟與暫存硬碟剩多少空間，以及**有沒有找到上次的進度**。
*It also prints the free space and whether earlier progress was found.*
""")

code(r'''
#@title 3. 設定 · Settings
RUN_NAME = "real-large-v3"  #@param {type:"string"}
SMOKE_TEST = False  #@param {type:"boolean"}
BASE_MODEL = "openai/whisper-large-v3"  #@param {type:"string"}
MAX_STEPS = @@STEPS_RAW@@  #@param {type:"integer"}
BATCH_SIZE = 4  #@param {type:"integer"}
GRAD_ACCUM = 8  #@param {type:"integer"}
CHECKPOINT_EVERY = 100  #@param {type:"integer"}
CTC_WEIGHT = 0.0  #@param {type:"number"}
DATASET_REPO = "iblislin/whisper-zhtw-train-real"  #@param {type:"string"}
USE_NTUML = True  #@param {type:"boolean"}
USER_RECORDINGS_DIR = ""  #@param {type:"string"}
USER_COPIES = 1  #@param {type:"integer"}
MAKE_GGML_Q8 = True  #@param {type:"boolean"}
MAKE_GGML_F16 = False  #@param {type:"boolean"}
KAGGLE_PREVIOUS_OUTPUT = ""  #@param {type:"string"}
DOWNLOAD_Q8_IN_BROWSER = False  #@param {type:"boolean"}

CAP_TOTAL = None
if SMOKE_TEST:
    RUN_NAME = RUN_NAME if RUN_NAME.endswith("-smoke") else RUN_NAME + "-smoke"
    MAX_STEPS, CHECKPOINT_EVERY, CAP_TOTAL = 20, 10, 400
    print("煙霧測試：只訓練 20 步（資料縮成 400 筆）。 Smoke test: 20 steps on 400 rows.")
ch.save_settings(globals())      # every form value, for the cells that must run again after a runtime restart

paths = ch.plan_paths(PLATFORM, RUN_NAME, store=CHECKPOINT_STORE)          # also checks the name
ch.train_command(TOOLS, paths, batch_size=BATCH_SIZE, grad_accum=GRAD_ACCUM, ctc_weight=CTC_WEIGHT)   # BATCH_SIZE x GRAD_ACCUM must be 32; CTC_WEIGHT 0 to 1
paths.make_dirs()
if PLATFORM == "kaggle" and KAGGLE_PREVIOUS_OUTPUT:
    ch.restore_previous_output(KAGGLE_PREVIOUS_OUTPUT, paths)
store.restore(paths)       # Hugging Face option: fetch the progress of an earlier session BEFORE anything is saved; Drive: nothing to do

print(f"成果與進度的資料夾 · Progress and results: {paths.persist}")
free_keep, free_work = ch.free_gb(paths.persist), ch.free_gb(paths.work)
if store.name == "drive":
    print(f"雲端硬碟剩 {free_keep:.0f} GB（建議 12 GB 以上）；暫存硬碟剩 {free_work:.0f} GB（需要約 20 GB）。")
    if free_keep < 12:
        print("⚠ 雲端硬碟空間可能不夠：請先清出空間，或把 MAKE_GGML_F16 取消勾選。 Drive may be too full: free some space or untick MAKE_GGML_F16.")
else:
    print(f"暫存硬碟剩 {free_work:.0f} GB（需要約 20 GB）。Hugging Face repo 約需 10 GB（估計）的私人儲存空間，請確認你的帳號夠用。 "
          "Estimated 10 GB of private storage in the Hugging Face repo: check your account has room.")
if free_work < 20:
    print("⚠ 暫存硬碟空間不足。 Not enough scratch disk.")

status = ch.resume_status(paths, where=store.label)
print(status["zh"])
print(status["en"])
gpu_verdict = ch.judge_gpu(ch.query_gpus(), PLATFORM)[0]
blocked = ch.no_gpu_gate(gpu_verdict, status["kind"])     # #74: without a GPU only a finished training goes on
if blocked:
    raise RuntimeError(" ".join(blocked))
if gpu_verdict != "ok":
    print("→ 沒有 GPU、訓練已完成：請執行第 4 步，然後直接跳到第 9 步（第 5 到 8 步只是訓練用的）。 "
          "No GPU, training finished: run step 4, then go straight to step 9 (steps 5 to 8 are for training only).")
''', boot="nopaths")

# =============================================================================================
md(r"""
## 第 4 步 · 安裝需要的套件 · Step 4: install the packages

這一格安裝**指定版本**的 `transformers`、`peft`、`ctranslate2`、`faster-whisper`（跟訓練 r3.2 時用的版本相同，結果才可重現）。
約 3 到 5 分鐘，會印出很多文字，**看到最後一行「安裝完成」就好**。若 Colab 跳出「需要重新啟動執行階段」的按鈕，
按它，然後**從第 3 步再往下執行**（第 1、2 步不必重做）。重新啟動會忘掉所有變數，所以第 3 步起的每一格開頭都會自己重新載入程式碼，
並取回你在第 2、3 步填過的設定（存在這台電腦上的一個小檔案，不含 token）；雲端硬碟也不會再被連接一次。

*Pinned versions (the ones r3.2 was trained with) so that the result is reproducible. About 3 to 5 minutes and a lot of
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
## 第 5 步 · 下載訓練資料 · Step 5: download the training data

訓練資料是兩份公開的真人語音。**第一份（Common Voice 17.0 台灣華語，CC0）**已經整理成一個公開的 Hugging Face 資料集
（`DATASET_REPO`；裡面有 train、dev 多出來的 @@DEV_EXTRA@@ 段、以及未驗證錄音中通過「語音辨識回讀檢查」的 @@OTHER@@ 段，
挑法見 `docs/train-data-licences.md`），這一格直接下載、核對檢查碼、解壓縮，約 @@DL_GB@@ GB。**第二份（臺大機器學習課程錄音 NTUML2021）**
依授權說明不由本專案轉發，這一格改從**原作者的位置**下載 13 個檔案、每次只留一個、最後只保留需要的 3,000 段（約 4 GB 下載，5 到 15 分鐘）；
抽出的結果會存一份到雲端硬碟，**斷線重來時不必再下載一次**。每一份的來源與授權、以及為什麼**不用合成語音**，
寫在 [`docs/train-data-licences.md`](https://github.com/iblislin/whisper-nib/blob/main/docs/train-data-licences.md)。

*The data is two public real-speech sources. Common Voice 17.0 zh-TW (CC0) is hosted as one public Hugging Face dataset;
this cell downloads, checksums and extracts it (about @@DL_GB@@ GB; besides train it holds the dev clips beyond the 300
loss-logging ones and the unvalidated clips that a read-back check kept, @@DEV_EXTRA@@ and @@OTHER@@ clips). NTUML2021 is not redistributed by the project: the
cell fetches it from its original location, one shard at a time, and keeps only the 3,000 clips the recipe uses
(about 4 GB of download). The extracted slice is cached on Drive so a reconnect does not download it again. Synthetic
speech is no longer used; the reason is in the licence document.*
""")

code(r'''
#@title 5. 下載資料 · Download the data
import os, shutil, subprocess, sys, tarfile

# --- the public data set: Common Voice zh-TW ----------------------------------------------------
marker = os.path.join(paths.data, "cv-zhtw", "dev", ".extracted")
if not os.path.isfile(marker):
    from huggingface_hub import snapshot_download
    print(f"下載 {DATASET_REPO} …")
    try:
        snapshot_download(repo_id=DATASET_REPO, repo_type="dataset", local_dir=paths.data)
    except Exception as e:
        raise RuntimeError(f"下載 {DATASET_REPO} 失敗（{type(e).__name__}）。請確認第 3 步的 DATASET_REPO 拼對了、網路正常；"
                           "若資料集尚未公開，請到 GitHub issue #74 詢問。 "
                           "Download failed; check DATASET_REPO and the network.") from e
    ok, problems = ch.verify_sha256sums(paths.data)
    if problems:
        raise RuntimeError("檢查碼不符，檔案可能損壞，請刪掉 /content/work/data 後重新執行這一格： " + "; ".join(problems[:5]))
    print(f"檢查碼全部相符（{ok} 個檔案）。 All {ok} checksums match.")
    for sub in ["train", "dev"] + list(ch.CV_SUBSETS[1:]):
        folder = os.path.join(paths.data, "cv-zhtw", sub)
        if os.path.isdir(folder):
            n = ch.extract_shards(folder)
            print(f"  cv-zhtw/{sub}: 解壓縮 {n} 個檔案 · extracted {n} files")
else:
    print("公開資料已經在這台電腦上。 The public data is already here.")

# --- NTUML2021: from its original location, cached on Drive ----------------------------------
ntuml_dir = os.path.join(paths.data, "ntuml2021", "train")
os.makedirs(ntuml_dir, exist_ok=True)
ntuml_cache = os.path.join(paths.cache_dir, "ntuml2021-subset.tar")
if not USE_NTUML:
    open(os.path.join(ntuml_dir, "manifest.jsonl"), "w").close()      # an empty manifest: the slice is simply absent
    print("沒有使用 NTUML2021（USE_NTUML 沒勾）：訓練資料會少掉這份真人語音。 NTUML2021 skipped: the mix has no NTUML2021 clips.")
elif os.path.isfile(os.path.join(ntuml_dir, "manifest.jsonl")):
    print("NTUML2021 已經在這台電腦上。 Already here.")
elif os.path.isfile(ntuml_cache):
    print("從雲端硬碟的暫存還原 NTUML2021 … Restoring NTUML2021 from the Drive cache ...")
    ch.safe_extract(ntuml_cache, ntuml_dir)
else:
    print("從原作者的位置下載 NTUML2021（約 4 GB，5 到 15 分鐘；每次只留一個檔案）…")
    code_, tail = ch.run_logged([sys.executable, os.path.join(TOOLS, "fetch_ntuml_subset.py"), "--out", ntuml_dir,
                                 "--shard-cache", os.path.join(paths.work, "_ntuml_shard")],
                                os.path.join(paths.logs_dir, "fetch-ntuml.log"), tail=8)
    print("\n".join(tail))
    if code_ != 0:
        raise RuntimeError("下載 NTUML2021 失敗：請再執行一次這一格；若一直失敗，可取消勾選第 3 步的 USE_NTUML。 Download failed: run again, or untick USE_NTUML.")
    ch.pack_dir(ntuml_dir, ntuml_cache)
    if store.name == "drive":
        print("已存一份到雲端硬碟，下次不必再下載。 Cached on Drive.")
    else:
        print("暫存在這台電腦上（Hugging Face 選項不備份它，斷線後會重新下載）。 Cached on this runtime only; after a disconnect it is downloaded again.")
shutil.rmtree(os.path.join(paths.work, "_ntuml_shard"), ignore_errors=True)
print(f"資料準備好了。 Data ready: {ch.dir_size_gb(paths.data):.1f} GB")
''', boot=True)

# =============================================================================================
md(r"""
## 第 6 步（選用）· 用你自己的錄音 · Step 6 (optional): your own recordings

**預設不需要。** 只用上面的公開資料訓練出來的模型，沒有任何人的聲音。如果你想讓模型更習慣**你的聲音與你常說的詞**，
可以加入自己的錄音。做法：

1. 在 Google 雲端硬碟建一個資料夾（例如 `我的雲端硬碟/my-recordings`），裡面放：
   * `wav/` 子資料夾：每段一個 **16 kHz 單聲道 wav** 檔，每段**不超過 30 秒**；
   * `user_set.jsonl`：每行一段，格式 `{"audio": "檔名.wav", "text": "這段錄音說了什麼", "duration": 秒數}`
     （`audio` 只寫檔名，不含資料夾）。
2. 回到第 3 步，把 `USER_RECORDINGS_DIR` 填成那個資料夾在 Colab 裡的路徑，例如 `/content/drive/MyDrive/my-recordings`，
   並重新執行第 3 步。
3. 執行下面這一格：它只檢查格式，**只印筆數，不會印出你的文字內容**。

**隱私：** 你的錄音只會留在你自己的雲端硬碟與這個 Colab 執行階段，不會送到其他地方。但訓練好的模型可能記住你說過的句子，
所以**不要公開發佈**這個模型。`USER_COPIES` 是你的錄音在訓練資料裡重複幾次（預設 1；錄音很少時可試 4，r4 就是用 4）。
想更換、增加錄音時請用**新的 `RUN_NAME`** 重新訓練（資料變了，舊的進度就不能接續）。
**第 2 步選了 `huggingface` 的話沒有雲端硬碟**：錄音資料夾要放在 Colab 這台電腦上（用左邊「檔案」面板上傳，例如 `/content/my-recordings`），
而斷線後它會消失，每次重新連線都要再上傳一次（內容必須和第一次完全相同，否則第 7 步會拒絕接續）；不想這麼麻煩就選 `drive`。

*Optional. Put a folder on Drive with a `wav/` folder (16 kHz mono, at most 30 s each) and a `user_set.jsonl`, one
`{"audio": "name.wav", "text": "...", "duration": seconds}` per line; set `USER_RECORDINGS_DIR` in step 3 to its
`/content/drive/MyDrive/...` path. The cell only checks the format and prints counts, never your text. The recordings stay in your
Drive and this runtime. A model trained on them can memorise phrases: do not publish it. Changing the recordings
needs a new `RUN_NAME`.*
""")

code(r'''
#@title 6. 檢查你自己的錄音（選用）· Check your own recordings (optional)
if USER_RECORDINGS_DIR.strip():
    n_rows, problems = ch.check_user_set(USER_RECORDINGS_DIR.strip())
    if problems:
        raise RuntimeError("你的錄音資料夾有問題： " + "; ".join(problems))
    print(f"找到 {n_rows} 段錄音，格式都正確；訓練資料裡會放 {USER_COPIES} 份。 {n_rows} recordings, format OK, x{USER_COPIES} in the mix.")
else:
    print("沒有使用自己的錄音（USER_RECORDINGS_DIR 是空的）。這是預設。 Not using own recordings (the default).")
''', boot=True)

# =============================================================================================
md(r"""
## 第 7 步 · 準備詞彙、組出訓練資料 · Step 7: vocabulary and the training mix

**詞彙檔。** r3.2 的訓練會讓模型也學會「前面帶著提示詞」的情況（WhisperNib 的 hotwords 就是這樣用的）。這一格先在雲端硬碟
建立兩個**範例詞彙檔**（`vocab/hotwords.txt` 與 `vocab/terms.txt`）。想用你自己常說的詞，請**在開始訓練之前**到雲端硬碟打開這兩個檔、改成你的詞，
再執行這一格。**開始訓練之後不要再改它們**（改了就不能接續，原因見常見問題）；檔案已存在時這一格不會覆蓋它們。
格式見 [`tools/gpu-train/README.md`](https://github.com/iblislin/whisper-nib/blob/main/tools/gpu-train/README.md)。

**組出訓練資料。** 這一格把兩份真人語音混在一起（Common Voice：train @@CV_TRAIN@@、dev 多出來的 @@DEV_EXTRA@@、過濾後的 other @@OTHER@@；
加 NTUML2021 的 @@NTUML@@ 筆，共約 @@ROWS_APPROX@@ 筆；NTUML 與 Common Voice train 的抽樣與 r3.2 相同），
做標點與空白的正規化，並跑兩道檢查，**只印筆數**。沒有合成語音，所以資料裡的標點比 r3.2 少，訓練出來的模型也可能比 r3.2 少加標點。
組好的清單存一份到雲端硬碟；斷線重來時會重組並**核對跟上次是否完全相同**（不同就不能接續，這一格會直接告訴你）。

*Vocabulary: two example files are created on Drive (`vocab/hotwords.txt`, `vocab/terms.txt`). To use your own words, edit them BEFORE
training starts; never after (a resume is refused when they change). Existing files are never overwritten. The mix:
the two real-speech sources are combined (the same sampling as r3.2), normalised and checked (counts only). Without
synthetic speech the labels carry less punctuation than in r3.2, so the model may punctuate less. A copy is kept on Drive
and a rebuild after a reconnect is compared with it.*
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

# --- the mix ----------------------------------------------------------------------------------
USER_MANIFEST, USER_AUDIO_ROOT = ch.user_set_paths(USER_RECORDINGS_DIR)      # (None, None) when step 6 had nothing to check
subsets = [s for s in ch.CV_SUBSETS if os.path.isfile(os.path.join(paths.data, "cv-zhtw", s, "manifest.jsonl"))]
if subsets != list(ch.CV_SUBSETS):
    print("⚠ 資料集裡沒有 " + ", ".join(set(ch.CV_SUBSETS) - set(subsets)) + "：這次的訓練資料比預設少。 Some Common Voice subsets are missing from the dataset.")
cmd = ch.mix_command(TOOLS, paths, python=sys.executable, user_manifest=USER_MANIFEST,
                     user_audio_root=USER_AUDIO_ROOT, user_copies=USER_COPIES, cap_total=CAP_TOTAL, cv_subsets=subsets)
code_, tail = ch.run_logged(cmd, os.path.join(paths.logs_dir, "build-mix.log"), tail=6)
if code_ != 0:
    print("\n".join(tail))
    raise RuntimeError("組訓練資料失敗，錯誤在上面（也存在雲端硬碟的 logs/build-mix.log）。 Building the mix failed.")
with open(os.path.join(paths.mix_work, "mix_summary.json"), encoding="utf-8") as f:
    s = json.load(f)
per = ", ".join(k + " " + str(v["n"]) for k, v in s["cv_per_manifest"].items())
print(f"訓練資料 {s['n_total_training_samples']} 筆：Common Voice {s['n_cv_train']}（{per}）、"
      f"NTUML2021 {s['n_ntuml_after_sample']}、你的錄音 {s['n_user_in_mix']}；開發集 {s['n_dev_rows_written']}")
passes = MAX_STEPS * 32 / max(1, s["n_total_training_samples"])
print(f"{MAX_STEPS} 步 × 32 ＝ 看完整份資料 {passes:.1f} 輪 · {MAX_STEPS} steps of 32 = {passes:.1f} passes over the mix")

# --- the two gates of the round 3.2 pipeline (counts only) -------------------------------------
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

# --- compare with the copy kept on Drive ---------------------------------------------------------
verdict = ch.compare_mix(paths.mix_dir, paths.mix_work)
if verdict == "different" and ch.list_checkpoints(paths.checkpoint_dir):
    raise RuntimeError("這次組出來的訓練資料和上次訓練時的不一樣（資料集、NTUML 或你的錄音變了？）。"
                       "訓練器會拒絕接續。若是你有意更換資料，請在第 3 步用新的 RUN_NAME 重新開始；"
                       "若沒有，請確認第 3 步的設定與上次完全相同。 The mix differs from the one the checkpoints were trained on: "
                       "use a new RUN_NAME for new data, or restore the earlier settings.")
ch.persist_mix(paths.mix_work, paths.mix_dir)
print({"new": f"訓練資料清單已存到{store.where}。", "same": "訓練資料和上次完全相同，可以接續。",
       "different": f"（沒有進度，已更新{store.where}上的清單。）"}[verdict])
store.sync(paths)      # Hugging Face option: the mix list and the vocabulary go to the repo now; Drive: nothing to do
''', boot=True)

# =============================================================================================
md(r"""
## 第 8 步 · 訓練（這一格會跑很久）· Step 8: train (this cell runs for hours)

按 ▶ 之後，這一格會一直「執行中」，直到訓練完成（或被斷線）。它每分鐘更新一行進度，形如：

```
03:41:12  第 640/@@STEPS_RAW@@ 步 (@@PCT640@@%) | loss 1.234 | 預計還要 2 小時 33 分 | （從第 500 步接續） | 最近的 checkpoint：第 500 步
```

* **loss** 應該慢慢下降（一開始可能大於 1，之後會到 0.3 左右）；若變成 `nan` 或一直不動，請停止並回報。
* **預計還要** 是只看這一次連線算出來的估計。
* 前 5 到 10 分鐘只有「載入模型與資料」，**沒有進度行是正常的**。
* 每 100 步（約 40 分鐘）會把完整進度存到雲端硬碟（約 1 到 1.5 GB），所以**中途斷線不會從頭來過**。
  （第 2 步選了 `huggingface` 的話，是存到你的私人 repo：新的 checkpoint 一出現就上傳，訓練器刪掉的舊 checkpoint 也會從 repo 刪掉。）
* 想中途**停止**：按這一格左邊的 ■。已存的進度都還在，之後重新執行這一格就會接續。
* 也可以從手機或另一台電腦看進度：雲端硬碟 `whisper-nib-train/<RUN_NAME>/checkpoints/progress.json`。

**斷線了？** 照最上面「斷線之後」的步驟：重新打開 → 「全部執行」→ 允許雲端硬碟，這一格會印出「在 Drive 找到上次的進度」並接續。
訓練結束時這一格會印「訓練完成」，然後才做第 9 步。

*Runs until training finishes or the runtime is cut. One progress line per minute; no line for the first 5 to 10 minutes is
normal. A full checkpoint (1 to 1.5 GB) goes to Drive every 100 steps, so a disconnect never restarts from zero. Stop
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
    cmd = ch.train_command(TOOLS, paths, base_model=BASE_MODEL, max_steps=MAX_STEPS, batch_size=BATCH_SIZE,
                           grad_accum=GRAD_ACCUM, checkpoint_every=CHECKPOINT_EVERY, python=sys.executable,
                           ctc_weight=CTC_WEIGHT)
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
        print(f"\n訓練完成（第 {prog.get('step')} 步）。請繼續第 9 步。 Training finished; go on to step 9.")
    else:
        store.sync(paths)
        tail = ch.log_tail(log_path, 25)
        print("\n".join(tail))
        text = "\n".join(tail)
        if "RESUME REFUSED" in text:
            why = "訓練器拒絕接續：第 3 步的設定（或資料、詞彙檔）和上次不同，上面列出了差異。請改回上次的設定，或用新的 RUN_NAME 重新開始。"
        elif "out of memory" in text.lower():
            why = "GPU 記憶體不足。請把第 3 步改成 BATCH_SIZE=2、GRAD_ACCUM=16，並用新的 RUN_NAME 重新開始（這兩個值改了就不能接續舊進度）。"
        else:
            why = f"訓練器結束了（代碼 {code_}），上面是最後幾行輸出。若是連線被收回，照「斷線之後」重新執行即可接續。"
        raise RuntimeError(why)
''', boot=True)

# =============================================================================================
md(r"""
## 第 9 步 · 合併並轉成 CTranslate2 · Step 9: merge and convert to CTranslate2

訓練出來的只是一個小的「LoRA 附加層」。這一格把它**合併回 `whisper-large-v3`** 成完整的模型，再轉成 **CTranslate2**
格式（Linux 版 WhisperNib 與 faster-whisper 用），並實際載入一次確認它能用。約 10 到 20 分鐘；輸出很長，所以只顯示最後幾行，
完整紀錄在雲端硬碟的 `logs/`。成果放在雲端硬碟的 `outputs/<名字>-ct2/`（約 3 GB）。

**沒有 GPU 也可以。** GPU 額度用完、或想把額度留給訓練時，選單 **「執行階段」→「變更執行階段類型」**，硬體加速器選 **「CPU」**，按「儲存」
（這個 notebook 預設要 T4，不會自己換）。合併與轉換本來就在一般記憶體（RAM）裡做，不用 GPU；只有最後的載入檢查會用 GPU，沒有 GPU 時改在 CPU 上以
int8 載入（CTranslate2 在 CPU 上不支援 float16，int8 佔的記憶體也最少）。在 CPU 執行階段上要花多久，我們還沒有實測。
**記憶體：**Google 不公佈免費執行階段有多少 RAM，也不保證（Colab 的常見問題說資源不保證、上限會變動），實際的數字請看右上角的
「RAM／磁碟」指示。合併、轉換、載入檢查與第 10 步是一個接一個的獨立程式，記憶體不會疊加；GPU 執行階段上它們用的也是同一份 RAM，
所以換成 CPU 執行階段，只多了載入檢查這一項。若 Colab 說工作階段因為 RAM 用完而當機：重新執行第 1 到 4 步，再執行這一格；
已經存到 `outputs/` 的成果不會重做。

*Merges the small LoRA adapter back into whisper-large-v3, converts it to CTranslate2 (Linux WhisperNib, faster-whisper) and
loads it once as a check. About 10 to 20 minutes. Result: `outputs/<name>-ct2/` on Drive (about 3 GB).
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

adapter = ch.find_final_adapter(paths)
if adapter is None:
    raise RuntimeError("找不到訓練完成的結果：請先讓第 8 步跑到「訓練完成」。 No finished training found: complete step 8 first.")
names = ch.output_names(RUN_NAME)
ct2_final = os.path.join(paths.outputs_dir, names["ct2"])
merged = os.path.join(paths.merge_work, "merged-hf")
ct2_tmp = os.path.join(paths.merge_work, "ct2")
ct2_done = os.path.isfile(os.path.join(ct2_final, "model.bin"))
need_merged = (MAKE_GGML_Q8 or MAKE_GGML_F16) and not os.path.isdir(merged)

if ct2_done and not need_merged:
    print(f"CTranslate2 模型已經在 {ct2_final}。 Already done.")
else:
    shutil.rmtree(paths.merge_work + "/ct2", ignore_errors=True)
    print("合併、轉換、載入檢查中（10 到 20 分鐘）…")
    code_, tail = ch.run_logged(["bash", os.path.join(TOOLS, "merge_and_convert.sh"), adapter, merged, ct2_tmp, BASE_MODEL],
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
## 第 10 步 · 轉成 ggml（給 Windows 版 WhisperNib）· Step 10: convert to ggml (for WhisperNib on Windows)

Windows 版 WhisperNib 用 whisper.cpp，要 **ggml** 格式的單一檔案。這一格用 whisper.cpp **v1.9.6**（跟 r3.2 發佈檔相同的版本）的轉換程式
轉成 f16，再（若 `MAKE_GGML_Q8` 有勾）量化成較小較快的 **q8_0**。需要下載兩個小專案並編譯量化工具，約 10 到 15 分鐘。
若你只用 Linux 版，可以跳過這一格（把第 3 步兩個 `MAKE_GGML_*` 都取消勾選）。

*Uses the converter of whisper.cpp v1.9.6 (the version of the r3.2 release files) to turn the merged model into ggml f16 and,
if ticked, into q8_0 (smaller and faster). It needs two small downloads and builds the quantizer. Skip this step if you only
use Linux: untick both `MAKE_GGML_*` in step 3.*
""")

code(r'''
#@title 10. 轉成 ggml · Convert to ggml
import glob, os, shutil, subprocess, sys

names = ch.output_names(RUN_NAME)
merged = os.path.join(paths.merge_work, "merged-hf")      # step 9 made it; a restarted runtime has forgotten the variable
wanted = [(MAKE_GGML_F16, "ggml_f16"), (MAKE_GGML_Q8, "ggml_q8")]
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
        print("轉成 ggml f16 …（幾分鐘，需要約 7 GB 的記憶體） converting to ggml f16 ...")
        c, tail = ch.run_logged([sys.executable, os.path.join(cpp, "models", "convert-h5-to-ggml.py"), merged, owh, ggml_dir], log, tail=4)
        if c != 0 or not os.path.isfile(f16):
            print("\n".join(tail))
            raise RuntimeError("轉成 ggml 失敗（完整紀錄：logs/ggml.log）。 ggml conversion failed.")
    if "ggml_f16" in todo:
        shutil.copyfile(f16, os.path.join(paths.outputs_dir, names["ggml_f16"] + ".part"))
        os.replace(os.path.join(paths.outputs_dir, names["ggml_f16"] + ".part"), os.path.join(paths.outputs_dir, names["ggml_f16"]))
        print("已存 f16：", names["ggml_f16"])
    if "ggml_q8" in todo:
        print("編譯量化工具並量化成 q8_0 …（約 5 到 10 分鐘） building the quantizer ...")
        c, tail = ch.run_logged(["cmake", "-S", cpp, "-B", os.path.join(cpp, "build"), "-DCMAKE_BUILD_TYPE=Release"], log, tail=4)
        if c == 0:
            c, tail = ch.run_logged(["cmake", "--build", os.path.join(cpp, "build"), "--target", "whisper-quantize", "-j", "4"], log, tail=4)
        found = glob.glob(os.path.join(cpp, "build", "**", "whisper-quantize"), recursive=True)
        if c != 0 or not found:
            print("\n".join(tail))
            raise RuntimeError("編譯量化工具失敗（完整紀錄：logs/ggml.log）。可以先只用 f16。 Building the quantizer failed; f16 still works.")
        q8 = os.path.join(ggml_dir, "ggml-model-q8_0.bin")
        c, tail = ch.run_logged([found[0], f16, q8, "q8_0"], log, tail=4)
        if c != 0 or not os.path.isfile(q8):
            print("\n".join(tail))
            raise RuntimeError("量化失敗。 Quantization failed.")
        shutil.copyfile(q8, os.path.join(paths.outputs_dir, names["ggml_q8"] + ".part"))
        os.replace(os.path.join(paths.outputs_dir, names["ggml_q8"] + ".part"), os.path.join(paths.outputs_dir, names["ggml_q8"]))
        print("已存 q8_0：", names["ggml_q8"])
    store.sync_outputs(paths)      # Hugging Face option: upload the ggml files; Drive: nothing to do
''', boot=True)

# =============================================================================================
md(r"""
## 第 11 步 · 取得成果，並在 WhisperNib 裡使用 · Step 11: get the files and use them in WhisperNib

下面這一格列出成果、告訴你它們在雲端硬碟的哪裡，並印出**在 WhisperNib 裡安裝的步驟**（Windows 與 Linux 各一份）。

**怎麼下載：** 打開 <https://drive.google.com>，進入 `我的雲端硬碟 → whisper-nib-train → <你的 RUN_NAME> → outputs`，
在檔案上按右鍵 →「下載」。檔案很大（q8_0 約 1.6 GB、CTranslate2 資料夾約 3 GB，資料夾會被壓成 zip），建議用電腦的瀏覽器下載，
並保持網路穩定。也可以在第 3 步勾選 `DOWNLOAD_Q8_IN_BROWSER`，讓這一格直接叫瀏覽器下載 q8_0 檔（只適用於 Colab）。
**第 2 步選了 `huggingface` 的話**，成果在你的私人 repo 的 `<RUN_NAME>/outputs/`：登入 huggingface.co 後從 repo 的「Files」頁下載。

*Lists the results, where they are on Drive, and prints the install steps for WhisperNib. Download from drive.google.com →
My Drive → whisper-nib-train → your run → outputs (right click → Download). Tick `DOWNLOAD_Q8_IN_BROWSER` to have the
browser fetch the q8_0 file directly (Colab only).*
""")

code(r'''
#@title 11. 成果與安裝說明 · Results and install steps
import os

names = ch.output_names(RUN_NAME)
if store.name == "drive":
    print(f"成果在雲端硬碟 / Results on Drive: {paths.outputs_dir}\n")
else:
    print(f"成果在這台電腦 {paths.outputs_dir}（斷線就消失），也已上傳到 Hugging Face 私人 repo {store.repo_id} 的 {RUN_NAME}/outputs/。 "
          "Results are on this runtime (gone after a disconnect) and uploaded to the private repo.\n")
ggml_files = []
for key in ("ggml_q8", "ggml_f16"):
    p = os.path.join(paths.outputs_dir, names[key])
    if os.path.isfile(p):
        ggml_files.append(p)
        print(f"  {names[key]}  ({os.path.getsize(p) / 1e9:.2f} GB)")
ct2_final = os.path.join(paths.outputs_dir, names["ct2"])
if os.path.isdir(ct2_final):
    print(f"  {names['ct2']}/  ({ch.dir_size_gb(ct2_final):.2f} GB)")
print()
print(ch.install_text(paths, BASE_MODEL, ct2_final, ggml_files, store=store))

if DOWNLOAD_Q8_IN_BROWSER and PLATFORM == "colab" and ggml_files:
    from google.colab import files
    files.download(os.path.join(paths.outputs_dir, names["ggml_q8"]))
''', boot=True)

md(r"""
### 清理雲端硬碟（選用）· Free Drive space (optional)

成果下載、確認能用之後，雲端硬碟上的訓練進度（`checkpoints/`，約 3 到 4.5 GB）就不再需要了。**刪掉它之後這次訓練就不能再接續**，
所以請先確認模型好用再刪。直接在 drive.google.com 刪掉 `whisper-nib-train/<RUN_NAME>/checkpoints` 資料夾即可（記得清空「垃圾桶」才會真的釋出空間）。

*Once you have downloaded and tried the model, `checkpoints/` (3 to 4.5 GB) is no longer needed. Deleting it ends the possibility
of resuming this run. Delete the folder on drive.google.com and empty the Trash.*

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

**第 8 步說 `RESUME REFUSED`** 你改了不能改的設定（`BASE_MODEL`、`BATCH_SIZE`、`GRAD_ACCUM`、資料、詞彙檔…），訓練器怕混到兩次不同的訓練。
改回上次的值，或用新的 `RUN_NAME` 重新開始。

**第 8 步說記憶體不足 / out of memory** 改成 `BATCH_SIZE=2`、`GRAD_ACCUM=16`，用新的 `RUN_NAME` 重新開始。

**我關掉分頁了 / I closed the tab** 訓練會在幾分鐘到幾十分鐘後被收回。重新打開 notebook、「全部執行」即可接續。

**怎麼知道訓練得好不好？** 這個 notebook 不做評估。把模型裝進 WhisperNib 實際聽寫幾段，與原本的 `whisper-large-v3` 比較；
有標註好的自己的錄音就更準。大約的 loss 數字見第 8 步說明。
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
