---
license: apache-2.0
language:
- zh
- en
base_model: openai/whisper-large-v3-turbo
pipeline_tag: automatic-speech-recognition
library_name: whisper.cpp
tags:
- automatic-speech-recognition
- whisper
- lora
- zh-TW
- taiwan-mandarin
- traditional-chinese
- code-switching
- dictation
- contextual-biasing
- ctranslate2
- whisper.cpp
metrics:
- mer
model-index:
- name: whisper-turbo-zhtw r8.1
  results:
  - task:
      type: automatic-speech-recognition
    dataset:
      name: Common Voice 17.0 zh-TW test (300-clip sample, no word list)
      type: mozilla-foundation/common_voice_17_0
      config: zh-TW
      split: test
    metrics:
    - type: mer
      value: 5.66
      name: MER %, 95% CI 4.42 to 7.08
---

# whisper-turbo-zhtw r8.1 的 model card

## 先看這裡：誰適合用

r8.1 是**另一種選擇，不是預設**。WhisperNib 建議的模型仍然是 [r7.1](whisper-turbo-zhtw-r7.1.md)。

| 你的情況 | 建議 |
|---|---|
| 你有自己的詞表：人名、地名、產品名、術語 | 可以試 r8.1 |
| 你沒有詞表 | 用 r7.1 |
| 你需要錄音中的即時預覽 | 用 r7.1。r8.1 還沒有預覽檔 |

**它的弱點：會太相信詞表。** 詞表裡的詞和你說的詞同音時，它可能寫成詞表裡的那個。

我們為此做了 600 段測試，它錯了 22 段。r7.1 一段都沒有錯。

訓練之前，我們先寫好了發佈的條件。r8.1 有兩項沒有達到，都和這個弱點有關：

| 條件 | 上限 | r8.1 |
|---|---|---|
| 詞表裡有音近的詞時，寫出沒有人說的詞 | 2.0 % | **3.67 %**（600 段裡 22 段） |
| 詞表裡都是名字時，寫出沒有人說的名字 | 2 段 | **4 段**（1,110 段，詞表 200 個 token） |

照那份條件，它不該發佈。

維護者看過結果後，決定把它當成多一種選擇放出來，因為它重新學會了使用詞表和前文。

## 訓練資料裡，你該先知道的三件事

1. **挑詞時用了 CC BY-SA 4.0 的資料。** 我們用 CC-CEDICT 和中文維基百科的詞頻，決定哪些詞放進訓練用的詞表。
   詞本身都來自我們自己的資料。這樣算不算衍生作品，我們不能保證。
2. **NTUML2021 用得比 r7.1 多，授權沒有得到講課人確認。** 它從 2,982 列增加到 4,366 列。
   上傳者寫的授權是 MIT。
3. **有一小部分訓練文字是 AI 模型 Claude 寫的。** 那是 322 個術語，和兩張修正標籤的表。
   表改了 1,742 筆用字和 156 筆大小寫。

如果這三件事對你的用途有影響，請先看[訓練資料](#訓練資料)，再決定要不要用。

## 弱點：把詞表裡的詞寫進去，但沒有人說

**同音或近音的詞。** 每一段的詞表都放進一個容易混淆的詞。下表是寫出「詞表裡有、但沒有人說」的詞的段數。

| 詞表裡放了什麼 | 段數 | r8.1 | r7.1 |
|---|---|---|---|
| 和說出的詞完全同音 | 150 | **16（10.7 %）** | 0 |
| 和說出的詞音近 | 300 | **5（1.7 %）** | 0 |
| 說出的詞本身也在詞表裡 | 150 | 1（0.7 %） | 0 |
| **合計** | **600** | **22（3.7 % [2.2, 5.3]）** | **0** |

例子：有人說「會議」，詞表裡有「會意」，它寫成「會意」。

22 段裡，有 19 段寫成我們刻意放的那個詞。
我們請一個只看文字的語言模型（字元 5-gram）判斷這 19 段。

有 15 段，光看句子就明顯該選說出來的詞。所以多數的錯不是因為句子本身模稜兩可。

**很長的詞表。** 詞表有 200 個 token 時，1,110 段裡 r8.1 有 4 段寫出沒有人說的名字。
r7.1 沒有。詞表是 45 或 130 個 token 時，兩個模型都沒有。

**寫錯的前文。** 模型自己先前寫錯的詞，也會影響後面。下表是比沒有前文時少寫對多少。

| 前文裡那個詞是錯的 | r7.1 | r8.1 |
|---|---|---|
| 少寫對的百分點 | 3.3 [0.9, 5.8] | 4.7 [1.9, 7.5] |

**怎麼減少這種錯**：詞表只放你真的會說的詞。和常用詞同音的，先不要放。

## 比 r7.1 好的地方

| 量了什麼 | r7.1 | r8.1 | 差（百分點） |
|---|---|---|---|
| 少見的名字，詞表裡有（45 個 token），寫對的比例 | 72.3 % | **94.9 %** | +22.5 [+18.8, +26.6] |
| 同上，詞表 200 個 token | 71.4 % | **90.9 %** | +19.6 [+15.8, +23.5] |
| 同樣的錄音，沒有詞表 | 65.1 % | 64.9 % | −0.3 [−2.1, +1.6] |
| 難聽清楚的詞，放進詞表後多寫對多少 | +2.0 | **+25.4** | +23.4 [+19.1, +27.7] |
| 難聽清楚的詞，相關的前文比無關的前文多幫多少 | +17.0 | **+37.4** | +20.4 [+16.1, +24.8] |
| 講課裡的英文名稱，大小寫正確 | 13.2 % | **92.2 %** | +79.1 [+58.1, +94.5] |

- 名字：1,110 段 Common Voice，每段有一個少見的名字。
- 其中 678 段的說話者，也有別的錄音在訓練資料裡。只看其他 432 段，結果相同：45 個 token 的詞表，r8.1 寫對 93.8 %，r7.1 是 70.6 %（+23.1 [+18.8, +27.6]）。
- 難聽清楚的詞：548 段 FormosaSpeech 朗讀。這些地方是特別挑出來的難題，不代表平常的錯誤率。
- 基底模型 large-v3-turbo 在同一組難題上，詞表幫 +26.8，前文幫 +30.3。r7.1 失去了大部分，r8.1 找回了大部分。
- 不要用這兩個數字比較 r8.1 和基底模型。難題有一部分是用我們自己的模型 r6 挑的，對我們的模型有利。只看 large-v3 挑的難題：前文看不出差別（+0.8 [−3.7, +5.2]），詞表則是 r8.1 幫得比較少（−5.6 [−10.2, −1.0]）。和 r7.1 的比較不受影響。
- 大小寫的代價：一般的英文單字，r8.1 有 0.8 % 寫成大寫。r7.1 沒有這種情形。
- 無關的前文有沒有比較不干擾，看不出差異（+1.0 [−1.1, +3.0]）。

## 沒有詞表時：和 r7.1 差不多

混合錯誤率（MER，%），越低越好。差是 r8.1 − r7.1，正的代表 r8.1 比較差。

| 評估集（段數） | r7.1 | r8.1 | 差 |
|---|---|---|---|
| Common Voice zh-TW test（300） | 5.15 | 5.66 [4.38, 7.08] | +0.51 [−0.21, +1.25] |
| NTUML2021 講課短句（300） | 7.34 | 6.98 [5.63, 8.47] | −0.37 [−1.05, +0.29] |
| NTUML2021 14 堂講課（759）† | 5.73 | 5.63 [5.03, 6.27] | −0.10 [−0.35, +0.16] |
| FormosaSpeech 長段朗讀（80）† | 16.29 | 16.98 [13.87, 20.43] | +0.68 [−0.59, +2.63] |
| Common Voice 接成的長輸入（43） | 6.95 | 7.52 [5.91, 9.20] | +0.58 [−0.09, +1.23] |
| Common Voice 加真實雜訊，0 dB（300）† | 11.86 | 13.00 [10.67, 15.49] | **+1.14 [+0.04, +2.26]** |
| 同上，5 dB（300）† | 9.16 | 9.50 [7.66, 11.55] | +0.34 [−0.51, +1.18] |

- **乾淨的語音**：五個區間都含 0，看不出差異。
- **雜訊和人聲一樣大時（0 dB），r8.1 比較差**。兩種雜訊平均差 0.74 [−0.02, +1.53]，在我們事先訂的上限 1.8 之內。
- **沒有人說話**：102 段非語音，寫出字的有 7 段，r7.1 是 10 段。這是開著語音偵測時的數字。
- **時間標記**：r8.1 較少在停頓處切段。0.3 秒以上的停頓，它標出 61 %，r7.1 是 71 %。做字幕時會有影響。

### 和基底模型 large-v3-turbo 比

基底多半把數字寫成阿拉伯數字，我們的模型多半寫成中文數字。這裡兩邊先統一成同一種寫法。

| 評估集 | 基底 | r8.1 | 差（r8.1 − 基底） |
|---|---|---|---|
| Common Voice zh-TW test | 8.23 | 5.66 | −2.57 [−3.79, −1.40] |
| NTUML2021 講課短句 | 10.81 | 6.79 | −4.03 [−5.43, −2.71] |
| NTUML2021 14 堂講課 † | 7.40 | 5.43 | −1.97 [−2.20, −1.76] |
| FormosaSpeech 長段朗讀 † | **14.69** | 15.78 | **+1.10 [+0.41, +1.75]** |

- FormosaSpeech 上，基底比較好。這是唯一一組沒有拿來訓練的來源。
- 另外兩個來源也是 r8.1 的訓練來源（用的是別的錄音），所以對 r8.1 有利。

### 怎麼量的

- 沒有 † 的：合併後的權重，greedy 解碼，1 張 Tesla V100。
- 有 † 的，以及上面詞表、前文、非語音的數字：WhisperNib 的預設設定，whisper.cpp，q8_0 檔。就是這裡提供的檔案。
- MER：一個中文字算一個單位，一個英文單字也算一個單位。先做 OpenCC `s2twp`，標點不計。
- 括號是 95 % 信賴區間，逐段配對的 bootstrap，10,000 次。
- Common Voice 與 NTUML2021 裡，句子曾出現在訓練文字的片段已經拿掉。所以 r7.1 的數字和它自己的說明頁略有不同。
- 語音評估集的錄音，沒有一段在 r7.1 或 r8.1 的訓練資料裡。有些說話者在：名字那一組 430 人裡有 199 人，同音詞那一組 455 人裡有 33 人。
- 同音詞那一組，只看訓練資料裡沒有的說話者，r8.1 在 558 段裡錯 21 段（3.8 % [2.2, 5.5]），r7.1 是 0。
- NTUML2021 的評估和訓練，用的是不同堂的課，但主要是同一位講課人。
- 只訓練一次，只用一個種子。不同種子會差多少，沒有量過。

## 直接輸出繁體中文

不用轉換，模型自己寫的就是繁體字，幾乎沒有簡體。

| | 每 1 萬個漢字裡的簡體字 | 出現過簡體字的輸出 |
|---|---|---|
| OpenAI large-v3-turbo | 2,242 | 71.9 % |
| whisper-turbo-zhtw r7.1 | 3.2 | 1.6 % |
| **whisper-turbo-zhtw r8.1** | **1.3** | **0.7 %** |

FormosaSpeech 朗讀錄音 748 段，約 3.7 萬個漢字。沒有給提示，沒有用 OpenCC 轉換。

不是完全沒有。要保證一個簡體字都沒有，請再接 OpenCC。
r7.1 說明頁的數字來自更多的段落，所以不同。

## 這個模型是什麼

- 用途：台灣華語的口述聽寫，句子裡可以夾英文。
- 基底：OpenAI 的 `openai/whisper-large-v3-turbo`（4 層 decoder）。
- 做法：用 LoRA 微調，合併回基底，再轉成 whisper.cpp 與 CTranslate2 的格式。
- 它從基底重新訓練，不是接著 r7.1 練。
- 它不是 MediaTek 的 Breeze-ASR-25，也不是從它衍生的。

### 和 r7.1 的訓練差在哪裡

r7.1 訓練時附的詞表和前文，幾乎都和錄音無關。模型因此學會不看它們。r8.1 改了教法：

1. **詞表**：每一份詞表都至少有一個真的說到的詞。
2. **前文**：95 % 是真的上一句。
3. **大部分沒有提示**：約 94 % 的練習沒有詞表，也沒有前文。
4. **標籤**：修正英文名稱的大小寫、「臺」和「台」等用字，以及錯字。
5. **講課和維護者的錄音**：說到英文術語的片段多練幾次。

第 1 點很可能也是弱點的來源。模型從來沒看過「詞表裡的詞都沒有人說」的例子。

## 使用方式

**WhisperNib 0.5.0 起**：r8.1 在「設定 › 模型」的清單裡，標題是「另一種選擇」。按「下載」，再按「使用」。
**更早的版本**：清單裡沒有 r8.1。請自己下載 q8_0 檔，再到「設定 › 模型」，在「模型路徑」選它。
詞表在「詞庫」頁。安裝檔內附的仍是 r7.1。

**whisper.cpp**：

```
whisper-cli -l zh -m ggml-whisper-turbo-zhtw-r8.1-q8_0.bin --prompt "詞一, 詞二" -f audio.wav
```

**faster-whisper**：

```python
from faster_whisper import WhisperModel

model = WhisperModel("whisper-turbo-zhtw-r8.1", device="cuda", compute_type="float16")
segments, info = model.transcribe("audio.wav", language="zh", beam_size=5, vad_filter=True, hotwords="詞一, 詞二")
text = "".join(segment.text for segment in segments)
```

把 CT2 的五個檔案放進同一個資料夾，去掉 `ct2-whisper-turbo-zhtw-r8.1-` 前綴。

**沒有人說話時**，模型可能只寫一個「。」。WhisperNib 不會貼上它。直接用檔案的人，請把只有標點的結果當成空白。

## 檔案

GitHub release [`models-whisper-turbo-zhtw-r8.1`](https://github.com/iblislin/whisper-nib/releases/tag/models-whisper-turbo-zhtw-r8.1)：

| 檔案 | 大小（位元組） | sha256 |
|---|---|---|
| `ggml-whisper-turbo-zhtw-r8.1-q8_0.bin` | 874,188,075 | `cf1f8340a82cfce6a8c6fa5476ea89f7dc32cadde6e2c52ce22bd1aea2ac4049` |
| `ggml-whisper-turbo-zhtw-r8.1-q6_k.bin` | 680,343,215 | `9fc0b1899ef3493bc013baa1d8875cf27cca3dfc884ed50711e7ab9b98baf591` |
| `ggml-whisper-turbo-zhtw-r8.1-f16.bin` | 1,624,555,275 | `ccf69e2992db28869ab64796bcd98c02413e710c9afc38cdf7c6fe04a707ebf1` |
| `ct2-whisper-turbo-zhtw-r8.1-model.bin`（CTranslate2 float16） | 1,617,884,929 | `885c988e1cef1d113ab8689aeaa3d53783156bf0d7a8a830536e22c2a395952c` |
| `hf-whisper-turbo-zhtw-r8.1-model.safetensors`（可再微調） | 1,617,824,864 | `6461f4ef266f876bbdc1604df84fa21a7dec1b8db5b34c945538f7bc9ea91e53` |
| `ATTRIBUTION.txt`（噪音錄音的作者與授權） | 606,846 | `d1540e7d84b2078464d43ad8d98c01ef318203376ad34eb1b1ae7a54c1f987bd` |

不確定選哪個時，選 q8_0。上面的測試用的就是它。
設定檔、tokenizer 和語音偵測模型，與 r7.1 的 release 逐位元相同。完整的清單在 `SHA256SUMS.txt`。

### q6_k

q6_k 比較小，用處理器時比較快。適合沒有獨立顯示卡的電腦。
速度見 [r7.1 的說明](whisper-turbo-zhtw-r7.1.md)。兩輪的檔案大小和結構相同。

量之前先寫好八個條件，q6_k 全部通過。
**在量過的範圍裡，它和 q8_0 差不多，但不是完全相同。**

| 量了什麼（q6_k 減 q8_0，百分點） | 差 |
|---|---|
| 四組清楚語音的平均錯誤率（2,249 段） | +0.07 [−0.07, +0.22] |
| 只看 Common Voice 的錯誤率（300 段） | **+0.29 [+0.08, +0.57]** |
| 加雜訊的錯誤率，0 dB 和 5 dB 平均（300 段） | +0.21 [−0.17, +0.61] |
| 45 個 token 的詞表帶來的進步（越高越好） | +0.36 [−0.55, +1.34] |

**只看 Common Voice，q6_k 稍差。** 它的區間在 0 以上。

| 有幾段寫出沒人說的內容 | q8_0 | q6_k |
|---|---|---|
| 詞表裡有發音相近的詞（600 段） | 22 | 21 |
| 200 個 token 的名稱詞表（1,110 段） | 4 | 4 |
| 沒有人說話（102 段） | 7 | 9 |

這些數字是在一張伺服器顯示卡上量的。下面幾項沒有量過：

- 處理器和其他顯示卡上的準確度
- 只有英文的語音
- 實際的聽寫

## 訓練資料

80,236 列，約 81 小時。**全部的語音都是真人說的，沒有合成語音。**

| 來源 | 授權 | 列數 |
|---|---|---|
| Common Voice 17.0 zh-TW | CC0 1.0 | 41,070 |
| Common Voice 25.0 zh-TW，標籤由兩個模型產生 | 鏡像標示 CC0 1.0；來源頁的條款沒有讀到 | 28,575 |
| NTUML2021（`ky552/ML2021_ASR_ST`） | 上傳者寫 MIT，講課人沒有確認 | 4,366（2,968 段） |
| 維護者自己的標註錄音 | 維護者本人的聲音與文字 | 3,925（844 段） |
| 非語音，標籤是空白 | 459 列合成的訊號；1,841 列取自下面的噪音錄音 | 2,300 |

- 每一列有一半的機率混進背景雜訊，和 r7.1 相同。
- 維護者的錄音與逐字稿不散布。權重可能反映維護者的聲音與用字。
- 已知和評估句子重複的 58 列，已經拿掉。

### 噪音錄音：和 r7.1 同一批

3,719 段，12.34 小時。授權全部是公眾領域、CC0 或 CC BY。

| 來源 | 授權 | 段數 |
|---|---|---|
| FSD50K（Fonseca 等人） | 逐段 CC0-1.0 或 CC-BY-3.0 | 1,830 |
| MUSAN 的 noise 部分 | 逐檔公眾領域或 CC BY | 1,210 |
| MUSAN 的 music 部分 | 逐專輯公眾領域或 CC BY | 112 |
| SONYC-Backgrounds（Cramer 等人） | CC BY 4.0 | 550 |
| Google Speech Commands v0.02 的 `_background_noise_` | CC BY 4.0 | 17 |

**CC BY 要求標示作者。** 每一段的來源、標題、作者、網址與授權，都在 release 的 `ATTRIBUTION.txt`。

### NTUML2021：比 r7.1 多用了什麼

- 說到英文術語的片段重複使用，所以列數從 2,982 增加到 4,366。
- 訓練用的詞表和前文，也取自它全部 17,779 段的逐字稿。r7.1 沒有這樣用。
- 資料頁上的授權是 MIT，由上傳者填寫。我們沒有得到講課人的確認。

### 挑詞用的資料：CC BY-SA 4.0

下面兩份資料只用來挑選：哪些詞是名稱或術語，哪些詞少見。

- **CC-CEDICT**，MDBG 與志工編輯，2026-12-21 的檔案，[CC BY-SA 4.0](https://creativecommons.org/licenses/by-sa/4.0/)，<https://www.mdbg.net/chinese/dictionary?page=cc-cedict>
- **中文維基百科**的詞頻，2026-12-01 的 dump，維基百科的貢獻者，[CC BY-SA 4.0](https://creativecommons.org/licenses/by-sa/4.0/)，<https://dumps.wikimedia.org/zhwiki/>
- 我們改了什麼：維基百科的文字先轉成台灣的用字用詞，再計算每個詞出現幾次。

詞表裡一共有 3,211 個不同的詞。每一個都在上面的逐字稿或我們自己的詞彙檔裡找得到。
詞彙檔包含下一節的 322 個術語。

即使如此，用這兩份資料挑選，算不算做出衍生作品，我們不能保證。這兩份資料本身不隨模型散布。

### AI 寫的部分：Claude

- **322 個常見的軟體術語。** 4,776 份訓練用的詞表裡，有 2,243 份含有其中的詞。
- **兩張修正標籤的表**，由程式套用。一張統一用字，改了 1,742 筆標籤，大多是「台」改成「臺」。
  另一張修正名稱的大小寫，改了 156 筆標籤。

我們沒有找到整篇由 Claude 寫的逐字稿。

### 下架與聯絡

如果訓練資料裡有你的句子、聲音或作品，或者作者標示有誤，請到
<https://github.com/iblislin/whisper-nib/issues> 開一個 issue。
我們會修正標示，並把那幾列從之後的訓練資料移除。已經訓練好的權重無法只拿掉某幾列。

## 訓練設定

| 項目 | 值 |
|---|---|
| 方法 | LoRA，rank 32、alpha 64、dropout 0.1，encoder 與 decoder 都有，之後合併回基底 |
| 步數與批次 | 3,761 步；每步 16 筆 × 梯度累積 2 |
| 優化 | AdamW，學習率 1e-4，暖身 200 步後 cosine 下降，weight decay 0.05，梯度裁剪 1.0 |
| 輔助損失 | 字元 CTC，權重 0.1 |
| 資料擴增 | SpecAugment；50 % 機率混一段噪音，SNR 0 到 30 dB |
| 選模型 | 每 250 步算一次 dev loss，取最低的第 3,250 步 |
| 硬體與時間 | 1 張 Tesla V100 16 GB，約 9.9 小時 |

## 限制

- **會寫出詞表裡有、但沒有人說的同音詞。** 見最前面。
- 只訓練一次，只用一個種子。
- 評估只有朗讀和講課。真實的聽寫、迴響、多人同時說話，這裡沒有數字。
- 詞表的測試以中文名字為主。以英文術語為主的詞表沒有另外量。
- 只針對台灣華語與中英夾雜。其他語言沒有評估。
- Common Voice 25 的標籤是模型寫的。兩個模型都聽錯的地方，會被當成正確答案。

## 授權

權重以 **Apache-2.0** 發佈。基底模型 `openai/whisper-large-v3-turbo` 的 MIT 著作權聲明（Copyright (c) 2022 OpenAI）一併保留。
每一份訓練資料的授權見 [`train-data-licences.md`](../train-data-licences.md)。這份文件不是法律意見。

---

# English summary

## First: who should use it

**whisper-turbo-zhtw r8.1 is another choice, not the default.** WhisperNib still recommends [r7.1](whisper-turbo-zhtw-r7.1.md).

- You keep a word list (names, places, products, terms): r8.1 is worth a try.
- You have no word list, or you want the live preview: stay with r7.1. r8.1 has no preview file yet.

**Its weakness: it trusts the word list too much.** When a listed word sounds exactly like the word that was said, it may write the listed one.
In 600 clips made for this it did so 22 times. r7.1 never did.

We had written our conditions for publishing before the training. r8.1 missed two of them, both about this weakness:

| Condition | Limit | r8.1 |
|---|---|---|
| Words that nobody said, with a similar-sounding word on the list | 2.0 % | **3.67 %** (22 of 600 clips) |
| Names that nobody said, with a list of names | 2 clips | **4 clips** (of 1,110, list of 200 tokens) |

By those conditions it would not be published.
The maintainer has seen the results and offers it as one more choice, because it uses word lists and earlier text again.

## Three things to know about the training data first

1. **CC BY-SA 4.0 data helped to choose words.** We used CC-CEDICT and word counts of the Chinese Wikipedia to decide which words went into the word lists of the training.
   The words themselves all come from our own data. Whether this makes a derived work, we cannot guarantee.
2. **NTUML2021 is used more than in r7.1, and the lecturer has not confirmed its licence.** It grew from 2,982 to 4,366 rows. The uploader states MIT.
3. **A small part of the training text was written by the AI model Claude:** 322 terms, and two tables that corrected labels (1,742 for spelling, 156 for capitals).

If one of these matters for your use, read ["What it is, and its data"](#what-it-is-and-its-data) before you decide.

## The weakness in numbers

Clips in which it wrote a word of the list that nobody said:

| What the list held | Clips | r8.1 | r7.1 |
|---|---|---|---|
| a word that sounds exactly like a spoken one | 150 | **16 (10.7 %)** | 0 |
| a word that sounds nearly like a spoken one | 300 | **5 (1.7 %)** | 0 |
| the spoken word itself, among others | 150 | 1 (0.7 %) | 0 |
| **all** | **600** | **22 (3.7 % [2.2, 5.3])** | **0** |

- In 19 of the 22 it wrote the word that we had planted. A language model that sees only the text (a character 5-gram) clearly prefers the spoken word in 15 of these 19. So most of these sentences were not ambiguous.
- With a list of 200 tokens it wrote a name that nobody said in 4 of 1,110 clips. r7.1: none. With 45 or 130 tokens: none for both.
- A wrong word in its own earlier text misleads it: 4.7 points fewer right words than without that text [−7.5, −1.9]. r7.1: 3.3 fewer [−5.8, −0.9].
- To avoid it, list only words that you really say. Leave out those that sound like a common word.

## What is better than r7.1

| Measured | r7.1 | r8.1 | Difference (points) |
|---|---|---|---|
| Rare names on a list of 45 tokens, written right | 72.3 % | **94.9 %** | +22.5 [+18.8, +26.6] |
| The same with a list of 200 tokens | 71.4 % | **90.9 %** | +19.6 [+15.8, +23.5] |
| The same recordings without a list | 65.1 % | 64.9 % | −0.3 [−2.1, +1.6] |
| Words that are hard to hear: gain from the list | +2.0 | **+25.4** | +23.4 [+19.1, +27.7] |
| Words that are hard to hear: gain from a related text before, against an unrelated one | +17.0 | **+37.4** | +20.4 [+16.1, +24.8] |
| English names in lectures with the right capitals | 13.2 % | **92.2 %** | +79.1 [+58.1, +94.5] |

The names are 1,110 Common Voice clips. The speakers of 678 of them have other recordings in the training data.
On the other 432 clips the result is the same: with 45 tokens r8.1 writes 93.8 % right and r7.1 70.6 % (+23.1 [+18.8, +27.6]).

The words that are hard to hear are 548 FormosaSpeech clips, chosen because they are hard.
The price of the capitals: 0.8 % of ordinary English words get one that they should not have.

## Without a word list: about the same

Mixed error rate (MER, %); lower is better. The difference is r8.1 less r7.1. Both sides are converted with OpenCC s2twp before they are compared; punctuation does not count.

| Set (clips) | r7.1 | r8.1 | Difference |
|---|---|---|---|
| Common Voice zh-TW test (300) | 5.15 | 5.66 [4.38, 7.08] | +0.51 [−0.21, +1.25] |
| NTUML2021, short lecture clips (300) | 7.34 | 6.98 [5.63, 8.47] | −0.37 [−1.05, +0.29] |
| NTUML2021, 14 lectures (759) † | 5.73 | 5.63 [5.03, 6.27] | −0.10 [−0.35, +0.16] |
| FormosaSpeech, long read passages (80) † | 16.29 | 16.98 [13.87, 20.43] | +0.68 [−0.59, +2.63] |
| Long inputs joined from Common Voice (43) | 6.95 | 7.52 [5.91, 9.20] | +0.58 [−0.09, +1.23] |
| Common Voice with real noise, 0 dB (300) † | 11.86 | 13.00 [10.67, 15.49] | **+1.14 [+0.04, +2.26]** |
| The same, 5 dB (300) † | 9.16 | 9.50 [7.66, 11.55] | +0.34 [−0.51, +1.18] |

- **Clean speech:** all five intervals hold 0, so no difference is shown.
- **Noise as loud as the voice (0 dB):** r8.1 is worse. The mean of both noise levels is +0.74 [−0.02, +1.53], inside the limit of 1.8 that we had set.
- **Nobody speaks:** words in 7 of 102 clips; r7.1 in 10. Voice detection was on.
- **Time stamps:** it marks 61 % of the pauses of 0.3 s or more; r7.1 71 %. This matters for subtitles.

Against the base model large-v3-turbo, with numbers in one form on both sides: Common Voice −2.57 [−3.79, −1.40], short lecture clips −4.03 [−5.43, −2.71], lectures −1.97 [−2.20, −1.76].
**On FormosaSpeech the base model is better: +1.10 [+0.41, +1.75].** It is the only source here that was not trained on; the others favour r8.1.

How it was measured: rows without † are the merged weights with a greedy decoder. Rows with †, and all figures about lists, earlier text and silence, are WhisperNib's default settings with whisper.cpp and the q8_0 file offered here.
Intervals are 95 %, paired bootstrap, 10,000 draws. Clips whose sentence stands in the training texts are left out of the Common Voice and NTUML2021 comparisons, so r7.1's figures differ a little from its own card. One training run, one seed.

No clip of the speech sets is in the training data of r7.1 or r8.1. Some speakers are: 199 of 430 in the names set, 33 of 455 in the set of similar sounds.
Among speakers who are not in the training data r8.1 made 21 errors in 558 clips of similar sounds (3.8 % [2.2, 5.5]), r7.1 none. The lectures that test and train are different ones, mostly by the same lecturer.

## It writes Traditional Chinese by itself

| | Simplified-only characters per 10,000 Han characters | outputs with at least one |
|---|---|---|
| OpenAI large-v3-turbo | 2,242 | 71.9 % |
| whisper-turbo-zhtw r7.1 | 3.2 | 1.6 % |
| **whisper-turbo-zhtw r8.1** | **1.3** | **0.7 %** |

748 clips of read speech (FormosaSpeech), about 37,000 Han characters, no prompt, no OpenCC. It is not zero: if not a single Simplified character may appear, run OpenCC on the output.

## What it is, and its data

`openai/whisper-large-v3-turbo` fine-tuned with LoRA (rank 32, alpha 64; encoder and decoder), merged, and converted to whisper.cpp ggml and CTranslate2. Trained from the base model, not from r7.1. Not MediaTek's Breeze-ASR-25 and not derived from it.

r7.1 was trained with word lists and earlier texts that had almost nothing to do with the recording, so it learned not to look at them. In r8.1 every list holds a word that is spoken, 95 % of the earlier texts really came before, and about 94 % of the training has neither.
The first of these is probably where the weakness comes from: the model never saw a list of which nothing is said.

80,236 rows, about 81 hours, **all recorded human speech, no synthetic speech**:

| Source | Licence | Rows |
|---|---|---|
| Common Voice 17.0 zh-TW | CC0 1.0 | 41,070 |
| Common Voice 25.0 zh-TW, labels made by two models | the mirror says CC0 1.0; the terms of the source page were not read | 28,575 |
| NTUML2021 (`ky552/ML2021_ASR_ST`) | the uploader says MIT; the lecturer has not confirmed it | 4,366 (2,968 clips) |
| The maintainer's own labelled recordings, not distributed | the maintainer's voice and text | 3,925 (844 clips) |
| No speech, empty label | 459 synthetic signals; 1,841 cut from the noise recordings | 2,300 |

- **NTUML2021, more than in r7.1:** clips with an English term are repeated, so 2,982 rows became 4,366. The word lists and earlier texts of the training also come from the transcripts of all its 17,779 clips. r7.1 did not do this.
- **Background noise:** the same 3,719 recordings as r7.1 (12.34 h), all public domain, CC0 or CC BY: FSD50K, MUSAN, SONYC-Backgrounds, Google Speech Commands. Authors, titles, links and licences of each are in `ATTRIBUTION.txt`.
- **Used only to choose words, CC BY-SA 4.0:** [CC-CEDICT](https://www.mdbg.net/chinese/dictionary?page=cc-cedict) (MDBG and volunteer editors, file of 2026-12-21, [CC BY-SA 4.0](https://creativecommons.org/licenses/by-sa/4.0/)) and word counts of the [Chinese Wikipedia](https://dumps.wikimedia.org/zhwiki/) (its contributors, dump of 2026-12-01, CC BY-SA 4.0). What we changed: the Wikipedia text was put into Taiwan's characters and words before its words were counted.
  They decide which words of our own transcripts and vocabulary files are names, terms or rare. All 3,211 different words in the lists stand in those transcripts or files. Neither source is distributed with the model. Whether choosing words with them makes a derived work, we cannot guarantee.
- **Written by an AI model (Claude):** 322 common software terms; 2,243 of the 4,776 training lists hold at least one. And two correction tables applied by a program: one spelling for variant characters (1,742 labels) and capitals of names (156 labels). We found no transcript that Claude wrote as a whole.

## Limits

- It may write listed words that only sound like what was said.
- One training run, one seed. Read speech and lectures only; no figure for real dictation, echo or several speakers.
- The lists in the tests are mostly Chinese names. Lists of mostly English terms were not measured apart.
- Labels of Common Voice 25 are model outputs.

## q6_k, for computers without a discrete graphics card

The q6_k file is smaller (680 MB against 874 MB) and faster on a processor; for the speed see [r7.1's card](whisper-turbo-zhtw-r7.1.md). If you are not sure, take q8_0.
We wrote eight conditions before measuring, and q6_k passed all of them. **It is as good as q8_0 as far as measured, but not identical.**

| q6_k less q8_0, in points | Difference |
|---|---|
| Error rate, mean of four sets of clean speech (2,249 clips) | +0.07 [−0.07, +0.22] |
| Error rate, Common Voice alone (300 clips) | **+0.29 [+0.08, +0.57]** |
| Error rate with noise, mean of 0 and 5 dB (300 clips) | +0.21 [−0.17, +0.61] |
| What a list of 45 tokens brings (higher is better) | +0.36 [−0.55, +1.34] |

- **On Common Voice alone q6_k is a little worse:** that interval lies above 0.
- Clips with words that nobody said, q8_0 and q6_k: 22 and 21 of 600 with a similar-sounding word on the list; 4 and 4 of 1,110 with a list of names of 200 tokens; 7 and 9 of 102 in which nobody speaks.
- Measured on one server graphics card. Not measured: accuracy on a processor or another graphics card, English alone, real dictation.

## Use, licence, take-down

Files, sizes and SHA-256 are in the table 「檔案」 above. In WhisperNib 0.5.0 and later r8.1 stands in the model list under "Another choice". Older versions do not list it: download the q8_0 file and choose it at Settings › Model, "Model path".
**Weights: Apache-2.0**, the base model's MIT notice (Copyright (c) 2022 OpenAI) kept. Data licences: [`train-data-licences.md`](../train-data-licences.md) (in Chinese).
To have your voice, text or work removed from later training, or an attribution corrected, open an issue at <https://github.com/iblislin/whisper-nib/issues>. Weights that are already trained cannot drop single rows.
