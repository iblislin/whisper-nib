---
paths:
  - "src/whisperwriter/ui/**"
  - "src/whisperwriter/main.py"
  - "src/whisperwriter/update_ui.py"
  - "src/whisperwriter/ct2_controller.py"
---

# Repaint and refresh cost (agreed with the maintainer 2026-12-22)

In 0.3.6-rc.1 the main thread used a full CPU core on Windows for as long as a model was downloading,
and switching tabs became very slow. Nothing looked wrong and every test passed; the maintainer found
it by hand. 0.3.5 already had it (31 % of a core on the workstation, 48 % in the rc). Two causes:

- **The progress bar's endless sheen, 71 frames a second.** The bar is transparent, so Qt repaints
  every ancestor under it, and the table drew all its rows each time. That half belongs to
  fomantic-qt (its own `.claude/rules/repaint-cost.md`, fomantic-qt #53).
- **Every progress report ran `ModelList.refresh()`, 10 times a second**: a file stat, a restyle and
  an icon load for every row, to change one number in one row.

## Rules

1. **A signal that carries progress changes only the widget that shows it.** Never connect it to a
   `refresh()` that rebuilds the page. Keep two paths: `rowProgress(key)` for the number, `refresh()`
   for a change of state.
2. **No file access, digest, network call or icon load in anything that runs on a timer, on progress or
   in a `paintEvent`.** Read once, keep the result, read again when it can have changed.
3. **A setter that gets the value already shown returns at once.** Restyling a button to the style it
   has still repaints it and its ancestors.
4. **A `paintEvent` with a loop looks at `event.region()`** and skips what is outside. The charts and
   lists here (`TokenRateCanvas`, `HeatmapGrid`, `TranscriptBox`, `Waveform`) do not do that yet: do
   not put an animated widget on top of one before it does.
5. **An animation or a polling timer stops when its page is not shown**, and has a limit for its rate.
6. **Rate-limit at the source is not enough.** The download was already limited to 10 reports a second;
   what each report cost was the fault.

## Tests and measuring

- Count work, not milliseconds: `refresh()` calls, stats and paint events per progress report. The
  count must not grow with the number of rows, and the test must fail without the fix.
- Before a release, look at the main thread's CPU while the program does each long job on a slow
  computer: a model download, a digest check, a long transcription, a recording. It should be near
  zero when only a bar moves.
- To find a cause: `py-spy record --format raw --pid <pid>` while it is slow, then count the samples per
  `paintEvent` and per slot. The widget with the most samples is usually an ancestor of the one that
  moves.
