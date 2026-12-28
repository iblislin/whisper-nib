---
paths:
  - "src/**/*.py"
  - "tests/**/*.py"
  - "tools/**/*.py"
---

# PySide6 pitfalls (agreed with the maintainer 2026-12-15)

Six segmentation faults in two days (#115-#119, #131) came from three hazards of running Qt through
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
- **A widget whose last reference a worker thread drops dies on the main thread, at the next Python
  code.** shiboken does not destroy a QWidget on another thread: it queues the destruction
  (`Py_AddPendingCall`), and the interpreter runs pending calls wherever the main thread next
  enters Python, including an event filter called from inside a Qt function that is walking a copied
  widget list. `gc.disable()` has no effect on it (#131: the crash first put down to the collector
  in #119 came back through #119's helper). A collector pass that runs ON a worker thread does the
  same to the garbage widgets it frees. If Qt deletes the widget before the queued destructor runs,
  it is deleted twice (core 642844: SIGSEGV in `BindingManager::runDeletionInMainThread`). Only a
  widget its wrapper OWNS is affected (`shiboken6.ownedByPython`): one without a parent on which
  nobody called `deleteLater()` from Python. Otherwise Qt owns it, and dropping the wrapper destroys
  nothing.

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
   **Nor does the worker hold a widget** (#131): never submit a widget's bound method or a closure
   over `self`. `_work` is a `@staticmethod` that gets what it needs (the reader, a lock, the relay)
   as arguments, so the widget dies where the GUI thread drops it.
   `tests/test_worker_relay.py::TheWorkerHoldsNoWidget` pins it per widget; a new one is added there.
   An owner with several signals gets them back through `relay.send('name', ...)` and `reemit`.
   **Never hand a worker a bound `<signal>.emit`**, not even the relay's: PySide's bound emit does
   not keep its sender alive (#134). Pass the relay or `relay.send`.
   **The worker reports with `relay.deliver(value)` or `relay.send('name', ...)`, never
   `relay.ready.emit`** (#183, core 1949791): at exit PySide destroys every QObject Python owns, the
   relays included whatever holds them, so `WorkerRelay` closes in an atexit handler that runs
   before PySide's clean-up and waits for an emit in progress; only those two methods see it.
   Pinned by `tests/test_worker_relay.py::TheProgramExitsWhileWorkersReport`.
   The relay is the only QObject a worker may hold last: `WorkerRelay` keeps every instance until the
   GUI thread can free it (#151). Two connected QObjects freed on two threads at once crash, so do not
   give a worker a QObject of another class.
   The one exception is a `QThread` that emits its own signals and that nobody deletes
   (`ResultThread`): no parent, no `deleteLater()`, so every thread that emits for it must HOLD it,
   with a lambda over `self` (#134: the token count outlived its recorder).
   Scan: `tests/test_worker_scan.py` (also rule 6's `deleteLater`). A new helper that runs its
   caller's function on a thread is added to its `HANDOFFS`; an exception goes into `ALLOWED` with
   its reason. It cannot see a widget behind a plain value (a reader that closes over one).
4. **Never detach a widget with a bare `setParent(None)`.** Use `ui/widgets/detach.py`
   `detach(widget, delete=...)`: it hides first, so a widget that is still shown never becomes a
   top-level window for a moment (on Windows a flash with a title bar per widget, #14, #114).
   Scan: `tests/test_detached_widgets_show_no_window.py`.
5. **Never call `setVisible(True)` / `show()` on a widget before it has a parent** (the 「標註」
   button flashed at start-up, #14). Add it to its layout first.
6. **Manage object lifetime explicitly, never through the collector.** A widget that is done
   with is closed and `deleteLater()`-ed (or `detach(..., delete=True)`); tests tear down what
   they build. A widget kept alive only by a Python reference cycle is exactly what the
   collector frees at the wrong moment (#115 was triggered by such widgets in tests).
   **Never connect a signal straight to a parentless widget's `deleteLater`** (#131, core 642844): that
   is a C++ connection, PySide never learns that Qt deletes the widget, and the wrapper goes on owning
   it. Call it from Python in the slot, as `rec_indicator._delete_later` does
   (`tests/test_transcript_box.py`, `tests/fixtures/label_box_delete_probe.py`).
   Scan: `tests/test_worker_scan.py` (#134).
   **A QObject that is no widget dies on the thread that frees it** (#513, 2026-12-28): only a widget is sent to
   the main thread. When a timer of it runs, Qt cannot take the timer out of the main thread's list, says
   `QObject::~QObject: Timers cannot be stopped from another thread`, and the next event loop there reads freed
   memory (5 of 5 processes), seconds later and in code without a fault. So an object with a timer has a Qt parent
   or lives as long as the program, and a test deletes the one that it made without a parent, on the main thread
   (`deleteLater` and the deferred delete). Scan of `src/`: `tests/test_timer_owners.py`; the parallel runner
   fails the test in which Qt says that line, which is mostly not the test that left the object behind.
7. **Destruction order between siblings can be load-bearing.** Qt deletes children in creation
   order. Until 2026-12-23 `TranscriptSource` depended on it: its `QThreadPool` had to be made before
   the relay, or the relay died under a running job (#118). A relay without a parent (rule 3) removed
   that dependency; prefer that to an order. Where an order is still needed, comment it where it is
   created and pin it with a test.
8. **An override that Qt calls (size hints, `heightForWidth`, events) must not raise.** It is a
   segmentation fault, not a traceback: until the exception is back in Python, PySide 6.12.1 takes a
   reference too many from every other override it looks up, and frees one that its class still holds.
   Two incidents on 2026-12-23: a mixin METHOD `margins` hid a fomantic-qt TUPLE, so `heightForWidth`
   raised (#249; 4 widgets in one layout are enough); a development version of fomantic-qt renamed
   `Progress._sync_sheen`, which `LabelledProgress.showEvent` called (6 of 6 runs crashed; the check
   before the release of 0.15.0 found it, no released version had it). So: no private name of
   fomantic-qt in an override, and no name in a mixin that the widget has already
   (`tests/test_toggle_ink.py`, `NoNameHidesAnother`). `Error calling Python override of` in a log is
   this fault before the crash.
9. **Never make an animation a child of its widget: `live_animation(owner)`, and connect it through
   `while_alive(owner, slot)`** (`ui/widgets/live_animation.py`). Python can run the collector at the
   first instruction of a slot that Qt's animation timer called. If only a reference cycle holds the
   window, the window and the animation die inside the animation's own tick, and Qt goes on with the
   deleted object (SIGSEGV in `QAbstractAnimationPrivate::setState`, fomantic-qt 0.16.0, 2026-12-23).
   The helper's parent is an object that Qt deletes later; its slot does nothing for a dead widget and
   holds the window during the call. A `QTimer` may stay a child: Qt does not touch it after its
   signal. To find an owner's animations: `animations_of(owner)`, not `findChildren`. Scan:
   `tests/test_live_animation.py`.
   What `while_alive` returns is a method of a QObject, not a closure, for the cost: PySide 6.12 keeps
   each connection to another Python callable (a lambda, a closure, a method of an object that is no
   QObject) in one table and reads all of it for each sender in it that dies (`senderDestroyed` in
   libpyside's `dynamicslot.cpp`). 20,000 animations: 28.7 s to delete with closures, 0.8 s without. So
   connect what exists in number, one for each row, to a method of a QObject.
10. **A `QEventLoop` that you `exec()` has no parent.** Give it a parent and it dies with that parent
    while it runs, for example when the window is deleted under an open question; `exec()` then
    returns into freed memory (#268: `Modal.exec()`, 10 of 10 runs died with freed memory
    overwritten, 0 of 10 after). Write `QEventLoop()` and hold it in a local variable. The loop still
    has to be told to quit when the window goes: connect the window's `destroyed`. Pinned by
    `tests/test_widgets_modal.py`, `test_the_window_does_not_own_the_loop_that_runs`.
11. **Our windows use the clipboard only through `ui/widgets/clipboard_calls.py`**: `copy_text(text)` for a
    "Copy" button, `clipboard_key(edit, event)` in the `keyPressEvent` of a text box before `super()`; and no
    Python `contextMenuEvent` on a text box, because Qt reads the clipboard to build the menu. Qt waits there
    for the window that owns the clipboard, on Windows sometimes a Python window of our own thread, and PySide
    keeps the GIL during `setText()`, `edit.copy()` and `super().keyPressEvent(event)`: both wait for each
    other, the keyboard hooks starve, and the whole desktop stands (#278, 0.4.0-rc.1: 3 to 5 s at the first
    Ctrl+C after each dictation). Measured for 0.4 s inside the call: another thread got 1 turn, and about 75
    when a signal calls Qt's own slot, which is what the helper does. Under Wine `EmptyClipboard` with the
    GIL kept took 5000 ms, with the GIL free 0.2 ms. Pinned by `tests/test_clipboard_calls.py` (also the scan).
    - **More general: a Qt or Windows call that waits for a window of another thread of ours must let go of the
      GIL**, and such a window lives no longer than it is needed (`tests/test_win_clipboard.py`,
      `NobodyHasToAskUsAfterwards`).
    - **Destroy a window that owns the Windows clipboard, or did, only while we have the clipboard open ourselves**,
      with another window (#372): while another thread of our process is between `OpenClipboard` and `CloseClipboard`
      it damages the heap (0xc0000374: 9 of 9 processes on Windows, 2026-12-25, 2 of them without any code of ours).
      Wine does not show it. `tests/fake_windows_clipboard.py` fails each test that breaks this.
    - **Never `QClipboard.setMimeData()` with a `QMimeData` made in Python**, although it frees the GIL: the
      clipboard holds it until the program ends, and freeing it after Python has gone is a segmentation fault
      (`Shiboken::Object::destroy` under `exit()`, 2 of 2 runs).
    - **Who gives up the wait for a Windows clipboard format gives up the content**: a format that its owner
      hands over after the asker has closed the clipboard is refused (1418) and stays only promised (measured
      2026-12-24 with an owner that needs 1200 ms; `win_clipboard.py`, "WHAT is kept").
    - A measurement of the GIL needs its control: the tests' modal guard turned Qt's `exec()` into a Python
      function, which frees the GIL, and every raw call looked harmless until the control failed.
12. **A thread of ours that computes in Python makes the window wait, although it is not the window's
    thread** (#373). It holds the interpreter lock, the window's thread needs that lock anew for each event, and
    Python hands it over only after the switch interval (5 ms). Measured at the first opening of 「修正」 with a
    dictionary read by a worker (Linux, the machine of the remote suite, 9 runs each): the window waited 899 ms and
    computed almost nothing meanwhile. With an interval of 1 ms: 414. With 20 ms: 2,030. The same reading in
    another process: nothing. So:
    - a worker is right for waiting (files, network) and for C code that gives the lock away;
    - for more than about 50 ms of Python: a form that needs no reading (the compact dictionary), another
      process, or pieces with rests: `lock_rests.with_rests(items)` in the loop and `with beside_a_window():`
      in the worker's job. With the compact dictionary, reading the user's words went from 214 ms of waiting to 34
      (median of 9), and the worker took 726 ms instead of 273. `tests/test_lock_rests.py` pins who rests;
    - measure the window's wait (the length of a standstill minus the thread's own computing), not the
      worker's time;
    - do not lower the switch interval for the whole program: it lessens the wait and does not end it. (This
      last point is a judgement, not a measurement: no other effect of the interval was looked at.)

13. **Never ask a layout for its items with `itemAt()` or `itemAtPosition()` when a widget of it can go**
    (fomantic-qt #91, 2026-12-26). PySide 6.12.1 keeps the wrapper of the item as long as the layout lives. When
    the widget goes with `setParent(None)` or `deleteLater()`, Qt deletes the item and PySide does not learn it:
    its entry for that address stays. A later object at the same address is freed and then used again (SIGSEGV in
    `BindingManager::unregisterWrapper`, or a damaged heap), far from the call that caused it. Take a widget
    out with `takeAt()` or `removeWidget()`; find one with `indexOf()`; the layouts in a layout with
    `findChildren(QLayout)`; or keep a list of your own.
    - Found in a test of fomantic-qt that died in about 2 of 100 processes on a busy computer. Measured with freed
      memory overwritten, PySide alone, 48 processes each: 48 died with `itemAt()`, 0 without it, 0 with `takeAt()`,
      0 with `removeWidget()`.
    - fomantic-qt up to 0.22.0 made the call itself on OUR layouts, for an `Accordion`, `FormField` or `Message` that
      stands in a layout in a layout (repaired in 0.23.0).
    - Scan: `tests/test_item_at_scan.py`. 18 old test modules are allowed there; one that dies with -11 without a
      reason: look at this first.

## When a test shard dies with -11

It is never "flaky". Read the core before rerunning: `coredumpctl list`, then
`coredumpctl debug <pid> --debugger=gdb -A "-batch -ex 'thread apply all bt'"`; resolve PySide
binding offsets against the `.so` (how #115 named `allWidgets`). Write a deterministic probe
under `tests/fixtures/` (pinned to one CPU when it is a race), measure the crash rate before and
after the fix, and keep the probe as a regression test. A probe that crashes shows that a cause is
possible, not that it was THIS crash's (#119 fixed a real hazard and missed the cause): also
reproduce the failing test itself in a loop, and name the dead object from the core (a PySide
wrapper's cache of Python overrides survives in the freed block and names its class). Do not
delete cores you did not create.
