# whisper.cpp 引擎（`model_options.whispercpp`）

日期：2026-12-02。Phase 1：在桌面版加上 whisper.cpp backend，並在這台 Linux（RTX 5060 Ti）上驗證。Windows 的 CI 與安裝檔見 [`windows-msi.md`](windows-msi.md)。

## 結論（TL;DR）

- 用常駐的 `whisper-server` 子行程，不是每次聽寫起一個 `whisper-cli`：server v1.9.6 能逐請求設定所有影響準確度的旗標（含 `carry_initial_prompt` 與 `max_context`），而且每次聽寫省下約 0.5 秒的模型載入。
- **準確度與 whisper-cli 完全相同**：在 295 個標註 clip 上，經桌面版程式路徑（`create_local_model()` → `transcribe_local()` → `post_process_transcription()`）跑出的 raw 文字與同設定的 `whisper-cli` 對照組 **295/295 相同**（q8_0 與 f16 皆是）。CUDA 建置：q8_0 後處理後 CER 5.01%、f16 4.49%。
- 與 STEP1-EVAL 的數字（q8_0 4.68%、f16 4.44%）差在 hotwords 已經改過（177 → 178 個 token），不是 backend：在 STEP1 的同一批 249 個 clip 上，CLI 對照組與新 backend 的數字一模一樣（q8_0 5.12%、f16 4.46%）。
- 速度（RTX 5060 Ti、CUDA）：server 就緒加 prompt 探測 0.6～0.9 秒；每個 clip 中位數 0.21 秒（q8_0）／0.23 秒（f16）。
- **Vulkan 建置完成並量測**（裝了 `spirv-headers` 之後）：在這台 RTX 5060 Ti 上走 Vulkan，q8_0 後處理後 CER 4.40%、f16 4.47%，與 CUDA 的 raw 文字不是逐字相同（q8_0 270/295、f16 285/295）；q8_0 的 CER 比 CUDA 低 0.61 pp（95% CI [-1.30, -0.03]），f16 幾乎沒差，沒有退步。這是 NVIDIA 卡跑 Vulkan，只能當 AMD RX 9070 XT 的代理，不是它的實測。見「Vulkan 建置」一節。

## 為什麼選這個引擎

faster-whisper（CTranslate2）只在 NVIDIA CUDA 上有 GPU 加速。whisper.cpp 的同一份原始碼可以建 Vulkan（AMD、Intel、NVIDIA）、CUDA、Metal 版本。模型用 iOS 專案已經轉好、評估過的 ggml 檔（`ggml-whisper-turbo-zhtw-r3.2-{f16,q8_0}.bin`；舊名 `ggml-breeze-turbo-r32-{f16,q8_0}.bin`，位元組相同、照樣可用，見 `docs/models.md` 的「Old names」）。

## 設定

whisper.cpp 是唯一的本機引擎，不必開啟。沒有指定的路徑，程式會自己找。要自己指定時，在 `src/config.yaml`（或一個 profile）寫：

```yaml
model_options:
  local:
    vad_filter: true            # 剪掉沒人說話的部分；模型檔是下面的 vad_model_path
  whispercpp:
    server_path: /home/USER/src/whisper.cpp/build/bin/whisper-server   # Windows: ...\whisper-server.exe
    model_path: /home/USER/.local/share/whisper-dictate-ios/models/ggml-whisper-turbo-zhtw-r3.2-q8_0.bin
    vad_model_path: /home/USER/.local/share/whisper-dictate-ios/models/ggml-silero-v6.0.0.bin
    device: gpu                 # cpu = 傳 -ng，用 CPU（rc.6 前是 use_gpu: true/false，載入時自動轉換）
    flash_attn: auto            # auto | on | off；auto = Intel 顯示晶片關掉，其他照 server 預設（開）。見「Intel 內建顯示晶片」
    threads: null               # 自動（見下）；填數字就用那個數字
    suppress_nst: true          # whisper-cli 的 -sns
    extra_args: null            # 額外的 server 啟動旗標，例如 "-nfa" 或 "-dev 1"
```

`threads`（`-t`）留空是自動（`src/whispernib/cpu_threads.py`，#272）：取快的實體核心數，最多 8；不少於 4，也不超過本程式可用的處理器數（affinity、cgroup v2 `cpu.max`）。讀不到時是 4。不論 `device` 是什麼都會傳給 server（沒有顯示卡的電腦 `device` 仍是 `gpu`）。填了數字就用那個數字。設定欄最多填到本程式可用的處理器數（讀不到時是 64）。設定檔裡的數字比較大時，server 用上限啟動，記錄檔寫一行，設定檔不改（#435）。這台電腦的核心數和「自動」的結果寫在欄位的提示裡。`extra_args` 裡的 `-t`／`--threads` 在指令列較後面，以它為準。VAD 最多用 4 個執行緒，也不超過這個設定（patch 0044，#338）。「診斷」頁寫出目前的數字與來源。

`server_path` 或 `vad_model_path` 指向不存在的檔案、而安裝版附有該檔案時（例如安裝資料夾改過名稱），這次執行改用內附的檔案。只有指向本程式安裝資料夾（`WhisperNib`、`WhisperWriter`、`WhisperWriter zh-TW`、`WhisperWriter-zhTW` 或目前的安裝位置）裡內附檔案的路徑，啟動時才把預設值寫回設定檔一次；網路路徑（UNC）與不存在的磁碟機一律不寫回。存在的路徑不會更動，只有一個例外：目前的安裝資料夾裡，以前內附的 VAD 檔會換成現在內附的（見「VAD 模型」）。兩者都沒有時通知一次，「診斷」頁寫出原因，並提供改用內附檔案的按鈕（#252）。

從原始碼安裝的 Linux 版沒有內附檔案。程式會改找 `tools/build-whispercpp-fork.sh` 的預設輸出位置：

- 找得到時直接使用，不改設定檔。
- `server_path` 沒有設定時也會找。
- `vad_model_path` 的預設就是那支程式下載的檔案。寫成 `null` 代表不用 VAD。
- 找不到 whisper-server 時，通知會寫出兩種做法：改用 AppImage，或執行這支程式。

`model_options.common` 的 `language`、`temperature`、`hotwords` 照常使用；`initial_prompt` 從 #315 起也用（見「初始提示詞」）。`local` 底下有 `backend`、`vad_filter` 與 `condition_on_previous_text`（見「參考前文」）。

## 從 faster-whisper 換過來

faster-whisper（CTranslate2）引擎已經移除（#272）。whisper.cpp 是唯一的本機引擎。只有從原始碼安裝的 Linux 版有過它。

先準備 whisper-server，兩種做法選一種：

- **改用 AppImage**。它內附 whisper-server 和 VAD 模型。它的設定與錄音和原始碼安裝分開，見 [`linux-appimage.md`](linux-appimage.md)。
- **留在原始碼安裝**。執行 `tools/build-whispercpp-fork.sh`：
  - 需要 docker。
  - 它建出 Vulkan 與處理器用的 whisper-server，沒有 CUDA。
  - 它也會下載 VAD 模型。
  - 用預設的輸出位置時，路徑都不必填。

再換模型，舊的模型檔不能用：

| 以前的模型 | 怎麼做 |
|---|---|
| 我們的 whisper-turbo-zhtw | 在「可用的模型」清單下載 |
| OpenAI 原版（tiny 到 large-v3-turbo） | 清單裡沒有。到 whisper.cpp 的[模型集合](https://huggingface.co/ggerganov/whisper.cpp)下載 ggml 檔，在「模型路徑」選它 |
| 自己轉成 CTranslate2 的模型 | CTranslate2 的資料夾不能直接轉。用原本的 Hugging Face 權重和 whisper.cpp 的 `models/convert-h5-to-ggml.py` 轉。沒有原本的權重，就留在 0.4.x |

舊的設定檔這樣處理：

- faster-whisper 的設定會拿掉。第一次儲存前，程式先備份成 `config.yaml.v<版本>.bak`。
- 「運算裝置」選過處理器的，新的引擎也用處理器。
- 模型不會沿用。沒有指定模型時，用電腦裡最新的 ggml 檔。
- 啟動時會通知一次，寫出現在用哪個模型，或還缺什麼。

程式下載過的舊模型不會自動刪除。「狀態」頁和模型清單會寫出大小，可以按「刪除」或「保留」。你自己的資料夾和 Hugging Face 的快取，程式不會動。

`initial_prompt` 需要我們的 whisper-server（內附的就是）。原版的 server 會忽略它。

## 運作方式

- App 啟動時（`create_local_model()`）在 `127.0.0.1` 的隨機空閒 port 上啟動一個常駐的 `whisper-server` 子行程，模型只載入一次；用 `/health` 等到 200 才算就緒。App 結束（`cleanup()`，含設定存檔後的重啟）以及 Python `atexit` 時會停掉它。
- **聲音只送給自己啟動的 server**（#425）。每次連線後、送出資料前，先向作業系統查是哪個行程接的。
  - 接的必須是啟動的那個行程，或它的子行程。
  - 是別的程式時，換一個 port 重試，最多三次。log 會寫 `another program answers on port N`。
  - 三次都不是時，啟動失敗，通知會說明原因。這不必等 180 秒的上限。
  - 這不需要我們的 patch，原版 `whisper-server` 也一樣檢查。
- **`server_path` 可以是腳本**，最後一行用 `exec whisper-server "$@"`。
  - 腳本不能請別人啟動 server，例如 `docker run` 或 `systemctl start`。
  - 容器裡的 server 要走 API 模式，步驟見 [API 模式](guide-api.md#用容器裡的-whisper-server)。
- 每次聽寫把 16 kHz 錄音包成 WAV，POST 到 `/inference`，回應用 `response_format=text`，每行一個 segment，原樣串接（與 iOS app 相同），再交給既有的 `post_process_transcription()`。
- server 的 stdout 與 stderr 合成一條 pipe：每一行進記憶體裡最後 200 行的 ring（prompt 探測與啟動失敗訊息用），也寫進 `whisper-server.log`（見「記錄檔」）。`print_realtime` 關著時兩者都不含聽寫文字；`extra_args` 帶 `-pr`／`--print-realtime` 會直接拒絕，segment 格式（`[00:00:00.000 --> …]`）的行也一律丟掉。
- server 一律帶 `-pp`（`--print-progress`，0.3.0 浮動標籤的進度條）：每個請求每個解碼窗格在 stderr 印一行 `whisper_print_progress_callback: progress =  28%`，不含文字。實測（v1.9.6，77 秒錄音、`-ng`）印出 28、56、71、100 四行。這幾行只交給進度條，不進 ring、也不寫進 `whisper-server.log`；沒有任何進度條在等的時候直接丟掉。
- server 掛掉（行程不在，或連線層錯誤）時會**重啟一次**並重送；若掛掉時是在 GPU 上，重啟改用 CPU（`-ng`），而且這次執行期間都留在 CPU（見「Intel 內建顯示晶片」）。第二次還失敗就丟出 `WhisperCppError`，訊息寫明原因，並跳系統匣通知。GPU 上的 server 回 **HTTP 500** 時也走同一條路（見「GPU 上的 HTTP 500」）；其他 HTTP 錯誤，以及 CPU 上的任何 HTTP 錯誤，不重啟，直接報錯。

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
| （只有我們的 server） | `start_prompt` | 一個空格加 `common.initial_prompt`；沒有設定時不送這個欄位 |
| `-mc <N+1>` | `max_context` | `local.condition_on_previous_text` 開（預設）：224；關：hotwords 的 whisper.cpp token 數 + 1（上限 224），沒有 hotwords 時 0。見下方「參考前文」 |
| `--vad -vm …` | `vad` ＋ 啟動旗標 `-vm` | `vad_model_path` 有設**且** `local.vad_filter` 為 true |
| `-vt 0.5 -vspd 0 -vsd 2000 -vp 400` | `vad_threshold` 等四個欄位 | 0.5、0、2000、400 |
| `-sns` | `suppress_nst` | `whispercpp.suppress_nst` |

- **`-mc` 的 N 怎麼算**（#49 起不送請求）：server 沒有 tokenize 的 endpoint，而 whisper.cpp 不論音檔多短都跑完整的 30 秒 encoder 視窗，所以舊做法（啟動時送 1 秒靜音、`carry_initial_prompt=true`、`max_context=2`，從 stderr 的 `initial prompt is too long (N tokens)` 讀 N）在只有 CPU 的機器上要 35～47 秒。現在 `src/whispernib/whispercpp_tokens.py` 直接算：詞彙表讀自 ggml 模型檔本身（`whisper_model_load` 的 vocab 區塊，所以 English-only、large-v3 等任何模型都對），演算法照著正在執行的 server。我們的 server 有 patch 0016（#294），用 byte pair encoding，切法和模型自己的 tokenizer 相同，也和設定視窗的計數相同（`tests/fixtures/whispercpp_token_ids.json`）。它載入模型時會印 `prompt tokenizer = bpe`。沒有印這一行的是原版 whisper.cpp，例如自己建的 server。原版**不是 BPE**：先用 GPT-2 風格的 regex（C locale，非 ASCII 位元組都算「非字母非數字」）切字，再對每個字貪婪取最長的詞彙表前綴，程式會改用這種算法。原版算法的驗證：5509 筆 prompt 對真正的 `whisper_tokenize()`（v1.9.6）零差異；41 筆對真正 server 的 log 行零差異；`tests/fixtures/whispercpp_token_counts.json` 收 314 筆黃金值。模型檔讀不出來時才退回舊的探測請求（`PromptTokenProbe`，載入階段「準備中」，依 hotwords 快取），`prompt_source` 會是 `server probe`，CI 的 `--load-only` 會因此失敗。改了 hotwords 時重新計算，不重啟 server。
- **不能用 `max_context=1` 探測**：v1.9.6 在 `n_max_text_ctx = 1` 時 `n_take1` 變成 −1，server 回 500（`vector::_M_range_insert`，實測）。`max_context=0` 則會連 prompt 一起丟掉（STEP1-EVAL 已記錄）。
- server 與 CLI 的預設 `no_context` 都是 true，每次請求不會帶到上一次聽寫的內容。

### VAD 模型（Silero v6.0，#306）

程式附的語音偵測檔是 `ggml-silero-v6.0.0.bin`。它把沒有人說話的部分剪掉，剩下的才交給語音模型。

**選 v6.0 的原因：v6.2 會剪掉有些人的整段話。**
| 公開錄音，只跑偵測 | v6.2 | v6.0 | v6.3 |
|---|---|---|---|
| 752 段說話的錄音，有一處剪掉 3 秒以上 | 32 | **21** | 34 |
| 633 段含有沒人說話的聲音，這種聲音留下 1 秒以上 | 50 | **17** | 119 |

長錄音再用 r7.1 辨識一次。漏字是指連續漏掉 4 個字以上。

| 470 段 30 秒以上的公開錄音 | 漏字的錄音 |
|---|---|
| v6.2，沒有 patch 0028 與 0029 | 67 |
| v6.2，加上兩個 patch | 67 |
| v6.0，加上兩個 patch | **53** |

短錄音沒有變差。86 段 Common Voice 裡，錯字從 40 個變成 38 個（共 778 字）。
其中 5 段的偵測晚了 0.2 秒以上才開始，但是開頭的字一個也沒有少。

已知的限制：

- 21 段錄音仍然有一處被剪掉 3 秒以上。這時可以關掉「VAD 過濾」再試一次。
- 數字都是用 r7.1 在處理器上量的。

這個檔案是從 Silero 原本的模型轉出來的。`tools/make_vad_model.py` 可以再做一次，結果每個位元都相同。

### 初始提示詞（`initial_prompt`，#315）

原版的 server 只有一個 `prompt` 欄位，我們拿它放詞彙。patch 0017 加了第二個欄位 `start_prompt`。沒有這個欄位時，結果和以前逐位元組相同。

| 情況 | 結果 |
|---|---|
| 第一個窗格 | 讀詞彙，後面接初始提示詞 |
| 之後的窗格 | 不讀，換成前一個窗格辨識出的文字（「參考前文」關著時沒有） |
| 「參考前文」關著 | 第一個窗格照樣讀。`max_context` 不限制它 |
| 詞彙很長 | 初始提示詞只用 223 個 token 裡剩下的，保留結尾。沒有剩就不讀 |
| 溫度 0.6 以上的重試 | 不讀，和所有的提示一樣 |
| 開了 VAD | 照樣讀。第一個窗格從第一段語音開始 |
| 即時預覽 | 不讀。預覽的解碼器沒有提示 |
| 連續模式的第二段起、轉錄的第二句起 | 不送。前一段的真實文字取代它（下一節） |

最後一列的理由：引擎會把 `start_prompt` 放在最後面，也就是夾在前一段的文字和聲音中間。如果前一段的文字沒有空間可送，初始提示詞照樣送。

### 前一段的文字（連續模式、轉錄，#283）

連續模式和轉錄會把前一段寫出的文字接在 hotwords 後面，一起當作 `prompt` 送出。整串超過 223 個 token 時，whisper.cpp 只留最後的 223 個，被丟掉的是開頭，也就是詞彙。以前程式固定接上最後 200 個字元，200 個中文字大約是 205 個 token，詞彙幾乎全部不見。

現在的規則（`transcription.context_to_send`）：

- 詞彙整份保留。前文只用剩下的 token，從舊的那頭截掉，最多仍是 200 個字元。
- 算的是接好的整串，和送出的內容相同，用的是上面的 `whispercpp_tokens`，不送請求給 server。
- 詞彙自己就佔 223 個 token 以上時，不接前文。
- 模型檔的詞彙表讀不出來時沒辦法算。這時改用位元組數當上限（一個 token 至少一個位元組），所以詞彙不會被截，只是前文比較短，長的詞彙清單則完全不接前文。轉錄在這種情況本來就不接前文。
- `decode.jsonl` 和 `sessions.tsv` 記的是實際送出的前文。

API 模式裡，`initial_prompt` 和前文是同一串，也用同樣的規則保留 `initial_prompt`。

### 參考前文（`condition_on_previous_text`，0.3.0）

設定是 `model_options.local.condition_on_previous_text`，預設開。它只決定 `max_context`：**開 = 224，關 = N + 1**（N 是 hotwords 的 token 數，上限 223；沒有 hotwords 時 0）。`carry_initial_prompt` 照舊有 hotwords 就是 true。

開之前先確認了同一個請求裡**上一個窗格的前文擠不掉 hotwords**。依據是 v1.9.6（`96ec4d9`）`src/whisper.cpp` 的 `whisper_full_with_state`：

| 行 | 行為 |
|---|---|
| 7114 | 每個窗格的 prompt 預算 `max_prompt_ctx = min(max_context, n_text_ctx / 2)`；Whisper 的 `n_text_ctx` 是 448，所以硬上限 224 |
| 7133～7144 | `carry_initial_prompt` 時，hotwords 在**每次請求開始時**放進 `prompt_past0`，取最後 `min(N, max(1, max_prompt_ctx − 1))` 個 token（超過 223 時印 `initial prompt is too long` 並丟掉**開頭**），之後整個請求不再改 |
| 7298～7316 | 每個窗格（溫度 < 0.5 時）組 prompt：`[sot_prev]` ＋ **整份 `prompt_past0`** ＋ 前文的**最後** `min(max_prompt_ctx − n_take0 − 1, 前文長度)` 個 token，再接 `sot`、語言、task。hotwords 不受前文長度影響；前文從舊的那頭被截 |
| 7798～7808 | `carry_initial_prompt` 時，前文（`prompt_past1`）每個窗格都先清空，只放**上一個窗格**解出的 token（判定為無語音的窗格不放） |

所以開的時候，一個窗格的 prompt 是：hotwords 全部（最多 223），加上一個窗格的前文最多 223 − N 個 token。N 接近 223 時前文就很少或沒有，但 hotwords 不會少。`max_context` 再大也沒用（224 是硬上限），所以開的值固定是 224，不需要 N。`max_context = 1` 仍然不能用（`n_take1 = −1`，server 回 500）；兩種模式都不會產生 1（有 hotwords 時最小是 2）。

實測（2026-12-10，`~/src/whisper.cpp` v1.9.6 現成的 `whisper-server`、`-ng`、q8_0，jfk.wav 重複 7 次約 81 秒，合成的英文 hotwords，在 gdb 裡攔 `whisper_decode_internal` 印出每個窗格 prompt 的 token）：見下表。

| arm | `carry_initial_prompt` | `max_context` | hotwords N | 窗格 1～4 的 prompt：hotwords 在最前面且完整？ | 窗格 2～4 的前文 token 數 |
|---|---|---:|---:|---|---|
| 開（新的預設） | true | 224 | 72 | 4/4 是 | 57、57、57 |
| 開，清單接近上限 | true | 224 | 216 | 4/4 是 | 7、7、7（223 − 216） |
| 開，清單超過上限 | true | 224 | 288 | 4/4 是（log：`initial prompt is too long (288 tokens), will use only the last 223 tokens`，每個窗格都是同樣的 223 個） | 0、0、0 |
| 關（舊的行為） | true | 73 | 72 | 4/4 是 | 0、0、0 |
| 對照：不 carry | false | 224 | 72 | 4/4 是，但前文累積（57、114、143），再長就會從 hotwords 那頭截 | 57、114、143 |
| **反向對照**：不 carry、`max_context` 100 | false | 100 | 72 | **只有窗格 1 是**；窗格 2～4 的 99 個 token 開頭已不是 hotwords | — |
| `max_context` 1 | true | 1 | 72 | — | HTTP 500 `vector::_M_range_insert` |
| `max_context` 2 | true | 2 | 72 | 只留 1 個 hotwords token（log 有 too long 警告），HTTP 200 | 0 |

反向對照證明這個量法看得出 hotwords 被擠掉；`carry_initial_prompt=true` 的各組不論 `max_context` 多大都沒有發生。每個窗格的前文只有上一個窗格的 57 個 token（不會累積），與 7798～7808 行一致。單元測試 `tests/test_whispercpp_backend.py` 的 `whispercpp_window_prompt` 把上面這幾行原始碼抄成 Python，對 N = 1～229、300、448 與各種前文長度檢查兩種模式都滿足「hotwords 全保留、前文只用剩下的」。

和 faster-whisper 不同的地方（都不影響 hotwords）：

- **溫度 fallback 不重設前文。** 溫度 ≥ 0.5 的那次解碼整個 prompt（含 hotwords）都不用（7298 行，faster-whisper 也一樣不放 prompt）；但 whisper.cpp 不像 faster-whisper 的 `prompt_reset_on_temperature`（0.5）會把前文清掉：用高溫解出的文字照樣成為下一個窗格的前文。關掉這個設定可以避免。
- **最後不到 5 秒的窗格** prompt 全部清空，hotwords 也一樣（7234～7238 行）；這與 `max_context` 無關，開或關都一樣，從 v1.9.6 起就是如此。

## 準確度與速度（249 個標註 clip，這台 RTX 5060 Ti）

2026-12-02 量測，whisper.cpp v1.9.6（`96ec4d9`）CUDA 建置，profile `breeze-turbo-r32`，目前的 hotwords（whisper.cpp 算 178 個 token，所以 `max_context` 179），VAD-C ＋ `-sns`。對照組是同一個 stamp 的 `whisper-cli` arm（`<q>-vadC-sns`，一個行程處理全部 clip）。可用 clip 現在是 295 個（STEP1 時是 249 個；`corrections.jsonl` 從 290 行增加到 340 行）。

| arm | clips | CER raw % | CER post % | 術語召回 | raw 文字與 CLI 對照組相同 | Δ post 對 CLI (pp) | 載入 s | 每 clip 平均 s | 每 clip 中位數 s | 重啟次數 |
|---|---:|---:|---:|---|---:|---:|---:|---:|---:|---:|
| wcpp-q8_0-cuda | 295 | 5.11 | 5.01 | 45/59 | 295/295 | +0.00 | 0.59 | 0.347 | 0.209 | 0 |
| q8_0-vadC-sns（CLI 對照） | 295 | 5.11 | 5.01 | 45/59 | — | — | — | — | — | — |
| wcpp-f16-cuda | 295 | 4.58 | 4.49 | 46/59 | 295/295 | +0.00 | 0.87 | 0.369 | 0.230 | 0 |
| f16-vadC-sns（CLI 對照） | 295 | 4.58 | 4.49 | 46/59 | — | — | — | — | — | — |

- 「載入」＝ `create_local_model()` 的時間：啟動 server、等 `/health`、prompt token 計數（#49 起在本機算，不再是一次請求）。不含一次用公開的 `jfk.wav` 暖機。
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

## 串流即時預覽（#208，0.4.0）

錄音時，浮動視窗旁的文字框先顯示目前聽到的內容。預覽只給你看，貼上的文字仍然是錄音結束後的完整轉寫。預覽**預設開啟**（「設定 › 錄音 › 提示 › 錄音時即時預覽（Whisper）」，需要「顯示狀態視窗」開著），但檔案要你按下按鈕才會下載（#235）。程式在 `whispercpp_preview.py`（要哪些檔案、為什麼沒有預覽）、`ui/preview_needs.py`（開關下方的訊息）、`whispercpp_backend.py`（啟動與備援）與 `whisper_stream_wcpp.py`（錄音時送聲音）。

### 一份模型，兩種用途

同一個 `whisper-server` 行程、同一份載入的模型，做預覽也做最後的轉寫。預覽時 adapter 開著（encoder 逐塊計算）；最後的轉寫不經過 adapter，所以**貼上的文字與沒有 adapter 時相同**。與原版 whisper.cpp v1.9.6 比對 token id，全部相同：

| 後端 | 比對的錄音 | 精度 | 情況 |
|---|---|---|---|
| CUDA（V100） | CV300（300 段）＋聽寫 50 段 | q8_0、f16 | 閒置、預覽同時在送聲音 |
| Vulkan（RTX 5060 Ti） | 公開語音 300 段（不是 CV300）＋聽寫 50 段 | q8_0、f16 | 閒置、預覽同時在送聲音 |
| CPU | 公開語音 300 段（不是 CV300）＋聽寫 50 段 | q8_0 | 第一輪（patch 拆分前的程式）；最終程式另跑聽寫 50 段（閒置） |

說明：比對方法看得出差異（原版的 q8_0 對 f16 在 CV300 是 294/300、在聽寫 50 段是 44～48/50，依後端而異）。patch 0014 後來換成上游的版本，只改到配置失敗之後的路徑；換完後在 CPU 與 Vulkan 的部分項目重跑過，CUDA 沒有重跑。這種逐字比對**還沒有在 GTX 1650 上做過**。Windows 上 fork 以 MSVC 建置（15 個 patch、MSVC 19.44，CI run 51115829631 起）；`/stream` 路由在 CI 的 Windows 上用 CPU 跑過（run 51125672599：staged 的 server、r7.1 q8_0 與 adapter，一段 11 秒的 jfk.wav，4 步、23.7 秒，文字正確）。Windows 的顯示卡（Vulkan）用過 GTX 1650，數字見[下面](#gtx-1650-的實測)。

### 需要的檔案

預覽只支援 r7.1 與 r6。每一輪要兩個檔案：

| 檔案 | 從哪裡取得 |
|---|---|
| 模型 `ggml-whisper-turbo-zhtw-<r7.1 或 r6>-q8_0.bin`。選 f16 時要 f16 檔。r7.1 選了 q6_k 時要 q6_k 檔 | 「設定 › 模型」清單下載 |
| adapter（47.2 MB）：r7.1 是 `…-r7.1-blockcausal1-adapter-v2.gguf`，r6 是 `…-r6-blockcausal1-adapter.gguf` | 開關下方訊息的「下載預覽檔」，或「設定 › 模型」清單的「r7.1 即時預覽」「r6 即時預覽」 |

adapter 的來源：release [`…-r7.1-blockcausal1-v2`](https://github.com/iblislin/whisper-nib/releases/tag/models-whisper-turbo-zhtw-r7.1-blockcausal1-v2) 與 [`…-r6-blockcausal1`](https://github.com/iblislin/whisper-nib/releases/tag/models-whisper-turbo-zhtw-r6-blockcausal1)。

r7.1 的舊預覽檔（`…-adapter.gguf`，沒有 `-v2`）：

- 仍可用於 q8_0 與 f16。不必重新下載。
- 不能用於 q6_k。要跑 q6_k，請下載新檔。

- adapter 要和選用模型同一輪。載入到別的模型會被拒絕。
- Windows 的 `q8_0` 完整版安裝檔與 `-q8_0-portable.zip` 已經內附 r7.1 的 adapter（以及模型），r7.1 不必另外下載。
- 下載用 release 的 `SHA256SUMS.txt` 核對，下載完引擎會自己重新載入，下一次錄音就有預覽，不必重新啟動程式。自己把檔案放進模型資料夾也可以，下次載入引擎時生效。
- 從 0.3.x 更新的設定檔，開關會打開一次（設定檔版本 6）；之後你關掉就一直是關的。
- 引擎必須是本機模型、運算裝置是 GPU、語言是中文或自動偵測。
- 原版 `whisper-server` 沒有預覽。要用本文下一節的 fork。

### 精度：預設「小檔」

設定在「設定 › 模型 › 即時預覽時的模型精度」（`model_options.whispercpp.stream_precision`）。預覽開著時才出現。這個檔案也負責最後的轉寫。

| 選項 | 用哪個檔案 |
|---|---|
| 小檔（q8_0 或 q6_k），預設。設定檔裡寫 `q8_0` | 清單上選 q6_k 就用 q6_k。否則用 q8_0。只有 q6_k 檔時用 q6_k |
| `f16` | f16。比小檔多用約 0.7 GB 顯示記憶體 |

- f16 啟動不了時改用小檔。原因寫在「狀態」頁，你的設定不變。
- q6_k 沒有更小的檔可改用。啟動不了時，不開即時預覽，照常聽寫。
- 改用的檔案也失敗時沒有預覽，聽寫照常。
- 只有舊預覽檔又選了 q6_k 時：有 q8_0 檔就用 q8_0，沒有就沒有預覽。兩種情況都可以下載新的預覽檔。
- **q8_0 檔本身損壞、載入不了時**，程式改用你在清單上選的檔案（例如 f16），不帶預覽，聽寫照常。這個結果會保留到引擎重新載入，不會每次重試。程式接著檢查載入失敗的那個檔案；檢查碼不符時，通知和「狀態」頁會寫出檔名，按「重新下載這個模型」換掉它之後，預覽自動恢復。選用的檔案也載入不了，或選的就是損壞的那個檔案時，沒有別的檔案可用，引擎會啟動失敗並說明原因。

### 你會看到什麼

- 錄音滿約 4 秒出現第一段預覽，之後大約每 2 秒更新。
- **開著但不能用時**，開關下方有一則訊息，說明缺什麼，能一鍵解決的附一個按鈕：下載預覽檔、下載或改用支援的模型、開啟狀態視窗。API 模式、其他引擎、其他語言、沒有使用 GPU、原版 server 只有說明。解決後訊息就消失。開關永遠都在，也不會變灰。
- **「狀態」頁**寫按一下就能解決的原因（缺檔案、模型不支援、狀態視窗關著）、試過但失敗的原因（顯示記憶體不足、server 當掉、預覽檔被拒絕等），以及 f16 放不下而改用 q8_0。按什麼都不會變的狀態（沒有使用 GPU、API 模式、其他引擎、其他語言、原版 server）只寫在開關下方。
- **第一次（剛安裝，或更新顯示卡驅動後）可能停頓。** 顯示卡驅動要先編譯 shader。實測（RTX 5060 Ti、Vulkan、q8_0，驅動的快取是空的）：server 啟動到就緒 18.8 秒（快取有資料時 0.9 秒），第一段錄音裡最長卡 3.4 秒。
- **連續模式**下，上一段的最後轉寫和下一段的預覽同時用顯示卡，最後轉寫會變慢。同一張卡上 50 段聽寫的中位數從 0.48 秒變 0.75 秒。
- **電腦很慢時不會因此失去預覽**：server 載入後 5 秒內沒回答 `/stream/info`，程式就看它的啟動紀錄。server 開 port 之前已經寫下 `ready` 或失敗原因，所以不必再問，也不必多等。
- **預覽造成的當掉只讓你失去預覽**：見下面「在 GPU 上掛掉時改用 CPU」。

### GTX 1650 的實測

一台有 GTX 1650（4 GB）的 Windows 電腦，用 0.4.0-rc.1 日常聽寫（#208）。設定是 Vulkan、r7.1 q8_0，並開著預覽。

- `whisper-server` 用了 1,676 MB 顯示記憶體。所有程式一共用了約 3.1 GB。備援沒有啟動過。
- 錄音結束後，等最後文字的時間如下：

| 錄音長度 | 時間 |
|---|---|
| 5 秒以內 | 中位數 1.64 秒 |
| 5 到 10 秒 | 中位數 1.81 秒 |
| 10 到 30 秒 | 中位數 2.31 秒，最慢 2.9 秒 |
| 超過 30 秒（只有 3 段） | 5.2 秒 |

### 還沒有的

- GTX 1650 上預覽自己的延遲還沒有量。q6_k 的預覽只在 RTX 5060 Ti 上量過。
- API 模式的預覽：伺服器要能在錄音途中送回文字，目前沒有這種路由。

## 從原始碼建 fork 的 server（#168、#208）

MSI 與 AppImage 內附的 `whisper-server` 是 **fork**：whisper.cpp v1.9.6（`96ec4d9`）加上 `packaging/whisper.cpp/patches/` 的 patch 系列（見該資料夾的 `README.md`）。建置時用 `git am` 套用，並檢查結果的 tree hash 等於 `packaging/linux/pins.env` 的 `WHISPER_CPP_PATCHED_TREE`（Windows 的 `windows-msi.yml` 有同一個值，`tests/test_linux_packaging.py` 比對兩者），patch 少一個、多一個或順序不同都會讓建置失敗。不帶 `--stream-adapter` 時行為與原版相同（`/inference` 逐 token 相同）；帶了之後多出串流預覽的 `/stream/*` 路由（見 [`packaging/whisper.cpp/README.md`](../packaging/whisper.cpp/README.md)），`/inference` 仍然相同。

從原始碼執行 app 的人要自己建，指令與 AppImage 的 whisper.cpp 那一步相同，只是只建這一步：

```bash
tools/build-whispercpp-fork.sh [--out DIR] [--test-programs] [--cache DIR]
```

- 需要 docker 與 git，主機上不安裝任何東西；在 AppImage 的 build 容器（Ubuntu 22.04）裡建，所以結果可以在 glibc 2.35 以上的系統執行。建置包含 Vulkan 與每一個 CPU 變體，沒有 CUDA；第一次要下載約 0.5 GB 的 Vulkan SDK（放在快取，之後重用）。
- 預設輸出到 `~/.local/share/whispernib/whisper.cpp-fork/`：`whisper.cpp/whisper-server` 與同資料夾的函式庫（RPATH 是 `$ORIGIN`，整個資料夾可以搬動），`whisper.cpp/fork.txt` 記錄建置用的 tag、commit、tree 與 patch 名稱。
- 腳本最後印出 `server_path: …`。用預設的輸出位置時，程式自己找得到。用了 `--out` 才要填進設定：

  ```yaml
  model_options:
    whispercpp:
      server_path: /home/USER/.local/share/whispernib/whisper.cpp-fork/whisper.cpp/whisper-server
  ```

- `--test-programs` 另外建 `whisper-stream-encode` 與 `whisper-stream-decode`（patch 加的測試程式，放在 `whisper.cpp/test-programs/`，帶自己的函式庫：它們不呼叫 `ggml_backend_load_all()`，所以用另一次把 backend 連結進去的建置，而不是 server 那份 `GGML_BACKEND_DL` 的建置）。發版前用真的模型手動跑 `--api-test`（CI 只用很小的合成模型跑，見下面的「用 sanitizer 檢查 fork」；真的模型要下載約 1 GB）：`test-programs/whisper-stream-decode -m <r6 的 ggml 模型> --adapter <adapter.gguf> --api-test`，應該是 61/61。這兩個程式不會進 MSI 或 AppImage。
- 指到舊的原版 `whisper-server`（沒有 fork）的 `server_path` 仍然照舊可用，只是沒有即時預覽。app 把它當成「沒有預覽」，開關下方的訊息會說這個 `whisper-server` 是沒有即時預覽的版本；要預覽就用這個腳本建 fork，再把 `server_path` 指過去。
- Windows：`build-whispercpp.ps1 -TestPrograms` 另外建一份 backend 連結進去的版本，把兩個測試程式與它們的 DLL 放在輸出資料夾的 `test-programs\`；`ci.py stage` 一律不把它們放進 MSI，而且 stage 會讀 `whisper.cpp-fork.txt`，與 checkout 的 patch 清單不同（例如快取了舊的原版建置）就失敗。MSVC 建置在 #168 之前從未編譯過這些 patch 的 C++。

### 用 sanitizer 檢查 fork（#269）

patch 加的 C++ 有多個執行緒，也自己管理記憶體。`tools/native-sanitizers.sh` 用 sanitizer 重建 fork，再跑 `/stream` 路由的測試（`tools/streaming-d/wcpp_server_test.py`）與兩個 `--api-test`。`.github/workflows/native-sanitizers.yml` 在 patch、`packaging/linux/pins.env` 的版本、這些測試或 workflow 本身有改動的 push 時跑同一個腳本（`asan` 與 `tsan` 兩個 job 同時跑），也可以手動啟動。在自己的電腦上：

```bash
tools/native-sanitizers.sh asan      # 釋放後使用、越界、記憶體洩漏、未定義行為
tools/native-sanitizers.sh tsan      # 執行緒之間的資料競爭
```

- 需要 git、cmake、ninja、有 sanitizer 函式庫的 gcc，以及裝了程式套件的 Python（不是 `python3` 時用 `--python` 指定）。只用 CPU。預設用掉所有核心，`--jobs N` 限制編譯時的數量；`--work DIR` 指定原始碼、建置結果與 `logs/` 放哪裡，不指定就用新的暫存資料夾，用完要自己刪。
- 只下載固定版本的 whisper.cpp 原始碼（commit 與套完 patch 的 tree hash 都會檢查；`--source DIR` 改用已有的 clone）。不下載模型：`tools/streaming-d/tiny_model.py` 用 whisper.cpp 的 repository 裡的詞彙檔做一個約 10 MB 的合成模型。它聽不懂任何話，只用來執行每一條程式路徑。
- 結束碼 0 表示沒有任何回報，而且每一項檢查都通過；有回報時內容會印出來。`tsan` 若一開始就停在 `unexpected memory mapping`，是核心的位址隨機化位元太多，先執行 `sudo sysctl vm.mmap_rnd_bits=28`（CI 也這樣做）。

同一個腳本也檢查程式的引擎有沒有遵守 `docs/api/openapi.yaml`（#383）。`tests/local_engine_bridge.py` 把本機引擎放在伺服器的 API 後面，再跑每個伺服器都要通過的那組測試。發版前可以用真的模型手動跑：

```bash
python tests/local_engine_bridge.py --server <whisper-server> --model <ggml 模型> --vad <VAD 模型> --audio <有人說話的 wav>
```

改了 patch、測試或腳本之後，用對照組確認 sanitizer 還抓得到錯。它把一個已知的錯放回去，**抓到了才算通過**：

```bash
tools/native-sanitizers.sh asan --control      # 拿掉 patch 0014：KV cache 的釋放後使用；q8_0 的 tiles 多寫一欄：越界
tools/native-sanitizers.sh tsan --control      # `/stream` 的 begin 不上鎖：資料競爭
```

CI 上的對照組要手動啟動，勾選 `control`。

這裡沒有檢查到的：Vulkan 與 CUDA、完整的量化模型（q8_0 只檢查矩陣相乘）、Windows，以及發佈版使用的 OpenMP（它的函式庫沒有 sanitizer 的標記，ThreadSanitizer 會把它的每個同步點誤報成競爭，所以這裡關掉，改用 ggml 自己的執行緒）。`tsan` 不測「記憶體配置失敗」的情況。合成模型也看不出辨識結果對不對，所以發版前仍要用真的模型手動測。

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

## Intel 內建顯示晶片（Iris Xe／Xe-LP，0.1.2）

2026-12-03。有位同事的筆電是 Iris Xe。下面四點是事前調查的結論（沒有在 Intel 機器上重現過），這一版的改動都是針對它們：

| 已知問題 | 來源 | 這一版的對策 |
|---|---|---|
| whisper.cpp v1.9.6 **預設開啟 flash attention**；在 Intel Xe-LP 上它是 `vk::DeviceLostError` 讓 server abort 的嫌疑，而且比較慢 | whisper.cpp #3537：`--no-flash-attn` 讓 4 台 Intel 機器穩定下來；Pager-dot/vid_translate PR #2：i7-1255U 上 FA 開 1197 ms、關 658 ms（約 1.8 倍） | `whispercpp.flash_attn: auto`（預設）在 Intel 上傳 `-nfa` |
| turbo **q8_0** 在 Intel 內建顯示晶片上轉寫出亂碼，同一台機器 f16 正常（0.1.2 當時的疑慮） | whisper.cpp #3047；**0.1.4 更正**：那是 ggml 第一版 DP4A MMQ shader 的 bug（`cache_a_dm[TM]` 太小），已由 llama.cpp #12722／whisper.cpp `f82622180`（v1.7.6）修掉；我們固定的 v1.9.6 含此修正（`mul_mmq.comp:102` 是 `block_a_cache cache_a[WMITER * TM]`） | 0.1.2 加過「Intel ＋ q8_0 建議改用 f16」的通知，**0.1.4 已移除**（見下方「Intel ＋ q8_0」） |
| ggml-vulkan 在裝置初始化之後**沒有 CPU fallback**：執行中 device lost 就整個行程 abort | 事前調查（2026-12-03） | server 在 GPU 上掛掉時，重啟一次改用 CPU 並重送這次聽寫 |
| Xe-LP 沒有 cooperative matrix；Intel 已把 11～14 代移到 legacy 驅動分支（只修重大問題，2025-09-19 起） | 事前調查（2026-12-03） | 沒辦法修，只能靠上面三項降低風險 |

### 判斷是哪一張 GPU

從 whisper-server 自己的啟動 log 讀（`DeviceLog`），格式取自 `~/src/whisper.cpp`（v1.9.6，`96ec4d9`）的原始碼，NVIDIA 那行並在這台機器上實際抓過：

- `ggml_vulkan: 0 = NVIDIA GeForce RTX 5060 Ti (NVIDIA) | uma: 0 | …`（`ggml_vk_print_gpu_info`）：編號就是 backend 名稱 `Vulkan<N>`；括號裡是驅動名稱。Mesa 的裝置名稱本身也有括號（`Intel(R) Iris(R) Xe Graphics (TGL GT2) (Intel open-source Mesa driver)`），所以取 `| uma:` 前**最後一組**括號當驅動。
- `whisper_backend_init_gpu: using Vulkan0 backend` → 實際用的裝置；`whisper_backend_init_gpu: no GPU found` → CPU。`-ng` 時也一律算 CPU。
- 另外讀 `flash attn = N`（server 實際的 flash attention 狀態）與 `whisper_model_load: ftype = N`（7 = q8_0、1 = f16）。
- 結果放在 `backend.device_name`、`backend.vendor`（`intel`／`amd`／`nvidia`／`other`／`cpu`）；log 兩種行都沒有時是 `(None, 'other')`，在 crash fallback 裡當成 GPU 處理（保守的那一邊）。
- `/health` 回答以後，程式先等這兩種行其中一行讀完，才判斷裝置（#428）。這一行在 `/health` 回答之前就在 pipe 裡。server 一直沒有印時，最多等 5 秒，然後照常使用。`whisper-server.log` 會記下 `named no device within 5 s`。

### flash attention：在模型載入前就重啟

`ggml_vulkan: N = …` 這幾行在 backend registry 初始化時就印出來，**早於** `whisper_model_load` 讀權重（實測 log：裝置行在 `loading model from …` 之前）。所以 `auto` 且還不知道廠牌時，先照 server 預設啟動，一邊看 log：要用的那張（第 `gpu_device` 張 Vulkan 裝置，`-dev`／`WHISPER_ARG_DEVICE`，預設 0；若 log 先列了 CUDA 裝置就不預測）是 Intel 的話，立刻停掉這個 server，改帶 `-nfa` 重新啟動。模型只完整載入一次。

考慮過的另一個做法是先跑一次「裝置探測」：`whisper-server -m <不存在的檔案>` 會列出裝置後以 exit code 3 結束，這台實測約 0.05 秒。沒有選它，因為它在**每一張** GPU（包括同事的 AMD）上都要多做一次 Vulkan 初始化；現在的做法只有 Intel 要付這個代價。萬一裝置要到載入後才看得出來（例如 CUDA 裝置排在前面），載入完成後若 `using` 指的是 Intel 而 `flash attn = 1`，就再重啟一次（這時會載入兩次）。

實測（2026-12-03，這台 RTX 5060 Ti，`~/src/whisper.cpp-vulkan`，q8_0，jfk.wav）：

| 情境 | server 旗標 | server 回報 `flash attn` | 結果 |
|---|---|---|---|
| `flash_attn: auto`，NVIDIA | 無 | 1 | 108 字，含 "country"；只啟動一次 |
| `flash_attn: off` | `-nfa` | 0 | 108 字，含 "country" |
| `auto`，把 NVIDIA 假裝成 Intel（測試用 patch `vendor_of`） | 第一次無，第二次 `-nfa` | 0 | 第一個 server 在裝置行出現後約 70 ms 被停掉，停在讀 hparams、還沒上傳權重（沒有 `Vulkan0 total size` 那行）；整個啟動 0.93 秒 |
| `off` 中途 `kill` server | 重啟成 `-nfa -ng` | 0 | 同一段 jfk.wav 在 CPU 上重送成功（14.9 秒），發出一次通知 |

這只證明旗標與重啟的管線正確；**Intel 上 `-nfa` 是否真的穩定，只有在 Iris Xe 上才能確認。**（q8_0 是否亂碼這一點，已在 0.1.4 由真機確認沒有問題，見下方「Intel ＋ q8_0」。）

### 在 GPU 上掛掉時改用 CPU

ggml-vulkan 沒有 CPU fallback，device lost 會讓 whisper-server 整個結束。所以：server 在 GPU 上啟動完成之後，如果在某次聽寫時發現它已經不在、或請求中途連線斷掉，就**重啟一次並帶 `-ng`**，重送同一段錄音，跳通知「GPU 發生錯誤，已改用 CPU（較慢）。請把 %APPDATA%\WhisperNib\logs 傳給開發者」，之後這次執行都留在 CPU（設定改了要重啟 server 也一樣），重新開 app 才會再試 GPU。原本就在 CPU 上的 server 掛掉時，照舊用同樣旗標重啟一次，不通知。CPU 也失敗時丟出 `WhisperCppError`（`failed again after a restart on the CPU` 或 `could not be restarted`），並跳「轉寫失敗」通知；錄音在轉寫前就已依 `misc.save_recordings` 存檔，不會因此不見。

**開著即時預覽時多一步**（#208）：掛掉的 server 如果載入了預覽的 adapter，原因可能就是預覽多用的顯示記憶體。所以第一次先在 GPU 上重啟、不帶 `--stream-adapter`，重送同一段錄音，這次執行不再有即時預覽，原因寫在「狀態」頁和開關下方，不跳通知；再掛一次（或這次重啟失敗）才照上面的做法改用 CPU。

**GPU 上的 HTTP 500**（#208）：beam search 的 cache（turbo 約 73 MB）放不進顯示記憶體時，server 不會當掉，而是對每一次聽寫都回 500。回應的內容分不出原因：記憶體不足、運算失敗、VAD 檔損壞都是 `failed to process audio`。所以用 CPU 對**同一段錄音**的回答來判斷：

1. server 帶著預覽時，先在 GPU 上重啟、不帶預覽，再送一次。預覽讓出的記憶體可能就夠了；成功的話留在 GPU，這次執行沒有即時預覽，不跳通知。
2. 還是 500（或本來就沒有預覽），改用 CPU 再送一次。成功就表示問題在 GPU：這次執行都留在 CPU，跳和上面相同的通知，原因寫在 `whisper-server.log`。
3. CPU 也回錯誤，表示問題在這個請求：回報錯誤、不跳通知，在 GPU 上重啟原來的 server（預覽也回來）。之後的 500 直接報錯，直到有一次轉寫成功，所以 VAD 檔損壞這類每次都會發生的錯誤，不會每次都重新載入模型。

一次聽寫因此最多等三次模型載入（GPU 不帶預覽、CPU、GPU）；有文字時最多兩次。唯一的例外是第 3 步還原帶預覽的 server 時預覽又配置失敗，那時會照啟動的順序再退（最多多兩次）。啟動時就因為這塊 cache 放不下而沒有預覽的 server（`failed -4 inference`），第一次聽寫才配置它：放得下就照常用 GPU，放不下就直接到第 2 步，多載入一次。

沒有做的：**模型載入期間**在 GPU 上就 crash（server 根本沒啟動成功）不會改用 CPU，app 會像以前一樣啟動失敗；這時要手動把 `device` 改成 `cpu`。

### server 停住不動（#340）

顯示卡的驅動程式可能停住。server 這時不回答，也不結束。

| 停在哪裡 | 等多久 | 然後 |
|---|---|---|
| 啟動，用 GPU | 180 秒 | 結束它，再啟動一次。第二次也停住就報錯，並請你重新啟動程式 |
| 啟動，帶著即時預覽 | 180 秒；模型載入後 120 秒 | 結束它，不帶預覽再啟動一次。這就是第二次 |
| 啟動，用 CPU | 180 秒 | 報錯，不再試 |
| 一段錄音，用 GPU | 錄音長度的 10 倍，至少 180 秒，最多 900 秒 | 和掛掉時一樣：先拿掉預覽，再改用 CPU |
| 一段錄音，用 CPU | 900 秒 | 重啟一次 |

- 180 秒比第一次編譯 shader 長得多（實測 18.8 秒）。
- 很慢的內建顯示晶片沒有量過。如果它要 10 倍的時間，也會改用 CPU。
- 有些 process 停在驅動程式裡，強制結束也沒有用。程式會寫進記錄，然後繼續。

### CPU 是不是比內建顯示晶片快（#307）

程式會自己量，再問使用者。它不會自己改設定，因為即時預覽只在 GPU 上執行。

| 項目 | 規則 |
|---|---|
| 哪些電腦 | server 的記錄寫 `uma: 1`，而且正在用 GPU。其他電腦什麼都不做 |
| 值得量 | 最近 5 次口述（30 秒以內）的中位數是 3 秒以上。server 啟動後的第一次不算 |
| 什麼時候量 | 2 分鐘沒有口述，也沒有錄音、轉寫或載入。沒有使用電池，處理器用量低於 25 %，記憶體放得下第二個模型 |
| 怎麼量 | 另外啟動一個 server，先 GPU，再 CPU。兩邊收到相同的 1 秒靜音 |
| 被打斷 | 一開始錄音，量測的 server 立刻結束，結果不用。一天最多試 3 次 |
| 什麼時候問 | CPU 的速度是 1.3 倍以上 |
| 什麼時候重量 | 換了模型、server、顯示晶片、處理器或執行緒數；或過了 180 天 |

- 改用 CPU 之後，程式會比較前後各 5 次口述。沒有比較快就會說，並提供「改回 GPU」。
- 結果存在 `ui-state.json` 的 `device_check`。
- 3 秒、1.3 倍和記憶體的門檻是估計值，還沒有在真的內建顯示晶片上量過。
- 要自己量，用 `python tools/device_speed.py <whisper-server> <模型檔>`。它只印出數字和裝置名稱。

### Intel ＋ q8_0（0.1.4 更正）

**q8_0 與 f16 在 Intel Iris Xe 上都可以用。** 0.1.2 加過一個通知，在 Intel ＋ q8_0 時建議改裝 f16，依據是 whisper.cpp #3047（q8_0 在 Intel 內建顯示晶片上轉寫出亂碼）。後來查證：

- #3047 是 ggml 第一版 DP4A MMQ shader 的 bug（`cache_a_dm[TM]` 陣列太小），由 llama.cpp #12722／whisper.cpp `f82622180`（v1.7.6）修掉；我們固定的 v1.9.6 含此修正（`ggml/src/ggml-vulkan/vulkan-shaders/mul_mmq.comp:102`：`block_a_cache cache_a[WMITER * TM];`）。
- 2026-12-03，一位同事在真的 Iris Xe 筆電上確認 q8_0 轉寫正確。

所以 0.1.4 移除了這個通知（連同「一次執行只提醒一次」的旗標與暫存通知路徑上的這一項）；測試改成斷言 Intel ＋ q8_0 **不會**產生任何通知。`flash_attn: auto`（Intel 上關閉）不變，它的理由是 #3537 的穩定性與速度，與這件事無關。

萬一哪天某個量化模型在某張顯示卡上真的轉寫出亂碼，文件上記載的緩解辦法是環境變數 `GGML_VK_DISABLE_INTEGER_DOT_PRODUCT=1`（關掉 DP4A 整數點積路徑）。

### 記錄檔

- `app_paths.log_dir()`：Windows 是 `%APPDATA%\WhisperNib\logs`；Linux 是 `~/.config/WhisperNib/logs`（Linux 版原本沒有記錄檔目錄，console 輸出進 systemd journal）。檔名 `whisper-server.log`，約 2 MB 換一個檔，保留五個舊檔（`.1` 到 `.5`），合計最多約 12 MB。
- 內容：server 的每一行輸出（`server | …`），以及 backend 的事件（`app    | …`：啟動旗標、裝置與廠牌、flash attention、ftype、載入時間、每次請求的音訊秒數、**字數**、耗時、重啟與 fallback 的原因）。**不寫聽寫文字**：測試用含特殊字串的回覆＋ segment 格式的 stdout 驗證過檔案與 console 都沒有它；實際的 v1.9.6 server 轉寫 jfk.wav 後，記錄檔裡也找不到 "country"（同一個檔裡有 `Running whisper.cpp inference` 這種 stdout 行，代表 stdout 確實有被記錄）。
- 系統匣選單「**開啟記錄資料夾**」開啟這個資料夾（不存在就先建立）。
- 注意同一個資料夾的 `whispernib.log` 和它的舊檔（app 的 stdout）可能**含轉寫文字**（「輸出到終端機」開著時；新安裝預設關閉）。要請同事回傳的是 `whisper-server.log`，不是整個資料夾。程式的通知也只寫這個檔。

## 模型路徑含中文（Windows，#79）

whisper.cpp 在 Windows 以 ANSI 字碼頁讀 `-m`／`-vm` 的路徑，含中文時會被轉壞，server 以 0xC0000409 結束。解法分三層，由 `whispercpp_backend.process_paths(model, vad, utf8=…)` 決定實際給 server 的參數：

1. **主要作法：manifest。** `whisper-server.exe` 在建置時（`packaging/windows/build-whispercpp.ps1` 以 `mt.exe` 嵌入 `packaging/windows/whisper-server.manifest`）帶有 `<activeCodePage>UTF-8</activeCodePage>`。Windows 10 1903（build 18362）以後，這讓該程序的 argv 與 ANSI 檔案 API 都是 UTF-8，完整的中文路徑原樣傳入即可，**不需要 8.3 短檔名**（資料碟、受管理的電腦常把它停用）。app 啟動 server 前用 `pe_resources.declares_utf8_code_page()` 讀 exe 的 RT_MANIFEST，確認真的有這個設定（使用者自己指定的 server 可能沒有），且 `server_reads_utf8()` 檢查 Windows build ≥ 18362。
2. **後備：8.3 短路徑**（`GetShortPathNameW`），用在舊版 Windows 或沒有 manifest 的 server，且只在結果是純 ASCII 時採用（停用 8.3 時 Windows 會原樣回傳長路徑）。
3. **都不行：** `WhisperCppError`，請使用者把檔案移到純 ASCII 路徑或啟用 8.3 短檔名（有 zh-TW 翻譯，經 `ENGINE_FAILED` 通知顯示）。

路徑全是 ASCII（或不是 Windows）時什麼都不改。用到非 ASCII 路徑時，`whisper-server.log` 與 console 各記一行（說明是 UTF-8 還是短檔名，只含檔名、不含路徑）。

- **絕不把工作目錄設成模型所在資料夾**：Windows 版 whisper.cpp 以 `GGML_BACKEND_DL=ON` 建置，ggml 的 backend 載入器除了執行檔所在資料夾，也會搜尋目前工作目錄的 `ggml-*.dll`；模型資料夾（下載、桌面）使用者可寫，等於讓人放一個 DLL 就被載入。因此 Windows 上 `server_cwd()` 明確把工作目錄設為 `whisper-server.exe` 自己的資料夾（原本是繼承 app 的工作目錄，隨啟動方式而異）；其他平台不變。
- `whisper-server.exe` 本身在中文路徑可以正常啟動，所以呼叫方式不動。提示詞 token 數由 Python 直接讀模型檔計算，不經 whisper.cpp，不受影響。
- CI：`check-server-manifest` 讀 staged `whisper-server.exe` 的 RT_MANIFEST，沒有 `activeCodePage UTF-8` 就讓建置失敗；`smoke-nonascii` 把整個 staged app 複製到 `build\非 ASCII 路徑\`，印出傳給 server 的完整模型路徑，跑 `--selftest --load-only`，並要求 `whisper-server.log` 的那一行是 UTF-8 路線（不是短檔名後備）。whisper.cpp 的建置結果有快取，快取 key 含 `build-whispercpp.ps1` 與 manifest 檔的 hash。

## 其他

- Vulkan 版本的準確度與速度還沒有在 AMD 的顯示卡上量過。
- whisper-server 的 `--public` 靜態檔目錄預設是相對路徑 `examples/server/public`。找不到就回內建頁面，不影響 `/inference`。它只綁 `127.0.0.1`，不對外。

## 重現

```
# 單元測試（不需要 whisper.cpp、模型或 GPU；用 tests/fake_whisper_server.py 當 server）
QT_QPA_PLATFORM=offscreen ~/venv/whisper-nib-314/bin/python -m unittest discover -s tests -p 'test_*.py'

# 準確度（在 ~/git/whisper-dictate-ios；ct2 以外的 arm 都只寫到 ~/.local/share/whisper-dictate-ios/eval-runs/）
PY=~/venv/whisper-dictate-ios/bin/python
$PY scripts/eval.py run --arms q8_0-vadC-sns wcpp-q8_0-cuda f16-vadC-sns wcpp-f16-cuda --stamp STAMP
$PY scripts/eval.py wcpp-compare --stamp STAMP      # 只印數字
```

`wcpp-*` arm 在 `~/venv/whisper-writer` 的子行程裡跑桌面版的程式路徑：`ConfigManager`（profile `breeze-turbo-r32`，設定只在記憶體裡覆寫）→ `create_local_model()` → 每個 clip `transcribe_local()` → `post_process_transcription()`；不呼叫 `transcribe()`（它會存錄音）。對照組是同一個 stamp、同一份 hotwords 的 whisper-cli arm（`<q>-vadC-sns`）。
