<!-- Copyright 2026 Iblis Lin <iblis@apache.org> -->
<!-- SPDX-License-Identifier: Apache-2.0 -->

# 檔案的位置

設定、錄音、逐字稿和記錄都存在你的電腦。

- 用本機模型時，程式不會上傳它們。
- **用 [API 模式](guide-api.md)時，口述的錄音會送到你填的伺服器。** 有些文字會一起送出。

| 系統 | 設定、錄音、記錄 | 模型 | 逐字稿 |
|---|---|---|---|
| Windows | `%APPDATA%\WhisperNib` | `%LOCALAPPDATA%\WhisperNib\models` | `%LOCALAPPDATA%\WhisperNib\transcripts` |
| Linux 的 AppImage | `~/.config/WhisperNib-AppImage` | 同一個資料夾的 `models` | 同一個資料夾的 `transcripts` |

自己放進 `models` 的模型不會自動使用。請[選它](guide-models.md#用自己的模型)。

「診斷」頁列出實際使用的路徑。
在系統匣選「開啟記錄資料夾」，可以打開 `logs`。

## 資料夾的名稱

WhisperNib 以前叫 WhisperWriter zh-TW。用過舊版的 Windows 電腦，繼續使用原本的資料夾：

- 設定、錄音、記錄的舊資料夾：`%APPDATA%\WhisperWriter`
- 模型的舊資料夾：`%LOCALAPPDATA%\WhisperWriter\models`
- 逐字稿的舊資料夾：`%LOCALAPPDATA%\WhisperWriter\transcripts`

程式不會搬移或複製它們。在這種電腦上，請把說明裡的 `WhisperNib` 資料夾讀成舊名 `WhisperWriter`。

## 資料夾裡有什麼

| 名稱 | 內容 |
|---|---|
| `config.yaml` | 你的設定。裡面有詞庫的提示詞和固定替換 |
| `recordings` | 最近的錄音、你說的話的文字和標註 |
| `transcripts` | 你的[逐字稿](guide-transcripts.md)。裡面有錄影和錄音裡說的話 |
| `personal-dictionary.json` | 你在「詞庫」頁手動加入或不收錄的詞。和 `config.yaml` 一樣是私人資料 |
| `whispernib.log` | 程式的記錄，見下面 |
| `logs` | 辨識引擎和更新的記錄 |

設定檔可以用記事本修改。請存成 UTF-8，再重新啟動程式。

## 錄音

「設定 › 修正」可以改這些設定：

| 設定 | 作用 |
|---|---|
| 保留錄音數 | 留下最近幾段，安裝版預設 500。設成 0 就不留，修正頁會是空的 |
| 保留全部 | 不刪除任何錄音 |
| 錄音的音質 | 「原始音質」（預設）每小時約 145 到 190 MB。「小檔案」每小時約 115 MB |
| 錄音資料夾 | 錄音存在哪裡 |

- 兩種音質的辨識準確度一樣。「原始音質」重聽時細節比較多。
- 改了音質，以前的錄音不會轉換。
- 超過保留錄音數時，舊錄音只刪除聲音。文字會留在清單裡。
- 標註過的錄音另外放在 `recordings\labeled`，不會被數量上限刪除。
- `sessions.tsv` 記錄「連續」模式的哪幾段屬於同一次錄音，以及送給模型的前文。

## 記錄檔

| 檔案 | 內容 | 有沒有你說的話 |
|---|---|---|
| `whispernib.log` | 程式做了什麼，也有更新的步驟 | **可能有**，見下面 |
| `logs\whisper-server.log` | 辨識引擎：顯示卡、設定、字數與時間 | 沒有 |
| `logs\msiexec-update.log` | Windows 安裝程式的細節 | 沒有 |
| `logs\msiexec-update-2.log` | 同上，前一個被其他程式開著時 | 沒有 |

打開「設定 › 其他」的「輸出到終端機」時，`whispernib.log` 會寫入你口述的文字。
新安裝的版本預設關閉它。以前安裝的可能還開著，舊的文字也會留在檔案裡。

Linux 的 AppImage 沒有 `whispernib.log`。這些內容寫到終端機，或桌面的工作階段記錄（`journalctl --user`）。

`whispernib.log` 和它的舊檔在 `config.yaml` 旁邊，不在 `logs` 裡。它們可能有你口述的文字。

**把記錄交給別人之前，請先打開檔案看一看。**

記錄檔約 2 MB 換一個檔。`whispernib.log` 最多保留三個，`whisper-server.log` 最多保留六個。

`whispernib.log` 以前叫 `whisperwriter.log`。更新後第一次啟動，程式會把舊檔案改名：

- 以前的內容在 `whispernib.log.1`、`.2` 等檔案。數字越大，內容越舊。
- 剛更新時，檔案可能多於三個。下次換檔時，程式會刪掉多的。
- 舊檔案被其他程式打開時，不能改名。程式會先繼續寫 `whisperwriter.log`，下次啟動再試。

## 換資料夾

- 錄音：「設定 › 修正」的「錄音資料夾」。
- 記錄：「設定 › 其他」的「記錄資料夾」。

改了之後要重新啟動。以前的錄音不會自動搬過去，請自己搬。
