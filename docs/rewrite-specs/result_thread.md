# Behavioural specification: `src/whisperwriter/result_thread.py`

Module names in this document are relative to the `whisperwriter` package since #18 (the
module `x` is `whisperwriter.x`, and tests patch `whisperwriter.x.<name>`).

Status: written 2026-12-06 for the clean-room rewrite (GitHub issue #2). This document describes
what the module must do, in our own words, so that a new implementation can be written without
reading the current one. The executable form of this document is
`tests/rewrite_specs/test_result_thread_spec.py`; where the two disagree, the tests win and this
text must be fixed.

Items marked **[QUIRK]** describe current behaviour that looks unintended or fragile. The rewrite
must reproduce them unless the user decides otherwise; each is pinned by a test (or, where a test
would have to hang, described here only) so that changing it is a visible, deliberate decision.

## 1. Purpose

One `ResultThread` object performs one dictation: it opens the microphone, records until the
recording ends (by voice-activity detection or by the user), throws the recording away if it is
too short, hands the audio to `transcription.transcribe()`, and reports progress and the final
text through two Qt signals. `main.py` creates a new object for every dictation.

## 2. Dependencies and environment

- PySide6 `QThread`, `QMutex`, `Signal`.
- `sounddevice` (module name `sd` in the module namespace) for the input stream.
- `webrtcvad` for voice-activity detection.
- `numpy` for the sample buffers.
- `sound_devices.resolve_input_device` to turn the stored device setting into what sounddevice
  accepts.
- `config_models.SAMPLE_RATE` (16000).
- `transcription.transcribe` (imported by name into the module namespace).
- `utils.ConfigManager` for configuration and `console_print` logging.
- `time.time()` to measure how long transcription took.
- A `threading.Event` that the audio callback sets and the recording loop waits on.

The characterization tests replace `sd`, `webrtcvad`, `transcribe`, `resolve_input_device`, `time`
and `Event` in the module namespace, so a rewrite should keep those names patchable at module
level (or update the tests' fakes together with it).

## 3. Public interface

### 3.1 `class ResultThread(QThread)`

Signals (class attributes):

| signal | payload | emitted values |
|---|---|---|
| `statusSignal` | one `str` | `'recording'`, `'transcribing'`, `'idle'`, `'error'` |
| `resultSignal` | one `str` (declared as `object`) | `mark(<the transcription>)` (possibly empty), or `''` after an error. `mark` is an attribute main.py may set before the start (default: the text as it is); it makes a `str` that also names the take's window |
| `timingSignal` | one `dict` | #26: `{'seconds', 'audio_s', 'tokens'}` of a successful transcription (step 10); never after a discarded take or an error |

`ContinuousRecorder` has these four and one more (0.3.0, #75): `sessionEndedSignal`, `mark(<bool>)`, emitted
once when the session is over, after the last `resultSignal` and before the final `statusSignal`
(`True`: it ended on a failure, such as a microphone that could not be opened; `False`: the user
stopped it). Each segment's text goes through the same `mark`: main.py makes an `OfSession` of both, which
names the session's buffer (#287). Never for a cancelled session (`stop()`), which delivers nothing. `main.py` collects
the segments of the session and pastes them once when this arrives (main.md §17.5a). `note_session_id`,
another attribute main.py may set, is called with the session's id at its start, before any report (#321).

Both recorders have `window` (class attribute, default `None`), which main.py may set before the start: the
window that was in front. Only when it is not `None`, `transcribe()` gets it as `window=` (#296).

Constructor `ResultThread(local_model=None)`; after construction:

| attribute | value |
|---|---|
| `local_model` | the argument, passed unchanged to `transcribe()` |
| `is_recording` | `False` |
| `is_running` | `True` |
| `sample_rate` | `None` (set to 16000 once a recording starts) |
| `audio_seconds` | `None`; the length in seconds of the take kept for transcription (0.2.1 #8: the status page's time per 30 s window). A discarded (too short) take leaves it `None`. `ContinuousRecorder` does not set it (each of its segments carries its own length in `timingSignal`) |
| `mutex` | a `QMutex` guarding the two flags |

### 3.2 `stop_recording() -> None`

Sets `is_recording = False` under the mutex. Emits nothing. This is how the user ends a manual
recording (second press in `press_to_toggle`, key release in `hold_to_record`). The recording loop
notices it the next time the loop's wait ends, at most `LISTEN_TIMEOUT_S` later even when the
device delivers nothing (see §5.3).

### 3.3 `stop() -> None`

Sets `is_running = False` under the mutex, emits `statusSignal('idle')`, then blocks in
`QThread.wait()` until the thread finishes (returns at once for a thread that was never started).
Used by `main.py` to cancel: in `continuous` mode a second activation, and closing the status
window, both call it. A stopped object is not reused.
`cancel()` (#285) is its first part alone, here and in `ContinuousRecorder`: no signal, no wait. `main.py`
calls it when the program ends. It also ends a wait for a server at once (#357, `api_watch.Waits.end`):
`transcribe()` raises `api_watch.WaitEnded`.

`press_in_long_wait()` (#357), here and in `ContinuousRecorder`: the hotkey during the wait for a slow
server. It does nothing and returns `None` unless a request waits past the usual limit
(`longWaitSignal` has told it, once a recorder). The first press ends nothing (`api_watch.ASKED`). A
second one within `api_watch.PRESS_AGAIN_S` (5 s) ends the wait (`GIVEN_UP`): `'idle'`, no result,
nothing reported. Later than that, a press is a first one again. A session delivers the segments that
have their text and leaves out the others; while it still listens, the answer is `None`, because the
hotkey ends the recording first.

### 3.4 `run() -> None` (the thread body)

1. If `is_running` is already `False`: return at once — no signal, no stream opened.
2. Set `is_recording = True`; emit `'recording'`; log `Recording...`.
3. Record (§4–§6). The recording function returns an int16 array or `None` (too short).
4. If `is_running` became `False` during recording: return with no further signal (the `'idle'`
   came from `stop()` itself) and without transcribing.
5. If the recording is `None`: emit `'idle'` and return. No `resultSignal`.
6. Emit `'transcribing'`; log `Transcribing...`.
7. Call `transcribe(audio, local_model)` (two positional arguments), timing it with `time.time()`
   before and after. Log `Transcription completed in <seconds, 2 decimals> seconds. Post-processed
   line: <result>`.
8. If `is_running` became `False` during transcription: return with no further signal.
   **[QUIRK]** the finished text is silently discarded (`ui/base_window.py` carries a comment about
   a bug this caused when the status window's close routed to `stop()`).
9. Emit `'idle'`, then `resultSignal(result)` — in that order. The result is emitted exactly as
   `transcribe()` returned it, including an empty string.
10. #26: `transcription_timing.report_async(timingSignal.emit, <the step 7 seconds>,
    audio_seconds, result, <the model_options section>)`: on that module's single worker, after
    the result is out, the output tokens are counted with the active model's vocabulary
    (`transcription_timing.output_tokens`; none in API mode or without a tokenizer) and
    `timingSignal({'seconds', 'audio_s', 'tokens'})` is emitted. Counting never delays the
    result nor runs on the GUI thread. `ContinuousRecorder` does the same per segment, right
    after that segment's `transcribe()` returned, with the segment's own length.
    (0.3.0, #47) Right after `transcribe()` returns, the recorder takes what `transcribe_api`
    noted on its own thread (`api_timing.take()`) and passes it as `api=`; when there is one
    (a self-hosted API server answered), the emitted dict also has `'api'`: `{'trace_id',
    'total_s', 'queue_s', 'decode_s', 'network_s'}`; otherwise it has no `'api'` key.

Errors: any exception raised in steps 2–9 (opening the stream, the audio code, `transcribe()`) is
caught; its traceback is printed to stderr (`traceback.print_exc`), then (0.3.0, #69) the failure
is reported to `error_log` (`error_log.report(error, stage=...)`, `stage` `'recording'` until the
take is kept and `'transcribe'` after: it is written to the persisted list of recent failures and
its listeners show the toast and tell the REC label the short reason), then `'error'` is emitted
followed by `resultSignal('')`. The report comes BEFORE `'error'`, so the label knows its reason
when it is told to show the error; it is made also when `stop()` was called meanwhile (a card
that is gone fails whoever pressed stop). The continuous recorder reports the same way: a
segment whose `transcribe()` raises (stage `'transcribe'`) and a session that cannot open the
microphone, or whose stream delivers nothing (§5.3), (stage `'recording'`).

Always, on every exit path (including step 1): `is_recording` is set to `False` at the end
(a `finally`).

Normal signal sequences:

| situation | `statusSignal` sequence | `resultSignal` |
|---|---|---|
| success | recording, transcribing, idle | the text |
| too short | recording, idle | none |
| `stop()` while recording | recording, idle (from `stop`) | none |
| `stop()` while transcribing | recording, transcribing, idle (from `stop`) | none |
| exception before transcribing (a stream that cannot open, or delivers nothing for 2 s, #76) | recording, error | `''` |
| exception in `transcribe()` | recording, transcribing, error | `''` |
| `is_running` false at start | none | none |

## 4. Configuration read

All from the section `recording_options` (`ConfigManager.get_config_section`), read once at the
start of each recording:

| key | use | fallback when missing or falsy |
|---|---|---|
| `recording_mode` | selects VAD or manual (§5) | `'continuous'` |
| `silence_duration` (ms) | pause length that ends a VAD recording | `900` |
| `min_duration` (ms) | shorter recordings are discarded | `100` |
| `sound_device` | passed through `resolve_input_device()` | (resolver handles `None`) |

- `sample_rate` in the config is **not** read: everything here works at `SAMPLE_RATE` (16000 Hz).
- (0.4.0, #247) `misc.save_recordings` and `misc.recording_quality` decide the rate the microphone is
  opened at (§5.1a), read at the start of each recording.
- **[QUIRK]** the fallbacks use "or", so a configured `min_duration` of `0` (which the schema
  allows, range 0–10000) still behaves as 100 ms: anything under 100 ms is discarded. Likewise
  `silence_duration: 0` would mean 900 ms (the schema forbids values under 100, so this is
  unreachable through validated config).

## 5. Recording

### 5.1 The input stream

A sounddevice `InputStream` used as a context manager, opened with exactly: `samplerate=16000`,
`channels=1`, `dtype='int16'`, `blocksize=480` (30 ms), `device=<resolved device>`, and a callback.
The stream is closed when the loop ends (context exit), before the duration check.

(0.3.0, #76) With `--simulate-error dead-mic` armed (`simulate.take('dead-mic')`, spent once),
the stream is `simulate.DeadInputStream` instead: the same keyword arguments, opens, and never
calls the callback. The same in `ContinuousRecorder`. It is how the watchdog below is shown
without the device that caused it.

### 5.1a The original quality (0.4.0, #247; both recorders)

When recordings are kept (`misc.save_recordings` not 0) and `misc.recording_quality` is `original`,
the stream is opened at `sound_devices.original_rate(device)` with `blocksize` 30 ms at that rate.
Windows takes the rate of the WASAPI entry of the same microphone, Linux 48000; never more than
48000, nor more than the device's own when that is known. When that opening fails, or the rate is
16000, the stream is opened exactly as in §5.1 (`capture.Microphone`).

`capture.TakeSound` gives the loop the same 480-sample frames of 16 kHz sound, one per block, and
keeps the blocks as they came. The resampler needs 4.6 ms of sound after a sample, so the frames run
74 samples behind; a one-take recording takes that out again at its end, and its audio is exactly
`audio_clip.read_model` of the kept file. `transcribe()` then also gets `original=`, a
`capture.Original(samples, rate)`; at 16000 Hz it is not passed. Tests: `tests/test_capture.py`.

Derived constants:

- frame = 30 ms = 480 samples;
- `silence_frames = int(silence_duration / 30)` (floored; 900 → 30, 100 → 3);
- initial frames ignored by the VAD = `int(0.15 * 16000 / 480)` = 5 (150 ms, so the sound of the
  key press is not taken for speech).

### 5.2 The audio callback (runs on PortAudio's thread)

- `audio_stats.note_callback(status)` counts the block, and when `status` is truthy also the
  flag (rc.6 item 17: per-flag counts on the 「診斷」 page). The first 20 flagged blocks, then every
  50th, are logged as `Audio callback status: <status>` to the console (as before) and as
  `Audio callback status: <status> (event N, block M)` to `<log folder>/audio-input.log`.
- Append the first channel (column 0) of the block to a buffer that keeps every sample until the
  loop takes it, then wake the loop.
- **(#71) No sample is dropped any more.** It used to be a **[QUIRK]**: the buffer held at most one
  frame, so when more than 480 samples arrived before the loop consumed them (a larger block, or
  two blocks before the loop wakes) the oldest were silently dropped. Two blocks before the loop
  wakes is what a device does after the process stalled: it hands over the blocks it buffered
  meanwhile back to back. A garbage collection over the live preview's model held the GIL for
  0.13 s and the take lost frames that way. Pinned by
  `test_blocks_delivered_together_after_a_stall_are_all_kept` and
  `test_oversized_block_keeps_every_sample`.

### 5.3 The loop

While `is_running` and `is_recording` are both true:

1. Wait for the callback's wake-up, then reset it.
2. If the buffer holds fewer than 480 samples, go back to waiting (a partial block is kept and
   completed by the next one).
3. Take the oldest 480 samples as one frame, remove them from the buffer, append the frame to
   the recording. Steps 3 to 5 repeat for every whole frame waiting (#71), oldest first, before
   the loop waits again; a frame that ends the take (maximum duration, silence after speech)
   ends it there.
4. While initial frames remain to be ignored, count one down and continue (the frame *is* in the
   recording, it is just not shown to the VAD).
5. In a VAD mode (§5.4), feed the frame to the detector.

When the loop ends, any partial frame still in the buffer is discarded.

**(0.3.0, #76) The wait has a timeout.** It used to be a **[QUIRK]**: the wait had none, and the
flags were only re-checked after a wake-up, so a device that opened and never delivered audio
(on Windows, a game controller's headset jack that became the default input) held up both
`stop_recording()` and `stop()`, and `stop()` blocks the GUI thread in `QThread.wait()`: the whole
app froze until the device was unplugged. The loop now waits `LISTEN_TIMEOUT_S` (0.25 s, the
value `ContinuousRecorder` already used for the same reason; both classes carry it as an
attribute) and re-reads `is_running` / `is_recording` after every wait, woken or timed out. A
quirk that was recorded as "not pinned: it would have to hang" is pinned now by a spec test
(`test_the_loop_waits_with_a_timeout`) and by `tests/test_dead_microphone.py`, which runs a stream
that never calls back and ends it with `stop_recording()` and with `stop()`.

**No-audio watchdog.** A stream that has delivered **no callback at all** by the time
`NO_AUDIO_TIMEOUT_S` (2 s) worth of waits have timed out is given up: the loop raises
`NoAudioError(device_name)` (an `OSError` with `no_audio = True` and the device's name, read from
`sd.query_devices` only at that moment, `None` when it cannot be read). It goes down the normal
error path of §3.4 (`stage 'recording'`): `error_log` classifies it as category `microphone`,
code `no-audio`, keeps `device` in the entry, and the toast, the REC label's reason (「麥克風錯誤」)
and the 診斷 page say it in plain words with the device's name. The time is counted in timed-out
waits, not read from a clock (so `time` stays the tests' one clock for the transcription), and a
stop already requested wins over it. A stream that delivered even one block and then went quiet
is **not** reported: the user stops it. `ContinuousRecorder` has the same watchdog (it counts the
timed-out `queue.get`s); a session it gives up on is reported like a microphone that cannot be
opened.

### 5.4 Recording modes

| mode | VAD | how the recording ends |
|---|---|---|
| `continuous` | yes | pause after speech, or `stop_recording()` / `stop()` |
| `voice_activity_detection` | yes | same |
| `press_to_toggle` | no | `stop_recording()` (or `stop()`) only |
| `hold_to_record` | no | same |

The difference between `continuous` and `voice_activity_detection` (starting the next recording
automatically) lives in `main.py`, not here.

VAD rules: a `webrtcvad.Vad` with aggressiveness **2**, created once per recording only in the two
VAD modes. Each frame (after the initial five) is passed as its raw bytes (960 bytes) with the rate
16000.

- Speech frame: the silent-frame counter is reset to 0; the first speech frame of the recording
  logs `Speech detected.` (once per recording).
- Non-speech frame: the counter goes up by one — also before any speech was heard.
- The loop ends as soon as speech has been heard at least once **and** the counter is greater than
  `silence_frames`; with the default 900 ms that is the 31st consecutive silent frame. The frame
  that ends it is part of the recording.
- Silence alone never ends a recording: without speech it runs until `stop_recording()`.
- Speech inside the first five frames is not seen by the VAD and does not count.

## 6. Duration check

After the stream is closed: the recording as an int16 numpy array (1-D), duration = samples /
16000. Log `Recording finished. Size: <n> samples, Duration: <seconds, 2 decimals> seconds`. If
duration in milliseconds is strictly less than `min_duration` (with the §4 fallback), log
`Discarded due to being too short.` and return `None`; a recording exactly at the minimum is kept.
An empty recording (0 samples) is always discarded.

## 7. Threading and timing

- `main.py` calls `start()`, so `run()` executes on the QThread; signals are delivered to the GUI
  thread by Qt's queued connections. The tests call `run()` directly on the test thread.
- `stop_recording()` and `stop()` are called from the GUI thread while `run()` executes; the two
  flags are guarded by a `QMutex` when written. The loop reads them without the mutex.
- No sleeps; the pace is set by the 30 ms audio blocks. The one timeout is the loop's wait
  (`LISTEN_TIMEOUT_S`, §5.3, #76), there so that the flags are read when no block comes.

## 8. Logging

All through `ConfigManager.console_print` (printed only when `misc.print_to_terminal` is on):
`Recording...`, `Audio callback status: …`, `Speech detected.`, `Recording finished. Size: …`,
`Discarded due to being too short.`, `Transcribing...`, `Transcription completed in …`. Exception
tracebacks go to stderr directly.

## 9. Dependents (call sites, 2026-12-06)

- `src/whisperwriter/main.py`: `start_result_thread()` creates `ResultThread(self.local_model)`, connects
  `statusSignal` to the tray, the REC indicator and (unless hidden) the status window, connects the
  status window's `closeSignal` to `stop_result_thread`, connects `resultSignal` to
  `on_transcription_complete`, and calls `start()`. `on_activation` calls `stop_recording()` in
  `press_to_toggle` and `stop()` (via `stop_result_thread`) in `continuous`; `on_deactivation`
  calls `stop_recording()` in `hold_to_record`. `isRunning()` is used to decide whether a
  recording is in progress. `on_transcription_complete` starts a new thread in `continuous` mode.
- `src/whisperwriter/config_models.py` documents that VAD settings apply only in the two VAD modes.
- `src/whisperwriter/evalset/ui.py`, `src/whisperwriter/audio_player.py` mirror the 16 kHz mono int16 format in comments.
- Tests: `tests/test_config_rc4d.py` reads this file's source to check the sample rate is not taken
  from the config; `tests/test_licensing.py` lists it.
