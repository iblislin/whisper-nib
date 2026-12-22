<!-- Copyright 2026 Iblis Lin <iblis@apache.org> -->
<!-- SPDX-License-Identifier: Apache-2.0 -->

# 用無障礙 API 精準取代剛貼上的文字（#85）：可行性與建議

狀態：**決策文件**（2026-12-22）。程式本身沒有改動。工具在 [`tools/a11y-probe/`](../../tools/a11y-probe/)，規則的測試在 `tests/test_a11y_probe.py`。

**來源標記**：[M] = 本文的量測（Linux 在容器裡，Windows 在一台測試用的虛擬機）；[C] = 讀本專案的程式碼得到的；[D] = 官方文件，附網址；[G] = 推測，沒有量過。

**Windows 上還沒量的**：真的用 Ctrl+V 貼上，以及之後按一次 Ctrl+Z 的結果。原因在 4.2。

## TL;DR

1. **Linux 可行** [M]。GTK 3/4、Qt 6、Firefox 與 LibreOffice Writer 裡，游標移走或繼續打字之後，都能找回剛貼上的那段並只換掉它，游標留在原處。加上用參數啟動的 Chromium，共 10 種欄位各重複 30 次，300 次全對。
2. **Windows 也可行** [M]。記事本、WordPad、Word，以及 Chrome 與 Edge 的文字欄位，共 9 種各 30 次，270 次全對，而且不必改任何設定。
3. **做法選「選取那一段，再貼上覆蓋」**，不用 AT-SPI 的插入／刪除呼叫：在 Linux 上復原只要一次 Ctrl+Z，Chromium 也能用，Windows 也只有這條路。
4. **VS Code 類的編輯器不能用** [M]：Windows 的 VS Code 不提供內容，30 次都安全地拒絕。Linux 的 VSCodium（開了無障礙模式）比較危險：它說已經選好了，實際上沒有。30 次裡 29 次變成新舊文字並存。貼上後讀回來檢查抓得到，但那時已經多貼了一份，所以要用允許清單，不能「試試看」。
5. **Linux 上最大的限制是開關，不是技術** [M]：GTK 程式與 LibreOffice 不必設定；Qt 程式與 Firefox 要先打開桌面的無障礙設定；Chromium 與 Electron 要用啟動參數。
6. **建議：值得做，先做 Windows，預設關閉。** 規則兩邊共用，Linux 接著做。

## 1. 現在的取代怎麼做，什麼時候會出錯

Shift+Enter 送出「貼上的字數」那麼多個 BackSpace（每個隔 8 ms），再貼上修正後的文字 [C]。它不知道畫面上有什麼，所以 `last_paste.py` 只在確定游標沒動過時才放行；有疑慮就改成一般貼上，舊的文字留著。

| 情況 | 現在的結果 | 無障礙 API 能不能改善 |
|---|---|---|
| 移動了游標，或繼續打字 | 拒絕取代，新文字貼在游標處，舊的要自己刪 [C] | 能 |
| 換到別的視窗再回來 | 用滑鼠點了就拒絕；用 Super 組合鍵切換則照常取代 [C] | 能，會確認是不是同一個欄位 |
| 貼進去的文字被程式自己改掉（自動校正、去掉空白、長度上限） | **偵測不到**：沒有按鍵事件，字數不符，BackSpace 會多刪或少刪 [C] | 能，文字不同就不動 |
| 同一個視窗裡，焦點被程式移到另一個欄位 | **偵測不到**：只比對視窗，不比對欄位 [C] | 能 |
| 文字含組合字元或超過 1000 字 | 拒絕 [C] | 能 |
| Wayland | 一律不取代 [C] | 能，見 2.4 |

中間兩列「偵測不到」是從程式碼推得的，沒有在真實程式裡重現過。

另外，100 個字的 BackSpace 要約 0.8 秒（100 × 8 ms）；選取一段是幾毫秒。

## 2. Linux：AT-SPI2 的量測

### 2.1 怎麼量

Fedora 45 容器，自己的 Xvfb、session bus 與無障礙匯流排，沒有網路，沒有掛載任何桌面的東西。at-spi2-core 2.62.2、GTK 3.24.52 與 4.24.2、Qt 6.12.1、Chromium 159、Firefox 162、LibreOffice 26.8.3、VSCodium 1.143。

探測工具只用 `jeepney`，它已經是本程式的相依套件，**不必新增套件**。結果不靠 AT-SPI 自己說：文字用 Ctrl+A、Ctrl+C 從程式裡複製出來比對；游標位置用真的打一個 `|` 來看。

### 2.2 結果

「選取＋貼上」是建議的做法；「插入／刪除」是 AT-SPI 的 `EditableText`。「30 次」是游標移到最前面打字、與在後面繼續打字，兩種情況輪流。

| 程式 | 找到焦點欄位 | 選取＋貼上（30 次） | 復原 | 插入／刪除（30 次） | 復原 | 取代時間 |
|---|---|---|---|---|---|---|
| GTK 4 文字框 | 1–3 ms | 30 對 | 1 次 | 30 對 | 回不去 | 3–6 ms |
| Qt 6 QPlainTextEdit | 1–2 ms | 30 對 | 1 次 | 30 對 | 回不去 | 4–6 ms |
| Mousepad（GTK 3） | 12–22 ms | 30 對 | 1 次 | 30 對 | 2 次 | 4–5 ms |
| GNOME Text Editor（GTK 4） | 25–65 ms | 30 對 | 1 次 | 30 對 | 回不去 | 5–12 ms |
| KWrite（Qt 6） | 35–40 ms | 30 對 | 1 次 | 30 對 | 2 次 | 4–6 ms |
| Firefox `<textarea>` | 10–20 ms | 30 對 | 1 次 | 30 對 | 2 次 | 14–18 ms |
| Firefox contenteditable | 12–22 ms | 30 對 | 1 次 | 30 對 | 2 次 | 13–15 ms |
| LibreOffice Writer | 117–340 ms | 30 對 | 1 次 | 30 對 | 2 次 | 4–15 ms |
| Chromium `<textarea>` | 12–38 ms | 30 對 | 1 次 | 沒有這個介面 | — | 24–68 ms |
| Chromium contenteditable | 9–25 ms | 30 對 | 1 次 | 沒有這個介面 | — | 約 16 ms |
| **VSCodium** | 53–141 ms | **1 對，29 次多貼一份** | — | 沒有這個介面 | — | — |
| Xfce Terminal、Konsole | 5–21 ms | 拒絕（角色是終端機） | — | 拒絕 | — | — |
| xterm | 不在匯流排上 | — | — | — | — | — |

GTK 3 的陽春文字框也通過單次測試（它本身沒有復原），沒有做 30 次。「回不去」是按四次 Ctrl+Z 都沒有回到取代前的文字。取代時間不含本程式原有的剪貼簿等待（150 ms）與送出按鍵的時間；每格只有 1 到 5 個樣本，當作數量級看。

其他情況，除了 VSCodium 之外上表能編輯的程式都一樣（VSCodium 在下面三項也通過）：

- 貼上的文字被改了一個字：拒絕（長度相同與不同都試過）。
- 同一段文字出現兩次，欄位又變動過：拒絕。
- 中間切到別的視窗再回來：認得出是同一個欄位，找得到那一段。

### 2.3 量測中發現的陷阱

| 發現 | 影響 |
|---|---|
| **VSCodium 回報選取正確，貼上時卻沒有取代** | 「選取後再確認」不夠；要用允許清單，貼上後也要讀回來 |
| **Firefox 的 `<textarea>` 會留著舊游標當第二個選取範圍**：貼上時刪掉選取的字，新文字卻跑到舊游標的位置，25 次全錯 | 先把游標移到那一段的開頭再選取就好了，之後 30 次全對 |
| **瀏覽器的回答會遲到**：剛改完馬上讀，讀到的是舊的 | 每一步都要等到讀到預期的結果，最多等 1 秒 |
| **Chromium 前面有 emoji 時，回報的選取範圍會差一格** | 確認不過就拒絕，結果是退回一般貼上，不會改錯 |
| Qt 的 `InsertText` 長度算的是字元，不是文件說的位元組 | 又一個不用「插入／刪除」的理由 |
| LibreOffice 的物件在第一次有人問時才建立，在那之前就有的焦點不會標出來 | 貼上後第一次可能找不到欄位，要重新取得焦點 |

### 2.4 Wayland

無障礙匯流排不經過視窗系統，所以在 Wayland 上也能用，而且**它知道焦點在哪個欄位**，這正是現在 Wayland 不能取代的原因。在沒有 XWayland 的 headless sway 裡各試一次 [M]：GTK 4 與 Qt 6 兩種做法都對。GTK 3 沒有通過：貼上後在游標前找不到那段文字，所以拒絕了，原因沒有追查。GNOME 與 KDE 的桌面沒有試。

## 3. 每個平台要什麼設定或權限

| 平台 | 需要什麼 |
|---|---|
| Linux：GTK 3/4、LibreOffice（GTK 介面） | 不必設定 [M] |
| Linux：Qt 6、KDE 程式、Firefox | `org.a11y.Status` 的 `IsEnabled` 要在程式啟動前打開 [M]。**這是使用者的桌面設定，會存下來**：在容器裡設定之後，GNOME 的 `toolkit-accessibility` 就從 `false` 變成 `true` [M] |
| Linux：Chromium、VSCodium | 要加 `--force-renderer-accessibility` 啟動；只打開 `IsEnabled`，或連 `ScreenReaderEnabled` 也打開，都不夠 [M] |
| Windows | 一般程式不必設定 [M]。以系統管理員執行的視窗讀不到，除非程式有簽章與 `UIAccess` 權限 [D：[安全性說明](https://learn.microsoft.com/en-us/windows/win32/winauto/uiauto-securityoverview)] |

本程式**不應該自己打開 `IsEnabled`**：它影響所有程式，也可能讓它們變慢 [G]。最多在設定頁說明怎麼開。

## 4. Windows：UI Automation

### 4.1 三個 pattern 各能做什麼

| Pattern | 能不能用來取代一段文字 |
|---|---|
| TextPattern | 能讀、能搜尋（`FindText`）、能選取（`Select`），**沒有修改文字的方法** [D：[Text 與 TextRange](https://learn.microsoft.com/en-us/windows/win32/winauto/uiauto-implementingtextandtextrange)] |
| TextEditPattern | 名字像編輯，其實只多了兩個查詢：輸入法組字中的範圍與轉換目標 [D：[介面說明](https://learn.microsoft.com/en-us/windows/win32/api/uiautomationclient/nn-uiautomationclient-iuiautomationtexteditpattern)] |
| ValuePattern | `SetValue` 換掉**整個欄位**，也不支援部分內容 [D：[Value](https://learn.microsoft.com/en-us/windows/win32/winauto/uiauto-implementingvalue)]。會動到別人的文字，不用 |

所以 Windows 只有「`FindText` → `Select` → 確認 → Ctrl+V」這條路。它有一個比 Linux 好的地方：搜尋在對方的程式裡進行，我們不必讀整個欄位。正著找和倒著找的結果相同，就代表只有一處。

### 4.2 量測

一台沒有顯示卡的 Windows Server 2022 虛擬機，記事本 10.0.20348、Chrome 與 Edge 159、Word 16.0.20326、VS Code 1.130，工具是 `uia_matrix.py`。游標移到最前面打字、與在後面繼續打字，兩種情況輪流。

**沒有用剪貼簿。** 遠端桌面會把虛擬機的剪貼簿和使用者面前的電腦同步，測試可能弄亂他正在用的內容。所以新文字是用 Unicode 按鍵事件直接打在選取的範圍上，不是 Ctrl+V。找回、選取、取代、放回游標都量到了；貼上本身與復原沒有量到。

結果不靠 UI Automation 自己說：記事本、Word 與 VS Code 讀存檔，瀏覽器讀視窗標題裡的欄位內容。只有 WordPad 是用 UI Automation 讀回來的。

| 程式 | 30 次 | 找到並選取（中位數） | 取代到讀得到（中位數） |
|---|---|---|---|
| 記事本（舊版 Edit 控制項） | 30 對 | 21 ms | 14 ms |
| WordPad（RichEdit） | 30 對 | 27 ms | 17 ms |
| Word | 30 對 | 38 ms | 156 ms |
| Chrome：`<textarea>`、`<input>`、`role="textbox"` | 各 30 對 | 26–38 ms | 13–14 ms |
| Edge：同上三種 | 各 30 對 | 32–38 ms | 12–18 ms（最久一次 1.06 秒） |
| Chrome、Edge：沒有 `role` 的 contenteditable | 拒絕 | — | — |
| Chrome、Edge：密碼欄位 | 拒絕，`password` | — | — |
| **VS Code** | **30 次都拒絕** | — | — |

表中可以取代的 9 種欄位，文字被改過一個字時都拒絕，同一段文字出現兩次時也都拒絕。

量測中發現的陷阱：

| 發現 | 影響 |
|---|---|
| **記事本會用舊的文字回答**：拿著先前取得的 pattern 物件再問，已經改掉的字看起來還在 | 差點變成「把改過的文字當成沒改過」。每次查看都要重新向程式要一次 |
| **要用 `CUIAutomation8`**：用舊的 `CUIAutomation`，記事本就沒有 TextPattern | 建立物件時指定 |
| 記住游標的範圍再放回去，在記事本會放錯位置 | 改記「離那一段幾個字」，之後全對 |
| 瀏覽器在第一次被問到之後約 70 ms 才答得出欄位 | 貼上後要稍等再問 |
| 沒有 `role` 的 contenteditable 在 Chrome 只是一個群組 | 不當成文字欄位，退回現在的做法 |
| VS Code 回答「The editor is not accessible at this time」 | 找不到貼上的文字，自然會退回 BackSpace |

### 4.3 還沒量的程式

| 程式 | 預期 | 依據 |
|---|---|---|
| Windows 11 的新版記事本、WPF 程式 | 應該可行 | [G] |
| Firefox | 不確定 | [D] 開發者[預告 143 起預設開啟](https://groups.google.com/a/mozilla.org/g/dev-platform/c/qljNUMTNtyA)，沒有查證正式版 |
| Slack 等其他 Electron 程式 | 看它內含的 Chromium 版本，[138 起預設使用原生 UI Automation](https://developer.chrome.com/blog/windows-uia-support-update) | [G] |
| Windows Terminal、主控台 | 不可行，維持 BackSpace | [G] 輸入列屬於 shell |

要補量 Ctrl+V 與復原，在剪貼簿沒有和別台電腦同步的 Windows 上執行 `uia_probe.py --name <名稱>`，五秒內點進一個**空的、可以丟掉的**文字欄位。它會在那裡打字，也會蓋掉剪貼簿。

相依套件 `comtypes` 1.5.0 是 MIT 授權，wheel 約 320 KB。它在執行時產生 UI Automation 的介面模組，打包進 MSI 時可能要事先產生 [G]。

## 5. 安全

規則寫在 `tools/a11y-probe/span.py`（Windows 的在 `uia_probe.py`），每一條都有測試，並確認過拿掉規則後測試會失敗。

1. **只有和我們貼上的文字一字不差才取代。** 貼上後先確認游標前面就是那段文字，記下位置；取代前再比對一次。欄位長度變了，就要求全文只出現一次。
2. **密碼欄位在讀任何文字之前就拒絕。** GTK 3、GTK 4、Qt 6、Chromium、Firefox 的密碼欄位都回報正確的角色，工具對它們送出 0 次讀取文字的呼叫 [M]。角色問不到時也拒絕。
3. **讀到的文字不記錄、不保存、不放進錯誤訊息。** 拒絕的理由是固定的幾個詞。欄位沒變時只讀我們貼上的那一段。
4. **已知的弱點**：Linux 上欄位變動過時，要在記憶體裡讀一次整個欄位（上限 20 萬字），裡面有使用者自己的文字。比對完就丟掉，但這是現在的程式不會做的事，說明文件要講清楚。
5. **只問前景視窗的那個程式。** 找焦點時只看角色與狀態，不問名稱或內容。
6. **不訂閱文字變更事件。** 事件會附上改變的內容，等於收到使用者打的字。

要知道的背景：無障礙匯流排沒有逐項授權。連得上的程式，可以讀到所有開放無障礙介面的程式的文字，包括終端機的畫面。這是平台原本的設計，不是本功能造成的，但本程式會因此第一次用到這個能力。

## 6. 建議

### 要不要做

**值得做，預設關閉，先做 Windows。** 事先訂的條件是記事本、Chrome 與 Word 至少兩個通過，結果三個都通過。

- **Windows 先做**：最常用來輸入的程式都可行，而且使用者不必改設定。開工時先補量 Ctrl+V 與復原。
- **Linux 接著做**，共用同一套規則。不必改設定就有用的只有 GTK 程式與 LibreOffice；Wayland 上則是第一次能夠取代。

### 對哪些程式

允許清單，不是排除清單：

- Linux：GTK、Qt、Firefox、LibreOffice。Chromium 只在使用者自己加了啟動參數時才看得到，可以放行；以它為基礎的編輯器（VS Code 類）不放行。
- Windows：記事本、WordPad、Word、Chrome、Edge。其他程式量過再加。
- 終端機：一律維持 BackSpace。

### 怎麼決定退回哪一種

| 無障礙 API 的回答 | 接下來 |
|---|---|
| 找到了，而且只有一處 | 選取＋貼上，讀回來確認 |
| 沒有回答：不在清單、匯流排上沒有、終端機、角色不明 | 今天的 BackSpace 與它原有的檢查 |
| **文字被改過，或不只一處** | **一般貼上，不可以再試 BackSpace**：已經知道字數不可靠 |
| 選取沒有成功 | 游標放回原處，一般貼上 |
| 貼上後讀不到預期的結果 | 什麼都不再送，告訴使用者檢查那段文字 |

### 工作清單

大小：S = 半天內，M = 一到兩天，L = 三天以上（以人來做估計）。

| # | 工作 | 大小 |
|---|---|---|
| 1 | 補量 Windows 的 Ctrl+V 與復原，剪貼簿不可和別台電腦同步 | S |
| 2 | 把 `span.py` 的規則搬進程式，加允許清單與上面的退回表 | M |
| 3 | Linux 後端（`jeepney`）：貼上後在背景記住位置，不拖慢貼上 | M |
| 4 | 接進 `correction_paste.py` 與三種貼上路徑；`input_simulation` 的規格與測試一起改 | L |
| 5 | Windows 後端與 `comtypes` 的打包 | M |
| 6 | 設定開關（預設關閉）、隱私說明、翻譯 | S |
| 7 | 在真實的 GNOME 與 KDE 桌面（含 Wayland）驗證 | M |

## 7. 要請維護者決定的

1. **能不能接受為了找回那一段，在記憶體裡讀一次別的程式的整個欄位？** 建議：可以，但功能預設關閉，並在說明裡講清楚。不接受的話，Linux 上只能在欄位長度沒變時取代，好處就很少了。Windows 的搜尋在對方的程式裡進行，不必讀整個欄位；只有放回游標時，會讀游標與那一段之間的文字。
2. **Linux 要不要教使用者打開桌面的無障礙設定？** 建議：只在說明文件寫，程式不代為打開。
3. **要不要接受 `comtypes` 這個新的 Windows 相依套件？** 建議：接受。它是 MIT 授權，體積小，探測也證明夠用。
4. **「貼上後讀不到預期結果」時，要不要自動按 Ctrl+Z？** 建議：不要，只通知。那個狀態下我們已經不知道畫面上是什麼。

## 8. 沒有做的

- Windows 上的 Ctrl+V 與復原、中文輸入法、前面有 emoji 的文字、以系統管理員執行的視窗。
- 沒有碰任何真實的 Linux 桌面。GNOME、KDE 桌面、Telegram、Slack、Flatpak 程式都沒有試。
- 沒有試多段文字。LibreOffice 的每一段是不同的物件，跨段的貼上找不到。
- 沒有試很長的文件，也沒有試輸入法正在組字時的取代。

重跑：Linux 用 `tools/a11y-probe/run.sh`，選項寫在 `matrix.py` 開頭；Windows 測試機用 `uia_matrix.py`，用法寫在它的開頭。
