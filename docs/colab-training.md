<!-- Copyright 2026 Iblis Lin <iblis@apache.org> -->
<!-- SPDX-License-Identifier: Apache-2.0 -->

# 在 Colab（或 Kaggle）用自己的錄音微調模型 · Fine-tune the newest model on Colab or Kaggle

[![Open In Colab](https://colab.research.google.com/assets/colab-badge.svg)](https://colab.research.google.com/github/iblislin/whisper-nib/blob/main/notebooks/train_lora_colab.ipynb)

這份指南帶**從來沒用過 Colab** 的人，用免費的 Google Colab，把 WhisperNib **最新一輪的建議模型**在**自己標註過的錄音**上再微調一次（LoRA），
和原本那一輪比較，再裝進 WhisperNib。起點是哪一輪由 notebook 執行時從專案的模型清單查出，不寫死；訓練資料只有你的錄音，**沒有合成語音**，也不再下載公開語音。
做法和「修正」頁的訓練 skill 在自己電腦上訓練時完全相同（同一份配方、同一組腳本），差別只在用的是 Google 或 Kaggle 的 GPU。notebook 本身每一格都有同樣的說明；這裡是整體的地圖與常見問題。
相關：issue #74（這件事的來由）、#68（訓練個人模型）、[`model-lineage.md`](model-lineage.md)（模型的系譜）、[`train-data-licences.md`](train-data-licences.md)（起點模型的資料與授權）、
[`../tools/gpu-train/README.md`](../tools/gpu-train/README.md)（訓練腳本與續訓機制）。

*A guide for someone who has never used Colab: fine-tune WhisperNib's newest recommended round (looked up when the notebook runs) with LoRA on your own
labelled recordings on free Google Colab, compare the result with that round, then install it in WhisperNib. It is the training skill's local route, with the same recipe and
the same scripts, on Google's or Kaggle's GPU. Every notebook cell carries the same explanations; this page is the map and the FAQ.*

> **隱私：用這條路就是把你的錄音和文字上傳到 Google（Colab 與雲端硬碟）或 Kaggle。** 不想這樣，請用「修正」頁的訓練 skill，在自己的電腦或主機上訓練，錄音不會離開你的機器。
> 細節見「[準備你的錄音](#準備你的錄音--prepare-your-recordings)」。 *This route UPLOADS your recordings and their text to Google or Kaggle. The training skill's local route does not.*

## 誠實的前提 · What has and has not been checked

* **還沒有人在真正的 Colab T4 或 Kaggle 上跑過這個版本。** notebook 的邏輯（每一格怎麼接、斷線後怎麼接續、各種錯誤訊息）已經用假的 GPU 與假的網路
  在本機逐格執行驗證過（`tools/gpu-train/test_notebook_rehearsal.py`）；真正的套件安裝、T4 的記憶體是否夠用、訓練速度，都**沒有量過**。
* **時間是估計**：每步 16 到 29 秒，由 V100 的實測（每步約 9 秒，16×2）推估；312 段錄音 53 步、846 段 143 步，所以約 14 到 69 分鐘。
* **記憶體**：同一份配方在 16 GB 的 V100 上量到的尖峰是 6.64 GB；T4 與 P100 沒有量過。
* **效果沒有保證，也沒有量過。** 參考點只有一個人的結果（專案的 r4：約 40 分鐘的標註錄音，本人評估集的字元錯誤率 5.98 % 降到 4.07 %），而且配方不同。
  只用幾百段錄音微調可能忘掉一些原本會的，所以第 11 步一定會和原本那一輪比較。
* *Nobody has run this version on a real Colab T4 or on Kaggle: the cell logic was rehearsed locally against fakes, but the package installation, the
  T4 memory fit and the speed are unmeasured. Times are estimates from a V100; the 6.64 GB peak was measured on a V100. The benefit is not guaranteed, which is why step 11
  compares the result with the round it started from.*

## 你需要什麼 · What you need

1. 一個 **Google 帳號**，免費版就夠，不需要另外申請或付費。
2. **你自己標註過的錄音與一份評估集**（見「準備你的錄音」）。10 分鐘以下太少，約 40 分鐘以上比較有意義。
3. 雲端硬碟約 **7 GB** 的空間（由檔案大小估計；免費帳號有 15 GB；先到 <https://drive.google.com> 看用量），另加你的錄音。**不想讓 Colab 讀寫你的整個雲端硬碟**的話，改用
   Hugging Face 私人 repo，就不需要雲端硬碟的空間（見後面「進度存在哪裡」一節）。
4. 一台能開瀏覽器的電腦（建議 Chrome），訓練期間分頁不要關、電腦不要睡眠。

## 全程地圖 · The whole path

| 步驟 | 做什麼 | 約多久 | 你要做的 |
|---|---|---|---|
| 0 | 打開 notebook、**儲存副本到雲端硬碟** | 1 分鐘 | 按上面的徽章；選單「檔案 → 在雲端硬碟中儲存副本」 |
| 1 | **切換到 GPU**、檢查真的拿到 | 1 分鐘 | 「執行階段 → 變更執行階段類型 → 硬體加速器 → T4 GPU → 儲存」，再按第 1 格的 ▶ |
| 2 | **選擇進度存哪裡、連接**（預設：Google 雲端硬碟；或 Hugging Face 私人 repo，見下一節） | 1 分鐘 | 雲端硬碟：跳出的視窗按「連線到 Google 雲端硬碟」→ 選帳號 → 「允許」 |
| 3 | 設定、看有沒有上次的進度 | 幾秒 | 填 `USER_RECORDINGS_DIR`（你的錄音資料夾）；想先試跑就勾 `SMOKE_TEST` |
| 4 | 安裝套件 | 3 到 5 分鐘 | 等；若跳出「重新啟動執行階段」就按，然後從第 3 步繼續 |
| 5 | 下載最新一輪的模型（約 1.6 GB），核對檢查碼 | 幾分鐘 | 等；印出用的是哪一輪 |
| 6 | 檢查你的錄音與評估集 | 幾秒到幾分鐘 | 見下面「準備你的錄音」 |
| 7 | 詞彙檔與訓練資料 | 幾秒 | （選用）先改雲端硬碟上的 `vocab/*.txt` |
| 8 | **訓練** | **約 14 到 69 分鐘（估計，看錄音量，可分次）** | 等；斷線就照下面的「斷線之後」 |
| 9 | 合併、轉成 CTranslate2 | 約 5 到 15 分鐘（估計） | 等 |
| 10 | 轉成 ggml | 約 5 到 15 分鐘（估計） | 等 |
| 11 | **和起點那一輪比較** | 沒有估計 | 看建議：保留原本的，還是換新的 |
| 12 | 取得成果、在 WhisperNib 裡安裝 | 幾分鐘 | 從雲端硬碟下載，照印出的步驟安裝 |

**第一次建議先把 `SMOKE_TEST` 打勾跑一遍**（最多只訓練 20 步，用自己的資料夾 `<RUN_NAME>-smoke`）：確認每一步都通、也看過每一格的畫面，再取消勾選做正式訓練。煙霧測試的模型不要拿來用。

### 截圖 · Screenshots

每一步的截圖在驗收時由維護者照著做一遍時補上，放在 `docs/images/colab/`（檔名如下）。補上之前，notebook 與這份指南用文字寫出選單路徑與預期的輸出。

| 檔名 | 內容 |
|---|---|
| `01-open-in-colab.png` | 徽章與「儲存副本」選單 |
| `02-runtime-type.png` | 「變更執行階段類型」視窗，選 T4 GPU |
| `03-gpu-ok.png` | 第 1 格印出「已取得 GPU」 |
| `04-drive-popup.png` | 連接雲端硬碟的授權視窗 |
| `05-settings.png` | 第 3 格的設定表單 |
| `06-training-progress.png` | 第 8 格的進度行 |
| `07-after-disconnect.png` | 重新連線、「全部執行」後第 8 格印出「在 Drive 找到上次的進度」 |
| `08-drive-outputs.png` | 雲端硬碟的 `outputs/` 資料夾 |

## 進度存在哪裡：雲端硬碟，還是 Hugging Face 私人 repo · Where progress is kept: Drive or a private Hugging Face repo

Colab 的電腦斷線後就清空，所以訓練進度（checkpoint）一定要放在斷線後還在的地方。notebook 的第 2 步讓你選（`CHECKPOINT_STORE`）：

| | `drive`（預設） | `huggingface` |
|---|---|---|
| 做法 | 用 `drive.mount()` 連接你的雲端硬碟，進度與成果放在 `我的雲端硬碟/whisper-nib-train/<RUN_NAME>/` | 進度放在你自己的 Hugging Face **私人** model repo 的 `<RUN_NAME>/` 資料夾；不連接雲端硬碟 |
| 權限 | **Colab 的授權一定是整個雲端硬碟的讀寫，沒辦法限制在一個資料夾**（這是 Colab 的做法；這個 notebook 本身只動 `whisper-nib-train/` 資料夾）。 | 一個 **Fine-grained token**，只對那一個 repo 有寫入權限；token 放在 Colab Secrets，不會被印出來，也不會出現在錯誤訊息裡。 |
| 設定難度 | 最簡單：按「允許」就好 | 要先在 Hugging Face 建 repo 與 token，再把 token 放進 Colab Secrets（下面 4 步，約 5 分鐘） |
| 斷線之後 | 從雲端硬碟接續 | 第 3 步先從 repo 取回上次的 checkpoint、訓練資料清單與詞彙檔，再接續；訓練時每分鐘檢查一次，有新的 checkpoint 就上傳，訓練器刪掉的舊 checkpoint 也從 repo 刪掉（repo 只留最新兩個，跟雲端硬碟上一樣） |
| 成果（CTranslate2、ggml） | 在雲端硬碟的 `outputs/` | 在這台 Colab 電腦（斷線就消失），同時上傳到 repo 的 `<RUN_NAME>/outputs/`，從 huggingface.co 的 repo「Files」頁下載 |
| 不會備份的 | | `logs/`；你自己的錄音資料夾不在雲端硬碟上，要自己每次重新上傳（見下） |
| 標註文字 | 訓練資料清單 `mix/` 含有你的標註文字，在你的雲端硬碟上 | 同一份清單會上傳到你的私人 repo（只有文字，沒有聲音） |
| 儲存空間 | 約 7 GB 的雲端硬碟（估計） | 約 7 GB 的 Hugging Face 私人儲存空間（估計；請確認你的帳號夠用） |

### 選 Hugging Face：四個步驟

1. 到 <https://huggingface.co/new> 建立一個 **Private** 的 model repo，例如 `你的帳號/whisper-nib-ckpt`。**建議自己先建**：第 2 步在 repo 不存在時也會建立私人 repo，
   但那需要 token 有「建立 repo」的權限，而下面的 token 為了最小權限不會給。如果 repo 已經存在但是**公開**的，第 2 步會拒絕使用它。
2. 到 <https://huggingface.co/settings/tokens> 建立 **Fine-grained** token：在 Repositories 的權限只加入上面那一個 repo、給寫入（write）權限，其他權限都不要勾。
   （這樣即使 token 外洩，別人也只能動這一個 repo，碰不到你的其他模型與帳號。）
3. 在 Colab 左邊欄的鑰匙圖示（**Secrets**）新增一個名為 `HF_TOKEN` 的密鑰、值貼上 token，並把「筆記本存取權」(Notebook access) 打開。
   **不要把 token 貼進任何一格的程式碼。**
4. 在第 2 步把 `CHECKPOINT_STORE` 選成 `huggingface`、`HF_CHECKPOINT_REPO` 填成 `你的帳號/whisper-nib-ckpt`，再按 ▶。
   印出「私人 repo … 可以使用」就成功；找不到 `HF_TOKEN` 時，這一格會用中英文列出上面的步驟。

訓練完成、下載好成果之後：把 repo 刪掉（repo 的 Settings），並到 <https://huggingface.co/settings/tokens> 撤銷那個 token、刪掉 Colab Secrets 裡的 `HF_TOKEN`。

**關於 repo 的大小：** 訓練器只留最新兩個 checkpoint，同步時把它刪掉的舊 checkpoint 也從 repo 的檔案裡刪掉；Hugging Face 的 git 紀錄仍會指著舊檔，
所以每次刪除之後 notebook 會再把 repo 的紀錄壓成一個 commit（`super_squash_history`，不可逆，對這種只放暫存進度的 repo 沒有影響）。
*這個壓縮是否讓 Hugging Face 實際釋出儲存空間，沒有在真正的 Hub 上量過；若 repo 的容量不斷增加，把 repo 刪掉就是最徹底的清理。*

### 另一個更簡單的緩解辦法：專用的 Google 帳號，用完撤銷 · The simplest mitigation: a training-only Google account, then revoke

如果你想用雲端硬碟、又不想讓 Colab 碰到平常的檔案：

1. **另外申請一個只拿來訓練的 Google 帳號**（免費帳號就夠），在那個帳號底下開 Colab、連接那個帳號的雲端硬碟。它的雲端硬碟裡只有這次訓練的檔案，
   「整個雲端硬碟的讀寫」就只剩這些檔案可讀寫。這個帳號的 15 GB 也不會和你平常的 Gmail、相簿共用。
2. **訓練完成、下載好成果之後撤銷存取：** 用那個帳號登入 <https://myaccount.google.com/permissions>，找到 Google Colab（或「Colab」），按「移除存取權」。
   之後 Colab 若要再碰雲端硬碟，會重新問你一次。成果下載好之後，也可以把那個帳號雲端硬碟裡的 `whisper-nib-train/` 刪掉並清空垃圾桶。
3. 兩個辦法可以合用：專用帳號加 Hugging Face repo，Google 那邊就完全沒有東西可以被讀寫。

*English summary. Colab's `drive.mount()` always grants read/write to the whole Drive; it cannot be limited to one folder. Options: (1) `drive`,
the default and the simplest, optionally with a Google account used only for training, revoking Colab's access afterwards at
myaccount.google.com/permissions; (2) `huggingface`: progress goes to your own private Hugging Face model repo through a Fine-grained token with
write access to that one repo only, stored in Colab Secrets as `HF_TOKEN` (never printed, masked in errors). Create the private repo first, then
the token scoped to it. Checkpoints are uploaded as they appear and pruned ones are deleted from the repo, the repo's history is squashed after
a deletion, results go to `<RUN_NAME>/outputs/` of the repo, and a new session restores the checkpoints in step 3 before it saves anything.*

## 準備你的錄音 · Prepare your recordings

訓練資料就是你自己的錄音，所以這一步**必要**。最簡單的方法是 WhisperNib「修正」頁的訓練 skill：請你的 coding agent 用它、選 Colab／Kaggle，
它會從你的修正整理出下面這個資料夾（你排除在訓練之外的紀錄不會放進去），你再上傳。自己準備的話：

1. 在雲端硬碟建一個資料夾，裡面放：
   * `wav/`：每段一個 **16 kHz 單聲道 wav**，**不超過 30 秒**；
   * `user_set.jsonl`：每行 `{"audio": "檔名.wav", "text": "這段說了什麼", "duration": 秒數}`，`audio` 只寫檔名；至少 10 段；
   * `evalset/`（**必要**）：在 WhisperNib 裡另外錄的評估集，把錄音資料夾裡的 `evalset/` 整個複製過來（`evalset.jsonl` 和它的 wav）。沒有它就不知道新模型有沒有比較好，所以 notebook 會停下來；
   * `noise.wav`（選用）：一段沒有人說話的背景噪音，16 kHz，至少 30 秒。有的話，第 11 步會多量有噪音時的表現。
2. 第 3 步把 `USER_RECORDINGS_DIR` 填成它在 Colab 裡的路徑（如 `/content/drive/MyDrive/my-recordings`）。
3. 第 6 步檢查格式、分鐘數，以及訓練與評估有沒有重疊（檔名與聲音內容），**只印筆數，不印文字**。

第 7 步把十分之一的錄音留作開發集（用來挑最好的一份結果），其餘每段放 4 份；步數（看 1.5 輪）、暖身步數由資料量算出。這些和本機訓練的規則相同，是起始值，沒有人在個人訓練上量過。

（第 2 步選了 `huggingface` 的話沒有連接雲端硬碟，錄音資料夾要放在 Colab 這台電腦上，例如用左邊「檔案」面板上傳到 `/content/my-recordings`；它在斷線後會消失，
每次重新連線都要再上傳一次，而且內容必須和第一次完全相同，否則第 7 步會拒絕接續。想用自己的錄音的話，選 `drive` 比較省事。）

**隱私：** 你的錄音和文字會上傳到 Google（你的雲端硬碟與那個 Colab 執行階段）或 Kaggle；選 Hugging Face 存進度時，訓練資料清單（含標註文字，不含聲音）也會存進你的私人 repo。
notebook 不會把它們送到別處。訓練出來的模型可能記住你說過的句子，**不要公開發佈**這樣的模型。都做完之後請刪掉上傳的錄音資料夾與 `whisper-nib-train/<RUN_NAME>/`。
換了錄音就是換了資料，要用**新的 `RUN_NAME`** 重新訓練。

## 斷線之後 · After a disconnect

免費版會在你閒置太久、連續使用約 12 小時、或用量超過額度時把執行階段收回。收回之後電腦上暫存的檔案都不見，**但雲端硬碟上的進度還在**。

1. 重新打開 notebook（你儲存的副本）。
2. 選單 **「執行階段 → 全部執行」**（`Ctrl+F9`）。
3. 第 2 步再按一次「允許」（選 Hugging Face 的話不用：token 從 Secrets 讀；第 3 步會先從 repo 取回 checkpoint，再往下）。
4. 第 5 步會把起點那一輪再下載一次（就算這段期間有更新的一輪，已經開始的訓練仍用原本那一輪）；第 7 步重組訓練資料並**核對跟上次完全相同**；
   第 8 步印出：

```
在 Drive 找到上次的進度：第 36 步的 checkpoint。訓練會從那裡接續，不是重頭開始。
Found progress from last time: the checkpoint at step 36. Training will continue from there, not start over.
```

然後從第 36 步繼續。最多損失一個 checkpoint 間隔（約全部步數的八分之一）。**請用同一個 `RUN_NAME` 與同樣的設定。**

> 技術上：`train_lora_r32.py` 預設 `--resume auto`，從 `--checkpoint-dir`（雲端硬碟）最新的完整 checkpoint 接續，
> 連 optimizer、學習率排程、隨機數與資料位置都一起還原，接續後的結果與沒中斷的一樣。細節與它拒絕接續的條件見 [`tools/gpu-train/README.md`](../tools/gpu-train/README.md)「Checkpoints and resuming」。

## 完成之後：安裝到 WhisperNib · After training: install it

**先看第 11 步的建議**：你的評估集沒有證實變好，或在噪音裡退步得比進步還多，就保留原本的模型、不要安裝。要裝的話，第 12 步會印出完整步驟。摘要：

**Windows 版與 Linux AppImage**（ggml 檔）：

1. 從 `outputs/` 下載一個 `.bin`：

   | 檔案 | 給誰 |
   |---|---|
   | `ggml-<名字>-q8_0.bin`（約 0.9 GB） | 有獨立顯示卡的電腦 |
   | `ggml-<名字>-q6_k.bin`（約 0.7 GB） | 沒有獨立顯示卡的電腦。用處理器比較快，準確度目前量不出差別 |
   | `ggml-<名字>-f16.bin`（約 1.6 GB） | 想要比較精確的人 |

   第 3 步預設只做 `q8_0`。要別的檔案，勾 `MAKE_GGML_Q6K` 或 `MAKE_GGML_F16`。
2. 複製到模型資料夾。
   * Windows：`%LOCALAPPDATA%\WhisperNib\models\`
   * AppImage：`~/.config/WhisperNib-AppImage/models/`
3. 重新啟動 WhisperNib。

資料夾裡**最新的** `ggml-*.bin` 會被使用（見 [`models.md`](models.md)「Resolution order」）。
放了兩個檔案時，自己選：打開「設定 › 模型」，在「模型路徑」按「瀏覽」，再按「套用」。

其他：

* **Linux 原始碼安裝，用 faster-whisper**（CTranslate2；這個引擎將在 0.5.0 移除）：把 `outputs/<名字>-ct2/` 整個資料夾複製到 WhisperNib 資料夾底下的 `models/<名字>-ct2/`，建立
  `~/.config/whisperwriter/profiles/<名字>.yaml`（第 12 步會印出內容，形狀與 [`profiles/whisper-turbo-zhtw-r3.2.yaml`](../profiles/whisper-turbo-zhtw-r3.2.yaml) 相同），再執行 `whisper-profile <名字>`。
* 架構和起點那一輪相同（whisper-large-v3-turbo，4 層 decoder），檔案大小也一樣。要換回來：ggml 檔移出模型資料夾，或把「模型路徑」改回原本的值，再重新啟動。profile 就執行 `whisper-profile none`。

**下載檔案：** 打開 <https://drive.google.com> →「我的雲端硬碟 → whisper-nib-train → 你的 `RUN_NAME` → outputs」，右鍵 →「下載」。
一般只要下載一個 ggml 檔。
選了 Hugging Face 的話：登入 huggingface.co，打開你的私人 repo 的 `<RUN_NAME>/outputs/`，從「Files」頁下載。

## 在 Kaggle 上做 · On Kaggle

Kaggle 也有免費的 GPU（T4 或 P100），每週有固定的 GPU 時數（數字由 Kaggle 決定、會變動），免費帳號沒有雲端硬碟可掛載。這一節是依 Kaggle 的公開功能寫的，
**沒有實測**，驗收時請一併試。

1. 註冊 / 登入 <https://www.kaggle.com>，並完成手機驗證（開啟網路存取需要）。
2. 「Create → New Notebook」→「File → Import Notebook」，貼上
   `https://github.com/iblislin/whisper-nib/blob/main/notebooks/train_lora_colab.ipynb`。
3. 右側 Settings：**Accelerator** 選 GPU T4 x2（建議）或 GPU P100；**Internet** 開成 On。（notebook 只用一張 GPU。）
4. 把你的錄音資料夾上傳成一個**私人**（Private）的 Kaggle dataset、加為這個 notebook 的 Input，第 3 步的 `USER_RECORDINGS_DIR` 填它的路徑（如 `/kaggle/input/<dataset 名稱>`）。
5. 照 notebook 從上往下執行。進度與成果存在 `/kaggle/working/whisper-nib-train/<RUN_NAME>/`。
6. **session 結束後**，`/kaggle/working` 會清空，除非你用「Save Version」把它存成這個 notebook 的輸出。下次開新 session 時：把上一個版本的輸出加為 Input
   （右側「Add Input」→ 你的 notebook 的 Output），在第 3 步把 `KAGGLE_PREVIOUS_OUTPUT` 填成它的路徑（如 `/kaggle/input/<notebook 名稱>`），
   第 3 步會把 checkpoint 複製回來，之後與 Colab 一樣自動接續。

## 常見問題 · FAQ

**「無法連線到 GPU 後端」（Cannot connect to GPU backend）。** 免費版的 GPU 不保證隨時有。等幾分鐘重試；還是不行就改天，並確認「變更執行階段類型」選的是 T4。
長時間拿不到時，改用 Kaggle，或付費的 Colab Pro。

**GPU 用量上限（usage limits）。** 免費版有每日與每週的 GPU 用量上限，用完會被收回、一段時間內不能再用；Google 不公佈確切數字，也會變動。
所以訓練被設計成可斷可續：用完就停，隔天回來「全部執行」。

**訓練完成後，轉檔要用 GPU 嗎？** 不用。只有第 8 步的訓練需要 GPU；第 9 到 12 步（合併、轉成 CTranslate2 與 ggml、比較）在
CPU 執行階段也能跑，請改用它轉檔，把 GPU 額度留給訓練。這個 notebook 預設要 T4，不會自己換成 CPU：選單「執行階段」→「變更執行階段類型」，
硬體加速器選「CPU」，按「儲存」（GPU 額度用完時也是這樣做）。沒有 GPU 時第 1 格會說「沒有 GPU：無法訓練，但訓練完成後的轉檔步驟仍可以執行」並繼續，
第 3 格看到訓練已完成就提示你執行第 4 步後直接跳到第 9 步，訓練還沒完成就停下來；轉檔後的載入檢查改在 CPU 上以 int8 做。
Google 不公佈免費執行階段的 RAM 有多少，也不保證（Colab 常見問題：資源不保證、上限會變動），實際數字看右上角的「RAM／磁碟」；
合併與轉換在 GPU 執行階段上用的也是一般 RAM，所以 CPU 執行階段只多了載入檢查。第 11 步的比較在 CPU 上會慢很多。在 CPU 執行階段上要花多久還沒有實測。

**雲端硬碟空間不足（Drive is full）。** 免費帳號只有 15 GB（與 Gmail、相簿共用）。對策：先到 drive.google.com 看用量；清掉不要的檔案並**清空垃圾桶**
（不清空不會釋出空間）；第 3 步把 `MAKE_GGML_F16` 取消勾選（f16 約 1.6 GB）；成果下載完、確認能用之後，刪掉 `checkpoints/` 資料夾（估計約 1 GB；刪了就不能再接續這次訓練）。
checkpoint 寫不進去時，訓練不會停，但第 8 步的 log 會出現 `WARNING: checkpoint at step N FAILED`，之後斷線就沒有新的進度可接續。

**第 8 步印出 `RESUME REFUSED`。** 你改了不能改的東西：`BATCH_SIZE`、`GRAD_ACCUM`、詞彙檔或你的錄音。
訓練器列出了差異；改回上次的值，或用新的 `RUN_NAME` 重新開始。

**第 8 步說 out of memory。** 把 `BATCH_SIZE` 改成 8、`GRAD_ACCUM` 改成 4（再不行就 4 和 8；乘起來仍是 32），並用新的 `RUN_NAME`。

**第 5 步說最新一輪不能用。** 那一輪的 release 沒有可以微調的 Hugging Face 權重，或檔案的檢查碼不符。notebook 會停下來，不會改用更舊的一輪或原版 Whisper；請到 GitHub issue 回報。
若訊息是 403 或 429，是 GitHub 暫時限制了這個網路位址的查詢次數（Colab 的位址是很多人共用的），等一小時再試。

**第 5 步說「已有訓練進度，但沒有記錄起點是哪一輪」。** 這個 `RUN_NAME` 是舊版 notebook（從 `whisper-large-v3` 訓練）留下的，起點不同，不能接續：用新的 `RUN_NAME`。

**第 8 步印出 `ImportError: Found an incompatible version of torchao`。** 原因：Colab 預設安裝的 torchao 是 0.10.0，而第 4 步安裝的 peft 0.21.0 遇到比 0.16 舊的 torchao，不會把它當成沒裝，而是直接報錯。訓練程式本身不用 torchao。第 4 步現在會在安裝套件之後，自動移除低於 0.16 的 torchao，並印出一行說明，所以從頭「全部執行」就不會再遇到。
如果你的執行階段是在這個修正之前開的：在一個新的程式碼格執行 `!pip uninstall -y torchao`，然後重新執行第 8 步。若還是同樣的錯誤，選單「執行階段 → 重新啟動執行階段」，再「全部執行」（進度存在雲端硬碟，不會遺失）。
*English: step 8 prints `ImportError: Found an incompatible version of torchao`. Colab preinstalls torchao 0.10.0, and the pinned peft 0.21.0 raises for any torchao older than 0.16 instead of treating it as absent; the trainer never uses torchao. Step 4 now removes it automatically after installing the packages. For a session opened before this fix, run `!pip uninstall -y torchao` in a new cell and run step 8 again; if the error remains, choose Runtime → Restart runtime, then Run all (progress on Drive is kept).*

**第 7 步說訓練資料和上次不一樣。** 你的錄音變了，或資料夾換了位置。有意更換資料就用新的 `RUN_NAME`；沒有的話確認第 3 步的設定與上次完全相同。

**我關掉分頁了。** 執行階段會在幾分鐘到幾十分鐘後被收回，進度停在最近一次 checkpoint。重新打開、「全部執行」即可接續。

**怎麼知道訓練得好不好？** 看第 11 步。它用起點那一輪和你的新模型各聽寫一次同樣的錄音，比較字元錯誤率與 95 % 區間：你的評估集、公開的 Common Voice 17.0 zh-TW test 300 段（只評分，不訓練），
以及（有 `noise.wav` 時）混入 0 dB 與 5 dB 噪音的評估集。只有你的評估集**證實**變好、而且不是用噪音裡更大的退步換來的，才建議換。評估集只有幾十段，只看得出大的差別：
「no proven difference」不是證明沒有退步。數字存在 `outputs/comparison.json`，不含任何文字。
*English: step 11 transcribes the same clips with the round you started from and with your model and compares the error rates with a 95 % interval (your evaluation set, 300 public clips, and noisy
copies of your set when there is a `noise.wav`). It advises switching only when your own set shows a proven improvement that is not outweighed by a loss in noise.*

## 這個 notebook 用到什麼 · What is behind it

| 檔案 | 作用 |
|---|---|
| `notebooks/train_lora_colab.ipynb` | notebook 本身；**是產生出來的檔案**，不要手改 |
| `tools/gpu-train/build_colab_notebook.py` | 產生 notebook 的腳本（儲存格文字都在這裡）；`--check` 檢查已提交的 notebook 是否同步 |
| `tools/gpu-train/colab_helpers.py` | 不需要 GPU 就能決定的邏輯（路徑、GPU 檢查、起點是哪一輪、指令列、續訓狀態、進度、比較的建議、進度存放的地方：`FolderStore` 與 `HubStore`）；有單元測試 |
| `tools/gpu-train/skill/whisper-personal-training/scripts/` | 訓練 skill 的腳本，notebook 直接使用，沒有另一份：`newest_round.py`（查出最新一輪、下載、核對 SHA-256）、`build_personal_mix.py`（開發集、份數、步數）、`compare_models.py`（比較）、`check_data.py`（評估集與資料量） |
| `tests/fake_hf_hub.py` | 測試用的記憶體內假 Hugging Face Hub（沒有網路、沒有真的 token）；單元測試與 notebook 預演共用 |
| `tools/gpu-train/example_hotwords.txt`、`example_terms.txt` | 中性的範例詞彙（專案各輪用維護者的個人詞彙，沒有放進 repo） |
| `train_lora_r32.py`、`merge_and_convert.sh` | 訓練、合併轉換（專案各輪用的同一組腳本）；`best_dev.py`（留下開發集上最好的一份）、`ctc_aux.py`（CTC 輔助 loss）與 `merge_adapter.py`（合併步驟，保證匯出的是一般 Whisper）是 #91 加的 |

**固定的版本：** `transformers==4.57.6`、`peft==0.21.0`、`ctranslate2==4.8.2`、`faster-whisper==1.2.1`、`opencc==1.4.2`（專案訓練與評分的環境），
ggml 轉換用 whisper.cpp `v1.9.6`（專案轉換發佈檔用的版本）。`torch` 不固定，用 Colab 內建的。

**檢查它：**

```
# 不需要 GPU 或網路；第一行在應用程式的 venv，後兩行需要 numpy、soundfile、pyarrow（只有 test_data_scripts）、nbformat
python -m unittest tests.test_colab_helpers tests.test_colab_notebook
cd tools/gpu-train && python -m unittest test_data_scripts test_notebook_rehearsal
python3 tools/gpu-train/build_colab_notebook.py --check
```

## 驗收清單（維護者）· Acceptance (maintainer)

以「第一次使用 Colab」的身分，完全照這份指南與 notebook 做一遍，逐項打勾（issue #74 的清單）：

- [ ] 1 只用一個免費 Google 帳號
- [ ] 2 從徽章打開，並「儲存副本到雲端硬碟」
- [ ] 3 切換到 T4 GPU，第 1 格印出「已取得 GPU」；故意不切換，確認訊息看得懂
- [ ] 4 連接雲端硬碟，授權畫面與說明相符
- [ ] 5 最新一輪的模型自動下載並核對；放自己的錄音資料夾（含 `evalset/`），確認只印筆數
- [ ] 6 照順序執行，每格時間與說明相符，看得到進度
- [ ] 7 中途關掉分頁或等它斷線，重新「全部執行」，確認從 checkpoint 接續（含截圖）
- [ ] 8 看第 11 步的比較與建議；下載 CTranslate2 與 ggml，在 WhisperNib 裡安裝並實際聽寫
- [ ] 9 遇到（或模擬）GPU 用量上限、無法連線到 GPU 後端、雲端硬碟空間不足時，FAQ 的做法行得通
- [ ] 補上 `docs/images/colab/` 的截圖，並把實測的每步秒數與 T4 的記憶體用量寫回這份文件
