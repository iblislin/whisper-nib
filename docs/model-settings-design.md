# 依模型區分的設定：設計文件（#13）

狀態：設計草案，2026-12-07，給使用者決定，**尚未實作任何程式碼**。
相關：#13（本文件）、#14（設定檔匯入／匯出，共用「檢視變更」元件）、`docs/rc8-plan.md`
「Design first: model-specific settings」、`docs/rc7-plan.md`「configuration import / export」、
`docs/numbers-plan.md` Layer 1。

## 1. 用意

`initial_prompt`、`hotwords` 這類設定的最佳值取決於模型，而且已經有量測證據：

- r3 不帶 prompt 時 formosaspeech CER 25.67 %、重複標點 53/300；帶 base prompt 時 27.54 %、97/300
  （`profiles/breeze-turbo-r3.yaml`）。base turbo 則需要 prompt 和 hotwords。
- Breeze-ASR-25 要一份**很短**的 hotwords，不能用 base 清單（`profiles/breeze.yaml`）。
- `whispercpp.suppress_nst`：q8_0 上 CER 低 0.32 個百分點，f16、q5_0 沒有差別（欄位說明）。
  也就是說連同一個模型的不同量化版本都會不同。

目前只有 Linux 開發機能處理這件事，靠的是 `profiles/*.yaml` 疊加層（overlay），用
`WHISPERWRITER_PROFILE` 選擇。Windows MSI 根本沒有 `profiles/`（`packaging/` 裡找不到），
所以 `config.zh-TW.windows.yaml` 讓 base prompt 開著，但隨附的模型卻是 r3.2，而 r3.2 在 Linux
的 profile 是把 prompt 關掉的（`numbers-plan.md` 已經列為待決問題）。

## 2. 目標、非目標、反目標

**目標**
1. 被標記為「依模型」的欄位可以針對某個模型另外設值，換模型時跟著換。
2. 模型可以附帶建議值，但**只是建議**：下載或切換模型後，逐項顯示「目前值 → 建議值」，由使用者
   確認。
3. 寫一個「檢視變更」元件，同時給模型建議值和設定檔匯入（#14）使用。
4. 設定視窗看得出一個值來自哪一層（預設、全域、此模型）。

**非目標**
- 不自動調整參數，也不在背景量測後替使用者改值。
- 不另做一套設定檔系統：仍然是同一個 `config.yaml`、同一條升級鏈。
- 不處理 machine 欄位（路徑、裝置、執行緒）的依模型化。
- 0.2.1 不重寫 `profiles/`，只定義它和新機制之間的關係（§9）。

**反目標**（明確不要變成這樣）
- **靜默套用**：換了模型，值就悄悄變了。即使值是程式自己附帶的建議也不行。
- **mergemaster 化**：每次都跳出一長串差異，使用者學會一路按「下一步」，結果真正重要的那一兩項被
  略過（使用者 2026-12-06，FreeBSD `mergemaster`）。一般情況下要攤開檢視的列數應該是 0–2 列。
- **比對文字**：註解、引號、縮排、順序不同都不能算成差異。

## 3. 前例比較

| 前例 | 機制 | 值存在哪裡 | 會不會自動套用 | 我們借用什麼 |
|---|---|---|---|---|
| Claude Code `modelSettings` [1] | `settings.json` 裡用模型的 canonical name 當鍵的物件（`effortLevel`、`maxEffortLevel`、`autoCompactWindow`），優先於同檔案的頂層值；別名、日期後綴與 provider ID 都對應到同一筆 | 同一個設定檔 | 是使用者自己存的值，不是建議 | **同檔、以模型 id 為鍵的稀疏覆寫**；別名正規化成一個 id |
| VS Code 語言覆寫 `"[python]": {…}` [2] | 語言專屬設定永遠優先於非語言專屬設定，即使後者的範圍比較窄；擴充套件可以貢獻「語言專屬預設值」；`"[javascript][typescript]"` 的多語言區塊輸給單一語言區塊 | 同一個設定檔 | 擴充套件的語言預設值**會**直接生效 | 稀疏覆寫的寫法；「比較具體的鍵優先」（變體 id 優先於系列 id）。**不**借用「隨附預設值直接生效」 |
| Ollama Modelfile `PARAMETER` / `SYSTEM` [3] | 模型建立時把參數（`temperature`、`num_ctx`…）和 system message 烤進模型；請求裡的 `options` / `system` 會覆寫 | 跟著模型走 | **會**，那就是模型的預設值 | 「建議值跟著模型目錄出貨」這個想法。不借用自動生效 |
| LM Studio per-model defaults、`model.yaml` `config` [4][5] | 每個模型可以設預設的載入設定，模型在任何地方載入都會用到；`model.yaml` 的 `config.operation` / `config.load` 能把推論與載入參數烤進去 | App 內的每模型設定；模型的 `model.yaml` | **會** | 區分「推論時」與「載入時」兩類參數，對應到我們的 `apply` 等級 |
| dpkg conffile [6] | 以 MD5 比對：雙方都沒改就不動；只有維護者改了就安裝新版；只有使用者改了就默默保留；**雙方都改了才問** | 檔案 | 使用者沒改過的檔案會自動更新 | **三方比對**的判定規則。但我們連「使用者沒改過」的情況也不自動套用，只是預先打勾 |
| ucf [7] | 保留歷次出貨版本的 md5sum；目前的檔案只要等於任何一個歷史版本，就視為使用者沒改過，不問；`--three-way` 用 diff3 合併新舊維護者版本，合併前可以預覽 | 檔案和快取 | 沒改過的不問 | **出貨版本歷史**：使用者先前接受過的建議值也算「沒改過」 |
| FreeBSD etcupdate [8] | 保留「previous」與「current」兩份原廠樹，把兩者之間的差異三方合併到本機檔案；有衝突就留下來，用 `etcupdate resolve` 逐檔處理（postpone、mine-full、theirs-full…），在處理完以前不做新的合併 | 檔案樹 | 合併乾淨就直接寫入 | 只把**真正衝突**的項目交給人，其餘的收起來 |
| FreeBSD mergemaster [9] | 每個有差異的檔案都給四個選項（安裝、刪除、用 sdiff 合併、留著稍後處理）；`-U` 會嘗試自動升級使用者沒改過的檔案（手冊頁自己也警告這樣做有危險）；手冊頁已標示 deprecated，建議改用 etcupdate | 檔案 | 預設不會 | **反面教材** |

**沒能查證的部分**（直接說明）：
- `rc8-plan.md` 提到的 Arch `.pacnew`、JetBrains 設定匯入、VS Code Settings Sync 衝突處理，這次
  都沒有查，文件裡也沒有引用。
- etcupdate 手冊頁沒有直接寫「使用者沒改過的檔案」會怎麼處理，表格裡「合併乾淨就直接寫入」是從它的
  合併規則推出來的。
- mergemaster `-U` 怎麼判定「沒改過」，手冊頁沒有說明。ucf 提示時有哪些選項，手冊頁也沒有列。
- LM Studio「Per-model Defaults」頁面查到的只有「載入設定」，推論參數是在 `model.yaml` 的 `config`
  查到的。

**結論**：大家都把每模型的值當作覆寫（override）層，這一點我們照抄。但所有「隨附預設值」的前例
（VS Code、Ollama、LM Studio）都會讓它直接生效，這正好違反我們的約束，所以我們把建議值**移出
解析層**（§6）：建議值只是檢視時的輸入，不參與值的解析。三方判定照 dpkg／ucf，介面形狀照
etcupdate，避開 mergemaster 的形狀。

## 4. 哪些設定依模型而定

依據：實際的欄位（`src/whisperwriter/config_models.py`），以及每個 backend 實際讀哪些欄位
（`transcription.py` 的 CT2 與 API 路徑，`whispercpp_backend.py`）。

| 欄位 | 依模型？ | 證據／理由 | 哪些 backend 讀它 |
|---|---|---|---|
| `model_options.common.initial_prompt` | **是** | r3 量測結果、r3.1/r3.2 的 profile 都是 `null` | CT2、API（whisper.cpp **不讀**，它的 prompt 只有 hotwords） |
| `model_options.common.hotwords` | **是** | Breeze 用短清單；turbo 系列用完整清單 | CT2、whisper.cpp、API（api.openai.com 除外） |
| `model_options.common.temperature` | **是** | 屬於解碼參數，Ollama／LM Studio 都把它列為每模型參數；本 repo 目前還沒有量測 | 三者都讀 |
| `model_options.local.condition_on_previous_text` | **是** | 微調模型容易重複迴圈（r3 的重複標點），這個值決定錯誤會不會傳到下一個視窗 | CT2、whisper.cpp（0.3.0 起，決定 `max_context`） |
| `model_options.local.without_timestamps` | **是** | 欄位說明本身就寫「只用無時間戳記訓練的微調模型要打開」 | CT2 |
| `model_options.whispercpp.suppress_nst` | **是**（到變體層級） | q8_0 有效、f16／q5_0 沒有差別 | whisper.cpp |
| `model_options.local.vad_filter` | 待決 | 主要跟錄音環境有關，跟模型關係不大 | CT2、whisper.cpp |
| `model_options.common.language` | 待決 | 只有 `.en` 模型才真正受限 | 三者都讀 |
| `post_processing.collapse_punctuation`、`exclamation_to_period` | 待決 | 這兩項當初就是為了模型的毛病（重複標點、！）才加的，但它們屬於後處理 | — |
| 路徑、裝置、`compute_type`、`threads`、`flash_attn`、`extra_args` | 否 | machine 欄位，跟這台電腦綁在一起 | — |

做法：新增 `ui(model_scoped=True)` 中繼資料。測試要確保 `model_scoped` 的欄位都是
`portability=PORTABLE`，`apply` 都是 `live` 或 `reload_backend`（換模型本來就會重建 backend）。

## 5. 模型 id，以及建議值放在哪裡

**模型 id**（覆寫與建議值都用它當鍵），由「目前使用中的模型」推出來：

| 情況 | id |
|---|---|
| whisper.cpp，`ggml-breeze-turbo-r32-q8_0.bin` | 變體 `breeze-turbo-r32-q8_0`，系列 `breeze-turbo-r32`（去掉 `ggml-`、`.bin` 與已知的量化後綴） |
| CT2 有設 `model_path`，目錄 `…/breeze-turbo-r32` | `breeze-turbo-r32`（目錄的 basename） |
| CT2 沒有設 `model_path` | `local.model` 的值，別名正規化（`turbo` → `large-v3-turbo`） |

> **#42 註記**：這個模型已改名為 whisper-turbo-zhtw r3.2（新檔名 `ggml-whisper-turbo-zhtw-r3.2-q8_0.bin`，系列 `whisper-turbo-zhtw-r3.2`）；舊檔名與本機 CT2 目錄 `…/breeze-turbo-r32` 會一直存在。實作 `model_overrides` 時，要把舊系列名 `breeze-turbo-r32` 對應到新系列名（`models.LEGACY_FILES` 列著舊檔名），否則同一個模型會有兩組覆寫。下文的例子保留舊名。
| API 模式 | `api:<api.model>`，例如 `api:whisper-1` |

查找時先找變體 id，再找系列 id（比照 VS Code「比較具體的優先」與 Claude Code 的別名對應）。不用
sha256 當鍵：重新量化或重新轉檔，hash 就會改變，使用者也看不懂；不用路徑當鍵：路徑是 machine
資料，不能匯出。

**建議值放哪裡**，三個選項：

| 選項 | 優點 | 缺點 |
|---|---|---|
| A. 隨 app 出貨的資料檔 `src/whisperwriter/model_recommendations.yaml`，以模型 id 為鍵，每列附一句理由 | 跟程式一起做版本控制、能寫測試、理由可以翻譯；`MODELS_TAG` 本來就是 app 裡的常數，所以新模型一定會跟著新版 app 出現 | 要調整建議值就得出新版 |
| B. 模型 release 裡的資產（放在 `SHA256SUMS.txt` 旁邊） | 不必發新版 app 就能更新 | 等於讓一個 release 資產能改變程式行為；還要另外做驗證；也沒辦法離線測試 |
| C. 繼續用 `profiles/` | 已經存在 | 只有 Linux repo 有、MSI 沒有；而且它是會直接生效的疊加層，跟「只建議」的原則相反 |

**建議 A**。profile 檔案裡的量測紀錄（數字、日期、PLAN 章節）就搬到這裡，當作每一項的理由與來源
連結。

## 6. 每模型覆寫值與全域值的儲存方式

先講清楚原則：**解析層只有三層，建議值不在其中。**

```
內建預設值  <  使用者全域值  <  使用者每模型覆寫值（目前模型的 id）
```

`rc8-plan.md` 原本提的四層裡有一層「模型附帶的預設值」。只要它是解析層，換模型就會讓值改變，等於
自動套用，所以拿掉。使用者接受一項建議時，這個值會**寫進該模型的覆寫值**，這是唯一的入口。

| 做法 | 說明 | 優點 | 缺點 |
|---|---|---|---|
| **1. 同檔稀疏覆寫**（建議） | `config.yaml` 頂層新增 `model_overrides: {breeze-turbo-r32: {model_options: {common: {initial_prompt: null}}}}`，內容只能放 `model_scoped` 欄位 | 跟 Claude Code／VS Code 同一種形狀；一個檔案、一條升級鏈；匯出時跟著一般欄位走；backend 不必改（由 ConfigManager 算出有效值） | 存檔時要把覆寫值拆出來（跟現在的 `_profile_undo` 同一類工作）；設定視窗需要「範圍」的概念 |
| 2. 換模型時互換 | 設定檔只有一組值；每個模型的值另外存一份，換模型時整組換進來 | backend 和視窗都只看到一組值 | 目前生效的值取決於操作歷史；換模型本身就是一次靜默套用（雖然套用的是使用者自己的舊值）；不容易解釋 |
| 3. 每個模型一個檔案 | `models/<id>.yaml`，跟 profile 一樣疊上去 | 跟 Ollama／LM Studio 的直覺一致 | 匯入匯出要處理多個檔案；升級鏈要跑每一個檔案；視窗要顯示值來自哪個檔案 |

**建議做法 1。** 細節：
- 有效值由 `ConfigManager` 在載入後與每次換模型時算出來；存檔時，`model_scoped` 欄位依照它在視窗
  裡的「範圍」寫回全域或寫回 `model_overrides[id]`。
- 設定視窗：`model_scoped` 欄位旁邊加一個標記「預設／全域／此模型（breeze-turbo-r32）」，再加一個
  範圍切換「套用於：所有模型 ／ 只有目前模型」，以及「改回全域值」（刪掉覆寫值）。
- 另外加一個簿記用的鍵 `model_reviews: {id: {accepted: {path: value}, declined: {path: value}}}`，
  只給檢視元件用（§7），不參與解析。

## 7. 「檢視變更」元件

### 7.1 資料形狀

一列 = 一個設定：`path`、標籤、`base`（基準）、`current`（目前值）、`proposed`（提議值）、一句理由。
三個來源都會轉成這個形狀：

| 用途 | base | current | proposed |
|---|---|---|---|
| 模型建議值（#13） | 內建預設值；如果這一項曾經接受過這個模型的建議，就改用那個值（ucf 的歷史） | 這個模型目前的有效值 | 這個模型的建議值 |
| 設定檔匯入（#14） | 內建預設值 | 本機目前的值 | 匯入檔案的值（只有 portable 欄位；machine 保留本機值；secret 不讀） |

### 7.2 比對值，不比對文字

兩邊都先經過升級鏈和 pydantic 驗證，再比較**驗證後的值**：`hotwords` 不管是字串還是清單，都比較
`comma_items` 之後的清單（順序有意義，因為預算是從開頭保留）；字串去掉前後空白；`Optional[str]`
的 `""` 視為 `null`（待決 Q10）。註解、引號、縮排和鍵的順序都進不到比較。

### 7.3 狀態與預先勾選規則

| 情況 | 狀態 | 顯示方式 |
|---|---|---|
| `proposed == current` | 不列出 | 不出現，也不計數 |
| `current == base`（使用者沒改過） | **預先勾選** | 收進摘要行 |
| `current != base`（使用者改過） | 不勾選（匯入時見 Q5） | **攤開**，三欄：預設／目前／建議 |
| 曾經拒絕過，而且 `proposed` 等於當時拒絕的值 | 不列出 | 一直到建議值改變才會再出現 |

套用時：勾選的列寫進去（模型建議值 → `model_overrides[id]`，同時記到 `accepted`）；攤開但沒勾的列
記到 `declined`（記的是值，不是版本號）。「稍後再說」什麼都不記。

### 7.4 觸發

不使用強制回應的對話框（modal）。下載或切換模型後，在狀態頁顯示一則不打斷操作的通知：
「breeze-turbo-r32 有 2 項建議設定（檢視）」。過濾之後是 0 列就**完全不通知**。

### 7.5 文字示意

一般情況（使用者什麼都沒改過）：

```
┌ 檢視建議設定：breeze-turbo-r32 ──────────────────────────────┐
│ [x] 3 項你沒改過的設定會更新為建議值（展開）                 │
│                                                              │
│                         [ 稍後再說 ]   [ 套用勾選的項目 ]    │
└──────────────────────────────────────────────────────────────┘
```

使用者改過其中一項：

```
┌ 檢視建議設定：breeze-turbo-r32 ──────────────────────────────┐
│ [x] 2 項你沒改過的設定會更新為建議值（展開）                 │
│ ──────────────────────────────────────────────────────────── │
│ [ ] 初始提示（initial_prompt）                你改過這一項   │
│     預設  以下是繁體中文的口述紀錄,內容中英夾雜。…           │
│     目前  以下是會議紀錄。…                                  │
│     建議  （不使用）                                         │
│     理由  r3 系列帶 prompt 時重複標點變多（PLAN, Round 3）   │
│                                                              │
│                         [ 稍後再說 ]   [ 套用勾選的項目 ]    │
└──────────────────────────────────────────────────────────────┘
```

摘要行展開後，每項只占一行：「標籤：目前 → 建議」。取消勾選摘要行等於取消裡面的全部項目，展開後
也可以逐項取消。

## 8. 與升級鏈的關係

- `model_overrides` 和 `model_reviews` 是新的頂層鍵，屬於**檔案形狀的改變**：`SCHEMA_VERSION` 5，
  新增一個 `upgrade_4_to_5`。這一步不改任何既有內容（不搬值、不套用建議值），只負責讓舊程式把這個
  檔案視為「比較新」而改成唯讀，不會用不知道覆寫值的方式去存檔。（`extra='allow'` 雖然會保留未知的
  鍵，但舊程式不會套用它們，畫面上看到的值會跟新程式不一樣。）
- 順序：先跑升級鏈，再算有效值，最後算檢視列。匯入的檔案也一樣：先升級，再比對。
- `numbers-plan.md` Layer 1 的推出方式：如果結論是「拿掉 prompt」，用這套機制會比較好的做法是寫成
  **r3.2 的建議值**，而不是用升級步驟把全域值改成 `null`。後者會把 API 模式（遠端 GPU 機器上的
  large-v3-turbo，它需要 prompt）也一起改掉（Q8）。
- rc.7 的升級提問（`Question`）是「N 個選項選一個」，形狀不同。0.2.1 只共用對話框外殼，列的邏輯
  不共用（Q6）。

## 9. 與 `profiles/` 的關係，以及遷移

現況：`profiles/` 只有 Linux repo 有，用環境變數選擇，疊在使用者設定上面，存檔時再拆掉
（`utils.ConfigManager.apply_profile` / `_without_profile`）。內容是 `model_path`（machine）加上
`model_scoped` 欄位，再加上很長的量測紀錄註解。

過渡期的解析順序：`預設 < 全域 < model_overrides[id] < profile`。profile 是使用者用環境變數明確
選的，所以優先，這樣不會讓現在 Linux 上的使用方式壞掉。

遷移（一次性、手動做，不寫成升級步驟，因為 `profiles/` 是 repo 裡的檔案，不是使用者設定）：
1. profile 裡的 `model_scoped` 值 → 如果是目錄裡的模型（r3.2），變成 `model_recommendations.yaml`
   的建議值，量測註解就當作理由與來源；實驗用的模型（r2、r3、r3.1、pilot）則變成使用者
   `config.yaml` 裡的 `model_overrides[<id>]`。
2. profile 只留下 `model_path`。`whisper-profile` 繼續拿來切換模型檔。
3. 遷移後的驗證：切換到每一個 profile，比對遷移前後的有效設定，必須完全相同。

## 10. 測試計畫

單元測試：
- 模型 id 推導：上面表格的每一種情況，加上別名、未知的量化後綴、空路徑。
- 解析順序：預設／全域／覆寫／profile 的每一種組合；變體 id 優先於系列 id。
- 檢視列分類：§7.3 的每一個情況都要有一筆，包含「接受過的歷史值算沒改過」與「拒絕過、但建議值改了
  就重新出現」。
- 比對值：只有註解、引號、順序、hotwords 字串和清單寫法不同的兩個檔案 → **0 列**（反 mergemaster
  的斷言）。另外要做反向控制：真的改一個值 → 1 列，避免斷言永遠不會失敗。
- 典型的全新安裝（Windows 範本 + 隨附的 r3.2）→ 只有一行摘要、0 列攤開。
- `ui(model_scoped=True)` 的欄位全部是 portable，`apply` 是 live 或 reload_backend；
  `model_overrides` 裡只能出現 `model_scoped` 欄位。
- `upgrade_4_to_5`：內容不變、跑第二次也不變；版本 4 的程式讀到版本 5 的檔案會變成唯讀。
- 匯出：包含 `model_overrides`，不包含 `model_reviews`、machine 與 secret 欄位；匯入：列的分類與
  模型建議值走同一套。
- 存檔往返：存檔後再載入，覆寫值和全域值都在原本的位置，profile 的值不會被寫進檔案。

整合與實機測試：
- Windows：用 app-only MSI 下載模型 → 狀態頁出現通知 → 套用 → 重新啟動後值還在；切回另一個模型時，
  值換回全域值。
- Linux：遷移 profiles 前後，有效設定的差異是 0（§9 第 3 點）。
- 設定視窗截圖（1.0／1.25／1.5／2.0 倍縮放）：範圍標記、檢視對話框兩種狀態。

## 11. 待決問題（每題附上建議）

1. **哪些欄位標成 `model_scoped`？** 建議：§4 表格中「是」的六項；`vad_filter`、`language` 和兩項
   標點後處理先不要，等有量測證據再加。
2. **模型 id 的粒度？** 建議：以系列為主，變體可以另外覆寫（`suppress_nst` 需要用到變體）。
3. **建議值放哪裡？** 建議：隨 app 出貨的 `src/whisperwriter/model_recommendations.yaml`（選項 A），不放進 release
   資產。
4. **接受建議後，值寫到哪裡？** 建議：一律寫進該模型的覆寫值；檢視對話框不提供「套用到所有模型」。
   要改全域值，請到設定視窗改。
5. **匯入時，本機改過的項目要不要預先勾選？** 建議：要勾，而且攤開。匯入是使用者自己選的檔案，表示
   使用者想採用它；模型建議值則是程式提議的，所以不勾。
6. **rc.7 的升級提問要不要也用這個元件？** 建議：0.2.1 只共用對話框外殼，列的邏輯等到出現第二個
   需要提問的升級步驟時再決定。
7. **全新安裝 MSI（隨附 r3.2）的第一次啟動要不要也跳檢視？** 建議：要，依照「絕不自動套用」的原則；
   使用者看到的就是一行摘要、按一下。Windows 範本的全域 prompt 維持 base prompt（對 API 和 turbo
   是正確的）。
8. **Layer 1 的結論是「拿掉 prompt」時，要怎麼推出？** 建議：寫成 r3.2 的建議值，而不是用升級步驟
   改全域值。這樣要修改 `numbers-plan.md` 的推出方式那一節。
9. **`profiles/` 的未來？** 建議：依 §9 只留 `model_path`；遷移由我在這台 Linux 機器上手動做一次，
   附上前後比對。
10. **`initial_prompt` 的 `""` 和 `null` 要不要算相同？** 建議：算相同，因為 backend 的行為一樣（都是
    沒有 prompt）。
11. **`model_reviews`（接受／拒絕的紀錄）要不要匯出？** 建議：不要，它是這台電腦上的操作歷史，比照
    machine 處理。
12. **要不要為新增的頂層鍵升到 schema 5（不改內容的步驟）？** 建議：要，理由見 §8。

## 參考資料

1. Claude Code settings reference, `modelSettings`:
   https://code.claude.com/docs/en/settings-reference#modelsettings
2. VS Code, Language specific editor settings / Settings precedence:
   https://code.visualstudio.com/docs/configure/settings#_language-specific-editor-settings
3. Ollama Modelfile（`PARAMETER`、`SYSTEM`）: https://github.com/ollama/ollama/blob/main/docs/modelfile.mdx；
   API 的 `options` / `system` 覆寫: https://github.com/ollama/ollama/blob/main/docs/api.md
4. LM Studio, Per-model Defaults: https://lmstudio.ai/docs/app/advanced/per-model
5. LM Studio, Introduction to model.yaml（`config`）: https://lmstudio.ai/docs/app/modelyaml
6. Debian Policy, Appendix「Configuration file handling」§5.1:
   https://www.debian.org/doc/debian-policy/ap-pkg-conffiles.html；dpkg(1) `--force-conf*`:
   https://man7.org/linux/man-pages/man1/dpkg.1.html
7. ucf(1): https://manpages.debian.org/unstable/ucf/ucf.1.en.html
8. etcupdate(8): https://man.freebsd.org/cgi/man.cgi?query=etcupdate&sektion=8
9. mergemaster(8): https://man.freebsd.org/cgi/man.cgi?query=mergemaster&sektion=8
