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

<!-- rc:begin 0.5.0-rc.9 -->
## 0.5.0-rc.9：和 rc.8 的差別

- **候選清單的 0，現在緊鄰選取的字。** 以前在離字最遠的一端。
  - 接著是 1 到 9，號碼和以前一樣。
  - 一開始選的還是 1，按 Enter 的結果不變。
- **Windows：也能讀取華碩智慧輸入法匯出的詞。** 在「詞庫」頁選匯出的檔案。
  - 只取中文詞，不取文字捷徑。
  - 還沒有用詞很多的檔案試過。
- **Windows：更新並重新開機後，候選清單的兩個檔案不會再不見。**
  - **從 rc.1 到 rc.8 更新時，請先結束 WhisperNib，再安裝。** 用程式裡的「更新」時不必。
  - 檔案已經不見時，在重新開機後再安裝一次。
- **只有 1 到 3 個核心的電腦，「執行緒數」的說明不再寫「系統限制了本程式」。**

## 請試試看

| 操作 | 預期結果 |
|---|---|
| 在「修正」頁下面的文字框打「印表機又卡出了」，用滑鼠選取「卡出」 | 「0 卡住」緊鄰選取的字，再來是 1 |
| 接著按 0 | 「卡出」換成「卡住」 |
| Windows：在華碩智慧輸入法的「個人詞庫」頁按「匯出」。再到 WhisperNib 的「詞庫」頁按「瀏覽」，選那個檔案 | 下面寫著讀到幾個詞 |
| Linux 的 urxvt：口述一句，按 Win+Q，改幾個字，按 Shift+Enter | 舊的文字馬上開始刪除，換成新的 |

結果不一樣時，請[告訴我們](https://github.com/iblislin/whisper-nib/blob/v@VERSION@/docs/guide-troubleshooting.md#回報問題)。

<!-- rc:end -->
## 0.5.0 的新功能

- **放開按鍵後，文字出現得更快。** 8 秒的錄音，辨識時間從 0.34 秒降到 0.24 秒。這是在 RTX 5060 Ti 上量的。
- **修正時，可以從清單挑同音的字。** 按兩下錯字，再按數字或用滑鼠點。清單不會自己改你的文字。
- **清單也能用你教過微軟注音或新酷音的詞。** 在「詞庫」頁打開開關。微軟注音只在 Windows 版，要先[匯出一次檔案](https://github.com/iblislin/whisper-nib/blob/v@VERSION@/docs/guide-dictionary.md#用你教過微軟注音的詞)。
- **還沒轉寫完的口述不會不見。** 結束程式或轉寫失敗後，它會留在「修正」的清單裡。按「轉寫」就會補上文字。
- **修正比較舊的一筆，會貼回它自己的視窗。** 貼不回去時，文字會放在剪貼簿，程式會通知你。
- **程式會請 Windows 不要把口述的文字留在剪貼簿記錄（Win+V）。** 你自己複製的內容照常留著。
- **單獨出現的數字也寫成阿拉伯數字。** 例如「二十九」寫成 29，「版本三點二」寫成 3.2。
- **狀態視窗可以放在螢幕的任何地方，也可以調整大小。** 在「設定 › 錄音」把「狀態視窗位置」改成「自訂」。
- **「初始提示詞」有作用了。** 模型在錄音開始前先讀這段文字。
- **多一個模型可以選：r8.1。** 建議的模型仍然是 r7.1。
  - r8.1 比較會寫你詞庫裡的少見名字。
  - 詞庫裡的詞和你說的詞同音時，它可能寫錯。
  - 它沒有即時預覽。

其他的改變和細節，都在[更新記錄](https://github.com/iblislin/whisper-nib/blob/v@VERSION@/CHANGELOG.md)。

## 安裝前要知道

- **安裝檔沒有數位簽章，所以 Windows 會警告。** 按「其他資訊」，再按「仍要執行」。
- **「登入時以最高權限自動啟動」有風險。** 電腦裡的惡意程式可能藉此取得系統管理員權限。需要時才打開。
- **更新之後，0.4.x 和更舊的版本不能儲存新的設定檔。** 想裝回舊版，請先看[退回舊版的方法](https://github.com/iblislin/whisper-nib/blob/v@VERSION@/docs/release-limits.md#退回-04x)。
- **0.3.0-rc.2 以前的版本，要分兩步更新。** 先手動安裝 [0.4.3](https://github.com/iblislin/whisper-nib/releases/tag/v0.4.3)。再從程式裡更新。
- **faster-whisper 引擎拿掉了。** 只有從原始碼安裝的 Linux 版用過它。用過的人，請先看[更換的方法](https://github.com/iblislin/whisper-nib/blob/v@VERSION@/docs/whispercpp-backend.md#從-faster-whisper-換過來)。
- **自己架設帳號服務的人：網頁金鑰最長的期限，從 90 天變成 365 天。** 已經設定 `ACCOUNTS_MAX_KEY_DAYS` 的不受影響。想維持 90 天，選一種做法：
  - 更新前設定 `ACCOUNTS_MAX_KEY_DAYS=90`（Helm 是 `maxKeyDays: 90`）。從 App 登入取得的金鑰，也會變成最長 90 天。
  - 更新後，由管理員在 `/admin` 把上限改成 90 天。這只影響網頁金鑰。
- **免安裝版不會自動更新。** 解壓縮之前，請先[解除封鎖](https://github.com/iblislin/whisper-nib/blob/v@VERSION@/docs/release-files.md#免安裝版)。
- **程式內更新不附即時預覽檔。** 請到「設定 › 錄音」按「下載預覽檔」，大小是 47.2 MB。
- **保留的錄音比較大。** 每小時約 145 到 190 MB，以前約 115 MB。想省空間，在「設定 › 修正」把「錄音的音質」選成「小檔案」。
- **AMD 的顯示卡還沒有測過。** Intel 只確認過一台 Iris Xe 的筆電。其他沒有測過的，見[已知的限制](https://github.com/iblislin/whisper-nib/blob/v@VERSION@/docs/release-limits.md#還沒有測過的)。

遇到問題，請看[疑難排解](https://github.com/iblislin/whisper-nib/blob/v@VERSION@/docs/guide-troubleshooting.md)。
