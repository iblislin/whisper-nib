<!-- Copyright 2026 Iblis Lin <iblis@apache.org> -->
<!-- SPDX-License-Identifier: Apache-2.0 -->

# #169 M2：whisper.cpp 的串流 block-causal encoder 與穩定的 C API

狀態：**完成，量測紀錄**（2026-12-19）。接續 M0 的小實驗（`streaming-whispercpp-spike.md`，#167）：把逐塊 encoder
做成正式的串流 encoder，有獨立標頭檔的 C API、在 C 裡算 app 的 causal log-mel、處理 app 的 30 s 切段，並對 PyTorch
fp32 驗證。範圍外：CTC head（M3）、LoRA（M5）、Windows CI（M1）、接進 app（M4）。

**來源標記**：[M] = 本文的量測；[S] = 讀程式碼得到的事實；[G] = **推測**，沒有量過。

## TL;DR

- **C API**：`include/whisper-stream.h`。從 `whisper_context` 建一個 stream，餵 16 kHz float PCM（任意長度的小段），
  呼叫 `whisper_stream_step()` 直到沒有事件；每個事件是「一個 block 編碼完成」或「一段（piece）在 causal 切點關閉」。
  log-mel（含 causal floor）、步驟表、切段都在 C 裡，**路徑上沒有 Python** [S]。
- **與 app 完全同步**：6 段輸入（3 段 cv300、2 段長輸入、1 段 77.8 s 跨 3 個切點）× 3 個後端，C 的每一筆輸出的
  piece、frame 範圍、步驟編號、切點（樣本數）都和以 app 自己的程式碼（`PreviewWorker._steps`、`Piece.step`、
  `Model.log_mel`、`Blocks`）算出的 PyTorch 參考**完全相同** [M]。
- **數值**（每 100 個 frame 的相對誤差 ‖x − ref‖ / ‖ref‖，ref = PyTorch fp32 CPU）：CPU f16 中位數 **0.04–0.12 %**、
  最大 1.7 %；Vulkan f16 中位數 2.0–3.2 %；CUDA f16 1.4–2.4 %（fp16 運算的雜訊，和 M0 相同）[M]。log-mel 和 app 的
  `log_mel` 最大絕對差 5.3 × 10⁻⁵ [M]。
- **exact GELU（erf）** 是預設，`gelu` 參數可選 tanh 近似。CPU 上 tanh 讓中位數誤差從 0.1 % 變成 3.1 %，測試判為 FAIL [M]。
- **長時間**：10.6 分鐘（636 s、26 段）連續餵入，含每個 block 之後的 decoder 額外 look（pad1-e）：常駐記憶體（RSS）
  從第 3 段起不再增加（CPU、CUDA 從第 1 段起就固定），GPU 記憶體固定（Vulkan 2065 MiB、CUDA 2276 MiB，整個 process，
  含模型）[M]。
- **速度**（這台 RTX 5060 Ti，同時有其他工作在跑）：Vulkan 每個 block 步驟中位數 35 ms、pad1-e 額外 look 39 ms；
  CUDA 24 / 21 ms；log-mel 在 C 裡每步約 4–5 ms [M]。
- **patch**：3 個 commit，9 個檔、+1,692 / −1 行，ggml 沒有改；`git am` 到 v1.9.6 得到的樹與 fork branch 相同 [M]。
  patch 也放在 `packaging/whisper.cpp/patches/`，給 M1 的 CI 套用。

## 1. C API

標頭檔 `include/whisper-stream.h`（`WHISPER_STREAM_API_VERSION 1`），實作 `src/whisper-stream.cpp`；逐塊 encoder 本身
在 `src/whisper.cpp`，宣告在內部標頭 `src/whisper-block.h`（不安裝、不是公開 API）。M0 加在 `whisper.h` 的實驗性函式已移除。

| 函式 | 作用 |
|---|---|
| `whisper_stream_default_params()` | `n_threads` 4、`gelu` ERF、`cut_after` 24 s、`auto_cut` 開、`final_frames` 1500 |
| `whisper_stream_init(ctx, params, &status)` | 建 stream；自己的 backend、key/value cache（n_audio_layer × 1500 frame，turbo f16 約 246 MB）與約 9 MB 的 compute buffer；權重留在 `ctx` |
| `whisper_stream_feed(s, pcm, n)` | 把樣本接到目前這一段；不做計算。非有限值（NaN、∞）整批拒絕 |
| `whisper_stream_step(s, &event)` | 最多跑一步。`EVENT_NONE`（聲音不夠）、`EVENT_BLOCK`（一個 block 編好並保留）、`EVENT_CUT`（這段在切點關閉，新的一段開始）、`EVENT_NEED_CUT`（`auto_cut` 關掉時，下一步必須切段） |
| `whisper_stream_ahead(s, n_pad)` | decoder 路徑的額外 look（規則 pad1-e）：BLOCK 之後，從那一步讀到的聲音（之後當成靜音）編碼保留 frame 之後到 look-ahead 再加 `n_pad` 個 frame（50 = 1 s），**不保留** |
| `whisper_stream_cut(s, at)` | 由呼叫端指定切點：用切點之前的聲音把這段剩下的 frame 編到 `final_frames`，切點之後的聲音成為新的一段 |
| `whisper_stream_finish(s, n_frames)` | 錄音結束（或一句話結束）：這段的最後一步，用下一步會讀的聲音（錄音在兩步之間停下時就是全部）；之後是空的新段。還有該跑的步驟時回傳 `ERR_STATE` |
| `whisper_stream_reset(s)` | 全部丟掉，從第 0 段重來；cache 重複使用 |
| `whisper_stream_get(s, which, &n, &first)` | 輸出：`OUT_BLOCK`（最新 block 的 100 frame）、`OUT_LOOK`（它的 look-ahead，CTC 預覽的 edge）、`OUT_KEPT`（這段所有保留的 frame）、`OUT_AHEAD`、`OUT_FINAL`（剛關閉那段的全部 frame，從 0 開始）；frame-major float |
| `whisper_stream_get_info(s, &info)` | 段號、段起點（take 內的樣本）、樣本數、保留 frame 數、下一步 k 與它需要的樣本數、上一段的切點、log-mel 與 encoder 累計時間 |
| `whisper_stream_debug_mel`、`whisper_stream_status_str` | 測試用的 log-mel；錯誤碼的文字 |

**錯誤碼**：`OK` 0、`ERR_ARG` −1（NULL、數量或參數超出範圍、非有限值的 PCM）、`ERR_STATE` −2、`ERR_MODEL` −3（模型的
`n_audio_ctx` 不是 1500 或 mel filter 形狀不對）、`ERR_MEMORY` −4、`ERR_COMPUTE` −5。所有公開函式都包了 `try/catch`
（`bad_alloc` → `ERR_MEMORY`），內部的 `GGML_ASSERT` 在參數檢查之後不會被輸入觸發 [S]。`--api-test`
逐一檢查 39 種誤用都回傳預期的碼、沒有 abort [M]。一個 stream 不是 thread-safe；不同的 stream 可以在不同的 thread。

**典型用法**（CTC／兩段式預覽）：

```c
whisper_stream * s = whisper_stream_init(ctx, whisper_stream_default_params(), &st);
for (每 30 ms 的錄音 pcm) {
    whisper_stream_feed(s, pcm, 480);
    for (;;) {
        whisper_stream_step(s, &ev);
        if (ev == WHISPER_STREAM_EVENT_NONE) break;
        if (ev == WHISPER_STREAM_EVENT_BLOCK) { /* OUT_BLOCK + OUT_LOOK 給 CTC head；decoder 路徑再呼叫 whisper_stream_ahead(s, 50) */ }
        if (ev == WHISPER_STREAM_EVENT_CUT)   { /* OUT_FINAL：這段的定稿 */ }
    }
}
whisper_stream_finish(s, 0);   /* OUT_FINAL：最後一段 */
```

## 2. 和 app 對齊的語意

對照的是 app 的 `whisper_stream.py`（`need`、`closes`、`quiet_cut`、`PreviewWorker._steps`）與
`whisper_stream_engine.py`（`Model.log_mel`、`Blocks`、`Piece.step`），錄音結束的最後一步照 `u2stream.Piece.step` [S]：

- **步驟表**：第 k 步（從 1 起）在這段有 need(k) = (100k + 100)/50 + 0.03 s 的聲音時執行，只讀前 need(k) s，
  編碼 block k−1 與它後面 100 frame 的 look-ahead，保留 block 的 key/value。判斷式與四捨五入都用和 Python 相同的
  double 運算 [S]。
- **causal log-mel**：`torch.stft(center=True)` 的 reflect padding、periodic Hann、|STFT|²、模型檔裡的 mel filter、
  `log10(max(·, 1e-10))`，再用到目前為止最響的 frame − 8 當 floor、`(f + 4)/4`；聲音補零到 30 s。只用到真實聲音的
  frame 算一次就快取（之後更長的聲音不會改變它）；跨過聲音尾端的 frame 每次重算（ahead 與切段時聲音之後是靜音）；
  整個窗都在補零區的 frame 直接是 `log10(1e-10)`。FFT 是 C 裡的 double 精度 mixed-radix（400 = 2⁴ × 25）[S]。
- **切段**：會讀到 `cut_after` + 2 s（或超過 29.5 s）的那一步不編碼，改在 `cut_after` 到 need(k) 之間最安靜的
  100 ms 中間切開；用切點之前的聲音把這段剩下的 block 編到 1500 frame（整個 30 s 視窗，app 的最後一步就是這樣），
  切點之後的聲音成為新的一段，位置編碼從 0 重新開始，k 回到 1 [S]。
- **記憶體上限**：一段的聲音最多約 30 s（切段時丟掉切點之前的聲音），mel 快取最多 3000 frame，保留的輸出最多 1500 frame；
  key/value cache 是固定大小（1500 frame），每段開始時歸零重用，**不隨錄音長度成長**。dispatch 寫的是「每段釋放 K/V cache」；
  這裡做的是重用同一塊，效果相同（記憶體有上限）而且每段不必重新配置 GPU 記憶體 [S]。

和 app 不同、已知的地方 [S]：
- 最安靜 100 ms 的能量，numpy 用 float32 累加，C 用 double。兩個窗的能量幾乎相等時理論上可能選到不同的窗；這次 6 段輸入
  （含 cat3 的 3 個切點、長時間測試的 25 個切點沒有參考可比）沒有遇到 [M]。
- mel filter 來自 ggml 模型檔（OpenAI 的 `mel_filters.npz`），app 用 transformers 的 `WhisperFeatureExtractor`；
  log-mel 的差在 10⁻⁵ 等級（上面的 5.3 × 10⁻⁵）[M]。

## 3. 正確性

**參考**：`tools/streaming-d/wcpp_stream_ref.py make` 用 app 自己的程式碼（`whisper_stream.need / closes / quiet_cut`、
`whisper_stream_engine.Model.log_mel`、`Blocks.add / ahead`）在 CPU 上以 fp32 跑同樣的 PCM、同樣的 30 ms 餵法，寫出同格式
的紀錄。`Blocks.run` 只回傳 block 的 frame，look-ahead 用 encoder 最後 LayerNorm 的 forward hook 取得。它的步驟表
（`schedule()`）由 `tests/test_wcpp_stream_ref.py` 釘住：80 s 有安靜處的聲音，`schedule()` 與 `PreviewWorker`（假引擎）
呼叫的步驟、每步的樣本數、切點完全相同；把切點或步驟長度各改一個樣本，兩個測試都失敗 [M]。

**C 測試程式** `whisper-stream-encode -r ref.wse` 先要求每筆紀錄的標頭（種類、段、第一個 frame、frame 數、k 或切點、
保留 frame 數）與參考相同，再算每 100 frame 一段的相對誤差（final 紀錄只算保留 frame 之後的部分），中位數與最大值
超過門檻（預設 1 % / 5 %）就失敗。

輸入：cv300 的 17417461（2.9 s，只有 finish）、17396950（7.8 s）、31359427（7.7 s）；長輸入 long_00（25.1 s，沒有切段）、
long_02（28.8 s，1 次切段）；cat3 = long_03 + long_04 + long_05（77.8 s，3 次切段、4 段）。每個 block 步驟之後都跑
pad1-e 的 ahead（`--pad 50`），結束時 finish（1500 frame）。模型：blockcausal1 的 ggml f16（M0 轉的同一個檔）。

| 後端 | 步驟表 | 各輸入的中位數 | 各輸入的最大值 | block 段的中位數（各輸入） | 最小 cosine |
|---|---|---|---|---|---|
| CPU f16（16 執行緒） | 6/6 相同 | **0.035–0.12 %** | 0.06–1.74 % | 0.05–0.32 % | 0.9998 |
| Vulkan f16 | 6/6 相同 | 2.0–3.2 % | 5.0–16 % | 1.0–6.4 % | 0.988 |
| CUDA f16 | 6/6 相同 | 1.4–2.4 % | 6.1–16 % | 0.7–2.3 % | 0.988 |
| CPU f16，tanh GELU（17396950） | 相同 | 3.1 % | 14 % | 5.7 % | — |
| Vulkan f16，tanh GELU（long_02） | 相同 | 3.4 % | 18 % | 2.0 % | — |

- CPU 與 M0（0.10 % / 最大 1.4 %）同級，演算法、步驟表、log-mel、切段都對 [M]。最大值出現在 cat3 一個 block（1.74 %）[M]。
- GPU 的誤差是 fp16 運算，與 M0 相同等級（Vulkan 2.4 %、CUDA 1.65 %）；look-ahead 與 ahead 的最大值較大（到 16 %），
  多半在安靜段落 [G：沒有逐一確認]。GPU 跑的門檻放寬到 5 % / 30 %。
- **log-mel 直接比對**（`--dump-mel` 與 `wcpp_stream_ref.py mel`）：long_02 11 步最大絕對差 1.4 × 10⁻⁵，cat3 33 步 5.3 × 10⁻⁵ [M]。
- log-mel 的兩個加速（略過全是補零的 frame、mel filter 只乘非零區間）前後，Vulkan 的 6 段結果逐位數相同 [M]。

## 4. 長時間測試

`long10.f32`：long_00…long_11 再接一次反向順序，636.4 s、26 段；30 ms 一次餵入，每個 block 後跑 ahead，最後 finish。

| 後端 | 時間 | RSS（每段關閉時） | GPU 記憶體（process） |
|---|---|---|---|
| Vulkan f16 | 32 s | 第 0–1 段 309.3 MB，第 2–25 段固定 324.6 MB | 2065 MiB（25 次取樣），開頭載入中 1552–2061 |
| CUDA f16 | 15 s | 26 段全部 639.0–639.1 MB | 2276 MiB（14 次取樣） |
| CPU f16（16 執行緒，低優先權） | 1027 s | 26 段全部 2136.3 MB（模型權重在主記憶體） | — |

（RSS 包含測試程式自己讀進來的 40 MB PCM。）Vulkan 前兩段的增加是暖機（compute buffer、mel 快取第一次長到最大）[G]。
三個後端都跑完 26 段、869 筆輸出，沒有錯誤；這段沒有參考可比，只驗記憶體與不中斷 [M]。

## 5. 速度

這台 RTX 5060 Ti、CPU 同時有其他工作（load average 10–25），數字只當參考 [M]。毫秒，中位數 / p90，long10 的 281 步：

| 後端 | block 步驟（含 log-mel） | pad1-e 的 ahead | 切段（剩下的 block 編到 1500） | log-mel 合計 / encoder 合計 |
|---|---|---|---|---|
| Vulkan f16 | 35 / 40 | 39 / 42 | 104 / 111 | 3.2 s / 28.7 s |
| CUDA f16 | 24 / 28 | 21 / 23 | 66 / 70 | 3.2 s / 11.6 s |

- encoder 每次呼叫約 26 ms（Vulkan），和 M0 的 23 ms 相近；log-mel 每步約 4–5 ms（log-mel 合計 ÷ 約 590 次呼叫），在加速前是 8 ms [M]。
- Vulkan 有一次 block 步驟 6.5 s 的離群值（同時 CPU 被長時間 CPU 測試占滿）[M]；原因沒有查 [G]。
- GTX 1650 沒有重量；M0 的 0.180 s / block 是 encoder 本身，log-mel 再加幾 ms [G]。

## 6. patch

fork branch `block-causal-m2`（從 `block-causal-spike` 開出，整理成以 v1.9.6 `96ec4d9` 為底的 3 個 commit；M0 的兩個 commit
已併入，舊的 `whisper-block-encode` 測試程式移除）。`git format-patch` 的結果在 `packaging/whisper.cpp/patches/`，套用方法見
同目錄的 `README.md`。

| patch | 檔案 | 行數 |
|---|---|---|
| 0001 whisper : add block-causal incremental encoder (internal) | `src/whisper.cpp` +327、`src/whisper-block.h` +58 | +385 |
| 0002 whisper : add streaming encoder API (whisper-stream.h) | `include/whisper-stream.h` +157、`src/whisper-stream.cpp` +668、`src/CMakeLists.txt` +3、`CMakeLists.txt` ±1 | +829 / −1 |
| 0003 examples : add whisper-stream-encode test program | `examples/stream-encode/stream-encode.cpp` +469、`examples/stream-encode/CMakeLists.txt` +8、`examples/CMakeLists.txt` +1 | +478 |

- ggml 沒有改；`whisper.h` 沒有改（M0 加的宣告移到內部標頭）[S]。
- `whisper-stream.h` 安裝為 public header（`PUBLIC_HEADER`）[S]。
- 在 v1.9.6 的乾淨 clone 上 `git am` 三個 patch，得到的樹（`git rev-parse HEAD^{tree}`）與 fork branch 相同；三個 commit 各自用
  `-Wall -Wextra` 單獨建置（CPU）都成功、沒有警告 [M]。
- 授權：修改的是 MIT 授權的 whisper.cpp；散布時保留它的版權與授權聲明（M0 §6）。whisper.cpp 的 `AGENTS.md` 不接受主要由
  AI 寫的上游 pull request，所以這留在 fork；它的 private fork 例外條款適用 [S]。

## 7. 重現

```bash
git am packaging/whisper.cpp/patches/*.patch                       # 在 whisper.cpp v1.9.6（96ec4d9）上
cmake -B build -DGGML_VULKAN=ON && cmake --build build --target whisper-stream-encode
python tools/streaming-d/wcpp_stream_ref.py wav2f32 clip.wav clip.f32 [more.wav ...]
python tools/streaming-d/wcpp_stream_ref.py make <blockcausal1 的 transformers 資料夾> clip.ref.wse clip.f32
build/bin/whisper-stream-encode -m <blockcausal1 ggml f16> -f clip.f32 -r clip.ref.wse          # GPU 加 --tol-median 0.05 --tol-max 0.3；-ng 用 CPU
build/bin/whisper-stream-encode -m <model> --api-test
build/bin/whisper-stream-encode -m <model> -f long.f32 --dump-mel clip.mel --pad -1 --no-finish && python tools/streaming-d/wcpp_stream_ref.py mel <hf> clip.mel long.f32
```

## 8. M1 / M3 / M4 需要從 M2 拿什麼

- **M1（Windows CI）**：在 `packaging/windows/build-whispercpp.ps1` 從 tag 建置之後、cmake 之前，對 v1.9.6 原始碼 `git am`（或
  `git apply`）`packaging/whisper.cpp/patches/` 的三個 patch；目標多加 `whisper-stream-encode`（可選），`whisper.dll`
  多匯出 `whisper_stream_*`。新的 `.cpp` 只用 C++11 與標準函式庫，沒用 `M_PI` 等非標準巨集 [S]；**MSVC 沒有實際編過**。
  建議 CI 在 Windows runner 上跑 `whisper-stream-encode --api-test`（需要一個 large-v3-turbo 結構的模型檔）。
- **M3（預覽輸出）**：CTC 路徑讀 `OUT_BLOCK`（保留的 100 frame）與 `OUT_LOOK`（edge）；它們目前是 host 記憶體的 float，
  M3 的 ggml head 要再上傳到 GPU。若要省這次來回，可以在 `whisper-block.h` 加一個「把輸出留在 backend tensor」的版本 [G]。
  decoder 路徑：`OUT_KEPT` + `OUT_AHEAD`（pad1-e）就是 app 每步給 decoder 的 memory；`OUT_FINAL` 是切段／結束時的 memory，
  要放進 whisper.cpp 的 cross-attention（`embd_enc` 的做法，M0 §5）。stream 不解碼文字。
- **M4（app 整合）**：用 `whisper_stream_feed` 餵 recorder 的 30 ms frame（int16 / 32768 轉 float），每次 feed 後呼叫 step
  到沒有事件；連續模式的 reset 用 `whisper_stream_finish`（要文字）或 `whisper_stream_reset`（不要）；`EVENT_CUT` 時把
  `final_samples` 與 `piece_start` 對回 take 的時間。慢步驟判斷可以讀 `get_info` 的 `encode_ms`。stream 不 thread-safe，
  放在 preview worker 的 thread 上。

## 9. 沒有做、要注意的

- **Windows／MSVC、Metal 沒有建置或測試**；q8_0 模型這次沒有重跑（M0 測過逐塊 encoder 本身）。
- `ERR_MODEL` 沒有實際觸發過（手邊沒有 `n_audio_ctx` ≠ 1500 的 ggml 模型）[S]。
- 最安靜 100 ms 的能量累加精度與 numpy 不同（§2）；理論上在幾乎相等時可能選到不同的切點。
- 測試輸入只有 6 段（長時間測試沒有參考比對，只看記憶體與不中斷）；文字層級與整套 cv300／43 段長輸入的評估仍屬 M3/M4。
