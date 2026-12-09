# 0.2.0-rc.4 plan

Status: list closed by the user 2026-12-05; awaiting the user's review of this grouping before
dispatch. Binding rules: `.claude/rules/ui-design.md`. Decisions and their reasons were made in
conversation; each item below states the decided behaviour.

## Waves (files per wave are disjoint, so a wave's tracks run in parallel)

### Wave 1 — three parallel tracks

**A. Components and theme** (`src/whisperwriter/semantic_qt/*` except `waveform.py`, `src/whisperwriter/ui/theme.py`,
`tools/make_theme_icons.py`)
- Fomantic custom scrollbar for `QScrollBar` (10 px; track rgba(0,0,0,.1) radius 0; thumb
  rgba(0,0,0,.25) radius 5 px; inactive .15; hover rgba(128,135,139,.8); 0.2 s fade).
- Tooltip fix: tooltip font = base font (QSS + `QToolTip.setFont`), no `<p>`/document margins,
  padding per Fomantic data-tooltip (.5em 1em), wrap width measured with the tooltip font, same
  result for plain and rich tooltips.
- Unit suffix: number inputs with a unit render as Fomantic `right labeled input` with a FILLED
  label; error state tints the label too.
- Chip-grid list editor (3 equal columns, base font, × delete, drag to reorder, Phosphor `plus`
  add button, count) for single-value lists; key-capture variant whose chips are keycaps and whose
  add action is 「錄製」; replacements stay the pair table.
- Progress component (Fomantic `ui progress`: rounded track, PRIMARY bar, percentage +
  「已下載 X / Y MB」, active sheen, success green, error red with reason).
- Themed modal dialog component (header, content, actions; primary action = primary button).
- Path field component (acceptance criterion, user 2026-12-05): **no typed paths** — read-only
  display of the chosen path (or 「預設（目前：…）」 when null), 「瀏覽…」 opens the NATIVE file/folder
  picker, 「清除」 resets to default; mirrors Fomantic's `ui action file input` (browsers never let a
  user type a file path either). A hand-edited config path is still validated at load (missing /
  not writable → warning, field shows the problem). Test: the control is not editable.
- Theme coverage test also walks the live widget tree of every window.
- HiDPI: replace every literal pixel size in widgets (`main_window.py`, `base_window.py`,
  `status_window.py`, `correction_popup.py`, `evalset/ui.py`, …) with rem tokens; icons rendered
  resolution-independently (SVG or 1×/2×) with the weight picked by physical size; a test that
  scans `src/` for `setFixed*(<number>` / `resize(<number>`; screenshot set at QT_SCALE_FACTOR 1.0,
  1.25, 1.5, 2.0 (fractional scales: check 1 px borders stay crisp, set the rounding policy if not).

**B. Correction popup** (`src/whisperwriter/ui/correction_popup.py`, new `src/whisperwriter/audio_player.py`, new
`src/whisperwriter/semantic_qt/waveform.py`)
- Playback via `sounddevice` + stdlib `wave` (no pw-play/aplay), background, play/pause toggle,
  stop on row change, visible error if the wav is missing.
- Player exposes the QMediaPlayer-like interface (play/pause/stop/setPosition, positionChanged,
  durationChanged).
- Waveform timeline (refined option B): the waveform is the scrubber (click/drag), played part
  PRIMARY, unplayed rgba(0,0,0,.25), thin playhead; circular primary play/pause button left,
  「0:03 / 0:12」 right; Ctrl+Space play/pause (bare Space types in the text box), ←/→ seek 1 s when
  the timeline has focus.
- Shortcut table (Fomantic very basic compact table, keycap labels): Enter, Shift+Enter, ↑/↓
  (verify they work; add if not), Ctrl+Space, Esc, and the open/close hotkey read from config.
- Fix the 10-row list layout to make room; Phosphor icons instead of ▶ / ✓.

**C. Assets and indicator** (`assets/**`, `src/whisperwriter/ui/rec_indicator.py`, logo generator under
`assets/logo/`)
- Phosphor weight rule: Thin ≥ 24 px, Regular ≤ 20 px, never Fill — re-render mic/pencil and any
  other icon.
- New logo: concept 3 (mic + pen nib), Thin line art for large sizes, simplified heavier artwork
  at 16/32 px in the `.ico`, all paths, © 2026 Iblis Lin, Apache-2.0 (notice in `assets/logo/`).
  **Source of truth = SVG** in `assets/logo/` (`logo.svg` large Thin artwork, `logo-small.svg`
  simplified 16/32 px artwork); a generator script renders `whispernib-logo.png` and a multi-size
  `whispernib-logo.ico` (16, 20, 24, 32, 48, 64, 128, 256 — small sizes from `logo-small.svg`). The app
  window/tray load the SVG where possible (HiDPI rule); PNG/ICO are generated artifacts.
- Recording indicator: Fomantic label look + Phosphor `record` (red, gentle pulse) "Recording",
  `circle-notch` spinning "Transcribing", `warning-circle` "Error"; theme tokens only.
  **Amended by the user 2026-12-05 (follow-up to track C):** colours only from the Fomantic
  palette (red `#db2828`, grey `#767676`, blue `#2185d0` — the current `#d32f2f` etc. are not
  Fomantic colours); border radius = Fomantic `@absoluteBorderRadius` 4 px (scaled); Recording
  keeps a plain red dot (drawn, not a glyph); **Transcribing shows our new logo** (logo-small at
  label size) instead of the spinner.

### Wave 2 — settings and config (after A)

**D.** (`src/whisperwriter/config_models.py`, `src/whisperwriter/ui/settings_window.py`, `src/whisperwriter/ui/settings_widgets.py`,
`src/whisperwriter/app_paths.py`, Win+Q code in `src/whisperwriter/main.py`)
- Explicit English `title` per field (API, URL, GPU, VAD, OpenCC, CJK–Latin, NST, Flash
  attention); test that acronyms are uppercase; fix the hotwords description (only OpenAI's
  endpoint ignores hotwords).
- Sample rate removed from the UI, always 16000 Hz, old key still loads, log once if different.
- `platforms` / `requires` metadata evaluated against an injected `Environment` (platform mismatch
  → hidden, unmet condition → grey); input_backend hidden on Windows; sweep other OS-specific
  settings; tests with a fake win32 environment on Linux.
- Recordings folder + log folder settings (path + native picker + 「開啟資料夾」; null shows the
  resolved default; env var > config > default with a note when the env overrides; old clips not
  moved; log folder after restart).
- Load-time hotkey conflict: warn and keep the user's values (no silent reset to defaults).
- Hidden-section errors do not block Save (rc.3 behaviour, keep).
- Activation keys use the key-capture chip editor; correction-popup hotkey stays single.
- 「讓 Win+<letter> 可以使用」 moves from the tray into Settings → Correction popup: message with the
  active hotkey and why, button shown only when the configured Win+letter is not registered,
  inline explanation, themed modal, live re-register, Windows-only, optional 「還原」; tray item
  removed, texts updated.

### Wave 3 — one window (after D)

**E.** (`src/whisperwriter/main.py`, `src/ui/main_window.py`, `src/whisperwriter/ui/settings_window.py`, `src/whisperwriter/update_ui.py`,
CI notices step)
- Merge the main window into the settings window: status header 「● 正在監聽：<hotkeys>」 + pause/
  resume toggle; Start removed — the key listener starts at launch (fixes key capture before
  Start); close → tray; first run opens the window, later launches start in the tray with one
  notice.
- 「關於」: version, channel, commit, build date, model variant, API/local mode, Qt version, 「複製
  版本資訊」, 「檢查更新」; licence: GPL-3.0 program + Apache-2.0 own modules + no-warranty + source
  (release src.zip) + "modified from Sav Bell's WhisperWriter" + third-party list generated in CI
  (THIRD_PARTY_NOTICES; verify the Breeze model licence, never assume) with full texts bundled.
- Updater: progress component, themed modals; replace raw `QMessageBox` call sites.
- **Diagnostics section** (user 2026-12-05), next to 「關於」: the effective value and its SOURCE
  for every setting that has env/config/default precedence (env var > config > default — e.g.
  recordings folder via `WHISPER_RECORDINGS_DIR`); an ALLOW-LIST of environment variables the app
  reads (`WHISPER_RECORDINGS_DIR`, `OPENAI_API_KEY`, `APPDATA`, `LOCALAPPDATA`, `LANG`/`LANGUAGE`/
  `LC_*`, `QT_*` scale/platform, CUDA/Vulkan selection, …) — secret-like ones shown only as
  「已設定（長度 N）」/「未設定」, never the value, and never a dump of the whole environment;
  resolved paths (config file, logs, recordings, bundle); the injected `Environment` (platform,
  GPU/backend detection, audio devices, key-listener backend, registered hotkeys); 「複製診斷資訊」
  (same redaction) and 「開啟 log 資料夾」. Test: a sentinel secret in the environment never
  appears in the rendered page or the copied text.

### Wave 4 — i18n (last: touches every string)

**F.** English source strings + `zh_TW` translation (`tr()`, `pyside6-lupdate` → `.ts` →
`lrelease` → `.qm`, `qtbase_zh_TW.qm`); `%n` plurals; `ui_language` (auto / zh_TW / en); detection
via `QLocale.system().uiLanguages()`, any `zh-Hant-*` → zh_TW, Simplified → English; tests: no
unfinished `.ts` entries, no untranslated literals; MSI bundles `.qm`.

## Queued for rc.5 (decide after rc.4 is tested)

- **Correction window discoverability** (colleagues' feedback via the user, 2026-12-05: Win+Q's
  popup is easy to miss). Embed the correction view in the merged main window (its own section /
  tab, e.g. 「修正最近的口述」) and add a button there that opens the floating popup; Win+Q keeps
  opening the floating popup. Both are the SAME component (extract a `CorrectionPanel` from
  `correction_popup.py`; the popup becomes a thin frameless host) over one shared history/label
  state, so an edit or label in one shows in the other at once. Still 0.2.0 (not yet released) →
  rc.5 rather than a patch release.

## Release

Full suite + screenshots per wave; one Windows CI dispatch at the end, then tag
`win-v0.2.0-rc.4` (beta channel). User tests on Windows A: playback sound, waveform, key capture,
sound device names, OpenCC keep chips, merged window, logo, i18n.
