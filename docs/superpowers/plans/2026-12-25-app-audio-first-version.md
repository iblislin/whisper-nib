# Record a window's sound: the first version. Implementation plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development to implement this plan task-by-task. One failing test at a time: see it fail for the expected reason, make it pass, then the next.

**Goal (#376, 0.5.0):** on the 「逐字稿」 page choose one program that plays sound, start, stop; its sound becomes a transcript in the list. The recording stays until the transcript is deleted.

**Not in it (0.6.0):** text while it records, the user's microphone, the sound of the whole computer. `LiveSession(live_text=False)` is the only way that this plan uses.

**Read first:** the design `../specs/2026-12-22-app-audio-design.md`, the plan of the engine side `2026-12-23-app-audio-store-segmenter-job.md`, the pictures (`tools/appaudio_sketches.py`), issues #213 to #216, #220, #221.

**How sure a statement is:** no mark: read in the code or in an issue. **[measured]**: somebody ran it. **[guess]**: nobody has, and the step that settles it is named.

## 1. What the maintainer decided (2026-12-25)

- A row under the drop zone: a dropdown and 「開始錄製」. After the stop as before.
- While it records, and while no sound arrives, the block stands at the very top of the page.
- The title is 「錄製視窗的聲音」 ("Record a window's sound"). The entries are programs; a browser says 「（所有分頁）」.
- One question before the first recording, once. Afterwards only the grey sentence.
- From before (2026-12-22, 12-23): text after the stop; 4 hours at most unless the setting says "no limit"; an end when less than 500 MB are free.

## 2. What exists

| Part | State |
|---|---|
| Sound file, crash repair, RF64, FLAC | done, on this branch: `transcripts/session_audio.py`, `transcripts/recording_files.py` |
| Store format 2, `create_recording`, delete with sound | done: `transcripts/store.py` |
| The session: clock, silence, level, one restart, all stop reasons | done: `transcripts/live_session.py`, with the interface `Capture` that a platform has to provide |
| The queue takes a recording, `failure_words.py` has sentences for its errors | done: `transcripts/queue.py`, `ui/failure_words.py` |
| Live text, second pass | done and **not used** here |
| Windows helper | branch `spike-213`, not merged. Works on Windows 10 22H2 with Firefox [measured]. Gives 16 kHz mono; the decision is 48 kHz stereo |
| Linux capture | branch `spike-214`, not merged. One stream, 16 kHz mono, links by `--target <serial>` |

**What is missing:** nothing in the program uses the finished parts. `main.py` makes the queue without a `keeper` and never calls `recover()`. There is no `Capture`, no page, no sign outside the page, no helper in the packages, no setting, no guide.

### Four things found while reading, to repair on the way

1. **The restart is spent once for the whole recording** (`LiveSession._restarted` is never set back). In a meeting of four hours the second change of the headset ends the recording. Step 1 gives the restart back after 60 s of good capture (a proposal, not measured).
2. **Deleting can fail on Windows** while the FLAC is made: `FlacKeeper.release` has to be called before `store.delete`, and the page does not know the keeper. Step 1.
3. **A transcript that is being recorded would stand in the list** with a tick box, and could be deleted there. Step 3 leaves it out: the block at the top is its place.
4. **`failure_words.py` speaks only of recordings without sound** ("so nothing was recorded"). A full disk after 50 minutes needs another sentence. Step 7.

## 3. How the parts fit

```
 page: CaptureBlock --- start / stop ---> ProgramRecording (GUI thread, one for the program)
   ^                                        |  makes one LiveSession for each recording
   |  state(), sources()                    v
   +------------------------------- LiveSession --> audio.wav --> TranscriptQueue --> FlacKeeper
                                            |  Capture (start, stop, events)
                       +--------------------+--------------------+
                 WindowsCapture                             PipeWireCapture
           app-audio-helper.exe (Rust)                 pw-record, pw-link, pw-dump
```

- `ProgramRecording` (new, `transcripts/program_recording.py`) is the only one that the page, the tray, `main.py` and `update_blockers.py` talk to. So the page can be built and tried with a fake capture, on both systems.
- `app_capture/` (new package): `backend()` gives the `Capture` of this system, `available()` a code that says why there is none.
- **The list of programs is not asked on the GUI thread.** One watcher thread gives it through a `WorkerRelay`, only while the page is in view and nothing is recorded.

## 4. How the block moves

**It glides, about 300 ms (`DURATION_FAST_MS`, `EASE_IN_OUT`), and swallows clicks meanwhile.** Reasons:

- ui-design.md (#146): where the PROGRAM moves a page the user is looking at, after their own click, it glides. With less motion asked for it is at once.
- The page has its final layout at once; pictures of it move, as `ui/widgets/fold_slide.py` does (#328). No layout for each frame.
- If the page was scrolled down it goes to its top (`motion.glide_to`), or the block would record out of sight.

**The second click.** The sketch tool looked at what lies where the button was [measured, zh 758 and 1500 px, en 844 px]:

| Click | What a second click would hit |
|---|---|
| 「開始錄製」 | the list of transcripts: it would open one. Never 「停止錄製」 |
| 「停止錄製」 | **「選擇檔案」 of the drop zone: a double click would open the file dialog** |

So after both clicks a press in the page does nothing until the glide has ended AND `QApplication.doubleClickInterval()` has passed (`fold_slide.py` treats the second half of a double click the same way). This also holds with less motion, where there is no glide. The keyboard focus goes to 「停止錄製」 at the start, but Enter or Space that is still held down does not press it.

## 5. The steps

Each step can be joined alone. Until step 6 (Windows) or 5 (Linux) is in, `available()` says that there is no capture, and the row is not shown. So nothing half-built reaches a user.

| # | Step | Issue | Size | Needs |
|---|---|---|---|---|
| 0 | Real sound, Windows and Linux (section 6) | #213 #214 | S | the maintainer |
| 1 | Join the finished parts to the program | #216 | M | - |
| 2 | The fake capture and the page's controller | #215 | S | 1 |
| 3 | The block on the page | #215 #221 | L | 2 |
| 4 | The helper: 48 kHz stereo, names, a list that keeps running | #213 | M | - |
| 5 | Linux capture | #214 | L | 1 |
| 6 | Windows capture, and the helper in MSI and zip | #213 #220 | L | 1, 4 |
| 7 | Limit, disk, and why it ended | #216 #221 | M | 3 |
| 8 | The sign outside the page | #221 | M | 3 |
| 9 | Guide, rules, trial | #221 | S | all |

1, 4 can begin together; then 2 and 3 beside 5 and 6. S up to 200 lines, M 200 to 600, L more, without tests [guess, from the size of the modules that exist].

### Step 1: join the finished parts (no new look)

**Files:** `main.py` (`_ensure_transcripts_view`, `_confirm_transcripts_exit`, `_stop_transcripts`, `_save_open_text`, `begin_cleanup`), new `transcripts/program_recording.py`, `transcripts/live_session.py` (the restart), `update_blockers.py`, `update_ui.py` (`BLOCKERS`), `ui/transcripts_view.py` (delete), `translations/`; tests `test_program_recording.py`, `test_live_session.py`, the tests of the blockers and of the exit.

- When the store is made: `recover()`, then the queue with a `FlacKeeper`, then `unkept()` into the keeper. In that order.
- Exit or restart while it records asks: 「停止錄製並結束」 / 「繼續錄製」. Stopping calls `interrupt()`; the next start offers 「繼續」.
- The end from outside (an installer, the end of the session) asks nothing: `_save_open_text` calls `interrupt()`, which closes the file.
- An update waits while it records: a new blocker `'recording'`.
- [ ] A child process with a fake capture, killed with SIGKILL while it records: the next start lists it as interrupted, 「繼續」 makes the text, no sentence twice.
- [ ] Delete while the FLAC is made: the folder is gone (on Windows in CI, where an open file cannot go).
- [ ] Two errors 61 s of good sound apart: it goes on. Two within 60 s: it ends.

### Step 2: the fake capture and the controller

**Files:** `transcripts/program_recording.py`, new `app_capture/__init__.py` (`backend`, `available`), new `app_capture/fake.py` (dev mode only: `WHISPERNIB_DEV` and `--fake-capture`), `tests/capture_support.py`.

- `sources()`, `start(source)`, `stop()`, `state()`, `changed`, `sourcesChanged`. One recording at a time.
- The fake plays an invented tone and can: go silent, vanish, end, fail, send a wrong source.
- [ ] The list is asked on a thread, only while it is wanted; a list that hangs does not hold up the window.

### Step 3: the block on the page

**Files:** new `ui/capture_block.py` (`CaptureBlock`, its two faces), new `ui/block_glide.py`, `ui/transcripts_view.py`, `ui/tokens.py` and `docs/ui-theme.md` (only if a new token is needed), `app_paths.py` or the owner of `ui-state.json` (`capture_notice_seen`), `translations/`, `.claude/rules/ui-design.md` (the page's order), `tools/tab_switch_probe.py`; the sketch tool then draws the real block instead of its own.

- Built once; the faces change, nothing is made again. The words are those of the sketch tool.
- The level: the last blocks through `paint_peak_bars`. Silence: after 30 s (design section 4.2), `SessionState.silent_since_s`.
- The question before the first recording is a message in the block, not a window. 「開始錄製」 is grey until 「我知道了」.
- A chosen program that goes from the list stays chosen and says 「目前沒有聲音」 for as long as the program runs; when it has ended the choice is empty again. Nothing jumps to another program.
- The frame must not have a `Fixed` vertical size policy: it cut the button in the English notice [measured in the sketch].
- API mode or no local model: recording works, the text waits, and the page's own message says so (design section 4.5).
- [ ] Every state against the pictures: 758 and 844 px, 1500 px, scale 1.0 to 2.0; `test_window_min_width.py` with each state.
- [ ] A double click on start and on stop does nothing else (section 4), with and without motion, with a scrolled page, with a queue.
- [ ] A visit to the page builds no widget (`test_page_switch_widgets.py`).

### Step 4: the helper

**Files:** from `spike-213`: `tools/app-audio/**`; `.claude/rules/repo-layout.md` (a row), `tests/test_licensing.py` (`.rs`), a CI job.

- Give 48 kHz stereo, 16 bit; `resample.rs` goes. `started` says rate and channels.
- `--list --watch`: one line of JSON a second while stdin is open. Starting a program every second is not a way to fill a list.
- For each program: the product name from its version resource, else the name of the file; its start time. `--pid` takes the start time too and refuses another process that got the same number.
- Not in the list: WhisperNib, the system sounds.
- Version resource and manifest for the exe itself: name, version, publisher as the program's.
- [ ] The Rust tests on Linux, `error-paths.ps1` on the CI's Windows. Two builds give the same bytes (the spike did [measured]).
- As built: `tools/app-audio/README.md` is the interface that step 6 uses. Its own workflow is `.github/workflows/app-audio.yml`; it has not run yet.
- WhisperNib leaves itself out with `--without <its own pid>`: the helper does not guess who started it.
- Windows itself makes 48 kHz stereo 16 bit; no sample is converted in the helper.
- `--no-tree` of the spike is gone: it recorded all OTHER programs (`PROCESS_LOOPBACK_MODE_EXCLUDE_TARGET_PROCESS_TREE`) [read in the crate, not measured].
- A web view inside a program counts as that program [guess: from documentation, to be tried with a call program].
- For step 6: no line from `--list --watch` for 3 s means that the list cannot be read. Then show no program, do not keep the old ones.

### Step 5: Linux capture

**Files:** new `app_capture/pipewire.py` from `spike-214` `pipewire_capture.py`, its tests and fixtures, `early_notice.host_environment` moved to where both can use it.

- `pw-record --target 0`, then `pw-link` for each output of the program, then the check that nothing else is linked. This removes the moment in which the recorder hangs on the microphone, and one program may have many streams. Proven with test tones on an isolated PipeWire [measured]; **not with WirePlumber, which may link the recorder itself [guess: it does not]**.
- `pw-dump --monitor` instead of a call every 0.2 s.
- `-a` only where `pw-record` knows it (from 1.4.0); a stream that begins with `.snd` is refused.
- Group streams by program. A program that leaves is `TARGET_EXITED` when its process has ended, else `SOURCE_GONE`. Without a process number (Flatpak [guess]) only `SOURCE_GONE`.
- Names go through `safe_text`; never into a log or a command line.
- [ ] In CI: an isolated PipeWire with two programs of tones; a wrong link stops it at once and keeps nothing that was not confirmed.

### Step 6: Windows capture and the packages

**Files:** new `app_capture/windows.py`, `win_job.py` (used), `packaging/windows/ci.py` (`stage`, a check), `packaging/windows/notices.py`, `packaging/windows/licenses/`, `packaging/windows/whisperwriter.spec`, `.github/workflows/windows-msi.yml`, `docs/windows-msi.md`.

**Built** like the bundled FFmpeg: a job `app-audio` on Ubuntu runs `tools/app-audio/build.sh`, checks the imports and gives the exe to the `msi` job as an artifact; `ci.py stage` puts it into `<install>\app-audio\app-audio-helper.exe`, for every MSI and zip. All inputs are pinned (`pins.env`, `Cargo.lock`). The full licence texts of the crates go into `THIRD_PARTY_NOTICES.txt`; one that is missing fails the build. Before the join somebody has to look at where the 23 crates come from: only the names of their publishers were read.

**Signed:** nothing of ours is signed today, neither the MSI nor `WhisperNib.exe`, and the workflow has no step for it. The plan is: the helper is not signed either, like the rest. A certificate would be one step after `stage`, for all exe files and the MSI together. Risk: a small unsigned program that records sound may be stopped by a virus scanner [guess]. Tried in step 0 and with rc.1.

- Started without a window, stdin kept open, in the job object: when WhisperNib dies, so does the helper, and no file stays locked for the installer.
- No data for 5 s: the helper hangs, `ERROR` (it sends silence all the time while nothing plays).
- [ ] CI: install over an older version while a helper runs; end WhisperNib by force: no helper after 2 s.

### Step 7: limit, disk, and why it ended

**Files:** `config_models.py` (a number with `unlimited`, default 4 hours), `ui/capture_block.py`, `ui/failure_words.py`, `main.py` (notice), `translations/`, the templates' generator if the key belongs in them.

- Before the start: room for less than 10 minutes means no start, with the reason. Room for less than the limit: say for how long it is enough. WAV and FLAC lie side by side for a while: `session_audio.bytes_needed`.
- An end that the user did not ask for is said on the page and as a notice: the program ended, the disk is nearly full, the limit, the capture failed, the sound came from elsewhere. And that the text of what is recorded is being made.
- The limit cannot be changed for a recording that runs.
- As built: `misc.capture_max_hours` (whole hours, 0 to 24, 0 = no limit), under 「其他」. `ProgramRecording.room()` looks at the disk when a program is chosen and at each press of 「開始錄製」, never on a timer. Too little room: the button stays enabled, so the press after the clean-up looks again.
- The words are `failure_words.ended_words(reason, status)`, the same on the page and in the notice. A recording without any sound says 「沒有錄到聲音」 and the reason. The message stays until it is read or the next recording begins.
- A recording whose sound file is gone says so and offers no file to choose: the file was in the program's own folder.
- The setting is hidden as long as this computer cannot record (`app_capture.available()`, which steps 5 and 6 have to extend together with `backend()`).
- The message is orange where something went wrong, and blue when the program was closed or the longest time is over.

### Step 8: the sign outside the page

Part of the first version (maintainer, 2026-12-25). Built before steps 5 and 6. Pictures: `tools/capture_label_sketches.py`. The form was decided on #376: a second, small label, grey as the status label while it transcribes, that glides aside for a dictation.

**Files:** `tray.py`, `main.py`, new `ui/capture_label.py`, a few hooks in `ui/rec_indicator.py` (`placed`, `room`, `box_above`, `set_company`).

- Tray: 「停止錄製視窗的聲音」 in the menu and 「正在錄製「…」的聲音」 in the tooltip while it records. Without the time: the tooltip would be handed to the system every second.
- **A widget of its own, no subclass of `RecIndicator`:** that one repaints up to 30 times a second for the voice, the pointer and the box. This one is painted once a second. It shares the fonts, the size by the screen, the place, the opacity and the mask.
- #254 (its branch is not joined) places the status label in the settings; the small label then has to stand beside that place.
- Aside it keeps clear of all that the status label has taken since it appeared, and goes back 1.2 s after it has gone, so two dictations close together do not move it.
- Several screens (maintainer, 2026-12-25): a dictation that begins on another screen brings the small label there. It appears beside the status label in the size of that screen, without a glide, and stays there. The pointer alone does not move it. With the status label switched off it goes to the screen under the pointer when the dictation begins.
- At the left and the right the transcript box opens above the status label while a recording runs. It keeps its side for a whole dictation; where it stands below already, the small label goes above.
- `misc.status_indicator` off: the small label is shown all the same. It is about other people's voices, not about the dictation.
- A click opens the 「逐字稿」 page, where 「停止錄製」 is at the top. It does not stop by itself: one click by mistake would end a meeting's recording.
- It must take no focus. Its window has the flags of the error toast, which takes clicks and is never activated; hovering it with focus-follows-mouse has to be tried with `tools/wm-test/` [guess].
- No notice at the start: the label itself is the sign. The words for an end that nobody asked for are step 7. No name of a program in a log.

### Step 9: guide, rules, trial

**Files:** `docs/guide-transcripts.md`, `docs/guide-linux.md`, `README*.md` (one line), `CHANGELOG.md`, `.claude/rules/ui-design.md`, `.claude/rules/repo-layout.md`.

- What it records and what not (all tabs of a browser, not your own voice), that others have to be told, where the sound lies, that it is not encrypted, how it is deleted, what it needs on Linux.

## 6. What has to be measured on a real computer (step 0)

The test VM is Windows Server 2022 without a sound device: good for start, stop, install and errors, not for sound.

| What | Where | Why it matters |
|---|---|---|
| A voice call program and a game, 30 s each, with the test tone beside them (`tools/app-audio/TESTING.md`) | maintainer, Windows 10 | decision 1 of 2026-12-22: before anything is built. Only Firefox was tried |
| The same on Windows 11 | maintainer or another PC | never run there |
| Change the output device, pull out the headset, Bluetooth | maintainer | may give `ERROR` or silence [guess] |
| Sleep for 1 minute and for 10, wake up | maintainer; the VM cannot sleep [guess] | see section 7 |
| A program in exclusive mode; protected video | maintainer | probably silence [guess] |
| Programs that show their page through WebView2: which name is in the list | maintainer | the list may say WebView2 [guess] |
| Defender with the unsigned helper, installed and from the zip | VM and maintainer | step 6 |
| Linux with WirePlumber, microphone muted: close a tab, end the program, link changes | maintainer's desktop | step 5; the recorder must never hang on the microphone |
| 4 hours: the time of the last sentence, size of the file | VM (silence and a tone), then one real one | more than 1 s off is a fault |

## 7. What happens when

| Event | What the program does | State |
|---|---|---|
| The recorded program ends | the recording ends as with 「停止錄製」, the text is made, the page says why | session done; Windows: the helper says it [measured]; Linux: step 5 |
| A tab is closed or the sound pauses | goes on, with silence; after 30 s 「已經 … 秒沒有聲音」 | done, the words in step 3 |
| A game that lets nobody open its process | goes on until stop or limit; its end is not seen | read in the helper's code |
| Disk nearly full (500 MB) | ends, keeps all that is written, makes the text; the WAV stays if there is no room for the FLAC | done, the words in step 7 |
| The computer sleeps | nothing is written for that time. Python's `time.monotonic` stands still in a sleep on Linux and goes on on Windows [guess, from the systems' documentation]; `_Sink` skips a gap of more than 30 s. **Whether the capture lives after it: [guess] it fails and is started again once** | step 0, then step 1's restart |
| WhisperNib is to be updated | the update waits; the page 「更新」 says for what | step 1 |
| An installer is started by hand, or the session ends | the file is closed, the transcript is interrupted, 「繼續」 makes the text | step 1. That Windows gives enough time for it is a [guess]: a kill loses nothing but the true header, which `recover()` repairs |
| WhisperNib crashes | all that was written is there; it does not record on by itself | done, joined in step 1 |
| The capture's program crashes | started again once, silence for the gap; again within 60 s: it ends | step 1 |

**Wayland and X11 are the same here**: the list is of programs, not of windows, and sound does not go through Wayland. **Without PipeWire** the row stays, greyed, with the reason and the name of the package (`pipewire-bin` on Debian and Ubuntu). Two cases that look alike:

- the programs `pw-record`, `pw-link`, `pw-dump` are missing, or no PipeWire answers;
- PipeWire runs, but PulseAudio does the sound (Ubuntu 22.04). The list would stay empty for ever and say 「沒有程式在播放聲音」, which is wrong. So `available()` also looks for a sound output in the graph [guess that this tells them apart; step 5].

An old Windows (before 10 2004) or a stopped sound service: greyed too, by the answer of `--probe`.

## 8. The biggest risks

1. **Sound from the wrong place on Linux.** With WirePlumber nobody has tried the way of step 5. If it links the recorder to the microphone, the check stops it, but the feature is then useless. Tried first, before the code is built around it.
2. **Windows is proven for one program on one computer.** No call program, no game, no Windows 11, no change of device. Each may need work in the helper.
3. **A virus scanner stops the helper.** Not signed, new, records sound. We see it only on other people's computers.

## 9. For the maintainer

Answered 2026-12-25: steps 1 to 3 begin before the trials with a call program and a game; the small label is in the first version. Set by the lead session: the helper is not signed, like the rest; the guide says 程式 and explains the title once.

1. The small label: answered (step 8).
2. May the first version go out for one system if the other is not ready? (decided later)
