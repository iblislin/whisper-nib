<!-- Copyright 2026 Iblis Lin <iblis@apache.org> -->
<!-- SPDX-License-Identifier: Apache-2.0 -->

# Transcripts: subtitles from video and sound files

The page "Transcripts" turns a file into subtitles. Each subtitle has a start and an end time.

![The page "Transcripts": drop box, queue, list and export](../images/en-transcripts.png)

The file names in the picture are examples. In a wide window, the subtitles are in a second column.

## Transcribe a file

1. Open the page "Transcripts".
2. Drop the file on the box at the top, or press "+" below it.
3. Wait. The page shows the progress and the time left.
4. Click the transcript in the list to read it.

- You can add many files. The program does them one after the other.
- You can close the window. The program goes on, and tells you when it is done.
- Video: MP4, MKV, MOV, WebM and more.
- Sound: M4A, MP3, WAV, FLAC, OGG, Opus and more.

This page uses only the [local model](guide-models.md). The file and the text do not leave your computer.
In the API mode, or without a model, the page tells you what to do.

Dictation goes first. A dictation waits for one sentence of the transcript at most.

## Record a window's sound (Windows)

This is new, and few programs were tried. It records the sound that one program plays and makes a transcript
of it. Examples are an online meeting or a video.

**Tell the others before you record them.** Some meeting and video services forbid recording. Read their rules
first.

1. Play sound in that program.
2. Open the page "Transcripts". Choose the program under "Record a window's sound".
3. Press "Start recording". The first time, the page asks you to confirm one thing.
4. Press "Stop" at the end. The program then makes the transcript.

During the recording, a small label shows the name of the program and the time. Click it to open the page
"Transcripts".

| Recorded | Not recorded |
|---|---|
| All sound of the program that you chose | Your microphone |
| All windows and tabs of a browser | The sound of other programs |
| The programs that this program opened, for example a browser that was opened from a link in a chat program | |

- Do not choose "Explorer". Most programs are opened by it, and their sound is recorded too.
- The recording stops when you close the program that you chose. What was recorded is kept.
- The recording goes on when the program is silent. The page shows for how long.
- A recording can take 4 hours. You can change this in "Settings › Misc".
- One hour needs about 0.7 GB, and about half of that afterwards.
- The recording stays on this computer. It is not encrypted. It is deleted together with the transcript.
- A video with copy protection may give only silence. Nobody has tried this yet.

If the list says "Recording is not possible now", the reason is below it:

| Reason | What to do |
|---|---|
| This version of Windows cannot record a single program | Install the updates of Windows |
| The "Windows Audio" service is not running | Restart the computer |
| `app-audio-helper.exe` is missing or was stopped | Check your virus scanner, or install the program again |

Linux does not have this function yet.

### See the text during the recording

The program can make the transcript while it records. This is off at first.

1. Open "Settings › Misc".
2. Switch on "Make the text while a window's sound is recorded".
3. Press "Apply". The next recording uses it.

- During the recording, new subtitles keep appearing on the page "Transcripts".
- You can correct a subtitle at once, or play its sound.
- On a slow computer, the text falls behind. The page shows by how much.
- After "Stop", the program makes the rest of the text. It tells you when the text is complete.
- You can export the subtitles when all of the text is there.

## Read and correct

- Click a subtitle to change its text, see its waveform and play it.
- Hold Shift and click another subtitle to select a range.
- If the program cannot find the file, you see only the text. Press "Choose the file again".

Changes here do not become labels for the [correction](guide-correction.md).

## Export

1. Open a transcript.
2. Choose the "Format".
3. Choose the "Range": all, or the selected lines.
4. Press "Export subtitles" and choose the place.

The times are those of the source file, so the subtitles fit the video. A subtitle has at most 7 seconds and two lines.

After the export, a folder icon comes up beside the button. It opens the folder of the file.

"Advanced" shows the style of the subtitles, with a preview:

| Format | Times | Style in the file |
|---|---|---|
| SRT | Yes | Text colour only. Some players ignore it |
| WebVTT | Yes | Text colour, background colour, background opacity, font size. Some players ignore them |
| ASS | Yes | Text colour, background colour, background opacity, font size |
| TXT | No | None |

"Export audio" does something else. It saves the sound of each line as a file, with a table of the times and the text.

## Go on after an interruption

If the program ends in the middle, the finished subtitles stay.

1. Open the program again.
2. Find the transcript with the mark "interrupted".
3. Press "Resume".

The program cannot go on when the source file is gone or is another file now. Press "Choose the file again" and choose the right one.

## When a transcript is not saved

A full disk or a folder without write access stops the saving. The top of the page says which transcript it is.

1. Do not exit the program. The text is there as long as the program runs.
2. Free some space on the disk, or press "Open folder" and look at the access rights.
3. Press "Try again". The program also tries again every 30 seconds.

The message goes away when the transcript is saved.

If you exit the program before that, it saves the text in a folder `transcripts-unsaved` and tells you where.
It puts the text back when you next open the page "Transcripts".
If that folder does not work either, the program asks you first.

Sometimes the text cannot be put back, for example when you changed the transcript later.
The program keeps that copy then. The top of the page says how many there are.

1. Press "Open folder" and see if a copy has text that you need.
2. If not, press "Delete". It deletes all kept copies and leaves the transcripts as they are.

## FFmpeg

FFmpeg is the program that reads video and sound files.

- The Windows version and the AppImage include it. Its licence is on the page "About".
- An installation from source uses the `ffmpeg` of the system. The environment variable `WHISPERNIB_FFMPEG` can name another file.

The [report](../transcriber-report.md) (in Chinese) shows how exact the times are.
