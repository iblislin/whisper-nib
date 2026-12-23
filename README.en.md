<!-- Copyright 2026 Iblis Lin <iblis@apache.org> -->
<!-- SPDX-License-Identifier: Apache-2.0 -->

<p align="center"><img src="assets/logo/whispernib-logo-large.png" alt="WhisperNib logo" width="160" height="160"></p>

# WhisperNib

[繁體中文](README.md) | **English**

[![Release](https://img.shields.io/github/v/release/iblislin/whisper-nib?filter=v*&include_prereleases&label=release)](https://github.com/iblislin/whisper-nib/releases)
[![License](https://img.shields.io/github/license/iblislin/whisper-nib)](LICENSE)
[![HF: ggml](https://img.shields.io/badge/%F0%9F%A4%97%20HF-whisper--turbo--zhtw--ggml-yellow)](https://huggingface.co/iblislin/whisper-turbo-zhtw-ggml)
[![HF: CTranslate2](https://img.shields.io/badge/%F0%9F%A4%97%20HF-whisper--turbo--zhtw--ct2-yellow)](https://huggingface.co/iblislin/whisper-turbo-zhtw-ct2)

WhisperNib is **offline voice typing and dictation for Traditional Chinese (Taiwan, zh-TW)**, on Windows and Linux: press a hotkey, speak, and the recognised text (mixed Chinese and English is fine) is pasted into the window you are working in. Recognition runs on your own computer by default (Whisper, through whisper.cpp or faster-whisper / CTranslate2; the Windows installer uses whisper.cpp, on the graphics card through Vulkan or else on the processor) with whisper-turbo-zhtw, a fine-tune of Whisper large-v3-turbo for Taiwanese Mandarin that is bundled in the installer: no network is needed and recordings never leave the machine. You can also point it at OpenAI or a compatible transcription API.

This project used to be called WhisperWriter zh-TW; upgrading from an older version needs nothing from you, see [About the new name](#about-the-new-name).

<p align="center"><img src="docs/images/main-window.en.png" alt="WhisperNib main window: the Status page" width="720"></p>

- [Install](#install)
- [First run](#first-run)
- [Recording and recording modes](#recording-and-recording-modes)
- [Local model and API mode](#local-model-and-api-mode)
- [Post processing: custom vocabulary, replacements, OpenCC](#post-processing-custom-vocabulary-replacements-opencc)
- [The correction page and the Win+Q popup](#the-correction-page-and-the-winq-popup)
- [Updates](#updates)
- [Where recordings and logs live](#where-recordings-and-logs-live)
- [Troubleshooting](#troubleshooting)
- [About the new name](#about-the-new-name)
- [Licence and credit](#licence-and-credit)

## Install

**Requirements**: Windows 10 or 11 (64-bit) and a microphone; a Vulkan graphics card (AMD, NVIDIA or Intel, with the vendor's latest driver) is recommended. Without a usable Vulkan card the program falls back to the processor, which works but is slow (seconds to tens of seconds per sentence).

1. Download an MSI from the project's [Releases page](https://github.com/iblislin/whisper-nib/releases).
2. From 0.2.0-rc.5 each version has these MSIs; install one. They replace each other and keep your settings.

   | File | Notes |
   |---|---|
   | `WhisperNib-<version>-app.msi` | **the program only**, the smallest. Afterwards press "Download" in Settings › Model options, "Available models" (the Status page takes you there); API mode needs no model |
   | `WhisperNib-<version>-q8_0.msi` | the program plus the whisper-turbo-zhtw r7.1 q8_0 model (about 0.84 GiB), ready to use; for slow or restricted networks. From 0.3.6 it carries r7.1 (0.3.4 and 0.3.5 carried r6, r4 before, r3.2 before that); an in-app update never replaces the model you use |
   | `WhisperWriter-zhTW-<version>-f16.msi` | the program plus the f16 model (about 1.47 GiB). Only in the 0.2.0 series, so older f16 installs still get an update (it keeps its old file name); from 0.2.1 the f16 model is downloaded in the app |

   From 0.2.2 the file names changed from `WhisperWriter-zhTW-<version>-…` to `WhisperNib-<version>-…`. So that installed older versions still find the update, a release also carries a byte-identical copy named `WhisperWriter-zhTW-<version>-app.msi` (`SHA256SUMS.txt` lists both names); for a first install use the file that starts with `WhisperNib-`.

   The two models: f16 is slightly more accurate (character error rate 4.49% vs 5.01% on the author's own 295 dictations) and uses about 0.7 GB more video memory; start with q8_0. In-app updates always fetch the small program-only MSI and keep any downloaded or bundled model. `SHA256SUMS.txt` can be checked with `Get-FileHash .\file.msi` in PowerShell.
3. Double-click the MSI. It is **not code-signed**, so Windows may say "Windows protected your PC": choose "More info", then "Run anyway".
4. **A first install** opens with one page (in Traditional Chinese): the version, where it goes, and a ticked box 「在桌面建立捷徑」 (create a desktop shortcut); untick it if you do not want one, then press 「安裝」 (install). The last page says where to open the program. **An update never asks**: neither an in-app update nor a newer MSI opened by hand shows the page, or adds or removes a desktop shortcut, and one you deleted or renamed does not come back. If WhisperNib is running when you open a newer MSI by hand, you are asked to let it be closed first, as before. (From 0.3.3.)
5. No administrator rights are needed. The program goes to `%LOCALAPPDATA%\Programs\WhisperNib` and the Start menu gets "WhisperNib", and so does the desktop when the box was ticked. The installer changes no settings of other programs. **Upgrading from an older version (before 0.2.2)** is one install that replaces WhisperWriter zh-TW; it never leaves two copies. The old folder `Programs\WhisperWriter-zhTW` keeps one tiny forwarding program, `WhisperWriter.exe`, so shortcuts you made yourself (desktop, taskbar, Startup folder) still work; it only starts the new program. Exceptions you added to antivirus software or the Windows firewall for the old path do not follow: add the new path. A taskbar pin of the old shortcut still works, but the new program's window then gets a second taskbar button; pin "WhisperNib" again from the Start menu.

**Beta and stable**: a version with `-rc.N` (for example `0.2.0-rc.5`) is a beta, marked Pre-release on the Releases page; one without is a stable release. The in-app updater follows the `stable` channel by default and offers released versions only; to receive betas, set the channel to `beta` on the Updates page (see [Updates](#updates)). 0.1.x has no such setting, so the first 0.2.0 beta has to be installed by hand; later versions can update from inside the program.

**Uninstall**: Windows Settings, Apps, Installed apps, "WhisperNib", Uninstall. The desktop shortcut the installer made goes with it. Your settings, recordings and logs stay in `%APPDATA%\WhisperNib` (`%APPDATA%\WhisperWriter` on a computer upgraded from an older version, see "Folder names" below); delete that folder yourself for a full clean-up. **The model files stay too**: the model the full installer carries and any model you downloaded in the app both live in `%LOCALAPPDATA%\WhisperNib\models` (`%LOCALAPPDATA%\WhisperWriter\models` on an upgraded computer; 0.8-1.5 GB); uninstalling does not delete them, so delete that folder by hand like the settings and recordings.

### Linux (AppImage)

From 0.3.3 there is a Linux version in one file: nothing to install, no root rights.

1. Download `WhisperNib-<version>-x86_64.AppImage` from the [Releases page](https://github.com/iblislin/whisper-nib/releases) into a folder you can write to (for example `~/Applications`), so that the program can update itself. `SHA256SUMS-linux.txt` can be checked with `sha256sum -c`.
2. Make it executable (in the file manager's Properties, or `chmod +x WhisperNib-*.AppImage`), then double-click it.
3. It carries no speech model: on the first start the Status page takes you to the download (about 0.9 GB). API mode needs no model.

- **Needs** an x86_64 desktop with glibc 2.35 or newer: Ubuntu 22.04, Debian 12, Fedora, or later. It uses the graphics card through a Vulkan driver, else the processor. On a system without FUSE start it with `./WhisperNib-….AppImage --appimage-extract-and-run`.
- **An X11 session has no limits and needs no set-up.** Where the desktop offers one, choose it on the sign-in screen (Ubuntu 22.04 and 24.04: "Ubuntu on Xorg"). **In a Wayland session it depends on the desktop**:
  - **KDE Plasma**: with the default hotkey (right Ctrl) dictation works in every program. KDE asks before the first paste: tick "Always allow apps claiming to be xdotool", then choose "Allow", and it does not ask again. After a paste the text you had copied before is back on the clipboard.
  - **GNOME 48 and later**: set up the recording hotkey and the paste once each in Settings › Recording options › Wayland; GNOME asks once for each. The hotkey: press "Set up", then choose "Add" in the window "Add Keyboard Shortcuts" (the program first adds itself to the application menu, so that GNOME knows it). The paste: press "Set up", turn on "Allow Remote Interaction" in the window "Remote Desktop", then choose "Share". GNOME does not report when the right Ctrl alone is let go, so in the recording mode Hold you press once to start and once more to end. Until both are set up, the hotkey is noticed only while a program that uses X11 is in front, and a dictation is not pasted: the text stays on the clipboard and in the correction window for you to paste.
  - **Sway and Hyprland**: the paste works in every program and nobody asks. The hotkey needs one line in the desktop's configuration, which Settings › Recording options › Wayland shows (on Hyprland press "Set up" first). On any desktop you can also bind `WhisperNib.AppImage --record toggle` to a key ([how](docs/linux-appimage.md#把錄音綁在桌面自己的快捷鍵上), in Chinese).
  - KDE, GNOME (Fedora 45), Sway and Hyprland (Arch Linux) were tested on real desktops (in virtual machines), others not at all. F13, the key many foot pedals send, cannot be the hotkey on GNOME and KDE: use F14 to F18. Details: [`docs/linux-appimage.md`](docs/linux-appimage.md#wayland-什麼能用什麼不能用) (in Chinese).
- **Its data** is all in `~/.config/WhisperNib-AppImage`, apart from an installation from source: trying the AppImage does not touch that one's settings or recordings. Only one of the two can run at a time, because both would answer the same hotkey.
- **To remove it** delete the AppImage file and that folder, and, if you set up the hotkey in a Wayland session, `~/.local/share/applications/io.github.iblislin.whispernib.desktop`.

For CUDA on NVIDIA cards (faster-whisper) [install from source](docs/dev-setup.md).

## First run

Start "WhisperNib" from the Start menu (or the desktop shortcut). The first launch creates `%APPDATA%\WhisperNib\config.yaml` from the defaults, loads the model (seconds to tens of seconds) and opens the main window. Later launches stay in the tray (bottom right of the taskbar, maybe behind the ^ arrow) and show one notification saying so.

The program listens for the recording hotkey from the moment it starts; there is no Start or Pause button. The default hotkey is the **right Ctrl key** and the default mode is "Continuous": press once to start; each time you pause after a phrase, its text is pasted into the current window (through the clipboard); press again to stop.

![The Status page of the main window](docs/images/en-status.png)

**The main window** has a column of pages on the left, each an icon and a name:

| Page | What it holds |
|---|---|
| Status | a year-long activity heatmap with the running totals (characters, dictations, tokens), the key being listened to, recognition and model, the compute device (GPU or processor), how long the last transcription took, a chart of the output token rate of each dictation, and how much memory this program uses (including whisper-server) and GPU memory (dedicated and shared listed apart); refreshed every 2 seconds while the page is shown |
| Correction | the recent dictations and the place to fix them, see [the correction page](#the-correction-page-and-the-winq-popup) |
| Transcripts | turns a meeting recording into subtitles with timestamps, see [Transcripts](#transcripts-turning-a-meeting-recording-into-timed-text) |
| Dictionary | the words you use, the ones told to the model, and the replacements, see [custom vocabulary](#post-processing-custom-vocabulary-replacements-opencc) |
| Model, Recording, Post processing, Misc, Correction, Updates | the settings tabs under the "Settings" heading: recognition model, recording (with the completion sound and the status window), text post processing, miscellaneous (interface language, folders), the popup's hotkey and the recordings kept (how many, which folder), updates |
| About | version, commit, build date, licences and third-party licences |
| Diagnostics | where each setting got its value (default, config file or environment variable), paths, the runtime; copy the diagnostics, open the log folder |

The bottom bar is fixed: "Revert" on the left (its tooltip reads "Reset to saved settings"), "Apply" (the window stays open) and "OK" (apply and close) on the right. A setting marked with the orange "Restart required" badge only takes effect after a restart: after applying one, a "Restart now" button appears, and the program never restarts by itself; every other setting takes effect when applied. Closing the window with the title-bar X while changes are unapplied asks whether to apply and close, discard, or keep editing.

**Closing the window does not quit the program**; it keeps listening from the tray. A click on the tray icon reopens the window; its menu has Settings, Correct recent dictation, Open log folder, Check for updates (plus "Update to X.Y.Z…" when there is one) and Exit. **To stop listening, choose Exit in the tray menu.** At rest the tray icon is the program's logo (the pale-blue rounded square); only while recording and transcribing does it become white line art on a solid rounded square: a microphone on red while recording, and the logo with its pen nib turned on a darker blue while transcribing, so the three states tell apart at a glance.

## Recording and recording modes

The Recording page sets the hotkey and the mode.

- **Recording hotkey**: press "Record", then the key or combination you want; it is stored when everything is released. A lone right Ctrl, a foot pedal's F13 and Ctrl+Shift+Space all work. Several hotkeys can be listed; any of them works.
- **Sound device**: "System default" (it names the current microphone) or a specific one. The device name is stored, so a USB microphone is still found after being unplugged; if it is missing the system default is used.

![The Recording page](docs/images/en-recording.png)

| Mode | Behaviour |
|---|---|
| Continuous | press once to start; phrase after phrase is sent to transcription at each pause while recording goes on, until you press again (the default) |
| Auto stop | press once to start; a pause in speech ends the recording |
| Toggle | press to start, press again to end |
| Hold | records while the key is held, ends when you let go |

"Silence duration" sets how long a pause is (only for Continuous and Auto stop); recordings shorter than "Min duration" are thrown away, so an accidental tap types nothing; in Continuous mode "Use previous text as context (previous segment)" hands the previous text to the model as a hint, so segmented recording reads closer to one whole take (on by default: wording is usually more consistent, but an error can be carried forward; turn it off if that happens).

With "Show status window" (Recording page, under "Feedback") on, a small label at the top centre of the screen shows Recording, Transcribing or Error; it never takes the focus, and mouse and keyboard pass through it. "Status window style" below it offers round styles: the logo in the middle, with the waveform running around it, or ripples that leave it at the stressed syllables.

In Continuous mode a preview box under the label shows what the session has said so far; while a phrase is being recognised, a small turning pen nib follows the last character (the picture below: the Recording label on top, the preview box under it; the text in the box is a sample). If the box is too wide for you, "Preview box width" on the Recording page sets how wide it may get (20 % to 100 % of the screen's width, 100 % by default), and "Preview" beside it shows the result.

If the label covers what you are looking at, set "Status window position" to Bottom, Left or Right, or choose "Custom" and press "Adjust the position": the settings window goes out of the way and a sample label and preview box appear on your real screen. Drag the label where you want it, drag the left or right side of the box to change its width, press "Done", and then "Apply" to save. Near an edge or the middle of the screen the label snaps; hold Alt during the drag to stop that. The keyboard alone works too:

| Key | What it does |
|---|---|
| Arrow keys; with Shift | move the label by 1 px; by 10 px |
| Ctrl with Left, Right | make the preview box 1 % narrower, wider |
| Enter; Esc | Done; Cancel |

The place is kept as a proportion, one for all screens. A Wayland desktop without XWayland lets no program place its windows, so "Custom" cannot be chosen there.

![The Recording label and its preview box in Continuous mode](docs/images/en-continuous.png)

## Local model and API mode

**Local mode** (the default; "Use API" off on the Model page): the Windows installer runs whisper.cpp's whisper-server with the model kept in memory, so no sentence reloads it. Settings you may touch:

- **Language**: Whisper has no zh-TW; choose "中文 (zh)" and the fine-tuned model plus OpenCC produce Traditional characters. "Auto-detect" lets Whisper decide for every recording.
- **Device**: CPU runs everything on the processor. Flash attention is `auto` (off on Intel integrated graphics, on elsewhere); Threads, VAD filter (cuts the parts where nobody speaks so long pauses cannot make the model invent text) and Suppress NST rarely need changing.
- **Available models**: the list under "Model path" shows every round of whisper-turbo-zhtw together: the newest round (currently **r7.1**, q8_0 recommended) under "Newest", the older rounds (r6, r4, r3.2) under "Older"; each row has its own download, state and "Use". Older rounds are never removed: an already downloaded r6, r4 or r3.2 (including the old `ggml-breeze-turbo-r32-*.bin` names) keeps working and is not downloaded again. Every download is checked against the `SHA256SUMS.txt` of the release it belongs to. What differs between rounds, with the numbers, is in the model cards: [r7.1](docs/models/whisper-turbo-zhtw-r7.1.md), [r6](docs/models/whisper-turbo-zhtw-r6.md), [r4](docs/models/whisper-turbo-zhtw-r4.md), [r3.2](docs/models/whisper-turbo-zhtw-r3.2.md).
- **New-model notice**: when the model in use is an older round (r6 or r4, say) and the newer round is not downloaded yet, the program tells you **once**: "A new model: whisper-turbo-zhtw r7.1", with a model-card link, and ［Download］ or ［Later］. Either answer ends it for that round; ［Download］ opens the list above and starts the recommended download. **The program never switches your model for you**: when the download is done, press that row's "Use" and then Apply (with the Model path left empty, the row "In use" is the newest file in the models folder, so the new one is in use as soon as it is downloaded). API mode and the CTranslate2 backend do not get the notice.
- **Model path**: left at its default, the program finds a model itself: first in `%LOCALAPPDATA%\WhisperNib\models` (`%LOCALAPPDATA%\WhisperWriter\models` on an upgraded computer; where the full installer's model and models downloaded in the app live), then in the `models\` folder of an rc.5 full install; change it only to use a ggml model of your own.

**API mode** ("Use API" on): recordings are **sent to the server you configure** and no longer stay on the machine. "Base URL" is empty by default, which means OpenAI (the field shows `https://api.openai.com/v1` as its placeholder), and can be your own compatible server; "Model" is one of OpenAI's names or the name your server expects; "API key" is kept in the operating system's credential store (Windows Credential Manager, the Linux Secret Service; only where neither exists, a file only your account can read), never in the configuration file, and is not shown again once saved; each server has its own. Where the server supports it, "Sign in" on the settings page opens your browser and the key goes straight into the store without passing the clipboard. An `OPENAI_API_KEY` environment variable you set yourself is used for OpenAI only (`https://api.openai.com`), where it takes precedence over the stored key; no other server ever receives it, only the key you entered for that server in Settings > API, or none. Hotwords are sent to any server except `api.openai.com`, whose API has no such field. Settings for the other mode are hidden but kept, so switching back and forth loses nothing.

The picture below is the API mode of the settings (the address is an example): the "Download the server setup skill" button beside "Base URL" saves the "set up a WhisperNib server" agent skill as a zip (no network needed), which you hand to your own coding agent so it can build the server; where the server supports sign-in, the "Account" block has a "Sign in" button. With Claude Code you can press "Install for Claude Code" to put this skill straight into `~/.claude/skills/`; once installed, the same button shows the installed version ("Installed 0.3.1 (up to date)"), becomes "Update skill (0.3.0 → 0.3.1)" when there is a newer one, and the red trash button beside it removes the skill from Claude Code (the running server, its settings and keys are not affected). When you have changed the skill's files, both update and removal list the changed files and keep the old folder in `~/.claude/whispernib-skill-backups/` instead of deleting it. After the skill has set the server up it writes a `whispernib-connection.json` without any key; press "Import connection" and pick it to fill in "Base URL" (format: [docs/server-connection-file.md](docs/server-connection-file.md)).

![Settings in API mode: sign-in and the server setup skill download](docs/images/en-api.png)

## Post processing: custom vocabulary, replacements, OpenCC

- **Custom vocabulary (hotwords)** (Dictionary page, "My words"): words the model tends to mis-hear, such as names, products and jargon. The page lists the words you use; the "Model" switch of a word puts it on this list, which is handed to the model again for every 30-second window. Type a word that is not listed and press "Add". The bar at the top shows how much is used: the model takes at most 223 tokens, and when a word does not fit the page asks you to switch off one you seldom use. Each change is saved at once and can be undone. "Initial prompt" (Model page) is text placed in front of every recording to steer spelling and punctuation. In `config.yaml` this list (like the activation keys, the replacements and the OpenCC keep list) is a YAML list, one `- item` per line; older files that wrote it as one comma-separated string are converted when they are first loaded.
- **The Post processing page**:
  - Input method: on Windows, one paste through the clipboard (the default) or typing key by key.
  - "Text adjustments": switches for removing the trailing period, adding a trailing space, collapsing repeated punctuation, exclamation marks to periods, half-width commas next to Chinese text to full-width ones, Chinese numerals to Arabic digits where a number is meant (`五分鐘` becomes `5 分鐘`; `一個` and `一下` stay), a space between Chinese and Latin text (`固定式IP` becomes `固定式 IP`) and lower-casing everything.
  - **Replacements** (edited on the Dictionary page): fixed corrections for words the model gets wrong the same way every time, in "Wrong" and "Right" columns. Latin words match whole words with exact case; the "Loose match" switch ignores case and lets a space be missing (not for Chinese). Add only forms you have actually seen; a guessed rule also changes text that was right. The full rules are in [`docs/replacements-dsl.md`](docs/replacements-dsl.md).
  - **OpenCC conversion**: Simplified to Traditional. `s2tw` converts characters only, `s2twp` also swaps in Taiwan wording (程序 becomes 程式), `tw2sp` / `tw2s` go the other way, `off` does nothing. The Windows installer defaults to `s2tw`. "OpenCC keep" lists words that must stay as they are (for example 文件 and 參數, which `s2twp` would turn into 檔案 and 引數). Both settings only apply when Language is Chinese, Cantonese or auto-detect and are greyed out otherwise, with the reason in the tooltip.
- The defaults shipped in the installer are the author's own vocabulary and replacement rules; edit them to match how you speak.

## The correction page and the Win+Q popup

Every time you fix a mis-recognised word by hand you produce an (audio, right text) pair. The correction feature lets you fix the text, keep the pair, and paste the fixed text back.

- The **Correction** page of the main window and the floating popup opened by **Win+Q** (or the tray's "Correct recent dictation", or the page's "Floating window") are one view: the recent dictations, the text that was recognised (read-only), an editable text box under it (what you changed is marked red above and green below), the recording's waveform (play and scrub it) and the shortcut table. They stay in sync: a label or a half-typed edit made in one shows in the other at once.
- In the text box, **Enter** pastes the corrected text (the popup pastes it into the window you were dictating into, replacing the last paste); **Shift+Enter** confirms and replaces the last paste, and counts as a verified label even if you changed nothing; **Alt+Up/Down** selects the previous or next entry; **Esc** or the X in the title bar closes the popup. The page version only records the label and pastes nothing.
- On Windows, drag the edges of the popup to change its size; the position and the size are remembered. **Ctrl+0** (or the button beside "Label") goes back to the default size.
- How many recent dictations the list shows is "Entries in the list" on the Correction page (default 100, 10 to 1000). It is separate from "Save recordings": an entry older than the saved recordings is still listed, with its text only and no audio.
- **Right-click** an entry in the list (or select it and press the keyboard's menu key or Shift+F10) for three choices: "No speech in this segment" labels the right text as empty (only noise was recorded, yet the model produced a word), a silence example for training, undone by the same entry; "Exclude from training" keeps the entry in the list but no tool ever turns it into a label (its existing labels are not exported either, and a double-click re-paste no longer leaves a label), and "Use for training" brings its labels back; "Delete the audio and text of this record" asks, then deletes its recording and every copy of its text the program keeps in the recordings folder (the list, the corrections and labels, the review and evaluation files), which cannot be undone. The application log (`whisperwriter.log`) is not part of it and may still hold the recognised text.
- The segments of one continuous-mode session are grouped in the list: a thin blue line on their left and, above the top one, a small header "Continuous HH:MM · N segments" (HH:MM is the session's start). A single take is unmarked. The header cannot be selected; the arrow keys and Alt+Up/Down move one entry at a time as before. When you label, each segment answers only for its own audio: a word cut at a boundary is fixed in each of the two segments separately.
- Corrections and confirmations are written to the recordings folder (next section) and stay on this computer; Enter on unchanged text is only weak evidence and is stored apart.

The picture below is the Correction page: at the top the "Floating window", "Download the training skill" and "Install for Claude Code" buttons with a short note (the next paragraph covers them), then the label statistics (labelled, corrected, exactly right, total audio) and a ratio bar (blue is corrected, green is exactly right); under the list, the recognised text with what was deleted or replaced marked red, and the corrected text with what was added or replaced marked green.

![The Correction page: statistics row, ratio bar and the diff marks](docs/images/en-correction.png)

**Training a personal model from your corrections**: a saved correction does not change the current model right away; it is kept as a label. Once you have enough of them, your own coding agent can train a model closer to your voice and words. "Download the training skill", next to "Floating window" at the top of the Correction page, saves that agent skill as a zip (no network needed); with Claude Code, "Install for Claude Code" puts it straight into `~/.claude/skills/` (version, update and the red trash button work as for the server setup skill). The skill first checks whether there are enough labels (for one reference point: about 40 minutes of the maintainer's own labelled speech took his own character error rate from 5.98 % to 4.07 %; one speaker's result, not a guarantee) and a separately recorded evaluation set, then the graphics card (NVIDIA is the tested path), and then **asks you where to train**: this computer, your own remote host, or the Colab / Kaggle notebook. Recordings and labels stay on your own computer or host (only the notebook uploads them, and you are told first). The new model is compared with the current one and installed without switching to it: you choose it in Settings › Model › Model path, and can switch back at any time.

**Win+Q and Windows Search**: Windows reserves Win+Q for Search, so on most computers registering it fails at first and the program falls back to **Ctrl+Alt+Q**, telling you which one is in use. To use Win+Q, open Settings, Correction, and press "Make Win+Q available". It adds `Q` to `DisabledHotkeys` under `HKEY_CURRENT_USER\Software\Microsoft\Windows\CurrentVersion\Explorer\Advanced` (existing letters are kept; no administrator rights) and then reloads Explorer, the Windows desktop and taskbar. **This is not a reboot**: the taskbar and desktop icons vanish for a second or two and only open Explorer folder windows are closed; other programs are unaffected. Afterwards use Win+S for Windows Search. "Restore" in the same place gives Win+Q back to Windows. Uninstalling the program leaves this registry value alone.

## Transcripts: turning a meeting recording into timed text

From 0.3.0 the 「逐字稿」 (Transcripts) entry in the tray menu and the main window turns a video or audio file (MP4, MKV, MOV, WebM, M4A, MP3, WAV, FLAC, OGG, Opus: anything FFmpeg can decode) into text. A transcript is a list of subtitles, each with a start and an end time. A narrow window shows one column (the picture below): the dashed drop box, the queue and the list of finished transcripts, where a click on a row opens that transcript, then its subtitle list and, last, the export toolbox (the file names are samples). A wide enough window shows two columns: the drop box, queue and list on the left, and on the right the subtitle list, as tall as it can be, with the export toolbox under it.

![The Transcripts page: drop box, queue, list and export toolbox](docs/images/en-transcripts.png)

- **Adding files**: drop recordings on the dashed box at the top of the page (while a drag is over it the box changes colour, its border turns solid and it reads "Release to add them to the queue"), or press "Choose files" in the box or the "+" button above the list (its tooltip reads "Add files"); several can be queued, and a file that is not audio or video says "This file type is not supported". With files in the queue the box shrinks to a slim strip, and the whole page still takes drops. The window shows each file's progress and the time left, and a file can be cancelled. Closing the window does not stop the queue; the tray tooltip shows the progress and a notification says when a file is done.
- **Local model only**: it uses the local engine set on the Model page, so neither the file nor the text leaves the computer. With "Use API" on, or before a model is installed, the window still opens but "Start" is disabled and says how to switch back to local mode or download a model.
- **Dictation first**: transcripts and dictation share one engine. When you press the dictation hotkey the transcript steps aside and the dictation is transcribed before the transcript's next sentence; the sentence in progress is never interrupted, so a dictation waits for one sentence at most.
- **Review and edit**: click a subtitle to fix the text, see the waveform and play that stretch (decoded from the original file on demand; the program stores no audio); Shift+click selects a range. When the original file has moved only the text can be seen, and "Choose the file again" points to the new place. Text edited in a transcript never goes into the correction records (`corrections.jsonl`).
- **Export**: with a transcript open, the export toolbox sits under its lines: choose the format and the range, then press "Export subtitles"; a file is written only then, where the save dialog says ("Export audio" beside it is a different thing: it saves the audio of each line as a file of its own, see [docs/transcript-audio-export.md](docs/transcript-audio-export.md)). Its "Advanced" switch (off by default, remembered) shows the subtitle style: text colour, background colour, background opacity and font size (remembered for next time), with a live preview below. Formats differ in what they can carry, and an option a format cannot express is greyed with the reason: ASS and WebVTT take all four, SRT only the text colour (some players ignore it), TXT no style. Nothing pops up once a file is written: a folder icon button joins "Export subtitles", opens the export folder when pressed and lists the folder and the file names in its tooltip; it appears only for a transcript that was exported. Formats are SRT, WebVTT, ASS and TXT, for everything or the selected range; times are absolute times in the source file, so the subtitles fit the original video, and TXT has none. A subtitle lasts at most 7 seconds and has at most two lines.
- **Resume**: when the program exits or crashes in the middle, the transcript is listed as 「已中斷」 (interrupted) at the next start, its finished part can be read, and "Resume" carries on after the last finished sentence.
- **FFmpeg**: the Windows build ships a decode-only FFmpeg (LGPL; licence and source location in the About page); so does the Linux AppImage; an installation from source uses the system `ffmpeg`, or the file named by the `WHISPERNIB_FFMPEG` environment variable.

The timing measurements and the checks still to be made are in [`docs/transcriber-report.md`](docs/transcriber-report.md).

## Updates

The Windows installer and the Linux AppImage can update themselves (the Windows portable zip and a run from source cannot). The Updates page shows the installed version and channel; "Check for updates" tells you the result right there, and "Download and update" asks on the same page, with the size of the download, and shows its progress there (it goes on when you change the page or close the window).

- The program checks soon after start and every 24 hours (switch "Auto check" off on the Updates page). A new version only produces a notification and a tray item "Update to X.Y.Z…"; **nothing is downloaded until you confirm**.
- After you confirm, it always downloads the MSI with the program alone, without a model, whichever one you installed. Your model stays; if you use the one that came with the full installer, it is copied to the models folder first. The program checks the disk space and, after the download, the SHA-256, then quits, installs, reopens, and tells you whether it worked. If a recording or a transcription is still going on when the download is complete, or settings are changed but not applied, it waits for you first. If it fails the current version stays, and the Updates page shows the reason and "Retry". No administrator rights are needed.
- **The AppImage** downloads the new AppImage and replaces its own file. The file keeps its name, even with an old version number in it, so menu and autostart entries stay valid. A new version that does not start on this computer is replaced by the old one again. In a folder you cannot write to, the program says so and links to the download page.
- **Channel**: `stable` offers released versions only; `beta` also offers `-rc.N` betas and the release that follows them. A channel change takes effect when you apply it, with no restart: a version the new channel does not offer (an `-rc` after switching back to `stable`) is no longer shown as new, and one check runs at once. The "Auto check" switch also takes effect when applied.
- Checking and downloading contact GitHub (`api.github.com`); apart from API mode that is the only time the program uses the network on its own.

## Where recordings and logs live

**Folder names**: all user data is in `%APPDATA%\WhisperNib` and is **never uploaded**. A computer that used WhisperWriter zh-TW before keeps using its existing `%APPDATA%\WhisperWriter` (and `%LOCALAPPDATA%\WhisperWriter` for models and update files); nothing is moved or copied, so the folder name does not change on upgrade. Wherever this text says `%APPDATA%\WhisperNib`, read `%APPDATA%\WhisperWriter` on such a computer. The Diagnostics page and the tray's "Open log folder" show and open the one actually in use. The Linux AppImage keeps everything in this table (and its models) in `~/.config/WhisperNib-AppImage`.

| Location | What it holds |
|---|---|
| `config.yaml` | your settings; Notepad works too (save as UTF-8), then restart |
| `recordings\` | the latest recordings (about 0.6 MB each) and their list, which the correction feature needs; the Windows installer keeps the latest 500. "Save recordings" on the Correction page changes that; 0 keeps none (the Correction page is then empty) and "Unlimited" keeps all. "Recording quality" is "Original quality" by default: the sound as the microphone gives it (FLAC, about 145 to 190 MB per hour), with the most detail when you listen again; "Small files" keeps only what recognition needs (16 kHz WAV, about 115 MB per hour). Changing it does not convert earlier recordings. Recordings you labelled are also protected in `recordings\labeled\`, out of the count's reach. Each segment of a continuous-mode session is also noted in `sessions.tsv` (which session, which segment, the context sent to the model); the list uses it to group the segments of one session |
| `whisperwriter.log` | the program's log, **including the transcribed text** |
| `logs\whisper-server.log` | the recogniser's log: which graphics card, the settings, the character count and time of each transcription, **no transcribed text**; rotated at about 2 MB, three files kept |
| `logs\updater.log`, `logs\msiexec-update.log` | the update's steps and the Windows Installer's detailed log |

The Correction page ("Recordings folder") and the Misc page ("Log folder") can move the recordings and log folders (restart needed; saved recordings are not moved for you). "Open log folder" in the tray opens `logs`.

## Troubleshooting

When you report a problem, attach "Copy diagnostics" from the Diagnostics page and the whole `logs` folder (not `whisperwriter.log`, which holds what you said), plus a sentence: when, what you did, what notification you saw.

1. **"Windows protected your PC" during install**: the installer is unsigned. Choose "More info", then "Run anyway".
2. **The program vanished after closing the window**: it is still in the tray listening (maybe behind the ^ arrow). Click the icon to reopen the window; to quit, choose Exit in the tray menu.
3. **Win+Q opens Windows Search**: Explorer holds Win+Q and the popup uses Ctrl+Alt+Q instead. To get Win+Q, use "Make Win+Q available" as described [above](#the-correction-page-and-the-winq-popup).
4. **Nothing happens when I press the hotkey**: check that "Listening" on the Status page names the key you mean; a recording shorter than "Min duration" is thrown away; if the Status page says "Reloading the engine…", wait for it; the recording hotkey and the popup hotkey cannot be the same combination (the settings window marks both in red). If it fails only while one program is in front (WhisperNib shows the tray notice "The hotkey does not work in …"), see [the hotkey and programs run as administrator](#the-hotkey-does-nothing-while-a-program-run-as-administrator-is-in-front) below.
5. **"The GPU failed; switched to the CPU (slower)", or the program fails while loading the model at start**: when the recogniser fails on the graphics card, the program re-transcribes the dictation on the processor and stays on it until restarted (slower); if the processor fails too you get "Transcription failed". To use the processor on purpose, set "Device" to CPU on the Model page. If the card fails while the model loads at start, the program does not fall back and cannot start; open `%APPDATA%\WhisperNib\config.yaml` (`%APPDATA%\WhisperWriter\config.yaml` on an upgraded computer) in Notepad, set `device` under `model_options`, `whispercpp:` to `cpu`, and send back the `logs` folder.
6. **Garbled text on some graphics card**: note whether you run q8_0 or f16, try the environment variable `GGML_VK_DISABLE_INTEGER_DOT_PRODUCT=1`, and send back `logs`. On Intel integrated graphics Flash attention is switched off automatically (the main suspect for crashes there, and slower), so no manual change is needed.
7. **Simplified characters, or the same wrong word every time**: make sure Language is "中文 (zh)"; set "OpenCC config" on the Post processing page to `s2tw` (characters only) or `s2twp` (wording too); put words that are always mis-heard into Replacements on the Dictionary page, and switch on "Model" for proper nouns under "My words" there.
8. **The update fails, or "Check for updates" is greyed out**: on failure the current version stays, the reason is in the notification, and the steps are in `logs\updater.log` and `logs\msiexec-update.log`. A greyed button with the message that this version has no updater means you are running from source, or the Windows portable zip.
9. **After a restart of Windows the program does not open and says "Failed to start embedded python interpreter"**: an old file left waiting by an earlier update replaced the new one during the restart. Install the current version again; that repairs it and keeps your settings (the cause is in [`docs/windows-msi.md`](docs/windows-msi.md), in Chinese). If Windows has not restarted yet and the program warns that "WhisperNib will not start after the next restart", "Repair now" fixes it beforehand, without installing again; when that button is missing, install again after the restart.
10. **Text does not reach the input box of a game or another program**: some programs, for example games, read the keyboard only once per frame and miss very short key presses. Raise "Paste key hold time" under Settings › Misc › Compatibility (the default is 50 ms; try 80 or 100; 0 sends the keys instantly, as before). If that is not enough, switch "Input method" to `pynput` (typing key by key). Some games accept no simulated keys at all; then paste with Ctrl+V yourself.

### The hotkey does nothing while a program run as administrator is in front

**What the notice means**: "The hotkey does not work in LegacyApp.exe" says that the program in front (some programs that run as administrator, for example in-house business systems) runs as administrator and WhisperNib does not. Windows does not pass keys to a program with fewer rights, so while that program is in front the recording hotkey does nothing at all; in other windows it works as usual. The notice comes once per program in each run.

There are two interim fixes, both under "Compatibility" at the bottom of Settings › Misc, and both need administrator rights:

1. **Run as administrator**: turn it on, or click the notice itself (it asks first). It takes effect at the next start, and "Restart now" restarts at once. UAC then asks every time WhisperNib starts. If your Windows account is not an administrator, UAC asks for an administrator's name and password, and WhisperNib then runs as that account, with that account's settings and folders. While WhisperNib runs as administrator, files cannot be dragged from Explorer into it. Turn it off and restart to go back to standard rights. For a single run, you can also right-click WhisperNib in the Start menu → "More" → "Run as administrator".
2. **Start at logon with highest privileges (no prompt)**: turn it on, and WhisperNib creates a Task Scheduler task that starts it with highest privileges at logon; UAC asks once when you turn it on and once when you turn it off, and logging on no longer asks. **It only helps when your own Windows account is an administrator** (for a standard account the "highest privileges" are the standard ones), so for a standard account the switch is greyed out. If you put a WhisperNib shortcut in the Startup folder, remove it, so that logging on does not also start a copy without administrator rights. To create the task yourself instead:
   1. Search the Start menu for "Task Scheduler", open it, and choose "Create Task…" on the right (not "Create Basic Task").
   2. "General" tab: name it `WhisperNib`; choose "Run only when user is logged on" and tick "Run with highest privileges".
   3. "Triggers" tab → "New…" → "Begin the task: At log on", "Specific user" is you → OK.
   4. "Actions" tab → "New…" → "Start a program", and pick `%LOCALAPPDATA%\Programs\WhisperNib\WhisperNib.exe` with "Browse" → OK.
   5. "Conditions" tab: on a laptop, clear "Start the task only if the computer is on AC power".
   6. "Settings" tab: clear "Stop the task if it runs longer than", or it is stopped after the default 3 days.
   7. Press OK.

**The cost**: run as administrator, WhisperNib and everything it starts have the rights of the whole computer. Both fixes need administrator rights to set up; on computers managed by an IT department, users usually do not have them, so IT has to do it, and IT may not agree to run a dictation program as administrator.

**Later**: a digitally signed WhisperNib build that declares uiAccess receives these keys without administrator rights. We measured it on a test machine with a standard account and keys sent by a program: no UAC prompt, and right Ctrl arrives while a window run as administrator is in front. That build is **not shipped yet** (#159).

## Development

Setting up a development environment from source, and running the tests (including the parallel runner `tools/run_tests_parallel.py`): see [`docs/dev-setup.md`](docs/dev-setup.md) (in Chinese).

## About the new name

This project was called WhisperWriter zh-TW (it began as a fork of [savbell/whisper-writer](https://github.com/savbell/whisper-writer) and was later rewritten); from 0.2.2 it is **WhisperNib**. Upgrading from an older version needs **nothing from you**: your settings, recordings, logs and downloaded models stay in the folders they are in (`%APPDATA%\WhisperWriter`, `%LOCALAPPDATA%\WhisperWriter`; nothing is moved or copied), old shortcuts keep working (they start the new program), and in-app updates keep working. A fresh install uses `WhisperNib` folders. Details, and the small things you may want to redo after an upgrade (antivirus exceptions, re-pinning the taskbar), are under [Install](#install) and in the [release notes](packaging/windows/release-notes.md) (Traditional Chinese). Internal names (the `whisperwriter` Python package, configuration keys, the `WHISPERWRITER_*` environment variables, the `whisperwriter.log` file) are unchanged, so existing configuration files and scripts keep working.

## Licence and credit

- **From 0.2.0-rc.8 on, the whole program is under [Apache-2.0](LICENSE)**, and every program file starts with the two-line `SPDX-License-Identifier: Apache-2.0` header. The last files of the upstream project were removed or rewritten from scratch before rc.8; the method and the result of the check are in [`docs/provenance.md`](docs/provenance.md), the rules and the third-party list in [`LICENSING.md`](LICENSING.md). **Releases published before 0.2.0-rc.8 stay GPL-3.0**; their licence does not change. The git history before the relicensing (before the merge commit `67dc235`, tag `win-v0.2.0-rc.8`) is GPL-3.0 too (from upstream savbell/whisper-writer), even where some files already carry an Apache-2.0 SPDX header; the current tree is Apache-2.0, see [`LICENSING.md`](LICENSING.md) and [`docs/provenance.md`](docs/provenance.md).
- Third-party components keep their own licences; the full texts and the list are in `licenses\` in the install folder and on the About page. Model weights are not code and are licensed separately (the base, Whisper large-v3-turbo, is MIT); the bundled model's (r7.1, trained on real speech only, no synthetic speech; its background noise comes from public-domain, CC0 and CC BY recordings whose authors are listed in the model release's `ATTRIBUTION.txt`) origin, training data and licences are in its model card [`docs/models/whisper-turbo-zhtw-r7.1.md`](docs/models/whisper-turbo-zhtw-r7.1.md); the previous round's, r6, in [`docs/models/whisper-turbo-zhtw-r6.md`](docs/models/whisper-turbo-zhtw-r6.md), r4's in [`docs/models/whisper-turbo-zhtw-r4.md`](docs/models/whisper-turbo-zhtw-r4.md), and r3.2's in [`docs/models/whisper-turbo-zhtw-r3.2.md`](docs/models/whisper-turbo-zhtw-r3.2.md).
- whisper-turbo-zhtw r3.2 was formerly named breeze-turbo r3.2 (renamed in #42; a model file under the old name keeps working and is not downloaded again). The "breeze" in the old name refers to how its training data was made (speech synthesised with MediaTek's BreezyVoice). **The model is not MediaTek's Breeze-ASR-25 and is not derived from it**, and it is not affiliated with MediaTek; Breeze-ASR-25 served only as a comparison baseline in evaluation.
- This project began as a fork of Sav Bell's [WhisperWriter](https://github.com/savbell/whisper-writer) (GPL-3.0); thanks to the original author. None of its code is in this version, see [`NOTICE`](NOTICE).
