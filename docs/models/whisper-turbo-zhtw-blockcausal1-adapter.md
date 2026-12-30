---
license: apache-2.0
language:
- zh
- en
base_model: iblislin/whisper-turbo-zhtw-ggml
base_model_relation: adapter
pipeline_tag: automatic-speech-recognition
library_name: whisper.cpp
tags:
- automatic-speech-recognition
- whisper
- lora
- adapter
- streaming
- block-causal
- zh-TW
- taiwan-mandarin
- whisper.cpp
---

# whisper-turbo-zhtw 的即時預覽 adapter（blockcausal1）

## 這是什麼

兩個小檔案（各約 47 MB），讓 whisper-turbo-zhtw **一邊錄音一邊顯示文字**。它們是加在 encoder 上的 LoRA adapter，**不是模型，不能單獨使用**：

| 檔案 | 只能配這個模型 |
|---|---|
| `whisper-turbo-zhtw-r7.1-blockcausal1-adapter-v2.gguf` | whisper-turbo-zhtw **r7.1**（ggml q6_k、q8_0 或 f16） |
| `whisper-turbo-zhtw-r6-blockcausal1-adapter.gguf` | whisper-turbo-zhtw **r6**（ggml f16 或 q8_0） |

檔案裡記著底模的指紋，載入到別的模型會被拒絕。

r7.1 的第一版檔案（沒有 `-v2`）仍在原本的 release，內容沒有改。

- 它只能配 f16 與 q8_0。
- 兩版的權重逐位元相同。`-v2` 只多記了 q6_k 的指紋。

- **誰會用到**：WhisperNib 0.4.0 起的即時預覽。**0.3.x 用不到，不需要下載。**
- **只影響預覽**：錄音中 adapter 打開；放開按鍵後 adapter 關掉，由原本的模型重算整段。adapter 關掉時，輸出與原本的模型逐字相同
  （r6、r7.1 各以 Common Voice 300 段與維護者聽寫 50 段核對）。
- **GTX 1650（4 GB）開著 app 用過**（r7.1 q8_0、Vulkan、Windows）：`whisper-server` 用了 1,676 MB 顯示記憶體。預覽自己的延遲還沒有量。
- **需要 WhisperNib 的 whisper.cpp 分支**：block-causal 的運算在 `packaging/whisper.cpp/patches/` 的 patch 裡，原版 whisper.cpp、
  faster-whisper 與 transformers 都不能直接使用這兩個檔案。

## 怎麼用

一般使用者（WhisperNib 0.4.0）：

1. 準備和你用的模型同一輪的兩個檔案：這個 adapter，以及該輪的 **q8_0** 模型（`ggml-whisper-turbo-zhtw-<r7.1 或 r6>-q8_0.bin`；r7.1 也可以用 q6_k。在「設定 › 模型」的清單下載）。
2. 按「設定 › 錄音」的「下載預覽檔」，或按「設定 › 模型」清單裡「即時預覽」那一列的「下載」。附 q8_0 模型的 Windows 安裝檔和免安裝版已經內附 r7.1 的。
3. 確認「設定 › 錄音 › 提示 › 錄音時即時預覽（Whisper）」開著。它預設開啟。

預設用 q8_0；選了 r7.1 的 q6_k 檔就用 q6_k。f16 可以手動選。f16 配置不起來時自動改用小檔。q6_k 配置不起來時不開即時預覽。缺檔案或其他原因沒有預覽時，「狀態」頁會說明，聽寫照常。細節與限制見
[`docs/whispercpp-backend.md`](../whispercpp-backend.md)。

直接使用分支的伺服器（建置方式見 [`packaging/whisper.cpp/README.md`](../../packaging/whisper.cpp/README.md)）：

```
whisper-server -m ggml-whisper-turbo-zhtw-r7.1-q8_0.bin --stream-adapter whisper-turbo-zhtw-r7.1-blockcausal1-adapter-v2.gguf
```

## q6_k 與 q8_0 的預覽

同一個 r7.1 adapter，配 q6_k 檔和配 q8_0 檔各跑一次。共 210 段：維護者聽寫 50 段、formosaspeech 20 段、Common Voice zh-TW
140 段。CER（%）越低越好，差是 q6_k 減 q8_0 的百分點與 95 % 區間。

| 量了什麼 | q6_k | q8_0 | 差 |
|---|---|---|---|
| 串流最後文字 | 5.90 | 5.87 | +0.02 [−0.10, +0.15] |
| 錄音中畫面上的文字 | 6.02 | 5.95 | +0.07 [−0.04, +0.18] |
| 100 段短句的錄音中畫面 | 11.27 | 10.10 | **+1.18 [+0.22, +2.43]** |

- 短句的錄音中畫面，q6_k 比較差。放開按鍵後的最後文字看不出差異。
- 每步時間的中位數是 q8_0 的 1.05 倍。顯示記憶體少約 160 MiB。
- 只量了一張顯示卡（RTX 5060 Ti、Vulkan）。

## 評估

串流時**最後文字**的混合錯誤率（MER，%），越低越好。一個中文字算一個單位，一個英文單字也算一個單位。兩邊先做 OpenCC `s2twp`，標點不計。
區間是逐段配對 bootstrap（10,000 次）的 95 % 信賴區間，差是百分點。
這些數字是預覽自己的準確度；貼進視窗的文字來自原本的模型。

| 評估集（段數） | r7.1 離線 | **r7.1 預覽** | 差 | r6 離線 | **r6 預覽** | 差 |
|---|---|---|---|---|---|---|
| 維護者聽寫（50，私人） | 4.92 | 5.46 | +0.54 [−0.66, +2.00] | 4.88 | 5.01 | +0.13 [−1.30, +1.62] |
| Common Voice 17 zh-TW test（300） | 5.08 | 5.25 | +0.17 [−0.48, +0.79] | 5.33 | 5.33 | +0.00 [−0.59, +0.62] |
| formosaspeech（前 20 段，30 秒以內） | 9.14 | 10.22 | **+1.08 [+0.21, +2.08]** | 8.40 | 10.69 | **+2.28 [+0.83, +3.92]** |
| Common Voice 接成的長輸入（43） | 6.95 | 5.88 | −1.06 [−2.25, +0.00] | 7.04 | 6.11 | −0.93 [−2.04, +0.18] |

formosaspeech 上，兩個 adapter 的預覽都比原本的模型差一些。這一組只有 20 段。其他三組看不出差異。

兩個 adapter 互相比較，四組的區間都含 0，看不出差異。

> **更正（2026-12-25）：** 這張表原本是字元錯誤率（CER）。現在用同一批輸出重算成 MER，和主模型的說明頁一致。兩種數字不能互相比較。
> r7.1 在 formosaspeech 的差原本是 +0.73 [+0.00, +1.66]，區間剛好碰到 0。

## 訓練

- 只在 encoder 加 LoRA（rank 32、alpha 64；q、k、v、out、fc1、fc2），decoder 凍結；23.6 M 參數，fp16。
- 老師是同一個 encoder 關掉 LoRA、看得到整段聲音的輸出；損失是交叉熵加知識蒸餾加 encoder 輸出的距離。每批隨機抽 block 大小，五批中有一批用完整範圍。
- 兩個 adapter 的資料、配方與時間上限相同（1 張 V100，約 2 小時；r6 1,210 步、r7.1 1,232 步），只差起點。單次訓練、單一種子。

## 訓練資料

72,681 列真人語音，與 r6 的訓練資料相同但**去掉維護者本人的錄音**；沒有合成語音，也沒有背景噪音錄音。

| 來源 | 授權 |
|---|---|
| Common Voice 17.0 zh-TW | CC0 1.0 |
| Common Voice 25.0 zh-TW，標籤由模型產生（兩個模型輸出一致的片段） | 鏡像標示 CC0 1.0；來源頁的條款沒有讀到 |
| NTUML2021（`ky552/ML2021_ASR_ST`） | 上傳者寫 MIT，未向權利人確認 |

後兩項有沒能確認的地方；維護者在 2026-12-17 知道這些狀況後決定照用並公開 r6，r7.1 與這兩個 adapter 沿用這個決定。
細節見 [`train-data-licences.md`](../train-data-licences.md)。底模 r6 與 r7.1 本身的訓練資料包含維護者的錄音，見各自的 model card。

## 限制

- 只針對繁體中文（台灣華語）與中英夾雜；其他語言沒有評估。
- 聽寫 50 段只有維護者一位說話者。
- 預覽的文字會在錄音中修改，不要當成最後結果。

如果訓練資料裡有你的句子、聲音或作品，請到 <https://github.com/iblislin/whisper-nib/issues> 開 issue；之後的訓練會移除那些列，
但已經訓練好的檔案無法只拿掉某幾列。

## 授權

**Apache-2.0**（與 r6、r7.1 相同）；基底模型 `openai/whisper-large-v3-turbo` 的 MIT 著作權聲明（Copyright (c) 2022 OpenAI）一併保留。

---

# English summary

Two small LoRA adapters (about 47 MB each) that make whisper-turbo-zhtw show text **while you speak**. They are not models: each one
works only with its own round (r7.1: ggml q6_k, q8_0 or f16, in the `-v2` file; r6: f16 or q8_0), and the loader refuses it on any other model by fingerprint. They are for the
live preview of WhisperNib 0.4.0 and later; 0.3.x does not use them. They need WhisperNib's whisper.cpp patches
(`packaging/whisper.cpp/`); stock whisper.cpp, faster-whisper and transformers cannot load them.

The adapter is on while recording and off for the final pass, so the pasted text is exactly the base model's (checked: identical on 300
Common Voice and 50 dictation clips for each round). Preview accuracy (MER of the last streamed text: Chinese characters and
Latin words count one each) against the base model offline: no measurable difference on dictation, Common Voice and long inputs; on
formosaspeech (20 clips) both previews are worse, r6 by 2.28 points [0.83, 3.92] and r7.1 by 1.08 [0.21, 2.08].
Both sides are converted with OpenCC s2twp before they are compared; punctuation does not count.
Until 2026-12-25 this page
gave the character error rate (CER) of the same outputs.

Training: encoder-only LoRA (rank 32, alpha 64), 72,681 rows of real speech (Common Voice 17 and 25 zh-TW, NTUML2021), without the
maintainer's own recordings. The labels of Common Voice 25 are model outputs, and the terms of that release and of NTUML2021 could not be
fully confirmed; see `docs/train-data-licences.md`. Licence: **Apache-2.0**, base model MIT notice kept.
