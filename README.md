<!-- Copyright 2026 Iblis Lin <iblis@apache.org> -->
<!-- SPDX-License-Identifier: Apache-2.0 -->

<p align="center"><img src="assets/logo/whispernib-logo-large.png" alt="WhisperNib 圖示" width="160" height="160"></p>

# WhisperNib

**繁體中文** | [English](README.en.md)

[![正式版](https://img.shields.io/github/v/release/iblislin/whisper-nib?filter=v*&label=stable&color=blue)](https://github.com/iblislin/whisper-nib/releases/latest)
[![測試版](https://img.shields.io/github/v/release/iblislin/whisper-nib?filter=v*&include_prereleases&label=beta&color=orange)](https://github.com/iblislin/whisper-nib/releases)
[![License](https://img.shields.io/github/license/iblislin/whisper-nib)](LICENSE)
[![HF: ggml](https://img.shields.io/badge/%F0%9F%A4%97%20HF-whisper--turbo--zhtw--ggml-yellow)](https://huggingface.co/iblislin/whisper-turbo-zhtw-ggml)

WhisperNib 是**繁體中文（台灣）的語音輸入工具**。
按一下快捷鍵，對著麥克風說話。文字會貼進你正在使用的視窗。

<p align="center"><picture><source media="(prefers-reduced-motion: reduce)" srcset="docs/images/zh-TW-preview-still.webp"><img src="docs/images/zh-TW-preview-demo.webp" alt="即時預覽的動畫：說話時，標籤下方出現灰色的字，接著變成黑色，最後整句話出現在下面的視窗裡" width="800"></picture></p>

<p align="center"><sub>2 倍速播放</sub></p>

有獨立顯示卡時，說話時就看得到字。灰色的字還可能改變。說完後，程式會把整段話再辨識一次。

在 Linux 要先到「設定 › 錄音」按「下載預覽檔」。

- 支援 Windows 與 Linux。
- 一句話裡可以中英夾雜。
- 直接寫出繁體字，[幾乎沒有簡體](docs/models/whisper-turbo-zhtw-r7.1.md#直接輸出繁體中文)。
- 數字會寫成阿拉伯數字，例如「版本三點二」寫成 3.2。
- 聽錯的字可以[修正](docs/guide-correction.md)。改好的文字會貼回原本的視窗。
- 修正時按兩下錯字，就能從清單[挑同音的字](docs/guide-correction.md#從清單挑字)。
- 你教過[微軟注音](docs/guide-dictionary.md#用你教過微軟注音的詞)或[新酷音](docs/guide-dictionary.md#用你教過新酷音的詞)的詞，也能放進這個清單。先在「詞庫」頁打開開關。這些詞不會送出去。
  - 微軟注音只在 Windows 版。可以直接讀取，或用匯出的檔案。
  - 華碩智慧輸入法也只在 Windows 版，要先匯出一次檔案。
- 辨識在你的電腦上執行。有了模型，就不需要網路。錄音不會離開這台電腦。
- 也可以改用網路上的[轉寫 API](docs/guide-api.md)。這時錄音會送到那台伺服器。

## 它長什麼樣子

<p align="center"><img src="docs/images/main-window.zh-TW.png" alt="WhisperNib 主視窗的「狀態」頁" width="560"></p>

錄音時，螢幕上方會出現「狀態視窗」。這是一個小標籤，告訴你現在正在錄音，還是正在轉寫。

<p align="center"><img src="docs/images/zh-TW-round-label.png" alt="圓形的狀態視窗：錄音中、轉寫中、完成" width="480"></p>

圖中是「圓環頻譜」樣式，預設是「長條」。樣式和位置都可以在[「錄音」頁](docs/guide-recording.md#狀態視窗)更換。

## 安裝

### Windows

你需要 Windows 10 或 11（64 位元）和麥克風。
建議有獨立顯示卡。沒有也能用，但一句話可能要等數秒到數十秒。

1. 下載 [WhisperNib 的 Windows 安裝檔](https://github.com/iblislin/whisper-nib/releases/download/v0.5.0/WhisperNib-0.5.0-q8_0.msi)。它附有辨識模型，也就是把聲音變成文字的檔案。
2. 按兩下這個檔案。
3. 看到「Windows 已保護您的電腦」時，按「其他資訊」，再按「仍要執行」。安裝檔沒有數位簽章，所以 Windows 會問。
4. 按「安裝」。不需要系統管理員權限。
5. 從開始功能表打開「WhisperNib」。

其他檔案都在[最新版本的下載頁](https://github.com/iblislin/whisper-nib/releases/latest)。怎麼選、怎麼核對與移除，見 [Windows 安裝說明](docs/guide-install-windows.md)。

### Linux

你需要 x86_64 的電腦。系統是 Ubuntu 22.04、Debian 12、Fedora 或更新的版本。

1. 下載 [WhisperNib 的 AppImage](https://github.com/iblislin/whisper-nib/releases/download/v0.5.0/WhisperNib-0.5.0-x86_64.AppImage)。
2. 把檔案放進你可以寫入的資料夾，例如 `~/Applications`。
3. 在檔案管理員的「內容」勾選可執行。
4. 按兩下打開它。
5. 在「狀態」頁按「前往模型下載」。
6. 按藍色的「下載」，等它完成。檔案約 0.9 GB。

**GNOME 和 KDE 的使用者**：桌面可能要你先允許快捷鍵和貼上，見 [Linux 說明](docs/guide-linux.md#x11-和-wayland)。

## 說出第一句話

第一次打開時，主視窗會寫著「正在載入模型…」。這要幾秒到幾十秒。這行字消失後，就可以開始。

1. 打開記事本，或點一下任何可以打字的地方。
2. 按一下鍵盤**右邊的 Ctrl**。狀態視窗出現，就是開始錄音了。
3. 說一句話，然後停一下。
4. 等文字出現在你打字的地方。
5. 繼續說下一句。說完了，再按一次右邊的 Ctrl。

關閉主視窗後，程式仍在系統匣等你的快捷鍵。系統匣在 Windows 工作列的右下角。
要結束程式，在系統匣的 WhisperNib 圖示上按右鍵，選「結束」。

Debian 和 Fedora 的 GNOME 預設沒有這個圖示，見[怎麼打開和結束](docs/guide-window.md#gnome-看不到圖示時)。

沒有反應，或文字沒有出現？請看[疑難排解](docs/guide-troubleshooting.md)。

## 更多說明

| 想做的事 | 說明 |
|---|---|
| 認識主視窗與系統匣 | [主視窗](docs/guide-window.md) |
| 換快捷鍵、錄音模式、麥克風 | [錄音](docs/guide-recording.md) |
| 讓人名和術語比較少聽錯 | [詞庫與後處理](docs/guide-dictionary.md) |
| 改掉聽錯的字，重聽錄音 | [修正](docs/guide-correction.md) |
| 用自己的修正訓練模型 | [個人模型](docs/guide-personal-model.md) |
| 把錄影或錄音檔轉成字幕 | [逐字稿](docs/guide-transcripts.md) |
| 換模型，或改用處理器 | [模型](docs/guide-models.md) |
| 接 OpenAI 或自己的伺服器 | [API 模式](docs/guide-api.md) |
| 更新，或試用測試版 | [更新](docs/guide-update.md) |
| 找設定、錄音與記錄檔 | [檔案的位置](docs/guide-files.md) |
| 解決問題，或回報問題 | [疑難排解](docs/guide-troubleshooting.md) |
| 從 WhisperWriter zh-TW 升級 | [改名說明](docs/guide-rename.md) |
| 從原始碼執行，或參與開發 | [開發環境](docs/dev-setup.md) |

每一版改了什麼，見[更新記錄](CHANGELOG.md)。

## 授權與致謝

- 程式以 [Apache-2.0](LICENSE) 授權。0.2.0-rc.8 之前的版本仍然是 GPL-3.0，見 [`LICENSING.md`](LICENSING.md)。
- 模型與第三方元件各有自己的授權，見 [`LICENSING.md`](LICENSING.md) 和[模型說明](docs/models/whisper-turbo-zhtw-r7.1.md#授權)。
- 本專案起初是 Sav Bell 的 [WhisperWriter](https://github.com/savbell/whisper-writer) 的分支，感謝原作者。現在的版本不含它的程式碼，見 [`NOTICE`](NOTICE)。
