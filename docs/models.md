# Models: the app-only MSI and the in-app download (rc.5 item 22)

Since 0.2.0-rc.5 a release has an app-only and a full MSI, and the model is a separate thing:

| Asset | Contains | Used for |
|---|---|---|
| `WhisperNib-<v>-q8_0.msi` | the app, whisper.cpp, the q8_0 model, the Silero VAD | first install without a download |
| `WhisperNib-<v>-app.msi` | the same, **without** the ggml model (the VAD stays: it is small) | the in-app updater always fetches this one |
| `WhisperWriter-zhTW-<v>-app.msi` | byte-identical copy of the app-only MSI under the pre-0.2.2 name (#44) | installed 0.1.3-0.2.1 updaters look for this exact name |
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

`src/whisperwriter/models.py` (standard library only; `packaging/windows/ci.py` imports it too).

- **Models directory**: `%LOCALAPPDATA%\WhisperNib\models`, per user, outside the install dir
  (`%LOCALAPPDATA%\WhisperWriter\models` on a machine that already had one, #44; `models.model_dirs()`
  is the single entry for both).
  A model downloaded by the app is not part of any MSI component. The model a **full** MSI carries
  (rc.6) is installed here too, under its catalogue name (`ggml-whisper-turbo-zhtw-r7.1-q8_0.bin` /
  `-f16.bin` since #177, r6's from #152 to #177, r4's from #78 to #152, r3.2's before; up to 0.2.0 `ggml-breeze-turbo-r32-q8_0.bin`, see "Old names" below), as a
  **permanent** WiX component (`BundledModel`, `Permanent="yes"`): neither an
  upgrade (in either direction, so a manual app-only install over a full one keeps it) nor an
  uninstall removes it. Uninstalling therefore leaves 0.8-1.5 GB of model files, to be deleted by
  hand like the settings and recordings (`guide-install-windows.md` says so). The staged package still carries the file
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
- the 「狀態」 page shows a warning 「尚未下載模型，請到設定 → 模型下載」 with a primary 「前往模型下載」
  button that opens the Model tab at the model list (0.2.1 #65);
- an activation shows 「請先下載模型，或在設定改用 API 模式」 instead of recording;
- **API mode never needs a model** (`models.model_missing` is false for `use_api` and for other
  backends);
- `WhisperNib.exe --selftest` has a no-model case that must pass (`src/whisperwriter/selftest.py`): no engine, no
  `whisper-server` child, API mode not counted as missing a model, the notice present; the report
  says `no_model: true`. With a model the report names the rule that found it (`model_source`:
  `configured`, `models_dir`, `bundled`).

## 「可用的模型」 (0.2.1 #65)

Since 0.2.1 the download is a list in the settings' Model tab, in the whisper.cpp segment right
under 「模型路徑」 (`ui/model_list.py`, declared by the setting's `ui(panel='model_list')`), driven by
`update_ui.ModelController`; the 「狀態」 page's 「下載模型」 button and its dialogs are gone.

```
模型路徑  [E:/models/…r3.2-q8_0.bin   ][瀏覽]
可用的模型
 r3.2 q8_0  874.2 MB  使用中
 r3.2 f16  1.6 GB  已下載    [使用]
下載位置：%LOCALAPPDATA%\WhisperNib\models  [開啟資料夾]
```

1. **One row per `models.MODEL_ASSETS` entry**: its short name (`models.short_name`), size and state,
   and one action. The size is the release's once the listing is here, else the local file's.
   The listing (release `models.MODELS_TAG`, GitHub API, **the same read-only update token as the
   updater**; redirects followed by hand so the token never reaches the storage host; never logged,
   shown or put in an exception message) is fetched on a worker thread the first time the list is
   shown, not before; a failed fetch says why under the table and is tried again the next time.
   A release without `SHA256SUMS.txt` offers nothing.
2. **States**, strongest first: downloading (fomantic-qt's compact download row, #143: a bar and
   「N%」, 「已下載 X / Y MB」 in its tooltip, 「檢查中…」 while the checksum is verified; 「取消」),
   下載失敗 (reason in the tooltip,
   「下載」), 檢查碼不符 (the file is not the release's: 「下載」 replaces it in place), 使用中 (the
   model the field's path resolves to through `models.resolve_model`, so with no path set the newest
   model of the models folder; no button), 檢查中… N% (the file being hashed; 「使用」 disabled),
   等待檢查 (waits for its turn; 「使用」 disabled), 已下載 (「使用」), 未下載
   (「下載」, primary for the recommended model, Phosphor `download-simple`).
   **What is already there is verified (rc.6 item 16, #233):** every local candidate (its names in the
   models directory, and the model an rc.5 full install keeps under its install dir) is hashed with
   SHA-256 on one worker thread, one file after another (`ModelController.start_checks`), and
   compared with `SHA256SUMS.txt` (`models.verdict`). The digests are kept by (normalised path, size,
   mtime_ns) in `models.DIGESTS`, whose store is `model-digests.json` in the per-user data dir
   (`app_paths.model_digests_path`), so an unchanged file is hashed once, ever, and a download records
   the digest it was verified with. The releases and their `SHA256SUMS.txt` are kept with their ETags
   in `release-cache.json` (`models.RELEASE_CACHE`): the listing is a conditional request (a 304
   reuses the stored copy), a `SHA256SUMS.txt` whose release lists the same `digest` is not requested,
   and with no network the stored copies are used and a line under the table says so. Showing the
   list again only stats the files; hashing starts before the network answers, and 「重新檢查」 under
   the list reads every file anew. When the sums were never had, a present file counts as downloaded.
3. **The download runs in the row**, one at a time. Both lists and the preview files share one
   queue (#246, `download_queue.py`): a click while something downloads puts the row in it (「排隊中」,
   「取消」 takes it out; no trash button meanwhile). The next one starts when the running one ends,
   also after a failure or a cancel, and its free space is checked then. The queue is not kept over
   a restart. A download goes to `<name>.part` in the models directory (or over
   the mismatching / failing file in place), free space checked first, SHA-256 verified against
   `SHA256SUMS.txt`, renamed over the final name in one step. Until then an existing model is
   untouched. What happens when it breaks is in "Going on after an interruption" below.
4. **「使用」 puts the file's path into 「模型路徑」**, an edit like 「瀏覽」: nothing is stored before
   「套用」, which rebuilds the engine once (the setting's `reload_backend` level); 「還原」 undoes it.
   The list follows the field, not the stored value.
5. After a download `main.on_model_installed` rebuilds the engine (`reload_backend()`, no restart)
   only when the new file is now the model in use: no path set (the newest download wins), or the
   configured file replaced in place (#62's 「重新下載這個模型」, which opens this list and shows the
   progress in the row). A model downloaded while another configured model is in use waits for
   「使用」 and 「套用」. In API mode (or another backend) the file just waits.

**Going on after an interruption (#274, `resumable.py`).** For the whisper.cpp models and the preview
files; the CT2 models and the program's own update start again from zero, as before.

- **The connection breaks** (an error while connecting or reading, a body that ends early, HTTP 5xx or
  429): it is tried again after 1, 2, 4, 8 and 15 s, and given up after five tries in a row without a new
  byte. Meanwhile the row says 「連線中斷，重試中…」. 401, 403 and 404 are not tried again. The first
  request, for `SHA256SUMS.txt`, has one try only: without a network the row shows the error at once.
- **Given up, a full disk, or the end of the program**: the part stays, and 「下載」 goes on from there;
  the bar starts at the share that is here, and only the missing bytes need free space.
  **「取消」 removes the part.**
- **The note** `<name>.part.json` (`version` 1) holds the asset's id, name, size and SHA-256, the ETag of
  its bytes, and `written`: the bytes that are safe on the disk. It is written after each flush (every 5 s,
  before each wait and at an orderly end), and a part is cut back to `written` before it is used. A killed
  process loses at most those 5 s.
- **A part is used only when all of that equals what the release says now.** The answer to the Range
  request must be a 206 from that byte on, of the same size and with the same ETag; the storage host
  ignores `If-Range`, so the program compares. Anything else starts again from zero, once.
- **The SHA-256 of the whole file decides**, computed while the bytes come (a kept part is read once at the
  start). If a file put together from several connections fails it, it is downloaded from zero once more.
- **Kept parts are removed** (`models.remove_partial_files`, when a download into the models directory
  starts) once their model is here, after 14 days, or when they have no usable note; deleting the row
  removes its part too. A part in a folder of the user's own (a model replaced in place) goes only with
  the end of its download or a 「取消」. `<name>.part.lock` keeps two downloads from writing one part.

**Packed copies (#274, `packed_model.py`).** Where a model's release also has `<file>.packed`, that one
travels and is unpacked into the same `.part`; r7.1 has them for q8_0, q6_k and f16; the older rounds and the
preview files do not. The bar counts the bytes that
travel, the list shows the size on the disk. A fault of the packed file itself ends in the plain asset,
once, and for 6 s the row says why it begins again (「壓縮檔無法使用，改為下載原檔…」). The format, and the
rules for going on, are in [`packed-models.md`](packed-models.md).

**Deleting (#232).** A row with a file in a models directory also has a red trash button. It asks
in a modal in which 「取消」 has the keyboard, then removes that row's files in every models
directory, legacy names included, and says for a few seconds what was freed. One function does it,
`model_delete.delete`, and only for names the catalogue knows (for a CT2 row, the files of
`CT2_FILES` in `ct2/<key>`; the folder goes only when empty). Nothing in the install folder or at a
path of the user's own is touched. The button is greyed, with the reason, for the model in use
(the settings', the path field's, or the running engine's), the adapter the live preview uses, a
model a profile selects, and while the file is hashed. Deleting the last model of a round offers to
delete that round's adapter too. The full MSI's model and adapter are ordinary files of the models
folder, so they can be deleted; the next install of a full MSI brings them back.

**Files that nobody uses (#309).** A quiet line on the 「狀態」 page and under the table names the model
files of older rounds that no engine was started with for 30 days, with their sum, 「刪除」 and 「保留」.
The program keeps the day itself, in `model-use.json` in the per-user data dir (`model_use.py`): the
last start with each file, the day on which the file was first seen, each change of the model that
runs, and the names the user keeps. It has names of our own files only, no paths. A file is named only
while every start in those 30 days was with a newer round; another model or an API in between begins
the time again. A missing or damaged record begins again too. What `model_delete.why_not` holds, a
link, a file of the user's own and the original OpenAI models are never named. What an unfinished
download left counts after 30 days without a new byte. A worker looks at the disk when one of the
pages is shown, once, until something can have changed (`unused_models.py`).

Under the table: 「下載位置：<models folder>」 and 「開啟資料夾」 (created first when missing). A source
run downloads like an installed build (#154): the models releases are public and need no token, and
the client is `updater.client_from_environment`, which no longer asks for a frozen build (that gate
dated from rc.5, when the client needed the token a bundle carried; no build has carried one since
#44). **Only models**: the program's own update is `updater.from_environment`, which still says
"not a frozen build" on a source run, so a source install never updates itself. Where a client
cannot be made at all, the text under the table names the folder to copy a `ggml-*.bin` into by
hand and the 「下載」 buttons are disabled.

## The CT2 (faster-whisper) list (#54)

The faster-whisper engine will be removed in 0.5.0, and this list with it (#272);
[whispercpp-backend.md](whispercpp-backend.md#從-faster-whisper-換過來) says what replaces each kind of model.

The ctranslate2 segment has the same list under its 「模型路徑」 (`Ct2ModelList` in
`ui/model_list.py`, declared by `ui(panel='ct2_model_list')`, driven by
`ct2_controller.Ct2ModelController`, data in `ct2_models.py`). It replaces the old 「模型」 dropdown
of stock sizes. Same states, actions and screen logic as the whisper.cpp list; what differs:

1. **A CT2 model is a folder** (`model.bin`, `config.json`, `tokenizer.json`, ...), so 「使用」
   puts the downloaded FOLDER into 「模型路徑」, and the free path stays for a folder of your own.
   Downloads go to `<models dir>/ct2/<key>/`, through `<key>.part` and one rename, so a failed or
   cancelled download leaves nothing and a corrupt folder is replaced in place.
2. **Three groups, labelled by origin**: 「WhisperNib」 (our own whisper-turbo-zhtw, the newest round,
   r7.1, recommended: its 「下載」 is the primary button), 「WhisperNib 舊版」 (the older rounds, r6 and r4; shown
   only while one is listed) and 「OpenAI 原版」 (tiny, tiny.en, base, ..., large-v3, large-v3-turbo). The original ones are the
   faster-whisper conversions faster-whisper itself downloads, pinned to one Hugging Face commit with
   every file's size and SHA-256 in `src/whisperwriter/ct2_catalogue.json` (regenerate with
   `tools/ct2_catalogue.py`; a large file's digest is Hugging Face's `lfs.oid`, a small file is
   hashed after its git blob id was checked). No token and no GitHub are needed for them. A list
   refuses a file whose size or digest differs, so a changed upstream file cannot slip in.
3. **Our own rounds come from GitHub releases, named by DATA**: the `own` LIST of
   `ct2_catalogue.json`, newest first (the first is the recommended one, the others are older),
   gives each round's `key` (its folder `<models dir>/ct2/<key>/`), its `name` (what the row
   reads), the release `tag` and the asset name `prefix`; a new round is one new entry at the front
   of `OWN` in `tools/ct2_catalogue.py`, which writes the file. Its files are the assets `<prefix><file name>` (`model.bin`, `config.json`,
   `tokenizer.json`, `vocabulary.json`, `preprocessor_config.json`, the output of
   `tools/gpu-train/merge_and_convert.sh`) of that release, each listed with its SHA-256 in the
   release's `SHA256SUMS.txt`, read through the same client as the whisper.cpp listing, one release
   per round. **Until a round's assets are uploaded its row, and its group title, are not shown** (a
   release that does not exist yet, HTTP 404, is not an error); a folder put under
   `<models dir>/ct2/<key>/` by hand is found and its row shown. **When a release cannot be asked**
   (offline, GitHub's rate limit) the rows stay, their 「下載」 is off, the reason is under the list
   and in the button's tooltip, and a copy already on this computer stays usable; the read is
   tried again the next time the list is shown. One round failing leaves the other usable. Today:
   r7.1 (tag `models-whisper-turbo-zhtw-r7.1`, prefix `ct2-whisper-turbo-zhtw-r7.1-`), r6 (tag
   `models-whisper-turbo-zhtw-r6`, prefix `ct2-whisper-turbo-zhtw-r6-`) and r4 (tag
   `models-whisper-turbo-zhtw-r4`, prefix `ct2-whisper-turbo-zhtw-r4-`), the tags of the
   whisper.cpp list's rounds.
4. **Old configurations keep working**: `local.model` (the old dropdown's stored size, `large` and
   `turbo` are aliases) is still read and saved but not shown; with no model path the row 「使用中」
   is the size it names (faster-whisper downloads it into its own cache when first used), and a
   configured folder that is a row's folder marks that row instead.
5. The page must fit the narrowest settings window in both languages, so the list is `compact`: a
   state wraps at a space, a name at a space or a hyphen, and 「下載」 is the icon alone (its text is
   the tooltip and the accessible name). **The whisper.cpp list is compact too** (#56 follow-up):
   `tests/test_settings_layout.py` now measures every page with each of the three Model tab
   segments (ctranslate2, whispercpp, API), and the whisper.cpp page asked 86 px too much in
   English before.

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

`models.ROUNDS` (one release, model card and `ModelRound` per round of the model, newest first),
`models.MODEL_ASSETS` (every round's files; `models.recommended_asset` picks the recommended one),
`models.MODELS_TAG` (the newest round's release, `models-whisper-turbo-zhtw-r7.1`),
`models.VAD_FILE`, `models.SUMS_FILE` and `models.BUNDLED_FILE` are the only place the models
releases and their files are named. The workflow runs `ci.py fetch-models` and `ci.py model-file`
(which read them, so the MSI bundles the newest round) and never spells them out; to add a round
change `src/whisperwriter/models.py`, and keep every older release untouched (below).

The VAD file belongs to no round. Its release and SHA-256 are pinned in `packaging/linux/pins.env`, for the
AppImage and the Windows packages alike, and no `SHA256SUMS.txt` has to list it. To change it: a new pin,
`models.VAD_FILE`, the old name into `models.EARLIER_VAD_FILES`, and `tools/make_vad_model.py`.

## Rounds of the model (#78)

Every round of whisper-turbo-zhtw (r3.2, r4, r6, r7.1, ...) is its own GitHub release with its own
`SHA256SUMS.txt` and its own file names. The list shows all of them at once:

- `models.ROUNDS` begins with the recommended round; a round is "older" by position alone, and a new round is one new
  entry at the front plus one block of `MODEL_ASSETS` (key `<round>-<variant>`, e.g. `r7.1-q8_0`; r3.2
  predates the scheme and keeps its bare keys `q8_0` / `f16`, which never change). A round has q8_0 and
  f16; r7.1 also has q6_k (`r7.1-q6_k`, smaller, for computers without a graphics card, #272). A file
  that a round's release does not carry has no row unless a copy is on this computer. The list puts the
  newest round under 「最新」 and the others under 「舊版」; the newest round's q8_0 is
  recommended (the primary download button), except where there is no discrete graphics card (the device
  setting is `cpu`, or the running server's log shows no GPU or an integrated one, `uma: 1`): then its
  q6_k (`models.recommended_asset`; nothing is probed, and nothing is switched by the program).
- **A round beside the recommended one** (#293, the maintainer 2026-12-26): r8.1 writes listed words better,
  but missed two limits of its own rule, so it is a choice and never the default. It stands right after
  r7.1 in `ROUNDS` and is named in `models.BESIDE`. The rows are under a title of their own, 「另一種選擇」.
  It is never recommended, bundled or announced. With no path set it is used only where no file of
  r7.1 is on the computer. Whoever uses it does not get the one-time notice.
  Its rows are hidden until its release was read, or while a copy is on this computer.
  To make it the recommended round: put it in front, move `recommended`, take it out of `BESIDE`, and pin
  a preview adapter in `ci.py` (`ADAPTER_PINS`).
- `models.fetch_listing` reads every round's release. A round whose release cannot be read is left
  out (printed), the list fails only when none can be; each `RemoteModel` carries the
  `SHA256SUMS.txt` of ITS release (`download_model` verifies against that one, `fetch_expected`
  merges them: the names differ between rounds, so the union loses nothing).
- Old names stay for ever: r3.2's tag, file names and the names of `LEGACY_FILES` are recognised
  as before (`asset_names` applies the legacy names to the `LEGACY_ROUND` only; r4, r6 and r7.1 never had
  another name), a downloaded r3.2 is "downloaded" and verified and never downloaded again.
- The bundled install-dir model (`models/variant.txt`): a file under a legacy name is an rc.5
  install's (r3.2), the variant-neutral `BUNDLED_FILE` is what this version's full MSI stages (the
  newest round's).
- The MSI bundles the newest round: `ci.py fetch-models` downloads it from `models.MODELS_TAG` and
  verifies it against that release's `SHA256SUMS.txt`, `ci.py install-test --sums` compares each full
  MSI's installed model with the same file, `ci.py` says r3.2's legacy names apply to r3.2 only.
  An in-app update installs the app-only MSI, so an installed user's model and settings are not
  touched; only a manual full-MSI install adds the newest round's file next to the old one.
- **The one-time notice** (`model_notice.py`): a user whose whisper.cpp model is a catalogue model of
  an older round, with the newest round's recommended file not on the computer, gets 「有新的模型
  whisper-turbo-zhtw r7.1」 once (a user on r3.2, r4 or r6) (`update_ui.ask_new_model`, shown after the first engine is in place
  by `main._offer_new_model`). It is recorded as shown BEFORE the question, in `ui-state.json`
  (key `model_notice_dismissed`, a list of round keys), so 「稍後」, 「下載」, Esc and closing all end
  it for that round and the next round is a new notice. 「下載」 opens the list and starts the
  recommended download through `ModelController.download` (the verified path). Nothing is written to
  the configuration. Not for API mode, the CT2 backend, a model of the user's own, a user on the
  newest round or one who already has the recommended file. With 「模型路徑」 left at its default
  the model in use is the newest file of the models folder (the rule above), so such a user's new
  download becomes the model in use when it arrives; with a path set it waits for 「使用」.

## The live preview adapters (#208)

The live preview needs, next to a model of round r7.1 or r6, the LoRA adapter of that round (about
47 MB) and a model file of the round. By default that is "the small file" (#308): q6_k when the
q6_k one is selected, or is the only small one there, else q8_0
(`model_options.whispercpp.stream_precision`, `whispercpp_preview.plan`).

| Adapter file | Release | Fits |
|---|---|---|
| `whisper-turbo-zhtw-r7.1-blockcausal1-adapter-v2.gguf` | `models-whisper-turbo-zhtw-r7.1-blockcausal1-v2` | r7.1 q6_k, q8_0 and f16 |
| `whisper-turbo-zhtw-r6-blockcausal1-adapter.gguf` | `models-whisper-turbo-zhtw-r6-blockcausal1` | r6 q8_0 and f16 |

r8.1 has none yet, so it has no live preview; dictation works as usual. r7.1's does not fit it: the training
changed the encoder, and the server refuses the file by its fingerprint.

- **A release's file never changes** (#308). r7.1's first adapter,
  `whisper-turbo-zhtw-r7.1-blockcausal1-adapter.gguf`, stays in its release as it was. It lists q8_0
  and f16 only. The program keeps using it for those two: its SHA-256 is pinned in
  `models.ADAPTER_ASSETS` (`older`), so it is not downloaded again. Only a user who runs q6_k is
  offered the new file. Deleting the preview row removes both.

- Each release has its own `SHA256SUMS.txt`; the model releases are not touched. Licence and
  evaluation: [`models/whisper-turbo-zhtw-blockcausal1-adapter.md`](models/whisper-turbo-zhtw-blockcausal1-adapter.md).
- `models.ADAPTER_ASSETS` is the only place the file names are spelled. An adapter is not a model:
  no `ggml-` prefix and not `.bin`, so `resolve_model` never picks it.
- `models.find_adapter` looks in every `models.model_dirs()` folder, then in the program's own
  `models\` folder (the full portable zip keeps the r7.1 adapter there, beside its model).
  `models.local_candidates`, which the list row and the checksum check use, looks there too.
- The full q8_0 MSI and the full portable zip carry the r7.1 adapter (`packaging/windows/ci.py`
  pins its release and SHA-256). The MSI installs it into the models folder as a permanent
  component, so an app-only update keeps it.
- **It is listed, downloaded and verified as a model is** (#235): `fetch_listing` reads its release
  too (`Listing.adapters`; one that cannot be read is left out), and `ModelController` treats it as one
  more file, with the same states, the same SHA-256 check and the same single download at a time. In
  「可用的模型」 it is a row after the models of its round, 「r7.1 即時預覽」, because it belongs to the
  round and not to one precision. It has no 「使用」: the engine takes it together with its model.
- **It is downloaded only after a click**, on that row or on the button of the message under the
  preview's switch (`ui/preview_needs.py`). When the file the preview of the model in use was waiting
  for arrives, `main.on_model_installed` starts the engine again; no restart of the program.
- The AppImage and the app-only MSI carry no adapter. A file put into the folder by hand works as
  well. The server's loader refuses an adapter made for another model.

## Old names (#42)

Up to 0.2.0 the model was named breeze-turbo r3.2. The bytes are unchanged; only the names moved,
and every old name is recognised for ever (`models.LEGACY_*`):

| What | Up to 0.2.0 | Now | How the old one keeps working |
|---|---|---|---|
| models release | `models-r32` | `models-whisper-turbo-zhtw-r3.2` | never changed or deleted: installed 0.2.0 binaries read it. CI checks it read-only on every run (`ci.py check-legacy-models`), and `ci.py fetch-models` checks that the new release carries the same digests |
| model files | `ggml-breeze-turbo-r32-{q8_0,f16}.bin` | `ggml-whisper-turbo-zhtw-r3.2-{q8_0,f16}.bin` | `local_candidates`, `is_installed`, `check_local` and `preserve_bundled_model` accept both names (`models.asset_names`), so an old-name file shows as downloaded and verified and is never downloaded again; a release listing only the old names still lists both models (saved under the new name) |
| neutral bundled name / default config | `models/ggml-breeze-turbo-r32.bin` | `models/ggml-whisper-turbo-zhtw.bin` | both mean "not set"; an rc.5 install dir with the old file is still `bundled` |
| profile (Linux) | `breeze-turbo-r32` | `whisper-turbo-zhtw-r3.2` | `profiles/breeze-turbo-r32.yaml` was a git symlink to the new file; since #43 the maintainer's research profiles (this alias included) live outside the repository, in the user's profiles folder (`app_paths.user_profiles_dir`) |

No user file is renamed and no config is rewritten. A manual install of a new full MSI over a
0.2.0 full install leaves both files (the old one is a permanent component of the old product);
the release notes say the old one may be deleted. CI exercised that upgrade on Windows from
0.2.1 on (`ci.py legacy-upgrade-test`) until the move to the public repository, whose releases do
not include 0.2.0 (it embedded an update token); since #6 CI upgrades from the previous public
release instead (`ci.py previous-upgrade-test`, `docs/windows-msi.md`).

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
