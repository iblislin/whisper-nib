<!-- Copyright 2026 Iblis Lin <iblis@apache.org> -->
<!-- SPDX-License-Identifier: Apache-2.0 -->

# whisper.cpp 的 patch（串流 block-causal encoder、decoder 路徑、可開關的 adapter、server 的串流路由與 prompt 的切法，#169、#170、#189、#208、#294）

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
| `0014-Fix-the-use-after-free-when-the-KV-cache-re-allocati.patch` | **上游 master 的 `9f255e3b`（#4218）原樣 cherry-pick；下一個含它的 whisper.cpp 版本就可以拿掉**。第一次用 beam 時 self-attention 的 KV cache 要加大，配置失敗時 v1.9.6 把呼叫端的 state 釋放掉，之後再用或再釋放就崩潰；修正後保留 state，並把 cache 配回預設大小（約 10 MB）。連這 10 MB 也配不到時，下一個要偵測語言的請求仍會讓 process 停在 assertion | `src/whisper.cpp` +11 / −2 |
| `0015-server-streaming-preview-routes-stream-adapter.patch` | `whisper-server` 加 `--stream-adapter`、`--stream-language` 與 `/stream/*` 路由：同一個 process、同一份模型，邊錄邊給預覽，`/inference` 同時照常服務（見下面「server 的串流路由」） | `examples/server/stream-routes.h` +511、`examples/server/server.cpp` +44 / −1、`examples/server/CMakeLists.txt` ±1 |
| `0016-whisper-cut-the-prompt-into-tokens-as-the-model-s-to.patch` | `tokenize()`（prompt 切成 token）改成和模型自己的 tokenizer 相同：從單一位元組開始，反覆合併 id 最小的相鄰一對（byte pair encoding），不合併成 special token；切詞改用 Unicode 的字母與數字（以前只認 ASCII），不再用 `std::regex`。載入模型時印一行 `whisper_model_load: prompt tokenizer = bpe`，讓自己數 prompt token 的程式（WhisperNib）知道這個 server 用哪一種切法；server 的自我測試（`wcpp_server_test.py` 的 `tokens`）比對兩邊的數目（#294） | `src/whisper.cpp` +144 / −39、`src/whisper-unicode.h` +218（產生的表） |
| `0017-server-answer-only-the-program-on-this-computer.patch` | server 只回答程式，不回答網頁。沒有首頁，也沒有 `/load`。詳細見下面「server 回答誰」。自我測試是 `program` | `examples/server/server.cpp` +34 / −135、`examples/server/stream-routes.h` +5 / −11、`examples/server/httplib.h` +9 / −3 |
| `0018-common-read-the-sound-in-pieces.patch` | 聲音分段讀，每段 30 秒，讀到檔案結尾為止。自我測試是 `files` | `examples/common-whisper.cpp` +27 / −5 |
| `0019-whisper-a-small-context-and-a-late-offset.patch` | `max_context` 是 1 時照樣解碼。`--processors` 大於 1 時，`offset_t` 最多到錄音結尾。自我測試是 `fields` | `src/whisper.cpp` ±2 |
| `0020-server-check-the-range-of-every-number-of-a-request.patch` | 請求裡的每個數字都有範圍，超出就是 400，欄位名稱寫在 log。`diarize`、`tinydiarize`、`debug_mode` 只能在啟動時指定。自我測試是 `fields` | `examples/server/server.cpp` +65 / −90 |
| `0021-server-a-request-s-sound-is-WAV-and-a-request-has-li.patch` | 請求裡的聲音只讀 WAV（PCM 或 float，8000 Hz 以上）。一個請求有上限，見下面「請求的上限」。log 不再印上傳檔案的名稱。自我測試是 `program`、`files`、`fields` | `examples/common-whisper.cpp` +35 / −10、`examples/common-whisper.h` +6 / −2、`examples/server/server.cpp` +60 / −10 |
| `0022-whisper-a-call-needs-samples-and-voice-detection-cou.patch` | 沒有樣本的呼叫是錯誤，結果清空。`--processors` 大於 1 而沒有語音時，結果也清空。語音偵測用 64 位元計數。自我測試是 `files`、`fields` | `src/whisper.cpp` +33 / −7 |

22 個 patch，合計 18 個檔；ggml 與 `include/whisper.h` 沒有改。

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
`90bb1fb1e4397d4c9363b274ba77757a642e4d0f`，22 個 patch），不一樣就讓建置失敗。這個值在 `packaging/linux/pins.env` 與
`.github/workflows/windows-msi.yml`，兩處要相同（`tests/test_linux_packaging.py` 比對）。patch 檔在任何平台都用 LF 檢出
（`.gitattributes`），否則 Windows runner 的 CRLF 會讓 `git am` 失敗。

`whisper-stream.h` 會和 `whisper.h` 一起安裝。新的程式碼只用 C++11 與標準函式庫（server 的部分是 C++17，與 `server.cpp` 相同）。

## server 回答誰（0017）

| 請求 | 回答 |
|---|---|
| 有 `Origin` 或 `Sec-Fetch-Site` 標頭（網頁） | 403，每一個路由都一樣 |
| server 只在本機監聽，而 `Host` 不是 `127.0.0.1`、`localhost` 或 `[::1]` 加上它的 port | 403 |
| 其他 | 和以前一樣，但沒有 `Access-Control-*` 標頭 |

- 403 的內容是 `{"status":"forbidden","error":"..."}`，然後連線結束。
- `--host` 不是本機的位址時，不檢查 `Host`。
- 首頁 `/` 與 `/load` 都拿掉了，會得到 404。要換模型，就重新啟動 server。

## 請求的上限（0021）

| 請求 | 回答 |
|---|---|
| 有 body 卻沒有 `Content-Length`，或有 `Transfer-Encoding` | 411，body 不讀 |
| `Content-Length` 超過 24 小時的 16 bit 單聲道 WAV 再加 1 MiB | 413，body 不讀 |
| 聲音不是 WAV，或不是 PCM 或 float，或低於 8000 Hz | 400 |
| 聲音超過 24 小時，或沒有樣本 | 400 |
| `prompt` 超過 64 KiB | 照常回答，只用最後 64 KiB |

- 411 與 413 的內容是 `{"status":"...","error":"..."}`，然後連線結束。
- WhisperNib 送的是 16 kHz、16 bit 單聲道 WAV，一定帶 `Content-Length`。
- 24 小時約是 `int` 能數的樣本的三分之二。
- `prompt` 從一個 UTF-8 字元的開頭切。log 只說一次，不印內容。
- 解碼只用 `prompt` 最後的 223 個 token，它們都在最後 64 KiB 裡。所以結果不變。

## server 的串流路由（0015）

不給 `--stream-adapter` 就是原版 server：不多配置任何東西，`/stream/*` 一律回 503 `{"status":"off"}`。給了之後：

| 路由 | 作用 |
|---|---|
| `GET /stream/info` | 200：API 版本、模型的 ftype、聲音格式；503：沒有串流的原因（`code`、`step`、`error`） |
| `POST /stream/begin` | 開始一段錄音，回 `take`（編號）；前一段如果還在，會先被取消 |
| `POST /stream/feed` | 內容是 16 kHz 單聲道 s16le 的原始 PCM，最多 60 s；算完所有到期的步驟才回答 `committed`、`provisional`、`steps` |
| `POST /stream/cancel` | 結束這一段；不等正在跑的 feed，後者在下一次 decoder pass 之前停下，回 409 `cancelled` |
| `POST /stream/reset` | 同 begin，但要先有一段 |

feed 與 cancel 可以加 `?take=N`，晚到的請求就不會動到下一段。
這些路由只回答本機（loopback）的連線。`--host` 開到外面時，外來的連線得到 403；`/inference` 沒有這項限制。
完整的狀態碼與鎖的說明在 `examples/server/stream-routes.h` 開頭。

**給 app 讀的啟動紀錄**：stderr 上以 `whispernib-stream: ` 開頭的行，每一行都立刻 flush，配置每一樣東西的前後各一行：

```
whispernib-stream: allocating STEP      STEP 依序是 model、inference、adapter、stream、buffers、warmup
whispernib-stream: allocated STEP
whispernib-stream: ready
whispernib-stream: failed CODE STEP: 說明       CODE 是 whisper_stream_status（-4 記憶體不足、-7 adapter 不合）
```

- 最後一行是 `allocating STEP` 而 process 已經不在：在那一步崩潰。模型本身放不下時，原版的 `whisper_model_load` 可能直接 abort，就是這種情況。
- `failed` 之後 server 照常服務 `/inference`；例外是 `model`（結束碼 3）與 `inference`（結束碼 4），這兩個沒有模型可用。
- `inference` 這一步先用靜音跑一次 beam 5 的 `whisper_full`：第一次用 beam 時 self-attention 的 cache 才加大（turbo 是
  73 MB）。先做，記憶體不足就發生在啟動時，不是在第一次聽寫。不帶 `--stream-adapter` 時不做這一步；那時配置失敗，那一次
  請求回 500，server 繼續執行（0014；原版會在下一次請求崩潰）。記憶體一直不足時，之後每個請求也都回 500，所以 app
  把 GPU 上的 500 當成 server 掛掉來處理：[`docs/whispercpp-backend.md`](../../docs/whispercpp-backend.md)「在 GPU 上掛掉時改用 CPU」。

**app 怎麼用它**（#208）：`whispercpp_backend.py` 在即時預覽開著時帶 `--stream-adapter` 啟動 server，讀上面的啟動紀錄決定
要不要退回（f16 → q8_0 → 沒有預覽），`whisper_stream_wcpp.py` 在錄音時送聲音。使用者看到的行為與 `/inference` 逐 token
比對的段數見 [`docs/whispercpp-backend.md`](../../docs/whispercpp-backend.md)「串流即時預覽」。原版 `whisper-server` 沒有這些路由。

## 檢查

```bash
build/bin/whisper-stream-encode -m <large-v3-turbo 結構的 ggml 模型> --api-test       # 39 項誤用都要回傳預期的錯誤碼
build/bin/whisper-stream-decode -m <large-v3-turbo 結構的 ggml 模型> --api-test       # 解碼 API 的 43 項檢查
build/bin/whisper-stream-decode -m <r6 的 ggml 模型> --adapter <adapter.gguf> --api-test   # 加上 adapter 的 61 項檢查
python tools/streaming-d/wcpp_server_test.py --server build/bin/whisper-server --model <r6 的 ggml 模型> \
    --adapter <r6 的 adapter> --wrong-adapter <別的底模的 adapter> --clip <12 s 以上的 16 kHz wav>       # /stream 路由
```

CI 用 sanitizer 建置與很小的合成模型跑同樣的測試；本機的指令是 `tools/native-sanitizers.sh asan`（或 `tsan`），見
[`docs/whispercpp-backend.md`](../../docs/whispercpp-backend.md)「用 sanitizer 檢查 fork」。

server 的 `/inference` 與原版逐 token 相同、以及 HTTP 的額外時間，用 `tools/streaming-d/wcpp_server.py` 的 `infer`／`compare` 與
`stream` 量。

adapter 檔（GGUF）由 `tools/streaming-d/wcpp_adapter.py` 從 PyTorch 的 `adapter.pt` 轉出，檔內記錄它適用的 ggml 檔的指紋
（encoder 第 0 層與第 31 層 query 權重的 FNV-1a 64），載入到別的底模會被拒絕。「放開按鍵後 adapter 關掉的離線結果與
原版 v1.9.6 逐 token 相同」的比對見 `docs/research/streaming-whispercpp-189.md`。

對 PyTorch 參考的比對見 `docs/research/streaming-whispercpp-m2.md` §7（`tools/streaming-d/wcpp_stream_ref.py`）與
`streaming-whispercpp-m3.md` §7（`tools/streaming-d/wcpp_decode_ref.py`）。

## 更新 patch

0001–0013 由 fork 的 `block-causal-189` branch 產生（`git format-patch 96ec4d9..block-causal-189`；先前的系列在
`block-causal-m3b`，是它的前 10 個 commit）；在這 13 個之上，0014 是上游的 commit（`git cherry-pick -x`），
0015 與 0016 是我們的 commit。改 patch 時整個系列一起換，並在上面的表更新行數。換完後在乾淨的 `96ec4d9`
上 `git am` 一次，確認 tree hash 與 fork branch 的相同，再把新的 tree hash 寫進 `pins.env` 與 `windows-msi.yml` 的
`WHISPER_CPP_PATCHED_TREE`（建置會檢查它；兩個 workflow 的快取 key 含 patch 檔，所以換 patch 會自動重建）。

## 授權

whisper.cpp 與 ggml 是 MIT 授權；patch 修改的是 MIT 授權的檔案，建置出的程式散布時要保留 whisper.cpp 的版權與授權聲明
（Windows MSI 的 `THIRD_PARTY_NOTICES.txt` 已收錄）。
