---
license: apache-2.0
language:
- zh
- en
base_model: openai/whisper-large-v3-turbo
pipeline_tag: automatic-speech-recognition
library_name: ctranslate2
tags:
- automatic-speech-recognition
- whisper
- lora
- zh-TW
- taiwan-mandarin
- traditional-chinese
- code-switching
- dictation
- noise-robust
- ctranslate2
- whisper.cpp
metrics:
- mer
model-index:
- name: whisper-turbo-zhtw r7.1
  results:
  - task:
      type: automatic-speech-recognition
    dataset:
      name: Common Voice 17.0 zh-TW test (300-clip sample, no hotwords)
      type: mozilla-foundation/common_voice_17_0
      config: zh-TW
      split: test
    metrics:
    - type: mer
      value: 5.08
      name: MER %, 95% CI 3.88 to 6.38
  - task:
      type: automatic-speech-recognition
    dataset:
      name: the same 300 clips mixed with real noise at 0 dB SNR
      type: mozilla-foundation/common_voice_17_0
      config: zh-TW
      split: test
    metrics:
    - type: mer
      value: 10.87
      name: MER %, 95% CI 8.78 to 13.07
  - task:
      type: automatic-speech-recognition
    dataset:
      name: maintainer dictation set, 50 clips, private (no hotwords)
      type: private
    metrics:
    - type: mer
      value: 4.92
      name: MER %, 95% CI 3.37 to 6.71
---

# whisper-turbo-zhtw r7.1 的 model card

## 這個模型做什麼

r7.1 是 **台灣華語（zh-TW）的口述聽寫模型**，用途是 WhisperNib 這類「按快捷鍵、說一段話、文字貼進目前視窗」的工具，
句子裡可以夾英文單字與技術詞彙（code-switching）。基底是 OpenAI 的 `openai/whisper-large-v3-turbo`（4 層 decoder），
用 LoRA（rank 32、alpha 64）微調，合併回基底，再轉成 CTranslate2 float16 與 whisper.cpp 的 ggml（f16、q8_0）。
它**不是** MediaTek 的 Breeze-ASR-25，也不是從它衍生的；Breeze-ASR-25 在這份文件裡沒有用到。

與之前每一輪一樣，r7.1 是從基底模型重新訓練的一個新 LoRA，不是接續 r6 的權重。

## 直接輸出繁體中文

不用轉換，模型自己寫的就是繁體字，幾乎沒有簡體。

| | 每 1 萬個漢字裡的簡體字 | 出現過簡體字的輸出 |
|---|---|---|
| OpenAI large-v3-turbo | 2,436 | 75 % |
| **whisper-turbo-zhtw r7.1** | **4.6** | **2.0 %** |

FormosaSpeech 朗讀錄音，約 11 萬個漢字，沒有給提示，沒有用 OpenCC 轉換。不是完全沒有：要保證一個簡體字都沒有，請再接 OpenCC。

## 與 r6 相比改了什麼

一句話：**語音資料與配方都是 r6 的，另外學會在背景雜訊裡聽、在沒有人說話時不寫字。**

| 項目 | r6 | r7.1 |
|---|---|---|
| 語音資料 | 76,065 列（只有真人語音） | 76,047 列：r6 的語音列**扣掉 NTUML2021 的 18 列**（它們的文字與 NTUML 評估集重疊） |
| 背景雜訊 | 無 | 每一列語音有 50 % 的機率混進一段真實的環境錄音，訊噪比（SNR）在 0 到 30 dB 之間均勻抽 |
| 非語音列 | 無 | **2,300 列空白標籤的非語音**：459 列是合成的訊號（靜音、抖動、白噪音、粉紅噪音），1,841 列切自噪音池的錄音；模型從這些列學到「沒有人說話就什麼都不寫」 |
| 噪音池 | — | 3,719 段、12.34 小時，**授權全部是公眾領域、CC0 或 CC BY**（見「訓練資料」） |
| 步數 | 3,566 | 3,673；取 dev 最佳的第 3,500 步 |
| 大小與速度 | 4 層 decoder | 相同（同一個基底、同樣的檔案大小） |

**為什麼叫 r7.1 而不是 r7**：先訓練的 r7 用的噪音池裡有 126 段錄音的授權不是公眾領域、CC0 或 CC BY
（121 段 CC BY-SA、4 段 CC BY-ND、1 段找不到授權紀錄，全部來自 MUSAN，幾乎都是音樂）。維護者決定拿掉這 126 段、
其他完全照 r7 重新訓練，這就是 r7.1；r7 本身不發佈。拿掉之後沒有量到任何損失（見「評估」）。

## 評估

### 怎麼量的

- 模型：r7.1、r6、r7 各自 best-dev 的合併權重（fp16），1 張 Tesla V100；同一份離線評估程式、同樣的解碼。
- 解碼：WhisperNib 自己的 greedy 解碼器（app 抑制的 token 與重複截斷），語言 `zh`，**不加 hotwords、不加提示詞**。
- 指標：混合錯誤率（MER，中文算字、英文算單字，合在一起算），先做 OpenCC `s2twp`，標點不計。
- 區間：逐段配對的 bootstrap（10,000 次，固定種子）95 % 信賴區間；差是百分點（pp），負的代表 r7.1 比較低。
  區間不含 0 才寫「有差」，含 0 就寫「看不出差異」。
- 數字是單次訓練、單一種子的結果。種子之間的變動沒有量過。

### 乾淨語音：與 r6、r7 看不出差異

MER %，r7.1 的括號是 95 % 信賴區間；差的括號是配對區間。

| 評估集（段數） | r6 | r7 | r7.1 | r7.1 − r6 | r7.1 − r7 |
|---|---|---|---|---|---|
| 維護者聽寫（50） | 4.88 | 4.66 | 4.92 [3.37, 6.71] | +0.04 [−0.54, +0.57] | +0.27 [−0.24, +0.89] |
| Common Voice zh-TW test（300） | 5.33 | 5.12 | 5.08 [3.88, 6.38] | −0.25 [−0.89, +0.38] | −0.04 [−0.50, +0.39] |
| Common Voice 片段接成的長輸入（43） | 7.04 | 6.73 | 6.95 [5.54, 8.43] | −0.09 [−1.07, +0.91] | +0.22 [−0.36, +0.83] |
| NTUML2021 評估（300） | 7.52 | 7.23 | 7.62 [6.20, 9.16] | +0.11 [−0.60, +0.81] | +0.40 [−0.14, +0.92] |
| 維護者的 held-out 錄音（413） | 3.57 | 3.77 | 3.73 [2.95, 4.75] | +0.17 [−0.08, +0.42] | −0.03 [−0.28, +0.20] |

十個區間全部含 0：**在乾淨語音上，r7.1 與 r6、與 r7 都沒有可分辨的差別。** 以這些集合的大小，只能排除大約 1 pp 以上的退步。
維護者的兩組錄音（50 段聽寫、413 段 held-out）是私人資料，只記錄錯誤率。

> **註（2026-12-24，MER）：** Common Voice 300 段裡有 5 段、NTUML2021 300 段裡有 8 段的句子出現在 r6 到 r8 的訓練文字裡。拿掉後 r7.1 是 5.15 與 7.34（原本 5.08 與 7.34），r6 是 5.40 與 7.23（原本 5.33 與 7.23）；兩者的比較都不變，包括 0 dB 與 5 dB 的雜訊。這裡的 NTUML2021 用的是修正空格問題之後的計分，所以原本的值不是上表的 7.62 與 7.52。
>
> **Note (2026-12-24, MER):** the sentences of 5 of the 300 Common Voice clips and 8 of the 300 NTUML2021 clips stand in the training texts of r6 to r8. Without them r7.1 has 5.15 and 7.34 (before: 5.08 and 7.34) and r6 has 5.40 and 7.23 (before: 5.33 and 7.23). No comparison between the two changes, the 0 dB and 5 dB noise sets included.

### 與基底模型比：數字統一成同一種寫法

朗讀的句子裡有數字時，基底模型 large-v3-turbo 多半寫成阿拉伯數字，r7.1 多半寫成中文數字，所以直接比錯誤率時，兩者的差會混入寫法不同的部分。把兩邊的數字都統一成同一種寫法之後，在 Common Voice 300 段上，r7.1 的 MER 是 5.08，基底是 8.37，
r7.1 比基底低 3.3 個百分點（−3.29 [−4.69, −1.99]）；沒有統一時是 9.54 與 −4.46 [−6.04, −2.98]。
r7.1 的訓練資料大部分也來自 Common Voice（不同的錄音），所以這一組對它有利；在其他來源的錄音上，差距會不同。

In read sentences the base model large-v3-turbo mostly writes numbers in digits and r7.1 mostly in Chinese numerals, so a plain comparison of error rates also counts this difference in writing. With numbers in one form on both sides, r7.1 has an MER of 5.08 on the 300 Common Voice clips and the base model 8.37:
3.3 points lower (−3.29 [−4.69, −1.99]); without that step it was 9.54 and −4.46 [−6.04, −2.98].
Most of r7.1's training data also comes from Common Voice (other recordings), so this set favours it; on speech from other sources the difference will not be the same.

### 吵雜語音：0 dB 與 5 dB 比 r6 好

同樣的 300 段 Common Voice，每段混進一段**不在任何訓練噪音池裡**的真實錄音（打字、風扇、街道、音樂等），固定種子，三個模型用同一批混音。

| SNR | r6 | r7 | r7.1 | r7.1 − r6 | r7.1 − r7 |
|---|---|---|---|---|---|
| 0 dB | 12.33 | 11.08 | 10.87 [8.78, 13.07] | **−1.46 [−2.61, −0.30]** | −0.21 [−1.06, +0.64] |
| 5 dB | 9.00 | 8.33 | 7.96 [6.34, 9.72] | **−1.04 [−1.99, −0.12]** | −0.37 [−1.07, +0.32] |
| 10 dB | 7.04 | 6.50 | 6.54 [5.06, 8.18] | −0.50 [−1.20, +0.24] | +0.04 [−0.59, +0.68] |
| 20 dB | 6.12 | 5.58 | 5.58 [4.24, 7.02] | −0.54 [−1.21, +0.12] | 0.00 [−0.43, +0.46] |

在 0 dB 與 5 dB（雜訊和人聲差不多大）時，r7.1 比 r6 低 1.46 與 1.04 pp，區間不含 0；10 dB 與 20 dB 的點估計也比較低，但區間含 0。
與 r7 在四個 SNR 都看不出差異。

### 非語音：沒有人說話時，幾乎不再編出文字

102 段公開的非語音錄音（靜音、抖動、白／粉紅噪音、打字、呼吸、風扇、街道、音樂等），沒有參考文字，只算「印出了什麼」。
每格是「印出任何東西的段數」原本 → 把只有標點或空白的輸出當成空白之後。

| 引擎與設定 | r6 | r7 | r7.1 |
|---|---|---|---|
| whisper.cpp q8_0，不開 VAD | 102 → 102 | 98 → 6 | 102 → **8** |
| whisper.cpp q8_0，app 的設定（VAD 開） | 9 → 9 | 9 → 8 | 9 → **7** |
| CTranslate2 float16，不開 VAD | 102 → 102 | 101 → 4 | 102 → **9** |
| CTranslate2 float16，app 的設定（內建 VAD） | 7 → 7 | 7 → 4 | 7 → **5** |

- **不開 VAD 時，r6 在 102 段都會編出文字；r7.1 只剩 8 段（whisper.cpp）與 9 段（CTranslate2）**，前提是把只有標點的輸出當成空白。
- **單獨的「。」**：不開 VAD 時，r7.1 在 94 段只印一個「。」。原因是模型想輸出「空」，而 Whisper 的解碼規則不允許在第一個位置就結束，
  次佳的就是「。」。WhisperNib 0.3.6 起，辨識結果只有標點時當作沒有聽到文字，不貼上（#231）；直接用 whisper.cpp 或 faster-whisper 的人請自己做同樣的處理。
  在五個語音集共 1,106 段裡，沒有一段的整段輸出只有標點，所以這條規則不會吃掉真正的語音。
- 與 r7 相比 r7.1 多幾段有字的輸出，主要是呼吸聲（人聲）；配對來看 whisper.cpp 1 段對 3 段（精確 McNemar 檢定 p = 0.63）、
  CTranslate2 0 段對 5 段（p = 0.06），**不能說比較差，也不能說一樣**。這些計數沒有區間。
- app 的設定本來就開著 VAD，所以使用者平常看到的改變比「不開 VAD」那一列小。

完整的量測、控制組與限制見 [`docs/research/r7-results.md`](../research/r7-results.md) §13（r7 的部分在同一份文件的前幾節）。

## 使用方式

**WhisperNib**（建議）：app 的模型清單與 Windows 完整版安裝檔內附的是 r7.1（建議）；r6、r4 與 r3.2 留在清單的「舊版」，仍可下載。
whisper.cpp 引擎（Windows 版、AppImage）用 ggml 檔，CTranslate2 引擎用 CT2 檔。

**檔案來源**：GitHub release [`models-whisper-turbo-zhtw-r7.1`](https://github.com/iblislin/whisper-nib/releases/tag/models-whisper-turbo-zhtw-r7.1)，
或 Hugging Face 的 [`whisper-turbo-zhtw-ct2`](https://huggingface.co/iblislin/whisper-turbo-zhtw-ct2) 與 [`whisper-turbo-zhtw-ggml`](https://huggingface.co/iblislin/whisper-turbo-zhtw-ggml)（tag `r7.1`）。
CT2 的五個檔案是 `ct2-whisper-turbo-zhtw-r7.1-<檔名>`：放進同一個資料夾，去掉 `ct2-whisper-turbo-zhtw-r7.1-` 前綴即可。
`SHA256SUMS.txt` 列出每個檔案的 sha256。

**faster-whisper**：

```python
from faster_whisper import WhisperModel

model = WhisperModel("whisper-turbo-zhtw-r7.1", device="cuda", compute_type="float16")
segments, info = model.transcribe("audio.wav", language="zh", beam_size=5, vad_filter=True)
text = "".join(segment.text for segment in segments)
```

**whisper.cpp**：`whisper-cli -l zh -m ggml-whisper-turbo-zhtw-r7.1-q8_0.bin -f audio.wav`。
轉換方式與 r6 相同（whisper.cpp v1.9.6 的 `convert-h5-to-ggml.py`，再用 `whisper-quantize` 做 `q8_0`），
用的就是上面評估的那份合併權重；兩個 ggml 檔與 CT2 檔都用 `samples/jfk.wav` 檢查過能載入並正確轉寫。
**語音的準確度是用合併權重量的**，ggml 與 CT2 檔沒有另外在語音集上量；非語音一節的數字則是用 CT2 檔與同樣方法轉出的 ggml q8_0 量的。

## 檔案

| 檔案 | 大小（位元組） | sha256 |
|---|---|---|
| `ggml-whisper-turbo-zhtw-r7.1-q8_0.bin` | 874,188,075 | `c4bbc345b1ee1ddbcd8e6697e43ce4afed3f59dc7c87c77e0b4029b98e71a46f` |
| `ggml-whisper-turbo-zhtw-r7.1-q6_k.bin`（2026-12-24 加入） | 680,343,215 | `927a6dea630bba5104ab953070817fe02f3289afa02314b2d7b21295ad2ec2fc` |
| `ggml-whisper-turbo-zhtw-r7.1-f16.bin` | 1,624,555,275 | `bb0ff89cf84b9e4e22db56c2cb870f48843e696ab2662380895781cefa27b39c` |
| `ct2-whisper-turbo-zhtw-r7.1-model.bin`（CTranslate2 float16） | 1,617,884,929 | `5274afbc18fda4e712e16f96d898153785c4dba0f5e6e04d99e5d7b37afe434e` |
| `ATTRIBUTION.txt`（噪音池每一段的來源、作者與授權） | 606,846 | `d1540e7d84b2078464d43ad8d98c01ef318203376ad34eb1b1ae7a54c1f987bd` |

CT2 另有 `config.json`、`preprocessor_config.json`、`tokenizer.json`、`vocabulary.json`（與 r6 的逐位元相同），release 另附 VAD 模型
`ggml-silero-v6.2.0.bin`（與 r6 的相同）。合併後的 Hugging Face 權重（fp16，可用來再微調）也在同一個 release，檔名以 `hf-whisper-turbo-zhtw-r7.1-` 開頭：
`model.safetensors` 1,617,824,864 位元組，sha256 以 `5295bcdafbeeda45` 開頭，另有設定檔與 tokenizer 檔；完整的 sha256 在 release 的 `SHA256SUMS.txt`。

### q6_k：給沒有獨立顯示卡的電腦

有獨立顯示卡請用 q8_0。只有處理器、或只有內建顯示晶片時，可以改用 q6_k：檔案比較小，用處理器時比較快：

| 每段錄音的時間 | q8_0 | q6_k |
|---|---|---|
| 處理器 i7-12700，24 段的平均 | 11.7 秒 | **7.3 秒** |
| 處理器 Xeon E5-2660（2012 年，沒有 AVX2），4 段的平均 | 26.8 秒 | **22.0 秒** |
| 顯示卡 RTX 5060 Ti，24 段的平均 | 0.37 秒 | 0.37 秒 |
| 顯示卡 GTX 1650，12 段的平均 | **1.44 秒** | 1.51 秒 |

準確度（MER，%；同一份 r7.1、whisper.cpp、完整的 30 秒視窗、不加 hotwords；差是 q6_k − q8_0，括號是配對的 95 % 信賴區間）：

| 評估集 | q8_0 | q6_k | 差 |
|---|---|---|---|
| Common Voice zh-TW，300 段 | 5.12 | 5.00 | −0.12 [−0.42, +0.12] |
| 同 300 段加雜訊，5 dB | 8.12 | 8.41 | +0.29 [0.00, +0.64] |
| 同 300 段加雜訊，0 dB | 11.08 | 11.29 | +0.21 [−0.38, +0.78] |
| NTUML2021，300 段 | 7.66 | 7.37 | −0.29 [−0.58, 0.00] |
| 長輸入，43 段 | 7.61 | 7.65 | +0.04 [−0.31, +0.40] |
| **四組短錄音合計** | **7.98** | **7.99** | **+0.01 [−0.18, +0.20]** |

合計量不出損失，1,243 段裡有 1,169 段的文字完全相同。這些數字是用顯示卡算的，處理器的捨入略有不同，個別的字可能不一樣；維護者的聽寫沒有用 q6_k 量過。

## 訓練資料

### 語音：與 r6 相同，扣掉 18 列

76,047 列，**全部是真人語音；沒有使用任何合成語音**（沒有 BreezyVoice，也沒有其他 TTS）。下面「非語音」裡 459 列合成的訊號是靜音與噪音，不是語音。

| 來源 | 授權（細節見 `train-data-licences.md`） | 列數 |
|---|---|---|
| Common Voice 17.0 zh-TW（train、dev 多出來的、`other` 通過回讀檢查的） | CC0 1.0 | 41,080 |
| Common Voice 25.0 zh-TW，**標籤由模型產生**（兩個模型輸出一致的片段） | 鏡像標示 CC0 1.0；來源頁的條款沒有讀到 | 28,601 |
| NTUML2021（`ky552/ML2021_ASR_ST`）：r6 的 3,000 段扣掉 18 段 | 上傳者寫 MIT，未向權利人確認 | 2,982 |
| 維護者自己的標註錄音 846 段，每段重複 4 份 | 維護者本人的聲音與文字 | 3,384 |
| **合計** | | **76,047** |

每一項的取得方式、篩選與限制與 r6 相同，見 [r6 的 model card](whisper-turbo-zhtw-r6.md#訓練資料) 與 `train-data-licences.md`。
Common Voice 25 與 NTUML2021 兩項有沒能確認的地方；維護者在 2026-12-17 知道這些狀況後決定照用，r7.1 沿用這個決定。
維護者的錄音與逐字稿**不**散布；權重可能反映維護者本人的聲音與用字（與 r4、r6 相同）。

### 噪音與非語音：只用公眾領域、CC0 與 CC BY 的錄音

噪音池 3,719 段、12.34 小時，全部轉成 16 kHz 單聲道 16 位元後切段，其他不改；FSD50K 與 MUSAN 的片段切段後用語音活動偵測掃過，偵測到人聲的丟掉
（SONYC 與 Speech Commands 的片段沒有這一步；SONYC 是街頭錄音，可能含遠處的人聲）。
池與非語音評估集、所有訓練語音的音訊 hash 重疊是 0。

| 來源 | 授權 | 段數／小時 |
|---|---|---|
| FSD50K 開發切分（Fonseca 等人），只取逐段授權是 CC0-1.0 或 CC-BY-3.0 的 | 逐段 CC0-1.0／CC-BY-3.0 | 1,830／4.01 |
| MUSAN 的 noise 部分 | 依 MUSAN 各資料夾的 LICENSE，逐檔公眾領域或 CC BY | 1,210／5.81 |
| MUSAN 的 music 部分（CC BY-SA 與 CC BY-ND 的專輯已移除） | 依 MUSAN 各資料夾的 LICENSE，逐專輯公眾領域或 CC BY | 112／0.88 |
| SONYC-Backgrounds（Cramer 等人） | CC BY 4.0 | 550／1.53 |
| Google Speech Commands v0.02 的 `_background_noise_` | CC BY 4.0 | 17／0.11 |

依授權分：公眾領域／CC0 1,945 段，CC BY 1,774 段，沒有其他授權。**CC BY 要求標示作者**：每一段的編號、來源、授權原文、標題、作者與網址
都在 release 的 `ATTRIBUTION.txt`（3,719 列）。MUSAN 的授權取自它自己各資料夾的 LICENSE 檔，而不是 OpenSLR 頁面上整批的 CC BY 4.0。

2,300 列非語音列：459 列合成（靜音、抖動、白噪音、粉紅噪音），1,841 列從池裡的錄音切出，標籤都是空白。

### 下架與聯絡

如果訓練資料裡有你的句子、聲音、個人資料或作品，或者 `ATTRIBUTION.txt` 的標示有誤，請到
<https://github.com/iblislin/whisper-nib/issues> 開一個 issue，我們會修正標示，並把那幾列從之後的訓練資料移除。
**已經訓練好的 r7.1 權重無法只拿掉某幾列**；要讓權重不再包含它們，只能重新訓練，這一點先說清楚。

## 訓練設定

| 項目 | 值 |
|---|---|
| 基底 | `openai/whisper-large-v3-turbo`（fp16 載入） |
| 方法 | LoRA，rank 32、alpha 64、dropout 0.1，之後合併回基底 |
| 步數與批次 | 3,673 步；每步 16 筆 × 梯度累積 2 ＝ 有效批次 32 |
| 優化 | AdamW，學習率 1e-4，暖身 200 步後 cosine 降到接近 0，weight decay 0.05，梯度裁剪 1.0 |
| 輔助損失 | 字元 CTC，權重 0.1 |
| 資料擴增 | SpecAugment；每列 50 % 機率混一段噪音，SNR 0–30 dB 均勻 |
| 其他 | 種子 0；不蒸餾 |
| 選模型 | 每 250 步算一次 dev loss，取最佳：第 3,500 步，dev CE 0.2148（最後一步 0.2149；300 段乾淨的 Common Voice 17 dev） |
| 硬體與時間 | 1 張 Tesla V100 16 GB，約 9.34 小時，記憶體尖峰 6.64 GB |

訓練腳本在 GitHub repo `iblislin/whisper-nib` 的 `tools/gpu-train/`（`pipeline_r7.sh`、`launch_r7.sh` 的 `r71` 臂、`build_train_mix_r7.py`）；
維護者的詞彙清單與錄音不在 repo 裡。

## 限制

- **單次訓練、單一種子。** r7.1 與 r7 的非語音計數差在幾段之內，無法分開「池變小」與訓練隨機性。
- **評估資料少、說話者單一。** 聽寫的 50 段與 held-out 413 段都只有維護者一個人，而他也在訓練資料裡（其他錄音）。
- **這一輪沒有量加 hotwords 的準確度**，也沒有用 app 的 whisper.cpp 做法量語音集；r6 的 card 那些數字（加 hotwords）不能直接和這裡比。
- **非語音只有 102 段**，計數沒有信賴區間；app 的設定（VAD 開）下的改變很小。
- **單獨「。」**：見「非語音」一節；沒有做「只有標點就當空白」處理的程式會把它貼出來。
- 吵雜語音的測試只有一種語料（朗讀的 Common Voice）與一批固定的混音；真實環境的雜訊、迴響、多人說話沒有量。
- 只針對繁體中文（台灣華語）與中英夾雜；其他語言沒有評估。
- Common Voice 25 的標籤是模型輸出：兩個模型都聽錯的地方，錯誤會被當成正確答案學進去。

## 授權

權重以 **Apache-2.0** 發佈（與 r4、r6 相同），基底模型 `openai/whisper-large-v3-turbo` 的 MIT 著作權聲明
（Copyright (c) 2022 OpenAI）一併保留。訓練用的噪音錄音的作者標示在 release 的 `ATTRIBUTION.txt`。
每一份訓練資料的授權、取得方式與待決事項見 [`train-data-licences.md`](../train-data-licences.md)。這份文件不是法律意見。

## 各輪歷史

| 輪次 | 基底與資料 | 狀態 |
|---|---|---|
| r3.2 | large-v3-turbo；公開資料含 BreezyVoice 合成語音 | 已發佈 |
| r4 | r3.2 的配方＋維護者錄音 312 段 ×4 | 已發佈 |
| r6 | large-v3-turbo；真人語音 69.9 小時 | 已發佈 |
| r7-noaug | r6 的語音扣 18 列，不加雜訊（對照組） | 已評估，不發佈 |
| r7 | r7-noaug＋背景雜訊＋非語音列（噪音池含 126 段 CC BY-SA／BY-ND／授權不明的錄音） | 已評估，不發佈 |
| **r7.1**（本文件） | r7 的配方，噪音池只留公眾領域、CC0、CC BY | 已發佈 |

---

# English summary

**whisper-turbo-zhtw r7.1** is a Taiwan-Mandarin (zh-TW) dictation model with English words mixed in:
`openai/whisper-large-v3-turbo` fine-tuned with LoRA (rank 32, alpha 64), merged back, converted to CTranslate2 float16
and to whisper.cpp ggml (f16, q8_0). It is not MediaTek's Breeze-ASR-25 and not derived from it.

**It writes Traditional Chinese by itself.** No conversion needed: what the model writes is Traditional Chinese, with next to no Simplified characters.

| | Simplified-only characters per 10,000 Han characters | outputs with at least one |
|---|---|---|
| OpenAI large-v3-turbo | 2,436 | 75 % |
| **whisper-turbo-zhtw r7.1** | **4.6** | **2.0 %** |

Read speech (FormosaSpeech), about 110,000 Han characters, no prompt, no OpenCC. It is not zero: if not a single Simplified character may appear, run OpenCC on the output.

**What changed against r6.** The same real-speech data and recipe (76,047 rows: r6's minus 18 NTUML2021 rows whose text
overlaps the NTUML evaluation set; no synthetic speech), plus **background-noise augmentation** (each speech row gets a
noise recording mixed in with probability 0.5, SNR uniform 0 to 30 dB) and **2,300 empty-transcript non-speech rows**
(459 synthetic signals: silence, dither, white and pink noise; 1,841 cut from the noise pool). 3,673 steps, best dev at
step 3,500. The noise pool has 3,719 clips (12.34 h), all public domain, CC0 or CC BY (FSD50K, MUSAN, SONYC-Backgrounds,
Speech Commands); per-clip authors, titles, URLs and licences are in the release asset `ATTRIBUTION.txt`.
r7, trained first, also had 126 MUSAN clips under CC BY-SA, CC BY-ND or no known licence; r7.1 is r7 retrained without
them and is the round that is published. Removing them cost nothing that could be measured.

**Results** (MER %, merged fp16 weights, the app's greedy decoder, no hotwords; differences in pp with paired 95 % CIs):

Both sides are converted with OpenCC s2twp before they are compared; punctuation does not count.

| Set | r6 | r7.1 | r7.1 minus r6 |
|---|---|---|---|
| Maintainer dictation, 50 clips | 4.88 | 4.92 | +0.04 [−0.54, +0.57] |
| Common Voice zh-TW test, 300 | 5.33 | 5.08 | −0.25 [−0.89, +0.38] |
| The same 300 clips with real noise, 0 dB | 12.33 | 10.87 | −1.46 [−2.61, −0.30] |
| The same, 5 dB | 9.00 | 7.96 | −1.04 [−1.99, −0.12] |

- **Clean speech: no measurable difference** from r6 or r7 on five sets (all ten intervals include 0).
- **Noisy speech: better than r6 at 0 and 5 dB**; 10 and 20 dB point estimates lower, intervals include 0.
- **Non-speech** (102 public clips, voice-activity detection off): r6 writes text on all 102; r7.1 on 8 (whisper.cpp q8_0)
  and 9 (CTranslate2) once punctuation-only output counts as empty. It prints a lone "。" on 94 of them: the model wants to
  stop at once and the decoding rule forbids it. WhisperNib from 0.3.6 drops punctuation-only results (#231); do the same
  if you use the files directly. With the app's settings (detection on) the change is small (9 to 7, 7 to 5).
- **`q6_k`, for computers without a discrete graphics card** (680 MB against 874 MB): faster on the
  processor (i7-12700 11.7 s down to 7.3 s a recording; a Xeon of 2012 without AVX2 26.8 s down to 22.0 s), not on a
  graphics card (RTX 5060 Ti the same, GTX 1650 5 % slower). MER of q6_k less q8_0 over four short sets (1,200 clips) +0.01 [−0.18, +0.20], on 43 long inputs
  +0.04 [−0.31, +0.40]; with noise at 5 dB +0.29 [0.00, +0.64]. With a discrete card use q8_0.
- The ggml and CT2 files load and transcribe `samples/jfk.wav` correctly; speech accuracy was measured on the merged
  weights, non-speech with the CT2 files and a ggml q8_0 converted the same way.

**Limits.** One training run, one seed. The dictation and held-out sets are one speaker who is also in the training data.
Hotwords were not measured this round. Non-speech counts have no intervals. Common Voice 25 labels are model outputs.

**Use.** WhisperNib (the model list and the Windows full installer carry r7.1; r6, r4 and r3.2 stay in the list as older
rounds), faster-whisper or whisper.cpp, from the GitHub release `models-whisper-turbo-zhtw-r7.1` or the Hugging Face
repositories `iblislin/whisper-turbo-zhtw-ct2` and `-ggml` (tag `r7.1`); check `SHA256SUMS.txt`.

**Licence of the weights: Apache-2.0** (as r4 and r6), base model MIT notice kept; the noise recordings' attribution is
`ATTRIBUTION.txt`; data licences and open points are in `docs/train-data-licences.md`.

**Take-down requests:** open an issue at <https://github.com/iblislin/whisper-nib/issues>; rows are removed from later
training data and the attribution is corrected; the trained r7.1 weights cannot drop individual rows without retraining.
