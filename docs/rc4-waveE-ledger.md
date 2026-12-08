# rc.4 wave E (one window): test list and TDD ledger

Scope: `docs/rc4-plan.md` → Wave 3 — E and its Diagnostics bullet, plus the parent's item list
(6 items). The list was written before the first cycle; entries are names, not assertions.
Boundaries found during a cycle are appended, not slipped into the cycle. Red = the test's
first run before the implementation; green = the full suite
(`QT_QPA_PLATFORM=offscreen ~/venv/whisper-writer/bin/python -m unittest discover -s tests -p 'test_*.py'`).

## Test list

### W — window base written from scratch (item 5, provenance #2)
- W1 `ui.window_base.em()` follows the application font
- W2 a framed window: native frame, resizable, `main_layout`, centred on the screen
- W3 a frameless window: no frame, fixed size, a close button that takes no focus, drag by
  the background (`startSystemMove`)
- W4 the status window keeps working on the new base (frameless, sizes follow the font)

### M — one window (item 1)
- M1 the app window is the settings window plus a status header: 「正在監聽：<keys>」
- M2 the header's pause toggle flips to 「已暫停」 and emits the new state
- M3 the key listener starts at launch, before any window is shown
- M4 while paused an activation is ignored; resume restores it
- M5 first run (no config file) shows the window; a later launch does not, and says once in
  the tray where the app is
- M6 closing the window hides it to the tray (never quits), the tray hint at most once per run
- M7 tray double-click and the tray's 「設定」 open the window
- M8 the old main window and its Start are gone (no MainWindow, no startListening)

### A — 「關於」 (item 2)
- A1 version info: version, channel, commit, build date, model variant, API/local, Qt/PySide
- A2 build-info: CI writes a build date; a source run reads `git describe` or 「dev (<sha>)」
- A3 「複製版本資訊」 puts the same lines on the clipboard
- A4 「檢查更新」 calls the updater (manual) or is disabled with the reason
- A5 licence block: GPL-3.0 whole, Apache-2.0 own files, no warranty, source (src.zip),
  "modified from Sav Bell's WhisperWriter", logo Apache-2.0
- A6 THIRD_PARTY_NOTICES generator: every package of the lock file listed with its licence
  and text; hand list (whisper.cpp, Phosphor, Semantic UI, models); a missing package fails
- A7 the spec bundles LICENSE, LICENSE-APACHE and THIRD_PARTY_NOTICES; the workflow generates
  and checks the notices before PyInstaller

### D — diagnostics (item 3)
- D1 effective value + source (env > config > default) for each setting with precedence
- D2 an allow-list of env vars; secret-like ones only as 「已設定（長度 N）」/「未設定」
- D3 a sentinel secret in the environment never appears in the page or the copied text, and
  a variable outside the allow-list never appears at all
- D4 resolved paths (config, logs, recordings, bundle)
- D5 the injected Environment and runtime facts (backend, audio devices, hotkeys)
- D6 「複製診斷資訊」 and 「開啟 log 資料夾」

### U — updater UI and themed dialogs (item 4)
- U1 the update confirmation is a Modal (primary 「更新」); declining downloads nothing
- U2 the download shows a Progress inside a Modal; progress, cancel, error
- U3 no QMessageBox / QProgressDialog left in src/; PENDING in test_theme_coverage emptied
- U4 settings: save notice and discard question go through Modal

### T — tokens (item 6)
- T1 `src/whisperwriter/evalset/ui.py` uses theme tokens, no colour literal
- T2 the correction popup's keycaps use the `key` role (no inline QSS)

## Ledger

Baseline on main `6d4f8c2`: `Ran 1069 tests in 216.282s / OK (skipped=1)`.

| cycle | test(s) | red (first run) | green / note |
|---|---|---|---|
| W1–W3 | `tests/test_window_base.py` (6) | import error: no `ui.window_base` | 6 OK. `src/ui/main_window.py` and `src/ui/base_window.py` were `git rm`-ed unread first; the base was written from the call sites (`StatusWindow`, `SettingsWindow`) and the behaviour described in the status window's own comments |
| W4 | `test_window_lifecycle.WindowFrames`, `test_hidpi.WindowsUseRemSizes` | (edited: they built `MainWindow`) | status window on the new base passes both |
| A1–A2 | `tests/test_app_info.py` Source/Facts/Licence (10) | import error | 10 OK |
| A2 (CI) | `test_windows_ci.Licences.test_build_info_carries_a_build_date`, `test_updater.CiSteps.test_build_info*` | **order deviation**: `ci.py build-info --date` was written before its test; the two updater tests then failed on the new `build_date` key and were updated to expect it | OK |
| A6 | `tests/test_notices.py` (10) | import error | 10 OK; live control on the venv (`six`, `numpy`, `pyside6-essentials`, `pynput`, `opencc`): no problems, PySide6 / shiboken6 take the LGPL-3.0 fallback (their wheels ship no licence text — measured) |
| A6/A7 (CI) | `test_windows_ci.Licences` stage / notices / workflow | **order deviation**: `ci.py notices` and `stage --notices` were written before these tests; the workflow test was red (`ci.py notices` not in the workflow) before the workflow edit | OK |
| A licence paths | `test_app_info.LicenceFiles` (2) | written after `licence_path` (order deviation) | OK |
| D1–D5 | `tests/test_diagnostics.py` (14) | import error | 14 OK. Mutation: `is_secret = lambda n: False` → 3 failures (the two sentinel tests and the rule test), output sent to /dev/null so no value was printed |
| M1/M2, A3–A5, D3/D6 | `tests/test_app_window.py` (13) | import error | 13 OK on the first implementation |
| M3–M8, U4 | `test_window_lifecycle` OneWindow / Pause / WindowClose / FirstRun / tray 「設定」, discard modal | module import error (`main` imported `ui.main_window`) | 52 OK with test_app_window. Replaced tests that pinned the old behaviour: `MainWindowClose`, `test_start_hides_without_balloon`, `FirstRun` (closing the first-run settings window used to start the components; now they start at launch), the `QMessageBox.question` patches (now `confirm_discard`) |
| M5 (MSI) | `test_msi_first_run_with_a_seeded_config_opens_the_window` | found while updating the release notes: the frozen build seeds `config.yaml` before the app starts, so "no config file" never happens there | `WhisperWriterApp(config_seeded=…)` from `prepare_frozen_environment()` |
| U1/U2 | `test_updater.Controller` confirmation / progress / cancel / error | hung: the old code's real `QMessageBox.exec()` blocked (stopped after 120 s) | 76 OK |
| U3 | `test_theme_coverage.Static.test_pending_entries_are_still_needed` | `['QMessageBox', 'QProgressDialog'] != []` | PENDING emptied; the live test builds the app window (diagnostics filled) and the download modal |
| T1 | `tests/test_rc4e_tokens.py` (3) | 2 failures (literals in `evalset/ui.py`) | OK |
| T2 | `test_correction_popup.test_keycaps_use_the_theme_key_role` | failure (inline QSS) | OK; first try with the role's own height made the popup 2 px too tall for a 150 % 1080p screen (`680 > 678`), so the keycap keeps its old total height |
| spec | `test_windows_ci.Licences.test_spec_imports_the_one_window_modules` | written after the spec edit (order deviation) | OK |
| final | full suite on 3843bc2 | — | `Ran 1147 tests in 224.149s / OK (skipped=1)` |
| full suite 1 | — | 2 errors: `test_rc4d_misc` expected `correction_popup.LIGHT_TEXT` (re-export kept), `test_settings_models` patched `sw.QMessageBox` (now `sw.Modal.message`) | fixed |
