<!-- Copyright 2026 Iblis Lin <iblis@apache.org> -->
<!-- SPDX-License-Identifier: Apache-2.0 -->

# 改名說明

WhisperNib 原名 WhisperWriter zh-TW。從 0.2.2 起用現在的名稱。

**升級不需要做任何事。**

- 設定、錄音、記錄檔和模型都留在[原本的資料夾](guide-files.md#資料夾的名稱)。
- 舊的捷徑照常能開。
- 程式內更新照常運作。
- 新版會取代舊版，不會裝成兩份。

## 可能要補做的小事

- **防毒軟體或防火牆的例外**：請把新的路徑 `%LOCALAPPDATA%\Programs\WhisperNib` 加進去。
- **釘選在工作列的舊捷徑**：它能用，但工作列會多一個按鈕。從開始功能表重新釘選「WhisperNib」就好。
- **從原始碼執行，而且用舊指令**：0.6.0 移除了舊名稱的兩個指令。
  請改用 `python -m whispernib` 或 `bin/whispernib`。

舊的安裝資料夾 `Programs\WhisperWriter-zhTW` 裡會留下一個小程式 `WhisperWriter.exe`。
它只負責打開 WhisperNib，讓你自己建的舊捷徑能用。

## 沒有改的名稱

設定檔和腳本不受影響，因為這些名稱沒有改：

- 設定檔的鍵。
- 環境變數 `WHISPERWRITER_*`。

記錄檔 `whisperwriter.log` 改叫 `whispernib.log`，放在 `logs` 資料夾。以前的內容還在，見[記錄檔](guide-files.md#記錄檔)。

改名的那一版還有什麼變化，見[更新記錄](../CHANGELOG.md#022)。
