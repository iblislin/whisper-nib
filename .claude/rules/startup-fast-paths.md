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
- Guarded by `tests/test_single_instance.py::EntryWakeSpec::test_a_second_launch_wakes_the_primary_before_the_heavy_imports` (and `test_a_launch_that_waits_and_then_wins_leaves_no_core_app_behind`).
