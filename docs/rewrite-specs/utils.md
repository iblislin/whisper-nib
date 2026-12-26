# Behavioural specification: `src/whisperwriter/utils.py`

Module names in this document are relative to the `whisperwriter` package since #18 (the
module `x` is `whisperwriter.x`, and tests patch `whisperwriter.x.<name>`).

Status: written 2026-12-06 for the clean-room rewrite (rc.8). This document describes what the
module must do, in our own words, so that a new implementation can be written without reading
the current one. The executable form of this document is `tests/rewrite_specs/test_utils_spec.py`;
where the two disagree, the tests win and this text must be fixed.

Items marked **[QUIRK]** describe current behaviour that looks unintended or fragile. The rewrite
must reproduce them unless the user decides otherwise; each is pinned by a test, so that changing
it is a visible, deliberate decision. One of them (§10, the last quirk) was a plain bug that
corrupted a saved file; the user delegated the choice and it was fixed in rc.8.

The file holds two generations of code: the `ConfigManager` facade (upstream-derived) and the
rc.7 schema-version machinery (this fork's own). The rewrite replaces the whole file, so both are
specified here.

## 1. Purpose

`utils.py` is the one place the rest of the program reads and writes its configuration through.
`ConfigManager` is a process-wide singleton holding the configuration as plain nested dicts. It
starts from the defaults the pydantic models in `config_models.py` define, merges the user's
YAML file over them, merges an optional profile overlay over that, validates the result and
reports (without refusing to start) what is wrong, and later saves the configuration back to the
user's file. It also owns the rc.7 schema versioning of that file (upgrade on load, read-only
newer files, backup before an upgrade is written, the notices, the answers to an upgrade's
questions), and a `console_print` helper that every component uses for its optional terminal log.

There is no GUI here and no threading; the module imports only `PySide6.QtCore` (through
`i18n`), never QtWidgets or QtGui (pinned).

## 2. Dependencies and the names tests patch

Imports (all by module, so a patch on the other module's attribute takes effect):

- `yaml` (PyYAML): `safe_load` for reading, `dump` for writing (§12), `YAMLError`.
- `copy`, `shutil` (`copy2` for the backup), `os`, `typing` (for the `UpgradeState` named tuple),
  `datetime`, `re`, `tempfile` and `contextlib` (the backup's name and its whole-or-nothing copy).
- `app_paths` — called as `app_paths.user_config_path()`, `app_paths.configure(...)`,
  `app_paths.folder_problem(...)`. They MUST be looked up on the module at call time: tests patch
  `app_paths.user_config_path` to point at a temp file and `app_paths.configure` to a recorder.
- `config_models` — `Config().model_dump()`, `ui_schema()`, `problems(config)`, `warnings(config)`,
  `conflicts(config)`, `lookup(config, keys[, default])`, `setting_paths()`, `field_meta(keys)`,
  `SAMPLE_RATE`, `SCHEMA_VERSION`. `SCHEMA_VERSION` is read at call time (tests patch it).
  `problems`/`warnings`/`conflicts` use `config_models.current_environment()` internally; tests
  patch that to simulate Windows.
- `config_upgrade` — `upgrade(config, answers)`, `unanswered(outcome, answers)`,
  `stored_version(parsed)`, `VERSION_KEY` (`'schema_version'`), and `STEPS` (tests patch
  `config_upgrade.STEPS` together with `config_models.SCHEMA_VERSION` to add a step that asks a
  question).
- `i18n` — `translate(context, text)` and `QT_TRANSLATE_NOOP(context, text)`. `translate` ends in
  `QCoreApplication.translate`; the tests stub that static method, so any lookup that goes through
  `i18n.translate` works.

Module-level names tests patch or read: `utils.PROFILES_DIR` (`'profiles'`, a path relative to the
working directory, read when a profile is applied), `utils.PROFILE_ENV` (`'WHISPERWRITER_PROFILE'`,
the name of the environment variable; `src/whisperwriter/evalset/score.py` has its own copy of the name).

## 3. Public interface

| name | kind | used by |
|---|---|---|
| `ConfigManager` | class (singleton) | everything: `main.py`, `transcription.py`, `result_thread.py`, `key_listener.py`, `input_simulation.py`, `audio_stats.py`, `diagnostics.py`, `whispercpp_backend.py`, `selftest.py`, `evalset/score.py`, `ui/settings_window.py`, `ui/app_window.py`, `ui/correction_panel.py`, many tests and `tools/stall_probe.py`, `tools/semantic_gap.py` |
| `ConfigReadOnlyError` | exception, subclass of `RuntimeError` | `ConfigManager.save_config`, `answer_upgrade`; imported by `tests/test_config_schema_version.py` |
| `UpgradeState` | named tuple `(file_version, program_version, read_only, pending)` | `ConfigManager.get_upgrade_state`; `diagnostics.py`, `ui/settings_window.py`, `tests/test_diagnostics.py`, `tests/test_settings_upgrade.py` |
| `PROFILE_ENV`, `PROFILES_DIR` | module constants | tests (patch `PROFILES_DIR`), `tools`/`score.py` mirror the name |

`ConfigManager` class-level API (all `@classmethod` unless noted; "needs an instance" = raises a
plain `RuntimeError` when `ConfigManager._instance` is `None`, message free):

| call | needs instance | purpose |
|---|---|---|
| `initialize(schema_path=None)` | no | build the singleton once (§5) |
| `get_schema()` | yes | the schema dict of the instance |
| `get_config_section(*keys)` | yes | walk nested keys, `{}` when missing |
| `get_config_value(*keys)` | yes | walk nested keys, `None` when missing |
| `set_config_value(value, *keys)` | yes | one-item `set_config_values` |
| `set_config_values(items)` | yes | batch set `[(keys, value), ...]` with validation |
| `get_problems()` / `get_warnings()` | yes | copies of the lists the last load produced |
| `save_config(config_path=None)` | yes | write the YAML file |
| `get_upgrade_state()` | yes | `UpgradeState` |
| `get_notices()` | yes | list of notice strings |
| `answer_upgrade(answers)` | yes | accept answers, reload, save |
| `reload_config()` | yes | defaults again, then the file |
| `config_file_exists()` | no | `os.path.isfile(app_paths.user_config_path())` |
| `console_print(message)` | no | conditional `print` |
| `load_config_schema(schema_path=None)` | no, `@staticmethod` | the schema, from the models |

Instance-level API (tests and tools build an instance by hand: `cm = ConfigManager()`, then
`cm.schema = cm.load_config_schema()`, `cm.config = cm.load_default_config()`, then
`ConfigManager._instance = cm`, then `cm.load_user_config(path)`):

- `ConfigManager()` — no arguments (§4).
- `load_default_config()` — instance method.
- `load_user_config(config_path=None)` — instance method (§9).
- `notices()` — instance method behind `get_notices` (tests call it).
- `apply_profile(name)` — instance method called only by `load_user_config`; tests drive it only
  through the environment variable. Keep the name for readability; it is not an interface.
- Plain attributes read or written from outside: `config`, `schema`, `problems`, `warnings`,
  `file_version`, `read_only`, `pending_questions`, `upgrade_answers`. Tests assign `config`,
  `schema`, `file_version`, `read_only`, `pending_questions` directly and expect
  `get_upgrade_state()` / `get_notices()` / `save_config()` to follow the new values.

Tests also replace class attributes: `mock.patch.object(ConfigManager, '_instance', cm | None)`,
`...(ConfigManager, 'reload_config', fn)` (a plain function), `...(ConfigManager, 'answer_upgrade' |
'save_config' | 'console_print' | 'get_config_value' | 'config_file_exists', ...)`. Therefore:
every internal call that has a patchable counterpart goes through the class (`answer_upgrade`
calls `reload_config` then `save_config` as class attributes; `set_config_value` calls
`set_config_values`), and `_instance` is a plain class attribute holding `None` or the instance.

## 4. The state of an instance

`ConfigManager()` takes no arguments and sets:

| attribute | initial value | meaning |
|---|---|---|
| `config` | `None` | nested dict of effective settings (profile included) |
| `schema` | `None` | the UI schema dict |
| `problems` | `[]` | `[(dotted path, message)]` of rejected values the last load replaced |
| `warnings` | `[]` | `[(dotted path, message)]` of findings the last load kept |
| `file_version` | `None` | schema version of the file as loaded; `None` = no (readable) file |
| `read_only` | `False` | the file is newer than the program |
| `pending_questions` | `[]` | upgrade questions nobody has answered yet |
| `upgrade_answers` | `{}` | `{question id: answer}` given during this run |

A further private mapping remembers, per key path, what the active profile overwrote (§10).

## 5. The singleton, `initialize`, and the unconfigured state

- `ConfigManager._instance` starts as `None`. `initialize()` does nothing when an instance
  exists (a second call does not reload, does not re-run `app_paths.configure`).
- Otherwise it creates the instance, **assigns it to `_instance` first**, then: schema ←
  `load_config_schema(schema_path)`; config ← `load_default_config()`; `load_user_config()`;
  and finally calls `app_paths.configure(recordings_dir=<misc.recordings_dir>,
  log_dir=<misc.log_dir>)` with exactly those two keyword arguments, taken from the loaded
  configuration (`None` when unset), once.
- `schema_path` is accepted and ignored (kept for callers of the rc.3 signature).
- **[QUIRK]** because `_instance` is assigned before the load, a load that raises (a malformed
  profile, a non-UTF-8 file, a shape mismatch — §9, §10) leaves a half-built instance behind and
  `app_paths.configure` never runs; a retry of `initialize()` is then a no-op.
- **[QUIRK]** `reload_config()` does not call `app_paths.configure` again: a changed folder takes
  effect after a restart only.
- With no instance, every call marked "needs an instance" in §3 raises `RuntimeError` (the plain
  class, not `ConfigReadOnlyError`) and has no other effect (in particular `save_config` writes
  nothing). `console_print` silently does nothing; `config_file_exists` works.

## 6. Schema and defaults

- `load_config_schema(schema_path=None)` returns `config_models.ui_schema()` (argument ignored);
  callable on the class or an instance, needs no state.
- `get_schema()` returns the instance's `schema` attribute object itself.
- `load_default_config()` returns `config_models.Config().model_dump()`: plain nested dicts, a
  fresh independent copy per call.

## 7. Reading values

- `get_config_section(*keys)`: start at the whole configuration and descend one key at a time;
  while the current node is a dict containing the key, move into it; at the first miss (key
  absent, or the current node is not a dict) return `{}`. Return the node reached **by
  reference** (no copy): mutating it mutates the configuration. With no keys: the whole
  configuration object. The result may be a scalar (a leaf) and a stored `None` is returned as
  `None` (only an *absent* key gives `{}`).
- `get_config_value(*keys)`: the same walk, but a miss returns `None`. Falsy stored values
  (`0`, `False`, `''`) are found normally. Returned by reference; no keys: the whole configuration.
- `get_problems()` / `get_warnings()`: a new list each call (the tuples inside are the stored
  ones); the stored lists are not exposed.

## 8. Writing values

`set_config_value(value, *keys)` is `set_config_values([(keys, value)])`.

`set_config_values(items)`, `items = [(keys, value), ...]` (each `keys` a tuple or list of str):

1. Take a deep copy of the current configuration as the rollback point.
2. For each item in order: descend `keys[:-1]` from the root, **creating** a dict for a missing
   level and **replacing** a level that exists but is not a dict with a new dict; then store
   `value` at `keys[-1]` as given (no copy, no type coercion).
3. Judge afterwards, with all items in place (so a batch's outcome is independent of its order,
   e.g. `use_api` against the API keys): ask `config_models.problems(config)` (applicable settings
   only, hotkey clashes included) and keep the findings whose dotted path equals the dotted path
   (`'.'.join(keys)`) of an item of this batch. Findings elsewhere in the configuration are
   ignored; a setting that does not apply never blocks; a path that is not a model setting
   (an unknown key, or a whole section) is never judged and is simply stored.
4. If any finding remains: **replace `config` by the rollback copy** and raise `ValueError` whose
   message is the findings joined by `'; '`, each as `<dotted path>: <reason>`, in the models'
   reporting order. The batch is all-or-nothing.
5. On success the configuration object stays the same one (sections already fetched stay live).
   An empty batch changes nothing and raises nothing.

**[QUIRK]** the rollback swaps the configuration for a *copy*, so a section or dict obtained
before a refused edit is no longer part of the configuration.
**[QUIRK]** a deeper path through a non-dict replaces that value without checking: setting
`misc.save_recordings.inner` turns the integer into a dict and nothing complains until the next
`save_config` (which refuses, §12).

## 9. Loading the user file: `load_user_config(config_path=None)`

`config_path` defaults to `app_paths.user_config_path()` asked at call time. The load merges **into
the instance's current `config`** (it does not reset it; `reload_config` is what resets); it
mutates that dict in place. Steps, in order:

1. Forget the previous file state: `file_version = None`, `read_only = False`,
   `pending_questions = []`. (`upgrade_answers` is NOT cleared: answers outlive a reload.)
2. If `config_path` is non-empty and names an existing **file** (a folder or a missing path
   counts as no file; no message):
   - Read it as UTF-8 with a leading byte-order mark tolerated (a zh-TW Windows default codec
     cannot decode the Chinese text these files carry), parse with `yaml.safe_load`.
   - A parse that yields anything but a mapping (empty file, a list, a bare string, only
     comments) is treated as an empty mapping.
   - Run `config_upgrade.upgrade(parsed, self.upgrade_answers)`: it removes the version key from
     the mapping and applies every step from the file's version to the program's (a file with no
     valid key is version 1), in place. Then `file_version` ← the outcome's starting version,
     `read_only` ← the outcome's "newer" flag, `pending_questions` ←
     `config_upgrade.unanswered(outcome, self.upgrade_answers)` (a question whose id appears in
     the answers mapping counts as answered even when the answer is not one of its options — the
     step then used its default).
   - Deep-merge the mapping into `config`: for each key, when the file's value is a dict and the
     key already exists in the destination, recurse; otherwise assign the file's value (lists
     replace, `null` replaces, unknown keys and whole new sections are added).
   - A `yaml.YAMLError` from the parse is caught: print one line to stdout saying that the file
     has an error and the default configuration is used (wording free; the test looks for the
     words "error" and "default"); nothing is merged, and `file_version` stays `None`.
     **Only** YAML errors are caught — see the quirks below.
3. Print one line per notice of `self.notices()` as `Configuration note: <notice>` (§13). This
   happens on every load, with or without a file, before the profile is applied.
4. Apply the profile (§10).
5. Validate (§11).

**[QUIRK]** a file that is not valid UTF-8 raises `UnicodeDecodeError` out of the load.
**[QUIRK]** when the file holds a dict where the default is a scalar (e.g. a mapping under
`model_options.common.language`), the merge raises `TypeError`; when it holds a scalar where the
default is a section (`misc: 5`) the section is silently replaced by the scalar.
**[QUIRK]** all load diagnostics (§9.3, §10, §11) are plain `print` to stdout, not
`console_print`: they appear whatever `misc.print_to_terminal` is.

## 10. Profiles

A profile is a small YAML file `<PROFILES_DIR>/<name>.yaml` holding only the keys that differ
from the user's configuration, deep-merged on top of it at load. The name comes from the
environment variable named by `PROFILE_ENV`, read at each load (unset counts as empty), with
surrounding whitespace removed. `~/bin/whisperwriter` sets it from a per-user file; the eval-set
scorer sets it per worker process. (Git branches cannot do this job: `src/config.yaml` is
gitignored.)

1. A blank name: nothing happens and nothing is printed.
2. The candidate paths are `os.path.join(dir, name + '.yaml')` for each `dir` of
   `profile_dirs()`, in order: first the user's profiles folder `app_paths.user_profiles_dir()`
   (#43: the user's own profiles live outside the repository) — `$WHISPERWRITER_PROFILES_DIR`
   (`~` expanded, surrounding whitespace removed) when set and not blank, else
   `%APPDATA%\WhisperWriter\profiles` on Windows and
   `${XDG_CONFIG_HOME:-~/.config}/whisperwriter/profiles` elsewhere, never created — then
   `PROFILES_DIR`, read now and relative to the working directory. The first candidate that is an
   existing file is used; a missing folder simply falls through. If none exists: print one line
   `Profile '<name>' requested but <paths> does not exist; using the base config.`, `<paths>`
   being both candidates joined by `' or '`, and stop (a typo must not silently run the base
   configuration while the user believes a profile is active).
3. Read it like the user file (UTF-8, BOM tolerated, `safe_load`); an empty file is an empty
   overlay. Run `config_upgrade.upgrade(overlay, self.upgrade_answers)` on it (an old-shaped
   profile is upgraded the same way, its version key never leaks into the configuration, and a
   question a step asks of it takes its answer or default without adding anything to
   `pending_questions`).
4. Merge it over `config`: where the overlay value and the existing value are both dicts, recurse;
   anywhere else the overlay value replaces the existing one. Each replacement is remembered with
   what it replaced (a deep copy of the old value, or "was absent" when the key did not exist), so
   saving can put the base back.
5. Print `Profile '<name>' applied: <paths>` where `<paths>` are the dotted key paths of the
   replacements, in overlay order, joined by `', '` (an empty overlay prints the line with nothing
   after the colon and space).

Profile values go through the same validation as the file's: a rejected profile value is reported
and replaced by the model default in the live configuration (§11), but a save still restores the
*base* value (§12).

**[QUIRK]** a malformed profile file raises the `yaml.YAMLError` out of the load (unlike the
user file); the configuration is then half-loaded.
**[QUIRK]** profile names are not validated (no restriction on separators).
**[QUIRK / BUG, FIXED in rc.8]** the old implementation remembered "this key was absent" with a
unique sentinel that it then deep-copied, so the copy no longer compared identical to the
sentinel. For a profile key that is not in the configuration at all (a section or setting the
models do not define) the restore step therefore did not remove the key; it wrote a bare Python
`object` into the saved YAML (`!!python/object:builtins.object`), which `safe_load` cannot read
back. Fixed in rc.8 as a user-delegated design choice: such a key is left out of the saved file,
which reads back with `yaml.safe_load` (the live configuration keeps it while the profile is
active). Pinned by `test_a_key_only_the_profile_adds_is_left_out_of_the_saved_file`. This is the
one deliberate departure from the old behaviour.

## 11. Validation at load (after the profile)

Let `found = config_models.problems(config)` (rejected values of settings that apply, including
hotkey clashes) and `clashes` = the `(path, message)` pairs of `config_models.conflicts(config)`.

1. `self.problems` ← the findings that are **not** clashes, in the models' order. For each one,
   print `Configuration problem at <path>: <message>; using the default <repr(default)>.` and
   replace the value at that path in `config` by the model default (`Config().model_dump()`
   looked up by the same path). A reset applies to values that came from the profile too.
2. Clashes in `found` (two hotkeys that are each valid but equal, where both apply) are **kept**:
   print `Configuration warning at <path> (kept as it is): <message>` for each, in `found` order
   (replacing the user's hotkeys by defaults is judged worse than the clash, which the settings
   window shows and blocks saving on).
3. `self.warnings` ← the kept clashes followed by `config_models.warnings(config)` evaluated
   *after* the resets of step 1 (findings in settings that do not apply: the value is kept because
   it may apply again later). For each of the latter print
   `Configuration warning at <path> (not in use now): <message>`. On a platform where the popup
   hotkey does not apply, the same clash is such a "not in use now" warning, not a kept clash.
4. Sample rate: let `stored` be `recording_options.sample_rate` of the configuration now. If it is
   neither `None` nor equal to `config_models.SAMPLE_RATE` (16000), print
   `Configuration note: recording_options.sample_rate is <repr(stored)> in the file; recordings are always made at <SAMPLE_RATE> Hz.`
   and keep the value (nothing reads it; recordings are always 16 kHz). A value the models reject
   was already replaced by 16000 in step 1, so it gets the problem line and no note.
5. Folders: for each setting of `config_models.setting_paths()` whose field metadata
   (`config_models.field_meta(keys)`) has `path == 'directory'` (today `misc.recordings_dir`, then
   `misc.log_dir`), call `app_paths.folder_problem(<value>)` (also for `None`); when it returns a
   reason, print `Configuration warning at <dotted path>: <repr(value)>: <reason>`. These are
   printed only: they are not added to `self.warnings` and the value is kept.

Output order of a whole load: schema notes (§9.3), profile line(s) (§10), problems (1), kept
clashes (2), not-in-use warnings (3), sample-rate note (4), folder warnings (5). A clean load of a
current-version file with no profile prints nothing.

## 12. Saving: `save_config(config_path=None)`

`config_path` defaults to `app_paths.user_config_path()` asked at call time. In order:

1. **Read-only refusal.** If `read_only` is set, or the file at `config_path` now declares a
   version greater than the program's (even if it was written after this load), raise
   `ConfigReadOnlyError` with the newer-file notice (§13) formatted with this instance's
   `file_version` and the program's version, and write nothing (no backup either). **[QUIRK]** in
   the second case `file_version` is whatever was loaded, which may be `None`, so the text says
   "schema version None".
2. **Validity refusal.** If `config_models.problems(config)` is non-empty (an invalid value of an
   applicable setting, a hotkey clash), raise `ValueError` with the findings joined by `'; '` as
   `<path>: <message>`, before the file is opened. The existing file is untouched and no backup
   is made. (Findings in settings that do not apply never block; their values are saved.) The
   read-only refusal comes first.
   **Added by #224 (after the rewrite): lists changed in the file meanwhile.** Before step 3, when the
   file declares the program's version and is the one last read or written, each list of
   `OUTSIDE_LISTS` (the hotwords, also a model's own, and the replacements) that differs in the
   file from what was last read or written there, and that was not changed in memory since, is
   taken over: into its layer and into force (a profile's list stays in force). A value the
   setting refuses is not taken. `save_config` returns the keys of the lists it took. Pinned by
   `tests/test_outside_lists.py`.
3. Build what is written: a deep copy of `config`, with the profile undone — each remembered
   replacement is replaced by what it replaced (§10) — and any `schema_version` key removed.
   The live configuration is not changed. **[QUIRK]** an edit made (e.g. in the settings window)
   to a setting the active profile covers is lost in the saved file: the base value comes back.
   A setting the profile covers and the user file never held is saved as the model default.
4. **Backup.** Look at the file on disk: if it does not exist, or declares a version equal to or
   above the program's (and no value moved from an old default is unsaved), do nothing.
   Otherwise keep a copy of it (bytes and timestamps, `shutil.copy2`), N being the version it had:
   if `<config_path>.v<N>.bak`, `.v<N>.<YYYY-MM-DD>.bak` or `.v<N>.<YYYY-MM-DD>-<n>.bak` already
   holds the same bytes, no copy; else the first free name of `<config_path>.v<N>.bak`,
   `.v<N>.<today, local>.bak`, `...-2.bak`, `...-3.bak`. An existing backup is never written
   (#235: a user who goes back takes the newest, so the present file must be among them). The copy
   is made under a temporary `.tmp` name and renamed; if it fails, the temporary file is removed,
   the exception goes up and nothing is written. `backup_for(config_path, version)` returns
   `(path, exists already)`; diagnostics names that path. A file on disk that cannot be parsed
   (YAML error, not UTF-8, unreadable) and a file that is not a mapping or declares no valid
   version count as version 1, so the garbage is backed up before it is replaced. A declared
   version is valid only when it is an `int` that is not a `bool` and at least 1; anything else
   (a string, `true`, `0`, a negative, a float) means 1.
5. **Write**, with `write_settings_file(path, data)`, which `change_list` uses too (#400). As UTF-8: the
   first line `schema_version: <program version>` and a newline, then the dictionary with `yaml.dump`
   (not `safe_dump`): block style (`default_flow_style=False`), keys sorted at every level (the
   dumper's default), PyYAML's default of not allowing unicode. The parent folder is not created, a
   missing parent raises `FileNotFoundError`.
   **Changed by #400: the file is always a whole one.** Before, it was emptied and then written, so a
   full disk left 24 bytes of it. Now the text goes to a new file `<name>.<8 characters>.tmp` in the
   folder of the real file (a link stays a link), is flushed to the disk and takes the place of the
   old file in one rename, with its owner, rights and further attributes. When anything fails, the
   exception goes up, the old file is as it was and nothing lies beside it.
   - Windows refuses the rename while another program has the file open: tried again for 0.75 s.
   - A file without the right to write is refused (`PermissionError`), as before.
   - Where the folder takes no new file but the file can be written (rights, a mount of its own), it is
     written in place as before, and the log says that this is not safe.
   - What a kill leaves is removed by the next start (`sweep_settings_temp`: our own names, older than
     an hour). Pinned by `tests/test_settings_file_is_whole.py`.
   **[QUIRK]** that last default means non-ASCII text (Chinese) is written as `\uXXXX` escapes
   inside double-quoted scalars: the file is pure ASCII and reads back identical.

## 13. The rc.7 schema-version machinery

(`config_upgrade.py` owns the steps and questions; this module owns what is done with them.)

- **`UpgradeState`**: `typing.NamedTuple` with fields in this order: `file_version`
  (`int` or `None` for no file), `program_version` (`int`), `read_only` (`bool`), `pending`
  (`list` of `config_upgrade.Question`).
- **`get_upgrade_state()`**: `UpgradeState(file_version, config_models.SCHEMA_VERSION (read now),
  read_only, a copy of pending_questions)`. The list is a copy; mutating it leaves the instance
  alone.
- **File versions after a load**: no file or unreadable YAML → `None`; an empty or unversioned file
  → `1`; otherwise the declared valid version. A file whose version is **greater** than the
  program's is **read-only**: no step runs on it, the version key is removed, everything it holds
  is merged in as it is (unknown keys, old-shape keys), `pending_questions` stays empty. A file
  of an intermediate version is upgraded starting from that version's step only.
- **Notices** (`notices()` / `get_notices()`): a list built at the time of the call:
  first, when `read_only`, the newer-file text with `{file}` ← `file_version` and `{program}` ←
  the program's version; then, when `pending_questions` is non-empty, the pending text (no
  placeholders). Both texts are looked up with `translate('config_upgrade', <English source>)`
  at the moment of the call (the interface language can change) and **the translated text is what
  gets `.format(file=…, program=…)`**. The same newer-file text, formatted the same way, is the
  message of `ConfigReadOnlyError` raised by `save_config`.
  - The two English source texts are keys of the Qt translation catalogue
    (`translations/whisperwriter_zh_TW.ts`, context `config_upgrade`): they must be reproduced
    **exactly** (copy them from the catalogue, not from the old file) or the zh-TW text is lost.
    The test that pins this compares what `translate` receives with the catalogue.
  - They must be the first argument of a literal `QT_TRANSLATE_NOOP('config_upgrade', '…')` at
    module level (the lupdate scan and `tests/test_i18n_coverage.py` read the source for
    literals).
- **`answer_upgrade(answers)`** (called by the settings window the moment it opens, before
  anything is edited): raise `ConfigReadOnlyError` (message free, not translated) if `read_only`,
  before anything else changes. Otherwise merge `answers` into `upgrade_answers` (answers
  accumulate across calls), then `reload_config()` (which re-reads the file with those answers, so
  unsaved in-memory edits are lost), then `save_config()` (which writes the new version and, via
  §12.4, the backup of the old file). All of it is one `saved_change()`: a failure of the save
  propagates, and the answers are forgotten, the old values in force and the questions pending again
  (#400; before, the answers stayed in force although the user was told "Cannot save").
- **`saved_change()`** (#400): a context manager for a change that is saved at once. It runs the block,
  then `save_config()`. When either raises, everything in memory but `schema` is as before, also what
  the save took over from the file (`_lists_on_disk`), and the exception goes on. `SAVE_ERRORS` names
  what a save raises: `ConfigReadOnlyError`, `OSError`, `ValueError`.
- **`reload_config()`**: `config ← load_default_config()` (a new object), then `load_user_config()`.
  `schema` is not rebuilt.
- **Profile overlays** are upgraded too (§10.3) but never produce pending questions.
- Everything the existing tests pin (listed in §15) is not repeated in the spec tests.

### 13.1 The per-model layer (0.2.1 #13, schema version 5)

Added after the rewrite; pinned by `tests/test_model_overrides.py`, designed in
`docs/model-settings-design.md` §6. The file's top-level `model_overrides` and `model_reviews` are
taken out of the parsed dict before the merge (like `schema_version`, they are never settings).
An override key that is not a `ui(model_scoped=True)` setting, or a value its setting refuses, is
dropped with a printed note; an id from before #42 is merged into its current name. After the
merge the global value of every model-scoped setting is remembered; after the profile the model id
is derived from the overlaid configuration (`model_ids.model_id`) and every model-scoped setting the
profile did not set takes the model's override (variant, then family) or the global value. A
`set_config_values` batch writes a CHANGED model-scoped value to the layer that provides it (an
unchanged one is skipped, so applying a whole form after a model switch copies nothing), then
re-resolves if the model changed. `save_config` writes the global values in place, the overrides
under `model_overrides`, the non-empty reviews under `model_reviews`.

## 14. `console_print(message)`

A class method. If there is an instance and `config['misc']['print_to_terminal']` is truthy,
`print(message)` (one positional argument, as given, no formatting). With no instance: nothing.
The flag is read at every call (a live setting; tests flip it through `set_config_value`).
The default is `False` (#310); a stored value is kept.
**[QUIRK]** with an instance whose configuration lacks `misc` or the flag, the lookup raises
`KeyError` (and a non-dict `misc` raises `TypeError`): the helper is not defensive. It can be
called from the audio callback's thread; there is no locking anywhere in this module.

## 15. Tests that already pin parts of this module (not duplicated)

- `tests/test_config_schema_version.py`: no effective value changes on the committed templates and
  rc.4/rc.5 shaped files (golden file), the version never becomes a setting, empty file = defaults,
  templates carry the version, first line of a saved file is the version, save/reload round trip,
  backup `.v<N>.bak` behaviour (created on first save, never overwritten, dated names beside an
  existing one, no copy of bytes already kept, none half written, none for a current or new file,
  named for the file's version), newer files (loads what it understands, no step runs, save
  refused with the file untouched, notice names both versions, writable again after a replace and
  a reload), questions (headless defaults and nothing written, notice mentions Settings, answering
  saves and backs up, the next start does not ask, an unanswered question is asked again, reload
  keeps answers, answering a read-only file is refused), an old-shaped profile is upgraded.
- `tests/test_settings_upgrade.py`: the settings window's use of `pending_questions`, `read_only`,
  `file_version`, `answer_upgrade`, `save_config` (these are patched or assigned directly).
- `tests/test_config_models.py` (FacadeCase): live config loads with no problems and no changed
  values, whole missing sections get defaults, unknown keys survive load-save, a profile applies
  and is not saved, a wrongly typed value is reported with its path and replaced, nulls, unquoted
  on/off, load-save-load identity, only valid values are written, the saved file reads in rc.3's
  loader, mode-switch edits through `set_config_value`, `get_config_value` for every path,
  `set_config_value` rejects and keeps the old value, sections are plain dicts, unknown section is
  `{}`.
- `tests/test_config_rc4d.py`: a stored sample rate loads and round-trips, the "different rate" note
  is logged once and 16000/absent logs nothing, folder settings round trip, a hand-edited
  unusable folder is a warning and kept, hotkey clashes at load keep the values and warn while an
  invalid value is still replaced.
- `tests/test_app_paths.py::ConfigManagerUsesTheResolvedPath`: load, `config_file_exists`, save use
  `app_paths.user_config_path()`.
- `tests/test_apply_metadata.py::test_console_output_follows_the_setting`.
- `tests/test_status_indicator.py`, `tests/test_whispercpp_device.py` (migrations through load,
  `get_problems`); `tests/test_windows_default_config.py` (builds a manager by hand);
  `tests/test_lazy_import.py` (the by-hand construction recipe in a fresh interpreter);
  `tests/test_evalset_score.py` and `tests/test_updater.py` (`initialize`, profile env var);
  `tests/test_licensing.py` (§17).
- Dozens more use a patched manager only as a fixture (`ConfigManager._instance`,
  `reload_config`); they fix the construction recipe and the attribute names of §3.

## 16. Dependents (call sites, 2026-12-06)

- `src/whisperwriter/main.py`: `ConfigManager.initialize()` at start-up (it also hands the folders to
  `app_paths`), `config_file_exists()` to decide a first run, `get_config_value` /
  `get_config_section` everywhere, `console_print` for the terminal log.
- `src/whisperwriter/ui/settings_window.py`: `get_schema()`, `get_upgrade_state()`, `get_notices()`,
  `answer_upgrade()`, `set_config_values()` for the whole form, `set_config_value(None, …api_key)`,
  `save_config()`, `reload_config()` (reset, discard), catching `RuntimeError` while uninitialised
  and `(OSError, ValueError)` from `answer_upgrade`.
- `src/whisperwriter/diagnostics.py`: `get_upgrade_state()` (the 「診斷」 page).
- `src/whisperwriter/selftest.py`, `src/whisperwriter/evalset/score.py`: `initialize()`, `set_config_value`.
- `src/whisperwriter/audio_stats.py`, `src/whisperwriter/result_thread.py`, `src/whisperwriter/transcription.py`, `src/whisperwriter/key_listener.py`,
  `src/whisperwriter/input_simulation.py`, `src/whisperwriter/whispercpp_backend.py`, `src/whisperwriter/ui/app_window.py`,
  `src/whisperwriter/ui/correction_panel.py`: `get_config_value` / `get_config_section` / `console_print`.
- `bin/whisperwriter` and the MSI spec reference the module/profile variable by name only.

## 17. Licensing note for the rewrite

`tests/test_licensing.py` lists `src/whisperwriter/utils.py` in `UPSTREAM_DERIVED` (such files must carry no
SPDX header). A clean-room rewrite adds the standard two-line Apache-2.0 header and removes
`src/whisperwriter/utils.py` from that tuple in the same commit. `docs/provenance.md` and the ledger are updated
by the rewrite's own ledger, as for the other four files.

## 18. Not pinned

- The exact wording of the YAML-error line (§9.2) and the `RuntimeError` message of the
  uninitialised state (neither is parsed by anything; tests check only the words noted above).
- The untranslated message of the `ConfigReadOnlyError` that `answer_upgrade` raises.
- Concurrency (nothing is locked; `console_print` may be called from any thread).
- The behaviour on a profile whose top level is a non-mapping (a list): the merge raises an
  `AttributeError`; nothing depends on it and it is not tested.
