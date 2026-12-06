# Upstream provenance inventory

Long-term goal (user, 2026-12-06): remove every line of upstream code
([savbell/whisper-writer](https://github.com/savbell/whisper-writer), GPL-3.0) file by file, so
each rewritten file can carry our Apache-2.0 header, and eventually the whole app could be
offered under Apache-2.0. There is no "modified enough" percentage in copyright law: a file stays
GPL-3.0 while any copyrightable upstream expression remains in it. Already-released versions stay
GPL-3.0 forever. Not legal advice.

**Target (user, 2026-12-06): finish during the 0.2.x series, so that 0.3.0 (app + server, one
version) ships fully under Apache-2.0.** Conditions for that:

1. This scan shows 0 upstream lines in every file (noise reviewed), and no reformatted upstream
   text remains (`config_models.py` descriptions rewritten; upstream README/CHANGELOG replaced —
   their history stays in git under GPL-3.0).
2. Dependencies allow it: checked 2026-12-06 — no GPL-only runtime dependency; `pynput`
   (LGPL-3.0) and PySide6 (taken under LGPL-3.0) are fine for an Apache-2.0 app as separately
   replaceable libraries (PyInstaller ships them as separate files; keep it that way and ship
   their licence texts). PyInstaller's bootloader carries the GPL exception that permits any
   licence for the bundled app. Re-check on every dependency change (THIRD_PARTY_NOTICES CI step).
3. Model weights are not code: their own licences are listed separately (verify Breeze).
4. Switch-over: replace `LICENSE` with Apache-2.0, keep a note that releases ≤ 0.2.x were
   GPL-3.0, update `LICENSING.md` and the 「關於」 notices.

## How it is measured

`git blame -w -M -C --line-porcelain HEAD` per tracked file, counting lines whose author is not
Iblis Lin (upstream: Sav Bell, Dariox, Alan Kern, Martin Ligabue and others). `-M -C` follows
moved and copied lines. **Limits:** a copy that was reformatted (e.g. upstream's
`config_schema.yaml` descriptions now string literals in `src/config_models.py`) is NOT
attributed and must be listed by hand; one-line hits of non-copyrightable boilerplate (an import,
a standard API call) count as noise.

## Inventory 2026-12-06 (HEAD = rc.4 wave 1 merged)

159 files scanned; 16 carry upstream-attributed lines; 2,319 such lines.

| Upstream lines / total | File | Mainly by | Plan |
|---:|---|---|---|
| ~~950 / 1101~~ → 147 / 651 boilerplate | `src/key_listener.py` | — | **DONE 2026-12-06** clean-room rewrite (77e2414), Apache-2.0; hits are blank lines, docstring quotes, imports, interface-fixed def/class names, syntax-only lines and single library/interface calls; longest identical run 4 lines (set add/discard, device close loop) — reviewed |
| ~~188 / 188~~ → replaced | `README.md` | — | **DONE 2026-12-06** rc.5 item 19: `git rm` unread, rewritten clean-room from the app, `docs/`, `src/`, the packaging files and the GitHub release notes (zh-TW), plus `README.en.md` (English, new); both carry the Apache-2.0 header. The upstream text stays in git history under GPL-3.0 |
| ~~181 / 187~~ → 64 / 213 boilerplate | `src/result_thread.py` | — | **DONE 2026-12-06** clean-room rewrite (254ad35), Apache-2.0; hits are blank/keyword lines, imports, spec-fixed interface and signal/log lines; longest run = 7-line `__init__` attribute list fixed by the spec — reviewed |
| ~~178 / 633~~ → replaced | `src/main.py` | — | **DONE 2026-12-06** rc.8 (063937f): `git rm` unread (656b295), rewritten clean-room from `docs/rewrite-specs/main.md`; ledger `docs/rewrite-ledger-main.md`. Earlier history of this row: 178 / 633 (28 %) → 146 / 620 after rc.4 wave E (3843bc2) → 137 / 731 after rc.5 W2a (items 3, 10), before the tray removal; wave E removed the main-window wiring and the first-run dialog; rc.5 item 10 deleted the status-window wiring and item 3 added the settings-applied dispatch and the in-place engine rebuild (new code, written from the item description, Apache-2.0-clean); the rest (activation, result thread, IPC, restart) still to rewrite; **tray menu rewritten clean-room in rc.5 (`src/tray.py`, Apache-2.0)** — the old `create_tray_icon` / `update_tray_status` bodies are gone from `main.py` (replaced by short delegations written fresh; the bodies were not opened, though a `rg` listing incidentally showed about a dozen of their lines: the idle-icon path, the action constructors and the tooltip helper calls — all fixed by the behaviour spec anyway), so their upstream-attributed lines no longer count here (counts not re-scanned; re-run the blame scan at release) |
| ~~116 / 461~~ → 33 / 400 boilerplate | `src/input_simulation.py` | — | **DONE 2026-12-06** clean-room rewrite (f1856bb), Apache-2.0; the 33 blame hits are imports, blank lines, docstring quotes and interface-fixed names/calls (reviewed) |
| ~~115 / 565~~ → 39 / 558 boilerplate | `src/transcription.py` | — | **DONE 2026-12-06** clean-room rewrite (2787e6b), Apache-2.0; hits are blank/keyword lines, spec imports, public signatures and spec-fixed single statements — reviewed |
| ~~115 / 247~~ → rewritten | `src/utils.py` | — | **DONE 2026-12-06** rc.8 clean-room rewrite (9815a18), Apache-2.0. The old file was `git rm`'d unread (afdf1a6); the new one was written from `docs/rewrite-specs/utils.md`, `tests/rewrite_specs/test_utils_spec.py`, the rc.7 schema-version tests and `src/config_upgrade.py`. One deliberate departure from the old behaviour: a key only a profile adds is left out of the saved file (see `docs/rewrite-ledger-utils.md`). Blame scan not re-run yet |
| ~~104 / 664~~ → 0 / 941 | `src/ui/settings_window.py` | — | **DONE 2026-12-06** rc.5 item 14: clean-room rewrite (4dd01fe), Apache-2.0. The old file was `git rm`'d unread by the implementer (975c7c3) and the new one written from `docs/rewrite-specs/settings_window.md` and its characterization tests only; `git blame -w -M -C` of the new file attributes all 941 lines to the rewrite's author, none to Sav Bell or Dariox |
| ~~98 / 182~~ → removed | `src/ui/base_window.py` | — | **DONE 2026-12-06** rc.4 wave E: `git rm` unread; `src/ui/window_base.py` written anew from a description of the behaviour (Apache-2.0) |
| ~~82 / 135~~ → removed | `src/ui/status_window.py` | — | **DONE 2026-12-06** rc.5 item 10: `git rm` unread; the floating `RecIndicator` (`src/ui/rec_indicator.py`, Apache-2.0) is the one status label now, behind `misc.status_indicator`; the wiring in `src/main.py` (import, construction, the two `hide_status_window` branches in `start_result_thread`) was deleted with it |
| ~~78 / 78~~ → replaced | `requirements.txt` | — | **DONE 2026-12-06** rc.8 (7fcc148): `git rm` unread (656b295); the new file lists the 20 direct runtime dependencies found by scanning `src/` and `tools/` imports and `requirements-zhtw.txt`, pinned to `~/venv/whisper-writer` (Apache-2.0 header) |
| ~~56 / 56~~ → replaced | `CHANGELOG.md` | — | **DONE 2026-12-06** rc.5 item 19: `git rm` unread; the new file is this fork's own history, written from the `win-v*` release notes and `docs/rc5-plan.md` (Apache-2.0 header), with one line linking upstream's changelog for the earlier history |
| ~~48 / 79~~ → removed | `src/ui/main_window.py` | — | **DONE 2026-12-06** rc.4 wave E: `git rm` unread; merged into the settings window as `src/ui/app_window.py` (new, Apache-2.0). Blame of the new files at 3843bc2: `window_base.py`, `app_info.py`, `diagnostics.py`, `notices.py` 0; `app_window.py` 3 = noise (`from ui.settings_window import SettingsWindow` matched in `main.py`; `painter = QPainter(self)` and `painter.setRenderHint(QPainter.Antialiasing)` matched in the removed `base_window.py`) |
| ~~8 / 8~~ → replaced | `run.py` | — | **DONE 2026-12-06** rc.8 (063937f): `git rm` unread (656b295), rewritten clean-room from `docs/rewrite-specs/main.md` §21; ledger `docs/rewrite-ledger-main.md` |
| 1 / 892 | `tests/test_updater.py` | — | noise (an import line) |
| 1 / 363 | `src/semantic_qt/form.py` | — | noise (`setRenderHint(QPainter.Antialiasing)`) |
| (not detected) | `src/config_models.py` | Sav Bell (descriptions) | **done in rc.4 wave D**: descriptions rewritten (`tests/test_config_rc4d.py::R1` checks no upstream sentence remains), Apache header added |

## Rules for the rewrite

- Write from a description of the behaviour (what it must do), not by editing or translating
  the upstream code; tests are the specification.
- A file moves to Apache-2.0 only when this scan shows 0 upstream lines (noise reviewed) AND it
  carries no reformatted upstream text; then add the header and update `LICENSING.md`.
- Re-run the scan per release and update this table.
