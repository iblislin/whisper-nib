# #71 ONNX 實驗：blockcausal1 與 r6 在 ONNX Runtime 上的結果

狀態：**量測紀錄**（2026-12-19）。規格是 issue #71 在 2026-12-18 的三則留言（實驗計畫、決策規則、兩階段補充），以及 `docs/research/streaming-integration.md`（在 `cp-71-live` 分支）。工具在 `tools/streaming-c/onnx/`。

**來源標記**：[M] = 本文的量測；[S] = 讀 onnxruntime 1.32.0 的程式或 schema、或官方說明得到的事實；[G] = **推測**，沒有量過。

## TL;DR

- **正確性（stage a）**：blockcausal1 匯出後，在 CPU execution provider（EP）上 fp32 與 PyTorch fp32 **每一步的 committed 文字完全相同**（52/52 步、40/40 片段）[M]。CUDA 上 fp16 有 9/418 步不同（292/300 片段完全相同）；原因是 onnxruntime 的 fp16 數值比 PyTorch fp16 粗（block 0 輸出與 fp32 的最大差 0.50，PyTorch fp16 是 0.067），**不是匯出錯誤**（fp32 在 CUDA 上關掉 TF32 時差 1.2e-4）[M]。根本原因沒找到。r6：fp16 CUDA 297/300 片段文字相同 [M]。
- **速度（這台：RTX 5060 Ti，8 GB）**：錄音中每一步（live step）p90，CUDA 0.32 s、WebGPU（Vulkan）0.70 s；24–29 s 的長輸入上，WebGPU 0.55 s、CUDA 0.39 s（in-place cache，見下）、PyTorch 0.17 s [M]。CPU（16 執行緒）每步中位數 5.1 s，int8 4.2 s，**完全跟不上 2 s 的預算** [M]。
- **r6 對照組（同一批 300 片段，greedy）**：real-time factor（RTF）ONNX/CUDA 0.041、CTranslate2 0.050、whisper.cpp（CUDA）0.028、ONNX/WebGPU 0.080 [M]。ONNX 在 CUDA 上**不比 CT2 慢**，比 whisper.cpp 慢約 1.45 倍。
- **GPU 記憶體是這台最緊的限制**：ONNX fp16 的 blockcausal1 峰值 3.7–4.0 GB（PyTorch app 引擎 2.6 GB），卡上只剩 4.3 GB 可用（聽寫服務與桌面已占 3.5 GB），完整跑 300 片段常常 OOM [M]。
- **stage (b)**：補充留言列的工具能力大多是真的，但**對 block 式 encoder 大多用不上**，見 §3。fusion 沒有可量到的增益；int8 只對 CPU 有用，而 CPU 本來就跟不上。
- **int8 / int4 權重（§8，2026-12-19 追加）**：WebGPU EP 能跑 4 與 8 位元的 MatMulNBits [M]。在 CUDA EP 上，int8 與 int4 對 r6 的 CER 都沒有可量到的損失；但在 WebGPU 上，r6 int8 有 4 段整段變成重複字或無關文字，CER +1.2 個百分點；blockcausal1 的 int4 在長輸入上 +1.6 個百分點 [M]。GPU 記憶體 int8 少約 0.7 GB、int4 少約 1.0–1.1 GB；在這張卡上沒有變快 [M]。Windows B 上**沒有量**。
- **決策規則**：目標機器（Windows B、GTX 1650 級）**都還沒量**，所以規則還不能下結論；這台上的數字只能說「引擎本身不是瓶頸」（r6 上 ONNX ≈ CT2）。Windows B 的量測包已備好並在測試 VM 上跑過 CPU EP。見 §5、§6。

## 1. 設定

| 項目 | 內容 |
|---|---|
| 機器 | Linux 工作站，NVIDIA GeForce RTX 5060 Ti（8 GB，量測時可用約 4.3 GB），量測的程式最多用 4 GB GPU 記憶體；CPU 量測用 16 個核心（`taskset -c 4-19`） |
| 軟體 | onnxruntime-gpu 1.32.0（CUDA EP）、onnxruntime 1.32.0 + onnxruntime-ep-webgpu 0.6.0（WebGPU EP，Dawn 走 Vulkan，裝置是同一張 NVIDIA 卡）、PyTorch 2.9.1+cu128、transformers 4.57.3、CTranslate2 4.8.1（faster-whisper 1.2.1 的引擎）、whisper.cpp v1.9.6（CUDA build） |
| blockcausal1 | round 1 的 encoder 權重（app 的 `whisper_stream_engine.py` 載入的同一個檔）加上 stock large-v3-turbo 的 decoder；規則 `pad1-e`、block 2 s、look-ahead 2 s |
| r6 | whisper-turbo-zhtw-r6 的 HF 權重（SHA-256 與發佈時的紀錄相同）；CT2 與 ggml f16 用發佈的檔案 |
| 片段 | Common Voice 17.0 zh-TW test 的 300 片段（與 r6 model card 同一份清單，從公開鏡像取得原檔）；平均 3.75 s。**短片段只會有少數幾個 live step**（k ≤ 4），所以另外把 CV 片段接成 12 段 24–29 s 的長輸入 |
| 解碼 | 全部 greedy，不用 hotwords，zh、transcribe、無時間戳。所以 CER 與 model card（beam 5、hotwords）不能直接比 |

**ONNX 的形式**（`export.py`）：`front`（conv + 位置）、`block`（一個 2 s block 加上 look-ahead，cache 是每層一個固定 1500 幀的 key/value 與 `past_len`）、`cross`、`decoder`（自己的 KV cache，另外輸出對齊用的 cross-attention 權重）。r6 是 `encoder`、`cross`、`decoder`。生成迴圈在 Python（`ortstream.py`），與 app 的 `Piece.step` 逐行對應，cache 用 IOBinding 留在裝置上。

block 圖有兩種：預設（gather，用 Range + Gather 取出已完成的幀，算法與 app 相同）與 `--cache fixed-mask`（對全部 1500 幀做 attention，未用的幀以 additive mask 遮掉）。CUDA 的量測用 `fixed-mask`，因為 gather 版在這張卡上更早 OOM；CPU 與 WebGPU 用 gather。兩種在 40 片段上與 PyTorch 的比對結果相同（都是 52/52 步）[M]。

為什麼 cache 是固定大小 [M]：照 app 的做法讓 cache 每個 block 長大，CUDA EP 的 arena 會在前 50 個片段內耗盡 4 GB（每次都是沒見過的大小，留在 arena 裡的輸出把它切碎）；把 32 層疊成一個張量也會耗盡（最後的 Concat 又多一份 245 MB）。

## 2. Stage (a)：正確性

比法與 [V] 相同：每一步的 committed 文字（以及 committed + provisional）是否與 PyTorch 完全相同。參考是 app 自己的 `whisper_stream_engine.py`。

| 比較 | 片段 | committed 相同的步 | 每一步都相同的片段 |
|---|---|---|---|
| ONNX CPU fp32 vs PyTorch CPU fp32 | 40 | **52/52** | **40/40** |
| ONNX CUDA fp16 vs PyTorch CUDA fp16 | 300 | 409/418 | 292/300 |
| PyTorch CUDA fp16：flash vs math attention（雜訊下限） | 300 | 418/418 | 300/300 |
| ONNX WebGPU fp16 vs PyTorch CUDA fp16 | 40 | 52/52 | 40/40 |
| ONNX WebGPU fp16 vs PyTorch，長輸入 | 12 | 131/154 | — |
| ONNX CUDA fp16（in-place）vs PyTorch，長輸入 | 12 | 147/154 | 6/12 |
| r6：ONNX CUDA fp16 vs PyTorch（全文） | 300 | — | 297/300 |
| r6：ONNX CPU fp32 vs PyTorch | 40 | — | 40/40 |

數值上 [M]：block 0 的輸出相對 PyTorch fp32 的最大差，ONNX CPU fp32 1.4e-4；ONNX CUDA fp32 開 TF32 0.021、關 TF32 1.2e-4；ONNX CUDA fp16 0.50（PyTorch fp16 0.067）。換 cuBLAS 的 half GEMM 選項（`ORT_CUDA_GEMM_OPTIONS`=2、4）、關掉圖最佳化、用 float16 converter 把 Softmax 或 Erf 留在 fp32，結果都一樣，所以 fp16 誤差較大的原因**沒有找到**（converter 的 block list 也可能根本沒生效，沒有確認）。

結論：**fp32 達到「committed 前綴完全相同」的標準；fp16 在 CUDA 上差 2%（9/418 步）**，CER 差 0.17 個百分點（7.29 → 7.46 %）。長輸入上的差異更多（147/154），因為 decoder 帶著越來越長的 committed 前綴，一個字不同就會一路影響下去。

## 3. Stage (b)：補充留言的說法，哪些是真的

| 說法 | 查證 | 對 blockcausal1 有沒有用 |
|---|---|---|
| transformer optimizer 會 fuse attention / LayerNorm | 真的 [S]：`onnxruntime.transformers.optimizer.optimize_model`，ORT 自己的 Whisper 工具用 `model_type="bart"`。在我們的 block 圖上 fuse 出 SkipLayerNormalization 64 個、BiasGelu 32 個，**attention 0 個**（不認得我們匯出的樣式）；decoder 直接失敗（`Graph is not a DAG`）[M] | 沒有可量到的增益：CUDA live p90 0.261 vs 0.241 s、WebGPU 0.633 vs 0.698 s（40 片段）[M]。文字不變（52/52） |
| block-causal mask 可以當 fused attention 的 mask 輸入 | 真的 [S]：`com.microsoft::MultiHeadAttention` 有 `attention_bias`、`key_padding_mask`、`past_key`/`past_value`/`past_sequence_length`；ONNX 標準 `Attention`（opset 23–25）有 `attn_mask`。標準 `Attention` 加 additive mask 在 CPU 與 CUDA EP 都原生執行，結果與 numpy 相符（fp16 CUDA 差 1.8e-4）[M] | 還沒有把整個 block 圖改成這個 op。理由：在 200 幀的 block 上 attention 只占約 10% 的運算 [G：依矩陣大小算的 FLOPs]；而且遮罩版本在 fp16 下改變數值（block 0 差 0.10，PyTorch 上量的）[M]。我們用 gather 取已完成的幀，數值與 app 相同 |
| 生成迴圈在原生程式裡跑（Whisper contrib op 或 onnxruntime-genai） | `WhisperBeamSearch` op 存在 [S]（輸入有 `decoder_input_ids`、`cross_qk_layer_head`），`convert_to_onnx.py` 用它把 encoder 與 decoder 串成一個圖 | **對 block 式 encoder 不適用**：這個 op 的 encoder 子圖從 mel 開始，沒有「已完成 blocks 的 cache」這種輸入 [S]。onnxruntime-genai **沒有查證** |
| 共用 KV cache 緩衝區 | 真的 [S]：`convert_to_onnx.py --use_decoder_masked_mha` 開 `past_present_share_buffer`，**只在 CUDA**（程式裡 `use_decoder_masked_mha and provider == "cuda"`） | 我們用 IOBinding 讓 encoder cache 原地更新（in-place）：GPU 記憶體 3722 → 3188 MiB，但最後一步 0.39 → 0.88 s（把輸出綁到既有緩衝區，每次 block 呼叫多約 35 ms）[M]。所以預設不開 |
| int8 / int4（Olive 會自動做） | int8、int4 是真的 [S]：`convert_to_onnx.py --precision int8/int4`（int4 用 k_quant / MatMulNBits）。**Olive 沒有查證** | 動態 int8（`quantize_dynamic`，MatMul）只在 CPU 試：每步中位數 5.1 → 4.2 s，仍遠超預算；committed 相同 44/52 步 [M] |
| 每個 EP 哪些 op 退回 CPU | 用 profile 量 [M] | CUDA：所有運算都在 GPU，只有形狀運算（Gather、Unsqueeze、Concat、Slice、Cast）在 CPU，占 block 的 kernel 時間約 9%。WebGPU：同樣只有形狀運算在 CPU；block 的時間 Add 27%、MemcpyFromHost 20%、MatMul 只有 8%（profile 本身會放大小 op 的比例）。DirectML、Windows ML：只能在 Windows B 量 |

另外 [S]：WebGPU EP 的官方說明列了 `enableGraphCapture` 選項；我們的形狀每步都不同，**沒有試**。

## 4. 量測

### 4.1 blockcausal1，每一步的時間（秒，中位數 / p90 / 最大）

| EP / 引擎 | 輸入 | live step | 最後一步 | 第一個 token（live） | GPU 記憶體 |
|---|---|---|---|---|---|
| PyTorch（app 引擎）CUDA fp16 | 300 短片段 | 0.165 / 0.388 / 0.540 | 0.342 / 0.503 / 0.801 | — | 2.6 GB |
| ONNX CUDA fp16 | 300 短片段 | 0.189 / 0.321 / 0.509 | 0.461 / 0.581 / 0.710 | 0.137 / 0.174（45 片段） | 3.7–4.0 GB |
| ONNX WebGPU fp16 | 300 短片段 | 0.510 / 0.700 / 0.925 | 1.093 / 1.285 / 2.638 | 0.321 / 0.491 | 3.2 GB |
| ONNX CPU fp32（16 執行緒） | 40 短片段 | 5.11 / 6.58 / 6.74 | 16.0 / 16.7 / 18.1 | 3.35 / 3.55 | RSS 7.2 GB |
| ONNX CPU int8（16 執行緒） | 40 短片段 | 4.17 / 5.02 / 5.15 | 10.3 / 13.8 / 14.7 | 2.93 / 3.56 | RSS 4.6 GB |
| PyTorch CUDA fp16 | 12 長輸入 | 0.099 / 0.172 / 2.55 | 0.103 / 0.130 | — | |
| ONNX CUDA fp16，in-place cache | 12 長輸入 | 0.208 / 0.386 / 1.13 | 0.199 / 0.405 | 0.178 / 0.320 | 3.5 GB |
| ONNX WebGPU fp16 | 12 長輸入 | 0.369 / 0.547 / 1.06 | 0.309 / 0.562 | 0.271 / 0.391 | |

說明：
- ONNX CUDA 的 300 片段步時來自 `check.py` 的完整一輪（同一個 graph，沒有暖機，所以去掉第一個片段）；`bench.py` 在這張卡上跑完整 300 片段會 OOM（停在第 45 片段左右），第一個 token 的時間取自那 45 個片段。長輸入的 ONNX CUDA 也因為 OOM 改用 in-place cache，所以它的步時包含 in-place 的額外成本（§3）。
- 長輸入的最後一步很快，因為剩下要編碼的幀很少；短片段的最後一步要把 30 s 視窗的其餘部分都編碼完。
- 長輸入的 ONNX CUDA 與 CPU 的 int8 量測同時在跑（不同核心），步時可能略偏高。
- PyTorch 長輸入的最大值 2.55 s 是第一步（PyTorch 那一輪沒有暖機）。

### 4.2 r6 對照組（300 片段，greedy）

| 引擎 | RTF | 第一個 token（中位數 / p90） | GPU 記憶體 | 與 PyTorch 文字相同 | CER |
|---|---|---|---|---|---|
| PyTorch CUDA fp16 | — | — | — | — | 5.50 % |
| ONNX CUDA fp16 | 0.0405 | 0.127 / 0.140 s | 2.5 GB | 297/300 | 5.71 % |
| CTranslate2 CUDA fp16 | 0.0503 | 0.177 / 0.188 s | 2.3 GB | 292/300 | 5.62 % |
| whisper.cpp CUDA f16 | 0.0279 | 約 0.079 s（估計） | 2.0 GB | 295/300 | 5.83 % |
| ONNX WebGPU fp16 | 0.0804 | 0.245 / 0.260 s | 2.2 GB | 294/300 | 5.71 % |
| ONNX CPU fp32（40 片段） | 2.02 | 6.05 / 6.39 s | RSS 4.6 GB | 40/40 | 3.24 % |
| ONNX CPU int8（40 片段） | 1.39 | 3.99 / 4.78 s | RSS 2.1 GB | 37/40 | 3.82 % |
| CTranslate2 CPU int8（40 片段，app 在 CPU 上的設定） | 1.62 | 5.76 / 6.64 s | RSS 3.0 GB | — | 2.94 % |

說明：CT2 4.8 的 `Whisper.generate` 沒有逐 token 的 callback，所以它的第一個 token 是另外量的（特徵、encode、只產生一個 token 的 generate）。whisper.cpp 只印出累計時間，RTF 是（總時間 − 載入）/ 聲音長度，第一個 token 用一次 encode 加一次 decode 的平均估計。CER 只算字母與數字，不做簡繁轉換。各引擎之間文字不同的片段只有 3–11 個，CER 差在 0.33 個百分點以內。

## 5. 決策規則套用到現在量得到的東西

規則（issue #71）：看 ONNX 在**目標機器**（Windows B、GTX 1650 級）上是否守得住 2 s 的步預算（step p90 約 0.5 s 以內）。

| 規則的條件 | 現在知道的 |
|---|---|
| Windows B 上 blockcausal1 的 step p90 | **沒有量**（量測包已備好，§6） |
| GTX 1650 級 GPU 上的 step p90 | **沒有量**；這裡沒有這種卡 |
| r6 上 ONNX 與 whisper.cpp/CT2 比 | 這台 CUDA 上：ONNX 0.041、CT2 0.050、whisper.cpp 0.028。**ONNX 不比 CT2 慢，比 whisper.cpp 慢約 1.45 倍**，不到「數倍」 [M]。WebGPU 上 ONNX 0.080，比 whisper.cpp（CUDA）慢約 2.9 倍，但兩者後端不同 |

這台的數字能說的：
- 在一張快的 NVIDIA 卡上，ONNX/CUDA 的 live step p90 0.32 s（長輸入 0.39 s，含 in-place 成本），**在 0.5 s 以內**；WebGPU 0.70 s（長輸入 0.55 s），**已經超過**。Windows B 的 AMD 卡只能走 WebGPU、DirectML 或 Windows ML，所以 WebGPU 在這張比 GTX 1650 快很多的卡上都超過，是目前最值得注意的訊號 [M]。至於 GTX 1650 會慢多少，沒有量 [G：它沒有 tensor core，fp16 的算力遠低於這張卡]。
- r6 上 ONNX 與 CT2 差不多快，所以**如果**目標機器上 blockcausal1 超出預算，照規則比較可能落在第三種情況（模型對那台機器太重），而不是引擎的問題；但這要等 Windows B 上同時量到 WebGPU/DirectML 的 ONNX 與 whisper.cpp（Vulkan）才能確定。
- CPU 完全不可行（每步 4–5 s，int8 也一樣），與設計草稿 §4 的推測一致。

**現在不能下的結論**：要不要 patch CTranslate2 或 whisper.cpp。缺的是 Windows B 的數字。

## 6. 還缺什麼

1. **Windows B**（維護者的 AMD Windows 機器）：DirectML、Windows ML、WebGPU（D3D12）上的 blockcausal1 步時與 r6 對照組，以及 app 內附 whisper.cpp（Vulkan）的 r6 RTF。量測包與步驟在 `tools/streaming-c/onnx/windows/`（`bundle.py` 產生資料夾，`run_windows_b.ps1` 執行）。在 Windows 測試 VM（Windows Server 2022、4 核、無 GPU）上試過：CPU EP 跑得動，文字與 Linux 相同（blockcausal1 5/5 步、r6 4/4 片段）；DirectML 找不到裝置時 onnxruntime 會**默默退回 CPU**，bench 現在會偵測並標記；WebGPU 找不到 adapter；app 的 `whisper-server.exe` 跑得動（2/2 片段文字相同）；Windows ML 需要先安裝 Windows App SDK 2.3 runtime，VM 上沒有，所以 catalog 那一步只驗證到「失敗時有清楚的訊息，不會卡住」；Windows ML 內含的 DirectML 在 VM 上只找到軟體 adapter（Microsoft Basic Render Driver），在那上面以原生錯誤 0xC0000409 結束，bench 現在優先選真的顯示卡。
2. **GTX 1650 級的 GPU**：這裡沒有。
3. **GPU 記憶體**：ONNX 路徑比 PyTorch 多用約 1.1–1.4 GB，在這台與聽寫服務共用的 8 GB 卡上就是會不會 OOM 的差別。要降低，需要不靠「把輸出綁到既有緩衝區」的原地更新（例如 `MultiHeadAttention` 的 past/present 共用緩衝區），這次沒有做。
4. **fp16 在 onnxruntime 上數值較粗的原因**：沒有找到。
5. **把 block 圖改成 fused attention op**（`Attention`-23 或 `MultiHeadAttention`）：只驗證了 op 本身能跑；整個圖沒有改。
6. onnxruntime-genai 與 Olive：沒有查證。

## 7. 重現

```bash
# 匯出（fp16 在 CUDA 上 trace；fp32 在 CPU 上）
python tools/streaming-c/onnx/export.py blockcausal --base <large-v3-turbo HF 資料夾> --encoder <round 1 encoder.pt> --out models/bc1-fp16 --cache fixed-mask
python tools/streaming-c/onnx/export.py full --base <r6 HF 資料夾> --out models/r6-fp16
# 正確性：app 引擎與 ONNX 各跑一輪，再比對
python tools/streaming-c/onnx/check.py run --engine torch --kind blockcausal ... --out torch.jsonl
python tools/streaming-c/onnx/check.py run --engine ort --kind blockcausal --model models/bc1-fp16 --ep cuda ... --out ort.jsonl
python tools/streaming-c/onnx/check.py compare torch.jsonl ort.jsonl
# 速度
python tools/streaming-c/onnx/bench.py --model models/bc1-fp16 --ep cuda|webgpu|cpu ... --out rows.jsonl
python tools/streaming-c/onnx/r6_engines.py ct2|whispercpp ...
python tools/streaming-c/onnx/optimize.py fuse|int8 --src ... --out ...
```

輸出的 `.jsonl` 含轉寫文字，不進 repository。

## 8. int8 / int4 權重（2026-12-19 追加）

問題：GPU 路徑上改用 int8 或 int4 權重，CER 會差多少（第一優先），速度與記憶體又如何。之前 ONNX 只在 GPU 上試過 fp16，int8 只在 CPU 上試過。

### 8.1 做法

- **量化方式**（`quantize.py`）：每個「權重是常數」的 MatMul 換成 `com.microsoft::MatMulNBits`（weight-only：activation 仍是 fp16，只有權重存成 8 或 4 位元，每 32 列一組 scale 與 zero point）。設定照抄 onnxruntime 自己的 Whisper 匯出工具（`onnxruntime/transformers/models/whisper/convert_to_onnx.py`：k_quant、block 32、非對稱、只處理 MatMul、位元數逐個 node 指定）[S]。attention 裡兩個 activation 相乘的 MatMul 與 `front` 的卷積不動。結果：blockcausal1 的 block 圖 256 個 MatMul 中 192 個換掉，decoder 49 個中 33 個（含輸出 logits 的投影），r6 encoder 同 block [M]。檔案大小（MiB，fp16 → int8 → int4）：block 1201 → 658 → 348，decoder 430 → 293 → 215，r6 encoder 1215 → 672 → 362 [M]。
- **哪個 EP 真的跑得動**：用只有一個 MatMul 的小圖（fp16，K=256，N=384，M = 1、7、200），開 profiling 看每個 node 實際在哪個 provider 上執行 [M]：
  - MatMulNBits 4 與 8 位元、block 16/32/64/128、對稱與非對稱、k_quant：**WebGPU EP（onnxruntime-ep-webgpu 0.6.0）與 CUDA EP 全部在 GPU 上執行**。
  - 動態 int8（`quantize_dynamic`：DynamicQuantizeLinear + MatMulInteger）：這兩個 op 在 WebGPU 與 CUDA 下都**退回 CPU EP**，所以不做。
  - weight-only QDQ int8（DequantizeLinear → MatMul）：WebGPU 兩個 node 都在 GPU 上但沒有合併；CUDA 會把它合成 MatMulNBits。沒有繼續做，因為 MatMulNBits 已經涵蓋。
  - 同一張小圖上 WebGPU 的 fp16 MatMul 本身就比 CUDA 粗（與 fp32 的最大差 0.011 vs 0.0015，M=7）。
- **CER**：在這台的 NVIDIA 卡上量，accuracy 與是哪張 GPU 無關（但與 EP 有關，見 8.3）。同一批 300 片段，greedy；fp16 對照組是同一天重跑的（與前一天存下的 fp16 結果逐段相同）。配對 bootstrap：片段重抽 10000 次，int − fp16 的 CER 差的 2.5 % 與 97.5 % 分位數。程式：`score.py`。
- **長輸入**：§4 的 12 段長輸入沒有參考文字，所以另做一組：`longset.py` 把 300 片段依序接起來（片段間 0.3 s 靜音），到 24 s 以上就切一段、不超過 29 s，參考文字就是各片段文字相接。得到 43 段（1134.5 s，用到 300 段中的 283 段）。committed 文字的 CER 與 flicker 主要看這組，因為 3–4 s 的短片段最多只有一個 live step。
- **committed CER**：每段最後一個 live step 時已 committed 的文字，與參考文字「最接近的開頭」比的編輯距離 ÷ committed 字數，也就是使用者還在說話時、畫面上已不會再改的字錯多少。**flicker**：每一步顯示的文字（committed + provisional）中，下一步不再出現在同一位置的字數（顯示長度 − 共同前綴），加總後 ÷ 該段最後文字的字數。這與 `streaming-integration.md` [V] 的「畫面上的錯字」定義不完全相同。
- blockcausal1 在 WebGPU 上都用 `--inplace`（§3），因為 fp16 不用時峰值超過這次的 3 GB 上限；同一個 fp16 模型用與不用 `--inplace`，300 片段的文字逐步相同 [M]。

### 8.2 CER（WebGPU，這台的 NVIDIA 卡，Vulkan）

| 模型 | 精度 | CER | 與 fp16 的差 [95 % 區間] | 與 fp16 錯誤數不同的片段 | committed CER | flicker |
|---|---|---|---|---|---|---|
| r6 | fp16 | 5.71 % | — | — | — | — |
| r6 | int8 | 6.91 % | **+1.21** [+0.08, +2.77] | 7 | — | — |
| r6 | int4 | 6.58 % | +0.87 [−0.45, +2.47] | 28 | — | — |
| blockcausal1，300 短片段 | fp16 | 7.21 % | — | — | 2.65 %（113 字） | 37.3 % |
| blockcausal1，300 短片段 | int8 | 7.33 % | +0.12 [−0.38, +0.72] | 9 | 2.88 %（104 字） | 36.2 % |
| blockcausal1，300 短片段 | int4 | 7.66 % | +0.46 [−0.35, +1.28] | 37 | 1.92 %（104 字） | 26.4 % |
| blockcausal1，43 長輸入 | fp16 | 6.86 % | — | — | 6.65 %（1971 字） | 24.4 % |
| blockcausal1，43 長輸入 | int8 | 6.68 % | −0.18 [−0.45, +0.04] | 5 | 6.49 % | 25.1 % |
| blockcausal1，43 長輸入 | int4 | 8.50 % | **+1.64** [+0.26, +3.61] | 24 | 8.27 % | 24.6 % |

所有 run 的 committed 文字都沒有被收回過（0 次）[M]。短片段的 committed CER 只有約 100 字，不足以比較。

### 8.3 同一批權重在 CUDA EP 上

| 模型 | 精度 | CER | 與 CUDA fp16 的差 [95 % 區間] |
|---|---|---|---|
| r6 | fp16 | 5.71 % | — |
| r6 | int8 | 5.83 % | +0.12 [−0.20, +0.49] |
| r6 | int4 | 5.54 % | −0.17 [−0.77, +0.42] |
| blockcausal1，300 短片段 | fp16（fixed-mask 圖，§2） | 7.46 % | — |
| blockcausal1，300 短片段 | int8 | 7.41 % | −0.04 [−0.30, +0.22] |
| blockcausal1，300 短片段 | int4 | 7.83 % | +0.37 [−0.61, +1.37] |

blockcausal1 的 CUDA fp16 對照組是 §2 那一輪（fixed-mask 圖；int 版本是 gather 圖，兩者在 CPU fp32 上逐步相同，§1）。

**這是這一節最重要的結果**：r6 int8 在 WebGPU 上多出的錯誤，幾乎全部來自 4 段整段壞掉的輸出（重複同一個字，例如「真真真真真」，或與聲音無關的短句）；同一個 int8 模型在 CUDA 上沒有這種情形，CER 只差 +0.12 [M]。r6 int4 在 WebGPU 上的錯誤則多是提早結束（整段只輸出「不」），在 CUDA 上沒有可量到的差 [M]。所以 **r6 在 WebGPU 上的損失主要不是量化本身，而是 WebGPU 的 MatMulNBits 計算方式**造成的 [G：CUDA 與 WebGPU 用的是同一份權重檔，差別只在 EP；WebGPU 的累加精度較粗，見 8.1 的小圖，但沒有查到 kernel 層級的原因]。blockcausal1 的 int4 則在兩個 EP 上差不多（短片段 +0.37 與 +0.46，區間都含 0），比較像是量化本身的代價 [M]；長輸入只在 WebGPU 上量過。

### 8.4 速度與記憶體（這台，WebGPU）

| 模型 | 精度 | live step p90 | 最後一步 p90 | r6 RTF | GPU 記憶體（整個 process 的峰值） | RSS |
|---|---|---|---|---|---|---|
| r6 | fp16 / int8 / int4 | — | — | 0.086 / 0.058 / 0.056 | 2248 / 1577 / 1207 MiB | 1904 / 574 / 590 MiB |
| blockcausal1，短片段 | fp16 / int8 / int4 | 0.912 / 0.857 / 0.727 s | 2.89 / 2.99 / 2.45 s | — | 2838 / 2127 / 1757 MiB | 2380 / 683 / 709 MiB |
| blockcausal1，長輸入 | fp16 / int8 / int4 | 0.749 / 0.746 / 0.715 s | 0.92 / 0.91 / 0.86 s | — | 2887 / 2176 / 1806 MiB | 2355 / 679 / 676 MiB |

- 記憶體：int8 少約 0.7 GB，int4 少約 1.0–1.1 GB [M]。
- 速度：blockcausal1 的 live step 在這張卡上幾乎沒有變快（長輸入 p90 0.75 → 0.72 s）；r6 的 RTF 快約 1/3 [M]。這次的 blockcausal1 都開 `--inplace`，所以 fp16 的步時比 §4.1 慢（短片段 p90 0.91 vs 0.70 s）。
- 量測時聽寫服務與其他程式也在用同一張卡，步時只能當作參考。GPU 記憶體是每 0.5 s 取樣一次 nvidia-smi 的單一 process 用量，可能漏掉很短的高峰。

### 8.5 Windows B

**沒有量**：量測當時連到 Windows B 的通道不通。GTX 1650 上 int8 / int4 的步時、最後一步、GPU 記憶體與 r6 RTF 都還缺。

### 8.6 結論

- **int8 值不值得**：在 CUDA 上幾乎沒有 CER 代價，GPU 記憶體少約 0.7 GB；但在 WebGPU（Windows B 唯一可用的 GPU 路徑）上 r6 會出現整段壞掉的輸出（+1.2 個百分點，區間不含 0），blockcausal1 則沒有可量到的差異。所以在 WebGPU 上，int8 只有在 Windows B 量到明顯的速度或記憶體好處、而且先查清楚壞掉的原因之後才值得。
- **int4 的 CER 代價**：在 CUDA 上 r6 沒有可量到的代價，blockcausal1 短片段 +0.4（區間含 0）；在 WebGPU 上，blockcausal1 長輸入 +1.6 個百分點（區間 +0.3 到 +3.6，committed CER 6.7 → 8.3 %），短片段與 r6 約 +0.5 到 +0.9 但區間含 0；換來約 1 GB 的 GPU 記憶體。

### 8.7 重現

```bash
python tools/streaming-c/onnx/quantize.py --src models/bc1-fp16 --out models/bc1-q8 --bits 8     # --bits 4 同理；--out 必須是新資料夾
python tools/streaming-c/onnx/longset.py --clips cv300/manifest.jsonl --audio cv300/wav --out longref
python tools/streaming-c/onnx/bench.py --model models/bc1-q8 --clips longref/manifest.jsonl --audio longref/wav --ep webgpu --inplace --out lr-q8.jsonl
python tools/streaming-c/onnx/score.py --clips longref/manifest.jsonl --base lr-fp16.jsonl lr-q8.jsonl lr-q4.jsonl
```

`quantize.py` 拒絕寫進非空的資料夾：`onnx.save_model` 會**接在**既有的 external data 檔後面寫，寫進舊資料夾會把新舊權重混在一起（量測時發生過一次）。
