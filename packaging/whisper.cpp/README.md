<!-- Copyright 2026 Iblis Lin <iblis@apache.org> -->
<!-- SPDX-License-Identifier: Apache-2.0 -->

# whisper.cpp 的 patch（串流 block-causal encoder、decoder 路徑、可開關的 adapter、server 的串流路由、prompt 的切法與速度，#169、#170、#189、#208、#294、#338）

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
| `0017-whisper-start_prompt-a-text-that-only-the-first-wind.patch` | 新的欄位 `start_prompt`（server 的表單欄位，`whisper_full_params` 也有）：只有第一個窗格讀的文字，接在 `initial_prompt` 後面，用它剩下的 token。沒有這個欄位時逐位元組不變。server 的自我測試是 `wcpp_server_test.py` 的 `start_prompt`（#315） | `src/whisper.cpp` +24 / −1、`include/whisper.h` +5、`examples/server/server.cpp` +6 |
| `0018-whisper-run-the-voice-detection-inside-whisper_full-.patch` | `whisper_full` 裡的語音偵測只用一個執行緒。每 32 ms 的聲音只有約 0.1 ms 的計算，四個執行緒互相等待的時間比計算還長（#338） | `src/whisper.cpp` +1 |
| `0019-whisper-drop-a-sort-in-the-beam-search-whose-result-.patch` | beam search 不再排序一份沒有人讀的分數（#338） | `src/whisper.cpp` −19 |
| `0020-whisper-keep-the-sequences-of-a-cache-cell-as-bits-n.patch` | decoder 的 cache 每一格用位元記住屬於哪些 beam，不用 `std::set`（#338） | `src/whisper.cpp` +11 / −2 |
| `0021-whisper-copy-the-decoder-s-positions-and-scores-in-o.patch` | 位置一次送上去，相鄰的分數一次拿回來；每拿一次都要等顯示卡（#338） | `src/whisper.cpp` +8 / −5 |
| `0022-whisper-spectrogram-skip-the-empty-part-of-each-mel-.patch` | 計算頻譜時跳過 mel filter 裡是零的部分（#338） | `src/whisper.cpp` +44 / −3 |
| `0023-whisper-compute-the-log-probabilities-with-fewer-exp.patch` | 計算機率時略過太小、加了也不會改變總和的項（#338） | `src/whisper.cpp` +63 / −20 |
| `0024-whisper-beam-search-draw-from-the-likely-tokens-only.patch` | beam search 先只從可能的 token 裡抽；抽到的位置太靠近邊界時，才用全部的 token 重抽（#338） | `src/whisper.cpp` +104 / −11 |
| `0025-whisper-take-the-no-speech-probability-from-this-dec.patch` | 「這一段沒有人說話」的機率改從這一次解碼自己的分數計算。以前讀到的是上一次解碼留下來的分數（#339）。**會改變結果**，見下面。上游有兩個相同修正的 PR（[#3945](https://github.com/ggml-org/whisper.cpp/pull/3945)、[#4068](https://github.com/ggml-org/whisper.cpp/pull/4068)）還沒合併；含它的版本出來後就可以拿掉。large-v3-turbo 與 r7.1 對任何聲音都給約 1e-10，所以這個門檻對它們沒有作用，靜音要靠語音偵測擋掉 | `src/whisper.cpp` +11 / −2 |
| `0026-whisper-take-the-adapter-s-model-fingerprint-while-t.patch` | adapter 要比對的模型指紋，改在讀檔時計算。以前從記憶體讀回權重；在有 AVX2 的處理器上，q4_0 的權重被 ggml 重新排列過，不能讀回來，server 就崩潰（#295）。`whisper_fingerprint()` 的參數是張量的名字，之後要第二種指紋時，多給一份名單就好 | `src/whisper.cpp` +38 / −23 |
| `0027-whisper-keep-the-voice-detection-s-segments-in-the-g.patch` | 語音偵測的段落清單寫進呼叫端給的 state。以前一律寫進 `ctx->state`，所以第二個 state 拿不到自己的段落，兩個執行緒還會同時改同一份清單。目前沒有呼叫端用到第二個 state，結果不變（#335） | `src/whisper.cpp` +5 / −3 |
| `0028-vad-give-the-Silero-model-the-samples-before-each-wi.patch` | 語音偵測照 Silero 原本的用法，把前一個窗格的最後 64 個 sample 一起給模型。原版用鏡射的聲音代替，算出來的機率不對。自我測試是 `wcpp_server_test.py` 的 `detection`（#306） | `src/whisper.cpp` +21 / −18 |
| `0029-whisper-go-on-where-the-text-ended-when-only-speech-.patch` | 只在語音偵測開著時作用。30 秒的窗格提早結束，或文字沒有結束時間時，從文字結束的地方繼續聽。原版直接跳到 30 秒後，中間的話就不見了。自我測試是 `windows`（#306） | `src/whisper.cpp` +21 / −1 |
| `0030-server-health-names-the-fields-that-this-build-adds.patch` | `GET /health` 多了 `"features":["start_prompt"]`。server 會忽略不認識的欄位，所以程式要從這裡知道 0017 的欄位有沒有作用（#383）。之後加新的請求欄位時，也把名字寫進去 | `examples/server/server.cpp` +3 / −1 |
| `0031-whisper-a-thread-that-cannot-be-made-does-not-end-th.patch` | 系統開不出新的執行緒時，server 不再整個結束（#402）。缺的那幾份由原來的執行緒做完，文字相同，只是慢一點。ggml 與 OpenMP 自己開不出執行緒時，仍然會結束 server。自我測試是 `threads` | `src/whisper.cpp` +52 / −63 |
| `0032-server-let-go-of-the-threads-that-a-request-computed.patch` | 每個請求在自己的執行緒上計算，算完就連同 OpenMP 的那一組一起收掉（#402）。以前每個 HTTP 執行緒都會留下一組：80 核心、16 執行緒時，從 81 長到 1,266。請求照到達的順序處理。同時處理幾個，看有幾個解碼狀態，現在是一個（#335 會用到更多）。即時預覽另外排隊，不會等 `/inference`。自我測試是 `threads` | `examples/server/compute-pool.h` +89、`examples/server/stream-routes.h` +30 / −22、`examples/server/server.cpp` +12 / −2、`examples/server/CMakeLists.txt` ±1 |
| `0033-server-answer-only-the-program-on-this-computer.patch` | server 只回答程式，不回答網頁。沒有首頁，也沒有 `/load`。詳細見下面「server 回答誰」。自我測試是 `program` | `examples/server/server.cpp` +36 / −140、`examples/server/stream-routes.h` +5 / −11、`examples/server/httplib.h` +9 / −3 |
| `0034-common-read-the-sound-in-pieces.patch` | 聲音分段讀，每段 30 秒，讀到檔案結尾為止。自我測試是 `files` | `examples/common-whisper.cpp` +27 / −5 |
| `0035-whisper-a-small-context-and-a-late-offset.patch` | `max_context` 是 1 時照樣解碼。`--processors` 大於 1 時，`offset_t` 最多到錄音結尾。自我測試是 `fields` | `src/whisper.cpp` ±2 |
| `0036-server-check-the-range-of-every-number-of-a-request.patch` | 請求裡的每個數字都有範圍，超出就是 400，欄位名稱寫在 log。`diarize`、`tinydiarize`、`debug_mode` 只能在啟動時指定。自我測試是 `fields` | `examples/server/server.cpp` +65 / −90 |
| `0037-server-a-request-s-sound-is-WAV-and-a-request-has-li.patch` | 請求裡的聲音只讀 WAV（PCM 或 float，8000 Hz 以上）。一個請求有上限，見下面「請求的上限」。log 不再印上傳檔案的名稱。自我測試是 `program`、`files`、`fields` | `examples/common-whisper.cpp` +35 / −10、`examples/common-whisper.h` +6 / −2、`examples/server/server.cpp` +60 / −10 |
| `0038-whisper-a-call-needs-samples-and-voice-detection-cou.patch` | 沒有樣本的呼叫是錯誤，結果清空。`--processors` 大於 1 而沒有語音時，結果也清空。語音偵測用 64 位元計數。自我測試是 `files`、`fields` | `src/whisper.cpp` +33 / −7 |
| `0039-server-start_prompt-keeps-its-last-64-KiB-as-the-pro.patch` | `start_prompt` 和 `prompt` 一樣，超過 64 KiB 時只用最後 64 KiB。自我測試是 `fields` | `examples/server/server.cpp` +22 / −14 |
| `0040-ggml-cpu-attention-find-the-maximum-and-pack-the-key.patch` | 處理器上的 attention：找最大值與排列 key 時，一次處理 8 或 16 個值。以前一次一個（#366） | `ggml/src/ggml-cpu/ops.cpp` +43 / −1、`ggml/src/ggml-cpu/vec.h` +18 / −1 |
| `0041-ggml-cpu-multiply-q8_0-weights-in-tiles-with-the-sam.patch` | 處理器上的 q8_0：幾列與幾欄一起相乘。要用 `-DGGML_LLAMAFILE=ON` 建置才有作用。只給有 AVX2 的處理器，見下面（#366） | `ggml/src/ggml-cpu/ggml-cpu.c` +37 / −45 |
| `0042-whisper-language-auto-encode-the-first-window-once.patch` | 語言設為自動偵測時，第一個窗格只編碼一次。以前編碼兩次（#366） | `src/whisper.cpp` +12 / −1 |
| `0043-vad-compute-32-windows-with-one-graph.patch` | 語音偵測一次計算 32 個窗格，不再一個一個來（#366） | `src/whisper.cpp` +76 / −60 |
| `0044-vad-up-to-4-threads-inside-whisper_full-again.patch` | `whisper_full` 裡的語音偵測最多用 4 個執行緒，也不超過呼叫的程式給的數量。取代 0018 的設定（#338） | `src/whisper.cpp` +4 / −1 |
| `0045-server-a-second-signal-ends-it-at-once-the-first-one.patch` | 第二個結束訊號讓 server 馬上結束（#532）。以前它在 signal handler 裡呼叫 `exit(1)`，可能永遠卡住或崩潰。第一個訊號只寫一個位元組到 pipe，由另一個執行緒停止 server。作法來自 llama.cpp 的 `df636cd8`（MIT）。自我測試是 `signals` | `examples/server/server.cpp` +41 / −6 |
| `0046-server-a-take-belongs-to-the-program-that-began-it.patch` | 預覽的一段錄音只屬於開始它的程式。`take` 的編號有 40 個隨機位元，只有 `begin` 和 `reset` 會說出來。`feed` 和 `cancel` 一定要帶編號。自我測試是 `api` | `examples/server/stream-routes.h` +42 / −23 |
| `0047-server-tell-the-probability-of-each-character-of-the.patch` | 新的請求欄位 `char_probs`。`json` 與 `verbose_json` 的回答多一個同名的清單：`text` 的每個字一個數字，是寫出它的 token 裡最低的機率，不知道是 null。`text` 和 `response_format=text` 的相同。沒有這個欄位時逐位元組不變。`/health` 的 `features` 有它的名字。自我測試是 `tests/test-server-char-probs.cpp` 與 `char_probs`（#568） | `examples/server/char-probs.h` +113、`examples/server/server.cpp` +39 / −1、`tests/test-server-char-probs.cpp` +108、`tests/CMakeLists.txt` +7、`examples/server/CMakeLists.txt` ±1 |
| `0048-whisper-copy-the-va_list-of-a-log-message-before-its.patch` | 函式庫的 log 訊息有 1024 個位元組以上時，第二次格式化改用 `va_copy` 複製的參數，和 ggml 的 log 相同。以前用的是第一次已經讀過的參數，process 會崩潰（SIGSEGV）。請求的 `language` 有 987 個位元組以上，或模型路徑有 957 個位元組以上，就會走到這裡。較短的訊息不變。自我測試是 `tests/test-whisper-log-long.cpp` 與 `long_log` | `src/whisper.cpp` +4 / −1、`tests/test-whisper-log-long.cpp` +84、`tests/CMakeLists.txt` +8 |

48 個 patch，合計 27 個檔。`include/whisper.h` 只多了 `whisper_full_params` 的一個欄位（0017）。

**0040 與 0041 改的是 ggml 的檔案，其他 patch 都沒有。** 換新版的 ggml 時，先看這兩個。

**0040–0044 的結果，每一個位元都不變。** 0040–0043 比對的方法和 0018–0024 相同。0044 比對的是每個窗格的機率。

**0044 改回 0018 的決定。** 0018 的時候，一次只計算一個窗格，一個執行緒最快。0043 一次計算 32 個，工作夠分給幾個執行緒。

20 秒的聲音，語音偵測的時間（毫秒）：

| 處理器，8 個核心 | 1 個執行緒 | 2 | 4 | 8 |
|---|---|---|---|---|
| Xeon E5（只有 AVX） | 445 | 219 | 128 | 93 |
| Xeon Gold 6230（AVX-512） | 137 | 84 | 55 | 47 |
| 同上，別的程式佔用 2 個核心 | 137 | 84 | 55 | 145，最慢的十分之一超過 9 秒 |

- 最多 4 個，因為執行緒會互相等待。只要一個分不到核心，全部都要等它。
- 以後再改這一段的計算量，要重新量執行緒的數量，也要量電腦忙碌的時候。

**0041 對舊的處理器沒有作用。** ggml 為每一種處理器各建一個函式庫。啟動時選這台電腦能用的最好的一個。

| 函式庫 | 0041 有作用嗎 | 為什麼 |
|---|---|---|
| `haswell`、`skylakex`、`cannonlake`、`cascadelake`、`icelake`、`cooperlake`、`zen4`、`alderlake`、`sapphirerapids` | 有 | 有 AVX2。新舊兩種算法的加法順序相同 |
| `sandybridge`、`ivybridge`、`piledriver` | 沒有，照舊 | 只有 AVX。舊的算法一次加兩個 block，新的一次加一個，最後一位會不同 |
| `x64`、`sse42` | 沒有，照舊 | 沒有 AVX，新的算法不會編進去 |
| ARM | 沒有，照舊 | 新的算法只給 x86 |

條件是 `__AVX2__`，和舊的算法用的是同一個。它在編譯每個函式庫時決定。

檢查的工具是 `tools/whispercpp_q8_tiles.py`。它用同一個函式庫算兩次，一次用新的算法，一次不用，再比對位元。

| 函式庫 | 位元相同嗎 |
|---|---|
| `x64`、`sse42`、`sandybridge`、`ivybridge`、`piledriver`、`haswell`、`skylakex`、`cascadelake`、`alderlake` | 相同。每個函式庫各比對 1,296 次相乘，沒有一次不同 |
| `cannonlake`、`icelake`、`cooperlake`、`zen4`、`sapphirerapids` | 沒有執行過，所以沒有證明 |

- 從原始碼看，後面五個和 `haswell` 走同一段 `vec_dot`，加法順序和新的算法相同。
- 整數相乘的指令依函式庫而不同（`vpmaddubsw` 或 `vpdpbusd`）。同一個函式庫裡，兩種算法用同一個指令。
- `sapphirerapids` 的 AMX 有自己的算法，會先被選用。0041 沒有改它。
- 完整的錄音只在 AVX2 與 AVX-512 上比對過。其他的只比對了矩陣相乘。

**0018–0024 只讓處理器少做事，結果的每一個位元都不變**（文字、token、機率、時間）。8 秒的錄音在 RTX 5060 Ti 上從 338 ms
降到 244 ms（Vulkan）。改到這幾段程式碼時，要用同一批公開錄音比對新舊兩個版本，並且準備一個故意改壞的版本，確認比對看得出差別。

**0025 對 large-v3-turbo 沒有影響，對別的模型有。** 這個機率超過 0.6，而且文字的平均對數機率低於 −1 時，whisper.cpp 會丟掉那一段。

| 模型 | 沒有人說話時的機率 | 結果 |
|---|---|---|
| large-v3-turbo 與我們的 r7.1 | 約 1e-10，永遠不會超過 0.6 | 222 段公開錄音，文字全部相同 |
| ggml-base | 約 0.9 | 關掉語音偵測時，102 段雜音裡印出文字的從 102 段降到 48 段；120 段小聲或有雜音的說話裡，有 2 段原本看得懂的文字不見了 |

別的模型沒有量過。

**0028 與 0029 要和 Silero v6.0 的檔案一起用。** 只有兩個 patch 時，漏字的長錄音沒有變少（470 段裡維持 67 段）；
加上 v6.0 才降到 53 段。理由見 [`docs/whispercpp-backend.md`](../../docs/whispercpp-backend.md)「VAD 模型」。

## 套用

```bash
git clone https://github.com/ggml-org/whisper.cpp && cd whisper.cpp
git checkout v1.9.6                         # 96ec4d9
git am <WhisperNib>/packaging/whisper.cpp/patches/*.patch
# 不要 commit 的話：git apply <WhisperNib>/packaging/whisper.cpp/patches/*.patch
cmake -B build -DGGML_VULKAN=ON -DGGML_LLAMAFILE=ON   # 或 -DGGML_CUDA=ON；兩者都不加就是 CPU。LLAMAFILE 是 0041 要的
cmake --build build --config Release --target whisper whisper-stream-encode whisper-stream-decode
```

**CI 與發行版都這樣建（#168、#208）**：Windows MSI（`packaging/windows/build-whispercpp.ps1`）、Linux AppImage
（`packaging/linux/build-native.sh`）與從原始碼執行的人用的 `tools/build-whispercpp-fork.sh` 都在 `96ec4d9` 上 `git am`
這個資料夾的 patch，然後要求 `git rev-parse 'HEAD^{tree}'` 等於 `WHISPER_CPP_PATCHED_TREE`（目前
`7d4bfcdb00cdad4dbd62133b24524ac3b288c8a0`，48 個 patch），不一樣就讓建置失敗。這個值在 `packaging/linux/pins.env` 與
`.github/workflows/windows-msi.yml`，兩處要相同（`tests/test_linux_packaging.py` 比對）。patch 檔在任何平台都用 LF 檢出
（`.gitattributes`），否則 Windows runner 的 CRLF 會讓 `git am` 失敗。

`whisper-stream.h` 會和 `whisper.h` 一起安裝。新的程式碼只用 C++11 與標準函式庫（server 的部分是 C++17，與 `server.cpp` 相同）。

## server 回答誰（0033）

| 請求 | 回答 |
|---|---|
| 有 `Origin` 或 `Sec-Fetch-Site` 標頭（網頁） | 403，每一個路由都一樣 |
| server 只在本機監聽，而 `Host` 不是 `127.0.0.1`、`localhost` 或 `[::1]` 加上它的 port | 403 |
| 其他 | 和以前一樣，但沒有 `Access-Control-*` 標頭 |

- 403 的內容是 `{"status":"forbidden","error":"..."}`，然後連線結束。
- `--host` 不是本機的位址時，不檢查 `Host`。
- 首頁 `/` 與 `/load` 都拿掉了，會得到 404。要換模型，就重新啟動 server。

## 請求的上限（0037、0039）

| 請求 | 回答 |
|---|---|
| 有 body 卻沒有 `Content-Length`，或有 `Transfer-Encoding` | 411，body 不讀 |
| `Content-Length` 超過 24 小時的 16 bit 單聲道 WAV 再加 1 MiB | 413，body 不讀 |
| 聲音不是 WAV，或不是 PCM 或 float，或低於 8000 Hz | 400 |
| 聲音超過 24 小時，或沒有樣本 | 400 |
| `prompt` 或 `start_prompt` 超過 64 KiB | 照常回答，只用最後 64 KiB |

- 411 與 413 的內容是 `{"status":"...","error":"..."}`，然後連線結束。
- WhisperNib 送的是 16 kHz、16 bit 單聲道 WAV，一定帶 `Content-Length`。
- 24 小時約是 `int` 能數的樣本的三分之二。
- 這兩個欄位從一個 UTF-8 字元的開頭切。log 每個欄位只說一次，不印內容。
- 解碼只用它們最後的 token（最多 224 個），它們都在最後 64 KiB 裡。所以結果不變。

## server 的串流路由（0015）

不給 `--stream-adapter` 就是原版 server：不多配置任何東西，`/stream/*` 一律回 503 `{"status":"off"}`。給了之後：

| 路由 | 作用 |
|---|---|
| `GET /stream/info` | 200：API 版本、模型的 ftype、聲音格式；503：沒有串流的原因（`code`、`step`、`error`） |
| `POST /stream/begin` | 開始一段錄音，回 `take`（編號）；前一段如果還在，會先被取消 |
| `POST /stream/feed` | 內容是 16 kHz 單聲道 s16le 的原始 PCM，最多 60 s；算完所有到期的步驟才回答 `committed`、`provisional`、`steps` |
| `POST /stream/cancel` | 結束這一段；不等正在跑的 feed，後者在下一次 decoder pass 之前停下，回 409 `cancelled` |
| `POST /stream/reset` | 同 begin，但要先有一段 |

feed 與 cancel 一定要加 `?take=N`，N 是 begin 或 reset 給的編號（0046）。沒有加是 400。
晚到的請求因此不會動到下一段。編號猜不到，但後面的一定比前面的大。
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

q4_0 的模型在處理器上載入 adapter（#295）要用真的模型檢查。最後一行必須是 `ready` 或 `failed -7`，不能是崩潰：

```bash
build/bin/whisper-server -m <q4_0 的 ggml 模型> -ng --stream-adapter <adapter.gguf>
```

CI 用 sanitizer 建置與很小的合成模型跑同樣的測試；本機的指令是 `tools/native-sanitizers.sh asan`（或 `tsan`），見
[`docs/whispercpp-backend.md`](../../docs/whispercpp-backend.md)「用 sanitizer 檢查 fork」。

server 的 `/inference` 與原版逐 token 相同、以及 HTTP 的額外時間，用 `tools/streaming-d/wcpp_server.py` 的 `infer`／`compare` 與
`stream` 量。

兩個 server 的文字與時間是否逐 byte 相同（#465），用同一個工具的 `clips`、`record`、`compare`。
做法與顯示卡的判斷規則寫在工具開頭的說明。

adapter 檔（GGUF）由 `tools/streaming-d/wcpp_adapter.py` 從 PyTorch 的 `adapter.pt` 轉出，檔內記錄它適用的 ggml 檔的指紋
（encoder 第 0 層與第 31 層 query 權重的 FNV-1a 64），載入到別的底模會被拒絕。「放開按鍵後 adapter 關掉的離線結果與
原版 v1.9.6 逐 token 相同」的比對見 `docs/research/streaming-whispercpp-189.md`。

對 PyTorch 參考的比對見 `docs/research/streaming-whispercpp-m2.md` §7（`tools/streaming-d/wcpp_stream_ref.py`）與
`streaming-whispercpp-m3.md` §7（`tools/streaming-d/wcpp_decode_ref.py`）。

## 更新 patch

0001–0013 由 fork 的 `block-causal-189` branch 產生（`git format-patch 96ec4d9..block-causal-189`；先前的系列在
`block-causal-m3b`，是它的前 10 個 commit）；在這 13 個之上，0014 是上游的 commit（`git cherry-pick -x`），
0015 之後都是我們的 commit。改 patch 時整個系列一起換，並在上面的表更新行數。換完後在乾淨的 `96ec4d9`
上 `git am` 一次，確認 tree hash 與 fork branch 的相同，再把新的 tree hash 寫進 `pins.env` 與 `windows-msi.yml` 的
`WHISPER_CPP_PATCHED_TREE`（建置會檢查它；兩個 workflow 的快取 key 含 patch 檔，所以換 patch 會自動重建）。

## 授權

whisper.cpp 與 ggml 是 MIT 授權；patch 修改的是 MIT 授權的檔案，建置出的程式散布時要保留 whisper.cpp 的版權與授權聲明
（Windows MSI 的 `THIRD_PARTY_NOTICES.txt` 已收錄）。
