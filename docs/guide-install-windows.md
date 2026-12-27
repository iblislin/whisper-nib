<!-- Copyright 2026 Iblis Lin <iblis@apache.org> -->
<!-- SPDX-License-Identifier: Apache-2.0 -->

# Windows：安裝與移除

安裝步驟在 [README](../README.md#windows)。這一頁是細節。

## 需要什麼

- Windows 10 或 11，64 位元。
- 麥克風。
- 建議：支援 Vulkan 的顯示卡。Vulkan 是程式使用顯示卡的一種介面。

AMD、NVIDIA、Intel 的顯示卡都可以。請用廠商最新版的驅動程式。

沒有可用的顯示卡時，程式自動改用處理器。這時一句話可能要數秒到數十秒。

## 選哪一個檔案

[README](../README.md#windows) 的連結下載第一個檔案。其他檔案都在[最新版本的下載頁](https://github.com/iblislin/whisper-nib/releases/latest)。

| 檔案 | 內容 | 適合誰 |
|---|---|---|
| `WhisperNib-<版本>-q8_0.msi` | 程式加上辨識模型（模型約 874 MB） | 第一次安裝的人。裝好就能用 |
| `WhisperNib-<版本>-app.msi` | 只有程式 | 想自己選模型，或只用 API 模式的人 |
| `WhisperNib-<版本>-q8_0-portable.zip` | 免安裝版，附模型 | 不想安裝的人 |
| `WhisperNib-<版本>-portable.zip` | 免安裝版，不附模型 | 不想安裝，而且想自己選模型的人 |

- 兩種 MSI 裝一種就好。裝另一種會取代它，設定會保留。
- 只有程式的版本，要到「設定 › 模型」下載模型。只用 API 模式就不需要模型。
- 免安裝版要先解除封鎖，再解壓縮，見[步驟](release-files.md#免安裝版)。它沒有程式內更新。
- 舊版的下載頁還有 `WhisperWriter-zhTW-<版本>-f16.msi`。現在請在程式裡下載 [f16 模型](guide-models.md)。

版本號有 `-rc.N` 的是測試版，下載頁標示為 Pre-release。沒有 `-rc` 的是正式版。

## 從很舊的版本更新

0.3.0-rc.2 和更舊的版本，要分兩步更新：

1. 開啟 [0.4.3 的下載頁](https://github.com/iblislin/whisper-nib/releases/tag/v0.4.3)。
2. 下載 `WhisperNib-0.4.3-q8_0.msi` 或 `WhisperNib-0.4.3-app.msi`。
3. 按兩下安裝檔，完成安裝。
4. 打開「設定 › 更新」，按「檢查更新」。

## 核對下載的檔案

這一步可以略過。

1. 從[最新版本的下載頁](https://github.com/iblislin/whisper-nib/releases/latest)取得 `SHA256SUMS.txt`。
2. 打開 PowerShell，切換到下載的資料夾。
3. 執行 `Get-FileHash .\檔名.msi`。
4. 比對畫面上的值和 `SHA256SUMS.txt` 裡的值。

## 安裝時會看到什麼

- **「Windows 已保護您的電腦」**：按「其他資訊」，再按「仍要執行」。安裝檔沒有數位簽章，所以 Windows 會問。
- **第一次安裝**：第一頁寫著版本和位置。不想要桌面捷徑，就取消勾選「在桌面建立捷徑」。
- **安裝新版**：不會再問，也不會新增或移除桌面捷徑。
- **WhisperNib 正在執行**：安裝程式會先請你確認關閉它。

程式裝在 `%LOCALAPPDATA%\Programs\WhisperNib`。只有你的帳號能用，不需要系統管理員權限。
安裝程式不會修改其他程式的設定。

## 移除

1. 打開 Windows 的「設定」。
2. 選「應用程式」，再選「已安裝的應用程式」。
3. 找到「WhisperNib」，選「解除安裝」。

安裝程式建立的桌面捷徑會一起移除。下面的檔案會留下，不要的話請自己刪除：

| 留下的檔案 | 位置 |
|---|---|
| 設定、錄音、記錄檔 | `%APPDATA%\WhisperNib` |
| 模型（0.7 到 1.6 GB） | `%LOCALAPPDATA%\WhisperNib\models` |
| 逐字稿 | `%LOCALAPPDATA%\WhisperNib\transcripts` |

用過舊名 WhisperWriter zh-TW 的電腦，資料夾的名稱不同，見[檔案的位置](guide-files.md#資料夾的名稱)。
