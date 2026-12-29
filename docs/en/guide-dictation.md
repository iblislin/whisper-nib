<!-- Copyright 2026 Iblis Lin <iblis@apache.org> -->
<!-- SPDX-License-Identifier: Apache-2.0 -->

# Dictation: the window, recording, and your words

The program listens for the hotkey as soon as it starts. There is no Start or Pause button.

## Main window

![The page "Status" of the main window](../images/en-status.png)

| Page | What it shows |
|---|---|
| Status | The hotkey, the model, the time of the last transcription, the memory in use, and one year of activity |
| Correction | The recent dictations, and the place to [correct them](guide-correction.md) |
| Dictionary | [Your words and replacements](#dictionary) |
| Transcripts | [Subtitles](guide-transcripts.md) from video and sound files |
| Diagnostics | Where each setting comes from, the folders, and the recent errors. In developer mode also a [counter of repaints](../debug-trace.md#計算重繪次數) (in Chinese) |
| About | The version and the licences |

The settings are below the heading "Settings".

- "Apply" saves your changes. "OK" saves them and closes the window. "Revert" drops them.
- Most changes work at once after that.
- When you change a setting with the mark "Restart required", the button "Apply and restart" appears at the bottom. It saves all changes, then restarts.
- For changes that are applied already, the button says "Restart now".
- If you close the window with changes that are not applied, the program asks what to do.
- "Interface language" is in Settings › Misc.

## Tray

**The program does not end when you close the window.** It stays in the tray.

- Click the icon to open the window.
- Right-click the icon for the menu. It has "Correct recent dictation", "Transcripts", "Open log folder" and "Check for updates".
- Choose "Exit" to stop the program.

A red icon means that the program records. A darker blue icon with a turned nib means that it transcribes.

The main window opens by itself only at the first start. Later, a notification tells you that the program is in the tray.

### No icon on GNOME

GNOME on Debian and Fedora does not show tray icons by default. Ubuntu shows them.

- **To open the window**, open WhisperNib again.
- **To get the icon and "Exit"**, install and turn on the GNOME extension AppIndicator. The package is `gnome-shell-extension-appindicator`.

## Recording

![The page "Recording options"](../images/en-recording.png)

To change the hotkey:

1. Open Settings › Recording options.
2. Press "Record" below "Activation key".
3. Press the key or the keys that you want, then let go.
4. Press "Apply".

You can have more than one hotkey. A single key works too, for example the right Ctrl key or F13 of a foot pedal. GNOME and KDE on Linux [cannot use F13](guide-install.md#other-desktops).

"Sound device" sets the microphone. The program finds a USB microphone again after you unplug it and plug it in again. If it is missing, the program uses the system default.

### Recording modes

| Mode | Start | Stop |
|---|---|---|
| Continuous (default) | Press | Press again. Each pause sends one sentence |
| Auto stop | Press | Pause |
| Toggle | Press | Press again |
| Hold | Hold the key | Let go |

- **Silence duration**: how long a pause must be. It is for "Continuous" and "Auto stop".
- **Min duration**: the program drops shorter recordings. A short press by mistake types nothing.
- **Use previous text as context (previous segment)**: the model sees the text before. The words are then more consistent. If a mistake repeats, turn it off.

## Status window

The status window is a small label at the top of the screen. It shows recording, transcribing or an error.

The mouse and the keyboard go through it. "Show status window" turns it on and off.

"Status window style" has four styles:

| Style | What it looks like |
|---|---|
| Bar (default) | The word REC and a waveform |
| Ring spectrum | The sound as bars around the logo |
| Round ripples | A ripple at each stressed syllable |
| Wavy ripples | Ripples that get wavier when you speak louder |

"Status window position" moves the label to another edge of the screen.

"Size" makes it smaller or larger, from 70% to 200%. The text box and the messages change with it.

### A place of your own

1. Set "Status window position" to "Custom".
2. Press "Adjust the position". The settings window goes away, and a sample label shows.
3. Drag the label to the place that you want.
4. Press "Done".
5. Press "Apply".

- The label snaps near an edge or a middle line of the screen. Hold Alt to stop this.
- Drag the left or right side of the text box to change its width.
- The "Size" slider in the toolbar changes the size of the label.
- "Restore default" brings back the default place, width and size.

| Key | What it does |
|---|---|
| Arrow keys | Move by 1 px |
| Shift and arrow keys | Move by 10 px |
| Ctrl and Left or Right | Make the text box narrower or wider by 1% |
| Tab | Go to the "Size" slider, then use the arrow keys |
| Enter | Done |
| Esc | Cancel |

All screens use the same place. A Wayland desktop without XWayland cannot use "Custom".

### The text box

In the mode "Continuous", a box next to the label shows what you said so far. A small turning nib means that the program still transcribes.

If the box is too wide, change "Preview box width". It is 20% to 100% of the screen width, 100% by default.

![The status window and the text box in the mode "Continuous"](../images/en-continuous.png)

### Live preview

"Live Whisper preview while recording" is on by default. The box then shows text while you speak.
The text that the program pastes still comes from the full transcription.

The preview needs:

- A graphics card.
- The q8_0 or q6_k model of r7.1, or the q8_0 model of r6.
- If you downloaded only the f16 model, set "Model precision with the live preview" to f16.
- A preview file of 47.2 MB. The installer with the q8_0 model includes it.

If something is missing, a message below the switch tells you what to do. If the preview file is missing, press "Download the preview file".

The q6_k model needs the newer preview file. If you have only the old one, press the same button.

Dictation works without the preview.

## Dictionary

The model often gets names and special words wrong. There are two ways to help:

| Way | When to use it |
|---|---|
| Tell the model the word | The word comes out wrong in different ways |
| Replacements | The word comes out wrong in the same way each time |

The program saves each change on this page at once. "Undo" takes it back.

To tell the model a word:

1. Open the page "Dictionary", then "My words".
2. Type the word in "Search or add a word" and press "Add".
3. Turn on the "Model" switch of the word.

The same box finds words:

- While you type, the list shows only the words that match.
- A word that is there already is marked.
- A word that you excluded comes back with "Include again".

- Words that you use often come into the list by themselves.
- The bar at the top shows how much room the words take. The model takes at most 223 tokens. With the local model, the words and the initial prompt share them, and the words go first.
- One Chinese character needs 1 to 2 tokens. One English word needs 1 to 4.
- If there is no more room, turn off words that you seldom use.

These words are also in the [candidate list](guide-correction.md#pick-a-chinese-word-from-a-list), with the numbers 0, 2 and 3, and sometimes 1.
The "Model" switch does not have to be on for this.

To replace a word, open "Replacements". Fill in the columns "Wrong" and "Right".

- Add only mistakes that you saw. A guessed rule also changes text that is right.
- A Latin word must match as a whole, with the same capitals.
- "Loose match" ignores capitals and spaces. It does not work for Chinese.

All rules are in [`replacements-dsl.md`](../replacements-dsl.md).

### Words from Chewing

Do you use the input method Chewing? The words that you taught it can be in the
[candidate list](guide-correction.md#pick-a-chinese-word-from-a-list) too.

1. Open the page "Dictionary", then "My words".
2. Turn on "Also offer the words I taught Chewing".

The line under the switch says how many words can be offered.

- They are only for the candidate list. The model is not told these words.
- A word must have two to four Chinese characters.
- WhisperNib only reads Chewing's dictionary. It changes nothing there.
- The words are sent nowhere. They are not in the log or in an exported settings file.
- While the switch is off, that dictionary is not opened. It is off at first.
- Without a dictionary of Chewing on the computer, the switch is not there.
- Chewing must be version 0.8.5 or later.

### Words from Microsoft Bopomofo

Do you use Microsoft Bopomofo (微軟注音)? The words that you taught it can be in the
[candidate list](guide-correction.md) too.

This is for Windows only. There are two ways, and one of them is enough.

Do you use ASUS Smart Input (華碩智慧輸入法)? See [how to export from it](#export-from-asus-smart-input).

#### Read them directly

1. Open the page "Dictionary", then "My words".
2. Turn on "Read the words from Microsoft Bopomofo directly".

The line under the switch says how many words can be offered.

- WhisperNib only reads the file in which Microsoft Bopomofo keeps these words. It does not change it.
- The words are sent nowhere. They are not in the log or in an exported settings file.
- While the switch is off, that file is not opened. It is off at first.
- A word that you teach now can be offered after about 10 seconds.
- The new Microsoft Bopomofo takes longer to save a word that you taught by typing. Open its tool for user phrases once ([the export](#export-them-to-a-file), steps 1 to 5) and close it. Then the word is found here.
- Nothing is read during a recording or a recognition, or while that tool is open. The words that were read before can still be offered.
- Nothing is read while WhisperNib runs under another Windows account than the one that is signed in.
- A word must have two to four Chinese characters. A word with a shortcut key cannot be used.
- They are only for the candidate list. The model is not told these words.

**Microsoft does not provide or endorse this.** The format of the file is not public, so a Windows update can make it unreadable. Then use the export.

It was tried on Windows 11 (26H2) and Windows Server 2022. We have not tried Windows 10.

#### Export them to a file

Export them from Microsoft Bopomofo:

1. Press `Win`+`R`.
2. Type `ms-settings:regionlanguage-bpmfime` and press Enter.
3. Make sure that the title is Microsoft Bopomofo (微軟注音).
4. Open the page for learning (學習).
5. Open the tool for user phrases (開啟使用者造詞工具).
6. In the menu of the new window, click File (檔案), then Export (匯出).
7. Choose the folder Documents, type a name, and save the file.

Then choose the file in WhisperNib:

1. Open the page "Dictionary", then "My words".
2. Turn on "Also offer the words I taught Microsoft Bopomofo or ASUS Smart Input".
3. Choose the file that you exported.

The line under the switch says how many words can be offered.

- After you teach new words, export again. Use the same file name, and WhisperNib updates the words by itself.
- To use another file, click "Browse" at the right.
- While the switch is off, the file is not opened. WhisperNib remembers which one you chose.
- When the file is not found, the line gives its name in red. Click "Browse" and choose it again.
- They are only for the candidate list. The model is not told these words.
- A word must have two to four Chinese characters. A word with a shortcut key cannot be used.
- The sound of a word is the one in the file.
- WhisperNib only reads the file that you choose. It does not change it.
- The words are sent nowhere. They are not in the log or in an exported settings file.

The export was tried on Windows Server 2022 and Windows 11 (26H2), in Chinese. **We have not tried Windows 10.**

- The tool for user phrases can be missing there.
- The form of the file can be different. The page then says that it does not know the file, or some lines.
- Words that were learned only by typing are possibly not exported.

If you see this, [tell us](https://github.com/iblislin/whisper-nib/issues) what is on the screen.
Do not attach the exported file. It has your words in it.

#### Export from ASUS Smart Input

Export the words from ASUS Smart Input (華碩智慧輸入法):

1. Open the settings of ASUS Smart Input.
2. Open the page of your own words (個人詞庫).
3. Click Export (匯出).
4. Save the file.

Then choose the file in WhisperNib:

1. Open the page "Dictionary", then "My words".
2. Turn on "Also offer the words I taught Microsoft Bopomofo or ASUS Smart Input".
3. Choose the file that you saved.

- The export holds only the words that you added by hand.
- Words that it learned from your typing are not in it.
- WhisperNib takes only the Chinese words. It does not take text shortcuts or English words.
- A word must have two to four Chinese characters.
- After you add new words, export again with the same file name.
- You can choose one file only: from Microsoft Bopomofo or from ASUS.
- It was tried with version 1.1.13.0 on Windows 11 only.

## Post processing

Settings › Post processing changes the text before the paste.

**Input method**: `clipboard` (default) pastes the text at once. `pynput` types it key by key.

On Linux there are also `ydotool` and `dotool`. They type it too, also on Wayland. You can choose one after you install the tool.

**Text adjustments**:

| Switch | What it does |
|---|---|
| Remove trailing period | Drops the full stop at the end |
| Add trailing space | Ends the text with a space |
| Collapse punctuation | Keeps only the last of several marks in a row |
| Exclamation to period | `！` becomes `。`, also one that you meant |
| Full-width comma | `,` next to Chinese becomes `，` |
| Numbers as digits | `五分鐘` becomes `5分鐘`; `一個` stays |
| CJK–Latin spacing | `固定式IP` becomes `固定式 IP`; `5分鐘` becomes `5 分鐘`; `10%以上` becomes `10% 以上`; `看#420` becomes `看 #420` |
| Remove capitalization | Writes all letters in lower case |

**OpenCC config** converts between Simplified and Traditional characters:

| Choice | What it does |
|---|---|
| `s2tw` (default of the installed program) | To Traditional, characters only |
| `s2twp` | To Traditional, also with Taiwan wording: `程序` becomes `程式` |
| `tw2s`, `tw2sp` | To Simplified |
| `off` | No conversion |

`s2twp` also changes words such as 「文件」. To keep a word, add it to "OpenCC keep".
The installed program already keeps six: 文件, 參數, 函數, 權限, 類型 and 設備.

"OpenCC keep" lists words that must not change. Both settings work only for Chinese, Cantonese and auto-detect.

**Initial prompt** (in Settings › Model options) is a text that the model reads right before each recording. Write one sentence in the style you want, or leave it empty.

It works at the start of a recording. Put names and terms in the dictionary, which works for the whole recording. The live preview does not use it.

In `config.yaml`, the words, the replacements and the hotkeys are YAML lists, with one `- item` per line.
