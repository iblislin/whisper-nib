# Config schema → pydantic v2: design notes and TDD test list

Status: **implemented** (2026-12-05); every entry's red/green/refactor record is in
`docs/config-pydantic-ledger.md`. (Was: design only.) The list below is written up front
on purpose (tdd-cycle-control §2): entries are names, never assertions. Each entry becomes one
red → green → refactor cycle; boundaries discovered mid-cycle are appended here, not slipped into
the current test. The work is finished when every entry is a passing test or struck out with a
reason.

## Why

Today `config_schema.yaml` feeds two consumers that disagree: `ConfigManager` reads only `value`,
while the settings window alone reads `enabled_when`, ranges, options and formats. Validity and
applicability therefore exist only in the UI. Goal: **one typed source of truth** (pydantic v2
models) consumed by the loader, the settings window and the tests.

## Design decisions to confirm before the first cycle

1. **Three kinds of "mutual exclusion", three mechanisms.**
   - *Not applicable* (e.g. `flash_attn` while `use_gpu` is off): **data**, not code —
     `applies_when` metadata on the field (`json_schema_extra`), evaluated by one shared function.
     Never a validation error; the value is kept.
   - *Conflict* (e.g. two hotkeys identical): a validation error raised by a model validator
     **and** reported per field, so both loader and UI show it.
   - *Mode choice* (`use_api`, `local.backend`): see 2.
2. **Mode choice is NOT a discriminated union of the stored data.** A strict union would drop the
   inactive branch (API settings disappear while `use_api` is off), breaking the rule "disabling
   never clears the stored value". All sections stay present; the mode only drives
   applicability. Errors inside an inactive section are warnings and do not block Save (this
   ratifies rc.3's call).
3. **`ConfigManager` stays as a facade** with its current API (`get_config_value`,
   `get_config_section`, `set_config_value`, `save_config`, `reload_config`, `apply_profile`,
   `config_file_exists`, `initialize`, `get_schema`), so the ~60 call sites do not change in this
   migration.
4. **Existing `config.yaml` files must load unchanged** (Linux live config, Windows A, colleagues'
   MSI installs). Unknown keys are preserved on save, not dropped.
5. **UI hints live on the fields** (`widget`, `list`, `hotkey`, `secret`, `format`,
   `display_after`, `applies_when`, labels/descriptions), so the settings window is generated
   from the models, not from the YAML.
6. **`config_schema.yaml` is retired only after a parity test against it passes** (cycle K1
   first — a characterization test that pins today's keys, defaults, types, ranges and options).
7. Packaging: pydantic-core must be collected by PyInstaller; the MSI smoke test must import it.

## Test list

### K — parity with today (write first; characterization)
- K1 every key in `config_schema.yaml` exists in the models with the same default
- K2 every key's type, min/max/step, options and list/hotkey/secret/format metadata match
- K3 `enabled_when` in the YAML is represented as `applies_when` with the same condition
- K4 descriptions carried over (tooltips unchanged)

### A — loading and compatibility
- A1 the user's real Linux `config.yaml` loads with no errors and no changed values
- A2 the Windows template `config.zh-TW.windows.yaml` loads
- A3 a config missing whole sections gets defaults for them
- A4 unknown keys survive a load → save round-trip
- A5 a profile overlay (`profiles/<name>.yaml`) applies on top, as `apply_profile` does today
- A6 a wrongly typed value in the file is reported with its dotted path, and the app still starts
  with the default for that key
- A7 `null` keeps meaning "use the default/auto" where it does today (language, sound_device)
- A8 (appended during A2) `whispercpp.flash_attn: off` / `on` written unquoted (YAML 1.1 reads
  them as booleans) loads with no problem and keeps its stored value, as rc.3's window
  already read it
- A9 (appended during A2) a wrongly typed value in a not-applicable setting is a warning, and
  its value is kept rather than replaced by the default (decision 2: disabling never clears)

### B — field validation
- B1 int/float ranges reject out-of-range values (temperature 0.0–1.0, threads 1–64, …)
- B2 option fields reject values outside their options
- B3 URL-format fields reject non-http(s) values
- B4 replacements are validated by the existing DSL parser (no second grammar)
- B5 list fields keep their stored delimited-string format on save
- B6 hotkey fields accept every name the key listener produces (left/right modifiers, f13, …)
- B7 sound_device accepts a legacy integer index and a device name
- B8 (appended during G2) every value the rc.3 window can store for a setting it shows no
  error for is accepted by the model — in particular an emptied editable dropdown
  (`api.model`) is stored as `null`

### C — applicability
- C1 `flash_attn` not applicable while `use_gpu` is off
- C2 OpenCC fields not applicable unless language ∈ {zh, yue, auto}
- C3 `cjk_latin_spacing` not applicable unless language ∈ {zh, yue, ja, auto}
- C4 API section not applicable while `use_api` is off; local section not applicable while on
- C5 backend-specific sections apply only to the selected backend
- C6 a not-applicable field keeps its value through save
- C7 every `applies_when` refers to an existing field and to values that field can take
  (schema self-check)
- C8 sweep: every remaining field reviewed for a missing applicability rule (append findings
  here as new C-entries)
- C9 (found by C8) `recording_options.silence_duration` applies only for recording_mode
  continuous / voice_activity_detection (result_thread.py creates the VAD only for those)
- C10 (found by C8) `post_processing.writing_key_press_delay` does not apply for
  input_method clipboard (input_simulation.py passes the interval only to the typing methods)
- C11 (found by C8) `whispercpp.vad_model_path` applies only while `local.vad_filter` is on
  (whispercpp_backend.py: `vad = bool(vad_model_path) and bool(vad_filter)`)
- ~~C12 (found by C8) `correction_popup.hotkey` and `updates.*` are Windows / MSI only~~ —
  struck: that is the platform, not another setting; applies_when conditions name settings
- ~~C13 (found by C8) `common.hotwords` "ignored when use_api is true"~~ — struck: with use_api
  on, transcription.py still sends hotwords to a non-OpenAI base_url, so the condition is
  unknowable from the settings (ui-design.md: then keep it enabled). Its description is
  therefore partly inaccurate; left verbatim (K4 pins descriptions), reported instead

### D — conflicts
- D1 two activation hotkeys identical → conflict reported on both fields
- D2 activation hotkey equal to the correction-popup hotkey → conflict
- D3 conflicts inside a not-applicable section are warnings, not errors

### E — modes
- E1 switching `use_api` flips applicability of API/local sections without touching values
- E2 switching `backend` flips the backend sections the same way

### F — persistence
- F1 load → save → load is identity for every field
- F2 save writes only valid values; an invalid edit is never written
- F3 the saved file stays readable by the previous release (rc.3) — no format change

### G — facade
- G1 `get_config_value` returns the same values as today for every key path
- G2 `set_config_value` validates and rejects an invalid value
- G3 `get_config_section` returns plain dicts as today
- G4 (appended during G2) the settings window's Save stores an invalid value of a
  not-applicable (hidden or greyed-out) setting without raising: rc.3 lets such a window save
  (decision 2), but `set_config_value` now rejects invalid values one key at a time

### H — UI generated from the models
- H1 each field's widget is chosen from its type/metadata exactly as the rc.3 rules table does
- H2 tooltips come from field descriptions
- H3 `display_after` ordering is honoured
- H4 a field's validation error appears under that field and disables Save

### I — loader/UI consistency (the reason for the migration)
- I1 for every field and a set of generated configs, the widget's enabled state equals the shared
  applicability function
- I2 for every field, the UI accepts exactly the values the model accepts (sampled at range edges
  and option sets)
- I3 the UI never reports an error the loader would not, and vice versa

### J — packaging
- J1 the PyInstaller build includes pydantic-core (import check in the frozen app)
- J2 MSI smoke test on CI starts the app and loads the default config through the models

### rc.4 wave D additions (red/green records in `docs/rc4-waveD-ledger.md`)
- K4′ (supersedes K4) descriptions are rewritten in our own words, not carried over: every
  setting has one and none reuses an upstream sentence (`test_config_rc4d.R1`)
- K5 every field has an explicit English `title`; acronyms canonical (`T1`, `T2`)
- A10 `recording_options.sample_rate` still loads and round-trips, is not in the window, the
  app always records at `SAMPLE_RATE` (16000), another stored value is logged once (`S1`–`S4`)
- C12′ (replaces the struck C12) platform and capability rules: `platforms` / `requires` field
  metadata and `option_platforms` / `option_requires` per option, evaluated by the SAME
  `applicability()` with an injected `Environment(platform, capabilities)` — platform mismatch
  → hidden, missing capability → greyed with the reason (`P1`, `P2`, `P5`, `P6`)
- C13′ every platform / capability name used is known (`P7`)
- D4 the loader's and window's findings use the environment: on Linux the Windows-only popup
  hotkey does not apply, so its conflict with an activation key is a warning on both sides
  (`P8`; I3 now runs on a fake win32 and a Linux environment)
- A11 `misc.recordings_dir` / `misc.log_dir` (null = default) load and round-trip; the
  effective folder is env var > config > default (`F1`, `F2`)
- A12 a hotkey conflict found at load is a warning; the user's values are kept (`H1`)
