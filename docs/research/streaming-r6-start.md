# #71 小實驗：block-causal 微調改從 r6 開始（whisper-turbo-zhtw-r6-blockcausal1）

狀態：**量測紀錄**（2026-12-19）。題目來自 #71 在 2026-12-19 的兩則留言（更正與維護者核准的小實驗），以及維護者追加的問題：r6 與串流模型能不能共用權重、省 GPU 記憶體。工具：`tools/streaming-c/r6bc_eval.py`（評估）、`cp-71-live` 分支的 `tools/streaming-c/part2_train.py`（訓練，與 round 1 同一份程式）。

**來源標記**：[M] = 本文的量測；[71] = issue #71 留言或其他研究文件已發表的數字。

## 要回答的問題（是／否）

block-causal 微調如果從 **r6**（r6 的 encoder **和** r6 的 decoder）開始，而不是從 stock large-v3-turbo 開始（round 1，現名 `whisper-turbo-zhtw-blockcausal1`），串流的結果會不會比較好？資料、配方、預算都和 round 1 相同，只換起點。

## TL;DR

- **答案：否。** 整體沒有比較好，而是互有輸贏 [M]：
  - Common Voice（cv300）**較好**：串流最後文字 5.33 % 對 round 1 的 6.12 %，差 −0.79 點 [−1.57, −0.04]。
  - formosa 20 段**較差**：10.81 % 對 8.81 %，差 +2.00 點 [+0.67, +3.42]。
  - 維護者聽寫 50 段（3.87 % 對 3.81 %）與 43 段長輸入（6.11 % 對 6.59 %）**看不出差異**（區間含 0）。
  - 訓練時的 dev 串流指標也比 round 1 差：9.27 % 對 5.88 %（40 個 dev 視窗，舊的 `base` 規則）。
- **三者直接比（這次補上的比較）**：r6 串流版的最後文字與 **r6 離線**在 cv300（5.33 對 5.33）、聽寫（3.87 對 3.91）、43 段長輸入（6.11 對 7.12）都差不多或更好，**只有 formosa 差 2.3 點**（10.81 對 8.54，[+0.82, +3.88]）。round 1 串流對 r6 離線：cv300 多 0.79 點 [0.00, +1.61]，其餘三組區間含 0。
- **共用權重：做得到。** LoRA adapter 不合併、另外存：**23.6 M 參數、45.1 MiB（fp16）**。把 LoRA 關掉、用完整 attention，就是 r6 離線：cv300 **300/300**、聽寫 **50/50** 段的文字完全相同 [M]。代價：PyTorch（PEFT）裡不合併的 LoRA 讓 encoder 每一步約慢一倍（見 §4）。
- **兩段式**（錄音中只餵 block encoder，段落結束時 decoder 從 block encoder 的輸出解碼一次）：最後文字和串流版幾乎一樣（四組差 −0.19 到 +0.04 點，區間都含 0）[M]。
- GPU 使用：訓練 2.2 GPU 小時（含冒煙測試與一次 3 分鐘的失敗），評估約 0.7 小時，都在 V100 的 GPU 1 上。

## 1. 設定

| 項目 | 內容 |
|---|---|
| 起點 | r6（#111 的 r6-A 取 dev 最佳、合併後的 transformers 權重；與公開的 r6 相同來源）。encoder 與 decoder 都是 r6 的 |
| 訓練 | 與 round 1 **同一份** `part2_train.py`（`--mode probe` 的預設值：LoRA rank 32、alpha 64，只加在 encoder 的 q/k/v/out/fc1/fc2；lr 2e-4；batch 8、accumulation 2；`--max-minutes 125`）。teacher 是同一個 encoder 把 LoRA 關掉、完整 context；decoder 凍結。loss = CE + KD + encoder 輸出距離，每批隨機抽一種 block 大小，五批有一批用完整 context |
| 訓練資料 | 與 round 1 完全相同：r6 檢查過的混合資料中去掉維護者本人聲音的列，72,681 列（Common Voice 17、Common Voice 25 模型標註、NTUML2021）；接成 8–28 s 的視窗。沒有合成語音、沒有新下載 |
| 實際跑了 | 1,210 步、128.7 分鐘，因時間上限結束（round 1：1,241 步、127.3 分鐘）|
| 與 round 1 唯一的程式差異 | dev 評估的 greedy 迴圈加了上限：prompt + prefix + 新 token 不超過 decoder 的 448 個位置。第一次啟動時，r6 在未訓練的 block 版面下於一個 dev 視窗陷入重複，超過 448 個位置而讓 CUDA 報 index 錯誤（第 0 步的 dev 評估，3 分鐘後停止）。這個上限只影響原本會當掉的情況；訓練的計算沒有改 |
| 結果的權重 | `whisper-turbo-zhtw-r6-blockcausal1`（**沒有發佈**）：LoRA adapter（不合併，fp16，45.1 MiB）留在 GPU 訓練機與維護者本機；另有合併後的 encoder 權重（app 的 `encoder.pt` 格式，1.26 GB）只留在 GPU 訓練機 |

### 訓練中的 dev CER %（Common Voice 17 dev 40 個視窗，greedy）

`stream` 是 2 s block + 2 s look-ahead、local agreement、舊的 `base` 規則（不是 app 的 `pad1-e`），其餘是離線一次解碼。

| 步數 | full-pad | full | c2 | c2-l2 | c1-l1 | stream |
|---|---|---|---|---|---|---|
| r6 起點，0 | 5.80 | 7.74 | 86.14 | 60.52 | 83.88 | 34.17 |
| 400 | 5.40 | 5.64 | 7.57 | 5.48 | 5.88 | 12.97 |
| 800 | 5.96 | 5.80 | 7.01 | 5.48 | 5.72 | 8.54 |
| 1,210（最後） | 5.40 | 5.40 | 7.09 | 5.16 | 5.08 | **9.27** |
| round 1 最後（1,241）[71] | 5.80 | 5.32 | 7.17 | 5.72 | 5.64 | **5.88** |

離線的 block 條件（c2-l2、c1-l1）r6 起點比較好，但 dev 的串流指標比較差。下面的評估用 app 的解碼規則。

## 2. 評估方式

| 項目 | 內容 |
|---|---|
| 片段 | 維護者聽寫 50 段（私人錄音；本文只放分數）；formosa 長度 30 s 以內的前 20 段（與 round 1 判定時相同）；cv300（Common Voice 17 zh-TW test 300 段，與 ONNX 實驗相同）；43 段長輸入（cv300 依序接成 24–29 s，`streaming-onnx.md` §8）|
| 三個系統 | **r6 離線**：r6 本身；**round 1 串流**：stock turbo + round 1 的 encoder 權重（stock decoder）；**r6 起點串流**：r6 + LoRA 開啟（不合併）、r6 自己的 decoder |
| `stream` | app 的 `whisper_stream_engine.Piece.step`，規則 `pad1-e`（local agreement），步驟表與 `eval_ctc.py` 相同；超過約 26 s 的片段照 app 的即時切法切段（`whisper_stream.closes` / `quiet_cut`，不看之後的聲音）|
| `twopass` | 每一段錄音中只把 block 送進 encoder（與 `stream` 相同的步驟），段落結束時 decoder 從 block encoder 的輸出、從頭解碼一次（`streaming-d-ctc.md` §8 的形狀，只是 decoder 換成各自模型的）|
| `offline` | 每一段用 Whisper 自己的 log-mel、完整 attention 的 encoder（補到 30 s 視窗），greedy 解碼一次；**和串流用同樣的切段**，所以只有模型不同 |
| 解碼 | 三種模式都用 app 的 greedy（同一組 suppress token、同一個重複迴圈切斷規則）|
| 計分 | `tools/streaming-d/score_ctc.py --s2twp`：所有文字（含參考答案）先用 OpenCC `s2twp` 轉換，只比字母與數字。配對 bootstrap：片段重抽 10,000 次，差的 2.5 % 與 97.5 % 分位數 |
| 機器 | GPU 訓練機的 GPU 1（V100），一次一個工作，fp16 |

**和已發表數字的交叉核對**：在這個讀取器與計分下，round 1 串流是聽寫 3.81 %、formosa 8.81 %、cv300 6.12 %、43 段長輸入 6.59 %；已發表的是 3.6 / 8.7 [71]（另一個計分程式 `score_c71.py` 與舊的 look-ahead 切段）、cv300 6.08 %、43 段長輸入 6.28 %（`streaming-d-ctc.md`，本機 GPU，長輸入沒有切段）。差異在計分與切段，本文所有比較都在同一個讀取器、同一台機器、同一個計分程式下配對。

## 3. 結果：最後文字的 CER %

| 輸入 | r6 離線 | round 1 串流 | r6 起點串流 | r6 起點 − round 1 [95 % 區間] | r6 起點 − r6 離線 [95 % 區間] | r6 起點兩段式 | 兩段式 − r6 離線 [95 % 區間] |
|---|---|---|---|---|---|---|---|
| 聽寫 50 段 | 3.91 | 3.81 | 3.87 | +0.06 [−0.54, +0.59]（22 段不同） | −0.03 [−1.52, +1.36] | 3.68 | −0.22 [−1.63, +1.00] |
| formosa 20 段 | 8.54 | 8.81 | **10.81** | **+2.00 [+0.67, +3.42]**（12 段不同） | **+2.27 [+0.82, +3.88]** | 10.75 | +2.20 [+0.83, +3.70] |
| cv300 | 5.33 | 6.12 | **5.33** | **−0.79 [−1.57, −0.04]**（51 段不同） | +0.00 [−0.59, +0.62] | 5.37 | +0.04 [−0.50, +0.62] |
| 43 段長輸入 | 7.12 | 6.59 | 6.11 | −0.49 [−1.32, +0.44]（27 段不同） | −1.02 [−2.14, +0.09] | 6.15 | −0.97 [−2.08, +0.13] |

其他對照 [M]：

- round 1 串流 − r6 離線：聽寫 −0.10 [−1.57, +1.25]、formosa +0.27 [−0.95, +1.58]、cv300 +0.79 [+0.00, +1.61]、長輸入 −0.53 [−1.87, +0.63]。
- 兩段式 − 串流（同一個模型）：r6 起點 −0.19 / −0.07 / +0.04 / +0.04；round 1 −0.03 / +0.00 / −0.04 / −0.04（聽寫 / formosa / cv300 / 長輸入），區間都含 0。
- stock turbo 離線（同一個讀取器）：聽寫 4.54、formosa 7.61、cv300 9.58、長輸入 11.06。
- 43 段長輸入上 r6 離線（7.12）比兩個串流版都高：同樣的切段下，離線版用的是 Whisper 一般的 log-mel 與完整 attention；區間含 0，這次沒有追原因。

### 錄音中的畫面（`stream`）

| | 聽寫：畫面上的錯字 / flicker | formosa | cv300 | 43 段長輸入 |
|---|---|---|---|---|
| round 1 | 4.25 / 1.33 % | 10.83 / 2.14 % | 43.2 / 41.4 % | 8.75 / 2.76 % |
| r6 起點 | 3.90 / 0.57 % | 12.05 / 1.28 % | 29.9 / 27.9 % | 6.77 / 1.20 % |

畫面上的錯字 = 錄音中畫面上的文字對參考答案（最相符的開頭）的錯誤比例；flicker = 畫面上的字不在該段最後文字裡的比例。cv300 的短片段幾乎只有一個錄音中的步驟，兩者都常在那一步陷入重複（`streaming-d-ctc.md` §3.2 也看到）；r6 起點少一些。committed 文字兩者都從未被收回（0 步）。字第一次出現的延遲（中位數，只算聲音時間）：聽寫 1.55 對 round 1 的 1.44 s，長輸入 0.92 對 0.74 s；變成 committed：3.46 對 3.47 s、2.87 對 2.91 s。

## 4. 與 r6 共用權重

維護者的問題：能不能只載入一份 r6，串流預覽時把一個小 LoRA 打開？

| 檢查 | 結果 [M] |
|---|---|
| adapter 大小 | 384 個 tensor、23.6 M 參數、fp16 **45.1 MiB**（47,311,166 bytes）。r6 整個模型 fp16 約 1.6 GB |
| LoRA 關掉 = r6 嗎 | 是。r6 + adapter（關掉）的完整 attention 離線解碼與 r6 本身：cv300 **300/300**、聽寫 **50/50** 段文字完全相同。PEFT 關掉 adapter 時只走原本的權重 |
| LoRA 打開 = 合併後的權重嗎 | 幾乎相同：合併成 `encoder.pt` 再跑，長輸入 43 段中 2 段、聽寫 50 段中 1 段（串流）文字不同，CER 差 −0.13 與 −0.06 點（fp16 捨入），兩段式 0–2 段不同 |
| 速度代價（V100，PyTorch + PEFT） | 不合併的 LoRA 讓錄音中的一步變慢：串流一步中位數 / p90 長輸入 **0.277 / 0.365 s**，合併後 0.149 / 0.193 s；只算 encoder 的那一步（兩段式的錄音中）0.066 / 0.085 對 0.034 / 0.045 s，約慢一倍 |
| GPU 記憶體 | r6 + adapter 串流的峰值 2.22 GB（V100，PyTorch，fp16）；r6 離線 1.63 GB |

所以模型這一邊做得到：一份 r6 加 45 MiB，就同時是 r6（LoRA 關）和串流模型（LoRA 開、block 遮罩）。但現況有兩個限制：(1) app 的離線轉寫走 CTranslate2 或 whisper.cpp，預覽走 PyTorch（或 ONNX），共用一份權重要先讓兩者在同一個引擎裡；(2) 不合併的 LoRA 在 PyTorch 裡每一步多做一次低秩乘法，encoder 慢約一倍（可以只在預覽時把 LoRA 合進去再減回來，但那就不是同時共用）。而 r6 起點的版本 formosa 比 r6 離線差 2.3 點，所以「切 LoRA」得到的串流模型在那組上不如另外載入 round 1。

## 5. 結論

- **問題的答案：否。** 從 r6 開始並沒有讓串流整體變好：Common Voice 較好（r6 本來就在 CV17 上訓練過），formosa 較差，聽寫與長輸入看不出差異。依「同樣的資料、配方、預算，只換起點」的條件，round 1（stock 起點）仍是比較穩的選擇。
- 注意：r6 的訓練資料含維護者本人的錄音（846 段 ×4，`docs/model-lineage.md`），所以 r6 起點在聽寫上本來就有「聽過這個說話者」的優勢，結果仍然沒有比較好。
- **共用權重**這件事本身成立（LoRA 關掉就是 r6，逐字相同），而且 r6 起點串流與 r6 離線在四組中三組沒有差異。如果之後要走「一份 r6 + 小 LoRA」，需要先解決 formosa 的退步（例如資料加入非 CV 的朗讀語音、或用較長的訓練），以及引擎要統一。
- 兩段式在兩個模型上都和串流的最後文字一樣（區間含 0），與 `streaming-d-ctc.md` §8 的結論一致。

## 6. 重現

```bash
# 訓練（GPU 訓練機上的 training container，GPU 1）：round 1 的 tools/streaming-c/part2_train.py，只換 --model
python3 part2_train.py --model <r6 transformers 資料夾> --root <資料根目錄> --mix <r6 train_mix.jsonl> \
  --dev <r6 dev.jsonl> --out run/main --max-minutes 125 --stop-file run/STOP
# 取出 LoRA（不合併，fp16）
python3 tools/streaming-c/r6bc_eval.py --export-adapter run/main/last.pt --out adapter.pt
# 評估：每個系統一次，四組片段（--set 名稱=manifest:音檔根目錄[:前 N 段[:最長秒數]]）
SETS="--set own=<聽寫 manifest>:<wav> --set formosa=<manifest>:<root>:20:30 --set cv300=<manifest>:<root> --set lr43=<manifest>:<root>"
python3 tools/streaming-c/r6bc_eval.py --base <r6> --lora adapter.pt --tag r6bc --modes stream,twopass $SETS --out-dir eval
python3 tools/streaming-c/r6bc_eval.py --base <r6> --tag r6 --modes offline $SETS --out-dir eval
python3 tools/streaming-c/r6bc_eval.py --base <r6> --lora adapter.pt --lora-off --tag r6loraoff --modes offline $SETS --out-dir eval
python3 tools/streaming-c/r6bc_eval.py --base <stock turbo> --encoder <round 1 encoder.pt> --tag r1 --modes stream,twopass $SETS --out-dir eval
# 計分（配對）與 LoRA 關掉的逐字比對
python3 tools/streaming-d/score_ctc.py --s2twp --base eval/r1-stream-cv300.jsonl eval/r6bc-stream-cv300.jsonl
python3 tools/streaming-c/r6bc_eval.py --same eval/r6-offline-cv300.jsonl eval/r6loraoff-offline-cv300.jsonl
```

輸出的 `.jsonl` 含轉寫文字（檔案權限 0600），不進 repository。
