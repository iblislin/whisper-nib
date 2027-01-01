# Repository layout (agreed with the user 2026-12-07; issue #18 brings the repo in line)

No `paths:` on purpose: this applies whenever a file is created, moved or deleted anywhere.

## Where a file goes

| Kind of file | Place | Not here |
|---|---|---|
| The program's source | `src/whispernib/` (the package, #18; run as `python -m whispernib` with `src/` on the path). Data the program reads at run time sits next to the module that reads it (`model_recommendations.yaml`, `evalset/read_script.txt`, `evalset/terms.txt`, `lexicon-1.bin` and `terms-1.bin`: data files under CC BY-SA 4.0, #373, #556; `extra-words.txt`, #553; the 50 MB `*.ngram` that `tools/fetch_candidate_model.py` puts there is git-ignored, #275). Directly in `src/` is only the user's git-ignored `config.yaml` (what still keeps the old name of the program: `tools/old_names.toml`) | the repository root |
| A command a USER runs (directly, from systemd, from a shortcut) | `bin/` — executable, no extension, a short name (`whispernib`, `whisper-profile`) | `tools/`, the root |
| A helper executable a `bin/` launcher puts on PATH, never run by a person (`fake-ibus/ibus-daemon`, the placeholder Qt's ibus plugin looks for) | `libexec/` | `bin/` (it is not a command), `tools/` (the user's launcher needs it, not a developer) |
| A script a DEVELOPER runs (build, release, translation, logo, statistics, probes, replay) | `tools/` (`tools/gpu-train/` for the remote GPU box) | `bin/`, the root |
| The Windows helper that records the sound of one program (Rust: `src/`, `build.sh` with `pins.env` and `Cargo.lock`, its tests by hand in `TESTING.md`; #376). The built exe joins the installer, the source stays here | `tools/app-audio/` | `packaging/windows/` (it takes the built exe), `src/` (not Python) |
| A notebook a USER opens in Colab or Kaggle (`notebooks/<name>.ipynb`, #74). It is a generated file when a script under `tools/` builds it (`tools/gpu-train/build_colab_notebook.py` builds `train_lora_colab.ipynb`; edit that script, never the `.ipynb`); its guide is `docs/<name>.md`, the logic it calls lives in `tools/` and is tested in `tests/` | `notebooks/` | the root, `tools/`, `docs/` |
| The program's own recognition engine around the whisper.cpp library (C++17: `src/`, its `CMakeLists.txt`, `README.md` with the protocol; #465). Linked against the patched whisper.cpp build beside `whisper-server` (`packaging/linux/build-native.sh`); its test is `tests/engine_suite.py`, run by `tools/native-sanitizers.sh`, which also runs the small C++ test programs of `engine/test/` | `engine/` | `src/` (not Python), `packaging/whisper.cpp/` (our code, not a patch of theirs), `server/` (the remote server) |
| Packaging and installers | `packaging/` (Windows MSI under `packaging/windows/`; the Linux AppImage under `packaging/linux/`, #33: build scripts, spec, `pins.env` with every download's version and SHA-256, the licence texts only it needs, and its clean-system test in `smoke/`; the patch series the builds apply to whisper.cpp under `packaging/whisper.cpp/patches/`, with its `README.md`, #169) | |
| systemd units | `systemd/` | |
| Plans, specs, ledgers, notes, ideas | `docs/` (rewrite specs under `docs/rewrite-specs/`) | the root |
| Tests and fixtures | `tests/` (fixtures under `tests/fixtures/`) | next to the code |
| Images, icons, fonts, sounds the app ships | `assets/` | |
| Translations | `translations/`; the account service pages' gettext catalogue under `server/accounts/locale/` (#39: data read at run time, next to the code, and the accounts image ships `server/accounts`) | |
| The remote transcription server's own code (gateway, key store) | `server/` | |
| The agent skill that sets a server up, shipped with the app (`SKILL.md`, `scripts/`, `assets/`; #67). It is a folder an agent loads, so it is packaged whole | `server/skill/whisper-server-setup/` | `deploy/` (the Compose files it points at stay there) |
| The agent skill that trains a personal model from the user's corrections, shipped with the app and offered on the 修正 page (`SKILL.md`, `scripts/`, `references/`; #68). It sits next to the training scripts it drives (the agent runs those from the release's source, not from this folder); packaged whole like the server one (`skill_export.TRAINING`, the Windows spec, `.gitattributes` LF) | `tools/gpu-train/skill/whisper-personal-training/` | `tools/gpu-train/` itself (a developer's scripts), `server/` |
| How the server is deployed: container image definitions (`deploy/images/<name>/Dockerfile`, each with its `Dockerfile.dockerignore` allow-list and `licenses/` notices); the Compose project (`deploy/compose/`: `compose.yaml`, one overlay per hardware, `.env.example`, `README.md`); later the Helm chart (`deploy/helm/`) (server plan Tasks 17-19, #21) | `deploy/` | `server/` (that is code the images run, not how they are built or run) |
| Config overlays selected with `bin/whisper-profile` (`profiles/<name>.yaml`, read by ConfigManager by that relative path, after the user's profiles folder `app_paths.user_profiles_dir()`). Only the neutral example ships (#43); personal profiles live outside the repository | `profiles/` | `src/` (user-selectable data, not code) |

**The root holds only:** `README.md`, `README.en.md`, `LICENSE`, `NOTICE`, `LICENSING.md`,
`CHANGELOG.md`, the configuration templates (`config.zh-TW.yaml`, `config.zh-TW.windows.yaml` —
many tools and docs point at them by path), the dependency manifest (`pyproject.toml` /
`poetry.lock`, #17), `.gitignore`, `.gitattributes` (git reads it only from the
checkout root or below: it routes the regenerated README screenshots `docs/images/**/*.png` and
their moving picture `docs/images/**/*.webp` to Git LFS, #81, #408; `assets/` stays out of LFS because the app ships them and the tests read them from
the checkout; and it keeps `server/skill/**` LF on every checkout, #126, and `tools/gpu-train/skill/**`,
#68), `.github/`, `.claude/`,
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
