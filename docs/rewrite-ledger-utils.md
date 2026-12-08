# Rewrite ledger: `src/utils.py` (clean room, rc.8 stage 2)

> Paths in this record are the ones the files had at the time and are kept as written, since
> the record states which paths were or were not examined. Since #18 (2026-12-08) the modules
> live in the package `src/whisperwriter/` (`src/X.py` is now `src/whisperwriter/X.py`).

The old file was removed with `git rm` without being opened (afdf1a6); the new one was written
from `docs/rewrite-specs/utils.md` and `tests/rewrite_specs/test_utils_spec.py`; the rc.7 tests
(`tests/test_config_schema_version.py`, `tests/test_settings_upgrade.py`,
`tests/test_config_upgrade.py`, `tests/test_diagnostics.py`) were not opened, they are run as
part of the full suite; `src/config_upgrade.py` (this fork's own),
`src/config_models.py`, `src/app_paths.py`, `src/i18n.py`, `translations/whisperwriter_zh_TW.ts`
(for the two catalogue keys), `tests/test_licensing.py`, and the call sites of `utils` in the
rest of the repository. `src/main.py`, `run.py` and `requirements.txt` were never opened,
printed or grepped (every search excluded them). Library docs used: PyYAML (`safe_load`, `dump`),
the standard library.

Spec run command:
`QT_QPA_PLATFORM=offscreen ~/venv/whisper-writer/bin/python -m unittest discover -s tests -p 'test_utils_spec.py'`

| Stage | Test groups | Red evidence | Green evidence |
|---|---|---|---|
| 0 | all | module removed: `Ran 1 test` `FAILED (errors=1)` (import of `utils` fails) | — |
| 1 | whole spec, written in one pass | — | first run of the finished module: `Ran 136 tests`, `FAILED (failures=2)` — (a) the YAML-error line contained the parser's multi-line message (5 lines printed, the spec wants one); (b) the old-bug pin, expected to fail once the bug is fixed |
| 2 | LoadFileSpec | (a) above | the line no longer embeds the parser message |
| 3 | ProfileSpec | (b) above | the pin was rewritten to pin the fix (see departure below): whole spec `Ran 136 tests` `OK` |

The module was written in a single pass rather than group by group, so the per-group red/green
steps of earlier ledgers are not available; the stage table above records what was actually run.

## Quirks reproduced deliberately

1. `initialize()` assigns the instance before loading, so a load that raises leaves a half-built
   instance and `app_paths.configure` never runs.
2. `reload_config()` does not hand the folders to `app_paths` again.
3. `set_config_values` rollback swaps in a copy of the whole configuration; a deeper path through
   a non-dict silently replaces it.
4. The file merge assumes equal shapes (`TypeError` for a dict over a scalar; a scalar replaces a
   section).
5. A non-UTF-8 file raises `UnicodeDecodeError` out of the load; a malformed profile raises the
   `yaml.YAMLError` out of the load.
6. Load diagnostics are plain `print`, independent of `misc.print_to_terminal`.
7. An edit to a profile-covered setting is lost on save (the base value returns); a setting the
   profile covers and the file never held is saved as the model default.
8. Saving: `yaml.dump` without `allow_unicode` (pure ASCII file), not atomic, parent folder not
   created; "schema version None" text for a file that became newer after the load.
9. `console_print` is not defensive once an instance exists (`KeyError` on a missing flag).
10. Profile names are not validated.

## Deliberate departure (the only one)

**A key that only a profile adds is no longer written into the saved file.** The old code
deep-copied its "key was absent" marker, so the restore step never recognised it and wrote a
bare Python `object` into the YAML (`!!python/object:builtins.object`), which `yaml.safe_load`
cannot read. The new code keeps the marker uncopied and compared by identity; on save the key
is removed from the copy that is written, and the file reads back with `yaml.safe_load`. The
live configuration is untouched (the key stays while the profile is active). This was a
user-delegated design choice (rc.8 dispatch). The spec test that pinned the old behaviour was
replaced by `test_a_key_only_the_profile_adds_is_left_out_of_the_saved_file`, and
`docs/rewrite-specs/utils.md` (the quirk's paragraph and the introduction) says it was fixed in
rc.8.

## Notes

- The two rc.7 notice texts are module-level `QT_TRANSLATE_NOOP('config_upgrade', ...)`
  literals (`NEWER_FILE_TEXT`, `PENDING_QUESTIONS_TEXT`), copied from the catalogue; the spec's
  test compares what `translate` receives with the catalogue.
- The profile memory is cleared at the start of each `load_user_config`, so a reload cannot
  restore a base value remembered from an earlier load.
- `tests/test_licensing.py` no longer lists `src/utils.py` as upstream-derived;
  `docs/provenance.md`'s row is marked DONE.

The old `src/utils.py` was removed unread, and at no point was its content, in any revision,
looked at.
