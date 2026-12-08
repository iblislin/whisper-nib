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
- red: `AttributeError: module 'config_models' has no attribute 'SAMPLE_RATE'`; `'recording_options.sample_rate' unexpectedly found in {…}`; `44100 != 16000`; `'SAMPLE_RATE' not found in 'import time…' : control: src/whisperwriter/result_thread.py uses the constant`; `0 != 1 : []` (all predicted; S2 passed at once, it pins existing behaviour)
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
- full suite: `Ran 862 tests in 187.328s / OK (skipped=1)`; committed `b5b9cf3` with T, R, S.

## F1–F8 — recordings and log folders (item 4)
- tests: `test_config_rc4d.py::F1FolderSettings` (2), `F2Precedence` (4), `F6ReadersUseTheResolver`, `F7FrozenDoesNotPresetTheVariable`, `F8HandEditedFolderIsChecked` (2, appended: Track A's "a hand-edited path is still validated at load"); `test_settings_rc4d.py::F3F4F5Folders` (4: every path setting is a PathField nobody can type in — 4 files + 2 folders, control; null shows 「預設（目前：…）」; a chosen folder is stored and 「清除」 returns to null; the env-var note)
- red: `KeyError: 'misc.recordings_dir'` / `'recordings_dir'`; `module 'app_paths' has no attribute 'configure'` / `'recordings_dir'`; `log_dir() got an unexpected keyword argument 'configured'`; `True is not false` (PathInput still existed); F7 `'WHISPER_RECORDINGS_DIR' unexpectedly found in environ(…)`; F8 `0 != 1` (all predicted).
- **incident**: F7's first red used `assertNotIn(name, os.environ)`, whose failure message printed the whole process environment into the session transcript, including `CLAUDE_CODE_MESSAGING_TOKEN`. The assertion is now `assertFalse(name in os.environ, <fixed message>)` with a comment saying why. Reported to the parent as a rotation trigger.
- implementation: `misc.recordings_dir` / `misc.log_dir` (null default; `path='directory'`, `env`, `default_from`); `app_paths.configure()` (called once in main.py after the config loads, so both apply from the next start), `recordings_dir()` / `recordings_dir_source()` (env > config > default), `default_recordings_dir()`, `default_log_dir()`, `log_dir(configured=)`, `folder_problem()` / `file_problem()`; `prepare_frozen_environment` no longer pre-sets WHISPER_RECORDINGS_DIR (it would have hidden the config value); transcription and the correction popup read through `app_paths.recordings_dir()`. Window: `SettingPathField` (a `semantic_qt.PathField` + an `info` Message while the env var overrides) replaces the typeable `PathInput` for all six path settings; required files show `unset_text` (「未指定（whispercpp 需要這個檔案）」). The loader prints a warning for a folder that cannot be used and keeps the value.
- existing tests changed: the rc.3 parity tests (K1, K2, F1, G1, G3, C8, H1) expect the rc.3 keys plus `ADDED_SINCE_RC3` (the two folders); widget-class maps say `SettingPathField`.
- REFACTOR: the now unused `transcription.RECORDINGS_DIR` and `correction_popup.DEFAULT_RECORDINGS_DIR` removed.

## Message component and the disabled primary button (items 7 / 10, CP2)
- tests: `tests/test_semantic_message.py` — `MessageComponent` (4: header / text / variant property, header hidden when None, actions row, Fomantic colours in the sheet), `DisabledPrimaryButton` (the `:disabled` primary rule uses `PRIMARY_DISABLED` #9BC8EA, not PRIMARY)
- red: `cannot import name 'Message' from 'semantic_qt'`; `module 'semantic_qt.tokens' has no attribute 'PRIMARY_DISABLED'` / `'MESSAGE_VARIANTS'` (predicted)
- implementation: `semantic_qt.Message` (`ui message`: header, text, actions; variants info / warning / positive), tokens from Fomantic 2.9.4 `dist/components/message.css` (fetched from the fomantic-ui-css 2.9.4 package); `PRIMARY_DISABLED` = PRIMARY at `.ui.button:disabled { opacity: .45 }` over white, computed: (0.45·33 + 0.55·255, 0.45·133 + 0.55·255, 0.45·208 + 0.55·255) = (155, 200, 234) = #9BC8EA. The stylesheet builder was split into `_base_sheet` + `_message_sheet` (the variants are generated in a loop).
- green (message + theme modules): `Ran 50 tests in 4.419s / OK`
- full suite (items 1–4 + Message): `Ran 881 tests in 182.704s / OK (skipped=1)` (the C cycle below was being edited during this run, so it is re-run after C).

## C1–C5 — chip editors, keycaps per key, unit labels (item 5)
- tests: `test_settings_rc4d.py::C1C2C5ChipEditors` (2), `C3KeycapsPerKey` (2: friendly names table; one keycap per key, role `key`, no raw `ctrl + shift`), `C4UnitFields` (exactly silence_duration / min_duration / writing_key_press_delay are labeled inputs with units ms / ms / s; value and range validation pass through)
- red: `'ListEditor' object has no attribute 'chips'`; `cannot import name 'chord_labels' from 'key_capture'`; `ListEditor … is not an instance of ChipEditor` (twice); `{} != {'recording_options.silence_duration': 'ms', …}` (all predicted)
- implementation: `make_list_editor('ordered' | 'set')` → `ChipEditor(columns=3, unique=set)`; `HotkeyListEditor.editor` → `ChipEditor(keycap=True, adder=False, add_widget=<「錄製」>, parts=chord_labels)`; `key_capture.key_label` / `chord_labels` (Ctrl, 右 Ctrl, F13, Scroll Lock, 7, Win on Windows / Super elsewhere); `ChipEditor(parts=…)` / `Chip.keys()`: a chord chip is a grey `.ui.label` holding one `small basic label` keycap per key joined by a light "+" (new QSS roles `key` / `key-plus`, tokens `KEYCAP_FONT_EM`, `KEYCAP_PADDING_EM`, `KEYCAP_GAP_EM`, `LIGHT_TEXT`); number fields with a `suffix` → `number_with_unit` (filled label; the old in-box suffix is gone). Replacements stay the ListEditor pair table.
- existing tests changed: the widget-class maps (WidgetByRule, H1) expect ChipEditor for single-value lists and LabeledInput for unit fields.
- related modules: `Ran 85 tests in 12.932s / OK`
- REFACTOR: the window's error target for list kinds is one rule (`view` of a pair table, else the chip area).

## H1 / H2 — a hotkey conflict at load warns and keeps the values (item 6)
- tests: `test_config_rc4d.py::H1HotkeyConflictAtLoadWarns` (2, judged in a fake win32 environment: the clash is a warning on both settings, the values stay, no "using the default"; control: a value invalid on its own is still replaced)
- red: `AssertionError: 'ctrl+shift+space' != 'f13, meta+q'` (predicted: the loader reset both hotkeys)
- implementation: `load_user_config` leaves the findings that come from `config_models.conflicts()` in place, prints them as `Configuration warning … (kept as it is)` and lists them in `get_warnings()`; the window still shows the clash under both fields and blocks Save until one changes. `save_config` still refuses to write a clash.
- full suite after C and H: `Ran 888 tests in 165.364s / OK (skipped=1)`; committed `e439977` with F, Message and CP2.
- H2 (hidden-section errors do not block Save) is already pinned by `test_settings_models.G4SaveWithInvalidNotApplicableValue`; unchanged and passing.
- related modules: `Ran 95 tests in 5.941s / OK (skipped=1)`
- REFACTOR: none.

## W1–W7 — Win+Q moves from the tray into Settings → Correction popup (item 7)
- tests: `tests/test_winq_settings.py` — `Controller` (8: fallback and the reason 「目前使用 Ctrl+Alt+Q：Win+Q 被檔案總管佔用」, in use as configured, a freed letter still taken = another program, `win_letter` only for Win+A–Z alone, free = merge + Explorer restart + re-register after the timer, restore removes only that letter, `remove_disabled_hotkey`, the `changed` signal), `Panel` (8: message + button + inline explanation incl. 「不是重新開機」; no button when registered; any letter (Win+W); no button for a non-Win hotkey; Modal.confirm declined writes nothing, accepted frees and re-registers live and the block turns positive with 「還原」; restore; a hotkey edit re-registers live; Windows-only), `TrayAndPopup` (2: no tray action in main.py; the popup table shows the registered hotkey)
- red: `module 'win_hotkey' has no attribute 'HotkeyController'` (16), `… 'remove_disabled_hotkey'`, `module 'ui.correction_popup' has no attribute 'set_active_hotkey'`, `'enable_win_q_action' unexpectedly found in …main.py` (predicted)
- implementation: `win_hotkey.HotkeyController(QObject)` (apply / explain / win_letter / letter_freed / free_letter / restore_letter; WinHotkey, winreg, Explorer restart and the timer injected), `remove_disabled_hotkey` / `disable_win_letter`; `settings_widgets.WinHotkeyPanel` (a Fomantic message, primary 「讓 Win+<letter> 可以使用…」, 「還原」, both through `Modal.confirm`) placed after the popup hotkey field; `SettingsWindow.set_hotkey_controller()` shows it only where the hotkey field is shown (its `platforms: win32`) and re-registers on a valid edit; main.py builds the controller, hands it to the settings window, and passes the registered spec to `correction_popup.set_active_hotkey` on every change. The tray action, `update_win_q_action`, `enable_win_q`, `register_win_q` and their QMessageBox dialogs are gone; the fallback notification now says 「可在「設定 → Correction popup」查看原因或讓它可以使用」.
- deviation: the old flow asked twice (write the registry, then reload Explorer now or at the next sign-in); the new one asks once (the Modal's text says the Explorer reload is part of it), as the item describes.
- boundary fixed in the same cycle: `app_paths.configure()` moved from main.py into `ConfigManager.initialize()` (the app-start path), because `test_window_lifecycle…test_app_init_applies_it` mocks `initialize` and the main.py call then hit `ConfigManager not initialized`.
- related modules: `Ran 206 tests in 15.971s / OK`
- REFACTOR: none.

## N1 / N2 — paste notices with Phosphor icons and Fomantic colours (item 8)
- tests: `tests/test_rc4d_misc.py::N1PasteNotices` (3: replaced → `GREEN` + `arrows-clockwise`, pasted → `ORANGE` + `copy`, no glyph in the text; the token values); N2 is the existing `test_assets.PhosphorSources` (every SVG listed in the README table, both weights)
- red: `module 'semantic_qt.tokens' has no attribute 'GREEN'`; `'↻ 已取代' != '已取代'`; `'⎘ 已取代' != '已取代'`; N2: after copying the four SVGs (before the README row), `'arrows-clockwise' not found in {…} : arrows-clockwise.svg` (predicted)
- implementation: `tokens.RED / ORANGE / GREEN / GREY / BLUE` (Fomantic named colours); `announce_paste` passes `icon=` and the tokens; `arrows-clockwise`, `copy` (Regular + Thin) copied from `@phosphor-icons/core` 2.1.1 and checked byte-identical with `cmp`; README rows.
- order note: the SVGs were copied before N2's red run (the README row is what that test pins).

## I1 / I2 — the indicator without an X11 compositor (item 9)
- tests: `I1I2IndicatorWithoutCompositor` (4: `needs_mask` table — only xcb without a compositor; no compositor → not translucent, masked, corners outside / centre inside / one radius in from the corner inside; with a compositor → translucent, no mask; the mask follows a resize)
- red: `RecIndicator.__init__() got an unexpected keyword argument 'platform_name'`; `module 'ui.rec_indicator' has no attribute 'needs_mask'` (predicted)
- implementation: `needs_mask(platform, compositor)`; `x11_compositor_running()` asks libX11 through ctypes whether `_NET_WM_CM_S<screen>` has an owner (EWMH), True when it cannot ask; `RecIndicator(platform_name=None, compositor_probe=…)` decides once; masked: no `WA_TranslucentBackground`, opaque fill, `setMask(label_region())` on every resize. Run once on this desktop: `compositor: True` (a compositor runs here, so the masked path was only exercised offscreen).

## CP1 — correction popup status icons (item 10)
- tests: `CP1StatusIconsArePhosphor` (3: the mapping edit / accept / exclude / weak → pencil-simple BLUE / check-circle GREEN / x-circle RED / question GREY and their files; the accept icon's fully opaque pixels are exactly GREEN, an unlabelled row is transparent; no emoji or EMOJI_FONT left)
- red: `module 'ui.correction_popup' has no attribute 'STATUS_ICONS'`, the no-emoji check (predicted). A first version of that check used `assertNotIn(…, source)` and printed the whole module on failure; now `assertFalse(x in source)`.
- implementation: `STATUS_ICONS` + `status_icon(action, size, dpr)` through the popup's `phosphor_icon` (weight by physical size); `check-circle`, `x-circle`, `question` copied unmodified (cmp), README rows. First green run failed on edge pixels (`#fe21b945`, premultiply rounding); the test now samples alpha-255 pixels only.
- CP2 (disabled primary) is the Message cycle above: the waveform's play circle uses the global `:disabled` primary rule, so it now draws #9BC8EA (screenshot `popup-disabled-play-*`).

## TK1 — local tokens moved into the theme (item 11)
- tests: `TK1TokensLiveInTheTheme` (2: for 23 names in correction_popup / waveform / rec_indicator, the module's value is the tokens' value and the module no longer assigns it; each is documented in docs/ui-theme.md with backticks)
- red: `tokens.BODY_BACKGROUND` missing; `BODY_BACKGROUND` not in the doc (predicted)
- implementation: tokens `BODY_BACKGROUND`, `READONLY_*`, `TABLE_ROW_BORDER`, `CELL_PADDING_EM`, `WAVE_UNPLAYED` (= SCROLLBAR_THUMB), `WAVE_BAR_PX` / `WAVE_GAP_PX` / `WAVE_PLAYHEAD_PX` (renamed from BAR_PX…), `LABEL_ICON_GAP_EM` (was ICON_GAP_EM), `ABSOLUTE_RADIUS_PX`, `BADGE_MARGIN_EM` (was MARGIN_EM), `ENGRAVE_INK` (= LIGHT_TEXT), `PULSE_MS`, `PULSE_MIN_OPACITY`, `BADGE_BACKGROUND_OPACITY` (KEYCAP_* and LIGHT_TEXT came with C3); the modules import them; a "rc.4 wave D additions" table in docs/ui-theme.md with each source. `SPIN_MS` from the brief no longer exists (track C removed the spinner).
- existing tests changed: `test_correction_popup…test_no_literal_pixel_sizes` and `test_rec_indicator.Tokens…` required local colour literals as their control; they now require none in the module (stronger) with the control moved to tokens.py.

## E1 — the eval tool is themed (item 12)
- test: `E1EvalToolIsThemed` (loads `bin/whisper-evalset` as a module; `build()` calls `apply_theme` before it creates the window)
- red: `module 'whisper_evalset_launcher' has no attribute 'build'` (predicted)
- implementation: `build(app, mode, rec_dir, script)` applies the theme, then creates ListenWindow / ReadWindow. evalset/ui.py's own hard-coded colours (Track A's note) are not touched: not in this item.
- full suite (items 7–12): `Ran 919 tests in 217.459s / OK (skipped=1)`; committed `8209275`.

## Found by the screenshots (ui-design.md § Verify)
- **3-key chords clipped** (`Ctr`, `hif`, `pac` in a third of the width). Test first: `C3…test_each_key_of_a_chord_is_its_own_keycap` now shows the window themed and asserts each key is at least its own size hint and the editor has 2 columns; red `6 not greater than or equal to 48 : Ctrl` (the tab was not current: its widgets had no layout yet; fixed in the test), then the real red after making the tab current. Fix: the activation-key chip grid has 2 columns, a key label is `QSizePolicy.Fixed`. Mutation (key policy back to Ignored): `0 not greater than or equal to 48 : Ctrl`.
- **The Win+Q explanation widened the tab** (the registry path is one unbreakable word, which pushed the 錄製 button out of view): a zero-width space after each backslash lets it wrap. Checked on the screenshot only.
- **A message kept its old height** after its text was hidden: `Message` and the panel use a `Maximum` vertical size policy. Checked on the screenshot only.
- full suite after these: `Ran 919 tests in 226.753s / OK (skipped=1)` (830 on main → 919).

## Old configs (copies; only key paths, counts and booleans printed)
- `src/config.yaml` of the main checkout (copied to a temp dir), `config.zh-TW.windows.yaml`, `config.zh-TW.yaml`: `problems: [] / warnings: [] / file keys: 37 changed on load: [] / round trip identical: True / every file key kept on save: True` for each. Saving adds the keys the file did not have (as before), now including `misc.recordings_dir` / `misc.log_dir` as null.
