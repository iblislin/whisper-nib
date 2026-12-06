# 0.2.0-rc.8 plan

Status: confirmed by the user 2026-12-06 (relayed by the rc session for item 1; items 2 and 3
asked for in chat: OpenCC stall fix 「OK」, list settings 「Option 2」 = in rc.8, with
opencc_keep and the activation key chords added by the user). The final 0.2.0 is tagged only by
the user.

## Items
1. **Relicense to Apache-2.0** (done on main 67dc235): behavioural specs for `src/main.py`,
   `run.py`, `src/utils.py` (e20fa66); clean-room rewrites from those specs (3dd6117); the last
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

## Later (0.2.1): configuration import / export (see docs/rc7-plan.md)
