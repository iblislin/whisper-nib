# 專案改名設計筆記：WhisperWriter → WhisperNib（#44）

狀態：設計筆記。**步驟 2（只加相容碼、不改任何顯示名稱）已合併（`2713a28`）；步驟 3（切換名稱）已合併**（實作細節見〈步驟順序〉），Windows 端的行為要等 Windows CI 跑過才算驗證；**步驟 4（顯示文字與文件）實作於分支 `rename-text-044`**；步驟 5 之後尚未動。
**(2026-12-08 決定) Q1、Q3、Q5、Q7 已定案**，與下文原本的建議不同的地方（Q3 改用 shim、Q7 這次就改 unit 名稱）都在該題標註。
**(2026-12-08 決定) 舊的私有 repo 不改名**：另建新的公開 repo `iblislin/whisper-nib`（dash；顯示名稱維持 CamelCase 的 WhisperNib），推入 filter-repo 清理過的歷史；
**新 repo 推上去就是 public，不經過 private 階段**，0.2.2 從新 repo 的 CI 發佈。**0.2.2 起更新程式只查新的公開 repo、不帶任何 token，而且建置不再內嵌任何 token。**
**雙邊上架由維護者在本機手動完成，不放在 CI**（CI 的 workflow 是公開檔案，會洩漏舊的私有 repo 的名稱）；新 repo 不需要任何 secret。
已安裝的 0.2.0／0.2.1 繼續用內建的 token 查舊的私有 repo，直到多數使用者升到 0.2.2 為止，之後才撤銷該 token。
**舊的私有 repo 的名稱不出現在目前這棵樹的任何檔案裡**（本文只稱它「舊的私有 repo」）。
下文凡是假設「repo 改名、靠 GitHub 301 轉址」的地方都已依此改寫，並標註「(2026-12-08 決定)」。依據是 `main` `98d6102` 的檔案（行號以該 commit 為準）、
issue #44 本文與兩則留言、`docs/model-rename-design.md`（#42）、`docs/single-instance-design.md`（#5），
以及已發佈標籤 `win-v0.1.3`、`win-v0.1.4`、`win-v0.2.0` 裡的 `src/whisperwriter/updater.py` 與 WiX 原始檔
（`git cat-file -p 'win-v0.2.0^{commit}:src/whisperwriter/updater.py'` 等唯讀查詢，2026-12-07）。

## 一句話結論

**使用者「看得到的名字」全部改成 WhisperNib；作業系統與已安裝的舊版「拿來辨識我們的東西」一個都不改。**

具體來說，改的是：視窗標題、系統匣提示、關於、診斷、對話框、翻譯、開始功能表捷徑名稱、
「已安裝的應用程式」裡的名稱、README 與 release notes。
不改的是：MSI 的升級碼（UpgradeCode）、`Scope`、`Language`；單一執行個體的互斥（mutex）名稱、
named pipe 名稱與 Linux 的鎖／socket 路徑；已經有資料的使用者資料夾（沿用，不搬移，Q4）；
Python 模組、設定鍵、`WHISPERWRITER_*` 環境變數、翻譯目錄檔名；模型名稱 `whisper-turbo-zhtw`。
**(2026-12-08 決定)** exe 與安裝資料夾**要改**：新的是 `%LOCALAPPDATA%\Programs\WhisperNib\WhisperNib.exe`；
從舊版升級的電腦在舊路徑 `WhisperWriter-zhTW\WhisperWriter.exe` 留一個只負責轉呼叫的 shim（Q3）。

最關鍵的兩個發現：

1. **已安裝的 0.2.0 updater 只認得一個精確的檔名。** 它挑 `WhisperWriter-zhTW-<版本>-app.msi`
   （`src/whisperwriter/updater.py:142-144` 組字串，`:193` 以 dict 精確查找；0.2.0 的同一段在
   `win-v0.2.0:src/whisperwriter/updater.py:130`）。release 裡沒有這個檔名，舊版就會**安靜地回報「已是最新版」**，
   不會出錯、也不會有人發現。所以改名後的 release 要同時以舊檔名上傳 app-only MSI（Q6）。
2. **舊版 updater 更新完後，是用「舊的 exe 路徑」把程式叫起來的。** 0.2.0 的 PowerShell helper 在
   msiexec 結束後執行 `Start-Process -FilePath <sys.executable>`（目前的程式在 `src/whisperwriter/updater.py:626`、
   `:644`；0.2.0 相同）。如果新 MSI 把安裝資料夾或 exe 改了名，舊路徑在升級後已被移除，
   **更新會成功，但程式不會重新開起來**，而且 helper 的 `Start-Process` 失敗沒有任何地方會顯示。
   這是 Q3 原本建議 exe 與安裝資料夾不改名的主要原因；**(2026-12-08 決定)** 改用 shim 解決：舊路徑上留一個
   `WhisperWriter.exe`，它啟動新 exe 後就結束，所以舊 helper 的 `Start-Process` 仍然把程式叫起來（Q3）。

## 決定事項（引自 #44 本文與留言，本文不再討論）

| 項目 | 決定 |
|---|---|
| 新名稱 | WhisperNib（「Nib」＝鋼筆筆尖，與 logo 對應；撞名查詢 GitHub 0 個 repo、PyPI 未被佔用） |
| 模型名稱 | 維持 `whisper-turbo-zhtw`（#42），不跟著改 |
| 內部識別字 | Python 模組、設定鍵不改，以免破壞設定檔 |
| MSI | 產品名稱改，**UpgradeCode 不變**；從 0.2.0 及更早的版本是升級，不會裝成兩份；捷徑與解除安裝項目跟著改，舊捷徑不殘留 |
| 使用者資料 | `%APPDATA%\WhisperWriter`、`~/.config/WhisperWriter` 自動沿用或一次性搬移，不遺失；可重複執行、不覆蓋新資料 |
| iOS | 分開的 repo，另開 issue；**bundle identifier 不變** |
| #42 留下的事 | 「模型可能在哪些資料夾」要有單一入口（`resolve_model` 與 updater 保全模型的邏輯都要查新舊兩處）；`legacy-upgrade-test` 用來驗證 MSI 改名 |
| 順序 | ~~GitHub repo 改名放在最後，與轉公開一起做~~ **(2026-12-08 決定)** 不改名：新的公開 repo `iblislin/whisper-nib` 推上去就是 public（不經過 private），0.2.2 從新 repo 的 CI 發佈；過渡期每個 release 由維護者在本機手動雙邊上架（步驟 6） |
| repo 與更新來源 | **(2026-12-08 決定)** 舊的私有 repo 不改名、不依賴 301 轉址；新 repo `iblislin/whisper-nib`，從第一天就是公開的。舊版 updater 只認舊的私有 repo（內建 token）；**0.2.2 起的 updater 來源清單只有新的公開 repo、不送 token，建置也不內嵌 token**（Q8、A10） |

## 現況：舊名稱被誰「拿來辨識」

這一節只列**行為**依賴名稱的地方；純顯示文字在後面的清單 B。

### Windows 安裝檔（WiX）

- `packaging/windows/WhisperWriter.wxs:42-48`：`Package Name="WhisperWriter zh-TW ($(var.Variant))"`、
  `Manufacturer="iblislin"`、`UpgradeCode="ac4a2375-…-4fe2bb8cbf66"`、`Scope="perUser"`、`Language="1033"`。
  0.1.0 與 0.2.0 的 `.wxs` 這幾個值完全相同（`git cat-file -p 'win-v0.1.0^{commit}:packaging/windows/WhisperWriter.wxs'`）。
- `:51-52`：`<MajorUpgrade AllowSameVersionUpgrades="yes" …/>`，**沒有寫 `Schedule`**。WiX 的預設是
  `afterInstallValidate`：*"The default is “afterInstallValidate” which removes the installed product entirely
  before installing the upgrade product."*（https://docs.firegiant.com/wix/schema/wxs/majorupgrade/ ，同頁說明
  這是 *"the most flexibility in changing components and features"* 的排程）。也就是說，升級時舊產品會先被**整個**
  移除，再裝新產品；元件（component）的 GUID、目錄、捷徑名稱改了都不會留下兩份。
- Windows Installer 判斷「是不是同一個產品的舊版」只看 Upgrade table 的 UpgradeCode、版本與語言：
  *"compares the upgrade code, product version, and language in each row to products installed on the system"*
  （https://learn.microsoft.com/en-us/windows/win32/msi/findrelatedproducts-action ）。**產品名稱與 Manufacturer
  不參與比對**，所以改 `Package Name` 不影響升級；但 `Language`（1033）與 `Scope`（per-user）必須維持，
  否則找不到舊產品。
- `:66`：安裝資料夾 `INSTALLFOLDER Name="WhisperWriter-zhTW"`（在 `%LOCALAPPDATA%\Programs` 底下，per-user，
  **不是** Program Files）。
- `:68-69`：`UserDataFolder Name="WhisperWriter"` → `MODELSFOLDER`，完整版的模型是 `Permanent="yes"` 的元件
  （`:87-90`，沒有指定 Guid，由 WiX 依路徑產生）。
- `:94-102`：開始功能表捷徑元件，**固定 GUID** `d6fd36dc-…-52401c3e74a9`，捷徑名稱 `WhisperWriter zh-TW`，
  KeyPath 是 `HKCU\Software\WhisperWriter-zhTW\StartMenuShortcut`。
- 「已安裝的應用程式」顯示的名稱就是 `Package Name`；`ci.py installed_products()`（`packaging/windows/ci.py:684-710`）
  以 `MsiEnumRelatedProductsW(UPGRADE_CODE)` 列舉，不看名稱，只用 `f'({variant})' in name` 檢查變體（`:824`、`:903`）。

### updater（0.1.3 起每個已發佈版本都有）

0.1.0–0.1.2 沒有 `src/whisperwriter/updater.py`；0.1.3、0.1.4 是同一個 blob（`dd3fc2c5`）；0.2.0 已發佈。三者共同點：

- 一個寫死的 repo 常數（0.1.3–0.2.1 是舊的私有 repo，0.2.2 起改成 `updater.SOURCES`）；`GET /repos/{REPO}/releases?per_page=20`（`:401`）；
  下載走 API 的 `/repos/{REPO}/releases/assets/{id}`（`:427`），不是網頁的 `browser_download_url`。
- 重新導向（redirect）**自己跟隨**，最多 `MAX_REDIRECTS = 5` 次（`:73`、`:277-301`）；只有目標仍是
  `https://api.github.com` 時才保留 `Authorization`（`redirect_headers()`，`:244-254`）。
- 挑檔：`msi_asset_name(version, variant)` → `WhisperWriter-zhTW-{version}-{variant}.msi`（`:142-144`），
  在 `pick_update()` 裡以 `assets.get(...)` **精確**比對（`:192-196`）；缺 MSI 或缺 `SHA256SUMS.txt` 的 release
  直接略過（不是錯誤）。
  - 0.2.0 起一律抓 `app` 變體（rc.5 item 22）。
  - 0.1.3／0.1.4 抓**自己安裝的變體**（`q8_0` 或 `f16`）。
- **0.2.0 沒有「token 被拒就不帶 token 重試」**（`TOKEN_REJECTED` 是 #39，0.2.1 才有）。0.2.0 帶著內建的
  fine-grained token 發請求；token 一旦過期或被撤銷，0.2.0 會得到 401 而更新失敗。
  **(2026-12-08 決定) 舊的私有 repo 不改名、不轉公開當作更新來源**：已安裝的版本一直查舊的私有 repo，所以它要繼續有 release
  （由維護者手動上傳 app MSI 與 `SHA256SUMS.txt`），而內建 token 要撐到多數使用者升到 0.2.2 為止——別提早撤銷它（Q9）。
- helper（`helper_script()`，`:595-636`）：等舊 PID 結束 → `msiexec /i … /passive` → 把結果寫到
  `dirname(msi)\last-update.json`（也就是**舊版的** `updates_dir()`，`%LOCALAPPDATA%\WhisperWriter\updates`，`:334-338`）
  → `Start-Process <舊版自己的 sys.executable>`。log 寫到舊版的 `app_paths.log_dir()`。

### GitHub repo 改名後的重新導向（**(2026-12-08 決定) 不採用；保留作為「為什麼不靠轉址」的紀錄**）

原本的做法是把舊的私有 repo 改名、讓 GitHub 的 301 轉址替舊版 updater 兜底。2026-12-08 決定改成：舊的私有 repo 不改名，另建新的公開 repo
`iblislin/whisper-nib`，過渡期由維護者手動雙邊上架。理由：轉址的 Location 格式沒有官方文件、要靠改名前的預演才知道；舊版 updater 的 token
行為（0.2.0 沒有 #39）與轉址疊在一起不好驗；而且新 repo 要推的是 filter-repo 清理過的歷史，本來就不是舊的私有 repo 的延續。
**新方案不依賴任何轉址**：舊版 updater 查的仍是舊名稱，那個 repo 還在、release 還有人手動上傳，所以不需要預演 301。
下面三個項目與推論是改名方案的調查結果，只在「以後想改成改名」時才需要重新驗證。

- 網頁與 git：*"all existing information, with the exception of project site URLs, is automatically redirected to
  the new name"*；git clone/fetch/push 照常（https://docs.github.com/en/repositories/creating-and-managing-repositories/renaming-a-repository ）。
  同頁兩個例外：GitHub Pages 的專案網址不轉址；呼叫「放在改名 repo 裡的 action」不轉址（我們沒有被別人引用的 action）。
  同頁也警告：**不要再建立一個使用舊名稱的 repo，否則轉址會失效。**
- REST API：GitHub 2015 年的公告 *"To help API clients gracefully handle renamed repositories, the API now
  automatically redirects to the repository’s new location"*
  （https://developer.github.com/changes/2015-07-21-automatic-redirects-for-renamed-repositories ），預覽公告說會是
  *"either a 301 or 307 HTTP redirect"*，依請求種類而定（https://developer.github.com/changes/2015-04-17-preview-repository-redirects ）。
  目前的官方文件只寫通則：*"You should assume that any request may result in a redirection."*、
  *"A 301 status code indicates permanent redirection."*
  （https://docs.github.com/en/rest/using-the-rest-api/best-practices-for-using-the-rest-api ）。
- **查不到官方文件寫明的部分**：Location 的格式。第三方紀錄顯示 GET 得到 301，Location 是以數字 id 表示的
  `https://api.github.com/repositories/<id>/…`；go-github 的 issue 也記錄過「改名 repo 的下載會多一次轉址」。
  這些不是官方文件，所以**必須實測**（測試計畫條件 3）。

推論（待實測確認）：舊版 updater 對舊名稱的 `GET /repos/…/releases` 會先拿到一個**同一主機**
（`api.github.com`）的 301，`redirect_headers()` 保留 token 並跟過去；下載資產是「301（同主機，保留 token）→ 302
到簽章網址（別的主機，丟掉 token）」兩跳，在 5 次上限之內。token 本身不會因為走這兩跳而外流到別的主機，
這一點的邏輯已有測試（`tests/test_updater.py:291` `test_leaving_api_github_drops_authorization`、`:397`）。

### 單一執行個體（#5）

- Windows：`CreateMutexW("Local\\whisperwriter-<DOMAIN_user>")`，同一個名字也是 named pipe 名稱
  （`src/whisperwriter/correction_ipc.py:218`，`docs/single-instance-design.md` §5.2）。
- Linux：鎖與 socket 是 `<passwd home>/.config/WhisperWriter/whisperwriter-<uid>-<host tag>.{lock,sock}`
  （`src/whisperwriter/correction_ipc.py:32` `APP_DIR`、`:131`；路徑太長時 socket 改放 `/run/user/<uid>/whisperwriter-…sock`，`:137`）。
  **注意：這個路徑寫死在 `correction_ipc.APP_DIR`，不是由 `app_paths.user_data_dir()` 推導**，兩者目前剛好是同一個資料夾。
- 0.2.1 之前的舊 socket 名稱 `whisperwriter-<user>` 由 `legacy_socket_path()` 處理，「remove after 0.3.0」
  （`src/whisperwriter/correction_ipc.py:224-254`，`bin/whisper-correct:50-58`）。

新版要能偵測到正在執行的舊版，**唯一條件就是兩邊用同一個 mutex 名稱與同一個鎖檔路徑**。所以這三個名字
（mutex／pipe、鎖檔、socket）在 #44 一律不改，而且鎖檔路徑必須**跟資料夾的選擇脫鉤**（Q4 若改用新資料夾，鎖檔仍留在
`~/.config/WhisperWriter`）。

### 使用者資料夾

| 函式 | 目前的值 | 放什麼 |
|---|---|---|
| `app_paths.user_data_dir()`（`src/whisperwriter/app_paths.py:61-65`，`APP_DIR_NAME`＝`:31`） | `%APPDATA%\WhisperWriter`；沒有 `APPDATA` 時 `~/.config/WhisperWriter` | `config.yaml`、`whisperwriter.log`（`:34`）、`logs\`、`recordings\`（凍結版）、`load-times.json`（`:74`）、修正視窗位置（`src/whisperwriter/ui/correction_popup.py:121`） |
| `models.models_dir()`（`src/whisperwriter/models.py:90-98`） | `%LOCALAPPDATA%\WhisperWriter\models`；Linux 為 `user_data_dir()/models` | 下載的模型、完整版的永久元件模型 |
| `updater.updates_dir()`（`src/whisperwriter/updater.py:334-338`） | `%LOCALAPPDATA%\WhisperWriter\updates`；其他平台 `~/.cache/WhisperWriter/updates` | 下載中的 MSI、helper 的 `last-update.json` |
| `correction_ipc.APP_DIR`（`src/whisperwriter/correction_ipc.py:32`） | `~/.config/WhisperWriter` | Linux 的鎖與 socket |

這些資料夾名稱是**使用者看得到**的（README 與 release notes 叫使用者打開它、傳 `logs` 回來），但也是**舊版程式與舊版 helper
寫死的位置**（上一節）。

### Linux 原始碼版

- `bin/whisperwriter`：啟動腳本；`systemd/whisperwriter.service:21` 的 `ExecStart=%h/bin/whisperwriter`。
- 本機的安裝方式是 **symlink**：`~/bin/whisperwriter`、`~/bin/whisper-correct`、`~/bin/whisper-profile` 指向 repo 裡的檔案，
  `~/.config/systemd/user/whisperwriter.service` 也是指向 `systemd/whisperwriter.service` 的 symlink。
  **repo 裡的檔案一改名，這些 symlink 就斷了**，服務起不來、視窗管理員的 Meta+Q 綁定失效——就是 2026-12-07 socket
  位置變更時遇過的失敗形狀。
- `bin/whisper-review-web:58` 用正規表示式 `whisperwriter\[\d+\]` 解析 journal；這個 identifier 是 systemd 依
  `ExecStart` 的執行檔名稱產生的。`ExecStart` 改成 `whispernib` 而沒有固定 `SyslogIdentifier`，這個工具會安靜地找不到任何一行。
- `bin/whisper-profile:42-45`、`src/whisperwriter/evalset/score.py:353`、`bin/whisper-review-web:127` 以 unit 名稱 `whisperwriter.service` 呼叫 systemctl／journalctl。
- `bin/whisper-correct` 名稱裡**沒有**專案名稱，只有訊息文字（`:4`、`:12`、`:63`）提到 WhisperWriter。

## 清單：舊名稱在哪裡、新名稱、誰讀它、怎麼相容

「新名稱」欄以 Q1 的建議值 **WhisperNib**（不加 zh-TW）書寫；若 Q1 選擇保留 zh-TW，代換即可。

### A. 作業系統或舊版程式會讀的地方（行為會變）

| # | 位置 | 舊 | 新 | 誰讀它 | 相容做法 |
|---|---|---|---|---|---|
| A1 | `WhisperWriter.wxs:45` UpgradeCode | `ac4a2375-…` | **不變** | Windows Installer `FindRelatedProducts` | 永久不變；單元測試把它釘在歷史值，並與 `ci.py:681` `UPGRADE_CODE` 比對 |
| A2 | `WhisperWriter.wxs:42` `Package Name`（＝「已安裝的應用程式」名稱、`MsiGetProductInfo ProductName`） | `WhisperWriter zh-TW (<變體>)` | `WhisperNib (<變體>)` | 使用者；`ci.py` 只檢查 `(<變體>)` 子字串 | 直接改；升級不看名稱（見現況）。`ci.py:69` `APP_DISPLAY_PREFIX` 一起改 |
| A3 | `WhisperWriter.wxs:43` Manufacturer | `iblislin` | 不變 | ARP 的發行者欄 | 與專案名稱無關，不動 |
| A4 | `WhisperWriter.wxs:49`、`:52`、`:73` SummaryInformation／DowngradeErrorMessage／Feature Title | `WhisperWriter zh-TW …` | `WhisperNib …` | 使用者（安裝對話框、錯誤訊息） | 直接改，維持 ASCII（`:39` 的理由） |
| A5 | `WhisperWriter.wxs` 安裝資料夾 | `WhisperWriter-zhTW` | **(2026-12-08 決定)** `WhisperNib`；升級時舊資料夾只留 shim（Q3） | 舊版 helper 的 `Start-Process`、使用者釘選的工作列與「啟動」捷徑、Windows「圖形設定」裡依 exe 路徑記住的 GPU 偏好 | Q3 的 shim 接住舊路徑；GPU 偏好由新版首次啟動複製（`legacy_install.py`）；防毒／防火牆例外與工作列釘選無法搬（見 Q3 已知代價） |
| A6 | `whisperwriter.spec` exe 與 COLLECT 名稱 | `WhisperWriter.exe` | **(2026-12-08 決定)** `WhisperNib.exe`，加 Windows 版本資源（`packaging/windows/exe_version.py`：`FileDescription`／`ProductName` 寫 WhisperNib） | 同 A5；工作管理員顯示的名稱取自 `FileDescription` | 舊路徑由 shim 接住；版本資源要在 Windows 上確認工作管理員實際顯示（手動，Windows B） |
| A7 | `WhisperWriter.wxs` 捷徑元件 | 名稱 `WhisperWriter zh-TW`，GUID `d6fd36dc…`，KeyPath `HKCU\Software\WhisperWriter-zhTW` | 名稱 `WhisperNib`，**新 GUID** `0e6f2b8a…`，KeyPath `HKCU\Software\WhisperNib` | 開始功能表；Windows Installer 元件規則 | 依元件規則，內容改變的元件應換 GUID；在 `afterInstallValidate` 下舊產品先整個移除，舊捷徑與舊登錄機碼一起消失。CI 檢查：舊 `.lnk` 不存在、新 `.lnk` 存在、舊機碼不存在（`ci.py check_shortcuts()`） |
| A8 | `WhisperWriter.wxs` `UserDataFolder`（完整版模型的位置） | `%LOCALAPPDATA%\WhisperWriter\models` | **(2026-12-08 決定)** 與 app 同一規則（Q5） | 完整版 MSI；app 的 `resolve_model()` | 預設 `WhisperNib\models`；AppSearch 找到 `%LOCALAPPDATA%\WhisperWriter\models` 或 `\updates`（＝`app_paths.LOCAL_DATA_MARKERS`）時 `SetDirectory` 把 `MODELSFOLDER` 指到舊資料夾 |
| A9 | Release 資產檔名 `WhisperWriter-zhTW-<版本>-<變體>.msi`（`src/whisperwriter/updater.py` `msi_asset_name`、`ci.py legacy_msi_name`、workflow） | `WhisperWriter-zhTW-…` | `WhisperNib-<版本>-<變體>.msi`（`ci.py msi_name`） | **已安裝的 0.1.3／0.1.4／0.2.0／0.2.1 updater 以精確檔名查找** | Q6：每個改名後的 release **另以舊檔名上傳同一份 app-only MSI**（`ci.py legacy-app-copy`；同位元組、`SHA256SUMS.txt` 兩個名字都列，清單由 `ci.py release-assets` 產生），至少保留到 0.4.0；新版 updater 先找新檔名、找不到再找舊檔名。f16 MSI（只有 0.2.1 以下的版本會建）維持舊檔名，因為只有 rc.4 以前的 updater 要它 |
| A10 | `src/whisperwriter/updater.py` 的寫死 repo 常數 | 舊的私有 repo | **(2026-12-08 決定)** 0.2.2 起來源清單 `updater.SOURCES` 只有 `iblislin/whisper-nib`，`send_token=False`；常數移除（Q8） | 每個已發佈的 updater、`models.fetch_listing()` | 舊版永遠查舊的私有 repo（內建 token），**沒有轉址可依賴**：維護者在本機把每個 release 的 app MSI（舊檔名）與 `SHA256SUMS.txt` 手動上傳到舊的私有 repo，0.2.0／0.2.1 才更新得到 0.2.2。新版 updater 用**有順序的來源清單**，每項帶「是否送 token」（步驟 2 已實作）；0.2.2 的清單只有一項、不送 token，**任何請求（含資產與其轉址）都沒有 `Authorization`**（有測試），建置也不再內嵌 token（workflow、spec 與 selftest 都有檢查）。`models.fetch_listing()` 走同一份來源清單 |
| A11 | `src/whisperwriter/updater.py:52` `USER_AGENT` | `WhisperWriter-zhTW-updater` | `WhisperNib-updater` | GitHub API（只要求有 User-Agent） | 直接改；舊版繼續送舊字串，無影響 |
| A12 | `src/whisperwriter/updater.py:334-338` `updates_dir()`；`take_last_result()`（`:667`） | `%LOCALAPPDATA%\WhisperWriter\updates` | 依 Q4 的資料夾規則 | **舊版 helper 把 `last-update.json` 寫在舊資料夾** | 新版啟動時兩個資料夾的 `last-update.json` 都讀（讀完即刪），否則「已更新到 X」的通知會不見 |
| A13 | `src/whisperwriter/app_paths.py:31`、`:61-65` `user_data_dir()` | `%APPDATA%\WhisperWriter`、`~/.config/WhisperWriter` | Q4：全新電腦用 `WhisperNib`；已有舊資料夾就沿用舊的 | app 自己、舊版 helper 的 log 位置、使用者 | Q4：不搬移、不複製；單一函式決定，診斷頁顯示實際路徑與另一個候選是否存在 |
| A14 | `src/whisperwriter/models.py:90-98` `models_dir()` | `%LOCALAPPDATA%\WhisperWriter\models` | 依 Q4（`LOCALAPPDATA` 側獨立判斷） | `resolve_model()`、下載視窗、`preserve_bundled_model()`、`ci.py` | **#42 要求的單一入口**：新增 `models.model_dirs()` 回傳「目前使用的資料夾，接著另一個候選」；`resolve_model()`、`local_candidates()`、`is_installed()` 搜尋全部，下載與保全只寫入第一個 |
| A15 | `src/whisperwriter/correction_ipc.py:32`、`:131`、`:137`、`:218` 鎖、socket、mutex／pipe 名稱 | `whisperwriter-…` | **永久不變** | 正在執行的舊版、新版的 `single_instance.claim()`、`bin/whisper-correct` | 不改；加測試：Q4 選了新資料夾時，鎖檔路徑仍是 `~/.config/WhisperWriter/…` |
| A16 | `src/whisperwriter/app_paths.py:34` `whisperwriter.log` | `whisperwriter.log` | 不變 | `ci.py:353`、使用者（release notes 說它含轉寫文字、不用傳） | 檔名不改（只是資料夾裡的一個檔）；文件照實寫 |
| A17 | `bin/whisperwriter` | 檔名 | `bin/whispernib`（實際的腳本），`bin/whisperwriter` 改成 git symlink 指向它 | `~/bin/whisperwriter` symlink、`whisperwriter.service`、使用者的 `.xinitrc` | 舊名稱保留到 0.4.0（Q7）；兩個名字是同一個檔案，不會分岔 |
| A18 | `systemd/whisperwriter.service` | unit 名稱 | **(2026-12-08 決定) 這次就改名**：`systemd/whispernib.service`，`ExecStart=%h/bin/whispernib`，`SyslogIdentifier=whispernib` | `~/.config/systemd/user/` 的 symlink、`.xinitrc`、`whisper-profile`、`score.py`、`whisper-review-web`、`dictation_stats.py` | Q7：`tools/migrate-linux-names.sh`（預設只列出，`--apply` 才動手）重建 `~/bin` 與 unit 的連結、`daemon-reload`、原本 enable 的就 enable 新 unit，**只印出** `.xinitrc` 要改的行；讀 journal 的工具同時查兩個 unit 名稱 |
| A19 | `bin/whisper-correct` | 檔名不含專案名 | 不改名；訊息改 WhisperNib | 視窗管理員綁定 | 只改訊息文字 |
| A20 | `bin/whisper-review-web` journal 正規表示式 | `whisperwriter\[\d+\]` | 接受 `whisper(nib\|writer)` | 自己 | 新行的 identifier 是 `whispernib`（A18 固定），舊行是 `whisperwriter`，兩種都要讀 |
| A21 | `~/.config/whisperwriter/profile`（`bin/whisperwriter:26`、`bin/whisper-profile:15`）、`WHISPERWRITER_*` 環境變數（`src/whisperwriter/utils.py:29`、`src/whisperwriter/correction_ipc.py:26`、`:38-39`、`src/whisperwriter/debug_trace.py:45`）、`translations/whisperwriter_*.ts`（`src/whisperwriter/i18n.py:22`） | — | **不改** | 程式內部、iOS repo 的 `scripts/eval.py`（`WHISPERWRITER_PROFILE`） | 屬於內部識別字（#44 條件 5） |
| A22 | 原始碼壓縮檔 `<舊的私有 repo 名稱>-<版本>-src.zip`（workflow `:444`、`:454`，`src/whisperwriter/app_info.py:33`） | repo 名稱 | **(2026-12-08 決定)** 跟著新 repo 名稱 `whisper-nib`：`whisper-nib-<版本>-src.zip` | 使用者 | 0.2.2 起換（updater 改查新的公開 repo 的同一個版本）；過渡期的 release 由維護者手動兩邊都上架同一份 |
| A23 | 安裝資料夾內 `licenses\WhisperWriter-LICENSE.txt`／`-NOTICE.txt`（`ci.py:280-281`，`src/whisperwriter/app_info.py:130`） | `WhisperWriter-…` | `WhisperNib-…` | 同一個 build 的關於頁 | 同一個 build 裡一起改，沒有跨版本相容問題 |

### B. 顯示文字（不影響行為）

全部改成 WhisperNib；英文 source 字串改了，就要重跑 `tools/update_translations.py` 並逐條改 `translations/whisperwriter_zh_TW.ts`
（目前有 30 處提到 WhisperWriter）。

| # | 位置 | 現在 |
|---|---|---|
| B1 | `src/whisperwriter/app_info.py:20` `TITLE`（關於頁） | `WhisperWriter zh-TW` |
| B2 | `src/whisperwriter/ui/app_window.py:39` 主視窗標題 | `WhisperWriter` |
| B3 | `src/whisperwriter/tray.py:44-45` **與** `src/whisperwriter/main.py:652` 系統匣提示 | `WhisperWriter — <狀態>`（兩處各自組字串，改的時候兩處都要改；建議讓 `main.py` 改用 `tray.py` 的函式） |
| B4 | `src/whisperwriter/main.py:85`、`:90`、`:92` 系統匣通知標題與內容 | `WhisperWriter …` |
| B5 | `src/whisperwriter/main.py:112-122` 單一執行個體的兩個對話框 | 「WhisperWriter 已在執行但沒有回應」等 |
| B6 | `src/whisperwriter/ui/correction_popup.py:64` 修正視窗標題 | `WhisperWriter correction` |
| B7 | `src/whisperwriter/update_ui.py:34`、`:85` 更新對話框 | `WhisperWriter update`、`WhisperWriter downloads …` |
| B8 | `src/whisperwriter/diagnostics.py:265` 診斷頁標題 | `WhisperWriter diagnostics` |
| B9 | `src/whisperwriter/ui/status_page.py:55` 記憶體樹狀表的程式名稱 | `WhisperWriter` |
| B10 | `src/whisperwriter/whispercpp_backend.py:126`、`:128`、`:300` 通知標題、**顯示用的 log 路徑**、重新啟動提示 | `:128` 是寫死的 `%APPDATA%\WhisperWriter\logs`：Q4 之後必須改成由實際資料夾產生，否則新安裝者會被指到不存在的資料夾 |
| B11 | `src/whisperwriter/ui/settings_window.py:77`、`:85`，`src/whisperwriter/utils.py:36` | `…after WhisperWriter restarts`、`WhisperWriter was updated…`、`written by a newer WhisperWriter` |
| B12 | `src/whisperwriter/single_instance.py:281-298` log 訊息、`src/whisperwriter/correction_ipc.py:159-162` | log 文字 |
| B13 | `src/whisperwriter/selftest.py:281`、`src/whisperwriter/updater.py:710` argparse `prog` | CLI 說明（CI 用），改不改皆可，建議一起改 |
| B14 | `packaging/windows/notices.py:283`、`:308`、`:315-317` 第三方聲明標題與 logo 條目 | `WhisperWriter zh-TW: third-party notices`、`WhisperWriter logo` |
| B15 | `tools/make_windows_default_config.py:12`、`:65`、`:77` 預設設定檔的註解 | 註解裡的路徑與名稱；路徑依 Q4 寫成「新安裝在 …；從舊版升級沿用 …」 |
| B16 | workflow `:451` release 標題 | `WhisperWriter zh-TW <版本> (Windows)` |
| B17 | `packaging/windows/release-notes.md`（`:1`、`:3`、`:49-51`、`:65-71`、`:79`、`:91`、`:96-97`、`:109`、`:118-125`、`:134`） | 名稱、資料夾、檔名、開始功能表項目；加一段「改名說明」，至少保留到 0.4.0 |
| B18 | `README.md`（`:4`、`:8`、`:25`、`:30-36`、`:40`、`:44`、`:90`、`:131`、`:151`）、`README.en.md` 對應處 | 同上；`:161` 的上游致謝**保留** WhisperWriter |
| B19 | `docs/windows-msi.md`、`docs/NOTES-zh-TW.md`、`docs/debug-trace.md`、`docs/ui-theme.md`、`server/*.md`、`assets/logo/README.md` | 描述現況的文件改名；歷史紀錄（`docs/rc*-plan.md`、ledger、`docs/research/`）不改 |
| B20 | HF model card（`docs/models/`，#42 的兩個新 HF repo） | 專案名稱改 WhisperNib；模型名稱不變 |

### C. 刻意不改的地方

| 位置 | 理由 |
|---|---|
| 上游致謝：`src/whisperwriter/app_info.py:34`、`README.md:161`、`NOTICE`、`translations/…ts:21`、`:32` | 指的是上游 savbell/whisper-writer，正是改名的理由；sweep 測試要把它列為唯一允許的例外 |
| Python 類別與模組名稱（`WhisperWriterApp`，`src/whisperwriter/main.py:211` 等）、程式碼註解 | 內部識別字（#44 條件 5） |
| `tests/fixtures/config_win_v0.1.4.windows.yaml` | 已發佈版本的原樣 |
| `config.zh-TW*.yaml` 裡的路徑註解（`~/git/whisper-writer` 等） | 本機 repo 與 venv 路徑，不是產品名稱；本機資料夾不必改名 |
| shebang `…/venv/whisper-writer/bin/python`（`bin/whisper-correct:1` 等） | 同上 |
| `src/whisperwriter/semantic_qt/` 註解裡的 "WhisperWriter's own choice" | 註解；該套件預計獨立成函式庫，屆時另改 |

## 待使用者決定的問題（每題附建議）

1. **產品名稱要不要保留「zh-TW」？**（開始功能表、ARP、資產檔名）
   建議：**不保留，用 `WhisperNib`**；資產檔名 `WhisperNib-<版本>-<變體>.msi`。改名的目的之一就是不再像「WhisperWriter 的繁中版」；
   繁中是功能描述，放在 release notes 與 README 第一句即可。
   **(2026-12-08 決定)** 照建議：產品名稱 `WhisperNib`（「已安裝的應用程式」顯示 `WhisperNib (<變體>)`），開始功能表捷徑 `WhisperNib`，
   資產檔名 `WhisperNib-<版本>-<變體>.msi`。
2. **新名稱從哪個版本開始？** #44 掛在 0.2.1 milestone。
   建議：**放在 0.2.1 之後的下一個版本（0.2.2 或 0.3.0）**，讓 0.2.1 正式版先成為一個帶有 #39（token 被拒時不帶 token 重試）、
   而且**完全沿用舊名稱**的穩定版。原因：還停在 0.2.0 的人遇到 token 過期就收不到更新（見現況），能把他們先帶到 0.2.1
   就少一個風險（**(2026-12-08 決定)** 舊的私有 repo 不改名也不靠轉址，這個理由只剩 token 一項）；0.2.1 本身不需要任何改名相容碼。若一定要在 0.2.1 做，Q6 的雙檔名上傳一樣適用。
3. **安裝資料夾 `WhisperWriter-zhTW` 與 `WhisperWriter.exe` 要不要改名？**
   建議：**0.3.x 不改**，只靠 exe 的版本資源讓工作管理員顯示 WhisperNib。原因（依重要性）：
   (a) 0.2.0／0.2.1 的 helper 在更新後啟動的是舊 exe 路徑（`src/whisperwriter/updater.py:626`），改名後程式不會自己重新開啟，而且沒有任何訊息；
   (b) Windows「設定 → 顯示器 → 圖形」的 GPU 偏好、防毒白名單、使用者釘選的工作列與「啟動」資料夾捷徑都以 exe 路徑為鍵，改名會讓它們全部失效；
   (c) 這兩個名字在 per-user 的 `%LOCALAPPDATA%\Programs` 底下，一般使用者很少看到。
   若之後要改，作法是先發一個「橋接版」：舊名稱、但 helper 在 msiexec 後改從開始功能表捷徑或新路徑啟動；舊版 updater 只會被帶到橋接版
   （新檔名的 release 對它們不可見），橋接版再升到改名版。這需要兩次更新，所以不建議和 #44 綁在一起。

   **(2026-12-08 決定) 這次就改名，用 shim 接住舊路徑**（使用者提出的方案，取代上面的建議與橋接版）：

   - **新路徑**：`%LOCALAPPDATA%\Programs\WhisperNib\WhisperNib.exe`（`whisper.cpp\`、`_internal\` 等同在這個資料夾）。
   - **shim**：舊路徑 `%LOCALAPPDATA%\Programs\WhisperWriter-zhTW\WhisperWriter.exe` 放一個小程式，用**原樣的命令列參數**啟動新 exe
     後立刻結束。它不等待新程式（等待的話 shim 自己的檔案一直被開著，下一次升級就得換掉一個使用中的檔案），也**絕不碰單一執行個體的
     mutex／pipe**——新 exe 自己決定要成為 primary 還是叫醒已在執行的那一個。新 exe 不存在時跳出錯誤對話框並回傳 2。
     原始碼 `packaging/windows/shim/LegacyPathShim.cs`。
   - **使用者自己建的捷徑**（使用者提問，2026-12-08）：MSI 只建開始功能表捷徑，但使用者可能自己在桌面、工作列或「啟動」資料夾建了
     指向舊 `WhisperWriter.exe` 的捷徑，這些捷徑的**圖示取自它指向的 exe**。所以 shim 以 `/win32icon:assets/whispernib-logo.ico` 內嵌與
     app **相同的圖示、全部 8 種尺寸**（16、20、24、32、48、64、128、256）；**命令列參數與工作目錄都原樣傳給新 exe**（shim 不設定
     `WorkingDirectory`，新 exe 就在捷徑「開始位置」指定的目錄啟動）。檢查：`ci.py check-shim --icon` 讀 shim 的 PE 資源，
     要有 `RT_GROUP_ICON` 且尺寸與 `.ico` 完全相同，否則 CI 失敗；讀取器在 Linux 上以手工組成的 PE 做單元測試
     （`tests/test_windows_ci.py ShimIcon`），也對本機實際編譯出的 shim（通過）與不帶圖示的同一份程式（失敗）各跑過一次。
   - **什麼時候裝 shim**（`WhisperWriter.wxs` 的 `LegacyPathShim` 元件條件，三者任一成立）：
     1. `OLDNAMEPRODUCT`：FindRelatedProducts 以**同一個 UpgradeCode** 找到版本**低於 `FirstNibVersion`（0.2.2）**的產品——
        一個只偵測（`OnlyDetect="yes"`）的 Upgrade 列；版本上限是為了讓「全新安裝的 WhisperNib 之後再升級」不算舊版；
     2. `OLDINSTALLDIR`：舊資料夾 `Programs\WhisperWriter-zhTW` 存在（AppSearch `DirectorySearch`）；
     3. `SHIMMARKER`：`HKCU\Software\WhisperNib` 的 `LegacyPathShim` 值存在——這是 shim 元件自己寫的 KeyPath，所以**裝過 shim 的
        電腦每次升級都保留 shim**，即使舊產品早已不在。
     全新安裝三者皆不成立：沒有 shim、不會建立舊資料夾、沒有標記。解除安裝會連同 shim、標記與舊資料夾一起移除（`RemoveFolder`）。
     條件寫成純 OR，`tests/test_windows_ci.py RenameWix` 以一個只認得這種形狀的評估器逐一驗證（含「只有 `WIX_UPGRADE_DETECTED`
     不算」），並做過突變測試。
   - **GPU 偏好**：Windows「設定 → 顯示器 → 圖形」以 exe 完整路徑為鍵，存在
     `HKCU\Software\Microsoft\DirectX\UserGpuPreferences`。新版每次啟動（凍結版、Windows、非 `--replay`，在單一執行個體 claim 之後）
     由 `src/whisperwriter/legacy_install.py` 把**舊 `WhisperWriter.exe` 與舊 `whisper.cpp\whisper-server.exe`** 的值複製給對應的新路徑：
     **新路徑已有值就不覆蓋、舊值永不刪除、同一個舊值只複製一次**（複製過的記在 `HKCU\Software\WhisperNib\App` 的
     `GpuPreferencesCopied`，使用者之後刪掉新路徑的設定，下次啟動不會又冒出來）。比對路徑不分大小寫。
   - **已知代價**（使用者已接受）：防毒軟體與 Windows 防火牆以 exe 路徑記的例外不會跟過來（第一次執行新 exe 可能再問一次）；
     釘選在工作列的舊捷徑指向 shim，點下去會啟動新程式，但新程式的視窗在工作列上是**另一個按鈕**（不同 exe 路徑，Windows 不會把它們合併），
     使用者要自己重新釘選一次；「啟動」資料夾裡的舊捷徑同樣經由 shim 照常啟動。
   - **shim 的實作選擇**：C#（C# 5 語法），在 Windows runner 上用 .NET Framework 4 內建的
     `%WINDIR%\Microsoft.NET\Framework64\v4.0.30319\csc.exe` 編譯（`windows-msi.yml`「Build the rename shim」）。理由：
     (a) 不需要新的工具鏈——csc.exe 隨 .NET Framework 安裝在每個 Windows 映像上，不用 SDK、不用 NuGet、不用設定 MSVC 環境；
     (b) 檔案小：本機用 Roslyn 以 `-langversion:5` 編譯同一份原始碼得到 **126,464 bytes，其中 119,980 是內嵌的圖示**
     （程式本身約 6 KB；CI 的實際大小由 `ci.py check-shim` 印出並設上限 512 KiB）；
     (c) 執行環境：.NET Framework 4.x 是 Windows 10／11 內建元件，不必另外安裝。
     比較過的替代方案：PyInstaller onefile 會是數 MB、每次啟動先解壓、也比較常被防毒誤判；C/C++ stub 需要在 runner 上設定 MSVC 環境
     （`vcvars`），多一段 CI 設定。shim 帶 `AssemblyFileVersion`，對 Windows Installer 是「有版本的檔案」，一定會取代舊版留下的
     無版本 `WhisperWriter.exe`。
4. **使用者資料夾：沿用、搬移，還是兩邊都讀？**
   建議：**沿用，不搬移**。規則寫在單一函式（`app_paths.user_data_dir()`，`LOCALAPPDATA` 側另一個函式）：
   - 舊資料夾存在而且有內容（`config.yaml`、`recordings\`、`logs\` 任一）→ 用舊資料夾；
   - 否則 → 用 `WhisperNib`；
   - 兩個都存在 → 用舊資料夾，log 記一行，診斷頁列出兩個路徑；**兩邊都不寫入另一邊、不刪任何東西**。

   理由：搬移要處理執行中的舊版（Linux 原始碼更新時舊程式還在跑、修正視窗與 log 正開著檔案）、OneDrive 重新導向的 AppData、
   0.4 GB 的錄音、搬到一半斷電；而舊版 helper 本來就會把 log 與 `last-update.json` 寫回舊資料夾。「沿用」在任何順序下都可重複、
   不會覆蓋新資料，正好滿足條件 2。代價是升級者看到的資料夾仍叫 WhisperWriter——README 寫明「從舊版升級的電腦沿用原資料夾」，
   診斷頁與「開啟記錄資料夾」顯示的是實際路徑。以後若想統一，可做成使用者按的「搬到新資料夾」按鈕，不自動做。
5. **完整版 MSI 的模型放哪個資料夾？**
   建議：**MSI 也用 Q4 的規則**：WiX 以 AppSearch（`DirectorySearch`）找 `%LOCALAPPDATA%\WhisperWriter\models`，找到就用
   `SetDirectory` 把 `MODELSFOLDER` 指過去，否則用 `WhisperNib\models`。如此 app 與 MSI 永遠看同一個資料夾，不會出現兩份 0.8 GB。
   這需要 Windows CI 驗證（升級臂與全新安裝臂）。若 WiX 做法在 CI 上不穩，退路是 `UserDataFolder` 維持 `WhisperWriter`（新安裝者會看到舊名資料夾，
   但 `model_dirs()` 單一入口仍然正確）。
   **(2026-12-08 決定)** 照建議，已實作：`UserDataFolder` 的預設名稱是 `WhisperNib`；AppSearch 找到 `%LOCALAPPDATA%\WhisperWriter\models`
   **或** `\updates`（與 `app_paths.LOCAL_DATA_MARKERS` 相同，單元測試釘住兩邊一致）時，`SetDirectory` 把 `MODELSFOLDER` 指到
   `%LOCALAPPDATA%\WhisperWriter\models\`。**尚未在 Windows CI 上跑過**；`legacy-upgrade-test` 檢查升級臂的新完整版模型落在舊資料夾、
   沒有出現在 `WhisperNib\models`，全新安裝臂落在 `WhisperNib\models`。若 CI 證明不可靠才退回維持舊名稱。
6. **改名後的 release 要不要用舊檔名再上傳一次 app-only MSI？**
   建議：**要，保留到 0.4.0**。只上傳 app-only（約 80 MB，`win-v0.2.0` 的 `WhisperWriter-zhTW-0.2.0-app.msi` 是 79,510,346 bytes），
   同一份位元組、`SHA256SUMS.txt` 兩個檔名都列。0.2.0／0.2.1 的 updater 因此照常找到新版；新版的 helper 路徑不變（Q3），所以整個更新流程與今天相同。
   完整版 q8_0 不重複上傳：0.1.3／0.1.4 的 q8_0 安裝會先被帶到最後一個舊檔名的 q8_0 版本（0.2.0），再由 0.2.0 的 updater 走 app-only 的路——
   這條兩跳路徑今天就存在（0.1.x 的 f16 也是這樣過來的）。
   替代方案「不重複上傳、靠橋接版」可行（`pick_update()` 會略過沒有舊檔名的 release，等於自動停在最後一個舊名版本），但要求那個版本是穩定版並多一次更新；不建議。
7. **Linux 的 `bin/whisperwriter`、`whisperwriter.service` 舊名保留多久？**
   建議：`bin/whispernib` 成為實際腳本、`bin/whisperwriter` 是 git symlink（保留到 0.4.0）；**unit 在 0.3.x 不改名**，只改 `Description=` 並固定
   `SyslogIdentifier=whisperwriter`。到 0.4.0 再一次做 unit 改名，附一支 `tools/migrate-linux-names.sh`（重建 `~/bin` 與
   `~/.config/systemd/user` 的 symlink、`daemon-reload`、提示改 `.xinitrc`），由使用者自己執行。理由：本機的 unit 是指向 repo 檔案的 symlink，
   repo 端一改名就斷，而 `.xinitrc` 是使用者的 dotfile，程式不該去改。
   **(2026-12-08 決定) unit 這次就改名**（不等 0.4.0）：
   - `systemd/whispernib.service`（`ExecStart=%h/bin/whispernib`）；`SyslogIdentifier=whispernib`。選 `whispernib` 而不是沿用
     `whisperwriter`：新行用新名字，舊行仍是 `whisperwriter[pid]`，`whisper-review-web` 的正規表示式兩種都接受，
     `whisper-review-web` 與 `tools/dictation_stats.py` 都以 `-u whispernib.service -u whisperwriter.service` 讀 journal，所以改名前的紀錄不會消失。
   - 其他 unit 的 `Documentation=file:///home/…` 拿掉，改成註解指出 repo 裡的文件（不能寫死某個人的家目錄，#43）。
   - `bin/whispernib` 是實際的腳本，`bin/whisperwriter` 是指向它的 git symlink（保留到 0.4.0）。
   - `tools/migrate-linux-names.sh`：**預設只列出要做的事**，`--apply` 才動手；只處理「之前由這個 repo 安裝的」東西（指向 repo 的
     `~/bin/whisperwriter` 連結改指 `bin/whispernib` 並加上 `~/bin/whispernib`；以 `systemctl --user link` 連結的舊 unit 先 `disable`、
     移除殘留的連結，再 `link` 新 unit、`daemon-reload`，舊 unit 原本有 enable 才 `enable` 新的）；不是它裝的（一般檔案、指到別處的連結）
     一律不動並列出；`~/.xinitrc`、`~/.xprofile`、`~/.xsession` 裡提到 whisperwriter 的行**只印出**建議的新寫法，永不修改；
     不啟動、不停止任何服務，舊 unit 還在跑時印出要執行的指令。可重複執行：第二次 `--apply` 什麼都不改。
     測試在暫存的假 HOME 與假的 `systemctl` 上跑（`tests/test_migrate_linux_names.py`），沒有在本機實際執行過。
8. **新的 GitHub repo 名稱？** ~~建議：`iblislin/whispernib`，舊的私有 repo 改名~~ **(2026-12-08 決定)** `iblislin/whisper-nib`
   （dash 風格；顯示名稱維持 CamelCase 的 WhisperNib；已建立、空的 private repo，名稱已保留）。**不是改名，是新建**：
   舊的私有 repo 保持原名繼續上架 release，新 repo 推入 filter-repo 清理過的完整歷史；**(2026-12-08 決定) 推上去就是 public，不經過 private 階段**；
   **不依賴 GitHub 的 301 轉址**，所以舊名稱是否被重建不再影響更新（原本「永遠不要再建同名 repo」的限制隨之失效，但沒有理由去建）。
   Python 的發行／專案名稱用 `whisper-nib`；import 套件名稱不能有 dash，改名時再決定（建議 `whisper_nib`，目前 `src/whisperwriter` 不動）。
9. **內建的 update token 在轉公開之後怎麼處理？**
   建議：**不要撤銷，讓它自然到期**，並在 release notes 提醒 0.2.0 使用者先更新到 0.2.1。0.2.0 沒有 #39 的不帶 token 重試，
   token 一失效它就再也收不到更新；token 只有 Contents: read，公開之後也沒有它能讀而別人讀不到的東西。到期日請使用者確認（我無法也不該讀 token 本身）。
   此題與 #39 相關，最後由 #39 定案。
   **(2026-12-08 決定) 補充**：舊的私有 repo 不轉成更新來源的終點，已安裝的版本一直靠這個 token 查舊的私有 repo，所以雙邊上架期間它必須有效；
   新版 updater 查新的公開 repo 時**不送 token**（`updater.SOURCES` 的 `send_token=False`），因此新版不受它過期的影響。
   **(2026-12-08 決定) 再補充**：0.2.2 起的建置**不內嵌任何 token**（workflow 不再讀 `WW_UPDATE_TOKEN`、PyInstaller spec 不收 `update-token`、selftest 斷言 `update_token: absent`）。
   已安裝的 0.2.0／0.2.1 繼續用它們內建的 token 查舊的私有 repo，**等多數使用者升級到 0.2.2 之後才撤銷該 token**（撤銷之前先看更新是否已完成）。
10. **單一執行個體的名稱以後要不要也換成 whispernib？** 建議：**永遠不換**。它們不出現在任何介面上，換名的唯一效果是新舊版互相看不見
    （兩個系統匣圖示、兩份模型、每句話打兩次）。

## 步驟順序

每一步單獨合併後，任何已安裝版本都不會壞。

1. **0.2.1 正式版照舊名稱發佈**（Q2）。若 #42 尚未發佈，這一版一起帶上。
2. **只加相容碼、不改任何顯示名稱**（不需要遠端動作）：
   - `app_paths` 與 `LOCALAPPDATA` 側的資料夾規則函式（Q4），此時新名稱常數先設成與舊名稱相同，行為與今天一致；
   - `models.model_dirs()` 單一入口（A14），`resolve_model()`、`local_candidates()`、`is_installed()` 改走它；
   - `take_last_result()` 讀兩個資料夾（A12）；
   - `pick_update()` 接受新、舊兩種資產檔名（新檔名優先）；
   - 鎖檔路徑與資料夾選擇脫鉤的測試（A15）；
   - **(2026-12-08 決定) updater 的來源清單**：`updater.SOURCES`（每項 `(repo, send_token)`）；步驟 2 時只有舊的私有 repo 且送 token，
     **0.2.2 起只有 `(iblislin/whisper-nib, 不送 token)`**，不送 token 的來源絕不會收到 `Authorization`（A10）。
   - 實作狀態（分支 `rename-compat-044`）：`app_paths.app_dir_candidates()`／`user_data_dir()`／`local_data_dir_candidates()`、
     `models.model_dirs()`、`updater.updates_dirs()`／`take_last_result()`、`updater.SOURCES`；`pick_update()` 的雙檔名在 #48 就已有。
     `NEW_APP_DIR_NAME` 先等於舊名稱，所以今天的行為不變，步驟 3 才翻成 `WhisperNib`。
3. **切換名稱**（同一個 PR 系列，新 repo 尚未公開，updater 仍只查舊的私有 repo）：
   - 新名稱常數改成 WhisperNib；WiX 的名稱、捷徑新 GUID 與新登錄機碼、`MODELSFOLDER` 規則（Q5）、exe 版本資源；
   - **(2026-12-08 決定)** 安裝路徑 `Programs\WhisperNib\WhisperNib.exe`、舊路徑的 shim 與其偵測條件、GPU 偏好複製（Q3）；
   - workflow 產生新檔名的 MSI，另外以舊檔名上傳 app-only MSI（Q6），`SHA256SUMS.txt` 兩者都列；
   - `ci.py` 的 `APP_DISPLAY_PREFIX`、捷徑檢查、`legacy-upgrade-test` 擴充（測試計畫條件 1、2）；
   - Linux：`bin/whispernib` ＋ `bin/whisperwriter` symlink、**(2026-12-08 決定)** unit 改名 `whispernib.service`（`SyslogIdentifier=whispernib`）、
     `tools/migrate-linux-names.sh`、`whisper-review-web` 正規表示式。
   - 實作狀態（分支 `rename-switch-044`）：以上全部完成，Linux 單元測試與突變測試通過；**Windows 端（WiX 編譯、shim 編譯、升級與
     全新安裝的實際行為）只由 Windows CI 的步驟驗證，尚未跑過**。手動從 Windows CI 觸發時版本要 ≥ 0.2.1（例如 `0.2.2-rc.1`），
     `legacy-upgrade-test` 才會執行。
4. **顯示文字與文件**：B 類全部、翻譯、README、release notes 的改名說明。
   - 實作狀態（分支 `rename-text-044`）：B1–B18 與 A11、A23 完成；B19 的現況文件（`docs/windows-msi.md`、`docs/models.md`、`docs/debug-trace.md`、`docs/whispercpp-backend.md`、
     `docs/ui-theme.md`、`server/*.md`、`assets/logo/`）已改名，歷史紀錄不改；B20 的 model card 沒有提到舊名稱，不用動。系統匣提示集中在 `tray.message_tooltip()`（B3 的兩處
     字串合併）；B10 的 GPU 失敗通知顯示的是 `app_paths.log_dir()` 實際使用的資料夾（Windows 縮寫成 `%APPDATA%\…`），不再寫死。`tests/test_product_name.py`
     掃描原始碼字串與翻譯目錄（舊名稱只能出現在列出理由的識別字、舊路徑與上游致謝）並檢查 README／release notes。
     **使用者本機要跟著改的一件事**：修正視窗的標題從 `WhisperWriter correction` 變成 `WhisperNib correction`，視窗管理員（awesome 的 `rc.lua`）若有依標題比對的備用規則，要改成新標題；
     視窗本身是固定大小的 Dialog，不靠這條規則也會浮動。
5. **發佈第一個 WhisperNib 版本（0.2.2）**：**(2026-12-08 決定) 從新的公開 repo 的 CI 發佈**，維護者再手動把 app MSI（舊檔名）與 `SHA256SUMS.txt` 上傳到舊的私有 repo；在 Windows B 做手動檢查（條件 1、2 的手動項目）。
6. **新的公開 repo 與雙邊上架**（使用者執行）。**(2026-12-08 決定) 不改名、不預演 301 轉址；新 repo 推上去就是 public**；順序如下，前一項完成才做下一項：
   1. #43 的全部驗證（0 筆、字型例外、目前版本殘留）完成並經使用者確認；
   2. 把 filter-repo 清理過的歷史推進 `iblislin/whisper-nib`（它本來是空的 private repo，改為 public 後才推；之前不推任何內容）；
   3. 從新 repo 的 CI 發佈 0.2.2（新 repo **不需要任何 secret**；updater 不帶 token、建置不內嵌 token）；
   4. **維護者在本機手動雙邊上架**：用 `gh release upload` 把 app MSI（舊檔名）與 `SHA256SUMS.txt` 上傳到舊的私有 repo 的同一個 tag——**不放在 CI**，因為公開的 workflow 會洩漏舊的私有 repo 的名稱；
   5. 驗證：Windows CI 以 `workflow_dispatch` 下載 `win-v0.2.0` 與 0.2.1 的 MSI、安裝、執行 `--update-check`，確認回報看得到 0.2.2（舊版仍查舊的私有 repo，這一步證明手動上架沒有弄壞舊版）。
   舊的私有 repo 在過渡期結束（0.4.0）之前一直有 release；它的內建 token 在多數使用者升到 0.2.2 之後才撤銷（Q9）。
7. **0.4.0**：移除 Linux 舊名 symlink（`bin/whisperwriter`；unit 已在步驟 3 改名，**(2026-12-08 決定)**）、停止上傳舊檔名的 app-only MSI（Q6）。
   資料夾規則、單一執行個體名稱與舊路徑的 shim（它不佔資源，而且釘選的捷徑還可能用到）**永久保留**。

## 測試計畫（依驗收條件）

標記：〔單元〕＝Linux 上的 `tests/`；〔Win CI〕＝`.github/workflows/windows-msi.yml` 的 Windows runner；〔Windows B〕＝實機手動檢查。

### 條件 1：MSI 是升級、不是裝兩份；捷徑與解除安裝項目改名、舊捷徑不殘留

- 〔單元〕解析 `WhisperWriter.wxs`：UpgradeCode 等於歷史值 `ac4a2375-0075-4f29-9fc8-4fe2bb8cbf66` 且等於 `ci.py UPGRADE_CODE`；
  `Scope="perUser"`、`Language="1033"`；`MajorUpgrade` 沒有 `Schedule` 或為 `afterInstallValidate`（0.4.0 起是 `afterInstallInitialize`，舊版一樣先完整移除，見 `docs/windows-msi.md`）；捷徑元件的 GUID **不等於** `d6fd36dc…`；
  `Package Name` 含 WhisperNib 且不含 WhisperWriter。
- 〔Win CI〕擴充 `legacy-upgrade-test`（`ci.py:907-983`，0.2.1 起才會執行）：
  - 安裝 `win-v0.2.0` 完整版 → 新版 app-only MSI → `installed_products()` **恰好一個**，`ProductName` 是 `WhisperNib (app)`；
  - 舊捷徑 `WhisperWriter zh-TW.lnk` 不存在、新捷徑存在；`HKCU\Software\WhisperWriter-zhTW` 不存在；
  - **(2026-12-08 決定，已實作)** Q3：升級後 `Programs\WhisperNib\WhisperNib.exe` 存在；舊路徑只剩 shim（小於 512 KiB、資料夾裡沒有別的檔案）
    且 `HKCU\Software\WhisperNib LegacyPathShim`＝1；**從舊路徑啟動，selftest 報告的 `executable` 是新 exe**；事先放的 GPU 偏好：舊 exe 的值
    複製到新 exe、新 whisper-server 原有的值沒被覆蓋、舊值都還在；再裝完整版時 shim 仍在；解除安裝後 shim、舊資料夾與標記都不在。
    全新安裝臂（`install-test --fresh`）：沒有舊資料夾、沒有標記；每次 `uninstall-test` 也檢查同一件事；
  - 再加一臂：從 `win-v0.1.4` 的 q8_0 MSI 升級（per-user、同一個 UpgradeCode，驗證「更早的版本」）——**尚未實作**；
  - 安裝 log 沒有 Windows Installer 錯誤（`msiexec()` 已檢查結束碼）。
- 〔Windows B〕開始功能表搜尋「WhisperNib」找得到、找不到舊項目；「已安裝的應用程式」只有一筆且圖示正確；工作管理員顯示 WhisperNib（版本資源）；
  事先釘選在工作列的舊捷徑仍可開啟程式（Q3 不改 exe 路徑的直接證據）。

### 條件 2：使用者資料沿用，不遺失、可重複、不覆蓋

- 〔單元〕資料夾規則（以 `environ` 與暫存目錄注入）：
  - 兩邊都沒有 → 新名稱；只有舊的且有 `config.yaml` → 舊的；兩邊都有 → 舊的，並回報「另一個也存在」；
  - 連續呼叫結果相同；整個判斷過程**沒有建立、搬移、刪除任何檔案**（以 spy 包住 `os.makedirs`、`shutil.move`、`os.remove`、`open`，並附一個控制組證明 spy 抓得到）；
  - `APPDATA` 與 `LOCALAPPDATA` 兩側獨立判斷。
- 〔單元〕`model_dirs()`：舊資料夾裡的 `ggml-*.bin` 被 `resolve_model()` 找到（`models_dir` 來源）；兩邊都有時取最新的；下載視窗的「已下載」判斷看兩邊；
  下載與 `preserve_bundled_model()` 只寫入第一個。
- 〔單元〕`take_last_result()`：只有舊資料夾有 `last-update.json` 時讀得到並刪掉；兩邊都有時兩個都讀、以較新的回報。
- 〔單元〕**鎖檔與資料夾脫鉤**：在資料夾規則選了新名稱的情況下，`single_instance` 的鎖檔與 socket 路徑仍是 `~/.config/WhisperWriter/whisperwriter-<uid>-<tag>.*`；
  Windows 的 mutex／pipe 名稱仍是 `whisperwriter-<user>`（以假的 kernel32／secur32 測）。
- 〔單元〕一個「舊版持有鎖」的行程測試：用舊路徑的鎖起一個 primary，新程式的 `claim()` 回報 `WOKE`／`NOT_RESPONDING`，絕不成為第二個 primary。
- 〔Win CI〕`legacy-upgrade-test` 在安裝 0.2.0 後，於 `%APPDATA%\WhisperWriter` 放一個 `config.yaml` 標記與一個錄音標記檔；升級後 selftest 報告的資料夾是舊路徑、
  兩個標記都在、沒有建立 `%APPDATA%\WhisperNib`。全新安裝臂（`--fresh`）：資料夾是 `WhisperNib`、沒有建立舊資料夾（Linux 的鎖檔資料夾不在 Windows 上）。
- 〔Win CI〕Q5：升級臂裡新完整版的模型落在 `%LOCALAPPDATA%\WhisperWriter\models`；全新臂落在 `WhisperNib\models`。
- 〔Windows B〕用真實的 0.2.0 安裝（有設定、錄音、修正紀錄）走一次程式內更新：設定與錄音都在、修正視窗列得出舊錄音、「開啟記錄資料夾」開的是舊資料夾。

### 條件 3：舊版 updater 找得到新版；雙邊上架（**(2026-12-08 決定) 不再有 repo 改名後的轉址**）

- 〔單元〕以錄下的 release JSON 當 fixture，新 release 同時有 `WhisperNib-X-app.msi` 與 `WhisperWriter-zhTW-X-app.msi`：
  - **用已發佈的舊程式碼**跑 `pick_update()`：測試以 `git show win-v0.2.0:src/whisperwriter/updater.py`（以及 `win-v0.1.4`）載入成模組（只呼叫純函式），斷言選到新版本與舊檔名的資產；
  - 拿掉舊檔名資產時，舊程式碼回傳 `None`（證明舊檔名是必要的，這是 Q6 的回歸測試）；
  - 新程式碼優先選新檔名，只有舊檔名時也選得到。
- ~~〔單元〕`open_url()` 模擬 repo 改名後的 301 轉址~~ **(2026-12-08 決定) 取消**：不改名，沒有轉址要測。換成〔單元〕來源清單
  （`updater.SOURCES`）：不送 token 的來源任何請求（含資產與其轉址）都沒有 `Authorization`、401 不重試；第一個能回答的來源勝出、資產從它下載；
  全部失敗時丟第一個來源的錯。已在 `tests/test_updater.py` 的 `ReleaseSources`（步驟 2）。
- 〔單元〕`SHA256SUMS.txt` 列兩個檔名、同一個 digest 時，兩種檔名都通過 `verify_sha256()`。
- 〔單元〕workflow 檢查：`ci.py` 產生的上傳清單含舊檔名 app-only MSI，且其 sha256 與新檔名相同（避免有人只改了一邊）。
- ~~〔預演〕改名前用一次性公開 repo 實測 301 的 Location 格式與跳數~~ **(2026-12-08 決定) 取消**（不依賴轉址）。
- 〔Win CI，雙邊上架後〕`workflow_dispatch` 一個 job：安裝 `win-v0.2.0` 與 0.2.1，各執行 `--update-check --report`，報告的 `win_tags` 包含新版、`result` 為 `update available`；
  另加一個檢查：同一個 tag 在新舊兩個 repo 的 `SHA256SUMS.txt` 內容相同（維護者手動上傳的那一份）。
- 〔Windows B〕真實的 0.2.0（或 0.2.1）安裝走一次完整的程式內更新：下載、安裝、**程式自己重新開啟**、跳出「已更新到 X」（這一步同時驗證 Q3 與 A12）。

### 條件 4：Linux 舊名稱繼續可用

- 〔單元〕`git ls-files -s bin/whisperwriter` 的 mode 是 `120000` 並指向 `whispernib`；以暫存 `HOME` 執行 `bin/whisperwriter --help` 類的無害參數，確認走到同一個腳本。
- 〔單元〕~~`systemd-analyze --user verify systemd/whisperwriter.service` 通過，且檔案含 `SyslogIdentifier=whisperwriter`~~
  **(2026-12-08 決定)** `systemd/whispernib.service` 含 `ExecStart=%h/bin/whispernib` 與 `SyslogIdentifier=whispernib`；沒有 unit 含 `/home/`；
  `tools/migrate-linux-names.sh` 在假 HOME 上：預設不改任何東西、`--apply` 的結果、第二次執行不變、不是它裝的東西不動、`.xinitrc` 不被修改
  （`tests/test_migrate_linux_names.py`）。`systemd-analyze --user verify` 已手動跑過：只回報 `~/bin/whispernib` 尚不存在（遷移腳本還沒在本機執行）。
- 〔單元〕`whisper-review-web` 的正規表示式對 `whisperwriter[123]:` 與 `whispernib[123]:` 兩種行都能解析。
- 〔單元〕`bin/whisper-correct` 與 app 用同一個 `ipc_name()`（已有）；訊息文字是新名稱。
- 〔手動，本機〕**(2026-12-08 決定)** `git pull` 後先跑 `tools/migrate-linux-names.sh`（看清單）再 `--apply`，照印出的提示改 `.xinitrc`，
  然後 `systemctl --user stop whisperwriter.service && systemctl --user start whispernib.service`：Meta+Q 叫得出修正視窗、
  `journalctl --user -u whispernib.service` 有輸出、`whisper-review-web` 同時看得到改名前後的紀錄。

### 條件 5：介面、翻譯、About、README、model card 改名；內部識別字不改

- 〔單元〕sweep 測試：所有使用者看得到的字串（`translate()`／`QT_TRANSLATE_NOOP` 的 source、`WINDOW_TITLE`、`TITLE`、`APP_NAME`、`NOTICE_TITLE`、系統匣提示）
  **含 WhisperNib 的有 N 處**（正向斷言），含 WhisperWriter 的只有上游致謝那一條（白名單）。
- 〔單元〕`tools/update_translations.py --check` 通過；`.ts` 裡新 source 都有翻譯（`tests/test_i18n_coverage.py`）。
- 〔單元〕`src/whisperwriter/whispercpp_backend.py` 顯示的 log 路徑等於實際的 `app_paths.log_dir()`，不是寫死的字串（B10）。
- 〔單元〕設定鍵、`WHISPERWRITER_*` 環境變數名稱、翻譯目錄檔名與改名前相同（以清單釘住）；`tests/fixtures/config_win_v0.1.4.windows.yaml` 照常載入。

### 條件 6：每一項都有測試；新 repo 與雙邊上架最後做

- 流程檢查：**(2026-12-08 決定)** 0.2.2 起 `updater.SOURCES` 只有新的公開 repo、不送 token（單元測試釘住：`test_the_only_source_is_the_new_public_repository_without_a_token`；
  `test_the_default_updater_sends_no_authorization_even_when_given_a_token`；`test_the_build_ships_no_token_file`、`test_workflow_has_no_update_token_anywhere`）。
- 本節的〔Windows B〕項目在第一個 WhisperNib 版本發佈前完成，結果記在該版本的 CHANGELOG。

## 與其他 issue 的交互

- **#42**：程式碼部分已在 `main`（`src/whisperwriter/models.py` 的 `LEGACY_FILES`，`ci.py legacy-upgrade-test`）。#42 只動檔名、#44 只動資料夾與顯示名稱；
  #44 依 #42 的建議補上「模型可能在哪些資料夾」的單一入口（A14）。新 models release 的 tag 不含專案名稱，#44 不用動。
- **#5（單一執行個體）**：名稱永久不變（A15、Q10）。0.2.1 以前的舊 socket 名稱仍照 `correction_ipc.legacy_socket_path()` 的「0.3.0 後移除」計畫，與 #44 無關。
- **#39（token 被拒時重試）**：決定 0.2.0 使用者在 token 過期後能不能繼續更新（Q9）。**(2026-12-08 決定)** 舊的私有 repo 不轉成終點，所以這只影響停在 0.2.0 的人。
- **iOS repo**：另開 issue；bundle id 不變。它以 `WHISPERWRITER_PROFILE` 匯入桌面版程式碼，這個環境變數不改（A21），所以不受影響。
- **轉公開前的清理**（#43，另一個工作項目）：與步驟 6 同時進行，本文不涵蓋。2026-12-08 已先處理的兩項：`bin/whisper-*` 的家目錄 shebang 改成 `#!/bin/sh` 加上
  `$WHISPERWRITER_PYTHON` 的啟動行（`docs/dev-setup.md`）、`bin/whisper-review-web` 的 Claude Code 紀錄路徑可用 `WHISPER_REVIEW_HISTORY` 設定且為選用、
  `server/DESIGN-deploy.md` 不再引用私人的規則檔。

## 一個疑慮

0.2.0／0.2.1 的 helper 在 `Start-Process` 失敗時沒有任何回報管道（結果檔只記 msiexec 的結束碼），所以「升級後程式沒有重新開啟」這種失敗**在 CI 裡也看不到**，
只能靠 Windows B 的手動檢查。這是 Q3 傾向保守的原因，也建議另開一個 issue，讓新版的 helper 在啟動失敗時把錯誤寫進 `updater.log`。
