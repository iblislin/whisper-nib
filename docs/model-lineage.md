<!-- Copyright 2026 Iblis Lin <iblis@apache.org> -->
<!-- SPDX-License-Identifier: Apache-2.0 -->

# 模型系譜（2026-12-12；2026-12-17 補上 r6；2026-12-20 補上串流模型與 RoPE 計畫，並記下 #189 的決定；2026-12-22 補上 r7.1-blockcausal1 與 r7.1-shortwindow1；2026-12-24 補上 r8 的評估與 #292 的五個探測）

WhisperNib 用過與正在訓練的每個模型：它的基底、訓練資料（**有沒有維護者本人的聲音**）、
decoder 層數、在哪裡發佈，以及主要的評估數字。每一輪都是**從基底模型重新訓練一個 LoRA**
（rank 32、alpha 64），不是疊在上一輪的權重上；所以同一個基底的兩輪，差別只在資料。
例外是使用者自己的**個人模型**（#68）：在最新一輪合併後的權重上，只用他自己的錄音再訓練一個 LoRA。

細節：每一輪的過程見 [`PLAN-breeze-turbo-pilot.md`](PLAN-breeze-turbo-pilot.md)，
r4 與 r5t 見 [`r4-results.md`](r4-results.md)，已發佈模型的 model card 在 [`models/`](models/)
（r6 的資料授權見 [`train-data-licences.md`](train-data-licences.md)）。
相關 issue：#63（teacher／decoder 深度）、#66（串流與減少錯字的總目標）、#70（方案 B）、
#74（Colab 訓練與 large-v3 teacher）、#111（r6）、#71／#72（串流）、#177（r7）、#189（共用權重）、
#195（RoPE 滑動視窗）。各模型的網路架構圖見 [`research/streaming-architecture.md`](research/streaming-architecture.md)。

**串流模型的命名**（2026-12-20 維護者決定）：`whisper-turbo-zhtw-<出發的模型>-<架構全名><版本>`，不用縮寫。
名字裡的 `r6` 表示「從 r6 合併後的權重出發、沿用 r6 的訓練資料」；只動 encoder 的模型，decoder 就是 r6 的。

## 系譜圖

```mermaid
flowchart TD
    V3["openai/whisper-large-v3<br/>32 層 decoder · 128 mel · Apache-2.0"]
    T["openai/whisper-large-v3-turbo<br/>4 層 decoder · 128 mel · MIT"]
    V2["openai/whisper-large-v2<br/>32 層 decoder · 80 mel · Apache-2.0"]
    BZ["MediaTek Breeze-ASR-25<br/>32 層 decoder · Apache-2.0（台灣）"]

    V3 -- "OpenAI 將 decoder 縮為 4 層並重新微調" --> T
    V2 -- "MediaTek 微調" --> BZ

    T --> P["pilot / r1 · r2"]
    T --> R3["r3 · r3.1 · r3.2<br/>公開＋合成資料（含 BreezyVoice），無本人聲音"]
    T --> R4["r4<br/>r3.2 配方 ＋ 本人錄音 ×4（含 BreezyVoice）"]
    T --> R6["r6（#111）<br/>只用真人語音：CV17＋CV25（模型標註）＋NTUML＋本人錄音 ×4，無合成"]
    BZ --> R5T["r5t（teacher）<br/>r4 的資料（含本人錄音、BreezyVoice）"]
    V3 -. "計畫中（#74）" .-> V3T["large-v3 teacher<br/>只用真人語音（CV＋NTUML），無合成、無本人聲音"]
    V3 -. "視 #74 結果" .-> V3TU["large-v3 teacher<br/>真人語音＋本人錄音（無合成）"]

    R5T -. "自動標註真人語音（#70 M1）" .-> ZS["串流 Zipformer 學生（#70）<br/>從頭訓練，約 35M 參數"]

    T --> BC1["blockcausal1（#71）<br/>encoder 改 block causal＋LoRA，decoder 為原版 turbo<br/>串流備案"]
    BC1 --> CTC["CTC 預覽頭（#72）<br/>接在 blockcausal1 encoder 後，4 層<br/>英文會漏，備案"]
    R6 --> R6BC["r6-blockcausal1（#71、#189）<br/>r6 ＋ 可開關的 block-causal LoRA（encoder）<br/>關掉＝r6，0.4.0 串流預覽"]
    R6 -. "計畫中（#195）" .-> R6RO["r6-rope1（一個模型、兩種模式）<br/>encoder 換成 RoPE，混合遮罩訓練<br/>串流：block causal＋30 秒滑動視窗<br/>離線：整段雙向"]
    R6 -. "計畫中（#72）" .-> R6BC2["r6-blockcausal2<br/>CTC＋decoder 一起訓練、中間層 self-conditioning<br/>字元＋BPE 兩個 CTC 頭、中英夾雜資料<br/>block 大小隨機（dynamic chunk）"]
    R6 -. "候選（#65 A5）" .-> A5["A5：r6 encoder（凍結）<br/>→ 視窗式 Q-Former → 小 LLM＋LoRA<br/>執行引擎候選 llama.cpp"]
    T -- "已訓練、已評估（#177）" --> R7["r7 ／ r7-noaug<br/>r6 語音資料（扣 NTUML 18 列）<br/>r7：＋背景雜訊增強＋空標籤非語音列"]
    T -- "已發佈（#177）" --> R71["r7.1（app 建議、完整版內附）<br/>r7 的配方，噪音池只留 PD／CC0／CC-BY<br/>（扣掉 126 段 MUSAN 音樂）"]
    T -- "已訓練、已評估（#145）" --> R8["r8<br/>r7.1 的資料與配方<br/>＋短窗格訓練（一半的批次）＋10 % 接成的 15–29 秒長列"]
    T -- "B、D 已評估，A 延後（#292）" --> SPP["stock-prompt-probe-A ／ -B ／ -D（#292，探測）<br/>r8.1 候選清單的列，1,200 步，只差提示詞<br/>A 沒有 · B 只有有幫助的 · D 混合"]
    T -. "清單已定，等開始訓練（#293）" .-> R81["r8.1<br/>r7.1 的聲音與配方，修正教法：<br/>只給有幫助的提示詞，標註修正；不接合長列、不用短窗格"]
    R71 --> R71BC["r7.1-blockcausal1（#208）<br/>r7.1 ＋ 可開關的 block-causal LoRA（encoder）<br/>r6-blockcausal1 的配方，只換起點；關掉＝r7.1"]
    R71 -- "已訓練、已評估（#145）" --> R71SW["r7.1-shortwindow1（#145，探測）<br/>r7.1 ＋ 1,200 步，資料與配方同 r7.1<br/>唯一差別：一半的批次用裁短的 encoder 窗格<br/>（另有不裁窗格的對照組 -control）"]
    R71 -- "已訓練、已評估（#145）" --> R71SW2["r7.1-shortwindow2（#145，第二次探測）<br/>shortwindow1 的配方<br/>＋10 % 由短句接成的 15–29 秒長列"]
    R71 -. "準備中（#292）" .-> R71PH["r7.1-prompt-probe-H（#292，探測）<br/>r7.1 ＋ 1,200 步，與 -control 只差提示詞<br/>詞表與前文改成 r8.1 的（a/2）"]
    R71 -. "準備中（#292）" .-> R71PN["r7.1-prompt-probe-N（#292，探測）<br/>r7.1 ＋ 1,200 步，與 -control 只差提示詞<br/>詞表全部拿掉"]
    R71 -. "使用者自己訓練（#68）" .-> PERS["個人模型<br/>最新一輪的合併權重＋只用使用者錄音的 LoRA"]
    T -. "規劃中（#178）" .-> TG["台語＋華語＋英文夾雜"]

    classDef live fill:#d9f2d9,stroke:#2e7d32
    classDef plan fill:#fff4d6,stroke:#b7791f,stroke-dasharray: 4 3
    classDef wip fill:#dbe7ff,stroke:#2f5bd3
    classDef old fill:#eeeeee,stroke:#9e9e9e
    classDef eval fill:#eadcf8,stroke:#7b3fb0
    class R6,R71 live
    class R6BC,R71BC,R8 wip
    class R4,BC1,CTC old
    class V3T,V3TU,ZS,R6RO,R6BC2,A5,TG,PERS,R81,R71PH,R71PN plan
    class R7,R71SW,R71SW2,SPP eval
```

綠色是 app 建議與 Windows 完整版內附的模型（r7.1，#177）與維護者日常聽寫用的模型（r6）；串流預覽用選用模型那一輪（r7.1 或 r6）的 adapter；藍色是正在整合進 app 的模型；紫色是已訓練、已評估、不發佈的模型；灰色是舊版或備案；虛線框是計畫中的模型。

## 每個模型

| 模型 | 基底 | decoder | 訓練資料 | 本人聲音 | 狀態與發佈 |
|---|---|---|---|---|---|
| pilot / r1、r2 | large-v3-turbo | 4 | BreezyVoice 合成語音＋NTUML2021（r2 起格式修正） | 無 | 已淘汰 |
| r3、r3.1 | large-v3-turbo | 4 | 合成（synth4）＋Common Voice zh-TW train＋NTUML2021；r3.1 修標註 | 無 | 已淘汰 |
| **r3.2** | large-v3-turbo | 4 | r3.1 的資料＋prompt conditioning（約 50% 樣本帶 hotwords／前文） | 無 | 公開：GitHub `models-whisper-turbo-zhtw-r3.2`、HF tag `r3.2` |
| **r4** | large-v3-turbo | 4 | r3.2 配方＋本人標註錄音 312 段（39.5 分鐘）×4 | **有** | 舊版（r6 之前的日常聽寫模型）；公開：GitHub `models-whisper-turbo-zhtw-r4`、HF tag `r4` |
| **r6**（#111，r6-A） | large-v3-turbo | 4 | **只用真人語音**，76,065 列、不重複音訊 69.9 小時：Common Voice 17 zh-TW 41,080 段、Common Voice 25 zh-TW 28,601 段（標籤是 v3t2b 與 Cohere Transcribe 2 輸出一致的文字，不是人工標註）、NTUML2021 3,000 段、本人標註錄音 846 段 ×4；無合成語音。配方是 v3t2b 的（CTC、SpecAugment、cosine、取 dev 最佳），3,566 步 | **有** | 2026-12-17 評估完成，公開：HF tag `r6`（CT2 與 ggml 兩個 repo）；app 的模型清單與 Windows 完整版內附的是 r6、r4 留在「舊版」（#152）；#177 起由 r7.1 取代，r6 留在「舊版」，串流預覽的 adapter 仍接在 r6 上。加 hotwords 時比 r4 在維護者聽寫 −1.15 [−1.98, −0.36]、Common Voice −1.83 [−2.78, −0.95]，formosaspeech 30 秒以內看不出差異（+0.58 [−0.59, +1.86]）。資料授權有兩項待維護者決定（Common Voice 25、NTUML2021）；model card：[`models/whisper-turbo-zhtw-r6.md`](models/whisper-turbo-zhtw-r6.md)。同時訓練的 r6-B（加 logit 蒸餾）沒有比較好，不發佈 |
| **r5t**（teacher） | Breeze-ASR-25 | 32 | 與 r4 相同的資料 | **有** | 本機 profile `breeze-asr25-r5t`（未啟用）；未公開；#70 目前的 teacher |
| large-v3 teacher | large-v3 | 32 | **只用真人語音**：Common Voice zh-TW train 7,113 段＋NTUML2021 抽 3,000 段（r3.2 的真人部分，無合成語音） | 無 | 計畫中（#74）；可公開。Colab notebook 從 2026-12-22 起改成微調最新一輪的模型（#68），不再訓練它 |
| large-v3 teacher（含本人） | large-v3 | 32 | 上列＋本人錄音（無合成語音） | 有 | 視 #74 結果 |
| 串流 Zipformer M0 | 無（從頭訓練） | transducer | 合成 28 h（BreezyVoice）＋NTUML 10.8 h＋CV zh-TW 6.5 h | 無 | 訓練中（V100，#70 M0） |
| **blockcausal1**（#71） | large-v3-turbo | 4（原版 turbo） | r6 的混合資料去掉本人聲音（68.1 小時）；encoder 改成 block causal（每 block 2 秒）＋LoRA | 無 | 串流備案；聽寫集 3.81、CV300 6.12（串流最後文字 CER）；未公開（#182） |
| CTC 預覽頭（#72） | blockcausal1 encoder（凍結） | 無（CTC，4 層 head） | 同上 | 無 | 備案：每步快 4.5 倍，但英文會漏（訓練資料中英夾雜少、英文詞表小、評估集沒有英文）；下一輪改用 CTC＋decoder 一起訓練 |
| **r6-blockcausal1**（#71、#189） | r6（合併後的權重） | 4（r6） | 與 blockcausal1 相同的資料與配方，只換起點；不合併的 LoRA adapter（23.6M 參數，45 MiB fp16） | 有（r6 本身） | **0.4.0 串流預覽**：adapter 關掉時輸出與 r6 逐字相同；聽寫集 3.87、CV300 5.33、formosa 10.81；whisper.cpp fork 上 GTX 1650（adapter 開著）每步 p90 **499 ms（f16）／524 ms（q8_0）**；放開按鍵後 adapter 關掉、由 r6 重算最終文字（#189 方案 A，**2026-12-20 決定，已完成**）；GGUF adapter 已公開（2026-12-22，GitHub release 與 Hugging Face `whisper-turbo-zhtw-preview-adapter`，[model card](models/whisper-turbo-zhtw-blockcausal1-adapter.md)），其餘格式只在私人 repo；app 端已接上（#208，隨 0.4.0）：**預設 q8_0，f16 手動**（2026-12-20，[#208](https://github.com/iblislin/whisper-nib/issues/208)；取代先前的「預設 f16，顯示卡 4 GB 以下用 q8_0」）；細節見 [`research/streaming-whispercpp-189.md`](research/streaming-whispercpp-189.md) |
| **r7.1-blockcausal1**（#208） | r7.1（合併後的權重） | 4（r7.1） | 與 r6-blockcausal1 **完全相同**的資料、配方與預算（`part2_train.py --mode probe`，125 分鐘；1,232 步），只換起點；不合併的 LoRA adapter（23.6M 參數，45 MiB fp16），GGUF 版帶發佈的 r7.1 ggml f16／q8_0 的指紋 | 有（r7.1 本身） | 2026-12-22 訓練並評估完成（維護者 2026-12-21 決定：r7.1 是最新的可下載模型，要有自己的預覽 adapter）；GGUF adapter 已公開（2026-12-22，GitHub release 與 Hugging Face `whisper-turbo-zhtw-preview-adapter`，[model card](models/whisper-turbo-zhtw-blockcausal1-adapter.md)），其餘格式只在私人 repo。串流最後文字 CER：聽寫集 4.19、formosa 10.35、CV300 5.25、43 段長輸入 5.88；對 r6-blockcausal1 四組區間都含 0；adapter 關掉時與 r7.1 逐字相同（CV300 300/300、聽寫 50/50）；whisper.cpp fork（patch 0011–0013）`--api-test` 61/61、一段公開長輸入的串流文字與 PyTorch 相同；app 端已接上（#208，隨 0.4.0，精度規則同 r6-blockcausal1）。細節見 [`research/streaming-r71-adapter.md`](research/streaming-r71-adapter.md) |
| **r7.1-shortwindow1**（#145） | r7.1（合併後的權重） | 4（r7.1，與 encoder 一起訓練） | 與 r7.1 **完全相同**的混合資料、噪音池、配方與種子，1,200 步（r7.1 是從 turbo 起 3,673 步）；唯一的差別是一半的小批次用裁短的 encoder 窗格（每段錄音的長度加上抽出的餘裕，`tools/gpu-train/short_window.py`），另一半仍是 30 秒 | 有（r7.1 本身與訓練資料） | 2026-12-22 訓練完成（2.8 小時）、2026-12-23 評估完成，**探測用，不發佈**，只放私人 Hugging Face repo。窗格裁到「長度＋4 秒、至少 10 秒」時不再有重複迴圈，和它自己的完整窗格沒有可分辨的差（CV300 5.21 對 5.25；r7.1 裁短是 6.75）；**但長輸入會漏掉整段話**：43 段長輸入在完整窗格比 r7.1 差 +1.73 [+0.48, +3.02]，在 whisper.cpp 上是 +7.96 [+4.18, +12.27]。**對照組** `r7.1-shortwindow1-control`（同樣的 1,200 步、不裁窗格，2026-12-23，也只放私人 repo）沒有這個問題，所以原因是短窗格。見 [`research/short-window-training.md`](research/short-window-training.md) |
| **r7.1-shortwindow2**（#145） | r7.1（合併後的權重） | 4（r7.1，與 encoder 一起訓練） | 與 r7.1-shortwindow1 相同，**只多 8,704 列（10 %）由混合資料裡的短句接成的長列**：同一位說話者（NTUML2021 是同一堂課）、15–29 秒、停頓從幾乎沒有到 3 秒、共 56.6 小時；CV17 4,352、CV25 2,960、NTUML 696、本人 696（`tools/gpu-train/build_joined_rows.py`）。沒有新的錄音；用到的每一段都以音訊 hash 確認不在評估集裡 | 有 | 2026-12-23 訓練（3.1 小時）並評估完成，**探測用，不發佈**，只放私人 Hugging Face repo。在 whisper.cpp 上通過 #145 事先訂好的四個條件：長輸入沒有提早結束，漏字與對照組沒有可分辨的差（43 段長輸入 17 對 22 個單位），完整與裁短窗格的 MER 都不比對照組的完整窗格差（CV300 4.91 與 5.16 對 5.33）。一段 34 秒的聽寫有一部分被寫了兩次。見 [`research/short-window-training.md`](research/short-window-training.md) |
| **r7.1-prompt-probe-H**（#292） | r7.1（合併後的權重） | 4（r7.1，與 encoder 一起訓練） | 與對照組 `r7.1-shortwindow1-control` **同樣的** 78,347 列、標籤、時間標記、噪音、種子與 1,200 步，**只換提示詞**：r8.1 的詞表與前文（詞表數量減半，有一部分真的有說到的詞；前文有真的上一句）。標籤的修正（大小寫、臺／台、錯字）沒有套用，58 列和評估句子重複的也照對照組留著 | 有 | 準備中，還沒有訓練。**探測用，永不發佈**，也不是 r8.1 的起點。要回答：修好的提示詞能不能讓我們的模型重新用上詞表與前文 |
| **r7.1-prompt-probe-N**（#292） | r7.1（合併後的權重） | 4（r7.1，與 encoder 一起訓練） | 同上，但用對照組原來的提示詞，**把詞表全部拿掉**（19,408 列有詞表的變成沒有提示）。留下的 19,519 段前文都是別列的句子，沒有用處，**這是故意的**：不要拿這份清單訓練任何模型 | 有 | 準備中，還沒有訓練。**探測用，永不發佈**。要回答：多訓練 1,200 步後詞表的效果變小，是不是那些沒用的詞表造成的 |
| **stock-prompt-probe-A、-B、-D**（#292） | large-v3-turbo | 4 | r8.1 候選清單的 80,236 列，順序、噪音、時間標記與種子都相同，各自一次完整的 1,200 步（暖身後 cosine 降到 0），**只差提示詞**：A 完全沒有；B 只留有幫助的（有說到的詞的詞表、真的上一句或有共用詞的前文）；D 是候選清單原來的混合提示詞。留最後一步 | 有 | B、D 於 2026-12-25 訓練並評估完成；A 還沒有訓練，排在 r8.1 之後。**探測用，永不發佈**。要回答：r8.1 從原版模型出發，哪一種提示詞能保住它使用詞表的能力。結果（1,110 段各有一個少見名字的錄音，whisper.cpp q8_0）：沒有詞表時寫錯的名字，靠短詞表救回的比例是 B 87.1 % [82.8, 91.0]、D 74.3 % [68.3, 80.0]；原版 85.9 %、r7.1 21.8 %。詞表一個詞都沒說到的 600 段裡，B 與 D 各有 1 段寫出沒說過的詞。各只訓練一次，1,200 步是一輪的三分之一 |
| **r8**（#145） | large-v3-turbo | 4 | r7.1 的混合資料、噪音池、配方與種子，**加上兩件事**：一半的小批次用裁短的 encoder 窗格（同 r7.1-shortwindow1），以及 8,704 列接成的長列（同 r7.1-shortwindow2）。共 87,051 列、4,080 步（同樣 1.5 輪） | 有 | 2026-12-23 訓練完成並評估，**尚未發佈**，也還不是建議的模型（等維護者決定）；只在私人 Hugging Face repo。與 r7.1 相比（whisper.cpp q8_0，MER）：43 段長輸入 7.61 → 5.75 %（−1.86，−2.90 至 −0.86），私人保留集 413 段、Common Voice、NTUML2021 看不出差別；5 dB 雜訊第一次抽樣 +0.96，換四組新的雜訊重測是 −0.09（−0.61 至 +0.43）；聽寫 50 段 +0.81（−0.10 至 +1.99），還分不出來。**窗格裁到「長度＋4 秒、至少 10 秒」只多 0 到 0.3 個百分點**（r7.1 是 1.9 到 3.5）；沒有提早結束或重複的段落。沒有顯示卡時，短窗格讓一次聽寫快約 3 倍（#272） |
| **r8.1**（#292、#293） | large-v3-turbo | 4 | 與 r7.1 相同的單句、噪音池、配方與種子（扣掉 58 列和評估句子重複的），**改的是教法**：**只給有幫助的提示詞**（維護者 2026-12-25 選定，同 stock-prompt-probe-B）：約 94 % 的使用沒有提示詞；其餘的詞表至少有一個真的有說到的詞，只列名稱、術語與少見的名詞，前文幾乎都是真的上一句，每次使用重新抽。標註裡的英文名稱、臺／台與錯字已修正，有說到英文術語的錄音多用幾次。**不接合長列、不用短窗格**（維護者 2026-12-24 決定：長錄音只用真正連續的錄音）。80,236 列、3,761 步（同樣 1.5 輪） | 有 | 清單已定並通過關卡（2026-12-25），等 20 步的試跑通過後開始訓練。已知的風險：每一份詞表都有說到的詞，模型可能學成「列出來的就一定有說到」，所以訓練後會在留下的存檔上檢查。r8 以前的提示詞沒有一次是真的上一句，列出的 789,791 個詞只有 48 個被說到（#292），等於教模型不要看提示詞 |
| r6-rope1（#195） | r6（合併後的權重） | 4（r6，盡量凍結；時間戳對齊的 head 可能要重新校準） | r6 的資料＋數分鐘的長串錄音；encoder 輸入的 sinusoid 位置編碼換成每層 self-attention 的 RoPE；每批隨機用完整雙向或 block causal＋最多 30 秒左側視野（block 大小也隨機）訓練。**一個模型、兩種模式**：串流預覽（長度不受限）與放開後的完整雙向重算（原先規劃的 `r6-rope1-slidingwindow1` 取消） | 有 | 計畫中，0.4.0 之後；驗收：完整模式在每個評估集都不比 r6 差，串流模式每步時間與記憶體不隨錄音長度增加。與 r6-blockcausal1 的差別：架構最乾淨，但最終文字不再保證等於 r6 |
| r6-blockcausal2（#72） | r6（合併後的權重） | 4（r6，與 encoder 一起訓練） | 中英夾雜資料（含本人錄音，所以不公開）；CTC 頭接在中間層與最後一層，中間層做 self-conditioning；字元與 Whisper BPE 兩個 CTC 頭；block 大小隨機 | 有 | 下一輪 block-causal 訓練的候選；驗收：最終文字 MER 不比 r6-blockcausal1 差，CTC 預覽的英文明顯變好，並統計靜音冒字 |
| A5（#65） | r6 encoder（凍結） | 小 LLM（Granite 4.0 或 Gemma）＋LoRA | 現有的聲音與文字配對；視窗式 Q-Former 從頭訓練（Whisper 每秒 50 格，視窗與 query 數要重新換算成每秒 10 個 token） | 有 | 候選，等 #62 確認小 LLM 對繁體中文有幫助再決定；執行引擎候選 llama.cpp 的多模態功能（mmproj GGUF＋LLM GGUF） |
| r7、r7-noaug（#177） | large-v3-turbo | 4 | r6 的語音資料**扣掉 NTUML 的 18 列**（76,047 列，與評估集文字重疊）；**r7**：另加 0～30 dB 背景雜訊增強（噪音池 3,845 段、13.32 小時：FSD50K、MUSAN、SONYC-Backgrounds、Speech Commands）與 2,300 列空標籤非語音列，共 78,347 列、3,673 步；**r7-noaug**：不加雜訊與非語音列的對照，3,565 步。**沒有同音字合成資料**（#62 不在這一輪） | 有 | 2026-12-21 評估完成，未公開、未發佈。語音 MER 與 r6 沒有可分辨的差別（五個集合的區間都含 0）；無 VAD 時非語音有字輸出 102 → 6／102，但 92 段改印單獨的「。」（原因：r7 想輸出「空」，解碼規則不准，見 r7-results §8）、app 臂沒有變化；結果與限制見 [`research/r7-results.md`](research/r7-results.md)；**不發佈**：由 r7.1 取代（噪音池授權，2026-12-21）。實驗（不發佈）：r6 與 r7 合併權重的線性內插 α = 0.25／0.5／0.75，見 r7-results §11 |
| **r7.1**（#177） | large-v3-turbo | 4 | 與 r7 **只差噪音池**：r7 的噪音池扣掉授權不是 PD／CC0／CC-BY 的 126 段（121 段 CC BY-SA、4 段 CC BY-ND、1 段沒有授權紀錄，全部是 MUSAN；2026-12-21 維護者決定），剩 3,719 段、12.34 小時；空標籤非語音列用同一個種子在新池重建（2,300 列，459 列合成的逐位元相同；r7 有 51 列取自被移除的片段）；語音列、步數（3,673）、配方、種子都與 r7 相同 | 有 | 2026-12-21 評估完成並**發佈**：GitHub `models-whisper-turbo-zhtw-r7.1`（ggml f16／q8_0、CT2、合併後的 Hugging Face 權重 `hf-whisper-turbo-zhtw-r7.1-*`、`ATTRIBUTION.txt`）、HF tag `r7.1`（CT2 與 ggml 兩個 repo，2026-12-22）；app 的模型清單與 Windows 完整版內附的是 r7.1、r6 留在「舊版」；model card：[`models/whisper-turbo-zhtw-r7.1.md`](models/whisper-turbo-zhtw-r7.1.md)。乾淨語音對 r6、對 r7 的區間都含 0；吵雜 cv300 對 r6 在 0 dB −1.46、5 dB −1.04 pp（區間不含 0），對 r7 都含 0；無 VAD 非語音有字輸出 8／102（whisper.cpp，r7 6）、9／102（CTranslate2，r7 4），差異不顯著；單獨「。」的行為與 r7 相同。**拿掉 126 段沒有量到損失**；見 [`research/r7-results.md`](research/r7-results.md) §13 |
| 個人模型（#68，使用者自己訓練） | 最新一輪合併後的權重（執行時查出；2026-12-22 是 r7.1） | 4 | 只有使用者自己的標註錄音 ×4，十分之一留作開發集；不加公開資料、不加噪音。本機、自己的主機、Colab／Kaggle 三條路用同一份配方 | 使用者的 | 由使用者訓練、留在他自己手上；專案沒有訓練或評估過任何一個 |
| 台語模型（#178） | 待定 | 待定 | 台語＋華語＋英文夾雜 | 待定 | 規劃中 |

## 文字端的修正模型（#62）

這些不是語音模型，是在 r6 產生最終文字之後，修正同音錯字用的。

```mermaid
flowchart LR
    R6T["r6 的最終文字<br/>＋每個 token 的信心分數"] --> G["只挑信心低的位置"]
    G --> C["候選：同音／台灣口音近音的整個詞<br/>＋decoder 自己的 n-best"]
    C --> S["打分數：decoder 分數＋語言模型分數"]
    NG["字元 n-gram<br/>維基百科（OpenCC s2twp）≥ 1 億字<br/>＋本人修正紀錄的快取（私有）"] --> S
    GR["Granite 4.0 350M base"] --> S
    MOE["教育部辭典：注音候選＋內文<br/>私有實驗，授權待查"] -.-> C
    S --> OUT["修正後的文字"]
```

第一階段（每個字都換同音字、讓小 LM 挑）在真實錯字密度下改錯的比改對的多；第二階段改成只看沒把握的位置、整個詞的候選與 n-best。都不夠時的備案：從 Gemma 4 12B 蒸餾，瓶頸是授權乾淨的繁體中文語料。

## 評估過、不採用的外部模型

| 模型 | 結果 | 不採用的原因 |
|---|---|---|
| granite-speech-5.0-2b（IBM，Apache-2.0） | CER 95～98 % | encoder 的字元集只有 ASCII 與片假名，不會中文；架構（視窗式 Q-Former＋LoRA）可供 A5 參考 |
| Cohere Transcribe 2.0（Apache-2.0） | 聽寫集 5.18（r6 3.91）、CV300 6.08、NTUML 13.92（r6 8.61；新 8.39 †） | 中英夾雜明顯比 r6 差，輸出約三成簡體字；但純雜訊／靜音 0/20 冒字（r6 20/20），是 r7 的目標 |
| Cohere Transcribe 2.0 nano | 各集都明顯比 r6 差 | 同上 |
| 小 LM 的繁體中文先導評估（#62） | 同音字選擇 90～97 % | 題目太簡單，預測不了真實修正效果；沒有一個偏好台灣用語 |

† 2026-12-24 更正：NTUML2021 的參考文字在字與字之間有空格，`s2twp` 只換了模型的輸出，寫對的字也算錯。「新」是修正後的計分程式（`score_ctc.py`，
commit 66310061 起）重算的 CER；Cohere 的輸出找不到，沒有重算，應該也偏高。全部對照見 [`research/metrics-mer.md`](research/metrics-mer.md) §8。

## 這份文件怎麼保持最新

- 每個跟模型有關的 issue 都有一則留言連到這份文件；**issue 的決定改到模型（基底、資料、架構、名字、狀態）時，在同一個改動裡更新這份文件**。
- `.claude/rules/model-lineage.md` 在改到模型卡、訓練腳本或模型研究文件時提醒這件事。
- 最後核對：2026-12-25。每次發佈新版本前核對一次。

所有基底權重都不是中國製的（OpenAI：美國，large-v3 與 large-v2 的 Hugging Face 模型卡是 **Apache-2.0**、turbo 是 MIT；MediaTek：台灣，Apache-2.0）。
（更正 2026-12-12：這份文件與 #74 的留言先前把 large-v3 寫成 MIT；模型卡 metadata 是 `license: apache-2.0`，GitHub 的 `openai/whisper` 程式碼庫才是 MIT。）

## 資料來源說明（data provenance）

**pilot／r1／r2（已淘汰）、r3、r3.1、r3.2、r4、r5t 與串流 Zipformer M0 的訓練資料包含 BreezyVoice 合成的語音**（FineWeb2 的句子加 MediaTek 的 BreezyVoice 合成，r3 起每位合成說話者的聲音樣本取自 Common Voice）。
BreezyVoice 的產生器**包含 CosyVoice（阿里巴巴，PRC）釋出的權重**：論文（arXiv 2501.17790 §3.2.2）寫「We train only the LLM」，
而 `MediaTek-Research/BreezyVoice` 的 `flow.pt`、`hift.pt`、`speech_tokenizer_v1.onnx`、`campplus.onnx` 與 `FunAudioLLM/CosyVoice-300M` 的同名檔案
sha256 完全相同（2026-12-12 以 Hugging Face 的檔案雜湊核對），只有 `llm.pt` 是 MediaTek 自己的。
因此這些模型的**權重本身**雖然都是從非 PRC 的基底（OpenAI、MediaTek）微調而來，**訓練資料裡有一部分是用 PRC 製造的權重產生的**。

**2026-12-12 起的決定：之後訓練的新模型一律不含 BreezyVoice 合成的語音**（含 #74 的 large-v3 teacher）；已經發佈的 r3.2 與 r4 維持發佈，模型卡加註這一點。
細節、理由與可以補回資料的候選來源：[`train-data-licences.md`](train-data-licences.md)。

## 主要評估數字

CER，越低越好。「本人評估集」是維護者在 Windows B 錄的 50 段（盲聽 12、協助 23、朗讀 15），
CPU float32，去除語助詞；公開資料集各 300 段，beam 5，不加 hotwords，帶時間戳。

| 模型 | 本人評估集 | formosaspeech | CV zh-TW test |
|---|---|---|---|
| 原版 turbo | — | 24.60%＊ | 9.29%＊（帶 prompt） |
| Breeze-ASR-25 原版 | **3.66%** | **22.07%**＊ | 7.87%＊（帶 prompt） |
| r3.2 | 5.98% | 26.71% | 6.75% |
| r4 | 4.07% | 27.37% | 6.75% |
| r5t | 4.52% | 23.64% | **5.21%** |

＊ 較早一輪（2026-09-29／09-30）的量測，評估流程相同但不是同一次執行。

**解讀**

- **本人錄音的效果（4 層，r3.2 → r4）**：本人評估集 5.98% → 4.07%，主要改善在英文術語；
  一般台灣華語（formosaspeech）略為退步。
- **decoder 深度的效果**：32 層的 r5t 在公開資料集明顯優於 4 層的 r4，帶 hotwords 時也穩定得多
  （formosaspeech 26.84% 對 47.40%）；但在本人的技術聽寫上沒有勝過 r4，也不如 Breeze 原版。
- **還缺的對照**：同一個 32 層基底「有沒有本人錄音」的差別。#74 的 large-v3 teacher（無本人聲音）
  完成後，可以與含本人聲音的版本比較；它與 turbo 的頻譜設定和詞表相同，也能用於 logit 蒸餾。
