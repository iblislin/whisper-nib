# 開發環境：Python 依賴（Poetry）

從 #17 起，Python 依賴寫在根目錄的 `pyproject.toml`，版本與雜湊鎖在 `poetry.lock`。這個專案不是可安裝的套件（`package-mode = false`），程式直接從 `src/` 執行。

**需要 Python 3.14**（0.3.0 起，#35；`requires-python = ">=3.14,<3.15"`）。3.15 要等 onnxruntime、opencc、webrtcvad-wheels 出 cp315 的 wheel。

## 依賴分組

| 群組 | 內容 | 誰用 |
|---|---|---|
| `main` | 兩個平台共用：PySide6-Essentials、音訊、pynput、pydantic、openai、opencc、tokenizers 等 | Linux 與 Windows |
| `linux` | faster-whisper（CTranslate2，釘在 4.8.1）與 CUDA 12 runtime（cuBLAS、cuDNN 9）、python-xlib、evdev、nvidia-ml-py | Linux 原始碼安裝 |
| `windows` | truststore（以及為了重現先前 uv 鎖定而釘住的 idna） | Windows MSI；**不含 CUDA** |
| `appimage` | `linux` 群組去掉 CUDA 與 faster-whisper，加上 truststore（#33） | Linux AppImage |
| `test` | 測試額外需要的（`packaging`：notices 用它判斷環境 marker） | 跑測試的環境 |
| `build` | PyInstaller | Windows MSI 與 AppImage 建置 |

pydantic 依平台分成兩個版本（Linux 2.13.4、Windows 2.14.4），是 #17 刻意保留的現況，不是錯誤。

## 安裝 Poetry

需要 Poetry 2.x；Windows 的依賴清單要用 `poetry export`，所以還要 poetry-plugin-export。建議裝在自己的 venv，不要裝進專案的 venv：

```sh
python3 -m venv ~/venv/poetry
~/venv/poetry/bin/pip install 'poetry>=2,<3' poetry-plugin-export
```

Poetry 自己跑在哪一版 Python 都可以，但**重新鎖定**（`poetry lock`）時它要看得到一個 3.14 的直譯器，否則會回 `Current Python version … is not allowed by the project`。在專案目錄先 `~/venv/poetry/bin/poetry env use python3.14`（會在 Poetry 的 cache 目錄建一個 venv），再 `poetry lock`。

## Linux：裝進既有的 venv

從 0.3.0 起 `bin/whispernib` 預設用 `~/venv/whisper-nib-314`（Python 3.14，#35）；要用別的 venv，設環境變數 `WHISPERNIB_VENV` 指向它。啟動器不寫死 Python 的小版本：CUDA 函式庫在 venv 的 site-packages 裡，路徑是問那個 venv 自己的 Python 得來的（`sysconfig` 的 `purelib`）；找不到 `$VENV/bin/python` 時直接報錯結束。舊的 `~/venv/whisper-writer`（3.12）不能直接升級成 3.14，要另建新的 venv，舊的留到確認新的沒問題再刪。

venv 已經存在時，啟用它，再叫 Poetry 不要另建 venv：

```sh
source ~/venv/whisper-nib-314/bin/activate
POETRY_VIRTUALENVS_CREATE=false ~/venv/poetry/bin/poetry install --only main,linux,test
```

注意：`poetry install` 會把 venv 裡的套件調成 `poetry.lock` 的版本。直接依賴以及只有 Linux 才裝的間接依賴（ctranslate2、av、onnxruntime、protobuf）都釘在 #17 之前 venv 的版本；兩個平台共用的間接依賴（anyio、httpx、huggingface-hub、certifi 等十幾個）一個 lock 只能有一個版本，鎖的是 Windows MSI 先前的版本，所以會跟著變動（2026-12-08 比對：都是升版）。要先看會動到什麼，加 `--dry-run`。

全新的 venv：

```sh
python3.14 -m venv ~/venv/whisper-nib-314
source ~/venv/whisper-nib-314/bin/activate
POETRY_VIRTUALENVS_CREATE=false ~/venv/poetry/bin/poetry install --only main,linux,test
```

`linux` 群組含 CUDA 的 wheel（cuBLAS 與 cuDNN 合計超過 1 GB）。CTranslate2 執行時需要 `LD_LIBRARY_PATH` 指到它們，`bin/whispernib`（`bin/whisperwriter` 是它的 symlink）會設好，細節見 [`NOTES-zh-TW.md`](NOTES-zh-TW.md)。

## Windows MSI 與 AppImage 的依賴清單

`packaging/windows/requirements.txt` 與 `packaging/linux/requirements.txt` 是**產生出來的**，不要手改。改了 `pyproject.toml` 之後：

```sh
~/venv/poetry/bin/poetry lock
~/venv/poetry/bin/poetry export --only main,windows,build -o packaging/windows/requirements.txt
~/venv/poetry/bin/poetry export --only main,appimage,build -o packaging/linux/requirements.txt
```

雜湊預設就會寫入（要去掉才需要 `--without-hashes`）。匯出的檔案涵蓋所有平台，每一行帶環境 marker；CI 用 `pip install --require-hashes --no-deps` 安裝，pip 只裝 marker 在 Windows 成立的那些，`packaging/windows/notices.py` 也只列那些。忘了重新匯出時，`tests/test_poetry_lock.py`（Windows）與 `tests/test_linux_packaging.py`（AppImage）會失敗。AppImage 的建置見 [`linux-appimage.md`](linux-appimage.md)。

## 本機使用內部鏡像

`pyproject.toml` 刻意不寫任何鏡像：專案會公開，GitHub 的 runner 也連不到內部的 index。要在自己的電腦上改走鏡像（下面的 `pypi.mirror.example` 換成你的鏡像；URL 尾端的斜線不能省）：

```sh
~/venv/poetry/bin/poetry source add --priority=primary mirror https://pypi.mirror.example/index/
```

這個指令會在 `pyproject.toml` 加一段 `[[tool.poetry.source]]`，之後重新 `poetry lock` 時鏡像的網址也會寫進 `poetry.lock`。**這兩個變更不要 commit**；用完後 `git checkout -- pyproject.toml poetry.lock` 還原。只是要安裝的話，另一個做法是先 `poetry export` 再用 pip 指定 index：

```sh
~/venv/poetry/bin/poetry export --only main,linux,test -o /tmp/ww-linux.txt
pip install --index-url https://pypi.mirror.example/index/ --require-hashes -r /tmp/ww-linux.txt
```

## README 截圖放在 Git LFS

`docs/images/` 底下的 PNG（README 的截圖，每次 release 由 `tools/readme_screenshots.py` 重拍）從 #81 起存在 [Git LFS](https://git-lfs.com/)：`.gitattributes` 把 `docs/images/**/*.png` 交給 LFS，commit 裡只有約 130 位元組的指標檔。舊的 commit 與 tag 裡仍是原本的 PNG，歷史沒有改寫。

clone 之後每台機器做一次（沒裝 `git-lfs` 的話先裝；Arch 是 `pacman -S git-lfs`）：

```sh
git lfs install
git lfs pull          # 已經 clone 過的，補抓圖檔
```

沒做的話，那些 PNG 會是指標檔（內容以 `version https://git-lfs.github.com/spec/v1` 開頭），`tests/test_readme_screenshots.py` 會明說是 LFS 指標、要執行 `git lfs pull`。重拍之後照常 `git add docs/images`，git 會自動換成指標並在 push 時上傳圖檔；沒裝 `git lfs install` 的 hook 時 push 不會上傳圖檔，要自己跑 `git lfs push origin <branch>`。CI 的三個 workflow 都不讀這些圖，所以 checkout 不用 `lfs: true`。

## 自己的 profile 放在 repo 外面

`profiles/` 只附一個範例（`whisper-turbo-zhtw-r3.2.yaml`）。自己的 profile 放在 repo 以外的個人 profile 資料夾（#43）：Linux 是 `${XDG_CONFIG_HOME:-~/.config}/whisperwriter/profiles`（和選 profile 用的 `~/.config/whisperwriter/profile` 放在一起），Windows 是 `%APPDATA%\WhisperWriter\profiles`；設了環境變數 `WHISPERWRITER_PROFILES_DIR` 時改用它指定的資料夾。程式（`ConfigManager.apply_profile`，路徑由 `app_paths.user_profiles_dir` 決定）、`bin/whisper-profile` 與評估集的計分工具都先找這個資料夾，再找 repo 的 `profiles/`；兩邊都有同名的檔案時，用個人資料夾那份。資料夾不存在時直接略過，程式不會自己建立。launcher 不用匯出任何東西，systemd 服務也不用改 unit：

```sh
mkdir -p ~/.config/whisperwriter/profiles     # 或者做成指向別處的 symlink
cp profiles/whisper-turbo-zhtw-r3.2.yaml ~/.config/whisperwriter/profiles/mine.yaml
whisper-profile                                # 列出找得到的 profile 與搜尋的資料夾
whisper-profile mine
```

## `bin/` 指令用哪個 Python

`bin/whisperwriter` 與 `bin/whisper-profile` 是 shell 腳本。其餘的 `bin/whisper-correct`、`bin/whisper-evalset`、`bin/whisper-evalset-score`、`bin/whisper-review`、`bin/whisper-review-web`，以及 `tools/` 裡可以直接執行的 `build_r4_user_set.py`、`dictation_stats.py`、`export_ios_settings.py`、`refresh_drafts.py`（其中 `dictation_stats.py` 與 `refresh_drafts.py` 由 systemd timer 啟動）是 Python 程式，第一行是 `#!/bin/sh`，接著一行用 venv 的 Python 重新執行自己（對 Python 來說那一行只是一個不做事的字串），所以檔案裡不寫任何人的家目錄。預設用 `$HOME/venv/whisper-writer/bin/python`（這幾支還沒跟著改成 3.14 的 venv，要用新 venv 就設 `WHISPERWRITER_PYTHON`）；venv 在別處時，設環境變數 `WHISPERWRITER_PYTHON` 指向那個 `python`：

```sh
WHISPERWRITER_PYTHON=/opt/ww/venv/bin/python bin/whisper-review --stats
```

視窗管理員的 Meta+Q 綁定、`~/bin` 裡指向這些檔案的 symlink 都不用改（程式以 `realpath` 找 `src/`）。找不到 Python 時 shell 會直接報錯，不會改用系統的 Python。

`bin/whisper-review-web` 的「sent」欄讀 Claude Code 的提示紀錄（預設 `~/.claude/history.jsonl`），**是選用的**：用別的路徑時設 `WHISPER_REVIEW_HISTORY`；沒有那個檔案時這一欄是空的，其他功能照常。

## 系統套件：FFmpeg

逐字稿功能（#14）用 FFmpeg 把會議錄影解碼成 16 kHz 單聲道 PCM。Python 依賴裝的是 pip 套件，FFmpeg 不是，要從系統套件管理員裝，並且要在 `PATH` 上（`ffmpeg -version` 能跑）：

```sh
sudo pacman -S ffmpeg          # Arch
sudo apt install ffmpeg        # Debian / Ubuntu
```

- **測試需要它。** `tests/test_transcript_media.py` 裡用真的 FFmpeg 解碼 `tests/fixtures/transcripts/` 的測試**不會略過**：找不到 FFmpeg 就失敗，並印出這一節的提示。FFmpeg 不在 `PATH` 時，用環境變數 `WHISPERNIB_FFMPEG` 指向它的執行檔。
- **產生 fixtures 要完整版。** `tools/make_transcript_fixtures.py` 需要有編碼器（AAC、H.264、Opus 或 Vorbis、FLAC，MP3 可有可無）的完整 FFmpeg；一般發行版的套件就夠。fixtures 已經 commit，平常用不到這支工具。
- **Windows MSI 不用這個。** MSI 帶的是 CI 另外建的 decode-only LGPL 版（放在安裝資料夾的 `ffmpeg\`），不使用 `PATH` 上的那個。

## 跑測試

完整測試（`tests/` 與 `tests/rewrite_specs/`）可以平行跑（#66），預設分成 12 份：

```sh
systemd-run --user --scope --slice=background.slice --nice=19 -p CPUWeight=20 -p MemoryMax=8G -- \
  taskset -c 4-19 ~/venv/whisper-nib-314/bin/python tools/run_tests_parallel.py
```

- `--jobs N`：分幾份（每份一個子程序；這台工作站上不超過 12）。
- `--modules test_tray rewrite_specs.test_main_spec`：只跑這幾個模組；`--list` 列出全部模組名稱。
- 每份有自己的 `HOME`、`XDG_CONFIG_HOME`、`XDG_DATA_HOME`、`XDG_CACHE_HOME`、`TMPDIR`（每次新建的暫存目錄，跑完刪掉），並設 `QT_QPA_PLATFORM=offscreen`；測試寫不到真正的 `~/.config/WhisperWriter`，兩份之間也不共用暫存目錄。`XAUTHORITY` 沿用真正的檔案（pynput 匯入時就要連 X）。
- 斷言真實時間上限的模組（例如 GUI 停頓 < 50 ms、ticker 間隔 < 20 ms）在模組最上層寫 `PARALLEL_SAFE = False`：平行的各份全部跑完後，這些模組才一個接一個單獨跑（同樣有自己的隔離目錄），不會被其他份搶 CPU。目前標記的是 `test_stall_probe` 與 `test_opencc_cache`；新寫這類測試請加上標記，不要放寬門檻。
- 分配依各模組上次的耗時（存在根目錄的 `.test-durations.json`，git 不追蹤；沒有紀錄的模組依檔案大小估計），所以第二次起各份的時間比較平均。
- 結束時印出總測試數、失敗／錯誤／略過數、各份耗時，以及每個失敗的測試 id 與所屬模組（附 traceback）；任何一份失敗、當掉或逾時（`--timeout`，預設 3600 秒）就以非 0 結束。每份的完整輸出在印出的 log 目錄裡（`--log-dir` 可指定）。

### 在 GitHub Actions 上跑（#239）

每次 push 到任何分支，`.github/workflows/tests.yml` 把整套測試分給 8 個 Linux job（`--shard i/8 --jobs 4`），再加一個只跑 `PARALLEL_SAFE = False` 模組的 job（`--shard timing`），最後的 `verify` job 用 `--verify` 檢查：所有 job 都成功，而且它們跑過的模組恰好等於 `--list` 的完整清單、每個一次（少一個模組就失敗，不會悄悄漏掉）。每個 job 的 log 與結果 JSON 都上傳成 artifact（`test-logs-*`，保留 14 天）；`test-summary` artifact 有各 job 的測試數、略過數與各略過原因。

- `--shard i/n` 依 `tools/test-durations.json`（有 commit，所以每個 job 算出同一種分法；本機的 `.test-durations.json` 不影響它，分片的執行也不會改寫它）把「沒有 `PARALLEL_SAFE = False` 的模組」分成 n 份，跑第 i 份。新增的模組不在檔案裡時依檔案大小估計。
- 更新耗時：測試變多或某個模組明顯變慢後，下載幾次綠燈 run 的 `test-summary` artifact，取每個模組耗時的中位數寫進 `tools/test-durations.json`（單一次的數字很不穩：`test_ratio_bar` 有一次 1 秒、下一次 158 秒，讓某一份多出 5 分鐘）。
- 快取（每個 job 的 `Report the caches` 步驟與 job summary 印出命中與否）：Python 虛擬環境（key 含 `poetry.lock` 與 `pyproject.toml` 的雜湊、Python 與 Poetry 版本）、下載好的系統套件 `.deb`（key 含 runner 映像版本與 `.github/actions/test-env/action.yml` 的雜湊，套件清單就在那個檔案裡）；Python 本身來自 runner 的 tool cache；分片依據的耗時檔是 commit 進 repo 的，不用快取。要重做冷快取，把 `action.yml` 裡兩個 key 的 `v2` 改成下一版。
- CI 沒有裝的東西：CUDA 執行階段（沒有測試需要 GPU）、OpenCC 命令列工具（發行版的版本與釘住的 Python 套件轉換結果不同，`test_windows_default_config` 比對兩者；那幾個測試在 CI 略過）、`server/requirements-dev.txt`（閘道與帳號服務的測試在 CI 略過；它們由 `server.yml` 的 `gateway-unit` 在自己的 venv 跑）。
- 字型：幾個測試量文字（徽章高度 80 與 82 px 之分），所以 CI 把 Noto Sans 設成 sans-serif 與等寬的第一順位。

單一程序的舊指令照常可用，跑的是同一組測試：

```sh
systemd-run --user --scope --slice=background.slice --nice=19 -p CPUWeight=20 -p MemoryMax=8G -- \
  taskset -c 4-19 env QT_QPA_PLATFORM=offscreen ~/venv/whisper-nib-314/bin/python -m unittest discover -s tests -t .
```

測試不得寫到使用者真正的資料夾（曾有測試把合成的 token 速率寫進真正的 `~/.config/WhisperWriter/token-rate.bin`，狀態頁的圖表因此失真）。平行執行器替每份設好沙盒（`WW_TEST_SANDBOX`）；`python -m unittest tests.test_x` 與 `discover -s tests -t .` 會因為匯入 `tests/__init__.py` 而自動把 `HOME`／`XDG_*` 換成暫存目錄。直接執行單一模組（`cd tests && python -m unittest test_x`、`python tests/test_x.py`、不帶 `-t .` 的 `discover -s tests`）也有沙盒：每個測試模組開頭都先 `import sandboxed`（`tests/sandboxed.py`，三行寫法見該檔），在任何東西解析使用者路徑之前就換好暫存的 `HOME`／`XDG_*`；`tests/test_user_dirs_bootstrap.py` 會檢查每個 `tests/**/test*.py` 都有這個匯入，並在各種啟動方式下實測。新增測試模組時照其他模組開頭複製這幾行。測試裡建出整個 `WhisperWriterApp`（`initialize_components()`）時，要像 `daily_stats.default` 一樣把 `token_rate.default` 換掉。

會起真正的程序或 socket 的測試（單一執行個體、修正視窗的 IPC）一律用 `WHISPERWRITER_IPC_NAME`／`WHISPERWRITER_TEST_PASSWD_HOME`／`WHISPERWRITER_TEST_HOST_ID` 指到自己的暫存目錄，不用固定名稱，平行跑時才不會互相撞到；新寫這類測試請照做。
