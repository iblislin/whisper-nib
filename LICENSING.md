# 授權說明 / Licensing

## 繁體中文

- **從 0.2.0-rc.8 起，整個程式以 Apache-2.0 發佈**（全文見 [`LICENSE`](LICENSE)，來源與致謝見 [`NOTICE`](NOTICE)）。這個專案起初是 [savbell/whisper-writer](https://github.com/savbell/whisper-writer)（GPL-3.0）的分支；到 rc.8，上游留下的最後幾個檔案（`src/whisperwriter/main.py`、`src/whisperwriter/utils.py`、`run.py`、`requirements.txt`、說明文字與測試資料等）都已移除或依行為描述從零重寫，`git blame` 掃描找不到任何仍具著作權保護的上游程式碼或文字（掃描方法與結果見 [`docs/provenance.md`](docs/provenance.md)）。
- **0.2.0-rc.8 之前已經發佈的版本仍然是 GPL-3.0，而且永遠是**：已經取得那些版本的人，依 GPL-3.0 取得的權利不會因為這次改授權而改變；git 歷史裡的舊檔案也仍屬 GPL-3.0。Apache-2.0 只適用於 0.2.0-rc.8 以及之後的版本。
- 每個原始碼檔案開頭都有下面兩行，著作權人是 Iblis Lin；`tests/test_licensing.py` 會檢查每個程式檔都有這兩行：

  ```
  # Copyright 2026 Iblis Lin <iblis@apache.org>
  # SPDX-License-Identifier: Apache-2.0
  ```

  （Swift／JavaScript 檔用 `//`，XML 檔用 `<!-- -->`。）文件、設定檔、資料檔、圖片與自動產生的鎖定檔沒有標頭，一樣依 `LICENSE` 的 Apache-2.0 發佈，除非檔案本身或下表另有說明。
- 第三方元件保有各自的授權，見下表。
- 本檔不是法律意見。

| 元件 | 授權 | 用途 |
|---|---|---|
| WhisperWriter（savbell），0.2.0-rc.8 之前的版本 | GPL-3.0 | 上游專案；本專案的前身與早期歷史，現在的版本不含它的程式碼 |
| PySide6（Qt for Python／Qt 6） | LGPL-3.0（亦有 GPL 與商業授權） | 圖形介面 |
| whisper.cpp | MIT | Windows 版內建的語音辨識引擎 |
| FFmpeg（只能解碼的版本：`ffmpeg.exe` 與 libav* DLL，CI 從釘住 SHA-256 的官方 tarball 編譯，見 `docs/windows-msi.md`「FFmpeg（#14）」） | LGPL-2.1-or-later（不含任何 GPL 或 nonfree 元件，動態連結） | Windows 版「逐字稿」視窗把影音檔解碼成音訊（0.3.0 起）；Linux 用系統的 `ffmpeg` |
| OpenCC | Apache-2.0 | 簡繁轉換 |
| 讀音字典 `src/whisperwriter/lexicon-1.bin`：取自 CC-CEDICT 2026-12-21（© 其貢獻者，由 MDBG 發佈），詞頻取自中文維基百科（2026-12-01 的傾印檔，© 其貢獻者） | CC BY-SA 4.0（這個檔案本身也是；全文：[`packaging/windows/licenses/CC-BY-SA-4.0.txt`](packaging/windows/licenses/CC-BY-SA-4.0.txt)）；詞頻的另一個來源 Common Voice zh-TW 的句子是 CC0 1.0 | 修正視窗的候選字，以及個人詞庫的斷詞（#275、#373）。改動：只留 1 到 4 個漢字的詞、讀音與條目數，去掉英文，加上詞頻。它是獨立的資料檔，隨程式散布；程式本身仍是 Apache-2.0 |
| 候選清單的語言模型 `zhwiki-20261201-s2tw-3gram.ngram`：中文維基百科 2026-12-01 的傾印檔（© 其貢獻者）的字元 3-gram | CC BY-SA 4.0，這個檔案本身也是（全文同上） | 替修正視窗的候選字排順序（#275）。改動：取出內文、去掉括號裡的字、用 OpenCC `s2tw` 轉換後計數，少見的略去，數值取近似。它隨 Windows 安裝檔與 AppImage 散布，不在 git 裡；位址與 SHA-256 在 `packaging/linux/pins.env` |
| whisper-large-v3-turbo（模型的基底） | MIT | 微調模型的基底 |
| Whisper 的 tokenizer 詞彙（`assets/whisper-tokenizer.json`，取自 openai/whisper-large-v3-turbo） | MIT | 計算初始提示詞與自訂詞彙的 token 數（0.2.0-rc.6 起隨 Windows 安裝版附上） |
| Hugging Face tokenizers | Apache-2.0 | 上述 token 的計算（Windows 安裝版內附） |
| Semantic UI 2.5.0（semantic-ui-css，© Semantic Org） | MIT（全文：[`src/whisperwriter/ui/LICENSES/Semantic-UI-CSS-2.5.0-LICENSE`](src/whisperwriter/ui/LICENSES/Semantic-UI-CSS-2.5.0-LICENSE)） | 介面主題的顏色、圓角、間距等數值（`src/whisperwriter/ui/theme.py`、`src/whisperwriter/ui/tokens.py`，見 `docs/ui-theme.md`） |
| Fomantic-UI 2.9.4（fomantic-ui-css，© Contributors，見其 CSS 檔頭） | MIT（全文：[`src/whisperwriter/ui/LICENSES/Fomantic-UI-2.9.4-LICENSE.md`](src/whisperwriter/ui/LICENSES/Fomantic-UI-2.9.4-LICENSE.md)） | `src/whisperwriter/ui/widgets` 部分元件的設計數值取自它的 CSS（例如 `message`、按鈕的陰影，見 `src/whisperwriter/ui/tokens.py` 與 `docs/ui-theme.md`） |
| Fomantic-UI 2.9.4 的 CSS（原樣取自 npm 套件 `fomantic-ui`，© Contributors，見其 CSS 檔頭；只合併用到的元件，見 `tools/vendor_fomantic_css.py`） | MIT（全文：[`server/accounts/static/fomantic/LICENSE-Fomantic-UI.md`](server/accounts/static/fomantic/LICENSE-Fomantic-UI.md)） | 帳號服務的網頁樣式（`server/accounts/static/fomantic/fomantic.css`，由服務自己提供，不連外載入；0.3.0 起） |
| Lato（Latin 子集的 woff2，隨 Fomantic-UI 2.9.4 一起發佈；Copyright (c) 2010-2015 Łukasz Dziedzic，保留字型名稱 Lato） | SIL Open Font License 1.1（全文與著作權聲明：[`server/accounts/static/fomantic/LICENSE-Lato-OFL.txt`](server/accounts/static/fomantic/LICENSE-Lato-OFL.txt)） | 帳號服務網頁的字型（`server/accounts/static/fomantic/fonts/`；未經修改，由服務自己提供；0.3.0 起），也是桌面程式所有視窗的西文與數字字型（rc.5 起；0.3.1 版的 fomantic-qt 內附的是同一份 Lato 無損轉成 TrueType 並改名為「FQT Latin」的修改版（依 OFL 對修改版的要求改名；Qt 在 Windows 讀不了 WOFF2），授權全文隨該套件，也在 Windows 安裝版的 `THIRD_PARTY_NOTICES.txt`；中文字改由系統的 Noto Sans CJK TC／Noto Sans TC／微軟正黑體／PingFang TC 顯示，不隨程式附上） |
| AsyncAPI 3.0.0 的 JSON Schema（`tests/fixtures/asyncapi/`，未經修改） | Apache-2.0（全文在同一資料夾的 `LICENSE`） | 只有測試用它檢查 `docs/api/asyncapi.yaml`；不在任何安裝檔或映像檔裡（#181） |
| Babel（© the Babel Team），內含 Unicode CLDR 的地區資料 | BSD-3-Clause；CLDR 資料為 Unicode License | 帳號服務網頁的中英文：抽取翻譯字串、`Accept-Language` 協商、數字格式（映像檔的 `/licenses` 附兩份授權全文） |
| Phosphor Icons 2.1.1（© Phosphor Icons） | MIT | 介面圖示（`assets/phosphor/`；帳號服務網頁的選單圖示 `server/accounts/static/icons/`，未經修改，授權全文在同一資料夾的 `LICENSE-Phosphor-MIT.txt`）；其中 `snowflake`、`snowflake-thin` 用於 12 月 20 日至 30 日的浮動標籤（#82），同樣未經修改 |
| 聖誕帽圖示（`assets/icons/santa-hat.svg`、`santa-hat-thin.svg`） | Apache-2.0（本專案自己繪製，© 2026 Iblis Lin；不是 Phosphor 的圖示，只是依它的規格——256 格、線寬 16／8、圓頭圓角——繪製，所以放在自己的資料夾；授權見 [`assets/icons/LICENSE`](assets/icons/LICENSE)） | 12 月 20 日至 30 日浮動標籤的錄音圖示（#82） |
| WhisperNib Label 字型（芫荽 Iansui 的細體，全部的字都保留；Copyright 2025 The Iansui Project Authors，細體衍生版的修改 Copyright 2026 DTTO, CMUH） | SIL OFL 1.1（全文與著作權聲明：[`assets/fonts/OFL.txt`](assets/fonts/OFL.txt)） | 浮動標籤（開啟「趣味狀態文字」時）與連續模式的轉寫文字框使用的字型（`assets/fonts/WhisperNibLabel-Light.ttf`，由 `tools/subset_label_font.py` 產生；無 Reserved Font Name，改名為 WhisperNib Label；0.3.0 起附完整字型，先前只附標籤用字的子集） |
| pydantic | MIT | 設定 schema 的型別與檢查 |

其他 Python 相依套件各依其授權；完整清單見 `pyproject.toml` 與 `poetry.lock`（Windows 安裝版實際打包的是由它匯出的 `packaging/windows/requirements.txt`）。微調後的模型權重與訓練資料不在本檔涵蓋範圍內：內附模型 whisper-turbo-zhtw r3.2 的基底、微調方式、訓練資料與各自的授權、評估與限制，見它的 model card [`docs/models/whisper-turbo-zhtw-r3.2.md`](docs/models/whisper-turbo-zhtw-r3.2.md)。它的舊名 breeze-turbo r3.2 裡的「breeze」不代表它是 MediaTek 的 Breeze-ASR-25 或由它衍生；權重本身以 Apache-2.0 釋出（2026-12-07 決定），基底模型的 MIT 著作權聲明一併保留。

Windows 安裝版在安裝資料夾的 `licenses\` 附上本程式的 Apache-2.0 全文（`WhisperNib-LICENSE.txt`）與 `WhisperNib-NOTICE.txt`（0.2.0-rc.8 起；0.2.2 以前叫 `WhisperWriter-LICENSE.txt`、`WhisperWriter-NOTICE.txt`；更早的測試版附的是 GPL-3.0 與 Apache-2.0 全文），再加上 `THIRD_PARTY_NOTICES.txt` 和 `GPL-3.0.txt`：CI 依鎖定的 `packaging/windows/requirements.txt` 從每個套件自己的 metadata 產生 `THIRD_PARTY_NOTICES.txt`（授權名稱與全文），再加上 whisper.cpp、FFmpeg、圖示、主題數值與模型的清單；任何一個鎖定的套件找不到授權全文，建置就會失敗。FFmpeg 那一項附 LGPL-2.1 全文、configure 參數，以及原始碼 tarball 的網址與 SHA-256，缺一也會失敗。`GPL-3.0.txt` 不是本程式的授權，而是 PySide6 與 pynput 所依 LGPL-3.0 的條文所引用的 GPL-3.0 全文。LGPL-3.0 與 MPL-2.0 的套件（MPL-2.0 是 certifi、tqdm，依其第 3.2 條）另外寫明鎖定版本的原始碼取得位置；缺了建置也會失敗。程式的「關於」頁可以開啟授權全文與第三方授權清單。模型的授權只寫查證過的；還沒決定的（微調權重本身）照實寫，並指向 model card。

Linux 的 AppImage（#33）在 `usr/lib/whispernib/licenses/` 附上同樣的四個檔案，由 `packaging/linux/linux_notices.py` 產生，清單依 `packaging/linux/requirements.txt`。它另外內附：PortAudio（MIT）、xdotool（BSD-3-Clause）、xsel（X11）、whisper.cpp 用的 libgomp（GPL-3.0 ＋ GCC Runtime Library Exception）、AppImage 的 runtime（MIT，靜態連結 LGPL-2.1 的 libfuse）、連進 Python 的函式庫（OpenSSL 等），以及從 Ubuntu 套件複製的 X11 函式庫（各附其套件的 copyright 檔）。FFmpeg 與 Windows 版同樣是只能解碼的 LGPL 版本。不隨附任何依 GPL 條款散布的程式。見 [`docs/linux-appimage.md`](docs/linux-appimage.md)。

## English

- **From 0.2.0-rc.8 on, the program as a whole is Apache-2.0** (full text in [`LICENSE`](LICENSE); origin and credit in [`NOTICE`](NOTICE)). This repository began as a fork of [savbell/whisper-writer](https://github.com/savbell/whisper-writer) (GPL-3.0). By rc.8 the last files that came from upstream (`src/whisperwriter/main.py`, `src/whisperwriter/utils.py`, `run.py`, `requirements.txt`, description texts and test data, among others) had been removed or rewritten from behavioural descriptions, and the `git blame` scan finds no copyrightable upstream code or text left (method and result in [`docs/provenance.md`](docs/provenance.md)).
- **Releases published before 0.2.0-rc.8 stay GPL-3.0, and always will**: the rights anyone obtained under GPL-3.0 with those versions do not change with this relicensing, and the older files in the git history remain GPL-3.0. Apache-2.0 applies to 0.2.0-rc.8 and later only.
- Every source file starts with these two lines, copyright holder Iblis Lin; `tests/test_licensing.py` checks that every program file carries them:

  ```
  # Copyright 2026 Iblis Lin <iblis@apache.org>
  # SPDX-License-Identifier: Apache-2.0
  ```

  (`//` in Swift/JavaScript files, `<!-- -->` in XML files.) Documentation, configuration, data, images and generated lock files carry no header and are distributed under the same Apache-2.0 of `LICENSE`, unless the file itself or the table below says otherwise.
- Third-party components keep their own licences, listed below.
- This file is not legal advice.

| Component | License | Used for |
|---|---|---|
| WhisperWriter (savbell), versions before 0.2.0-rc.8 | GPL-3.0 | upstream project; the origin and early history of this one, none of its code is in the current version |
| PySide6 (Qt for Python / Qt 6) | LGPL-3.0 (also GPL and commercial) | GUI |
| whisper.cpp | MIT | speech recognition engine bundled in the Windows build |
| FFmpeg (a decode-only build: `ffmpeg.exe` and the libav* DLLs, compiled in CI from the official tarball pinned by SHA-256; see `docs/windows-msi.md`, 「FFmpeg（#14）」) | LGPL-2.1-or-later (no GPL or nonfree component, dynamically linked) | decodes media files to audio for the 「逐字稿」 (Transcripts) window of the Windows build (from 0.3.0); Linux uses the system `ffmpeg` |
| OpenCC | Apache-2.0 | Simplified-to-Traditional conversion |
| Pronunciation dictionary `src/whisperwriter/lexicon-1.bin`: from CC-CEDICT of 2026-12-21 (© its contributors, published by MDBG), with word frequencies from Chinese Wikipedia (dump of 2026-12-01, © its contributors) | CC BY-SA 4.0, and so is this file (text: [`packaging/windows/licenses/CC-BY-SA-4.0.txt`](packaging/windows/licenses/CC-BY-SA-4.0.txt)); the other source of the frequencies, sentences of Common Voice zh-TW, is CC0 1.0 | the list of candidates of the correction window, and the word cutting of the personal dictionary (#275, #373). Changed: only words of 1 to 4 Han characters, their readings and their number of lines are kept, without the English; the frequencies are added. It is a data file of its own that ships with the program; the program stays Apache-2.0 |
| Language model of the list of candidates, `zhwiki-20261201-s2tw-3gram.ngram`: a character trigram of Chinese Wikipedia, dump of 2026-12-01 (© its contributors) | CC BY-SA 4.0, and so is this file (text as above) | orders the candidates of the correction window (#275). Changed: the text was extracted, parts in parentheses were dropped, it was converted with OpenCC `s2tw` and counted; rare units and groups were left out, values were rounded. It ships with the Windows packages and the AppImage and is not in git; `packaging/linux/pins.env` has its address and SHA-256 |
| whisper-large-v3-turbo (base of the fine-tuned model) | MIT | base of the fine-tuned model |
| Whisper tokenizer vocabulary (`assets/whisper-tokenizer.json`, from openai/whisper-large-v3-turbo) | MIT | counts the tokens of the initial prompt and the hotwords (shipped with the Windows installer from 0.2.0-rc.6) |
| Hugging Face tokenizers | Apache-2.0 | does that counting (bundled in the Windows installer) |
| Semantic UI 2.5.0 (semantic-ui-css, © Semantic Org) | MIT (text: [`src/whisperwriter/ui/LICENSES/Semantic-UI-CSS-2.5.0-LICENSE`](src/whisperwriter/ui/LICENSES/Semantic-UI-CSS-2.5.0-LICENSE)) | colours, radii, paddings and other values of the UI theme (`src/whisperwriter/ui/theme.py`, `src/whisperwriter/ui/tokens.py`, see `docs/ui-theme.md`) |
| Fomantic-UI 2.9.4 (fomantic-ui-css, © Contributors per its CSS header) | MIT (text: [`src/whisperwriter/ui/LICENSES/Fomantic-UI-2.9.4-LICENSE.md`](src/whisperwriter/ui/LICENSES/Fomantic-UI-2.9.4-LICENSE.md)) | design values of some `src/whisperwriter/ui/widgets` components are taken from its CSS (e.g. `message`, the button shadow; see `src/whisperwriter/ui/tokens.py` and `docs/ui-theme.md`) |
| Fomantic-UI 2.9.4 CSS (taken as is from the npm package `fomantic-ui`, © Contributors per its CSS headers; only the components the pages use are concatenated, see `tools/vendor_fomantic_css.py`) | MIT (text: [`server/accounts/static/fomantic/LICENSE-Fomantic-UI.md`](server/accounts/static/fomantic/LICENSE-Fomantic-UI.md)) | styles the account service's web pages (`server/accounts/static/fomantic/fomantic.css`, served by the service itself, nothing loaded from outside; from 0.3.0) |
| Lato (the Latin-subset woff2 files shipped with Fomantic-UI 2.9.4; Copyright (c) 2010-2015 Łukasz Dziedzic, Reserved Font Name Lato) | SIL Open Font License 1.1 (text and copyright notice: [`server/accounts/static/fomantic/LICENSE-Lato-OFL.txt`](server/accounts/static/fomantic/LICENSE-Lato-OFL.txt)) | the font of the account service's web pages (`server/accounts/static/fomantic/fonts/`; unmodified, served by the service itself; from 0.3.0), and the Latin and digit font of every window of the desktop app (from rc.5; since fomantic-qt 0.3.1 the package carries the same Lato converted losslessly to TrueType and renamed "FQT Latin", a Modified Version as the OFL requires a rename for, because Qt on Windows cannot decode WOFF2; its licence text travelling with that package and in the Windows installer's `THIRD_PARTY_NOTICES.txt`; Chinese text is drawn in the system's Noto Sans CJK TC / Noto Sans TC / Microsoft JhengHei / PingFang TC, which the program does not ship) |
| JSON Schema of AsyncAPI 3.0.0 (`tests/fixtures/asyncapi/`, unmodified) | Apache-2.0 (full text in `LICENSE` in the same folder) | Tests only: they check `docs/api/asyncapi.yaml` with it. In no installer and no image (#181) |
| Babel (© the Babel Team), with the Unicode CLDR locale data it carries | BSD-3-Clause; the CLDR data under the Unicode License | the account service pages' two languages: extracting the strings, `Accept-Language` negotiation, number formats (both licence texts are in the image's `/licenses`) |
| Phosphor Icons 2.1.1 (© Phosphor Icons) | MIT | UI icons (`assets/phosphor/`; the account service's menu icons in `server/accounts/static/icons/`, unmodified, licence text beside them in `LICENSE-Phosphor-MIT.txt`); among them `snowflake` and `snowflake-thin`, used by the floating label from 20 to 30 December (#82), likewise unmodified |
| Santa-hat icon (`assets/icons/santa-hat.svg`, `santa-hat-thin.svg`) | Apache-2.0 (drawn by this project, © 2026 Iblis Lin; not a Phosphor icon, only drawn to its specification -- 256 grid, stroke 16 / 8, round caps and joins -- and therefore kept in its own folder; licence in [`assets/icons/LICENSE`](assets/icons/LICENSE)) | the floating label's recording icon from 20 to 30 December (#82) |
| WhisperNib Label font (the whole Iansui Light font, every glyph kept; Copyright 2025 The Iansui Project Authors, modifications of the Light derivative Copyright 2026 DTTO, CMUH) | SIL OFL 1.1 (text and copyright notices: [`assets/fonts/OFL.txt`](assets/fonts/OFL.txt)) | the font of the floating label (while 「playful status text」 is on) and of continuous mode's transcript box (`assets/fonts/WhisperNibLabel-Light.ttf`, generated by `tools/subset_label_font.py`; no Reserved Font Name, renamed WhisperNib Label; the whole font ships from 0.3.0, before only a subset of the characters the label could show) |
| pydantic | MIT | typed config schema and validation |

Other Python dependencies carry their own licenses; see `pyproject.toml` and `poetry.lock` for the full list (the Windows install ships the set exported from it to `packaging/windows/requirements.txt`). The fine-tuned model weights and their training data are not covered by this file: for the bundled whisper-turbo-zhtw r3.2 model's base, fine-tuning method, training data with their licences, evaluation and limitations, see its model card [`docs/models/whisper-turbo-zhtw-r3.2.md`](docs/models/whisper-turbo-zhtw-r3.2.md). The "breeze" in its former name, breeze-turbo r3.2, does not mean it is MediaTek's Breeze-ASR-25 or derived from it; the weights themselves are released under Apache-2.0 (decided 2026-12-07), keeping the base model's MIT copyright notice.

The Windows install carries, in its `licenses\` folder, this program's Apache-2.0 text (`WhisperNib-LICENSE.txt`) and `WhisperNib-NOTICE.txt` (from 0.2.0-rc.8, named `WhisperWriter-LICENSE.txt` and `WhisperWriter-NOTICE.txt` before 0.2.2; earlier release candidates shipped the GPL-3.0 and Apache-2.0 texts instead), plus `THIRD_PARTY_NOTICES.txt` and `GPL-3.0.txt`: CI generates `THIRD_PARTY_NOTICES.txt` from each package's own metadata (licence and full text) for every package of the locked `packaging/windows/requirements.txt`, plus a list of whisper.cpp, FFmpeg, the icons, the theme values and the models; the build fails when a locked package has no licence text. The FFmpeg entry carries the LGPL-2.1 text, the configure line and the source tarball's URL and SHA-256; a missing one fails the build too. `GPL-3.0.txt` is not this program's licence: it is the GPL-3.0 text that the LGPL-3.0 of PySide6 and pynput incorporates by reference. LGPL-3.0 and MPL-2.0 packages (MPL-2.0: certifi and tqdm, per its section 3.2) also name where the source of the locked version can be had; a missing one fails the build too. The app's 「關於」 section opens the licence text and the third-party notices. A model's licence is stated only where it was verified; what is not settled (the fine-tuned weights themselves) is said to be not settled, pointing at the model card.

The Linux AppImage (#33) carries the same four files in `usr/lib/whispernib/licenses/`, generated by `packaging/linux/linux_notices.py` from `packaging/linux/requirements.txt`. It additionally bundles PortAudio (MIT), xdotool (BSD-3-Clause), xsel (X11), the libgomp whisper.cpp uses (GPL-3.0 with the GCC Runtime Library Exception), the AppImage runtime (MIT, with the LGPL-2.1 libfuse linked statically), the libraries linked into Python (OpenSSL and others), and the X11 libraries copied from Ubuntu packages (each with its package's copyright file). Its FFmpeg is the same decode-only LGPL build as on Windows. No program distributed under plain GPL terms is bundled. See [`docs/linux-appimage.md`](docs/linux-appimage.md).
