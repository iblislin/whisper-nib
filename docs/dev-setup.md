# 開發環境：Python 依賴（Poetry）

從 #17 起，Python 依賴寫在根目錄的 `pyproject.toml`，版本與雜湊鎖在 `poetry.lock`。這個專案不是可安裝的套件（`package-mode = false`），程式直接從 `src/` 執行。

**需要 Python 3.14**（0.3.0 起，#35；`requires-python = ">=3.14,<3.15"`）。3.15 要等 onnxruntime、opencc、webrtcvad-wheels 出 cp315 的 wheel。

## 依賴分組

| 群組 | 內容 | 誰用 |
|---|---|---|
| `main` | 兩個平台共用：PySide6-Essentials、音訊、pynput、pydantic、openai、opencc、tokenizers 等 | Linux 與 Windows |
| `linux` | python-xlib、evdev、nvidia-ml-py | Linux 原始碼安裝 |
| `windows` | truststore（以及為了重現先前 uv 鎖定而釘住的 idna） | Windows MSI；**不含 CUDA** |
| `appimage` | `linux` 群組加上 truststore（#33） | Linux AppImage |
| `test` | 測試額外需要的（`packaging`、onnxruntime） | 跑測試的環境 |
| `build` | PyInstaller | Windows MSI 與 AppImage 建置 |
| `tools`（選用） | faster-whisper（CTranslate2）與它的 CUDA 函式庫，超過 1 GB | 開發者的四支工具（見下） |

pydantic 依平台分成兩個版本（Linux 2.13.4、Windows 2.14.4），是 #17 刻意保留的現況，不是錯誤。

程式本身不用 faster-whisper，它的引擎是 whisper.cpp。原始碼安裝要自己準備 whisper-server，見 [`whispercpp-backend.md`](whispercpp-backend.md#從-faster-whisper-換過來)。

`tools/` 裡有四支工具還用 faster-whisper：`make_drafts.py`、`refresh_drafts.py`、`nonspeech_score.py`、`r7_noise_pool.py`。`refresh_drafts.py` 也由 `systemd/whisper-drafts.timer` 每天執行。要用它們時，才加裝 `tools` 群組：

```sh
POETRY_VIRTUALENVS_CREATE=false ~/venv/poetry/bin/poetry install --only main,linux,test,tools
```

## 安裝 Poetry

需要 Poetry 2.x；Windows 的依賴清單要用 `poetry export`，所以還要 poetry-plugin-export。建議裝在自己的 venv，不要裝進專案的 venv：

```sh
python3 -m venv ~/venv/poetry
~/venv/poetry/bin/pip install 'poetry>=2,<3' poetry-plugin-export
```

Poetry 自己跑在哪一版 Python 都可以，但**重新鎖定**（`poetry lock`）時它要看得到一個 3.14 的直譯器，否則會回 `Current Python version … is not allowed by the project`。在專案目錄先 `~/venv/poetry/bin/poetry env use python3.14`（會在 Poetry 的 cache 目錄建一個 venv），再 `poetry lock`。

## Linux：裝進既有的 venv

從 0.3.0 起 `bin/whispernib` 預設用 `~/venv/whisper-nib-314`（Python 3.14，#35）；要用別的 venv，設環境變數 `WHISPERNIB_VENV` 指向它，寫絕對路徑。找不到 `$VENV/bin/python` 時，啟動器直接報錯結束。舊的 `~/venv/whisper-writer`（3.12）不能直接升級成 3.14，要另建新的 venv，舊的留到確認新的沒問題再刪（`bin/` 與 `tools/` 的指令已經不再用它）。

venv 已經存在時，啟用它，再叫 Poetry 不要另建 venv：

```sh
source ~/venv/whisper-nib-314/bin/activate
POETRY_VIRTUALENVS_CREATE=false ~/venv/poetry/bin/poetry install --only main,linux,test
```

注意：`poetry install` 會把 venv 裡的套件調成 `poetry.lock` 的版本。直接依賴都釘在 #17 之前 venv 的版本；兩個平台共用的間接依賴（anyio、httpx、huggingface-hub、certifi 等十幾個）一個 lock 只能有一個版本，鎖的是 Windows MSI 先前的版本，所以會跟著變動（2026-12-08 比對：都是升版）。要先看會動到什麼，加 `--dry-run`。

全新的 venv：

```sh
python3.14 -m venv ~/venv/whisper-nib-314
source ~/venv/whisper-nib-314/bin/activate
POETRY_VIRTUALENVS_CREATE=false ~/venv/poetry/bin/poetry install --only main,linux,test
```

舊的 venv 裡還有 faster-whisper 與 CUDA 函式庫。它們不影響程式。想拿掉，用 `poetry sync` 代替 `poetry install`，群組相同。

## 候選清單的語言模型

修正視窗的候選清單用一個 50 MB 的語言模型來排順序（#275）。它不在 git 裡。

```sh
python tools/fetch_candidate_model.py
```

- 檔案會放進 `src/whispernib/`，git 會忽略它。
- 已經有這個檔案時，加 `--from 檔案`，就不會下載。
- 沒有它時，清單照詞頻排，比較不準。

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

`docs/images/` 底下的 PNG（README、`docs/guide-*.md` 與 `docs/en/guide-*.md` 的截圖，每次 release 由 `tools/readme_screenshots.py` 重拍）從 #81 起存在 [Git LFS](https://git-lfs.com/)：`.gitattributes` 把 `docs/images/**/*.png` 交給 LFS，commit 裡只有約 130 位元組的指標檔。README 開頭的動畫（`docs/images/**/*.webp`，由 `tools/readme_demo.py` 產生，#408）也一樣。舊的 commit 與 tag 裡仍是原本的 PNG，歷史沒有改寫。

clone 之後每台機器做一次（沒裝 `git-lfs` 的話先裝；Arch 是 `pacman -S git-lfs`）：

```sh
git lfs install
git lfs pull          # 已經 clone 過的，補抓圖檔
```

沒做的話，那些 PNG 會是指標檔（內容以 `version https://git-lfs.github.com/spec/v1` 開頭），`tests/test_readme_screenshots.py` 會明說是 LFS 指標、要執行 `git lfs pull`。重拍之後照常 `git add docs/images`，git 會自動換成指標並在 push 時上傳圖檔；沒裝 `git lfs install` 的 hook 時 push 不會上傳圖檔，要自己跑 `git lfs push origin <branch>`。

CI 只有 `tests.yml` 的 `timing` job 抓這些圖。每次下載都算進帳號每月 10 GiB 的 LFS 流量（#408）。

- 讀 `docs/images/` 的測試模組，在最上層寫 `NEEDS_LFS_PICTURES = True`。它會在那個 job 跑。
- 圖有快取。沒有改圖的 push 不會再下載。
- `tests/test_ci_lfs.py` 檢查這兩件事：抓圖的 job 最多一個，讀圖的模組都有標記。

## 自己的 profile 放在 repo 外面

`profiles/` 只附一個範例（`whisper-turbo-zhtw-r3.2.yaml`）。自己的 profile 放在 repo 以外的個人 profile 資料夾（#43）：Linux 是 `${XDG_CONFIG_HOME:-~/.config}/whisperwriter/profiles`（和選 profile 用的 `~/.config/whisperwriter/profile` 放在一起），Windows 是 `%APPDATA%\WhisperWriter\profiles`；設了環境變數 `WHISPERWRITER_PROFILES_DIR` 時改用它指定的資料夾。程式（`ConfigManager.apply_profile`，路徑由 `app_paths.user_profiles_dir` 決定）、`bin/whisper-profile` 與評估集的計分工具都先找這個資料夾，再找 repo 的 `profiles/`；兩邊都有同名的檔案時，用個人資料夾那份。資料夾不存在時直接略過，程式不會自己建立。launcher 不用匯出任何東西，systemd 服務也不用改 unit：

```sh
mkdir -p ~/.config/whisperwriter/profiles     # 或者做成指向別處的 symlink
cp profiles/whisper-turbo-zhtw-r3.2.yaml ~/.config/whisperwriter/profiles/mine.yaml
whisper-profile                                # 列出找得到的 profile 與搜尋的資料夾
whisper-profile mine
```

## `bin/` 指令用哪個 Python

`bin/whispernib` 與 `bin/whisper-profile` 是 shell 腳本。其餘的 `bin/whisper-correct`、`bin/whisper-evalset`、`bin/whisper-evalset-score`、`bin/whisper-review`、`bin/whisper-review-web`，以及 `tools/` 裡可以直接執行的 `build_r4_user_set.py`、`dictation_stats.py`、`export_ios_settings.py`、`refresh_drafts.py`（其中 `dictation_stats.py` 與 `refresh_drafts.py` 由 systemd timer 啟動）是 Python 程式，第一行是 `#!/bin/sh`，接著一行用 venv 的 Python 重新執行自己（對 Python 來說那一行只是一個不做事的字串），所以檔案裡不寫任何人的家目錄。用的 venv 和啟動器 `bin/whispernib` 相同，依序是：`WHISPERWRITER_PYTHON`（直接指向一個 `python`，最優先）、`WHISPERNIB_VENV`（指向一個 venv）、預設的 `~/venv/whisper-nib-314`。例如：

```sh
WHISPERWRITER_PYTHON=/opt/ww/venv/bin/python bin/whisper-review --stats
WHISPERNIB_VENV=/opt/ww/venv bin/whisper-review --stats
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
- **Windows 版和 AppImage 不用這個。** 它們帶的是 CI 另外建的 decode-only LGPL 版，放在程式旁邊的 `ffmpeg` 資料夾。它們不使用 `PATH` 上的那個。

## 靜態檢查（ruff 與 pyright，#269）

每次 push，`tests.yml` 的 `static` job 用 ruff 與 pyright 檢查 `src/`、`tools/`、`server/`，**只有新的問題才會失敗**，不檢查排版。在自己的電腦上跑同一個檢查（約 1 到 2 分鐘）：

```sh
~/venv/whisper-nib-static/bin/python tools/static_check.py
```

第一次要先建這個 venv（只放這兩個工具，版本與雜湊釘在 `tools/static-check/requirements.txt`；pyright 需要 `PATH` 上有 Node.js）：

```sh
python3.14 -m venv ~/venv/whisper-nib-static
~/venv/whisper-nib-static/bin/pip install --require-hashes --no-deps -r tools/static-check/requirements.txt
```

- **檢查什麼**：只有少數幾條規則，每一條都在這裡找到過錯誤或陷阱，或是防止發生過的錯誤。選這些規則的理由寫在 `tools/static_check.py` 開頭。
  - 用了不存在的名稱：函式、方法或屬性改名或移除之後，還有地方在用。
  - 蓋住 Qt 的名稱：在 Qt 的類別裡，把 `self.pressed`、`self.actions`、`style()` 這類 Qt 自己的方法或 signal 換成別的意思。換一個名稱就好。
  - `open()` 沒有寫 `encoding`（只看 `src/` 與 `server/`）：中文版 Windows 的預設編碼是 cp950。
- **`NEW`：新的問題。** 修正它。確定是誤報時，在程式碼裡講清楚（例如在類別裡宣告那個屬性，ruff 的規則可以用 `# noqa: 規則`），或更新 baseline，並在 commit 裡寫理由。
- **`GONE`：baseline 裡的問題不見了**（修好了，或搬到別的函式）。只是警告，不算失敗，所以修好東西不會讓 main 變紅。每次發版前更新一次 baseline，清單就會變短。
- **更新 baseline**：`~/venv/whisper-nib-static/bin/python tools/static_check.py --write`，再 commit `tools/static-check/baseline.json`。合併時這個檔案有衝突，也用這個指令重新產生。baseline 不記行號，同一個函式裡的程式碼往上或往下移，不算新的問題。
- **結束碼 2：檢查本身沒有正常執行**，不代表程式沒有問題。最常見的原因是程式的 venv 比 `poetry.lock` 舊；先更新它，或用 `--python` 指定另一個。每次執行也會檢查 `tests/fixtures/static_check_planted.py` 裡故意寫錯的地方，漏掉任何一個就以 2 結束。
- **換工具的版本**：改 `tools/static-check/requirements.in`，照檔案開頭的指令重新產生 `requirements.txt`，再更新 baseline。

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
- 每份都帶 `MALLOC_PERTURB_=165` 與 `GLIBC_TUNABLES=glibc.malloc.tcache_count=0`（#268）：glibc 會覆寫被釋放的記憶體，讓「用到已釋放記憶體」比較容易當場當掉；第二個關掉執行緒快取，否則不超過 1032 位元組的區塊不會被覆寫。兩個都是自己先設的值優先（`MALLOC_PERTURB_=0` 關掉覆寫、`GLIBC_TUNABLES=` 保留快取）；自己為別的事設了 `GLIBC_TUNABLES` 就原樣保留（快取因此還開著）。子程序會繼承，除非測試自己給了不含它們的 `env=`。因訊號而死的那一份，結束時的訊息會寫出兩個值。只有 glibc 讀它們（Windows、macOS 不受影響）。

### 在 GitHub Actions 上跑（#239）

每次 push 到任何分支，`.github/workflows/tests.yml` 把整套測試分給 8 個 Linux job（`--shard i/8 --jobs 4`），再加一個跑 `NEEDS_LFS_PICTURES = True` 與 `PARALLEL_SAFE = False` 模組的 job（`--shard timing`），最後的 `verify` job 用 `--verify` 檢查：所有 job 都成功，而且它們跑過的模組恰好等於 `--list` 的完整清單、每個一次（少一個模組就失敗，不會悄悄漏掉）。每個 job 的 log 與結果 JSON 都上傳成 artifact（`test-logs-*`，保留 14 天）；`test-summary` artifact 有各 job 的測試數、略過數與各略過原因。

- `--shard i/n` 依 `tools/test-durations.json`（有 commit，所以每個 job 算出同一種分法；本機的 `.test-durations.json` 不影響它，分片的執行也不會改寫它）把「沒有這兩種標記的模組」分成 n 份，跑第 i 份。新增的模組不在檔案裡時依檔案大小估計。
- 紅燈的 job 可以用 GitHub 的「Re-run failed jobs」重跑（#422）。artifact 的名稱帶著第幾次（`-attempt-2`），`verify` 只算最新的一次。先紅後綠的測試會寫成 `RED IN AN EARLIER ATTEMPT`，仍然要去看它。
- 更新耗時：測試變多或某個模組明顯變慢後，下載幾次綠燈 run 的 `test-summary` artifact，取每個模組耗時的中位數寫進 `tools/test-durations.json`（單一次的數字很不穩：`test_ratio_bar` 有一次 1 秒、下一次 158 秒，讓某一份多出 5 分鐘）。
- 快取（每個 job 的 `Report the caches` 步驟與 job summary 印出命中與否）：Python 虛擬環境（key 含 `poetry.lock` 與 `pyproject.toml` 的雜湊、Python 與 Poetry 版本）、下載好的系統套件 `.deb`（key 含 runner 映像版本與 `.github/actions/test-env/action.yml` 的雜湊，套件清單就在那個檔案裡）；Python 本身來自 runner 的 tool cache；分片依據的耗時檔是 commit 進 repo 的，不用快取。要重做冷快取，把 `action.yml` 裡兩個 key 的 `v2` 改成下一版。
- CI 沒有裝的東西：選用的 `tools` 群組（faster-whisper 與 CUDA，沒有測試需要）、OpenCC 命令列工具（發行版的版本與釘住的 Python 套件轉換結果不同，`test_windows_default_config` 比對兩者；那幾個測試在 CI 略過）、`server/requirements-dev.txt`（閘道與帳號服務的測試在 CI 略過；它們由 `server.yml` 的 `gateway-unit` 在自己的 venv 跑）。
- 字型：幾個測試量文字（徽章高度 80 與 82 px 之分），所以 CI 把 Noto Sans 設成 sans-serif 與等寬的第一順位。

單一程序的舊指令照常可用，跑的是同一組測試：

```sh
systemd-run --user --scope --slice=background.slice --nice=19 -p CPUWeight=20 -p MemoryMax=8G -- \
  taskset -c 4-19 env QT_QPA_PLATFORM=offscreen ~/venv/whisper-nib-314/bin/python -m unittest discover -s tests -t .
```

### 在另一台機器的 CPU 上跑完整測試

工作站上跑一次要 9 到 22 分鐘，而且跑完整測試的人共用一把鎖，兩個人要排隊。`tools/remote_suite.sh` 把同一個平行執行器放進容器，在另一台有很多核心的機器上跑，把輸出一路傳回來（那台機器上要有 `ssh`、`rsync`、bash、`flock` 與 Docker）：

```sh
WN_SUITE_HOST=somehost tools/remote_suite.sh                       # 目前所在的 worktree，32 份
tools/remote_suite.sh --host somehost --jobs 24 --cpus 32
tools/remote_suite.sh --host somehost -- --modules test_tray       # `--` 後面的旗標交給執行器
tools/remote_suite.sh --host somehost --allow-dirty --include tests/test_new.py   # 還沒提交的修改
tools/remote_suite.sh --host somehost --as-github                  # 照 GitHub 的方式跑，push 之前用
tools/remote_suite.sh --host somehost --as-github -- 4 timing      # 只跑其中兩個 job
```

`--as-github` 找出只在 GitHub 上失敗的測試：

- 模組的分組和順序跟 `.github/workflows/tests.yml` 一樣。
- 字型和 Python 套件也一樣。它們在另一個映像檔 `whisper-nib-suite-github:<hash>` 裡，最多留兩個。
- 伺服器的測試會略過，跟那個 workflow 一樣。
- 處理器的速度不一樣。跟速度有關的失敗不一定會出現。

- **做了什麼**：先確認 worktree 沒有未提交的修改（有就拒絕）。映像檔在那台機器上建一次，標籤是 `whisper-nib-suite:<hash>`、帶 `org.whispernib.suite=1` 標籤，hash 來自 `poetry.lock`、`pyproject.toml`、`server/requirements*.txt` 與 `tools/remote-suite/Dockerfile`，所以依賴一變就會重建，重建後只刪**帶這個標籤**的舊映像，並留下最新的五個：別的分支可能正拿著其中一個在排隊。接著把 git 追蹤的檔案複製到一個全新的暫存目錄，用你的 uid／gid 在容器裡跑 `tools/run_tests_parallel.py`，跑完（失敗或 Ctrl-C 也一樣）刪掉暫存目錄。**只有輸出的最後一行是 `OK` 時才以 0 結束。**
- **沒提交的檔案**：`--allow-dirty` 送已追蹤檔案目前的內容；沒追蹤的新檔案**不會送**，要用 `--include 路徑`（可重複）逐一指名，沒送出的會列在輸出裡。`.env*`（`.env.example` 除外）、`src/config.yaml`、`recordings/`、`last_recording.wav`、`ios-settings.json` 任何情況都不送。
- **同時幾份、各用幾顆核心**：那台機器上同一時間最多 2 份（`--slots`，不是一把全域鎖）：每份搶一個 `flock` 的位置，兩份都在跑時第三份等（`--slot-wait`，預設 3600 秒）。`--cpus N`（預設 32）用 `taskset` 把整個容器限制在一塊核心上並以 `nice -n 10` 執行：位置 0 用那台機器**最後** N 顆，位置 1 用再往前的 N 顆，所以兩份加起來不超過 64 顆，留空間給別人的訓練工作。不用 Docker 自己的 `--cpus`／`--cpuset-cpus`，因為有的主機核心不支援。要指定核心用 `--cpu-list 0-31`。`--memory`（預設 64g）限制容器記憶體。
- **磁碟**：容器一律 `--rm`，沒有任何 volume（只 bind-mount 該次的暫存目錄；`/tmp` 是 tmpfs，也就是記憶體）；建映像檔前要求 20 GB、跑之前要求 10 GB 以上的可用空間（`--min-free`），不夠就拒絕；上一次被殺掉的跑留下的 `run-*` 目錄（超過一天）下一次會清掉；跑完印出暫存目錄用了多少 MB、映像檔大小與剩餘空間。映像檔一個約 4.3 GB，最多五個，是唯一留下來的東西。不會碰別人的映像檔或 volume，也不執行 `docker system prune`。
- **權限**：那台機器上的基底目錄（預設 `$HOME/.cache/whisper-nib-suite`，可用 `WN_SUITE_REMOTE_BASE` 改；Docker daemon 必須能掛載這個路徑）與每次的暫存目錄都是 700，本機的 log 放在 `mktemp -d` 建的私人目錄。各模組的耗時存在基底目錄的 `test-durations.json`，下一次依那台機器自己的耗時分配。
- **映像檔從哪裡來**：預設用公開的 `python:3.14-slim` 與 PyPI。能連內部鏡像的機器可以用 `--base-image` 與 `--pip-index`（或 `WN_SUITE_BASE_IMAGE`、`WN_SUITE_PIP_INDEX`）改成鏡像；建置參數會留在 `docker history`，所以 `--pip-index` 不接受帶帳號密碼的網址。
- **跟本機結果的差別**：測試總數相同（10776）。映像檔裡有 `tests/` 用到的工具（ffmpeg、jq、git、gcc、docker CLI 與 compose 外掛、oasdiff）以及 `server/requirements-dev.txt` 的套件，所以伺服器的測試（工作站的 venv 沒裝，會略過約 500 個）在這裡**會跑**。`tests/test_semantic_gap.py` 的 2 個要讀 fomantic-qt 原始碼目錄的 `coverage.yaml` 與 `harness/components`：腳本從本機的 fomantic-qt 目錄（`--fqt-dir`，預設 `$FOMANTIC_QT_DIR` 或 `~/git/fomantic-qt`）取 `pyproject.toml` 釘的版本對應的 tag（`fomantic-qt==0.14.0` → `v0.14.0`），用 `git archive` 打包只讀掛進容器，所以這兩個也會跑；找不到目錄或 tag 時印警告並略過這兩個。仍然略過的：`test_streaming_*` 等 10 個要 torch（映像檔不裝：repo 裡沒有釘版本的清單，CPU 版又要幾百 MB；工作站也略過）；沒有 `src/config.yaml`，讀真正設定檔的那個測試和本機 worktree 一樣會略過。Qt 跑在 Xvfb 上。
- **字型要跟工作站一樣**：有幾個測試量實際畫出來的字（徽章高度、反鋸齒像素數），結果跟 Qt 找到的字型有關，所以映像檔裡的 Noto Sans、Noto Sans Mono 是與工作站逐位元相同的檔案（固定 commit、SHA-256 驗證），另外裝 Noto Sans CJK 與文泉驛正黑。換了工作站的字型或主題的 CJK 後備字型，這份 `tools/remote-suite/Dockerfile` 要跟著改。
- **幾份**：`--jobs N` 是平行的份數；斷言真實時間的模組（`PARALLEL_SAFE = False`，目前 5 個）在平行的份跑完之後各自單獨一份，所以預設 32 會顯示 37 份。
- **看各份的紀錄**：`--pull-logs DIR` 把執行器的每份 log 與 JSON 結果複製回 DIR。
- **耗時（2026-12-22，那台機器 80 邏輯核心）**：單獨一份用 40 顆核心，`--jobs 32` 約 7.5 分鐘；兩份同時各用 32 顆（兩個 worktree 同時開始）各約 8.3 分鐘，都是 `OK`。再多核心沒有幫助，當時最長的單一模組 `test_run_tests_parallel`（它自己再跑好幾輪執行器）要 400 秒，全程不會比它短。拆開後（2026-12-30），最長的是 `test_run_tests_parallel_order_3`，只含一個測試，約 266 秒。

### 哪些程式碼沒有測試跑過（#378）

這份報告列出每個檔案裡沒有任何測試跑過的行。它用來找漏掉的地方，沒有最低標準，也不會擋下修改。

**每晚的報告**

1. 開啟 GitHub Actions 的 `coverage`。它每晚跑一次，也可以按「Run workflow」。
2. 看那次執行的摘要。每個檔案有比例和沒跑過的行。
3. 要看程式碼，下載 `coverage-report`，開啟 `html/index.html`。

**在自己的電腦上**

1. 更新 venv。`coverage` 在 `test` 群組裡。
2. 記錄。`/tmp/cov/run` 必須是新的資料夾：

   ```sh
   ~/venv/whisper-nib-314/bin/python tools/run_tests_parallel.py --coverage /tmp/cov/run
   ```

3. 做報告：

   ```sh
   ~/venv/whisper-nib-314/bin/python tools/coverage_report.py report /tmp/cov --out /tmp/cov-report
   ```

只跑幾個模組時，第 3 步加 `--partial`。

**怎麼讀**

- 跑過不等於檢查過。
- 測試在 Linux 上跑。Windows 的程式碼只有一部分用替身跑過。
- 測試啟動的 Python 程式也會記錄。
- 被強制結束的程式寫不出資料。報告只說有幾個。
- 測試給的環境變數不含 `COVERAGE_PROCESS_START` 時，那個程式不會記錄。用 `-S` 啟動的也不會。
- 沒有資料的一份會讓執行失敗。對照用的檔案（`tests/fixtures/coverage_control/control.py`）結果不對時也會失敗。

### 測試與使用者的資料

測試不得寫到使用者真正的資料夾（曾有測試把合成的 token 速率寫進真正的 `~/.config/WhisperWriter/token-rate.bin`，狀態頁的圖表因此失真）。平行執行器替每份設好沙盒（`WW_TEST_SANDBOX`）；`python -m unittest tests.test_x` 與 `discover -s tests -t .` 會因為匯入 `tests/__init__.py` 而自動把 `HOME`／`XDG_*` 換成暫存目錄。直接執行單一模組（`cd tests && python -m unittest test_x`、`python tests/test_x.py`、不帶 `-t .` 的 `discover -s tests`）也有沙盒：每個測試模組開頭都先 `import sandboxed`（`tests/sandboxed.py`，三行寫法見該檔），在任何東西解析使用者路徑之前就換好暫存的 `HOME`／`XDG_*`；`tests/test_user_dirs_bootstrap.py` 會檢查每個 `tests/**/test*.py` 都有這個匯入，並在各種啟動方式下實測。新增測試模組時照其他模組開頭複製這幾行。測試裡建出整個 `WhisperWriterApp`（`initialize_components()`）時，要像 `daily_stats.default` 一樣把 `token_rate.default` 換掉。

會起真正的程序或 socket 的測試（單一執行個體、修正視窗的 IPC）一律用 `WHISPERWRITER_IPC_NAME`／`WHISPERWRITER_TEST_PASSWD_HOME`／`WHISPERWRITER_TEST_HOST_ID` 指到自己的暫存目錄，不用固定名稱，平行跑時才不會互相撞到；新寫這類測試請照做。
