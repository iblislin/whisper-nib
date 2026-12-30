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
- code-switching
- dictation
- ctranslate2
- whisper.cpp
metrics:
- cer
model-index:
- name: whisper-turbo-zhtw r6
  results:
  - task:
      type: automatic-speech-recognition
    dataset:
      name: Common Voice 17.0 zh-TW test (300-clip sample, hotwords on)
      type: mozilla-foundation/common_voice_17_0
      config: zh-TW
      split: test
    metrics:
    - type: cer
      value: 5.08
      name: CER %, 95% CI 3.88 to 6.33
  - task:
      type: automatic-speech-recognition
    dataset:
      name: formosaspeech, clips up to 30 s (99 clips, hotwords on)
      type: MediaTek-Research/formosaspeech
    metrics:
    - type: cer
      value: 12.28
      name: CER %, 95% CI 10.37 to 14.31
  - task:
      type: automatic-speech-recognition
    dataset:
      name: maintainer dictation set, 50 clips, private (hotwords on)
      type: private
    metrics:
    - type: cer
      value: 3.34
      name: CER %, 95% CI 2.28 to 4.74
---

# whisper-turbo-zhtw r6 的 model card

## 這個模型做什麼

r6 是 **台灣華語（zh-TW）的口述聽寫模型**，用途是 WhisperNib 這類「按快捷鍵、說一段話、文字貼進目前視窗」的工具，
句子裡可以夾英文單字與技術詞彙（code-switching）。基底是 OpenAI 的 `openai/whisper-large-v3-turbo`（4 層 decoder），
用 LoRA（rank 32、alpha 64）微調，合併回基底，再轉成 CTranslate2 float16。
它**不是** MediaTek 的 Breeze-ASR-25，也不是從它衍生的；Breeze-ASR-25 在這份文件裡只出現在比較表。

與 r4 一樣，每一輪都從基底模型重新訓練，不是接續上一輪的權重。

## 與 r4 相比改了什麼

| 項目 | r4 | r6 |
|---|---|---|
| 訓練資料 | 公開資料（含 BreezyVoice 合成語音）＋維護者錄音 312 段 | **只用真人語音**：Common Voice zh-TW、NTUML2021、維護者錄音 846 段；**沒有合成語音** |
| 資料量 | 17,179 列 | 76,065 列（不重複的音訊 69.9 小時） |
| 標籤 | 人工標註或人工看過的文字 | 同左，**另加** Common Voice 25 的 28,601 段，標籤是兩個模型輸出一致的文字（見「訓練資料」） |
| 訓練配方 | r3.2 的配方，1,793 步 | 大型 teacher 模型用的配方：CTC 輔助損失、SpecAugment、dropout 0.1、weight decay 0.05、cosine 學習率、取 dev 最佳的 checkpoint，3,566 步 |
| 評估資料與訓練資料的重疊 | 以音訊與檔名核對 | 評估集的音訊、句子都核對為 0；Common Voice test 整份（4,982 段、1,210 位說話者）的音訊、句子、說話者也都是 0 |
| 大小與速度 | 4 層 decoder | 相同（見「評估」的速度一節） |

這一輪的差異來自資料與配方。另外訓練了一個加上 logit 蒸餾（distillation）的 r6-B，它沒有比較好，不發佈（見「各輪歷史」）。

## 評估

### 怎麼量的

- 解碼：faster-whisper（CTranslate2 float16），beam 5，語言 `zh`，不開 VAD，帶時間戳記。1 張 Tesla V100，一次一件。
- CER（字元錯誤率）：兩邊都先做 OpenCC `s2twp`、去標點與空白再算；維護者的 50 段另外去掉贅詞（filler），與 app 的做法一致。
- 區間：逐段 bootstrap 的 95% 信賴區間；兩個模型的差用**同一批片段配對**的 bootstrap。區間不含 0 才寫「有差」，含 0 就寫「看不出差異」。
- 「加 hotwords」是 app 的實際用法（維護者自己的一份詞彙清單，不公開），下表主要看這一欄。「不加 hotwords」另列。
- 數字是單次訓練、單一種子的結果。種子之間的變動沒有量過。

### 加 hotwords（app 的用法）：r6 對 r4

CER %，括號內是 95% 信賴區間；差 ＝ r6 − r4（百分點，負的代表 r6 比較低），帶 `*` 表示配對區間不含 0。

| 評估集（段數） | r4 | r6 | 差（配對區間） |
|---|---|---|---|
| 維護者聽寫（50） | 4.48 [3.40, 5.83] | **3.34** [2.28, 4.74] | −1.15 [−1.98, −0.36] `*` |
| Common Voice zh-TW test（300） | 6.91 [5.42, 8.45] | **5.08** [3.88, 6.33] | −1.83 [−2.78, −0.95] `*` |
| 　其中說話者與句子都不在任何模型訓練資料的部分（183） | 6.20 [4.46, 8.20] | **5.00** [3.53, 6.72] | −1.20 [−2.22, −0.20] `*` |
| formosaspeech，30 秒以內（99） | 11.69 [9.73, 13.85] | 12.28 [10.37, 14.31] | +0.58 [−0.59, +1.86] |

> **註（2026-12-25，數字的寫法）：** 朗讀的句子裡有數字時，r6 多半寫成中文數字，r4 多半寫成阿拉伯數字，上表也計入了寫法不同的部分。把數字統一成同一種寫法之後，
> formosaspeech 30 秒以內是 r4 11.15、r6 10.11，差 **−1.04 [−1.69, −0.37]**；維護者聽寫的差是 −1.11 [−1.96, −0.33]；Common Voice 不變。同樣的統一也讓 r6 在 Common Voice 上對 Breeze-ASR-25 的優勢看不出來（見「與其他模型並排」）。
> 做法：計分前，參考答案與模型輸出裡的阿拉伯數字都讀成中文，原本就是中文的數字不動；有幾種正確讀法時，取最接近另一邊的那一種，每個模型都一樣。

### 不加 hotwords：r6 對 r4

| 評估集（段數） | r4 | r6 | 差（配對區間） |
|---|---|---|---|
| 維護者聽寫（50） | 4.26 [3.04, 5.75] | 3.82 [2.50, 5.72] | −0.45 [−1.38, +0.66] |
| Common Voice zh-TW test（300） | 6.75 [5.28, 8.25] | **5.12** [3.92, 6.31] | −1.62 [−2.61, −0.72] `*` |
| 　其中 183 段 | 6.07 [4.35, 8.06] | **5.00** [3.59, 6.64] | −1.07 [−2.11, −0.06] `*` |
| formosaspeech，30 秒以內（99） | 11.74 [9.79, 13.88] | 12.26 [10.41, 14.26] | +0.53 [−0.70, +1.90] |
| formosaspeech，全部（300） | 27.91 [24.62, 31.41] | **25.00** [21.67, 28.59] | −2.91 [−4.26, −1.67] `*` |

> **註（2026-12-25，數字的寫法）：** 統一寫法之後，formosaspeech 30 秒以內是 r4 11.23、r6 10.11，差 **−1.12 [−1.83, −0.45]**；全部 300 段是 r4 27.26、r6 23.37，差 −3.89 [−5.14, −2.78]；
> 維護者聽寫的差是 −0.44 [−1.40, +0.62]；Common Voice 不變。但 r6 在 Common Voice 上對 Breeze-ASR-25 的優勢也因此看不出來（見「與其他模型並排」）。

### 每一組的白話結論

- **維護者聽寫 50 段（加 hotwords）**：r6 比 r4 低 1.15 個百分點，配對區間 [−1.98, −0.36] 不含 0，這個差是成立的。
  在其中有中英夾雜的 35 段，差是 −1.34 [−2.32, −0.45]；沒有中英夾雜的 15 段，r6 為 6.24 [2.05, 12.34]、r4 為 6.24 [2.24, 12.22]，區間很寬，看不出差異。
- **維護者聽寫 50 段（不加 hotwords）**：r6 低 0.45 個百分點，區間 [−1.38, +0.66] 含 0，**沒有證明有進步**。
  所以這一輪在聽寫上的進步，目前只在使用 hotwords 時量到。
- **Common Voice zh-TW test 300 段**：r6 低 1.83（加 hotwords）與 1.62（不加）個百分點，兩者的區間都不含 0。
  Common Voice 是這個模型的訓練資料來源之一（其他說話者的錄音），所以這組數字是「同一類資料」上的表現；
  在 183 段說話者與句子都不在任何比較模型訓練資料的片段上，差縮小為 −1.20（加 hotwords）與 −1.07（不加），區間仍不含 0。

  > **更正（2026-12-24，CER）：** Common Voice 300 段裡有 5 段的句子包在較長的訓練句子裡。拿掉後，r6 的 CER 是 5.15（加 hotwords，原本 5.08）與 5.19（不加，原本 5.12），
  > 比 r4 低 1.69 [−2.63, −0.80] 與 1.48 [−2.43, −0.56] 個百分點，結論不變。其中 4 段在「句子不在任何模型訓練資料」的 183 段裡，所以那一組的說法不正確：
  > 拿掉後（179 段）的差是 −0.95 [−1.93, 0.00] 與 −0.81 [−1.85, +0.20]，**不能再說區間不含 0**。

- **formosaspeech 30 秒以內（99 段）**：上表的點估計比 r4 高 0.58（加 hotwords）與 0.53（不加）個百分點，區間都含 0；但那是因為 r4 寫阿拉伯數字、r6 寫中文數字。
  數字統一成同一種寫法之後，**r6 比 r4 低約 1 個百分點**：−1.04 [−1.69, −0.37]（加 hotwords）與 −1.12 [−1.83, −0.45]（不加），區間都不含 0。（2026-12-25 更正；原本寫「r6 沒有比較好」。）
  同一個更正也有對 r6 不利的一面：在 Common Voice 上，r6 和 Breeze-ASR-25 看不出差異（−1.33 [−3.04, +0.13]），對原版的優勢從 4.8 降到 3.5 個百分點。
- **formosaspeech 全部（300 段，含超過 30 秒的長篇，不加 hotwords）**：r6 比 r4 低 2.91 [−4.26, −1.67] 個百分點，統一數字寫法之後是 3.89 [−5.14, −2.78]。
- **長錄音加 hotwords**：80 段超過 30 秒的 formosaspeech，用 app 的做法（hotwords 與前一段文字合計最多 223 個 token）是 24.9，不加 hotwords 是 25.7，
  差 −0.8 [−2.3, +0.3]，看不出差異。直接用 faster-whisper 而沒有這個限制時是 39.3，80 段裡有 26 段出現亂碼（見「使用方式」）。

### 與其他模型並排（不加 hotwords，未配對）

只列有用的對照；除了標明的配對差與表下 2026-12-25 的註，沒有做其他配對檢定。

| 評估集 | r6 | 原版 large-v3-turbo | Breeze-ASR-25 |
|---|---|---|---|
| 維護者聽寫（50） | 3.82 [2.50, 5.72] | 4.90 [3.62, 6.48] | 3.82 [2.38, 5.56] |
| Common Voice zh-TW test（300） | 5.12 [3.92, 6.31] | 9.87 [7.90, 11.93] | 7.75 [5.81, 9.85] |
| formosaspeech，30 秒以內（99） | 12.26 [10.41, 14.26] | 9.47 [7.78, 11.35] | 8.73 [7.14, 10.43] |

> **註（2026-12-25，數字的寫法）：** 朗讀的句子裡有數字時，r6 多半寫成中文數字，原版 large-v3-turbo 與 Breeze-ASR-25 多半寫成阿拉伯數字，所以上表也計入了寫法不同的部分。統一成同一種寫法之後的 CER：
>
> | 評估集 | r6 | 原版 large-v3-turbo | Breeze-ASR-25 | r6 − 原版 | r6 − Breeze-ASR-25 |
> |---|---|---|---|---|---|
> | 維護者聽寫（50） | 3.30 [2.14, 4.81] | 4.38 [3.32, 5.51] | 3.36 [2.01, 4.88] | −1.08 [−2.37, +0.52] | −0.06 [−1.24, +1.05] |
> | Common Voice zh-TW test（300） | 5.12 [3.92, 6.31] | 8.66 [6.85, 10.49] | 6.46 [4.66, 8.36] | −3.54 [−5.11, −2.16] | −1.33 [−3.04, +0.13] |
> | formosaspeech，30 秒以內（99） | 10.11 [8.35, 12.03] | 9.29 [7.59, 11.15] | 8.34 [6.73, 10.02] | +0.82 [+0.15, +1.57] | +1.78 [+0.97, +2.67] |
>
> 這讓 r6 在 Common Voice 上的優勢變小：比原版低 3.5 個百分點（原本 4.8），和 Breeze-ASR-25 **看不出差異**（原本低 2.6，區間不含 0）。它也讓 r6 在 formosaspeech 上落後得比較少，但仍然比兩者差。

- 在 formosaspeech 30 秒以內這一組，**r6 比原版 large-v3-turbo 差**：數字統一寫法之後，配對差 +0.82 [+0.15, +1.57]；原本是 +2.79 [+1.61, +4.02]，其中大部分來自數字的寫法（不加 hotwords）。
  r4 在同一組也比原版差（統一寫法之後 +1.95 [+1.16, +2.78]，原本 +2.27 [+1.42, +3.14]），所以這是微調之後延續下來的退步，不是 r6 才有的；r6 比 r4 補回了一半以上。
- 與 Breeze-ASR-25 在 formosaspeech 30 秒以內的差距，數字統一寫法之後是 10.11 對 8.34，兩個區間 [8.35, 12.03] 與 [6.73, 10.02] 有重疊，但配對差 +1.78 [+0.97, +2.67] 不含 0：r6 仍然比較差（原本 12.26 對 8.73）。
- 維護者聽寫 50 段上，三個模型的區間互相重疊很多，這組資料分不出它們的高低。

### 速度與記憶體

同一張 V100、batch 1、一次一件：r6 與 r4 的即時倍率（RTF，越小越快）幾乎相同，維護者聽寫 0.0171 對 0.0171，
Common Voice 0.0417 對 0.0420，formosaspeech（不加 hotwords）0.0178 對 0.0188；GPU 記憶體尖峰都是 2,566 MiB。
同一份資料上的大型 teacher 模型（32 層 decoder）較慢，維護者聽寫 RTF 為 0.0409，記憶體尖峰 5,478 MiB。

## 使用方式

**WhisperNib**（建議）：把 CT2 檔案放在一個資料夾，在設定裡把本機模型的路徑指向它；whisper.cpp 引擎（Windows 版、AppImage）則選 ggml 檔。
app 的模型清單與 Windows 完整版安裝檔內附的是 r6（建議）；r4 與 r3.2 留在清單的「舊版」，仍可下載。hotwords 與初始提示詞的用法見 WhisperNib 的[詞庫說明](https://github.com/iblislin/whisper-nib/blob/main/docs/guide-dictionary.md)。

**faster-whisper**：先下載 `hf download iblislin/whisper-turbo-zhtw-ct2 --revision r6 --local-dir whisper-turbo-zhtw-r6`，再執行

```python
from faster_whisper import WhisperModel

model = WhisperModel("whisper-turbo-zhtw-r6", device="cuda", compute_type="float16")
segments, info = model.transcribe("audio.wav", language="zh", beam_size=5, vad_filter=False)
for segment in segments:
    print(segment.text)
```

要加 hotwords 時傳 `hotwords="詞一 詞二"`。音訊超過 30 秒又給很長的清單時，請同時傳 `condition_on_previous_text=False`：
faster-whisper 會把 hotwords 和前一段文字都放進 448 個 token 的視窗，剩下的空間不夠寫完輸出，文字會被切斷或出現亂碼。WhisperNib 已經限制兩者的總長度。

**whisper.cpp**：用 ggml 檔（f16 或 q8_0），例如 `whisper-cli -l zh -m ggml-whisper-turbo-zhtw-r6-q8_0.bin -f audio.wav`。
轉換方式與 r4 相同（`convert-h5-to-ggml.py` 加 `whisper-quantize`，whisper.cpp v1.9.6）。上面「評估」一節的準確度是用 CT2 版量的；
**ggml 版另外用 app 的做法量過**（whisper.cpp v1.9.6、app 的選項、hotwords 開，CER %）：

| 評估集 | r4 `q8_0` | r6 `q8_0` | r6 `f16` |
|---|---|---|---|
| 維護者聽寫 50 段 | 4.38 | **3.33** | 3.43 |
| Common Voice zh-TW 300 段 | 6.96 | **5.33** | 5.50 |

逐段配對，r6 `q8_0` 減 r4 `q8_0`：維護者聽寫 −1.05 [−1.95, −0.35]，Common Voice −1.62 [−2.74, −0.55]。
沒有空白輸出，也沒有壞掉的字元。較小的 `q8_0` 相對 `f16` 沒有損失，所以建議用 `q8_0`。

**建議固定版本**：下載時指定 `revision`，不要用 `main`。

## 檔案

| 檔案 | repo | 大小（位元組） | sha256 |
|---|---|---|---|
| `model.bin`（CTranslate2 float16） | `whisper-turbo-zhtw-ct2` | 1,617,884,929 | `f35c6a63c7ce31fcd111e0c32dcd7647dcfaf828425d01203630d42d11b638fd` |
| `ggml-whisper-turbo-zhtw-r6-f16.bin` | `whisper-turbo-zhtw-ggml` | 1,624,555,275 | `57860c82ac41aa2d260a30bfb309b9cb7d18f8ef08784172036177a165709445` |
| `ggml-whisper-turbo-zhtw-r6-q8_0.bin` | `whisper-turbo-zhtw-ggml` | 874,188,075 | `6594ae9ee3027fdace89d65f9f4aac3ba4072d8583c685c5f85ece59d744c368` |

CT2 版另有 `config.json`、`preprocessor_config.json`、`tokenizer.json`、`vocabulary.json`。轉換時有用 faster-whisper 載入檢查（`CT2 model loaded OK`）。

## 訓練資料

76,065 列，不重複的音訊 69.9 小時，**全部是真人語音；沒有使用任何合成語音**（沒有 BreezyVoice，也沒有其他 TTS）。
訓練前後都核對過：Common Voice test 整份、維護者 50 段、formosaspeech、300 段 dev 的音訊與句子都不在訓練資料裡。

| 來源 | 授權（細節見 `train-data-licences.md`） | 列數 | 不重複音訊（小時） | 佔訓練步數 |
|---|---|---|---|---|
| Common Voice 17.0 zh-TW：train 7,113＋dev 多出來的 4,682＋未驗證 `other` 通過回讀檢查的 29,302，扣掉 17 段句子與評估集相同的 | CC0 1.0 | 41,080 | 41.12 | 54.0 % |
| Common Voice 25.0 zh-TW（`validated` 與 `other`），**標籤由模型產生** | 卡片寫 CC0 1.0；來源頁的條款沒有讀到，見下方說明 | 28,601 | 25.16 | 37.6 % |
| NTUML2021（`ky552/ML2021_ASR_ST`，2021 年臺大機器學習課程錄音）抽 3,000 段 | 上傳者寫 MIT，未向權利人確認 | 3,000 | 1.82 | 3.9 % |
| 維護者自己的標註錄音 846 段，每段重複 4 份 | 維護者本人的聲音與文字 | 3,384 | 1.77 | 4.5 % |
| **合計** | | **76,065** | **69.87** | |

幾點說明：

- **Common Voice 25 的標籤不是人工的。** 這 28,601 段是 Common Voice 25 zh-TW 裡，兩個模型（我們自己訓練的 large-v3 模型 v3t2b，與
  `CohereLabs/cohere-transcribe-2.0`）輸出經過同樣的正規化後完全一致的片段；兩個模型在 73,764 段上一致的比例是 68.77 %。
  訓練用的標籤是 v3t2b 的輸出（經 OpenCC `s2tw`），**不是** Common Voice 自己附的句子；在整批一致的片段（50,727 段）裡，兩者不同的有 7.38 %，
  標籤（取樣後的 50,263 段）對 Common Voice 句子的 CER 是 1.28 %。取樣時每位說話者上限 2 %，最後留下的 28,601 段裡單一說話者最多佔 3.55 %；
  Common Voice 25 自己的 dev、test，與 Common Voice 17 已經有的片段都先扣掉，
  再扣掉說話者出現在 Common Voice 17 test 的 3,488 段與句子與評估集相同的 14 段。**授權狀況**：我們從第三方鏡像取得，
  鏡像標示 CC0 1.0；Mozilla 的來源頁現在顯示「Dataset removed」，原因不明，所以那一頁的條款沒有讀到。這個模型不散布任何訓練資料。細節見 `train-data-licences.md`。
- **Common Voice 17 的 `other`** 是沒有被驗證的錄音：用原版 `large-v3-turbo` 轉寫後與標註比對，差太多的丟掉（29,302 段留下，另有 1,899 段丟掉），
  門檻取已驗證錄音 CER 的第 95 百分位數。方法與局限見 `train-data-licences.md`。
- **維護者的錄音**：口述後由維護者接受或修正過的文字；846 段是 849 段扣掉 3 段句子與評估集相同的。
  其中約六成（849 段裡的 508 段）是麥克風有規律爆音（每秒約 10.7 次）的期間錄的；評估用的 50 段沒有這個雜音。
  錄音與逐字稿**不**散布。
- 訓練列裡約一半（49.7 %）帶提示詞：一種是 hotwords／術語清單（維護者自己的清單，不公開，共 371 個詞），一種是前一段文字；
  約一半（50.6 %）的列帶時間戳記。

### 維護者自己的聲音在訓練資料裡

和 r4 一樣，r6 的訓練資料裡有維護者本人的錄音（846 段，r4 是 312 段），所以權重可能反映維護者本人的聲音、用字與說話習慣。
**維護者的 50 段評估集是另外錄的，音訊與句子都不在訓練資料裡；但說話者是同一個人**，所以這組數字量的是
「在訓練時聽過這位說話者其他錄音之後，對同一位說話者的新錄音」，不能直接當成對其他說話者的預期。

### 沒有合成語音

這一輪沒有使用任何合成語音。r3.2 與 r4 的訓練資料含有 BreezyVoice 合成的語音，而 BreezyVoice 的產生器包含 CosyVoice（阿里巴巴，PRC）釋出的權重；
2026-12-12 起訓練的模型不再使用，r6 照此執行。細節見 `train-data-licences.md`。

### 下架與聯絡

如果 Common Voice 或 NTUML2021 裡有你的句子、你認得自己的聲音或個人資料，請到
<https://github.com/iblislin/whisper-nib/issues> 開一個 issue，我們會把那幾列從之後的訓練資料移除。
**已經訓練好的 r6 權重無法只拿掉某幾列**；要讓權重不再包含它們，只能重新訓練，這一點先說清楚。
Common Voice 的錄音者也可以向 Mozilla 撤回同意；我們用的是第三方鏡像，不會自動得知 Mozilla 那邊的移除名單。

## 訓練設定

| 項目 | 值 |
|---|---|
| 基底 | `openai/whisper-large-v3-turbo`（fp16 載入） |
| 方法 | LoRA，rank 32、alpha 64、dropout 0.1，之後合併回基底 |
| 步數與批次 | 3,566 步；每步 16 筆 × 梯度累積 2 ＝ 有效批次 32；約 1.5 輪 |
| 優化 | AdamW，學習率 1e-4，暖身 200 步後 cosine 降到接近 0，weight decay 0.05，梯度裁剪 1.0 |
| 輔助損失 | 字元 CTC，權重 0.1，300 步內漸進加入 |
| 資料擴增 | SpecAugment（頻率遮罩 15×2、時間遮罩 50×2） |
| 其他 | 種子 0；gradient checkpointing；50 % 的列帶時間戳記、約 50 % 帶提示詞 |
| 選模型 | 每 250 步算一次 dev loss，取最佳的 checkpoint；最佳的就是最後一步（dev CE 0.2045，300 段 Common Voice 17 dev） |
| 硬體與時間 | 1 張 Tesla V100 16 GB，約 9.05 小時，記憶體尖峰 6.64 GB |

dev 集只用來記錄與選 checkpoint；它裡面的說話者與訓練資料有重疊，所以 dev loss 會比對新說話者樂觀。
訓練腳本在 GitHub repo `iblislin/whisper-nib` 的 `tools/gpu-train/`（`pipeline_r6.sh`、`build_train_mix_r6.py`）；
維護者的詞彙清單與錄音不在 repo 裡。

## 限制

- **評估資料少、說話者單一。** 聽寫的 50 段（共 13.7 分鐘）只有維護者一個人，而他也在訓練資料裡（其他錄音）。
  95 % 區間都在 ±1.5 個百分點以上，所以只有配對區間不含 0 的差才可以當作成立。沒有量過其他說話者、口音與環境。
- **不加 hotwords 時，聽寫上的進步沒有證明**（−0.45 [−1.38, +0.66]）。
- **formosaspeech 30 秒以內比原版 `large-v3-turbo` 差**：數字統一寫法之後 +0.82 [+0.15, +1.57] 個百分點（原本 +2.79）；比 r4 好約 1 個百分點。同樣統一寫法之後，在 Common Voice 上看不出比 Breeze-ASR-25 好（見「評估」）。
- **長篇與古典文字。** formosaspeech 是約 50 秒的長篇朗讀，內容偏古典小說，參考答案漏字約三成（#87 先前的分析，這次沒有重量）；
  那一組的 CER 同時反映模型與參考答案的品質，不要把它當成日常口述的代表。
- **hotwords 搭配長音訊**：直接用 faster-whisper 時要關掉前文（見「使用方式」），否則輸出會被切斷。
- **加提示詞的聽寫退步。** 在 hotwords 之外再加一段初始提示詞，維護者聽寫的 CER 為 5.25 [3.78, 6.79]（r4 為 8.49 [6.12, 10.62]；沒有算配對差），
  比只加 hotwords 的 3.34 高。
  **補充說明（2026-12-24）**：這個退步幾乎都來自 50 段裡超過 30 秒的 8 段（錯字 33 → 88），原因是評估腳本沒有限制提示的總長度，不是模型；
  原版 `large-v3-turbo` 在這 8 段也一樣（69 → 204）。其餘 42 段的配對差是 +0.27 [+0.00, +0.69] 個百分點（錯字 72 → 77）。
  WhisperNib 會限制 hotwords 與前文的總長度。
- **靜音與雜音的幻覺（hallucination）：這一輪沒有量。** 沒有用純靜音或只有雜音的音訊測過；
  任何 Whisper 系列模型在這種輸入上都可能輸出不存在的文字，使用時請維持 VAD 或 app 的分段。
- 訓練資料是朗讀句子（Common Voice）、課堂錄音（NTUML2021）與一位說話者的口述，真實的多人口語、口音與嘈雜環境的代表性有限。
- 會加標點；標點風格來自維護者的標註與模型自己的輸出，未必符合每個人的習慣。
- 只針對繁體中文（台灣華語）與中英夾雜；其他語言沒有評估。
- Common Voice 25 的標籤是模型輸出：這部分資料裡若有兩個模型都聽錯的地方，錯誤會被當成正確答案學進去。

## 授權

權重以 **Apache-2.0** 發佈（與 r4 相同），基底模型 `openai/whisper-large-v3-turbo` 的 MIT 著作權聲明
（Copyright (c) 2022 OpenAI）一併保留。每一份訓練資料的授權、取得方式與待決事項見
[`train-data-licences.md`](../train-data-licences.md)；其中 Common Voice 25 與 NTUML2021 兩項有沒能確認的地方，維護者知道這些狀況後決定發佈。
這份文件不是法律意見。

## 各輪歷史

| 輪次 | 基底與資料 | 狀態 |
|---|---|---|
| r3.2 | large-v3-turbo；公開資料含 BreezyVoice 合成語音；1,793 步 | 已發佈（tag `r3.2`） |
| r4 | r3.2 的配方＋維護者錄音 312 段 ×4 | 已發佈（tag `r4`） |
| r5t | Breeze-ASR-25 的微調（32 層 decoder，教師模型用），資料同 r4 | 未發佈 |
| v3t、v3t2b | `openai/whisper-large-v3` 的微調（32 層 decoder），只用真人語音加維護者錄音 | 未發佈；v3t2b 產生了 r6 的 Common Voice 25 標籤 |
| **r6-A**（本文件） | large-v3-turbo；真人語音 69.9 小時；v3t2b 的配方 | 已發佈（tag `r6`） |
| r6-B | r6-A 加上 v3t2b 的線上 logit 蒸餾（溫度 2、權重 1.0） | 已評估，不發佈 |

r6-B 在每一組評估集都沒有比 r6-A 好：加 hotwords 的維護者聽寫 4.13 [3.02, 5.53]，比 r6-A 高 +0.80 [+0.00, +1.63]。
所以 r6 指的是 r6-A；這一輪的進步來自資料與配方，不是蒸餾。

---

# English summary

**whisper-turbo-zhtw r6** is a Taiwan-Mandarin (zh-TW) dictation model with English words mixed in:
`openai/whisper-large-v3-turbo` fine-tuned with LoRA (rank 32, alpha 64), merged back, converted to CTranslate2 float16.
It is not MediaTek's Breeze-ASR-25 and not derived from it. The ggml files (f16, q8_0) are converted from the same weights.

**What changed against r4.** Real speech only (no synthetic speech), 76,065 rows (69.9 h of distinct audio), 3,566 steps
with the recipe of a large-v3 teacher (CTC auxiliary loss, SpecAugment, cosine schedule, best-dev checkpoint).
Training data: Common Voice 17.0 zh-TW (41,080 rows, 41.12 h, CC0), Common Voice 25.0 zh-TW (28,601 rows, 25.16 h,
**labelled by two models that agree**; taken from a third-party mirror marked CC0, the source page now says "Dataset removed"), NTUML2021 (3,000 rows, 1.82 h, MIT claimed by the uploader,
not confirmed), and 846 clips by the maintainer (x4, 1.77 h). The maintainer's own labelled voice is in the training data,
so the weights may reflect it; recordings and transcripts are not distributed.

**Results** (CER %, 95% CI, faster-whisper, beam 5, hotwords on as the app uses it; difference paired by clip):

Both sides are converted with OpenCC s2twp before they are compared; punctuation does not count.

| Set | r4 | r6 | r6 minus r4 |
|---|---|---|---|
| Maintainer dictation, 50 clips | 4.48 [3.40, 5.83] | 3.34 [2.28, 4.74] | −1.15 [−1.98, −0.36] |
| Common Voice zh-TW test, 300 | 6.91 [5.42, 8.45] | 5.08 [3.88, 6.33] | −1.83 [−2.78, −0.95] |
| formosaspeech up to 30 s, 99 | 11.69 [9.73, 13.85] | 12.28 [10.37, 14.31] | +0.58 [−0.59, +1.86] |

> **Note (2026-12-25, how numbers are written):** in read sentences r6 mostly writes numbers in Chinese numerals and r4 mostly in digits, so the table also counts a difference in writing. With numbers in one form (digits read out in Chinese in the references and in every output, Chinese numerals left alone),
> formosaspeech up to 30 s is 11.15 for r4 and 10.11 for r6, difference **−1.04 [−1.69, −0.37]**; dictation −1.11 [−1.96, −0.33]; Common Voice does not change. The same step also takes away r6's lead over Breeze-ASR-25 on Common Voice (−1.33 [−3.04, +0.13], without hotwords).

- **formosaspeech up to 30 s:** with numbers in one form r6 is about 1 point better than r4 (−1.04 [−1.69, −0.37] with hotwords, −1.12 [−1.83, −0.45] without; corrected 2026-12-25, this page said "not better" before),
  but still worse than the stock large-v3-turbo there: +0.82 [+0.15, +1.57] without hotwords (before: +2.79 [+1.61, +4.02]) and worse than Breeze-ASR-25: +1.78 [+0.97, +2.67].
- **Common Voice, without hotwords, numbers in one form:** 3.5 points better than stock (−3.54 [−5.11, −2.16]; before −4.75); no difference shown against Breeze-ASR-25 (−1.33 [−3.04, +0.13]).
- **Without hotwords the dictation gain over r4 is not proven** (−0.45 [−1.38, +0.66]).
- Speed and memory equal r4 (RTF 0.0171 on the dictation set, peak GPU memory 2,566 MiB, V100, batch 1).
- Long clips with hotwords: in plain faster-whisper pass `condition_on_previous_text=False`, otherwise the prompt fills the 448-token window and the output is cut off. WhisperNib limits it itself (80 clips over 30 s: 24.9 with hotwords, 25.7 without).
- The ggml files were measured too (whisper.cpp v1.9.6, the app's options, hotwords on, CER %): dictation, 50 clips: r4 `q8_0` 4.38,
  r6 `q8_0` 3.33, r6 `f16` 3.43; Common Voice zh-TW, 300 clips: 6.96, 5.33, 5.50. Paired by clip, r6 `q8_0` minus r4 `q8_0`:
  −1.05 [−1.95, −0.35] and −1.62 [−2.74, −0.55]. No empty output, no broken characters; `q8_0` loses nothing against `f16`.
  The table above was measured with the CTranslate2 files.

**Limits.** The dictation set is 50 clips (13.7 min) of one speaker who is also in the training data (other clips).
Behaviour on silence or noise was not measured. formosaspeech is long, classical-leaning text with incomplete references.
Common Voice 25 labels are model outputs, not human transcripts.

**Use.** WhisperNib (the model list and the Windows full installer carry r6; r4 and r3.2 stay in the list as older rounds), faster-whisper or whisper.cpp.
Pin the revision. Licence of the weights: Apache-2.0 (as r4), base model MIT notice kept; data licences and open points
are in `docs/train-data-licences.md`.

**Take-down requests:** open an issue at <https://github.com/iblislin/whisper-nib/issues>; rows are removed from later
training data; the trained r6 weights cannot drop individual rows without retraining.

**History.** r3.2, r4 and r6 (r6-A) are published; r6-B (A plus logit distillation) was not better
(4.13 [3.02, 5.53] on dictation with hotwords) and is not published.
