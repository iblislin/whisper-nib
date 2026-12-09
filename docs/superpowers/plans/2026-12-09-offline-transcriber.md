# Offline Transcriber (「逐字稿」) Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Drop a meeting recording (MP4, MKV, M4A …) into a 「逐字稿」 window, get a correctable timed transcript stored by the app, and export all of it or a Shift-selected range as SRT / WebVTT / ASS / TXT, while dictation keeps priority over the shared engine (issue #14, milestone 0.3.0).

**Architecture:** A new `src/whisperwriter/transcripts/` package holds the pure parts (FFmpeg wrapper, sentence cutter, subtitle formats, transcript store) and the job pipeline. A new `engine_gate.py` is the one priority lock in front of the local engine: dictation, the transcriber and an engine rebuild all pass through it. The UI reuses `CorrectionPanel` through a data-source interface extracted from `CorrectionState`, so the dictation implementation keeps writing `corrections*.jsonl` and the transcript implementation never does. Windows ships a decode-only LGPL FFmpeg that CI builds from a pinned tarball; Linux uses the system `ffmpeg` on `PATH`.

**Tech Stack:** Python 3.12, PySide6 (Qt 6), numpy, the existing whisper.cpp (`whisper-server`, `response_format=verbose_json`) and faster-whisper engines, FFmpeg (subprocess, `-f s16le`), unittest, GitHub Actions (`.github/workflows/windows-msi.yml`), WiX 5.

**Spec:** `docs/superpowers/specs/2026-12-08-offline-transcriber-design.md` (approved 2026-12-08; binding). Read it before any task. Section numbers below (§5.3 …) refer to it.

## Global Constraints

- License: no GPL component in the MSI. FFmpeg is built `--disable-gpl --disable-nonfree`, decode-only, shared libraries (dynamic linking); the notices file carries its LGPL text, version, configure flags and source location; CI fails when `ffmpeg -buildconf` contains `--enable-gpl` or `--enable-nonfree` (§5.6). Never bundle PyAV or a full FFmpeg build (§2 反目標).
- The MSI must not double in size: the staged `ffmpeg\` folder stays under 20 MiB (spec estimate ≈10 MB).
- Transcription is local-engine only; `use_api: true` or no model → the window opens, 「開始」 is disabled with the reason; `server/` is not extended (§5.3.1).
- Dictation has priority: while a dictation records or transcribes, no new transcript request is sent; the request in flight is never interrupted (§5.3).
- An engine rebuild during a job waits for the sentence in flight, then the job continues on the new engine and the window shows one line 「設定已變更，後續段落使用新設定」 (§5.3.1).
- Nothing is written to the user's file system except on 「匯出…」 (§5.4). Transcripts live in `<local data dir>/transcripts/<id>/transcript.json`; no audio is stored.
- Edits in a transcript are NEVER written to `corrections.jsonl` / `corrections-weak.jsonl`, and the transcriber never calls `transcription.transcribe()` (which saves a WAV and appends to `recordings/index.tsv`) (§5.4).
- Post-processing for transcripts: content steps only — U+FFFD drop + strip, OpenCC with the keep list, replacements, exclamation-to-period, collapse punctuation, CJK–Latin spacing. Never `add_trailing_space`, `remove_trailing_period`, `remove_capitalization` (§5.4.1).
- One sentence ≤ 10 s; one cue ≤ 7 s; ≤ 2 lines of ≈20 full-width characters; export times are absolute times in the source file; TXT has no times (§5.3, §5.4, §5.4.1).
- UI: `.claude/rules/ui-design.md` — theme tokens only (no literal colours / px / ms), Phosphor icons only, Fomantic `ui table` for tabular data, framed window via `ui/window_base.Window`, every string through `translate()` / `QT_TRANSLATE_NOOP()` with a zh-TW entry. Names: zh-TW 「逐字稿」, English "Transcripts" (§9).
- Startup: nothing from `whisperwriter.transcripts` or the new window is imported at the top of `main.py`; the window is built lazily (`.claude/rules/startup-fast-paths.md`).
- Repo layout: code in `src/whisperwriter/`, tests in `tests/`, fixtures in `tests/fixtures/transcripts/`, developer scripts in `tools/` (`.claude/rules/repo-layout.md`). Every new source file starts with the two-line Apache-2.0 header (`tests/test_licensing.py`).
- Public repository: no host names, home paths, employer names or real recordings in code, tests, fixtures or docs. Fixtures are synthetic (tones, silence) or public-domain (`jfk.wav` from whisper.cpp's `samples/`, never committed).
- Commits: `<area>: <imperative description>` as in `git log` (e.g. `transcripts: add the sentence cutter`).
- Test commands: `PY` below is the development venv's interpreter (`docs/dev-setup.md`). Single module: `QT_QPA_PLATFORM=offscreen $PY -m unittest tests.<module> -v`. Whole suite: `$PY tools/run_tests_parallel.py` (wrapped as `docs/dev-setup.md` says). Each task ends with the whole suite green.

## Review Focus

1. **An edit made while the job is still appending cues.** The user corrects cue 3 while cues 40… arrive. Expected: both survive; nothing is lost on save. Pinned by a single-writer rule (only `TranscriptStore` on the GUI thread writes the JSON; the job only emits cues) — Task 4 `test_append_does_not_overwrite_an_edit` and Task 10 `test_edit_during_running_job_survives`.
2. **A source path with Chinese characters and spaces** (`D:\會議 錄影\第 3 次.mp4`). Expected: decodes, plays a clip, relocates. Task 3 `test_decode_non_ascii_path_with_spaces`.
3. **The app exits or crashes mid-job.** Expected: at the next start the transcript is listed as 「已中斷」 with its finished cues readable and a 「繼續」 that resumes after the last finished sentence; the temp PCM is swept. Task 4 `test_running_on_disk_loads_as_interrupted`, Task 8 `test_resume_skips_finished_sentences`, Task 3 `test_sweep_stale_temp_files`.
4. **Dictation hotkey, an Apply that rebuilds the engine, and a transcript sentence all at once.** Expected: no deadlock; dictation runs before the next sentence; the rebuild closes the old engine only after the sentence in flight. Task 5 `test_three_way_no_deadlock`, Task 9 `test_rebuild_waits_for_sentence_in_flight`.
5. **The source file was replaced by another file of the same name.** Expected: treated as missing (text only, 「找不到原始檔」), never plays the wrong audio. Task 4 `test_changed_size_or_mtime_is_missing`.

---

## File map

| File | Responsibility | Task |
|---|---|---|
| `src/whisperwriter/transcripts/__init__.py` | package marker (empty but for the header) | 1 |
| `src/whisperwriter/transcripts/subtitles.py` | `Cue`, cue shaping (≤7 s, line wrap), SRT/VTT/ASS/TXT writers, default export name | 1 |
| `src/whisperwriter/transcripts/segmenter.py` | energy-based sentence cutter over 16 kHz int16 PCM | 2 |
| `src/whisperwriter/transcripts/media.py` | find FFmpeg, probe duration, decode to temp raw PCM with progress/cancel, decode a clip, sweep temp | 3 |
| `src/whisperwriter/transcripts/store.py` | transcript JSON model, `transcripts_dir()`, `TranscriptStore` (create/list/load/save/delete/relocate) | 4 |
| `src/whisperwriter/engine_gate.py` | priority lock: dictation > rebuild > transcript; pause while recording | 5 |
| `src/whisperwriter/transcription.py` | `post_process_content`, `transcribe_timed` | 6, 9 |
| `src/whisperwriter/whispercpp_backend.py` | `verbose_json` request, `segments_from_verbose_json`, `transcribe_segments` | 6 |
| `src/whisperwriter/ui/correction_panel.py`, `src/whisperwriter/audio_player.py` | data-source interface; `AudioPlayer.setPcm` | 7 |
| `src/whisperwriter/transcripts/job.py`, `src/whisperwriter/transcripts/queue.py` | the per-file pipeline and the sequential queue | 8 |
| `src/whisperwriter/main.py` | gate wiring (Task 9); window, tray, exit, progress (Task 11) | 9, 11 |
| `src/whisperwriter/ui/transcript_source.py`, `src/whisperwriter/ui/transcripts_window.py`, `src/whisperwriter/ui/export_dialog.py` | the 「逐字稿」 window | 10 |
| `src/whisperwriter/tray.py`, `src/whisperwriter/ui/app_window.py`, `translations/*.ts` | entry points | 11 |
| `packaging/windows/build-ffmpeg.sh`, `packaging/windows/ci.py`, `packaging/windows/notices.py`, `.github/workflows/windows-msi.yml`, `LICENSING.md` | decode-only LGPL FFmpeg | P1 |
| `src/whisperwriter/selftest.py`, `packaging/windows/ci.py`, workflow | CI decode smoke of the frozen app | P2 |
| `tests/fixtures/transcripts/`, `tools/make_transcript_fixtures.py` | synthetic media fixtures | 3 |
| `docs/transcriber-report.md`, `CHANGELOG.md`, `README.md`, `README.en.md` | measurements and user docs | 12 |

## Order and parallelism

```
Group A (parallel; no shared files):  T1  T2  T3  T4  T5  T6  T7  P1
Group B (parallel, after A):          T8 (needs T1-T4, T6)   T9 (needs T5, T6)   P2 (needs T3, P1)
Then sequential:                      T10 (needs T7, T8)  ->  T11 (needs T9, T10, P1)  ->  T12
```

Shared-file notes: `transcription.py` is touched by T6 then T9 (sequenced). `ci.py` and the workflow by P1 then P2 (sequenced). `translations/*.ts` by T10 then T11 (sequenced). `main.py` by T9 then T11 (sequenced). The app stays releasable after every task: nothing is reachable from the UI until T11, and T11 waits for P1 so the Windows build has its FFmpeg before the menu item appears.

---

### Task 1: Subtitle cues and the four export formats

**Files:**
- Create: `src/whisperwriter/transcripts/__init__.py`, `src/whisperwriter/transcripts/subtitles.py`
- Test: `tests/test_transcript_subtitles.py`

**Interfaces:**
- Produces:
  - `Cue = namedtuple('Cue', 'start end text')` — seconds (float, absolute in the source), text without times.
  - `MAX_CUE_S = 7.0`, `LINE_WIDTH = 20.0` (full-width units; an ASCII char counts 0.5), `MAX_LINES = 2`, `PARAGRAPH_GAP_S = 2.0`.
  - `text_width(text: str) -> float`
  - `shape_cue(start: float, end: float, text: str) -> list[Cue]` — splits a cue longer than `MAX_CUE_S` or wider than `MAX_LINES * LINE_WIDTH` into the fewest pieces that satisfy both; break points are the punctuation nearest the proportional character position (fallback: the exact position); times are distributed by character share (§5.3 "依字數比例").
  - `wrap_lines(text: str) -> list[str]` — ≤ `MAX_LINES` lines, breaking after punctuation (`，。！？、；：,.!?;:`) nearest the middle, else at `LINE_WIDTH`.
  - `to_srt(cues) -> str`, `to_vtt(cues) -> str`, `to_ass(cues) -> str`, `to_txt(cues) -> str`
  - `FORMATS = {'srt': ..., 'vtt': ..., 'ass': ..., 'txt': ...}` mapping to `(writer, extension, bom: bool)`; `encode(fmt, cues) -> bytes` (UTF-8, BOM per `FORMATS`).
  - `default_export_name(source_name: str, fmt: str, cues, whole: bool) -> str` — `<stem>.<ext>`; a range adds `_HHMMSS-HHMMSS` from the first cue's start and the last cue's end.

- [ ] **Step 1: Write the failing tests** (one per behaviour, run after each, TDD one at a time)

```python
def test_srt_hour_crossing_timecodes(self):
    out = subtitles.to_srt([Cue(3599.5, 3601.25, '跨小時')])
    self.assertIn('00:59:59,500 --> 01:00:01,250', out)
    self.assertTrue(out.startswith('1\n'))

def test_vtt_header_and_dot_millis(self):
    out = subtitles.to_vtt([Cue(1.0, 2.5, 'a')])
    self.assertTrue(out.startswith('WEBVTT\n\n'))
    self.assertIn('00:00:01.000 --> 00:00:02.500', out)

def test_ass_centisecond_times_and_bottom_centre_style(self):
    out = subtitles.to_ass([Cue(61.234, 62.0, '甲')])
    self.assertIn('Dialogue: 0,0:01:01.23,0:01:02.00,Default,,0,0,0,,甲', out)
    self.assertRegex(out, r'Style: Default,[^,]+,\d+,.*,2,')   # Alignment 2 = bottom centre

def test_txt_no_times_and_blank_line_after_long_pause(self):
    out = subtitles.to_txt([Cue(0, 1, '一'), Cue(1.5, 2, '二'), Cue(4.1, 5, '三')])
    self.assertEqual(out, '一\n二\n\n三\n')

def test_shape_cue_never_longer_than_seven_seconds(self):
    cues = subtitles.shape_cue(10.0, 26.0, '第一句話很長，第二句話也很長，第三句話更長。')
    self.assertTrue(all(c.end - c.start <= 7.0 + 1e-9 for c in cues))
    self.assertEqual((cues[0].start, cues[-1].end), (10.0, 26.0))
    self.assertEqual(''.join(c.text for c in cues), '第一句話很長，第二句話也很長，第三句話更長。')

def test_shape_cue_breaks_at_punctuation(self):
    cues = subtitles.shape_cue(0.0, 9.0, '前半段說完了，後半段接著說')
    self.assertTrue(cues[0].text.endswith('，'))

def test_wrap_lines_at_most_two(self):
    self.assertLessEqual(len(subtitles.wrap_lines('字' * 40)), 2)

def test_range_export_name(self):
    cues = [Cue(3723.0, 3725.0, 'a'), Cue(3726.0, 3730.0, 'b')]
    self.assertEqual(subtitles.default_export_name('會議.mp4', 'srt', cues, whole=False),
                     '會議_010203-010210.srt')
    self.assertEqual(subtitles.default_export_name('會議.mp4', 'txt', cues, whole=True), '會議.txt')

def test_encode_bom_per_format(self):
    self.assertTrue(subtitles.encode('srt', [Cue(0, 1, 'a')]).startswith(b'\xef\xbb\xbf'))
    self.assertFalse(subtitles.encode('vtt', [Cue(0, 1, 'a')]).startswith(b'\xef\xbb\xbf'))
```

- [ ] **Step 2:** Run `QT_QPA_PLATFORM=offscreen $PY -m unittest tests.test_transcript_subtitles -v` — expect FAIL (`ModuleNotFoundError`).
- [ ] **Step 3: Implement `subtitles.py`.** Timecodes are rounded (not truncated) to the format's precision, and a cue's end is never before its start after rounding. ASS: `[Script Info]` with `PlayResX: 1920`, `PlayResY: 1080`, `WrapStyle: 0`; one `Default` style: font `Microsoft JhengHei` (players substitute when absent), size 54, white primary, black outline 2, shadow 0, `Alignment 2`, `MarginV 40`; line breaks inside a cue are `\N` (ASS), `\n` (SRT/VTT). BOM: SRT and ASS on, VTT and TXT off — provisional, Task 12 confirms against players. Writers call `wrap_lines` for SRT/VTT/ASS; TXT joins a cue's text on one line.
- [ ] **Step 4:** Rerun the module — expect all PASS; then the whole suite.
- [ ] **Step 5: Commit** `transcripts: add subtitle cue shaping and SRT/VTT/ASS/TXT writers`.

---

### Task 2: Sentence cutter

**Files:**
- Create: `src/whisperwriter/transcripts/segmenter.py`
- Test: `tests/test_transcript_segmenter.py`

**Interfaces:**
- Produces:
  - `Span = namedtuple('Span', 'start end')` — sample indices in the 16 kHz stream, `end` exclusive.
  - Constants (§5.3, provisional, Task 12 tunes): `SAMPLE_RATE = 16000`, `FRAME_MS = 30`, `SILENCE_MS = 500`, `MAX_SENTENCE_S = 10.0`, `PAD_MS = 200`, `MIN_SPEECH_MS = 250`, `FLOOR_PERCENTILE = 10`, `ABOVE_FLOOR_DB = 10.0`, `ABSOLUTE_FLOOR_DBFS = -55.0`.
  - `frame_levels(samples: np.ndarray) -> np.ndarray` — dBFS per 30 ms frame; works on a `numpy.memmap` without copying the whole array (iterate in blocks of ≤ 60 s).
  - `split_sentences(samples: np.ndarray, start_at: int = 0) -> list[Span]` — speech frames are those above `max(floor + ABOVE_FLOOR_DB, ABSOLUTE_FLOOR_DBFS)`, where `floor` is the `FLOOR_PERCENTILE` percentile of all frame levels; gaps shorter than `SILENCE_MS` are bridged; islands shorter than `MIN_SPEECH_MS` that are not bridged are dropped; a span longer than `MAX_SENTENCE_S` is cut at its longest internal pause (recursively), else hard-cut every `MAX_SENTENCE_S`; each span is padded by `PAD_MS` on both sides, clamped to the stream and to the midpoint of the gap with its neighbour. `start_at` skips every span that ends at or before that sample (used by resume, Task 8).

- [ ] **Step 1: Write the failing tests** (synthetic signals built in the test: a 440 Hz tone at -20 dBFS for "speech", -70 dBFS noise for "silence")

```python
def test_two_tones_split_at_the_pause(self):
    sig = concat(tone(2.0), silence(1.0), tone(3.0))
    spans = segmenter.split_sentences(sig)
    self.assertEqual(len(spans), 2)
    self.assertAlmostEqual(spans[1].start / 16000, 3.0 - 0.2, delta=0.04)

def test_no_silence_hard_cut_at_ten_seconds(self):
    spans = segmenter.split_sentences(tone(25.0))
    self.assertTrue(all((s.end - s.start) / 16000 <= 10.0 + 1e-9 for s in spans))
    self.assertEqual(spans[0].start, 0); self.assertEqual(spans[-1].end, 25 * 16000)

def test_long_sentence_cut_at_longest_internal_pause(self):
    sig = concat(tone(6.0), silence(0.3), tone(6.0))   # 0.3 s < SILENCE_MS: one island of 12.3 s
    spans = segmenter.split_sentences(sig)
    self.assertEqual(len(spans), 2)
    self.assertAlmostEqual(spans[0].end / 16000, 6.15, delta=0.25)

def test_all_silence_gives_no_spans(self):
    self.assertEqual(segmenter.split_sentences(silence(5.0)), [])

def test_very_short_file(self):
    self.assertEqual(len(segmenter.split_sentences(tone(0.4))), 1)

def test_short_click_is_dropped(self):
    self.assertEqual(segmenter.split_sentences(concat(silence(2), tone(0.06), silence(2))), [])

def test_padding_never_overlaps_neighbour(self):
    spans = segmenter.split_sentences(concat(tone(1), silence(0.6), tone(1)))
    self.assertLessEqual(spans[0].end, spans[1].start)

def test_start_at_skips_finished_spans(self):
    sig = concat(tone(2.0), silence(1.0), tone(3.0))
    first = segmenter.split_sentences(sig)[0]
    self.assertEqual(len(segmenter.split_sentences(sig, start_at=first.end)), 1)

def test_memmap_input(self):   # write the signal to a temp .pcm, np.memmap it, same spans
    ...
```

- [ ] **Step 2:** Run `QT_QPA_PLATFORM=offscreen $PY -m unittest tests.test_transcript_segmenter -v` — FAIL.
- [ ] **Step 3:** Implement with numpy only (no faster-whisper, no Silero: the Windows build has neither in Python).
- [ ] **Step 4:** Module PASS, whole suite PASS.
- [ ] **Step 5: Commit** `transcripts: add the energy-based sentence cutter`.

---

### Task 3: FFmpeg wrapper and media fixtures

**Files:**
- Create: `src/whisperwriter/transcripts/media.py`, `tools/make_transcript_fixtures.py`, `tests/fixtures/transcripts/` (committed outputs: `tones.mp4` (AAC), `tones.mkv` (Opus or Vorbis, whichever the generating FFmpeg can encode), `tones.m4a`, `tones.mp3` if the generating FFmpeg has an MP3 encoder, `tones.wav`, `tones.flac`, `tones.ogg`, `two-tracks.mkv` (track 0 = tones, track 1 = silence), `video-no-audio.mp4`; each ≤ 100 KB, 6 s, pattern = 1 s tone / 1 s silence / 2 s tone / 2 s silence), `tests/fake_ffmpeg.py`
- Test: `tests/test_transcript_media.py`

**Interfaces:**
- Produces:
  - `FFMPEG_ENV = 'WHISPERNIB_FFMPEG'`
  - `ffmpeg_path(frozen=None, executable=None, environ=None) -> str | None` — frozen: `<install dir>/ffmpeg/ffmpeg.exe` when it exists (`app_paths.install_dir`); otherwise `$WHISPERNIB_FFMPEG` when set and a file; otherwise `shutil.which('ffmpeg')`; else `None`.
  - `class MediaError(Exception)` with `kind` in `('no_ffmpeg', 'no_audio', 'decode_failed', 'cancelled')` and a one-line `detail`.
  - `probe_duration(path: str, ffmpeg: str) -> float | None` — runs `ffmpeg -nostdin -hide_banner -i <path>`, parses `Duration: HH:MM:SS.xx` from stderr (`N/A` → `None`); raises `MediaError('no_audio')` when stderr lists no `Audio:` stream.
  - `decode_to_pcm(path, ffmpeg, out_path, on_progress: Callable[[float], None], cancelled: Callable[[], bool]) -> int` — command `[ffmpeg, '-nostdin', '-hide_banner', '-v', 'error', '-i', path, '-map', '0:a:0', '-vn', '-ac', '1', '-ar', '16000', '-f', 's16le', '-progress', 'pipe:1', '-nostats', out_path]`; reports `out_time_us` seconds; polls `cancelled()` between progress lines and terminates (kill after 2 s) when true; returns the sample count (`size // 2`). Maps `Stream map '0:a:0' matches no streams` → `no_audio`, other non-zero exits → `decode_failed` with ffmpeg's last stderr line. Spawned like `whisper-server`: `pdeathsig.spawn` on Linux, `creationflags=CREATE_NO_WINDOW` and `win_job.bind_to_app` on Windows.
  - `decode_clip(path, ffmpeg, start_s: float, duration_s: float) -> bytes` — `-ss` before `-i` (fast seek), same mapping, to `pipe:1`; 16 kHz mono s16le bytes.
  - `temp_pcm_path() -> str` — `<tempfile.gettempdir()>/whispernib-transcript-<pid>-<uuid>.pcm`
  - `sweep_stale_temp(alive=pid_alive) -> int` — removes `whispernib-transcript-*.pcm` whose pid is not alive.
- `tests/fake_ffmpeg.py`: a stand-in executable (like `tests/fake_whisper_server.py`) whose behaviour is picked by `--fake-control <json>` (write N bytes with progress lines, exit with a given stderr and code, hang until killed).

- [ ] **Step 1: Generate fixtures.** `tools/make_transcript_fixtures.py --ffmpeg <full ffmpeg> --out tests/fixtures/transcripts` (synthetic tones via `lavfi` `sine` and `anullsrc`; print each file's size and duration). Commit the outputs; the tool documents that it needs a full (encoder-capable) FFmpeg and is a developer tool.
- [ ] **Step 2: Write the failing tests**, one at a time:
  - unit (fake ffmpeg, always run): `test_ffmpeg_path_frozen_prefers_install_dir`, `test_ffmpeg_path_env_override`, `test_ffmpeg_path_none_when_missing`, `test_duration_parsed_from_stderr`, `test_duration_na_is_none`, `test_progress_reported_from_out_time_us`, `test_cancel_terminates_and_raises_cancelled`, `test_no_stream_maps_to_no_audio`, `test_failure_carries_last_stderr_line`, `test_sweep_stale_temp_files` (a file named for a dead pid is removed, one for `os.getpid()` is kept).
  - real ffmpeg (`ffmpeg_path()` must find one; when it does not, the test FAILS with "install ffmpeg (docs/dev-setup.md)" — it is never skipped): `test_decodes_every_fixture` (sample count within 0.05 s of 6 s for each file), `test_first_audio_track_is_used` (`two-tracks.mkv` → the tone track: max level > -30 dBFS), `test_video_without_audio_is_no_audio`, `test_decode_non_ascii_path_with_spaces` (copy `tones.mp4` to `<tmp>/會議 錄影/第 3 次.mp4`), `test_decode_clip_seeks` (clip at 2.0 s for 1.0 s is tone, at 1.0 s is silence).
- [ ] **Step 3:** Run `QT_QPA_PLATFORM=offscreen $PY -m unittest tests.test_transcript_media -v` — FAIL.
- [ ] **Step 4:** Implement `media.py`; add `ffmpeg` to the system packages in `docs/dev-setup.md`.
- [ ] **Step 5:** Module PASS, whole suite PASS.
- [ ] **Step 6: Commit** `transcripts: add the FFmpeg wrapper and synthetic media fixtures`.

---

### Task 4: Transcript store

**Files:**
- Create: `src/whisperwriter/transcripts/store.py`
- Test: `tests/test_transcript_store.py`

**Interfaces:**
- Consumes: `subtitles.Cue` (Task 1).
- Produces:
  - `transcripts_dir(environ=None) -> str` — `<parent>/transcripts`, `parent` chosen exactly as `models.model_dirs()` chooses the models folder's parent (`app_paths.local_data_dir_candidates(LOCALAPPDATA)` else `app_paths.user_data_dir_candidates`), first candidate. (The spec's `%LOCALAPPDATA%\WhisperWriter\` predates the rename; the rename rule decides the folder name.)
  - `FORMAT = 1`; statuses `QUEUED, RUNNING, DONE, FAILED, CANCELLED, INTERRUPTED`.
  - `@dataclass TranscriptCue: start: float, end: float, recognized: str, edited: str | None = None` with `text` property (`edited` if not None else `recognized`) and `as_cue() -> Cue`.
  - `@dataclass Transcript: id, created, source_path, source_name, source_size, source_mtime, duration_s, model, backend, status, error, processed_s, cues: list[TranscriptCue], drafts: dict[int, str]`; `to_json() -> dict`, `from_json(d) -> Transcript`.
  - `class TranscriptStore(QObject)` (GUI thread only — the single writer): signals `listChanged()`, `transcriptChanged(str id)`; methods `create(source_path, duration_s, model, backend) -> Transcript`, `list() -> list[Transcript]` (newest first; unreadable files are skipped and logged, never raised), `load(id) -> Transcript`, `append_cues(id, cues: list[TranscriptCue], processed_s: float)`, `set_status(id, status, error=None)`, `set_edit(id, index, text)` (`edited = None` when `text == recognized`), `set_draft(id, index, text | None)`, `delete(ids: list[str])`, `source_state(t) -> 'ok' | 'missing'` (missing when the path is gone or size/mtime differ), `relocate(id, new_path, duration_s) -> bool` (accepts only an equal size and a duration within 0.5 s; updates path/name/mtime). Saves are atomic (`<file>.tmp` + `os.replace`, as `load_times.py`), coalesced: at most one write per `SAVE_INTERVAL_S = 2.0` while RUNNING, immediate on status change, edit, delete.
  - On `load`/`list`, a file whose status is `RUNNING` or `QUEUED` is reported as `INTERRUPTED` (no worker can own it at start-up).

- [ ] **Step 1: Write the failing tests:** `test_create_lists_newest_first`, `test_roundtrip_json`, `test_transcripts_dir_follows_models_parent` (fake `LOCALAPPDATA` with a legacy `WhisperWriter/models` → `WhisperWriter/transcripts`; empty → `WhisperNib/transcripts`; no `LOCALAPPDATA` → user data dir), `test_append_does_not_overwrite_an_edit` (edit cue 0, append cue 1, reload: edit kept), `test_edit_back_to_recognized_clears_edited`, `test_running_on_disk_loads_as_interrupted`, `test_changed_size_or_mtime_is_missing`, `test_relocate_rejects_different_size_or_duration`, `test_delete_removes_folder`, `test_corrupt_file_is_skipped`, `test_never_writes_corrections_files` (set `WHISPER_RECORDINGS_DIR` to a temp dir, do every write operation, assert the temp dir stays empty).
- [ ] **Step 2:** Run `QT_QPA_PLATFORM=offscreen $PY -m unittest tests.test_transcript_store -v` — FAIL.
- [ ] **Step 3:** Implement.
- [ ] **Step 4:** Module PASS, whole suite PASS.
- [ ] **Step 5: Commit** `transcripts: add the transcript store`.

---

### Task 5: Engine priority gate

**Files:**
- Create: `src/whisperwriter/engine_gate.py`
- Test: `tests/test_engine_gate.py`

**Interfaces:**
- Produces:
  - `class EngineGate` (thread-safe, `threading.Condition`):
    - `dictation()` — context manager; registers as waiting first, then waits until the engine is free; while any dictation waits, no transcript may enter.
    - `exclusive()` — context manager for an engine rebuild; same priority as dictation (waits only for the holder in flight).
    - `transcript(cancelled: Callable[[], bool], poll_s: float = 0.2)` — context manager yielding `True` once entered, `False` if `cancelled()` became true while waiting; enters only when nobody holds the gate, no dictation/rebuild waits, and the gate is not paused.
    - `set_paused(reason: str, paused: bool)` — the transcript side waits while any reason is set (reason `'dictation'` in Task 9).
    - `state() -> dict` (`holder`, `waiting_dictation`, `paused_reasons`) for the window's status line and tests.
  - `GATE = EngineGate()` — the process-wide instance.

- [ ] **Step 1: Write the failing tests** (threads + `threading.Event`, every wait bounded by a 5 s timeout so a deadlock fails instead of hanging): `test_dictation_enters_before_next_transcript`, `test_transcript_in_flight_is_not_interrupted` (dictation waits until the transcript block exits), `test_paused_blocks_transcript_not_dictation`, `test_cancel_while_waiting_returns_false`, `test_exclusive_waits_for_holder`, `test_three_way_no_deadlock` (transcript holds; dictation and exclusive both arrive; release; both run before the next transcript; order between them is FIFO).
- [ ] **Step 2:** Run `QT_QPA_PLATFORM=offscreen $PY -m unittest tests.test_engine_gate -v` — FAIL.
- [ ] **Step 3:** Implement. Not wired anywhere yet.
- [ ] **Step 4:** Module PASS, whole suite PASS.
- [ ] **Step 5: Commit** `engine_gate: add the dictation-first engine lock`.

---

### Task 6: Timed transcription from both engines

**Files:**
- Modify: `src/whisperwriter/whispercpp_backend.py` (`build_request_fields`, `WhisperCppBackend.transcribe`; new `segments_from_verbose_json`, `WhisperCppBackend.transcribe_segments`), `src/whisperwriter/transcription.py` (split `post_process_transcription`; refactor `transcribe_local`; new `transcribe_timed`), `tests/fake_whisper_server.py` (answer `response_format=verbose_json`)
- Test: `tests/test_whispercpp_backend.py` (extend), `tests/test_transcribe_timed.py` (new)

**Interfaces:**
- Produces:
  - `whispercpp_backend.build_request_fields(opts, prompt_tokens, response_format='text')` — `verbose_json` additionally sends `('no_language_probabilities', 'true')` (server.cpp v1.9.6 otherwise runs a language auto-detect per request; the field is read per request at server.cpp:627).
  - `whispercpp_backend.segments_from_verbose_json(body: str) -> list[tuple[float, float, str]]` — from `segments[].start/end/text` (seconds; server.cpp v1.9.6 lines 1101-1110 write `t0 * 0.01`); a segment without times (when `no_timestamps`) raises `WhisperCppError`.
  - `WhisperCppBackend.transcribe_segments(audio, sample_rate=16000) -> list[tuple[float, float, str]]` — the same retry / GPU→CPU fallback / logging as `transcribe`; both share one private `_request(audio, sample_rate, response_format)` so the fallback logic exists once.
  - `transcription.post_process_content(text: str) -> str` — the content steps of §5.4.1; `post_process_transcription(text)` becomes `post_process_content` + the three typing steps, output unchanged (`tests/rewrite_specs/test_transcription_spec.py` must pass untouched).
  - `transcription.TimedText = namedtuple('TimedText', 'start end text')`
  - `transcription.transcribe_timed(audio_data, local_model, context=None) -> list[TimedText]` — local engine only (raises `RuntimeError('transcripts need the local engine')` when `use_api`); times relative to `audio_data`; text post-processed with `post_process_content`; empty texts dropped. whisper.cpp: same options/hotword path as `transcribe_local` (shared private helper), then `transcribe_segments`; the context is dropped when the backend's `prompt_source` is `'server probe'` (each distinct prompt would cost an extra full-window request). faster-whisper: `without_timestamps=False` regardless of the config. Never saves audio, never writes `index.tsv`/`decode-log`, never updates daily stats; it clears its decode note (`decode_log.take_note()`).

- [ ] **Step 1: Failing tests**, one at a time:
  - `test_verbose_json_request_fields` (response_format and no_language_probabilities present; `text` requests unchanged),
  - `test_segments_from_verbose_json` (body copied from the shape at server.cpp v1.9.6 lines 1074-1110),
  - `test_transcribe_segments_against_fake_server` (fake server `segments` control → parsed tuples),
  - `test_transcribe_segments_restarts_once_on_dead_server` (reuse the `die_times` control),
  - `test_post_process_content_skips_typing_steps` (`remove_trailing_period`, `add_trailing_space`, `remove_capitalization` all on: `'Hello.'` stays `'Hello.'`; OpenCC/replacements still applied),
  - `test_transcribe_timed_faster_whisper_forces_timestamps` (fake model records kwargs),
  - `test_transcribe_timed_writes_no_recording` (temp `WHISPER_RECORDINGS_DIR` stays empty),
  - `test_transcribe_timed_refuses_api_mode`.
- [ ] **Step 2:** Run `QT_QPA_PLATFORM=offscreen $PY -m unittest tests.test_transcribe_timed tests.test_whispercpp_backend tests.rewrite_specs.test_transcription_spec -v` — new tests FAIL, old ones PASS.
- [ ] **Step 3:** Implement.
- [ ] **Step 4:** Same command PASS; whole suite PASS.
- [ ] **Step 5: Commit** `transcription: add timed segments from whisper.cpp and faster-whisper`.

---

### Task 7: Correction panel data-source interface

**Files:**
- Modify: `src/whisperwriter/ui/correction_panel.py`, `src/whisperwriter/audio_player.py`
- Test: `tests/test_correction_panel.py` (extend), `tests/test_audio_player.py` (extend); `tests/test_correction_popup.py`, `tests/test_correction_history.py`, `tests/test_correction_sessions.py` must pass unchanged.

**Interfaces:**
- Produces (§5.5 "把修正面板的資料來源抽成介面"):
  - `AudioPlayer.setPcm(pcm: bytes, rate: int, channels: int = 1, label: str | None = None) -> None` — loads in-memory 16-bit PCM like `setSource` (`source()` returns `label`).
  - `class CorrectionSource(QObject)` — the interface the panel talks to; signals `historyChanged`, `labelChanged(str)`, `draftTyped(str, str, object)`; attributes `entries: list[tuple[str, str]]` (key, original text), `statuses`, `committed`, `drafts`; methods:
    - `reload()`
    - `layout() -> list[tuple]` (what `session_layout` returns today)
    - `display_text(key, original) -> str`, `row_label(key, text) -> str`
    - `load_audio(key, done: Callable[[str, bytes | str | None, str], None])` — calls `done(key, data, message)` with a WAV path, raw 16 kHz PCM bytes, or `None` and a message; may call back later (off the GUI thread work is the source's job; the panel ignores a callback whose key is no longer shown).
    - `record(key, original, new, verified: bool, strong: bool) -> str | None` — persists a submission and returns the status action (or `None` for nothing recorded).
    - capability flags: `can_verify: bool` (the 標註 button), `multi_select: bool` (Shift range, `QAbstractItemView.ExtendedSelection`), `pastes: bool` default for the panel.
  - `CorrectionState` becomes the dictation implementation of `CorrectionSource`, keeping its name, its signals and its behaviour: it alone calls `record_edit` / `record_verified` / `record_weak` (the `corrections*.jsonl` writers). The panel no longer calls those functions or `audio_path` directly.
  - `CorrectionPanel.selected_keys() -> list[str]` (in list order), and the panel hides `verify_button` when `not state.can_verify`.

- [ ] **Step 1: Failing tests:** `test_panel_with_custom_source_never_calls_record_functions` (a stub source; patch `correction_panel.record_edit/record_verified/record_weak` to fail if called; submit an edit; the stub's `record` got it), `test_panel_plays_pcm_from_source`, `test_panel_ignores_stale_audio_callback`, `test_shift_click_selects_range_when_multi_select`, `test_verify_button_hidden_without_can_verify`, `test_set_pcm_duration_and_samples` (audio player).
- [ ] **Step 2:** Run `QT_QPA_PLATFORM=offscreen $PY -m unittest tests.test_correction_panel tests.test_audio_player tests.test_correction_popup tests.test_correction_history tests.test_correction_sessions -v` — new FAIL, existing PASS.
- [ ] **Step 3:** Refactor: move the dictation-specific calls into `CorrectionState` methods; the panel's `_load_audio`, `submit`, `label_only`, `_rebuild`, `_add_row` go through the source.
- [ ] **Step 4:** Same command PASS; whole suite PASS (the popup and the main window's 「修正」 page behave as before).
- [ ] **Step 5: Commit** `correction_panel: read and write through a data-source interface`.

---

### Task 8: Job pipeline and queue

**Files:**
- Create: `src/whisperwriter/transcripts/job.py`, `src/whisperwriter/transcripts/queue.py`
- Test: `tests/test_transcript_job.py`, `tests/test_transcript_queue.py`

**Interfaces:**
- Consumes: `media.*` (T3), `segmenter.split_sentences` (T2), `subtitles.shape_cue` (T1), `store.TranscriptStore`, `TranscriptCue` (T4), `engine_gate.GATE` (T5), `transcription.transcribe_timed` (T6).
- Produces:
  - `job.run_job(source_path, *, ffmpeg, engine: Callable[[], object | None], unavailable: Callable[[], str | None], transcribe=transcription.transcribe_timed, gate=engine_gate.GATE, events: JobEvents, cancelled: Callable[[], bool], resume_after_s: float = 0.0) -> None` — worker-thread body:
    1. `sweep` is not its job; `decode_to_pcm` to `temp_pcm_path()` (phase `'decoding'`, progress = out_time / duration), memmap it;
    2. `split_sentences(samples, start_at=int(resume_after_s * 16000))`;
    3. per span: `with gate.transcript(cancelled) as entered:` (return on `False`); inside, `model = engine()`; when `None`, leave the gate, emit `waiting(reason)` with `unavailable()` (`'api'`, `'no_model'`, `'reloading'`, `'error'`), sleep `0.5 s` and retry the same span (§5.3.1: a mid-job switch pauses, it does not fail the job); when `model` is not the previous model, emit `engineChanged()`; call `transcribe(samples[span], model, context=<last cue text>)`; outside the gate, offset by `span.start / 16000`, clamp each piece to `[span.start, span.end]` and to the previous cue's end (monotonic), run `shape_cue` on each, emit `cues(list[TranscriptCue], processed_s=span.end / 16000)`;
    4. always delete the temp PCM (`finally`), then emit `finished(status, error)`.
  - `class JobEvents(QObject)` — signals `phase(str)`, `progress(float processed_s, float total_s)`, `waiting(str)`, `engineChanged()`, `cues(object, float)`, `finished(str, object)`; emitted from the worker, delivered queued to the GUI thread.
  - `queue.TranscriptQueue(QObject)` — GUI-thread owner of the queue: `add(paths: list[str])`, `cancel(id)`, `resume(id)` (re-queues an `INTERRUPTED` transcript with `resume_after_s = processed_s`), `active() -> bool`, `cancel_all()`; runs one `threading.Thread` at a time in FIFO order; is the only caller of `TranscriptStore` writes for jobs (single writer, Review Focus 1); signals `queueChanged()`, `jobProgress(str id, float, float)`, `jobFinished(str id, str status)`, `engineNotice(str)`. Remaining-time estimate: processed audio seconds per wall second over the last 60 s of the transcription phase.

- [ ] **Step 1: Failing tests** with a fake ffmpeg (Task 3's `tests/fake_ffmpeg.py` writing a synthetic tone pattern), a fake `transcribe` returning one `TimedText` per call (text = span index) and the real `EngineGate`:
  - `test_cues_are_absolute_and_monotonic`,
  - `test_no_cue_longer_than_seven_seconds` (fake engine returns one 9.8 s segment),
  - `test_context_is_previous_cue_text`,
  - `test_paused_gate_sends_nothing_until_resumed`,
  - `test_engine_none_waits_then_continues_and_notices_change`,
  - `test_cancel_kills_decode_and_removes_temp`,
  - `test_decode_failure_finishes_failed_with_reason_and_queue_continues` (queue test, two files),
  - `test_silent_file_finishes_done_with_zero_cues`,
  - `test_resume_skips_finished_sentences`,
  - `test_no_audio_track_fails_with_no_audio`,
  - `test_edit_during_running_job_survives` (queue + real store: edit cue 0 between two `cues` events).
- [ ] **Step 2:** Run `QT_QPA_PLATFORM=offscreen $PY -m unittest tests.test_transcript_job tests.test_transcript_queue -v` — FAIL.
- [ ] **Step 3:** Implement.
- [ ] **Step 4:** PASS; whole suite PASS.
- [ ] **Step 5: Commit** `transcripts: add the job pipeline and the file queue`.

---

### Task 9: Wire the gate into dictation and engine rebuilds

**Files:**
- Modify: `src/whisperwriter/transcription.py` (`transcribe`: the engine call — `transcribe_api` / `transcribe_local` — runs inside `engine_gate.GATE.dictation()`), `src/whisperwriter/main.py` (`note_status`: `GATE.set_paused('dictation', status in ('recording', 'transcribing'))`; `_build_engine`: `close()` of the old engine runs inside `GATE.exclusive()`)
- Test: `tests/test_engine_gate_wiring.py`

**Interfaces:**
- Consumes: `engine_gate.GATE` (T5).
- Produces: the behaviour only; `main.WhisperWriterApp.note_status` and `_build_engine` keep their signatures. `'error'` and `'idle'` both release the pause.

- [ ] **Step 1: Failing tests:** `test_dictation_transcribe_holds_the_gate` (a fake local model that asserts `GATE.state()['holder'] == 'dictation'` while called), `test_recording_status_pauses_transcripts`, `test_idle_and_error_release_the_pause`, `test_rebuild_waits_for_sentence_in_flight` (hold `GATE.transcript`, call `_build_engine(old)` on a thread with a stub app as in `tests/test_main*`/`tests/rewrite_specs/test_main_spec.py`; `old.close` not called until the transcript block exits).
- [ ] **Step 2:** Run `QT_QPA_PLATFORM=offscreen $PY -m unittest tests.test_engine_gate_wiring tests.rewrite_specs.test_main_spec tests.rewrite_specs.test_transcription_spec tests.test_continuous_recording -v` — new FAIL.
- [ ] **Step 3:** Implement (import `engine_gate` lazily inside the functions in `main.py`; it is stdlib-only, but keep the top of `main.py` untouched).
- [ ] **Step 4:** PASS; whole suite PASS; `tests/test_single_instance.py` and `tests/test_deferred_window.py` included.
- [ ] **Step 5: Commit** `main: give dictation and rebuilds priority through the engine gate`.

---

### Task 10: The 「逐字稿」 window

**Files:**
- Create: `src/whisperwriter/ui/transcript_source.py`, `src/whisperwriter/ui/transcripts_window.py`, `src/whisperwriter/ui/export_dialog.py`
- Modify: `translations/whisperwriter_zh_TW.ts`, `translations/whisperwriter_en.ts` (via `tools/update_translations.py`), `docs/ui-theme.md` only if a new token is needed
- Test: `tests/test_transcripts_window.py`, `tests/test_export_dialog.py`; `tests/test_theme_coverage.py`, `tests/test_i18n_coverage.py`, `tests/test_easing.py` must pass

**Interfaces:**
- Consumes: `CorrectionSource`, `CorrectionPanel`, `AudioPlayer.setPcm` (T7); `TranscriptQueue` (T8); `TranscriptStore`, `transcripts_dir` (T4); `subtitles.encode`, `default_export_name`, `FORMATS` (T1); `media.decode_clip`, `media.ffmpeg_path` (T3).
- Produces:
  - `TranscriptSource(CorrectionSource)` over one `Transcript`: keys are cue indexes as `str`; `row_label` = `HH:MM:SS–HH:MM:SS  <first chars>`; `layout()` is flat (no session headers); `load_audio` decodes the cue's clip with `media.decode_clip` on a `QThreadPool` worker and returns PCM, or the message 「找不到原始檔」 when `store.source_state` is `'missing'`; `record(...)` calls `store.set_edit` only — returns `'edit'` when the text differs from `recognized`, else `None`; drafts go to `store.set_draft` (debounced 1 s); `can_verify = False`, `multi_select = True`, `pastes = False`.
  - `TranscriptsWindow(window_base.Window)`, framed, title `translate('transcripts', 'Transcripts')`. Constructor `TranscriptsWindow(queue, store, engine_status: Callable[[], str | None], on_switch_to_local, on_download_model, parent=None)`. Two areas (§5.5): (a) queue and list — 「加入檔案…」 (native file dialog; filter: mp4 mkv mov webm m4a mp3 wav flac ogg opus, plus all files), drop target for files, a Fomantic `ui table` of queued/running files (name, progress via `semantic_qt.progress`, remaining time, cancel) and a `ui table` of past transcripts (name, date, length, cue count; open; delete with multi-select and a confirm `semantic_qt.Modal`; 「已中斷」 rows offer 「繼續」); (b) review — `CorrectionPanel(state=TranscriptSource(...), pastes=False, shortcuts=False)` and 「匯出…」 above it. A running transcript can be opened; new cues appear live. A status line shows the engine notice (§5.3.1 「設定已變更，後續段落使用新設定」), the waiting reason, and the CPU-mode slowness hint with the remaining-time estimate (§5.3).
  - Engine requirement (§5.3.1): when `engine_status()` returns `'api'` 「開始」 is disabled and a Fomantic message reads 「轉檔需要本機模型」 with a link-styled button 「切換到本機模式」 (`on_switch_to_local`); `'no_model'` shows 「下載模型」 (`on_download_model`); missing FFmpeg shows what to install (Linux: the `ffmpeg` package of the distribution; Windows: reinstall, the MSI ships it).
  - Missing source (§5.4): the review area says 「找不到原始檔」 and offers 「重新指定位置…」 → file dialog → `store.relocate` with `media.probe_duration`; a mismatch is refused with the reason.
  - `ExportDialog(semantic_qt.Modal)`: format as a button group SRT / WebVTT / ASS / TXT (4 short labels; measure both languages per the 4-option rule, else a dropdown), range 「全部」 or 「選取的 N 條」 (enabled only with a selection), then `QFileDialog.getSaveFileName` with `default_export_name`; writes `subtitles.encode(...)` bytes; never auto-opens the file.
  - `closeEvent` hides the window; the queue keeps running (§5.5).

- [ ] **Step 1: Failing tests** (offscreen; fake queue/store where convenient): `test_api_mode_disables_start_with_reason`, `test_no_model_offers_download`, `test_drop_files_adds_to_queue`, `test_open_running_transcript_shows_live_cues`, `test_edit_in_window_never_writes_corrections_files`, `test_shift_range_export_uses_absolute_times_and_range_name` (export dialog with a temp target), `test_whole_export_each_format_bytes`, `test_missing_source_shows_text_only_and_relocate`, `test_delete_multiple_transcripts_asks_first`, `test_close_does_not_cancel_queue`, `test_engine_changed_notice_line`.
- [ ] **Step 2:** Run `QT_QPA_PLATFORM=offscreen $PY -m unittest tests.test_transcripts_window tests.test_export_dialog -v` — FAIL.
- [ ] **Step 3:** Implement; run `tools/update_translations.py` and fill every new zh-TW string (Taiwan usage: 檔案、匯出、程式).
- [ ] **Step 4:** PASS; whole suite PASS; screenshot the window at scale 1.0 and 1.5 (`QT_SCALE_FACTOR`) and attach to the review.
- [ ] **Step 5: Commit** `ui: add the Transcripts window`.

---

### Task 11: Entry points, tray progress and exit

**Files:**
- Create: `assets/phosphor/subtitles.svg` and `assets/phosphor/subtitles-thin.svg` (Phosphor 2.1.1 Regular and Thin, copied from the same release as the other files there; `tests/test_assets.py` / `tests/test_icons.py` must pass)
- Modify: `src/whisperwriter/tray.py` (new item and progress line), `src/whisperwriter/main.py` (`_ensure_transcripts_window`, engine provider, `exit_app` prompt, start-up temp sweep), `src/whisperwriter/ui/app_window.py` (tab), `translations/*.ts`, `tests/test_tray.py`
- Test: `tests/test_transcripts_wiring.py`, extend `tests/test_tray.py`, `tests/test_deferred_window.py` must pass

**Interfaces:**
- Consumes: everything above; `engine_gate.GATE`.
- Produces:
  - `tray.TRANSCRIPTS_LABEL = QT_TRANSLATE_NOOP('main', 'Transcripts')`; `Tray(..., on_transcripts=None)` adds the item (Phosphor `subtitles`, after 「修正」) when given; `Tray.set_extra_line(text: str | None)` appends one line under the status tooltip (status changes keep it).
  - `AppWindow.transcriptsRequested = Signal()`; a tab 「逐字稿」 (Phosphor `subtitles`) after 「修正」 whose page holds 「開啟逐字稿視窗」 and one summary line of the queue (mirrors `CorrectionPage`).
  - `WhisperWriterApp._ensure_transcripts_window()` — builds `TranscriptStore`, `TranscriptQueue` and the window on first use (lazy imports; never during the first engine load); `engine=lambda: self.local_model`; `unavailable()` maps `use_api` → `'api'`, `_engine_error` → `'error'`, `_backend_reloading`/`_engine_loading` → `'reloading'`, `local_model is None` → `'no_model'`.
  - Tray progress while a job runs: 「逐字稿：<name> <n>%」; on finish `self.notify(...)` 「逐字稿完成：<name>」 (or failed with the reason).
  - `exit_app` / `restart_app`: when `queue.active()`, a `semantic_qt.Modal` 「逐字稿還在轉寫，要取消並結束嗎？」 with 「取消轉寫並結束」 / 「繼續轉寫」 (§5.5 proposal); cancel → `cancel_all()` (the transcript keeps its cues and becomes 「已中斷」) then quit.
  - Start-up: `media.sweep_stale_temp()` runs once on a worker after the first engine is ready.

- [ ] **Step 1: Failing tests:** `test_tray_has_transcripts_item`, `test_extra_line_survives_status_change`, `test_window_built_lazily_not_at_startup` (no `whisperwriter.transcripts` module in `sys.modules` after `initialize_components` on a stub app), `test_unavailable_reasons`, `test_exit_with_active_queue_asks`, `test_finish_notifies`.
- [ ] **Step 2:** Run `QT_QPA_PLATFORM=offscreen $PY -m unittest tests.test_transcripts_wiring tests.test_tray tests.test_deferred_window tests.test_single_instance -v` — new FAIL.
- [ ] **Step 3:** Implement; update translations.
- [ ] **Step 4:** PASS; whole suite PASS; run the app from `bin/whispernib` on Linux and transcribe `tests/fixtures/transcripts/tones.mp4` end to end (record what the window showed).
- [ ] **Step 5: Commit** `main: open the Transcripts window from the tray and the main window`.

---

### Task P1: Decode-only LGPL FFmpeg in the Windows build (isolated)

**Files:**
- Create: `packaging/windows/build-ffmpeg.sh`, `packaging/windows/licenses/FFmpeg-COPYING.LGPLv2.1.txt` (copied by the build from the source tarball, not hand-written — see Step 3)
- Modify: `.github/workflows/windows-msi.yml` (new `ffmpeg` job + artifact into the `msi` job; `stage`/`portable` calls get `--ffmpeg`), `packaging/windows/ci.py` (`stage(..., ffmpeg=None)`, `portable_entries` requires `ffmpeg/ffmpeg.exe`, new `check-ffmpeg`, `notices --ffmpeg-dir`), `packaging/windows/notices.py` (FFmpeg hand entry, required), `LICENSING.md` (both languages), `docs/windows-msi.md`, `NOTICE` only if it lists bundled components
- Test: `tests/test_windows_ci.py`, `tests/test_notices.py`, `tests/test_ci_portable.py` (extend)

**Interfaces:**
- Produces:
  - Workflow env: `FFMPEG_VERSION` (the current FFmpeg release at implementation time, from `https://ffmpeg.org/releases/`) and `FFMPEG_SHA256` (of `ffmpeg-<version>.tar.xz`, checked before configure).
  - Job `ffmpeg` on `ubuntu-24.04`: install `mingw-w64` + `nasm`; cache key `ffmpeg-<version>-<hashFiles('packaging/windows/build-ffmpeg.sh')>`; on miss, `build-ffmpeg.sh --version --sha256 --out ffmpeg-out`; upload `ffmpeg-out` as an artifact. Actions pinned by commit SHA as the workflow already does.
  - `build-ffmpeg.sh` configure (the configure line is the single source; the script writes it to `ffmpeg-out/CONFIGURE.txt`): `--target-os=mingw32 --arch=x86_64 --cross-prefix=x86_64-w64-mingw32- --enable-shared --disable-static --disable-gpl --disable-nonfree --disable-everything --disable-autodetect --disable-network --disable-doc --disable-programs --enable-ffmpeg --disable-avdevice --disable-swscale --disable-postproc --enable-swresample --enable-protocol=file,pipe --enable-demuxer=mov,matroska,mp3,wav,flac,ogg,aac --enable-decoder=aac,aac_latm,mp3,mp3float,opus,vorbis,flac,alac,ac3,eac3,pcm_s16le,pcm_s16be,pcm_s24le,pcm_s32le,pcm_f32le,pcm_u8 --enable-parser=aac,mpegaudio,flac,opus,vorbis,ac3 --enable-filter=aresample,aformat,anull --enable-muxer=s16le --enable-encoder=pcm_s16le --extra-ldflags=-static-libgcc`. Output: `ffmpeg.exe`, `avcodec-*.dll`, `avformat-*.dll`, `avutil-*.dll`, `swresample-*.dll`, `avfilter-*.dll`, `CONFIGURE.txt`, `COPYING.LGPLv2.1` (from the tarball), `SOURCE.txt` (tarball URL + SHA-256).
  - `ci.py check-ffmpeg <dir>` (runs in the Windows `msi` job, since it executes `ffmpeg.exe`): `ffmpeg.exe -buildconf` lacks `--enable-gpl`, `--enable-nonfree`, `--enable-libx264`, `--enable-libx265`; `ffmpeg.exe -L` names the GNU Lesser General Public License; every DLL an `.exe`/`.dll` imports (PE import table parsed with the repo's `pe_resources`-style reader, or `objdump -p` on the Linux job) is a Windows system DLL or one of the bundled FFmpeg DLLs (no `libwinpthread-1.dll`, no `libgcc_s_*.dll`); folder size < 20 MiB; decodes `tests/fixtures/transcripts/tones.mp4` to the expected sample count.
  - Stage layout: `<install>\ffmpeg\` (harvested by the existing `<Files Include="!(bindpath.App)\**">` in `WhisperWriter.wxs`, so no WiX change); both MSIs and both portable zips carry it (§5.6).
  - Notices entry: `Entry('FFmpeg (decode-only build: ffmpeg.exe and its libav* DLLs)', <version>, 'LGPL-2.1-or-later', [('COPYING.LGPLv2.1', <text>), ('configure', <CONFIGURE.txt>)], <source URL from SOURCE.txt>)`; required in `hand_problems`.

- [ ] **Step 1: Failing tests:** `test_stage_copies_ffmpeg_folder`, `test_portable_requires_ffmpeg`, `test_check_ffmpeg_rejects_gpl_buildconf` (fake `ffmpeg.exe -buildconf` output via a stub runner), `test_check_ffmpeg_rejects_mingw_runtime_import`, `test_notices_require_ffmpeg_entry`.
- [ ] **Step 2:** Run `QT_QPA_PLATFORM=offscreen $PY -m unittest tests.test_windows_ci tests.test_notices tests.test_ci_portable -v` — FAIL.
- [ ] **Step 3:** Implement; push a branch and run the workflow (`gh workflow run windows-msi.yml --ref <branch>`); attach the `check-ffmpeg` output, the staged `ffmpeg\` size and the MSI sizes before/after.
- [ ] **Step 4:** Tests PASS; workflow green.
- [ ] **Step 5: Commit** `packaging: build and ship a decode-only LGPL FFmpeg`.

---

### Task P2: CI decode smoke of the frozen app

**Files:**
- Modify: `src/whisperwriter/selftest.py` (`--decode-media <file>`: resolve `media.ffmpeg_path()` in the frozen layout, decode, report `ffmpeg_path`, `samples`, `duration_s`, no transcription), `packaging/windows/ci.py` (`smoke-decode`), `.github/workflows/windows-msi.yml` (one step after "Smoke - frozen app selftest", on the staged app and on the installed app-only MSI), `packaging/windows/whisperwriter.spec` only if `whisperwriter.transcripts` needs a hidden import
- Test: `tests/test_selftest_decode.py`, extend `tests/test_windows_ci.py`

- [ ] **Step 1: Failing tests:** `test_selftest_decode_media_report` (Linux, system ffmpeg), `test_smoke_decode_checks_sample_count`.
- [ ] **Step 2:** Run `QT_QPA_PLATFORM=offscreen $PY -m unittest tests.test_selftest_decode tests.test_windows_ci -v` — FAIL.
- [ ] **Step 3:** Implement; run the workflow; paste the `smoke-decode` report.
- [ ] **Step 4:** PASS; workflow green.
- [ ] **Step 5: Commit** `selftest: decode a media sample with the bundled FFmpeg in CI`.

---

### Task 12: Real-file verification, tuning and docs

**Files:**
- Create: `docs/transcriber-report.md`
- Modify: `src/whisperwriter/transcripts/segmenter.py` / `subtitles.py` constants only if the measurements say so (each change with the number that justified it), `CHANGELOG.md`, `README.md`, `README.en.md`, the spec's §6 link to the report

- [ ] **Step 1: Timing accuracy (§6 整合).** Build `jfk-x3.mp4` locally from whisper.cpp's public-domain `samples/jfk.wav` (jfk, 3 s silence, jfk, 3 s silence, jfk) with a full FFmpeg (not committed); the onset of "ask not" in each copy is known by construction. Transcribe with whisper.cpp (VAD on and off) and with faster-whisper; assert cue times monotonic, ≤ duration, every cue ≤ 7 s, and each "ask not" cue start within 1 s of its known onset. Record the numbers.
- [ ] **Step 2: Real meeting file (§6 真實檔案).** On the maintainer's GTX 1650 machine (the maintainer runs it; no recording leaves that machine): total time for a one-hour meeting, dictation wait while a sentence is in flight (GPU and CPU), and the segmenter's sentence-length distribution. Tune `SILENCE_MS` within 400–600 ms if cues visibly split mid-phrase. Record numbers only, never transcript text.
- [ ] **Step 3: Players.** Open SRT (with and without BOM), VTT and ASS next to the MP4 in VLC, PotPlayer, mpv and the Windows Media Player; record which shows Chinese correctly and the 20-character line in practice; fix `FORMATS` BOM flags and `LINE_WIDTH` accordingly.
- [ ] **Step 4:** Whole suite PASS.
- [ ] **Step 5: Commit** `docs: report transcriber timing and player checks; tune defaults`.

---

## Open questions the spec leaves to the builder (§8 and gaps), with proposals

1. **FFmpeg output: pipe or temp file? `ffprobe`?** Temp raw `s16le` file + `numpy.memmap` (constant memory for any length, the cutter needs random access, and the job can resume). ≈115 MB per hour in `%TEMP%`, removed in `finally` and swept at start-up. No `ffprobe`: the duration comes from ffmpeg's own `Duration:` line and progress from `-progress pipe:1`.
2. **Which VAD?** A numpy energy cutter (Task 2). Silero ggml lives inside whisper-server; faster-whisper's VAD needs onnxruntime, which the Windows build does not have.
3. **Where the priority queue lives.** A separate `engine_gate.py` entered by `transcription.transcribe()` (dictation), the job (transcripts) and `main._build_engine` (rebuild) — not inside the engine, so both backends and the API path share it.
4. **ASS style and SRT BOM.** Task 1 provisional values (Microsoft JhengHei 54 px on 1080p, bottom centre, outline 2; BOM on SRT and ASS only); Task 12 decides from the player checks.
5. **How to build FFmpeg in CI.** Cross-compile with mingw-w64 in a separate Ubuntu job (cached, artifact into the MSI job): faster than MSYS2 on the Windows runner and keeps the MSI job unchanged. Pin the newest release at implementation time with its tarball SHA-256.
6. **The LGPL source offer.** The notices entry names the exact tarball URL and SHA-256; propose additionally uploading that tarball as a release asset (equivalent access from the same place), so the offer survives ffmpeg.org moving files. Needs the maintainer's yes because it adds a ~10 MB asset per release.
7. **The main-window entry ("主選單…與主視窗").** The tray menu gets 「逐字稿」; the main window gets a 「逐字稿」 tab with an 「開啟逐字稿視窗」 button and a queue summary line, mirroring the 「修正」 tab's 「Open as a floating window」.
8. **A job interrupted by exit or crash.** Listed as 「已中斷」 with its cues; 「繼續」 resumes after `processed_s` (re-decodes, skips finished sentences).
9. **Switching to API or losing the model mid-job.** The job pauses with the reason in the status line and resumes when the local engine is back; it is not failed (§5.3.1's "不讓工作失敗").
10. **New settings?** None in 0.3.0: the cutter and cue limits are constants, so no `config_models.py` field, no `config_upgrade.py` step and no PORTABLE/MACHINE classification. Revisit after Task 12 if users need to tune them.
11. **Folder name.** `transcripts/` sits next to `models/` under whichever local data folder the rename rule picks (WhisperWriter on upgraded machines, WhisperNib on new ones), not a hard-coded `WhisperWriter`.
12. **Model recorded in the JSON.** The model file's basename (whisper.cpp) or model name (faster-whisper) plus the backend, not the full path.
13. **Exit with an active queue.** Ask: 「取消轉寫並結束」 / 「繼續轉寫」; cancelling keeps the finished cues (becomes 「已中斷」).
14. **Hallucinated text on noise-only sentences** (whisper's 「謝謝觀看」 class). Not filtered in 0.3.0; Task 12 counts how often it happens on the real meeting, and a follow-up issue decides (whisper.cpp's `no_speech_prob` is in `verbose_json`).
15. **Linux FFmpeg.** `$WHISPERNIB_FFMPEG`, else `ffmpeg` on `PATH`; the window names the distribution package when neither exists. Not PyAV, even though faster-whisper pulls it in (spec §4 C).
