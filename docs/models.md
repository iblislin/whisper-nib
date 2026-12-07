# Models: the app-only MSI and the in-app download (rc.5 item 22)

Since 0.2.0-rc.5 a release has an app-only and a full MSI, and the model is a separate thing:

| Asset | Contains | Used for |
|---|---|---|
| `WhisperWriter-zhTW-<v>-q8_0.msi` | the app, whisper.cpp, the q8_0 model, the Silero VAD | first install without a download |
| `WhisperWriter-zhTW-<v>-app.msi` | the same, **without** the ggml model (the VAD stays: it is small) | the in-app updater always fetches this one |
| `WhisperWriter-zhTW-<v>-f16.msi` | the same as the q8_0 one with the f16 model; **only for versions below 0.2.1** | an f16 install on an rc.4-or-earlier updater, which only looks for its own variant |

**The f16 transition.** rc.4-and-earlier updaters (and their fixed `msi_asset_name(version, 'f16')`
lookup) offer an f16 install only an `-f16.msi`, so every version below 0.2.1 (0.2.0-rc.5 ... the final
0.2.0) builds, smoke-tests and publishes one next to the other two, with the same file name as always
and a line in `SHA256SUMS.txt`. The new updater of such an install then fetches the app-only MSI from
there on, after copying the bundled f16 model into the models directory (see "Upgrading from a full
install"). From 0.2.1 the workflow skips every f16 step; the choice is made from the version, not a
manual input (`ci.py f16-wanted`, `F16_UNTIL`, pinned by `tests/test_windows_ci.py::F16Transition`),
and from then on f16 is only a download from inside the app. All the MSIs have the same UpgradeCode, so
each replaces the others (`AllowSameVersionUpgrades`), in every direction.

## Where models live

`src/models.py` (standard library only; `packaging/windows/ci.py` imports it too).

- **Models directory**: `%LOCALAPPDATA%\WhisperWriter\models`, per user, outside the install dir.
  A model downloaded by the app is not part of any MSI component. The model a **full** MSI carries
  (rc.6) is installed here too, under its catalogue name (`ggml-whisper-turbo-zhtw-r3.2-q8_0.bin` /
  `-f16.bin`; up to 0.2.0 `ggml-breeze-turbo-r32-q8_0.bin`, see "Old names" below), as a
  **permanent** WiX component (`BundledModel`, `Permanent="yes"`): neither an
  upgrade (in either direction, so a manual app-only install over a full one keeps it) nor an
  uninstall removes it. Uninstalling therefore leaves 0.8-1.5 GB of model files, to be deleted by
  hand like the settings and recordings (README says so). The staged package still carries the file
  as `models\ggml-whisper-turbo-zhtw.bin` (so the CI smoke steps can run the staged folder); the MSI
  takes it from there and the harvest of the install folder excludes it. The app-only MSI is built
  without `-d ModelFile=` and has no such component. Where `LOCALAPPDATA` is unset (Linux) the
  directory is `models/` under the app's data dir (`app_paths.user_data_dir()`).
- **Resolution order** (`models.resolve_model`), first hit wins:
  1. `model_options.whispercpp.model_path` when it names an existing file. The shipped default
     config says `models/ggml-whisper-turbo-zhtw.bin` (the full MSI's file; a config written by
     0.2.0 or earlier says `models/ggml-breeze-turbo-r32.bin`); both values are treated as
     *not set*, otherwise a downloaded model could never win over it.
  2. the **newest** `ggml-*.bin` in the models directory, under any name (the one downloaded last,
     or dropped there by hand; not the VAD, not `*.part`);
  3. the model left under the install dir by an rc.5 full install,
     `<install dir>\models\ggml-breeze-turbo-r32.bin` (`bundled`); an rc.6 full MSI has no file
     there, its model is rule 2. Read until that install is replaced.
- `transcription.whispercpp_options()` is `whispercpp_backend.parse_options()` with that resolution,
  so the running engine and every later comparison use the same path.

## No model is a normal state

`models.resolve_model` finding nothing is not an error:

- `transcription.create_local_model()` returns `None` (no whisper-server is started, nothing is
  raised, the key listener still starts);
- the 「狀態」 page shows a warning 「尚未下載模型」 and a primary 「下載模型」 button;
- an activation shows 「請先下載模型，或在設定改用 API 模式」 instead of recording;
- **API mode never needs a model** (`models.model_missing` is false for `use_api` and for other
  backends);
- `WhisperWriter.exe --selftest` has a no-model case that must pass (`src/selftest.py`): no engine, no
  `whisper-server` child, API mode not counted as missing a model, the notice present; the report
  says `no_model: true`. With a model the report names the rule that found it (`model_source`:
  `configured`, `models_dir`, `bundled`).

## 「下載模型」

`ui/status_page.py` button -> `AppWindow.downloadModelRequested` -> `main.WhisperWriterApp` ->
`update_ui.ModelController.open_dialog()`:

1. a themed Modal lists the models of the release `models.MODELS_TAG` (GitHub API, **the same
   read-only update token as the updater**; redirects are followed by hand so the token never reaches
   the storage host; it is never logged, shown or put in an exception message). Only the assets named
   in `models.MODEL_ASSETS` are offered, in that order, with size and a short description
   (q8_0: recommended; f16: more accurate, larger). A release without `SHA256SUMS.txt` offers nothing.
   **What is already there is verified (rc.6).** When the list opens, every local candidate of a
   listed model (its file name in the models directory, and the model an rc.5 full install keeps under
   its install dir) is hashed with SHA-256 on a worker thread (`update_ui.ModelController._start_checks`,
   `models.check_local`) and compared with the release's `SHA256SUMS.txt`; digests are cached by
   (path, size, modification time) in `models.DIGESTS`, so reopening the dialog does not rehash an
   unchanged file. Each row shows one of: **absent** (「下載」, primary when recommended), **verifying**
   (a Fomantic loader ring and 「驗證中…」, the button disabled), **verified** (the disabled button reads
   「已下載，已驗證」), **mismatch** (「重新下載」 enabled and the warning 「檔案與發布版本不符，建議重新下載」),
   or **unverified** (the sums could not be read or do not list the file: 「重新下載」, noted as already
   downloaded, as before rc.6). Closing the dialog stops the hashing. The download buttons carry the
   Phosphor `download-simple` icon, and the dialog has no 「關閉」 button of its own: the window's close
   and Escape are the way out.
2. picking one starts the download in the existing Progress-in-Modal (cancel works) to
   `<name>.part` in the models directory, checks the free space first, verifies the SHA-256 against
   the release's `SHA256SUMS.txt` and renames over the final name in one step. A mismatch, a cancel,
   a network error or a full disk removes the `.part` and leaves an existing model untouched.
3. after success `main.on_model_installed` calls `reload_backend()` (the item 3 path): the engine is
   rebuilt on a worker thread with the new file, **no restart**. In API mode (or another backend) the
   file just waits.

A build without the token (a source run, a fork) says so in the dialog and names the folder to copy a
`ggml-*.bin` into by hand.

## Upgrading from a full install

(Only an rc.5 full install needs this: from rc.6 the full MSI's model already lives in the models
directory as a permanent component, so `resolve_model` reports `models_dir` and nothing is copied.)

`UpdateController` runs `main.preserve_model` on the download's worker thread after the app-only MSI
is verified and **before** the install helper starts: when the model in use is the bundled one it is
copied into the models directory under its catalogue name (`ggml-whisper-turbo-zhtw-r3.2-q8_0.bin` or, for the
f16 install, `-f16.bin`, from `models/variant.txt`; through `.part` and an atomic rename; the free space is
checked; a same-size copy already there under the new or an old name counts, so nothing is copied twice). A failed copy
stops the update with the reason, so the user is never left without a model. Installing an MSI by hand
does not do this copy.

## One constant for CI and the app

`models.MODELS_TAG` (`models-whisper-turbo-zhtw-r3.2`), `models.MODEL_ASSETS` (q8_0 recommended,
f16), `models.VAD_FILE`, `models.SUMS_FILE` and `models.BUNDLED_FILE` are the only place the models
release and its files are named. The workflow runs `ci.py fetch-models` and `ci.py model-file`
(which read them) and never spells them out; to move to a new models release change
`src/models.py`, and keep the old release untouched (below).

## Old names (#42)

Up to 0.2.0 the model was named breeze-turbo r3.2. The bytes are unchanged; only the names moved,
and every old name is recognised for ever (`models.LEGACY_*`):

| What | Up to 0.2.0 | Now | How the old one keeps working |
|---|---|---|---|
| models release | `models-r32` | `models-whisper-turbo-zhtw-r3.2` | never changed or deleted: installed 0.2.0 binaries read it. CI checks it read-only on every run (`ci.py check-legacy-models`), and `ci.py fetch-models` checks that the new release carries the same digests |
| model files | `ggml-breeze-turbo-r32-{q8_0,f16}.bin` | `ggml-whisper-turbo-zhtw-r3.2-{q8_0,f16}.bin` | `local_candidates`, `is_installed`, `check_local` and `preserve_bundled_model` accept both names (`models.asset_names`), so an old-name file shows as downloaded and verified and is never downloaded again; a release listing only the old names still lists both models (saved under the new name) |
| neutral bundled name / default config | `models/ggml-breeze-turbo-r32.bin` | `models/ggml-whisper-turbo-zhtw.bin` | both mean "not set"; an rc.5 install dir with the old file is still `bundled` |
| profile (Linux) | `breeze-turbo-r32` | `whisper-turbo-zhtw-r3.2` | `profiles/breeze-turbo-r32.yaml` is a git symlink to the new file |

No user file is renamed and no config is rewritten. A manual install of a new full MSI over a
0.2.0 full install leaves both files (the old one is a permanent component of the old product);
the release notes say the old one may be deleted. CI exercises that upgrade on Windows from
0.2.1 on (`ci.py legacy-upgrade-test`).

## CI (`.github/workflows/windows-msi.yml`)

On the windows-2022 runner: every smoke step of the full q8_0 MSI as before (bundled server and the
frozen selftest with `--model-source bundled` run on the STAGED folder, which still holds
`models\ggml-whisper-turbo-zhtw.bin`; updater dry run, kill test), then the install. Since rc.6 the build
passes `-d ModelFile=<catalogue name>` (`ci.py model-file --variant q8_0`) and the install step
(`install-test --variant q8_0`) asserts the model is in the **models folder** (not in the install
dir) and that the selftest used it (`model_source: models_dir`, `model_file`). Then

1. stage + build the app-only MSI (`ci.py stage --variant app`, `-d Variant=app`, no `ModelFile`);
2. install it **over the full one** (`install-test --variant app --keeps-model q8_0`): one product
   named `(app)`, no model file in the install dir, the VAD and `variant.txt = app` present, a marker
   file in the models folder survived, **the full MSI's model is still in the models folder and the
   installed app's selftest selects and uses it** (rc.6 item 1);
3. `no-model-test`: the frozen app's no-model selftest case (`check_no_model_report`), run with a
   `LOCALAPPDATA` of its own that holds no model, so the permanent model is neither deleted nor hidden;
4. `models-dir-test`: a model copied into a models folder (again a throwaway `LOCALAPPDATA`) is found
   (`model_source: models_dir`) and transcribes jfk.wav through the installed app-only MSI;
5. install the full MSI **over the app-only one** (the other direction; marker and model survive);
6. only for versions below 0.2.1 (`steps.f16.outputs.build`, from the "Decide the f16 MSI" step):
   download the f16 model (`fetch-models --variant f16`), stage and build the f16 MSI
   (`--variant f16 --out build/stage-f16`, `-d Variant=f16 -d ModelFile=...-f16.bin`), install it
   **over the full q8_0 one** (`install-test --variant f16`: the f16 file is in the models folder next
   to the q8_0 one, which stays; the selftest first touches it so it is the newest, which is the file
   the app picks);
7. uninstall (the f16 MSI when it was built, else the q8_0 one) with `--keeps-model`: the model is
   still in the models folder afterwards (documented: uninstall leaves the models); on a tag publish
   every MSI, the source zip and `SHA256SUMS.txt` over **all** of them (uploaded last).
