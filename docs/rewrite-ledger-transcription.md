# Rewrite ledger: `src/transcription.py` (clean room, issue #2)

> Paths in this record are the ones the files had at the time and are kept as written, since
> the record states which paths were or were not examined. Since #18 (2026-12-08) the modules
> live in the package `src/whisperwriter/` (`src/X.py` is now `src/whisperwriter/X.py`).

The old file was removed with `git rm` without being opened; the new one was written from
`docs/rewrite-specs/transcription.md`, `tests/rewrite_specs/test_transcription_spec.py`, the
replacements DSL specification `docs/replacements-dsl.md` with its shared case file
`tests/replacements_dsl_cases.json`, the other tests that use the module
(`test_replacements_dsl.py`, `test_windows_default_config.py`, `test_whispercpp_backend.py`,
`test_lazy_import.py`, `test_config_rc4d.py`, `test_settings_widgets.py`,
`test_evalset_score.py`) and the call sites in `src/` (`result_thread.py`, `main.py`,
`selftest.py`, `evalset/score.py`, `config_models.py`, `ui/settings_widgets.py`).

Names kept patchable at module level, as the tests require: `OpenAI`, `datetime`, `time`,
`shutil`, `subprocess`, `sys`, `transcribe_api`, `transcribe_local`, `save_recording`,
`_simplified_form` (an `lru_cache`). `faster_whisper`, `whispercpp_backend`, `opencc` and
`app_paths` are imported inside functions.

Spec run command:
`QT_QPA_PLATFORM=offscreen ~/venv/whisper-writer/bin/python -m unittest discover -s tests -p 'test_transcription_spec.py'`

| Stage | Test groups | Red evidence | Green evidence |
|---|---|---|---|
| 0 | all | module removed: `ModuleNotFoundError: No module named 'transcription'`, `FAILED (errors=1)` | — |
| 1 | ConstantsSpec, TemperatureLadderSpec, TextPassesSpec | (stage 0) | constants, `temperature_ladder`, collapse / paren / exclamation / spacing passes: `Ran 9 tests` `OK`; whole spec `FAILED (errors=62)` |
| 2 | OpenccCliSpec, OpenccPackageSpec, ConvertKeepingSpec | errors at stage 1 (names missing) | `convert_with_opencc`, `_simplified_form`, `convert_keeping`: `Ran 11 tests` `OK` |
| 3 | ReplacementsSpec | errors at stage 1 | `parse_replacement_rules`, `apply_replacements` (hand-built ASCII case classes, Latin-edge lookarounds): `Ran 6 tests` `OK`; `tests.test_replacements_dsl` `Ran 9 tests` `OK` |
| 4 | PostProcessSpec | errors at stage 1 | `post_process_transcription`: `Ran 14 tests` `OK` |
| 5 | LocalBackendSpec | errors at stage 1 | `local_backend`, `create_local_model`, `transcribe_local`: `Ran 10 tests` `OK`; `test_whispercpp_backend` + `test_lazy_import` `Ran 46 tests` `OK` |
| 6+7 | ApiSpec, RecordingsSpec, TranscribeSpec | errors at stage 1 (written together, not separately red-run) | `transcribe_api`, `recordings_dir`, `save_recording`, `log_recording`, `transcribe`: `Ran 8 tests` `OK` and `Ran 13 tests` `OK`; whole spec `Ran 71 tests` `OK` |

Quirks reproduced deliberately (each pinned by a spec test) are marked `(spec quirk, kept)` in
the source:

1. OpenCC command line output is stripped, the package output is not.
2. Private-use characters U+E000.. already in the text come back as kept words.
3. CJK-Latin spacing runs after collapse and can recreate a run (`好， ，好` → `好，，好`).
4. `.` is not collapsible: `Wow!!` with exclamation-to-period and collapse becomes `Wow..`.
5. Whitespace produced by a replacement survives (the only strip is step 1).
6. OpenAI detection is a case-sensitive substring test on `api.openai.com`.
7. Without `OPENAI_API_KEY` the client is built with `api_key=None`.
8. Recordings are pruned by name over every lower-case `*.wav`; the new file can be deleted at
   once and its name is still returned and logged.

Not stated by the spec and decided here: an empty DSL item (a stray comma) is reported as
`('', 'malformed')` and logged — literal reading of "an item without `=>` is malformed", and
what `config_models.replacements_error` expects (it skips empty items itself).
