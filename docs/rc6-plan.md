# 0.2.0-rc.6 plan

Status: confirmed by the user 2026-12-06 (items 1-15, in chat: 「確認 rc.6 清單，開始做」; items 16, 17 and 18 added and confirmed the same day).
Opened 2026-12-06 after rc.5 shipped; rc.6 collects fixes found after rc.5 and the user's
rc.5 test feedback; the final 0.2.0 is tagged only by the user.

## Items
1. **A manual app-only install must not lose the bundled model** (decided 2026-12-06).
   Today the full MSI installs its model under the install dir as a component, so a manual
   install of the app-only MSI over it (a major upgrade) removes the model; only the in-app
   updater copies it out first. Fix: the full MSIs (q8_0, f16) install the model into the
   per-user models directory (`src/whisperwriter/models.py` models dir, where 「下載模型」 also saves) as a
   **permanent** component that upgrades and uninstall leave in place; the bundled-model
   resolution falls back to it naturally. Keep reading a model left at the old install-dir
   path (rc.5 installs) until it is gone. CI: the "install the app-only MSI over the full one"
   smoke asserts the model file is still there and selected afterwards; an uninstall smoke
   asserts it remains (documented). README/README.en.md: uninstall leaves the model files
   (0.8–1.5 GB) in the models folder, to delete by hand like settings and recordings.
2. **Proposed — correction list font is the same in the popup and the 修正 page.** The user
   sees the history rows of the embedded page in a different size from the floating popup.
   Both use `CorrectionPanel`; an offscreen probe with an empty list measured 17 px / 13 pt and
   a 28 px row in both, so the difference is in how rows are drawn with real entries
   (`_RowDelegate`) or in screen scaling. Find it with screenshots of both views holding real
   entries, then make one place decide the font (the panel, from the theme base font) so the
   two cannot drift; add a test comparing the drawn row text size in both hosts.
3. **Proposed — REC → Transcribing transition is animated.** When the floating label turns
   from recording to transcribing, its width shrinks smoothly to the new width and its
   background (and border) colour fades from the REC red to the transcribing grey, both in
   parallel over `DURATION_FAST_MS` (300 ms) with an in-out easing; the text switches at once.
   The window mask follows every frame. On Wayland, where a client cannot animate its own
   geometry, it may jump to the final size; acceptable.
4. **Large logo on the 狀態 and 診斷 pages** (decided 2026-12-06): the C2-high engraved logo,
   centred at the top of both pages, 96 px logical (an em-based token, rendered from
   `assets/logo/logo.svg` with the same engraving as the .ico at that size and per device
   pixel ratio, never a scaled bitmap); the page content follows below it.
5. **Token counters for 初始提示詞 and 自訂詞彙（hotwords）** (decided 2026-12-06, moved up from
   0.2.1). Acceptance criteria:
   - Under each of the two fields: 「已用 N / 223 token，剩 M」 (English "N / 223 tokens used,
     M left"), updated live as the user edits, counted with the SAME tokenizer the active
     backend uses (the Whisper tokenizer of the configured model; read how
     `whisper-vocab.py` in the reading-dictated-zh-input skill and `src/whisperwriter/transcription.py`
     count, and reuse one counting function for app and tool).
   - The 223 cap is `max_length // 2 - 1` with `max_length = 448`; a test pins it.
   - Colour: normal below 80 % of the cap, Fomantic warning (orange) from 80 %, error (red)
     above the cap, each with the reason in words, never colour alone.
   - Over the cap the counter says which end is dropped: 初始提示詞 keeps its END, 自訂詞彙
     keeps its BEGINNING (put important words first).
   - A combined line: the two together, with the recommendation to stay within about 150
     tokens because the same 448-token window also holds the text the model writes.
   - API mode to api.openai.com: the hotwords counter says hotwords are not sent there (the
     field is not supported); other servers receive them.
   - Counting never blocks typing (debounced, off the GUI thread if slow); a missing
     tokenizer shows 「無法計算」 with the reason instead of a wrong number.
6. **whisper.cpp 運算裝置 becomes an enumeration** (decided 2026-12-06): replace the bool
   `model_options.whispercpp.use_gpu` with `device: Literal['gpu', 'cpu']` (title "Device",
   zh-TW 「運算裝置」, labels 「GPU」「CPU」, default `gpu`), rendered as a button group by the
   existing rules; `apply: reload_backend`; `cpu` passes `-ng` exactly as use_gpu=False did.
   Load-time migration: an explicit old `use_gpu` true → `gpu`, false → `cpu`; the old key is
   dropped on the next save. Every reference (the flash-attention `applies_when`, the
   threads description, the 狀態 page's device row, diagnostics, docs, README) follows.
   The faster-whisper `device` (auto | cuda | cpu) is unchanged. Leave room for a future
   `npu` option (Intel Core Ultra via OpenVINO) shown only when a usable NPU is detected —
   not implemented in rc.6.
7. **Exclamation to period picks the period by context** (decided 2026-12-06): a half-width
   `!` whose preceding non-space character is a CJK character (Han, kana, full-width
   punctuation) becomes `。`; after anything else (Latin, digits) it stays `.`; full-width `！`
   stays `。` as today. Other exclamation forms (﹗ ︕ ‼) are deliberately NOT changed. Tests:
   「好!」→「好。」, `ok!`→`ok.`, 「OK!」→「OK.」, 「測試 !」→「測試 。」→ then cjk spacing rules as
   today; the setting's description says so.
8. **Replacements table: 「寬鬆比對」 without the `~`** (decided 2026-12-06): the `~` prefix is
   the stored DSL's internal syntax and is hidden from the user. The table's column header and
   the per-row toggle read 「寬鬆比對」 (English "Loose match", was "Loose ~"); the setting's
   description explains loose matching in words (case ignored, a space may be missing or
   doubled, Latin letters and digits only) with no `~` example; the validation messages say
   「寬鬆比對只能用於英數字的詞；中文請關掉「寬鬆比對」」. The one message that must name the
   character stays: a "Wrong" cell typed starting with `~` → 「「錯的」欄不能以 ~ 開頭；要寬鬆比對
   請打開「寬鬆比對」」. Stored format unchanged (the DSL keeps `~`); docs/replacements-dsl.md
   (developer doc) unchanged.
9. **「儲存錄音」 can be unlimited** (decided 2026-12-06): next to the number a toggle
   「不限」 (English "Unlimited"); on, the number field is disabled and the setting reads
   「保留全部」 ("Keep all"); nothing is ever pruned. Stored as `misc.save_recordings: -1`
   (`ge=-1`; 0 still keeps none, N > 0 keeps the latest N); existing values are unchanged.
   Generic: a `ui(unlimited=-1)` metadata renders the toggle for any int field that declares
   it (the settings window must not name the field). Description gains the disk estimate
   (about 32 KB per second of audio). Tests: -1 never prunes; the toggle round-trips; the
   conformance test still passes.
10. **Buttons lose the 2 px bottom edge — follow Fomantic** (decided 2026-12-06): the user saw
    瀏覽 and a disabled 清除 at different visible heights; the library draws a 2 px
    `border-bottom` (BUTTON_EDGE) that turns transparent when disabled, while Fomantic 2.9.4's
    `.ui.button` shadow has a 0 offset (no visible edge) and a disabled button only fades
    (opacity .45) at the same size. Remove the edge from every button variant and state
    (`semantic_qt/stylesheet.py`, `BUTTON_EDGE*` tokens, `docs/ui-theme.md`), keep the box size
    identical between enabled and disabled (a test compares the painted heights of an enabled
    and a disabled button), and change `.claude/rules/ui-design.md` "Buttons: Semantic button
    (borderless, darker bottom edge)" to "Fomantic button: no border, no bottom edge". Matches
    the harness-verified fomantic-qt button.
11. **Correction list plays a labelled clip from `labeled/` when the original is pruned**
    (decided 2026-12-06): `CorrectionPanel._load_audio` only looks at
    `<recordings>/<wav>`; a labelled clip whose top-level WAV was removed by the
    「儲存錄音」 cap still has its hard link in `<recordings>/labeled/<wav>`
    (`protect_labeled_wav`). Resolve the audio path as: top level, else `labeled/`, else the
    「找不到音檔」 message as today. Tests: top-level present → plays it; only `labeled/` → plays
    that; neither → the message; the waveform and playback follow the resolved file.
12. **「儲存錄音」 and 「錄音資料夾」 move to the correction tab** (decided 2026-12-06): in the
    settings window they show on the correction tab, renamed 「修正與錄音」 (English
    "Correction and recordings"), under a `ui dividing header` 「錄音保存」 ("Keeping
    recordings") placed right after the list-length setting (rc.5 item 25), so 「清單顯示筆數」
    and 「儲存錄音」 sit side by side. 「記錄資料夾」 stays in 其他. The config file keeps the keys
    where they are (`misc.save_recordings`, `misc.recordings_dir`): this is display placement
    only — a generic `ui(tab=...)` metadata (or equivalent) moves a field to another tab
    without the window naming it; config load/save, migrations and the conformance test are
    unaffected. The vertical tab item's label and the item 9 「不限」 toggle follow.
13. **「完成時提示音」 and 「顯示狀態視窗」 move to the 錄音 tab** (decided 2026-12-06): shown at the
    end of the 錄音 tab under a `ui dividing header` 「提示」 ("Feedback"); config keys stay
    `misc.noise_on_completion` / `misc.status_indicator` (display placement only, same
    mechanism as item 12). 其他 keeps print_to_terminal, log_dir and ui_language.
14. **The completion beep actually plays** (found 2026-12-06, user report from Windows): the
    beep uses the third-party `audioplayer`, which the Windows spec EXCLUDES
    (`packaging/windows/whisperwriter.spec` excludes list) and the Linux requirements omit,
    so `AudioPlayer` is None and every beep is skipped with only a console line; it also
    played with `block=True` on the GUI thread. Fix: play `beep.wav` through the app's own
    `src/whisperwriter/audio_player.py` (sounddevice, already used by the correction view) without
    blocking, resolving the file from the install/app assets dir (not a cwd-relative path);
    drop the `audioplayer` import and dependency. If no output device works, show it once as
    a notice instead of silently skipping. Tests with a fake output: the beep is played on
    completion when the setting is on, not when off, never blocks; the frozen-app selftest
    checks the sound file is found.
    **New sound — "3b hall"** (user listened on Windows A, 2026-12-06, chose 3b over the
    stronger echo 2b): replace the upstream `assets/beep.wav` (0.2 s flat 440 Hz, no envelope,
    clicks) with a chime generated by a committed, deterministic `tools/make_chime.py`
    (Apache-2.0), ported from the approved prototype `docs/rc6/chime-reference.py` (`hall(two)`):
    two notes G5 784 Hz then C6 1047 Hz 110 ms later, each a sine with the 2nd (0.25) and 3rd
    (0.08) harmonics, 4 ms attack, exponential decay 120 / 180 ms; then a hall tail — six
    feedback comb filters (29.7/37.1/41.1/43.7/50.3/57.1 ms, gains .88–.83) over 1.8 s, wet 0.6;
    normalised to −6 dBFS, 44.1 kHz 16-bit mono → `assets/chime.wav` (prototype output sha256
    starts 04a72c8640380d9a — the port must reproduce it byte for byte, a test checks). The
    setting stays ONE toggle (on / off); a 「試聽」 button (Phosphor `play`) after it plays the
    chime. Remove `beep.wav` and its spec/NOTICE entries.
15. **glab replacements become one loose rule** (decided 2026-12-06): in both templates
    (`config.zh-TW.yaml`, `config.zh-TW.windows.yaml` — same commit, twin rule) replace
    `GLAB=>glab, Glab=>glab, GLab=>glab, gLab=>glab` with `~glab=>glab` (and `GLAP=>glab` with
    `~glap=>glab`). The template comment says the plain forms were kept only because a loose
    `glab` would LOG a no-op glab->glab on every correct use; fix that at the source: the
    replacement engine (`src/whisperwriter/transcription.py` apply_replacements / the DSL module) skips a
    match whose text already equals the replacement — no substitution, no log line — with a
    test, and the comment is updated. Verify old-vs-new the way the 2026-12-02 DSL v2 change
    did (synthetic inputs; the only differences are other casings of glab). The user's live
    `src/config.yaml` is not in git: after rc.6 merges, offer to apply the same edit there.
16. **The model download dialog verifies what is already there** (added and confirmed by the
    user in chat 2026-12-06, after the list was confirmed): today an existing model only gets
    「（已下載）」 and an enabled 「重新下載」, judged by the file's presence. On opening the dialog,
    hash every local candidate (models dir and the full MSI's bundled model) with SHA-256 on a
    worker thread and compare with the release's SHA256SUMS.txt; cache the digest keyed by
    (path, size, mtime) so an unchanged file is not hashed again. Row states: verifying —
    a Fomantic loader in the row, button disabled; match — button disabled, 「已下載，已驗證」;
    mismatch — button enabled 「重新下載」 and a warning 「檔案與發布版本不符，建議重新下載」; absent
    — 「下載」 as today. Tests with small fake files and a fake listing: each state, the cache
    hit, hashing off the GUI thread.
17. **Continuous mode: the REC waveform stalls around segment cuts — reproduce, measure, fix**
    (user report from Windows A on rc.5, added and confirmed in chat 2026-12-06).
    - Reproduction harness (committed, `tools/` + a test module, offscreen): a synthetic
      speech-like signal (voiced bursts of harmonics that webrtcvad accepts, separated by
      pauses longer than `silence_duration`) is fed to the REAL ContinuousRecorder through a
      fake `sounddevice.InputStream` that calls the real callback every 30 ms in real time;
      a fake transcriber with configurable latency; the REAL main-window wiring with a fake
      input simulator whose `typewrite` costs the real per-character delay. Measured: (a)
      GUI event-loop stalls (a 16 ms QTimer's longest gap), (b) waveform repaint gaps, (c)
      audio-callback lateness (scheduled vs actual), (d) blocks lost (the feed's count vs
      the recorder's), (e) PortAudio-style overflow flags. Report the numbers before the fix.
    - Fix: typing (`on_transcription_complete` → `typewrite`) and any other per-result work
      moves off the GUI thread to a worker that preserves order; the GUI thread only updates
      the views. Re-measure: GUI stall < 50 ms and zero lost blocks under a 3 s transcriber
      and a 200-character result; tests pin both.
    - Overflow visibility: every input overflow / callback status is counted, written to the
      log file (not only the console), and shown on the 診斷 page; a test feeds one.
18. **Minor icon polish** (user, 2026-12-06, "if there is time"): (a) the model download dialog's
    per-row 「下載」 / 「重新下載」 buttons carry the Phosphor `download-simple` icon (Regular at
    ≤ 20 px physical, Thin above, per the weight rule) next to the text; (b) the dialog's bottom
    「關閉」 button is removed — the modal's own close (top-right ×, Escape) is the only way out,
    as Fomantic modals do; (c) the 錄音 tab's sound-device 「重新整理」 becomes an icon button
    (Phosphor `arrows-clockwise`) with the text as its tooltip and accessible name; (d) the 修正
    page's 「以浮動視窗開啟」 button gets the Phosphor `arrow-square-out` icon before its text
    (user's pick 2026-12-06).

## Release
Full suite + screenshots per item; tag `win-v0.2.0-rc.6` (pre-release, beta channel).
