# The configuration schema version (rc.7 item 1)

`config.yaml` carries a top-level `schema_version` (an integer). Version 1 is the shape 0.2.0
wrote before the key existed, so **a file without the key is version 1**. The program's own
version is `config_models.SCHEMA_VERSION`; the steps between versions are `config_upgrade.STEPS`
(a test pins `SCHEMA_VERSION == len(STEPS) + 1`).

| Version | Step | What it does |
|---|---|---|
| 1 → 2 | `upgrade_1_to_2` | rc.5: `misc.hide_status_window` and `misc.recording_indicator` became `misc.status_indicator` |
| 2 → 3 | `upgrade_2_to_3` | rc.6 item 6: `model_options.whispercpp.use_gpu` (bool) became `device` (`gpu` / `cpu`) |
| 3 → 4 | `upgrade_3_to_4` | rc.8 item 3: `model_options.common.hotwords`, `recording_options.activation_key`, `post_processing.replacements` and `post_processing.opencc_keep` became YAML lists |
| 4 → 5 | `upgrade_4_to_5` | 0.2.1 #13: the file may carry the top-level keys `model_overrides` and `model_reviews`; the step changes no content |
| 5 → 6 | `upgrade_5_to_6` | 0.4.0 #235: a stored `misc.whisper_stream_preview: false` is dropped, so the new default (on) holds |
| 6 → 7 | `upgrade_6_to_7` | #272: a stored `model_options.whispercpp.threads: 4` is dropped, so the new default (empty: automatic) holds |
| 7 → 8 | `upgrade_7_to_8` | #315: a stored `model_options.common.initial_prompt` that is exactly a text we shipped is cleared |
| 8 → 9 | `upgrade_8_to_9` | #272: the settings of the faster-whisper engine go; whisper.cpp is the only engine |
| 9 → 10 | `upgrade_9_to_10` | #439, #521: `misc.bopomofo_words` and `misc.bopomofo_export` go; words from an exported file are not read any more |

### Version 10: no exported words

Only 0.5.0-rc.1 to rc.10 had the two settings: a file that Microsoft Bopomofo or ASUS Smart Input exported,
and a switch for it. The step drops both and changes nothing else. `misc.bopomofo_direct` keeps its value: it
reads another file, so nobody is switched over to it. The exported file is not touched. An older program opens
a version-10 file read-only.

### Version 9: one engine

Up to version 8 `model_options.local.backend` chose between faster-whisper (`ctranslate2`, the default)
and whisper.cpp. The step drops `ctranslate2` and the five settings that only that engine read: `model`,
`model_path`, `device`, `compute_type` and `without_timestamps` of `model_options.local`, also in
`model_overrides`. Two things are done only when the file ran faster-whisper (it says so, or it names no
engine and has one of the five):

- `device: cpu` becomes `model_options.whispercpp.device: cpu`. The program saves every setting, so the
  `gpu` stored for the engine that was not in use was nobody's choice.
- A null `whispercpp.vad_model_path` goes, for the same reason: the default is now the shipped file, and
  with null the VAD filter would be off.

A profile that names no engine moves nothing (`without_engine`): which engine ran is in the settings below it.

The model is not taken over, because a CTranslate2 folder cannot run in whisper.cpp. Without a model path
the program chooses a ggml file on the computer and remembers it (`models.md`, "Resolution order"), or
offers the download. Somebody who lost the
engine this way is told once (`engine_notice.py`). With whisper.cpp selected already only the left-over
settings go. An older program opens a version-9 file read-only.

### Version 8: no prompt text of ours

Up to version 7 our configurations came with a text in `initial_prompt`, and every save wrote it. It did
nothing with the whisper.cpp engine; from 0.5.0 on that engine reads the setting. The step clears the
value once, in the shared settings and in `model_overrides`, and only when it is character for character
one of the four texts we ever shipped (`config_upgrade.SHIPPED_INITIAL_PROMPTS`). Any other text is the
user's and stays, and so does one of the four in a version-8 file. A 0.4.0 program opens a version-8 file
read-only; it works with it as before and saves nothing.

### Version 7: automatic threads

Up to version 6 the default was 4 threads on every computer, and every save wrote it. The step drops
a stored 4 once; any other number is the user's choice and stays, and so is a 4 in a version-7 file.
A profile that means its 4 declares `schema_version: 7`. A program of an older version opens a
version-7 file read-only; with the whisper.cpp engine, 0.4.0-rc.1 and rc.2 also report an empty `threads` as a
configuration problem and use 4.

### Version 6: the live preview is on by default

Up to version 5 the setting was off and mostly hidden, and every save writes every setting, so a
stored `false` was nobody's choice. The step switches it on once; the first save writes version 6, and
a `false` in a version-6 file is the user's own and stays. That is why this default is changed by a
step and not by `config_defaults.HISTORICAL_DEFAULTS`, which would undo the user's `false` at every
load (`config_defaults.CHANGED_BY_A_STEP` tells the guard test). A profile goes through the chain at
every load: one that means its `false` declares `schema_version: 6`. A 0.3.x program opens a
version-6 file read-only.

### Version 5: per-model overrides

`model_overrides: {<model id>: {<section>: {...}}}` holds per-model values of the settings marked
`ui(model_scoped=True)`, and `model_reviews: {<model id>: {accepted: {...}, declined: {...}}}`
records what the user did with a model's recommendations (docs/model-settings-design.md §6, §7).
Step `upgrade_4_to_5` moves nothing and applies no recommendation; it exists so that a version-4
program sees such a file as newer and leaves it read-only, instead of saving it without the
overrides it does not apply.

### Version 4: the list settings

The four settings marked `ui(list=...)` were comma-separated strings up to version 3. From
version 4 they are lists of strings, one item each (`type` `list` in the UI schema). Step
`upgrade_3_to_4` turns a stored string into the list of its items with
`config_models.comma_items` (split on commas, trimmed, empty items dropped), in the same order and
with the same text the readers made of it; an item the replacements DSL would ignore as malformed
is carried over unchanged, so the step drops nothing. It asks no question, leaves a value that is
already a list (or null, or absent) alone, and runs on `profiles/<name>.yaml` overlays like on the
file. The saved file always holds lists (`utils.ConfigManager.save_config` normalises them).

The models still ACCEPT a comma-separated string (and null as the empty list) for these four
settings, so a hand-edited old-style value in a file already marked version 4 keeps working: the
loader splits it, and the next save writes the list. The engines take the hotwords as the items
joined with `, ` (`config_models.items_text`); the iOS settings export joins the replacements,
the OpenCC keep list and the hotwords the same way (`tools/export_ios_settings.py`), because the
phone still reads comma-separated strings.

rc.6 item 9 (`misc.save_recordings` may be `-1`, unlimited) needed no step: the stored value was
already valid.

## Upgrading

* **One function per step**, `upgrade_N_to_N+1(config, ask)`, registered in order in `STEPS`.
  Opening a file of version N runs every step from N to the latest (a version-1 file opened by a
  version-4 program runs 1→2, 2→3, 3→4).
* A step is **pure on the dict** apart from `ask`, has its own tests and is **never edited once
  released**: a later fix is a new step. A step is written to be harmless on a file that is
  already in the newer shape (every file written before rc.7 is "version 1", whatever its shape).
* Adding a step: append the function to `STEPS`, raise `SCHEMA_VERSION`, raise `schema_version`
  in `config.zh-TW.yaml` and `config.zh-TW.windows.yaml`, add the step's tests. Nothing else.
* The loader (`utils.ConfigManager.load_user_config`) takes `schema_version` out of the file's
  dict, so it is **never a setting**; `save_config` writes the program's version as the file's
  first line. Profiles (`<name>.yaml` from the user's profiles folder,
  `app_paths.user_profiles_dir()`, else `profiles/`; #43) go through the same chain, with default
  answers.
* Loading never writes. The file is rewritten by the next save (Apply / OK in the settings
  window), and **before** that rewrite a file of an older version is copied to
  `config.yaml.v<N>.bak` (N = the version it had). A backup that already exists is never
  overwritten: the file then goes to `config.yaml.v<N>.<YYYY-MM-DD>.bak` (local date; then `-2`,
  `-3`, ...). No copy is made when a backup of the same version holds exactly the same bytes.
* Going back to the older program (#235): first copy the present `config.yaml` somewhere else
  (changes made since the upgrade are only there), then copy the **newest** `config.yaml.v<N>*.bak`
  over `config.yaml`. Newest means the file's own modification date: a backup keeps the date of the
  last save of the file it was made from.
* Old defaults (0.2.1 #68, `config_defaults.py`): a stored value equal to an earlier default of
  its setting (`HISTORICAL_DEFAULTS`) and different from the current default is loaded as the
  current default, in memory only (not a schema step: the version does not change). The first
  save writes it, after copying the file to `config.yaml.v<N>.bak` the same way. The per-model
  layer follows the rule; profiles do not. When a release changes a default, list the old value
  in the table; `tests/test_default_migration.py` fails until it is listed, and the release
  checklist adds a snapshot (`tools/snapshot_defaults.py`, see its docstring).

## Questions

A step that needs the user's choice calls `ask(Question(id, title, explanation, options,
default))` and uses the answer (`Option(value, label)`; ids are `v<target version>.<name>`; the
texts are English sources marked `QT_TRANSLATE_NOOP('config_upgrade', ...)`). Nothing released
asks anything yet; the mechanism is tested with steps defined in the tests.

* The settings window collects **all** questions of the chain and shows them in **one** themed
  modal (`ChoiceModal`, ui/widgets/choice_modal.py: one row per question, a button group per choice, the
  recommended option preselected and labelled), the first time the window is shown. 「套用」
  saves the answers through `ConfigManager.answer_upgrade` (the file is written in the new
  version, with its backup), so **nobody is asked again**; 「稍後再決定」 keeps the recommended
  answers in use for this run and the same questions return at the next start.
* A start without a window (tray only) takes the defaults and prints a notice; the settings
  window shows the same notice above the tabs until the questions are answered.

## A file newer than the program

The loader runs no step, uses what it understands (unknown keys are kept in memory as they
always were) and sets the manager read-only: `ConfigManager.save_config` raises
`ConfigReadOnlyError`, so **the file is never overwritten**; the settings window shows a notice
and disables 「套用」 / 「確定」; 「診斷」 has a 「設定檔版本」 section saying so. Replacing the file with
a current one and reloading makes it writable again.

## Portability classes

Every setting carries `ui(portability=...)` (a test fails for one without it):

* `portable`: an ordinary preference (hotkeys, language, text adjustments, decoding options).
* `machine`: tied to this computer: folders and model paths, the engine
  and device choices, the sound device, the input backend and input method, the API
  address (it may be a tunnel on this machine), `use_api`.
* `secret`: the API key. Never exported, never logged.

The classes are for the configuration export / import (`config_transfer.py`): export writes the
`portable` fields plus `schema_version`; import runs the same upgrade chain (with its questions),
lists every change for confirmation, keeps `machine` fields from the current computer and never
reads `secret` fields from the imported file.
