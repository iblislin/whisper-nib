# 0.2.0-rc.7 plan

Status: confirmed by the user 2026-12-06 (relayed by the rc session: implement item 1, tag
win-v0.2.0-rc.7 as a pre-release; no on-device test this round; the 85 % dimmer stays).
The final 0.2.0 is tagged only by the user.

## Items
1. **Versioned configuration schema with chained upgrades** (decided 2026-12-06).
   - The config file carries a top-level `schema_version` (int). Version 1 = the shape the
     0.2.0 release writes before this item; a file without the key is version 1. The current
     version is a constant in `src/whisperwriter/config_models.py`.
   - Upgrades are ONE function per step, registered in order: `upgrade_1_to_2(config, ask)`,
     `upgrade_2_to_3(config, ask)`, … Loading a file of version N runs every step from N to
     the latest in sequence (a version-1 file opened by a version-4 program runs 1→2, 2→3,
     3→4). Each step is pure on the dict apart from `ask`, has its own tests, and is never
     edited once released (a later fix is a new step). Today's implicit migrations in
     `migrate_stored` (rc.5 status window, rc.6 `use_gpu` → `device`, …) become the first
     steps.
   - A step that needs the user's choice calls `ask(question)` — a small declarative
     question (id, title, explanation, options, default). The settings window collects all
     questions of a chain and shows them in ONE themed modal before applying (Fomantic modal,
     one row per question, a button group per choice, the recommended option preselected);
     a step that needs no answer runs silently. Headless / tray-only start: the defaults are
     taken and a notice says the choices can be reviewed in the settings window. Answers are
     not asked again (the upgraded file is saved with the new version).
   - A file whose version is NEWER than the program: load what is understood, never
     overwrite the file, say so in a notice and on the 診斷 page.
   - Every field carries a portability class in its `ui(...)` metadata: `portable` (ordinary
     preferences), `machine` (folders, model paths, sound device, input backend, anything
     tied to this computer), `secret` (API key — never exported, never logged). A test fails
     for a field without one.
   - Backup: before an upgrade rewrites the file, keep a copy `config.yaml.v<N>.bak`.
2. (more items to come)

## Later (0.2.1): configuration import / export
Export writes only `portable` fields plus `schema_version`; import runs the same upgrade chain
(with its questions), then lists every change against the current settings for confirmation;
`machine` fields are kept from the current computer, `secret` fields are never read from an
imported file.
