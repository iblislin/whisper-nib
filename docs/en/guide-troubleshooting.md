<!-- Copyright 2026 Iblis Lin <iblis@apache.org> -->
<!-- SPDX-License-Identifier: Apache-2.0 -->

# Troubleshooting

## Installation and start

### "Windows protected your PC"

Choose "More info", then "Run anyway". Windows asks because the installer has no digital signature.

### The program is gone after I closed the window

It is still in the tray. If you do not see the icon, press the ^ arrow at the right of the taskbar.

Click the icon to open the window. To quit, right-click the icon and choose "Exit".

### "Failed to start embedded python interpreter"

After a restart of Windows, the program does not open and shows this message. An earlier update left an old file.

Install the current version again. Your settings stay.

Does the program say "WhisperNib will not start after the next restart"?

- Press "Repair now".
- If there is no such button, restart Windows first. Then install the version again.

### The program fails while it loads the model

If the graphics card fails at this moment, the program does not change to the processor. Do it yourself:

1. Open Settings › Model options.
2. Set "Device" to "CPU".
3. Press "Apply". The program loads the model again.

If the program does not open, change the configuration file:

1. Quit WhisperNib.
2. Open `config.yaml` in Notepad. See [Files](guide-install.md#files) for its folder.
3. Find `whispercpp:` under `model_options`.
4. Set `device` there to `cpu`, and save the file.
5. Open WhisperNib.

Please [report the problem](#report-a-problem).

## Hotkey

### Nothing happens when I press the hotkey

1. Look at "Listening" on the page "Status". It must show the key that you press.
2. If the page says "Loading the model…" or "Reloading the engine…", wait until it is done.
3. Speak for longer. The program drops very short recordings, see ["Min duration"](guide-dictation.md#recording-modes).
4. Check the [microphone](guide-dictation.md#recording).

- Does it fail in one program only? See [below](#the-hotkey-does-not-work-in-one-program-windows).
- Do you use Linux with Wayland? See [X11 and Wayland](guide-install.md#x11-and-wayland).

The hotkeys for recording and for the correction window must be different. The settings show a repeated one in red.

### Win+Q opens the Windows search

Press Ctrl+Alt+Q. To use Win+Q, see [Correction](guide-correction.md#winq-and-the-windows-search).

### The hotkey does not work in one program (Windows)

You can see the notification "The hotkey does not work in LegacyApp.exe".

That program runs as administrator, and WhisperNib does not. Windows does not give the keys to a program with fewer rights.
In other windows, the hotkey works as before.

First try to start that program without administrator rights. If this is not possible, there are two switches.

They are in Settings › Misc, below "Compatibility". Both need administrator rights.

| Switch | When Windows asks | Who can use it |
|---|---|---|
| Run as administrator | At each start | Who has the password of an administrator |
| Start at logon with highest privileges (no prompt) | Only when you turn the switch on or off | An account that is an administrator |

**The cost**: WhisperNib, and each program that it starts, then has the rights of the whole computer.
On a computer of your company, ask the IT department first. It may say no.

Know this about "Run as administrator":

- It works after "Restart now".
- If you are not an administrator, WhisperNib runs as the administrator account. It then uses the settings and folders of that account.
- You cannot drag files from Explorer into WhisperNib.
- To go back, turn the switch off and restart WhisperNib.
- To try it once, right-click WhisperNib in the Start menu. Choose "More", then "Run as administrator".

**The second switch has a risk**: malware on this computer could use it to get administrator rights. Turn it on only when you need it.

The second switch makes a task in the Windows Task Scheduler. If WhisperNib is also in your Startup folder, remove it there.

A task that you make yourself has the same risk: malware on this computer could use it to get administrator rights.
Make it only when you need it.

To make the task yourself:

1. Open "Task Scheduler" from the Start menu.
2. Choose "Create Task…", not "Create Basic Task".
3. On the tab "General", type the name `WhisperNib`.
4. Choose "Run only when user is logged on", and tick "Run with highest privileges".
5. On the tab "Triggers", press "New…". Choose "At log on" and your own account, then press "OK".
6. On the tab "Actions", press "New…". Choose "Start a program".
7. Choose `%LOCALAPPDATA%\Programs\WhisperNib\WhisperNib.exe` with "Browse", then press "OK".
8. On a laptop, open "Conditions". Clear "Start the task only if the computer is on AC power".
9. On the tab "Settings", clear "Stop the task if it runs longer than". Otherwise Windows stops it after 3 days.
10. Press "OK".

#### The two switches and the portable version

Both switches keep the full path of `WhisperNib.exe`.
If you move or delete the folder, they stay and point to nothing.

The portable version cannot turn on the logon switch. It can turn off one that is on.

Before you move or delete the folder:

1. Turn both switches off in Settings › Misc, below "Compatibility".
2. Right-click the icon in the system tray and choose "Exit".
3. Move or delete the folder.

In the new folder, turn on again the switch that you need.

If the folder is already gone, open any WhisperNib and go to the same place:

1. If the logon switch is on, turn it off.
2. If a message names an old path, press "Remove" in it.

There is no message while the old folder is still there. Open the WhisperNib in it and turn the switch off.

If you have no WhisperNib to open, remove the logon task like this:

1. Search for "Command Prompt" in the Start menu.
2. Right-click it and choose "Run as administrator".
3. Type the line below and press Enter.
4. Answer `Y` to the question.

```bat
schtasks /delete /tn "WhisperNib at logon (%USERNAME%)"
```

Windows may ask for the account of another administrator when you open the Command Prompt.
Then type your own Windows user name in place of `%USERNAME%`.

Then remove the administrator setting:

1. Press Win+R, type `regedit`, and press "OK".
2. If Windows asks for permission, answer "Yes".
3. Empty the address bar. It already holds the word "Computer".
4. Paste the path below into it and press Enter.
5. On the right, find the old path of `WhisperNib.exe`. If the path is cut off, make the "Name" column wider.
6. If its data is `~ RUNASADMIN`, right-click it, choose "Delete", and answer "Yes".
7. If the data has other words too, right-click it, choose "Modify", and remove only `RUNASADMIN`.

```
HKEY_CURRENT_USER\Software\Microsoft\Windows NT\CurrentVersion\AppCompatFlags\Layers
```

A wrong change in the registry can break programs. Change only this one value.

A signed version with the Windows right uiAccess would not need administrator rights. It worked in a test with keys sent by a program.
It is **not released yet**, see [#159](https://github.com/iblislin/whisper-nib/issues/159).

## Text

### The text does not go into a game or a program

Some programs miss very short key presses.

1. Open Settings › Misc, below "Compatibility".
2. Raise "Paste key hold time" from 50 to 80 or 100 ms.
3. If this does not help, open Settings › Post processing. Set "Input method" to `pynput`.
4. Press "Apply and restart". If that button is not there, press "Apply".

Some games take no keys from other programs. Press Ctrl+V yourself.

### There are Simplified characters in the text

1. Set "Language" in Settings › Model options to 「中文（zh）」.
2. Set "OpenCC config" in Settings › Post processing to `s2tw`.

### The same word is always wrong

Add it to the [dictionary](guide-dictation.md#dictionary).

## Graphics card

### "The GPU failed; switched to the CPU (slower)"

The program did the last dictation again on the processor. It uses the processor until you start it again.
If this happens often, set "Device" in Settings › Model options to "CPU".

If the processor also fails, you see "Transcription failed". Please [report the problem](#report-a-problem).

### The text is garbage

1. Note which model file you use: q8_0, q6_k or f16.
2. Set the environment variable `GGML_VK_DISABLE_INTEGER_DOT_PRODUCT=1`. Then start the program again.
3. [Report the problem](#report-a-problem).

On Intel graphics, the program turns "Flash attention" off by itself.

## Update

### The update fails

The installed version stays. The page "Updates" shows the reason.

These two files have the steps:

- [`whispernib.log`](guide-install.md#files): the steps of the program, in the lines with `updater:`.
- `logs\msiexec-update.log`: the steps of Windows Installer.

### "Check for updates" is grey

You use a portable version or run from source. These cannot update themselves. Download the [new version](https://github.com/iblislin/whisper-nib/releases/latest).

## Report a problem

Open an issue on [GitHub](https://github.com/iblislin/whisper-nib/issues). You can write in English. Please say:

- When it happened.
- What you did.
- What you saw, for example the words of a notification.

Please add:

1. The text from "Copy diagnostics" on the page "Diagnostics".
2. The files in the folder `logs`. "Open log folder" in the tray menu opens it.

**Look into each file before you add it.** Everybody can read an issue.
`whispernib.log` can contain what you dictated, so you normally do not add it. See [Files](guide-install.md#files).
