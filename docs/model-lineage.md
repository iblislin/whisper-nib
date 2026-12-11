<!-- Copyright 2026 Iblis Lin <iblis@apache.org> -->
<!-- SPDX-License-Identifier: Apache-2.0 -->

# 模型系譜（2026-12-12）

WhisperNib 用過與正在訓練的每個模型：它的基底、訓練資料（**有沒有維護者本人的聲音**）、
decoder 層數、在哪裡發佈，以及主要的評估數字。每一輪都是**從基底模型重新訓練一個 LoRA**
（rank 32、alpha 64），不是疊在上一輪的權重上；所以同一個基底的兩輪，差別只在資料。

細節：每一輪的過程見 [`PLAN-breeze-turbo-pilot.md`](PLAN-breeze-turbo-pilot.md)，
r4 與 r5t 見 [`r4-results.md`](r4-results.md)，model card 在 [`models/`](models/)。
相關 issue：#63（teacher／decoder 深度）、#66（串流與減少錯字的總目標）、#70（方案 B）、
#74（Colab 訓練與 large-v3 teacher）。

## 系譜圖

```mermaid
flowchart TD
    V3["openai/whisper-large-v3<br/>32 層 decoder · 128 mel · MIT"]
    T["openai/whisper-large-v3-turbo<br/>4 層 decoder · 128 mel · MIT"]
    V2["openai/whisper-large-v2<br/>32 層 decoder · 80 mel · MIT"]
    BZ["MediaTek Breeze-ASR-25<br/>32 層 decoder · Apache-2.0（台灣）"]

    V3 -- "OpenAI 將 decoder 縮為 4 層並重新微調" --> T
    V2 -- "MediaTek 微調" --> BZ

    T --> P["pilot / r1 · r2"]
    T --> R3["r3 · r3.1 · r3.2<br/>公開＋合成資料，無本人聲音"]
    T --> R4["r4<br/>r3.2 配方 ＋ 本人錄音 ×4"]
    BZ --> R5T["r5t（teacher）<br/>r4 的資料（含本人錄音）"]
    V3 -. "計畫中（#74）" .-> V3T["large-v3 teacher<br/>r3.2 配方，無本人聲音"]
    V3 -. "視 #74 結果" .-> V3TU["large-v3 teacher<br/>r4 的資料（含本人錄音）"]

    R5T -. "自動標註真人語音（#70 M1）" .-> ZS["串流 Zipformer 學生（#70）<br/>從頭訓練，約 35M 參數"]

    classDef live fill:#d9f2d9,stroke:#2e7d32
    classDef plan fill:#fff4d6,stroke:#b7791f,stroke-dasharray: 4 3
    class R4 live
    class V3T,V3TU,ZS plan
```

綠色是目前日常聽寫使用的模型；虛線框是計畫中或進行中的模型。

## 每個模型

| 模型 | 基底 | decoder | 訓練資料 | 本人聲音 | 狀態與發佈 |
|---|---|---|---|---|---|
| pilot / r1、r2 | large-v3-turbo | 4 | BreezyVoice 合成語音＋NTUML2021（r2 起格式修正） | 無 | 已淘汰 |
| r3、r3.1 | large-v3-turbo | 4 | 合成（synth4）＋Common Voice zh-TW train＋NTUML2021；r3.1 修標註 | 無 | 已淘汰 |
| **r3.2** | large-v3-turbo | 4 | r3.1 的資料＋prompt conditioning（約 50% 樣本帶 hotwords／前文） | 無 | 公開：GitHub `models-whisper-turbo-zhtw-r3.2`、HF tag `r3.2` |
| **r4** | large-v3-turbo | 4 | r3.2 配方＋本人標註錄音 312 段（39.5 分鐘）×4 | **有** | **日常聽寫使用中**；公開：GitHub `models-whisper-turbo-zhtw-r4`、HF tag `r4` |
| **r5t**（teacher） | Breeze-ASR-25 | 32 | 與 r4 相同的資料 | **有** | 本機 profile `breeze-asr25-r5t`（未啟用）；未公開；#70 目前的 teacher |
| large-v3 teacher | large-v3 | 32 | r3.2 配方 | 無 | 計畫中（#74），由維護者在 Colab 實測；可公開 |
| large-v3 teacher（含本人） | large-v3 | 32 | r4 的資料 | 有 | 視 #74 結果 |
| 串流 Zipformer M0 | 無（從頭訓練） | transducer | 合成 28 h＋NTUML 10.8 h＋CV zh-TW 6.5 h | 無 | 訓練中（V100，#70 M0） |

所有基底都不是中國製的權重（OpenAI：美國，MIT；MediaTek：台灣，Apache-2.0）。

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
