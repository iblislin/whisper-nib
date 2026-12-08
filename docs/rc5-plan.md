# 0.2.0-rc.5 plan

Status: list closed by the user 2026-12-06 (feedback while testing rc.4). Binding rules:
`.claude/rules/ui-design.md`. Every item below is decided; implement, do not redesign.

## Audits first (they find work for the rest)
1. **Rule-conformance test**: walk every settings field under fake win32 AND linux
   `Environment`s; assert widget kind per the rules table using the EFFECTIVE (platform /
   requires-filtered) option count (bool → toggle, < 4 → button group, ≥ 4 → dropdown, unit →
   labeled input, path → PathField, lists → chips), font = base size, tokens only. Fix every hit.
2. **Semantic gap inventory** `docs/semantic-gap.md`: every UI element (live widget-tree walk
   per window/state + source scan) → Fomantic component/variation → status (verified by the
   fomantic-qt harness / approximately styled / plain Qt) incl. hover/active/focus/disabled/
   loading states. Fix the plain-Qt and missing-state items found in the app.
3. **Live-apply audit**: per-field metadata `apply: live | reload_backend | restart` in the
   pydantic models (a test fails if a field lacks it; `live` fields get a no-restart test);
   save handler dispatches by it; restart-only fields show 「需要重新啟動」.

## Main window
4. Bottom action bar: Fomantic `ui buttons`, right-aligned 「套用」 (grey, stays open) +
   「確定」 (PRIMARY, Enter default, closes); 「還原成已儲存的設定」 basic button on the left; no
   Cancel (title-bar X). After Apply/OK with a changed `restart` field: Message + 「立即重新啟動」.
   X after Apply: applied changes stay; only edits after the last Apply are dirty → modal
   「有尚未套用的修改」: 套用並關閉 (primary) / 放棄修改 / 繼續編輯.
5. **Embedded correction view**: extract `CorrectionPanel` from `correction_popup.py`; embed it
   as a section of the main window with a button opening the floating popup; Win+Q still opens
   the popup; one shared history/label/draft state (live sync).
6. Diagnostics as a Fomantic `ui compact celled striped selectable table` (名稱 | 值 | 來源),
   wrapped values, no sideways scroll.

## Settings
7. Post processing order: input_method FIRST (button group where ≤ 3 effective options) →
   dividing-header section 「文字調整」 (all boolean toggles) → replacements → dividing-header
   section 「OpenCC 繁簡轉換」 (opencc_keep, then opencc_config). Generic `section` metadata on
   model fields renders `ui dividing header`s.
8. recording_mode as a button group (4 options allowed when labels fit one row at the minimum
   width in both languages; else dropdown — update the rules table) + a one-line description of
   the selected mode under it.
9. Replacements pair table at the base font (test the font size).
10. Status: delete the upstream StatusWindow (`src/ui/status_window.py`, its wiring) and
    `hide_status_window` + `recording_indicator`; new bool `status_indicator` (default True,
    label 「顯示狀態視窗」 / "Show status window", tooltip: the floating label shows 錄音中／轉寫中／
    錯誤; the tray icon changes either way); load-time migration: explicit old
    recording_indicator wins, else not hide_status_window, else default; old keys dropped.
11. Updates tab: version + channel, 「檢查更新」 with result Message, 「下載並更新」 → the existing
    Progress-in-Modal flow; 關於's button jumps here; tray item kept.

## Recording
12. Continuous mode without gaps: record the next segment while the previous one is
    transcribed (producer/consumer; no speech lost). Cross-segment context (previous text as
    prompt) behind a setting — **default ON** (user, 2026-12-06: continuous mode should read
    like one press_to_toggle / hold_to_record take).

## Logo
13. Render mocks (no app change until the user picks): Thin glyph enlarged in the square for
    all ICO sizes ≥ 24 px (16/20 heavier), and the engraved (letterpress) Thin glyph on
    (a) #e8e8e8 grey and (b) a pale Fomantic palette colour, at 16/24/32/48/256 on light and
    dark taskbars → `scratchpad/rc5-logo/`; apply only the variant the user chooses.
    **Chosen 2026-12-06 (issue #3): C2-high** — surface #DFF0FF, floor #4A8CC8, inner shadow
    #24598C, white highlight; carved-in lit from above (highlight = mask shifted down by
    d = stroke/2, under the floor; inner shadow = mask AND NOT mask-shifted-down); Thin ≥ 24 px,
    16/20 px flat floor colour on Regular. Apply to the app logo, the .ico (every size) and the
    window/tray idle icon. Mock renderer: `scratchpad/rc5-logo-c2/`.

## Licence (issue #2)
14. Rewrite clean-room where rc.5 already rewrites the code (status_window.py removal; main.py
    and settings_window.py parts touched); update docs/provenance.md and tick issue #2.

## Added 2026-12-06 (user, after the list closed)
15. **Tray menu icons**: Phosphor Regular (menu size ≤ 20 px) on every tray menu item —
    開啟視窗 → gear-six, 修正 → pencil-simple, 開啟記錄資料夾 → folder-open, 檢查更新 →
    arrows-clockwise, 下載並更新 → download-simple, 結束 → power. Add the missing SVGs (Regular
    and Thin) to `assets/phosphor/`, licence unchanged.
16. **Vertical tabs with icons**: the main window's tabs become a Fomantic `ui vertical tabular
    menu` on the left, each item an icon + text, so long English titles and more tabs fit.
    Mock: issue #4. Decided 2026-12-06: compact item padding (≈40 px per item, so 8 fit at the
    420 px minimum height) AND the left column scrolls (Qt default scrollbar) once items no
    longer fit. Icons: 模型 cpu, 錄音 microphone, 後處理 magic-wand, 修正視窗 pencil-simple,
    其他 dots-three-circle, 更新 arrows-clockwise, 關於 info, 診斷 stethoscope (Phosphor core
    2.1.1; weight by physical size).
17. Translation: hotwords label 熱詞 → 「自訂詞彙（hotwords）」. Scrolling keeps the Qt default
    (no smooth-scroll animation; Fomantic defines none) — record in `.claude/rules/ui-design.md`.

18. **Duration scale** for WhisperWriter's OWN animations (ones Fomantic does not define):
    `DURATION_FAST_MS = 300`, `DURATION_BASE_MS = 600`, `DURATION_SLOW_MS = 1200`,
    `DURATION_EXTRA_SLOW_MS = 2400` in `src/whisperwriter/semantic_qt/tokens.py`; the recording pulse uses
    EXTRA_SLOW (2400 ms per breath, was 1600 — the user found it too fast). Values copied from
    Fomantic components (toggle 300, popup 200, modal 500 …) stay as they are (one-to-one).
    Record the scale in `.claude/rules/ui-design.md` and `docs/ui-theme.md`.

19. **README + CHANGELOG rewrite** (decided 2026-12-06), clean-room (write from the current
    app and docs, never from the old text; the writer does not read the old README /
    CHANGELOG bodies): `README.md` in zh-TW for colleagues installing the MSI (what it is,
    install, first run, recording modes, local vs API mode, updates/channels, correction popup,
    privacy of recordings, troubleshooting, licence and upstream credit with a link), plus a
    shorter `README.en.md` kept in step. `CHANGELOG.md` becomes this fork's own history from
    0.1.x (from the release notes of each `win-v*` release), with one line linking upstream
    for its earlier history. Both Apache-2.0; tick them off in `docs/provenance.md` / issue #2.
    Screenshots from the rc.5 UI, taken after the UI items land.

20. **No pause** (decided 2026-12-06): remove the main window's 暫停／繼續 button and the whole
    pause state — `pauseToggled` / `set_paused` / `self.paused` in `src/whisperwriter/main.py`, the
    activation guard that ignores keys while paused, the `paused` tray tooltip state, the
    button's icons and strings, and their tests. Once started, the app always listens for the
    activation key; to stop listening the user exits the program (tray 結束). The header keeps
    「正在監聽：<key>」.

21. **Status page + resource usage** (decided 2026-12-06): the vertical tab column (item 16)
    gets two groups — a STATUS group first, then a `ui dividing header` 「設定」 over the
    settings tabs, then 關於 / 診斷. The status group's first page 「狀態」 holds what is not a
    setting: listening key (moved out of the window header), backend + model, GPU or CPU, live
    memory of THIS program (the app process plus its whisper-server child, summed), and the last
    transcription's duration. Refresh every 2 s while the page is visible only.
    - RAM: `psutil` (BSD-3) — add to requirements and the Windows spec; resident/private bytes
      of the app pid + children.
    - GPU, Windows: PDH counters `\GPU Process Memory(pid_<pid>_*)\Dedicated Usage` and
      `\Shared Usage`, summed over the app pid and its children, added with
      `PdhAddEnglishCounterW` (the OS may be localized). Measured on Windows A (zh-TW, RX 570)
      2026-12-06: the English path resolves there, 31 instances; a process using no GPU has no
      instance (show 「未使用 GPU」). A ctypes PDH probe (`PdhAddEnglishCounterW` +
      `PdhGetFormattedCounterArrayW`, wildcard instance, sum per `pid_<n>_` prefix) ran there
      under Python 3.11.9: 26 pids, top 509 MB dedicated; open + one collect took 327 ms, so
      keep the query open across refreshes and run it off the GUI thread. Reference probe:
      `scratchpad/pdh_probe.py` of the 2026-12-06 session (copy it into the brief).
    - GPU, Linux NVIDIA: NVML per-process used memory (`nvidia-ml-py`, BSD-3), optional import;
      absent → show 「無法取得」 with the reason.
    - Show dedicated and shared separately (an iGPU uses shared memory).
    CI (windows-2022 runner, no real GPU): extend the frozen app's `selftest` with a resource
    check, run in the existing smoke steps — RAM of the app pid + the bundled whisper-server
    child is > 0 and the child is counted; the PDH query opens and collects without error
    (print the instance count; a runner with no WDDM GPU may report 0, which must render as
    「未使用 GPU」, not an error). Real GPU numbers remain a manual check on a real machine.
    The 0.2.1 contribution heatmap + word cloud will be a second page 「統計」 in the same status
    group.

22. **App-only MSI + in-app model download** (decided 2026-12-06). The models already live in
    their own release `models-r32` (q8_0 833 MB, f16 1549 MB, silero VAD, SHA256SUMS.txt).
    - Release assets per version: an **app-only MSI** (no ggml model; the silero VAD file is
      small and stays bundled) and a **full q8_0 MSI** (as today). The f16 MSI is dropped; f16
      is downloadable from inside the app. The in-app updater always fetches the app-only MSI.
    - Models directory outside the install dir, per user (e.g. `%LOCALAPPDATA%\WhisperWriter\
      models`; Linux under the app's data dir). Model resolution order: the configured path →
      the models directory → the model bundled by the full MSI.
    - **No model is a normal state, never a start-up failure**: the whisper.cpp backend is not
      started; the 「狀態」 page shows 「尚未下載模型」 with a 「下載模型」 button; an activation
      shows a notice (「請先下載模型，或在設定改用 API 模式」) instead of recording; API mode works
      without any model. The frozen app's `selftest` gets a no-model case that must pass.
    - 「下載模型」: lists the models of the models release through the GitHub API with the same
      read-only update token as the updater (`src/whisperwriter/updater.py`; never log or show it), with size
      and a short description (q8_0 recommended; f16 more accurate, larger); downloads in the
      existing Progress-in-Modal with cancel, to a temp file, verifies SHA-256 against the
      release's SHA256SUMS.txt, then renames atomically; a failed or cancelled download leaves
      no partial model. After success the backend starts without a restart (the item 3
      reload path).
    - Upgrade from a full install: before the updater runs the app-only MSI, if the model in use
      is the bundled one, copy it into the models directory first (local copy), so the upgrade
      never leaves the user without a model.
    - CI: build and smoke both MSIs; install the app-only MSI on the runner and run its selftest
      no-model case; the full MSI keeps today's smokes. SHA256SUMS.txt covers every asset.
    - The models release name and asset list come from one constant shared by CI and the app.
    - **f16 transition (decided 2026-12-06)**: rc.4-and-earlier updaters only look for an MSI of
      their own variant, so every 0.2.0 release (rc.5 … the final 0.2.0) still publishes a full
      **f16 MSI** next to the full q8_0 and the app-only MSI. An f16 install thus updates to an
      0.2.0 f16 MSI, whose (new) updater fetches the app-only MSI from then on, preserving the
      bundled f16 model first. From 0.2.1 the f16 MSI is no longer built; the workflow stops it
      by version, not by hand, and a test pins that rule.

23. **Engine-reload overlay** (decided 2026-12-06): the reload already runs off the GUI thread
    (W3); while it runs, the main window's content area gets a Fomantic `ui active inverted
    dimmer` with a `ui text loader` (spinner, Fomantic loader timing) reading 「正在重新載入
    引擎…」 plus elapsed seconds and, when known, 「上次約 N 秒」 (the previous load's duration,
    remembered per model path). No percentage: neither whisper-server nor faster-whisper reports
    load progress. The left tab column stays usable; the bottom action bar is disabled while
    the overlay is up. Same overlay for the first model load after a model download (item 22).
    Generic `Dimmer` + `Loader` components go in `src/whisperwriter/semantic_qt/`.

24. **Live waveform in the REC label** (decided 2026-12-06): while recording, the floating
    label shows a scrolling waveform of the last ~3 s on the SAME line, after the REC text; the
    label's total height does not change, but the waveform may use the label's full inner
    height (more than the text, which has generous margin); the label grows wider only. Peaks
    per 30 ms frame come from the recording thread (ResultThread and ContinuousRecorder) by a
    signal, throttled to ~30 updates/s; drawn with the shared `semantic_qt/waveform.py`
    rendering in the REC red. Shown only while recording; hidden while transcribing / idle.
    Must not cost the audio path (no work in the PortAudio callback beyond computing a peak).

25. **Correction history length is a setting** (decided 2026-12-06): today `MAX_ENTRIES = 100`
    and `TAIL_BYTES = 512 KiB` are constants in `src/whisperwriter/ui/correction_panel.py`. New int setting
    on the 修正視窗 settings tab (title "Entries in the list", zh-TW 「清單顯示筆數」; default
    100, 10–1000, step 10, `apply: live`); `read_recent` reads backwards from the end of
    index.tsv until it has that many parsed entries (no fixed byte window). Tooltip: this is
    how many recent dictations the correction list shows, separate from 「儲存錄音」 (how many
    WAV files are kept) — entries older than that show text only, without audio.

26. **Continuous sessions grouped in the correction list + session sidecar** (decided
    2026-12-06).
    - Data: `index.tsv` stays byte-compatible (name, seconds, text). New sidecar
      `recordings/sessions.tsv`, one line per segment of every continuous session (a reader
      treats a WAV absent from it as a single take): `wav name \t session id \t segment number (1-based) \t context` where
      session id = the session's start time (sortable, unique per machine) and context = the
      exact previous-segment text that was sent to the model (empty when none / setting off;
      tabs and newlines flattened like index.tsv). Written by the continuous recorder next to
      log_recording, in the same order. Labels stay per segment (per WAV) — no change to the
      label files. Labeling rule (add to the labeling docs): each segment's text matches only
      its own audio; a word cut at a boundary is fixed in each segment separately.
    - UI (correction list in the popup AND the embedded 修正 page, shared CorrectionState): rows
      of one session with ≥ 2 segments get a continuous thin PRIMARY line on their left and,
      before the first (newest-first order: the session's top row), a small header
      「連續錄音 HH:MM · N 段」 (English "Continuous HH:MM · N segments"). Single takes get no
      marking. Keyboard navigation (Alt+↑/↓, selection) is unchanged; the header is not
      selectable. Tokens only.
    - The training-set export tools (`tools/` — find with `rg -l index.tsv tools`) carry the
      session id, segment number and context through when present; nothing breaks when the
      sidecar is absent (older recordings).

## Release
Full suite + screenshots per item; tag `win-v0.2.0-rc.5` (pre-release, beta channel).
