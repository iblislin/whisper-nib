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

- **Models directory**: `%LOCALAPPDATA%\WhisperWriter\models`, per user, outside the install dir and
  not part of any MSI component, so neither an upgrade nor an uninstall touches it. Where
  `LOCALAPPDATA` is unset (Linux) it is `models/` under the app's data dir
  (`app_paths.user_data_dir()`).
- **Resolution order** (`models.resolve_model`), first hit wins:
  1. `model_options.whispercpp.model_path` when it names an existing file. The shipped default
     config says `models/ggml-breeze-turbo-r32.bin` (the full MSI's file); that value is treated as
     *not set*, otherwise a downloaded model could never win over it.
  2. the **newest** `ggml-*.bin` in the models directory (the one downloaded last, or dropped there
     by hand; not the VAD, not `*.part`);
  3. the model bundled by the full MSI, `<install dir>\models\ggml-breeze-turbo-r32.bin`.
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

`UpdateController` runs `main.preserve_model` on the download's worker thread after the app-only MSI
is verified and **before** the install helper starts: when the model in use is the bundled one it is
copied into the models directory under its catalogue name (`ggml-breeze-turbo-r32-q8_0.bin` or, for the
f16 install, `ggml-breeze-turbo-r32-f16.bin`, from `models/variant.txt`; through `.part` and an atomic rename; the free space is checked). A failed copy
stops the update with the reason, so the user is never left without a model. Installing an MSI by hand
does not do this copy.

## One constant for CI and the app

`models.MODELS_TAG` (`models-r32`), `models.MODEL_ASSETS` (q8_0 recommended, f16), `models.VAD_FILE`,
`models.SUMS_FILE` and `models.BUNDLED_FILE` are the only place the models release and its files are
named. The workflow runs `ci.py fetch-models` (which reads them) and never spells them out; to move
to a new models release change `src/models.py`.

## CI (`.github/workflows/windows-msi.yml`)

On the windows-2022 runner: every smoke step of the full q8_0 MSI as before (bundled server, frozen
selftest with `--model-source bundled`, updater dry run, kill test, install, selftest), then

1. stage + build the app-only MSI (`ci.py stage --variant app`, `-d Variant=app`);
2. install it **over the full one** (`install-test --variant app`): one product named `(app)`, no
   bundled model file, the VAD and `variant.txt = app` present, a marker file in the models folder
   survived, and the frozen app's `--selftest` passes its no-model case (`check_no_model_report`);
3. `models-dir-test`: a model copied into the models folder is found (`model_source: models_dir`)
   and transcribes jfk.wav through the installed app-only MSI;
4. install the full MSI **over the app-only one** (the other direction; marker survives again);
5. only for versions below 0.2.1 (`steps.f16.outputs.build`, from the "Decide the f16 MSI" step):
   download the f16 model (`fetch-models --variant f16`), stage and build the f16 MSI
   (`--variant f16 --out build/stage-f16`, `-d Variant=f16`), install it **over the full q8_0 one**
   (`install-test --variant f16`, which also runs the selftest with the bundled model);
6. uninstall (the f16 MSI when it was built, else the q8_0 one); on a tag publish every MSI, the source
   zip and `SHA256SUMS.txt` over **all** of them (uploaded last).
