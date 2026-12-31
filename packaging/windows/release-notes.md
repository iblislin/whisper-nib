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
| [**Linux 的 AppImage**](https://github.com/iblislin/whisper-nib/releases/download/v@VERSION@/WhisperNib-@VERSION@-x86_64.AppImage) | Linux 的使用者。模型在程式裡下載 | 約 145 MB |

- 第一次安裝：請看[安裝步驟](https://github.com/iblislin/whisper-nib/blob/v@VERSION@/README.md#安裝)。
- 已經在用：在「設定 › 更新」按「檢查更新」。
- 檢查碼、原始碼和伺服器的檔案，見[其他檔案](https://github.com/iblislin/whisper-nib/blob/v@VERSION@/docs/release-files.md)。

<!-- rc:begin 0.6.0-rc.1 -->
## 0.6.0-rc.1：和 0.5.0 的差別

這是 0.6.0 的第一個測試版，可能還有問題。主要的改變在下面的「0.6.0 的新功能」。

## 請試試看

| 操作 | 預期結果 |
|---|---|
| 從 0.5.0 更新到這一版，再打開程式 | 設定、詞庫、「修正」的紀錄和模型都還在 |
| 在修正框按兩下一個詞，再按 PageDown，或按清單下面的箭頭 | 清單換頁。0 每一頁都一樣，按數字會換成那個詞 |
| 有兩個螢幕的人：在另一個螢幕打開修正框，再按 Win+Q | 修正框移到你這裡，改到一半的文字還在 |
| 在「詞庫」頁加入「友人」 | 畫面說它和「有人」同音。詞照樣加入 |
| Windows：打開「錄製視窗的聲音時同時轉寫」，錄製一段影片 | 錄製時，字幕陸續出現。全部完成時，只有一則通知 |

結果不一樣時，請[告訴我們](https://github.com/iblislin/whisper-nib/blob/v@VERSION@/docs/guide-troubleshooting.md#回報問題)。

<!-- rc:end -->
## 0.6.0 的新功能

- **候選清單可以翻頁，最多 27 個詞。** 以前最多 9 個。
- **候選清單多了約五萬個電腦名詞。** 例如「實作」「函式」「除錯」。
- **候選清單：你自己的詞有固定的位置。** 0 是你自己的詞，1 是一般字典裡最合適的詞。
- **候選清單認得更多「近音」。** 例如 ㄕ 聽成 ㄔ，選「持例」就找得到「實例」。
- **詞庫會提醒你同音的常用詞。** 例如加入「友人」，它和「有人」同音，可能會寫錯。
- **Windows：錄製視窗的聲音時，可以同時做逐字稿。** 請先在「設定 › 其他」[打開](https://github.com/iblislin/whisper-nib/blob/v@VERSION@/docs/guide-transcripts.md#邊錄邊看文字)。
- **按 Win+Q 會把修正框叫到你面前。** 它在另一個螢幕或虛擬桌面時也一樣。
- **下載模型不會換掉正在用的模型。** 要換時，請按清單上的打勾鈕。
- **字幕不再從詞、數字或網址的中間切開。** 太長的網址和人名還是可能切開。
- **OpenCC 選 `s2twp` 時，正確的繁體句子不再變成不通的句子。**

其他的改變和細節，都在[更新記錄](https://github.com/iblislin/whisper-nib/blob/v@VERSION@/CHANGELOG.md)。

## 安裝前要知道

- **安裝檔沒有數位簽章，所以 Windows 會警告。** 按「其他資訊」，再按「仍要執行」。
- **「登入時以最高權限自動啟動」有風險。** 電腦裡的惡意程式可能藉此取得系統管理員權限。需要時才打開。免安裝版不能再打開它。
- **從原始碼執行的人，請改用 `whispernib` 指令。** 舊的指令拿掉了。
- **從 0.4.x 更新的人，請先看 [0.5.0 的更新記錄](https://github.com/iblislin/whisper-nib/blob/v@VERSION@/CHANGELOG.md#050)。** 設定檔、伺服器和引擎有幾個地方要注意。
- **0.3.0-rc.2 以前的版本，要分兩步更新。** 先手動安裝 [0.4.3](https://github.com/iblislin/whisper-nib/releases/tag/v0.4.3)。再從程式裡更新。
