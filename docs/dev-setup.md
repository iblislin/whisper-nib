# 開發環境：Python 依賴（Poetry）

從 #17 起，Python 依賴寫在根目錄的 `pyproject.toml`，版本與雜湊鎖在 `poetry.lock`。這個專案不是可安裝的套件（`package-mode = false`），程式直接從 `src/` 執行。

## 依賴分組

| 群組 | 內容 | 誰用 |
|---|---|---|
| `main` | 兩個平台共用：PySide6-Essentials、音訊、pynput、pydantic、openai、opencc、tokenizers 等 | Linux 與 Windows |
| `linux` | faster-whisper（CTranslate2，釘在 4.8.1）與 CUDA 12 runtime（cuBLAS、cuDNN 9）、python-xlib、evdev、nvidia-ml-py | Linux 原始碼安裝 |
| `windows` | truststore（以及為了重現先前 uv 鎖定而釘住的 idna） | Windows MSI；**不含 CUDA** |
| `test` | 測試額外需要的（`packaging`：notices 用它判斷環境 marker） | 跑測試的環境 |
| `build` | PyInstaller | Windows MSI 建置 |

pydantic 依平台分成兩個版本（Linux 2.13.4、Windows 2.14.4），是 #17 刻意保留的現況，不是錯誤。

## 安裝 Poetry

需要 Poetry 2.x；Windows 的依賴清單要用 `poetry export`，所以還要 poetry-plugin-export。建議裝在自己的 venv，不要裝進專案的 venv：

```sh
python3.12 -m venv ~/venv/poetry
~/venv/poetry/bin/pip install 'poetry>=2,<3' poetry-plugin-export
```

## Linux：裝進既有的 venv

`~/venv/whisper-writer` 已經存在時，啟用它，再叫 Poetry 不要另建 venv：

```sh
source ~/venv/whisper-writer/bin/activate
POETRY_VIRTUALENVS_CREATE=false ~/venv/poetry/bin/poetry install --only main,linux,test
```

注意：`poetry install` 會把 venv 裡的套件調成 `poetry.lock` 的版本。直接依賴以及只有 Linux 才裝的間接依賴（ctranslate2、av、onnxruntime、protobuf）都釘在 #17 之前 venv 的版本；兩個平台共用的間接依賴（anyio、httpx、huggingface-hub、certifi 等十幾個）一個 lock 只能有一個版本，鎖的是 Windows MSI 先前的版本，所以會跟著變動（2026-12-08 比對：都是升版）。要先看會動到什麼，加 `--dry-run`。

全新的 venv：

```sh
python3.12 -m venv ~/venv/whisper-writer
source ~/venv/whisper-writer/bin/activate
POETRY_VIRTUALENVS_CREATE=false ~/venv/poetry/bin/poetry install --only main,linux,test
```

`linux` 群組含 CUDA 的 wheel（cuBLAS 與 cuDNN 合計超過 1 GB）。CTranslate2 執行時需要 `LD_LIBRARY_PATH` 指到它們，`bin/whisperwriter` 會設好，細節見 [`NOTES-zh-TW.md`](NOTES-zh-TW.md)。

## Windows MSI 的依賴清單

`packaging/windows/requirements.txt` 是**產生出來的**，不要手改。改了 `pyproject.toml` 之後：

```sh
~/venv/poetry/bin/poetry lock
~/venv/poetry/bin/poetry export --only main,windows,build -o packaging/windows/requirements.txt
```

雜湊預設就會寫入（要去掉才需要 `--without-hashes`）。匯出的檔案涵蓋所有平台，每一行帶環境 marker；CI 用 `pip install --require-hashes --no-deps` 安裝，pip 只裝 marker 在 Windows 成立的那些，`packaging/windows/notices.py` 也只列那些。忘了重新匯出時，`tests/test_poetry_lock.py` 會失敗。

## 本機使用內部鏡像

`pyproject.toml` 刻意不寫任何鏡像：專案會公開，GitHub 的 runner 也連不到內部的 index。要在自己的電腦上改走鏡像（URL 尾端的斜線不能省）：

```sh
~/venv/poetry/bin/poetry source add --priority=primary mirror https://pypi.mirror.example/index/
```

這個指令會在 `pyproject.toml` 加一段 `[[tool.poetry.source]]`，之後重新 `poetry lock` 時鏡像的網址也會寫進 `poetry.lock`。**這兩個變更不要 commit**；用完後 `git checkout -- pyproject.toml poetry.lock` 還原。只是要安裝的話，另一個做法是先 `poetry export` 再用 pip 指定 index：

```sh
~/venv/poetry/bin/poetry export --only main,linux,test -o /tmp/ww-linux.txt
pip install --index-url https://pypi.mirror.example/index/ --require-hashes -r /tmp/ww-linux.txt
```
