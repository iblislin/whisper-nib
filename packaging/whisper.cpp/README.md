<!-- Copyright 2026 Iblis Lin <iblis@apache.org> -->
<!-- SPDX-License-Identifier: Apache-2.0 -->

# whisper.cpp 的 patch（串流 block-causal encoder，#169）

`patches/` 是套在 **whisper.cpp v1.9.6**（commit `96ec4d9`，WhisperNib 釘選的版本）上的 `git format-patch` 系列。
它加上串流 block-causal encoder 與它的 C API（`include/whisper-stream.h`）。設計、驗證與數字：
`docs/research/streaming-whispercpp-m2.md`。

| patch | 內容 | 檔案（行數） |
|---|---|---|
| `0001-whisper-add-block-causal-incremental-encoder-interna.patch` | 逐塊 encoder（內部） | `src/whisper.cpp` +327、`src/whisper-block.h` +58 |
| `0002-whisper-add-streaming-encoder-API-whisper-stream.h.patch` | 串流 API：causal log-mel、步驟表、30 s 切段、錯誤碼 | `include/whisper-stream.h` +157、`src/whisper-stream.cpp` +668、`src/CMakeLists.txt` +3、`CMakeLists.txt` ±1 |
| `0003-examples-add-whisper-stream-encode-test-program.patch` | 測試程式 `whisper-stream-encode` | `examples/stream-encode/stream-encode.cpp` +469、`examples/stream-encode/CMakeLists.txt` +8、`examples/CMakeLists.txt` +1 |

合計 9 個檔、+1,692 / −1 行；ggml 與 `include/whisper.h` 沒有改。

## 套用

```bash
git clone https://github.com/ggml-org/whisper.cpp && cd whisper.cpp
git checkout v1.9.6                         # 96ec4d9
git am <WhisperNib>/packaging/whisper.cpp/patches/000*.patch
# 不要 commit 的話：git apply <WhisperNib>/packaging/whisper.cpp/patches/000*.patch
cmake -B build -DGGML_VULKAN=ON             # 或 -DGGML_CUDA=ON；兩者都不加就是 CPU
cmake --build build --config Release --target whisper whisper-stream-encode
```

`whisper-stream.h` 會和 `whisper.h` 一起安裝。新的程式碼只用 C++11 與標準函式庫。

## 檢查

```bash
build/bin/whisper-stream-encode -m <large-v3-turbo 結構的 ggml 模型> --api-test       # 39 項誤用都要回傳預期的錯誤碼
```

對 PyTorch 參考的比對見 `docs/research/streaming-whispercpp-m2.md` §7（`tools/streaming-d/wcpp_stream_ref.py`）。

## 更新 patch

patch 由 fork 的 `block-causal-m2` branch 產生（`git format-patch 96ec4d9..block-causal-m2`）。改 patch 時三個檔一起換，
並在上面的表更新行數。

## 授權

whisper.cpp 與 ggml 是 MIT 授權；patch 修改的是 MIT 授權的檔案，建置出的程式散布時要保留 whisper.cpp 的版權與授權聲明
（Windows MSI 的 `THIRD_PARTY_NOTICES.txt` 已收錄）。
