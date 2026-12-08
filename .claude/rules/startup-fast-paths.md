---
paths:
  - "src/whisperwriter/main.py"
  - "src/whisperwriter/single_instance.py"
---
# Startup fast paths (#57)

- The single-instance claim, and the guest/headless check that skips it (`single_instance.guarded`), run at the TOP of `src/whisperwriter/main.py` (`_CLAIM = single_instance.claim_at_entry(...)`), before any heavy import: Qt widgets, transcription / CTranslate2 / faster-whisper, the UI, `semantic_qt`. A WOKE second launch exits right there, having loaded only the stdlib, `correction_ipc`, `single_instance`, QtCore and QtNetwork.
- Why: on Windows B a second launch took 3.9 s to wake the running app, and all of it was imports (#57). Linux, measured: 2.5-3.1 s before, 0.18-0.24 s after.
- Never add a module-level import above the claim, and never let the wake path import QtWidgets (the waiting path makes a `QCoreApplication` and `claim()` shuts it down before returning).
- NOT_RESPONDING / CANNOT_WAKE still show their dialog after the full imports (only after a 20 s wait); a guest (`--replay`) is a full GUI run and loads everything.
- **The tray comes before the settings window and the correction popup (#69).** Building `AppWindow()` (2.4 s) and `CorrectionPopup` (0.44 s) used to sit before `create_tray_icon()`, so on Windows B the tray appeared 3 s after "Qt ready". They are now built after the tray AND after the first engine has arrived (`_engine_loaded` queues `_build_deferred`), or earlier by whoever needs one first (a tray click, a wake request, the first-run window). Never during the engine's load: built then, the engine's hand-off to the GUI thread waited for the window (proven on Linux), and on Windows B the engine came up 3 s later with a reported model load of 8.0 s instead of 2.7 s (GIL/CPU contention is the suspected cause, NOT proven: later that day every build, rc.3 included, loaded in ~42 s on the same machine because of GPU-memory contention from other desktop apps, so compare builds only within one measuring session). Anything that needs the window or the popup calls `_ensure_settings_window()` / `_ensure_correction_popup()`, never `self.settings_window` / `self.correction_popup` directly (both are `None` until built); code that only pushes state to the window reads it with `getattr(..., None)` and the state is replayed in `_attach_built_window()`. Guarded by `tests/test_deferred_window.py`.
- Guarded by `tests/test_single_instance.py::EntryWakeSpec::test_a_second_launch_wakes_the_primary_before_the_heavy_imports` (and `test_a_launch_that_waits_and_then_wins_leaves_no_core_app_behind`).
