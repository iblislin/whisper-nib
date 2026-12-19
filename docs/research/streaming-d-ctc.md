# #72 方案 D 第一個小實驗：凍結的 blockcausal1 encoder 加 CTC head

狀態：**量測紀錄**（2026-12-19）。題目來自 #72（方案 D）與 #71 在 2026-12-19 的 ONNX 結果留言；工具在 `tools/streaming-d/`。

**來源標記**：[M] = 本文的量測；[71] = issue #71 留言或 `docs/research/streaming-onnx.md`（`cp-71-onnx` 分支）已發表的數字；[G] = **推測**，沒有量過。

## 要回答的問題（是／否）

在**凍結**的 blockcausal1 encoder（#71 round 1 權重）上接一個輕量的串流 head，能不能讓錄音中的即時文字（預覽）**每一步的計算明顯比重新解碼便宜**，而且 CER **夠格拿來當預覽**？

最便宜的 head 先試：CTC（connectionist temporal classification）head，逐 frame 輸出、不必重新解碼；輸出單位是繁體中文單字加英文 subword（#66 子目標 2）。做法接近 U2-Whisper（arXiv 2506.12154），但 encoder 完全不動。transducer head 這次沒有做（見最後一節）。

## TL;DR

- **答案：是，有條件。** 當預覽用：是；當最後的文字：否。
- **每一步的計算**：本機 GPU（RTX 5060 Ti，PyTorch fp16）錄音中每一步中位數 **0.024 s**，blockcausal1 是 0.109 s（同一批長輸入、前後接著量），約 **1/4.5** [M]。原因：CTC 只需要把新的 2 s block 編碼一次再過一個 1.5 千萬參數的小 head；blockcausal1 每一步還要多編碼 look-ahead 加 1 s 靜音（規則 `pad1-e`），再讓 decoder 從 committed 之後重新產生文字 [M]。
- **GTX 1650 級的卡（估計）**：p90 約 **0.5–0.85 s**，blockcausal1 實測是 1.49 s [71]。依據見 §4.2；這是推算。**後來在那張卡上實測**（§8.8，同樣的 block 加 CTC head，ONNX WebGPU int8）：p90 **0.435 s**，中位數 0.407 s。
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

所以估計是 0.5–0.85 s：比 blockcausal1 的 1.49 s 便宜約 2–3 倍，但 0.5 s 的門檻仍然可能擦邊。**實測（§8.8，ONNX WebGPU int8）：p90 0.435 s，比這個估計還低。**

## 5. 結論

**是，有條件。**

- **每一步的計算明顯比較便宜**：PyTorch 上約 1/4.5，ONNX WebGPU 的比例推算約 1/2.5–1/3；最後一步若只編碼到片段結束，也比現在便宜很多。
- **CER 夠格當預覽**：約 12–13 %，比 app 現有的 M0 預覽好得多（量級比較，片段不同），flicker 比 blockcausal1 更低，committed 從不收回，短片段上也沒有 blockcausal1 的重複迴圈。
- **不夠格當最後的文字**：最後文字的 CER 是 blockcausal1 的兩倍多（12.8 對 5.7 %）。最後的文字仍要由 decoder 產生。
- GTX 1650 上是否守得住 0.5 s：當時估計 0.5–0.85 s；實測 p90 0.435 s，守得住但餘裕不大（§8.8）。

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

## 8. 第二個小實驗：兩段式（two-pass，U2 形狀）（2026-12-19 追加）

題目是 #72 在 2026-12-19 留言的「Next (U2 shape)」與 §6：**錄音中只跑 block encoder 加 CTC head 當預覽；每一段（piece，app 的 causal cut，最長約 30 s）結束時，才讓 decoder 從已經算好的 block encoder 輸出把那一段解碼一次**（沒有 prefix、沒有 local agreement）。工具：`eval_ctc.py --engine u2`（PyTorch，app 的引擎）、`export_u2.py`、`u2stream.py`、`bench_u2.py`（ONNX Runtime）。沒有重新訓練：head 就是 §1–§5 那一個。

### 8.1 TL;DR

- **(a) 最後文字的 CER：是。** 和 blockcausal1 的串流 final 一樣，三組輸入的配對 95 % 區間都含 0（43 段長輸入 −0.13 [−0.45, +0.25]、cv300 −0.04 [−0.13, +0.00]、12 段長輸入 +0.32 [0.00, +0.82]，只有 2 段不同）[M]。ONNX WebGPU int8 上也一樣（43 段長輸入 6.24 % 對 blockcausal1 6.28 %）[M]。
- **(b) GTX 1650 上錄音中每一步 p90「遠低於 0.5 s」：否（實測，§8.8）。** 這台的 ONNX WebGPU（int8）錄音中一步 p90 **0.13 s**（中位數 0.10 s），是同一設定下 blockcausal1（0.40 s）的約 1/3 [M]。在 GTX 1650 上實測（WebGPU D3D12、int8）：p90 **0.435 s**（中位數 0.407 s、最大 0.486 s，43 段長輸入），cv300 p90 0.399 s；同一張卡上 blockcausal1 int8 是 1.367 s，所以約 1/3 的比例在那張卡上也成立 [M]。**在 0.5 s 以內，但只差約 13 %，不是「遠低於」。** 原本的估計 0.4–0.7 s 命中下緣。
- **停止後等最後文字**：這台 ONNX WebGPU、decoder 只讀到片段後一個 block（`--short-last`）時，5 / 15 / 28 s 的錄音中位數 0.30 / 0.43 / 0.65 s [M]；GTX 1650 實測 **1.14 / 1.97 / 2.89 s**（p90 1.31 / 2.09 / 3.09 s），cv300 的短片段 1.07 s [M]（§8.8；原本估計 1.3–1.5 / 1.9–2.2 / 2.8–3.2 s）。blockcausal1 在 GTX 1650 上的最後一步：長輸入 1.48 s（int8，§8.8）、短片段 5.3 s（fp16 [71]）。
- **代價**：預覽的 committed 文字在段落結束時會被 decoder 的文字整段取代。長輸入上錄音中畫面上的字有 11–12 % 不在最後文字裡（blockcausal1 是 1.3 %）[M]；也就是 §3 說的「committed 從不收回」在兩段式裡不再成立：它只在錄音中成立。
- 另外找到一個 ONNX 路徑上的便宜改善：每一段第一步都從主機上傳一份新的全零 encoder cache（fp16 245 MB），讓每段第一步慢約 4 倍；改成整個 runner 共用一份之後，文字完全相同，錄音中一步 p90 0.19 → 0.13 s [M]（§8.4）；GTX 1650 上效果較小：p90 0.465 → 0.435 s、每段第一步 0.539 → 0.406 s，文字逐步相同 [M]（§8.8）。`ortstream.Blocks`（blockcausal1 的 ONNX 路徑）也有同樣的問題，這次沒有改它。

### 8.2 做法

| 項目 | 內容 |
|---|---|
| 錄音中（live step k） | 與 §1 的 CTC 評估相同：app 的 log-mel、`Blocks` 把第 k 個 block 編碼完，head 讀已完成的 block 與最新 block 的 look-ahead；committed = 已完成 frame 的 greedy CTC，灰字 = look-ahead frame 的。**不跑 decoder** |
| 段落結束（最後一步） | 把剩下的 block 編碼完，decoder 從 prompt 開始 greedy 解碼一次，token 上限照 `Piece.step` 的 15 + 10 × 秒數（最多 444）；規則 `empty`（可以一開始就結束）照 app。兩種記憶體：**30 s 視窗**（與 app 的最後一步相同，補到 1500 frame）與**只到片段後一個 block**（`--short-last`，§4.1 對 CTC 用過的做法） |
| blockcausal1 對照組 | app 的 `Piece.step`（規則 `pad1-e`，local agreement）；12 段長輸入與 cv300 用 §3 的結果，43 段長輸入是這次新跑的 |
| 輸入 | cv300（300 段，平均 3.75 s）；§3 的 12 段長輸入（20–28 s）；`streaming-onnx.md` §8 的 43 段長輸入（24–29 s，有參考文字；用到 300 段中的 283 段） |
| 計分 | §1 的方式（OpenCC `s2twp`、只比字母與數字）。配對 bootstrap：片段重抽 10,000 次，兩者 CER 差的 2.5 % 與 97.5 % 分位數（`score_ctc.py --base`） |
| ONNX | `export_u2.py`：block 圖多輸出 look-ahead frame（`edge`）；`head.onnx` 是 head 的一步，帶自己的固定大小 key/value cache，每一步只算新的 block 與它的 look-ahead（不必每一步把整段重算）。front、cross、decoder 與 `export.py` 的相同。int8 用 `quantize.py`（MatMulNBits，§8 of `streaming-onnx.md`），head 也一起量化 |
| 機器 | 這台工作站（RTX 5060 Ti），聽寫服務同時在用同一張卡（約 2.2 GB）；ONNX 是 onnxruntime 1.32.0 + onnxruntime-ep-webgpu 0.6.0（Vulkan）。每個工作的 GPU 記憶體上限 3 GB，一次一個工作 |

ONNX 的 fp16 權重在不用 in-place cache 時，載入後就超過 3 GB（3085 MiB，程式自己停下來），所以這台的 WebGPU 數字主要用 int8；fp16 只用 in-place cache 量了一組（in-place 在 WebGPU 上本來就慢，見 `streaming-onnx.md` §8.4，而且在 Windows B 的 D3D12 上會失去裝置，見 `live_try.py`）。

### 8.3 (a) 最後文字的 CER

| 輸入 | blockcausal1 | 兩段式，30 s 視窗 | 差 [95 % 區間] | 兩段式，只到片段後一個 block | 差 [95 % 區間] |
|---|---|---|---|---|---|
| 43 段長輸入 | 6.28 % | 6.15 % | −0.13 [−0.45, +0.25]（6 段不同） | 6.19 % | −0.09 [−0.40, +0.27]（5 段不同） |
| 12 段長輸入 | 5.66 % | 5.99 % | +0.32 [0.00, +0.82]（2 段不同） | 5.99 % | +0.32 [0.00, +0.82] |
| cv300 | 6.08 % | 6.04 % | −0.04 [−0.13, +0.00]（1 段不同） | 5.87 % | −0.21 [−0.59, +0.17]（15 段不同） |
| 43 段長輸入，ONNX WebGPU int8 | 6.28 %（PyTorch） | 6.24 % | −0.04 [−0.40, +0.35] | 6.24 % | — |
| cv300，ONNX WebGPU int8 | 6.08 %（PyTorch） | — | — | 5.96 % | −0.12 [−0.49, +0.22] |

- 12 段長輸入的區間下限剛好是 0：只有 2 段不同，而且兩段都是兩段式多錯，所以重抽時差不可能小於 0。樣本較大的 43 段長輸入沒有看到同方向的差。
- ONNX WebGPU int8 對 PyTorch 的兩段式（同一組 43 段）：+0.09 [−0.09, +0.27]，4 段不同 [M]。
- 只到片段後一個 block 的 decoder 記憶體沒有可量到的 CER 損失，但最後一步便宜很多（§8.5）。

**錄音中的預覽**（與 §3 相同的 CTC 輸出）：畫面上文字的 CER 長輸入 11.6 %（12 段）/ 13.4 %（43 段）、cv300 9.3 %；ONNX WebGPU int8 13.4 % / 9.3 %，與 PyTorch 相同 [M]。不同的是和**最後文字**比：畫面上的字有 11.2 %（12 段）、11.7 %（43 段）、9.1 %（cv300）不在該段最後的文字裡，每一段結束時 committed 文字都會被換掉（43/43 段）[M]。blockcausal1 是 1.3 %、0 段。

### 8.4 (b) 錄音中每一步（秒，中位數 / p90）

| 引擎 | 輸入 | 兩段式 | blockcausal1（同一設定） |
|---|---|---|---|
| PyTorch CUDA fp16（app 引擎） | 12 段長輸入 | 0.025 / 0.029 | 0.109 / 0.139（§4.1） |
| PyTorch CUDA fp16 | 43 段長輸入 | 0.025 / 0.030 | — |
| ONNX WebGPU int8，每段新的全零 cache | 43 段長輸入 | 0.097 / 0.189 | **0.305 / 0.403** |
| ONNX WebGPU int8，共用全零 cache | 43 段長輸入 | **0.098 / 0.132** | — |
| ONNX WebGPU int8，共用全零 cache | cv300 | 0.088 / 0.120 | — |
| ONNX WebGPU fp16，in-place cache | 43 段長輸入 | 0.184 / 0.218 | 0.533 / 0.599 |

- 兩段式 ONNX 一步的組成（int8，共用 cache，中位數 / p90）：block 0.059 / 0.088、head 0.011 / 0.024、front 0.006 / 0.007，其餘約 0.02 s 是 CPU 上的 log-mel 與資料搬移 [M]。
- 每段的第一步：每段新的全零 cache 時中位數 0.398 s（兩段式）、0.584 s（blockcausal1），其他步 0.094 s / 0.300 s（blockcausal1 其他步 p90 0.348）[M]。共用一份之後兩段式的第一步是 0.096 s，43 段與 300 段的文字都與原本逐字相同 [M]。

**GTX 1650 估計**（[G]，依據都是這台與 Windows B 上的實測）：

| 換算方式 | p90 估計 |
|---|---|
| 同一個引擎、同一組輸入上兩段式對 blockcausal1 的比例（int8、每段新 cache，與 B 上 blockcausal1 的量法相同）：0.189 / 0.403 = 0.47，乘上 B 的 blockcausal1 p90 1.49 s | 0.70 s |
| 同上，但兩段式用共用 cache：0.132 / 0.403 = 0.33 × 1.49 s | 0.49 s |
| 這台到 B 的倍數（B 的 blockcausal1 p90 1.49 s ÷ 這台今天 0.403 s = 3.7；用 `streaming-onnx.md` §4.1 的 fp16 0.547 s 則是 2.7）× 0.132 s | 0.36–0.49 s |
| 偏慢的估法：假設 GTX 1650 對算力吃緊的 encoder 慢得更多，用 blockcausal1 短片段最後一步（幾乎全是 encoder）的倍數 4.8（B 5.29 s ÷ 這台 1.093 s）× 0.132 s | 0.63 s |

中位數用同樣的比例（0.32 × 1.22 s，或 4.0 × 0.098 s）約 0.39 s。fp16 in-place 的比例（0.36）與 int8 的相近，所以比例本身不太受精度影響 [M]。**結論：估計 p90 約 0.4–0.7 s，比 blockcausal1 的 1.49 s 快約 2–3 倍，但不是「遠低於 0.5 s」。** 主要的不確定：B 那顆較舊的 CPU 上 log-mel 的時間（這台約 0.02 s，不隨 GPU 變快或變慢）；B 上 blockcausal1 的 1.49 s 是 fp16、4 段長輸入，這台的對照組是 int8、43 段。

**GTX 1650 實測（§8.8）**：共用 cache p90 **0.435 s**、中位數 0.407 s，落在估計範圍的下緣，最接近上表第二列（0.49 s）與第三列。每段新 cache 是 0.465 s，第一列的 0.70 s 估得太高：在那張卡上每段第一步上傳全零 cache 只讓第一步慢 1.3 倍（這台是 4 倍）。B 的 CPU 上 log-mel 等不在 GPU 上的部分約 0.06 s（這台約 0.02 s）[M]。

### 8.5 停止後等最後文字（秒，中位數 / p90）

錄音長度的輸入：43 段長輸入各取開頭 5 s、15 s（43 段）與 28 s（只有 8 段夠長）。時間是最後一步：剩下的 encoder 加 decoder 一次。

| 錄音長度 | PyTorch，30 s 視窗 | PyTorch，片段後一個 block | PyTorch，blockcausal1 | ONNX WebGPU int8，30 s 視窗 | ONNX WebGPU int8，片段後一個 block | GTX 1650 實測（片段後一個 block，§8.8） | 原本的 GTX 1650 估計 |
|---|---|---|---|---|---|---|---|
| 5 s（約 12 個 token） | 0.274 / 0.304 | 0.106 / 0.135 | 0.277 / 0.296 | 0.985 / 1.040 | **0.295 / 0.361** | **1.143 / 1.308** | 1.3–1.5 / 1.6–1.8（偏慢 2.5） |
| 15 s（約 42 個 token） | 0.305 / 0.351 | 0.189 / 0.239 | 0.173 / 0.201 | 0.829 / 0.874 | **0.433 / 0.506** | **1.969 / 2.092** | 1.9–2.2 / 2.2–2.5（偏慢 3.7） |
| 28 s（約 75 個 token） | 0.203 / 0.235 | 0.189 / 0.235 | 0.086 / 0.098 | 0.632 / 0.819 | **0.645 / 0.815** | **2.893 / 3.086** | 2.8–3.2 / 3.6–4.1（偏慢 5.5） |

- GTX 1650 實測落在估計範圍內或略快（5 s 比估計快約 15 %），「偏慢」的估法沒有發生 [M]。
- 原本 GTX 1650 的估計：這台 ONNX 的數字乘上 blockcausal1 最後一步在 B 與這台之間的倍數 4.4–5.0（B 長輸入 1.68 / 1.80 s 對這台今天 0.339 / 0.411 s；短片段 5.29 / 5.39 s 對 1.093 / 1.285 s 是 4.2–4.8）；「偏慢」用 r6 整段轉寫的倍數 8.5（B 的 RTF 0.683 對這台 0.080，`streaming-onnx.md` 與 #71）[G]。
- 對照：blockcausal1 在 B 上實測的最後一步，長輸入 1.68 / 1.80 s、短片段 5.29 / 5.39 s（fp16）[71]；int8、43 段長輸入 1.476 / 1.681 s [M]（§8.8）。所以兩段式在短的錄音上等得**比較短**（不必把 30 s 視窗編碼完），在接近 30 s 的一段上等得**比較長**（decoder 要從頭寫整段，約 75 個 token）。
- 30 s 視窗的版本在短錄音上慢（5 s：0.99 s），因為要把補上的靜音都編碼完；CER 沒有比較好（§8.3），所以只到片段後一個 block 的版本比較合理。
- **app 的切段**：app 在 24 s 之後的安靜處切段（`CUT_AFTER`），所以 28 s 的錄音實際上是約 24–26 s 加上 2–4 s 兩段；第一段在錄音中切的時候就要解碼，停止後只等第二段（接近上表 5 s 那一列）。在 GTX 1650 上，切段時那一次解碼實測約 2.7–2.9 s（43 段長輸入整段 2.719 s，28 s 2.893 s，§8.8），這段時間預覽的步會延後 [M]。上表 28 s 那一列是一段的最壞情況。

### 8.6 GPU 記憶體

| | 峰值 |
|---|---|
| PyTorch，兩段式（encoder + head + decoder，fp16） | 2.28 GB allocated [M] |
| ONNX WebGPU int8，兩段式（整個 process，每 0.5 s 取樣 nvidia-smi） | 2.32–2.66 GB [M] |
| ONNX WebGPU int8，blockcausal1，同一組 | 1.96 GB（結束時的值）–2.65 GB（取樣峰值）[M] |
| ONNX WebGPU fp16，兩段式，in-place cache | 2.89 GB [M] |
| ONNX WebGPU fp16，兩段式，不用 in-place | 載入時就超過 3 GB（3085 MiB），沒有量完 [M] |
| GTX 1650，ONNX WebGPU int8（D3D12），兩段式（整張卡峰值 − 開始前基準） | 2.60–2.64 GB（整張卡峰值 3.57–3.61 GB / 4 GB）[M] |
| GTX 1650，ONNX WebGPU int8，blockcausal1，同一組 | 2.70 GB（整張卡峰值 3.69 GB）[M] |

### 8.7 Windows B 的量測包

這台不能回答的，只有 GTX 1650 上的實際時間（已量完，結果在 §8.8）。量測包需要：

- 程式：`tools/streaming-d/` 的 `ctc_common.py`、`u2stream.py`、`bench_u2.py`，與 `tools/streaming-c/onnx/` 的 `ortstream.py`、`bench.py`，放在同一個資料夾即可。
- 模型：`export_u2.py` 的輸出量化成 int8（約 1.0 GB，`quantize.py --bits 8`）；能放得下的話也帶 fp16（約 1.7 GB，B 的 4 GB 卡上 blockcausal1 fp16 不用 in-place 時峰值 3.27 GB）。
- 片段：43 段長輸入（`longset.py` 的輸出，約 35 MB）與 cv300。
- 指令（WebGPU，Windows 上預設 D3D12；**不要**加 `--inplace`）：

```powershell
python bench_u2.py --model models\u2-q8 --clips longref\manifest.jsonl --audio longref\wav --ep webgpu --short-last --out u2q8-lr.jsonl
python bench_u2.py --model models\u2-q8 --clips longref\manifest.jsonl --audio longref\wav --ep webgpu --short-last --trim 5 --out u2q8-t5.jsonl
# --trim 15、--trim 28 同理；--fresh-zeros 再跑一次 longref，與 B 上 blockcausal1 的量法相同
python bench.py --model models\bc1-q8 --clips longref\manifest.jsonl --audio longref\wav --ep webgpu --out bc1q8-lr.jsonl
```

要回答的：`steps_live` 的 p90 是否遠低於 0.5 s；`steps_last` 在 5 / 15 / 28 s 的值；`parts_live` 裡 log-mel 以外的部分與 B 的 CPU 各占多少；文字（`.jsonl`）與這台的是否相同。

### 8.8 GTX 1650 實測（2026-12-19 追加）

機器：Windows B（GTX 1650 4 GB，沒有 tensor core；Xeon E5-2660，只有 AVX；Windows 10）。onnxruntime 1.32.0 + onnxruntime-ep-webgpu 0.6.0，WebGPU 走 D3D12，**不用** in-place cache。兩段式是 u2-q8（int8）、`--short-last`、共用全零 cache（另外用 `--fresh-zeros` 跑一次 43 段長輸入）；對照組是 blockcausal1 的 bc1-q8，用 `bench.py` 跑同一組 43 段長輸入。程式與模型檔和這台的 sha256 相同。每次量測都先關掉聽寫 app，一次只跑一個工作（三個時段，各 10–14 分鐘）。GPU 記憶體是整張卡的峰值減開始前的基準（WDDM 顯示卡拿不到每個 process 的用量；基準約 1.0 GB，是桌面等其他程式）。cv300 跑了全部 300 段。

**錄音中每一步（秒，中位數 / p90 / 最大）**

| 輸入 | GTX 1650 實測 | 每段第一步（中位數 / p90） | 這台（§8.4） | 原本的估計 |
|---|---|---|---|---|
| 43 段長輸入，兩段式 | **0.407 / 0.435 / 0.486**（505 步） | 0.406 / 0.460 | 0.098 / 0.132 | 中位數約 0.39，p90 0.4–0.7 |
| 43 段長輸入，兩段式，每段新的全零 cache | 0.414 / 0.465 / 0.608 | 0.539 / 0.563 | 0.097 / 0.189 | p90 0.70 |
| cv300，兩段式 | 0.374 / 0.399 / 0.433（118 步） | 0.371 / 0.397 | 0.088 / 0.120 | — |
| 開頭 5 / 15 / 28 s，兩段式 | p90 0.384 / 0.410 / 0.435 | — | p90 0.122 / 0.142 / 0.137 | — |
| 43 段長輸入，blockcausal1（`bench.py`） | **1.171 / 1.367 / 2.225** | 1.340 / 2.176 | 0.305 / 0.403 | （fp16、4 段的 1.22 / 1.49 [71]） |

- 兩段式對 blockcausal1：同一張卡、同一組輸入，p90 0.32 倍、中位數 0.35 倍，和這台的 0.33 倍幾乎一樣；這台到 GTX 1650 的倍數兩者都約 3.3–4.2 倍 [M]。
- 一步的組成（43 段長輸入，中位數 / p90）：block 0.305 / 0.335（約 75 %）、head 0.024 / 0.031、front 0.020 / 0.022，其餘約 0.06 s 是 CPU 上的 log-mel 與資料搬移 [M]。這台上 block 約占 60 %；GTX 1650 上 encoder 的比重更高。
- 共用全零 cache 在這張卡上只省下每段第一步的約 0.13 s（0.539 → 0.406），文字 548 / 548 步逐字相同 [M]。

**停止後等最後文字（`--short-last`，秒，中位數 / p90 / 最大）**

| 錄音長度 | GTX 1650 實測 | 其中 block / decoder（中位數） | token（中位數） | 原本的估計 |
|---|---|---|---|---|
| cv300（平均 3.75 s） | **1.073 / 1.351 / 1.542** | 0.74 / 0.21 | 8 | — |
| 5 s | **1.143 / 1.308 / 1.397** | 0.74 / 0.32 | 12 | 1.3–1.5 / 1.6–1.8 |
| 15 s | **1.969 / 2.092 / 2.260** | 0.83 / 1.01 | 42 | 1.9–2.2 / 2.2–2.5 |
| 28 s（8 段） | **2.893 / 3.086 / 3.196** | 0.92 / 1.85 | 74.5 | 2.8–3.2 / 3.6–4.1 |
| 43 段長輸入整段（24–29 s） | 2.719 / 3.082 / 3.277 | 0.91 / 1.79 | 73 | — |
| 同上，blockcausal1 | 1.476 / 1.681 / 2.112 | — | — | （fp16 1.68 / 1.80 [71]） |

- decoder 在這張卡上約 25 ms 一個 token；剩下的 encoder（最後一個 block 與它之後的一個 block）約 0.75–0.9 s，所以短的一段最少也要等約 1 s [M]。
- 和 blockcausal1 比：短片段上兩段式等得短很多（1.07 s 對 fp16 的 5.29 s [71]），接近 30 s 的一段上等得比較長（2.7 s 對 1.5 s）[M]。

**GPU 記憶體**：兩段式整張卡多用 2.60–2.64 GB（峰值 3.57–3.61 GB / 4 GB），blockcausal1 int8 2.70 GB（峰值 3.69 GB）[M]。兩段式沒有比較省。

**文字和這台是否相同**（這台的對照是 `w-u2q8-*-short`、`w-u2q8-cv300-shared`、`w-bc1q8-lr` 那幾組，設定相同）：

| 輸入 | 最後文字逐字相同 | 每一步（committed + 灰字）相同 | CER：GTX 1650 對這台，差 [95 % 區間] |
|---|---|---|---|
| 43 段長輸入，兩段式 | 35 / 43 | 385 / 548 | 6.06 % 對 6.24 %，−0.18 [−0.44, +0.04]（5 段不同） |
| cv300，兩段式 | 289 / 300 | 399 / 418 | 6.00 % 對 5.96 %，+0.04 [−0.13, +0.22]（5 段不同） |
| 開頭 5 / 15 / 28 s，兩段式 | 39 / 43、38 / 43、8 / 8 | 74 / 86、230 / 301、61 / 104 | 5 s +0.09 [0.00, +0.27]（1 段不同）；15、28 s 錯字數相同 |
| 43 段長輸入，blockcausal1 | 35 / 43 | 440 / 548 | 6.24 % 對 6.28 %，−0.04 [−0.14, 0.00]（1 段不同） |

不同的地方都是標點與同音字（例如「圓／園」、「的／得」），是兩張卡 fp16 運算的細微差異；CER 的區間都含 0，兩段式與 blockcausal1 在兩張卡上不同的程度也差不多 [M]。在 GTX 1650 上兩段式對 blockcausal1 的最後文字 CER：6.06 % 對 6.24 %，−0.18 [−0.53, +0.17]（7 段不同），所以 (a) 在那張卡上也成立 [M]。

**(b) 的答案沒有改變，但從估計變成實測**：p90 0.435 s（cv300 0.399 s），在 0.5 s 以內，可是只低約 13 %，不算「遠低於」；最大值 0.486 s，用每段新 cache 的做法時最大 0.608 s 會超過。換個角度看，每 2 s 一步只用掉約 22 % 的時間，比 blockcausal1（約 68 %）寬鬆很多。要真的「遠低於」，該減的是 block encoder（約 75 %），而不是 head 或 decoder。

另外：`bench.py` 的 `gpu_mib()` 在 WDDM 顯示卡上遇到 nvidia-smi 的 `[N/A]` 會讓整個摘要遺失（#71 時已記錄）；這次用一個小包裝讓它回傳 None，計時與文字不受影響。

### 8.9 結論

- **(a) 是**：只在段落結束時讓 decoder 解碼一次，最後文字的 CER 和 blockcausal1 的串流 final 一樣（區間都含 0），不需要 local agreement，也不需要重新訓練。GTX 1650 上的 ONNX WebGPU 也一樣（§8.8）。
- **(b) 否（實測）**：錄音中的一步在這台 ONNX WebGPU 上是 blockcausal1 的約 1/3，在 GTX 1650 上也是：p90 0.435 s 對 blockcausal1 的 1.367 s（§8.8）。在 0.5 s 以內，但不是「遠低於」。剩下的大塊是 block encoder 本身（那張卡上一步約 75 %），所以下一步該減的是 encoder（例如較小的 encoder，或 encoder 用 int4），而不是 head 或 decoder。
- **使用上的取捨**：預覽是 CTC 的（約 9–13 % CER），停止時整段換成 decoder 的文字（約 6 %），換掉的字約 1/9；停止後要多等，GTX 1650 上實測 5 s 的錄音約 1.1 s、一段 28 s 約 2.9 s（§8.8）。

### 8.10 重現

```bash
# (a) PyTorch，本機 GPU（最多 3 GB）
python tools/streaming-d/eval_ctc.py --engine u2 --head best-head.pt --vocab vocab.json --base <HF> --encoder <encoder.pt> \
  --clips <manifest> --audio <wav> [--long 12] [--short-last] [--trim 5] --gpu-gb 3.0 --out u2.jsonl
python tools/streaming-d/score_ctc.py --s2twp --base bc1.jsonl u2.jsonl
# (b) ONNX
python tools/streaming-d/export_u2.py --base <HF> --encoder <encoder.pt> --head best-head.pt --vocab vocab.json \
  --reuse <export.py 的 bc1-fp16 資料夾> --out models/u2-fp16
python tools/streaming-c/onnx/quantize.py --src models/u2-fp16 --out models/u2-q8 --bits 8
python tools/streaming-d/bench_u2.py --model models/u2-q8 --clips <manifest> --audio <wav> --ep webgpu [--short-last] \
  [--trim S] [--fresh-zeros] --max-gpu-mib 3000 --out rows.jsonl
```

## 9. 只有 CTC 的預覽：記憶體與速度（2026-12-19 追加）

題目：app 的連續模式裡，每一段（VAD 切出的一段）結束後貼上的文字來自主模型（r6），所以錄音中的預覽**不需要自己的 decoder**。只有 CTC 的預覽 = block encoder + CTC head，**完全不建立 decoder 的 session**（`u2stream.CTC_FILES` = front、block、head；最後一步也是 CTC 的文字，`u2stream.Piece(ctc_only=True)`，與 `eval_ctc.py --engine ctc --short-last` 相同）。這裡量它的顯示卡記憶體與每一步的時間，和 blockcausal1、§8 的兩段式比。試用程式 `live_try.py` 現在有兩種模式（視窗上的「blockcausal1」與「CTC」），給維護者實際比較預覽的感覺。

### 9.1 TL;DR

- **記憶體**：只有 CTC 比 blockcausal1 少約 0.3–0.8 GB。GTX 1650（Windows B，WhisperNib 關閉）上整張卡多用 **2.26–2.29 GB**，blockcausal1 是 2.60–3.05 GB [M]；工作站單一行程 1.73–2.29 GB 對 2.41–2.65 GB [M]。省下的不只 decoder 的權重（int8 約 0.3 GB），還有 decoder 的 cache 與 look-ahead 那次編碼的暫存。
- **WhisperNib 開著時**，B 的 4 GB 卡兩種模式都會用到約 3.7 GB（滿了），只有 CTC 的那次「整張卡多用」是 1.60 GB、blockcausal1 是 1.90 GB [M]；卡滿時 Windows 會把其他程式的記憶體移出顯示卡，所以這兩個數字偏小，比較兩者要看 WhisperNib 關閉時的數字。
- **速度（B，WhisperNib 關閉）**：只有 CTC 錄音中一步 **0.41 / 0.44 s**（中位數 / p90），blockcausal1 是 1.20 / 1.42 s，約 1/3 [M]。和 §8 兩段式錄音中的一步是同一個計算，B 上兩段式是 0.41 / 0.44 s（同日另一次量測），一致。
- **停止後等最後文字（B）**：只有 CTC 1.0 / 1.35 s（最後一步只編碼到片段後一個 block，再過一次 head），blockcausal1 1.27 / 1.95 s [M]。兩段式要多跑一次 decoder（B 上 28 s 的一段約 3 s，§8.5）；只有 CTC 不必，但最後的文字也就是 CTC 的（CER 約 13 %，§3）。在 app 裡最後的文字本來就由 r6 產生，所以這個等待只影響預覽何時收尾。
- **文字**：試用程式在兩台機器、兩種模式都得到相同的文字；只有 CTC 的文字與 PyTorch 的 `eval_ctc.py` 在測試片段上逐字相同 [M]。43 段長輸入上，ONNX int8 的最後文字 CER 12.92 %、PyTorch 12.83 %（差 +0.09 [−0.31, +0.49]，13 段不同），fp16 12.65 % [M]。
- **試用程式的一個發現**：在同一個行程裡切換模式**不會**把顯示卡記憶體還回去。釋放 blockcausal1 的 runner 之後行程仍佔 1842 MiB，再載入 CTC 變成 2389 MiB（只有 CTC 是 1731–1792 MiB）[M]：WebGPU EP 把 buffer 留在行程裡。所以試用程式把模型放在子行程，切換模式時結束子行程再開新的；改了之後切換到 CTC 的峰值是 1794 MiB，與單獨執行相同 [M]。app 若要在兩種預覽之間切換，也會遇到同一件事 [G]。

### 9.2 做法

| 項目 | 內容 |
|---|---|
| 模型 | §8 的 `export_u2.py` 資料夾量化成 int8（`u2-q8`，約 1.0 GB）；同一個資料夾給兩種模式用：blockcausal1 只建立 front、block、cross、decoder，只有 CTC 只建立 front、block、head。fp16 只在工作站量（參考用） |
| blockcausal1 的文字 | 用 `u2-q8` 資料夾跑 blockcausal1（block 圖多一個 edge 輸出，其餘相同），測試片段的文字與 #71 試用版（`bc1-q8`）逐字相同 [M] |
| 量測 | `bench_u2.py --ctc-only --short-last`（43 段長輸入；B 上取前 10 段）、`bench.py`（blockcausal1，同一組）、試用程式 `live_try.py --wav`（一段 24.8 s 的測試片段，照實際時間送入）。工作站：nvidia-smi 每 0.5 s 取這個工作新出現的行程的記憶體；B：整張卡每 0.2 s 的用量減去開始前的值（WDDM 沒有單一行程的數字） |
| B 的條件 | 記憶體：WhisperNib 開著（平常使用的狀態）與關閉各量一次。速度：WhisperNib 關閉的一個時段（6.2 分鐘，結束後在使用者的工作階段重新啟動，伺服器有在跑），兩種模式同一個時段、同一組片段。每次執行前 3 秒取整張卡的使用率，平均超過 5 % 就重跑一次：這次沒有一次超過（平均 0–4.5 %，最高 14 %） |
| 工作站的條件 | 聽寫服務同時用同一張卡（約 2.2 GB）；這段時間工作站的 CPU 很忙（load average 30–49），log-mel 等 CPU 部分變慢，所以工作站的時間偏高而且不穩（同一個設定兩次：0.128 / 0.176 與 0.175 / 0.323 s）。B 的數字才是這次的結論 |

### 9.3 顯示卡記憶體

| 機器 | 條件 | 只有 CTC（int8） | blockcausal1（int8） | 兩段式（int8，§8） |
|---|---|---|---|---|
| 工作站 | 試用程式，一段 24.8 s，單一行程 | **1.73–1.79 GB**（三次） | 2.41–2.47 GB（兩次） | — |
| 工作站 | 試用程式，blockcausal1 → CTC 切換後（子行程） | 1.79 GB | 2.30 GB | — |
| 工作站 | 43 段長輸入（bench） | 2.19–2.29 GB | 2.65 GB | 2.67 GB（今天）；§8.6 2.32–2.66 GB |
| 工作站 | 同上，fp16（參考） | 2.80–2.86 GB（3 GB 以內） | 載入時就超過 3 GB（§8.2） | 同左 |
| B | **WhisperNib 關閉**，試用程式 | **2.29 GB** | 2.60 GB | — |
| B | WhisperNib 關閉，10 段長輸入（bench） | **2.26 GB** | 3.05 GB（整張卡到 3.68 GB） | 2.60–2.64 GB（同日另一次量測，43 段與 300 段） |
| B | **WhisperNib 開著**，試用程式 | 1.60 GB（整張卡 3.68 GB） | 1.90 GB（整張卡 3.70 GB） | — |
| B | WhisperNib 開著，試用程式內切換 blockcausal1 → CTC | 1.99 GB | 1.98 GB | — |

B 的數字都是「整張卡的峰值減去開始前」。WhisperNib 開著時卡在每一次執行都滿了（3.68–3.71 GB），所以那幾列反映的是「還擠得進去多少」，不是需要多少。開始前的用量在幾次執行之間從 2.08 GB 掉到 1.68 GB，也是 Windows 在卡滿時把其他程式的記憶體移出去的跡象 [G]。

### 9.4 每一步的時間（秒，中位數 / p90）

| 機器 | 條件 | 只有 CTC：錄音中 | 只有 CTC：最後一步 | blockcausal1：錄音中 | blockcausal1：最後一步 |
|---|---|---|---|---|---|
| B | **WhisperNib 關閉**，10 段長輸入（119 步） | **0.412 / 0.440** | 1.031 / 1.347 | 1.195 / 1.424 | 1.268 / 1.948 |
| B | WhisperNib 關閉，試用程式（11 步） | 0.433 / 0.460 | 1.02 | 1.221 / 1.321 | 1.63 |
| B | WhisperNib 開著（執行前卡是閒的），試用程式 | 0.414 / 0.481 | 1.37 | 1.584 / 1.795 | 1.98 |
| 工作站 | 43 段長輸入（CPU 很忙，見 9.2） | 0.128 / 0.176；重跑 0.175 / 0.323 | 0.269 / 0.324 | 0.295 / 0.396 | 0.319 / 0.373 |
| 工作站 | fp16，43 段長輸入 | 0.096 / 0.131 | 0.229 / 0.285 | — | — |

- B 上只有 CTC 一步的組成（中位數 / p90）：block 0.303 / 0.334、head 0.024 / 0.028、front 0.020 / 0.022，其餘約 0.07 s 是 CPU 上的 log-mel 與資料搬移 [M]。和 §8 一樣，大塊是 block encoder。
- 同一天工作站上的兩段式（43 段）錄音中一步 0.096 / 0.137 s，與只有 CTC 是同一個計算；差別來自 CPU 負載 [G]。
- 0.5 s 的門檻：B 上 p90 0.44–0.48 s，**在門檻以內但沒有「遠低於」**，與 §8 兩段式在 B 上的結果相同。

### 9.5 結論

- **記憶體：是，比較省。** 在 GTX 1650 上只有 CTC 比 blockcausal1 少用約 0.3–0.8 GB（2.26–2.29 對 2.60–3.05 GB），在工作站少約 0.4–0.7 GB。但 4 GB 的卡在 WhisperNib（r6）開著時仍然會滿：兩者加起來放不下，只是只有 CTC 需要移出去的比較少。
- **速度：是，約 1/3。** B 上錄音中一步 0.41 / 0.44 s，blockcausal1 1.20 / 1.42 s；停止後的最後一步也比較短（1.0 對 1.3 s，中位數）。
- 只有 CTC 不能清掉贅字與重複的字（沒有 decoder，也沒有語言模型，§3.2 的錯誤類型），這次沒有量「被打斷的感覺」；試用程式的兩種模式就是給維護者實際比較這一點的。

### 9.6 重現

```bash
# 工作站（WebGPU，int8）
python tools/streaming-d/bench_u2.py --model models/u2-q8 --clips <43 段 manifest> --audio <wav> --ep webgpu \
  --short-last --ctc-only --max-gpu-mib 3000 --out ctc.jsonl
python tools/streaming-c/onnx/live_try.py --model models/u2-q8 --no-inplace --mode ctc --wav long_00.wav --quit
python tools/streaming-c/onnx/live_try.py --model models/u2-q8 --no-inplace --mode bc1,ctc --wav long_00.wav --quit
python tools/streaming-d/eval_ctc.py --engine ctc --short-last --base <HF> --encoder <encoder.pt> --head best-head.pt \
  --vocab vocab.json --clips <43 段 manifest> --audio <wav> --gpu-gb 3.0 --out ctc-pytorch.jsonl
python tools/streaming-d/score_ctc.py --s2twp --base ctc-pytorch.jsonl ctc.jsonl
```

Windows 上試用程式的資料夾是平的：`live_try.py`、`ortstream.py`、`bench.py`、`u2stream.py`、`ctc_common.py`、`bench_u2.py` 放在一起，模型在 `models\u2-q8`；`--mode`、`--wav`、`--quit` 與上面相同（Windows 上預設不用 in-place cache）。
