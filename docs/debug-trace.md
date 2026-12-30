<!-- Copyright 2026 Iblis Lin <iblis@apache.org> -->
<!-- SPDX-License-Identifier: Apache-2.0 -->

# 除錯追蹤與錄音重播（`--debug-trace`、`--replay`）

0.2.0-rc.8 起的除錯工具，用來找出連續模式的畫面卡頓（GUI 停頓）和「input overflow」是從哪裡來的（`docs/rc8-plan.md` 第 7 項）。

**預設全部關閉**：沒有設定、沒有介面，沒給旗標時程式的行為與記錄檔格式跟以前完全一樣。要開，只能用命令列旗標，或環境變數 `WHISPERWRITER_DEBUG_TRACE=1`。

| 旗標 | 作用 |
|---|---|
| `--debug-trace` | 開啟追蹤：記錄檔每行加時間、每次聽寫一行 `timing:`、GUI 停頓偵測 |
| `--debug-stall-ms N` | 停頓超過 N 毫秒就傾印所有執行緒的堆疊（預設 200） |
| `--replay <wav>` | 用錄好的 WAV 取代麥克風，走真正的錄音流程；**單獨使用就會一併開啟追蹤** |
| `--replay-ring-ms N` | 重播時模擬的裝置緩衝區長度（預設 100），callback 晚於這個時間就會掉資料並標記 overflow |
| `--replay-exit` | 重播結束、最後一段轉寫完成後自動結束程式 |

## 追蹤寫到哪裡

| 檔案（安裝版） | 內容 |
|---|---|
| `%APPDATA%\WhisperNib\whispernib.log` | 開啟追蹤後每一行前面都有 `YYYY-MM-DD HH:MM:SS,mmm` 時間（和 `audio-input.log` 同格式）；每次聽寫一行 `timing:`；重播時另有 `replay:` 行 |
| `%APPDATA%\WhisperNib\logs\stall-traces.log` | GUI 執行緒每次超過 100 ms 沒有回應的記錄（起點與長度），以及停頓超過門檻時所有執行緒的 Python 堆疊。約 2 MB 換檔，留兩個舊檔 |
| `%APPDATA%\WhisperNib\logs\audio-input.log` | 原本就有：每一次 input overflow（重播時也一樣會記） |

（若在「設定」改過「記錄資料夾」，`logs\` 那兩個檔在你指定的資料夾。）

`timing:` 行只有毫秒數，**不含任何轉寫文字**。但 `whispernib.log` 可能有轉寫文字（見 `docs/windows-msi.md`）。原因是 `print_to_terminal` 開過；新安裝預設關閉。分享這個檔之前先確認。

### `timing:` 每個欄位

`timing: segment=… audio_ms=… save_ms=… request_ms=… server_ms=… engine_ms=… opencc_ms=… opencc_convert_ms=… opencc_build_ms=… replacements_ms=… exclamation_ms=… collapse_ms=… spacing_ms=… postprocess_ms=… transcribe_ms=… paste_ms=… chime_ms=… typing=…`

- `segment`：連續模式的第幾段，其他模式是 `-`。`audio_ms`：這段音訊的長度。
- `save_ms`：存錄音檔。`request_ms`：whisper.cpp 的 WAV 編碼、請求欄位、multipart 本體；`server_ms`：HTTP 往返（送出、server 推論、回覆）；`engine_ms`：引擎整體（API 只有這一項）。
- `opencc_ms`：OpenCC 步驟（含保留詞處理）；`opencc_convert_ms`：其中實際做轉換的時間（含保留詞的簡體形式）；`opencc_build_ms`：取得轉換器的時間（第一次建立時才會大）。`replacements_ms`、`exclamation_ms`、`collapse_ms`、`spacing_ms`：其他文字步驟；`postprocess_ms`：整段後處理。
- `transcribe_ms`：`transcribe()` 整體（工作執行緒）。`paste_ms`：打字／貼上（打字執行緒）；`chime_ms`：完成提示音的呼叫（GUI 執行緒）。
- `typing`：`real`，重播時是 `suppressed`。連續模式說完才貼（#75），每一段只是併入整段文字、沒有各自的打字／貼上，這一行在併入時就印出，`paste_ms` 與 `chime_ms` 是 `-`、`typing` 是 `held`（重播時仍是 `suppressed`）；最後那一次整段貼上沒有計時。
- 沒有執行的步驟是 `-`。

### 讀 `stall-traces.log`

- `GUI gap: start=… length_ms=…`：GUI 執行緒兩次心跳（約每 16 ms 一次）之間隔了超過 100 ms；`start` 是上一次心跳的時間。
- 停頓超過門檻（預設 200 ms）時，一條 Python 看門狗執行緒（`stall-watchdog`）會在**停頓還在進行時**寫下一段堆疊，**每次停頓只寫一次**：

  ```
  2026-12-07 21:52:01,310 GUI stall: start=2026-12-07 21:52:01,105 blocked_ms=205 watchdog_late_ms=3 threshold_ms=200 threads=7
  Thread 'MainThread' ident=0x1a2b (GUI thread) (most recent call last):
    File "...", line 123, in some_function
      the source line
  Thread 'busy-thread' ident=0x3c4d (most recent call last):
    ...
  2026-12-07 21:52:01,312 end of stall stacks
  ```

  - `start`：GUI 執行緒最後一次心跳的時間，也就是停頓開始的時間；`blocked_ms`：寫堆疊當下已經停了多久。
  - `watchdog_late_ms`：看門狗自己晚醒了多久。看門狗要拿到 GIL 才能執行，所以這個數字大，就表示當時有執行緒握著 GIL 不放（例如一段長時間不釋放 GIL 的 C 程式碼）；這時堆疊是 GIL 被放開之後才取的。
  - 每個執行緒一段，以名稱標示，GUI 執行緒排第一並標 `(GUI thread)`；堆疊是一般 Python traceback 的格式，最近的呼叫在最下面。
  - 同一次停頓的 `GUI gap:` 行在這段堆疊的**後面**（要等 GUI 恢復才寫得出來）。對照堆疊就能看出誰握著 GIL：GUI 執行緒停在哪個函式，其他執行緒（轉寫、OpenCC、存檔、錄音 callback）正在做什麼。
- 100–200 ms 的停頓只有 `GUI gap:` 行，沒有堆疊；要抓這一段就加 `--debug-stall-ms 100`。
- 0.2.1-rc.1 以前用的是 faulthandler 的 C 層看門狗（`Timeout (0:00:00.200000)!` 開頭的段落），它在不持有 GIL 的情況下讀取其他執行緒的 frame，門檻低、執行緒多時會讓程式崩潰（#54，Windows 上 `python312.dll` `0xc0000005`）。現在改由持有 GIL 的 Python 執行緒取樣，舊格式不會再出現。

## 在 Windows 上跑

先從系統匣選單「結束」離開正在跑的 WhisperNib（兩個執行個體會搶快捷鍵與本機 socket）。安裝版的執行檔是 `%LOCALAPPDATA%\Programs\WhisperNib\WhisperNib.exe`，它是視窗程式，從命令列啟動後不會等它結束。

### 只開追蹤（正常使用，找真正聽寫時的卡頓）

PowerShell：

```powershell
Start-Process "$env:LOCALAPPDATA\Programs\WhisperNib\WhisperNib.exe" -ArgumentList '--debug-trace'
```

照平常的方式用連續模式聽寫一陣子（要重現卡頓和 overflow，講幾段話、中間停頓），然後從系統匣「結束」，把上面三個檔案拿回來。想讓停頓更靈敏：`-ArgumentList '--debug-trace','--debug-stall-ms','100'`。

不想每次打旗標時，可以在這個使用者設定環境變數（只影響之後新開的程式，看完記得移除）：

```powershell
setx WHISPERWRITER_DEBUG_TRACE 1
# 看完後：
reg delete HKCU\Environment /v WHISPERWRITER_DEBUG_TRACE /f
```

### 用錄好的檔案重播（不需要麥克風與虛擬音效裝置）

準備一個含幾段語音、段與段之間有停頓的 WAV（16 kHz 單聲道最理想；其他取樣率與聲道會自動轉換，只取第一個聲道），例如 `C:\Temp\sample.wav`：

```powershell
Start-Process -Wait "$env:LOCALAPPDATA\Programs\WhisperNib\WhisperNib.exe" -ArgumentList '--replay','C:\Temp\sample.wav','--replay-exit'
```

- 程式啟動後約 1 秒開始錄音；錄音流程、語音偵測與分段就是設定裡 `recording_mode` 選的那一種（要重現連續模式的問題，先把錄音模式設成「連續」）。WAV 播完就結束錄音，等最後一段轉寫完後（加了 `--replay-exit`）程式自己離開；沒加 `--replay-exit` 則留在系統匣，自己結束。
- 音訊以真實時間、每 30 ms 一塊從獨立執行緒送進 callback，並模擬 PortAudio 的裝置緩衝區：callback 晚於 `--replay-ring-ms`（預設 100）就丟掉舊的區塊並在下一塊標 `input_overflow`，和 `tools/stall_probe.py` 是同一個模型。要看更敏感或更寬鬆的情況：`'--replay-ring-ms','50'`。
- **重播不會打字也不會貼上**：每個結果只記成 `replay: result N not typed (M characters)`，所以不會打進你正在用的視窗（連續模式說完才貼，整段只有一次貼上，記成一筆 `replay: result 1 not typed (M characters, the whole session)`，#75）；活化快捷鍵在重播期間關閉。
- 重播不會寫進你自己的錄音資料夾。重播產生的聲音和文字存到 `%APPDATA%\WhisperNib\replay-recordings\`，和 `recordings` 並列。Linux 是 `~/.config/WhisperNib/replay-recordings/`。
- 結束時印出一行 `replay: finished; …`：已送出的區塊數、被緩衝區丟掉的數量、送出的 overflow 旗標數與錄音程式實際數到的數量。

驗收方式：同時開兩個旗標，連續模式播一個錄好的檔案，`stall-traces.log` 的每一筆 GUI 停頓和 `audio-input.log` 的每一次 overflow 都能對到當時各執行緒在做什麼。

## 在 Linux／從原始碼跑

```sh
PYTHONPATH=src ~/venv/whisper-nib-314/bin/python -m whispernib --replay path/to/speech.wav --replay-exit
```

預設的記錄資料夾在 `~/.config/WhisperNib/logs`（`misc.log_dir` 可改）；開發環境沒有重新導向的 `whispernib.log`，`timing:` 與 `replay:` 行直接印在終端機上。沒有麥克風的情境下 `tools/stall_probe.py` 仍可用，它與 `--replay` 共用 `src/whispernib/replay_input.py` 的送音訊模型。

## 視窗停頓的記錄（一直開著）

不開 `--debug-trace` 時，程式也會記下視窗的停頓（#332）。
視窗停住超過 200 毫秒，`whispernib.log` 就多一行：

```
ui: the window stood still for at least 640 ms at 21:52:01 (page '模型', computing 610 ms)
```

- 只寫頁面、長度和時間，不寫文字。
- 長度是確定的部分，實際最多再多 100 毫秒。所以 200 到 300 毫秒的停頓可能漏掉。
- `computing` 是介面執行緒在那段時間用掉的處理器時間。接近停頓的長度：程式自己算太久。接近 0：在等檔案或鎖，或整台電腦都停住了。
- 後面可能多一段 `500 ms of it freeing memory`。這是 Python 清理記憶體的時間，已經算在 `computing` 裡。
  - 清理隨時可能發生，和正在看的頁面不一定有關。
  - 沒有這一段，表示那次停頓裡沒有清理。
- 一分鐘最多三行，其餘合成一行總和。這一行也寫最長的停頓，和它的 `computing`。
- 程式啟動和電腦休眠不算停頓。
- 視窗在系統匣、在別的程式後面，或兩秒沒有動靜時，計時器會停下來。這時不耗用處理器。

存下一筆修正時，寫檔或視窗超過 50 毫秒，也會多一行：

```
ui: a label took 132 ms to write, and held the window for 6 ms
```

- 第一個數字是背景寫檔的時間。大：硬碟慢，或防毒軟體在檢查。
- 第二個數字是視窗停住的時間。它應該一直很小。
- 要知道停頓的原因，請用 `--debug-trace`。

## 計算重繪次數

「診斷」頁可以算出每個元件重繪、排版、改變大小、套用樣式和移動幾次（#331）。
畫面卡的時候，用它找出是哪個元件一直在做事。

1. 用 `--dev` 啟動程式，或設定環境變數 `WHISPERNIB_DEV=1`。
2. 打開「診斷」頁，找到「計算重繪次數（開發用）」。
3. 按「開始」。
4. 做會卡的那個動作。
5. 回到「診斷」頁，按「停止」。
6. 按「複製」，把結果貼到回報裡。

- 次數最多的元件排在最上面。頁面只列前 20 個，複製的文字有全部。
- 關閉視窗也會停止計算，結果會留著。
- 只記元件的類別和程式內部的名稱。不記文字、視窗標題或路徑。
- 沒按「開始」時不做任何事。計算時程式最多約慢 10%。
- 沒有內部名稱的元件，會寫它在哪個元件裡，例如 `QWidget in ModelList#model_list`。寫法相同的加在一起算。

## 實作位置

- `src/whispernib/pause_watch.py`：一直開著的停頓記錄；測試在 `tests/test_pause_watch.py`。
- `src/whispernib/event_counter.py`：重繪計數；頁面上的部分在 `src/whispernib/ui/event_counter_block.py`，測試在 `tests/test_event_counter.py`。

- `src/whispernib/debug_trace.py`：旗標解析、時間戳、`timing:`、停頓偵測、重播控制。`main.py` 只呼叫 `install_log_stamps()` 與 `attach()` 兩個入口；沒有旗標時兩者都立即返回。
- `src/whispernib/replay_input.py`：`sounddevice.InputStream` 的替身（真實時間、30 ms 區塊、裝置緩衝區模型）與 WAV 讀取。
- 計時是在旗標開啟時才把應用程式自己的函式包起來量（`install_timing`），沒開旗標時執行的程式碼與以前完全相同。
- 測試：`tests/test_debug_trace.py`。
