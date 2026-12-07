# Config → pydantic v2: TDD ledger

One row per entry of `docs/config-pydantic-test-list.md`, in the order worked. Red = the
test's first run before any implementation for it; green = the full suite afterwards
(`QT_QPA_PLATFORM=offscreen ~/venv/whisper-writer/bin/python -m unittest discover -s tests -p 'test_*.py'`).
Baseline before the first cycle: `Ran 578 tests … OK`.

## K1 — every YAML key exists in the models with the same default
- test: `tests/test_config_models.py::K1KeysAndDefaults.test_every_yaml_key_exists_in_the_models_with_the_same_default`
- red: `ModuleNotFoundError: No module named 'config_models'` (predicted). A second red, `50 not greater than 50`, was the test's own control being wrong (hand count is exactly 50); fixed to `assertEqual(len, 50)`.
- green: `Ran 579 tests in 65.894s / OK`
- REFACTOR: skipped, the models are plain declarations; nothing duplicated yet.

## K2 — type, min/max/step, options and list/hotkey/secret/format metadata match
- test: `K2TypesAndMetadata.test_every_key_has_the_same_type_range_options_and_ui_metadata` (control: the set of YAML metadata keys equals the checked key list, so no key goes unchecked)
- red: `ImportError: cannot import name 'ui_schema' from 'config_models'` (predicted)
- green: `Ran 580 tests in 63.801s / OK`
- REFACTOR: the test's two schema walks merged into one `entries()` helper; suite of this file re-run `OK`.

## K3 — enabled_when is represented as applies_when with the same condition
- test: `K3EnabledWhenBecomesAppliesWhen.test_every_enabled_when_is_an_applies_when_condition` (control: exactly 3 YAML entries carry enabled_when)
- red: `AssertionError: {'setting': 'model_options.common.language', 'in': ['zh', 'yue', 'ja', None], …} not found in [] : post_processing.cjk_latin_spacing` (predicted)
- green: `Ran 581 tests in 59.009s / OK`
- REFACTOR: `ui()` docstring documents `applies_when`; the two shared conditions are module constants (`OPENCC_LANGUAGES`, `HAN_LANGUAGES`) rather than copies.

## K4 — descriptions carried over (tooltips unchanged)
- test: `K4Descriptions.test_every_description_is_carried_over_verbatim` (control: every rc.3 entry has a non-empty description)
- red: `AssertionError: {… 'model_options.common.language': None …} != {… 'Toggle to choose whether to use the Open…` (predicted: no field had a description)
- green: `Ran 582 tests in 54.513s / OK`. The 50 descriptions were inserted by an AST rewrite reading the YAML (a mechanical transform), so their text is the YAML's byte for byte; the test compares them verbatim.
- REFACTOR: skipped; `use_attribute_docstrings` would read nicer but needs the source at run time, which the frozen MSI does not ship, so explicit `description=` stays.

## G1 — get_config_value returns the same values as today for every key path
- test: `G1GetConfigValue.test_every_key_path_returns_the_rc3_value` — expected = rc.3 YAML defaults deep-merged with a sample user config (computed in the test), checked for all 51 leaves (control count) and every section dict.
- red: characterization test, so it PASSED on the rc.3 ConfigManager by design (`Ran 1 test … OK`). Mutation check instead, proving it can fail: with the schema's `misc.print_to_terminal` default flipped, `AssertionError: Tuples differ: (False, <class 'bool'>) != (True, <class 'bool'>)`.
- implementation: `ConfigManager.load_config_schema()` now returns `config_models.ui_schema()` and `load_default_config()` returns `Config().model_dump()`; the YAML is no longer read. That broke `test_settings_widgets.ConditionalDisable` (the window read `enabled_when`, which the generated schema does not carry), so the window now reads the greying conditions of `applies_when`.
- green: `Ran 583 tests in 49.476s / OK`
- REFACTOR: the BOM/cp950 comment that pointed at the removed YAML loader moved into `load_user_config`; related tests re-run `Ran 41 tests … OK`.

## G2 — set_config_value validates and rejects an invalid value
- test: `G2SetConfigValueValidates.test_an_invalid_value_is_rejected_and_the_old_value_kept` (temperature 1.5 against the YAML's 0.0–1.0)
- red: `AssertionError: ValueError not raised` (predicted)
- implementation: `config_models.field_error(keys, value)` validates one value through its section model; `set_config_value` raises `ValueError("<dotted path>: <message>")` and changes nothing.
- green: `Ran 584 tests in 53.421s / OK`
- REFACTOR: skipped, nothing duplicated. Boundaries found and APPENDED to the list: G4 (window Save with an invalid not-applicable value would now raise) and B8 (the window stores an emptied `api.model` as null, which a `str` field rejects).

## G3 — get_config_section returns plain dicts as today
- test: `G3GetConfigSectionPlainDicts.test_sections_are_plain_dicts_all_the_way_down`
- red: characterization (the facade keeps a plain dict internally, so it PASSED: `Ran 1 test … OK`). Mutation check: returning a `WhisperCpp` model for that section gives `AssertionError: <class 'config_models.WhisperCpp'> is not <class 'dict'> : model_options.whispercpp`.
- implementation: none needed; the facade stores the merged plain dict and the models only validate.
- green: `Ran 585 tests in 52.487s / OK`
- REFACTOR: skipped, no code changed.

## G4 — (appended) window Save with an invalid not-applicable value does not raise
- Started after G3: red was `ValueError: model_options.api.base_url: Input should be a valid string` (predicted). The fix needs the shared applicability data (the api section's mode condition, entry C4), so the test was parked and the cycle is resumed after group C rather than implementing C4 here without its own red. See the G4 row after C.

## A1 — the real Linux config.yaml loads with no errors and no changed values
- test: `A1LiveLinuxConfig.test_loads_with_no_problems_and_no_changed_values` — loads a COPY of `src/config.yaml` from a temp dir; skipped where the file is absent (CI). The api_key leaf is compared by sha256 so a failure can never print it. Control: more than 30 leaves read.
- red: `AttributeError: 'ConfigManager' object has no attribute 'get_problems'` (predicted)
- implementation: `config_models.problems(config)` validates every known leaf; `load_user_config` stores and prints them; `ConfigManager.get_problems()`.
- green: `Ran 586 tests in 54.033s / OK`; no "Configuration problem" line anywhere in the suite log.
- REFACTOR: skipped; `config_models.lookup` and `get_config_value` walk a dict the same way, but the facade's must keep its exact rc.3 semantics, so they stay separate for now.

## A2 — the Windows template config.zh-TW.windows.yaml loads
- test: `A2WindowsTemplate.test_the_windows_template_loads_with_no_problems_and_no_changed_values` (control: >30 leaves)
- red: characterization; PASSED on first run (`Ran 1 test … OK`) because A1's implementation already covers it. Mutation check: a `field_error` that rejects hotwords gives `AssertionError: Lists differ: [('model_options.common.hotwords', 'mutant')] != []`.
- green: `Ran 587 tests in 49.003s / OK`
- REFACTOR: skipped, no code changed. APPENDED: A8 (unquoted `flash_attn: off` is a YAML boolean; the strict Literal would reject it) and A9 (a bad value in a not-applicable setting: warning, value kept).

## A3 — a config missing whole sections gets defaults for them
- test: `A3MissingSections.test_a_config_without_whole_sections_gets_their_defaults` (expected sections written by hand from the YAML)
- red: characterization; PASSED (`Ran 1 test … OK`) since defaults come from the models (G1). Mutation check: defaults reduced to one key gives `AssertionError: {} != {'auto_check': True, 'channel': 'stable'}`.
- green: `Ran 588 tests in 50.911s / OK`
- REFACTOR: skipped, no code changed.

## A4 — unknown keys survive a load → save round-trip
- test: `A4UnknownKeysSurvive.test_unknown_keys_survive_load_then_save` (an unknown top-level section, an unknown key inside a known section, and the sample's `misc.unknown_future_key`; saved to a temp file)
- red: characterization; PASSED (`Ran 1 test … OK`): the facade keeps the merged plain dict and the models only validate. Mutation check: rebuilding the config through `Config.model_dump()` and dropping keys the models do not declare gives `KeyError: 'future_section'`.
- green: `Ran 589 tests in 54.526s / OK`
- REFACTOR: skipped, no code changed.

## A5 — a profile overlay applies on top, as apply_profile does today
- test: `A5ProfileOverlay.test_a_profile_applies_on_top_and_is_not_saved` (profile in a temp `profiles/`, `PROFILES_DIR` patched; the saved file gets the base values back)
- red: characterization; PASSED (`Ran 1 test … OK`): `apply_profile` is unchanged and problems are computed after it. Mutation check: a no-op `apply_profile` gives `AssertionError: 'large-v3-turbo' != 'small'`.
- green: `Ran 590 tests in 55.839s / OK`
- REFACTOR: skipped, no code changed.

## A6 — a wrongly typed value is reported with its dotted path; the app starts with the default
- test: `A6WronglyTypedValue.test_reported_with_its_path_and_replaced_by_the_default` (`sample_rate: 'fast'`; default 16000 from the YAML)
- red: `AssertionError: 'fast' != 16000` (predicted: reported but not replaced)
- implementation: `load_user_config` replaces each rejected value with the models' default and prints the path, the message and the default.
- green: `Ran 591 tests in 57.469s / OK`
- REFACTOR: skipped, the loop is four lines and has one caller.

## A7 — null keeps meaning "default/auto" (language, sound_device)
- test: `A7NullMeansDefault.test_null_language_and_sound_device_load_as_null`
- red: characterization; PASSED (`Ran 1 test … OK`): both fields are `Optional`. Mutation check: `language` re-annotated as plain `str` gives `AssertionError: Lists differ: [('model_options.common.language', 'Input …')] != []`.
- green: `Ran 592 tests in 56.513s / OK`
- REFACTOR: skipped, no code changed.

## A8 — (appended) unquoted `flash_attn: off` / `on` loads and keeps its value
- test: `A8UnquotedOnOff.test_flash_attn_off_as_a_yaml_boolean_loads_and_keeps_its_value`
- red: `AssertionError: Lists differ: [('model_options.whispercpp.flash_attn', "…f'")] != []` (predicted: the strict Literal rejected False)
- implementation: a `mode='before'` field validator maps a bool to 'on' / 'off' for validation; the stored value stays the boolean.
- green: `Ran 593 tests in 57.860s / OK`
- REFACTOR: skipped, one validator.

## A9 — (appended) a bad value in a not-applicable setting is a warning and is kept
- Needs the applicability function (group C); worked after C, see the A9 row after C8.

## B1 — int/float ranges reject out-of-range values
- test: `B1Ranges.test_every_number_rejects_values_outside_its_yaml_range` — for each numeric YAML entry: min and max accepted, min−δ and max+δ rejected.
- red: first run failed on the test's own control, `AssertionError: 7 != 8` (my hand count was wrong: 2 float + 5 int = 7); corrected. The range itself was already implemented in K2 (ge/le), so after that it is a characterization: mutation check with the `threads` constraints removed gives `AssertionError: unexpectedly None : model_options.whispercpp.threads`.
- green: `Ran 594 tests in 55.662s / OK`
- REFACTOR: skipped, no code changed.

## B2 — option fields reject values outside their options
- test: `B2Options.test_every_option_field_accepts_its_options_and_nothing_else` (options from the YAML; control: 10 option fields)
- red: characterization (Literal types from K2); PASSED. Mutation check: `local.device` re-annotated as `str` gives `AssertionError: unexpectedly None : model_options.local.device`.
- green: `Ran 595 tests in 58.098s / OK`
- REFACTOR: skipped, no code changed.

## B3 — URL-format fields reject non-http(s) values
- test: `B3UrlFormat.test_url_fields_accept_only_http_and_https_urls` (control: the only `format: url` entry is api.base_url)
- red: `AssertionError: unexpectedly None : ftp://example.com/v1` (predicted)
- implementation: `config_models.url_error` (the zh-TW messages the rc.3 window used) behind `FORMAT_CHECKS`, applied by a `Section` model validator to every field with `format` metadata; `field_error` returns a ValueError's own message without pydantic's prefix.
- green: `Ran 596 tests in 55.147s / OK`
- REFACTOR: the settings window's URL check (a copy of the same rule) now calls `config_models.FORMAT_CHECKS`, so UI and loader share one function; full suite `Ran 596 tests in 53.360s / OK`.

## B4 — replacements validated by the existing DSL parser
- tests: `B4ReplacementsDsl.test_what_the_dsl_parser_accepts_is_valid`, `…test_what_the_dsl_parser_reports_as_a_problem_is_rejected` (cases from docs/replacements-dsl.md: no `=>`, empty pattern, `~` + non-ASCII; a trailing comma is fine)
- red: `AssertionError: unexpectedly None : Darker` (predicted)
- implementation: `replacements_error()` runs `transcription.parse_replacement_rules` (lazy import) and turns its non-empty problems into zh-TW messages; a field validator on `replacements` raises it.
- green: `Ran 598 tests in 54.935s / OK` (A1's live config, 40-odd rules, still has no problem)
- REFACTOR: skipped. The window's pair-list editor keeps its per-row validator (`validate_replacement`), which uses the same parser; I3 checks the two agree.

## B5 — list fields keep their stored delimited-string format on save
- test: `B5ListFormatOnSave.test_list_fields_are_saved_as_the_same_delimited_strings` (control: 4 `list:` entries)
- red: characterization; PASSED (the facade saves the plain dict). Mutation check: turning hotwords into a Python list before saving gives `AssertionError: {… ['Kafka', 'GitLab'] …} != {… 'Kafka, GitLab' …}`.
- green: `Ran 599 tests in 57.095s / OK`
- REFACTOR: skipped, no code changed.

## B6 — hotkey fields accept every name the key listener produces
- tests: `B6HotkeyNames.test_activation_key_accepts_every_name_the_key_listener_produces` (every `KeyCode` through `key_capture.chord_name`; control: >80 names), `…rejects_unknown_names_and_an_empty_list`, `…test_popup_hotkey_accepts_modifier_plus_letter_digit_or_f_key_only`
- red: `AssertionError: unexpectedly None : 'ctrl+banana'` and `… : 'q'` (predicted; the accept test passed, as a plain `str` accepts anything)
- implementation: `activation_keys_error` (the key listener's own parser via `key_capture.unknown_key_names`) and `win_hotkey_error` (`win_hotkey.parse_hotkey`), both lazy imports. First full run: 8 modules failed with `ImportError: cannot import name 'ConfigManager' from partially initialized module 'utils'` — the section defaults were instances built at import time, so a validator imported key_listener → utils mid-import. Fixed with `default_factory` for every nested section.
- green: `Ran 602 tests in 61.245s / OK`
- REFACTOR: the three per-field validators (replacements, activation_key, popup hotkey) and the URL rule became one metadata-driven table, `VALUE_CHECKS` / `value_check(meta)`, applied by one `Section` validator; `WinHotkeyInput.error` now calls `config_models.win_hotkey_error` instead of its copy. Full suite `Ran 602 tests in 55.337s / OK`.

## B7 — sound_device accepts a legacy integer index and a device name
- test: `B7SoundDevice.test_accepts_a_legacy_index_a_name_and_null` (also rejects True, 1.5, a list)
- red: `AssertionError: 'Input should be a valid string' is not None : 3` (predicted)
- implementation: `Optional[Union[str, int]]`; strict mode keeps a bool out. K2 still sees `type: str`.
- green: `Ran 603 tests in 55.769s / OK`
- REFACTOR: skipped, one annotation.

## B8 — (appended) what the rc.3 window stores without an error is accepted: emptied api.model → null
- test: `B8WhatTheRc3WindowStores.test_an_emptied_api_model_is_stored_as_null_and_accepted`
- red: `AssertionError: 'Input should be a valid string' is not None` (predicted)
- implementation: `api.model` is `Optional[str]` (default unchanged). The other settings the window can store as null are already `Optional` or show an error when empty (base_url, both hotkeys); the window-wide sweep is I2/I3.
- green: `Ran 604 tests in 57.188s / OK`
- REFACTOR: skipped, one annotation.

## F1 — load → save → load is identity for every field
- test: `F1RoundTrip.test_load_save_load_is_identity_for_every_field` (value and type of all 51 leaves)
- red: characterization; PASSED. Mutation check: a save that rewrites temperature as int 0 gives `AssertionError: {… (0, <class 'int'>) …} != {… (0.2, <class 'float'>) …}`.
- green: `Ran 605 tests in 55.232s / OK`
- REFACTOR: skipped, no code changed.

## F2 — save writes only valid values; an invalid edit is never written
- test: `F2SaveOnlyValid.test_an_invalid_value_is_never_written` (an edit that bypassed `set_config_value`; the file on disk must stay byte-identical)
- red: `AssertionError: ValueError not raised` (predicted)
- implementation: `save_config` runs `config_models.problems()` first and raises `ValueError` listing them, before the file is opened. (G4 will narrow this to applicable settings.)
- green: `Ran 606 tests in 56.050s / OK`
- REFACTOR: skipped, three lines.

## F3 — the saved file stays readable by rc.3 (no format change)
- test: `F3ReadableByRc3.test_the_saved_file_loads_in_rc3s_loader_to_the_same_values` — rc.3's loader re-enacted (yaml.safe_load, deep-merged over the rc.3 YAML defaults); every rc.3 path gives the same value, of the rc.3 schema's type; no `!!` tags.
- red: characterization; PASSED (the writer is rc.3's `yaml.dump` of a plain dict). Mutation check: a tuple in the config before saving gives `AssertionError: '!!' unexpectedly found in "correction_popup:…`.
- green: `Ran 607 tests in 63.035s / OK`
- REFACTOR: skipped, no code changed.

## C1 — flash_attn not applicable while use_gpu is off
- test: `C1FlashAttnNeedsGpu.test_flash_attn_does_not_apply_while_use_gpu_is_off` (greyed, not hidden; has a reason)
- red: `ImportError: cannot import name 'applicability' from 'config_models'` (predicted)
- implementation: `applicability(keys, values) -> Applicability(applies, hidden, reason)`, the one shared evaluator of `applies_when` (values: a config dict or a dotted-path callable); `USES_GPU` condition on `whispercpp.flash_attn`. The settings window already reads greying `applies_when` conditions, so this greys Flash attn out live while Use gpu is off — a UI change the approved list asks for.
- green: `Ran 608 tests in 55.371s / OK`
- REFACTOR: skipped here; the window still evaluates conditions itself, and switching it to `applicability()` is entry I1's subject.

## C2 — OpenCC fields not applicable unless language ∈ {zh, yue, auto}
- test: `C2OpenccNeedsChinese.test_opencc_settings_apply_only_for_zh_yue_or_auto`
- red: characterization; PASSED: the condition is K3's data and C1's evaluator reads it. Mutation check: dropping `applies_when` from opencc_keep gives `AssertionError: Tuples differ: (True, False) != (False, False)`.
- green: `Ran 609 tests in 57.174s / OK`
- REFACTOR: skipped, no code changed.
- note: commit `bfda335` carries only this ledger row by mistake; the C2 test itself landed in the C3 commit.

## C3 — cjk_latin_spacing not applicable unless language ∈ {zh, yue, ja, auto}
- test: `C3CjkSpacingNeedsHan.test_cjk_latin_spacing_applies_only_for_zh_yue_ja_or_auto`
- red: characterization; PASSED (K3 data + C1 evaluator). Mutation check: an empty `json_schema_extra` on the field gives `AssertionError: Tuples differ: (True, False) != (False, False)`.
- green: `Ran 610 tests in 57.711s / OK`
- REFACTOR: skipped, no code changed.

## C4 — API section not applicable while use_api is off; local sections not while on
- tests: `C4ApiVersusLocal.test_api_section_applies_only_with_use_api`, `…test_local_sections_do_not_apply_with_use_api` (local + whispercpp, control 16), `…test_common_settings_apply_in_both_modes`
- red: `AssertionError: Tuples differ: (True, False) != (False, True)` ×2 (predicted)
- implementation: `Section.applies_when` class-level conditions (`API_MODE` on Api, `LOCAL_MODE` on Local and WhisperCpp, both `hide=True`); `conditions_of` adds the enclosing sections' conditions before the field's own.
- green: `Ran 613 tests in 57.120s / OK`
- REFACTOR: skipped; `conditions_of` and `section_of` both walk the path, but each is five lines.

## C5 — backend-specific sections apply only to the selected backend
- tests: `C5BackendSections.test_whispercpp_section_applies_only_to_whispercpp`, `…test_faster_whisper_local_keys_apply_only_to_ctranslate2` (expected table by hand from rc.3's `model_option_visible`)
- red: `AssertionError: Tuples differ: (True, False) != (False, True)` ×2 (predicted)
- implementation: `WHISPERCPP_BACKEND` on the WhisperCpp section, `CTRANSLATE2_BACKEND` on the six faster-whisper keys of Local (both `hide=True`).
- green: `Ran 615 tests in 55.575s / OK`
- REFACTOR: skipped here; the window's own copy of this table (`model_option_visible`, `WHISPERCPP_LOCAL_KEYS`) is replaced by `applicability()` in I1.

## C6 — a not-applicable field keeps its value through save
- test: `C6NotApplicableKeepsValue.test_values_of_not_applicable_settings_survive_a_save` (control: each of the five really is not applicable in that config)
- red: characterization; PASSED (applicability never touches values). Mutation check: a save that resets not-applicable settings to defaults gives `AssertionError: {… 'whisper-1' …} != {… 'gpt-4o-transcribe' …}`.
- green: `Ran 616 tests in 61.200s / OK`
- REFACTOR: skipped, no code changed.

## C7 — every applies_when refers to an existing field and to values it can take
- test: `C7AppliesWhenSelfCheck.test_every_condition_names_an_existing_setting_and_values_it_can_take` (values pass the target field's validation, and are among `language_options()` for `options_from: whisper_languages`; control: >20 conditions walked)
- red: characterization; PASSED (the data is consistent). Mutation checks: a misspelled setting gives `AssertionError: unexpectedly None : (('misc', 'print_to_terminal'), 'model_options.common.langauge')`; an impossible value gives `AssertionError: 'zh-TW' not found in [None, 'zh', 'en', …`.
- green: `Ran 617 tests in 61.200s / OK`
- REFACTOR: skipped, no code changed.

## C8 — sweep for missing applicability rules
- Review of all 50 settings against where the code reads them (`rg` over src/: result_thread.py, input_simulation.py, whispercpp_backend.py, transcription.py). Findings APPENDED as C9–C13 (C12, C13 struck with reasons in the list). The sweep is pinned by a test written after C11 (see the C8 row below).

## C9 — (found by C8) silence_duration applies only in the VAD recording modes
- test: `C9SilenceDurationNeedsVad.test_silence_duration_applies_only_in_the_vad_recording_modes`
- red: `AssertionError: Tuples differ: (True, False) != (False, False)` (predicted)
- implementation: `VAD_RECORDING_MODES` condition (greying, not hiding).
- green: `Ran 618 tests in 57.575s / OK`
- REFACTOR: skipped, one condition.

## C10 — (found by C8) writing_key_press_delay does not apply to input_method clipboard
- test: `C10KeyDelayNeedsTyping.test_writing_key_press_delay_does_not_apply_to_the_clipboard_method`
- red: `AssertionError: Tuples differ: (True, False) != (False, False)` (predicted)
- implementation: `TYPING_INPUT_METHODS` condition (greying).
- green: `Ran 619 tests in 60.866s / OK`
- REFACTOR: skipped, one condition.
- note: the C10 test itself landed in the C11 commit (staged together by mistake).

## C11 — (found by C8) vad_model_path applies only while local.vad_filter is on
- test: `C11VadModelNeedsVadFilter.test_vad_model_path_applies_only_while_vad_filter_is_on`
- red: `AssertionError: Tuples differ: (True, False) != (False, False)` (predicted)
- implementation: `VAD_FILTER_ON` condition (greying). The first full run then failed C5's `test_whispercpp_section_applies_only_to_whispercpp` (`False is not true : (… 'vad_model_path')`): that test asserted every whispercpp setting applies under the default config, where vad_filter is off. C5's exemption list (already holding flash_attn for C1) now also names vad_model_path.
- green: `Ran 620 tests in 61.398s / OK`
- REFACTOR: skipped, one condition.

## C8 — the sweep, pinned as a test
- test: `C8ApplicabilitySweep.test_every_setting_has_its_reviewed_dependencies` — all 50 settings (control) with the set of settings their applicability depends on, by hand; a setting added later fails it until reviewed.
- red: first run `NameError: name 'MO' is not defined` (class-body comprehension scope in the test; constants moved to module level). Then characterization, PASSED. Mutation check: removing silence_duration's condition gives `AssertionError: {…} != {…}`.
- green: `Ran 621 tests in 58.289s / OK`
- REFACTOR: skipped, no code changed.

## A9 — (resumed) a bad value of a not-applicable setting is a warning and is kept
- test: `A9NotApplicableBadValueIsAWarning.test_a_bad_value_of_a_not_applicable_setting_is_a_warning_and_kept` (base_url `ftp://…` with use_api off: warning, kept; with use_api on: error, replaced)
- red: `AssertionError: Lists differ: [('model_options.api.base_url', '網址要以 http…')] != []` (predicted)
- implementation: `config_models.findings()` tags each rejected value with its applicability; `problems()` = applicable ones (errors, replaced by default at load, refused by `save_config`), `warnings()` = the rest (kept, printed); `ConfigManager.get_warnings()`.
- green: `Ran 622 tests in 60.922s / OK`
- REFACTOR: skipped; problems/warnings are one-line filters over findings.

## G4 — (resumed) window Save with an invalid not-applicable value does not raise
- test: `tests/test_settings_models.py::G4SaveWithInvalidNotApplicableValue.test_a_hidden_invalid_value_is_saved_without_raising` (use_api off, base_url emptied → null; Save stays enabled and must store it)
- red (re-run after C): `ValueError: model_options.api.base_url: Input should be a valid string` (predicted, unchanged)
- implementation: `ConfigManager.set_config_values(items)` sets all values, then refuses (and rolls back) only errors of applicable settings among those it touched; `set_config_value` is that for one item. The window's Save hands every setting over in one call, so the result does not depend on whether use_api comes before the api keys. The window's `save_setting` helper went with it (no other caller).
- green: `Ran 623 tests in 59.190s / OK`
- REFACTOR: skipped; the old per-key loop was removed as part of the change.

## D1 — two activation hotkeys identical → conflict
- interpretation: activation_key is one setting holding several chords, so "both fields" collapses to that one field; two chords that name the same key set (in any order, case-insensitive) are the conflict. The window's list editor already refused an exact duplicate row; the model now refuses the same chord written differently too.
- test: `D1DuplicateActivationKeys.test_the_same_chord_twice_is_rejected_whatever_the_order_of_its_keys` (`ctrl_right, ctrl` stays valid: a sided key is not the generic one)
- red: `AssertionError: unexpectedly None : f13, f13` (predicted)
- implementation: `activation_keys_error` compares `frozenset(parse_key_names(chord)[0])`, the key listener's own parse.
- green: `Ran 624 tests in 59.020s / OK`
- REFACTOR: skipped, four lines.

## D2 — activation hotkey equal to the correction-popup hotkey → conflict
- tests: `D2ActivationVersusPopupHotkey.test_the_same_chord_in_both_is_a_conflict_on_both` (`meta+q` vs `win+q`, case and order differences, digit names), `…test_different_chords_do_not_conflict`
- red: `AssertionError: Lists differ: [] != ['correction_popup.hotkey', 'recording_options.activation_key']` (predicted)
- implementation: `conflicts(config)` returns `{path: message}` per clash, so each is reported on every setting involved; the popup's Windows format is mapped onto the activation format (`win`→`meta`, digits→`one`…) and both compared as key_listener key sets. `findings()` appends conflicts, so loader, `set_config_values` and `save_config` all see them.
- green: `Ran 626 tests in 60.537s / OK`
- REFACTOR: D1's duplicate check now uses the shared `chord_keys()`; full suite `Ran 626 tests in 59.231s / OK`.

## D3 — conflicts inside a not-applicable section are warnings, not errors
- test: `D3ConflictNotApplicable.test_a_conflict_involving_a_setting_not_in_use_is_a_warning` — no real conflicting pair has an applicability rule, so the test patches a test-only rule onto the popup section.
- red: characterization; PASSED, because D2's implementation already tagged a conflict with `all(applicability …)` (I wrote that line in D2 — more than D2's test demanded; recorded here rather than hidden). Mutation check: treating every finding as applicable gives `AssertionError: Lists differ: [('recording_options.activation_key', '和修正…')] != []`.
- green: `Ran 627 tests in 62.078s / OK`
- REFACTOR: skipped, no code changed.

## E1 — switching use_api flips applicability of API/local sections without touching values
- test: `E1SwitchUseApi.test_use_api_flips_api_and_local_applicability_and_touches_no_value` (through `set_config_value`; the only changed leaf must be use_api)
- red: characterization; PASSED (C4 + the facade). My first draft probed `local.model_path`, which the sample's whispercpp backend hides either way — a probe that could not flip; changed to `local.vad_filter` before recording this. Mutation check: a switch that also clears api.model gives `AssertionError: Items in the first set but not the second:`.
- green: `Ran 628 tests in 59.702s / OK`
- REFACTOR: skipped; the switching helper is shared with E2 (`ModeSwitchCase`).

## E2 — switching backend flips the backend sections the same way
- test: `E2SwitchBackend.test_backend_flips_the_backend_sections_and_touches_no_value` (whispercpp section off, local.model on, its value kept)
- red: characterization; PASSED (C5 + the facade). Mutation check: dropping `WHISPERCPP_BACKEND` from the section gives `AssertionError: Tuples differ: ({'whispercpp': True}, {'whispercpp': True}) != ({'whispercpp': True}, {'whispercpp': False})`.
- green: `Ran 629 tests in 55.766s / OK`
- REFACTOR: skipped, no code changed.

## H1 — each field's widget is chosen from its type/metadata exactly as the rc.3 rules table does
- test: `tests/test_settings_models.py::H1WidgetsByRule.test_every_setting_gets_the_widget_the_rc3_rules_pick_for_its_yaml_entry` — expected kind = rc.3's `widget_kind` applied to the rc.3 YAML entry; also the Qt class per kind (rules table) and four kinds spelled out by hand.
- red: first run `ModuleNotFoundError: No module named 'test_config_models'` (the test's import of the shared reference helper, fixed by putting tests/ on sys.path). Then characterization, PASSED (the window reads the models' generated schema since G1; K2 pins the metadata). Mutation check: dropping initial_prompt's `rows` gives `AssertionError: 'line_edit' != 'textarea'`.
- green: `Ran 630 tests in 60.498s / OK`
- REFACTOR: skipped, no code changed.

## H2 — tooltips come from field descriptions
- test: `H2TooltipsFromDescriptions.test_label_and_input_tooltips_are_the_rc3_descriptions` (all fields enabled — vad_filter on — so no disabled reason is mixed in; both label and input)
- red: characterization; PASSED (descriptions reach the window through the generated schema). Mutation check: descriptions truncated in `field_entry` give `AssertionError: '<p style="white-space:pre">Toggle to choose whe</p>' != '<table width="214" …`.
- green: `Ran 631 tests in 62.410s / OK`
- REFACTOR: skipped, no code changed.

## H3 — display_after ordering is honoured
- test: `H3DisplayAfter.test_use_api_is_laid_out_right_after_hotwords` (layout positions in the Model options tab against a hand-written order)
- red: characterization; PASSED. Mutation check: dropping use_api's `display_after` gives `AssertionError: Lists differ: ['model_options.use_api', 'model_options.common.language' …`.
- green: `Ran 632 tests in 58.669s / OK`
- REFACTOR: skipped, no code changed.

## H4 — a field's validation error appears under that field and disables Save
- test: `H4ModelErrorsInTheWindow.test_a_model_error_shows_under_each_field_involved_and_disables_save` — uses D2's conflict, which only the models know: both fields show it, Save is disabled; recording a different popup hotkey clears both and re-enables Save.
- red: `AssertionError: '修正視窗' not found in ''` (predicted: rc.3's window had no such check)
- implementation: `SettingsWindow.widget_config()` (ConfigManager's config with every widget's value in place) → `config_models.findings()`; a setting's error is its widget's own check (which knows half-typed input) or else the models' finding. `Setting.peek()` reads a list editor without committing its pending row (validation runs on every edit).
- green: `Ran 633 tests in 60.553s / OK`
- REFACTOR: dropped an unused local in `peek()`; window tests re-run `Ran 72 tests … OK`.

## I1 — the widget's enabled state equals the shared applicability function
- test: `I1EnabledStateIsApplicability.test_every_field_is_shown_and_enabled_exactly_as_applicability_says` — one window driven live through all 128 combinations of the 7 controlling settings (control: they are exactly the settings any condition names); per field, hidden ⇔ `applicability().hidden`, and for shown fields enabled ⇔ `applies`.
- red: characterization; PASSED: rc.3's window code (its own `model_option_visible` table + its own greying loop) already agreed with the models' data. Mutation check: a window that never hides a mode section gives `AssertionError: False != True : ('model_options.api.model', {… 'use_api': False …})`.
- green: `Ran 634 tests in 64.793s` … see refactor.
- REFACTOR (the point of the migration): the window's own rules are gone. `refresh_conditions()` runs `config_models.applicability()` per setting (hide / grey with reason), wired to every setting a condition names; `model_option_visible()` (still pinned by test_settings_visibility.Rule) is now a wrapper over it; `WHISPERCPP_LOCAL_KEYS`, `use_api_checkbox`, `backend_combobox` removed; `refresh_model_option_visibility` / `toggle_api_local_options` kept as aliases. First full run failed `test_theme.Applied.test_settings_window_and_popup_share_the_base_size` (`-1 != 13`): calling `set_enabled_with_reason` on a field that has no condition re-polishes its label, which rc.3 never did; settings without conditions are now left untouched, as before. Full suite `Ran 634 tests in 63.133s / OK`.

## I2 — the UI accepts exactly the values the model accepts (range edges, option sets)
- test: `I2UiAcceptsWhatTheModelAccepts.test_ui_and_model_agree_on_every_sample` — per setting: YAML min/max and one step beyond (typed into the number box), every option, a non-option loaded from the config, plus hand-picked samples for URL, api.model, replacements, lists and both hotkeys; UI "no error shown" must equal "model accepts". Control: >100 samples.
- red: `AssertionError: False != True : ('model_options.common.language', 'not-an-option', '不是可用的選項：not-an-option，請改選清單中的一項')` — a real disagreement: the window refused an unknown language code, the model took any string.
- implementation: `language_error` (codes of `whisper_languages.language_options()`, None = auto) in `VALUE_CHECKS` under `options_from: whisper_languages`.
- green: `Ran 635 tests in 84.025s / OK`
- REFACTOR: skipped, one table entry.

## I3 — the UI never reports an error the loader would not, and vice versa
- test: `I3UiErrorsAreLoaderErrors.test_blocking_errors_equal_the_loaders_errors_after_every_edit` — 15 states reached by live edits (mode flips, a hidden bad URL, a DSL error, the D2 conflict, greying controllers); after each, the settings blocking Save == the paths of `problems(widget_config())`. Control: errors occur in ≥3 states. Half-typed number text is excluded on purpose (it never becomes a value; documented in the test).
- red: characterization; PASSED after H4 (window shows model findings) and I1 (window hides/greys by `applicability`). Mutation check: a window that ignores the models' findings gives `AssertionError: Lists differ: [] != ['correction_popup.hotkey', 'recording_options.activation_key']`.
- boundary noted, not appended: a stored number outside its range is clamped by the spin box at window creation, so on a raw config the window would show no error where the loader has one. It cannot happen in the app — the loader replaces such a value with the default before any window exists (A6), and a not-applicable one is a warning the window does not show either way.
- green: `Ran 636 tests in 79.813s / OK`
- REFACTOR: skipped, no code changed.

## Retiring config_schema.yaml (decision 6; after K1–K4 passed)
- `src/config_schema.yaml` → `tests/fixtures/config_schema_rc3.yaml` (git mv): the K tests keep comparing the models against it, nothing in the app reads it.
- tests that opened the YAML now use `ConfigManager.load_config_schema()` / `config_models.ui_schema()` (test_whispercpp_backend, test_windows_default_config, test_updater); test_licensing's upstream-derived list follows the move.
- `tools/export_ios_settings.py`: defaults from `config_models.Config()`; `--schema` still accepts a YAML file. Check on the live config: `load_config()` with the models == with the rc.3 fixture → `same defaults+config: True`.
- PyInstaller spec no longer bundles the YAML; docs/windows-msi.md layout row updated; two code comments re-pointed.
- First full run: `ERROR: test_flash_attn_off_survives_yaml` — I had removed test_whispercpp_backend's `import yaml` as unused, misreading a truncated search; restored. Then `Ran 636 tests in 79.157s / OK`.

## Visual check (ui-design.md § Verify)
- Offscreen grabs of all 6 tabs, rc.3 (`87042ca`, a temporary worktree) vs now, four synthetic configs (defaults; use_api on; whisper.cpp with vad_filter off; language en + clipboard + press_to_toggle): 21 of 24 images pixel-IDENTICAL. The 3 that differ are exactly the new greying, and nothing else (diff rows cropped and inspected): Silence duration (press_to_toggle, C9), Writing key press delay (clipboard, C10), Vad model path (vad_filter off, C11).

## Dependencies
- The fork's Linux dependency list of the time (replaced by `pyproject.toml` in #17): `pydantic>=2`. Upstream's UTF-16 `requirements.txt` already pins `pydantic==2.7.1`, left alone. `~/venv/whisper-writer` already had pydantic 2.13.4, nothing installed.
- The MSI's uv input file of the time (replaced by `pyproject.toml` / `poetry.lock` in #17): `pydantic>=2`; the hash lock regenerated with its own `uv pip compile` header command: `git diff --stat` = 3 insertions, 1 deletion — only pydantic's `# via` comment gained the input file; pydantic 2.14.4 / pydantic-core 2.50.5 were already locked (via openai), no version moved.

## J1 — the PyInstaller build includes pydantic-core (import check in the frozen app)
- tests: `tests/test_windows_ci.py::PydanticInTheFrozenApp` — `test_a_report_without_pydantic_core_fails` (control: the full report passes), `test_the_selftest_reports_the_versions_it_imported`, `test_the_spec_collects_pydantic_core_and_the_models`
- red: `AttributeError: module 'selftest' has no attribute 'dependency_versions'`, `AssertionError: SystemExit not raised`, `AssertionError: "'config_models'" not found in '# -*- mode: python…` (all predicted; an earlier run also hit `KeyError: 'load_s'`, the test's own report fixture missing fields ci.py prints — fixed in the fixture)
- implementation: `selftest.dependency_versions()` imports pydantic and pydantic_core and goes into the report; `ci.check_selftest_report` fails a report without them; the spec does `collect_all('pydantic_core')` and lists `config_models`, `pydantic` as hidden imports. PyInstaller is not installed on this Linux host, so the collection itself is only proven by J2 on CI.
- first full run: `ERROR: test_updater.CiSteps.test_selftest_report_fields` — that test's "good" report fixture lacked the newly required fields; added there with a comment.
- green: `Ran 639 tests in 81.541s / OK`
- REFACTOR: skipped.

## J2 — MSI smoke test on CI starts the app and loads the default config through the models
- one `workflow_dispatch` of windows-msi.yml on `f8adc48`, q8_0 only, run 47533372031: `conclusion: success`. The frozen app's selftest (staged and installed MSI) printed `pydantic 2.14.4, pydantic-core 2.50.5`, so J1's collection works in the real bundle.
- deviation: the version input was `0.2.0-rc.4`, not `0.2.0-rc.4.dev` — the workflow's first step rejects anything but `x.y.z` / `x.y.z-rc.N` (`'^\d+\.\d+\.\d+(-rc\.\d+)?$'`), so `.dev` would have spent a run on a throw. A dispatch publishes nothing; no tag was made.
