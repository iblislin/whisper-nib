<!-- Copyright 2026 Iblis Lin <iblis@apache.org> -->
<!-- SPDX-License-Identifier: Apache-2.0 -->

# 下載頁的其他檔案

[下載頁](https://github.com/iblislin/whisper-nib/releases/latest)最上面的表格，列出一般使用者要的檔案。
這一頁說明其他檔案，以及免安裝版的用法。

## 每個檔案是什麼

| 檔案 | 用途 |
|---|---|
| `SHA256SUMS.txt` | Windows 檔案和原始碼的檢查碼 |
| `SHA256SUMS-linux.txt` | AppImage 的檢查碼 |
| `SHA256SUMS-server.txt` | 伺服器檔案的檢查碼 |
| `whisper-nib-<版本>-src.zip` | 這個版本的完整原始碼，授權是 Apache-2.0 |
| `whisper-server-compose-<版本>.tar.gz` | 自己架設轉寫伺服器用的 Compose 檔 |
| `*.spdx.json` | 每個伺服器映像的軟體清單（SBOM） |

- 核對檢查碼：在 PowerShell 用 `Get-FileHash .\檔名.msi`，在 Linux 用 `sha256sum -c SHA256SUMS-linux.txt`。
- 只用桌面程式的人，不需要伺服器的檔案。
- 要架設伺服器，見 [`server-release.md`](server-release.md)（英文）和 [Compose 的說明](../deploy/compose/README.md)。
- AppImage 和伺服器的檔案由另外的流程建置。它們可能比 Windows 的檔案晚一點出現。

## 免安裝版

免安裝版是 zip 檔，給不能或不想安裝程式的電腦。程式和安裝檔裡的相同。

1. 在下載的 zip 上按右鍵，選「內容」。
2. 勾選下方的「解除封鎖」，按「確定」。
3. 把 zip 解壓縮到任何資料夾。路徑可以有中文或空白。
4. 按兩下 `WhisperNib` 資料夾裡的 `WhisperNib.exe`。

**請先解除封鎖，再解壓縮。** 不然 Windows 會擋下解壓縮出來的程式，因為它們沒有數位簽章。

解除封鎖之後還是打不開，可能的原因有兩個：

- 組織的群組原則不允許。請找管理電腦的人。
- Windows 11 的「智慧型應用程式控制」擋下它。只有數位簽章能解決，目前沒有。

### 模型

- 附模型的 zip 可以直接使用。
- 只有程式的 zip，要到「設定 › 模型」下載模型。
- 也可以自己把模型檔放進 `%LOCALAPPDATA%\WhisperNib\models`。這裡的模型比 zip 附的優先。

### 設定放在哪裡

設定、錄音和記錄都在 `%APPDATA%\WhisperNib`，不在程式的資料夾裡。
搬動或刪除程式的資料夾，不會影響它們。

同一台電腦有安裝版時，兩者共用這些檔案，而且只能打開其中一個。
用過舊名 WhisperWriter 的電腦，沿用原本的資料夾 `%APPDATA%\WhisperWriter`。

### 更新

免安裝版不會自動更新。

1. 從下載頁下載新的 zip。
2. 解除封鎖，再解壓縮到新的資料夾。
3. 開過系統管理員的兩個開關的話，先[關掉它們](guide-administrator.md#免安裝版)。
4. 在系統匣的圖示上按右鍵，選「結束」。
5. 刪除舊的資料夾。
6. 在新版裡打開要用的開關。

### 移除

1. 開過系統管理員的兩個開關的話，先[關掉它們](guide-administrator.md#免安裝版)。
2. 在系統匣的圖示上按右鍵，選「結束」。
3. 刪除解壓縮出來的資料夾。

開始功能表和「已安裝的應用程式」裡沒有免安裝版。
