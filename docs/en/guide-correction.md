<!-- Copyright 2026 Iblis Lin <iblis@apache.org> -->
<!-- SPDX-License-Identifier: Apache-2.0 -->

# Correction, and your own model

You can correct a wrong word in WhisperNib. The program pastes the right text and remembers the correction.

## Correct the last dictation

1. Press **Win+Q**. The correction window opens with the last dictation.
2. Change the text in the lower box.
3. Press **Shift+Enter** to replace the text that was pasted.

- Does Win+Q open the Windows search? Press **Ctrl+Alt+Q**, and see [below](#winq-and-the-windows-search).
- You can also choose "Correct recent dictation" in the tray menu. The AppImage has no hotkey for this window.
- After you move the cursor, the program cannot replace the text. It pastes the new text, and you delete the old text yourself.
- A click on the taskbar or on the correction window does not count as a move, and Alt+Tab does not. A click on another window does. With a touch screen, use Win+Q.
- On Windows, "Find the pasted text and replace it" in Settings › Correction also works after you move the cursor.
  - It works only in WordPad, Word, Chrome, Edge and the older Notepad. The new Notepad of Windows 11 does not work yet.
  - "Input method" must be `clipboard`, the default of the installed program.

To correct an older dictation, select it in the list, change the text and press Enter. The text goes into the window of that dictation.

Sometimes the program pastes nothing:

- The window is closed, or it does not come to the front.
- The dictation is from before the last start of WhisperNib. This is also true for the last dictation.
- On Linux with Wayland, the program possibly does not know the window.

Then the text is on the clipboard, and the program tells you. Press Ctrl+V where you want the text.

## Pick a Chinese word from a list

A wrong Chinese word often has the same sound as the right one. You can pick the right one from a list.

1. Double-click the wrong word in the text box. The list opens.
2. Press the number of the right word, or click it.

![The correction window: 在 was double-clicked, and the first word in the list is 再, which has the same sound](../images/en-candidates.png)

- The list is for words with the same sound. If the right word has another sound, you usually have to type it.
- If you do not want the list, type. The list closes.
- If two or more characters are wrong, drag over them first.
- Ctrl+Z brings the old word back.
- With a Zhuyin input method, press Alt and the number.

The text beside a word says where it comes from:

| Text | What it means |
|---|---|
| corrected before | You changed the same text to this word before |
| my word | A word from your [dictionary](guide-dictation.md#dictionary) with the same sound as the wrong text |
| same sound, near sound | A word from the general dictionary with the same sound, or almost the same sound |
| run together | Two characters that sound like one when somebody speaks fast |

The places are fixed:

| Number | What is there |
|---|---|
| 0 | The best one of your own words |
| 1 | The best word from the general dictionary |
| 2 and 3 | More of your own words. If you have none, words from the general dictionary |
| 4 to 9 | More words from the general dictionary |

- If one of your own words is also the best word from the general dictionary, it is word 1.
- **Enter** picks word 1. If "corrected before" is beside word 0, Enter usually picks word 0.
- **Your own words** replace the whole name. Example: the dictionary has 沐嵐坊, and the text says 木藍房.
  - Double-click 木 and press 0. All three characters change.
  - After a double click, the name must have two to four Chinese characters. For a longer name, drag over all the characters first.
  - The better the sound fits, the earlier the word comes. If two words fit equally, a word that you corrected before comes first. Then come the words of your dictionary, then the words that you taught an input method.
  - A word that you excluded is never there.
  - The words that you taught the input method Chewing can be used too. Turn on the
    [switch](guide-dictation.md#words-from-chewing) on the page "Dictionary".
  - The words that you taught Microsoft Bopomofo can be used on Windows. Their
    [switch](guide-dictation.md#words-from-microsoft-bopomofo) is on the same page.
- **If none of your own words has the sound**, there is usually no 0. Sometimes 0 is a word with a close sound, as ㄓ and ㄔ are. Example: 卡出 is selected, and 0 is 卡住.
  - It is there only when the selected text is no word and this word fits the sentence clearly better.
  - When the selected text is no word, up to three more of these words can stand last on the first page.

If there are many words, the list has pages, with at most 27 words. "1/3" in the corner means page 1 of 3. To turn a page:

- Press PageDown for the next page and PageUp for the page before. The Right and Left arrow keys do the same.
- Turn the mouse wheel over the list.
- Click the arrows in the list.

The numbers begin at 1 on each page. 0 is the same word on each page.

While the list has pages, Right and Left do not move the cursor. Press Esc first to close the list.

A number that is not in the list closes the list.

The list never changes your text by itself.

## Keys

| Key | What it does |
|---|---|
| Enter | Pastes the corrected text. The old text stays |
| Shift+Enter | With a change: confirms the text and replaces the last paste. Without a change: only stores the label and pastes nothing |
| Alt+Up, Alt+Down | Goes to the previous or the next dictation |
| Esc | Closes the window |
| Ctrl+0 | Goes back to the default size (Windows) |

A correction that was already pasted counts as no change. To paste it again, press Enter.
A correction that you only stored as a label, and that was not pasted yet, counts as a change.

The program pastes all segments of a recording in the mode "Continuous" at one time. Thus it also sends them together:

| Key | What it does on a segment of a continuous recording |
|---|---|
| Enter, double click | Pastes the whole recording. The old text stays |
| Shift+Enter | Replaces the whole recording and confirms the selected segment |
| Right-click, "Paste this segment only" | Pastes the selected segment |

Correct all the segments first, then press the key one time. Each segment that you changed becomes a label.

- If no segment was changed, Shift+Enter only labels the selected segment and pastes nothing.
- A segment with the label "No speech in this segment" is not sent. This counts as a change.
- If the text has more than 1000 characters, or if a segment is missing, the program pastes the corrected text beside the old text. It deletes nothing, and it tells you so.
- With "Find the pasted text and replace it", there is no limit for the length in the programs where it works.

On Windows you can change the size of the window. The program remembers its size and place.

## The page "Correction"

![The page "Correction": statistics, list, and marked changes](../images/en-correction.png)

This page shows the same content as the correction window. The difference: the page only stores a label and pastes nothing.
A label is the right text of a recording.

From top to bottom:

1. "Floating window" opens the correction window. The two buttons beside it are for [your own model](#train-your-own-model).
2. The numbers count the labelled, corrected and exactly right dictations, and the minutes of sound.
3. In the bar, blue means corrected and green means exactly right.
4. The switch "Only entries without a label". The number at the right is how many have no label.
5. The list has the recent dictations.
6. The upper box has the recognised text. Red marks what you changed.
7. The lower box has your text. Green marks what is new.
8. The waveform plays the recording.

To label only what has no label:

1. Switch on "Only entries without a label".
2. Correct the text and press Enter. If nothing is wrong, click "Label".
3. The row leaves the list, and the one above it is selected. When nothing is left above, it goes down.

A continuous recording is shown whole while one of its parts has no label.

"No speech in this segment" and "Exclude from training" count as labels.
Weak evidence (Enter without a change) does not.
The row that you are editing does not leave by itself.

The correction window has no such switch. The switch is off each time the program starts.

"Entries in the list" sets how many dictations you see: 100 by default, from 10 to 10000.
A dictation older than the [saved recordings](guide-install.md#how-many-recordings-the-program-keeps) has only its text.

A blue line joins the parts of one recording in the mode "Continuous". Correct each part for its own sound.
If a word is cut between two parts, correct both parts.

The selected dictation can leave the list by itself. Then select one before you press Enter.

Right-click a dictation for more:

| Choice | What it does |
|---|---|
| No speech in this segment | The right text is empty, for example when there was only noise |
| Exclude from training | The dictation stays in the list, but does not become a label. "Use for training" brings it back |
| Delete the audio and text of this record | Deletes the sound and all its text. **You cannot undo this** |

A deletion can be cut short, for example when the program is killed or another program holds a file. The program finishes it at its next start.
A record that you changed or labelled after that stays.

The deletion does not change `whispernib.log` and its older files. They [can still contain the text](guide-install.md#files).

Labels stay in the recordings folder on your computer. Enter without a change is weak evidence, so the program stores it apart.

## Recordings without text

Two kinds of recordings have no text. The list shows a clock icon for both:

| The list says | Why |
|---|---|
| not transcribed yet | The program ended while it still transcribed |
| could not be transcribed | It failed, for example because the server did not answer. Or you pressed the hotkey twice to give up on a slow server |

To add the text:

1. Select the dictation.
2. Press "Transcribe".

- The text only shows in the list. The program does not paste it.
- A dictation that you transcribed this way stays in the list until the program ends.
- Enter pastes into the window of that dictation, as for any [older dictation](#correct-the-last-dictation).
- If you open the window with Win+Q, the newest one goes into the window that you just used. If that was a window of WhisperNib, it goes into the window of that dictation.
- The program transcribes one at a time. While you dictate, it waits.
- When it has started, a new dictation waits for it. With a very slow server, it lets the new dictation go first.
- With "Save recordings" at 0, the program keeps no sound, so there are no such entries.
- The newest 50 of these recordings do not count for "Save recordings". Older ones count like all others.

## Train your own model

Your corrections do not change the model at once. With enough labels, you can train a model that knows your voice and your words.

Your own coding agent does the training, for example Claude Code. The program includes the instructions for it, the training skill.

You need:

- Labelled recordings, about 40 minutes or more.
- A separate set of recordings to test the new model.
- A graphics card. We tested NVIDIA cards. Without one, use the notebook for Colab or Kaggle.

The maintainer trained a model with about 40 minutes. The character error rate on his own test set fell from 5.98% to 4.07%.
This is the result of one person, not a promise.

To start:

1. Open the page "Correction".
2. Press "Install for Claude Code". For another agent, press "Download the training skill".
3. For another agent, unzip the file. Put `whisper-personal-training` in its skills folder.
4. Start a new session of your agent.
5. Ask it to "train a personal model from my corrections".

The skill checks your labels and your graphics card. Then it asks where to train: this computer, your own remote computer, or a [notebook](../colab-training.md) (in Chinese).

**Your recordings stay on your own computers.** Only the notebook uploads them, and the skill tells you first.

The skill compares the new model with the one in use and installs it. **It does not switch to it.**
To use it, choose it in "Model path" in Settings › Model options, then press "Apply".

You [update and remove](guide-models.md#update-or-remove-a-skill) this skill like the one for the server.

## Win+Q and the Windows search

Windows gives Win+Q to its search. So the program often uses Ctrl+Alt+Q and tells you in a notification.

To use Win+Q:

1. Open Settings › Correction.
2. Press "Make Win+Q available".
3. Press "Continue".

- The taskbar and the desktop icons go away for a second or two. This is not a restart of Windows.
- Open folder windows close. Other programs do not change.
- After this, press Win+S for the Windows search.
- "Restore Win+Q" in the same place gives the key back to Windows.

The button adds `Q` to `DisabledHotkeys` in the registry and keeps the other letters. It needs no administrator rights.

The key is `HKEY_CURRENT_USER\Software\Microsoft\Windows\CurrentVersion\Explorer\Advanced`.
When you remove WhisperNib, this value stays.
