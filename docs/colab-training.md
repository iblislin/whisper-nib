<!-- Copyright 2026 Iblis Lin <iblis@apache.org> -->
<!-- SPDX-License-Identifier: Apache-2.0 -->

# 在 Colab（或 Kaggle）自己訓練模型 · Train your own model on Colab or Kaggle

[![Open In Colab](https://colab.research.google.com/assets/colab-badge.svg)](https://colab.research.google.com/github/iblislin/whisper-nib/blob/main/notebooks/train_lora_colab.ipynb)

這份指南帶**從來沒用過 Colab** 的人，用免費的 Google Colab 訓練一個 WhisperNib 的 `whisper-large-v3` LoRA 模型（r3.2 的訓練設定，
資料只用公開的真人語音：Common Voice 台灣華語加臺大機器學習課程錄音；**沒有合成語音**，原因見 [`train-data-licences.md`](train-data-licences.md)），再裝進 WhisperNib。notebook 本身每一格都有同樣的說明；這裡是整體的地圖與常見問題。
相關：issue #74（這件事的來由）、[`train-data-licences.md`](train-data-licences.md)（資料的授權與託管）、
[`model-lineage.md`](model-lineage.md)（這個模型在系譜裡的位置）、[`../tools/gpu-train/README.md`](../tools/gpu-train/README.md)（訓練腳本與續訓機制）。

*A guide for someone who has never used Colab: train a WhisperNib `whisper-large-v3` LoRA model on free Google Colab with the r3.2
training settings on public real speech only (no synthetic speech, see the licence document), then install it in WhisperNib. Every notebook cell carries the same
explanations; this page is the map and the FAQ.*

## 誠實的前提 · What has and has not been checked

* **還沒有人在真正的 Colab T4 上跑過。** notebook 的邏輯（每一格怎麼接、斷線後怎麼接續、各種錯誤訊息）已經用假的 GPU 與假的網路
  在本機逐格執行驗證過（`tools/gpu-train/test_notebook_rehearsal.py`）；真正的套件安裝、T4 的記憶體是否夠用、
  訓練速度，都**沒有量過**。文件裡的時間（每步 20 到 35 秒、4,961 步共 28 到 48 小時）是由 V100 的實測（每步約 11 秒）推估的。
  由維護者以「第一次使用」的身分照著做一遍，才算驗收（見最後一節）。
* **資料集還沒公開。** 第 5 步要下載的 Hugging Face 資料集在維護者核准之前不存在（打包腳本已備好，見
  [`train-data-licences.md`](train-data-licences.md)）；在那之前第 5 步會明白說「下載失敗」。
* *Nobody has run it on a real Colab T4 yet; the cell logic was rehearsed locally against fakes, but the package installation, the
  T4 memory fit and the speed are unmeasured (times are estimates from the V100). The hosted dataset does not exist until the
  maintainer approves publishing it.*

## 你需要什麼 · What you need

1. 一個 **Google 帳號**，免費版就夠，不需要另外申請或付費。
2. 雲端硬碟約 **12 GB** 的空間（免費帳號有 15 GB；先到 <https://drive.google.com> 看用量）。**不想讓 Colab 讀寫你的整個雲端硬碟**的話，改用
   Hugging Face 私人 repo，就不需要雲端硬碟的空間（見下一節）。
3. **時間**：預設 4,961 步（資料 44,097 筆看 3.6 輪）約 28 到 48 小時（估計），免費版會被中斷、也有每日用量上限，所以要分成好幾天；每次中斷後自動接續。
   **想少花時間就把第 3 步的 `MAX_STEPS` 調小**（每 100 步約 0.6 到 1 小時；續訓時也可以改）。資料下載約 2 GB（Common Voice）加 4 GB（NTUML）。
4. 一台能開瀏覽器的電腦（建議 Chrome），訓練期間分頁不要關、電腦不要睡眠。

## 全程地圖 · The whole path

| 步驟 | 做什麼 | 約多久 | 你要做的 |
|---|---|---|---|
| 0 | 打開 notebook、**儲存副本到雲端硬碟** | 1 分鐘 | 按上面的徽章；選單「檔案 → 在雲端硬碟中儲存副本」 |
| 1 | **切換到 GPU**、檢查真的拿到 | 1 分鐘 | 「執行階段 → 變更執行階段類型 → 硬體加速器 → T4 GPU → 儲存」，再按第 1 格的 ▶ |
| 2 | **選擇進度存哪裡、連接**（預設：Google 雲端硬碟；或 Hugging Face 私人 repo，見下一節） | 1 分鐘 | 雲端硬碟：跳出的視窗按「連線到 Google 雲端硬碟」→ 選帳號 → 「允許」 |
| 3 | 設定、看有沒有上次的進度 | 幾秒 | 第一次不用改；想先試跑就勾 `SMOKE_TEST` |
| 4 | 安裝套件 | 3 到 5 分鐘 | 等；若跳出「重新啟動執行階段」就按，然後從第 3 步繼續 |
| 5 | 下載資料 | 5 到 15 分鐘 | 等 |
| 6 | （選用）放你自己的錄音 | 幾秒 | 見下面 |
| 7 | 詞彙檔與訓練資料 | 2 到 5 分鐘 | （選用）先改雲端硬碟上的 `vocab/*.txt` |
| 8 | **訓練** | **28 到 48 小時（可分次，預設值）** | 等；斷線就照下面的「斷線之後」 |
| 9 | 合併、轉成 CTranslate2 | 10 到 20 分鐘 | 等 |
| 10 | 轉成 ggml | 10 到 15 分鐘 | 等（只用 Linux 可跳過） |
| 11 | 取得成果、在 WhisperNib 裡安裝 | 幾分鐘 | 從雲端硬碟下載，照印出的步驟安裝 |

**第一次建議先把 `SMOKE_TEST` 打勾跑一遍**（只訓練 20 步，整條路估計約 1 小時，大部分是下載與轉換）：確認每一步都通、也看過每一格的畫面，再取消勾選、換新的 `RUN_NAME` 做正式訓練。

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
| 不會備份的 | | `logs/`，以及 NTUML 的暫存（斷線後會重新下載約 4 GB）；你自己的錄音資料夾不在雲端硬碟上，要自己每次重新上傳（見下） |
| 儲存空間 | 約 12 GB 的雲端硬碟 | 約 10 GB 的 Hugging Face 私人儲存空間（估計；請確認你的帳號夠用） |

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

## 放你自己的錄音（選用）· Your own recordings (optional)

預設只用公開的真人語音；訓練出來的模型沒有你不知道的人的私人聲音。想讓模型更習慣你的聲音與用詞：

1. 在雲端硬碟建一個資料夾，裡面放 `wav/`（每段一個 **16 kHz 單聲道 wav**，**不超過 30 秒**）與 `user_set.jsonl`
   （每行 `{"audio": "檔名.wav", "text": "這段說了什麼", "duration": 秒數}`，`audio` 只寫檔名）。
2. 第 3 步把 `USER_RECORDINGS_DIR` 填成它在 Colab 裡的路徑（如 `/content/drive/MyDrive/my-recordings`），`USER_COPIES` 是重複幾次（預設 1）。
3. 第 6 步只檢查格式、**只印筆數，不印文字**。

（第 2 步選了 `huggingface` 的話沒有連接雲端硬碟，錄音資料夾要放在 Colab 這台電腦上，例如用左邊「檔案」面板上傳到 `/content/my-recordings`；它在斷線後會消失，
每次重新連線都要再上傳一次，而且內容必須和第一次完全相同，否則第 7 步會拒絕接續。想用自己的錄音的話，選 `drive` 比較省事。）

**隱私：** 你的錄音只在你自己的雲端硬碟與那個 Colab 執行階段（Google 的機器）裡，不會上傳到別處。但訓練出來的模型可能記住你說過的句子，
**不要公開發佈**這樣的模型。換了錄音就是換了資料，要用**新的 `RUN_NAME`** 重新訓練。

## 斷線之後 · After a disconnect

免費版會在你閒置太久、連續使用約 12 小時、或用量超過額度時把執行階段收回。收回之後電腦上暫存的檔案都不見，**但雲端硬碟上的進度還在**。

1. 重新打開 notebook（你儲存的副本）。
2. 選單 **「執行階段 → 全部執行」**（`Ctrl+F9`）。
3. 第 2 步再按一次「允許」（選 Hugging Face 的話不用：token 從 Secrets 讀；第 3 步會先從 repo 取回 checkpoint，再往下）。
4. 第 5 步會把資料再下載一次（NTUML 那一份從雲端硬碟的暫存還原，不必再抓 4 GB）；第 7 步重組訓練資料並**核對跟上次完全相同**；
   第 8 步印出：

```
在 Drive 找到上次的進度：第 900 步的 checkpoint。訓練會從那裡接續，不是重頭開始。
Found progress from last time: the checkpoint at step 900. Training will continue from there, not start over.
```

然後從第 900 步繼續。最多損失一個 checkpoint 間隔（預設 100 步，約 40 分鐘）。**請用同一個 `RUN_NAME` 與同樣的設定。**

> 技術上：`train_lora_r32.py` 預設 `--resume auto`，從 `--checkpoint-dir`（雲端硬碟）最新的完整 checkpoint 接續，
> 連 optimizer、學習率排程、隨機數與資料位置都一起還原，接續後的結果與沒中斷的一樣。細節與它拒絕接續的條件見 [`tools/gpu-train/README.md`](../tools/gpu-train/README.md)「Checkpoints and resuming」。

## 完成之後：安裝到 WhisperNib · After training: install it

第 11 步會印出完整步驟。摘要：

* **Windows**（whisper.cpp 後端）：把 `outputs/` 裡的 `ggml-<名字>-q8_0.bin` 下載後複製到 `%LOCALAPPDATA%\WhisperNib\models\`，重新啟動 WhisperNib。
  資料夾裡**最新的** `ggml-*.bin` 會被使用（見 [`models.md`](models.md)「Resolution order」）。
* **Linux**（CTranslate2）：把 `outputs/<名字>-ct2/` 整個資料夾複製到 WhisperNib 資料夾底下的 `models/<名字>-ct2/`，建立
  `~/.config/whisperwriter/profiles/<名字>.yaml`（第 11 步會印出內容，形狀與 [`profiles/whisper-turbo-zhtw-r3.2.yaml`](../profiles/whisper-turbo-zhtw-r3.2.yaml) 相同），再執行 `whisper-profile <名字>`。
* large-v3 有 32 層 decoder，**比 turbo 慢很多**；沒有 GPU 的電腦會很慢。

**下載檔案：** 打開 <https://drive.google.com> →「我的雲端硬碟 → whisper-nib-train → 你的 `RUN_NAME` → outputs」，右鍵 →「下載」
（q8_0 約 1.6 GB、CTranslate2 資料夾約 3 GB 會被壓成 zip）。選了 Hugging Face 的話：登入 huggingface.co，打開你的私人 repo 的 `<RUN_NAME>/outputs/`，從「Files」頁下載。

## 在 Kaggle 上做 · On Kaggle

Kaggle 也有免費的 GPU（T4 或 P100），每週有固定的 GPU 時數（數字由 Kaggle 決定、會變動），免費帳號沒有雲端硬碟可掛載。這一節是依 Kaggle 的公開功能寫的，
**沒有實測**，驗收時請一併試。

1. 註冊 / 登入 <https://www.kaggle.com>，並完成手機驗證（開啟網路存取需要）。
2. 「Create → New Notebook」→「File → Import Notebook」，貼上
   `https://github.com/iblislin/whisper-nib/blob/main/notebooks/train_lora_colab.ipynb`。
3. 右側 Settings：**Accelerator** 選 GPU T4 x2 或 GPU P100；**Internet** 開成 On。（notebook 只用一張 GPU。）
4. 照 notebook 從上往下執行。進度與成果存在 `/kaggle/working/whisper-nib-train/<RUN_NAME>/`。
5. **session 結束後**，`/kaggle/working` 會清空，除非你用「Save Version」把它存成這個 notebook 的輸出。下次開新 session 時：把上一個版本的輸出加為 Input
   （右側「Add Input」→ 你的 notebook 的 Output），在第 3 步把 `KAGGLE_PREVIOUS_OUTPUT` 填成它的路徑（如 `/kaggle/input/<notebook 名稱>`），
   第 3 步會把 checkpoint 複製回來，之後與 Colab 一樣自動接續。

## 常見問題 · FAQ

**「無法連線到 GPU 後端」（Cannot connect to GPU backend）。** 免費版的 GPU 不保證隨時有。等幾分鐘重試；還是不行就改天，並確認「變更執行階段類型」選的是 T4。
長時間拿不到時，改用 Kaggle，或付費的 Colab Pro。

**GPU 用量上限（usage limits）。** 免費版有每日與每週的 GPU 用量上限，用完會被收回、一段時間內不能再用；Google 不公佈確切數字，也會變動。
所以訓練被設計成可斷可續：用完就停，隔天回來「全部執行」。

**訓練完成後，轉檔要用 GPU 嗎？** 不用。只有第 8 步的訓練需要 GPU；第 9 到 11 步（合併、轉成 CTranslate2 與 ggml）在
CPU 執行階段也能跑，請改用它轉檔，把 GPU 額度留給訓練。這個 notebook 預設要 T4，不會自己換成 CPU：選單「執行階段」→「變更執行階段類型」，
硬體加速器選「CPU」，按「儲存」（GPU 額度用完時也是這樣做）。沒有 GPU 時第 1 格會說「沒有 GPU：無法訓練，但訓練完成後的轉檔步驟仍可以執行」並繼續，
第 3 格看到訓練已完成就提示你執行第 4 步後直接跳到第 9 步，訓練還沒完成就停下來；轉檔後的載入檢查改在 CPU 上以 int8 做。
Google 不公佈免費執行階段的 RAM 有多少，也不保證（Colab 常見問題：資源不保證、上限會變動），實際數字看右上角的「RAM／磁碟」；
合併與轉換在 GPU 執行階段上用的也是一般 RAM，所以 CPU 執行階段只多了載入檢查。在 CPU 執行階段上要花多久還沒有實測。

**雲端硬碟空間不足（Drive is full）。** 免費帳號只有 15 GB（與 Gmail、相簿共用）。對策：先到 drive.google.com 看用量；清掉不要的檔案並**清空垃圾桶**
（不清空不會釋出空間）；第 3 步把 `MAKE_GGML_F16` 取消勾選（f16 約 3 GB）；成果下載完、確認能用之後，刪掉 `checkpoints/` 資料夾（約 3 到 4.5 GB；刪了就不能再接續這次訓練）。
checkpoint 寫不進去時，訓練不會停，但第 8 步的 log 會出現 `WARNING: checkpoint at step N FAILED`，之後斷線就沒有新的進度可接續。

**第 8 步印出 `RESUME REFUSED`。** 你改了不能改的東西：`BASE_MODEL`、`BATCH_SIZE`、`GRAD_ACCUM`、詞彙檔、訓練資料（包括你的錄音）、學習率等。
訓練器列出了差異；改回上次的值，或用新的 `RUN_NAME` 重新開始。

**第 8 步說 out of memory。** T4 的記憶體小：把 `BATCH_SIZE` 改成 2、`GRAD_ACCUM` 改成 16（乘起來仍是 32），並用新的 `RUN_NAME`。

**第 8 步印出 `ImportError: Found an incompatible version of torchao`。** 原因：Colab 預設安裝的 torchao 是 0.10.0，而第 4 步安裝的 peft 0.21.0 遇到比 0.16 舊的 torchao，不會把它當成沒裝，而是直接報錯。訓練程式本身不用 torchao。第 4 步現在會在安裝套件之後，自動移除低於 0.16 的 torchao，並印出一行說明，所以從頭「全部執行」就不會再遇到。
如果你的執行階段是在這個修正之前開的：在一個新的程式碼格執行 `!pip uninstall -y torchao`，然後重新執行第 8 步。若還是同樣的錯誤，選單「執行階段 → 重新啟動執行階段」，再「全部執行」（進度存在雲端硬碟，不會遺失）。
*English: step 8 prints `ImportError: Found an incompatible version of torchao`. Colab preinstalls torchao 0.10.0, and the pinned peft 0.21.0 raises for any torchao older than 0.16 instead of treating it as absent; the trainer never uses torchao. Step 4 now removes it automatically after installing the packages. For a session opened before this fix, run `!pip uninstall -y torchao` in a new cell and run step 8 again; if the error remains, choose Runtime → Restart runtime, then Run all (progress on Drive is kept).*

**第 7 步說訓練資料和上次不一樣。** 資料集、NTUML 或你的錄音變了。有意更換資料就用新的 `RUN_NAME`；沒有的話確認第 3 步的設定與上次完全相同。

**我關掉分頁了。** 執行階段會在幾分鐘到幾十分鐘後被收回，進度停在最近一次 checkpoint。重新打開、「全部執行」即可接續。

**怎麼知道訓練得好不好？** notebook 不做評估。把模型裝進 WhisperNib 實際聽寫幾段，與原版 `whisper-large-v3` 比較。loss 應該從 1 以上慢慢降到 0.3 左右
（這是 r3.2 在 turbo 上的經驗值，large-v3 沒有量過）。**預期它加標點的能力比 r3.2 弱**：r3.2 的標點是從合成句子學來的，
現在沒有那份資料；這是沒有量過的推測，不是結果。

**（實驗）CTC 輔助 loss · CTC auxiliary loss (#91).** 第 3 步的 `CTC_WEIGHT`（預設 0＝關閉，訓練與以前完全相同）大於 0 時，
encoder 後面會多接一層只在訓練時用的「字元 CTC 頭」，讓 encoder 學到更貼近聲音的特徵（目標是減少幻覺與漏字）；總 loss ＝ (1 − 權重)×CE ＋ 權重×CTC，
建議先試 0.1 到 0.3。decoder 與匯出的模型架構完全不變：第 9 步合併時 CTC 頭不會被帶進去，轉出的 CTranslate2 與 ggml 就是一般的 Whisper。
第 8 步的進度行與 `progress.json` 會分開列出 CE 與 CTC（`loss 1.234（CE 1.100、CTC 2.500）`）；與沒開 CTC 的訓練比較時看 CE，不要看總和。
權重、目標種類或訓練文字的字元表和上次不同，訓練器會拒絕接續（理由同「`RESUME REFUSED`」）。這是還沒量過效果的實驗功能：效果要照 #87 的方式在維護者評估集上比較字元錯誤率才知道。
*English: `CTC_WEIGHT` > 0 adds a training-only character CTC head on the encoder, total loss = (1 − w)·CE + w·CTC (try 0.1 to 0.3). The decoder and the exported architecture are unchanged; the head is never merged or converted. CE and CTC are logged apart; compare runs on CE. Details: `tools/gpu-train/README.md`.*

## 這個 notebook 用到什麼 · What is behind it

| 檔案 | 作用 |
|---|---|
| `notebooks/train_lora_colab.ipynb` | notebook 本身；**是產生出來的檔案**，不要手改 |
| `tools/gpu-train/build_colab_notebook.py` | 產生 notebook 的腳本（儲存格文字都在這裡）；`--check` 檢查已提交的 notebook 是否同步 |
| `tools/gpu-train/colab_helpers.py` | 不需要 GPU 就能決定的邏輯（路徑、GPU 檢查、指令列、續訓狀態、進度、核對、進度存放的地方：`FolderStore` 與 `HubStore`）；有單元測試 |
| `tests/fake_hf_hub.py` | 測試用的記憶體內假 Hugging Face Hub（沒有網路、沒有真的 token）；單元測試與 notebook 預演共用 |
| `tools/gpu-train/fetch_ntuml_subset.py` | 從原處下載 NTUML2021 的 3,000 段 |
| `tools/gpu-train/package_dataset.py` | 把公開資料打包成 Hugging Face 資料集（維護者用，不上傳） |
| `tools/gpu-train/cv_extra.py` | 額外的 Common Voice 資料：dev 多出來的錄音，以及未驗證的 `other` 經「語音辨識回讀檢查」後留下的錄音（排除 CV test 的說話者與句子）；細節與數字見 `train-data-licences.md` |
| `tools/gpu-train/example_hotwords.txt`、`example_terms.txt` | 中性的範例詞彙（r3.2 原本用維護者的個人詞彙，沒有放進 repo） |
| `tools/gpu-train/build_train_mix_real.py` | 組訓練資料：r3.2／r4 資料裡的真人部分，沒有合成語音（有測試證明與舊的 `build_train_mix_r4.py` 逐列相同） |
| `train_lora_r32.py`、`merge_and_convert.sh` | 訓練、合併轉換（r3.2 / r4 / r5t 用的同一組腳本）；`ctc_aux.py`（CTC 輔助 loss）與 `merge_adapter.py`（合併步驟，保證匯出的是一般 Whisper）是 #91 加的 |

**固定的版本：** `transformers==4.57.6`、`peft==0.21.0`、`ctranslate2==4.8.2`、`faster-whisper==1.2.1`（訓練 r3.2 的環境，見 PLAN P2 一列），
ggml 轉換用 whisper.cpp `v1.9.6`（與 r3.2 發佈檔相同）。`torch` 不固定，用 Colab 內建的。

**檢查它：**

```
# 不需要 GPU 或網路；第一行在應用程式的 venv，後兩行需要 numpy、soundfile、pyarrow、nbformat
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
- [ ] 5 資料自動下載；放一個自己的小資料夾，確認只印筆數
- [ ] 6 照順序執行，每格時間與說明相符，看得到進度
- [ ] 7 中途關掉分頁或等它斷線，重新「全部執行」，確認從 checkpoint 接續（含截圖）
- [ ] 8 下載 CTranslate2 與 ggml，在 WhisperNib 裡安裝並實際聽寫
- [ ] 9 遇到（或模擬）GPU 用量上限、無法連線到 GPU 後端、雲端硬碟空間不足時，FAQ 的做法行得通
- [ ] 補上 `docs/images/colab/` 的截圖，並把實測的每步秒數與 T4 的記憶體用量寫回這份文件
