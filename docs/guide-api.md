<!-- Copyright 2026 Iblis Lin <iblis@apache.org> -->
<!-- SPDX-License-Identifier: Apache-2.0 -->

# API 模式

API 模式用另一台電腦辨識，例如 OpenAI 或你自己的伺服器。
**錄音會送到那台伺服器**，不再只留在這台電腦。

![API 模式的設定](images/zh-TW-api.png)

圖中的網址是範例。

## 設定

1. 打開「設定 › 模型」。
2. 在「辨識方式」選「API」。
3. 填「API 網址」。用 OpenAI 就留空。
4. 選「模型」，或輸入伺服器要的名稱。
5. 輸入「API 金鑰」。伺服器不需要金鑰就留空。
6. 按「套用」。

本機模型的設定會保留，你可以隨時切回來。

有些伺服器也用「VAD 過濾」和「以前文作為上下文（同一段錄音內）」。
伺服器說它會用時，這兩項也會出現在 API 的設定裡。

## 登入

有些伺服器支援登入，不必自己輸入金鑰：

1. 在「帳號」底下按「登入」。
2. 在瀏覽器完成登入。

金鑰會直接存好，不經過剪貼簿。

## 金鑰放在哪裡

| 系統 | 位置 |
|---|---|
| Windows | Windows 認證管理員 |
| Linux | Secret Service（系統的金鑰圈） |
| 兩者都沒有 | 一個只有你的帳號能讀的檔案 |

- 金鑰不會寫進設定檔，儲存後也不會再顯示。
- 每台伺服器各存一把金鑰。

環境變數 `OPENAI_API_KEY` 只用於 OpenAI，而且優先於存好的金鑰。其他伺服器不會收到它。

## 詞庫的詞會不會送出

「提示模型」的詞會送給你自己的伺服器。
OpenAI 的 API 沒有這個欄位，所以 `api.openai.com` 不會收到。

「初始提示詞」也會送出，OpenAI 也會收到。
用「連續」模式時，前面幾段的文字也可能一起送出。
伺服器說它用不到這些文字時，就不送。

## 架設自己的伺服器

程式附有一份「伺服器架設 skill」。skill 是給 coding agent 的說明書，它會照著架好伺服器。

先找到下面說的按鈕：

1. 打開「設定 › 模型」。
2. 在「辨識方式」選「API」。
3. 按鈕在「API 網址」那裡。

「修正」頁也有「安裝到 Claude Code」。那個按鈕是訓練模型用的。

用 Claude Code 的人：

1. 按「安裝到 Claude Code」。
2. 開一個新的 Claude Code 工作階段。
3. 請它架設 WhisperNib 伺服器。

用其他 coding agent 的人：

1. 按「下載伺服器架設 skill」，存成 zip。不需要網路。
2. 解壓縮，把 `whisper-server-setup` 資料夾放進 agent 的 skills 資料夾。
3. 請它架設 WhisperNib 伺服器。

架好之後，skill 會寫出 `whispernib-connection.json`。在程式裡按「匯入連線設定」，選這個檔案，「API 網址」就會填好。
檔案裡沒有金鑰，格式見[連線檔的說明](server-connection-file.md)（英文）。

想自己動手架設，見 [Compose 的安裝說明](../deploy/compose/README.md)（英文）。

## 用容器裡的 whisper-server

你可能已經有一個放在容器裡的 `whisper-server`（whisper.cpp 的伺服器）。
本機模型只用 WhisperNib 自己啟動的 `whisper-server`。
容器裡的要走 API 模式：

1. 自己啟動容器。`whisper-server` 要加上下面的參數。
2. 打開「設定 › 模型」。
3. 在「辨識方式」選「API」。
4. 在「API 網址」填 `http://127.0.0.1:8080/v1`。
5. 在「模型」輸入 `whisper-1`。
6. 按「套用」。

```bash
docker run -d -p 127.0.0.1:8080:8080 <你的 image 和 volume> \
    whisper-server -m <模型檔> --host 0.0.0.0 --port 8080 \
    --inference-path /v1/audio/transcriptions
```

- `-p 127.0.0.1:8080:8080` 只讓這台電腦連得到它。`whisper-server` 沒有金鑰。
- 換了 port，網址也要跟著改。
- API 模式沒有[即時預覽](guide-recording.md)。

## 更新與移除 skill

安裝後，同一個按鈕顯示已安裝的版本。

- 有新版時，按鈕變成「更新 skill」。
- 要移除，按旁邊的紅色垃圾桶。執行中的伺服器、它的設定與金鑰不受影響。
- 你改過 skill 的檔案時，程式會先列出它們。舊的資料夾會留在 `~/.claude/whispernib-skill-backups/`。
