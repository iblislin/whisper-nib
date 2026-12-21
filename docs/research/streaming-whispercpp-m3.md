<!-- Copyright 2026 Iblis Lin <iblis@apache.org> -->
<!-- SPDX-License-Identifier: Apache-2.0 -->

# #170 M3：whisper.cpp 裡 blockcausal1 的 decoder 路徑

狀態：**完成，量測紀錄**（2026-12-20）。接續 M2（`streaming-whispercpp-m2.md`，#169）的串流 encoder：維護者在
2026-12-19 選了 blockcausal1 的 decoder 路徑（不是 CTC head），所以 M3 讓 whisper.cpp 的串流在每一步也用模型自己的
decoder 解碼，產生和 app 的 PyTorch 引擎（`whisper_stream_engine.py`）相同的「定稿」與「暫定」文字。
範圍外：接進 app（M4）、LoRA／r6（#189）、Windows CI（M1）、Metal。

**來源標記**：[M] = 本文的量測；[S] = 讀程式碼得到的事實；[G] = **推測**，沒有量過。

## TL;DR

- **C API**：`whisper-stream.h` 升到 API 版本 2。`params.decode = 1` 之後，每個 block 步驟會自己跑 pad1-e 的額外 look、
  把保留的 frame 加上 look-ahead 當 cross-attention 記憶，從這段已定稿的 token 接著做 greedy 解碼，用 local agreement
  分出定稿與暫定；切段或結束時把這段完整的 1500 frame 再解碼一次、全部定稿。結果用 `whisper_stream_get_text`
  （定稿文字、暫定文字、這一步 block／ahead／decoder 各花的時間）與 `whisper_stream_get_tokens` 取 [S]。
- **與 app 一致**：357 個 take（CV300 全部 300 段、43 段 24–29 s 的長輸入、14 段 72–83 s 跨 2–3 個切點的串接輸入，共
  66 分鐘）對 app 的 PyTorch 引擎（fp16、CUDA）：**步驟表 357/357 相同**；每一步的定稿與暫定（token 與文字都比）
  CUDA f16 **1,326/1,493 步（88.8 %）完全相同**、Vulkan f16 1,290（86.4 %）；最後的文字 348/357 與 345/357 相同 [M]。
- **差異是 fp16 的雜訊，不是邏輯錯**：同一份 C 程式的 Vulkan 與 CUDA 彼此只有 1,306 步相同（比各自對 PyTorch 還少）；
  CPU（f16 權重、fp32 運算）在 68 段的子集對 PyTorch 是 225/232 步（97 %）、最後文字 67/68 相同。C 的文字解碼對 HF
  tokenizer 在 7,465 筆上 0 個不同 [M]。
- **CER**：最後文字的 CER 和 PyTorch 路徑差 0.00（CV300）／−0.04（長輸入）／−0.05（串接）個百分點，配對 bootstrap 95 %
  區間都包含 0（#176 的評分程式，s2twp 之後）[M]。
- **速度**（這台 RTX 5060 Ti，有其他工作）：每步中位數／p90 Vulkan f16 **98／122 ms**、CUDA f16 **60／76 ms**；PyTorch 引擎
  同樣的輸入 202／334 ms [M]。**GTX 1650（Vulkan）f16 481／517 ms**（block 202、ahead 172、decoder 102），q8_0 510／551 ms；
  ONNX blockcausal1 在同一張卡是 p90 約 1.37–1.49 s。#170 的「p90 < 0.5 s」**還差約 17 ms，沒有達到** [M]。
  **M3b（§11）之後達到**：GTX 1650 f16 每步 **393／432 ms**、q8_0 416／453 ms（patch 0008–0010）[M]。
- **GPU 記憶體**（整個 process，含模型）：Vulkan f16 2.09–2.32 GB、CUDA f16 2.31 GB、q8_0 1.35／1.59 GB；GTX 1650 整張卡
  增加 f16 2.02 GB、q8_0 1.30 GB [M]。decoder 自己的 cache 40 MB、compute buffer 約 170 MB [M]。
- **patch**：fork branch `block-causal-m3` 在 M2 的 3 個 commit 之後加 4 個：內部 decoder、串流 API v2、測試程式、
  「最後一個 look-ahead 只算一次」（數學上相同，GTX 1650 每步省約 50 ms）。`git am` 7 個 patch 到 v1.9.6 得到的樹與 fork 相同 [M]。
- **M3b（§11，2026-12-20）**：再加 3 個 patch（`block-causal-m3b`，共 10 個）：cross-attention 記憶只算新的 frame、block
  與 decoder 的額外 look 合成一次 encoder pass、單 token decoder graph 重用。GTX 1650 f16 每步 469／517 → **393／432 ms**。

## 1. C API（版本 2）

新增的欄位與函式（完整說明在標頭檔）：

| 名稱 | 作用 |
|---|---|
| `params.decode` | 非 0：每個 block 步驟、切段與結束都解碼（預設 0，等於 M2 的行為） |
| `params.language` | decoder 的語言 token，預設 `"zh"`；init 時查好，不保留呼叫端的字串 |
| `params.decode_pad` | look-ahead 之後 decoder 多讀的 frame（pad1-e：50 = 1 s，預設）；−1 = 只讀保留的 frame |
| `params.decode_empty` | 非 0：decoder 可以一開始就結束、什麼都不說（pad1-e 的 e，預設 1） |
| `params.abort_callback`／`_data` | 每次 decoder pass 之前問；回 true 就以 `ERR_ABORTED` 結束這一步，之後只能 `reset` 或 `free` |
| `whisper_stream_get_text` | `committed`（整個 take 到目前的定稿：已關閉各段的文字＋這段的定稿；只會變長）、`provisional`（之後可能再變）、段號、步驟 k、是否為一段的最後一步、decoder pass 數、這一步 `block_ms`／`ahead_ms`／`decode_ms` |
| `whisper_stream_get_tokens` | 上一次解碼那一段的定稿或暫定 token（不含 prompt） |
| `WHISPER_STREAM_ERR_ABORTED`（−6）、`info.decode_ms` | 中止、decoder 累計時間 |

`decode` 開著時，`whisper_stream_step` 的 BLOCK 事件已經做完 `whisper_stream_ahead(decode_pad)` 與解碼；CUT 事件已經解碼
剛關閉那一段；`whisper_stream_finish`、`whisper_stream_cut` 也會解碼。init 會多配置 decoder 的 cache（cross-attention 1500
frame、self-attention n_text_ctx 個 token，turbo f16 約 40 MB）與兩個 compute buffer [S]。
解碼需要 multilingual、large-v3-turbo 的 decoder 形狀（4 層、20 個 head），否則 `ERR_MODEL` [S]。
`whisper-stream-decode --api-test` 檢查 43 種用法（壞參數、沒開 decode 時的 getter、中止後只能 reset、reset 後恢復、
空段結束、手動切段），工作站與 GTX 1650 都 43/43 通過、沒有 abort [M]。

典型用法：

```c
whisper_stream_params p = whisper_stream_default_params();
p.decode = 1;                                  /* language "zh"、decode_pad 50、decode_empty 1 就是 pad1-e */
whisper_stream * s = whisper_stream_init(ctx, p, &st);
for (每 30 ms 的錄音 pcm) {
    whisper_stream_feed(s, pcm, 480);
    for (;;) {
        whisper_stream_step(s, &ev);
        if (ev == WHISPER_STREAM_EVENT_NONE) break;
        whisper_stream_get_text(s, &t);        /* t.committed 一般顏色、t.provisional 灰色 */
    }
}
whisper_stream_finish(s, 0);                   /* 最後一段的定稿 */
```

內部 decoder（`src/whisper-block.h`，不是公開 API）：`whisper_block_decoder_set_memory` 以給定的 frame 數重算 4 層的
cross-attention key／value；`whisper_block_decode` 以自己的 self-attention cache 跑一批 token，回傳最後一個 token 的
logits 與指定 alignment head 在記憶上的權重和。attention 用一般的 soft_max（不用 flash attention），才讀得到權重；
GELU 和 encoder 一樣可選 erf（預設，同 PyTorch）[S]。whisper.cpp 原本的 decoder graph 綁在 `whisper_state`
（含整個 encoder 的 compute buffer）與 context 參數上，所以另寫一個小的 graph，沿用 whisper.cpp 非 flash attention
路徑的 cache 版面 [S]。

## 2. 和 app 對齊的語意

對照 `whisper_stream_engine.Model.greedy`、`Model.text`、`Piece.step` 與 `whisper_stream.PreviewWorker._steps` [S]：

- **記憶**：block 步驟 = 保留的 frame（k 個 block）＋ `whisper_stream_ahead` 的 frame（到 look-ahead 後 50 frame，最多 1500）；
  切段與結束 = 這段完整的 1500 frame（M2 的 `OUT_FINAL`）。
- **prompt**：`<|startoftranscript|> <|zh|> <|transcribe|> <|notimestamps|>` ＋ 這段已定稿的 token。
- **suppress**：generation config 的 `suppress_tokens` 中低於 end-of-text 的 82 個（OpenAI 的非語音符號，multilingual 字表共用）
  ＋ end-of-text 之後的所有 token；這段還沒有定稿 token 時，第一個 token 不能是 220（空白）；`decode_empty` 關掉時也不能是
  end-of-text。
- **token 上限**：`int(15 + 10 × (讀到的秒數 − 上次定稿 token 被聽到的秒數))`；「被聽到的位置」是 decoder 第 2 層 head 4 與 11
  的 cross-attention 權重和的 argmax（app 只用 turbo 六個 alignment head 中第 2 層的兩個）。
- **重複**：結尾出現 4 次相同的 p 個 token（p = 1 時 8 次，p ≤ 12）就只留一份。
- **local agreement**：非最後一步時，這次與上次的暫定 token 從頭相同的部分定稿；最後一步全部定稿。
- **文字**：token 的位元組接起來，不完整或錯誤的 UTF-8 換成 U+FFFD，再做 tokenizer 的 `clean_up_tokenization`
  （`" ."` → `"."` 等十條），最後去掉結尾的 U+FFFD；暫定文字 = 「定稿＋暫定」的文字去掉前面定稿字數。在 7,465 筆輸出上
  和 HF tokenizer（`Model.text`）對同一串 token 的結果 0 個不同，其中有一筆中間含 U+FFFD [M]。
- **take 層級**：定稿 = 已關閉各段的文字接起來 ＋ 這段的定稿；切段後暫定是空的（同 `_steps` 的 `(self._done, '')`）。

已知、刻意保留的差異 [S]：
- logits：C 用 fp32 算，PyTorch 引擎是 fp16 的 logits 再轉 float。前兩名在 fp16 解析度內打平時可能選不同 token。
- decoder 的位置只到 n_text_ctx（448）：C 到了就停，PyTorch 會出錯。30 s 一段的實際長度遠低於此。
- 沒有聲音的一段（take 剛好在切點結束）C 沒有 frame 可解碼，保留已定稿文字；PyTorch 的 `Piece.step` 會解碼 30 s 的靜音。
  參考程式照 C 的做法。

## 3. 正確性

**參考**：`tools/streaming-d/wcpp_decode_ref.py make` 用 app 自己的引擎（`Model` fp16 CUDA、`Piece.step`），走 M2 的
`wcpp_stream_ref.schedule()`（與 `PreviewWorker._steps` 相同的步驟與切點，已由測試釘住），每次解碼寫一行 JSON（take、
種類、段、k、定稿／暫定文字、這段的定稿／暫定 token）。C 端是 `whisper-stream-decode`，同樣的 PCM、同樣 30 ms 餵法、
同格式。`wcpp_decode_ref.py compare` 逐步比：步驟表、token、文字都相同才算「相同」。

輸入（PCM 都是 int16 ÷ 32768 的 float）：CV300 300 段（2–8 s）、長輸入 43 段（24–29 s，多數有 1 個切點）、串接 14 段
（3 段長輸入接在一起，72–83 s，2–3 個切點）。合計 357 take、1,493 次解碼。

| C 後端 | 步驟表 | 每步完全相同 | 定稿相同 | 最後文字相同 |
|---|---|---|---|---|
| CUDA f16 | 357/357 | **1,326/1,493（88.8 %）** | 1,359 | 348/357 |
| Vulkan f16 | 357/357 | 1,290（86.4 %） | 1,325 | 345/357 |
| CUDA q8_0 | 357/357 | 1,124（75.3 %） | 1,208 | 327/357 |
| Vulkan q8_0 | 357/357 | 1,302（87.2 %） | 1,357 | 345/357 |
| Vulkan f16 對 CUDA f16（兩邊都是 C） | 357/357 | 1,306 | 1,341 | 344/357 |
| CPU f16，68 take 子集 | 68/68 | 225/232（97 %） | 230 | 67/68 |
| 同子集：CUDA f16／Vulkan f16 | 68/68 | 218／209 | 223／214 | 66／67 |
| GTX 1650 Vulkan f16，27 take（CV 20、長 5、串接 2） | 27/27 | 136/162 | 145 | 24/27 |
| GTX 1650 Vulkan q8_0，同上 | 27/27 | 108/162 | 116 | 23/27 |

- 第一個不同的地方幾乎都是暫定文字在「要不要再說一次」「句尾標點或結束」這類兩個 token 很接近的地方，例如第 1 步暫定
  「其實不管檢案、遺案結果都是相同。」對「…相同」；之後 local agreement 讓多數 take 收斂回相同的定稿 [M]。
- 判斷為 fp16 雜訊的根據：運算最接近 fp32 的 CPU 和 PyTorch 最接近（97 %）；兩個 GPU 後端彼此不同的程度和各自對 PyTorch
  一樣；encoder 輸出本身就有 1–3 % 的 fp16 差（M2 §3）[M]。逐個 token 看 logits 差距沒有做 [G]。
- 最後文字不同的 12 段（Vulkan f16）都是 1–2 個同音字（如「坐／送」「子／紙」「普／鋪」）、繁簡寫法（「来桥／來橋」
  「台／臺」）或一段的逗號有無 [M]。q8_0 在 GTX 1650 上有一段後半改成簡體字（s2twp 之後不算錯）[M]。
- M2 的 encoder 比對（`whisper-stream-encode -r`，3 段輸入 × Vulkan、CUDA）在最後一個 commit 之後重跑：6/6 PASS、步驟表相同 [M]。

## 4. CER（最後文字對參考答案）

`tools/streaming-d/wcpp_decode_ref.py rows` 把兩邊的輸出轉成 `eval_ctc.py` 的列格式，用 #176 的 `score_ctc.py --s2twp --mer
--base <PyTorch>`（cp-176-mer branch）評分；配對區間是 take 重抽 10,000 次的 bootstrap 95 % [M]。

| 集合 | PyTorch fp16 | C CUDA f16 | C Vulkan f16 | C Vulkan q8_0 | C CUDA q8_0 |
|---|---|---|---|---|---|
| CV300（300） | 6.08 % | 6.08（差 0.00，[0.00, 0.00]） | 6.08（0.00，[0.00, 0.00]） | 6.16（+0.08，[0.00, 0.26]） | 6.04（−0.04，[−0.29, 0.17]） |
| 長輸入（43） | 6.55 % | 6.46（−0.09，[−0.22, 0.00]） | 6.50（−0.04，[−0.14, 0.00]） | 6.73（+0.18，[−0.09, 0.53]） | 6.50（−0.04，[−0.30, 0.22]） |
| 串接 >30 s（14） | 6.20 % | 6.15（−0.05，[−0.14, 0.00]） | 6.15（−0.05，[−0.23, 0.14]） | 6.11（−0.09，[−0.22, 0.00]） | 6.33（+0.14，[−0.05, 0.37]） |

參考答案只有中文，MER 與 CER 相同 [M]。f16 兩個後端與 PyTorch 在統計上沒有差別；q8_0 的差在 ±0.2 個百分點內，區間都包含 0。

## 5. 速度與記憶體

**工作站**（RTX 5060 Ti 8 GB，CPU 同時有其他工作，load average 20–30；同卡上的聽寫服務占 2.2 GB）。毫秒，中位數／p90；
「步驟」= block（log-mel ＋ encoder）＋ ahead（pad1-e 的額外 look）＋ decoder（cross-attention 記憶 ＋ 逐 token）。
輸入是 M2 的 636 s 連續錄音（281 步、26 段）[M]：

| | 步驟 | block | ahead | decoder | decoder pass | 切段（encode／decode） | GPU（process 峰值） |
|---|---|---|---|---|---|---|---|
| Vulkan f16 | **98 / 122** | 30 / 35 | 23 / 25 | 44 / 67 | 13 / 20 | 79 / 27 | 2,086 MiB |
| CUDA f16 | **60 / 76** | 22 / 25 | 12 / 14 | 26 / 40 | 13 / 20 | 53 / 18 | 2,312 MiB |
| Vulkan q8_0 | 98 / 125 | 33 / 38 | 26 / 28 | 38 / 62 | 13 / 21 | 86 / 28 | 1,345 MiB |
| CUDA q8_0 | 58 / 68 | 25 / 27 | 13 / 14 | 20 / 28 | 13 / 20 | 57 / 15 | 1,594 MiB |
| PyTorch 引擎 fp16 CUDA（357 take） | 202 / 334 | | | | | | |

- 357 take 的全部輸入：Vulkan f16 每步 100／140 ms、CUDA f16 62／81 ms；Vulkan f16 的 GPU 峰值這次是 2,324 MiB [M]。
- 一個 take 的結束（剩下的 block 編到 1500 frame ＋ 解碼）：Vulkan f16 約 370 ms ＋ 44 ms、CUDA 214 ＋ 19 ms [M]。
- 第一次合併 look-ahead 之前（patch 0007 之前），Vulkan f16 的 ahead 是 38／42 ms、步驟 126／159 ms [M]。
- 第一輪 Vulkan 全部輸入裡有 6 步 0.5–13 s 的離群值（第一次呼叫、以及另一個 GPU 工作同時在跑的期間）；之後兩輪 0 個 [M]。
  原因沒有逐一確認 [G]。
- decoder 的記憶體：cache 39.9 MB，compute buffer cross 55 MB（Vulkan；CUDA 25 MB）、decode 118 MB [M]。

**GTX 1650（4 GB，Vulkan，Windows，zig 交叉編譯的 exe）**，27 take（CV 20、長輸入 5、串接 2），WhisperNib 在量測期間關閉 [M]：

| | 步驟 | block | ahead | decoder | 切段 encode | 結束 encode | 卡上增加 |
|---|---|---|---|---|---|---|---|
| f16（patch 0007 之後） | **481 / 517** | 202 / 215 | 172 / 182 | 102 / 137 | 614 | 2,604 | 2,020 MiB |
| q8_0（patch 0007 之後） | 510 / 551 | 222 / 234 | 187 / 197 | 100 / 133 | 665 | 2,877 | 1,299 MiB |
| f16（patch 0007 之前） | 529 / 578 | 197 / 212 | 225 / 239 | 102 / 143 | 725 | 2,683 | 2,085 MiB |

- ONNX blockcausal1 在同一張卡的每步 p90 約 1.37–1.49 s（`streaming-d-ctc.md` 引用的 #71 量測）；whisper.cpp 約快 2.7–2.9 倍。
- #170 的完成條件「p90 < 0.5 s」：f16 517 ms，**差約 17 ms 沒達到**。M3b（§11）之後 f16 432 ms、q8_0 453 ms，已達到 [M]。
- 結束時把剩下的 block 編到 1500 frame 在 GTX 1650 要 2.6 s；這是 app 的 `Piece.step` 最後一步的定義（M2 的 `final_frames`），
  M4 若只需要預覽可以縮短，但會和 PyTorch 的最後一步不同 [G]。

## 6. patch

fork branch `block-causal-m3`（從 `block-causal-m2` 開出，以 v1.9.6 `96ec4d9` 為底），7 個 commit；`git format-patch` 的結果在
`packaging/whisper.cpp/patches/`（README 有每個 patch 的檔案與行數）。

| patch | 內容 | 行數 |
|---|---|---|
| 0001–0003 | M2 不變（只改了系列編號） | +1,692 / −1 |
| 0004 whisper : add text decoder over block encoder output (internal) | `src/whisper.cpp` +447、`src/whisper-block.h` +40 | +487 |
| 0005 whisper : decode text in the streaming API (whisper-stream.h v2) | `include/whisper-stream.h` +63 / −8、`src/whisper-stream.cpp` +481 / −13 | +544 / −21 |
| 0006 examples : add whisper-stream-decode test program | `examples/stream-decode/` 與 `examples/CMakeLists.txt` | +425 |
| 0007 whisper-stream : encode the last chained block's look-ahead once | `src/whisper-stream.cpp` | +9 / −2 |

- ggml 與 `whisper.h` 沒有改 [S]。`git am` 7 個 patch 到 v1.9.6 的乾淨 checkout，樹（`HEAD^{tree}`）與 fork 相同；0004–0007
  各自以 `-Wall -Wextra` 建置（CPU）成功、新檔案沒有警告 [M]。
- 0007 的理由：一串 block 呼叫在最後一個呼叫的 look-ahead 裡結束時，那個 look-ahead 已經是用下一個呼叫會用的同一組 key
  （保留的 frame、這個 block、它們自己）算出來的，所以直接拿來用、省掉下一個呼叫。PyTorch 的 `Blocks.ahead` 會多算一次，
  數學上相同 [S]；文字結果在 GTX 1650 上前後相同，工作站上的差異和 fp16 雜訊同級 [M]。

## 7. 重現

```bash
git am packaging/whisper.cpp/patches/*.patch                        # 在 whisper.cpp v1.9.6（96ec4d9）上
cmake -B build -DGGML_VULKAN=ON && cmake --build build --target whisper-stream-decode
python tools/streaming-d/wcpp_stream_ref.py wav2f32 clip.wav clip.f32
printf 'clip\tclip.f32\n' > takes.tsv                                # 一行一個 take：名稱<TAB>PCM
build/bin/whisper-stream-decode -m <blockcausal1 ggml f16> -L takes.tsv -o c.jsonl
python tools/streaming-d/wcpp_decode_ref.py make --base <turbo transformers 資料夾> --encoder <encoder.pt> \
    --takes takes.tsv --out ref.jsonl                                 # app 的引擎，fp16 CUDA（--device cpu --dtype fp32 也可以）
python tools/streaming-d/wcpp_decode_ref.py compare ref.jsonl c.jsonl
python tools/streaming-d/wcpp_decode_ref.py rows --refs refs.json c.jsonl c.rows   # 再交給 score_ctc.py（#176）
build/bin/whisper-stream-decode -m <model> --api-test
```

`tests/test_wcpp_decode_ref.py` 不用 torch 釘住參考程式的 take 層級文字（block、切段、結束、沒有聲音的一段）與 `compare`／`rows`。

## 8. M4 需要什麼

- **接法**：preview worker 的 thread 上一個 stream，`params.decode = 1`；每次 feed 之後 step 到 `EVENT_NONE`，每個事件後
  `whisper_stream_get_text` 的 `committed`／`provisional` 直接就是 `emit(final, provisional)` 的兩個參數。連續模式的 reset 用
  `whisper_stream_reset`（app 在 take 結束時取消，不需要 finish）。
- **取消**：`PreviewWorker.close()` 在下一個 token 停下；對應 `abort_callback`（讀一個 atomic flag），回 `ERR_ABORTED` 之後
  一定要 `reset`。
- **慢步驟**：`get_text` 的三段時間相加就是一步的時間，可直接餵給 `_timed()`。
- **模型載入**：用 `whisper_init_from_file_with_params_no_state`，不需要 whisper.cpp 自己的 state（省掉整個 encoder 的
  compute buffer）[M：測試程式就是這樣載入]。
- **GTX 1650 的 0.5 s**：M3b 已達到（§11）。這裡原本列的候選中，cross-attention 記憶只算新增部分、block 與 ahead 共用
  log-mel 已做（patch 0008、0009）；suppress 與 argmax 放到 GPU 試過、在 Vulkan 反而變慢，沒有保留。
- **Windows**：這次的 exe 是 zig 交叉編譯（靜態、只需系統 DLL 與 `vulkan-1.dll`）；MSVC 沒有編過（M1）。

## 9. 換成 r6-blockcausal1（#189）要什麼

0.4.0 的目標改成 r6 ＋ r6-blockcausal1 的 LoRA adapter（#189），blockcausal1 當備案。這次的程式與權重無關：stream 只要求
large-v3-turbo 的形狀（n_audio_ctx 1500、128 mel、decoder 4 層 20 head、multilingual），沒有寫死任何權重 [S]。要跑 r6bc：
- **權重**：(a) 和這次一樣先合併：r6 的 transformers 資料夾 ＋ 已合併 LoRA 的 encoder state dict（GPU 主機上 r6bc 訓練輸出的
  `encoder.pt`）→ `merge_hf.py` 的同樣作法 → `convert-h5-to-ggml.py` → f16／q8_0；或 (b) 執行期套 adapter（#189 的 LoRA 切換，
  另外的工作）。
- **驗證**：`wcpp_decode_ref.py make --base <r6 資料夾> --encoder <合併後的 encoder.pt>` 產生參考，其他步驟同 §7。
- **alignment head**：C 固定用第 2 層 head 4、11（turbo 的 generation config）；r6 若是 turbo 的微調、沿用同一份 generation
  config，就不必改 [G：r6 的 generation config 沒有讀]。
- **GGUF**：維護者希望 0.4.0 新的模型檔盡量用 GGUF。這次用的是 whisper.cpp 既有的 ggml `.bin`，因為 v1.9.6 的
  `whisper.cpp` 沒有 GGUF 載入（原始碼沒有 `gguf`）[S]。改成 GGUF 需要在 fork 加 GGUF 載入（或等上游支援）與對應的轉換程式；
  stream 只經過 `whisper_context`，不受影響 [S]。

## 10. 沒有做、要注意的

- 只驗證 blockcausal1（stock turbo ＋ blockcausal1 encoder）；r6bc 見 §9。
- PyTorch fp32 的參考只跑了 5 段（工作站 CPU 太忙），全部 5/5 與 fp16 相同；fp16 雜訊的判斷主要靠 C 的 CPU 子集 [M]。
- Metal、MSVC 沒有建置或測試。
- 速度數字都在有其他工作的機器上量；工作站有 7 次取樣時另一個 GPU 工作也在跑 [M]。

## 11. M3b：GTX 1650 的每步 p90 壓到 0.5 s 以下（2026-12-20）

目標：GTX 1650（Vulkan、f16）每步（block ＋ ahead ＋ decoder）p90 < 0.5 s，輸出只能有 fp16 雜訊等級的變化。fork branch
`block-causal-m3b`（從 `block-causal-m3` 開出）加 3 個 patch；一個試過的作法沒有保留。

### 11.1 結果

**GTX 1650**（Vulkan、Windows、zig 交叉編譯的 exe；同一個量測時段、同樣 27 個 take，WhisperNib 關閉；毫秒，中位數／p90）[M]：

| | 步驟 | block | ahead | decoder | 切段 encode／decode | 結束 encode | 卡上增加 |
|---|---|---|---|---|---|---|---|
| M3（patch 0001–0007）f16 | 469 / 517 | 197 / 209 | 166 / 175 | 102 / 152 | 597 / 89 | 2,538 | 1,995 MiB |
| ＋0008 cross-attention 記憶只算新的 frame | 461 / 502 | 195 / 207 | 165 / 175 | 97 / 142 | 588 / 77 | 2,515 | 1,995 MiB |
| ＋0009 block 與 ahead 一次 encoder pass | 405 / 460 | 304 / 322（含 ahead） | — | 98 / 146 | 590 / 77 | 2,518 | 2,005 MiB |
| ＋0010 decoder graph 重用（**M3b**）f16 | **393 / 432** | 306 / 322（含 ahead） | — | 86 / 122 | 593 / 74 | 2,526 | 2,010 MiB |
| M3 q8_0 | 499 / 562 | 219 / 238 | 182 / 200 | 99 / 137 | 651 / 87 | 2,851 | 1,398 MiB |
| M3b q8_0 | **416 / 453** | 332 / 355（含 ahead） | — | 80 / 115 | 650 / 69 | 2,748 | 1,372 MiB |

- 「卡上增加」是整張卡的峰值減開始前的值。程式自己多配置的：encoder 的 compute buffer 9.0 → 18.3 MB、decoder 的 decode
  compute buffer 117.6 → 126.8 MB，合計約 +18.5 MB [M：init 的 log]。
- f16 的每一個版本（包含 M3）在這個時段都有一步約 8 s 的離群值（第一個 take 的第一步），q8_0 沒有；§5 那次量的 M3
  沒有。原因沒有查，推測是驅動的 shader 快取在 WhisperNib 重新啟動後失效 [G]。p90 不受影響。
- 文字結果見 §11.3；api-test 在 GTX 1650 上 43/43 PASS [M]。

**工作站**（RTX 5060 Ti；M2 的 636 s 錄音，281 步；每個 patch 與它前一版交替執行，ms 中位數／p90）[M]：

| patch（與前一版比） | Vulkan f16 步驟 | Vulkan decoder | Vulkan block ＋ ahead | CUDA f16 步驟 | CUDA decoder | CUDA block ＋ ahead |
|---|---|---|---|---|---|---|
| 0008 | 100/151 → 96/128 | 44.7 → 42.4 | 55.9 → 54.9 | 55/69 → 58/71 | 23.8 → 24.7 | 30.9 → 33.3 |
| （GPU argmax，退回） | 97/132 → 99/136 | 41.6 → 44.5 | 55.1 → 54.0 | 54/67 → 54/69 | 22.6 → 22.1 | 30.7 → 32.1 |
| 0009 | 93/118 → **72/101** | 37.9 → 38.5 | 52.5 → **33.2** | 61/74 → **47/60** | 26.1 → 21.8 | 34.7 → **25.5** |
| 0010 | 72/98 → 67/89 | 37.1 → **31.8** | 33.0 → 34.0 | 46/59 → 47/59 | 21.5 → 21.9 | 24.7 → 24.8 |

- 每一列是一次交替量測（GPU argmax 與 0010 各兩輪取平均）。工作站同時有其他工作，同一個版本在不同列的數字會差幾 ms。
- 模擬 GTX 1650（沒有 matrix core）的 `GGML_VK_DISABLE_COOPMAT=1 GGML_VK_DISABLE_COOPMAT2=1`：0009 的 block ＋ ahead
  102.7 → 78.6 ms，0010 的 decoder 41.8 → 36.3 ms [M]。
- M3 → M3b 一起量（另一個 CPU 重的工作在跑、load average 20–30，兩輪平均）：Vulkan f16 101/133 → 87/119、CUDA f16 63/79 →
  55/68、Vulkan q8_0 108/144 → 76/103、CUDA q8_0 57/67 → 53/62。GPU（process 峰值）Vulkan f16 2.04–2.07 → 2.05–2.20 GB、
  CUDA f16 2,312 → 2,326 MiB、q8_0 1,594 → 1,610 MiB（CUDA）[M]。

### 11.2 每個作法

先在工作站用 Vulkan 的 perf logger（`GGML_VK_PERF_LOGGER=1`，關掉 matrix core 模擬 GTX 1650）看每個 op 的時間 [M]：

- **encoder pass 的時間幾乎不隨列數變**：200 列（block）一次 48 ms、150 列（ahead）一次 46 ms；1280×1280 的 matmul 兩者都約
  123 µs。每一步跑兩次 pass，所以合成一次 pass 是最大的槓桿。flash attention 每次約 3 ms，不是瓶頸；不用 flash attention
  （`-nfa`）也沒有比較快。
- **decoder 每個 pass**：GPU 上約 1.9 ms，wall time 約 3.5 ms。暫時加計時：建 graph 0.06 ms、`ggml_backend_sched_alloc_graph`
  0.8–0.9 ms、計算（含送出與等待）2.4 ms、讀回 logits 與 alignment 權重 0.2–0.3 ms。
- cross-attention 記憶（每步一次）GPU 約 2.3 ms；log-mel 每次約 3 ms（M2 測試程式在 cat3：約 70 次共 227 ms）。

**0008 cross-attention 記憶只算新的 frame**（保留，輸出不變）。cross-attention 的 key／value 改成每層固定 1500 frame 的
間距，`whisper_block_decoder_set_memory` 多一個 `n_same`：前 `n_same` 個 frame 與目前的記憶相同，只算後面的。stream
傳入這段已保留、decoder 記憶裡已經有的 frame（下一個 block 步驟、以及這段的最後一次解碼）[S]。每步從最多 1500 frame
變成約 250 frame（新的 block ＋ look-ahead）。工作站 Vulkan 與 CUDA 的 307 步**完全相同**；GTX 1650 decoder 102 → 97 ms [M]。

**GPU 上的 suppress ＋ argmax**（試過，**退回**）。logits 加上一個常駐的 bias（被抑制的 token 是 −∞）再在後端取 argmax，
alignment 權重也在後端取 argmax，只讀回 2 個整數。輸出 307/307 相同，但 Vulkan 的 decoder 每步慢 3–5 ms，CUDA 不變 [M]。
推測是 Vulkan 的 argmax 只用一個 workgroup 掃 51,866 個值，比讀回 200 KB 還慢 [G]。這個 patch 沒有進系列。

**0009 block 與 decoder 的額外 look 一次 encoder pass**（保留，數學上相同）。原本每個 block 步驟跑兩次 encoder：block
（保留的 frame 之後 200 frame，看保留的 frame 與自己）與 ahead（新保留的 100 frame 之後 150 frame，看保留的 frame、block
保留的部分與自己）。新的 `whisper_block_encode2` 把兩組 query 接成 350 列：convolution 只算一次（兩組 frame 重疊，每個
frame 的 convolution 輸出與位置編碼相同），attention 加 mask，讓每一列看到的 key 正好是它自己那次呼叫會看到的
（ahead 的列看不到 block 的 look-ahead）[S]。log-mel 也只建一次（原本 block 與 ahead 各建一次，即候選 (c)）。
只在額外 look 是單一呼叫、且兩組 key 放得進 30 s 的 cache 時使用；預設切段（24 s）時一定成立，否則照舊跑兩次 [S]。
時間：block 的時間包含 ahead，`ahead_ms` 是 0。

- 驗證邏輯：CPU 後端（fp32 計算）上，同一段錄音的 decode stream（合併）與不 decode 的 stream（兩次 pass，
  `whisper_stream_ahead(50)`）的 frame：block 與 look-ahead **完全相同**，ahead 相對誤差中位數 8.7e-5、最大 2.2e-4（long_02，11 步）[M]。
- GPU 上同樣的比較：ahead 相對誤差中位數 1.5–2.4 %（Vulkan、CUDA），CUDA 的 block 也有 1.5 %、關掉 matrix core 的 Vulkan
  block 3.8 %（attention 多了被 mask 的 key，kernel 的加總順序不同；有 matrix core 的 Vulkan block 完全相同）[M]。這和 M2 §3 的 encoder 對 PyTorch 的 fp16 差（1–3 %）、以及 M2 的比對
  （`whisper-stream-encode -r`，6/6 PASS）同一等級：32 層 fp16 會把很小的捨入差放大到這個程度，方向是隨機的。

**0010 decoder graph 重用**（保留）。self-attention cache 的寫入改用 `ggml_set_rows`（位置當輸入），attention 讀全部 448 個
cache 位置、用 mask 擋掉還沒寫的位置，所以單 token 的 graph 形狀和位置無關：同一個記憶上第一次建好、配置好之後，後面
的 pass 只更新輸入就計算，省掉每個 pass 的建 graph 與 `sched_alloc` [S]。Vulkan decoder 每步少 5 ms（工作站）、GTX 1650
少 12 ms；CUDA 不變 [M]。輸出：Vulkan 307/307 相同、CUDA 306/307（一個暫定文字）[M]。

沒有做的：q8_0 只用在 decoder（會改變輸出，超出 fp16 雜訊）；encoder matmul 的 shader 本身。

### 11.3 正確性

357 個 take（§3 的同一批）對 PyTorch fp16 參考，以及對 M3 同一後端的結果 [M]：

| C 後端 | 每步完全相同（對 PyTorch） | 定稿相同 | 最後文字相同 | 對 M3 同後端：每步／最後文字 |
|---|---|---|---|---|
| Vulkan f16 M3 → M3b | 1,290 → **1,339** | 1,325 → 1,373 | 345 → 347 | 1,417／355 |
| CUDA f16 M3 → M3b | 1,326 → **1,228** | 1,359 → 1,269 | 348 → 342 | 1,334／346 |
| Vulkan q8_0 M3 → M3b | 1,302 → 1,295 | 1,357 → 1,345 | 345 → 345 | 1,433／355 |
| CUDA q8_0 M3 → M3b | 1,124 → 1,059 | 1,208 → 1,135 | 327 → 322 | 1,145／334 |
| CUDA f16 不用 flash attention（`-nfa`）M3 → M3b | 1,351 → 1,284 | 1,388 → 1,322 | 350 → 347 | 1,351／351 |
| CPU f16，68 take 子集 M3 → M3b | 225 → 225（/232） | 230 → 230 | 67 → 67（/68） | **232／68（全部相同）** |
| GTX 1650 Vulkan f16，27 take M3 → M3b | 136 → **141**（/162） | 145 → 147 | 24 → 24 | 157／27 |
| GTX 1650 Vulkan q8_0，27 take M3 → M3b | 108 → 109 | 116 → 118 | 23 → 23 | 143／26 |

最後文字的 CER（#176 的 `score_ctc.py --s2twp`，配對 bootstrap 95 %；括號是對 PyTorch 的差與區間）[M]：

| 集合 | PyTorch | Vulkan f16 M3 → M3b | CUDA f16 M3 → M3b | CUDA f16 `-nfa` M3 → M3b |
|---|---|---|---|---|
| CV300 | 6.08 | 6.08 → 6.08（0.00，[0.00, 0.00]） | 6.08 → 6.08（0.00，[0.00, 0.00]） | 6.12 → 6.12 |
| 長輸入 | 6.55 | 6.50 → 6.55（0.00，[0.00, 0.00]） | 6.46 → **6.64**（+0.09，[−0.09, +0.31]） | 6.59 → 6.55 |
| 串接 | 6.20 | 6.15 → 6.20（0.00，[−0.18, +0.18]） | 6.15 → 6.24（+0.05，[−0.09, +0.19]） | 6.20 → 6.20 |

- **Vulkan f16**（GTX 1650 用的後端）：三個集合都落在 M3 的區間內，而且更接近 PyTorch（每步相同多 49 步）。q8_0 的 Vulkan
  CER 與 M3 完全相同（三個集合都 0 個不同）；CUDA q8_0 6.04／6.50／6.33 → 5.87／6.50／6.20。
- **CUDA f16 的長輸入與串接超出 M3 的區間**（M3 的上界是 0.00；M3b 是 +0.09、+0.05），配對比 M3 是 +0.18 [0.00, +0.48]、
  +0.09 [0.00, +0.22]：下界剛好是 0。M3b 自己對 PyTorch 的區間包含 0。判斷為 fp16 雜訊的根據：同一份 M3 程式只換掉
  flash attention（`-nfa`），長輸入就從 6.46 變成 6.59、每步相同從 1,326 變成 1,351；M3b 的 6.64 在這個範圍的邊上。
  CUDA 的每步相同數兩種 attention 都比 M3 少（−98、−67），Vulkan 則多 49。長 take 裡第一個不同之後整個 take 都會不同，
  每步相同數的變異很大。邏輯沒有改變結果的證據：計算最接近 fp32 的 CPU 後端上，M3b 與 M3 在 68 個 take 的 232 步
  **全部相同** [M]；所以 GPU 上的差是 fp16 捨入換了一種實現，CUDA 上的減少是否系統性沒有定論 [G]。
- 與 PyTorch 不同的最後文字（CUDA f16 15 段、Vulkan f16 10 段）逐段看過：多數是 1–2 個同音字（「服／迫」「臨／鈴」
  「不可／補課」）或繁簡寫法（「台／臺」），兩段是整段 4–6 個逗號的有無，一段多一個字，與 §3 同類 [M]。

### 11.4 patch 與重現

- 系列變成 10 個（`packaging/whisper.cpp/patches/`，README 有行數）：0001–0007 內容不變（只有標題列的編號換行不同），
  新增 0008–0010。`git am` 到 v1.9.6 的乾淨 checkout，樹與 fork `block-causal-m3b` 相同；0008–0010 各自以 `-Wall -Wextra`
  建置（CPU）成功，0 個警告 [M]。
- 只改 `src/whisper.cpp`、`src/whisper-block.h`、`src/whisper-stream.cpp`（內部 API）；`whisper-stream.h` 與 `whisper.h`、
  ggml 都沒有改，C API 與 API 版本不變 [S]。api-test 43/43（工作站 Vulkan、CUDA、GTX 1650），M2 的 encoder 比對 6/6 PASS [M]。
- 重現同 §7；GTX 1650 的量測用 `whisper-stream-decode -L`，27 個 take 與 §5 相同。
- 注意：工作站上關掉 matrix core 的 Vulkan（只用來模擬）有兩次在程式結束、輸出都已寫完之後 segfault，M3 的程式
  （加 `-nfa`）與 M3b 的檢查程式各一次；原因沒有查 [M]。
