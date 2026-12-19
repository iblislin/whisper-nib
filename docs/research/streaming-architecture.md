<!-- Copyright 2026 Iblis Lin <iblis@apache.org> -->
<!-- SPDX-License-Identifier: Apache-2.0 -->

# 網路架構圖：Whisper turbo、blockcausal1（#71）與 CTC head（#72）

三張圖用同一套畫法：一個方塊是一層或一組運算，`×N` 表示同樣的層疊 N 次，
右邊的註記是形狀（時間長度 × 維度）。數字來自 large-v3-turbo 的設定檔，以及
`tools/streaming-c`、`tools/streaming-d` 的程式；**粗體**是串流版本和原版不同的地方。

## 1. 原版 Whisper large-v3-turbo（r6 也是這個架構）

```mermaid
flowchart TB
    A["聲音 16 kHz，最長 30 s"] --> B["log-mel 頻譜 128 bins<br/>3000 frames（每 10 ms 一格）"]
    B --> C["Conv1d k=3 + GELU"]
    C --> D["Conv1d k=3, stride 2 + GELU<br/>1500 × 1280（每 20 ms 一格）"]
    D --> E["+ 正弦位置編碼"]
    E --> F
    subgraph ENC["Encoder ×32 層（d=1280，20 heads）"]
        F["LayerNorm → Self-Attention<br/>每一格都看得到整段 30 s"] --> G["+ residual"]
        G --> H["LayerNorm → MLP 1280→5120→1280，GELU"] --> I["+ residual"]
    end
    I --> J["LayerNorm → 聲音特徵 1500 × 1280"]

    T["已輸出的 tokens"] --> U["token embedding + 學習的位置編碼"]
    U --> V
    subgraph DEC["Decoder ×4 層（turbo 從 32 層減到 4 層）"]
        V["LayerNorm → Masked Self-Attention<br/>只看前面的 token"] --> W["+ residual"]
        W --> X["LayerNorm → Cross-Attention<br/>Q 來自 token，K/V 來自聲音特徵"] --> Y["+ residual"]
        Y --> Z["LayerNorm → MLP"] --> Z2["+ residual"]
    end
    J -.->|K/V| X
    Z2 --> O["LayerNorm → 乘上 token embedding 的轉置<br/>51866 個 token 的機率"]
    O -->|"選出下一個 token，再送回去"| T
```

- encoder 一次吃完整段（補到 30 s），所以只能在錄完以後跑。
- decoder 一個 token 接一個 token 產生（自迴歸），每個 token 都要跑一次 4 層 decoder。

## 2. blockcausal1（#71 方案 C）

權重的形狀和原版完全相同，只微調了 encoder；差別在**怎麼跑**。

```mermaid
flowchart TB
    A["麥克風，每 2 s 一個 block"] --> B["log-mel + 兩層 Conv1d<br/>每個 block 100 frames × 1280"]
    B --> E
    subgraph ENC["Encoder ×32 層（同原版的層）"]
        E["<b>Block-causal Self-Attention</b><br/>一格只看自己的 block 和之前的 blocks<br/>之前 blocks 的結果存在 cache，不重算"] --> F["MLP + residual"]
    end
    L["<b>look-ahead 2 s + 1 s 靜音</b><br/>只為 decoder 多編碼，用完丟掉"] --> E
    F --> J["聲音特徵：已完成的 blocks + look-ahead"]
    J -.->|K/V| DEC["Decoder ×4 層（同原版）<br/><b>每 2 s 重新解碼一次還沒定稿的文字</b>"]
    DEC --> LA["<b>local agreement</b><br/>前後兩次一樣的開頭 → 定稿（黑字）<br/>其餘 → 灰字"]
```

- 每一步要做三件事：編碼新的 block、編碼 look-ahead 加靜音、**重新跑 decoder**。
  在 GTX 1650 上一步約 1.2–1.5 s，其中 decoder 與 look-ahead 各約三分之一。

## 3. CTC head（#72 方案 D）與兩段式（U2）

encoder 和 blockcausal1 **共用、凍結不訓練**；只多一個小的 CTC head（約 60 MB）。

```mermaid
flowchart TB
    A["麥克風，每 2 s 一個 block"] --> B["log-mel + Conv1d"]
    B --> ENC["blockcausal1 encoder ×32 層<br/>（凍結；只編碼新的 block，不需要 look-ahead）"]
    ENC --> N["LayerNorm(1280) → Linear 1280→512"]
    N --> H
    subgraph HEAD["<b>CTC head ×4 層（d=512，8 heads，block-causal）</b>"]
        H["LayerNorm → Self-Attention"] --> H2["+ residual"]
        H2 --> H3["LayerNorm → MLP 512→2048→512，GELU"] --> H4["+ residual"]
    end
    H4 --> P["LayerNorm → Linear 512→3506<br/>3505 個單位（中文字 + 英文 subword）+ blank"]
    P --> G["<b>CTC greedy</b>：每一格（20 ms）各自選一個單位<br/>合併相同、去掉 blank → 灰字<br/>一步只跑一次，不重複解碼"]
    ENC -.->|"兩段式（U2）才有：每段結束時"| D2["Decoder ×4 層解碼一次 → 定稿"]
```

- **CTC-only 預覽**：只有上半部（encoder + head），不載入 decoder；最後貼上的文字
  照常由主模型（r6）產生。
- **兩段式（U2）**：錄音中同 CTC-only，每段結束時再用 decoder 解碼一次，得到準確的定稿。
- CTC 的每一格是各自判斷的（條件獨立），沒有 decoder 那種看前後文決定寫不寫的能力，
  所以贅字、說到一半重來比較容易照實出現在灰字裡。

## 三者比較

| | 原版（r6） | blockcausal1 | CTC-only 預覽 | 兩段式（U2） |
|---|---|---|---|---|
| encoder attention | 整段 | block-causal | block-causal（共用 blockcausal1） | 同左 |
| 錄音中每步跑什麼 | 不跑 | 新 block + look-ahead + decoder 重新解碼 | 新 block + CTC head | 同 CTC-only |
| 最後文字由誰產生 | decoder | decoder（local agreement） | 主模型 r6 | 每段結束時 decoder 一次 |
| GTX 1650 每步 p90 | — | 1.37–1.49 s | 量測中（#72） | 0.435 s |
