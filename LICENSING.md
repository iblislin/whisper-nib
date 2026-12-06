# 授權說明 / Licensing

## 繁體中文

- **整個程式以 GPL-3.0 發佈**（見 [`LICENSE`](LICENSE)）。這個專案是 [savbell/whisper-writer](https://github.com/savbell/whisper-writer)（GPL-3.0）的分支，還沒改寫完的上游檔案（目前是 `src/main.py`、`src/utils.py`、`run.py`，進度見 [`docs/provenance.md`](docs/provenance.md)）維持 GPL-3.0。`src/config_models.py` 原本逐字承接上游 `config_schema.yaml` 的說明文字，0.2.0-rc.4 起說明已全部改寫，現在帶有下面的 Apache-2.0 標頭。
- **本分支從零寫成的檔案，另外也可以依 Apache-2.0 取得**（見 [`LICENSE-APACHE`](LICENSE-APACHE)）。判斷方式很簡單：檔案開頭有下面兩行的，著作權人就是 Iblis Lin，除了 GPL-3.0 之外，你也可以選擇依 Apache-2.0 使用該檔案：

  ```
  # Copyright 2026 Iblis Lin <iblis@apache.org>
  # SPDX-License-Identifier: Apache-2.0
  ```

  （Swift／JavaScript 檔用 `//`，XML 檔用 `<!-- -->`。）
- **沒有這兩行的檔案只適用 GPL-3.0**，包括上游的檔案與其修改版、以及文件、設定檔、資料檔與自動產生的鎖定檔。
- 這是「雙重授權」的意思：Apache-2.0 是**額外**的選項，不是取代。把這些檔案和 GPL-3.0 的程式碼一起發佈成一個整體時，整體仍然要遵守 GPL-3.0。
- 第三方元件保有各自的授權，見下表。

| 元件 | 授權 | 用途 |
|---|---|---|
| WhisperWriter（savbell） | GPL-3.0 | 上游專案 |
| PySide6（Qt for Python／Qt 6） | LGPL-3.0（亦有 GPL 與商業授權） | 圖形介面 |
| whisper.cpp | MIT | Windows 版內建的語音辨識引擎 |
| OpenCC | Apache-2.0 | 簡繁轉換 |
| whisper-large-v3-turbo（模型的基底） | MIT | 微調模型的基底 |
| Whisper 的 tokenizer 詞彙（`assets/whisper-tokenizer.json`，取自 openai/whisper-large-v3-turbo） | MIT | 計算初始提示詞與自訂詞彙的 token 數（0.2.0-rc.6 起隨 Windows 安裝版附上） |
| Hugging Face tokenizers | Apache-2.0 | 上述 token 的計算（Windows 安裝版內附） |
| Semantic UI 2.5.0（semantic-ui-css，© Semantic Org） | MIT | 介面主題的顏色、圓角、間距等數值（`src/ui/theme.py`，見 `docs/ui-theme.md`） |
| Phosphor Icons 2.1.1（© Phosphor Icons） | MIT | 介面圖示（`assets/phosphor/`） |
| pydantic | MIT | 設定 schema 的型別與檢查 |

其他 Python 相依套件各依其授權；完整清單見 `requirements*.txt` 與 `packaging/windows/requirements.in`。微調後的模型權重與訓練資料不在本檔涵蓋範圍內。

Windows 安裝版（0.2.0-rc.4 起）在安裝資料夾的 `licenses\` 附上本程式的 GPL-3.0 與 Apache-2.0 全文，以及 `THIRD_PARTY_NOTICES.txt`：CI 依鎖定的 `packaging/windows/requirements.txt` 從每個套件自己的 metadata 產生（授權名稱與全文），再加上 whisper.cpp、圖示、主題數值與模型的清單；任何一個鎖定的套件找不到授權全文，建置就會失敗。程式的「關於」頁可以開啟這些檔案。模型的授權只寫本 repo 裡有檔案可查證的；其他標成「licence: see model card」。

## English

- **The program as a whole is GPL-3.0** (see [`LICENSE`](LICENSE)). This repository is a fork of [savbell/whisper-writer](https://github.com/savbell/whisper-writer) (GPL-3.0); the upstream files not yet rewritten (currently `src/main.py`, `src/utils.py` and `run.py`; progress in [`docs/provenance.md`](docs/provenance.md)) remain GPL-3.0. `src/config_models.py` used to carry upstream's `config_schema.yaml`
descriptions verbatim; since 0.2.0-rc.4 they are rewritten and the file carries the Apache-2.0 header below.
- **Files written from scratch in this fork are also available under Apache-2.0** (see [`LICENSE-APACHE`](LICENSE-APACHE)). Such a file carries these two lines at its top; its copyright holder is Iblis Lin, who offers it under Apache-2.0 in addition to GPL-3.0:

  ```
  # Copyright 2026 Iblis Lin <iblis@apache.org>
  # SPDX-License-Identifier: Apache-2.0
  ```

  (`//` in Swift/JavaScript files, `<!-- -->` in XML files.)
- **A file without these lines is GPL-3.0 only** -- that includes upstream files and their modified versions, and also documentation, configuration, data and generated lock files.
- This is dual availability, not a replacement: Apache-2.0 is an additional option for those files. A combined work that includes the GPL-3.0 code is still governed by GPL-3.0 as a whole.
- Third-party components keep their own licenses, listed below.

| Component | License | Used for |
|---|---|---|
| WhisperWriter (savbell) | GPL-3.0 | upstream project |
| PySide6 (Qt for Python / Qt 6) | LGPL-3.0 (also GPL and commercial) | GUI |
| whisper.cpp | MIT | speech recognition engine bundled in the Windows build |
| OpenCC | Apache-2.0 | Simplified-to-Traditional conversion |
| whisper-large-v3-turbo (base of the fine-tuned model) | MIT | base of the fine-tuned model |
| Whisper tokenizer vocabulary (`assets/whisper-tokenizer.json`, from openai/whisper-large-v3-turbo) | MIT | counts the tokens of the initial prompt and the hotwords (shipped with the Windows installer from 0.2.0-rc.6) |
| Hugging Face tokenizers | Apache-2.0 | does that counting (bundled in the Windows installer) |
| Semantic UI 2.5.0 (semantic-ui-css, © Semantic Org) | MIT | colours, radii, paddings and other values of the UI theme (`src/ui/theme.py`, see `docs/ui-theme.md`) |
| Phosphor Icons 2.1.1 (© Phosphor Icons) | MIT | UI icons (`assets/phosphor/`) |
| pydantic | MIT | typed config schema and validation |

Other Python dependencies carry their own licenses; see `requirements*.txt` and `packaging/windows/requirements.in` for the full list. The fine-tuned model weights and their training data are not covered by this file.

Since 0.2.0-rc.4 the Windows install carries, in its `licenses\` folder, this program's GPL-3.0 and Apache-2.0 texts and `THIRD_PARTY_NOTICES.txt`: CI generates it from each package's own metadata (licence and full text) for every package of the locked `packaging/windows/requirements.txt`, plus a list of whisper.cpp, the icons, the theme values and the models; the build fails when a locked package has no licence text. The app's 「關於」 section opens these files. A model's licence is stated only where a file in this repository verifies it; the others say "licence: see model card".
