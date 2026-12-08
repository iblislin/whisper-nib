# Rewrite ledger: `src/result_thread.py` (clean room, issue #2)

> Paths in this record are the ones the files had at the time and are kept as written, since
> the record states which paths were or were not examined. Since #18 (2026-12-08) the modules
> live in the package `src/whisperwriter/` (`src/X.py` is now `src/whisperwriter/X.py`).

The old file was removed with `git rm` without being opened; the new one was written from
`docs/rewrite-specs/result_thread.md`, `tests/rewrite_specs/test_result_thread_spec.py`, the
other test that reads the module (`tests/test_config_rc4d.py`: the source must use
`SAMPLE_RATE` and contain no `get('sample_rate')`), `tests/test_licensing.py`, and the call
sites in `src/` (`main.py`: constructor, `statusSignal`, `resultSignal`, `start()`,
`stop_recording()`, `stop()`, `isRunning()`). Helper APIs were taken from `utils.py`
(`ConfigManager.get_config_section`, `console_print`), `sound_devices.py`
(`resolve_input_device`) and `transcription.py` (`transcribe(audio_data, local_model=None)`).

Spec run command:
`QT_QPA_PLATFORM=offscreen ~/venv/whisper-writer/bin/python -m unittest discover -s tests -p 'test_result_thread_spec.py'`

| Stage | Test groups | Red evidence | Green evidence |
|---|---|---|---|
| 0 | all | module removed: `ModuleNotFoundError: No module named 'result_thread'`, `FAILED (errors=1)` | — |
| 1 | ConstructionSpec | (stage 0) | class, signals, constructor, `stop_recording()`, `stop()`, placeholder `run()`. First attempt without the seam imports: `FAILED (errors=35)` (`setUp` patches `transcribe` etc. on the module); with the module-level seam names imported: `-k ConstructionSpec` `Ran 5 tests` `OK`, whole spec `FAILED (errors=31)` |
| 2 | StreamSpec, ManualModesSpec, MinDurationSpec, LifecycleSpec | 30 errors at stage 1 (`NotImplementedError` from `run()`) | `run()`, `_record_take()` without VAD, `_FrameBuffer`: those groups + ConstructionSpec `Ran 28 tests` `OK`; whole spec `FAILED (failures=6)`, all in VadModesSpec |
| 3 | VadModesSpec | the 6 failures above (VAD never ended the take) | detector, 150 ms hidden start, silent-frame counter: whole spec `Ran 35 tests` `OK` |
| 4 | refactor | — | constants moved above the class, redundant `astype` removed: `Ran 35 tests` `OK` |

Quirks reproduced deliberately are marked `(spec quirk, kept)` in the source:

1. `min_duration: 0` behaves as 100 ms (and `silence_duration: 0` as 900 ms) — `or` fallbacks.
2. The pending-sample buffer holds one frame; a larger block or two blocks before the loop wakes
   drop the oldest samples.
3. `stop()` during transcription discards the finished text.
4. The recording loop waits without a timeout; a device that stops delivering audio makes
   `stop_recording()` and `stop()` unable to end it (not pinned by a test).
