<!-- Copyright 2026 Iblis Lin <iblis@apache.org> -->
<!-- SPDX-License-Identifier: Apache-2.0 -->

# 疑難排解

## 安裝與啟動

### Windows 說「已保護您的電腦」

按「其他資訊」，再按「仍要執行」。安裝檔沒有數位簽章，所以 Windows 會問。

### 關掉視窗後，程式不見了

程式還在系統匣。看不到圖示時，先按工作列右下角的 ^ 箭頭。

按一下圖示，打開主視窗。真的要結束，在圖示上按右鍵，選「結束」。

### 「Failed to start embedded python interpreter」

Windows 重新開機後，程式打不開並顯示這句話。這是以前的更新留下了舊檔案。

1. 重新安裝目前的版本。設定會保留。

還沒重新開機，就看到「下次重新開機後，WhisperNib 會打不開」？

- 有「立即修復」按鈕時，按它。
- 沒有這個按鈕時，先重新開機，再安裝一次。

原因見 [`windows-msi.md`](windows-msi.md#重新開機後打不開排隊等重新開機的舊檔案130)。

### 載入模型時就失敗

顯示卡在載入模型時出錯，程式不會自動改用處理器。請自己改：

1. 打開「設定 › 模型」。
2. 把「運算裝置」改成「CPU」。
3. 按「套用」。程式會重新載入模型。

程式打不開時，改設定檔：

1. 結束 WhisperNib。
2. 用記事本打開 `config.yaml`，見[檔案的位置](guide-files.md)。
3. 找到 `model_options` 底下的 `whispercpp:`。
4. 把那裡的 `device` 改成 `cpu`，存檔。
5. 打開 WhisperNib。

請[回報這個問題](#回報問題)。

## 快捷鍵

### 按了快捷鍵沒有反應

依序檢查：

1. 看「狀態」頁的「正在監聽」，是不是你按的那個鍵。
2. 頁面寫著「正在載入模型…」或「正在重新載入引擎…」時，等它完成。
3. 說久一點。太短的錄音會丟掉，見[最短錄音長度](guide-recording.md#錄音模式)。
4. 看[錄音裝置](guide-recording.md#錄音裝置)是不是你的麥克風。

- 只在某個程式裡沒有反應：見[快捷鍵在某個程式裡沒有作用](guide-administrator.md)。
- Linux 的 Wayland 桌面：見 [Linux 說明](guide-linux.md#x11-和-wayland)。

錄音和修正視窗不能用同一組快捷鍵。重複時，設定會標成紅色。

### 按 Win+Q 打開了 Windows 搜尋

請按 Ctrl+Alt+Q。想用 Win+Q，見[修正](guide-correction.md#winq-與-windows-搜尋)。

## 文字

### 文字貼不進遊戲或某個程式

有些程式會漏掉太短的按鍵。

1. 打開「設定 › 其他」的「相容性」。
2. 把「貼上按鍵的按住時間」調高。預設是 50 毫秒，可以試 80 或 100。
3. 還是不行，到「設定 › 後處理」把「輸入方式」改成 `pynput`。
4. 按「套用並重新啟動」。沒有這個按鈕時，按「套用」。

有些遊戲不接受程式送出的按鍵。這時請自己按 Ctrl+V 貼上。

### 輸出有簡體字

1. 在「設定 › 模型」把「語言」選成「中文（zh）」。
2. 在「設定 › 後處理」把「OpenCC 轉換」選成 `s2tw`。

也想換成台灣用語，選 `s2twp`。

### 同一個詞一直聽錯

把它加進[詞庫](guide-dictionary.md)。

## 顯示卡

### 「GPU 發生錯誤，已改用 CPU（較慢）」

程式用處理器重做了剛才那一段。重新打開程式之前，都會用處理器。
常常發生時，在「設定 › 模型」把「運算裝置」選成 CPU。

處理器也失敗時，會顯示「轉寫失敗」。請[回報問題](#回報問題)。

### 轉寫出亂碼

1. 記下你用的模型檔案是 q8_0、q6_k 還是 f16。
2. 設定環境變數 `GGML_VK_DISABLE_INTEGER_DOT_PRODUCT=1`，再重新打開程式。
3. [回報問題](#回報問題)。

Intel 顯示晶片不必手動關閉 Flash attention，程式預設就關閉它。

## 更新

### 更新失敗

程式會繼續使用目前的版本。原因寫在「更新」頁。

詳細的步驟在這兩個檔案：

- 程式的步驟：[`whispernib.log`](guide-files.md#記錄檔)，請找有 `updater:` 的行。
- Windows 安裝程式的步驟：`logs\msiexec-update.log`。

### 「檢查更新」是灰色的

你用的是免安裝版，或從原始碼執行。這兩種不能自己更新，請[下載新版](https://github.com/iblislin/whisper-nib/releases/latest)。

## 回報問題

到 [GitHub Issues](https://github.com/iblislin/whisper-nib/issues) 開一個新的 issue。請寫：

- 什麼時候發生。
- 你做了什麼。
- 你看到什麼，例如通知的文字。

請附上：

1. 「診斷」頁的「複製診斷資訊」。
2. `logs` 資料夾裡的檔案。在系統匣選「開啟記錄資料夾」就會打開它。

**附上任何檔案之前，先打開看一看。** issue 是公開的，誰都看得到。
`whispernib.log` 可能有你口述的文字，平常不用附上，見[記錄檔](guide-files.md#記錄檔)。
