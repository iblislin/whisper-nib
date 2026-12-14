# #48 從 App 登入自己的伺服器，金鑰存在作業系統的憑據儲存區（設計 2026-12-11）

狀態：**設計已定案（維護者 2026-12-11）**，實作計畫在 `docs/superpowers/plans/2026-12-11-app-sign-in.md`。
排程：0.3.0（維護者 2026-12-10 從 0.4.0 移入；`docs/superpowers/plans/2026-12-09-server-0.3.0.md:429`
仍寫 0.4.0，落地時一併改）。這份文件也回答 `server/DESIGN-accounts.md` 的開放問題 4。

## 已決定（維護者 2026-12-11）

1. **同源**：帳號服務的網址必須和 API 網址同源（same origin），不同源就不提供 App 內登入，只能手動
   輸入金鑰。
2. **探索只放在 `/health`**，不做 `/.well-known/whispernib`（Traefik 把其他路徑都導到帳號服務，
   那邊不知道 gateway 的設定；App 本來就會探測 `/health`）。
3. **重新登入時撤銷同一台裝置的上一把 App 金鑰**，而且要等新金鑰確定存好**之後**才撤銷。
4. **App「登出」時同時在伺服器撤銷**，預設勾選；離線時只刪本機副本，並提示使用者到網頁撤銷。
5. **Linux 沒有 Secret Service 時存成 0600 檔案**，設定頁持續顯示提示。
6. **0.3.0 不做裝置碼流程（device code flow，RFC 8628）**（理由見〈方案〉）。
7. **App 金鑰的效期另外設定**：新增伺服器設定 `APP_KEY_DAYS`，預設 **180 天**。管理員**明確**設定
   較小的 `MAX_KEY_DAYS` 時，取較小值；`MAX_KEY_DAYS=0`（網頁金鑰不過期）時，App 金鑰仍是 180 天。
   到期前 7 天在設定頁和托盤提示（保留；180 天的金鑰一年只會提示兩次，不會造成干擾）。
   - 實作上的後果：Compose 的 `compose.accounts.yaml:37` 現在**一律**傳 `${ACCOUNTS_MAX_KEY_DAYS:-90}`，
     服務端分不出「管理員設了 90」和「沒設」。所以 `max_key_days` 改成「沒設就是 None」（網頁金鑰
     仍以 90 天為預設），Compose 改傳 `${ACCOUNTS_MAX_KEY_DAYS:-}`，`.env.example` 那行改成註解。
   - 對 `server/DESIGN-accounts.md`〈登入閘門保證什麼〉一表的影響：一個人被移出閘門群組後，他用
     App 取得的金鑰最長還能用 180 天（網頁金鑰仍是 90 天），除非管理員執行 `revoke --owner`。
     這張表要一起更新。

## 目的

0.3.0 是第一個附伺服器的版本。現在拿到金鑰的路徑是：開瀏覽器、登入帳號服務、按「Create key」、
複製畫面上只顯示一次的金鑰、貼回 App。這條路徑會讓金鑰經過剪貼簿；而 App 收到金鑰後，會用明文寫進
`.env`。#48 要把這兩件事都換掉：在 App 按「登入」，瀏覽器完成身分驗證，金鑰直接進作業系統的
憑據儲存區（credential store），使用者全程看不到金鑰。

## 目標／非目標／反目標

- **目標**
  - 指向我們的伺服器時，設定 › API 頁出現「登入…」；按下去，從開瀏覽器到 App 顯示「已登入」，
    只需要在瀏覽器裡完成身分提供者（identity provider，IdP）的登入和一次「允許」。
  - 金鑰（不論是登入取得或手動輸入）存在 Windows 認證管理員（Credential Manager）或 Linux Secret
    Service；兩者都沒有時，才存成 0600 檔案並提示。
  - 現有 `.env` 裡的 `OPENAI_API_KEY` 在第一次啟動時搬進憑據儲存區，然後從 `.env` 移除。
  - 每個伺服器各存一把金鑰；用 `bin/whisper-profile` 切換伺服器時，自動取用對應的金鑰。
- **非目標**
  - macOS（目前不出 macOS 版；`keyring` 支援 macOS，日後不需要改設計）。
  - 更新權杖（refresh token）、自動續期：金鑰到期就重新登入，讓登入閘門（gate）重新評估。
  - App 直接和 Entra ID 或 GitLab 對話：App 只認得我們的帳號服務，IdP 端的設定完全不變。
  - 一般 OpenAI 相容伺服器的登入：沒有宣告 `accounts` 的伺服器，維持手動輸入金鑰。
- **反目標**
  - 金鑰出現在任何網址、記錄檔（log）、診斷輸出、剪貼簿或畫面上。
  - 本機另一個程式或另一個網頁，能在使用者不知情下讓帳號服務發出金鑰。
  - 登入流程卡住聽寫：任何網路或金鑰圈（keyring）的等待都不在聽寫路徑上。
  - 憑據儲存區寫入失敗時，舊的 `.env` 金鑰已經被刪掉。

## 限制

- Windows（MSI，per-user 安裝在 `%LOCALAPPDATA%\Programs\WhisperNib`）與 Linux；PySide6；PyInstaller。
- 離線優先：沒有網路時，App 照常用已存的金鑰；登入只在使用者按下時才連線。
- 不印出、不記錄任何秘密：金鑰、一次性授權碼（authorization code）、`state`、PKCE 的
  `code_verifier` 都一樣。
- 伺服器端的帳號服務已上線（`server/accounts/`）：OIDC + PKCE、簽章 cookie session、CSRF、
  `KeyStore.issue()` 只回傳一次金鑰、存 hash。新端點必須沿用這些機制，不另起爐灶。
- `docs/api/openapi.yaml` 只能做加法（api-compat 要保持綠燈）。

## 現況（讀程式碼得到的）

- 金鑰的存放：`src/whisperwriter/ui/settings_window.py:1371-1375` 在套用設定時呼叫
  `set_key('.env', 'OPENAI_API_KEY', key)`，並寫進 `os.environ`；模組載入時（`:58`）呼叫
  `load_dotenv()`。路徑 `.env` 是**相對於目前工作目錄**：開發時是 repo 根目錄；打包版的
  `prepare_frozen_environment()`（`app_paths.py:374`）會 `chdir` 到 bundle 目錄，所以金鑰其實寫在
  `%LOCALAPPDATA%\Programs\WhisperNib\.env`，也就是**安裝目錄**裡。搬移時兩處都要找（見〈搬移〉）。
- 讀取：`transcription.py:686` 用 `os.environ.get('OPENAI_API_KEY')`。因為 `load_dotenv()` 已把
  `.env` 的值放進 `os.environ`，程式現在分不出「使用者真的設了環境變數」和「從 `.env` 讀來的」。
  搬移後要保留環境變數覆寫，就必須**停止呼叫 `load_dotenv()`**，否則舊檔永遠贏。
- 伺服器探測：`server_version.py` 會在背景探測 `GET /health`（公開、不帶金鑰），取得版本和
  `capabilities`。登入功能的探索就掛在這裡。
- 部署：`deploy/compose/README.md` 的 Traefik 路由是同一個主機名稱，`/v1/*`、`/health` 導到
  gateway，其餘導到帳號服務。帳號服務的 IdP 回呼（callback）是 `<PUBLIC_URL>/callback/<provider>`。

## 方案

### 取得金鑰的流程

| | A. 回送位址（loopback）重新導向 + PKCE（RFC 8252） | B. 裝置碼流程（RFC 8628） | C. 只保留手動貼上金鑰 |
|---|---|---|---|
| 使用者體驗 | 按「登入」→ 瀏覽器 → 允許 → 自動回到 App | App 顯示一組短碼，使用者到網頁輸入 | 開網頁、建金鑰、複製、貼回 |
| 金鑰經過剪貼簿 | 否 | 否 | **是** |
| App 端 | 在 `127.0.0.1` 開一個暫時的 HTTP 監聽 | 輪詢（polling）token 端點 | 無 |
| 伺服器端 | 授權 + 同意頁 + token 端點 | 裝置授權端點、使用者碼頁、輪詢節流 | 無 |
| 遠端桌面、瀏覽器在別台 | 不行（瀏覽器必須在同一台） | 可以 | 可以 |
| 主要風險 | 本機其他程式搶先接收回呼；PKCE 擋得住 | **裝置碼釣魚**：攻擊者把自己的碼寄給受害者輸入，是已知且實際被利用的手法 | 金鑰留在剪貼簿歷程 |

**建議 A，並保留 C 作為後備**（一般 OpenAI 相容伺服器、遠端桌面、同源檢查不過時）。B 解決的情況
（瀏覽器不在同一台）在桌面聽寫 App 很少見，卻帶來釣魚面和輪詢狀態；等有人真的需要再談（決定 6）。

### 金鑰儲存的函式庫

| | `keyring`（Python 套件） | 自己寫：Windows DPAPI + Linux 直接呼叫 Secret Service | Qt 的 QtKeychain |
|---|---|---|---|
| 授權 | MIT；相依 `jaraco.*`（MIT）、Linux 的 `SecretStorage`（BSD-3-Clause）+ `jeepney`（MIT）、Windows 的 `pywin32-ctypes`（BSD-3-Clause，**實作時以 wheel metadata 確認**）。本機版本已確認：keyring 25.7.0、SecretStorage 3.5.0、jeepney 0.9.0 | 不需新套件 | 修改版 BSD，但 PySide6 沒有附，要自己編 C++ 綁定 |
| Windows | 認證管理員（WinVault），DPAPI 加密、每個使用者分開 | 一樣 | 一樣 |
| Linux | Secret Service（GNOME Keyring、KWallet ≥ 5.97、KeePassXC），走 D-Bus | 要自己寫 D-Bus | 一樣 |
| 沒有提供者時 | 選到 `fail` 後端，丟 `NoKeyringError`，可偵測 | 自己決定 | 自己決定 |
| 打包 | 後端靠 entry point 載入；PyInstaller 的 `hooks-contrib` 有 keyring hook，但**要在 Windows CI 驗證打包後真的選到 WinVault** | 無 | 要編譯 |

**建議 `keyring`。** 我們只用 `get_password` / `set_password` / `delete_password` 三個呼叫，並包在
自己的 `credentials.py` 裡，測試以假後端（fake backend）取代。**不使用 `keyrings.alt`**（它的
明文後端會在使用者不知情下被選上）；沒有提供者時的檔案後備由我們自己寫，才能顯示提示。

## 端到端流程（方案 A）

```
App                     瀏覽器                        帳號服務                       IdP
 │ 1 GET /health（背景，已有）─────────────────────────> gateway：accounts.url
 │ 2 產生 state、code_verifier；在 127.0.0.1:<臨時埠> 開監聽
 │ 3 開啟瀏覽器 ──> GET /app/authorize?redirect_uri&state&code_challenge&device_name
 │                    │──────────────────────────────> 檢查參數，交易存進簽章 cookie
 │                    │  （未登入）<── 選擇 IdP ───── 302 ──> /login/<p> ──> IdP 登入 ──┐
 │                    │  <──────────────────────── /callback/<p>：驗證 + gate ─────────┘
 │                    │  <── 同意頁「允許 WhisperNib（DESKTOP-01）取得一把金鑰？」
 │                    │ 4 POST /app/authorize/confirm（CSRF）──> 產生一次性授權碼
 │  <── 5 303 http://127.0.0.1:<埠>/callback?code&state ── （只有授權碼，不是金鑰）
 │ 6 比對 state；回應「已完成，可以關閉這個分頁」；關閉監聽
 │ 7 POST /app/token（HTTPS）code + code_verifier + redirect_uri ──> 驗證後才發金鑰
 │  <── {key, key_id, prefix, expires} （Cache-Control: no-store）
 │ 8 寫入憑據儲存區 → 讀回比對 hash → 若有舊 App 金鑰（決定 3）：POST /app/revoke（Bearer 舊金鑰）
 │ 9 背景呼叫 GET /v1/models 確認可用，設定頁顯示「已登入」
```

細節：

- **監聽**：Python 標準函式庫的 `http.server`，綁 `('127.0.0.1', 0)`，由作業系統挑埠，在背景執行緒
  執行。只接受 `GET /callback`；`state` 不符的請求回 400 但**繼續聽**（不然本機任何程式送一個假請求
  就能讓登入失敗）。5 分鐘逾時或使用者按「取消」就關閉。**必須覆寫 `log_message()`**：預設會把
  含授權碼的請求列印到 stderr，而打包版的 stderr 是 `whisperwriter.log`。
- 綁 `127.0.0.1` 不會觸發 Windows Defender 防火牆的詢問視窗（綁 `0.0.0.0` 才會）；重新導向網址用
  IP 字面值，不用 `localhost`，避免名稱解析到 `::1` 而連不到（RFC 8252 §7.3 的建議）。
- **開瀏覽器**：`QDesktopServices.openUrl()`；設定頁同時提供「複製登入連結」，給開不了瀏覽器的人。
- **授權碼兌換金鑰**：金鑰在兌換時才建立。授權碼沒人兌換，就不存在任何金鑰。
- **裝置名稱**：App 送主機名稱，帳號服務把金鑰命名為「WhisperNib – <名稱>」（截到 `MAX_NAME`，
  只收可列印字元），使用者可以在同意頁修改。

### 效期與撤銷

| 東西 | 效期 | 撤銷方式 |
|---|---|---|
| 登入交易（cookie 裡的 app 交易） | 10 分鐘（沿用 `LOGIN_TTL_S`） | 用過即刪 |
| 一次性授權碼 | **60 秒**，只能用一次 | 第二次兌換：拒絕，**並撤銷第一次發出的金鑰**（RFC 6749 §4.1.2） |
| App 監聽 | 5 分鐘 | 取消、成功或逾時即關閉 |
| 金鑰 | `APP_KEY_DAYS`（預設 180 天）；管理員明確設了較小的 `MAX_KEY_DAYS` 時取較小值（決定 7） | 網頁「Revoke」、App「登出」、管理員 `keyctl revoke --owner` |

App 收到 401 時：先重新探測一次（避免伺服器暫時故障被誤判），確定是金鑰失效就把設定頁狀態改成
「金鑰已失效，請重新登入」，托盤顯示一次通知；**不自動開瀏覽器**。

### 多個伺服器

- 憑據儲存區的項目：服務名稱 `WhisperNib`，使用者名稱 `api:<origin>`（例如
  `api:https://whisper.example.com`，origin 正規化：小寫、去預設埠、去路徑）。OpenAI 的金鑰是
  `api:https://api.openai.com`。
- 設定檔只存網址，不存金鑰；切換 profile 改了 `base_url`，就自動取用另一把金鑰。
- 讀取順序：環境變數 `OPENAI_API_KEY`（使用者自己設的）＞ 目前 origin 的儲存項目 ＞ 沒有金鑰。
  有環境變數時，設定頁註明「目前使用環境變數 OPENAI_API_KEY，這頁的金鑰不會生效」。
- 金鑰的中繼資料（key id、前綴、到期日、取得方式）存在設定檔的非秘密區塊，方便顯示；它不是秘密。

### 搬移既有的明文金鑰

在第一次啟動、讀任何設定之前執行一次（`credentials.migrate_dotenv()`），**不再呼叫 `load_dotenv()`**：

1. 依序找 `.env`：打包版的 bundle 目錄（`%LOCALAPPDATA%\Programs\WhisperNib\.env`）、開發版的
   repo 根目錄；也看設定檔殘留的 `model_options.api.api_key`。
2. 取出 `OPENAI_API_KEY`，寫進目前 `base_url` 的 origin 項目。
3. **讀回並比對 hash**；一致才從 `.env` 刪掉那一行（`unset_key`），檔案變空就刪檔；不一致或寫入失敗
   則什麼都不刪，下次啟動再試，設定頁顯示原因。
4. 記錄檔只寫「已搬移 1 把金鑰到 <後端名稱>」，不寫值、不寫長度以外的任何資訊。

`.env` 裡的其他變數不動。MSI 升級不會刪掉安裝目錄裡的 `.env`（不是 MSI 安裝的檔案），所以 0.3.0
第一次啟動一定找得到它。

### 沒有憑據儲存區時

- Linux 沒有 D-Bus session、沒有 Secret Service，或金鑰圈鎖著而等待解鎖超過 5 秒：改用
  `<user_data_dir>/credentials.json`，以 `os.open(..., O_CREAT|O_EXCL, 0o600)` 建暫存檔再 rename，
  從第一個位元組就是 0600（同 `serve.sh` 的修正）。
- 所有 `keyring` 呼叫都在背景執行緒、有逾時；GNOME Keyring 跳出解鎖視窗時不能卡住 UI。
- 設定頁持續顯示：「這台電腦沒有可用的系統金鑰圈（Secret Service），金鑰存在 <路徑>，只有你的帳號能讀取。」
- 之後系統金鑰圈變可用時，下次啟動把檔案裡的項目搬過去並刪檔（同樣先讀回比對）。

## 伺服器端的變更

### gateway

- 新設定 `WHISPERNIB_ACCOUNTS_URL`（選填）。有設定時，`/health` 加上
  `"accounts": {"url": "https://whisper.example.com", "app_sign_in": true}`，`capabilities` 加
  `accounts`。`openapi.yaml` 新增這個選填欄位（`additionalProperties: true` 本來就允許）。
- Compose 的 `compose.accounts.yaml` 把 `PUBLIC_URL` 同時傳給 gateway，使用者不用多設一個值。

### 帳號服務（`server/accounts/app.py`）

| 端點 | 作用 | 檢查 |
|---|---|---|
| `GET /app/authorize` | 開始 App 登入 | `redirect_uri` 必須**完全符合** `http://127.0.0.1:<1024-65535>/callback`（不含查詢字串、片段；`[::1]` 也接受）；`code_challenge_method=S256`（其他值一律拒絕，不接受 `plain`）；`code_challenge` 43 字元 base64url；`state` 長度 16–128；`device_name` 可列印、≤ `MAX_NAME`。交易存進現有的簽章 session cookie（新鍵 `app`），不在網址帶回任何東西。未登入就導到 IdP 選擇頁，登入成功後回到同意頁而不是 `/keys`。 |
| `GET /app/consent` | 同意頁 | 需要登入；顯示裝置名稱、redirect 的埠、這把金鑰的效期；「允許」與「取消」都是帶 CSRF 的 POST。**沒有同意頁就發碼是不行的**：否則任何網頁只要把已登入的使用者導到 `/app/authorize`，就能讓伺服器發碼給攻擊者自己的監聽。 |
| `POST /app/authorize/confirm` | 發一次性授權碼 | CSRF；從 cookie 取交易（用過即刪）；產生 32 位元組隨機碼，資料庫只存 hash、`code_challenge`、`redirect_uri`、擁有者、裝置名稱、到期時間；回 303 到 `redirect_uri?code=…&state=…`。「取消」回 `error=access_denied&state=…`。 |
| `POST /app/token` | 兌換金鑰 | 表單：`grant_type=authorization_code`、`code`、`code_verifier`、`redirect_uri`。以單一交易 `UPDATE … SET used=1 WHERE hash=? AND used=0 AND expires>now` 確保只能用一次；`redirect_uri` 必須和發碼時完全相同；PKCE 用 `hmac.compare_digest` 比對；**兌換當下再檢查一次**擁有者的金鑰數上限與 `admins` 狀態。成功後呼叫 `KeyStore.issue()`，回 JSON，`Cache-Control: no-store`。錯誤一律是 `{"error": "invalid_grant"}` 這類固定字，不說明是哪一項不符。 |
| `POST /app/revoke` | App 登出時撤銷自己 | `Authorization: Bearer <金鑰>`，只能撤銷出示的那把；回 204。 |

- 資料表：`app_codes(hash, challenge, redirect_uri, owner_provider, owner_subject, device_name,
  created, expires, used, key_id)`，放在 `keys.db`；啟動時和每次發碼時清掉過期超過一天的列。
- **CORS**：這些端點都**不送** CORS 標頭。App 是 httpx，不是瀏覽器；不送標頭，網頁裡的腳本就讀不到
  `/app/token` 的回應。
- **速率限制**：`/app/token` 每個來源 IP 每分鐘 10 次、`/app/authorize` 每分鐘 30 次（記憶體計數，
  沿用 `first_in_window` 的形狀）；超過回 429。授權碼有 256 位元的熵，速率限制主要是擋資源消耗。
- **稽核（audit）**：`app_code_issued`（裝置名稱、redirect 埠）、`key_issued`（加 `via=app`）、
  `app_code_reused`（並記錄被撤銷的 key id）、`key_revoked`（加 `via=app`）。照舊不記金鑰、
  不記授權碼。
- **記錄**：uvicorn access log 已關閉（`uvicorn_config()`），`/app/authorize` 的查詢字串不會進記錄檔；
  新增的 log 行只寫結果字（`ok`、`expired`、`reused`、`pkce_mismatch`）。
- IdP 端（Entra ID、GitLab 的應用程式註冊）**不需要任何改動**：重新導向 URI 還是
  `<PUBLIC_URL>/callback/<provider>`。

## 安全審查要點

1. PKCE 只接受 S256；`code_verifier` 由 `secrets.token_urlsafe(64)` 產生（約 86 字元，在 RFC 7636
   的 43–128 範圍內）。
2. `state` 每次登入隨機產生，App 以常數時間比對；不符的請求不終止監聽。
3. 監聽只綁 `127.0.0.1`；redirect URI 在伺服器端**完全比對**（scheme、host、path），埠可變
   （RFC 8252 §7.3 要求允許任意埠）；兌換時再比對一次發碼時記下的值。
4. 金鑰只出現在 `/app/token` 的 HTTPS 回應本文；授權碼只出現在回送網址，60 秒、一次性。
5. 帳號服務網址必須是 https（或 loopback http，沿用 `_public_url_allowed`），且與 API 網址同源（決定 1）。
6. 同意頁是必要的，見上表；它也是使用者發現「不是我按的登入」的唯一機會。
7. App 端：`log_message()` 靜音；例外訊息不得夾帶回應本文；`diagnostics.py` 繼續只輸出遮蔽後的值
   和來源（「Windows 認證管理員」、「Secret Service」、「檔案」、「環境變數」）。
8. 寫入憑據儲存區後讀回比對 hash，才刪舊資料；任何失敗都保留舊狀態。
9. 威脅模型的邊界：同一個使用者帳號下的惡意程式，本來就能讀認證管理員和 Secret Service 裡的項目，
   這份設計不嘗試防它；它防的是其他使用者、網頁、記錄檔、剪貼簿和備份裡的明文。

## 設定 › API 頁的介面草稿（與 #67 一致）

頁面由上而下三塊：連線、金鑰、「還沒有自己的伺服器？」（#67 的 A、B、C）。#67 的 C「匯入連線設定」
讀到金鑰後，也走同一個 `credentials.store()`，所以兩條路徑的存放位置和提示一致。

**伺服器支援 App 登入、尚未登入**

```
API 網址   [https://whisper.example.com                ]  [測試連線]
           ✓ WhisperNib 伺服器 0.3.0，支援從 App 登入
帳號       尚未登入。
           [登入…]      或  手動輸入 API key ▸
```

**等待瀏覽器**

```
帳號       已在瀏覽器開啟 whisper.example.com 的登入頁面，完成後會自動回到這裡。
           [取消]  [複製登入連結]
```

**已登入**

```
帳號       已登入：金鑰 wn_AbCdEfGh…（WhisperNib – DESKTOP-01），2027-03-11 到期
           存放在：Windows 認證管理員
           [登出…]  [在網頁管理我的金鑰 ↗]
```

「登出…」的確認框：「要登出嗎？☑ 同時在伺服器撤銷這把金鑰（建議）　［登出］［取消］」

**一般 OpenAI 相容伺服器，或手動輸入**

```
API key    [••••••••••••••••]  [清除]
           存放在：系統金鑰圈（Secret Service）
```

金鑰欄位只接受輸入，不顯示已存的值（沒有「顯示」按鈕）；已有金鑰時顯示前綴與「已儲存」。

**提示訊息**

- 失敗：「登入沒有完成：伺服器拒絕了這次要求。請再按一次『登入…』。」（不轉述伺服器的錯誤本文）
- 逾時：「5 分鐘內沒有收到瀏覽器的回應，已取消登入。」
- 同源檢查不過：「這台伺服器宣告的登入網址和 API 網址不在同一個主機，為了安全不能從 App 登入；
  請到網頁建立金鑰後手動輸入。」
- 環境變數：「目前使用環境變數 OPENAI_API_KEY 的值，這頁的金鑰不會生效。」
- 金鑰失效：「這把金鑰已失效（被撤銷或已到期），請重新登入。」
- 沒有金鑰圈：見〈沒有憑據儲存區時〉。

所有字串走 `QT_TRANSLATE_NOOP`，英文原文寫在程式裡、zh-TW 在 `translations/`，同現有慣例。

## 測試計畫

**伺服器（`tests/test_accounts_app_sign_in.py`，用現有的 `tests/accounts_fake_idp.py`）**

- 完整流程：authorize → 假 IdP 登入 → 同意 → 取得授權碼 → token → 用金鑰打 gateway `/v1/models` 成功。
- 拒絕：授權碼第二次兌換（並確認第一把金鑰已撤銷）、過期（注入 clock）、`code_verifier` 錯、
  `redirect_uri` 和發碼時不同、`redirect_uri` 為 `localhost`／非 `/callback`／帶查詢字串／https／
  `127.0.0.1.nip.io`、`code_challenge_method=plain`、沒有 CSRF 的確認、沒有同意直接要碼、
  gate 不通過的使用者、已達金鑰上限。
- 回應：`/app/token` 沒有 `Access-Control-Allow-Origin`；有 `Cache-Control: no-store`；
  錯誤本文只有固定字。
- 隱私：以哨兵字串（sentinel）當金鑰與授權碼跑完整流程，掃描 caplog 與稽核表，確認哨兵不出現
  （同 `test_gateway_telemetry.py` 的做法）。
- 速率限制：第 11 次 `/app/token` 回 429。
- `/health`：有設定 `WHISPERNIB_ACCOUNTS_URL` 才出現 `accounts`；`openapi.yaml` 契約測試與 api-compat 通過。

**App（`tests/test_credentials.py`、`tests/test_app_sign_in.py`）**

- `credentials`：假 keyring 後端的存、取、刪；`NoKeyringError` 時改用檔案，檔案權限 0600
  （Linux 上量 `stat`）；逾時時改用檔案；讀取順序（環境變數 ＞ 儲存區）。
- 搬移：`.env` 在 bundle 目錄、在 repo 根目錄、在設定檔殘留三種；寫入失敗時 `.env` 不變；讀回不符時
  `.env` 不變；`.env` 的其他變數保留；搬移後不再呼叫 `load_dotenv()`。
- 回送監聽：端到端接上**真的帳號服務 + 假 IdP**（in-process，以 httpx 模擬瀏覽器跟著 302 走），
  App 拿到金鑰並存入假後端；`state` 不符的請求不終止監聽；逾時會關閉埠；`log_message` 不寫出授權碼
  （捕捉 stderr 掃哨兵）。
- 設定頁：三種狀態的顯示、環境變數提示、沒有金鑰圈的提示（pytest-qt，同現有 settings 測試）。
- CI：Linux job 在沒有 D-Bus 的容器裡跑，確認走到檔案後備；**Windows MSI build 的 smoke 測試**確認
  打包後 `keyring.get_keyring()` 是 WinVault，並寫入、讀回、刪除一個測試項目
  （`packaging/windows/smoke-expect.json` 加一項）。
- 手動驗收（維護者）：Windows 與 Linux 各一次，對 Entra ID 實際登入、聽寫一次、在網頁看到
  「WhisperNib – <裝置>」這把金鑰、從 App 登出後網頁顯示已撤銷。

## 打包與授權

- `pyproject.toml`、`packaging/windows/requirements.txt` 加 `keyring` 與其相依（Windows 端
  `pywin32-ctypes`；Linux 端 `SecretStorage`、`jeepney`），雜湊鎖定。
- `packaging/windows/licenses/` 與 `notices.py` 加上各套件的授權文字。
- PyInstaller spec：確認 keyring 的 entry point metadata 被收進去（`copy_metadata('keyring')`），
  否則打包後會選不到任何後端，而且**不會報錯**，只會靜靜地走檔案後備，所以 smoke 測試必須斷言後端名稱。

## 落地時要一起改的文件

- `server/DESIGN-accounts.md` 開放問題 4：標為已決定，連到這份文件；〈登入閘門保證什麼〉一表加上
  App 金鑰的 180 天（決定 7）。
- `docs/superpowers/plans/2026-12-09-server-0.3.0.md:429`：從 0.4.0 移除這項，0.3.0 加一個 Task。
- `deploy/compose/README.md`、`.env.example`、`compose.accounts.yaml`：`PUBLIC_URL` 也傳給 gateway；
  `ACCOUNTS_MAX_KEY_DAYS` 沒設就不傳值；新增 `ACCOUNTS_APP_KEY_DAYS`。
- `config_models.py`、`i18n_config_strings.py` 裡「Saving stores it in the .env file」的說明文字。
- `docs/rewrite-specs/settings_window.md` 與它的規格測試：金鑰不再寫 `.env`（依 repo 規則，行為和
  規格、測試一起改）。
