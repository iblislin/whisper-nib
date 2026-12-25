# The soak test (#268)

`tools/soak` repeats one user action many times and says what stays behind. It uses invented data, a
temporary home directory and stand-ins for the engine, the microphone, the keys and the paste. It never
touches a running program.

```
python tools/soak --list
python tools/soak --suite window --action 'dictation: one take'      # one action, as JSON
python tools/soak --suite window --all --jobs 4 --out DIR            # one process per action, and a table
python tools/soak --suite window --action '...' --where              # where Python allocated what stays
```

On Linux it needs a C compiler (`cc`): the hooks that count QObjects are built at the start.

## How to read it

`tools/soak/measure.py` explains each figure. In short:

- **Growth is a slope over the later rounds**, not two points. Nearly every later reading must be higher.
- **A cache with a limit is no leak.** Qt's pixmap cache (10 MB) and the memos of fomantic-qt look like one
  while they fill. So the known caches are emptied before each reading. Before that was done, a visit to
  the correction page seemed to leak 29 KB. It does not. The images of shadows are among these caches. The threads
  on which Qt paints have a limit too, and are ended before each reading.
- **The tool must not leak itself.** Readings kept in memory and a new event loop for each wait both showed up
  as growth of every action.
- `--suite controls` has five leaks made on purpose, which must be found, and two actions that must not be
  reported. `tests/test_soak_measure.py` runs it.

## Results of 2026-12-23

PySide 6.12.1, Python 3.14, offscreen, fomantic-qt 0.17.0. 16 rounds after a warm-up of 4 rounds. Growth per
100 repeats; "–" is below what counts.

| action | QObjects | Python objects | Python blocks | native bytes | what it is |
|---|---:|---:|---:|---:|---|
| idle; window open and close; 9 of the 11 pages; scroll and select; diagnostics; dropdown; update check; progress | – | – | – | – | nothing grows |
| **transcripts: open one** | 42 | 5,545 | 24,088 | 4,448,384 | **a leak** (1) |
| language: install the other one | 300 | 600 | 1,810 | 461,504 | a leak, at start-up only (2) |
| transcripts: read the lists again | – | – | 4,037 | – | (3), about 40 connections a time |
| download of a model | – | – | 1,297 | – | mostly the test's own web server |
| modals, tooltip, toast, reload overlay, engine rebuilt, correction popup | – | – | 161 to 727 | – | (3) |
| dictation, one take / continuous | – | – | 151 / 131 | 151,120 / – | becomes smaller each round (4) |
| 2 pages; label; candidate list | – | – | 22 to 56 | – | near the limit of what the tool can tell |
| window: build and delete | – | – | 47,689 | 2,483,500 | tests only: the program builds one (3) |

1. **`_ClipJob` keeps the panel** (`ui/transcript_source.py`). Opening a transcript starts a job on a `QThreadPool`
   that cuts the audio of a line. The job refers to the review panel and to the source. With `setAutoDelete(True)`
   Qt deletes the job on the pool's thread. Now and then PySide keeps a reference to a job that Qt has already
   deleted, and the whole panel stays. It looks like a race: the job is deleted before `QThreadPool.start()` has given
   it to C++. A job with nothing in it shows it too, 0 to 6 times in 400 on a busy machine. On a busy machine 17 to
   21 of 60 openings left a panel behind, and as many jobs. With a decode of 30 ms it was 0 of 60, without the clip
   0 of 60. One panel is about 100 KB. Fast jobs are those that fail at once and those for a line the user has left.
   **Repaired the same day**: the job holds plain values only, so a job that stays keeps no panel. 100 openings on a
   busy machine then left 0 QObjects (10 to 22 before) and 0.13 to 0.21 MB (1.06 to 2.87 MB before).
2. `i18n.install` makes a new `QTranslator` as a child of the application and never deletes the one before. The program
   calls it once.
3. **PySide keeps one block (about 52 bytes) for each `signal.connect(<a slot of Qt>)`**, for example
   `destroyed.connect(other.deleteLater)`. A connection to a Python function keeps nothing. fomantic-qt 0.17.0 makes such
   a connection for each widget with an animation (`_alive.stage`), and `ui/widgets/live_animation.py` does the same.
4. heaptrack shows glyphs that Qt's font engine draws for the first time (the playful phrases), not the recordings.

**fomantic-qt 0.17.0 (`--suite fomantic`):** 46 components, built and deleted, and with the last reference dropped: no
QObject, no Python object and no native memory stays. About 190 blocks per 100 stay, which is (3). Used again and
again (15 components): no leak.

## Other tools

Both were used in a container. Each has a control:

- **heaptrack** names who allocated native memory that is still there. Run an action with 10 and with 50 repeats and
  compare the two: `heaptrack_print B.gz -d A.gz -l 1`. Control: `control-leak-native` gives exactly 84.00K over 280
  calls (300 bytes each).
- **Valgrind** finds the use of freed memory in Qt. Use `PYTHONMALLOC=malloc valgrind --undef-value-errors=no`. Control: the
  animation that is deleted in its own tick. With fomantic-qt 0.16.0 it reports 6 errors, in
  `QAbstractAnimation::setCurrentTime`, although that process ends normally. With 0.17.0 it reports 0.

## Windows: a plan, not run yet

On Windows the tool reads GDI objects, USER objects, kernel handles and private bytes. It uses the real platform,
because offscreen windows have no GDI objects. **Nothing of this has been run on Windows.**

1. Use a test machine, never one that somebody works on: the windows appear on the desktop.
2. Check the figures first: `python tools/soak --suite controls --all`. The controls for files and native memory read
   figures that Windows does not have, so they must be changed first. Add a control that keeps GDI objects
   (`CreateSolidBrush`) and one that keeps USER objects (`CreateMenu`).
3. Run `python tools/soak --suite window --all --jobs 1`. One process at a time: several would take the focus
   from each other.
4. Look first at the actions that make windows: modals, tooltips, toasts, the correction popup, the tray icon.
   At one GDI object for each tooltip, the limit of 10,000 is a few weeks of use.
