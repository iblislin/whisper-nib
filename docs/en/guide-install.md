<!-- Copyright 2026 Iblis Lin <iblis@apache.org> -->
<!-- SPDX-License-Identifier: Apache-2.0 -->

# Install, update, and find your files

The [README](../../README.en.md#install) has the steps to install. This page has the details.

## Windows

You need Windows 10 or 11 (64-bit) and a microphone.

We recommend a graphics card with Vulkan. Vulkan is an interface that lets programs use the graphics card.

Cards from AMD, NVIDIA and Intel work. Install the newest driver of the vendor.

Without such a card, the program uses the processor. A sentence can then take from a few seconds to tens of seconds.

### Choose a file

The link in the README downloads the first file. All files are on the [page of the newest release](https://github.com/iblislin/whisper-nib/releases/latest).

| File | Contents | For whom |
|---|---|---|
| `WhisperNib-<version>-q8_0.msi` | The program and a model (the model is about 874 MB) | For a first installation. It is ready to use |
| `WhisperNib-<version>-app.msi` | The program only | You want to choose the model, or you use only the API mode |
| `WhisperNib-<version>-q8_0-portable.zip` | The program and a model, without an installer | You do not want to install the program |
| `WhisperNib-<version>-portable.zip` | The program only, without an installer | The same, and you want to choose the model |

- Install one of the two MSI files. The second one replaces the first one and keeps your settings.
- Without a model, download one in Settings › Model options. The API mode needs no model.
- Before you unzip a portable version, right-click the zip and choose "Properties". Tick "Unblock" and press "OK".
- The portable versions cannot update themselves.
- Before you move or delete the folder of a portable version, read [the two switches](guide-troubleshooting.md#the-two-switches-and-the-portable-version).
- Some older releases also have `WhisperWriter-zhTW-<version>-f16.msi`. Now you download the [f16 model](guide-models.md) in the program.

A version with `-rc.N` is a test version. The download page marks it as "Pre-release".

### Update from a very old version

Version 0.3.0-rc.2 and older versions update in two steps.

1. Open the [download page of 0.4.3](https://github.com/iblislin/whisper-nib/releases/tag/v0.4.3).
2. Download `WhisperNib-0.4.3-q8_0.msi` or `WhisperNib-0.4.3-app.msi`.
3. Run the installer.
4. In the program, open Settings › Updates and check for updates.

### Check a file

You can skip this.

1. Get `SHA256SUMS.txt` from the [page of the newest release](https://github.com/iblislin/whisper-nib/releases/latest).
2. Open PowerShell in the folder of the installer.
3. Run `Get-FileHash .\file.msi` with the name of your file.
4. Compare the result with the line in `SHA256SUMS.txt`.

### What you see during the installation

The installer is in Traditional Chinese.

- **The first installation** shows the version and the folder. To get no desktop shortcut, clear the box 「在桌面建立捷徑」. Then press 「安裝」 (Install).
- **A newer version** does not ask again. It adds and removes no desktop shortcut.
- **If WhisperNib is running**, the installer asks you to let it close the program.

The program goes to `%LOCALAPPDATA%\Programs\WhisperNib`. It is only for your Windows account and needs no administrator rights.
The installer does not change the settings of other programs.

### Remove the program

1. Open the Windows Settings.
2. Choose "Apps", then "Installed apps".
3. Find "WhisperNib" and choose "Uninstall".

This also removes the desktop shortcut from the installer. Your settings, recordings, logs, models and transcripts stay.
To delete them too, delete the [folders](#files) yourself.

## Linux

The AppImage is one file that you can run. It needs no installation and no root rights.

You need an x86_64 computer with Ubuntu 22.04, Debian 12, Fedora or newer. Other systems need glibc 2.35 or newer.

The program uses a graphics card with a Vulkan driver. Without one, it uses the processor.

- To make the file executable in a terminal, run `chmod +x WhisperNib-*.AppImage`.
- On a system without FUSE, start it with `./WhisperNib-<version>-x86_64.AppImage --appimage-extract-and-run`.
- To check the file, get `SHA256SUMS-linux.txt` from the [page of the newest release](https://github.com/iblislin/whisper-nib/releases/latest). Put it next to the AppImage. Then run `sha256sum -c SHA256SUMS-linux.txt`.
- The API mode needs no model.

To remove the program, delete these files:

- The AppImage.
- The folder `~/.config/WhisperNib-AppImage`.
- If you set up a hotkey on Wayland: `~/.local/share/applications/io.github.iblislin.whispernib.desktop`.

An installation from source keeps its data in another place. The AppImage does not touch it. Only one of the two can run at a time.

### CUDA

On NVIDIA cards the AppImage uses Vulkan. It does not need CUDA.

If you must have CUDA, build whisper.cpp with CUDA yourself and use an [installation from source](../dev-setup.md) (in Chinese).

### X11 and Wayland

A Linux desktop session uses X11 or Wayland. In an X11 session, everything works without setup.

If your desktop offers X11, choose it on the sign-in screen. On Ubuntu 22.04 and 24.04, the name is "Ubuntu on Xorg".

On Wayland, it depends on the desktop.

#### KDE Plasma

The default hotkey works in every program. KDE asks before the first paste:

1. Tick "Always allow apps claiming to be xdotool".
2. Choose "Allow".

KDE does not ask again. After each paste, your earlier clipboard content comes back.

#### GNOME 48 and later

Open Settings › Recording options › Wayland. First set up the hotkey:

1. Press "Set up" next to "Recording hotkey".
2. Choose "Add" in the window "Add Keyboard Shortcuts".

Then set up the paste:

1. Press "Set up" next to "Paste into other programs".
2. Turn on "Allow Remote Interaction" in the window "Remote Desktop".
3. Keep "Remember This Selection" ticked, then choose "Share".

Before this setup, there are two limits:

- The hotkey works only while a program that uses X11 is in front.
- The text stays on the clipboard. Press Ctrl+V to paste it.

GNOME does not report when you let go of the right Ctrl key alone. In the mode "Hold", press once to start and once more to stop.

#### Sway and Hyprland

The paste works without setup. The hotkey needs one line in the configuration of the desktop:

1. Open Settings › Recording options › Wayland.
2. On Hyprland, press "Set up".
3. Copy the line that you see into the configuration of your desktop.

#### Other desktops

We did not test other desktops. If the hotkey does not work, bind this command to a key in the settings of your desktop:

```sh
/home/you/Applications/WhisperNib-VERSION-x86_64.AppImage --record toggle
```

- Write the full path of your AppImage. The file name alone does not work.
- Sometimes Settings › Recording options › Wayland shows this line. Then press "Copy" beside it.
- An update from the program keeps the file name, so the command stays the same.

Each call starts or stops a recording.

GNOME and KDE cannot use F13, the key that many foot pedals send. Use F14 to F18.

All test results are in [`linux-appimage.md`](../linux-appimage.md#wayland-什麼能用什麼不能用) (in Chinese).

## Update

The Windows installation and the AppImage can update themselves. A portable version and an installation from source cannot. Download the new version yourself then.

To update:

1. Open Settings › Updates.
2. Press "Check for updates".
3. If there is a new version, press "Download and update".
4. Read the size of the download and confirm.

You can work during the download. Then the program closes, installs the new version and opens again. This takes about half a minute.

- If you are recording or have changes that are not applied, the program waits for you.
- Your settings and models stay.
- The program checks the disk space and the file before it installs.
- If the update fails, the installed version stays. The page "Updates" shows the reason and "Retry".
- The AppImage replaces its own file and keeps the file name. If the new version does not start, the old one comes back.
- The AppImage cannot update itself in a folder that you cannot write to. It then shows a link to the download page.

The program checks for a new version shortly after it starts, then once a day. It only tells you. **It downloads nothing before you confirm.**

"Auto check" turns this off. "Channel" sets which versions you get:

| Channel | What you get |
|---|---|
| `stable` (default) | Final versions only |
| `beta` | Final versions and test versions |

Checks and downloads use GitHub. With a local model, the program uses the network only for updates and models.

## Files

Your settings, recordings, transcripts and logs are on your computer.

- With a local model, the program does not upload them.
- **In the [API mode](guide-models.md#api-mode), the recordings of your dictations go to the server that you set.** Some text goes with them.

| System | Settings, recordings, logs | Models | Transcripts |
|---|---|---|---|
| Windows | `%APPDATA%\WhisperNib` | `%LOCALAPPDATA%\WhisperNib\models` (0.7 to 1.6 GB) | `%LOCALAPPDATA%\WhisperNib\transcripts` |
| AppImage | `~/.config/WhisperNib-AppImage` | `models` in the same folder | `transcripts` in the same folder |

The page "Diagnostics" shows the folders in use. "Open log folder" in the tray menu opens `logs`.

| Name | Contents | Your words in it? |
|---|---|---|
| `config.yaml` | Your settings | Your dictionary |
| `recordings` | The newest recordings, their text, and your labels | **Yes** |
| `transcripts` | The text of your [transcripts](guide-transcripts.md) | **Yes** |
| `personal-dictionary.json` | The words that you added or excluded by hand | **Yes**. It is private, like `config.yaml` |
| `whispernib.log` | What the program did, also the steps of an update (Windows only). It keeps three files of about 2 MB | **Possibly**, see below |
| `logs\whisper-server.log` | The engine: graphics card, settings, times. It keeps six files of about 2 MB | No |
| `logs\msiexec-update.log` | The steps of Windows Installer in an update | No |

You can edit `config.yaml` in Notepad. Save it as UTF-8 and start the program again.

If Settings › Misc › "Print to terminal" is on, `whispernib.log` contains the text that you dictate.
It is off in a new installation. In an older one it can be on, and old text can still be in the file.

The AppImage writes the same lines to the terminal or to the log of the session (`journalctl --user`).

`whispernib.log` and its older files are beside `config.yaml`, not in `logs`. They can contain what you dictated.

**Look into a file before you give it to somebody.**

### How many recordings the program keeps

You find these settings in Settings › Correction:

- **Save recordings**: how many of the newest recordings stay. The installed program keeps 500. With 0 it keeps none, and the page "Correction" is empty.
  - Above this number, the program deletes only the sound. The text stays in the list.
- **Keep all**: the program deletes no recording.
- **Recording quality**: "Original quality" (default) needs about 145 to 190 MB per hour. "Small files" needs about 115 MB.
- **Recordings folder**: where the recordings go.

Both qualities give the same accuracy. A change does not convert old recordings.

Labelled recordings are also in `recordings\labeled`. The limit does not delete them.

"Log folder" is in Settings › Misc.

After you change the recordings folder or the log folder, restart the program.
The program does not move old recordings. Move them to the new recordings folder yourself.

## The old name

Before version 0.2.2, WhisperNib was called WhisperWriter zh-TW. **You do not have to do anything to upgrade.**

- The new version replaces the old one.
- Your data stays in the old folders `%APPDATA%\WhisperWriter` and `%LOCALAPPDATA%\WhisperWriter`. Read these names where this page says `WhisperNib`.
- Old shortcuts still work. A small program, `WhisperWriter.exe`, stays in the old folder `Programs\WhisperWriter-zhTW` for them.
- Internal names did not change: the configuration keys and `WHISPERWRITER_*`.
- The log `whisperwriter.log` is now `whispernib.log`. The program renames the old files at its first start.
  - The older lines are in `whispernib.log.1`, `.2` and so on. A higher number is older.
  - There can be more than three files at first. The program deletes the extra ones when the log is next full.
  - If another program has the old file open, the log keeps its old name until the next start.
- If you run from source: 0.6.0 removed the two commands of the old name. Write `python -m whispernib` or `bin/whispernib`.

You may want to do two things:

- Add the new path `%LOCALAPPDATA%\Programs\WhisperNib` to the exceptions of your antivirus program or firewall.
- Pin "WhisperNib" to the taskbar again. An old pin works, but shows a second button.
