# 點子：用 Breeze 的配方，在 v3 家族（優先 turbo）上重新訓練一顆

**狀態：2026-09-29 跑過一次試點，路線 A（直接微調 turbo），結果不值得使用。** 完整結果、失敗原因與下一輪要先修的事，都在 [`PLAN-breeze-turbo-pilot.md`](PLAN-breeze-turbo-pilot.md) 的「Morning report」。一句話：流程已經打通，但訓練資料有逐字空格的問題、合成資料只有 1.78 小時；在有 prompt 的實際使用條件下，辨識率比 turbo 差 2.4 個百分點。

**2026-09-30 第二輪之後的關鍵發現**：合成資料加到 14 小時仍然沒有贏過 turbo，原因是**兩輪的資料幾乎都是同一個人的聲音**。聲紋分析證實：NTUML2021 有 98% 是同一位授課老師；30 個 TTS 參考音檔 100% 是同一個聲音，而且就是那位老師（這 30 個是隨機挑的片段，不是 30 位講者）。**下一輪要增加的是講者數量，不是小時數**：TTS 參考音檔改用 Common Voice zh-TW，每位講者挑一段；真人資料也加入多人的資料集。

## 起點

`MediaTek-Research/Breeze-ASR-25` 針對台灣華語與中英夾雜做了最佳化，但它是從 **whisper-large-v2** 微調出來的。v2 和 v3 在架構上幾乎相同，真正的差距在訓練資料：

| | 訓練資料 | 架構差異 |
|---|---|---|
| large-v2 | 68 萬小時（跟初版 large 同一批，只是訓練輪數多 2.5 倍） | — |
| large-v3 | 約 500 萬小時：100 萬小時弱標註，加上 400 萬小時**由 v2 產生的偽標註** | Mel 頻帶 80 → 128；多一個 `<|yue|>` token |

輸入的 Mel 頻帶數不同，第一層的權重形狀也就不同，所以 **v2 的微調權重不能直接搬到 v3，必須從頭重新訓練。**

## 目標應該是 turbo，不是完整的 large-v3

2026-09-29 查證：**不存在任何 Breeze 的 turbo 版或蒸餾版**。HF 上搜尋 `breeze turbo`、`Breeze-ASR-25 turbo`、`breeze distil` 都沒有結果。**OpenAI 也從來沒有出過 v2 的 turbo**，官方的 large 系列只有 `large`、`large-v2`、`large-v3`、`large-v3-turbo`。

Breeze 慢的原因不在 v2 和 v3 的差異，而在 decoder 深度：Breeze 是 32 層，turbo 只有 4 層。兩者都用 faster-whisper CT2 fp16 跑同一段 15 秒錄音，Breeze 0.52 秒，turbo 0.28 秒。

所以最有價值的產出是 **「Breeze-turbo」**：以 `large-v3-turbo` 為基底，套用 Breeze 的 TTS 合成資料配方。這樣同時拿到 v3 的資料底子、Breeze 的台灣華語特化，以及 turbo 的速度與大小。這也讓硬體需求變輕：turbo 只有 8.1 億參數，LoRA 單張 V100 就夠。

社群已經有直接在 turbo 上做的 zh-TW 微調（例如 `JacobLinCool/whisper-large-v3-turbo-common_voice_16_1-zh-TW-*`），但下載量只有個位數到十幾，只用 CommonVoice 訓練，跟 NOTES 裡已否決的 `shooding` / `asadfgglie` 屬於同一類，不能當作現成的替代品。

## 兩條路：直接微調 turbo，還是先微調 v3 再自己砍 decoder

turbo 的模型卡原文：「large-v3-turbo 是**先把 large-v3 剪枝**（decoder 從 32 層砍到 4 層）**再微調**的版本，除此之外跟 large-v3 完全相同。」模型卡**沒有說**砍層之後補回能力用了多少資料，但可以確定是 OpenAI 等級的資料量。

| | **A：直接微調 v3-turbo** | **B：先微調完整 v3，再自己砍 decoder** |
|---|---|---|
| 步驟 | 一次微調 | 微調 15.5 億參數 → 砍掉 28 層 → 再訓練一次把能力補回來 |
| 砍層後的復原 | OpenAI 已經用它的大量資料做完了 | 得自己做，而手上只有約 1 萬小時的合成資料 |
| 硬體（V100） | LoRA 單張就夠 | 第一步就很吃力（全參數要 CPU offload） |
| 台灣華語能學進多少 | 受限於 4 層 decoder 的容量 | 32 層的大模型先學透，理論上限較高 |
| 主要風險 | decoder 容量不夠，學不好台灣用語 | 用小資料修復被砍的 decoder，通用能力（英文、其他語言）可能大幅退步 |

- **砍層後的復原訓練是整件事最貴的一步。** 走 A，OpenAI 已經替你做完了；走 B，1 萬小時的合成資料很可能不足以修復一個被砍掉 28 層的 decoder。結果可能是台灣華語變好，但中英夾雜這些通用能力反而受損，而這對這個使用者偏偏很重要。
- **B 的上限較高，但前提是用蒸餾，不是砍完直接微調。** 做法是讓 4 層的學生模型去模仿 32 層老師模型的輸出，而不只是學標準答案（distil-whisper 就是這個思路）。這本身就是一個研究專案。
- **A 真正的疑慮是 decoder 容量。** 大致來說，encoder 負責聲學（口音、發音），decoder 負責語言（用詞、標點、中英切換）。A 也可以同時微調 encoder，所以口音方面的適應不受 decoder 容量限制；受限的是台灣用語這類語言知識。

**決定：先走 A。** 便宜、快、結果可以直接量。只有在 A 的效果停滯，**而且確定瓶頸在 decoder 容量**時，才考慮 B，而且要用蒸餾的方式做。

## 原本的設想

仿照 OpenAI 從 v2 做出 v3 的方式：拿 Breeze 當老師，替沒有標註的台灣口語音訊產生偽標註，再用這批資料訓練 v3 或 turbo。

## 查證後改變了計畫的事實

**Breeze-ASR-25 最主要的訓練資料 ODC Synth（1 萬小時）是用 TTS 合成的。** 做法是把 FineWeb2 的中文文字（ODC 授權）丟進聯發科自己的 TTS 模型 `MediaTek-Research/BreezyVoice`（Apache-2.0）來生成語音。

- **文字本身就是標籤**，所以根本不需要偽標註。
- 也就**沒有「老師的錯誤傳給學生」的問題**。這點很重要：2026-09-29 實測時，Breeze 會丟掉標點，還把 GitLab 聽成 GitHub，拿它的輸出當標籤，學生就會把這些錯誤學進去。
- ODC Synth 本身**沒有公開**。MediaTek-Research 名下只有 `TCEval-v2`、`T-RAG`、`formosaspeech`、`TASTE-Dump` 這幾個資料集。但兩個原料都是公開的，所以**配方可以重現**。
- 論文：arXiv 2506.11130，〈A Self-Refining Framework for Enhancing ASR Using TTS-Synthesized Data〉。

## 為什麼聯發科沒有從 v3 出發（讀論文後的理解）

論文**沒有明說**，但從它的定位看得出選 v2 是刻意的：**v3 在論文裡是對手，不是備選的基底。** 論文把 v3 當成「v2 ＋ 偽標註蒸餾」這種方法的代表（論文估計 v3 看過約 22 萬小時的華語），拿自己的「v2 ＋ TTS 合成」（約 1 萬小時）來比，結論是效果相當或更好、資料量少了至少 10 倍。兩邊都從 v2 出發，才是公平的配方對照；從 v3 出發就分不清進步是來自配方，還是來自 v3 的底子。

所以「**v3 ＋ 這套配方**」論文**沒有做過**，這是一個懸而未決的問題，也就是這個點子要回答的問題。

**反對這個點子的理由也在同一張表裡**：v3 在台灣華語上幾乎沒比 v2 好（Formosa-General 11.45 → 11.46、FormosaSpeech 22.34 → 21.22）。如果 v3 的額外資料對台灣華語本來就沒幫助，從 v3 出發的起點就不會高多少。要做的話，先在小規模上驗證這一點，別一開始就投入大規模合成。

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
