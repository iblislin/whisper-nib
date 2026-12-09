# Upstream provenance inventory

> Paths in this record are the ones the files had at the time and are kept as written, since
> the record states which paths were or were not examined. Since #18 (2026-12-08) the modules
> live in the package `src/whisperwriter/` (`src/X.py` is now `src/whisperwriter/X.py`).

Long-term goal (user, 2026-12-06): remove every line of upstream code
([savbell/whisper-writer](https://github.com/savbell/whisper-writer), GPL-3.0) file by file, so
each rewritten file can carry our Apache-2.0 header, and eventually the whole app could be
offered under Apache-2.0. There is no "modified enough" percentage in copyright law: a file stays
GPL-3.0 while any copyrightable upstream expression remains in it. Already-released versions stay
GPL-3.0 forever. Not legal advice.

**Target (user, 2026-12-06): finish during the 0.2.x series, so that 0.3.0 (app + server, one
version) ships fully under Apache-2.0.** Brought forward: the switch happened in 0.2.0-rc.8, see
"Status" below. Conditions that were set for it:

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

## Status: relicensed to Apache-2.0 in 0.2.0-rc.8

Decision (user, 2026-12-06): once the blame scan shows no upstream code left, the programme is
Apache-2.0. rc.8 got there: `LICENSE` is the Apache-2.0 text, `NOTICE` credits the upstream
project in our words, `LICENSING.md`, the READMEs and the About page say so, and the MSI ships
the Apache-2.0 text instead of the GPL text as the programme's licence (the GPL-3.0 text still
ships as `licenses\GPL-3.0.txt`, because the LGPL-3.0 notices of PySide6 and pynput incorporate
it). **Releases up to and including 0.2.0-rc.7 stay GPL-3.0, and so does the git history.** The
conditions above are met as follows: (1) the scan below, with its noise classified; (2) the
dependency check above, unchanged; (3) unchanged; (4) done. Not legal advice.

What rc.8 stage 4 removed or rewrote last: the three upstream demo GIFs (unreferenced,
`git rm`), `tests/fixtures/config_schema_rc3.yaml` (replaced by `config_rc3_settings.json`,
plain data without prose, and `upstream_sentence_digests.txt`, SHA-256 digests of the normalised
upstream description sentences, so `tests/test_config_rc4d.py` R1 still proves no upstream
sentence is reused without storing any), the stock-template `.gitignore` (29 lines of our own),
the GPL `LICENSE`, and the merge helpers of `tests/test_windows_default_config.py` (rewritten
from what they must do; `packaging/windows/whisperwriter.spec` is ours all along). Both files
and `server/` and `docs/rc6/chime-reference.py` now carry the header, and
`tests/test_licensing.py` fails for any untagged source file.

### Final scan (rc.8, `python3 -I blame_scan.py <repo>` at `a7a16d2`)

```
files with upstream-attributed lines: 14; lines: 375
   147 / 651    src/key_listener.py  {'Dariox': 135, 'Sav Bell': 12}
    84 / 502    src/result_thread.py  {'Sav Bell': 63, 'Dariox': 21}
    50 / 160    README.md  {'Sav Bell': 50}
    36 / 684    src/transcription.py  {'Sav Bell': 20, 'Dariox': 16}
    33 / 417    src/input_simulation.py  {'Dariox': 33}
     9 / 202    LICENSE  {'Sav Bell': 9}
     5 / 29     .gitignore  {'Sav Bell': 5}
     2 / 333    src/ui/status_page.py  {'Sav Bell': 2}
     2 / 77     assets/whispernib-logo.png  {'Sav Bell': 2}
     2 / 5      assets/pencil.png  {'Sav Bell': 2}
     2 / 3      assets/microphone.png  {'Sav Bell': 2}
     1 / 1016   tests/test_updater.py  {'Sav Bell': 1}
     1 / 500    src/semantic_qt/form.py  {'Sav Bell': 1}
     1 / 131    src/semantic_qt/toggle.py  {'Sav Bell': 1}
```

Every remaining hit, reviewed line by line with `git blame -w -M -C --line-porcelain` (all hits
listed, not only the first 12 per file). None is copyrightable expression: they are blank lines,
imports, and statements or names that a library, the Qt API or this application's own interface
fixes.

| File | Hits | What they are |
|---|---:|---|
| `src/key_listener.py` | 147 | 53 blank lines; `from abc import ABC, abstractmethod`, `from utils import ConfigManager`; docstring quote lines; `class KeyChord`, `class InputBackend(ABC)`, `class KeyListener`, `class EvdevBackend(InputBackend)`, `class PynputBackend(InputBackend)` and the abstract `start` / `stop` / `on_input_event` signatures (interface names the rest of the app calls); `try` / `except ImportError: return False`, `return`, `else:` lines; single statements such as `self.keyboard = None`, `self.thread = threading.Thread(target=self._listen_loop)`, `self.pressed_keys.add(key)` / `.discard(key)`, `device.close()`, `from pynput import keyboard, mouse`. Longest run of consecutive hits: 4 non-blank lines (`pressed_keys.add` … `return self.is_active()`; the `for device in self.devices: try: device.close() except Exception:` loop) |
| `src/result_thread.py` | 84 | 20 blank lines; imports (`time`, `traceback`, `numpy`, `sounddevice`, `webrtcvad`, `ConfigManager`); `class ResultThread(QThread)` and the `stop_recording` / `stop` / `run` names; the `statusSignal.emit('idle' / 'recording' / 'transcribing' / 'error')` and `ConfigManager.console_print('Recording...')` lines (the signal protocol `main.py` and the tests rely on); `return`, `continue`, `break`, `finally:`; `with sd.InputStream(samplerate=…, channels=1, dtype='int16',` (the library call). Longest run: the 7-line `__init__` head (`def __init__(self, local_model=None)`, `super().__init__()` and five attribute assignments), four of the five attribute names (`local_model`, `is_recording`, `is_running`, `sample_rate`) are read by `main.py` or the tests, the fifth is `self.mutex = QMutex()`, a Qt call. This is the longest run in the repository; it is a list of fixed names, but it is the first place to rewrite if a stricter margin is ever wanted |
| `README.md` | 50 | all blank lines |
| `src/transcription.py` | 36 | 13 blank lines; imports (`io`, `os`, `numpy`, `soundfile`, `openai.OpenAI`, `ConfigManager`); docstring quotes; `def post_process_transcription(transcription)` (name fixed by callers); `ConfigManager.get_config_section('model_options')` (×3) and `get_config_value('model_options', 'use_api')`; `from faster_whisper import WhisperModel`; `client.audio.transcriptions.create(`; `if audio_data is None: return ''` |
| `src/input_simulation.py` | 33 | 9 blank lines; imports (`os`, `signal`, `time`, `ConfigManager`); docstring quotes; `def run_command_or_exit_on_failure(command)`, `class InputSimulator`, `def cleanup(self)`; `subprocess.run(command, check=True)`; `self.keyboard = PynputController()`; `for char in text: self.keyboard.press(char); self.keyboard.release(char)`; `os.kill(self.dotool_process.pid, signal.SIGINT)` |
| `LICENSE` | 9 | blank lines and the heading `END OF TERMS AND CONDITIONS`, which both the GPL-3.0 and the Apache-2.0 text carry (the file is the unmodified Apache-2.0 text, sha256 checked by the test) |
| `.gitignore` | 5 | the patterns `__pycache__/`, `*.py[cod]`, `.pytest_cache/`, `config.yaml` (cache and file names that Python, pytest and the application fix) and one blank line |
| `src/ui/status_page.py`, `src/semantic_qt/form.py`, `src/semantic_qt/toggle.py` | 2, 1, 1 | `painter = QPainter(self)` and `painter.setRenderHint(QPainter.Antialiasing)`: the one way to ask Qt for antialiasing |
| `tests/test_updater.py` | 1 | `from ui.settings_window import SettingsWindow` (an import) |
| `assets/whispernib-logo.png`, `assets/pencil.png`, `assets/microphone.png` | 2, 2, 2 | binary files: the scan splits a PNG at its newline bytes, and the `\x89PNG` signature line is the same in every PNG. The images themselves are ours (blob ids differ from upstream's at `370333b`: `whispernib-logo.png` (then named with the old `ww-` prefix) b77d381 vs 539e5ce, `pencil.png` 854ed0e vs 9a6e740, `microphone.png` 0eb968d vs 0041b9b) |

## Inventory 2026-12-06 (HEAD = rc.4 wave 1 merged; kept as the history of the rewrite)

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
| ~~78 / 78~~ → replaced | `requirements.txt` | — | **DONE 2026-12-06** rc.8 (7fcc148): `git rm` unread (656b295); the new file lists the 20 direct runtime dependencies found by scanning `src/` and `tools/` imports and the fork's unpinned Linux list of the time, pinned to `~/venv/whisper-writer` (Apache-2.0 header) |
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
