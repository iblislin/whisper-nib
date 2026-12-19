# #72 方案 D 第一個小實驗：凍結的 blockcausal1 encoder 加 CTC head

狀態：**量測紀錄**（2026-12-19）。題目來自 #72（方案 D）與 #71 在 2026-12-19 的 ONNX 結果留言；工具在 `tools/streaming-d/`。

**來源標記**：[M] = 本文的量測；[71] = issue #71 留言或 `docs/research/streaming-onnx.md`（`cp-71-onnx` 分支）已發表的數字；[G] = **推測**，沒有量過。

## 要回答的問題（是／否）

在**凍結**的 blockcausal1 encoder（#71 round 1 權重）上接一個輕量的串流 head，能不能讓錄音中的即時文字（預覽）**每一步的計算明顯比重新解碼便宜**，而且 CER **夠格拿來當預覽**？

最便宜的 head 先試：CTC（connectionist temporal classification）head，逐 frame 輸出、不必重新解碼；輸出單位是繁體中文單字加英文 subword（#66 子目標 2）。做法接近 U2-Whisper（arXiv 2506.12154），但 encoder 完全不動。transducer head 這次沒有做（見最後一節）。

## TL;DR

- **答案：是，有條件。** 當預覽用：是；當最後的文字：否。
- **每一步的計算**：本機 GPU（RTX 5060 Ti，PyTorch fp16）錄音中每一步中位數 **0.024 s**，blockcausal1 是 0.109 s（同一批長輸入、前後接著量），約 **1/4.5** [M]。原因：CTC 只需要把新的 2 s block 編碼一次再過一個 1.5 千萬參數的小 head；blockcausal1 每一步還要多編碼 look-ahead 加 1 s 靜音（規則 `pad1-e`），再讓 decoder 從 committed 之後重新產生文字 [M]。
- **GTX 1650 級的卡（估計）**：p90 約 **0.5–0.85 s**，blockcausal1 實測是 1.49 s [71]。依據見 §4.2；這是推算，**沒有在那張卡上量過**，而且 0.5 s 的門檻可能仍然擦邊。
- **準確度**：CTC 預覽的 CER 約 **12–13 %**，blockcausal1 的最後文字約 5.7–6.1 % [M]。畫面上灰字之後被改掉的比例（flicker）**更低**：0.84 % 對 1.27 %（長輸入）[M]。committed 文字從未被收回（兩者都是 0 次）。
- **在短片段上**，blockcausal1 錄音中那一步的灰字常常陷入重複迴圈（畫面上的字 42.7 % 是錯的），CTC 是 9.3 % [M]。
- 字第一次出現在畫面的延遲（中位數）：CTC 1.13 s，blockcausal1 1.00 s；變成 committed：CTC 2.83 s，blockcausal1 3.02 s（只算聲音時間）[M]。
- GPU 使用：訓練約 4.1 GPU 小時（含兩次冒煙測試），沒有超過 8 小時的上限。

## 1. 設定

| 項目 | 內容 |
|---|---|
| encoder | stock large-v3-turbo + round 1 encoder 權重（app 的 `whisper_stream_engine.py` 載入的同一個檔，SHA-256 相同）；**凍結**，fp16，不算梯度 |
| 特徵 | app 自己的 causal log-mel；2 s block、2 s look-ahead。訓練時用遮罩一次算完整段（`ctc_common.encoder_forward`，沿用 `chunk_whisper.py` 的 look-ahead 複本做法），評估時用 app 的 `Blocks` 逐步編碼 |
| head | `probe`：LayerNorm + Linear（linear probe，看凍結的特徵本身帶多少資訊）；`head`：LayerNorm + Linear 1280→512 + 4 層 Transformer + Linear，15.1 M 參數。Transformer 的 attention 是 **block causal**：一個 frame 只看得到自己的 2 s block 與之前的 block，所以已完成的 block 輸出之後不會再變，committed 文字天生不會收回 |
| 輸出單位 | 3,505 個：訓練文字裡出現過的每個字元；英文單字切成 Whisper 自己的 BPE piece（出現至少 2 次的 piece），其餘拆成字母；不含標點（CER 也只算字母與數字） |
| 訓練資料 | 與 round 1 相同：r6 檢查過的混合資料中**去掉維護者本人聲音**的列，72,681 列、68.1 小時（Common Voice 17、Common Voice 25 模型標註、NTUML2021）；接成 2–28 s 的視窗。評估片段的句子一律排除（實際上 0 列被排除：r6 的混合資料本來就不含它們）。沒有合成語音、沒有新下載的語音資料 |
| 訓練 | GPU 訓練機（V100）的 GPU 1，一次一個工作，batch 12 個視窗，AdamW 1e-3，warmup 500 步後 cosine；240 分鐘、9,959 步。兩個 head 共用同一次 encoder 計算 |
| dev | r6 的 Common Voice 17 dev 300 段，逐段 greedy CTC |
| 評估片段 | 與 ONNX 實驗相同的 Common Voice 17 zh-TW test 300 段（cv300，平均 3.75 s）；另外把 cv300 依序接成 12 段 20–28 s 的長輸入（每段之間 0.5 s 靜音），因為短片段幾乎沒有錄音中的步驟 |
| 評估方式 | 照 app 的步驟表：第 k 步讀 need(k) = 2k + 2.03 s 的聲音，最後一步讀整段。blockcausal1 就是 app 的 `Piece.step`（規則 `pad1-e`）；CTC 的 committed = 已完成 block 的 CTC 輸出，灰字（provisional）= 最新 block 的 look-ahead frame（encoder 本來就算了、app 把它丟掉）的 CTC 輸出 |
| 計分 | 只比字母與數字（NFKC、小寫），所有文字（含參考答案）先用 OpenCC `s2twp` 轉換，因為 Whisper 的 decoder 偶爾寫出簡體字，CTC head 寫不出來。不轉換時 blockcausal1 在 cv300 是 7.29 %，與 ONNX 實驗的 PyTorch 數字相同（計分程式的交叉核對）[M] |

## 2. 訓練曲線（dev CER %，greedy）

| 分鐘 | 30 | 61 | 91 | 121 | 151 | 182 | 212 | 240 |
|---|---|---|---|---|---|---|---|---|
| probe | 18.8 | 17.5 | 15.8 | 16.2 | 15.4 | 14.3 | **14.1** | 14.5 |
| head | 18.1 | 15.4 | 14.3 | 13.4 | 12.7 | 11.5 | 11.2 | **11.2** |

最後兩次評估都沒有再降 0.3 點以上，同時也到了 240 分鐘的上限。linear probe 就已經到 14 %，所以凍結的特徵本身帶了大部分的資訊；4 層 head 再多 3 點。

## 3. 準確度、flicker 與延遲

### 3.1 長輸入（12 段，20–28 s）

| | CTC head | CTC probe | blockcausal1（`pad1-e`） |
|---|---|---|---|
| 最後文字 CER | 12.78 % | 13.92 % | **5.66 %** |
| 錄音中畫面上的文字（committed + 灰字）相對參考答案的 CER | 11.61 % | 13.44 % | **6.53 %** |
| 其中 committed 部分 | 11.31 % | 13.01 % | 5.34 % |
| flicker：畫面上的字不在該段自己最後文字裡的比例 | **0.84 %** | 0.69 % | 1.27 % |
| committed 被收回的步數 | 0 | 0 | 0 |
| 字第一次出現的延遲，中位數 / p90 | 1.13 / 2.35 s | 1.18 / 2.40 s | **1.00 / 2.23 s** |
| 字變成 committed 的延遲，中位數 / p90 | **2.83 / 3.87 s** | 2.86 / 3.91 s | 3.02 / 4.33 s |

「畫面上的文字相對參考答案的 CER」：每一步把畫面上的文字和參考答案最吻合的開頭比，錯字數除以畫面上的字數。延遲：每個參考字的說出時間，取它所屬片段的語音範圍（能量偵測）平均分配；只算聲音時間，加上本機每一步的計算時間後，中位數 CTC 多 0.03 s、blockcausal1 多 0.10 s。**這兩種時間參考都不是 ground truth**，只適合拿來比兩種方法。

### 3.2 cv300（300 段短片段）

| | CTC head | CTC probe | blockcausal1 |
|---|---|---|---|
| 最後文字 CER | 12.95 % | 14.58 % | **6.08 %** |
| 錄音中畫面上的文字的 CER（只有長於 4.03 s 的片段有這種步驟） | **9.25 %** | 11.09 % | 42.74 % |
| flicker | **1.78 %** | 1.62 % | 40.86 % |
| 第一段文字出現（語音開始後，中位數） | 3.04 s | 3.04 s | 3.04 s |

blockcausal1 在短片段的錄音中步驟很差，因為 decoder 讀到 look-ahead 加 1 s 靜音之後常常陷入重複（同一句話重複三、四次，`loop_period` 要四次重複才切）；最後一步會修正。第一段文字的時間三者相同，因為兩者都要等到 4.03 s 的第一步或片段結束。

**CTC 的錯誤類型**（看長輸入的輸出）：重複的字（同一個字輸出兩次）、同音或近音字。這正是 CTC 沒有語言模型時的典型錯誤。

### 3.3 和 app 現在的預覽比

app 現有的「錄音時顯示文字」用方案 B 的 M0（串流 Zipformer transducer，CPU）。#71 的表上 M0 在 Common Voice 乾淨片段是 27.4–31.4 % [71]，**但那是另外 50 段、另一種解碼**，不能直接比；這次沒有在 cv300 上跑 M0（這台的環境沒有 sherpa-onnx）。只能說量級上 CTC 預覽（約 13 %）明顯比較好 [G]。

## 4. 每一步的計算

### 4.1 本機（RTX 5060 Ti，PyTorch CUDA fp16，app 的引擎），秒

| | 錄音中每一步 中位數 / p90 | 最後一步 中位數 / p90 |
|---|---|---|
| CTC head，長輸入 | **0.024 / 0.028** | 0.080 / 0.097 |
| blockcausal1，長輸入（與上一列前後接著量） | 0.109 / 0.139 | 0.114 / 0.158 |
| CTC head，cv300 | 0.022 / 0.024 | 0.239 / 0.253 |
| CTC head，cv300，最後一步只編碼到片段結束（`--short-last`） | — | **0.133 / 0.166** |
| blockcausal1，cv300 | 0.156 / 0.317 | 0.325 / 0.492 |

- CTC 錄音中一步的組成（長輸入，中位數）：log-mel 與卷積 0.004 s、encoder 一個 block 0.015 s、head 0.004 s。
- blockcausal1 一步的組成（另一次量測，長輸入，中位數 / p90）：log-mel 0.004、完成的 block 0.016、look-ahead 加 1 s 靜音再編碼一次 0.030 / 0.033、decoder 的 greedy 迴圈 0.041 / 0.073。所以在這張卡上 decoder 只占一步的不到一半；**另一大塊是只為了 decoder 而編碼的 look-ahead**，CTC 也省掉了它。
- 最後一步：app 對短片段會把補到 30 s 的整個視窗都編碼完（ONNX 實驗在 GTX 1650 上量到最後一步 5.3 s [71]）。CTC 只需要編碼到片段結束後一個 block（訓練時就是這樣），300 段的文字完全相同（300/300），encoder 時間 0.232 → 0.054 s [M]。
- GPU 記憶體峰值（allocated）：CTC 2.1–2.3 GB（decoder 已刪掉，但 PyTorch 模型仍整個載入過；只放 encoder 與 head 應該更少 [G]），blockcausal1 2.0–2.2 GB [M]。

### 4.2 GTX 1650 級的卡：估計

這裡沒有這張卡。估計的依據：

1. **同一個引擎的比例**：在本機用 ONNX Runtime 的 WebGPU EP（GTX 1650 上最快的就是它 [71]）把 blockcausal1 的每一步拆開量（`onnx_share.py`，ONNX 實驗的 12 段長輸入）[M]：

   | 部分 | 中位數 / p90（s） |
   |---|---|
   | 整步 | 0.298 / 0.394 |
   | log-mel（CPU）與其他 | 0.025 / 0.042 |
   | 卷積（front） | 0.006 / 0.010 |
   | 完成的 block | 0.054 / 0.094 |
   | look-ahead 加 1 s 靜音（只為 decoder） | 0.103 / 0.122 |
   | decoder（cross K/V 與 greedy 迴圈） | 0.093 / 0.140 |

   CTC 需要的部分（log-mel、front、完成的 block）是整步的 30 %（中位數）到 40 %（p90）；head 在 PyTorch 上約是 blockcausal1 一步的 4 %。
2. **假設 GTX 1650 上各部分的比例和這張卡一樣**，用 GTX 1650 上 blockcausal1 實測的 p90 1.49 s [71] 推算：CTC 一步 p90 約 1.49 ×（0.40 + 0.04）≈ **0.65 s**；用中位數的比例則約 0.5 s。
3. 這個假設可能偏樂觀：GTX 1650 沒有 tensor core，算力吃緊的 encoder 在那張卡上可能占更大的比例，而 decoder 主要受每個 token 的延遲限制。極端情況是 decoder 在那張卡上幾乎不花時間，那麼 CTC 的部分是 encoder 部分的 56 %（p90），約 **0.85 s** [G]。

所以估計是 0.5–0.85 s：比 blockcausal1 的 1.49 s 便宜約 2–3 倍，但 0.5 s 的門檻仍然可能擦邊。**要在真的卡上量才能下結論。**

## 5. 結論

**是，有條件。**

- **每一步的計算明顯比較便宜**：PyTorch 上約 1/4.5，ONNX WebGPU 的比例推算約 1/2.5–1/3；最後一步若只編碼到片段結束，也比現在便宜很多。
- **CER 夠格當預覽**：約 12–13 %，比 app 現有的 M0 預覽好得多（量級比較，片段不同），flicker 比 blockcausal1 更低，committed 從不收回，短片段上也沒有 blockcausal1 的重複迴圈。
- **不夠格當最後的文字**：最後文字的 CER 是 blockcausal1 的兩倍多（12.8 對 5.7 %）。最後的文字仍要由 decoder 產生。
- GTX 1650 上是否守得住 0.5 s 還不知道（估計 0.5–0.85 s）。

## 6. 下一步建議

最直接的下一個小實驗是 **兩段式（two-pass）**，也就是 U2-Whisper 的形狀：錄音中只跑 CTC（每 2 s 一步，不跑 decoder），每一段（piece）結束時才讓 Whisper decoder 對已經算好的 block 特徵解碼一次。是否題：

1. 在 GTX 1650 級的卡上，「encoder 一個 block + CTC head」匯出 ONNX 後，錄音中每一步的 p90 是否在 0.5 s 以內？（只需要 ONNX 實驗已有的 `block` 圖加一個 head，不需要 decoder 的 KV cache。）
2. 只在結尾解碼一次的最後文字，CER 是否和現在的 blockcausal1 串流 final（5.7 %）一樣？這次的 block 特徵與 app 相同，只差少了 local agreement。

預覽品質的改進留到之後：CTC 的錯誤主要是重複字與同音字，便宜的做法是加字元 n-gram 語言模型做 prefix beam search，或讓 decoder 重打分（#66 子目標 3）；更貴的做法是像 U2-Whisper 那樣用 CTC 一起微調 encoder 的上層（但 encoder 與 decoder 共用，會影響最後文字）。

**transducer head 這次沒有做**：CTC 已經回答了是否題，剩下的 GPU 預算拿去做上面兩個量測，比換 head 更能決定下一步。

## 7. 重現

```bash
# 訓練（GPU 訓練機上的 container，GPU 1）；資料是 r6 的混合資料與 dev，評估片段的句子排除
python tools/streaming-d/train_ctc.py --base <large-v3-turbo HF 資料夾> --encoder <round 1 encoder.pt> \
  --root <資料根目錄> --mix <r6 train_mix.jsonl> --dev <r6 dev.jsonl> --exclude <cv300 manifest> \
  --out run/main --batch 12 --max-minutes 240 --dev-minutes 30 --est-steps 11000
# 評估（本機 GPU，最多約 2.3 GB）
python tools/streaming-d/eval_ctc.py --engine ctc --head run/main/best-head.pt --vocab run/main/vocab.json \
  --base <HF> --encoder <encoder.pt> --clips <cv300 manifest> --audio <wav> [--long 12] [--short-last] --out ctc.jsonl
python tools/streaming-d/eval_ctc.py --engine bc1 --base <HF> --encoder <encoder.pt> --clips ... --out bc1.jsonl
python tools/streaming-d/score_ctc.py --s2twp --clips <cv300 manifest> --audio <wav> [--long 12] ctc.jsonl bc1.jsonl
# blockcausal1 在 ONNX Runtime 上的拆分（需要 cp-71-onnx 分支的 ortstream.py 與 bench.py）
python tools/streaming-d/onnx_share.py --ortstream tools/streaming-c/onnx --model <bc1-fp16> --ep webgpu \
  --clips <長輸入 manifest> --audio <wav> --out share.jsonl
```

輸出的 `.jsonl` 含轉寫文字，不進 repository。訓練好的 head（`best-head.pt` 60 MB、`best-probe.pt` 18 MB、`vocab.json`）留在 GPU 訓練機與維護者本機，沒有發佈。
