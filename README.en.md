<!-- Copyright 2026 Iblis Lin <iblis@apache.org> -->
<!-- SPDX-License-Identifier: Apache-2.0 -->

<p align="center"><img src="assets/logo/whispernib-logo-large.png" alt="WhisperNib logo" width="160" height="160"></p>

# WhisperNib

[繁體中文](README.md) | **English**

[![Stable release](https://img.shields.io/github/v/release/iblislin/whisper-nib?filter=v*&label=stable&color=blue)](https://github.com/iblislin/whisper-nib/releases/latest)
[![Beta release](https://img.shields.io/github/v/release/iblislin/whisper-nib?filter=v*&include_prereleases&label=beta&color=orange)](https://github.com/iblislin/whisper-nib/releases)
[![License](https://img.shields.io/github/license/iblislin/whisper-nib)](LICENSE)
[![HF: ggml](https://img.shields.io/badge/%F0%9F%A4%97%20HF-whisper--turbo--zhtw--ggml-yellow)](https://huggingface.co/iblislin/whisper-turbo-zhtw-ggml)

WhisperNib is **voice typing for Traditional Chinese (Taiwan)**.
Press a hotkey and speak. The text goes into the window that you are using.

<p align="center"><picture><source media="(prefers-reduced-motion: reduce)" srcset="docs/images/en-preview-still.webp"><img src="docs/images/en-preview-demo.webp" alt="Animation of the live preview: while somebody speaks, grey words appear under the label and turn black, and at the end the whole sentence stands in the window below" width="800"></picture></p>

<p align="center"><sub>The speech is Chinese: “The new version is on GitHub, please test it this afternoon, and email me if there is a problem.”</sub></p>

<p align="center"><sub>Played at twice the speed</sub></p>

With a discrete graphics card, you see the words while you speak. Grey words can still change. When you stop, the program recognizes the whole recording once more.

On Linux, first press "Download the preview file" in Settings, on the tab "Recording".

- It runs on Windows and Linux.
- You can mix Chinese and English in one sentence.
- It writes Traditional characters, with [almost no Simplified ones](docs/models/whisper-turbo-zhtw-r7.1.md#直接輸出繁體中文) (in Chinese).
- It writes numbers as digits: 「版本三點二」 becomes 3.2.
- You can [correct](docs/en/guide-correction.md) a wrong word. The new text goes back into the window of that dictation.
- To correct a Chinese word, double-click it and [pick one with the same sound](docs/en/guide-correction.md#pick-a-chinese-word-from-a-list) from a list.
- The words that you taught [Microsoft Bopomofo](docs/en/guide-dictation.md#words-from-microsoft-bopomofo) or [Chewing](docs/en/guide-dictation.md#words-from-chewing) can be in this list too. Turn on the switch on the page "Dictionary" first. The words stay on your computer.
  - Microsoft Bopomofo: only on Windows. WhisperNib reads the words itself, or a file that you export.
  - ASUS Smart Input: only on Windows, from a file that you export once.
- Recognition runs on your computer. With a model installed, it needs no network. Your recordings stay on your computer.
- You can also use a [transcription API](docs/en/guide-models.md#api-mode) on the network. Then your recordings go to that server.

## What it looks like

<p align="center"><img src="docs/images/main-window.en.png" alt="The WhisperNib main window: the Status page" width="560"></p>

While you record, the status window comes up at the top of the screen. This small label shows whether the program records or transcribes.

<p align="center"><img src="docs/images/en-round-label.png" alt="The round status window: recording, transcribing, done" width="480"></p>

The picture shows the style "Ring spectrum". The default style is "Bar". You can [change the style and the place](docs/en/guide-dictation.md#status-window).

## Install

### Windows

You need Windows 10 or 11 (64-bit) and a microphone.
We recommend a discrete graphics card. Without one, a sentence can take from a few seconds to tens of seconds.

1. Download the [WhisperNib installer for Windows](https://github.com/iblislin/whisper-nib/releases/download/v0.5.0/WhisperNib-0.5.0-q8_0.msi). It includes a model, the file that turns speech into text.
2. Double-click the file.
3. If Windows says "Windows protected your PC", choose "More info", then "Run anyway". Windows asks because the installer has no digital signature.
4. Press 「安裝」 (Install). The installer is in Chinese. You do not need administrator rights.
5. Open "WhisperNib" from the Start menu.

All other files are on the [page of the newest release](https://github.com/iblislin/whisper-nib/releases/latest). To choose, check or remove a file, see [Install on Windows](docs/en/guide-install.md#windows).

### Linux

You need an x86_64 computer with Ubuntu 22.04, Debian 12, Fedora or a newer version.

1. Download the [WhisperNib AppImage](https://github.com/iblislin/whisper-nib/releases/download/v0.5.0/WhisperNib-0.5.0-x86_64.AppImage).
2. Put the file in a folder that you can write to, for example `~/Applications`.
3. Make the file executable in the Properties of your file manager.
4. Double-click the file.
5. Press "Go to model download" on the page "Status".
6. Press the blue "Download" button and wait. The file is about 0.9 GB.

**On GNOME and KDE**, the desktop can ask you to allow the hotkey and the paste. See [Install on Linux](docs/en/guide-install.md#x11-and-wayland).

## Dictate your first sentence

At the first start, the main window says "Loading the model…". This takes from a few seconds to tens of seconds. When the message goes away, you can start.

1. Open Notepad, or click a place where you can type.
2. Press the **right Ctrl** key. When the status window comes up, the recording has started.
3. Say a sentence, then pause.
4. Wait until the text appears.
5. Say the next sentence. To stop, press the right Ctrl key again.

When you close the main window, the program stays in the tray and waits for the hotkey. On Windows, the tray is at the bottom right of the screen.
To quit, right-click the WhisperNib icon in the tray and choose "Exit".

GNOME on Debian and Fedora does not show this icon by default. See [what to do](docs/en/guide-dictation.md#no-icon-on-gnome).

Nothing happens, or no text appears? See [Troubleshooting](docs/en/guide-troubleshooting.md).

## Find more

| What you want to do | Page |
|---|---|
| Choose an installer, update, or remove the program | [Install and update](docs/en/guide-install.md) |
| Allow the hotkey on a Linux desktop | [X11 and Wayland](docs/en/guide-install.md#x11-and-wayland) |
| Change the hotkey, the recording mode or the microphone | [Dictation](docs/en/guide-dictation.md) |
| Teach the program names and special words | [Dictionary](docs/en/guide-dictation.md#dictionary) |
| Correct a wrong word, or train your own model | [Correction](docs/en/guide-correction.md) |
| Turn a video or a sound file into subtitles | [Transcripts](docs/en/guide-transcripts.md) |
| Change the model, or use the processor, OpenAI or your own server | [Models and API](docs/en/guide-models.md) |
| Find your settings, recordings and logs | [Files](docs/en/guide-install.md#files) |
| Solve or report a problem | [Troubleshooting](docs/en/guide-troubleshooting.md) |
| Upgrade from WhisperWriter zh-TW, the old name | [The old name](docs/en/guide-install.md#the-old-name) |
| Run from source, or help with development | [Development](docs/dev-setup.md) (in Chinese) |

The [Chinese README](README.md) leads to more detailed pages; these are in Chinese only.
The [change log](CHANGELOG.md) (in Chinese) lists the changes in each version.

## Licence and thanks

- The program has the [Apache-2.0](LICENSE) licence. Versions before 0.2.0-rc.8 stay under GPL-3.0, see [`LICENSING.md`](LICENSING.md).
- The models and the third-party parts have their own licences. See [`LICENSING.md`](LICENSING.md) and the [model card](docs/models/whisper-turbo-zhtw-r7.1.md#授權) (in Chinese).
- This project began as a fork of [WhisperWriter](https://github.com/savbell/whisper-writer) by Sav Bell. Thank you! This version contains none of its code, see [`NOTICE`](NOTICE).
