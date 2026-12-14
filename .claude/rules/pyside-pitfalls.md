---
paths:
  - "src/**/*.py"
  - "tests/**/*.py"
  - "tools/**/*.py"
---

# PySide6 pitfalls (agreed with the maintainer 2026-12-15)

Five segmentation faults in one day (#115-#119) came from two hazards of running Qt through
PySide. Each fix has a helper and a scan test; use the helper, never the raw call. A rule here
names the incident it came from, so read the issue before arguing with it.

The underlying facts:

- **Python's cyclic garbage collector can run whenever Python code runs**, including inside a Qt
  call that is calling back into Python (a wrapper being built for the first time, an `event()`
  override, a style hook). If it frees a widget that Qt still holds a pointer to in a copied
  list, the next access is a use-after-free. Qt for Python treats this as the caller's problem
  (e.g. PYSIDE-2219 closed Invalid, PYSIDE-3122 Out of scope): we have to avoid it.
- **PySide releases the GIL inside `emit`.** A signal emitted from a worker thread on an object
  the GUI thread deletes meanwhile reads freed memory in `QMetaObject::metacall` (same race
  described for PyQt on its mailing list, 2020-04).

## Rules

1. **Never list the application's widgets with the raw calls.** Use
   `ui/widgets/widget_lists.py`: `all_widgets(app)` and `top_level_widgets(app)` hold the
   collector off while PySide wraps the copied list (#115, #116 part A). Scan:
   `tests/test_widget_lists_scan.py`.
2. **Never set the application's style or stylesheet with the raw calls.** Use
   `set_style(app, style)` and `set_style_sheet(app, sheet)` from the same module: Qt walks a
   copy of its widget list and calls back into Python while doing so (#119). A widget's OWN
   `setStyleSheet` is fine. Same scan test.
3. **A worker thread never emits a signal of a widget or of any QObject the GUI thread may
   delete.** It emits on a `WorkerRelay` (`ui/widgets/worker_relay.py`) that the worker itself
   holds and that has no parent; the relay is connected to the owner, so deleting the owner
   only disconnects (#116 part B, #117). This is Qt's worker-object pattern.
   `tests/test_worker_relay.py` and `tests/test_activity_heatmap.py` carry single-CPU stress
   probes; a new worker that reports results gets one too.
4. **Never detach a widget with a bare `setParent(None)`.** Use `semantic_qt/detach.py`
   `detach(widget, delete=...)`: it hides first, so a widget that is still shown never becomes a
   top-level window for a moment (on Windows a flash with a title bar per widget, #14, #114).
   Scan: `tests/test_detached_widgets_show_no_window.py`.
5. **Never call `setVisible(True)` / `show()` on a widget before it has a parent** (the 「標註」
   button flashed at start-up, #14). Add it to its layout first.
6. **Manage object lifetime explicitly, never through the collector.** A widget that is done
   with is closed and `deleteLater()`-ed (or `detach(..., delete=True)`); tests tear down what
   they build. A widget kept alive only by a Python reference cycle is exactly what the
   collector frees at the wrong moment (#115, #119 were triggered by such widgets in tests).
7. **Destruction order between siblings can be load-bearing.** Qt deletes children in creation
   order: `TranscriptSource` creates its `QThreadPool` before its relay so the pool's destructor
   waits for the clip jobs before the relay dies (#118). Comment such an order where it is
   created and pin it with a test.

## When a test shard dies with -11

It is never "flaky". Read the core before rerunning: `coredumpctl list`, then
`coredumpctl debug <pid> --debugger=gdb -A "-batch -ex 'thread apply all bt'"`; resolve PySide
binding offsets against the `.so` (how #115 named `allWidgets`). Write a deterministic probe
under `tests/fixtures/` (pinned to one CPU when it is a race), measure the crash rate before and
after the fix, and keep the probe as a regression test. Do not delete cores you did not create.
