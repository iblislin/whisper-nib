<!--
The text of the release page. `packaging/windows/ci.py notes` turns it into the page and takes every
HTML comment out, this one too. It fills in @VERSION@ and @SIZE_q8_0@, @SIZE_app@, @SIZE_portable@,
@SIZE_portable_q8_0@. The style: .claude/rules/short-sentences.md. How a release is made: docs/windows-msi.md.

FOR A RELEASE CANDIDATE, change only the part between the two "rc" marker lines:
  1. the version in the "rc:begin" line. Another version there stops the release;
  2. the heading and the list: what differs from the candidate before this one, no older history;
  3. the table: three to five things to try in this candidate.

FOR THE FINAL VERSION, change nothing there: a final version leaves that part out by itself.
  1. Read 「的新功能」 (at most ten points, for somebody who comes from the last final version) and
     「安裝前要知道」 once more.
  2. For a new X.Y.Z, change the version in the heading 「X.Y.Z 的新功能」. Another one stops the release.

tests/test_release_page.py holds the limits: 2,500 characters for a final page, 3,500 for a candidate.
-->
WhisperNib 是**繁體中文（台灣）的語音輸入工具**。按一下快捷鍵說話，文字就會貼進你正在使用的視窗。

## 下載

| 檔案 | 適合誰 | 大小 |
|---|---|---|
| [**Windows 安裝檔，附模型**](https://github.com/iblislin/whisper-nib/releases/download/v@VERSION@/WhisperNib-@VERSION@-q8_0.msi) | 第一次安裝的人。裝好就能用 | @SIZE_q8_0@ |
| [Windows 安裝檔，只有程式](https://github.com/iblislin/whisper-nib/releases/download/v@VERSION@/WhisperNib-@VERSION@-app.msi) | 想自己選模型，或只用 API 的人 | @SIZE_app@ |
| [Windows 免安裝版，附模型](https://github.com/iblislin/whisper-nib/releases/download/v@VERSION@/WhisperNib-@VERSION@-q8_0-portable.zip) | 不能安裝程式的電腦 | @SIZE_portable_q8_0@ |
| [Windows 免安裝版，只有程式](https://github.com/iblislin/whisper-nib/releases/download/v@VERSION@/WhisperNib-@VERSION@-portable.zip) | 不能安裝程式，而且想自己選模型 | @SIZE_portable@ |
| [**Linux 的 AppImage**](https://github.com/iblislin/whisper-nib/releases/download/v@VERSION@/WhisperNib-@VERSION@-x86_64.AppImage) | Linux 的使用者。模型在程式裡下載 | 約 144 MB |

- 第一次安裝：請看[安裝步驟](https://github.com/iblislin/whisper-nib/blob/v@VERSION@/README.md#安裝)。
- 已經在用：在「設定 › 更新」按「檢查更新」。
- 檢查碼、原始碼和伺服器的檔案，見[其他檔案](https://github.com/iblislin/whisper-nib/blob/v@VERSION@/docs/release-files.md)。

<!-- rc:begin 0.4.2-rc.3 -->
## 0.4.2-rc.3：和上一個測試版的差別

這是測試版，可能還有問題。0.4.2-rc.2 沒有 Windows 的檔案，請用這一版。

- **說話時，別的訊息不會再蓋掉錄音標籤。** 即時文字的框也會留著。
- **「設定 › 模型」的「後端」改名為「引擎」。**
- **「詞庫」頁使用量長條的橘色部分，百分比改成白字。**

## 請試試看

| 操作 | 預期結果 |
|---|---|
| 修正上一段文字，馬上按快速鍵說下一段 | 紅色的錄音標籤一直都在 |
| 開著即時預覽做同一件事 | 文字的框也留著，新的文字繼續出現 |
| 重新啟動程式，口述一句話，馬上拖曳視窗 | 視窗跟著滑鼠走，幾乎不會停住 |
| 改幾個設定，按「套用」。結束程式，再打開 | 設定都還在 |

結果不一樣時，請[告訴我們](https://github.com/iblislin/whisper-nib/blob/v@VERSION@/docs/guide-troubleshooting.md#回報問題)。

<!-- rc:end -->
## 0.4.2 的新功能

- **磁碟滿了，設定也不會不見。** 存不了新的設定時，舊的會完整留著。
- **設定存不起來時，程式會照舊的設定執行。** 你改的內容會留在畫面上，可以再試一次。
- **在設定頁打字更順。** 舊電腦上最明顯。
- **第一次聽寫之後，視窗的停頓短很多。**
- **按住 Shift+Enter 不放，只會標註一筆。**
- **說話時，別的訊息不會再蓋掉錄音標籤。** 即時文字的框也會留著。

0.4.1 的改變和其他細節，都在[更新記錄](https://github.com/iblislin/whisper-nib/blob/v@VERSION@/CHANGELOG.md)。

## 安裝前要知道

- **安裝檔沒有數位簽章，所以 Windows 會警告。** 按「其他資訊」，再按「仍要執行」。
- **「登入時以最高權限自動啟動」有風險。** 電腦裡的惡意程式可能藉此取得系統管理員權限。需要時才打開。
- **更新之後，0.4.x 和更舊的版本不能儲存新的設定檔。** 想裝回舊版，請先看[退回舊版的方法](https://github.com/iblislin/whisper-nib/blob/v@VERSION@/docs/release-limits.md#退回-04x)。
- **0.3.0-rc.2 以前的版本，要分兩步更新。** 先手動安裝 [0.4.3](https://github.com/iblislin/whisper-nib/releases/tag/v0.4.3)。再從程式裡更新。
- **免安裝版不會自動更新。** 解壓縮之前，請先[解除封鎖](https://github.com/iblislin/whisper-nib/blob/v@VERSION@/docs/release-files.md#免安裝版)。
- **程式內更新不附即時預覽檔。** 請到「設定 › 錄音」按「下載預覽檔」，大小是 47.2 MB。
- **保留的錄音比較大。** 每小時約 145 到 190 MB，以前約 115 MB。想省空間，在「設定 › 修正」把「錄音的音質」選成「小檔案」。
- **AMD 的顯示卡還沒有測過。** Intel 只確認過一台 Iris Xe 的筆電。其他沒有測過的，見[已知的限制](https://github.com/iblislin/whisper-nib/blob/v@VERSION@/docs/release-limits.md#還沒有測過的)。

遇到問題，請看[疑難排解](https://github.com/iblislin/whisper-nib/blob/v@VERSION@/docs/guide-troubleshooting.md)。
