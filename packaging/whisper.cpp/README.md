<!-- Copyright 2026 Iblis Lin <iblis@apache.org> -->
<!-- SPDX-License-Identifier: Apache-2.0 -->

# whisper.cpp 的 patch（串流 block-causal encoder、decoder 路徑與可開關的 adapter，#169、#170、#189）

`patches/` 是套在 **whisper.cpp v1.9.6**（commit `96ec4d9`，WhisperNib 釘選的版本）上的 `git format-patch` 系列。
它加上串流 block-causal encoder、用模型自己的 decoder 逐步解碼的文字輸出（rule pad1-e、local agreement），與它們的
C API（`include/whisper-stream.h`，目前 v3）。設計、驗證與數字：`docs/research/streaming-whispercpp-m2.md`（encoder）、
`docs/research/streaming-whispercpp-m3.md`（decoder 路徑）、`docs/research/streaming-whispercpp-189.md`（可開關的 adapter，0.4.0 的決定）。

| patch | 內容 | 檔案（行數） |
|---|---|---|
| `0001-whisper-add-block-causal-incremental-encoder-interna.patch` | 逐塊 encoder（內部） | `src/whisper.cpp` +327、`src/whisper-block.h` +58 |
| `0002-whisper-add-streaming-encoder-API-whisper-stream.h.patch` | 串流 API：causal log-mel、步驟表、30 s 切段、錯誤碼 | `include/whisper-stream.h` +157、`src/whisper-stream.cpp` +668、`src/CMakeLists.txt` +3、`CMakeLists.txt` ±1 |
| `0003-examples-add-whisper-stream-encode-test-program.patch` | 測試程式 `whisper-stream-encode` | `examples/stream-encode/stream-encode.cpp` +469、`examples/stream-encode/CMakeLists.txt` +8、`examples/CMakeLists.txt` +1 |
| `0004-whisper-add-text-decoder-over-block-encoder-output-i.patch` | 外部 encoder 輸出的 decoder（內部）：cross-attention 記憶、逐 token 解碼、alignment head 權重 | `src/whisper.cpp` +447、`src/whisper-block.h` +40 |
| `0005-whisper-decode-text-in-the-streaming-API-whisper-str.patch` | 串流 API v2：`params.decode`、`whisper_stream_get_text`／`get_tokens`、`ERR_ABORTED` | `include/whisper-stream.h` +63 / −8、`src/whisper-stream.cpp` +481 / −13 |
| `0006-examples-add-whisper-stream-decode-test-program.patch` | 測試程式 `whisper-stream-decode` | `examples/stream-decode/stream-decode.cpp` +416、`examples/stream-decode/CMakeLists.txt` +8、`examples/CMakeLists.txt` +1 |
| `0007-whisper-stream-encode-the-last-chained-block-s-look-.patch` | 連續 block 呼叫的最後一個 look-ahead 只算一次（數學上相同） | `src/whisper-stream.cpp` +9 / −2 |
| `0008-whisper-compute-only-the-new-frames-of-the-decoder-s.patch` | decoder 的 cross-attention 記憶只算新的 frame（輸出不變） | `src/whisper.cpp` +29 / −14、`src/whisper-stream.cpp` +19 / −6、`src/whisper-block.h` +4 / −1 |
| `0009-whisper-stream-encode-a-block-and-the-decoder-s-extr.patch` | block 與 decoder 的額外 look 合成一次 encoder pass（mask，數學上相同） | `src/whisper.cpp` +107 / −34、`src/whisper-stream.cpp` +42 / −12、`src/whisper-block.h` +17 / −1 |
| `0010-whisper-reuse-the-decoder-s-one-token-graph-from-pas.patch` | 單 token 的 decoder graph 在同一個記憶上重用（set_rows ＋ mask） | `src/whisper.cpp` +64 / −24 |
| `0011-whisper-add-a-LoRA-adapter-to-the-block-encoder-inte.patch` | block encoder 的執行期 LoRA（內部）：q／k／v／out／mlp 兩個線性層，alpha／rank 在載入時併進 B；`whisper_encode`／`whisper_full` 完全看不到它 | `src/whisper.cpp` +379 / −22、`src/whisper-block.h` +36 |
| `0012-whisper-stream-load-and-switch-an-encoder-adapter-wh.patch` | 串流 API v3：`whisper_stream_adapter_load`／`_free`、`whisper_stream_set_adapter`（只能在一段的開頭切換）、`ERR_ADAPTER` | `include/whisper-stream.h` +29 / −1、`src/whisper-stream.cpp` +64 |
| `0013-examples-stream-decode-adapter-offline-pass-and-over.patch` | `whisper-stream-decode` 加 `--adapter`、`--offline`（放開後的離線整段重算）、`--overlap` | `examples/stream-decode/stream-decode.cpp` +172 / −6 |

13 個 patch，合計 11 個檔；ggml 與 `include/whisper.h` 沒有改。

## 套用

```bash
git clone https://github.com/ggml-org/whisper.cpp && cd whisper.cpp
git checkout v1.9.6                         # 96ec4d9
git am <WhisperNib>/packaging/whisper.cpp/patches/*.patch
# 不要 commit 的話：git apply <WhisperNib>/packaging/whisper.cpp/patches/*.patch
cmake -B build -DGGML_VULKAN=ON             # 或 -DGGML_CUDA=ON；兩者都不加就是 CPU
cmake --build build --config Release --target whisper whisper-stream-encode whisper-stream-decode
```

**CI 與發行版都這樣建（#168、#208）**：Windows MSI（`packaging/windows/build-whispercpp.ps1`）、Linux AppImage
（`packaging/linux/build-native.sh`）與從原始碼執行的人用的 `tools/build-whispercpp-fork.sh` 都在 `96ec4d9` 上 `git am`
這個資料夾的 patch，然後要求 `git rev-parse 'HEAD^{tree}'` 等於 `WHISPER_CPP_PATCHED_TREE`（目前
`fe9bd16678ab4f07415ef5a73045abf6df8d33cd`，13 個 patch），不一樣就讓建置失敗。這個值在 `packaging/linux/pins.env` 與
`.github/workflows/windows-msi.yml`，兩處要相同（`tests/test_linux_packaging.py` 比對）。patch 檔在任何平台都用 LF 檢出
（`.gitattributes`），否則 Windows runner 的 CRLF 會讓 `git am` 失敗。

`whisper-stream.h` 會和 `whisper.h` 一起安裝。新的程式碼只用 C++11 與標準函式庫。

## 檢查

```bash
build/bin/whisper-stream-encode -m <large-v3-turbo 結構的 ggml 模型> --api-test       # 39 項誤用都要回傳預期的錯誤碼
build/bin/whisper-stream-decode -m <large-v3-turbo 結構的 ggml 模型> --api-test       # 解碼 API 的 43 項檢查
build/bin/whisper-stream-decode -m <r6 的 ggml 模型> --adapter <adapter.gguf> --api-test   # 加上 adapter 的 61 項檢查
```

adapter 檔（GGUF）由 `tools/streaming-d/wcpp_adapter.py` 從 PyTorch 的 `adapter.pt` 轉出，檔內記錄它適用的 ggml 檔的指紋
（encoder 第 0 層與第 31 層 query 權重的 FNV-1a 64），載入到別的底模會被拒絕。「放開按鍵後 adapter 關掉的離線結果與
原版 v1.9.6 逐 token 相同」的比對見 `docs/research/streaming-whispercpp-189.md`。

對 PyTorch 參考的比對見 `docs/research/streaming-whispercpp-m2.md` §7（`tools/streaming-d/wcpp_stream_ref.py`）與
`streaming-whispercpp-m3.md` §7（`tools/streaming-d/wcpp_decode_ref.py`）。

## 更新 patch

patch 由 fork 的 `block-causal-189` branch 產生（`git format-patch 96ec4d9..block-causal-189`；先前的系列在
`block-causal-m3b`，是它的前 10 個 commit）。改 patch 時整個系列一起換，並在上面的表更新行數。換完後在乾淨的 `96ec4d9`
上 `git am` 一次，確認 tree hash 與 fork branch 的相同，再把新的 tree hash 寫進 `pins.env` 與 `windows-msi.yml` 的
`WHISPER_CPP_PATCHED_TREE`（建置會檢查它；兩個 workflow 的快取 key 含 patch 檔，所以換 patch 會自動重建）。

## 授權

whisper.cpp 與 ggml 是 MIT 授權；patch 修改的是 MIT 授權的檔案，建置出的程式散布時要保留 whisper.cpp 的版權與授權聲明
（Windows MSI 的 `THIRD_PARTY_NOTICES.txt` 已收錄）。
