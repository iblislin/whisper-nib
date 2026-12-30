# Windows MSI（whisper.cpp Vulkan 版）

日期：2026-12-02。Phase 2／3：把桌面版打包成給同事用的 Windows 安裝檔。後端用 phase 1 的 whisper.cpp（見 `docs/whispercpp-backend.md`），GPU 走 Vulkan，模型直接包在 MSI 裡。

## 結論（TL;DR）

- `.github/workflows/windows-msi.yml` 在 GitHub Actions（`windows-2022`）上建置：whisper.cpp v1.9.6（Vulkan）→ PyInstaller one-folder → WiX v5 MSI，**每個版本兩到三個 MSI**（rc.5 起，見 `docs/models.md`）：完整版 `q8_0`（內含 q8_0 模型與即時預覽的 adapter，#208）、純程式版 `app`（不含 ggml 模型，模型在程式裡下載），以及**低於 0.2.1 的版本**（0.2.0-rc.5 … 0.2.0 正式版）另外有完整版 `f16`（內含 f16 模型）。同一個 UpgradeCode，所以裝其中一個會取代另一個（各方向都行，下載的模型不受影響）。
- **f16 的過渡期**：0.2.0-rc.4 以前的程式內更新只找「和自己同模型版本」的 MSI，所以 f16 使用者要有 `-f16.msi` 才收得到更新。因此每個**低於 0.2.1** 的版本都照常建置、測試並發佈 `-f16.msi`（檔名與以前完全相同，`updater.msi_asset_name(version, 'f16')`；也在 `SHA256SUMS.txt` 裡）；f16 使用者更新到它之後，新的更新程式改抓 `-app.msi`，更新前先把內建的 f16 模型複製到模型資料夾（`models.preserve_bundled_model`，由 `variant.txt` 決定檔名 `ggml-whisper-turbo-zhtw-r3.2-f16.bin`；模型資料夾已有同大小的舊檔名 `ggml-breeze-turbo-r32-f16.bin` 時不再複製）。**0.2.1 起不再建置 f16 MSI**：workflow 的「Decide the f16 MSI」步驟用 `ci.py f16-wanted --version <版本>`（`F16_UNTIL = (0, 2, 1)`，比較 X.Y.Z 的數字部分，所以 `0.2.1-rc.1` 也沒有）依 **Version and mode 算出的版本**決定，不是手動輸入；之後所有 f16 步驟（下載模型、組裝與建置、裝在完整版之上、發佈）都被略過，下載頁的文字也不再提 f16 安裝檔。手動觸發的測試建置也依版本決定（預設版本 `0.0.<run>` 低於 0.2.1，所以會建 f16；要略過就填 `0.2.1`）。規則由 `tests/test_windows_ci.py::F16Transition` 釘住。
- 推 tag `vX.Y.Z`（或 `vX.Y.Z-rc.N`）就會建置所有 MSI、測試、放進同名的草稿 prerelease。Linux 和伺服器的檔案也到齊後，草稿才公開（#561，見 [`server-release.md`](server-release.md#three-workflows-one-page)）（標題「WhisperNib X.Y.Z」，#32 起不再寫「(Windows)」：一個 release 涵蓋 Windows、Linux 與伺服器），附上該 commit 的原始碼 zip 與涵蓋**所有**資產的 `SHA256SUMS.txt`（最後上傳）。手動觸發（`workflow_dispatch`）只建置與測試，不發佈。**0.3.0 以前的 tag 是 `win-vX.Y.Z`**，手動推 `win-v…` 仍然照舊觸發同一個 workflow；0.3.x 的每個 `v…` release 另外有一個 `win-v…` 鏡像，0.4.0 起沒有了，見「Release tag」。
- CI 的 runner 沒有 GPU，所以 CI 只能證明：bundle 完整、whisper-server 在 CPU 上轉寫得出 jfk.wav、凍結後的 app 讀得到設定並完成後處理（含 OpenCC）、app 被強制結束時 whisper-server 會一起結束、MSI 能以一般使用者身分安裝／升級／移除。**Vulkan 在真的 AMD 顯示卡上的正確性與速度沒有驗證過。**

## 安裝後的配置

| 位置 | 內容 |
|---|---|
| `%LOCALAPPDATA%\Programs\WhisperNib\WhisperNib.exe` | PyInstaller 的執行檔（視窗程式，沒有主控台） |
| `…\_internal\` | Python、PySide6（Qt 6）、pydantic／pydantic-core（設定的 schema，`src/whispernib/config_models.py`）、assets、`default-config.yaml`、OpenCC 字典 |
| `…\_internal\PySide6\plugins\` | 只留 `platforms`（`qwindows.dll`）、`styles`、`imageformats`、`iconengines` 等 Widgets 用得到的；`whisperwriter.spec` 依 `packaging/windows/bundle_prune.py` 刪掉 `opengl32sw.dll`（約 20 MB）、Qt Quick／Qml／Pdf、`platforminputcontexts` 與 `tls`（#15，見下方「bundle 瘦身」）。Windows 的中文輸入法（IME）由 `qwindows.dll` 本身處理，不需要任何 input-context plugin |
| `…\_internal\assets\whisper-tokenizer.json`、`…\_internal\tokenizers\` | 0.2.0-rc.6 起：設定視窗的 token 計數器（初始提示詞、自訂詞彙；`src/whispernib/prompt_budget.py`）用的多語系 Whisper tokenizer（MIT，取自 openai/whisper-large-v3-turbo）與 Hugging Face `tokenizers` 套件（Apache-2.0）。Windows 安裝版沒有 Hugging Face 模型快取，所以計數器讀這個檔案。套件只給格式不同的檔案用（#381）；`huggingface_hub` 仍不放進 bundle（`tokenizers` 只在 `from_pretrained` 才用到它），但鎖定檔為了 `pip check` 還是列了它和它的相依套件。凍結後的 `--selftest` 會數 `TOKEN_PROBE`（`Claude Code, glab snippet, MCP`）並回報 token 數，CI 與 `smoke-expect.json` 的 `token_probe_count`（11）比對 |
| `…\_internal\keyring-*.dist-info\`、`…\_internal\keyring\`、`…\_internal\win32ctypes\` | 0.3.0 起（#48）：API 金鑰存在 Windows 認證管理員，靠 `keyring`（MIT）與 `pywin32-ctypes`（BSD-3-Clause）。keyring 用自己 dist-info 裡的 entry point 找後端；打包時漏掉這份 metadata，程式不會出錯，而是靜靜地退回 0600 檔案，所以 `whisperwriter.spec` 用 `copy_metadata('keyring')` 收進來，凍結後的 `--selftest` 回報 `keyring_backend`（`keyring.get_keyring()` 的類別名稱）與 `keyring_roundtrip`（寫入、讀回、刪除一個暫時項目 `WhisperNib-selftest`），CI 與 `smoke-expect.json` 比對（`WinVaultKeyring`、`true`）。Linux 專用的 SecretStorage、jeepney、cryptography 不進 MSI |
| `comtypes`（在執行檔裡，磁碟上沒有資料夾） | #85：精準取代修正文字用的 UI Automation，靠 `comtypes`（MIT），只鎖在 Windows。一般的用法 `comtypes.client.GetModule()` 會在自己的資料夾產生 Python 模組，在這裡就是寫進安裝資料夾；程式改在 `src/whispernib/accessibility/uia_com.py` 直接宣告需要的介面，`whisperwriter.spec` 也排除 `comtypes.client`。凍結後的 `--selftest` 回報 `accessibility`（後端起得來、沒有產生任何東西），CI 會檢查（`ci.check_accessibility`） |
| `…\whisper.cpp\` | `whisper-server.exe`、`whisper.dll`、`ggml*.dll`（CPU 指令集變體 `ggml-cpu-*.dll` 七個：x64、sse42、sandybridge、haswell、skylakex、icelake、alderlake，#15 起不帶 cannonlake 與 cascadelake；`ggml-vulkan.dll`）、MSVC runtime DLL |
| `…\ffmpeg\` | 0.3.0 起（#14，「逐字稿」視窗）：只能解碼的 LGPL FFmpeg：`ffmpeg.exe`、`avcodec-*.dll`、`avformat-*.dll`、`avutil-*.dll`、`swresample-*.dll`、`avfilter-*.dll`（動態連結，可自行替換），以及 `CONFIGURE.txt`（configure 參數）、`SOURCE.txt`（版本、原始碼 tarball 的網址與 SHA-256）、`COPYING.LGPLv2.1`、`MINGW-W64-RUNTIME.txt`、`GCC-RUNTIME-EXCEPTION.txt`。程式只在這裡找（`src/whispernib/transcripts/media.py` 的 `BUNDLED_FFMPEG`）。見下方「FFmpeg（#14）」 |
| `…\app-audio\` | #376：`app-audio-helper.exe`，錄下一個程式的聲音。它的授權文字在 `licenses\THIRD_PARTY_NOTICES.txt`。見下方「錄音小工具（#376）」 |
| `%LOCALAPPDATA%\WhisperNib\models\ggml-whisper-turbo-zhtw-r7.1-q8_0.bin`（#177 起內附的是 r7.1，#152 到 #177 是 r6，#78 到 #152 是 r4，更早是 `ggml-whisper-turbo-zhtw-r3.2-q8_0.bin`；f16 版是 `-f16.bin`；0.2.0 以前的完整版裝的是舊檔名 `ggml-breeze-turbo-r32-q8_0.bin`，程式照樣認得，#42） | 0.2.0-rc.6 起，完整版把內建的模型裝在**使用者的模型資料夾**（和程式內「下載模型」存放的地方相同），檔名與下載的相同；它是 WiX 的**永久元件**（`Permanent="yes"`），所以升級（兩個方向都一樣：手動把純程式版裝在完整版上也不會刪掉它）與解除安裝都不動它，解除安裝後要自己刪（0.8–1.5 GB）。CI 的「裝純程式版在完整版上」步驟斷言模型還在、而且程式選中它，解除安裝步驟斷言它還在；0.2.2 起另外實測「先裝上一個公開版本的完整版／純程式版，再裝這次建置的 MSI」（`ci.py previous-upgrade-test`，#6，見下方建置流程）：模型留著並被使用。（原本從 `win-v0.2.0` 完整版升級的 `legacy-upgrade-test` 已移除：0.2.0 的安裝檔內嵌舊的更新權杖，不放在這個公開 repo。）**純程式版沒有這個元件**；解析順序見 `docs/models.md` |
| `%LOCALAPPDATA%\WhisperNib\models\whisper-turbo-zhtw-r7.1-blockcausal1-adapter-v2.gguf` | #208：`q8_0` 完整版另外內附即時預覽的 encoder adapter（47,217,472 bytes，Apache-2.0，見 [`models/whisper-turbo-zhtw-blockcausal1-adapter.md`](models/whisper-turbo-zhtw-blockcausal1-adapter.md)），做法和模型相同：裝在模型資料夾、**永久元件**，所以純程式版的更新與解除安裝都不動它。f16 MSI 與 `-app.msi` 沒有。檔名來自 `models.ADAPTER_ASSETS`；它自己的 release tag 與 SHA-256 釘在 `packaging/windows/ci.py`（`ADAPTER_PINS`），換最新一輪模型時沒有釘上就建置失敗。`fetch-models` 對 release 的 `SHA256SUMS.txt` 與釘住的值各核對一次；`install-test` 在完整版安裝後、純程式版裝上去後、`uninstall-test` 在解除安裝後，都核對它還在而且 SHA-256 相同；`smoke-stream` 用 staged 的 server、模型與 adapter 在 CPU 上送一次 `/stream` 請求 |
| `…\models\ggml-breeze-turbo-r32.bin` | **rc.5 的完整版**才把模型放在安裝資料夾（rc.6 起的 MSI 不再有這個檔案，但程式仍會讀到它，直到那個安裝被取代）。CI 的 staged 資料夾用不分變體的 `models\ggml-whisper-turbo-zhtw.bin`（#42 以前是上面的舊名），MSI 從那裡取檔、換成上面的名稱裝進模型資料夾。檔名不帶 q8_0／f16，換版本時設定檔不用改 |
| `…\models\ggml-silero-v6.0.0.bin`、`variant.txt` | VAD 模型（兩種 MSI 都有）。下載位址與 SHA-256 釘在 `packaging/linux/pins.env`，和 AppImage 共用；`variant.txt` 寫 `q8_0`、`f16`（低於 0.2.1 的版本才有 f16 MSI）或 `app`；免安裝版 zip 裡寫 `portable`（見「免安裝版 zip」） |
| `%APPDATA%\WhisperNib\config.yaml` | 使用者設定；第一次啟動時從 `default-config.yaml` 複製，之後不再覆蓋 |
| `%APPDATA%\WhisperNib\whispernib.log`（＋`.1`、`.2`） | stdout／stderr（視窗程式沒有主控台）。約 2 MB 換檔；舊版留下的大檔只保留最後約 2 MB。0.5.0 以前叫 `whisperwriter.log`；打開記錄時，舊名的檔案改名成 `.1` 起的舊檔（#540，`rotating_log.py`），所以下次換檔前編號可能超過 `.2`。改不了名時先繼續寫舊名，下次啟動再試。「輸出到終端機」開著時含轉寫文字；新安裝預設關閉。關著時仍會記下轉寫過的檔案名稱與路徑 |
| `%APPDATA%\WhisperNib\logs\whisper-server.log`（＋`.1` 到 `.5`） | 0.1.2 起：whisper-server 的輸出與 backend 事件（裝置、flash attention、重啟、每次聽寫的字數），**不含轉寫文字**；約 2 MB 換檔。系統匣「開啟記錄資料夾」開這裡。見 `docs/whispercpp-backend.md`「記錄檔」 |
| `%APPDATA%\WhisperNib\recordings\` | 最近 500 段錄音與 `index.tsv`（修正視窗要用） |
| `%APPDATA%\WhisperNib\profiles\` | #43：個人 profile 資料夾（不會自動建立；`WHISPERWRITER_PROFILES_DIR` 可改位置）。Windows 沒有 `whisper-profile`，用環境變數 `WHISPERWRITER_PROFILE=<名稱>` 選 profile |
| `…\_internal\build-info.json` | 0.1.3 起：`{"version", "commit"}`，CI 由 tag／dispatch 的版本號產生；更新程式拿它比對 |
| `…\_internal\update-token` | 0.1.3–0.2.1 才有：唯讀的 fine-grained token。**0.2.2 起不再內嵌任何 token**，這個檔案不存在（CI 的 selftest 斷言 `update_token: absent`）。見「應用程式內更新」 |
| `%LOCALAPPDATA%\WhisperNib\updates\` | 0.1.3 起：下載的更新 MSI（只留最新一個）；0.2.2 起（#77）啟動 msiexec 前寫的 `pending-update.json`（舊版 helper 寫的 `last-update.json` 仍會讀） |
| `%APPDATA%\WhisperNib\logs\msiexec-update.log` | 0.1.3 起：msiexec 的詳細記錄（0.2.1 以前另有 helper 的 `updater.log`） |

**資料夾的名稱（#44）**：上表與本文其他地方寫的 `%APPDATA%\WhisperNib`、`%LOCALAPPDATA%\WhisperNib` 是全新安裝的名稱；已經有資料的電腦沿用 `%APPDATA%\WhisperWriter`、`%LOCALAPPDATA%\WhisperWriter`（`app_paths.app_dir_candidates()`，不搬移、不複製），所以讀成「實際使用的那一個」。從舊版升級時，舊的 `%LOCALAPPDATA%\Programs\WhisperWriter-zhTW\WhisperWriter.exe` 是一個轉接程式（`packaging/windows/shim/LegacyPathShim.cs`），只啟動新 exe。設計與決定見 `docs/project-rename-design.md`。

路徑解析集中在 `src/whispernib/app_paths.py`：開發環境（Linux 與從原始碼跑的 Windows）**完全照舊**，設定仍是相對路徑 `src/config.yaml`；只有 `sys.frozen` 時才改用 `%APPDATA%`。`model_options.whispercpp` 的三個路徑若是相對路徑，一律相對於安裝目錄（開發時是 repo 根目錄）。

### 預設設定怎麼來的

`tools/make_windows_default_config.py` 從追蹤中的 `config.zh-TW.windows.yaml`（不是 gitignore 的 `src/config.yaml`）讀出中性的詞彙設定（hotwords 與 replacements 都是空的，#43）、OpenCC 設定與右 Ctrl 聽寫鍵，再覆寫：`recording_mode: continuous`（2026-12-15 起新安裝預設「連續」）、`use_api: false`、whispercpp 的相對路徑、`device: gpu`、`suppress_nst: true`（VAD-C ＋ `-sns`，同 phase 1）、`misc.save_recordings: 500`、`correction_popup.hotkey: win+q`。template 的註解不會帶過去，檔頭改成給同事看的說明。

### 不放進 Windows bundle 的套件

程式不用 faster_whisper、ctranslate2、torch、onnxruntime，建置用的 venv 也沒裝它們（`packaging/windows/requirements.txt` 是含 hash 的完整鎖定）。PyInstaller spec 仍把它們列為 `excludes`，在別的 venv 裡建置時也不會帶進去。

### OpenCC

Windows 沒有 `opencc` 命令列工具，`convert_with_opencc()` 本來就會退回 PyPI 的 `opencc` 套件（PR #1 那時加的）。bundle 用 `collect_data_files('opencc')` 帶上字典。`tests/test_windows_default_config.py` 在這台 Linux 上把同一批文字分別送進 CLI 與 PyPI 套件，s2tw／s2twp／t2s 與完整後處理結果都相同；CI 的 selftest 再在 Windows 上比對 `packaging/windows/smoke-expect.json` 的固定字串。

### bundle 瘦身（#15）

規則在 `packaging/windows/bundle_prune.py`（spec 只呼叫 `keep()`），`tests/test_windows_ci.py` 的 `BundlePrune` 拿 0.2.3 純程式版 MSI 的實際檔案清單（`tests/fixtures/msi-0.2.3-app-files.tsv`，從 MSI 的 File／Component／Directory 表讀出）逐檔核對刪掉哪些。`upx=False` 與不 strip 維持不變（防毒誤判、Qt DLL 相容性；MSVC 編的 DLL 除錯資訊本來就在不隨包的 `.pdb`）。

| 刪掉的 | 0.2.3 解開後的大小 | 為什麼可以刪 |
|---|---|---|
| Qt 的 OpenSSL（`libssl-3-x64.dll`、`libcrypto-3-x64.dll`）與 `PySide6\plugins\tls\` 三個 TLS backend | 8.49 MiB | 只有 Qt 的 `qopensslbackend.dll` 會用 `LoadLibrary` 載入 `-x64` 那份（沒有任何檔案靜態 import 它，除了 `libssl-3-x64` 自己 import `libcrypto-3-x64`）。程式的 QtNetwork 只用 `QLocalServer`／`QLocalSocket`（單一執行個體與修正視窗的 IPC），從不建立 `QSslSocket`。Python 自己那份 `libssl-3.dll`／`libcrypto-3.dll`（`_ssl.pyd`、`_hashlib.pyd` import 它；更新程式與模型下載走 `urllib` ＋ `truststore` 的 HTTPS）**保留** |
| `opencc` wheel 的 `clib\bin\`、`clib\include\`、`clib\lib\`（命令列工具、C++ 標頭、靜態程式庫 `opencc.lib` 5.7 MB 與 `marisa.lib`、cmake／pkg-config 檔），34 個檔案 | 7.55 MiB | 凍結的程式一律走套件（`opencc_clib` 擴充模組 ＋ `clib\share` 的字典），從不執行 `opencc` 指令（見上方「OpenCC」）；`.lib` 只在連結時用。`opencc_clib*.pyd`、`opencc.libs\msvcp140-*.dll` 與 `clib\share\` 全部保留，CI 的 selftest 照樣比對 `smoke-expect.json` 的轉換結果 |
| whisper.cpp 的 `ggml-cpu-cannonlake.dll`、`ggml-cpu-cascadelake.dll`（`ci.py stage` 不複製，`STAGE_DROPPED_CPU_VARIANTS`） | 1.96 MiB | 見下方「CPU 變體的取捨」 |

**CPU 變體的取捨。** `whisper-server` 啟動時 `ggml_backend_load_best()` 載入同資料夾的每個 `ggml-cpu-*.dll`，問每個的分數、留最高分的；CPU 缺任何一個該變體編譯時要求的指令集，分數就是 0，而基線 `ggml-cpu-x64.dll` 什麼都不要求，在任何 x86-64 CPU 上至少 1 分（whisper.cpp v1.9.6 的 `ggml/src/ggml-backend-reg.cpp`、`ggml/src/ggml-cpu/arch/x86/cpu-feats.cpp`）。所以少帶一個變體，原本用它的 CPU 只會改用次佳的變體：**變慢，不會出錯**；`ci.py stage` 在有任何 CPU 變體時斷言基線一定在。MSVC 建置本來就只產生九個（ivybridge、piledriver、cooperlake、zen4、sapphirerapids 只有非 MSVC 才編）。

| 拿掉的 | 用它的 CPU | 改用 | 代價 |
|---|---|---|---|
| cannonlake（AVX-512 ＋ VBMI） | Cannon Lake 只出過兩顆低階筆電 CPU；Ice Lake 以後與 Zen 4／5 同時有 VNNI，本來就選 icelake | skylakex | 幾乎沒有人用到 |
| cascadelake（AVX-512 ＋ VNNI） | 第二代 Xeon Scalable、Xeon W-2200／3200、Core X（10 代 HEDT）伺服器與工作站 | skylakex | 量化模型的內積少了 AVX-512 VNNI，CPU 推論變慢；這類機器多半有獨立顯卡走 Vulkan |

保留 x64（基線）、sse42（沒有 AVX 的 Celeron／Pentium／Atom 筆電）、sandybridge（只有 AVX：GTX 1650 測試機目前載入的就是它）、haswell（AVX2：Zen 1–3 與大部分 Intel 桌機）、skylakex、icelake（Ice Lake／Tiger Lake／Rocket Lake 與 Zen 4／5）、alderlake（AVX-VNNI：12 代以後的 Intel 消費級）。

**看過但沒刪的。**

- `tokenizers`（`tokenizers.pyd` 7.2 MB）：計數器平常不用它，也不讀 `whisper-tokenizer.json`。它查 `assets/whisper-tokens.bin` 這張表（#381）。表由 `tools/make_token_table.py` 產生，換了 tokenizer 要重做。別的 Whisper `tokenizer.json` 由 `whispercpp_tokens.read_merges` 讀。只有格式不同的 `tokenizer.json` 才交給這個套件。用 5 份 Whisper 的 `tokenizer.json` 比對過。每份比對 `docs/` 的 23,034 行和 20,000 筆隨機文字。只有寫著 `<|zh|>` 這類特殊記號的文字，計數不同。
- `numpy.libs\libscipy_openblas64_-*.dll`（19.5 MB，0.2.3 最大的 Python 端檔案；#15 原本推測的「19 MB whisper.cpp CPU 變體」其實是它）：numpy 的 `_multiarray_umath` 連結它，拿掉 numpy 就無法 import。

## 修正視窗的快捷鍵（Windows）

- 設定鍵 `correction_popup.hotkey`，預設 `win+q`。註冊失敗（Windows 搜尋佔著 Win+Q 是常態）就自動改用 **Ctrl+Alt+Q**，並用系統匣通知說出目前的快捷鍵。邏輯是 `src/whispernib/win_hotkey.py` 的 `choose_hotkey()`。
- 系統匣選單「**啟用 Win+Q**」：說明 Windows 搜尋會改用 Win+S → 把 `Q` **合併**進 `HKCU\Software\Microsoft\Windows\CurrentVersion\Explorer\Advanced` 的 `DisabledHotkeys`（REG_SZ；原有字母保留；值不是字串時拒絕改動）→ 問要不要重新載入檔案總管（對話框明講「不是重新開機」、工作列和桌面圖示會消失一兩秒、只有檔案總管資料夾視窗會被關閉）→ 同意就 `taskkill explorer.exe` 再啟動，3 秒後重新註冊 Win+Q。不需要系統管理員權限；MSI 本身不碰登錄檔。

## whisper-server 跟著 app 一起結束

`src/whispernib/win_job.py` 建一個 `JOB_OBJECT_LIMIT_KILL_ON_JOB_CLOSE` 的 Job Object，`WhisperCppServer.start()` 啟動 server 後立刻把它放進去。job 的 handle 只有 app 持有、不可繼承、永不關閉，所以 app 不論怎麼結束（含當機、工作管理員「結束工作」），核心關掉 handle 時就會殺掉 server。CI 的 `smoke-kill` 以 `TerminateProcess` 結束 app，確認 server 的 PID 隨之消失。綁定失敗只會記錄警告，server 照常使用。

## 視窗與關閉行為（0.1.1）

0.1.0 的回報：沒有辦法關閉或最小化設定視窗而不讓程式一起結束。原因有四個，各自的修法：

| 原因 | 修法 |
|---|---|
| `BaseWindow` 一律無邊框、固定大小（沒有標題列、沒有最小化／縮放，只有自己畫的 ×） | `BaseWindow.FRAMELESS` 旗標；只有 `SettingsWindow` 設成 `False`，用平台原生標題列，可縮放。主視窗、狀態視窗維持無邊框（狀態視窗的 × 有 NoFocus 的理由，不動） |
| 主視窗的 × 發出 `closeApp` → `exit_app`，整個程式結束 | 改成 `closedToTray`：只隱藏，第一次（每次執行）用 `notify()` 跳系統匣通知；結束只剩系統匣選單的 Exit。系統匣圖示雙擊 → 顯示主視窗 |
| `quitOnLastWindowClosed` 預設為 True：按 Start 後主視窗隱藏，關掉設定視窗就是最後一個可見視窗，Qt 直接結束程式 | `main.keep_running_without_windows()` 在建立 `QApplication` 後立刻設成 False |
| 設定視窗固定 700×700，在 125～150％縮放的 1080p 螢幕上下方按鈕在畫面外；每次關閉都問 | 初始大小取 `min(700, availableGeometry − 邊框預留)`，可縮放（最小 560×420，同樣受螢幕限制）；每個分頁包在 `QScrollArea`；按鈕列 Reset／Save／**關閉**；沒變更就直接關，有變更才問 |

變更偵測（`SettingsWindow.has_unsaved_changes()`）比對的是視窗建立後（以及 Reset、存檔、放棄變更後）各個輸入元件的**快照**，不是和 `ConfigManager` 的值逐項比：API key 欄位永遠是空的（#48 起金鑰存在作業系統的認證儲存區，欄位只接受輸入，不會把已存的金鑰放回畫面），設定檔裡也沒有，逐項比對的話沒碰過的視窗會因為儲存區裡有金鑰而被當成「有變更」。

首次執行（沒有 `config.yaml`，只有設定視窗）：關閉設定視窗（沒改或選擇放棄變更）照舊走 `on_settings_closed()`，跳出「使用預設值」的訊息後 `initialize_components()` 建立系統匣圖示與主視窗，所以不會留下沒有視窗也沒有系統匣圖示的程序。MSI 版第一次啟動就會從 `default-config.yaml` 複製出 `config.yaml`，實際上不會走到這條路，它只出現在從原始碼執行的全新 checkout。

沒有驗證的部分：CI 沒有互動式桌面，原生標題列、縮放、125～150％縮放下的實際外觀、系統匣通知與雙擊，都只有 offscreen 的 Qt 測試（`tests/test_window_lifecycle.py`），沒有在真的 Windows 桌面上看過。

## Intel 內建顯示晶片（0.1.2）

細節在 `docs/whispercpp-backend.md`「Intel 內建顯示晶片」。對 MSI 版的影響：

- 設定 `model_options.whispercpp.flash_attn: auto | on | off`（預設 `auto`，Intel 上傳 `-nfa`）；設定視窗 whispercpp 區段可以選。新的 `default-config.yaml` 明寫 `flash_attn: auto`；從 0.1.1 升級時保留的舊 `config.yaml` 沒有這個鍵，用 schema 預設值（同樣是 `auto`）。
- 0.1.2 曾在 Intel ＋ q8_0 時跳通知建議改裝 f16；**0.1.4 已移除**：q8_0 與 f16 在 Intel Iris Xe 上都可以用（q8_0 已於 2026-12-03 在真機確認；whisper.cpp #3047 在 v1.9.6 之前就已修正）。萬一量化模型在某張顯示卡上轉寫出亂碼，文件上記載的緩解辦法是環境變數 `GGML_VK_DISABLE_INTEGER_DOT_PRODUCT=1`。
- whisper-server 在 GPU 上掛掉時改用 CPU 重送並通知；之後這次執行都在 CPU。
- 記錄檔 `%APPDATA%\WhisperNib\logs\whisper-server.log`，系統匣「開啟記錄資料夾」。CI 的 selftest 檢查這個檔案存在、同時有 server 輸出與 backend 事件，並印出裝置與 flash attention 相關的行；`--selftest` 的 JSON 報告多了 `device_name`、`vendor`、`flash_attn`、`server_log`。
- **沒有在 Iris Xe 上驗證過**：CI 沒有 GPU，這台開發機是 NVIDIA。

## 應用程式內更新（0.1.3）

使用者決定（2026-12-08，#44）：**0.2.2 起 release 發佈在新的公開 repo `iblislin/whisper-nib`，更新程式只查這一個來源、不帶任何 token**（`updater.SOURCES`，`send_token=False`）。0.2.0／0.2.1（以及更早的 0.1.x）的安裝仍用內建的 token 查舊的私有 repo，直到它們升級到 0.2.2；兩邊同時上架由維護者在本機手動完成，不放在 CI（見 `docs/project-rename-design.md`）。

- **沒有 token（0.2.2 起）**：repo 是公開的，release 清單與 asset 都不需要認證，所以建置不再內嵌 token：workflow 沒有 secret、Freeze 步驟不寫 `update-token`、PyInstaller spec 不收它，`updater.availability()` 也不再要求 token。所有請求都不帶 `Authorization`；轉址規則（`redirect_headers()`）與 401 重試（`Updater._open`）留著，因為 `Updater` 仍接受 token 參數（舊來源或測試用），但出貨的來源清單沒有任何一個會收到它。`tests/test_updater.py` 釘住：來源只有新 repo、任何請求都不帶 `Authorization`、workflow 與 spec 不再提到 token。（0.1.3–0.2.1 的說明：fine-grained PAT 由 CI 寫入 `_internal\update-token`，拿到 MSI 的人都取得出來，所以只能唯讀、只限那個 repo、設到期日。）
- **版本**：bundle 沒有其他地方記版本，所以 `ci.py build-info` 由 tag（或 dispatch 的 `version`，預設 `0.0.<run>`）產生 `_internal\build-info.json`。**模型版本**讀安裝目錄的 `models\variant.txt`（`ci.py stage` 寫的）。
- **檢查**：程式啟動、系統匣圖示出現且模型載入完成後 15 秒，之後每 24 小時；設定 `updates.auto_check: false` 關掉自動檢查，系統匣「**檢查更新**」隨時可以手動檢查。`GET /repos/iblislin/whisper-nib/releases?per_page=20`（不帶 `Authorization`），只看 `vX.Y.Z` 與 `win-vX.Y.Z`（0.3.0 起；同一個版本兩種 tag 都有時視為**同一個版本**，只提供一次，資產取 `v` release 的；略過 `models-whisper-turbo-zhtw-r3.2`、`models-r32` 這類模型 release 與草稿），取高於目前版本、**同時有純程式版（`-app.msi`，rc.5 起更新一律下載這一個）的 MSI 與 `SHA256SUMS.txt`** 的最高版本（workflow 最後才上傳 `SHA256SUMS.txt`，所以發佈到一半的 release 不會被選中）。
- **更新頻道（`updates.channel: stable | beta`，預設 `stable`）**：`stable` 只看 `^win-v(\d+)\.(\d+)\.(\d+)$` 與 `^v(\d+)\.(\d+)\.(\d+)$` 的 tag（`win-v` 那條 regex 不能改：已發佈的 0.1.3／0.1.4 就是靠它忽略 `-rc` tag，`updater.TAG_RE` 原封不動，`v` 的是另外的常數）；`beta` 另外接受 `^win-v(\d+)\.(\d+)\.(\d+)-rc\.(\d+)$` 與 `^v(\d+)\.(\d+)\.(\d+)-rc\.(\d+)$`。其他 tag（`models-r32`、沒有 patch 的 `v1.0`、`vX.Y.Z-beta`）一律略過。版本依 semver 優先順序比較：0.1.4 < 0.2.0-rc.0 < 0.2.0-rc.1 < 0.2.0-rc.2 < 0.2.0。已安裝的版本本身可以是 rc（`build-info.json` 的 `0.2.0-rc.1`）；裝了 rc 的 stable 頻道只會被提供對應的正式版（0.2.0）或更新的，不會被提供較舊的版本。設定視窗 Updates 分頁改頻道，套用後立即生效、不必重新啟動（#209）：新頻道不提供的已公告版本（例如切回 stable 後的 rc）會撤回，並立刻檢查一次。
- **通知**：有新版本時跳一次「有新版本 X.Y.Z 可以更新」，系統匣選單多出「**更新到 X.Y.Z…**」。**按下並確認之前不會下載任何東西。**
- **在「更新」頁上（0.3.4 起，#144）**：詢問、下載、失敗與「重試」都在設定視窗的「更新」頁，不再開別的視窗；系統匣的項目與通知會把視窗打開在這一頁（視窗還不存在就建立）。`update_ui.UpdateController` 只公布狀態（`state`：idle、checking、available、asking、downloading、verifying、waiting、installing、failed、cancelled，與 `progress`、`failure`、`blockers`），`ui/updates_block.py` 照著畫，所以換頁、關視窗不影響下載，再打開也是對的。例外：「下次重新開機後會打不開」的警告（#133）仍是自己的視窗。
- **安裝前先等使用者**：安裝會結束程式。0.3.3 以前，下載一完成就結束：Windows 版正在錄的音與還沒輸入的文字會遺失，AppImage 會中斷錄音；檔案轉寫變成「中斷」；改了沒套用的設定直接不見。現在 `update_blockers.find()` 列出還沒做完的事（錄音到文字輸入或貼上完成、因為螢幕鎖定等原因沒有貼出而留在剪貼簿的文字（等到解鎖，再給兩分鐘；Linux 的剪貼簿由一個程序提供，程式結束後可能就沒了）、檔案轉寫、音訊匯出、模型下載、模型載入、沒套用的設定、正在輸入的修正、開著的詢問視窗），有任何一項就停在 waiting，每 0.5 秒再看一次，頁面寫出在等什麼，並可以「取消更新」；全部完成後重做一次安裝前的檢查（模型可能換了），再安裝。沒套用的設定選擇在最後一步等，而不是下載前先問，因為下載途中也可能去改設定，一個檢查就涵蓋兩種情況。
- **大小的寫法（#143）**：1 MB ＝ 1,000,000 bytes、一位小數，全部用 fomantic-qt 下載列的 `format_size`／`format_progress`。每次讀 64 KiB，`updater.LimitedProgress` 在 worker 端限制成最多每 0.1 秒回報一次（第一筆與最後一筆一定會報）。
- **更新**：在頁面上確認（大小、更新內容的連結）→ 檢查磁碟空間（約 MSI 大小 ×2 ＋ 256 MB）→ `GET /releases/assets/{id}`、`Accept: application/octet-stream` 下載 `SHA256SUMS.txt` 與 MSI（進度在同一頁，可取消；取消或失敗會刪掉 `.part`）→ 核對 SHA-256 → 存到 `%LOCALAPPDATA%\WhisperNib\updates\`（舊的 MSI 刪掉）→ 如果正在用的是完整版內建的模型，先把它複製到模型資料夾（`models.preserve_bundled_model`，複製失敗就中止更新）→ `updater.install_and_exit()`：寫 `pending-update.json` → 釋放安裝目錄裡的一切（`cleanup()` 停掉並等 whisper-server 結束、熱鍵、single-instance lock、系統匣圖示）→ 啟動 msiexec → 程序立刻結束（`os._exit`）。
- **從下載完成到程式結束（#250）**：這段時間沒有百分比可說，所以「更新」頁改成不顯示數字的進度條（fomantic-qt 的 `sliding`）加上四個步驟（下載、檢查檔案、關閉語音引擎、啟動安裝程式，`ui/update_steps.py`），等其他程式放開檔案時會寫出是哪些程式。整段在 `updater.Worker` 上執行，介面執行緒不會停住；只有必須在介面執行緒做的那部分釋放（`WhisperWriterApp.begin_cleanup()`）由 worker 送回去做，之後視窗不再接受點擊與按鍵。msiexec 一啟動，worker 自己就呼叫 `os._exit`，不繞回介面執行緒，所以到 InstallValidate 之前的時間沒有變短。使用者在最後一刻又開始口述時，worker 會收到拒絕，更新回到 waiting，什麼都還沒釋放。
- **安裝期間的通知（#250）**：啟動 msiexec 之前顯示一則 Windows 通知「正在更新到 X」（`update_toast.py`，用 ctypes 呼叫 Windows Runtime，不經過 PowerShell 或另外的程式）。它屬於系統，程式結束後仍然留著，直到使用者關閉，或新版本啟動時清掉。需要的 AppUserModelID 只在更新期間登記在 `HKCU\Software\Classes\AppUserModelId\WhisperNib.Update`。顯示不了就記一行，更新照常進行。
- **更新後第一次啟動（#250）**：系統匣圖示一出現就通知「已更新到 X。正在載入模型，載入完成後就可以口述。」，模型載入完成再通知一次「準備好了，可以開始口述。」。以前要等模型載入完才有第一則通知。
- **轉址不帶 token**（對有 token 的來源；0.2.2 起出貨的來源都沒有）：GitHub 對 asset 回 302，轉到另一個主機上的簽章網址。實測（2026-12-03，Python 3.12 的 urllib，`tests/test_updater.py` 的 `test_plain_urllib_would_have_leaked_it`）：用 `Request(headers=...)` 加的 `Authorization` **會**被 urllib 帶到另一個主機。所以 `updater.open_url()` 自己處理轉址，`redirect_headers()` 只在目標仍是 `https://api.github.com` 時保留 `Authorization`。
- **token 被拒就不帶 token 重試（0.2.1，#39；0.2.2 起沒有來源送 token，這條路徑只剩舊來源與測試會走到）**：token 有到期日，而 repo 公開後 release 不需要 token。帶 token 的請求（release 清單、release 查詢、asset 下載）收到 401 或 403 時，`Updater._open()` 在同一個請求上改用**不帶 `Authorization`** 的請求重試一次，並把那次的結果當成第一次的答案；記一行 `updater: update token rejected (401); retrying without it`（不含 token）。不帶 token 的請求也失敗時，錯誤訊息與原本相同（顯示的是第二次的狀態碼）。只有「帶了 token 的那個請求」被拒才重試：轉址目標（簽章網址）本來就沒有 token，它的 403 不算。轉址規則不變，重試的請求同樣手動跟隨轉址。檢查的時機與頻率不變。
- **不用 helper，直接啟動 msiexec（0.2.2，#77）**：0.2.1 以前由一個隱藏、繞過執行原則、編碼過的腳本等 app 結束再跑 msiexec，被卡巴斯基的行為偵測判為下載器木馬。現在 app 自己啟動 `%WINDIR%\System32\msiexec.exe /i "<msi>" /passive /norestart /l*v "<logs>\msiexec-update.log" WWRELAUNCH=1`（絕對路徑、per-user、不跳 UAC、進度視窗看得到），然後結束（最多再留 2 秒，見下面「先問也擋不住的」）。**順序**：msiexec 會取代安裝目錄裡的每個檔案（exe、`_internal` 的 DLL、whisper-server），它在 InstallValidate 檢查檔案是否被佔用，MajorUpgrade 緊接著移除舊版；所以 app 先釋放一切、再啟動 msiexec、再以 `os._exit` 結束（不跑 Python 收尾、不等執行緒、不拆 Qt），啟動後只剩 ExitProcess 本身（毫秒級），而 msiexec 要啟動、連到 Windows Installer 服務、開啟套件、跑完 AppSearch／FindRelatedProducts／costing（秒級）才到 InstallValidate。沒選 Restart Manager 關閉（/passive 下是問使用者，強制關閉會跳過停 whisper-server）也沒選 WiX `util:CloseApplication`（WM_CLOSE 關不掉系統匣程式的隱藏視窗，逾時後就是 TerminateProcess）。理由寫在 `updater.py` 的 docstring；CI 的 `ci.py update-test` 實測。**重新開啟**：MSI 的 `RelaunchApp`（`WhisperWriter.wxs`）在 `WWRELAUNCH="1" AND NOT Installed AND NOT REMOVE` 時，於 InstallFinalize 之後以 asyncNoWait 啟動安裝好的 `WhisperNib.exe`；手動安裝、修復、移除都不會。**結果通知**：下次啟動時讀 `pending-update.json`：執行中的版本就是要裝的版本 → 「已更新到 X」；否則看 msiexec 記錄的最終狀態（1602 取消、其他失敗）；記錄還沒有最終狀態且未滿 30 分鐘就先不判斷（msiexec 可能還在跑）。兩個 updates 資料夾裡舊版 helper 寫的 `last-update.json` 照讀（#44 A12）。成功時刪掉已安裝的 MSI。msiexec 失敗時舊版會回來並重新開啟（見下一項）。**系統原則禁止安裝（#164）**：Windows Installer 被原則擋下時（錯誤 1625「This installation is forbidden by system policy」）msiexec 在安裝開始前就結束，這時 app 已經結束、MSI 的 `RelaunchApp` 也不會執行，沒有東西會再把舊版開起來。所以下載前與安裝前（`updater.check_installer_allowed`）先讀 `HKLM\Software\Policies\Microsoft\Windows\Installer`：`DisableMSI`＝2（一律停用）、`DisableUserInstalls`＝1（禁止 per-user 安裝，我們的 MSI 是 per-user）、`DisableMSI`＝1 且 msiexec 不是以提升權限執行（本程式沒有提升權限、也不會以 `runas` 啟動 msiexec、`AlwaysInstallElevated` 也沒有在 HKLM 與 HKCU 同時設成 1）；符合就不下載、不結束程式，「更新」頁顯示原因與該找誰處理。讀不到或不認得的值都放行（寧可讓 msiexec 試試，也不誤擋）。依據是 Microsoft Learn 的 DisableMSI、DisableUserInstalls、AlwaysInstallElevated 與 MsiExec 錯誤碼各頁。其他原因的失敗見下一項。
- **更新失敗時，舊版會回來並重新開啟（#211、#277）**：`MajorUpgrade` 用 `Schedule="afterInstallInitialize"`，移除舊版放在 Windows Installer 可以復原的範圍裡。0.4.0-rc.1 以前用 WiX 的預設值 `afterInstallValidate`，移除在那之前就做完了，之後才失敗的更新（磁碟滿了、檔案寫不進去）會讓電腦上**一個版本都沒有**。舊版回來之後，`RelaunchAfterFailure`（`OnExit="error"`，條件與 `RelaunchApp` 相同）以 `--update-failed` 啟動它；啟動的是舊版，0.2.2 以後的版本都會忽略不認得的參數。程式帶著這個參數啟動時，不必等 msiexec 的記錄寫完就知道更新失敗，並通知一次。
  - 用一個設定相同的小測試產品量過（2026-12-23，Windows Server 2022，以系統管理員權限執行，`/passive`）：

    | | 移除舊版之前失敗 | 移除舊版之後失敗 | 成功 |
    |---|---|---|---|
    | `afterInstallValidate`（以前） | 舊版還在 | **什麼都不剩** | 新版，啟動一次 |
    | `afterInstallInitialize` | 舊版還在 | 舊版完整回來 | 新版，啟動一次 |
    | 再加 `OnExit="error"` | 舊版，啟動一次 | 舊版，復原做完之後啟動一次 | 新版，啟動一次 |

  - 沒有改變的：找舊版（FindRelatedProducts）、AppSearch（舊資料夾、桌面捷徑的標記）和每個 component 的條件，都在移除之前就決定了；模型與即時預覽檔是永久的 component，移除舊版時不會刪。
  - 有改變的：舊版的檔案（約 220 MB）要到安裝完成才真的刪除，所以更新期間要多這麼多空間。
  - MSI 不會重新開啟的：安裝根本沒有開始，例如另一個安裝正在進行（1618，見下面兩項）；手動安裝失敗（沒有 `WWRELAUNCH`）。
  - 其他程式占用檔案時（#130），兩種設定結果相同。關得掉的程式會被關閉：移除舊版是另一個獨立的安裝，它會自己用 Restart Manager 關閉，更新時在命令列上給的屬性傳不到那裡。關不掉的，更新以 3010 結束，Windows 下次重新開機時才換掉那個檔案。這時更新若又失敗，舊版照樣回來並啟動，被占用的檔案排在下次重新開機時換回**舊版自己的**內容：復原時會先取消新版排的動作（從 msiexec 的記錄讀到的，沒有真的重新開機確認）。
  - CI 的 `update-test` 每次先做一次會失敗的更新：新版多一個檔案，測試在它的位置放一個不是空的資料夾（Windows Installer 錯誤 1301，已有同名的資料夾；移除舊版只刪空的資料夾，不會動它），所以更新在移除舊版之後才失敗；接著確認舊版逐檔相同、重新開啟一次、通知一次。
- **安裝根本沒有開始的情形，結束程式之前先問（#211，`msi_ready.py`）**：msiexec 若在執行我們的套件之前就結束，套件裡的 `RelaunchAfterFailure` 不會執行。所以程式還在的時候先看兩件事：
  - 另一個安裝正在進行（msiexec 會以 1618 結束）：看 `Global\_MSIExecute` 這個 mutex 在不在（打不開、但存在也算在）。在就等，「更新」頁寫出在等「這台電腦正在進行的另一個安裝結束」，可以按「取消」。最多等 10 分鐘就照樣開始，因為任何程式都可以建立同名的 mutex，不能讓它永遠擋住更新。
  - 安裝檔打不開（1619、1620）：`MsiVerifyPackageW` 說不行，就不釋放任何東西，程式繼續執行，頁面寫出可以怎麼做。
  - 問不到答案時一律放行。
- **先問也擋不住的，由結束前的程式自己重新開啟（#211，`updater.install_never_began`）**：啟動 msiexec 之後，程式（該放的都放了，只剩行程本身）再留一下，看 msiexec 的記錄：
  - 出現 `Doing action: INSTALL`（我們套件自己的序列開始了）：立刻結束，之後由 MSI 的 `RelaunchApp` 或 `RelaunchAfterFailure` 重新開啟。實際量過的四次更新，從 msiexec 的第一行記錄到這一行是 0.20 到 0.34 秒。
  - msiexec 結束了而沒有這一行（1618、1625、1601、寫不了記錄的 1622…）：沒有人會再開啟 WhisperNib，所以程式把結束碼寫進 `pending-update.json`、以 `--update-failed` 啟動自己，然後結束。重新開啟的程式說一次原因與可以怎麼做。兩者只會有其中一個。
  - 看不出來（記錄讀不到、舊記錄刪不掉、拿不到行程）：立刻結束，和以前一樣。
  - 無論如何，啟動 msiexec 之後最多留 5 秒（真的 1618 在 CI 的 Windows 上要 3.07 秒才回來；看到 `INSTALL` 就馬上結束，不會等到 5 秒）。從 `INSTALL` 到檢查檔案的 `InstallValidate`，在一台電腦上量到 0.95 到 1.16 秒；CI 每次建置都印出程式結束到 `InstallValidate` 的時間，少於 0.3 秒就失敗。msiexec 若 5 秒之後才以 1618 之類結束，沒有人重新開啟，和以前一樣，下次啟動時才說。
  - CI 的 `update-test` 用真的 msiexec 做兩種：一個文字檔取名 `.msi`（1620），程式要拒絕、什麼都不啟動；另一個安裝（`packaging/windows/busy-installation.wxs`，只等待、最後一定失敗）進行到一半時更新（1618），程式要由自己重新開啟剛好一次、說一次原因。msiexec 要多久才以 1618 結束，也在那裡量；若比程式等的時間長，會印出 `NOT COVERED`。
- **更新後 WhisperNib 沒有回來（#401）**。請從開始功能表自己開啟它。還是打不開，就重新安裝。

  這幾種情況沒有程式會替你重新開啟：

  | 情況 | 你會看到什麼 |
  |---|---|
  | msiexec 超過 5 秒才放棄，安裝沒有開始 | 只有「正在更新到 X」的通知。下次開啟時會說更新沒有成功 |
  | 安裝程式以系統管理員身分執行，安裝沒有開始 | 同上 |
  | 新版裝好了，但一啟動就當掉 | 只有「正在更新到 X」的通知 |
  | 上面任何一種，而且通知顯示不出來 | 什麼都沒有 |

  通知裡也寫了要怎麼做。要補上這幾種，得有一個在程式結束後還活著的輔助程式。它曾被防毒軟體當成木馬，所以拿掉了（#77）。
- **版本變低的檔案會在更新時不見**：新版的某個 DLL 或 EXE 的檔案版本比已安裝的低時，Windows Installer 在移除舊版之前就決定保留舊檔，接著舊檔跟著舊版一起被移除，更新卻回報成功（量過，兩種設定都一樣）。`previous-upgrade-test` 會逐檔比對上一個正式版，有檔案的版本變低或不見就失敗。0.2.2 到 0.3.6 更新到 0.4.0-rc.1 都沒有這種檔案。
- **記錄**：每一步都 `print`（進 `whispernib.log`）；從下載的最後一個位元組起，每一步花的時間各記一行 `updater: step: …`（下載已核對、最後檢查、可以安裝、檔案已釋放、沒有其他程式使用檔案、msiexec 已啟動，#250）；token 不會出現在任何記錄、例外訊息或 `repr` 中（`test_token_never_logged` 用一個哨兵 token 跑過成功、401、連不上、未預期的例外各條路徑後檢查輸出）。
- **CI**：`--selftest` 的報告多了 `version` 與 `update_token: present|absent`（不含值），`smoke-selftest` 核對兩者，而且 `update_token` 必須是 `absent`（0.2.2 起 bundle 裡沒有 token 檔）。新步驟「Updater check (dry run, no download)」跑 `WhisperNib.exe --update-check --report …`：用凍結後的程式、不帶 token 查真正的 API，印出會提供的版本或 up to date，並確認 updater 是啟用的。

沒有驗證的部分：「更新」頁的整個流程有單元測試，也在 Linux（Xvfb、本機的假 release 伺服器、AppImage 那條路徑）實際走過一次；在 Windows 上點系統匣通知還沒有試過。安裝那一步（msiexec、順序、重新開啟、結果、沒有 PowerShell）由 CI 的「In-app update from a local MSI」在 runner 上跑（`--update-from-file`，只有 CI 用），但從系統匣按下更新到 msiexec 的整段，**還要在真的 Windows 桌面（最好裝有卡巴斯基）上跑一次**。0.1.2 以前的版本沒有更新程式，要手動裝一次 0.1.3。

## 更新並重新開機後，候選清單變差（#533）

**誰會遇到**：從 0.5.0-rc.1 到 rc.8 更新的人，而且兩件事同時成立。

1. 安裝程式以系統管理員的權限執行。
2. 安裝時，舊的 WhisperNib 沒有被關掉。例如從另一個登入階段（ssh）安裝。

**會怎樣**：下一次重新開機後，少了兩個檔案：`_internal\whispernib` 裡的 `lexicon-1.bin` 和 `.ngram`。程式照樣能用，但候選清單第一次出現得慢，順序也比較差。錄音、修正紀錄和設定不受影響。

**避免**：先結束 WhisperNib，再安裝。

**已經少了檔案**：在重新開機**之後**，再安裝一次目前的版本。

**原因**：這兩個檔案用 `mmap` 讀，程式執行時一直開著。

1. 移除舊版時，Windows Installer 刪不掉它們，就排到下一次重新開機再刪。
2. 新版看到同樣內容的檔案還在，就沿用。
3. 重新開機時，檔案被刪掉。中間再安裝幾次都沒有用。

沒有系統管理員權限的安裝不會排隊（記錄寫 `unsafe path/junction present, skipping delete`）。

**做法**：用 `shared_file.open_shared()` 打開。這樣檔案在使用中也能搬走，Windows Installer 就不必排隊。舊程式手上的內容不變。

**CI**：`first_install_ci.py unclosed-update-test` 在程式沒有關掉時更新，再看排隊清單。

## 重新開機後打不開：排隊等重新開機的舊檔案（#130）

**症狀**：WhisperNib 一直正常，某次 Windows 重新開機後就打不開。它會跳出標題為「Error」的小視窗，內容是 `Failed to start embedded python interpreter: Failed to import encodings module`（PyInstaller 的 bootloader 顯示的；隨 Windows 自動啟動時可能被其他視窗蓋住）。`whispernib.log` 沒有任何新的一行，因為 Python 還沒啟動。

**修復**：在重新開機**之後**，再執行一次目前版本的 MSI（Releases 頁下載）。設定、模型、錄音都不受影響。重新開機**之前**安裝沒有用，排隊中的動作不會被拿掉。

**還沒重新開機、程式已經跳出警告**（0.3.2 起，#133）：按視窗裡的「立即修復」，看到「已修復，現在可以放心重新開機」就可以重新開機，不必再安裝。視窗沒有這個按鈕，或修復沒有成功，就照上面的方法在重新開機後再安裝一次。

**發生了什麼**（2026-12-15 在測試 VM 上用公開的 MSI 重現到「重新開機」之前；重新開機會做的取代是用複製檔案模擬的）：

1. WhisperNib 0.2.3 開著時安裝 0.2.4：msiexec 回傳 **3010**（事件記錄 `MsiInstaller` 1038／1029），並在 `HKLM\SYSTEM\CurrentControlSet\Control\Session Manager` 的 `PendingFileRenameOperations` 排了「刪除 `_internal\base_library.zip`，再把 `_internal\TBM2A37.tmp` 改名成它」。那個 `TBM….tmp` 就是 0.2.4 的 `base_library.zip`。
2. 關掉程式再裝 0.3.0：回傳 **0**，檔案直接換成 0.3.0 的，但 1. 的排隊動作和 `TBM….tmp` 都還在（解除安裝也不會帶走它們）。
3. 重新開機時 Windows 照排隊執行，0.2.4 的標準程式庫（Python 3.12）蓋掉 0.3.0 的（Python 3.14），直譯器載不了它。

**誰佔著檔案**：程式自己，而且從啟動到結束都佔著。PyInstaller 替 `setuptools` 附的啟動步驟（`pyi_rth_setuptools`）在 `main.py` 之前就向 `importlib.metadata` 查 setuptools 的版本，`importlib.metadata` 會打開 `sys.path` 上的每個 zip 找 `*.dist-info`，並留在快取裡不關。使用中的 DLL 與 EXE，Windows Installer 可以先搬開再放新的；以一般方式開啟（沒有 `FILE_SHARE_DELETE`）的檔案不行，只能等重新開機。整個安裝資料夾裡只有 `base_library.zip` 是這樣被佔著的。程式內更新不會碰到（程式在 msiexec 檢查檔案前幾秒就結束了，實測沒有排隊），手動執行 MSI 而程式還開著就會。

**0.3.1 起的做法**（`src/whispernib/install_files.py`）：

- **程式不再佔著 `base_library.zip`**（`leave_library_closed()`，由 PyInstaller 的啟動步驟 `packaging/windows/rth_library_closed.py` 呼叫，排在 PyInstaller 自己的步驟之前；放在 `main.py` 太晚，0.3.1-rc.3 的第一次建置就是因此被 CI 擋下）。實測：同樣是程式開著時裝新版，msiexec 回傳 0，安裝資料夾沒有任何排隊動作（只剩 `C:\Config.Msi\*.rbf` 的清理，無害）。凍結後的 `--selftest` 回報 `library_held`，CI 要求它是 `false`。
- **程式內更新**：下載前先看安裝資料夾有沒有排隊中的動作，有就請使用者先重新開機；啟動 msiexec 前等其他程式放開安裝資料夾的檔案（Restart Manager 查詢，最多 15 秒；先在程式還開著時查一次，`cleanup()` 之後再查一次並確認 whisper-server 已結束），還有人佔著就列出名稱並停止更新，不讓 msiexec 去排隊。
- **其他檔案也不能這樣佔著**（#533，見下面「更新並重新開機後，候選清單變差」）。要一直開著或用 `mmap` 讀的檔案，用 `shared_file.open_shared()` 打開。`--selftest` 回報 `files_held`，CI 要求它是空的。
- **3010 與 1641 不再當成單純的成功**：下次啟動的通知會說要重新開機與原因。
- **警告**：啟動 20 秒後在背景執行緒讀一次排隊清單（讀取不需要系統管理員權限），按順序推演重新開機後的結果；只有真的會讓程式打不開（檔案被刪、換成別的 Python 的標準程式庫、換成內容不同的檔案）才跳出說明視窗，每次執行最多一次。只是把同一個更新做完的排隊不會警告。

**0.3.2 起：重新開機前先修好**（#133，`install_files.repair_plan()` 與 `repair()`）：

- **原理**：排隊清單要系統管理員才能改，但等著改名的 `_internal\TBM….tmp` 在使用者自己的資料夾裡，可以直接換掉（在測試 VM 上確認過）。把它的內容換成目前安裝的 `base_library.zip`，重新開機時 Windows 刪掉原檔、再把同樣的內容放回來，結果不變。
- **會寫哪些檔案**：按順序推演，排隊中**每一個**會落到那個檔案上的 `.tmp` 都換掉，不只最後一個（沒有 `!` 的改名遇到目標已存在時會失敗，所以不去猜哪一個會成功；內容都一樣就沒有差別）。只寫安裝資料夾裡的 `.tmp`；在資料夾外、路徑含 `..`、或途中有連結或 reparse point 的一律不碰。有一個檔案救不了就整個不做，因為程式還是打不開。
- **怎麼寫**：在旁邊寫一份新檔、flush 到磁碟、逐位元組和安裝的檔案比對，全部的複本都對了才逐一以原子取代換上。任何一步失敗，原本的檔案不變，複本刪掉。最後重新讀一次排隊清單再推演，沒有東西會壞才說成功。
- **建立檔案有沒有用**：排了改名、但 `TBM….tmp` 已經不見（例如被清理工具刪掉）時有用：Windows 會跳過那個改名，只剩前面的刪除生效；把檔案補回去，改名就會把內容放回來，所以這種也修。**只排了刪除時沒有用**：後面沒有任何動作會把複本搬過去，加一個要系統管理員權限。把檔案設成唯讀或加拒絕刪除的權限也不做：開機時以 SYSTEM 執行的 session manager 理不理會它沒有文件、也沒測過，還會擋到之後的更新與解除安裝。
- **修好之後仍然要先重新開機才能更新**（`updater.check_nothing_queued` 沒有放寬）。換上的複本是**現在**這一版的；如果再更新，它就又變成舊版，重新開機會把舊檔放回來。另一種做法是更新後第一次啟動時再修一次，但更新完到那次啟動之間若關機，或程式根本沒啟動，就打不開了。等重新開機沒有這個空檔：排隊清單會清空，而且修好之後重新開機是安全的。手動安裝 MSI 擋不住，但下次啟動 20 秒後會再檢查、再警告、可以再修一次。
- **更新被擋下時說什麼**：`check_nothing_queued` 在同一個背景步驟裡推演重新開機的結果。重新開機無害（或已經修好）：照舊請使用者先重新開機。重新開機會讓程式打不開：丟出 `updater.RestartBreaks`，不顯示「先重新開機」也不顯示更新失敗，而是開啟上面的警告（已經開著就移到最前面，關掉了就再打開，啟動後還沒檢查過也一樣）。0.3.1 在這種情況下會請使用者重新開機，正好觸發問題。
- **CI**：`ci.py queue-repair-test`（步驟「Repair a replace queued for the next restart」）在 Windows runner 上用真的 `MoveFileEx` 與真的登錄值排入同樣的兩個動作，驗證檔案被其他程式開著時修復失敗且什麼都沒變、放開後修復成功、不會穿過 junction，再手動做一次重新開機會做的刪除與改名；結束時把登錄值還原。

**還沒在 Windows 上證明的部分（#133）**：上面的 CI 步驟通過了（run `49614041013`，檔案操作與登錄值都是真的），但真的重新開機、凍結後的程式按下按鈕、更新被擋下時開啟警告、防毒軟體在場時的取代，都沒有測過。測試機可以重新開機時照這份清單做：

1. 裝 0.2.3 並讓它開著，安裝 0.2.4（msiexec 應回傳 3010）；結束程式，安裝要測的版本（應回傳 0）。
2. 用下面的指令確認排隊清單有「`_internal\base_library.zip`、空字串、`_internal\TBM….tmp`、`_internal\base_library.zip`」，並記下有沒有 `!`。
3. 用 `Get-FileHash` 記下 `base_library.zip` 與 `TBM….tmp` 的 SHA-256（兩者應不同），以及 `icacls` 對兩個檔案的輸出。
4. 以一般使用者（非系統管理員）啟動程式，約 20 秒後應出現有「立即修復」的警告。先**不要**按。關掉它，有新版時從系統匣選更新並確認：同一個警告應回到最前面，沒有「請先重新開機」的通知。
5. 用另一個程式開著 `TBM….tmp`（PowerShell：`$f = [IO.File]::Open('<路徑>', 'Open', 'Read', 'None')`），按「立即修復」：應顯示修復沒有成功；`$f.Close()` 後兩個雜湊值應與第 3 步相同，`_internal` 裡沒有 `whispernib-repair-*.tmp`。
6. 重新啟動程式，等警告再出現，按「立即修復」：應顯示已修復；`TBM….tmp` 的雜湊值應等於 `base_library.zip`，`base_library.zip` 沒有變。
7. 再重新啟動程式，等 30 秒：不應再有警告。按「檢查更新」並更新（有新版時）：應被擋下並請你先重新開機。
8. **重新開機。** 程式應能啟動；`base_library.zip` 的雜湊值與第 3 步相同；`TBM….tmp` 不見了；排隊清單沒有 WhisperNib；`icacls` 顯示使用者仍有完整權限；之後可以更新與解除安裝。
9. 對照組（還原到第 3 步的快照）：不修復就重新開機，程式應打不開。這一步才證明第 8 步是修復的功勞。
10. 還原到第 3 步的快照，刪掉 `TBM….tmp`，修復後重新開機：程式應能啟動。

**考慮過但沒採用**：

- **每版一個內容資料夾**（PyInstaller 的 `contents_directory`，例如 `_internal-0.4.0`，#133 第 2 點）：見下方的評估。

- MSI 的 `REBOOT=ReallySuppress`（`/norestart` 就是它）只是不問要不要重新開機，照樣排隊；沒有任何 Windows Installer 屬性能「禁止排隊」。
- Restart Manager（`MSIRMSHUTDOWN`、`MSIRESTARTMANAGERCONTROL`）：實測的記錄寫著 `Successfully shut down all applications`，程式其實還開著、檔案照樣排隊，不能當成保證；強制關閉又會跳過停止 whisper-server。
- 在 MSI 裡看 `ReplacedInUseFiles` 後讓安裝失敗：那時已經排隊了，回復也拿不掉。
- 從程式移除排隊動作：要寫 HKLM，需要系統管理員權限。
- 自訂 bootloader 的錯誤訊息：它已經會顯示視窗，文字寫死在 PyInstaller 的執行檔裡，要改就得自己編譯 bootloader，不值得。

自己查排隊清單（PowerShell，不需要系統管理員）：

```powershell
(Get-ItemProperty 'HKLM:\SYSTEM\CurrentControlSet\Control\Session Manager').PendingFileRenameOperations | Select-String WhisperNib
```

### 評估：每版一個內容資料夾（#133 第 2 點，沒有實作）

想法：`_internal` 改成帶版本的名字，舊的排隊動作指到的就是沒人用的資料夾。結論：**現在不值得做**。只有紙上評估，沒有在 Windows 上試。

**哪裡寫死了 `_internal`**（2026-12-16 用 `rg --no-ignore --hidden -c _internal` 量的，對照組 `whisper.cpp` 在 `server/` 有命中）：

| 地方 | 結果 | 要改什麼 |
|---|---|---|
| `src/` | 5 行，全是註解或 docstring | 無。程式從 `sys._MEIPASS` 取得資料夾（`app_paths.bundle_dir()`） |
| `packaging/windows/whisperwriter.spec` | 沒有指名 | `EXE(…)` 加 `contents_directory`，版本要在凍結前就知道 |
| `packaging/windows/WhisperWriter.wxs` | 0 | 無。`<Files Include="…\**">` 收整個資料夾 |
| `packaging/windows/shim/`、開始功能表捷徑 | 0 | 無。只指到 `WhisperNib.exe` |
| `packaging/windows/ci.py` | 4 行程式（必要檔案、`restage-version` 寫 `build-info.json`、讀安裝後的版本、`queue-repair-test` 的假資料夾），2 行註解 | 改成找出資料夾；`restage-version` 只改 `build-info.json` 就當成新版，會變成還要改資料夾名，而名字寫在 exe 裡，得重新凍結一次才測得到更新 |
| `.github/workflows/windows-msi.yml` | 2 行 | 路徑 |
| 更新程式、`--selftest` | 0 行程式 | 無 |
| 伺服器 skill（`server/skill/`） | 0 | 無。它指的是 `whisper.cpp\whisper-server.exe` |
| `tests/` | `test_ci_portable.py`、`test_windows_ci.py`、`test_ci_app_only.py`、`test_updater.py` 的假資料夾，加上 0.2.3 檔案清單 | 跟著 `ci.py` 改 |

**從 0.3.x 更新時**：MajorUpgrade 先移除舊產品再裝新的，所以舊 `_internal` 的檔案會被拿掉，新資料夾整個是新的。已經排隊的舊動作會刪一個不存在的檔案，再把 `TBM….tmp` 改名成沒人用的 `_internal\base_library.zip`：無害，只留下一個檔案的空殼資料夾，要另外清。0.3.1 以後的程式內更新仍會先請使用者重新開機，除非一併放寬 `check_nothing_queued`。

**代價**：程式碼不多（上表約 7 行加測試），大的是驗證：更新、同版重裝、q8_0 與 app-only 互換、解除安裝殘留、免安裝版 zip、CI 的更新測試都要重跑，還要一台能重新開機的 Windows。版本化資料夾也只保護它自己：`WhisperNib.exe`、`whisper.cpp\`、`ffmpeg\` 的位置不變。

**還值得嗎**：它唯一多救到的是「只排了刪除」與「使用者沒理會警告」。#130 之後程式不再佔著檔案，程式內更新也會等別人放開；剩下的來源是手動安裝時剛好有別的程式以不允許刪除的方式開著檔案。已經排隊的，第 1 點能在重新開機前修好；都沒做到，重新開機後再安裝一次仍然修得好。0.3.2 之後若還有人回報，再重新考慮；那時它的好處是不需要使用者做任何事。

## 設定視窗

選「本機模型」時顯示 `local` 與 `whispercpp` 區段的設定，選 API（`use_api`）時兩者都隱藏。規則是 `ui/settings_window.py` 的 `model_option_visible()`。

## 建置流程（`windows-msi.yml`）

### job 的分工（#240、#539）

`milestone-gate` → `reuse` → `version`、`engine`、`ffmpeg` → `app-audio` → `freeze` → `trials`、`msi`、`update-msi`（同時進行）→ `install-tests`（平行）→ `install-gate`。

- 手動觸發的 run 接著跑 `manifest`。
- tag 的 run 接著跑 `publish-gate` → `release` → `milestone-close`。
- tag 可以沿用手動 run 的檔案，見下方「tag 沿用手動 run 的檔案」。

各個 job：

- **`engine`**：建置 whisper.cpp，或從快取取出。
- **`freeze`**：安裝相依套件，凍結程式，組裝各個 stage。後面三個 job 都用這一份。
- **`trials`**：試跑 stage 裡的程式，不需要安裝。
- **`msi`**（顯示的名稱是 `build`）：建置 MSI 與免安裝版 zip。它也跑 ICE 和 zip 的煙霧測試。
- **`update-msi`**：建置版本高一號的 MSI，給程式內更新的測試用。

這些 job 把檔案的 SHA-256 寫進 job output。用到檔案的 job 先用 `ci.py handoff-check` 核對。

成品是 artifact，保留三天：

| artifact | 內容 |
|---|---|
| `windows-app-msi-<run>` | 純程式版的 `-app.msi`。要在實機上試，就拿這個 |
| `windows-update-msi-<run>` | 版本高一號的 `-app.msi`。要試更新，就拿這個。`busy-installation.msi` 只給測試用 |
| `windows-full-msi-<run>` | 附模型的 MSI |
| `windows-portable-zips-<run>` | 兩個免安裝版 zip |
| `windows-staged-app-<run>`、`windows-staged-q8_0-<run>` | job 之間交接用的 stage |
| `windows-manifest-<run>` | `manifest.json`，只有手動觸發的 run 有。內容是版本、commit、run、attempt 和每個檔案的 SHA-256 |

`<run>` 是 run 的編號。

- **`install-tests`**：一個 matrix，每組在一台全新的 runner 上跑，下載後先用 `ci.py handoff-check` 核對 SHA-256，不重新建置任何東西。四組：`chain`（有順序：q8_0 安裝與轉寫 → 用錄音小工具錄 1 秒 → 純程式版裝在上面 → 完整版裝回去 → f16 → 解除安裝 → 程式內更新）、`desktop-shortcut`、`first-install`、`previous-upgrade`。每組最後一步要求該組的每個測試步驟都有執行且成功，才回報。
- **`install-gate`**：手動觸發和 tag 的 run 一定執行。沿用手動 run 的 tag 除外。
  - `freeze` 到 `install-tests` 有任何一個失敗、被取消或被略過，就是紅燈。
  - 少了 `trials` 或任何一組的回報，也是紅燈。
- **`publish-gate`**：決定 tag 能不能發佈。只有兩種情況是綠燈：
  - 建置和測試的 job 全部成功。
  - `reuse` 找到可以沿用的 run，而且這些 job 全部被略過。
- **`release`**：下載同一批檔案，核對 SHA-256，再放進草稿 release。上傳後，再拿 GitHub 算的 SHA-256 核對一次。三個平台都到齊時，把草稿公開（`tools/release_draft.py`）。在 `ubuntu-24.04` 上用 pwsh；原始碼 zip 以 `core.autocrlf=true` 產生，內容與以前在 Windows 上做的相同。
- **權限**：整個 workflow 預設 `contents: read`，只有 `release` 的 `contents` 是 `write`。
- **快取**：tag 的 run 只讀得到自己和 `main` 的快取。
  - whisper.cpp 的快取由 `main` 自動填（#539）。push 改到它的 patch、建置腳本、manifest 或 `windows-msi.yml` 時會填。每週一、四也會填。
  - 這種 run 只建置 whisper.cpp，其他建置和測試的 job 都略過。
  - tag 的 run 不存 whisper.cpp 的快取。
  - bootloader 和 WiX 的快取要在 `main` 手動跑一次才有。
  - GitHub 會丟掉 7 天沒被讀過的快取。

#### tag 沿用手動 run 的檔案（#539）

想讓 tag 很快發佈，照這個順序做：

1. 在 `main` 手動觸發 `windows-msi`。`version` 填要發佈的版本。
2. 等它變成綠燈。
3. 三天內，在同一個 commit 推 tag。

job `reuse` 會找到這個 run。tag 就不再建置，直接發佈它的檔案。run 的摘要用一行寫出結果，發佈頁也會寫出沿用的 run。

**可以沿用的 run**，每一項都要符合：

- 在 `main` 上手動觸發，用的是 `windows-msi.yml`。
- commit 和版本與 tag 相同。
- 最後一次 attempt 是綠燈。
- 比最新的正式版晚開始。

| 情況 | 結果 |
|---|---|
| 沒有這樣的 run，artifact 不見或過期，或 GitHub 的 API 出錯 | tag 照常建置和測試全部。摘要會寫出原因 |
| 檔案在，但 SHA-256 不對，或 `manifest.json` 和 run 對不上 | 紅燈。不建置，也不發佈 |

**要 tag 一律重新建置**：在 repository 的 Settings → Secrets and variables → Actions → Variables 新增 `WINDOWS_BUILD_EVERYTHING`，值填 `true`。刪掉它，或填 `false`，就恢復沿用。

- 遇到紅燈時，也可以設定這個變數，再重跑整個 run。
- tag 仍然自己做這些事：檢查 milestone 和 Python 版本，做原始碼 zip、發佈頁的文字和 `SHA256SUMS.txt`。
- 規則寫在 `packaging/windows/reuse_run.py`，由 `tests/test_reuse_run.py` 釘住。

#### 各步驟在哪個 job

下表各步驟所在的 job：

| job | 步驟 |
|---|---|
| `engine` | whisper.cpp、Vulkan SDK |
| `ffmpeg` | FFmpeg |
| `freeze` | Python、PyInstaller、模型、組裝 |
| `trials` | 煙霧測試 |
| `msi` | MSI、免安裝版 zip |
| `install-tests` | 安裝測試、從上一個公開版本升級 |
| `release` | 發佈 |

| 步驟 | 內容 |
|---|---|
| whisper.cpp | `packaging/windows/build-whispercpp.ps1`：clone v1.9.6 並核對 commit `96ec4d9`；SPIRV-Headers 取與 SDK 相同的 Khronos tag；`-DGGML_VULKAN=ON -DGGML_BACKEND_DL=ON -DGGML_CPU_ALL_VARIANTS=ON -DGGML_NATIVE=OFF -DBUILD_SHARED_LIBS=ON`（同 whisper.cpp 官方 Windows x64 release 的作法）；附上 app-local 的 MSVC runtime 與 OpenMP DLL；用 `mt.exe` 把 `whisper-server.manifest`（`activeCodePage` UTF-8，讓含中文的模型路徑可用，#79）嵌進 `whisper-server.exe`；用 `dumpbin /dependents` 確認每個 import 都有著落。結果有快取。key 含 workflow 釘的版本（tag、commit、patch 後的 tree、Vulkan SDK、SPIRV-Headers），腳本、manifest 與 patch 的 hash，以及 runner 的 MSVC、執行階段 DLL、Windows SDK 與 cmake 的版本 |
| FFmpeg（#14） | 另一個 job `ffmpeg`（`ubuntu-24.04`）：apt 裝 `mingw-w64`、`nasm`（GitHub 的 runner，用它預設的 Ubuntu 套件來源），`packaging/windows/build-ffmpeg.sh` 交叉編譯；以「`FFMPEG_VERSION` ＋ 腳本 hash」快取，結果當 artifact 交給 `freeze` job。`ci.py check-ffmpeg --no-run` 在 Linux 先查檔案，`freeze` job 的「Check the bundled FFmpeg」再實際執行一次。見下方「FFmpeg（#14）」 |
| Vulkan SDK | `jakoch/install-vulkan-sdk-action` v1.8.1（釘 commit），SDK 1.4.341.1 |
| Python | 3.14.11（`PYTHON_VERSION`，由 `actions/setup-python` 安裝；`packaging/windows/notices.py` 的 `TARGET_ENVIRONMENT` 要跟著改）；`pip install --require-hashes --no-deps -r packaging/windows/requirements.txt`（由 `poetry.lock` 用 `poetry export --only main,windows,build` 匯出，#17；每一行帶環境 marker，pip 只裝在 Windows 成立的那些） |
| PyInstaller | 6.22.3，`packaging/windows/whisperwriter.spec`，one-folder、無主控台；自建的 bootloader（#148）以「版本 ＋ patch 的雜湊（`ci.py bootloader-patch-digest`）」快取 |
| 模型 | `ci.py fetch-models`：`gh release download`，release 名稱與檔名取自 `src/whispernib/models.py`（CI 與程式共用的常數），對 `SHA256SUMS.txt` 核對 |
| 組裝 | `packaging/windows/ci.py stage`：app ＋ `whisper.cpp\` ＋ `models\` ＋ `ffmpeg\`（`--ffmpeg`，三個 stage 都有，所以兩種 MSI 與兩個免安裝版 zip 都有；`portable-zip` 缺 `ffmpeg\ffmpeg.exe` 就失敗）＋ `licenses\`；`--variant app` 不放 ggml 模型 |
| 煙霧測試 | `ci.py smoke-server --health-only`（`-ng`，模型載得起來、`/health` 回 200）、`smoke-selftest --load-only`（`WhisperNib.exe --selftest --load-only`，含版本與 `update_token`）、`update-check`（更新程式的 dry run，見「應用程式內更新」）、`smoke-kill --load-only`；整個流程只有「安裝 q8_0 MSI」那一步真的轉寫 jfk.wav 並檢查文字含 "country"（見下方「CI 時間」）；選用：`vulkan_swrast` 裝 Mesa lavapipe 後不加 `-ng` 再跑一次（實測只驗證到「有 Vulkan loader、沒有可用裝置時退回 CPU」，見「已知限制」） |
| MSI | WiX 5.0.2（dotnet tool，MS-RL 授權，不需要 v6+ 的 EULA），`packaging/windows/WhisperWriter.wxs`；`check-size` 確認 < 2 GiB；WiX 以版本快取 |
| 安裝測試 | `ci.py install-test`：`msiexec /qn` 安裝、只有一個產品、`variant.txt` 正確、開始功能表捷徑存在、從安裝目錄跑 selftest（第一次安裝是唯一的完整轉寫，其餘用 `--load-only`）；純程式版裝在完整版之上驗證「取代」，並跑 `--selftest` 的無模型案例（`check_no_model_report`）；`models-dir-test` 驗證放進模型資料夾的模型找得到、轉寫得出來；再把完整版裝回純程式版之上（另一個方向）；每次安裝前後模型資料夾裡的標記檔都必須還在；低於 0.2.1 的版本再下載 f16 模型、建 f16 MSI、裝在完整版 q8_0 之上驗證「取代」並轉寫（`install-test --variant f16`）；最後 `uninstall-test`（移除當時裝著的那一個） |
| 從上一個公開版本升級（#6） | `ci.py previous-upgrade-test`，在自己的全新 runner 上。上一個版本 = 本 repo 最新的**正式** `vX.Y.Z` 或 `win-vX.Y.Z` release（不是草稿、不是 pre-release、不是 `-rc` tag；同一版本兩種 tag 都有時取 `v` 的，因為鏡像沒有完整版 MSI）中比這次建置**更舊**的那一個（`pick_previous`，semver 比較，`0.2.3-rc.1` 與 `0.2.3` 都從 `0.2.2` 升級）；下載它的 `-app.msi`、`-q8_0.msi` 與 `SHA256SUMS.txt`（逐一核對）。流程四段，各以解除安裝收尾：① 上一版完整版 → 這次的純程式版（程式內更新留給完整版使用者的狀態）→ 這次的完整版 → 解除安裝；② 上一版純程式版 → 這次的純程式版（程式內更新本身）→ 解除安裝；③（#139）上一版純程式版 → 手動開啟這次的純程式版（完整介面）→ 解除安裝，確認沒有頁面、只有進度視窗、不用按任何東西；④ 同 ③，但上一版的程式正在執行：只問一次要不要關閉它，按 Enter 後程式結束、結束碼 0、安裝資料夾沒有檔案排隊等重新開機（#130）。①、③、④ 全程桌面沒有捷徑也沒有多出捷徑，② 桌面上有使用者自己的 `WhisperNib.lnk`，升級與解除安裝都不碰它。每次升級都斷言：只有**一個**產品（取代，不是並存）且 Windows Installer 報的版本是這次的；新的 `WhisperNib.exe`、開始功能表捷徑；上一版若裝了轉接程式（舊路徑的 `WhisperWriter.exe`）則它仍在、只有它、並且啟動的是新 exe（上一版沒裝就只確認這次也沒憑空多出一個，並在 log 留一行 notice）；使用者資料夾沿用（放在 `%APPDATA%` 與模型資料夾的標記檔還在、selftest 報告的設定檔仍在同一個資料夾、沒有另一個資料夾冒出來）；模型（大小不變）留著並被 selftest 選中；解除安裝後程式與轉接程式消失、模型與使用者資料留下。**找不到上一個公開版本時步驟失敗**（沒有條件式、沒有「略過」），只有兩種情況例外並在 log 留 notice：這次就是第一個公開版本 `0.2.2`（含它的 `-rc`），或版本低於 0.2.2（手動觸發的預設 `0.0.<run>`，不可能有更舊的公開版本）。因此手動測試建置要填一個**高於最新 release** 的版本，例如下一個 patch 版本加 `-rc.1`；而且上一個 release 要先從 pre-release 改成正式 release（workflow 一律以 pre-release 建立，維護者確認後再改），否則下一版的這個步驟會失敗並指出是哪個 release 被擋。規則與步驟順序由 `tests/test_ci_previous_upgrade.py` 與 `tests/test_ci_app_only.py` 釘住（含「少了上一版就失敗」的變異測試）。**只有 CI 看得到**：真正的 msiexec、登錄檔、實際的程式。 |
| 免安裝版 zip（#2） | 見下節「免安裝版 zip」：`ci.py portable-zip` 把 `build/stage-app` 與 `build/stage` 各打成一個 zip，`smoke-portable` 在含中文與空白的資料夾、空的 APPDATA／LOCALAPPDATA 下解壓縮並跑 selftest |
| 發佈 | 只在 tag：把 MSI（`-app`、`-q8_0`）、兩個免安裝版 zip 和原始碼 zip（`git archive`）放進草稿 prerelease → `SHA256SUMS.txt`（涵蓋全部，最後上傳）→ 三個平台都到齊時公開，release notes 來自 `packaging/windows/release-notes.md`（測試版的部分只在 `-rc.N` 出現，見下方第 6 點） |

### 免安裝版 zip（#2）

每個版本發佈兩個 zip（檔名由 `ci.py portable-name` 決定，和 MSI 並列）：`WhisperNib-<版本>-portable.zip`（純程式）與 `WhisperNib-<版本>-q8_0-portable.zip`（附 q8_0 模型與即時預覽的 adapter，約 1.0 GB；adapter 在 zip 裡的 `models\`，程式在模型資料夾找不到時會到這裡找，#208；使用者要求目標機器上什麼都沒有也要能用）。內容就是 MSI 用的那個 staged 資料夾（`build/stage-app`、`build/stage`），差別只有：

- **只有一個最上層資料夾 `WhisperNib\`**（解壓縮不會把檔案撒在目前的資料夾裡；用「解壓縮全部」會多一層同名資料夾，無害）。
- **`models\variant.txt` 寫 `portable`**（stage 原本寫 `app` 或 `q8_0`，MSI 照舊）。`updater.installed_variant()` 不認得它，所以程式內更新**維持關閉**（`installed variant unknown`）：它的安裝步驟是 MSI，對 zip 版會另外裝一份。issue #2 寫的「只通知、附下載連結」的更新程式**尚未實作**（那是應用程式的改動，不是 CI）；在那之前 zip 版沒有任何更新提示，下載頁如實寫了。
- **附模型版的模型放在 `models\ggml-whisper-turbo-zhtw.bin`**，也就是 `resolve_model` 第三條規則（`bundled`）讀的位置，所以不需要特別的 portable 規則；模型資料夾（`%LOCALAPPDATA%\WhisperNib\models`）裡有模型時那個優先。純程式版第一次啟動沒有模型，用程式內下載（`updater.client_from_environment` 對不認得的 variant 仍可下載模型）或手動放進模型資料夾。
- **設定與記錄檔照舊在 `%APPDATA%\WhisperNib`**（與 MSI 版共用，也共用單一執行個體鎖）；不做「設定放在程式旁」的真 portable（issue 說另議）。
- **CI**：`Build the portable zips`（`check-size` 確認 < 2 GiB）→ 兩個煙霧測試：把 zip 解壓縮到 `build\非 ASCII 可攜版`（中文與空白，#79 的條件），用**空的** `APPDATA`／`LOCALAPPDATA`（一台從沒跑過這個程式的機器）跑 `--selftest`。附模型版 `--load-only`：模型要從資料夾載入（`model_source: bundled`，經非 ASCII 路徑以 UTF-8 交給 whisper-server）、設定檔建在空的 APPDATA 底下而不是程式旁邊、模型資料夾仍是空的；純程式版走 selftest 的無模型案例。唯一的完整轉寫仍是第一次 MSI 安裝那一步。
- **SmartScreen／解除封鎖**：未簽章，下載的 zip 帶有「來自網際網路」標記；下載頁連到 [`release-files.md`](release-files.md#免安裝版)，它的第一步就是「先對 zip 按右鍵 → 內容 → 解除封鎖，再解壓縮」，並說明群組原則與 Windows 11 智慧型應用程式控制的情形。

### FFmpeg（#14）

「逐字稿」視窗用 FFmpeg 把影音檔解碼成 16 kHz 單聲道 PCM。Windows 版自帶一份以解碼為主、**LGPL** 的 FFmpeg（規格 §5.6；計畫 Task P1）。除了解碼，它只會寫出程式要的東西：轉寫用的原始 s16le，以及 #123 的「每一句的音訊」匯出用的 WAV 與 FLAC（見 `docs/transcript-audio-export.md`）；沒有影片 encoder，也沒有有損的音訊 encoder。

- **來源**：`ffmpeg.org/releases/ffmpeg-<FFMPEG_VERSION>.tar.xz`，workflow 釘 `FFMPEG_VERSION` 與 `FFMPEG_SHA256`；`build-ffmpeg.sh` 先核對 SHA-256 才解壓縮。目前是 9.1（`1a4d394a…2433`）。
- **編法**：mingw-w64 在 Ubuntu 上交叉編譯，`--enable-shared --disable-static`（DLL 放在 `ffmpeg.exe` 旁邊，使用者可以換掉，LGPL 第 6 條）；`--disable-gpl --disable-nonfree --disable-everything --disable-autodetect`，只開常見錄音檔的 demuxer（mov、matroska、mp3、wav、flac、ogg、aac）與音訊 decoder、`aresample`／`aformat`／`anull` filter、`file`／`pipe` protocol，以及 `media.py` 寫出用的 muxer 與 encoder：`pcm_s16le,wav,flac` 與 `pcm_s16le,flac`（轉寫用的原始 s16le，加上 #123 的 WAV 與 FLAC；轉成 16 位元靠上面已有的 `aresample`／`aformat`）。`--disable-autodetect` 也關掉 threads，所以另外 `--enable-w32threads`（`ffmpeg` 程式需要 threads；pthreads 會多帶 `libwinpthread-1.dll`）；`--extra-ldflags=-static-libgcc`。configure 對不認得的元件名稱只會警告，腳本把這個警告當成錯誤（`--enable-muxer=s16le` 曾因此默默少了 muxer）。完整參數寫進 `CONFIGURE.txt`，就是 `THIRD_PARTY_NOTICES.txt` 引用的那一份。
- **檢查**（`ci.py check-ffmpeg`）：`ffmpeg.exe -buildconf` 必須印出設定，且不含 `--enable-gpl`、`--enable-nonfree`、`--enable-libx264`、`--enable-libx265`；`-L` 必須寫 GNU Lesser General Public License；每個 `.exe`／`.dll` 的 import（含 delay-load）只能是 Windows 系統 DLL（`WINDOWS_SYSTEM_DLLS`）或資料夾裡的 FFmpeg DLL，`libwinpthread-1.dll`、`libgcc_s_*.dll` 之類的 mingw runtime 一律失敗；整個資料夾小於 20 MiB；用程式自己的 `media.decode_to_pcm` 解碼 `tests/fixtures/transcripts/tones.mp4`，樣本數要在 6 秒 ±0.05 秒內。**（#123）也要能寫出音訊片段**：同一個 `media.cut_clip` 從 `tones.mp4`（44.1 kHz 立體聲）、`tones.wav`（8 kHz 單聲道）、`tones.mkv`（48 kHz 立體聲）各切 2 秒成 WAV 與 FLAC（`ci.clip_problems`），讀回檔頭：取樣率與聲道數和來源相同、16 位元、長度 2 秒 ±0.05 秒；少了 muxer、encoder 或 filter 都會在這裡失敗。**這一步只在 Windows runner 上實際執行 `ffmpeg.exe`（`freeze` job 的「Check the bundled FFmpeg」），Linux 上的 `--no-run` 只查檔案。**
- **在真的 Windows 上解碼**（`ci.py decode-fixtures`，步驟「Smoke - the staged FFmpeg decodes every media fixture」，在 `trials` job）：staged 的 `ffmpeg\ffmpeg.exe` 經 `media.decode_to_pcm` 解碼 `tests/fixtures/transcripts/` 的每個檔案，外加一份複製到 `會議 錄影\第 3 次.mp4`（中文與空白）的 `tones.mp4`；每個都要是 6 秒，沒有音軌的 `video-no-audio.mp4` 要回報 `no_audio`。
- **授權聲明**：`ci.py notices --ffmpeg-dir` 加上 `FFmpeg (decode-only build: ffmpeg.exe and its libav* DLLs)` 一項：LGPL-2.1-or-later 全文、configure 參數、tarball 網址與 SHA-256；三者缺一建置就失敗（`notices.hand_problems`）。原始碼沒有修改，所以「對應的原始碼」就是那個 tarball 加上 `CONFIGURE.txt`。
- **編譯器執行階段的授權**（#471）：編譯器會把 MinGW-w64 執行階段和 libgcc 的一部分連結進每個檔案。
  - `build-ffmpeg.sh` 從它用的 Ubuntu 套件取出授權文字，寫成 `MINGW-W64-RUNTIME.txt` 和 `GCC-RUNTIME-EXCEPTION.txt`。套件的版本寫在 `SOURCE.txt`。
  - `ci.py notices` 用它們加上兩項。少了文字或版本，建置就失敗。
  - 改連結的選項，或加入用同一個編譯器建置的檔案時，`tests/test_notices.py` 會失敗。先看多連結了什麼，再補上聲明。
- **把 tarball 一起放進 release（目前不做）**：要讓原始碼和 MSI 放在同一個地方（ffmpeg.org 搬檔也不受影響），在「Publish the MSIs, source zip, checksums and notes」步驟的 `ci.py sums` 之前，下載 `https://ffmpeg.org/releases/ffmpeg-$env:FFMPEG_VERSION.tar.xz` 到 `out/`、核對 `FFMPEG_SHA256`，再把它加進 `ci.py release-assets` 和 `tools/release_draft.py` 的 `PARTS`。每個 release 多約 12 MB。
- **換版本**：改 workflow 的 `FFMPEG_VERSION`／`FFMPEG_SHA256`（快取 key 含版本，會重建）；SHA-256 自己下載 tarball 後用 `sha256sum` 算。

### 錄音小工具（#376）

`app-audio-helper.exe` 錄下一個 Windows 程式的聲音。原始碼在 `tools/app-audio/`，用法見它的 [`README.md`](../tools/app-audio/README.md)。

**它放在哪裡**

- 安裝後在 `<安裝資料夾>\app-audio\app-audio-helper.exe`。
- 兩種 MSI 和兩個免安裝版 zip 都有它。
- `WhisperWriter.wxs` 不必改。它收進整個 staged 資料夾，只排除模型。
- 這個功能沒有顯示時，檔案也在。使用者的程式不會啟動它，只有 `--selftest` 會問它。

**它從哪裡來**

1. job `version` 決定版本。
2. job `app-audio` 用 `tools/app-audio/build.sh` 建置。exe 帶有程式的版本。
3. `ci.py check-app-audio` 檢查版本、大小（小於 2 MiB）和用到的 DLL。只能用 Windows 自己的 DLL。它也檢查授權文字是否齊全。
4. 檔案連同 SHA-256 交給 `freeze`。`freeze` 先用 `ci.py handoff-check` 核對，再使用。
5. `ci.py stage --app-audio` 把 exe 放進套件。沒有 exe 就失敗。

- 快取的 key 是版本加上 `tools/app-audio/` 的雜湊。
- 正式發佈時沒有快取可用，因為版本是新的。那時需要 Docker Hub、crates.io、Debian 和 Rust 的網站。
- 網路一時出錯時，`build.sh` 會重試，最多約五次。下載的東西仍然要和釘住的雜湊相同。
- 小工具建置失敗，整個發佈就失敗。不會有少了它的套件。
- 「兩次建置得到相同的檔案」由 `app-audio.yml` 檢查，不在這裡。
- exe 沒有簽章，和我們的其他檔案一樣。

**大小**：exe 約 0.35 MB。授權文字約 0.17 MB。

**授權聲明**（`ci.py notices --app-audio-licences`）有四項：

| 項目 | 文字從哪裡來 |
|---|---|
| 23 個 crate | crate 自己的檔案，依 `Cargo.lock` |
| Rust 標準函式庫，和它裡面的 13 個 crate | 釘住的 Rust 套件，和 `library-crates.txt` |
| MinGW-w64 執行階段 | 建置映像裡的 Debian 套件 |
| libgcc | 建置映像裡的 Debian 套件 |

- `tools/app-audio/licenses.sh` 在編譯前收集文字。少了一份，建置就失敗。
- 換 Rust 的版本時，要一起更新 `library-crates.txt`。做法在 `tools/app-audio/README.md`。

**CI 怎麼試它**

- `--selftest` 回報 `app_audio`：小工具的版本，和 `--probe` 的回答。
- 版本必須和程式相同。「Windows Audio 服務沒有執行」也算是回答。
- 安裝測試先啟動 Windows Audio 服務，再用安裝好的 exe 錄一個程序 1 秒（`ci.py app-audio-test`）。
- 服務有執行時，`--selftest` 會用程式自己的錄音方式錄自己 1 秒。
- 服務啟動後的第一次安裝測試帶 `--needs-audio`。沒有錄到就失敗。
- runner 沒有音效裝置，所以錄到的是無聲。真的聲音要用手試，見 [`TESTING.md`](../tools/app-audio/TESTING.md)。
- `app-audio.yml` 用 `ci.py app-audio-close` 請 Restart Manager 關閉執行中的小工具。

**安裝時怎麼關閉它**

- 小工具有一個不顯示的視窗。安裝程式請它結束時，它自己停止。
- 還沒有這個視窗時，在測試機上按兩下 MSI，會多出一個英文對話框。它要使用者自己關閉程式。
- 那時 Windows Installer 為什麼關不掉它，還不知道原因。
- CI 只證明小工具會因為這個視窗自己結束。在 CI 的機器上，沒有視窗的程式也會被 Ctrl+C 關閉。
- 安裝程式能不能關閉它，要在測試機上用真的 MSI 試。

### `--selftest`

`WhisperNib.exe --selftest <wav> [--report <json>] [--no-gpu] [--load-only] [--hold <秒>]`：不開任何視窗，載入真正的使用者設定 → 啟動後端 → 轉寫 → 後處理，印出字數，並把細節寫進 JSON（視窗程式不一定有 stdout）。也可以拿來在同事的電腦上診斷，例如 `--report %TEMP%\ww.json` 不加 `--no-gpu`，看 `load_s`、`transcribe_s` 與 `whispernib.log` 裡 whisper-server 的 backend 訊息。`--load-only`（CI 用，#12）啟動引擎就停、不轉寫，報告帶 `load_only: true`、沒有 `transcribe_s`。自訂詞彙保留（#49 起 prompt token 數由模型檔的詞彙表在本機算，不再是一次 whisper-server 請求），報告多了 `prompt_tokens` 與 `prompt_source`；`prompt_source` 若是 `server probe`（模型檔讀不出來，退回舊的探測請求）CI 判失敗。

`--selftest` 也檢查字型和勾選框（#483）。它在 Windows 真正的畫面平台上，另外開一個程序來做（`--font-check`）：

- 載入程式和 fomantic-qt 帶的每個字型檔。
- 畫出打勾、橫線和停用的勾選框，看有沒有記號。
- 字型載不進來、畫的時候出錯，或程序中途結束，CI 就失敗（`ci.check_fonts`）。

### CI 時間（#12）

whisper.cpp 的 encoder 固定處理 30 秒視窗，所以一次請求的成本與音檔長度無關。實測（run `47760855747`，0.2.1-rc.1，GitHub runner 2 個 vCPU）：載入 0.9 GB 模型 1.3 秒，但 app 啟動時的 prompt 探測（1 秒靜音）46 秒、11 秒的 jfk.wav 轉寫 49 秒、裸 whisper-server 的轉寫 47 秒。因此「換成短音檔」省不了時間，省時間的辦法是少送請求：只有「Install the q8_0 MSI and run it」做完整轉寫（含探測），其餘 smoke 步驟只驗證引擎能從該佈局／該模型啟動（`--load-only`、`--health-only`）。`tests/test_ci_load_only.py` 釘住「預設路徑只有一個步驟送請求」。

### MSI 的設計

- `Scope="perUser"`，裝到 `%LOCALAPPDATA%\Programs\WhisperNib`，不跳 UAC。
- UpgradeCode `ac4a2375-0075-4f29-9fc8-4fe2bb8cbf66` **永遠不要改**：所有版本與兩種模型共用，`AllowSameVersionUpgrades="yes"` 讓同版本的 `app`／`q8_0`／`f16` 互相取代；下載的模型在安裝資料夾之外、不是任何 component，所以不受影響。
- 產品名稱與檔名帶 variant（0.2.2 改名，#44）：`WhisperNib (q8_0)`、`WhisperNib (app)`，檔名 `WhisperNib-0.2.2-app.msi`；0.2.1 以前叫 `WhisperWriter zh-TW (q8_0)` 等、`WhisperWriter-zhTW-0.2.0-app.msi`。f16 MSI（只建到 0.2.1 以下）維持舊檔名 `WhisperWriter-zhTW-<版本>-f16.msi`（`ci.py release-assets`）。app-only 的舊檔名副本只附到 0.4.3（#470）。UpgradeCode 不變，所以舊產品會被升級掉。
- Cabinet 內嵌。只有程式的 MSI（`app`）用 LZX（`CompressionLevel="high"`，#429）。附模型的 MSI 用 `mszip`：LZX 讓它的建置多約 4 分鐘。`MaximumUncompressedMediaSize=512`（MB），模型會自己一個 cabinet。f16 模型 1,624,555,275 bytes，在 CAB 單檔與單一 cabinet 的 2 GB 上限之內，整個 MSI 也在 GitHub release asset 的 2 GiB 之內（CI 會檢查）。
- 解除安裝不動 `%APPDATA%\WhisperNib`，也不動 `DisabledHotkeys`。
- 每次建置都以 `wix msi validate -wx` 跑 Windows Installer 的一致性檢查（ICE），兩種 MSI 都要零發現。只抑制五項，都是 #139 之前就有、刻意如此的：ICE38（打包進來的檔案以檔案本身當 KeyPath，不是 HKCU 的值；那是為漫遊設定檔訂的規則，`%LOCALAPPDATA%` 不漫遊）、ICE60（附帶的檔案有版本、沒有語言）、ICE61（允許同版本互相取代）、ICE64（使用者設定檔裡的資料夾沒有 RemoveFolder：模型與使用者的檔案要留下）、ICE91（這個套件只有 per-user）。

### 第一次安裝的頁面與桌面捷徑（#139，0.3.3 起）

**第一次安裝** = 電腦上沒有任何同 UpgradeCode 的產品（不論版本、variant、舊名 WhisperWriter zh-TW），在 `WhisperWriter.wxs` 是 `FirstInstall`：`NOT Installed AND NOT WIX_UPGRADE_DETECTED AND NOT WIX_DOWNGRADE_DETECTED`。

| 情況 | 顯示什麼 | 桌面捷徑 | 由誰證明 |
|---|---|---|---|
| 第一次安裝，按兩下 MSI，保持勾選 | 第一頁 → 進度視窗 → 最後一頁 | 建立；記下「安裝程式建立的」 | `first-install-test` 4 |
| 同上，取消勾選 | 同上，最後一頁只提「開始」功能表 | 不建立 | 同，3 |
| 同上，第一頁按「取消」、Esc 或右上角的 X | 第一頁 → 「已取消，這台電腦沒有任何變更」；msiexec 結束碼 1602 | 什麼都沒裝 | 同，1、2（Alt+F4 代替 X） |
| 安裝到一半按「取消」（Enter 或滑鼠；Esc 在進度視窗沒有作用，那是 Windows Installer 的限制） | 「要停止嗎？」（預設是「繼續」）→ 復原 → 「已取消…」；1602 | 什麼都沒裝 | 同，`2-stop` |
| 桌面上已有使用者自己的 `WhisperNib.lnk` | 沒有核取方塊，改寫「安裝程式不會更動它」 | 不碰 | 同，8 |
| `/qn`、`/passive`，沒有指定 | 不問（`/passive` 只有進度視窗） | 不建立 | `desktop-shortcut-test` |
| `/qn DESKTOPSHORTCUT=1` | 不問 | 建立 | 同 |
| 程式內更新（`/passive WWRELAUNCH=1`） | 與以前相同：Windows Installer 內建的進度視窗 | 不碰 | `update-test`（原本的斷言不變）、`first-install-test` `7-passive`、`desktop-shortcut-test` |
| 手動裝新版、同版本另一個 variant、同一個 MSI 再裝一次（WhisperNib 沒有在執行） | 只有我們的進度視窗，做完自己關閉，不用按任何東西 | 不碰 | `first-install-test` 5、6，`previous-upgrade-test` 第 ③ 段 |
| 手動裝新版，WhisperNib 正在執行 | 進度視窗，加上**一個問題**：按「確定」會先關閉列出的程式（以前也問，見下方） | 不碰 | `previous-upgrade-test` 第 ④ 段 |
| 手動裝較舊的 MSI | 與以前相同的一句話（已安裝較新的版本），按「確定」就結束 | 不碰 | `first-install-test` 7 |
| 更新前使用者把捷徑刪了或改名 | – | 不放回來；改名的檔案不碰 | `desktop-shortcut-test` |
| 更新時給了 `DESKTOPSHORTCUT=1` | – | 不建立（更新永遠不寫桌面） | 同 |
| 解除安裝 | 與以前相同 | 刪掉安裝程式建立的那個 | 同 |
| 桌面被重新導向（OneDrive、別的資料夾） | – | 用 Windows 回報的資料夾 | 同（另一個本機資料夾，名稱含中文與空白） |
| 桌面在連不上的網路路徑、資料夾不存在 | 第一頁沒有核取方塊 | 不建立；安裝、更新、解除安裝都成功 | 同 |
| 桌面拒絕寫入 | Windows Installer 的警告 1909（說捷徑無法建立），按「確定」後繼續；最後一頁仍會提到桌面（它沒辦法再查一次檔案在不在） | 沒有；安裝成功 | `first-install-test` 9 |

靜默安裝要桌面捷徑：`msiexec /i WhisperNib-<版本>-app.msi /qn DESKTOPSHORTCUT=1`。按兩下安裝時也可以給 `DESKTOPSHORTCUT=0`，讓核取方塊一開始不勾。

**頁面怎麼做：兩個方案與決定（維護者，2026-12-16）。** MSI 只要有 `Dialog` 資料表，Windows Installer 在完整介面（按兩下）就不再顯示**任何**內建視窗，包括進度；沒有自己做進度視窗的話，手動更新時什麼都看不到（量過，run `49698856931`）。`/passive` 不受影響。所以只有兩條路：

| | 自訂動作 DLL 顯示兩頁（做過、測過，沒有採用） | **`.wxs` 裡的 Dialog（採用）** |
|---|---|---|
| 手動更新時的畫面 | 與以前一模一樣（MSI 沒有 Dialog） | 進度視窗換成我們自己的；一樣不用按 |
| 安裝檔裡的東西 | 一個未簽章的原生 DLL，由 msiexec 載入 | 只有資料表，沒有新的程式碼 |
| 風險 | 防毒軟體誤判（#77 的教訓）、要維護 C 程式碼 | 內建視窗要自己重做幾個 |

決定用 Dialog：安裝檔裡不放未簽章的原生程式碼，代價是手動更新時進度視窗長得不一樣。DLL 版在 commit `670daec`。

- 自己寫的小對話框，不用 WiX 的 UI 擴充套件：需要的只有兩頁、進度、取消、錯誤與使用中的檔案，擴充套件帶來的是授權頁、點陣圖與一整組流程，還多一個要釘版本的相依套件。
- 文字是繁體中文，所以資料庫的 code page 是 65001（UTF-8；Language 仍是 1033）；字型是微軟正黑體 UI，沒有這個字型時由 GDI 代換。**不能用 950**：Windows Installer 依資料庫的 code page 替**自己的**視窗選字型，950 會讓程式內更新（`/passive`）的視窗變成新細明體；65001 與以前的套件選的字型完全相同（量過，run `49767363185`，`first-install-test` 會檢查記錄檔裡的字型）。
- 縮放：msiexec 是 system DPI aware，對話框與字型一起依登入時的縮放放大。在 runner 上把螢幕真的切到 125％、150％、175％ 看過每個對話框，比例不變、沒有字被切掉（run `49756195318`；runner 的 1920×1080 螢幕不提供 200％）。
- 進度視窗不顯示動作文字：那些由 Windows Installer 以套件的語言（英文）產生。錯誤訊息的內文也由 Windows 提供，語言跟著 Windows。
- 最後一頁沒有「立即啟動」：讓程式在安裝後啟動的只有 `WWRELAUNCH`（程式內更新），這裡不碰它。
- Windows Installer 以名稱找對話框，格式也是它定的：`ErrorDlg` 的第一個控制項必須是 `ErrorText`、要有 `ErrorIcon`、按鈕要 `TabSkip="yes"`，否則使用者看到的是錯誤 2814／2835，不是原本的訊息（量過；ICE20 只抓得到第一項）。

**WhisperNib 正在執行時手動裝新版：以前與現在。** 分清楚兩種情況（在 runner 上用公開的 0.3.0、0.3.2 量的，run `49746465167` 與後續的一次）：

| | 以前（0.3.2 以前的 MSI） | 現在 |
|---|---|---|
| 按兩下 | **會問**：內建視窗列出 WhisperNib，預設「自動關閉應用程式」，另有「不要關閉」。按「確定」後程式被關閉，結束碼 0，沒有排隊等重新開機的檔案 | 同樣問一次，用我們的對話框：「確定」關閉程式並繼續，「取消」停止。結束碼 0、沒有排隊的檔案。沒有「不要關閉」，因為那會讓舊程式在被換掉的檔案上繼續跑，0.3.0 以前還會排隊（#130） |
| `/passive` | 不問，直接關閉程式，結束碼 0 | 相同 |

這個問題不是新 MSI 問的，而是它移除**舊產品**時由舊 MSI 的 InstallValidate 發出的，舊 MSI 已經在使用者電腦上，新套件的任何屬性都管不到，只能決定用哪個對話框顯示。不問的做法試過兩種都不行：不放 `MsiRMFilesInUse`，使用者會看到錯誤 2803；放一個隱藏、自己回答的對話框，安裝會以 1603 失敗。程式沒有在執行時不會出現。

**程式正在啟動時（#248）。** 安裝程式透過 Restart Manager 關閉程式：先送 `WM_QUERYENDSESSION`，再送 `WM_ENDSESSION`。事件迴圈開始之後（CI 的機器上約在啟動後 0.7 秒，系統匣圖示出現時），程式收到要求後 1 秒內結束（量過，run `51419952504`）。還沒有視窗時關不掉：Restart Manager 對沒有視窗的程式只能強制結束，而 Windows Installer 預設不強制（同一次執行，啟動當下就問，得到 351）。兩者之間，有視窗但系統匣圖示還沒出現時，修正以前**程式不會結束**：Restart Manager 等了約 33 秒才放棄（量過，run `51426460762`）。#248 那次失敗（run `51056108905`，安裝程式等了 34 秒）就是在 `app start`（1.5 秒）與 `Qt ready`（6.1 秒）之間按的「確定」：安裝完的第一次啟動，這一段特別久。依 Qt 6.12.1 的原始碼，這時的視窗只有 Qt 自己的 `ScreenChangeObserver` 與 `ThemeChangeObserver`，它們把 `WM_ENDSESSION` 交給 `DefWindowProc`，等於沒有人聽到；系統匣的視窗也不理它，只認 `WM_CLOSE`。所以 `main.py` 在 `QApplication` 之後立刻建立一個不顯示的 `QWindow`（`_window_that_hears_the_end`），由 Qt 處理這個訊息。它只有 `Tool` 與不接受焦點的樣式，不進工作列、Alt-Tab 與無障礙樹，也不會拒絕登出（沒有人連接 `commitDataRequest`）。修正後（run `51468208690`）：程式在第一個視窗出現 0.05、0.1、0.15 秒後被停住 2.6 秒，這時送出要求，都在 3.3 秒內結束，也就是恢復執行後不到 1 秒；啟動 1、3、10 秒後要求，1 秒內結束；結束碼都是 0，沒有留下 whisper-server。兩種情況仍然關不掉：它出現之前；以及要求送到後 5 秒內事件迴圈還沒開始，Restart Manager 等不到回答就放棄（run `51436688813`，安裝後第一次啟動時迴圈到 11 秒才開始）。登出時也一樣：主視窗用 X 關掉後就沒有原生視窗，只剩系統匣圖示，程式原本聽不到登出。CI 的 `ci.py close-while-starting` 從外面把程式停在第一個視窗出現之後，問完再讓它繼續，檢查這個情況；另外送登出與「登出被取消」時的訊息：前者 0.6 秒內結束，後者 5 秒後仍在執行（同一次執行）。這不是真的登出；Windows 在登出時讓程式活多久，還沒有量過，所以未存的文字在 `aboutToQuit` 裡最先寫出（#281）。

**為什麼捷徑不屬於任何產品。** MajorUpgrade 先把舊產品整個移除再裝新的；捷徑若是一般 component，每次更新都會被刪掉重建（圖示跑位、使用者加在「目標」後面的參數消失），還得猜該不該重建。所以寫捷徑的 component 沒有 GUID：第一次安裝寫一次，之後 Windows Installer 不再記得它，更新完全不碰桌面。跟著版本走的只有標記 `HKCU\Software\WhisperNib` 的 `DesktopShortcut`（`DesktopShortcutOwner`）：真正解除安裝時（沒有 `UPGRADINGPRODUCTCODE`）才刪檔。更新時若桌面在、捷徑不在，標記就丟掉，之後使用者自己做的同名捷徑不會被當成安裝程式的。捷徑刻意不帶 `Icon`：安裝程式的圖示檔放在以 ProductCode 命名的資料夾，下一次更新就沒了。

**`DesktopFolder` 不能當成這個套件的 Directory**：Windows Installer 每次安裝都會解析所有 Directory，桌面在連不上的網路路徑時會以錯誤 1606（不存在的磁碟機是 1327）讓**整個安裝或更新**失敗（量過）。因此只在確定要寫、要刪，而且 AppSearch 找得到那個資料夾時才指過去。

**已知的界線**：使用者刪掉安裝程式的捷徑、在下一次更新**之前**又自己做了一個同名的 `WhisperNib.lnk`，然後直接解除安裝，那一個會被當成安裝程式的而刪掉（它指向的程式也已經移除）。

CI 在 runner 的互動式桌面上用真的鍵盤操作每個對話框，截圖在 log artifact 的 `first-install/`。核取方塊的狀態讀的是 MSAA；另外用原生的 UI Automation 對照過，勾選與取消勾選兩邊一致。**CI 看不到的**：繁中 Windows 上的實際樣子、真的 OneDrive 桌面、報讀軟體實際唸出來的樣子。在 Windows 測試機上照下面確認（手動觸發的 run 附有兩個 artifact：`windows-app-msi-<run>` 是 `-app.msi`，`windows-update-msi-<run>` 是版本高一號的 MSI）：

1. 先解除安裝，按兩下 MSI（SmartScreen → 仍要執行）：第一頁出現在最前面，有圖示、版本、安裝位置、「只為目前的使用者安裝…」、已勾選的「在桌面建立捷徑」；字型是微軟正黑體，沒有字被切掉。150％、200％ 縮放各看一次。
2. 焦點一開始在「安裝」；Tab 依序到「取消」、核取方塊；空白鍵與 Alt+D 切換勾選；Esc 與右上角的 X 等於取消，什麼都沒裝。
3. 開啟朗讀程式（Win+Ctrl+Enter）再走一次：唸得出標題、內文、核取方塊與它的狀態、按鈕。
4. 勾選後安裝：看得到進度，最後一頁提到桌面；桌面捷徑的圖示正確、能開啟程式；「完成」之後程式沒有自己啟動。
5. 把桌面捷徑移到別的位置，先結束 WhisperNib，按兩下版本較高的 MSI：只有「正在更新到 WhisperNib …」的進度視窗，做完自己關閉；捷徑還在原來的位置、圖示正常。再開著 WhisperNib 做一次：問一次要不要先關閉它，按「確定」後程式結束、更新完成。
6. 用程式內更新再更新一次：和以前一樣，更新後自動啟動，捷徑不變。
7. 刪掉捷徑後再更新：沒有回來。解除安裝：安裝程式建立的捷徑消失，自己做的還在。
8. 桌面由 OneDrive 備份的電腦上重複 1、4、5、7。
## 發佈新版本

1. 確認 `main` 上的單元測試全過：`QT_QPA_PLATFORM=offscreen ~/venv/whisper-nib-314/bin/python -m unittest discover -s tests -p 'test_*.py'`。靜態檢查有 `GONE` 時，更新 baseline 並 commit：`~/venv/whisper-nib-static/bin/python tools/static_check.py --write`（[`dev-setup.md`](dev-setup.md)）。
2. 有改 Python 依賴時：改 `pyproject.toml`，`poetry lock`，再 `poetry export --only main,windows,build -o packaging/windows/requirements.txt`（需要 poetry-plugin-export；雜湊預設就會寫入）。忘了匯出的話 `tests/test_poetry_lock.py` 會失敗。細節見 [`dev-setup.md`](dev-setup.md)。
3. 想先試建：Actions → windows-msi → Run workflow。在 `main` 上用要發佈的版本試建，tag 就能沿用它的檔案（見上方「tag 沿用手動 run 的檔案」）。
4. 不需要任何 secret：更新程式不帶 token（0.2.2 起）。
5. 發佈：`git tag -a v0.3.0 -m 'WhisperNib 0.3.0' && git push github v0.3.0`（0.3.0 起推 `vX.Y.Z[-rc.N]`，**不要再推 `win-v…`**，見「Release tag」）。版本號取自 tag 去掉 `v`（或手動推的 `win-v`），必須是 `x.y.z`，或 `x.y.z-rc.N`（測試版：只有 `beta` 頻道的使用者會收到；一樣是 prerelease）。**rc 的 MSI `ProductVersion` 只能是數字，所以 `0.2.0-rc.1` 的 MSI 內部版本是 `0.2.0`**（CI 的 `MSI_VERSION`）；完整字串仍在 `build-info.json`、資產檔名（`WhisperWriter-zhTW-0.2.0-rc.1-q8_0.msi`）與 release 標題。`AllowSameVersionUpgrades="yes"` 讓 rc.1 → rc.2 → 正式版 0.2.0 都是同版本升級，直接就地取代。手動觸發的 `version` 也可填 `0.2.0-rc.1`。**推 tag 前先建一個標題等於版本號的 GitHub milestone（例如 `0.3.6`），把這個 release 要有的 issue 都放進去**：workflow 的第一個 job `milestone-gate` 會找這個 milestone，裡面還有未關閉的 issue 就在建置之前失敗並列出它們；找不到 milestone 只警告，rc 版不檢查；release 公開後，最後一個 job `milestone-close` 會把它關掉。細節見 `docs/server-release.md` 的「The milestone gate」。
6. 檢查 release 的資產與 notes。三個 workflow 都完成後，release 才會公開。有一個失敗時，見 [`server-release.md`](server-release.md#when-one-workflow-is-red)。文字來自 `packaging/windows/release-notes.md`，檔案最上面的註解寫著測試版和正式版各要改什麼。
   - `ci.py notes` 填入 `@VERSION@`、`@SIZE_q8_0@`、`@SIZE_app@`、`@SIZE_portable@`、`@SIZE_portable_q8_0@`（有用到時還有 `@COMMIT@`），並拿掉所有 HTML 註解。
   - 兩行 rc 標記之間的部分只出現在測試版。標記裡的版本不是這一個 `-rc.N` 時，`ci.py notes` 失敗。
   - `## X.Y.Z 的新功能` 的版本不是這一版時，也會失敗。0.0.<run> 的 CI 建置不是 release，不檢查。
   - 發佈步驟建好所有檔案才執行它，所以推 tag 前先執行 `tests/test_release_page.py`，並試 `python packaging/windows/ci.py notes --template packaging/windows/release-notes.md --version X.Y.Z --commit abc --out /tmp/notes.md`。
7. 正式版：把 release 設成最新版。
   - workflow 建立的 release 一律是 pre-release，正式版也是。
   - 檢查完第 6 點，也核對過檢查碼，才執行 `gh release edit vX.Y.Z --prerelease=false --latest`。
   - rc 版不做這一步。
8. 換 whisper.cpp 版本：改 workflow 的 `WHISPER_CPP_TAG`／`WHISPER_CPP_SHA`。快取 key 含這兩個值，所以會自動重建。MSI 內附的 `whisper-server.exe` 是 fork（v1.9.6 加 `packaging/whisper.cpp/patches/` 的 patch 系列，#168）：`build-whispercpp.ps1` 用 `git am` 套用並要求 tree hash 等於 workflow 的 `WHISPER_CPP_PATCHED_TREE`（與 `packaging/linux/pins.env` 同值）；快取 key 也含 patch 檔，換 patch 會自動重建；`ci.py stage` 讀輸出資料夾的 `whisper.cpp-fork.txt`，patch 清單與 checkout 不符（例如還在用舊的快取）就失敗，也不會把測試程式 `whisper-stream-*.exe` 放進 MSI。更新 patch 系列的步驟在 `packaging/whisper.cpp/README.md`。MSVC 建置只能在 Windows runner 上驗證，本機沒有 MSVC。換模型：建新的 `models-*` release，在 `src/whispernib/models.py` 的 `ROUNDS` 最前面加一筆、`MODEL_ASSETS` 加一組（`MODELS_TAG` 就是最前面那一輪的 release；CI 與程式都讀它，新的一輪就是 MSI 內附的模型，程式裡的清單把舊的一輪標為「舊版」，見 `docs/models.md` 的「Rounds of the model」，#78）。舊的 release 不要刪也不要改：已安裝的舊版只認得它（#42 的 `models-r32` 就是這樣保留下來的，CI 的「Check the legacy models release is untouched」每次都檢查）。
9. 換 Python 版本：改 workflow 的 `PYTHON_VERSION`。發版前要確認它是**該 minor 在 python.org 上最新、而且有 Windows 安裝檔的 patch**，而且該 minor 還在 bugfix 階段（見下節）。

**正式版還要改 README 的下載連結**（#312）。`README.md` 和 `README.en.md` 直接連到安裝檔和 AppImage，連結裡有版本號。

1. 在寫 CHANGELOG 的正式版標題（`## X.Y.Z`）的那個 commit，把連結改成新版本。tag 和檔名都要改。
2. 執行 `tests/test_readme_downloads.py`。連結還是舊版本，或指到 `-rc` 版時，它會失敗。
3. release 完成後，在瀏覽器按一次每個連結。在那之前，連結的回應是 404。

**開始做下一版時要改版本號**（#394）。

1. 把下面四個檔案的版本號改成下一版。數字要相同，不寫 `-rc.N`。
   - `docs/api/openapi.yaml` 的 `info.version`
   - `pyproject.toml` 的 `version`
   - `deploy/helm/whisper-server/Chart.yaml` 的 `version` 和 `appVersion`
   - `deploy/compose/.env.example` 的 `WHISPERNIB_VERSION`
2. 執行 `tests/test_api_compat_gate.py`。版本號落後 CHANGELOG 時，它會失敗。
3. 執行 `tests/test_openapi_spec.py`、`tests/test_helm_chart.py`、`tests/test_compose_static.py`。四個檔案不一致時，它們會失敗。

API 的檢查用這個版本號決定能不能有不相容的改變。

### Python 版本檢查（#38）

Python 3.12 在 3.12.10 之後只出原始碼、不再有 Windows 安裝檔，所以 MSI 曾經一路附著一個沒有後續安全修補的 Python，卻沒有任何東西警告。`tools/python_currency.py` 就是為了讓這件事不能再默默發生（只用標準函式庫，測試在 `tests/test_python_currency.py`，不連網）：

```
python tools/python_currency.py windows --pinned 3.14.11 [--mode release|warn]
python tools/python_currency.py image --base python:3.14-slim [--mode release|warn]
```

- `windows`：讀 <https://peps.python.org/api/release-cycle.json> 取得該 minor 的階段，並用 HEAD 逐一探測 `https://www.python.org/ftp/python/<v>/python-<v>-amd64.exe`（從釘住的版本開始，往上加 patch，到第一個 404 為止），再順便看下一個 minor 的 `.0` 有沒有安裝檔（只是資訊，用 `info:` 印出）。判定依序是：`end-of-life`、`branch-not-stable`（還在 feature／prerelease）、`branch-not-in-bugfix`（security-only，之後不會再有安裝檔，必須換 minor）、`no-installer`、`newer-patch`（有更新的 patch）、`ok`。
- `image`：從 base image 的 tag 取出 minor（`python:3.14-slim`、`…/python:3.14-slim@sha256:…`，digest 釘住沒問題），bugfix 通過；security-only 只警告（不擋 release，但下一個 minor 該排了）；end-of-life、prerelease、查不到都失敗。
- `--mode release`（預設）：任何非 `ok` 的判定印 `::error::` 並以 1 結束；查不到資料（網路失敗，已重試 3 次、每次 20 秒 timeout）印「could not check」並以 2 結束，**絕不當成 ok**。`--mode warn`：同樣的發現只印 `::warning::`，以 0 結束（用在 branch push 與排程）。參數錯誤兩種模式都是 2。
- 本機先試：`python tools/python_currency.py windows --pinned <workflow 裡的 PYTHON_VERSION>`。

## Release tag（#32）

0.3.0 起 release 的 tag 是 `vX.Y.Z`／`vX.Y.Z-rc.N`（一個 release 涵蓋 Windows、Linux 與伺服器，「win」不再適用）。

- **0.3.0-rc.2 以前的程式只認 `win-vX.Y.Z`**，而且只讀 release 清單的前 20 筆。最後一個這種 tag 是 `win-v0.3.6`。
  - 它在 2026-12-27 已經排到第 27 筆，所以舊版找不到更新，會回報「已是最新版」（#470）。
  - 舊版要分兩步更新：先手動安裝 0.4.3，再從程式裡更新。步驟在[安裝說明](guide-install-windows.md#從很舊的版本更新)。
- 已經發佈的 `win-v…` release 都留著。
- 0.3.0-rc.3 以後的更新程式把 `v…` 與 `win-v…` 視為同一版本，只提供一次，資產取 `v…` release 的（`updater.pick_update`）。
- 手動推 `win-v…` tag 仍然會跑整個 workflow，但沒有理由這樣做。

## 已知限制

- **沒有數位簽章**：SmartScreen 會擋，要按「其他資訊」→「仍要執行」。之後若要簽章，需要 code signing 憑證，並在 `wix build` 後對 MSI（以及 exe、dll）簽章。
- **沒有在真的 AMD 顯示卡（RX 9070 XT、RDNA4）上測過**。CI 只驗證 CPU 路徑。選用的 lavapipe 步驟**沒有**跑到 Vulkan 運算：run `46908840412` 的 log 是 `load_backend: loaded Vulkan backend` 之後 `ggml_vulkan: No devices found.`、`whisper_backend_init_gpu: no GPU found`（ggml-vulkan 不把 lavapipe 這種 CPU 型的 Vulkan 裝置當 GPU 用），所以它只證明了一件事：`vulkan-1.dll` 在、但沒有可用裝置時，whisper-server 會正常退回 CPU。需要在同事電腦上確認：whisper-server 的 log 有列出 Vulkan 裝置（`ggml_vulkan: 0 = AMD Radeon …`）、轉寫正確、速度、顯示記憶體用量。
- **CPU fallback 很慢**：沒有 Vulkan 驅動（沒有 `vulkan-1.dll`）時 `ggml-vulkan.dll` 載不起來，whisper-server 自動用 CPU；beam 5 的 turbo 模型在 CPU 上一句話可能要數秒到數十秒。實測（GitHub runner，2 個 vCPU，q8_0，run `46908840412`）：frozen app 的 `--selftest` 啟動加 prompt 探測 47 秒，11 秒的 jfk.wav 轉寫 52 秒。
- 修正視窗的 Win+Q 流程（登錄檔合併、重新啟動檔案總管、重新註冊）只有單元測試（假的 winreg／user32），沒有在真的 Windows 桌面上點過（CI 的 runner 其實有互動式桌面，#139 的安裝頁面就是在上面測的，但這個流程還沒有寫成測試）。
- 設定視窗沿用上游的作法：值為 `false` 或 `0` 的欄位顯示時會換成 schema 預設值（`get_config_value(...) or meta['value']`），例如（rc.5 以前的）`use_gpu: false` 在設定視窗裡會顯示為勾選，存檔就變回 `true`。rc.6 起這個設定改成 `device: gpu | cpu`，設定視窗的「運算裝置」可直接選 CPU；舊檔的 `use_gpu` 載入時會換成 `device`。
- 設定視窗存檔會用 `yaml.dump` 重寫 `config.yaml`，註解會消失（Linux 版同樣如此）。
