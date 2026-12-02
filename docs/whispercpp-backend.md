# whisper.cpp backend（`model_options.local.backend: whispercpp`）

日期：2026-12-02。Phase 1：在桌面版加上 whisper.cpp backend，並在這台 Linux（RTX 5060 Ti）上驗證。Phase 2（Windows CI、MSI 安裝檔）不在這份文件的範圍內，只在最後一節列出需要的東西。

## 結論（TL;DR）

- 用常駐的 `whisper-server` 子行程，不是每次聽寫起一個 `whisper-cli`：server v1.9.6 能逐請求設定所有影響準確度的旗標（含 `carry_initial_prompt` 與 `max_context`），而且每次聽寫省下約 0.5 秒的模型載入。
- **準確度與 whisper-cli 完全相同**：在 295 個標註 clip 上，經桌面版程式路徑（`create_local_model()` → `transcribe_local()` → `post_process_transcription()`）跑出的 raw 文字與同設定的 `whisper-cli` 對照組 **295/295 相同**（q8_0 與 f16 皆是）。CUDA 建置：q8_0 後處理後 CER 5.01%、f16 4.49%。
- 與 STEP1-EVAL 的數字（q8_0 4.68%、f16 4.44%）差在 hotwords 已經改過（177 → 178 個 token），不是 backend：在 STEP1 的同一批 249 個 clip 上，CLI 對照組與新 backend 的數字一模一樣（q8_0 5.12%、f16 4.46%）。
- 速度（RTX 5060 Ti、CUDA）：server 就緒加 prompt 探測 0.6～0.9 秒；每個 clip 中位數 0.21 秒（q8_0）／0.23 秒（f16）。
- **Vulkan 建置完成並量測**（裝了 `spirv-headers` 之後）：在這台 RTX 5060 Ti 上走 Vulkan，q8_0 後處理後 CER 4.40%、f16 4.47%，與 CUDA 的 raw 文字不是逐字相同（q8_0 270/295、f16 285/295）；q8_0 的 CER 比 CUDA 低 0.61 pp（95% CI [-1.30, -0.03]），f16 幾乎沒差，沒有退步。這是 NVIDIA 卡跑 Vulkan，只能當 AMD RX 9070 XT 的代理，不是它的實測。見「Vulkan 建置」一節。

## 為什麼要這個 backend

faster-whisper（CTranslate2）只在 NVIDIA CUDA 上有 GPU 加速。要給用 AMD GPU 的 Windows 同事用，就需要 whisper.cpp：同一份原始碼可以建 Vulkan（AMD、Intel）、CUDA、Metal 版本。模型用 iOS 專案已經轉好、評估過的 ggml 檔（`ggml-breeze-turbo-r32-{f16,q8_0}.bin`）。

## 怎麼開啟

預設仍是 `ctranslate2`，不改設定就什麼都不會變。要改用 whisper.cpp，在 `src/config.yaml`（或一個 profile）加上：

```yaml
model_options:
  local:
    backend: whispercpp
    vad_filter: true            # 沿用既有的鍵：要開 VAD 必須同時設 vad_model_path
  whispercpp:
    server_path: /home/USER/src/whisper.cpp/build/bin/whisper-server   # Windows: ...\whisper-server.exe
    model_path: /home/USER/.local/share/whisper-dictate-ios/models/ggml-breeze-turbo-r32-q8_0.bin
    vad_model_path: /home/USER/.local/share/whisper-dictate-ios/models/ggml-silero-v6.2.0.bin
    use_gpu: true               # false = 傳 -ng，用 CPU
    threads: 4
    suppress_nst: true          # whisper-cli 的 -sns
    extra_args: null            # 額外的 server 啟動旗標，例如 "-nfa" 或 "-dev 1"
```

`model_options.common` 的 `language`、`temperature`、`hotwords` 照常使用；`initial_prompt` 這個 backend 不用（與 iOS app 相同，prompt 只放 hotwords）。`local` 底下除了 `backend` 和 `vad_filter`，其他鍵（`model`、`device`、`compute_type`、`condition_on_previous_text`、`without_timestamps`、`model_path`）都只屬於 faster-whisper。

## 運作方式

- App 啟動時（`create_local_model()`）在 `127.0.0.1` 的隨機空閒 port 上啟動一個常駐的 `whisper-server` 子行程，模型只載入一次；用 `/health` 等到 200 才算就緒。App 結束（`cleanup()`，含設定存檔後的重啟）以及 Python `atexit` 時會停掉它。
- 每次聽寫把 16 kHz 錄音包成 WAV，POST 到 `/inference`，回應用 `response_format=text`，每行一個 segment，原樣串接（與 faster-whisper 路徑和 iOS app 相同），再交給既有的 `post_process_transcription()`。
- server 的 stdout 丟掉，stderr 只留在記憶體裡最後 200 行；`print_realtime` 關著時兩者都不含聽寫文字，只有啟動失敗時才把最後幾行印出來。
- server 掛掉（行程不在，或連線層錯誤）時會**重啟一次**並重送；第二次還失敗就丟出 `WhisperCppError`，訊息寫明原因。server 回 HTTP 錯誤（它還活著，只是這個請求失敗）不重啟，直接報錯。

### 解碼旗標（對應 STEP1-EVAL「建議的 iOS 解碼設定」）

先讀過 `examples/server/server.cpp`（v1.9.6，`get_req_parameters`）確認：**所有影響準確度的旗標都能逐請求設定**，只有 VAD 模型路徑必須在啟動時用 `-vm` 給。所以選 server，不用每次聽寫起一個 `whisper-cli`。

| whisper-cli | server 請求欄位 | 值 |
|---|---|---|
| `-l zh` | `language` | `common.language`；沒設時送 `auto`（server 自己的預設是 `en`） |
| `-bs 5 -bo 5` | `beam_size`、`best_of` | 5、5 |
| 溫度 fallback 預設 | `temperature`、`temperature_inc` | `common.temperature`、0.2 |
| 不加 `-nt` | `no_timestamps` | false |
| `--prompt <hotwords>` | `prompt` | `common.hotwords`（前後空白去掉） |
| `--carry-initial-prompt` | `carry_initial_prompt` | true（沒有 hotwords 時 false） |
| `-mc <N+1>` | `max_context` | hotwords 的 whisper.cpp token 數 + 1（上限 224）；沒有 hotwords 時 0 |
| `--vad -vm …` | `vad` ＋ 啟動旗標 `-vm` | `vad_model_path` 有設**且** `local.vad_filter` 為 true |
| `-vt 0.5 -vspd 0 -vsd 2000 -vp 400` | `vad_threshold` 等四個欄位 | 0.5、0、2000、400 |
| `-sns` | `suppress_nst` | `whispercpp.suppress_nst` |

- **`-mc` 的 N 怎麼算**：server 沒有 tokenize 的 endpoint。啟動時送一個探測請求（1 秒靜音、greedy、不 fallback、不開 VAD），帶 `carry_initial_prompt=true`、`max_context=2`，whisper.cpp 會在 stderr 印出 `initial prompt is too long (N tokens)`，從這行讀 N（與 iOS 端用 `whisper_tokenize()` 算出的是同一個數）。結果依 hotwords 快取；設定改了 hotwords 時重新探測，不重啟 server。
- **不能用 `max_context=1` 探測**：v1.9.6 在 `n_max_text_ctx = 1` 時 `n_take1` 變成 −1，server 回 500（`vector::_M_range_insert`，實測）。`max_context=0` 則會連 prompt 一起丟掉（STEP1-EVAL 已記錄）。
- server 與 CLI 的預設 `no_context` 都是 true，每次請求不會帶到上一次聽寫的內容。

## 準確度與速度（249 個標註 clip，這台 RTX 5060 Ti）

2026-12-02 量測，whisper.cpp v1.9.6（`96ec4d9`）CUDA 建置，profile `breeze-turbo-r32`，目前的 hotwords（whisper.cpp 算 178 個 token，所以 `max_context` 179），VAD-C ＋ `-sns`。對照組是同一個 stamp 的 `whisper-cli` arm（`<q>-vadC-sns`，一個行程處理全部 clip）。可用 clip 現在是 295 個（STEP1 時是 249 個；`corrections.jsonl` 從 290 行增加到 340 行）。

| arm | clips | CER raw % | CER post % | 術語召回 | raw 文字與 CLI 對照組相同 | Δ post 對 CLI (pp) | 載入 s | 每 clip 平均 s | 每 clip 中位數 s | 重啟次數 |
|---|---:|---:|---:|---|---:|---:|---:|---:|---:|---:|
| wcpp-q8_0-cuda | 295 | 5.11 | 5.01 | 45/59 | 295/295 | +0.00 | 0.59 | 0.347 | 0.209 | 0 |
| q8_0-vadC-sns（CLI 對照） | 295 | 5.11 | 5.01 | 45/59 | — | — | — | — | — | — |
| wcpp-f16-cuda | 295 | 4.58 | 4.49 | 46/59 | 295/295 | +0.00 | 0.87 | 0.369 | 0.230 | 0 |
| f16-vadC-sns（CLI 對照） | 295 | 4.58 | 4.49 | 46/59 | — | — | — | — | — | — |

- 「載入」＝ `create_local_model()` 的時間：啟動 server、等 `/health`、prompt token 探測。不含一次用公開的 `jfk.wav` 暖機。
- 每 clip 時間只算 `transcribe_local()`（WAV 編碼＋HTTP＋解碼），不含後處理；平均被少數長 clip 拉高。

### 與 STEP1-EVAL 對照（同一批 249 個 clip）

| 設定 | STEP1（2026-11-26，舊 hotwords，177 token） | 今天的 CLI 對照組 | 今天的 whisper.cpp backend |
|---|---|---|---|
| q8_0 VAD-C ＋ `-sns`：CER raw／post，術語 | 4.83／4.68，43/54 | 5.22／5.12，41/54 | 5.22／5.12，41/54 |
| f16 VAD-C ＋ `-sns`：CER raw／post，術語 | 4.54／4.44，42/54 | 4.55／4.46，42/54 | 4.55／4.46，42/54 |

- backend 與 CLI 在每個 clip 上都相同，所以和 STEP1 的差距完全來自設定的改變（hotwords 從 177 變成 178 個 token，`Claude Code` 移到最前面，commit `df1f1ff`）。raw 文字與 STEP1 相同的 clip：q8_0 234/249、f16 238/249。
- q8_0 在新 hotwords 下差了 +0.44 pp，f16 只差 +0.02 pp。這是一次量測、沒有算信賴區間，可能是雜訊，但值得在下一次改 hotwords 時留意。

### server 與每次起 whisper-cli 的成本

公開的 `jfk.wav`（11 秒），q8_0、VAD-C、`-sns`、beam 5，CUDA：

| 方式 | 每次聽寫 |
|---|---:|
| 常駐 server，一個請求（暖機後） | 0.23 秒 |
| 每次起一個 `whisper-cli`（模型、CUDA、VAD 每次重新載入） | 0.73～0.84 秒 |

每次多出約 0.5 秒；在 CPU 或較慢的 GPU 上載入成本只會更高。

## Vulkan 建置

2026-12-02 量測。`~/src/whisper.cpp-vulkan` 是 v1.9.6（`96ec4d9`）的獨立 clone。第一次 `cmake -DGGML_VULKAN=1` 因為缺 `SPIRV-Headers` 失敗（CMake 找不到 package config）；裝了 `spirv-headers`（目前 `1:1.4.363.0-1`）之後，設定與建置都一次過。這台原本就有 `vulkan-headers`、`vulkan-icd-loader`、`shaderc`（`glslc`）、`glslang`、`spirv-tools` 與 NVIDIA 的 Vulkan ICD。

```
cmake -S ~/src/whisper.cpp-vulkan -B ~/src/whisper.cpp-vulkan/build -DGGML_VULKAN=1 -DCMAKE_BUILD_TYPE=Release
cmake --build ~/src/whisper.cpp-vulkan/build -j 12 --target whisper-server whisper-cli
cd ~/git/whisper-dictate-ios && ~/venv/whisper-dictate-ios/bin/python scripts/eval.py run \
    --arms wcpp-q8_0-vulkan wcpp-f16-vulkan --stamp wcpp1
~/venv/whisper-dictate-ios/bin/python scripts/eval.py wcpp-compare --stamp wcpp1
```

（`wcpp-*-vulkan` arm 在 server 執行檔不存在時會自動略過。這個建置只有 `libggml-vulkan.so`，沒有 CUDA 後端。）

- **裝置確認**：載入時的 log 是 `ggml_vulkan: 0 = NVIDIA GeForce RTX 5060 Ti (NVIDIA) | uma: 0 | rebar: 1 | fp16: 1 | bf16: 1 | … | matrix cores: NV_coopmat2`，`whisper_backend_init_gpu: using Vulkan0 backend`。**這是 NVIDIA 的 Vulkan 驅動**，所以下面的數字是 AMD RX 9070 XT 的代理，不是它的實測；AMD 卡（RADV 或 AMD 官方驅動）上的速度與逐字結果都可能不同。
- 兩個 arm 都在同一個 stamp（`wcpp1`）、同樣的旗標與 hotwords（178 token）、295 個 clip 上跑，每個 arm 開跑前空閒 VRAM 4467 MiB（門檻 2500 MiB），一次一個模型。

| arm | clips | CER raw % | CER post % | 術語召回 | raw 文字與 CLI（CUDA）對照組相同 | Δ post 對 CLI (pp) [95% CI] | 好／同／差 | 載入 s | 每 clip 平均 s | 每 clip 中位數 s | 重啟次數 |
|---|---:|---:|---:|---|---:|---|---|---:|---:|---:|---:|
| wcpp-q8_0-cuda | 295 | 5.11 | 5.01 | 45/59 | 295/295 | +0.00 [+0.00, +0.00] | 0/295/0 | 0.59 | 0.347 | 0.209 | 0 |
| **wcpp-q8_0-vulkan** | 295 | 4.49 | 4.40 | 46/59 | 270/295 | -0.61 [-1.30, -0.03] | 14/272/9 | 8.68 | 0.386 | 0.240 | 0 |
| wcpp-f16-cuda | 295 | 4.58 | 4.49 | 46/59 | 295/295 | +0.00 [+0.00, +0.00] | 0/295/0 | 0.87 | 0.369 | 0.230 | 0 |
| **wcpp-f16-vulkan** | 295 | 4.56 | 4.47 | 46/59 | 285/295 | -0.02 [-0.17, +0.17] | 5/287/3 | 7.09 | 0.400 | 0.249 | 0 |

- 「對照組」是同一個 stamp 的 CUDA `whisper-cli` arm，與 `wcpp-*-cuda` 在 295/295 個 clip 上逐字相同，所以「對 CLI」就等於「對 CUDA」。
- Vulkan 與 CUDA 的 raw 文字不是逐字相同（q8_0 有 25 個 clip、f16 有 10 個 clip 不同）：兩個後端的 kernel 與浮點運算順序不同，beam search 在分數接近時可能選不同路徑（這是推測，沒有逐 clip 驗證）。q8_0 的 CER 比 CUDA 低 0.61 pp（95% CI [-1.30, -0.03]，好 14／差 9 個 clip），f16 幾乎沒差（-0.02 pp，CI 跨 0）。這是一次量測，q8_0 的差距不應該解讀成「Vulkan 比較準」；比較穩妥的說法是 Vulkan 路徑算得對、沒有退步。
- **載入時間 7～9 秒，比 CUDA 的 0.6～0.9 秒長很多。** 這次只量一次，沒有拆開是 shader 編譯還是模型上傳，也沒有重跑一次看有沒有快取（沒有量，不下結論）。每個 clip 的中位數只比 CUDA 慢約 0.02～0.03 秒（0.240 對 0.209、0.249 對 0.230）。
- Vulkan 版在 NVIDIA 卡上的數字只能證明「Vulkan 路徑算得對」，不能代表 AMD 卡上的速度。

## Phase 2 需要的東西（未做）

- **Windows 的 whisper.cpp Vulkan 建置**：CI 用 Vulkan SDK（含 `glslc`、SPIRV-Headers）建 v1.9.6 的 `whisper-server.exe` 與 `ggml*.dll`，釘住 commit `96ec4d9`。要在 AMD 機器上實測 Vulkan 版本的準確度與速度（這裡沒有 AMD 卡）。
- **打包**：PyInstaller 打包 Python app，WiX 做 MSI；`whisper-server.exe` 與 DLL 放在 app 旁邊，`server_path` 預設指向安裝目錄。不用 CUDA 的版本可以不帶 faster-whisper／CTranslate2（目前 `transcription.py` 在最上面 import `faster_whisper`，要改成 lazy import 才能拿掉）。
- **模型與 VAD 模型的取得**：ggml 模型（q8_0 約 834 MiB、f16 約 1549 MiB）和 `ggml-silero-v6.2.0.bin` 放在 GitHub release assets，安裝程式或首次啟動時下載並驗證 sha256（值見 whisper-dictate-ios 的 `STEP1-NOTES.md`／`STEP1-EVAL.md`）。
- **子行程清理**：Linux 上 systemd 結束服務時會殺掉整個 cgroup；Windows 上 app 若被強制結束，`whisper-server.exe` 會留著佔 VRAM。Phase 2 應該用 Job Object（`JOB_OBJECT_LIMIT_KILL_ON_JOB_CLOSE`）把子行程綁在 app 上。
- **設定畫面**：`whispercpp` 區段目前在 Settings 視窗裡永遠顯示（既有的顯示切換只認得 `api`／`local`），路徑欄位也沒有檔案選擇按鈕。
- whisper-server 的 `--public` 靜態檔目錄預設是相對路徑 `examples/server/public`，找不到就回內建頁面，不影響 `/inference`；只綁 `127.0.0.1`，不對外。

## 重現

```
# 單元測試（不需要 whisper.cpp、模型或 GPU；用 tests/fake_whisper_server.py 當 server）
QT_QPA_PLATFORM=offscreen ~/venv/whisper-writer/bin/python -m unittest discover -s tests -p 'test_*.py'

# 準確度（在 ~/git/whisper-dictate-ios；ct2 以外的 arm 都只寫到 ~/.local/share/whisper-dictate-ios/eval-runs/）
PY=~/venv/whisper-dictate-ios/bin/python
$PY scripts/eval.py run --arms q8_0-vadC-sns wcpp-q8_0-cuda f16-vadC-sns wcpp-f16-cuda --stamp STAMP
$PY scripts/eval.py wcpp-compare --stamp STAMP      # 只印數字
```

`wcpp-*` arm 在 `~/venv/whisper-writer` 的子行程裡跑桌面版的程式路徑：`ConfigManager`（profile `breeze-turbo-r32`，設定只在記憶體裡覆寫）→ `create_local_model()` → 每個 clip `transcribe_local()` → `post_process_transcription()`；不呼叫 `transcribe()`（它會存錄音）。對照組是同一個 stamp、同一份 hotwords 的 whisper-cli arm（`<q>-vadC-sns`）。
