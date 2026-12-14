<!-- Copyright 2026 Iblis Lin <iblis@apache.org> -->
<!-- SPDX-License-Identifier: Apache-2.0 -->

# 記錄滑鼠游標（#120：視窗裡的縮放游標卡住）

這份說明給遇到 [#120](https://github.com/iblislin/whisper-nib/issues/120) 的人：在 Windows 11 上，第一份逐字稿完成之後，滑鼠從視窗的左邊、右邊或下邊進來，游標會一直維持成縮放用的 ↔ 或 ↕，直到移到有自己游標的元件（例如按鈕）上才變回來；從標題列進來就正常。

程式內建了一個「滑鼠游標記錄」：把「程式以為游標在哪個元件上、是什麼形狀」和「Windows 實際顯示的游標、游標下的視窗」並排寫進一個小檔案。把這個檔案傳給維護者，就能看出兩邊在哪一刻不一致。不需要裝任何東西，也不需要除錯器。

## 它記錄什麼、不記錄什麼

- **只有**：滑鼠位置（四捨五入到 4 個像素）、游標下元件的類別名稱與程式內部的識別名稱（例如 `QPushButton#add`）、游標形狀、視窗的旗標與大小，以及 Windows 回報的游標名稱與視窗類別。
- **沒有**：任何文字。不記錄你輸入、口述或轉寫的內容，不記錄逐字稿、檔名或路徑、工具提示。其他程式的視窗一律只寫成 `other-process`，連標題與類別都不寫；只有 WhisperNib 自己的視窗標題會出現。
- 預設是關的；開啟後 **10 分鐘會自動關閉**；檔案最多約 2 MB（超過時舊的一半換成 `cursor-trace.log.1`）。關著的時候程式不做任何額外的事。

## 一、怎麼開啟

**方法 A：用介面（建議）**

1. 開啟 WhisperNib 的主視窗，點左邊的「診斷」。
2. 往下捲到「記錄滑鼠游標（除錯用）」（在「最近的錯誤」下面），把開關打開。
3. 要停止時把開關關掉；不管有沒有關，10 分鐘後都會自己關。

**方法 B：從捷徑啟動時就開啟**

適合想從第一個動作就記錄的情況。

1. 先把 WhisperNib 完全結束（右下角系統匣的圖示 → 結束）。
2. 在桌面或開始功能表的 WhisperNib 捷徑上按右鍵 →「內容」，在「目標」欄位的最後面加一個空白和 `--trace-cursor`，例如：

   `"C:\Users\<你的帳號>\AppData\Local\Programs\WhisperNib\WhisperNib.exe" --trace-cursor`

   （引號和前面的路徑照捷徑原本的內容，只在最後加上 `--trace-cursor`；從舊版升級上來的捷徑指向 `WhisperWriter.exe`，同樣照加，參數會被轉交。）
3. 用這個捷徑啟動。到「診斷」頁可以看到開關已經是打開的；10 分鐘後同樣會自動關閉。測完再把「目標」欄位改回原樣。

要記錄超過 10 分鐘就再打開一次，記錄會接在同一個檔案後面。

## 二、怎麼重現：從全新的逐字稿資料夾開始

這個問題只在「第一份逐字稿完成之後」出現，所以每次重現前，都要讓程式回到「還沒有任何逐字稿」的狀態。

**逐字稿存在哪裡。** 逐字稿放在 `models`（模型）資料夾旁邊的 `transcripts` 資料夾，沒有設定項可以改位置：

- 新安裝的電腦：`%LOCALAPPDATA%\WhisperNib\transcripts`
- 以前裝過舊版 WhisperWriter 的電腦：`%LOCALAPPDATA%\WhisperWriter\transcripts`（資料夾沿用舊名；看你的 `models` 資料夾在哪一個底下就是哪一個）

在檔案總管的網址列貼上 `%LOCALAPPDATA%` 再按 Enter 就能打開。

**步驟：**

1. 結束 WhisperNib（系統匣圖示 → 結束）。
2. 把 `transcripts` 資料夾**改名**成 `transcripts-備份`（不要刪除）。程式下次需要時會自己重新建立一個空的。
3. 啟動 WhisperNib，並用上面的方法 A 或 B 開啟記錄。
4. 做下一節的「滑鼠動作」（第一輪，**還沒有**轉寫過任何東西）。
5. 到「逐字稿」頁，加入一個短的音檔或影片（5 到 10 秒就夠），等它完成（狀態顯示完成）。
6. 再做一次同樣的「滑鼠動作」（第二輪）。
7. （可選）把剛完成的那份逐字稿刪除，再做一次（第三輪）。回報裡寫過「刪掉就不會發生」，第三輪可以確認這點。
8. 關掉記錄的開關，把檔案傳出去（第四節）。
9. 還原：結束 WhisperNib，把新產生的 `transcripts` 改名成 `transcripts-測試`，再把 `transcripts-備份` 改回 `transcripts`。

## 三、滑鼠動作（每一輪都一樣）

讓視窗不要最大化，四周留一些桌面，這樣才有地方從外面移進來。每個動作都要**從視窗外面慢慢移進來**（大約一秒鐘跨過邊緣），進來之後在視窗裡的空白處停 2 秒，看游標是不是還是 ↔ 或 ↕。每個動作之間也停 2 秒，記錄裡才會分成不同的段落。

依序做：

1. 從視窗**左邊**移進來，停 2 秒。
2. 移出去，再從視窗**下邊**移進來，停 2 秒。
3. 移出去，再從視窗**右邊**移進來，停 2 秒。
4. 移出去，再從**標題列**（最上面）移進來，停 2 秒。
5. 在視窗裡把游標移到一個按鈕上（會變成小手），再移回空白處，停 2 秒。

建議用紙或手機記下每個動作的時間和你看到的游標（例如「14:02:10 左邊，卡成 ↔」），維護者可以對照記錄檔裡的時間。第一輪（逐字稿完成前）和第二輪（完成後）都要做：兩輪的差別正是要找的線索。

## 四、檔案在哪裡、怎麼傳

最簡單的方式：在「診斷」頁按「記錄滑鼠游標」下面的「打開記錄檔所在資料夾」，會直接打開存放記錄的資料夾，裡面的 `cursor-trace.log` 就是要傳的檔案。

它平常在 `%APPDATA%\WhisperNib\logs\cursor-trace.log`（舊版 WhisperWriter 升級上來的電腦是 `%APPDATA%\WhisperWriter\logs\`；如果在「設定 › 其他」改過記錄資料夾，就在那個資料夾）。如果資料夾裡還有 `cursor-trace.log.1`，也一起傳。

回報時請一併寫上：Windows 版本（Win+R 輸入 `winver`）、顯示縮放比例（設定 › 系統 › 螢幕）、有幾個螢幕、用滑鼠還是觸控板，以及你在每一輪看到的現象。

---

## 給維護者：怎麼看這個檔案

每一行開頭是時間（時:分:秒.毫秒），第二欄是種類：

- `S`：完整狀態，只在「位置以外的任何東西改變」時才寫。欄位：`pos`（位置）、`under`（游標下的元件，由內到外的上層鏈）、`cur`（這個元件的 `cursor().shape()` 與 `WA_SetCursor` 是否設過）、`override`（`QApplication.overrideCursor()`）、`win`（游標下的頂層視窗：類別、旗標、是否可見）、`tops`（目前所有可見的頂層視窗，含大小與旗標）、`native`（只有 Windows 有）。
- `P`：只有位置動了（四捨五入後）。
- `E`：一個 Qt 事件（`Enter`、`Leave`、`CursorChange`、`HoverEnter`）和收到它的物件。
- `#`：開始時的環境資訊（作業系統、PySide6 版本、各螢幕的縮放比例）與結束的原因（`switched off`、`auto-off`、`exit`）。

`native=` 欄位依序是 `cursor`（`GetCursorInfo` 的游標，與 `LoadCursorW` 的標準游標比對成 `ARROW`、`SIZEWE`、`SIZENS`、`SIZENWSE`、`SIZENESW`、`SIZEALL`、`HAND`、`IBEAM`、`WAIT` 等，比不到的寫成 `other(0x…)`）、`under`（`WindowFromPoint` 的 HWND：是不是本程式的、類別、標題）、`capture`（`GetCapture()`）、`children`（主視窗底下所有子 HWND 的數量與各類別的個數）。

要找的是：游標卡成 `SIZEWE` / `SIZENS` 的那幾行裡，

1. `cur=` 是否仍是 `ArrowCursor`（程式以為是箭頭、Windows 卻顯示縮放：兩邊不一致）；
2. `under=(hwnd … ours cls=…)` 的 HWND 是不是多出一個原本沒有的子視窗；第一輪與第二輪的 `children=` 個數有沒有差；
3. `tops=` 在第一份逐字稿完成後有沒有多出一個可見的頂層視窗（大小很小或位置在視窗邊緣的特別可疑）；
4. `override=` 與 `capture=` 有沒有不是 `-` / `none`。

指令列旗標是 `--trace-cursor`；實作在 `src/whisperwriter/cursor_trace.py`，開關在 `src/whisperwriter/ui/cursor_trace_block.py`，測試在 `tests/test_cursor_trace.py`。
