# Rewrite ledger: `src/key_listener.py` (clean room, issue #2)

> Paths in this record are the ones the files had at the time and are kept as written, since
> the record states which paths were or were not examined. Since #18 (2026-12-08) the modules
> live in the package `src/whisperwriter/` (`src/X.py` is now `src/whisperwriter/X.py`).

The old file was removed with `git rm` without being opened; the new one was written from
`docs/rewrite-specs/key_listener.md`, `tests/rewrite_specs/test_key_listener_spec.py`, the
existing tests that reach into private names (`tests/test_replace_paste.py`: `key_map`,
`keyboard`/`mouse`, `keyboard_listener`/`mouse_listener`, `_on_keyboard_press`,
`_on_keyboard_release`, `_on_mouse_click`, `_wait_until_listening`;
`tests/test_settings_widgets.py`: `KeyListener.__new__` + `parse_key_combination`) and the call
sites in `src/` (`key_capture.py`, `last_paste.py`, `config_models.py`). The evdev and pynput
key tables are name tables written from the spec's tables and resolved through the libraries'
own constants (`evdev.ecodes`, `pynput.keyboard.Key` / `KeyCode`, `pynput.mouse.Button`).

Spec run command:
`QT_QPA_PLATFORM=offscreen ~/venv/whisper-writer/bin/python -m unittest discover -s tests -p 'test_key_listener_spec.py'`

| Stage | Test groups | Red evidence | Green evidence |
|---|---|---|---|
| 0 | all | module removed: `ModuleNotFoundError: No module named 'key_listener'`, `FAILED (errors=1)` | — |
| 1 | DataModelSpec, ParseKeyNamesSpec, KeyChordSpec, AnyKeyChordSpec | (stage 0) | `InputEvent`, `KeyCode`, `GENERIC_MODIFIERS`, `parse_key_names`, `KeyChord`, `AnyKeyChord`, `InputBackend`; empty placeholder classes for the rest. Those groups (`-k`): `Ran 19 tests` `OK`; whole spec `FAILED (errors=68)`, all in ListenerConstruction / ActivationKeys / ListenerEvents / CaptureHook / Evdev / Pynput |
| 2 | ListenerConstructionSpec, ActivationKeysSpec, ListenerEventsSpec, CaptureHookSpec | 32 errors at stage 1 | `KeyListener`: `Ran 32 tests` `OK` |
| 3 | EvdevBackendSpec | errors at stage 1/2 (placeholder class) | `EvdevBackend` + evdev name table: `Ran 12 tests` `OK` |
| 4 | PynputBackendSpec | errors at stage 1/2 (placeholder class) | `PynputBackend` + pynput key map: whole spec `Ran 75 tests` `OK`; `tests/test_replace_paste.py` `Ran 67 tests` `OK` |

Quirks reproduced deliberately (each pinned by a spec test) are marked `(spec quirk, kept)` in
the source; the list is in the phase-2 report.
