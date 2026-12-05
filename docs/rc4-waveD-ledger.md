# rc.4 wave D (settings and config): test list and TDD ledger

Scope: `docs/rc4-plan.md` → Wave 2 — D, plus the parent's item list (13 items). The list below
was written before the first cycle; entries are names, not assertions. Boundaries found during a
cycle are appended, not slipped into the cycle. Red = the test's first run before the
implementation; green = the full suite
(`QT_QPA_PLATFORM=offscreen ~/venv/whisper-writer/bin/python -m unittest discover -s tests -p 'test_*.py'`).
Baseline on main `1d28a66`: `Ran 830 tests in 197.016s / OK (skipped=1)`.

## Test list

### T — titles (item 1)
- T1 every setting has an explicit English title, and the schema entry carries it
- T2 acronyms in titles are spelled canonically (allow-list), with a control that the rule fails on 'Use api'
- T3 the window shows the title (field label, toggle text)
- T4 the hotwords description says only api.openai.com ignores them in API mode

### R — descriptions in our own words (item 13)
- R1 every setting has a description; none reuses a sentence of upstream's rc.3 text; the file carries the Apache-2.0 header

### S — sample rate (item 2)
- S1 sample_rate is not in the settings window
- S2 a config with sample_rate still loads and round-trips the key unchanged
- S3 recording and transcription always use 16000 Hz
- S4 a stored sample_rate other than 16000 is logged once at load

### P — platform / capability applicability (item 3)
- P1 applicability takes an injected Environment; a platform mismatch hides the setting
- P2 an unmet `requires` greys the setting with a reason
- P3 the window, given a fake win32 Environment on Linux, hides input_backend and shows correction_popup.hotkey
- P4 on Linux, correction_popup.hotkey and updates.* are hidden; a tab whose settings are all hidden is hidden
- P5 option-level platforms hide an option (input_method ydotool / dotool on win32)
- P6 option-level requires grey an option with a reason (backend ctranslate2 without ctranslate2)
- P7 every platforms / requires name is a known platform / capability (schema self-check)
- P8 the loader's findings use the environment (a bad value of another platform's setting is a warning)

### F — recordings and log folders (item 4)
- F1 misc.recordings_dir / misc.log_dir exist with a null default; old configs load and round-trip
- F2 the resolver's precedence is env var > config > default (recordings and logs)
- F3 every path setting is a PathField (no typed path); PathInput is gone
- F4 null shows 「預設（目前：…）」 with the resolved default
- F5 when the env var overrides, a note under the field says so
- F6 transcription and the correction popup read the recordings folder through the resolver
- F7 the frozen build no longer pre-sets WHISPER_RECORDINGS_DIR (it would hide the config value)

### C — component wiring (item 5)
- C1 hotwords / opencc_keep are 3-column ChipEditors with the same stored format
- C2 activation keys are a keycap ChipEditor whose add action is the 「錄製」 button
- C3 a chord is shown as one keycap per key with friendly names (Ctrl, Shift, Space, 右 Ctrl…)
- C4 unit fields are a number_with_unit (filled label)
- C5 replacements stay the pair table

### H — load-time hotkey conflict (item 6)
- H1 a conflict at load is a warning and the user's values are kept (no reset to defaults)
- H2 hidden-section errors still do not block Save (unchanged; pinned)

### W — Win+Q in Settings (item 7)
- W1 the message shows the ACTIVE hotkey and why
- W2 「讓 Win+<letter> 可以使用…」 is shown only while the configured Win+letter is not registered (any letter)
- W3 the button asks through a Modal, merges the letter, reloads Explorer, re-registers live
- W4 「還原」 removes the letter from DisabledHotkeys
- W5 a hotkey edit re-registers live
- W6 the tray menu has no 「啟用 Win+Q」; texts updated
- W7 the correction popup's shortcut table shows the hotkey actually registered

### N — notices (item 8)
- N1 announce_paste uses Phosphor arrows-clockwise / copy and Fomantic green / orange
- N2 the four SVGs are unmodified Phosphor 2.1.1 files listed in the README table

### I — recording indicator without a compositor (item 9)
- I1 the selection logic: compositor → translucent, none → mask
- I2 with a mask, the corners are outside the mask region

### CP — correction popup (item 10)
- CP1 list status icons are Phosphor icons, no emoji
- CP2 a disabled primary button looks disabled (opacity .45)

### TK — tokens (item 11)
- TK1 the local tokens of tracks B and C live in the theme tokens, documented in docs/ui-theme.md

### E — eval tool (item 12)
- E1 bin/whisper-evalset applies the theme

## Ledger

## T1 / T2 / T4 — titles, canonical acronyms, the hotwords description (item 1)
- tests: `tests/test_config_rc4d.py::T1ExplicitTitles` (2), `T2AcronymsInTitles` (3, one a control that the rule rejects 'Use api'), `T4HotwordsDescription`
- red: `KeyError: 'title'`; `Lists differ: ['model_options.use_api', 'model_options.c[1661 chars]nel'] != []`; `None != 'Base URL'`; `'api.openai.com' not found in "Local model only: … Ignored when use_api is true."` (all predicted)
- implementation: `title=` on every Field; `field_entry` copies it into the schema entry; the window's label is `meta['title']` (falling back to the derived name). The hotwords text now says the local model always uses them and in API mode they go to every server except api.openai.com (checked in `transcription.py`, `'api.openai.com' not in base_url`).
- deviation: the same edit of the field block also wrote the `platforms` / `requires` / `option_platforms` / `option_requires` metadata of item 3 (inert data until the P cycles below give it meaning; K2 ignores unknown keys). Recorded here rather than hidden.
- existing tests changed: `test_settings_widgets…test_no_help_buttons_tooltips_on_label_and_input` (toggle text 'Use API', tooltip word 'decoder' instead of upstream's 'randomness').

## R1 — descriptions in our own words, Apache header (item 13)
- tests: `R1DescriptionsInOurOwnWords` — every setting has a description; no sentence (> 25 chars) of the rc.3 fixture's 50 descriptions appears in a model description (controls: 50 read, > 40 sentences split); the file's first two lines are the Apache header
- red: `Lists differ: [('model_options.use_api', 'Toggle to choo[11900 chars]效。')] != []` and the header test (the GPL-only docstring) — predicted
- implementation: every description written anew from the behaviour in the code (key_listener's auto selection, transcription's API path, result_thread's VAD and min_duration, …), as English source strings (the updates.channel text was zh-TW). The first green run still found one fragment, `ggml-breeze-turbo-r32-q8_0.bin.` (split after "e.g."), reworded. Header added; LICENSING.md (both languages) and docs/provenance.md updated.
- existing tests changed: `K4Descriptions` no longer compares verbatim (it checks every rc.3 setting still has a description); `H2TooltipsFromDescriptions` compares with the models' descriptions.
- green (T + R, related modules): `Ran 109 tests in 6.350s / OK (skipped=1)`
- REFACTOR: none (declarations only).

## S1–S4 — sample rate fixed at 16 kHz (item 2)
- tests: `test_settings_rc4d.py::S1NoSampleRate`; `test_config_rc4d.py::S2SampleRateStillLoads`, `S3AlwaysSixteenKilohertz` (the constant; a saved WAV is 16 kHz with 44100 in the file; no reader calls `get('sample_rate')`, control: both files use the constant), `S4LoggedOnce` (one line for 44100, none for 16000 or absent)
- red: `AttributeError: module 'config_models' has no attribute 'SAMPLE_RATE'`; `'recording_options.sample_rate' unexpectedly found in {…}`; `44100 != 16000`; `'SAMPLE_RATE' not found in 'import time…' : control: src/result_thread.py uses the constant`; `0 != 1 : []` (all predicted; S2 passed at once, it pins existing behaviour)
- implementation: `config_models.SAMPLE_RATE = 16000`; the field keeps loading (`in_window=False` metadata, `widget_kind` → None); result_thread and transcription (3 places) use the constant; `load_user_config` prints one `Configuration note:` line when the file holds another rate.
- existing tests changed: H1 / I2 skip sample_rate; the number-field count is 6.
- related modules: `Ran 111 tests in 7.730s / OK (skipped=1)`
- REFACTOR: none needed (four readers became one constant in the green step).
- full suite after T, R, S: `Ran 847 tests in 156.845s / OK (skipped=1)` (one earlier run failed `test_updater…test_schema_channel_defaults_to_stable`, which pinned the old zh-TW channel text; it now checks the English source string).

## P1–P8 — platforms / requires with an injected Environment (item 3)
- tests: `test_config_rc4d.py::P1PlatformHides` (3), `P2RequiresGreys`, `P5P6OptionAvailability` (3), `P7KnownNames` (2, control ≥ 10 metadata names seen), `P8FindingsUseTheEnvironment`; `test_settings_rc4d.py::P3FakeWindowsOnLinux` (2), `P4Linux` (3: tabs hidden, a greyed dropdown item, a greyed button-group option)
- red: `AttributeError: module 'config_models' has no attribute 'Environment'` (predicted; the module-level fixtures need it, so every test of both files errored at import)
- implementation: `config_models.Environment(platform, capabilities)`, `PLATFORMS`, `CAPABILITIES` (name → zh-TW reason), `detect_capabilities()` (frozen win32 → updater; `find_spec('ctranslate2')`; `shutil.which` for ydotool / dotool), `current_environment()` cached; `applicability(keys, values, environment=None)` checks the field's `platforms` (→ hidden) and `requires` (→ greyed) before the `applies_when` conditions; `option_availability()` for options; `findings/problems/warnings(config, environment=None)`. Window: `SettingsWindow(environment=None)`, options of another platform not offered (kept only while stored), unmet options greyed with the reason as tooltip (`ButtonGroup.set_option_enabled`, a disabled QStandardItem), `refresh_tabs()` hides a tab with no shown setting.
- metadata (the sweep): `recording_options.input_backend` linux; `correction_popup.hotkey` win32; `updates.*` win32 + requires updater; `input_method` options ydotool / dotool linux + their tools; `local.backend` option ctranslate2 requires ctranslate2. Nothing else in the schema is OS-specific (whispercpp paths are per platform by value, not by meaning).
- boundary found and fixed in the same cycle: on Linux the conflict between an activation key and the popup hotkey is a warning (the popup side does not apply), but the window's `model_errors()` still put its message under the activation key, where it blocked Save — the loader did not call it an error. `I3UiErrorsAreLoaderErrors` now runs on both a fake win32 and a Linux environment and caught exactly that (`Lists differ: ['recording_options.activation_key'] != []`); `model_errors()` skips a not-applying finding on a setting that itself applies.
- existing tests changed: D2 / D3 / H4 judge the popup-hotkey conflict in a fake win32 environment (the hotkey is Windows-only now); `test_settings_models.window()` takes an environment.
- related modules: `Ran 126 tests in 8.419s / OK (skipped=1)`
- REFACTOR: `has_rules()` replaced the window's `conditions_of()` test so platform-only fields are refreshed too; `field_meta()` shared by applicability and has_rules.
