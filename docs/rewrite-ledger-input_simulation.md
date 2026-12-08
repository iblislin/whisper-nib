# Rewrite ledger: `src/input_simulation.py` (clean room, issue #2)

> Paths in this record are the ones the files had at the time and are kept as written, since
> the record states which paths were or were not examined. Since #18 (2026-12-08) the modules
> live in the package `src/whisperwriter/` (`src/X.py` is now `src/whisperwriter/X.py`).

The old file was removed with `git rm` without being opened; the new one was written from
`docs/rewrite-specs/input_simulation.md`, `tests/rewrite_specs/test_input_simulation_spec.py`,
the existing tests that patch module names (`tests/test_replace_paste.py`,
`tests/test_clipboard_read.py`) and the call sites in `src/`.

Spec run command:
`QT_QPA_PLATFORM=offscreen ~/venv/whisper-writer/bin/python -m unittest discover -s tests -p 'test_input_simulation_spec.py'`

| Stage | Test groups | Red evidence | Green evidence |
|---|---|---|---|
| 0 | all | module removed: `ModuleNotFoundError: No module named 'input_simulation'`, `FAILED (errors=1)` | — |
| 1 | ConstantsSpec, HeldModifiersSpec, WaitForModifiersSpec, ReadClipboardSpec, WindowHelpersX11Spec, WindowHelpersWindowsSpec, RunCommandSpec | (stage 0) | helpers + empty `InputSimulator` placeholder: `Ran 75 tests`, `FAILED (failures=3, errors=34)` — every failure in ConstructionSpec / TypedMethodsSpec / ClipboardX11Spec / ClipboardWindowsSpec, all helper groups pass |
| 2 | ConstructionSpec, TypedMethodsSpec | 3 FAIL + 7 ERROR in ConstructionSpec, 8 ERROR in TypedMethodsSpec at stage 1 | constructor, `remember_target_window`, `typewrite` (typing methods), `cleanup`; clipboard branch a `NotImplementedError` placeholder: `FAILED (errors=21)` — 18 ClipboardX11Spec + 3 ClipboardWindowsSpec only |
| 3 | ClipboardX11Spec, ClipboardWindowsSpec | 21 errors at stage 2 | `_typewrite_clipboard`, `_replace_plan`, `_paste_x11`: `Ran 75 tests` `OK` |

Quirks reproduced deliberately (each pinned by a spec test): see the report section
"Quirks" and the `(spec quirk, kept)` comments in the source.
