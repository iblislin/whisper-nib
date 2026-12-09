# 0.2.0-rc.8 plan

Status: confirmed by the user 2026-12-06 (relayed by the rc session for item 1; items 2 and 3
asked for in chat: OpenCC stall fix 「OK」, list settings 「Option 2」 = in rc.8, with
opencc_keep and the activation key chords added by the user). The final 0.2.0 is tagged only by
the user.

## Items
1. **Relicense to Apache-2.0** (done on main 67dc235): behavioural specs for `src/whisperwriter/main.py`,
   `run.py`, `src/whisperwriter/utils.py` (e20fa66); clean-room rewrites from those specs (3dd6117); the last
   upstream files removed or replaced and `LICENSE` switched to Apache-2.0 (67dc235). The final
   blame scan is in `docs/provenance.md`. Releases before 0.2.0-rc.8 stay GPL-3.0.
2. **No GUI stall from the OpenCC conversion** (user report 2026-12-06, Windows B, rc.7): the
   packaged build constructs `opencc.OpenCC(config)` on every transcription, which loads the
   dictionaries while holding the GIL (measured on Linux, opencc 1.4.2: 90 ms first, 6 ms warm;
   a 1 ms ticker thread is blocked for the same time; t2s for the kept-word check 36 ms). Build
   each converter once per config and reuse it; build the configured one ahead of the first
   transcription, off the GUI thread. A test pins "constructed once" and that a conversion
   blocks another thread for less than a small bound.
3. **List settings are YAML lists** (user, 2026-12-06): `model_options.common.hotwords`,
   `recording_options.activation_key`, `post_processing.replacements`,
   `post_processing.opencc_keep` — the four fields marked `ui(list=...)` — are stored as YAML
   lists instead of comma-separated strings. Schema version 4; `upgrade_3_to_4` converts a
   stored string (file and profiles) to a list with the same items in the same order, no
   question asked. Each replacements item stays one DSL rule (`"~miro=>mirror"`), so the
   grammar, `docs/replacements-dsl.md` and the shared cases keep working per item; the comma
   restriction inside a rule goes away. Consumers that need the old string (the iOS settings
   export) join the items with `", "`. Templates, the Windows default-config generator, the
   settings window's list editors, the rc.7 effective-value snapshot and the docs follow.
4. **Status window position** (user, 2026-12-06): a new setting next to 「顯示狀態視窗」
   (`misc.status_indicator`), shown right after it: where the floating label sits — top, bottom,
   left or right of the screen. Default top (today's place: horizontally centred, the existing
   margin below the top edge). Bottom: horizontally centred, the same margin above the bottom
   edge. Left / right: vertically centred, the same margin from that edge. The screen stays the
   one under the pointer (`availableGeometry`, so the taskbar is never covered). The REC →
   Transcribing width animation keeps the label's anchored side still: centre for top and
   bottom, the screen-side edge for left and right. The setting is disabled (greyed, with the
   reason in its tooltip) while 「顯示狀態視窗」 is off, per `.claude/rules/ui-design.md`; the
   widget follows the option-count rule (4 options: a button group only if the labels fit one
   row in both languages at the minimum width, measured; otherwise a dropdown). apply: live.
   A new key with a default needs no upgrade step.
5. **The correction tab is 「修正」 again** (user, 2026-12-06): rc.6 item 12 renamed it
   「修正與錄音」 ("Correction and recordings") when the recording settings moved there; the
   title goes back to 「修正」 ("Correction"). The settings stay where rc.6 put them. Update the
   translation, `docs/semantic-gap.md` and any test that pins the title.
6. **A 0.1.x configuration upgrades cleanly** (user question, 2026-12-06): a 0.1.x file has no
   `schema_version`, so it is version 1 and runs every step (1→2→…); there is no version 0.
   Checked by hand on the win-v0.1.4 `config.zh-TW.windows.yaml`: the chain runs 1→3, turns
   `hide_status_window`/`recording_indicator` into `status_indicator`, reports no problem, and
   leaves no key the current models do not know. Pin it: that file becomes a test fixture
   (this fork's own file) with a test that loads it through the full chain to the latest
   version (4 after item 3) and checks the same three facts.
7. **Debug instrumentation for the remaining stall and input overflows** (user, 2026-12-06).
   Measured on Windows B (opencc 1.4.2, Python 3.11): building `s2tw` costs 260 ms cold and
   8-10 ms warm, `t2s` 190 ms cold — so item 2 fixes the first transcription and each new kept
   word, but a warm 10 ms does not explain a hitch on EVERY transcription nor the input
   overflows every ~16 s in continuous mode (3 logged, 21:08:39 / 21:08:55 / 21:09:12). Find the
   rest by measuring, not guessing. **Everything here is off unless a command-line flag turns it
   on: no setting, no UI, no change for any user who does not pass the flag.**
   - `--debug-trace` (or env var `WHISPERWRITER_DEBUG_TRACE=1`): timestamps on every line of
     `whisperwriter.log`; one timing line per dictation (audio length, request, server, each
     post-processing step incl. OpenCC and replacements, paste, chime — durations only, never
     the text); a stall detector: the GUI thread re-arms `faulthandler.dump_traceback_later`
     every heartbeat, so when it is blocked longer than a threshold (default 200 ms) the C-level
     watchdog writes every thread's Python stack to `<log dir>/stall-traces.log` (shows who holds
     the GIL), plus a one-line record of each GUI gap over 100 ms.
   - `--replay <wav>` (debug only): the real recording path (the same recorder and segment
     cutter as continuous / VAD mode) reads the WAV instead of the microphone, paced in real
     time in 30 ms blocks from its own thread like PortAudio, with PortAudio-style overflow
     flags when the callback is late (as `tools/stall_probe.py` models it); the app starts the
     recording itself and stops at the end of the file. Lets the stall and the overflows be
     reproduced remotely with recorded audio, no microphone and no virtual audio driver.
   - Acceptance: with both flags on Windows B, continuous mode over a recorded file shows where
     each GUI gap > 100 ms and each overflow comes from.
   - **The fix itself is NOT in 0.2.0** (user, 2026-12-06): rc.8 ships the instrumentation
     (and item 2's converter cache, which removes the cold 260/190 ms hits); the measured cause
     of the remaining continuous-mode hitch and overflows is fixed in **0.2.1-rc.1**. If rc.8
     tests clean otherwise, the user tags 0.2.0 from it.
8. **LGPL components name their source** (found 2026-12-06 while answering the user's
   GPL-free question): the MSI ships PySide6 / shiboken6 (taken under LGPL-3.0) and pynput
   (LGPL-3.0) unmodified, as separate replaceable files (PyInstaller one-folder build: LGPLv3
   §4(d)(1)), with the LGPL-3.0 and GPL-3.0 texts. What is missing is where the corresponding
   source is: their `source` field in `packaging/windows/notices.py` is empty. Fill it, for
   each LGPL package, with the upstream source of the exact version that is bundled (read the
   version from the locked `packaging/windows/requirements.txt`), and add a test that no
   LGPL-licensed entry in THIRD_PARTY_NOTICES has an empty source. After the rc.8 CI build,
   check the generated THIRD_PARTY_NOTICES.txt: no bundled package licensed GPL-only.
9. **About and Diagnostics move up into the first group** (user, 2026-12-06): today they are
   appended after the settings tabs, so they read as part of the 「設定」 group. The column
   becomes 狀態, 修正, 診斷, 關於 (About last, as most programs do — the user's choice), with no
   header above them, then the 「設定」 header and the
   settings tabs, and nothing after those. Icons, pages and the page the window opens on
   (狀態) stay. `.claude/rules/ui-design.md` already says this (updated with this item); tests
   that pin tab indices or the order follow, and the window's minimum width is re-checked.

## Later (0.2.1)
- **FIRST: single instance** (user report, 2026-12-07): launching the shortcut while the app
  runs starts a second WhisperWriter — two tray icons, the model loaded twice on the GPU, every
  dictation typed twice. rc.8's spec pinned "no single-instance guard" as a [QUIRK]; this is
  the deliberate change of it.
  **Race (user, 2026-12-07): "connect, and listen if nobody answers" is check-then-act** — two
  launches a moment apart can both fail to connect (the first is still starting, not yet
  listening) and both become primary. And on Windows a named pipe accepts several listeners of
  one name, so a failed `listen()` cannot be the "already running" test there (verify in the Qt
  docs). Design: (1) an ATOMIC primary lock taken first — Windows named mutex (`CreateMutexW`,
  creation and "already exists" in one call) or `QLockFile.tryLock()` (atomic, detects a stale
  lock by its PID after a crash); (2) whoever loses the lock connects to the primary's existing
  `QLocalServer` (`correction_ipc`), RETRYING for a bounded time because the primary may still
  be starting, sends "bring the main window to the front" and exits without loading anything;
  on timeout it still exits. Lock = who is primary; IPC = wake it. Must not block
  `--selftest`, `--update-check`, `--replay`, nor the updater's hand-over (old instance
  quitting while the new one starts).
  **Prior art to verify and cite in a short design note before code**: itay-grudev's
  `SingleApplication` (MIT; shared memory + system semaphore, then QLocalServer), Qt's old
  `QtSingleApplication`, Chromium's `ProcessSingleton`, Firefox's profile lock.
  **Stricter review (user, 2026-12-07)**: implementer and reviewer are different agents; the
  reviewer gets only the diff and this spec, default stance REJECT; then Claude Code's built-in
  `/code-review` at a high level. Tests: launches raced in a loop (dozens of near-simultaneous
  pairs) assert exactly one survivor every time; a stale lock after a simulated crash does not
  block; headless modes unaffected; update hand-over. Replace the spec test that pinned the
  quirk with one that pins the guard. On Windows B: double-click the shortcut ten times fast —
  one tray icon, one model load on the GPU.
  **Deadlock and liveness, reviewed with the same weight (user, 2026-12-07):**
  - lock holder CRASHES: a Windows named mutex is released by the kernel when the holder's
    handles close (preferred on Windows for that reason); a `QLockFile` relies on stale
    detection by PID/host/app name — review PID reuse explicitly (verify what Qt compares, do
    not assume). Test: kill -9 / TerminateProcess the primary, relaunch, it starts.
  - lock holder HANGS (alive, IPC unanswered): the second launch times out and must not exit
    silently — show 「WhisperWriter 已在執行但沒有回應」 with what to do; never kill the old
    process automatically (it may be typing or saving). Test with a primary that stops its
    event loop.
  - no deadlock by construction: the lock is only ever TRIED (no blocking wait), the second
    instance holds nothing while it retries, the primary never waits on the second → no
    circular wait. Session scope: `Local\` mutex name / per-user lock path, so another logged-in
    user never blocks this one.
  - the primary dies → its whisper-server child dies with it (the Job Object in `win_job.py`):
    verify, so a dead primary never leaves the GPU held.
- Configuration import / export (see docs/rc7-plan.md).
- The continuous-mode hitch and input overflows, fixed from item 7's measurements (0.2.1-rc.1).
  One lead already: a debug trace on Linux caught `prompt_budget.load_tokenizer` on a worker
  thread while the GUI thread had no heartbeat for 50 ms.
- Windows CI time (rc.7 run: 22.3 min, one job). The f16 MSI (6.6 min) goes away by itself
  from 0.2.1 (`F16_UNTIL`). Then measure the installed-MSI smoke steps (17, 19, 24, 27, 29:
  ~1.7-1.9 min each, each a CPU transcription of the 11 s jfk.wav with a 0.9 GB model):
  split model load from inference, keep one full transcription and give the others a short
  clip if what they prove allows it. Not parallel jobs: Windows minutes bill double on this
  private repo, the upgrade-chain installs must run in order, and artifacts would carry the
  models. Estimate ~11-12 min after both, to be confirmed by the measurement.
  MEASURED (#12, run 47760855747, 0.2.1-rc.1, 19.9 min): model load is 1.3 s; every whisper-server
  request is 46-49 s whatever the clip length (fixed 30 s encoder window), and each installed
  selftest made two (start-up prompt probe + transcription). A short clip saves nothing, so the
  smoke steps now run `--load-only` / `--health-only` and ONE step (the first install of the full
  MSI) transcribes. Estimate ~9.5 min; see docs/windows-msi.md "CI 時間".
- The calendar heatmap (user idea, 2026-12-05).
- Progress bar width animates (user, 2026-12-06, seen in the rc.8 update download): Fomantic's
  `progress.css` has `.ui.progress .bar { transition: width 0.1s ease, background-color 0.1s
  ease }`; `src/whisperwriter/semantic_qt/progress.py` sets the width directly, so it jumps 10 % → 20 %.
  NOT fixed in semantic_qt (user, 2026-12-06): fomantic-qt's `Progress.set_percent` already
  animates it (harness tier 3); it arrives when WhisperWriter adopts the library.
- Progress number centred (user, 2026-12-06): today right-aligned inside the filled bar, as
  Fomantic's default. Fomantic offers `.ui.progress .bar .centered.progress` (centred within the
  FILLED bar — may not fit at low percentages) and the `.ui.progress > .label` below the track
  (centred on the whole track). fomantic-qt does not implement `centered` yet: add it there.
  Decided by the user 2026-12-06: the `.ui.progress > .label` below the track, centred.
- Update check TLS (found 2026-12-06 on Windows B right after the rc.8 update):
  `SSLCertVerificationError: unable to get issuer certificate` once; rc.7 and rc.8 have the same
  TLS code, and a probe minutes later verified all three GitHub hosts (Sectigo chain). Likely
  cause, not proven: OpenSSL in the frozen app reads the Windows root store but, unlike
  Schannel, never triggers Windows' on-demand root download, so a not-yet-fetched root fails.
  Use `truststore` (MIT; the OS verifier, as pip does) for the updater's and the model
  download's HTTPS, with a test.
- Logo engraving "2c" (user, 2026-12-06, chosen from three rendered sheets): the C2 recipe
  unchanged (Thin stroke, depth half the stroke, white rim below) with floor `#5C9AD1` (between
  rc.5's C2-mid `#6FA8DA` and C2-high `#4A8CC8`) and upper-wall shadow `#10304F` (was
  `#24598C`): the groove keeps a soft blue but gets a clear dark upper edge. Why: the 96 px
  status-page logo read flat next to the floating label's letterpress. Change `LOGO_FLOOR` /
  `LOGO_SHADOW` in `src/whisperwriter/icons.py` AND `FLOOR` / `SHADOW` in `assets/logo/make_logo.py` together
  (tests/test_logo_banner.py compares the two pixel by pixel), regenerate the .ico (24 px and
  up) and whispernib-logo.png; screenshots at 1.0 / 1.25 / 1.5 / 2.0. Sheets kept at
  ~/data/whisperwriter-logo-2c/logo-variants-{,2,3}.png.
- About page facts as a `ui table` (user, 2026-12-06): `AboutPage` lays out version, channel
  and the other facts as a `QGridLayout` of labels, while `.claude/rules/ui-design.md` already
  requires a Fomantic `compact celled striped selectable` table for tabular data and names
  "the about/third-party list" explicitly. Use the same `semantic_qt.Table` as the status and
  diagnostics pages (same look, row hover, long values wrap or elide with a tooltip); check
  the 「更新」 tab's version block (`UpdatesBlock`) for the same gap; a conformance test so a
  page of facts cannot go back to plain labels.
- Tray menu polish (user, 2026-12-06): (a) each item's icon sits flush against the menu's left
  edge; give it left padding so the item reads symmetric, taking the value from Fomantic's
  `.ui.dropdown .menu > .item` padding (the icon starts where the item's text would start in a
  menu without icons) — through the QMenu rules in `src/whisperwriter/semantic_qt/stylesheet.py`
  (`QMenu::icon` / `QMenu::item`), checked with a screenshot at 1.0 / 1.25 / 1.5 / 2.0 scale;
  (b) 「修正最近的口述…」 loses the ellipsis (`CORRECT_LABEL` in `src/whisperwriter/tray.py`, "Correct recent
  dictation…", and its zh-TW translation): it opens the correction view directly, it does not
  ask for more input first.
- **Design first: model-specific settings** (user, 2026-12-06). `initial_prompt`, `hotwords`
  (and perhaps temperature / VAD) may need to depend on the model: r3.2 may want no prompt
  where the base turbo wants one (see the layer-1 measurement, docs/numbers-plan.md). Write a
  design doc for the user BEFORE any code: verify the prior art (Claude Code `modelSettings`
  keyed by model id; VS Code `"[language]"` overrides; Ollama Modelfile defaults shipped with
  the model; LM Studio per-model presets; our own `profiles/` overlays) and propose layers —
  built-in defaults < defaults shipped with the model (optional) < user global < user
  per-model override keyed by model id (glob?) — with open questions: which fields are
  `ui(model_scoped=True)`, the key, whether models ship defaults, how the window shows which
  layer a value comes from, how it relates to `profiles/`, the upgrade step that migrates
  today's files, and portability for export/import.
  User refinement (2026-12-06): a model's shipped recommendations are NEVER applied silently.
  After a download or a model switch, offer a review of "current → recommended" per setting,
  the user accepting row by row. Proposal to work out in the same doc: ONE shared "review
  changes" component (row = setting, current → proposed, one-line reason, a checkbox each;
  「套用勾選的項目」 / 「稍後再說」) serving model recommendations, the 0.2.1 config import (which
  already lists changes for confirmation) and rc.7's upgrade questions; pre-check rows by a
  three-way comparison (dpkg conffile / ucf prior art; also Arch `.pacnew`, JetBrains settings
  import, VS Code Settings Sync conflicts): untouched values (still the built-in or previous
  model's recommendation) checked, values the user changed unchecked but listed; trigger by a
  non-blocking notice on the status page, not a modal; remember skipped rows per model until
  the model's recommendation changes.
  Anti-goal (user, 2026-12-06, FreeBSD `mergemaster` after installworld): a long stream of
  diffs people learn to click through, skipping the few that matter. So compare parsed VALUES,
  never text (formatting, comments, quoting and order never show up); collapse every untouched
  row into one pre-checked summary line (「3 項你沒改過的設定會更新為建議值（展開）」) and expand
  only the rows the user changed, so a review is typically 0-2 rows (`etcupdate`'s three-way
  merge is the better prior art).
- THIRD_PARTY_NOTICES: the PyInstaller entry reads only "GNU General Public License v2
  (GPLv2)" (its package metadata). PyInstaller is GPL-2.0-or-later WITH its bootloader
  exception, and only the bootloader ships, so the program stays GPL-free — but the entry must
  say so: override it in `packaging/windows/notices.py` ("GPL-2.0-or-later WITH Bootloader
  exception; only the bootloader is distributed", with the exception text) and add a test that
  no entry names a GPL licence without the exception or the chosen alternative that makes it
  compatible. Found by reading the rc.8 MSI's notices (2026-12-06); the user chose to ship
  0.2.0 from rc.8 and fix this in 0.2.1. Everything else in that file checked: permissive,
  LGPL (PySide6/shiboken6 chosen of LGPL-or-GPL, pynput) with sources, libgfortran under the
  GCC Runtime Library Exception, pyinstaller-hooks-contrib Apache-or-GPLv2 (Apache taken).
- Status page, memory as a tree (user, 2026-12-06): a total line, then one line per process
  (WhisperWriter and its whisper-server child), each with a short proportion bar after the
  number. Same for GPU memory. Design agreed: stay in the status page's `ui table` (the rule
  for fact pages), child rows indented under their total, a third column with a `ui tiny
  progress` bar (PRIMARY) for the share — no tree accordion (Fomantic's `ui tree accordion`
  is for deep collapsible trees), no `├ └` text lines.
- Per-process GPU memory (user, 2026-12-06). Windows: the `\GPU Process Memory(pid_<N>_*)\
  Dedicated Usage` performance counters, which Task Manager reads; vendor-neutral (AMD too).
  Measured on Windows B (GTX 1650): whisper-server 1,170 MB (the model, 874 MB, plus
  buffers), WhisperWriter 8 MB, whole adapter 2,418 MB. NVML is not used on Windows (per-process
  values are often unavailable under WDDM). Linux: NVML / nvidia-smi per PID.
- "Last transcription" normalised per 30 s window (user, 2026-12-06): Whisper encodes every
  30 s window in full (a shorter recording is padded), so the time per window is comparable
  across recording lengths, engines and devices, while time / audio length is not (a 2 s clip
  costs one full window). Show e.g. 「1.8 s（錄音 7.5 s，1 個 30 秒視窗 → 每視窗 1.8 s）」.
