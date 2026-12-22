<!-- Copyright 2026 Iblis Lin <iblis@apache.org> -->
<!-- SPDX-License-Identifier: Apache-2.0 -->

# #189：whisper.cpp 裡 r6 ＋ 可開關的 r6-blockcausal1 adapter

狀態：**完成，決定已做**（2026-12-20）。接續 M3（`streaming-whispercpp-m3.md`，#170）：0.4.0 的串流模型是 r6 加一個可以
開關的 LoRA adapter（r6-blockcausal1）。錄音時 adapter 開著，encoder 逐塊算、給預覽；放開按鍵後 adapter 關掉、用 r6 把整段
重算一次，最後的文字就是 r6 的輸出。範圍外：接進 app（M4）、精度規則的程式（§5）、Metal。

**命名**（`model-lineage.md`）：`r6-blockcausal1` 是從 r6 出發訓練的 adapter；`blockcausal1`（沒有 r6- 前綴）是從原版 turbo
出發的另一個、較舊的模型（備案）。兩者不要混用，也不縮寫。

**來源標記**：[M] = 本文的量測；[S] = 讀程式碼得到的事實；[G] = **推測**，沒有量過。

## TL;DR

- **決定**（維護者，2026-12-20）：方案 A ＝ 一個 r6 模型檔＋一個可開關的 r6-blockcausal1 adapter（47 MB）。~~預設精度 f16；
  顯示卡 4 GB 以下用 q8_0。~~（2026-12-20 稍後改為**所有人預設 q8_0、f16 手動**，見 §5 與 #208）方案 A 的理由是品質優先：最後的文字必須等於 r6 的輸出，而不是 block-causal encoder 的輸出。
- **最後文字等於 r6**：adapter 關掉時，fork 的離線 pass 與原版 whisper.cpp v1.9.6 的 `whisper_full` 在 CV300 與聽寫集 50 段
  上，Vulkan／CUDA × f16／q8_0 四種組合都 **token 逐字相同**（見 §3.1）[M]。
- **代價在預覽與放開後的等待**：adapter 讓 block encoder 每步變慢（GTX 1650 的 block 中位數 311 → 362 ms，+16 %；工作站
  Vulkan +30 %、CUDA +20 %），放開後還要多等 r6 重算（GTX 1650 中位數約 2.0–2.3 s）[M]。
- **GTX 1650（4 GB，Vulkan）每步 p90**：f16 **499 ms**、q8_0 **524 ms**（M3b 沒有 adapter 的合併模型是 428／476 ms）。f16 剛好
  在 0.5 s 以內（差 1 ms），q8_0 超過 24 ms [M]。
- **記憶體是 4 GB 用 q8_0 的原因**：整張卡的峰值 f16 3.44–3.52 GiB（總共 4 GiB，其中桌面本來就用掉約 1.06 GiB）、q8_0
  2.69–2.76 GiB；兩個模型各一份的作法（arm c）f16 在 4 GB 卡上**配置失敗**（OOM）[M]。
- **還沒有的**（本分支當時）：app 端依顯示卡記憶體選 f16 或 q8_0 的程式（見 §5）；把引擎接進 app（M4）。前者因規則改變不做了，
  後者在 #208 完成。

## 背景：LoRA adapter 與 block causal（先讀這一節）

這一節不編號，免得其他章節的交叉引用（§3.1、§4.x、§5）跟著改。後面的 a／b／c 三種作法都用這裡的詞。

### adapter 是什麼、LoRA 是什麼

**adapter** 是「放在已訓練好的模型旁邊、另外訓練的一小組參數」：原模型的權重**凍結（frozen）**，完全不動；只有這組新參數
學習新的行為。**LoRA**（Low-Rank Adaptation，低秩適應）是 adapter 的一種寫法：對一個線性層 `y = W·x`，不去改 `W`，而是旁邊
加一條低秩（low-rank）的分支，

```
y = W·x + B·(A·x)          A 的形狀 r × d_in，B 的形狀 d_out × r，r（rank，秩）遠小於 d_in 與 d_out
```

一個被套用的矩陣多出 `r × (d_in + d_out)` 個參數（而不是 `d_in × d_out` 個）。縮放係數 `alpha / r` 乘在 `B` 上；本專案
`alpha = 64`、`r = 32`，所以係數是 2，在載入時就併進 `B`（2 的次方，精確，見 §2）。

兩種用法，差別就是這份文件的主題：

- **不合併（可開關）**：`W`、`A`、`B` 分開存。算的時候加上分支就是「adapter 開」，不加就是原模型「adapter 關」。代價是每個被套用的
  線性層多兩個小矩陣乘法。
- **合併**：預先算好 `W' = W + B·A`，之後只有一個矩陣、沒有額外計算，但**關不掉**：`W` 已經被改掉了，原本的 `W` 要另外存一份。

### 我們的 adapter 有多大（已驗證）

驗證來源：(1) 訓練與評估用的設定 `tools/streaming-c/r6bc_eval.py` 的 `LORA_CONFIG`：`r=32`、`lora_alpha=64`、
`target_modules = q_proj, k_proj, v_proj, out_proj, fc1, fc2`，只套在 **encoder**；(2) 實際的 GGUF 檔（`wcpp_adapter.py info` 與逐個
張量的形狀）：384 個張量、32 層、每層 12 個，`parameters = 23,592,960`、全部 f16 [M]。

Whisper large-v3-turbo 的 encoder：d = 1280、MLP 1280 → 5120 → 1280、32 層 [S]。每一層：

| 線性層 | `A`（r × d_in） | `B`（d_out × r） | 參數 |
|---|---|---|---|
| q、k、v、out（各一個，共 4 個） | 32 × 1280 | 1280 × 32 | 4 × 32 × (1280 + 1280) ＝ 327,680 |
| fc1（1280 → 5120） | 32 × 1280 | 5120 × 32 | 32 × (1280 + 5120) ＝ 204,800 |
| fc2（5120 → 1280） | 32 × 5120 | 1280 × 32 | 32 × (5120 + 1280) ＝ 204,800 |
| 每層合計 | | | 737,280 |

32 層 × 737,280 ＝ **23,592,960（約 23.6 M）**，與 GGUF 內的張量總數逐位相同。f16 每個 2 bytes ＝ 47,185,920 bytes（45.0 MiB）；
加上檔頭與中繼資料，檔案是 47,217,376 bytes（§2 的「47 MB」）。與量到的相符：載入時的 log 寫 adapter 在裝置上 47.19 MB（GTX 1650，§4.1），＝ 47,185,920 bytes，一個位元組都不差 [M]。對照：整個 encoder 約 635 M 個參數，adapter 約佔 3.7 %
[G：encoder 參數量是依 d、層數估的，沒有在這個專案裡量]。decoder 沒有任何 LoRA（`adapter.pt` 只有 encoder 的張量）。

### 為什麼需要它：block causal mask 與 r6

- **block causal**（沒有通用的中文譯名，保留英文）是 encoder self-attention 的 **attention mask**：音訊每 2 s 一個 block（100 個
  frame，每個 frame 20 ms），每個 block 的 frame 只看得到**自己的 block 與之前的 blocks**，看不到未來。這樣新的 block 進來時，
  之前 blocks 的 key／value 可以快取、不必重算，才有辦法邊錄邊編碼。（decoder 另外要看一小段 look-ahead，那段只為 decoder 多編碼、
  用完就丟，不保留；見 `streaming-whispercpp-m2.md`。）
- **r6 是用整段雙向（bidirectional）的 attention 訓練的**：每個 frame 看得到整段 30 s。直接把 mask 套在 r6 上，encoder 的輸出會跟 r6 的
  decoder 習慣讀的不一樣，預期品質會下降。本文沒有量「r6 只加 mask、不訓練」的 CER [G]，所以這是訓練的動機，不是本文的量測結果。
- **adapter 就是在這個 mask 之下訓練的**：encoder 的權重 `W` 凍結，只訓練 `A`、`B`，讓 encoder 在 block causal 的限制下，輸出盡量接近
  r6 的 decoder 預期的特徵。**decoder 是 r6 的、完全不動**；它透過 cross-attention 讀 encoder 的輸出，所以只要 encoder 的輸出夠接近，
  decoder 不必改。

### 資料流與兩個狀態

下圖是同一條路徑，兩個狀態只差「mask」與「adapter 分支」是否啟用（兩者**一起**切換）：

```mermaid
flowchart TB
    A["聲音<br/>log-mel ＋ 兩層 Conv1d"] --> ENC
    subgraph ENC["Encoder × 32 層（r6 的權重 W，凍結）"]
        direction TB
        X["每層的 q／k／v／out／fc1／fc2 線性層的輸入 x"]
        X --> W["W · x<br/>（r6 原本的計算）"]
        X --> BA["B · (A · x)<br/>adapter 分支，rank 32"]
        W --> S(("＋"))
        BA -- "adapter 開時才加" --> S
        MK["self-attention 的 mask<br/>block causal ／ 整段雙向"] -.-> X
    end
    S --> F["聲音特徵"]
    F -- "cross-attention 讀取" --> D["Decoder × 4 層<br/>r6 的，完全不動"]
    D --> T["文字"]
    classDef live fill:#d9f2d9,stroke:#2e7d32
    classDef wip fill:#dbe7ff,stroke:#2f5bd3
    classDef old fill:#eeeeee,stroke:#9e9e9e
    class W,D live
    class BA,MK wip
```

圖例：綠色是 r6 原本的、不動的部分（encoder 的 `W`、decoder）；藍色是 adapter 與 mask，兩者一起開、一起關。

| 狀態 | attention mask | adapter 分支 | 等於哪個模型 | 輸出 |
|---|---|---|---|---|
| **錄音中**（串流） | block causal（2 s 一塊，只看自己與之前） | **開** | r6-blockcausal1 | 預覽文字（會隨後面的聲音改變） |
| **放開按鍵之後**（離線重算） | 整段雙向 | **關** | r6 | 最後文字（與 r6 逐 token 相同，§3.1） |

```mermaid
flowchart LR
    R["錄音中"] -->|"block causal ＋ adapter 開<br/>＝ r6-blockcausal1"| P["預覽文字"]
    P -->|"放開按鍵"| Q["整段雙向 ＋ adapter 關<br/>＝ r6"]
    Q --> Z["最後文字"]
```

為什麼 mask 與 adapter 一起切：adapter 是在 block causal 之下訓練的，只在那個 mask 底下才有意義；在整段雙向的 r6 上單獨打開它，
等於給 r6 一個它沒學過的修正 [G]。實作上也是同一條路：adapter 只在串流的 block encoder 裡（§2），`whisper_encode`／`whisper_full`
走的整段雙向路徑看不到它 [S]。

### a／b／c 三種作法，用這幾個詞說

| | `W`（encoder 權重） | 串流時 | 放開後 | 模型檔 |
|---|---|---|---|---|
| **a：可開關** | r6 的 `W`，只存一份 | mask ＋ 分支 `B·(A·x)` 開 | mask 拿掉、分支關，`W` 就是 r6 | r6 ＋ 47 MB adapter |
| **b：合併** | `W' = W + B·A`（r6-blockcausal1 的 encoder） | mask ＋ `W'`，沒有分支 | 沒有「r6 的 `W`」可以回去，只能用串流自己的最後一步 | 1 個合併後的模型 |
| **c：合併 ＋ 另一份 r6** | 串流用 `W'`，最後再載入 r6 的 `W` | mask ＋ `W'` | 用第二個模型 r6 整段雙向重算 | 2 個完整模型（記憶體加倍） |

a 用一份 `W` 加上一個可以關掉的分支，同時得到 b 的單一模型檔（接近）與 c 的「最後文字等於 r6」；b 沒有 r6 的 `W` 可以回去，
c 要付兩份模型的記憶體（§4.3）。

## 1. 決定與理由

三種作法（量測時的代號）：

| | a：r6 ＋ 執行期 adapter | b：合併後的模型 | c：合併後的串流模型 ＋ r6 另一份 |
|---|---|---|---|
| 串流預覽用的 encoder | r6 加 adapter（開） | 合併了 adapter 的 r6-blockcausal1 | 同 b |
| 放開後最後文字 | adapter 關掉，**r6 重算＝r6** | 串流自己的最後一步（adapter 效果在內） | r6 重算＝r6 |
| 模型檔 | **1 個 r6** ＋ 47 MB adapter | 1 個（合併後） | 2 個完整模型 |
| 最後文字 vs r6 | **逐字相同** | 不保證相同 | 逐字相同 |
| 放開後多等 | 離線重算 | 幾乎沒有 | 離線重算 |
| 4 GB 卡 f16 | 可以跑（峰值 3.5 GiB） | 可以跑 | **配置失敗** |

為什麼選 a：

1. **品質優先，最後文字等於 r6**。b 的最後文字是 block-causal encoder 的輸出，與 r6 的整段雙向輸出不同；Vulkan 上 300 段 CV
   與 50 段聽寫集配對比較，r6 重算（A）比串流最後一步（B）CER 低 0.08（CV300：5.25 對 5.33，24 段不同）與 0.57 個百分點（聽寫集：
   3.40 對 3.97，18 段不同）；兩者的 95 % 區間都包含 0（[−0.51, +0.71]、[−0.52, +1.80]），所以不是顯著的差，但方向一致、
   聽寫集的差最大 [M]。把「不比 r6 差」做成保證（逐字相同）比做成統計上沒有差別更容易驗收與說明。
2. **一份模型檔**。c 也能保證最後文字等於 r6，但要載入兩個完整模型；GTX 1650 的 f16 配置不出來（§4.3）。a 只多 47 MB。
3. **關掉就是 r6**。adapter 只作用在串流的 block encoder；`whisper_encode`／`whisper_full` 看不到它 [S]，所以離線路徑與原版
   whisper.cpp 沒有差別，也不需要為它維護另一條 decoder 路徑。

a 的代價：每步多一個 LoRA 乘法（§4.1、§4.4），以及放開後多等一次 r6 的整段 encoder（§4.2）。

## 2. 實作

fork：branch `block-causal-189`，在 `block-causal-m3b`（M3b，10 個 patch）之上加 3 個 commit，合計 13 個 patch
（`packaging/whisper.cpp/patches/0011`–`0013`）[S]。

- **執行期 LoRA，只在 block encoder**：`x → W x + b + B(A x)`，套在每一層的 q／k／v／out／mlp.0／mlp.2（32 層，共 192 個
  線性層，rank 32）。alpha／rank ＝ 2 在載入時併進 B（2 的次方，精確）。block 的 compute buffer 18.3 → 25.5 MB；adapter
  在裝置上 47.2 MB。adapter 只有 encoder 的 LoRA（`adapter.pt` 有 384 個張量、沒有 decoder LoRA），所以 decoder 完全不變 [S]。
- **GGUF adapter**：47,217,376 bytes，由 `tools/streaming-d/wcpp_adapter.py`（不依賴 `gguf` 套件）從 `adapter.pt` 轉出。內含
  rank／alpha、block 100 frame 與 look-ahead 100 frame（與訓練設定相同）、適用的 ggml 檔的指紋與 sha256。
- **指紋**：encoder 第 0 層與第 31 層 query 權重的存放位元組做 FNV-1a 64。r6 是 LoRA 合併後的微調，layer norm、bias、卷積與位置編碼
  和原版 turbo 逐位元相同，只有 2 維權重不同，而且每個量化格式的存放位元組都不一樣，所以一個 adapter 檔帶每個發佈檔各一個指紋
  （f16、q8_0）。載入到別的底模（例如原版 turbo 為底的 blockcausal1）會被拒絕，訊息是 "made for another base model" [M]。
- **API v3**（`whisper-stream.h`）：`whisper_stream_adapter_load`／`whisper_stream_adapter_free`、`whisper_stream_set_adapter`
  （只能在一段的開頭切換）、錯誤碼 `ERR_ADAPTER`（−7）。`whisper-stream-decode --adapter … --api-test`：
  `{"api_test": "PASS", "checks": 61, "failed": 0}`，工作站（Vulkan、r6 f16）與 GTX 1650 都是 61/61 [M]。
- **範例程式**：`whisper-stream-decode` 加 `--adapter`、`--offline`（同一個 context 上、放開後用 `whisper_full` 重算，參數與 app
  相同：beam 5、best-of 5、zh、含時間戳）、`--overlap`（放開時就開始離線 pass，與串流最後一步重疊）、`--offline-model`
  （arm c 的第二個模型）。
- **合併模型（arm b、c 用）**：r6 的 HF 資料夾 ＋ 合併後的 encoder state dict → `convert-h5-to-ggml.py` → f16，再用 fork 的
  `whisper-quantize` 得 q8_0。與 r6 f16 相比，正好 192 個被 adapter 改到的 encoder 權重不同、decoder 相同；同一個 quantizer 重現了
  發佈的 r6 q8_0 的 sha256 [M]。

## 3. 正確性

### 3.1 adapter 關掉的離線 pass 與原版 v1.9.6 逐 token 相同

fork：`whisper-stream-decode` 對每個 take 先用 adapter 開著跑完整串流，再在同一個 context 上做 `whisper_full`（參數同 app）。
對照：原版 v1.9.6 的 `whisper_full`（同參數、同模型檔）。集合：CV300 與聽寫集 50 段。

committed 的程式（scale 併進 B 之後）重新跑的結果；每格是 token 逐字相同的 take 數／總數（文字也都相同）[M]：

| 後端 ／ 精度 | CV300 | 聽寫集（50） |
|---|---|---|
| Vulkan f16 | 300/300 | 50/50 |
| Vulkan q8_0 | 300/300 | 50/50 |
| CUDA f16 | 300/300 | 50/50 |
| CUDA q8_0 | 300/300 | 50/50 |

對照組：同一個比較程式，原版 vk f16 對原版 vk q8_0 在 CV300 得 294/300 個 take 的 token 相同、聽寫集 49/50，所以比較程式看得到差異 [M]。

### 3.2 串流（adapter 開）對 PyTorch 參考

參考：app 的 PyTorch 引擎（fp16、CUDA）＋ r6 與合併後的 encoder.pt；357 個 take（CV300、43 段長輸入、14 段串接）。
Vulkan，步驟表（步數、定稿、最後文字）的比較，三項依序為完全相同的步數／定稿相同的步數／最後文字相同的 take 數（總數 1,493／1,493／357）[M]：

| 作法 | 步驟 | 定稿 | 最後文字 |
|---|---|---|---|
| a f16（adapter，committed 的程式） | 1,387 | 1,411 | 346 |
| a q8_0 | 1,305 | 1,336 | 340 |
| b f16（合併模型） | 1,346 | 1,361 | 343 |
| b q8_0 | 1,241 | 1,269 | 336 |
| 對照：M3 的 blockcausal1 Vulkan f16 | 1,290 | | |

最後文字的 CER（s2twp 之後；與 PyTorch 配對 bootstrap 的差，括號是 95 % 區間；括號外是這個作法的 CER 對 PyTorch 的 CER）[M]：

| 集合 | a f16 | a q8_0 | b f16 | b q8_0 |
|---|---|---|---|---|
| CV300 | 5.33 對 5.41，−0.08 [−0.26, +0.00] | 5.37 對 5.41，−0.04 [−0.25, +0.12] | 5.37 對 5.41，−0.04 [−0.25, +0.12] | 5.37 對 5.41，−0.04 [−0.25, +0.12] |
| 長輸入（43） | 6.06 對 6.02，+0.04 [−0.18, +0.31] | 6.15 對 6.02，+0.13 [−0.08, +0.37] | 6.02 對 6.02，+0.00 [−0.13, +0.13] | 5.84 對 6.02，−0.18 [−0.45, +0.04] |
| 串接（14） | 6.38 對 6.29，+0.09 [−0.13, +0.42] | 6.24 對 6.29，−0.05 [−0.18, +0.09] | 6.33 對 6.29，+0.05 [−0.17, +0.29] | 6.29 對 6.29，+0.00 [−0.28, +0.28] |

每個格子的區間都包含 0：C 的串流與 PyTorch 在統計上沒有差別。預覽（畫面上顯示的文字）CER：長輸入 6.5–6.9 %、串接 6.7–6.9 %；
CV300 的預覽 CER 高（26–30 %），因為短片段只有約一個預覽步驟（`streaming-d-ctc.md` §3.2 已指出）。這些是**串流預覽**的數字，
放開後顯示的最後文字是 §3.1 的 r6 輸出。

一個沒有查清楚的現象：合併模型（b）比不合併的 adapter（a）對 PyTorch 少吻合約 40 步（1,346 對 1,387），雖然 PyTorch 參考本身就是
合併後的 encoder。差異在 fp16 雜訊的範圍內，原因沒有查 [G]。

## 4. 速度與記憶體

### 4.1 GTX 1650（4 GB、Vulkan、Windows）

同一個量測時段、27 個 take、WhisperNib 關閉；wsd.exe 是 committed 程式的 Windows 建置；毫秒，中位數／p90 [M]。步驟 ＝ block ＋
decoder。

| 作法 | 步驟 | block | decoder | 切段（block／decoder） | 結束的 block | 卡上增加（整張卡，峰值減開始前） |
|---|---|---|---|---|---|---|
| a f16（r6 ＋ adapter） | **442 / 499** | 362 / 385 | 81 / 113 | 689 / 70 | 2,939 | 2,156 MiB（峰值 3,240） |
| b f16（合併） | 393 / 428 | 311 / 332 | 82 / 106 | 600 / 71 | 2,577 | 2,085 MiB |
| a q8_0 | **484 / 524** | 406 / 428 | 78 / 101 | 761 / 67 | 3,285 | 1,502 MiB（峰值 2,663） |
| b q8_0 | 438 / 476 | 359 / 379 | 80 / 109 | 699 / 70 | 3,011 | 1,303 MiB |

- adapter 的代價全在 block encoder：f16 +51 ms（311 → 362，+16 %）、q8_0 +47 ms；decoder 不變。較早（還沒有這張卡的數字時）依工作站
  Vulkan 的 +38 % 推算「GTX 1650 每步會多約 100 ms」，實測的比例較小（+16 %、+51 ms），為什麼比工作站小沒有查 [M]。
- b f16 的 393／428 與 M3b 的紀錄（393／432）一致，所以這個時段的量測與先前可比 [M]。
- 步驟的最大值：a f16 有一步 4,219 ms，a q8_0 一步 848 ms。M3b 的紀錄裡 f16 也有第一個 take 第一步的離群值，原因沒有查，
  推測是驅動的 shader 快取在 WhisperNib 重新啟動後失效 [G]；p90 不受影響。
- adapter 載入 47.19 MB、block compute buffer 18.31 → 25.48 MB、block cache 245.76 MB、decoder cache 39.90 MB [M]。
- 卡上增加的量測時 WhisperNib 是關閉的（它自己在卡上約 1.1 GiB，量測前 2,261 MiB、停止後 1,086 MiB），桌面約 1.06 GiB 一直都在
  [M]。

### 4.2 放開之後等多久（GTX 1650）

放開按鍵時錄音長度 5／15／28 s 各 3 個 take（共 9 個），毫秒；等待時間 ＝ 從放開到拿到最後文字。**循序**（seq）沒有直接量
這個欄位，是用「結束那一步的 block ＋ decoder，加上離線重算的時間」估的，假設離線 pass 在串流結束後才開始；**重疊**（overlap）是
程式量到的 `release_ms` [M]。

| 作法 | 5 s：中位數（最大） | 15 s | 28 s |
|---|---|---|---|
| a f16 循序（估） | 5,003（15,151） | 3,711（4,403） | 5,896（7,952） |
| a f16 重疊 | 3,458（3,968） | 3,360（3,570） | 5,068（5,112） |
| a q8_0 循序（估） | 5,129（5,373） | 3,910（3,929） | 5,787（5,821） |
| a q8_0 重疊 | 3,802（4,256） | 3,671（3,704） | 5,349（5,427） |
| c q8_0 循序（估） | 4,249（4,334） | 3,587（3,613） | 5,262（5,329） |

- 離線重算本身（9 個 take 的中位數）：a f16 2,320 ms（最小 1,458、最大 12,278）、a q8_0 2,038 ms、c q8_0 1,867 ms。a f16 的最大值
  是這一輪的第一個 take，推測包含 shader 暖機 [G]。所以放開後多等的 r6 重算中位數約 2 s，加上結束那一步（block ＋ decoder）約 1.8–3.1 s。
- 重疊比循序的估計值少等 0.2–1.5 s（5 s：1.3–1.5 s；15 s：0.2–0.4 s；28 s：0.4–0.8 s），錄音越短差越多；重疊的值是量到的、循序是估的，
  兩者不是同一種量法。GTX 1650 上沒有量重疊是否讓串流最後一步變慢。
- 5 s 比 15 s 慢：結束那一步的 block 長度取決於放開時離 block 邊界多遠（5 s：約 2.9 s，15 s：約 1.8 s）[G]。
- 每格只有 3 個 take，**中位數的誤差沒有估**；表中最大值才是壞的情況。

### 4.3 兩個模型各一份（arm c）在 4 GB 上

- c f16（合併的串流模型 ＋ r6 f16 的離線模型）在 GTX 1650 的循序與重疊**都失敗**，9–11 秒內結束：

  ```
  ggml_gallocr_reserve_n_impl: failed to allocate Vulkan0 buffer of size 97531392
  whisper_sched_graph_init: failed to allocate the compute buffer
  whisper_init_state: failed to init decoder allocator
  cannot start the offline pass
  ```

  失敗前整張卡已到 3,733／3,706 MiB。[M]
- c q8_0 循序可以跑（卡上 +2,464 MiB、峰值 3,469 MiB，每步 413／439 ms），但比 a q8_0 多用約 570 MiB（+1,895）[M]；c q8_0 的重疊沒有量。
- 工作站（沒有記憶體壓力）c f16 的 process 峰值 4.2 GB，a f16 含離線 pass 2.5–3.0 GB [M]。

### 4.4 工作站（RTX 5060 Ti，Vulkan 與 CUDA）

RTX 5060 Ti，同時有其他工作（load average 7–30，所以絕對值會飄，a 與 b 交錯執行、各兩輪取平均）。M2 的 636 s 錄音，281 步；
毫秒，中位數／p90；「process 峰值」是這個程式在 GPU 上的記憶體峰值（含模型）[M]：

| | a：步驟 | b：步驟 | a 的 block ／ b 的 block | decoder（a／b） | block 增加 | process 峰值 a／b |
|---|---|---|---|---|---|---|
| Vulkan f16 | 76 / 92 | 66 / 82 | 43 / 53 ／ 33 / 41 | 32 / 46（兩者相同） | +9.9 ms（+30 %） | 2,642／2,313–2,333 MiB |
| Vulkan q8_0 | 72 / 86 | 61 / 77 | 44 / 53 ／ 35 / 41 | 27 / 37 ／ 26 / 38 | +9.2 ms（+26 %） | 1,801／1,393–1,411 MiB |
| CUDA f16 | 54 / 64 | 49 / 58 | 31 / 34 ／ 26 / 29 | 23 / 33（相同） | +5.0 ms（+20 %） | 2,378／2,326 MiB |
| CUDA q8_0 | 52 / 59 | 45 / 53 | 34 / 36 ／ 27 / 30 | 18 / 25 ／ 17 / 25 | +6.3 ms（+23 %） | 1,662／1,610 MiB |

- adapter 的代價在 block encoder：Vulkan +9–10 ms、CUDA +5–6 ms；decoder 不變。這一輪用 committed 的程式（scale 已併進 B）；較早一輪沒有併 scale 的程式在
  Vulkan 是 +13 ms（+38 %）。併 scale 與不併的 block 時間直接比（Vulkan f16、交錯兩輪）：49／47 ms 對 45／43 ms，所以併是有效的 [M]。
- 整份 `all.tsv`（357 個 take、1,493 步）用 committed 的程式：Vulkan f16 每步 73.7／91.9 ms、CUDA f16 52.4／62.3 ms [M]。
- 步驟都遠小於 0.5 s；GTX 1650（§4.1）才是限制。

放開之後（§4.2 同一組 5／15／28 s 的 9 個 take，毫秒，中位數／p90）[M]：

| | 結束那一步：block | 結束那一步：decoder | 離線重算（循序） | 離線重算（重疊，＝放開後等待） |
|---|---|---|---|---|
| Vulkan f16 | 421 / 458 | 29 / 47 | 275 / 433 | **519 / 830** |
| Vulkan q8_0 | 442 / 478 | 26 / 43 | 261 / 395 | 467 / 781 |
| CUDA f16 | 240 / 269 | 19 / 33 | 245 / 382 | 288 / 429 |
| CUDA q8_0 | 258 / 278 | 16 / 26 | 229 / 315 | 248 / 377 |

工作站上整個放開後的等待在 1 s 以內：循序約是「結束那一步 ＋ 離線重算」（Vulkan f16 約 0.7 s），重疊時量到的值（Vulkan f16 中位數
0.52 s、p90 0.83 s）。重疊時結束那一步的 block 變慢（Vulkan f16 421 → 481 ms，CUDA f16 240 → 342 ms），推測是離線 pass 同時在跑、兩者搶 GPU [G]。
636 s 的長錄音離線重算 12–19 s（Vulkan）、11–17 s（CUDA），這是上限的參考，不是一般的聽寫長度。

### 4.5 整張卡的記憶體（GTX 1650，含離線 pass）

| 作法 | 循序：增加（峰值） | 重疊：增加（峰值） |
|---|---|---|
| a f16 | 2,380 MiB（3,438） | 2,460 MiB（3,518） |
| a q8_0 | 1,895 MiB（2,764） | 1,725 MiB（2,690） |
| c q8_0 | 2,464 MiB（3,469） | 未量 |
| c f16 | 配置失敗 | 配置失敗 |

「開始前」每次不同（869–1,122 MiB），因為桌面的用量會變，所以用「增加」比較，峰值的絕對值只有參考意義。卡總共 4,096 MiB。
[M]

## 5. 精度規則（維護者決定）

**現行規則（2026-12-20 第二輪決定，[#208](https://github.com/iblislin/whisper-nib/issues/208)）：所有人預設 q8_0；f16 要手動選。**
手動選的 f16 在啟動時配置不起來，就自動改用 q8_0，並在「狀態」頁說明原因；q8_0 也失敗才關掉預覽。不依顯示卡記憶體自動選。
規則只在預覽開著時適用。程式見 `whispercpp_preview.py` 與 [`../whispercpp-backend.md`](../whispercpp-backend.md)。

**以下是被取代的原規則，保留作紀錄（同一天稍早）：**

- **預設 f16**：最後文字品質最好；GTX 1650 以外的卡沒有量（記憶體比它多的卡，f16 的餘裕自然比較大，但速度沒有量）。
- **顯示卡記憶體 4 GB 以下用 q8_0**：f16 含離線 pass 在 GTX 1650 的峰值 3.44–3.52 GiB，加上 app 自己、其他程式與桌面就沒有餘裕；q8_0 是
  2.69–2.76 GiB。代價：每步 p90 524 ms 對 499 ms（超過 0.5 s 約 24 ms）、離線重算差不多快，CER 與 f16 的差在雜訊內
  （A：CV300 5.29 對 5.25、聽寫集 3.40 對 3.40）[M]。
- **這個規則在本分支還沒有程式**：搜過 `src/whisperwriter/`（`models.py`、`model_recommendations.yaml`、`whispercpp_backend.py`、
  `whisper_stream_engine.py`），沒有依顯示卡記憶體選 f16 或 q8_0 的程式，也沒有載入 adapter 的程式（app 目前仍是 M3 以前的引擎，
  M4 才接 fork 的串流 API）。要做的是 follow-up，不在這次的範圍。（這一條寫的是 #189 當時的狀態；#208 已加上
  載入 adapter 與上面的現行規則。）

## 6. patch 與重現

- patch：`packaging/whisper.cpp/patches/0001`–`0013`（說明與行數：`packaging/whisper.cpp/README.md`）。在乾淨的 v1.9.6（`96ec4d9`）上
  `git am` 13 個 patch 得到的 tree 與 fork 的 `block-causal-189` 相同（`fe9bd16678ab4f07415ef5a73045abf6df8d33cd`）[M]。
  新增的三個 commit 各自用 `-Wall -Wextra` 在 CPU 建置：0 個警告、0 個錯誤 [M]。
- adapter 轉換：`tools/streaming-d/wcpp_adapter.py convert --adapter adapter.pt --base <f16 的 ggml> --base <q8_0 的 ggml> --out adapter.gguf`；
  測試 `tests/test_wcpp_adapter.py`（11 項，不需要 torch；7 個刻意的 mutation 全部被抓到：ne 順序、指紋順序、對齊填充、k_proj 對應、
  缺張量、layout、rank）。
- 量測：`whisper-stream-decode -m <r6 ggml> --adapter adapter.gguf -L takes.tsv -o out.jsonl [--offline off.jsonl [--overlap]]`；
  不合併的比較用 `-m <合併後的 ggml>`、arm c 再加 `--offline-model <r6 ggml>`。對 PyTorch 的比對用
  `tools/streaming-d/wcpp_decode_ref.py`（同 M3 §7，`--encoder` 給合併後的 encoder.pt）。
- 這一輪的程式用 scale 併進 B（fold）。不併的版本與併的版本在 CPU 上 token 相同（82/82 步），在 Vulkan 上有些步驟不同（159/307 步），對
  PyTorch 的吻合度同一個雜訊程度（1,387 對 1,395 步）。另試了把 q／k／v 的 A 乘法合併：每步只省 1.5 ms、多 16 MB，沒有採用 [M]。

## 7. 沒有量、沒有做

- **只量了一張 4 GB 的卡**（GTX 1650、Vulkan、Windows）。更大或更小的卡、AMD／Intel、macOS（Metal）沒有量。Windows 上沒有跑 CUDA。
- **量測時 WhisperNib 是關閉的**。app 開著時卡上多約 1.1 GiB，4 GB 的卡 f16 是否還放得下**沒有量**；§5 q8_0 的規則是依
  量到的峰值與餘裕決定的。
- 每個作法在 GTX 1650 只跑**一次**（127 步、27 個 take），沒有重複；放開後等待時間每格只有 3 個 take。
- GTX 1650 上沒有量文字品質（只量速度與記憶體）；品質數字都來自工作站（Vulkan 與 CUDA）。
- c f16 在 ≥ 6 GB 的卡上是否可行沒有在真實顯示卡上量（工作站 process 峰值 4.2 GB 是唯一的資料）。c q8_0 的重疊沒有量。
- 沒有用真實麥克風；所有輸入是檔案。串流預覽的畫面行為（閃爍、改字）沒有量。
- app 端：adapter 的載入、按放開鍵後關掉 adapter 並重算、依記憶體選精度，都還沒有接（M4 與 §5 的 follow-up）。
- b（合併模型）與 PyTorch 的吻合度略低於 a，原因沒有查（§3.2）。
- 速度數字在有其他工作的機器上量（工作站 load average 15–30）；GTX 1650 在量測時 GPU 使用率 3–6 %（> 15 % 就不量）。
