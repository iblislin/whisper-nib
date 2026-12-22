<!-- Copyright 2026 Iblis Lin <iblis@apache.org> -->
<!-- SPDX-License-Identifier: Apache-2.0 -->

# #208 r7.1 的串流預覽 adapter（whisper-turbo-zhtw-r7.1-blockcausal1）

狀態：**量測紀錄**（2026-12-22）。維護者 2026-12-21 決定 r7.1 是最新的可下載模型，所以它需要自己的預覽 adapter：
adapter 綁在訓練時的底模權重上（GGUF 版帶底模檔的指紋，載入到別的模型會被拒絕），r6-blockcausal1 不能接在 r7.1 上。
做法照抄 [`streaming-r6-start.md`](streaming-r6-start.md) 的 r6-blockcausal1，**只換起點**。工具：
`cp-71-live` 分支的 `tools/streaming-c/part2_train.py`（訓練）、`tools/streaming-c/r6bc_eval.py`（評估）、
`tools/streaming-d/score_ctc.py --s2twp`（計分）、`tools/streaming-d/wcpp_adapter.py`（GGUF）。

**來源標記**：[M] = 本文的量測；[R6] = `streaming-r6-start.md` 已發表的數字（本文用同一份讀取器與計分程式重算，結果相同）。

## TL;DR

- **訓練**：r7.1（合併後的權重，`model.safetensors` sha256 開頭 `5295bcdafbeeda45`）＋與 r6-blockcausal1 相同的資料、配方、
  125 分鐘預算；**1,232 步、127.4 分鐘**，因時間上限結束（r6-blockcausal1：1,210 步）[M]。
- **與 r6-blockcausal1 比：看不出差異**。串流最後文字的 CER 差，聽寫 +0.32、formosa −0.47、cv300 −0.08、43 段長輸入 −0.22，
  四組的區間都含 0 [M]。
- **與 r7.1 離線比**：聽寫與 cv300 的區間含 0；formosa +0.73 [+0.00, +1.66]、長輸入 −1.06 [−2.25, +0.00]，兩組都剛好碰到 0
  （邊界）[M]。app 在放開按鍵後會關掉 adapter、由 r7.1 重算最終文字（#189 方案 A），所以這些差只影響錄音中的預覽。
- **adapter 關掉＝r7.1**：cv300 300/300、聽寫 50/50 段文字完全相同 [M]。
- **whisper.cpp fork**（patch 0001–0013，API v3）：r7.1 的 f16 與 q8_0 都 `--api-test` 61/61；一段公開的長輸入（24.8 秒）上，
  adapter 開著的串流最後文字與 PyTorch 引擎**完全相同**（f16、q8_0 都是）；r6-blockcausal1 的 adapter 載入到 r7.1 被拒絕 [M]。
- **發佈**：GGUF adapter 在 2026-12-22 公開（[model card](../models/whisper-turbo-zhtw-blockcausal1-adapter.md)）；完整的一組檔案
  （合併權重、`encoder.pt`、ggml）只放在私人 Hugging Face repo `iblislin/whisper-turbo-zhtw-r7.1-blockcausal1`，組成與 r6-blockcausal1 相同。

## 1. 設定

| 項目 | 內容 |
|---|---|
| 起點 | r7.1 的 best-dev 檢查點合併後的 transformers 權重（與發佈的 r7.1 同一份）。encoder 與 decoder 都是 r7.1 的 |
| 訓練 | 與 r6-blockcausal1 **同一份** `part2_train.py`（含它的 dev 解碼 448 位置上限），`--mode probe` 的預設值：LoRA rank 32、alpha 64，只加在 encoder 的 q/k/v/out/fc1/fc2；lr 2e-4；batch 8、accumulation 2；`--max-minutes 125`。命令列與 r6-blockcausal1 只差 `--model` |
| 訓練資料 | 與 round 1、r6-blockcausal1 完全相同：r6 檢查過的混合資料中去掉維護者本人聲音的列，72,681 列；接成 8–28 s 的視窗 |
| 實際跑了 | 冒煙測試（4 步）通過後，1,232 步、127.4 分鐘，一次啟動 |
| 機器 | GPU 訓練機的 GPU 1（V100），一次一個工作，fp16 |
| 結果的權重 | 不合併的 LoRA adapter（384 個 tensor、23.6 M 參數、fp16 47,311,166 bytes，sha256 開頭 `7ff06945a0035edd`）；GGUF 版（47,217,376 bytes），指紋是發佈的 r7.1 ggml f16（`fnv1a64:18e2f503ad8ecb11`）與 q8_0（`fnv1a64:4444cf00cc7ce0d8`）；另有合併後的 HF 權重、`encoder.pt`、ggml f16／q8_0 |

### 訓練中的 dev CER %（Common Voice 17 dev 40 個視窗，greedy）

`stream` 是 2 s block + 2 s look-ahead、local agreement、舊的 `base` 規則，其餘是離線一次解碼。

| 步數 | full-pad | full | c2 | c2-l2 | c1-l1 | stream |
|---|---|---|---|---|---|---|
| r7.1 起點，0 | 6.04 | 7.57 | 84.85 | 52.38 | 76.39 | 32.31 |
| 400 | 5.32 | 6.12 | 7.90 | 6.04 | 6.29 | 9.91 |
| 800 | 6.53 | 6.20 | 7.33 | 5.80 | 5.32 | 6.20 |
| 1,232（最後） | 5.48 | 5.24 | 7.09 | 4.92 | 5.48 | **8.46** |
| r6-blockcausal1 最後（1,210）[R6] | 5.40 | 5.40 | 7.09 | 5.16 | 5.08 | 9.27 |

40 個視窗的 dev `stream` 指標在步數之間起伏很大（800 步 6.20、最後 8.46），所以下面的評估才是判斷依據。

## 2. 評估方式

與 `streaming-r6-start.md` §2 **完全相同**：同四組片段（維護者聽寫 50 段、formosa 前 20 段（30 s 以內）、cv300、43 段長輸入）、
app 的 `whisper_stream_engine.Piece.step`（規則 `pad1-e`）與即時切段、app 的 greedy、`score_ctc.py --s2twp`、配對 bootstrap
10,000 次。r6-blockcausal1 與 r6 的輸出用 2026-12-19 那次評估的檔案（同一個讀取器版本），和本次的 r7.1 系統配對計分。

**控制**：同一個計分程式重算 r6-blockcausal1 串流對 r6 離線，得到聽寫 −0.03 [−1.52, +1.36]、formosa +2.27 [+0.82, +3.88]、
cv300 +0.00 [−0.59, +0.62]、長輸入 −1.02 [−2.14, +0.09]，與 [R6] 發表的數字逐位相同 [M]。

## 3. 結果：最後文字的 CER %

| 輸入 | r7.1 離線 | r6-blockcausal1 串流 | **r7.1-blockcausal1 串流** | 本模型 − r7.1 離線 [95 % 區間] | 本模型 − r6-blockcausal1 [95 % 區間] | 本模型兩段式 | 兩段式 − r7.1 離線 [95 % 區間] |
|---|---|---|---|---|---|---|---|
| 聽寫 50 段 | 3.59 | 3.87 | 4.19 | +0.60 [−0.29, +1.71]（22 段不同） | +0.32 [−0.19, +0.81]（11 段不同） | 3.94 | +0.35 [−0.54, +1.31] |
| formosa 20 段 | 9.61 | 10.81 | 10.35 | +0.73 [+0.00, +1.66]（11 段不同） | −0.47 [−1.18, +0.19]（10 段不同） | 10.28 | +0.67 [−0.20, +1.68] |
| cv300 | 5.08 | 5.33 | 5.25 | +0.17 [−0.48, +0.79]（26 段不同） | −0.08 [−0.71, +0.51]（26 段不同） | 5.25 | +0.17 [−0.48, +0.79] |
| 43 段長輸入 | 6.95 | 6.11 | 5.88 | −1.06 [−2.25, +0.00]（25 段不同） | −0.22 [−1.00, +0.51]（23 段不同） | 5.88 | −1.06 [−2.21, +0.00] |

其他對照 [M]：

- r7.1 離線 − r6 離線（同一個讀取器）：聽寫 −0.32 [−1.21, +0.21]、formosa +1.07 [+0.20, +2.08]、cv300 −0.25 [−0.89, +0.38]、
  長輸入 −0.18 [−1.18, +0.86]。formosa 上 r7.1 本身就比 r6 高約 1 點，所以本模型對 r6-blockcausal1 在 formosa 的 −0.47 不是退步。
- r6-blockcausal1 串流 − r7.1 離線：聽寫 +0.29 [−0.71, +1.48]、formosa +1.20 [+0.08, +2.35]、cv300 +0.25 [−0.50, +1.00]、
  長輸入 −0.84 [−1.84, +0.13]。
- 兩段式 − 串流（同一個模型）：聽寫 −0.25 [−0.67, +0.04]、formosa −0.07 [−0.50, +0.38]、cv300 0.00（300 段全同）、
  長輸入 0.00 [−0.26, +0.23]。
- 43 段長輸入上 r7.1 離線（6.95）比兩個串流版都高，r6 那次也一樣（7.12）；同樣的切段下離線版用的是 Whisper 一般的 log-mel
  與完整 attention。這次也沒有追原因。

### 錄音中的畫面（`stream`）

| | 聽寫：畫面上的錯字 / flicker | formosa | cv300 | 43 段長輸入 |
|---|---|---|---|---|
| r6-blockcausal1 | 3.90 / 0.57 % | 12.05 / 1.28 % | 29.9 / 27.9 % | 6.77 / 1.20 % |
| r7.1-blockcausal1 | 4.26 / 0.42 % | 11.33 / 1.03 % | **7.52 / 5.35 %** | 6.30 / 0.67 % |

定義同 [R6]。cv300 的短片段幾乎只有一個錄音中的步驟；r6-blockcausal1 常在那一步陷入重複，r7.1 起點的少很多。
committed 文字兩者都從未被收回（0 步）。字第一次出現的延遲（中位數，只算聲音時間）：聽寫 1.56 對 1.55 s，長輸入 0.94 對 0.92 s；
變成 committed：3.48 對 3.46 s、2.88 對 2.87 s。

## 4. 與 r7.1 共用權重

| 檢查 | 結果 [M] |
|---|---|
| adapter 大小 | 384 個 tensor、23.6 M 參數、fp16 **45.1 MiB**（47,311,166 bytes），與 r6-blockcausal1 相同 |
| LoRA 關掉 = r7.1 嗎 | 是。完整 attention 離線解碼，cv300 **300/300**、聽寫 **50/50** 段文字與 r7.1 本身完全相同 |
| LoRA 打開 = 合併後的權重嗎 | 幾乎相同：合併成 `encoder.pt` 再跑，長輸入 43 段中 1 段（CER −0.04）、聽寫 50 段中 2 段（0.00）文字不同（fp16 捨入）；兩段式同樣是 1 段與 2 段不同（−0.04、0.00） |
| GPU 記憶體 | r7.1 + adapter 串流的峰值 2.22 GB（V100，PyTorch，fp16）；r7.1 離線 1.63 GB；合併版 2.17 GB |

## 5. whisper.cpp fork 的檢查

app 之後要走 fork 的 server（#208 的 patch 0014，尚未寫）；這裡用現有的 `whisper-stream-decode --adapter`（patch 0011–0013，
API v3）檢查 adapter 本身。模型檔是**發佈的** r7.1 ggml：f16 sha256 `bb0ff89cf84b9e4e…`、q8_0 `c4bbc345b1ee1ddb…`
（本機用 `convert-h5-to-ggml.py` 與 fork 的 `whisper-quantize` 重轉，與發佈檔逐位元相同）。片段：43 段長輸入的第一段
（Common Voice 片段依序接成，24.8 s，公開資料）。後端：CPU（`-ng`）；工作站的顯示卡當時被執行中的聽寫服務佔用約 4.7 GB，
Vulkan 版配置不到記憶體。

| 檢查 | 結果 [M] |
|---|---|
| `--api-test`（r7.1 f16、q8_0，各載入本 adapter） | `{"api_test": "PASS", "checks": 61, "failed": 0}`，兩種都是 |
| 串流（adapter 開）最後文字 | f16 與 q8_0 **完全相同**，也與 PyTorch 引擎同一段的最後文字**完全相同**；CER 6.56 % |
| 放開後的離線 pass（同一個 context、adapter 關、`whisper_full`） | CER 6.56 % |
| 負對照：r6-blockcausal1 的 adapter 載入到 r7.1 f16 | 拒絕：`the model's fingerprint fnv1a64:18e2f503ad8ecb11 is not among the adapter's base models` … `made for another base model` |
| 對照：r7.1 不載 adapter、只開 block 遮罩 | f16 只輸出一半的字（CER 55.7 %）；q8_0 這段則是 6.56 %。只有一段片段，不足以說明底模在 block 遮罩下的品質，只說明 adapter 有被套用（f16 的輸出改變了） |

**另外看到的問題（沒有追）**：Vulkan 記憶體不足時，q8_0 那次在 `whisper_full` 的 KV cache 配置失敗後 segfault（exit 139），
沒有回傳錯誤碼。#208 的 server 若要「f16 配置失敗就退回 q8_0」，這條路徑需要先確認不會當掉。

## 6. 結論

- r7.1-blockcausal1 與 r6-blockcausal1 在四組上都看不出差異，錄音中的畫面（尤其短片段的重複）比較好；adapter 關掉就是 r7.1，
  fork 的 API 與指紋檢查都過。它可以照 #208 的設計（r7.1 ＋ 可開關的 adapter，放開後 r7.1 重算）取代 r6-blockcausal1，
  接進 app 是 #208 的工作。
- 資料授權與 r6-blockcausal1 相同（Common Voice 25 的模型標註、NTUML2021 尚待維護者決定），所以權重只放在私人 repo。

## 7. 重現

```bash
# 訓練（GPU 訓練機上的 training container，GPU 1）：r6-blockcausal1 的命令，只換 --model
python3 part2_train.py --model <r7.1 transformers 資料夾> --root <資料根目錄> --mix <r6 train_mix.jsonl> \
  --dev <r6 dev.jsonl> --out run/main --max-minutes 125 --stop-file run/STOP
python3 tools/streaming-c/r6bc_eval.py --export-adapter run/main/last.pt --out adapter.pt
# 評估：SETS 同 streaming-r6-start.md §6
python3 tools/streaming-c/r6bc_eval.py --base <r7.1> --lora adapter.pt --tag r71bc --modes stream,twopass $SETS --out-dir eval
python3 tools/streaming-c/r6bc_eval.py --base <r7.1> --tag r71 --modes offline $SETS --out-dir eval
python3 tools/streaming-c/r6bc_eval.py --base <r7.1> --lora adapter.pt --lora-off --tag r71loraoff --modes offline $SETS --out-dir eval
python3 tools/streaming-c/r6bc_eval.py --base <r7.1> --encoder run/main/encoder.pt --tag r71bcmerged --modes stream,twopass $SETS --out-dir eval
python3 tools/streaming-d/score_ctc.py --s2twp --base <r6bc 的 eval>/r6bc-stream-cv300.jsonl eval/r71bc-stream-cv300.jsonl
# GGUF（指紋取自發佈的 r7.1 ggml 檔）
python3 tools/streaming-d/wcpp_adapter.py convert --adapter adapter.pt --base ggml-whisper-turbo-zhtw-r7.1-f16.bin \
  --base ggml-whisper-turbo-zhtw-r7.1-q8_0.bin --out r7.1-blockcausal1-adapter.gguf \
  --name whisper-turbo-zhtw-r7.1-blockcausal1 --base-name whisper-turbo-zhtw-r7.1 --license other
# fork 檢查
whisper-stream-decode -m ggml-whisper-turbo-zhtw-r7.1-f16.bin -ng --adapter r7.1-blockcausal1-adapter.gguf --api-test
whisper-stream-decode -m ggml-whisper-turbo-zhtw-r7.1-f16.bin -ng --adapter r7.1-blockcausal1-adapter.gguf \
  -f long_00.f32 -o stream.jsonl --offline offline.jsonl
```

輸出的 `.jsonl` 含轉寫文字（檔案權限 0600），不進 repository。
