# Repository layout (agreed with the user 2026-12-07; issue #18 brings the repo in line)

No `paths:` on purpose: this applies whenever a file is created, moved or deleted anywhere.

## Where a file goes

| Kind of file | Place | Not here |
|---|---|---|
| The program's source | `src/` (a package, `src/whisperwriter/`, once #18 step 2 lands) | the repository root |
| A command a USER runs (directly, from systemd, from a shortcut) | `bin/` — executable, no extension, a short name (`whisperwriter`, `whisper-profile`) | `tools/`, the root |
| A script a DEVELOPER runs (build, release, translation, logo, statistics, probes, replay) | `tools/` (`tools/gpu-train/` for the remote GPU box) | `bin/`, the root |
| Packaging and installers | `packaging/` (Windows MSI under `packaging/windows/`) | |
| systemd units | `systemd/` | |
| Plans, specs, ledgers, notes, ideas | `docs/` (rewrite specs under `docs/rewrite-specs/`) | the root |
| Tests and fixtures | `tests/` (fixtures under `tests/fixtures/`) | next to the code |
| Images, icons, fonts, sounds the app ships | `assets/` | |
| Translations | `translations/` | |
| The remote transcription server | `server/` | |

**The root holds only:** `README.md`, `README.en.md`, `LICENSE`, `NOTICE`, `LICENSING.md`,
`CHANGELOG.md`, the configuration templates (`config.zh-TW.yaml`, `config.zh-TW.windows.yaml` —
many tools and docs point at them by path), the dependency manifest (`pyproject.toml` /
`poetry.lock` after #17; `requirements*.txt` until then), `.gitignore`, `.github/`, `.claude/`,
and the directories above. A new file at the root needs a reason written in the commit message,
and this table updated.

## Moving or removing a file

- Update EVERY reference in the same commit: docs, README, tests, systemd units, CI, the
  PyInstaller spec, and scripts outside the repo that name the path (e.g. the
  `reading-dictated-zh-input` skill's `whisper-vocab.py`). Then search for the old path:
  `rg --no-ignore --hidden -g '!.git' -g '!.env*' -n '<old path>' /home/user/git/whisper-writer`
  must return nothing, with a control search for a path you know is present showing a hit.
- A script made obsolete (e.g. the pre-MSI Windows source-install launchers) is deleted, not
  parked at the root or in an `old/` folder: git history keeps it.
- A behaviour pinned by a spec test (`tests/rewrite_specs/`) changes only together with its
  spec and test, and the commit says why.
