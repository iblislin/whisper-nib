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

<!-- rc:begin 0.4.0-rc.8 -->
## 0.4.0-rc.8：和 rc.7 的差別

這是測試版，可能還有問題。

- **修正清單最多可以顯示 10,000 筆，以前是 1,000 筆。** 請改「設定 › 修正」的「清單顯示筆數」。清單也打開得比較快。
- **q6_k 模型也能即時預覽。** 它需要新的預覽檔，大小是 47.2 MB。用 q8_0 的人不必重新下載。
- **記錄檔不會一直變大。** `whisperwriter.log` 約 2 MB 換一個檔，留兩個舊檔。
- **新安裝的程式不再把你說的話寫進記錄檔。** 「輸出到終端機」預設關閉。已經安裝的電腦保留原本的設定。
- **AppImage 可以在設定裡選「更新管道」。** 「自動檢查更新」也可以在那裡開關。
- **Colab 可以做出 q6_k 模型檔。** 它適合沒有獨立顯示卡的電腦。
- **建議 q6_k 的說明改正了。** 有顯示卡但選了 CPU 的電腦，以前會看到「沒有獨立顯示卡」。

## 請試試看

| 操作 | 預期結果 |
|---|---|
| 把「更新管道」選成 `beta`，按「套用」，再按「檢查更新」 | 程式更新後自己打開。「關於」頁是 @VERSION@。設定、錄音、詞庫和模型都還在 |
| 把「清單顯示筆數」改成 5000，按「套用」，再打開「修正」頁 | 看得到更早的口述。捲動和打字都順暢 |
| 在有顯示卡的電腦選 q6_k 模型，再按「下載預覽檔」 | 說話時，文字框會顯示目前聽到的內容 |
| 在沒有裝過的 Windows 電腦上安裝。口述一句，再打開 `whisperwriter.log` | 檔案裡沒有你說的話 |
| 在 Linux 的 AppImage 打開「設定 › 更新」 | 看得到「更新管道」和「自動檢查更新」。改了之後按「套用」就生效 |

結果不一樣時，請[告訴我們](https://github.com/iblislin/whisper-nib/blob/v@VERSION@/docs/guide-troubleshooting.md#回報問題)。

<!-- rc:end -->
## 0.4.0 的新功能

- **說話時就看得到文字。** 錄音時，文字框先顯示目前聽到的內容。這需要顯示卡。
- **新的「詞庫」頁。** 常用的詞、提示模型的詞和固定替換都在這裡。
- **沒有獨立顯示卡的電腦比較快。** 請改用新的模型檔 q6_k。在 i7-12700 處理器上，每段錄音從 11.7 秒降到 7.3 秒。
- **貼上更可靠。** 在 Windows 和 X11 上，忙碌的程式不會再貼出你原本複製的內容。
- **剪貼簿會完整放回。** 圖片、檔案和格式都會回來，以前只有純文字。內容太大時，程式會通知你。
- **寫對的人名和地名不會再被改錯。** 例如「里長」不會再變成「裡長」。
- **狀態視窗多了三種圓形的樣式。** 預設仍然是長條。
- **Windows 上更新失敗時，舊版會回來。** 它會自動打開，並通知你。
- **模型下載可以排隊，斷線後會接著下載。** 不要的模型可以在清單裡刪除。
- **GNOME 的 Wayland 桌面，每個程式裡都收得到錄音快捷鍵。** 這需要 GNOME 48 以上，並設定一次。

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
