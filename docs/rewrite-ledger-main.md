# Rewrite ledger: `src/main.py` and `run.py` (clean room, issue #2)

> Paths in this record are the ones the files had at the time and are kept as written, since
> the record states which paths were or were not examined. Since #18 (2026-12-08) the modules
> live in the package `src/whisperwriter/` (`src/X.py` is now `src/whisperwriter/X.py`).

The old `src/main.py` and `run.py` were removed with `git rm` without being opened (commit
`656b295`, which also removed the old `requirements.txt` unread); the new files were written from
`docs/rewrite-specs/main.md` (run.py is its section 21), `tests/rewrite_specs/test_main_spec.py`,
the other tests that import or read the module (`test_window_lifecycle`, `test_apply_dispatch`,
`test_activation_grace`, `test_no_model`, `test_continuous_recording`, `test_status_wiring`,
`test_reload_overlay`, `test_model_download`, `test_updater`, `test_chime`, `test_tray`,
`test_theme`, `test_status_indicator`, `test_apply_metadata`, `test_rc4d_misc`,
`test_correction_popup`, `test_winq_settings`, `test_i18n_coverage`, `test_stall_probe`,
`test_lazy_import`, `test_licensing`), the call sites in `src/` and `tools/stall_probe.py`, the
shipped translation catalogue's `main` context (`translations/whisperwriter_zh_TW.ts`, source
strings only), and the public documentation of PySide6. `src/utils.py` was treated as a black box:
only the `ConfigManager` calls listed in the spec are used. `__pycache__` was deleted before the
first run.

Spec run command:
`QT_QPA_PLATFORM=offscreen ~/venv/whisper-writer/bin/python -m unittest discover -s tests -p 'test_main_spec.py'`

| Stage | Test groups | Red evidence | Green evidence |
|---|---|---|---|
| 0 | all | files removed: `Ran 1 test in 0.000s`, `FAILED (errors=1)` (the module does not import) | — |
| 1 | all 226 tests of the spec (module surface, import-time effects, construction, window, components, REC label, settings applied, rebuild, facts, hotkeys, updater, notices, log folder, IPC, popup helpers, tray, shutdown, activation, recording thread, completion, entry block) plus `run.py` | stage 0; a first pass of `main.py` without `run.py` and with the popup-hotkey slot looking `set_active_hotkey` up at fire time: `Ran 226 tests`, `FAILED (failures=1, errors=4)` (4 `FileNotFoundError` for `run.py`, 1 hotkey slot) | slot binds `set_active_hotkey` when the controller is set up (the test patches it only for the duration of the call); `run.py` written: `Ran 226 tests` `OK` |
| 2 | the other tests that borrow the class's methods (`test_apply_dispatch`, `test_correction_popup.IpcCase`) | `FAILED (errors=10)` in `test_apply_dispatch` (`'Host' object has no attribute '_stopwatch'`), `FAILED (failures=3)` in `test_correction_popup` (the borrowed handlers lacked `_ipc_handler`) | the three private helper methods became module-level functions (`_clock_of`, `_ipc_handler`, `_backend_reports_activity`): a bare host borrows only the methods the spec names, so a method may not call a helper method that is not in that list; `test_apply_dispatch` and `test_correction_popup` `OK` |

The implementation was written in one pass from the specification, so the stages above are not the
group-by-group sequence of the earlier ledgers: the spec went from red (the removal) to green in
one step, and the other tests that borrow the class's methods then found the one fault above.

## Quirks reproduced

1. No single-instance guard: a second instance removes the first one's socket name and listens
   itself.
2. The window icon path is relative to the working directory.
3. `on_activation` stores the activation time before the engine and model checks, so a refused
   press still opens a grace window; a press during an engine rebuild is swallowed even if it
   would have stopped a recording.
4. A failed rebuild leaves `local_model = None`; nothing retries.
5. `attach_backend_notices` adds a connection of `backendNotice` to `notify` on every call, so a
   backend notice is shown once per attach after rebuilds. (Repaired in #269: connected once.)
6. `runtime_facts` passes an empty model-options section to `mode_text` unwrapped.
7. An empty result is typed (submitted) and the chime still plays.
8. `run.py` has no main guard, ignores the child's return code and forwards no arguments.
9. The activation callbacks run on the key listener's thread and touch Qt objects (not pinned).

## Departures from the specification

None. Two notes: the spec's unused `pynput` `Controller` import and the unread local model-path
variable were not carried over, as it asks.

## Observations

- Connecting `sock.abort` of a real `QLocalSocket` to the 2-second deadline timer makes PySide6
  print `libpyside: addMetaMethod: Cannot add dynamic method "abort()" ... No Wrapper found.` once
  per client. The deadline still works (a silent client is dropped after 2 s, measured with a
  probe script); the test pins `connect(sock.abort)`, so the form was kept.

## Clean-room statement

The old `src/main.py` and `run.py` were removed unread; their content was not seen by any route
(no `git show`, `git log -p`, `git diff` or `git blame` of those paths, no search over a tree that
still contained them). Everything in the new files is written from the sources listed above.
