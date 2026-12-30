> 維護者 2026-12-11 審閱後公開。檔案：GitHub release
> [`models-whisper-turbo-zhtw-r4`](https://github.com/iblislin/whisper-nib/releases/tag/models-whisper-turbo-zhtw-r4)、
> Hugging Face [`iblislin/whisper-turbo-zhtw-ct2`](https://huggingface.co/iblislin/whisper-turbo-zhtw-ct2) 與
> [`iblislin/whisper-turbo-zhtw-ggml`](https://huggingface.co/iblislin/whisper-turbo-zhtw-ggml)（tag `r4`）。
> 數字的來源與完整脈絡見 [`../r4-results.md`](../r4-results.md)。

# Model card：whisper-turbo-zhtw r4（`ggml-whisper-turbo-zhtw-r4-*.bin`）

## Summary (English)

**whisper-turbo-zhtw r4** is a Taiwan-Mandarin (zh-TW) dictation model: `openai/whisper-large-v3-turbo`
fine-tuned with LoRA (rank 32, alpha 64), merged back into the base model, then converted to CTranslate2
float16 (faster-whisper) and whisper.cpp ggml (f16, q8_0). It is **not** MediaTek's Breeze-ASR-25 and is not
derived from it.

- r4 uses exactly the same recipe and public training mix as r3.2, **plus** 312 labelled dictation clips
  (39.5 minutes) recorded by the maintainer, repeated 4 times in the mix (1,248 of 17,179 rows, 7.3 %).
  The recordings and their transcripts are not distributed.
- On the maintainer's own 50-clip evaluation set (never used for training; CER, fillers stripped) r4 scores
  **4.07 %** against r3.2's **5.98 %**. That set is small, private and one speaker, so the gain may not carry
  over to other voices. Both sides are converted with OpenCC s2twp before they are compared; punctuation does not count.
- On the public sets it is **not** better than r3.2: formosaspeech CER 27.37 % vs 26.71 % without hotwords,
  and 47.40 % vs 42.96 % with hotwords (long clips plus a long hotwords list is a known weak spot of every
  turbo model, and r4 is 4.4 points worse there); Common Voice zh-TW test is the same (6.75 % vs 6.75 %).
- Pin the version when downloading: `--revision r4` (this round) or `--revision r3.2` (previous round).
  `main` follows the recommended round.
- Weights are Apache-2.0; the base model's MIT notice (Copyright (c) 2022 OpenAI) is kept.
- Because the weights were trained on private recordings, they may reflect the maintainer's voice, vocabulary
  and phrasing.

## 一句話

r4 是 whisper-turbo-zhtw 的第 4 輪：配方與 r3.2 完全相同（同一份公開訓練資料、同樣的種子、標籤正規化與閘門、
prompt conditioning、1,793 步、LoRA rank 32／alpha 64），**再加上維護者自己標註過的 312 段口述錄音**
（共 39.5 分鐘，在訓練資料裡重複 4 份）。它仍然**不是** MediaTek 的 Breeze-ASR-25，也不是從它衍生的，與
MediaTek Research 沒有任何關係；基底是 OpenAI 的 `openai/whisper-large-v3-turbo`。

## 哪一輪該用哪個

| 輪次 | HF revision | 說明 |
|---|---|---|
| **r4** | `r4`（目前的 `main`） | 目前建議的版本。在維護者自己的錄音上錯誤率明顯較低；在公開資料集上沒有比 r3.2 好，見「評估」 |
| r3.2 | `r3.2` | 上一輪，原名 breeze-turbo r3.2。檔案與 model card 保留在本 repo 的 `r3.2` tag，也附在本文件最後 |

`main` 會隨新的一輪更新，**下載時請固定 revision**。

## 檔案

| 檔案 | 內容 |
|---|---|
| `ggml-whisper-turbo-zhtw-r4-f16.bin` | 合併後的模型，whisper.cpp ggml 格式，f16（在 ggml repo） |
| `ggml-whisper-turbo-zhtw-r4-q8_0.bin` | 同一個模型的 q8_0 量化版（在 ggml repo） |
| `model.bin`、`config.json`、`preprocessor_config.json`、`tokenizer.json`、`vocabulary.json` | CTranslate2 float16，給 faster-whisper 使用（在 ct2 repo） |

| 檔案 | sha256 |
|---|---|
| `ggml-whisper-turbo-zhtw-r4-q8_0.bin` | `c5c492823a664b7096bcd94dfa6a11af7678827c89674f7121cee112970d4410` |
| `ggml-whisper-turbo-zhtw-r4-f16.bin` | `b6808a1e9e74964e04fa0b74d8493c225fa819a7ddfb8ff7fc0581e7c94a3cbb` |
| CT2 `model.bin` | `e94f6601c8ba1e789b8b494b42339d310608358701d539f1d38615bae1831d97` |

兩個 repo 的根目錄都有 `SHA256SUMS`，GitHub release 附的檔案是位元組相同的複本。

## 微調方式

與 r3.2 相同（見最後一節 r3.2 的「微調方式」），差別只有三點：

1. **訓練資料多了維護者自己的錄音**（見下一節）。公開資料照舊全部放進來，避免遺忘（catastrophic forgetting）。
2. **硬體**：1 張 NVIDIA V100，單一 process，每步 batch 16、gradient accumulation 2（有效 batch 32，
   與 r3.2 的 2 張 GPU × 16 相同），1,793 步，約 4.5 小時。最終 train loss 0.0946、dev loss 0.2679。
3. 一樣每一輪都從 `openai/whisper-large-v3-turbo` 重新開始，不是接續 r3.2 的權重。

腳本在 GitHub repo `iblislin/whisper-nib` 的 `tools/gpu-train/`：`pipeline_r4.sh`、`build_train_mix_r4.py`
（沒有使用者資料時，mix 等同 r3.2），以及 `tools/build_r4_user_set.py`（建立使用者資料集並證明它與評估集不相交）。
本輪使用的「重複 4 份」選項（`--user-copies 4`）是在上述腳本最後一次公開提交之後才加的，若 repo 裡還沒有，
以 repo 的最新提交為準。維護者個人的詞彙清單與錄音不在 repo 裡。

## 訓練資料

> **資料來源說明（2026-12-12 補註）。** 這個模型的訓練資料含有 **BreezyVoice 合成的語音**（下一段的「合成語音」）。BreezyVoice 的產生器包含
> CosyVoice（阿里巴巴，PRC）釋出的權重：論文（arXiv 2501.17790 §3.2.2）寫「We train only the LLM」，而它的 `flow.pt`、`hift.pt`、`speech_tokenizer_v1.onnx`、
> `campplus.onnx` 與 `FunAudioLLM/CosyVoice-300M` 的同名檔案 sha256 完全相同。模型的權重是從 OpenAI 的 `whisper-large-v3-turbo` 微調而來（非 PRC），
> 但訓練資料有一部分是用 PRC 製造的權重產生的。**2026-12-12 起訓練的新模型不再使用合成語音**；這個已發佈的版本維持不變。
> 細節見 [`../train-data-licences.md`](../train-data-licences.md) 與 [`../model-lineage.md`](../model-lineage.md)。
> *Data provenance note: the training data includes speech synthesised with BreezyVoice, whose generator contains CosyVoice weights (PRC).
> Models trained after 2026-12-12 exclude it; this published version is unchanged.*

**公開資料**與 r3.2 完全相同（合成語音、Common Voice 17.0 zh-TW、NTUML2021 抽樣；各資料集的授權與
出處見最後一節 r3.2 model card 的「訓練資料」）。

**維護者自己的錄音**（r4 新增，不散布）：

| 項目 | 數量 |
|---|---|
| 訓練用錄音 | 312 段，共 39.5 分鐘（不同的音訊約 0.66 小時） |
| 在訓練 mix 裡的份數 | 每段重複 4 份，共 1,248 列，佔 17,179 列的 7.3 % |
| 標籤 | 維護者在口述後看過、接受或手動修正的文字；**不使用模型原本輸出的草稿**。標籤經過與公開資料相同的正規化與閘門 |
| 與評估集的關係 | 以檔名**與**音訊 sha256 兩種方式核對，與下一節的 50 段評估集完全不相交 |

- 錄音與逐字稿都**不**隨模型散布，本文件與兩個 repo 裡也沒有任何錄音內容。這些錄音是維護者自己的聲音與文字，
  沒有第三方授權問題，但因為權重是用它們訓練出來的，權重可能反映維護者的聲音、用字與說話習慣。
- 約 50 % 的訓練列帶 `<|startofprev|>` 提示詞（與 r3.2 相同的機制，其中包含維護者實際使用的技術詞彙清單）。

## 評估

### 維護者自己的 50 段評估集（私人，不散布）

50 段維護者的錄音，**從未用來訓練**（見上）：自由口述不看草稿 12 段（blind）、在草稿上修正 23 段（assisted）、
朗讀 15 段（read）。解碼走 app 的 CTranslate2 路徑（CPU、float32），設定、hotwords 與後處理三個模型完全相同；
CER（字元錯誤率）在去掉贅詞（filler）後計算，標點不計。

| 子集（段數） | r3.2 CER | r4 CER | r4 − r3.2（百分點） |
|---|---|---|---|
| blind（12） | 11.42 % | 5.13 % | −6.29 |
| assisted（23） | 2.37 % | 2.69 % | **+0.32** |
| read（15） | 7.29 % | 5.78 % | −1.51 |
| **全部（50）** | **5.98 %** | **4.07 %** | **−1.91** |

- 兩個輪次的輸出都沒有 U+FFFD 亂碼字元、沒有重複迴圈。
- 進步主要來自英文與專有名詞的錯誤字數（183 → 114 個字元）；同音字錯誤的區域反而從 8 個增加到 12 個
  （個位數，50 段的樣本，只能說是跡象）。
- assisted 子集 r4 略差（+0.32）。**這個評估集只有 50 段、一位說話者，而且與訓練資料是同一個人的錄音習慣**，
  進步幅度不應當成對其他人的預期。
- 同一個評估集、同樣設定下，Breeze-ASR-25（MediaTek，Apache-2.0，不隨本專案散布）的全部 CER 是 3.66 %，
  比 r4 低；解碼時間約為 r3.2／r4 的 1.9 倍。
- assisted 子集的草稿來自第三方的 `faster-whisper-large-v3-turbo`，不是 r3.2 也不是 r4；
  參考答案是維護者輸入或修正的文字。

### 公開資料集

條件：CTranslate2 fp16、faster-whisper、beam 5、不開 VAD；各 300 段；CER 在雙方都做 OpenCC `s2twp`、
去掉標點與空白後計算（與 r3.2 的評估相同）。r3.2 的數字取自它既有的評估結果（同一組腳本與條件），與 r4 的報告並排。

| 資料集 | 解碼 | hotwords | r3.2 CER | r4 CER |
|---|---|---|---|---|
| formosaspeech | 含時間戳記 | 無 | 26.71 % | 27.37 % |
| formosaspeech | 不含時間戳記 | 無 | 26.13 % | 27.54 % |
| formosaspeech | 含時間戳記 | 有 | 42.96 % | **47.40 %** |
| formosaspeech | 不含時間戳記 | 有 | 39.81 % | **44.62 %** |
| Common Voice zh-TW test | 含時間戳記 | 無 | 6.75 % | 6.75 % |
| Common Voice zh-TW test | 不含時間戳記 | 無 | 6.79 % | 6.58 % |
| Common Voice zh-TW test | 含時間戳記 | 有 | 6.62 % | 6.91 % |
| Common Voice zh-TW test | 不含時間戳記 | 有 | 6.62 % | 6.71 % |

- **在 formosaspeech（約 50 秒的長篇真實語音）上，r4 比 r3.2 差**：不加 hotwords 差 0.66～1.41 個百分點，
  加了 hotwords 差 4.4～4.8 個百分點。加 hotwords 時 formosaspeech 本來就會大幅變差（基底 turbo 也一樣，
  見 r3.2 的評估一節），但 r4 在這個情境下更差，這是 r4 相對於 r3.2 的**退步**，原因沒有查明。
- Common Voice 短音檔上兩輪相當，差在 ±0.3 個百分點以內。
- U+FFFD 與重複標點：r4 在不加 hotwords 時 formosaspeech 各有 1～4 行 U+FFFD（r3.2 為 0）；
  加 hotwords 時兩輪都有（r4 21～29 行、r3.2 22～37 行）。
- `MediaTek-Research/formosaspeech` 與 Common Voice 只用於評估，從未拿來訓練；授權與來源的說明見 r3.2 model card。
- whisper.cpp 的 ggml 版與 CTranslate2 版的辨識結果是否逐字相同，沒有在公開資料集上量過。

## 已知限制

- 在公開的長篇真實語音上沒有進步，加 hotwords 時比 r3.2 更差（見上）。
- 進步是在維護者自己的錄音上量到的（50 段、一位說話者）；對其他說話者、口音與環境的效果沒有量過。
- 訓練資料以合成語音、朗讀語音與一位說話者的口述為主，真實的口語、口音與嘈雜環境的代表性有限。
- 長音檔（超過 30 秒）加上很長的 hotwords 清單時，可能出現重複迴圈或寫出英文（任何 turbo 模型都會）。
- 會加標點，標點風格學自合成文字、Common Voice 與維護者的錄音，未必符合每個人的習慣。
- 只針對繁體中文（台灣華語）與中英夾雜；其他語言沒有評估。

## 授權

與 r3.2 相同：**權重 Apache-2.0**，基底模型 `openai/whisper-large-v3-turbo` 的 MIT 著作權聲明
（Copyright (c) 2022 OpenAI）一併保留；公開訓練資料各自的授權與出處標示見最後一節 r3.2 model card。
維護者自己的錄音不散布。

## ggml 轉換方式

與 r3.2 相同：用 whisper.cpp v1.9.6（`96ec4d9`）的 `models/convert-h5-to-ggml.py` 把合併後的 HF 權重
轉成 f16 ggml（需要 `openai/whisper` repo 裡的 `mel_filters.npz`），再用 `whisper-quantize` 做出 q8_0。
**驗證**：用同一組腳本與同一個 whisper.cpp 版本，從 r3.2 合併後的 HF 權重重新轉換，得到的 f16 與 q8_0
檔案與已發佈的 r3.2 檔案位元組完全相同（sha256 `dbe073bb…f054f9`、`b671fe55…31898a`），所以 r4 的轉換方式
與 r3.2 一致。CTranslate2 版由 `tools/gpu-train/merge_and_convert.sh` 轉出。ggml 與 CT2 出自同一份合併權重；
兩種格式之間沒有可以互相核對的雜湊，未逐位元確認。

---

# 附：上一輪 r3.2 的 model card

下面是 r3.2 發佈時的 model card，內容未改（其中「本 repo」「目前」等字眼指 r3.2 發佈當時）。
