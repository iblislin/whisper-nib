# 0.2.0-rc.6 plan

Status: opened 2026-12-06 after rc.5 shipped. rc.6 collects fixes found after rc.5 and the
user's rc.5 test feedback; the final 0.2.0 is tagged only by the user.

## Items
1. **A manual app-only install must not lose the bundled model** (decided 2026-12-06).
   Today the full MSI installs its model under the install dir as a component, so a manual
   install of the app-only MSI over it (a major upgrade) removes the model; only the in-app
   updater copies it out first. Fix: the full MSIs (q8_0, f16) install the model into the
   per-user models directory (`src/models.py` models dir, where 「下載模型」 also saves) as a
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
5. (rc.5 test feedback goes here.)
