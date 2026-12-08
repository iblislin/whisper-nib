# 模型改名設計筆記：breeze-turbo r3.2 → whisper-turbo-zhtw r3.2（#42）

狀態：設計筆記，**尚未動任何程式碼**。依據是 `main` `c8dccc7` 的檔案（行號以該 commit 為準）、
issue #42 與它的三則留言、#44，以及 `gh release view models-r32` 的唯讀查詢（2026-12-07）。

## 一句話結論

**舊的東西一個都不動，新名稱加在旁邊，程式碼同時認得兩種名稱。** 具體來說：

- GitHub release `models-r32` 與它的四個檔案（含 `SHA256SUMS.txt`）**永遠不改、不刪**：已安裝的 0.2.0
  只認得這個 tag 與這兩個檔名（`src/whisperwriter/models.py:44`、`:54-55` 是寫死在已發佈 binary 裡的常數）。
- 新名稱的 ggml 檔放進**另一個新的 release**（Q3），位元組與舊檔完全相同（sha256 逐一核對）。
- 新版程式把舊檔名當作「同一個模型的別名」：使用者資料夾裡已經下載好的
  `ggml-breeze-turbo-r32-q8_0.bin` 照樣載入、在「下載模型」視窗顯示為「已下載，已驗證」，不會再下載一次。
  **不改檔名、不刪檔、不需要設定檔升級步驟**（Q5）。
- profile `breeze-turbo-r32` 保留為新 profile 的別名（Q7）。
- Hugging Face 不在任何 client 的路徑上（全 repo 搜尋 `iblislin/breeze`、`huggingface.co/iblislin`、
  `-ct2` 皆 0 筆；對照組 `MODELS_TAG` 在 `src/whisperwriter/models.py` 有 4 筆），所以 HF 的兩個新 repo 放在最後，
  等 model card 經使用者看過再上傳。

## 決定事項（引自 #42 留言，本文不再討論）

| 項目 | 決定 |
|---|---|
| 新模型名稱 | `whisper-turbo-zhtw`（不含版本） |
| 這一輪的標記 | `r3.2` |
| HF | 兩個**新的**乾淨 repo：`iblislin/whisper-turbo-zhtw-ct2`（CTranslate2 float16）、`iblislin/whisper-turbo-zhtw-ggml`（ggml，與 GitHub release／MSI 內建檔逐一核對 sha256）；兩者都打 tag `r3.2`，`main` 是目前建議的版本；文件一律寫 `--revision r3.2` |
| 舊 HF repo | `breeze-turbo-r3-ct2`、`breeze-turbo-r32-ct2` 維持 private、不刪、不改名；r3 不處理 |
| 第一優先 | 相容性：舊版 client 與已下載的模型必須照常可用 |

**issue 本文已經過時的兩處**（建議由使用者或 lead 更新 issue，見 Q10）：標題寫的是
`whisper-turbo-zhtw-r32`（後來定案為不含版本）；驗收條件 5 寫「驗證舊 repo id 會轉址到新的」，但決定已改成
「開新 repo、舊 repo 不改名」，所以不會有轉址，也不需要驗證轉址；改成驗證「新 repo 的檔案 sha256 與 release 一致」。

## 現況：每個 client 實際上怎麼找到模型

### 已安裝的 0.2.0 MSI（Windows）

1. **程式本身的更新**：`GET /repos/<舊的私有 repo>/releases?per_page=20`（已安裝的 0.2.0 內建的來源與 token；0.2.2 起的程式改查公開的 `iblislin/whisper-nib`，不帶 token），只看符合
   `^win-v(\d+)\.(\d+)\.(\d+)$` 的 tag（`src/whisperwriter/updater.py:57`，`:123-133`；`models-r32` 被略過，見
   `tests/test_updater.py:57`）。挑 `WhisperWriter-zhTW-<版本>-<變體>.msi`（`src/whisperwriter/updater.py:142-144`、`:193`）。
   程式內更新一律下載 app-only MSI（`src/whisperwriter/updater.py:362-364` 的註解：the app itself always says APP_VARIANT）。
   **MSI 檔名的「變體」是 `q8_0`／`f16`／`app`，不含模型名稱，所以這次改名完全不影響更新流程。**
2. **更新前的模型保全**：執行 app-only MSI 前呼叫 `preserve_bundled_model()`（`src/whisperwriter/main.py:596-599` →
   `src/whisperwriter/models.py:390-429`），只在模型來源是 rc.5 安裝資料夾內的 `bundled` 檔時，用**舊版程式裡的舊名稱**
   複製到模型資料夾。這段程式碼在 0.2.0 binary 裡，新版改不到，也不需要改。
3. **找模型**（`resolve_model()`，`src/whisperwriter/models.py:126-149`）：
   1. 設定檔的 `model_options.whispercpp.model_path` 是一個存在的檔案，而且不是「內建檔」路徑 → `configured`；
   2. 否則取模型資料夾 `%LOCALAPPDATA%\WhisperWriter\models`（`src/whisperwriter/models.py:70-78`）裡**最新**的
      `ggml-*.bin`（排除 VAD 與 `.part`，`src/whisperwriter/models.py:100-119`）→ `models_dir`；
   3. 否則讀 rc.5 安裝資料夾內的 `models\ggml-breeze-turbo-r32.bin`（`src/whisperwriter/models.py:81-86`）→ `bundled`。

   **重點：第 2 步不看檔名，任何 `ggml-*.bin` 都會被載入。** 這是相容性最有利的事實——舊檔名的檔案在新版裡不需要任何處理就能載入。
4. **完整版 MSI 放模型的位置**：rc.6 起，完整版把模型以「目錄名稱」裝進模型資料夾
   （`-d ModelFile=ggml-breeze-turbo-r32-q8_0.bin`，來自 `ci.py model-file`；`packaging/windows/WhisperWriter.wxs:17-29`、
   `:81-87`），是 `Permanent="yes"` 的元件，任何升級與解除安裝都不會移除。
5. **預設設定檔**：MSI 第一次執行時寫入的設定是 `model_path: models/ggml-breeze-turbo-r32.bin`
   （`tools/make_windows_default_config.py:37`、`:48`，即 `models.BUNDLED_RELATIVE`，`src/whisperwriter/models.py:48`）。
   `resolve_model()` 把這個值當作「未設定」（`src/whisperwriter/models.py:130-133`、`:142`）。
6. **下載模型視窗**：`fetch_listing()` 讀 release `models-r32`（`src/whisperwriter/models.py:233-235`，`src/whisperwriter/update_ui.py:513`），
   只列出 `MODEL_ASSETS` 裡**以檔名**比對到的檔案（`src/whisperwriter/models.py:206-230`），下載後用
   `SHA256SUMS.txt` 依**檔名**查 digest（`src/whisperwriter/models.py:315-342`、`src/whisperwriter/updater.py:204-214`）。
   「已經在這台電腦上」的判斷也是依檔名：`local_candidates()`（`src/whisperwriter/models.py:300-312`，
   `src/whisperwriter/update_ui.py:354`）、`is_installed()`（`src/whisperwriter/models.py:238-240`）。

結論：0.2.0 要繼續能「下載模型」，`models-r32` 必須保留 tag 名稱、兩個舊檔名、以及列著那兩個舊檔名的
`SHA256SUMS.txt`。要替換 `SHA256SUMS.txt`（例如在同一個 release 加新檔名）就得先刪再傳，中間會有一段時間
0.2.0 拿到「release 沒有 SHA256SUMS.txt」的錯誤（`src/whisperwriter/models.py:222-225`）——這就是 Q3 建議另開 release 的原因。

目前 `models-r32` 的內容（`gh release view models-r32 --json assets`，2026-12-07）：

| 檔案 | 大小 | sha256 |
|---|---|---|
| `ggml-breeze-turbo-r32-f16.bin` | 1,624,555,275 | `dbe073bb…f054f9` |
| `ggml-breeze-turbo-r32-q8_0.bin` | 874,188,075 | `b671fe55…1898a` |
| `ggml-silero-v6.2.0.bin` | 885,098 | `2aa269b7…f6987` |
| `SHA256SUMS.txt` | 282 | `be90ccb6…d3d3ec` |

iOS repo 的 `docs/STEP1-NOTES.md` 記錄的 f16／q8_0 sha256 與上表相同，所以 iOS 側載用的就是同一份檔案。

### Linux 原始碼版

1. 沒有程式內更新；使用者 `git pull`。
2. 後端預設是 faster-whisper（CTranslate2）。模型來自 profile：`~/.config/whisperwriter/profile` 這個檔案的內容
   （本機目前是 `breeze-turbo-r32`）由 `bin/whisperwriter:23-30` 讀進 `WHISPERWRITER_PROFILE`，
   `ConfigManager.apply_profile()`（`src/whisperwriter/utils.py:230-243`）把 `profiles/<名稱>.yaml` 疊在 `src/config.yaml` 上。
   找不到檔案時只印一行訊息並退回基本設定（`src/whisperwriter/utils.py:235-237`）——**也就是說 profile 檔一旦改名而沒有留別名，
   服務仍會啟動，但會靜默地換成基底模型**，這是 Linux 側最危險的失敗形狀。
3. `profiles/breeze-turbo-r32.yaml:13` 的 `model_path` 是本機的 CT2 資料夾
   `~/.local/share/whisper-models/breeze-turbo-r32`。
4. `bin/whisper-profile:30` 與 `src/whisperwriter/evalset/score.py:121`、`:329` 也都是以 `profiles/<名稱>.yaml` 是否存在來判斷。
5. iOS repo 的 `scripts/eval.py:41` 以 `WHISPERWRITER_PROFILE=breeze-turbo-r32` 匯入桌面版程式碼——別名同樣要涵蓋它。
6. Linux 上若改用 whisper.cpp 後端，`model_path` 是使用者自己寫的絕對路徑，或 `resolve_model()` 的模型資料夾
   （`app_paths.user_data_dir()/models`，`src/whisperwriter/models.py:77-78`），規則與 Windows 相同。

## 清單：舊名稱在哪裡、誰讀它、怎麼相容

「新名稱」欄裡的 ggml 檔名以 Q1／Q2 的建議值 `ggml-whisper-turbo-zhtw-r3.2-<量化>.bin` 書寫。

### A. 程式碼與建置（行為會變的地方）

| # | 位置 | 舊 | 新 | 誰讀它 | 相容做法 |
|---|---|---|---|---|---|
| A1 | `src/whisperwriter/models.py:44` `MODELS_TAG` | `models-r32` | 新 release tag（Q3，建議 `models-whisper-turbo-zhtw-r3.2`） | `fetch_listing()`（`:235`）、`packaging/windows/ci.py:144` `fetch-models` | 舊版 binary 自帶舊常數，繼續讀 `models-r32`；`models-r32` 永不更動。新增 `LEGACY_MODELS_TAG = 'models-r32'` 只給測試與 CI 檢查用 |
| A2 | `src/whisperwriter/models.py:53-56` `MODEL_ASSETS` | `ggml-breeze-turbo-r32-{q8_0,f16}.bin` | `ggml-whisper-turbo-zhtw-r3.2-{q8_0,f16}.bin` | `list_models()`、`is_installed()`、`local_candidates()`、`download_model()`、`preserve_bundled_model()`；`ci.py:56` `MODEL_NAME`；`ci.py model-file` → WiX `ModelFile` | 新增 `LEGACY_FILES = {'q8_0': ('ggml-breeze-turbo-r32-q8_0.bin',), 'f16': (…f16…,)}`；`local_candidates()` 與 `is_installed()` 也找舊檔名，`check_local()` 用新檔名在新 `SHA256SUMS.txt` 的 digest 去比（位元組相同，所以會是 `verified`） |
| A3 | `src/whisperwriter/models.py:47-48` `BUNDLED_FILE`／`BUNDLED_RELATIVE` | `ggml-breeze-turbo-r32.bin` | `ggml-whisper-turbo-zhtw.bin`（不分變體的中性名） | `bundled_model_path()`（`:81-86`）、`resolve_model()` 的「未設定」規則（`:142`）、`tools/make_windows_default_config.py:37`、`ci.py:58` stage、WiX `:73`、`:85` | `resolve_model()` 把**新舊兩個**相對路徑都當「未設定」（0.2.0 寫下的預設設定檔仍是舊值）；`bundled_model_path()` 先找新名、再找舊名（rc.5 安裝資料夾內的檔案）。舊值在設定檔裡留著也無害，**不需要設定檔升級步驟** |
| A4 | `src/whisperwriter/models.py:390-429` `preserve_bundled_model()` | 複製成 `spec.file` | 同左（新名） | 新版程式內更新 | 模型資料夾裡已經有同大小的**舊名**副本時，視為已保全、不再複製（避免 0.8 GB 的重複） |
| A5 | `packaging/windows/WhisperWriter.wxs:73`、`:85` | staged 檔 `models\ggml-breeze-turbo-r32.bin` | `models\ggml-whisper-turbo-zhtw.bin` | WiX 建置 | 只影響建置；使用者電腦上沒有這個檔（rc.6 起被 Exclude） |
| A6 | WiX `ModelFile`（`ci.py model-file`，workflow `:299`、`:376`） | 完整版裝 `ggml-breeze-turbo-r32-q8_0.bin` | 裝 `ggml-whisper-turbo-zhtw-r3.2-q8_0.bin` | 完整版 MSI 安裝 | 舊檔是永久元件，升級不會移除；手動用新完整版覆蓋舊完整版時，資料夾會有新舊兩份相同的檔案（Q6）。**要在 CI 實測**：新完整版裝在 0.2.0 完整版上之後兩個檔都在、程式載入其中之一、沒有 Windows Installer 錯誤 |
| A7 | `.github/workflows/windows-msi.yml:234`、`:278`、`:347`、`:372` | 寫死的舊檔名 | 改由 `ci.py model-file`／`MODEL_NAME` 產生，不再在 YAML 裡拼檔名 | CI | 只影響 CI |
| A8 | `profiles/breeze-turbo-r32.yaml` | 檔名即 profile 名 | `profiles/whisper-turbo-zhtw-r3.2.yaml`（Q2） | `bin/whisperwriter:27-30`、`src/whisperwriter/utils.py:230-243`、`bin/whisper-profile:22-31`、`src/whisperwriter/evalset/score.py:121`、`:329`、iOS `scripts/eval.py:41`、使用者的 `~/.config/whisperwriter/profile` | 舊檔名保留為 git symlink 指向新檔（Q7）；三個讀取端都用「檔案存在」判斷，symlink 會被跟隨。`whisper-profile` 不帶參數時兩個名稱都會列出 |
| A9 | `profiles/breeze-turbo-r32.yaml:13` `model_path` | `~/.local/share/whisper-models/breeze-turbo-r32` | 維持舊路徑（Q8） | faster-whisper | 不動本機資料夾 |
| A10 | `src/whisperwriter/main.py:482-489` 狀態列顯示模型檔名 | 升級者會看到舊檔名 | — | 使用者 | 外觀問題，不影響功能；不處理（Q5 的取捨） |

### B. 顯示文字（不影響行為）

| # | 位置 | 處理 |
|---|---|---|
| B1 | `src/whisperwriter/config_models.py:941`、`src/whisperwriter/i18n_config_strings.py:58`、`src/whisperwriter/whispercpp_backend.py:383`、`translations/whisperwriter_zh_TW.ts:559-560`（及重建 `.qm`） | 範例檔名換成新名；改 source 字串後重跑 `tools/update_translations.py` |
| B2 | `packaging/windows/notices.py:20`、`:37`、`:289-295` | `MODEL_CARD_PATH` 換新路徑；條目名稱改成 `Model: ggml-whisper-turbo-zhtw-r3.2 (… formerly breeze-turbo r3.2; not derived from MediaTek Breeze-ASR-25)`，版本欄 `r32` → `r3.2`；保留「not derived from Breeze-ASR-25」 |
| B3 | 0.2.0 binary 裡的 `MODEL_CARD_URL`（`…/blob/main/docs/models/breeze-turbo-r32.md`） | 已發佈、改不到。**舊路徑留一個短檔，只寫「已改名，請見新路徑」**，否則 0.2.0「關於」頁的連結在轉公開後會 404（Q9） |
| B4 | `docs/models/breeze-turbo-r32.md`（model card） | 移到新路徑（Q9），內容改名、加一節「舊名稱」說明；同一份文字也是 HF 兩個 repo 的 README 底稿 |
| B5 | `README.md:8`、`:159-160`，`README.en.md:8`、`:157-158`，`LICENSING.md:32`、`:65` | 換新名與新連結；「名稱裡的 breeze 指的是…」改寫成「舊名 breeze-turbo，改名原因見 #42」 |
| B6 | `packaging/windows/release-notes.md:65`、`:68` | `breeze-turbo r3.2` → `whisper-turbo-zhtw r3.2（舊名 breeze-turbo r3.2）`，至少保留到 0.3.0 |
| B7 | `docs/models.md:27-43`、`:103-119`，`docs/windows-msi.md:21-22`、`:89`，`docs/whispercpp-backend.md:15`、`:28`，`server/DESIGN.md:30` | 描述**現況**的文件改新名，並各加一句舊名仍被辨識 |
| B8 | `docs/model-settings-design.md:98-99`、`:131-193` | 設計中的 `model_overrides` 以檔名推導的「系列」為鍵（`breeze-turbo-r32`）。尚未實作（`src/` 內 `model_overrides` 0 筆），實作時要讓舊系列名對應到新系列名；本次只在該文件加一行註記 |

### C. 刻意不改的地方

| 位置 | 理由 |
|---|---|
| `src/whisperwriter/prompt_budget.py:113`（HF cache 名稱含 `whisper` 或 `breeze`） | 新 repo 名稱已含 `whisper`；`breeze` 仍需涵蓋 Breeze-ASR-25 與舊快取 |
| `config.zh-TW.yaml:280`、`config.zh-TW.windows.yaml:292`、`tests/fixtures/config_win_v0.1.4.windows.yaml:193` 的註解 | 講的是 r3 的歷史行為；r3 不處理；fixture 是已發佈版本的原樣，不能改 |
| `profiles/breeze.yaml`、`breeze-turbo{,-r2,-r3,-r31}.yaml` | `breeze.yaml` 真的是 Breeze-ASR-25；其餘是歷史輪次，r3 不處理 |
| `docs/PLAN-breeze-turbo-pilot.md`、`docs/IDEA-breeze-on-large-v3.md`、`docs/r4-prep.md`、`docs/rc*-plan.md`、ledger、`tools/gpu-train/*`、`tools/*` 的路徑常數 | 歷史紀錄與訓練端；r4 的命名另案 |
| `src/whisperwriter/updater.py:128`、`:176` docstring 裡的 `models-r32` | 舉例「被略過的 tag」，仍然正確；新 tag 一併加進測試 |
| `assets/whisper-tokenizer.json` | 命中的是詞彙表內容，不是名稱 |

### D. 外部

| 位置 | 處理 |
|---|---|
| GitHub release `models-r32` | 永不更動；release 說明可補一句「舊名稱，新版見 <新 tag>」——**只改說明文字也要使用者同意**，因為那是對外寫入 |
| 新 GitHub release（Q3） | 新檔名 q8_0、f16、VAD（同名 `ggml-silero-v6.2.0.bin`）、`SHA256SUMS.txt`；三個 digest 必須與上表相同 |
| HF `iblislin/whisper-turbo-zhtw-ct2`、`-ggml` | 最後一步；ct2 的 `model.bin` 必須是 `587fffee…9f11`，ggml 必須與 GitHub release 相同 |
| iOS repo | 側載、手動複製檔案，不從這裡下載；profile 別名涵蓋 `scripts/eval.py:41`；改名在 iOS repo 另開 issue |

## 步驟順序

每一步都可以單獨合併，而且合併後任何已安裝版本都不會壞。

1. **程式碼同時認得新舊名稱，常數還是舊的**（不需要任何遠端動作）
   - `LEGACY_FILES`、`LEGACY_MODELS_TAG`、舊 `BUNDLED_RELATIVE` 視為「未設定」、`bundled_model_path()` 認得舊名、
     `local_candidates()`／`is_installed()`／`preserve_bundled_model()` 認得舊名。
   - 這一步之後 `MODEL_ASSETS` 仍是舊檔名，所以行為與 0.2.0 相同；新增的測試先證明「別名」路徑可用。
2. **建立新的 GitHub release**（遠端動作，由使用者或在使用者同意後執行）
   - 從 `models-r32` 下載三個檔，**原位元組**以新檔名上傳到新 tag，產生新 `SHA256SUMS.txt`；
     逐一比對 digest 與上表相同。`models-r32` 一個位元都不動。
3. **切換常數與建置**
   - `MODELS_TAG`、`MODEL_ASSETS`、`BUNDLED_FILE`、WiX staged 名稱、workflow 改由 `ci.py` 產生檔名、`make_windows_default_config.py`
     （跟著常數走，不必手改）、相關測試的常數。CI 的 `fetch-models` 這時才開始讀新 release，所以第 2 步必須先完成。
   - profile 改名＋舊名 symlink。
4. **文件與顯示文字**（B 類全部、model card 移動＋舊路徑短檔、notices、翻譯）。
5. **使用者審閱 model card**（#41 的內容加上本次改名說明）。
6. **HF 上傳，最後一步**：建兩個新 repo、上傳、打 tag `r3.2`、`--revision r3.2` 下載回來核對 sha256。
   之後才把文件裡的 HF 連結從「即將提供」改成實際連結。

## 測試計畫（依驗收條件）

### 條件 1：舊版 client 照常更新、下載、載入

- **單元測試**（`tests/test_updater.py:57`、`:88` 的清單）：新 release tag 對 `tag_version()` 回傳 `None`，
  stable 與 beta 兩個 channel 都測。`TAG_RE` 本身不能改（`src/whisperwriter/updater.py:55-57`），所以這也就是 0.2.0 的行為。
- **CI 唯讀檢查**（新增 `ci.py check-legacy-models`，在 workflow 每次執行）：`models-r32` 存在、
  兩個舊檔名與 VAD 都在、`SHA256SUMS.txt` 列著它們、大小與上表相同。任何人不小心動到舊 release，CI 會紅。
- **CI 升級實測**：在 runner 上安裝 `win-v0.2.0` 的完整版 MSI → 用新版 app-only MSI 升級 → selftest 報告
  `model_source == 'models_dir'`、`model_file == 'ggml-breeze-turbo-r32-q8_0.bin'`、轉寫 jfk.wav 成功。
- `release_by_tag('models-r32')` 的回應用**舊版** `list_models()` 規則解析仍得到兩個模型（以錄下來的 release JSON 當 fixture）。

### 條件 2：已下載的模型不必重新下載；舊設定照常載入

- 模型資料夾只有舊名 q8_0 → `resolve_model()` 回傳它（`models_dir`）。
- 同上 → 新 listing 的 q8_0 列：`local_candidates()` 含舊路徑、`is_installed()` 為真、`check_local()` 用新
  `SHA256SUMS.txt` 比對得到 `verified`、視窗按鈕是「已下載，已驗證」且停用（`src/whisperwriter/update_ui.py:437-449`）。
- 設定 `model_path: models/ggml-breeze-turbo-r32.bin`（0.2.0 的預設值）→ 視為未設定，模型資料夾的檔案勝出。
- 設定 `model_path` 為舊名檔案的絕對路徑 → `configured`。
- rc.5 安裝資料夾內有舊名 `models\ggml-breeze-turbo-r32.bin` ＋ `variant.txt=q8_0` → `bundled`；
  `preserve_bundled_model()` 在模型資料夾已有同大小舊名副本時不複製，沒有時複製成新名。
- 舊名與新名同時存在 → 載入最新的那個、沒有錯誤、下載視窗不重複列出。
- CI：0.2.0 完整版之上安裝新版完整版（A6 的情況）→ 兩個檔都在、selftest 正常、安裝 log 沒有錯誤。

### 條件 3：profile `breeze-turbo-r32` 繼續可用

- `apply_profile('breeze-turbo-r32')` 與 `apply_profile('whisper-turbo-zhtw-r3.2')` 疊出來的設定完全相同。
- `bin/whisper-profile breeze-turbo-r32` 不報錯（以暫存 `HOME` 與假的 `systemctl` 執行）。
- `src/whisperwriter/evalset/score.py` 接受兩個名稱。
- git 確實把舊檔存成 symlink（`git ls-files -s` 的 mode 為 `120000`），避免有人把它換成一份會分岔的複本。

### 條件 4：新安裝只看得到新名稱

- `MODEL_ASSETS`、`BUNDLED_FILE`、`MODELS_TAG`、`notices` 的模型條目、設定說明字串與翻譯都不含 `breeze`。
- 新 release 的 listing 只列新檔名；舊名只出現在 `LEGACY_*` 常數裡（測試斷言「新名出現 N 次」，不只斷言「舊名 0 次」）。
- CI 全新安裝完整版 → 模型資料夾只有新名檔案；預設設定檔的 `model_path` 是新的中性名。
- `whisper-profile` 的列表裡兩個名稱都有，但文件與 README 只寫新名。

### 條件 5：HF 最後做

- 流程檢查，不是程式測試：第 1–4 步合併、使用者看過 model card 之後才上傳。
- 上傳後以 `--revision r3.2` 下載到暫存目錄：ct2 `model.bin` = `587fffee…9f11`；ggml 兩檔 = GitHub release 的 digest。
- 舊 HF repo 仍是 private（唯讀查詢確認）；兩份 model card 互相連結。

## 與 #44（專案改名 WhisperNib）的交互

- **先做 #42，再做 #44。** #42 只動檔名、不動資料夾；#44 動資料夾、不動檔名。兩者分開，每一步都能各自驗證。
- 模型資料夾 `%LOCALAPPDATA%\WhisperWriter\models`（`src/whisperwriter/models.py:76`、WiX `:60-62` 的 `UserDataFolder Name="WhisperWriter"`）
  在 #44 若改名，舊資料夾裡的永久元件模型不會被搬走——`models_dir()` 屆時必須同時看新舊資料夾，或做一次性搬移。
  這是 #44 的設計題，本次只在程式碼留一個「模型可能在哪些資料夾」的單一入口，讓 #44 只改一處。
- `notices.MODEL_CARD_URL` 與 model card 裡的 GitHub 連結：repo 改名後 GitHub 會轉址，所以本次照現在的 repo 名稱寫，不必等 #44。
- 新 release tag 不含專案名稱，#44 不用再改它。
- 模型名稱 `whisper-turbo-zhtw` 不跟著 #44 改（#44 本文已明寫）。

## 待使用者決定的問題（每題附建議）

1. **GitHub release 的 ggml 檔名要不要拿掉版本號？** 建議：**保留輪次**，例如 `ggml-whisper-turbo-zhtw-r3.2-q8_0.bin`。
   HF 有 git revision，但使用者的模型資料夾只是一堆檔案：若 r4 用同一個檔名，`download_model()` 會直接覆蓋 r3.2
   （`src/whisperwriter/models.py:372-374`），`check_local()` 也會把舊輪的檔判為 `mismatch`，兩輪無法並存，使用者也看不出自己用的是哪一輪。
2. **輪次寫 `r3.2` 還是 `r32`？** 建議：`r3.2`，與 HF tag 一致；檔名裡的點在 Windows 與 `is_model_name()` 都沒有問題。
3. **新檔放在另一個 release，還是加進 `models-r32`？** 建議：**另開 release**（tag 建議 `models-whisper-turbo-zhtw-r3.2`，
   刻意不用 `models-r3.2`，以免和 `models-r32` 只差一個點而看錯）。加進舊 release 必須替換 `SHA256SUMS.txt`，
   替換期間 0.2.0 的下載會失敗。代價是更新檢查的 `per_page=20` 清單多佔一格，影響可忽略。
4. **`models-r32` 與程式裡的舊名辨識要保留多久？** 建議：**永久保留**。成本只是一個 release 與幾行常數；
   刪掉的那天，任何還沒升級的 0.2.0 就失去下載模型的能力。
5. **要不要把使用者電腦上已有的舊名檔案改成新名（或寫設定檔升級步驟）？** 建議：**都不要**。`resolve_model()` 本來就不看檔名，
   別名辨識已足以避免重複下載；改名或升級步驟只會增加出錯面。代價是升級者的狀態列仍顯示舊檔名。
6. **手動用新完整版覆蓋舊完整版時，資料夾會有兩份相同的 0.8 GB 檔案，要處理嗎？** 建議：0.2.1 **不自動刪除**，在 release notes
   說明可手動刪除舊名檔；程式內更新走 app-only MSI，不會發生這種情況。若之後要做，做成下載視窗裡由使用者按的「移除重複」按鈕。
7. **profile 別名用 git symlink 還是在程式裡寫別名表？** 建議：**symlink**。profile 是 Linux 原始碼版專用；
   三個讀取端（shell `-f`、`os.path.isfile`、evalset）都會跟隨 symlink，不必改任何程式，也不會分岔。
8. **新 profile 的 `model_path` 要指向新的本機資料夾名嗎？** 建議：**維持** `~/.local/share/whisper-models/breeze-turbo-r32`。
   別名與新 profile 是同一個檔案，改路徑就會讓別名也指向一個還不存在的資料夾。新文件中給新安裝者的 HF 下載指令可用新資料夾名；
   使用者若想改本機資料夾，可以自行 `mv` 後在舊位置留 symlink，再改 profile。
9. **model card 的新路徑？** 建議：`docs/models/whisper-turbo-zhtw-r3.2.md`（每輪一份），舊路徑 `docs/models/breeze-turbo-r32.md`
   留一個只有轉介文字的短檔，因為 0.2.0 的「關於」頁寫死了那個網址。
10. **更新 issue #42 的標題與驗收條件 5？** 建議：要。標題改成 `whisper-turbo-zhtw`（不含版本），條件 5 改成「新 HF repo 的檔案 sha256 與 release 一致；舊 repo 維持 private」。
11. **舊 release `models-r32` 的說明要不要補一句指向新 release？** 建議：補，但屬於對外寫入，等第 2 步一起由使用者確認後執行；檔案本身不動。
