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
| [**Linux 的 AppImage**](https://github.com/iblislin/whisper-nib/releases/download/v@VERSION@/WhisperNib-@VERSION@-x86_64.AppImage) | Linux 的使用者。模型在程式裡下載 | 約 110 MB |

- 第一次安裝：請看[安裝步驟](https://github.com/iblislin/whisper-nib/blob/v@VERSION@/README.md#安裝)。
- 已經在用：在「設定 › 更新」按「檢查更新」。
- `WhisperWriter-zhTW-@VERSION@-app.msi` 是給舊版程式更新用的，請不要下載。
- 檢查碼、原始碼和伺服器的檔案，見[其他檔案](https://github.com/iblislin/whisper-nib/blob/v@VERSION@/docs/release-files.md)。

<!-- rc:begin 0.4.1-rc.2 -->
## 0.4.1-rc.2：和 rc.1 的差別

這是測試版，可能還有問題。

- **Windows：貼上後，原本複製的內容更快放回剪貼簿。** Chrome 和 Edge 還是和以前一樣。
- **標完或刪掉一筆後，會往上選比較新的那一筆。** 以前是往下選。
- **還有設定沒套用時，可以取消結束。** 以前選「繼續編輯」，熱鍵會失效。
- **API 金鑰更安全。** 它不會再出現在記錄檔。換金鑰失敗時，舊的會留著。

## 請試試看

| 操作 | 預期結果 |
|---|---|
| 複製一段文字，口述到 Claude。等 1 秒多，按 Ctrl+V | 貼上你複製的文字。在記事本等 0.5 秒就夠 |
| 在 Chrome 或 Edge 做同一件事，等 4 秒 | 貼上你複製的文字，和以前一樣 |
| 在「修正」頁標註或刪除一筆 | 選到上面比較新的那一筆。清單最上緣也一樣 |
| 改一個設定，不要套用。結束程式，選「繼續編輯」 | 程式留著，熱鍵還能用，修改也還在 |

結果不一樣時，請[告訴我們](https://github.com/iblislin/whisper-nib/blob/v@VERSION@/docs/guide-troubleshooting.md#回報問題)。

<!-- rc:end -->
## 0.4.1 的新功能

- **文字不會貼到別的視窗。** 開始錄音的視窗不見時，文字會留在剪貼簿，程式會通知你。
- **修正後的取代更安全。** 取代到一半按了滑鼠或鍵盤，程式會停下來，不再刪字。
- **更新會等你做完手上的事。** 還有問題沒回答、草稿沒送出或檔案沒存好時，程式不會重新啟動。
- **磁碟滿了，逐字稿也不會不見。** 程式會告訴你，並一直重試。
- **刪除到一半中斷，下次啟動會刪完。**
- **自己的伺服器很慢時，會等到文字來。** 伺服器不在時，很快就會告訴你。伺服器也要更新。
- **「結束」不容易誤按。** 選單只能用左鍵選，「結束」下面多了一行版本。
- **Windows：拖曳文字到別的程式後，視窗不再停住。**
- **Linux（X11）：口述的文字和原本複製的內容，不再偶爾不見。**
- **API 金鑰更安全。** 沒有加密的公開網址不能配金鑰。

其他改變都在[更新記錄](https://github.com/iblislin/whisper-nib/blob/v@VERSION@/CHANGELOG.md)。

## 安裝前要知道

- **安裝檔沒有數位簽章，所以 Windows 會警告。** 按「其他資訊」，再按「仍要執行」。
- **更新之後，0.3.x 不能儲存新的設定檔。** 想裝回舊版，請先看[退回舊版的方法](https://github.com/iblislin/whisper-nib/blob/v@VERSION@/docs/release-limits.md#退回-03x)。
- **0.3.0-rc.2 以前的版本，不能在程式裡直接更新到這一版。** 請下載上面的安裝檔。
- **免安裝版不會自動更新。** 解壓縮之前，請先[解除封鎖](https://github.com/iblislin/whisper-nib/blob/v@VERSION@/docs/release-files.md#免安裝版)。
- **程式內更新不附即時預覽檔。** 請到「設定 › 錄音」按「下載預覽檔」，大小是 47.2 MB。
- **保留的錄音比較大。** 每小時約 145 到 190 MB，以前約 115 MB。想省空間，在「設定 › 修正」把「錄音的音質」選成「小檔案」。
- **AMD 的顯示卡還沒有測過。** Intel 只確認過一台 Iris Xe 的筆電。其他沒有測過的，見[已知的限制](https://github.com/iblislin/whisper-nib/blob/v@VERSION@/docs/release-limits.md#還沒有測過的)。

遇到問題，請看[疑難排解](https://github.com/iblislin/whisper-nib/blob/v@VERSION@/docs/guide-troubleshooting.md)。
