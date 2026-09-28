# 點子：用 Breeze 的配方，在 large-v3 上重新訓練一顆

**狀態：還沒動工。** 2026-09-29 先寫下來，只記錄想法，還沒有要做。之後重提時從這裡接著做，查過的東西不必再查一次。

## 起點

`MediaTek-Research/Breeze-ASR-25` 針對台灣華語與中英夾雜做了最佳化，但它是從 **whisper-large-v2** 微調出來的。v2 和 v3 在架構上幾乎相同，真正的差距在訓練資料：

| | 訓練資料 | 架構差異 |
|---|---|---|
| large-v2 | 68 萬小時（跟初版 large 同一批，只是訓練輪數多 2.5 倍） | — |
| large-v3 | 約 500 萬小時：100 萬小時弱標註，加上 400 萬小時**由 v2 產生的偽標註** | Mel 頻帶 80 → 128；多一個 `<|yue|>` token |

輸入的 Mel 頻帶數不同，第一層的權重形狀也就不同，所以 **v2 的微調權重不能直接搬到 v3，必須從頭重新訓練。**

## 原本的設想

仿照 OpenAI 從 v2 做出 v3 的方式：拿 Breeze 當老師，替沒有標註的台灣口語音訊產生偽標註，再用這批資料訓練 v3 或 turbo。

## 查證後改變了計畫的事實

**Breeze-ASR-25 最主要的訓練資料 ODC Synth（1 萬小時）是用 TTS 合成的。** 做法是把 FineWeb2 的中文文字（ODC 授權）丟進聯發科自己的 TTS 模型 `MediaTek-Research/BreezyVoice`（Apache-2.0）來生成語音。

- **文字本身就是標籤**，所以根本不需要偽標註。
- 也就**沒有「老師的錯誤傳給學生」的問題**。這點很重要：2026-09-29 實測時，Breeze 會丟掉標點，還把 GitLab 聽成 GitHub，拿它的輸出當標籤，學生就會把這些錯誤學進去。
- ODC Synth 本身**沒有公開**。MediaTek-Research 名下只有 `TCEval-v2`、`T-RAG`、`formosaspeech`、`TASTE-Dump` 這幾個資料集。但兩個原料都是公開的，所以**配方可以重現**。
- 論文：arXiv 2506.11130，〈A Self-Refining Framework for Enhancing ASR Using TTS-Synthesized Data〉。

## 硬體

`gpu-host` 這臺是 **2 張 Tesla V100-PCIE-16GB**，兩張之間沒有 NVLink。

以下是估算，**沒有實測過**。估法是混合精度 AdamW，每個參數約 16 bytes，再加上 activation：

| 作法 | 單張 16 GB | 兩張 |
|---|---|---|
| LoRA 微調 large-v3 | 可行，約 8–12 GB（配合 gradient checkpointing） | — |
| 全參數微調 turbo（8.1 億參數） | 放不下 | 用 DeepSpeed ZeRO-2 分散後勉強可行 |
| 全參數微調 large-v3（15.5 億參數） | 放不下 | 要把 optimizer 狀態卸載到 CPU，會很慢 |

V100 的限制：**不支援 bf16**，只能用 fp16 加 loss scaling；**不支援 FlashAttention-2**。

## 真正的成本

不在標註，而在**資料生成**：

- 用 BreezyVoice 合成數千小時語音要花的 GPU 時數。它的 VRAM 用量和速度都還沒量過。
- 從 FineWeb2 挑選並清洗中文文字。

## 若要重提，下一步

1. 在 V100 上量 BreezyVoice 的 VRAM 用量與即時率（real-time factor）。
2. 由此推算合成 1 萬小時需要幾天。
3. 先小規模試訓：合成約 100 小時的資料，做一次 LoRA 微調。
4. 用 `recordings/` 裡的真實口述，跟 turbo 和 Breeze 做 A/B 比較。
