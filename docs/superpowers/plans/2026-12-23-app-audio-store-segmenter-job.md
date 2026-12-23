# App audio capture: recording store, live segmenter, live job. Implementation plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax. One failing test at a time: see it fail for the expected reason, make it pass, then the next. Do not batch.

**Goal:** Everything between "PCM blocks arrive from a program" and "lines are in the transcript", without a device, a page or packaging (#216, #217, #218).

**Architecture:** The sound on the disk is the only truth. A writer appends PCM to `audio.wav`; a reader follows the growing file, resamples to 16 kHz mono and feeds an incremental segmenter; a worker thread sends sentences through the engine gate at a level between dictation and files; the GUI thread is the only writer of `transcript.json`. A second pass over windows replaces words, never lines or times.

**Tech stack:** Python 3.10+, numpy, soundfile, PySide6 (signals only), `unittest`. No new dependency.

**Spec:** `docs/superpowers/specs/2026-12-22-app-audio-design.md` (§5 to §9, §13)

## Global constraints (every task)

- Public repository: no host names, private paths, names of persons or of programs that somebody used, no recognised text in logs. A log line carries lengths, times and error codes only.
- New source files start with the two-line Apache-2.0 header (`tests/test_licensing.py`).
- `.claude/rules/pyside-pitfalls.md` and `tests-waiting.md` bind: a worker reports through an object without a parent that nobody deletes, as `job.JobEvents` does. No fixed sleep before an assertion.
- File transcripts do not change: same spans, same requests, same JSON bytes (format 1). The existing tests of `transcripts/` pass unchanged, except where a task names the test.
- Nothing here writes `corrections*.jsonl`, `recordings/index.tsv` or the daily statistics, and nothing sends sound or text anywhere but to the local engine.
- Every number the maintainer has not decided is a parameter with a named default in ONE place, marked `# provisional: maintainer's choice` (see "Open choices").
- Not touched by any task: `transcription.py`, `main.py`, `ui/`, `input_simulation.py`, `config_models.py`, `error_log.py`, `translations/`. If a task seems to need one, stop and report.
- Commits: `#216 ...`, `#217 ...`, `#218 ...`, imperative, only the files of the task.
- Run: `env -u DISPLAY -u WAYLAND_DISPLAY QT_QPA_PLATFORM=offscreen <venv python> -m unittest tests.<module> -v`

## Review focus

1. The program dies at any byte of the file: every whole sample frame on the disk is recovered, and no sentence is lost or doubled (T1, T6).
2. The user edits line 3 while line 40 arrives and while a second pass replaces lines 1 to 5: the edit wins, and indexes never move (T2, T5).
3. The source sends nothing for an hour, or only digital silence: no request, no line, and the lag shown is zero (T3, T4).
4. The engine is slower than the sound for the whole recording: nothing is dropped, memory stays bounded, and Stop ends it (T4).
5. The disk is full in the middle of a write: the file stays readable to the last whole frame and the reason is reported once (T1).

## Tasks and files

| Task | Issue | Owns | Needs |
|---|---|---|---|
| T1 Recording file | #216 | new `transcripts/session_audio.py`, `tests/test_session_audio.py` | none |
| T2 Store format 2 | #216 | `transcripts/store.py`, `tests/test_transcript_store.py`, new `tests/test_transcript_store_recordings.py` | none |
| T3 Live segmenter | #217 | new `transcripts/live_segmenter.py`, `tests/test_live_segmenter.py`; `segmenter.py` only to share helpers | none |
| T4 First pass | #218 | `engine_gate.py`, `transcripts/job.py`, new `transcripts/live_job.py`, their tests | interfaces of T1, T3 (fakes) |
| T5 Second pass | #218 | new `transcripts/second_pass.py`, `transcripts/context_window.py`, their tests | none |
| T6 Session | #216 #218 | new `transcripts/live_session.py`, `transcripts/queue.py`, their tests; joins T1 to T5 | all |

T1 to T5 run at the same time, each in its own worktree. T6 starts on their merge.

---

### T1: Recording file (#216)

**Interfaces, produced** (`whisperwriter/transcripts/session_audio.py`, no Qt):

```python
SYNC_EVERY_S = 5.0
MIN_FREE_BYTES = 500_000_000
STOP_LIMIT, STOP_DISK, STOP_FILE_FULL = 'limit', 'disk_full', 'file_full'

class SessionWriter:
    def __init__(self, path, rate, channels, *, max_s, sync_every_s=SYNC_EVERY_S,
                 min_free_bytes=MIN_FREE_BYTES, disk_usage=shutil.disk_usage,
                 fsync=os.fsync, monotonic=time.monotonic): ...
    frames: int                       # whole frames written
    seconds: float
    def append(self, pcm: bytes) -> str | None        # a STOP_* reason once, else None
    def append_silence(self, frames: int) -> str | None
    def close(self) -> None                            # writes the true length; idempotent

def repair(path) -> int                                # frames kept; header fixed from the file size
class GrowingReader:
    def __init__(self, path, *, start_at=0): ...       # start_at: a 16 kHz sample index
    position: int                                      # next 16 kHz sample that read() returns
    def read(self, max_samples) -> np.ndarray          # int16 mono 16 kHz; empty = nothing new yet
    def finish(self) -> np.ndarray                     # the resampler's tail, after the writer closed
    def close(self) -> None
def to_flac(wav_path, *, cancelled=lambda: False) -> str   # the .flac path; raises SessionAudioError
def clean_parts(folder) -> list[str]                   # removes *.part left by a crash
def bytes_needed(rate, channels, seconds) -> int       # WAV plus FLAC side by side
```

- WAV, PCM 16 bit, the source's rate and channels. While open, the header's data length is the largest whole-frame value that a 32-bit WAV can say; never updated until `close()`. `max_s=None`: no limit. A recording that may pass 4 GB reserves a chunk in its header (80 bytes, not 44) and becomes RF64 there (design §7, decided 2026-12-23). `STOP_FILE_FULL` is a file system that takes no more, as FAT32.
- A block may end inside a frame: the rest waits for the next block. Folder mode 0700 on POSIX.
- `GrowingReader` reads the bytes itself (the header again when the file passes 4 GB), only whole frames, uses `audio_clip.Resampler`, and never reads past what the writer has flushed.
- `to_flac`: write `audio.flac.part`, close, decode and compare every sample with the WAV in blocks, rename, only then remove the WAV. Any failure leaves the WAV and removes the part file. `transcription._RecordingWriter` does something alike for dictations; it is private to dictation and stays as it is.

**Tests:**
- [ ] `test_a_file_cut_at_any_byte_gives_every_whole_frame`: cut at each of 200 random offsets from the header on; `repair()` then `audio_clip.read_original` equals the prefix of the source. An offset inside the 44 header bytes: `SessionAudioError`, file untouched.
- [ ] `test_the_open_file_is_readable`: `audio_clip.read_original(path, 1.0, 0.5)` during writing is bit-exact. The same through FFmpeg when it is installed (`media.cut_clip`).
- [ ] `test_reader_equals_read_model`: random block sizes for writer and reader (seeded), 48 kHz stereo, 44.1 kHz mono, 16 kHz mono; concatenated reads plus `finish()` equal `audio_clip.read_model(path)` exactly; `start_at` gives the same tail.
- [ ] `test_disk_full_in_a_write`: a file object whose `write` raises ENOSPC after k bytes; `append` returns `'disk_full'` once, `close()` leaves a readable file of whole frames.
- [ ] `test_the_limit_stops_at_max_s`, the class `PastFourGigabytes` (injected size, and a sparse file for the real one: no gigabytes written), `test_fsync_at_most_every_5_s` (fake clock).
- [ ] `test_flac_that_differs_keeps_the_wav` (one flipped sample injected), `test_flac_ok_removes_the_wav`, `test_a_part_file_from_a_crash_is_removed_and_redone`.

### T2: Store format 2 (#216)

**Interfaces, produced** (`TranscriptStore`, `Transcript`):

```python
RECORDING = 'recording'               # a live status: read from disk it is INTERRUPTED
KIND_FILE, KIND_RECORDING = 'file', 'recording'
RECORDING_SAVE_INTERVAL_S = 10.0

# Transcript, new fields (defaults keep every present caller valid)
kind: str = KIND_FILE
audio: str = None                     # 'audio.wav' / 'audio.flac' / None: a file NAME in the folder
reviewed_s: float = 0.0               # how far the second pass is done
pending: list = []                    # [[start_s, end_s, first_cue, end_cue], ...] sentences not reviewed

store.create_recording(name, model, backend) -> Transcript   # folder made (0700), status RECORDING
store.folder(tid) -> str
store.set_audio(tid, file_name_or_None, duration_s) -> None
store.append_cues(tid, cues, processed_s, sentence=None)      # sentence=(start_s, end_s): also adds to pending
store.review(tid, texts: dict[int, str], reviewed_s, busy=()) -> list[int]   # the indexes changed
store.delete(ids) -> list[str]        # ids whose folder could not be removed
store.delete_audio(tid) -> bool
```

- A file transcript is written exactly as today, `"format": 1`, none of the new keys. Only a recording is format 2. `from_json` reads 1 and 2.
- For a recording `source_path` is computed from the folder and `audio`, never stored; `source_state` is `'ok'` when that file is there, else `'missing'`. `relocate` returns False for a recording.
- `review` replaces `recognized` only. It skips an index that has `edited`, a draft, or is in `busy`, skips an empty text, never changes the number of cues or their times, and in the same write moves `reviewed_s` and drops the sentences of `pending` that end at or before it.
- `delete`: when the folder stays, the transcript stays in the list and its id is returned. Callers that ignore the result keep working.
- While a recording runs, at most one write in 10 s; edits, status changes and `review` of a finished one at once.

**Tests:**
- [ ] `test_a_file_transcript_is_written_byte_for_byte_as_before`: compare with a JSON text pinned from origin/main.
- [ ] `test_format_2_round_trip`, `test_a_running_recording_read_from_disk_is_interrupted`, `test_the_present_reader_refuses_format_2` (the version check of format 1, copied into the test).
- [ ] `test_review_keeps_edits_drafts_and_the_busy_line`, `test_review_twice_gives_the_same`, `test_review_never_changes_count_or_times`.
- [ ] `test_a_folder_that_cannot_be_removed_is_reported_and_stays` (`shutil.rmtree` patched), `test_delete_audio_keeps_the_text`.
- [ ] `test_writes_at_most_every_10_s_while_recording` (fake clock).

### T3: Live segmenter (#217)

**Interfaces, produced** (`whisperwriter/transcripts/live_segmenter.py`, numpy only):

```python
FLOOR_WINDOW_S = 60.0                 # provisional: the noise floor comes from this much recent sound

class LiveSegmenter:
    def __init__(self, start_at=0): ...            # spans that end at or before it are not returned
    position: int                                  # 16 kHz samples taken so far
    settled: int                                   # no later span starts before this sample
    def push(self, samples) -> list[segmenter.Span]
    def finish(self) -> list[segmenter.Span]       # the last sentence at once; idempotent
```

- Same constants as `segmenter` (pause 500 ms, cap 10 s, padding 200 ms, island 250 ms, digital silence). Spans are absolute sample indexes, in order, never overlapping, at most `MAX_SENTENCE_S` long.
- A span is returned when it is certain: the pause after it reached 500 ms, or it reached the cap. The padding on its right may need up to 200 ms more: it must not reach into the next speech.
- **The result does not depend on the block sizes.** Decide per 30 ms frame, only from frames up to a fixed distance behind it; samples of an incomplete frame wait.
- The threshold follows recent sound. Before enough sound was heard it starts from `ABSOLUTE_FLOOR_DBFS`. Digital silence says nothing about the floor. No hard-coded loudness beyond the constants of `segmenter`.
- Memory is bounded for a recording of any length: levels, not samples. The caller reads the sound of a span from the file.
- The same input from sample 0 gives the same spans, so a resumed job feeds the sound again and passes `start_at`.

**Tests:**
- [ ] `test_block_sizes_do_not_matter`: the same 10 min of synthetic speech-like bursts with noise in blocks of 1 sample to 10 s (seeded, 100 ms and 10 s among them): exactly equal spans.
- [ ] `test_close_to_the_offline_cut`: bursts with clear pauses: as many spans as `split_sentences`, each edge within 90 ms. On noise that changes its level in the middle: print both, assert only that every burst is covered.
- [ ] `test_thirty_seconds_without_a_pause_are_cut_at_10_s`, `test_one_hour_of_digital_silence_gives_nothing`, `test_a_short_click_gives_nothing`.
- [ ] `test_latency`: a span is returned at most 0.8 s of sound after its last speech frame.
- [ ] `test_start_at_gives_the_tail_of_the_full_run`, `test_memory_is_bounded` (size of the held arrays after 4 h of synthetic levels), `test_finish_twice`.
- [ ] The tests of `segmenter` pass unchanged.

### T4: First pass (#218)

**Interfaces, produced:**

```python
# engine_gate.EngineGate
RECORDING = 'recording'
def recording(self, cancelled, poll_s=0.2)      # like transcript(), but goes before every waiting transcript()

# transcripts/live_job.py
class LiveEvents(QObject):
    waiting = Signal(str); engineChanged = Signal()
    sentence = Signal(object, float, object)     # list[TranscriptCue], processed_s, (start_s, end_s)
    reviewed = Signal(object, float)             # {cue index: text}, reviewed_s
    lag = Signal(float)                          # seconds of sound recorded but not transcribed
    finished = Signal(str, object)               # store.DONE / FAILED / CANCELLED, error or None

def run_live_job(reader, *, recording_ended, engine, unavailable, events, cancelled,
                 transcribe=None, gate=None, segmenter=None, read_span=None, resume_after_s=0.0,
                 context_window_s=None, second_pass=None, pending=(), cue_count=0,
                 clock=time.monotonic, wait=None): ...
```

- `reader` is T1's `GrowingReader`, `segmenter` T3's `LiveSegmenter`; use fakes with those interfaces until T6. `recording_ended()` turns true after the writer closed; then `reader.finish()`, `segmenter.finish()`, the rest, `finished`.
- `job.py`: move "send one sentence, wait for the engine, retry the same one" out of `_transcribe` into one function that both jobs use. No behaviour of file jobs changes.
- Order: dictation and rebuild, recording, file. A recording that waits blocks a file's NEXT sentence, never the one in progress.
- The worker holds only the sound of the sentence that it sends. When it falls behind, it does not read further ahead than the sentences it has queued; the file is the queue.
- Catch-up (design §8.2): when the first pass is more than one context window behind, send the collected sentences as one window; its lines come from the engine's own pieces. Behind a parameter `catch_up=True`.
- `second_pass` (T5's `SecondPass` or None: off): asked only when no sentence waits for the first pass and the gate is free.

**Tests** (fakes from `tests/transcript_job_support.py`; a reader fake that grows under the test's control):
- [ ] `test_dictation_then_recording_then_file` on the gate, with all three waiting; `test_a_holder_is_never_interrupted`; `set_paused` stops recording and file alike.
- [ ] `test_a_sentence_appears_while_the_recording_goes_on`, `test_stop_sends_the_last_sentence`, `test_resume_neither_loses_nor_repeats`.
- [ ] `test_the_engine_goes_away_in_a_sentence`: the same sentence is sent again once, its cues come once.
- [ ] `test_an_engine_slower_than_the_sound`: 10 min of sound, a clock-driven engine at 0.5 x: every sentence arrives, held samples stay under one window, and lag rises and falls.
- [ ] `test_silence_has_no_lag_and_no_request`, `test_api_mode_sends_nothing`.
- [ ] The tests of `job` and `queue` pass unchanged.

### T5: Second pass (#218, design §8.2, T8b)

**Interfaces, produced:**

```python
# transcripts/context_window.py
def context_window_s(model_path, backend, catalogue_value=None) -> float
    # whisper.cpp: n_audio_ctx * 0.02 from the model file's header; faster-whisper: chunk_length of
    # preprocessor_config.json; a catalogue value wins; unreadable: ContextWindowError

# transcripts/second_pass.py
WINDOW_MARGIN_S = 0.5
IDLE_FLUSH_S = 10.0
DIFFERENT_LIMIT = 0.5                 # provisional
class Sentence(NamedTuple): start: float; end: float; first_cue: int; end_cue: int
class SecondPass:
    def __init__(self, window_s, pending=()): ...
    def add(self, sentence: Sentence) -> None
    def next_window(self, now_s, ended) -> list[Sentence] | None
    def done(self, window) -> float                       # the new reviewed_s
def align(first_texts: list[str], second_text: str) -> list[str]     # one text for each line
def accept(first_texts, aligned) -> dict[int, str]                   # empty = keep the first pass
```

- A window is a run of whole sentences, at most `window_s - WINDOW_MARGIN_S` from the first start to the last end. It is ready when the next sentence would not fit, when speech stopped for 10 s, or when the recording ended. A window of one sentence is `done` without a request.
- `align` puts the second text on the first lines by edit distance over characters (Latin words stay whole). Joined with nothing between them, the lines give the second text back, whitespace aside.
- `accept`: a line that would become empty keeps its first text; when the whole window differs by more than half, all lines keep theirs.

**Tests:**
- [ ] `test_nothing_is_lost`: random pairs (seeded): `''.join(align(a, b))` equals `b` without whitespace; as many lines as before.
- [ ] `test_a_word_moves_to_the_line_of_its_neighbours`, mixed zh/English cases written by hand; `test_a_loop_or_an_empty_answer_changes_nothing`.
- [ ] `test_window_length_comes_only_from_the_engine`: a fake 12 s engine; no literal 30 in the module.
- [ ] `test_headers`: tiny synthetic ggml and `preprocessor_config.json` files; a cut-off file raises.
- [ ] `test_a_window_after_a_restart` from `pending` gives the same windows as without the restart.

### T6: Session (#216, #218)

**Interfaces, produced** (`transcripts/live_session.py`, GUI thread):

```python
class CaptureEvents: STARTED, SOURCE_GONE, SOURCE_BACK, TARGET_EXITED, VIOLATION, ERROR   # design 6.1
class LiveSession(QObject):
    changed = Signal(); finished = Signal(str, str)        # transcript id, status
    def __init__(self, store, capture, *, name, queue=None, live_text=False, second_pass=False, max_s, ...)
    def start(self) -> str; def stop(self); def state(self) -> SessionState
```

- `capture` is the design's interface: `start(source, on_pcm, on_event)`, `stop()`; here only a fake. PCM comes on the capture's thread and is only written to the file and measured (level).
- Default `live_text=False` (maintainer's decision 2: text after the stop): stop, close, then the WAV goes to `TranscriptQueue` as a file does today (`queue.add_recording(tid)`). `live_text=True` starts `run_live_job`.
- Silence is written by the clock when the source sends nothing. `VIOLATION`: stop at once, never restart. `ERROR`: restart once and fill the gap with silence, then stop. FLAC conversion after the text is done, on a low-priority thread.
- Restart of the program: `recover(store)` repairs each interrupted recording, removes part files, and offers it for `resume`; it never records again by itself.

**Tests:** each row of the table in design §7 and of §6.1 is one test with a fake capture; a child process that is killed (`SIGKILL`) while it records, then `recover` and `resume` in a new process: every sentence once; the privacy checks of §13 (no name, title or text in the captured log; no `corrections*.jsonl`; no request in API mode).

---

## Open choices (the maintainer's; the defaults are the design's proposals)

| Choice | Default used | Where |
|---|---|---|
| Longest recording | decided 2026-12-23: 4 h, and the settings offer "no limit" (`None`) | `LiveSession(max_s=)` |
| Second pass | off | `LiveSession(second_pass=)` |
| Text while recording | off (decided: after the stop) | `LiveSession(live_text=)` |
| Free disk space that stops a recording | decided 2026-12-23: 500 MB | `session_audio.MIN_FREE_BYTES` |
| Audio kept as | FLAC, original quality | T6 |
