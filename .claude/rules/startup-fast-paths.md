---
paths:
  - "src/main.py"
  - "src/single_instance.py"
  - "src/correction_ipc.py"
---

# Start-up fast paths (#57)

A second launch that only wakes the running copy must finish BEFORE any heavy import. In
`src/main.py` the single-instance claim (`single_instance.claim_at_entry`) sits above the
PySide6 widget, engine (`transcription`, CTranslate2), UI and `semantic_qt` imports, and a WOKE
launch exits right there. Measured on Windows B with 0.2.1-rc.1: a second launch took 3.9 s,
almost all of it imports; after the change it takes about 0.2 s on Linux.

- Do not add an import above that claim, and keep `single_instance` / `correction_ipc` on the
  standard library plus QtCore / QtNetwork (imported lazily, only while waiting).
- The guard is `tests/test_single_instance.py::EntryWakeSpec::test_a_second_launch_wakes_the_primary_before_the_heavy_imports`,
  which runs a real second launch against a fake primary and fails if any heavy module is in
  `sys.modules`. If you must change this ordering, change that test in the same commit and say why.
