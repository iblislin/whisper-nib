# Copyright 2026 Iblis Lin <iblis@apache.org>
# SPDX-License-Identifier: Apache-2.0
"""
The ggml models of the whisper.cpp backend (rc.5 item 22, docs/models.md).

The Windows MSI comes in two kinds: the full one carries the q8_0 model, the app-only one
carries none, and the app downloads a model into the per-user MODELS DIRECTORY (outside the
install dir, so no upgrade or uninstall touches it). Since rc.6 the full MSI installs its model
into that same directory, under its catalogue name, as a permanent component (packaging/windows/
WhisperWriter.wxs), so a manual app-only install over a full one keeps it. A model that an rc.5
full install left under the install dir is still read (the 'bundled' rule below) until that
install is replaced. Everything about where a model lives and how it gets there is here:

- `model_dirs()` / `models_dir()`: %LOCALAPPDATA%\\WhisperWriter\\models; under the app's data dir
  elsewhere. `model_dirs()` lists every folder a model may be in (searched), `models_dir()` is
  its first (written to);
- `resolve_model()`: the model in use -- the configured path, else the automatic choice the
  program remembers (#545), else the newest model of the models directory, else the model bundled
  by the full MSI; None is a NORMAL state ("no model yet"), never an error (`model_missing()` is
  the question the app asks);
- `fetch_listing()` / `list_models()`: the models of every round's release (ROUNDS, #78: r7.1 is
  recommended, r8.1 stands beside it as another choice, r6, r4 and r3.2 stay listed as older)
  through the GitHub API, in the order of MODEL_ASSETS, with their size, a short description and
  the SHA256SUMS.txt of their own release;
- `check_local()` / `DigestCache` (rc.6 item 16): hash the local candidates (the models directory
  and an rc.5 install's bundled model) and compare them with the release's SHA256SUMS.txt;
  digests are cached by (path, size, mtime), and the caller runs it on a worker thread; since
  #233 the app's cache (DIGESTS) is kept in a file, so an unchanged model is hashed once, ever,
  and a download records the digest it was verified with; `verdict()` is the comparison alone;
- `ResponseCache` (#233): the releases and their SHA256SUMS.txt as last fetched, with their
  ETags: the listing asks GitHub only whether they changed (a 304 reuses the stored copy), a
  SHA256SUMS.txt whose release lists the same digest is not requested at all, and with no
  network the stored copies are used (`Listing.offline` says so);
- `download_model()`: to a temp file, SHA-256 against the release's SHA256SUMS.txt, then an
  atomic rename; one that broke goes on where it stopped (#274, resumable.py), a cancelled one
  leaves no partial file;
- `preserve_bundled_model()`: the copy made before the updater runs the app-only MSI.

ROUNDS, MODELS_TAG (the newest round's release, which the MSI bundles) and MODEL_ASSETS are THE
constant the CI workflow and the app share (packaging/windows/ci.py imports this module); nothing
else spells a model name out. The HTTP side is
`updater.Updater` (same read-only token, redirects followed by hand, token never logged): the
client passed to the functions below is an Updater, or anything with its `release_by_tag`,
`open_asset` and `fetch_resumable`.

Importing this module needs nothing but the standard library (CI imports it before Qt exists);
updater, i18n and app_paths are imported where they are used.
"""
import collections
import hashlib
import json
import os
import shutil
import stat
import tempfile
import threading
import time

# --- the constant shared by CI and the app --------------------------------------------------

SUMS_FILE = 'SHA256SUMS.txt'
VAD_FILE = 'ggml-silero-v6.0.0.bin'             # small; in every package. Why v6.0: docs/whispercpp-backend.md
EARLIER_VAD_FILES = ('ggml-silero-v6.2.0.bin',)     # what the packages carried before (up to 0.4)
BUNDLED_FILE = 'ggml-whisper-turbo-zhtw.bin'    # the full MSI's model, under a variant-neutral name
BUNDLED_RELATIVE = 'models/' + BUNDLED_FILE     # what the shipped default config says
FULL_VARIANT = 'q8_0'                           # the model the full MSI carries
APP_VARIANT = 'app'                             # the app-only MSI's name in file names

# --- the rounds of the model (#78) -----------------------------------------------------------------
# Every round of whisper-turbo-zhtw is its own GitHub release with its own SHA256SUMS.txt and its own
# file names; several are listed at once, the recommended one first. A round
# is never removed from here (an installed copy, a tag and a file name stay recognised for ever,
# docs/model-rename-design.md): a new round is one new entry at the front of ROUNDS and one new
# block of MODEL_ASSETS, and the older ones become "older" by position alone.
#
# A round may also be offered BESIDE the recommended one (#293: r8.1, better with a word list, but it
# missed two limits of its own rule). It stands after the recommended round and is named in BESIDE: it
# has a group of its own in the list, is never recommended, bundled, announced or taken by itself while
# the recommended round is on the disk, and whoever uses it is not told of a "newer" one.
ModelRound = collections.namedtuple('ModelRound', 'key name tag card')
CARD_BASE = 'https://github.com/iblislin/whisper-nib/blob/main/docs/models/'
ROUNDS = (
    ModelRound('r7.1', 'whisper-turbo-zhtw r7.1', 'models-whisper-turbo-zhtw-r7.1',
               CARD_BASE + 'whisper-turbo-zhtw-r7.1.md'),
    ModelRound('r8.1', 'whisper-turbo-zhtw r8.1', 'models-whisper-turbo-zhtw-r8.1',
               CARD_BASE + 'whisper-turbo-zhtw-r8.1.md'),
    ModelRound('r6', 'whisper-turbo-zhtw r6', 'models-whisper-turbo-zhtw-r6',
               CARD_BASE + 'whisper-turbo-zhtw-r6.md'),
    ModelRound('r4', 'whisper-turbo-zhtw r4', 'models-whisper-turbo-zhtw-r4',
               CARD_BASE + 'whisper-turbo-zhtw-r4.md'),
    ModelRound('r3.2', 'whisper-turbo-zhtw r3.2', 'models-whisper-turbo-zhtw-r3.2',
               CARD_BASE + 'whisper-turbo-zhtw-r3.2.md'),
)
LEGACY_ROUND = 'r3.2'           # the round that went by the names of LEGACY_* below
BESIDE = ('r8.1',)              # offered as another choice, see above; ui/model_list.py says when to take it
NEWEST = ROUNDS[0]              # the newest RECOMMENDED round
MODELS_TAG = NEWEST.tag         # the newest round's release: what the MSI bundles and CI fetches

# key: the row's identity (the first round predates the scheme and keeps its bare variant, 'q8_0';
# every later round's is '<round>-<variant>'), variant: the file's quantisation, round: ROUNDS key
ModelAsset = collections.namedtuple('ModelAsset', 'key file recommended round variant')
MODEL_ASSETS = (
    ModelAsset('r7.1-q8_0', 'ggml-whisper-turbo-zhtw-r7.1-q8_0.bin', True, 'r7.1', 'q8_0'),
    # for computers without a graphics card (#272); a release that lacks it lists the others
    ModelAsset('r7.1-q6_k', 'ggml-whisper-turbo-zhtw-r7.1-q6_k.bin', False, 'r7.1', 'q6_k'),
    ModelAsset('r7.1-f16', 'ggml-whisper-turbo-zhtw-r7.1-f16.bin', False, 'r7.1', 'f16'),
    ModelAsset('r8.1-q8_0', 'ggml-whisper-turbo-zhtw-r8.1-q8_0.bin', False, 'r8.1', 'q8_0'),
    ModelAsset('r8.1-q6_k', 'ggml-whisper-turbo-zhtw-r8.1-q6_k.bin', False, 'r8.1', 'q6_k'),
    ModelAsset('r8.1-f16', 'ggml-whisper-turbo-zhtw-r8.1-f16.bin', False, 'r8.1', 'f16'),
    ModelAsset('r6-q8_0', 'ggml-whisper-turbo-zhtw-r6-q8_0.bin', False, 'r6', 'q8_0'),
    ModelAsset('r6-f16', 'ggml-whisper-turbo-zhtw-r6-f16.bin', False, 'r6', 'f16'),
    ModelAsset('r4-q8_0', 'ggml-whisper-turbo-zhtw-r4-q8_0.bin', False, 'r4', 'q8_0'),
    ModelAsset('r4-f16', 'ggml-whisper-turbo-zhtw-r4-f16.bin', False, 'r4', 'f16'),
    ModelAsset('q8_0', 'ggml-whisper-turbo-zhtw-r3.2-q8_0.bin', False, 'r3.2', 'q8_0'),
    ModelAsset('f16', 'ggml-whisper-turbo-zhtw-r3.2-f16.bin', False, 'r3.2', 'f16'),
)

# The live preview's encoder adapters (#208), one per round that has one: a small GGUF file that fits
# only the models of its round (the server checks a fingerprint), in any precision. THE mapping from a
# model to its adapter: a round without an entry has no preview. An adapter's name is not a model name
# (`is_model_name`), so one in the models folder is never taken for a model.
#
# It is downloaded, verified and listed as a model is (#235), so it has the fields of a ModelAsset
# that code reads (key, file, recommended, round, variant). `tag`: its own GitHub release. `size`: the
# bytes of the published file (a release's file never changes), to say before the release was asked.
#
# `older` (#308): earlier files of the same adapter that still work, each with the precisions it
# lists. A release's file never changes, so an adapter that fits one more model file is a new file
# in a new release, and the old one keeps its pinned SHA-256 here: it is verified without asking
# any release, never downloaded again, and deleted with the row.
OlderAdapter = collections.namedtuple('OlderAdapter', 'file sha256 variants')
AdapterAsset = collections.namedtuple('AdapterAsset', 'key file recommended round variant tag size older',
                                      defaults=((),))
ADAPTER_ASSETS = (
    AdapterAsset('r7.1-preview', 'whisper-turbo-zhtw-r7.1-blockcausal1-adapter-v2.gguf', False, 'r7.1',
                 'preview', 'models-whisper-turbo-zhtw-r7.1-blockcausal1-v2', 47217472, (
                     OlderAdapter('whisper-turbo-zhtw-r7.1-blockcausal1-adapter.gguf',
                                  '4c9115cfe37f00c6f2d01d93689496b2a8bb708f8c9d8a0a6d916c3bbec81678',
                                  ('f16', 'q8_0')),)),
    AdapterAsset('r6-preview', 'whisper-turbo-zhtw-r6-blockcausal1-adapter.gguf', False, 'r6',
                 'preview', 'models-whisper-turbo-zhtw-r6-blockcausal1', 47217376),
)


def is_adapter(spec):
    return isinstance(spec, AdapterAsset)


def is_older_adapter(path):
    """Whether the file at `path` carries the name of an `older` preview adapter: nothing is ever
    downloaded into that name, its bytes are those of an earlier release (#308)."""
    name = os.path.basename(path or '')
    return any(older.file == name for adapter in ADAPTER_ASSETS for older in adapter.older)


def asset_by_key(key):
    """The ModelAsset or AdapterAsset with this key, or None."""
    return next((a for a in MODEL_ASSETS + ADAPTER_ASSETS if a.key == key), None)


def downloadable_assets():
    """Every file the app can download, as the model list shows them: the rounds newest first, each
    round's models and after them the preview adapter that fits all of them."""
    specs = []
    for rnd in ROUNDS:
        adapter = adapter_asset(rnd.key)
        specs += [*assets_of(rnd.key), *([adapter] if adapter else [])]
    return specs


# -- which file is recommended on this computer (#272) -------------------------------------------

NO_CARD_VARIANT = 'q6_k'        # recommended where there is no discrete graphics card
_server_without_card = False    # what the running whisper-server's start-up log said


def note_server_device(without_card):
    """The whisper.cpp backend says what the server it just started computes on: True for the
    processor or an integrated GPU. False again when that server is closed."""
    global _server_without_card
    _server_without_card = bool(without_card)


def recommended_asset(model_options=None, listing=None):
    """THE recommended model file: the newest round's `recommended` one (q8_0); its q6_k one where
    there is no discrete graphics card, which is so when the device setting of `model_options` is
    'cpu' or the running server said so. Nothing is probed: with nothing known it is q8_0. Also
    q8_0 when a `listing` is given that does not carry the q6_k file."""
    newest = assets_of(NEWEST.key)
    usual = next(a for a in newest if a.recommended)
    section = (model_options or {}).get('whispercpp') or {}
    if not (_server_without_card or section.get('device') == 'cpu'):
        return usual
    small = next((a for a in newest if a.variant == NO_CARD_VARIANT), usual)
    if listing is not None and all(m.key != small.key for m in listing.models):
        return usual
    return small


def adapter_asset(round_key):
    """The AdapterAsset of a round, or None."""
    return next((a for a in ADAPTER_ASSETS if a.round == round_key), None)


def round_of(spec):
    """The ModelRound a ModelAsset belongs to."""
    return next(r for r in ROUNDS if r.key == spec.round)


def is_newest(spec):
    return spec.round == NEWEST.key


def is_beside(spec):
    """Whether the file is of a round that is offered beside the recommended one (BESIDE)."""
    return spec.round in BESIDE


def assets_of(round_key):
    """The MODEL_ASSETS of one round, in order."""
    return tuple(a for a in MODEL_ASSETS if a.round == round_key)


def bundle_asset(variant=FULL_VARIANT):
    """The asset the full MSI bundles for `variant`: the newest round's."""
    return next((a for a in assets_of(NEWEST.key) if a.variant == variant), None)

# --- the names the same model had before #42 (breeze-turbo r3.2), recognised for ever ----------
# Installed 0.2.0 binaries carry these names as constants: they read the release LEGACY_MODELS_TAG
# (which is never changed, docs/model-rename-design.md), and their full MSIs and downloads left
# files under these names in users' models folders, and their default config names
# LEGACY_BUNDLED_RELATIVES. The bytes are identical to the new names', so a file under an old name
# IS the model: it is found, verified against the new SHA256SUMS.txt and never downloaded again.
# No file is renamed and no config is rewritten (#42, decisions 4 and 5).
LEGACY_MODELS_TAG = 'models-r32'
LEGACY_BUNDLED_FILES = ('ggml-breeze-turbo-r32.bin',)
LEGACY_BUNDLED_RELATIVES = tuple('models/' + name for name in LEGACY_BUNDLED_FILES)
LEGACY_FILES = {
    'q8_0': ('ggml-breeze-turbo-r32-q8_0.bin',),
    'f16': ('ggml-breeze-turbo-r32-f16.bin',),
}


def asset_names(spec):
    """Every file name the file of `spec` has had: the current one first. A preview adapter has
    those of its `older` files (#308); of the models only those of LEGACY_ROUND had an earlier name
    (#42): a later round never did."""
    if is_adapter(spec):
        return (spec.file, *(older.file for older in spec.older))
    if spec.round != LEGACY_ROUND:
        return (spec.file,)
    return (spec.file,) + LEGACY_FILES.get(spec.variant, ())


def short_name(spec):
    """The name the settings' model list shows (0.2.1 #65): the release and the variant of the
    file name, 'r3.2 q8_0' for ggml-whisper-turbo-zhtw-r3.2-q8_0.bin."""
    stem = spec.file[:-len('.bin')] if spec.file.endswith('.bin') else spec.file
    return ' '.join(stem.split('-')[-2:])


def catalogue_key(path, frozen=None, executable=None):
    """The MODEL_ASSETS key of the model file at `path` by its name (current or legacy), or
    the variant of an rc.5 full install's bundled model; None for any other file."""
    if not path:
        return None
    name = os.path.basename(path)
    for spec in MODEL_ASSETS:
        if name in asset_names(spec):
            return spec.key
    if any(_same_path(path, b) for b in bundled_model_paths(frozen, executable)):
        bundled = _bundled_asset(frozen, executable, name)
        return bundled.key if bundled else None
    return None


def asset_of(path):
    """The ModelAsset of the model file at `path` (`catalogue_key`), or None."""
    key = catalogue_key(path)
    return next((a for a in MODEL_ASSETS if a.key == key), None) if key else None

# Free space kept beyond the model itself while downloading or copying one.
DISK_SLACK = 256 * 1024 * 1024
PART_SUFFIX = '.part'


class NoModel(RuntimeError):
    """The local engine was asked to work with no model on disk (a normal state; the caller
    shows `no_model_notice()`)."""


# --- where models live ----------------------------------------------------------------------

def model_dirs(environ=None):
    """
    EVERY folder a model may be in (#44, docs/project-rename-design.md A14), the one in use
    first: the models folder of %LOCALAPPDATA%\\WhisperWriter, or of the new-name folder where
    only that exists (app_paths.app_dir_candidates); where LOCALAPPDATA is unset (Linux) the
    same under the app's data dir (app_paths.user_data_dir_candidates). While the new name still
    equals the legacy one this is a single folder. Never inside the install dir.

    The single entry for "where can a model be": everything that SEARCHES (resolve_model,
    local_candidates, is_installed) goes through all of them; everything that WRITES (a
    download, the bundled-model copy) uses only the first, `models_dir()`.
    """
    from whispernib import app_paths
    environ = os.environ if environ is None else environ
    local = environ.get('LOCALAPPDATA')
    parents = (app_paths.local_data_dir_candidates(local) if local
               else app_paths.user_data_dir_candidates(environ))
    return [os.path.join(parent, 'models') for parent in parents]


def models_dir(environ=None):
    """The models folder in use and the only one written to: model_dirs()[0]."""
    return model_dirs(environ)[0]


def ensure_models_dir(environ=None):
    """models_dir(), created when it is missing (0.2.1 #63: at start-up, and before the model
    path's 「瀏覽」 opens there). A failure is printed (the log) and never raised: the folder
    is only a convenience then. Returns the path either way."""
    folder = models_dir(environ)
    try:
        os.makedirs(folder, exist_ok=True)
    except OSError as e:
        print(f'Cannot create the models folder {folder}: {e}')
    return folder


def bundled_model_paths(frozen=None, executable=None):
    """Every path a bundled model may have under the install dir: the current BUNDLED_FILE first,
    then the names of LEGACY_BUNDLED_FILES (what an rc.5 full install left there)."""
    from whispernib import app_paths
    folder = os.path.join(app_paths.install_dir(frozen, executable), 'models')
    return [os.path.join(folder, name) for name in (BUNDLED_FILE,) + LEGACY_BUNDLED_FILES]


def bundled_model_path(frozen=None, executable=None):
    """Where an rc.5 full MSI put its model: <install dir>\\models\\ggml-breeze-turbo-r32.bin
    (a legacy name), or where a staged or source-tree package keeps it under BUNDLED_FILE. (rc.6
    full MSIs install it into the models directory instead; this path is still read.) The first
    of `bundled_model_paths()` that is a model file, else the current name."""
    return (_bundled_model_file(frozen, executable)
            or bundled_model_paths(frozen, executable)[0])


def _bundled_model_file(frozen=None, executable=None):
    """The first of `bundled_model_paths()` that is a model file, or None."""
    return next((p for p in bundled_model_paths(frozen, executable) if _is_model_file(p)), None)


def _same_path(a, b):
    return os.path.normcase(os.path.normpath(a)) == os.path.normcase(os.path.normpath(b))


def _is_model_file(path):
    try:
        found = os.stat(path)       # one look: the model page asks for every row (#337)
    except (OSError, ValueError):
        return False
    return stat.S_ISREG(found.st_mode) and found.st_size > 0


def is_model_name(name):
    """A file name that can be a model: ggml-*.bin, not the VAD, not a partial download."""
    return (name.startswith('ggml-') and name.endswith('.bin') and name != VAD_FILE
            and not name.startswith('ggml-silero'))


def downloaded_models(environ=None):
    """[(path, mtime)] of the models in the models directories (every one of `model_dirs()`),
    newest first."""
    found = []
    for folder in model_dirs(environ):
        try:
            names = os.listdir(folder)
        except OSError:
            continue
        for name in names:
            path = os.path.join(folder, name)
            if is_model_name(name) and _is_model_file(path):
                found.append((path, os.path.getmtime(path)))
    found.sort(key=lambda item: (-item[1], item[0]))
    return found


def _first_file(folders, names):
    paths = (os.path.join(folder, name) for folder in folders for name in names)
    return next((path for path in paths if _is_model_file(path)), None)


def find_model(spec, near=None, environ=None):
    """The file of a ModelAsset on this computer, or None: in the folder of the file `near` first
    (a model kept elsewhere may have its other precision beside it), then in model_dirs()."""
    folders = ([os.path.dirname(near)] if near else []) + model_dirs(environ)
    return _first_file(folders, asset_names(spec))


def find_adapter(adapter, environ=None, frozen=None, executable=None, variant=None):
    """The file of an AdapterAsset in the models directories, or None; then in the package's own
    models\\ folder, where the full portable zip keeps it beside its model (#208; a full MSI puts
    it in the models directory). The current file in any of them goes before an older one, and an
    older one counts only for a `variant` it lists (#308; None: any)."""
    from whispernib import app_paths
    packaged = os.path.join(app_paths.install_dir(frozen, executable), 'models')
    folders = model_dirs(environ) + [packaged]
    names = [adapter.file] + [older.file for older in adapter.older
                              if variant is None or variant in older.variants]
    return next((path for path in (_first_file(folders, (name,)) for name in names) if path), None)


def _round_rank(path):
    """The position of the file's round in ROUNDS (0 is the newest), or None for a file that is
    not one of our rounds (another model, dropped in the folder by hand)."""
    name = os.path.basename(path)
    spec = next((s for s in MODEL_ASSETS if name in asset_names(s)), None)
    if spec is None:
        return None
    return next(i for i, r in enumerate(ROUNDS) if r.key == spec.round)


def _preferred_download(downloaded):
    """The model of the models directories that is CHOSEN when no path is set (#158): the newest
    FILE, unless it is one of our rounds -- then the newest ROUND among our files, the newest
    file within that round. A full MSI installed over an older one leaves its model with the
    build's file time, so an older round downloaded afterwards must not win by its date. A model
    of another source that is the newest file was put there on purpose and wins here. But the
    choice is made only when there is none yet (#545): once one is remembered, a file that somebody
    puts into the folder changes nothing, and the guides say to choose it with 「瀏覽」."""
    newest = downloaded[0][0]
    if _round_rank(newest) is None:
        return newest
    ours = [(path, _round_rank(path)) for path, _mtime in downloaded]
    ours = [(path, rank) for path, rank in ours if rank is not None]
    best = min(rank for _path, rank in ours)
    return next(path for path, rank in ours if rank == best)   # newest first within the round


ModelChoice = collections.namedtuple('ModelChoice', 'path source')
NO_MODEL = ModelChoice(None, None)

# #545: the file name of the automatic choice, in ui-state.json and not in the settings. A download
# alone never changes the model in use
AUTOMATIC_KEY = 'automatic_model'


def _remembered(environ, frozen, executable):
    """The ModelChoice of the automatic choice remembered, or None: none yet, or its file is gone."""
    from whispernib import ui_state
    name = ui_state.read(environ).get(AUTOMATIC_KEY)
    if not (isinstance(name, str) and name == os.path.basename(name) and is_model_name(name)):
        return None
    found = _first_file(model_dirs(environ), (name,))
    if found:
        return ModelChoice(found, 'models_dir')
    for path in bundled_model_paths(frozen, executable):
        if os.path.basename(path) == name and _is_model_file(path):
            return ModelChoice(path, 'bundled')
    return None


def remember_automatic(path, environ=None):
    """The model file at `path` is the automatic choice from now on. Only the running program calls
    this, never a question about the model. A folder that cannot be written is printed, never
    raised: the choice is then made anew at the next look."""
    from whispernib import ui_state
    name = os.path.basename(path)
    if ui_state.read(environ).get(AUTOMATIC_KEY) == name:
        return
    error = ui_state.remember(AUTOMATIC_KEY, name, environ)
    if error is not None:
        print(f'models: could not remember the model in use: {error}')


def settle_automatic(configured, environ=None, frozen=None, executable=None, anew=False):
    """Remember what `resolve_model` answers for the SAVED model path `configured`, when that is
    the automatic choice (#545). `anew`: the user has just gone back to 「自動」. A chosen file, or
    no model at all, leaves the memory as it is."""
    choice = resolve_model(configured, environ, frozen, executable, anew)
    if choice.source in ('models_dir', 'bundled'):
        remember_automatic(choice.path, environ)
    return choice


def resolve_model(configured, environ=None, frozen=None, executable=None, anew=False):
    """
    The model in use: ModelChoice(path, source), or (None, None) when there is none.

    1. 'configured': model_options.whispercpp.model_path, when it is a file. The shipped default
       config names the bundled file (BUNDLED_RELATIVE, or a LEGACY_BUNDLED_RELATIVES value in a
       config an older version wrote); that is "not set", not a choice, or a downloaded model
       could never win over it. ~ and %VAR% are expanded, a relative path is relative to the
       install dir (app_paths.resolve_install_path).
    2. The automatic choice remembered (#545, `settle_automatic`), while its file is there; its
       source is 'models_dir' or 'bundled'. Skipped with `anew`.
    3. 'models_dir': the newest model in the models directory -- what the user downloaded last
       (or dropped there by hand), under any name; among our own rounds the newest ROUND wins,
       not the newest file (#158, `_preferred_download`).
    4. 'bundled': the model of the full MSI.

    It writes nothing.
    """
    from whispernib import app_paths
    if configured:
        path = app_paths.resolve_install_path(configured, frozen, executable)
        if (not any(_same_path(path, b) for b in bundled_model_paths(frozen, executable))
                and _is_model_file(path)):
            return ModelChoice(path, 'configured')
    if not anew:
        kept = _remembered(environ, frozen, executable)
        if kept:
            return kept
    downloaded = downloaded_models(environ)
    if downloaded:
        return ModelChoice(_preferred_download(downloaded), 'models_dir')
    bundled = _bundled_model_file(frozen, executable)
    if bundled:
        return ModelChoice(bundled, 'bundled')
    return NO_MODEL


def is_default_path(configured, frozen=None, executable=None):
    """Whether a model_path value is the shipped default, a path of the bundled model, which
    `resolve_model` reads as "not set" (#158)."""
    if not configured:
        return False
    from whispernib import app_paths
    path = app_paths.resolve_install_path(configured, frozen, executable)
    return any(_same_path(path, b) for b in bundled_model_paths(frozen, executable))


def configured_model_path(model_options):
    return ((model_options or {}).get('whispercpp') or {}).get('model_path')


def model_missing(model_options, environ=None, frozen=None, executable=None):
    """True when the app would run the local whisper.cpp engine and there is no model for it.
    API mode and the other backends never need one."""
    options = model_options or {}
    if options.get('use_api'):
        return False
    if (options.get('local') or {}).get('backend') != 'whispercpp':
        return False
    return resolve_model(configured_model_path(options), environ, frozen, executable).path is None


def no_model_notice():
    """The notice an activation shows instead of recording."""
    from whispernib.i18n import translate
    return translate('models', 'Please download a model first, or switch to API mode in Settings')


# --- the models release ---------------------------------------------------------------------

class RemoteModel(collections.namedtuple('RemoteModel', 'spec asset size sums packed',
                                         defaults=(None, None))):
    """One model of a models release: its constant entry, the GitHub asset, the size in bytes
    (of the model, also when a smaller packed copy travels) and the SHA256SUMS.txt asset of ITS
    release (each round has its own; None where a caller builds one by hand, then `Listing.sums`
    is used). `packed`: the asset of its packed copy (#274), or None."""
    __slots__ = ()

    @property
    def key(self):
        return self.spec.key

    @property
    def file(self):
        return self.spec.file

    @property
    def recommended(self):
        return self.spec.recommended

    @property
    def description(self):
        return self.describe()

    def describe(self, model_options=None, listing=None):
        """The sentence about this file; the arguments are `recommended_asset`'s, which decides
        whether it starts with "Recommended"."""
        from whispernib.i18n import translate
        if is_beside(self.spec):
            return translate('models', 'For people who keep a word list: finds the listed names more '
                                       'often, but may write a listed word that only sounds the '
                                       'same. Without a word list, stay with {newest}').format(
                newest=NEWEST.key)
        if not is_newest(self.spec):
            return translate('models', 'An older round; {newest} is the newer one').format(
                newest=NEWEST.key)
        recommended = recommended_asset(model_options, listing).key == self.spec.key
        if self.spec.variant == 'q8_0':
            if not recommended:
                return translate('models', 'Smaller and faster than f16, accurate enough for '
                                           'everyday dictation')
            return translate('models', 'Recommended: smaller and faster, accurate enough for '
                                       'everyday dictation')
        if self.spec.variant == 'q6_k':
            if recommended:
                return translate('models', 'Recommended: this computer transcribes on the '
                                           'processor or an integrated graphics chip. This file '
                                           'is faster, and as far as we could measure just as '
                                           'accurate')
            return translate('models', 'For computers without a graphics card: faster on the '
                                       'processor, and just as accurate as far as we could measure')
        if self.spec.variant == 'f16':
            return translate('models', 'More accurate, but larger: needs about 0.7 GB more GPU '
                                       'memory')
        return ''


# models: every RemoteModel of every round listed, newest round first; sums: the SHA256SUMS.txt
# asset of the first release that answered (a RemoteModel carries its own)
# offline (#233): at least one release came from the stored copy because GitHub could not be reached
# adapters (#235): a RemoteModel per preview adapter whose release could be read
class Listing(collections.namedtuple('Listing', 'models sums offline adapters',
                                     defaults=(False, ()))):
    __slots__ = ()

    @property
    def files(self):
        """Everything that can be downloaded: the models, then the adapters."""
        return [*self.models, *self.adapters]


def _release_assets(release):
    """{name: asset} of the uploaded assets of a release JSON; UpdateError for a wrong shape."""
    from whispernib import updater
    from whispernib.i18n import translate
    if not isinstance(release, dict) or not isinstance(release.get('assets'), list):
        raise updater.UpdateError(translate(
            'models', 'GitHub returned a model release of the wrong shape'))
    return {a.get('name'): a for a in release['assets']
            if isinstance(a, dict) and a.get('state', 'uploaded') == 'uploaded'}


def list_models(release, specs=None):
    """
    The downloadable models of a GitHub release JSON: Listing(models, sums asset).

    Only the assets of `specs` (default: every MODEL_ASSETS entry, so the release of any one
    round lists that round's, the names being distinct) are offered, in their order, and only
    once uploaded; the VAD, the checksums and anything else in the release are not. A model whose
    current name is not in the release is offered under a legacy name of it (`asset_names`) -- the
    release LEGACY_MODELS_TAG lists the same models that way -- and is still saved under the
    current name. A release without SHA256SUMS.txt offers nothing (a download that cannot be
    verified is not offered). Raises UpdateError for the wrong shape, no checksums or no model.
    """
    from whispernib import packed_model
    from whispernib import updater
    from whispernib.i18n import translate
    assets = _release_assets(release)
    sums = assets.get(SUMS_FILE)
    if sums is None:
        raise updater.UpdateError(translate(
            'models', 'The models release has no SHA256SUMS.txt, so no model can be verified'))
    found = []
    for spec in (MODEL_ASSETS if specs is None else specs):
        name = next((n for n in asset_names(spec) if n in assets), None)
        if name is not None:
            found.append(RemoteModel(spec, assets[name], int(assets[name].get('size') or 0), sums,
                                     assets.get(name + packed_model.SUFFIX)))
    if not found:
        raise updater.UpdateError(translate('models', 'The models release lists no model'))
    return Listing(found, sums)


def fetch_listing(client, cache=None):
    """
    The Listing of every round's release (ROUNDS, newest first), through the updater's client
    (token, redirects): the models of all of them, so the list shows the newest round recommended
    and the older ones beside it.

    A round whose release cannot be read (not published, no network for that one) is left out and
    printed; the listing is an error only when NO round could be listed (the first round's error,
    which is the one that names the newest release). The preview adapters (#235) have a release each
    and are left out in the same way: a listing without them is a good listing.

    With a `cache` (a ResponseCache, #233) each release is a conditional request, and a release
    that could not be fetched for want of a network comes from the stored copy: the Listing is
    then `offline`.
    """
    listings, errors, how = [], [], []

    def read(tag, specs):
        """[the Listing of one release], or [] when it cannot be read."""
        try:
            release = (client.release_by_tag(tag) if cache is None
                       else client.release_by_tag(tag, cache=cache, how=how))
            return [list_models(release, specs)]
        except Exception as e:        # noqa: BLE001 -- one release failing must not hide the others
            print(f'models: release {tag} could not be listed: {type(e).__name__}: {e}')
            errors.append(e)
            return []

    for rnd in ROUNDS:
        listings += read(rnd.tag, assets_of(rnd.key))
    if not listings:
        raise errors[0]
    adapters = [m for a in ADAPTER_ASSETS for lst in read(a.tag, (a,)) for m in lst.models]
    return Listing([m for lst in listings for m in lst.models], listings[0].sums,
                   'offline' in how, tuple(adapters))


def fetch_release_of(client, spec, cache=None):
    """The Listing of the one release that the file `spec` is in, for a file that `fetch_listing` left
    out (#473). It raises what `fetch_listing` only prints."""
    tag, specs = ((spec.tag, (spec,)) if is_adapter(spec) else
                  (next(r.tag for r in ROUNDS if r.key == spec.round), assets_of(spec.round)))
    return list_models(client.release_by_tag(tag) if cache is None
                       else client.release_by_tag(tag, cache=cache, how=[]), specs)


def with_release(listing, more):
    """`listing` with what `fetch_release_of` found, in the order of the catalogue."""
    found = {remote.key: remote for remote in [*listing.files, *more.models]}
    ordered = [found[spec.key] for spec in downloadable_assets() if spec.key in found]
    return listing._replace(models=[r for r in ordered if not is_adapter(r.spec)],
                            adapters=tuple(r for r in ordered if is_adapter(r.spec)))


def is_installed(remote, environ=None):
    """Whether a models directory (any of `model_dirs()`) already holds this model, under its
    current name or a legacy one (`asset_names`)."""
    return any(_is_model_file(os.path.join(folder, name))
               for folder in model_dirs(environ) for name in asset_names(remote.spec))


# --- what is already on this computer, and whether it is the release's file (rc.6 item 16) ----

def sha256_file(path, cancel=None, block=1 << 22, progress=None):
    """The SHA-256 hex digest of a file, or None when `cancel` (a threading.Event) was set
    between two blocks. Reads in blocks: a model is 0.8-1.5 GB. `progress(done, total)` (bytes)
    is called after each block (#233: the row being hashed shows a percentage)."""
    h = hashlib.sha256()
    total = os.path.getsize(path) if progress is not None else 0
    done = 0
    with open(path, 'rb') as f:
        for chunk in iter(lambda: f.read(block), b''):
            if cancel is not None and cancel.is_set():
                return None
            h.update(chunk)
            if progress is not None:
                done += len(chunk)
                progress(done, total)
    return h.hexdigest()


# --- small state files (#233): read whole, written whole and atomically ----------------------

def read_json_dict(path):
    """The dict in the JSON file `path`; {} when it is missing, unreadable, corrupt or not a
    dict (a state file is never a reason for an error)."""
    if not path:
        return {}
    try:
        with open(path, encoding='utf-8') as f:
            data = json.load(f)
    except (OSError, ValueError):
        return {}
    return data if isinstance(data, dict) else {}


def write_json_atomic(path, data):
    """Write `data` to `path` through a temporary file in the same folder and one rename, so a
    reader sees the old file or the new one, never half of one. False (and the old file left
    as it was) when it cannot be written."""
    tmp = None
    try:
        folder = os.path.dirname(path) or '.'
        os.makedirs(folder, exist_ok=True)
        fd, tmp = tempfile.mkstemp(prefix=os.path.basename(path) + '.', suffix='.tmp', dir=folder)
        with os.fdopen(fd, 'w', encoding='utf-8') as f:
            json.dump(data, f, indent=1, ensure_ascii=False)
        os.replace(tmp, path)
        return True
    except OSError as e:
        print(f'models: could not write {os.path.basename(path)}: {type(e).__name__}')
        if tmp is not None:
            try:
                os.remove(tmp)
            except OSError:
                pass
        return False


def _store_path(store):
    return store() if callable(store) else store


class DigestCache:
    """SHA-256 digests of files, kept by (path, size, modification time): a file that did not
    change is not hashed again (hashing a model takes seconds). Thread-safe; `hasher(path,
    cancel)` is the hashing function (tests count its calls; one with a true `progress`
    attribute also gets `progress=`). A cancelled or failed hash is not stored. Two threads
    asking for the same new file may both hash it; the answer is the same.

    #233: with a `store` (a path, or a function returning one), the digests outlive the
    process: one entry per normalised path with its size and mtime_ns, read on first use and
    written atomically after each new digest. A file whose size or mtime changed is hashed
    again; a corrupt or unreadable store is an empty one. `record()` takes a digest computed
    elsewhere (the download's own check), so a fresh download is never hashed a second time."""

    def __init__(self, hasher=None, store=None):
        self._hasher = hasher or sha256_file
        self._progressive = hasher is None or bool(getattr(hasher, 'progress', False))
        self._store = store
        self._lock = threading.Lock()
        self._save_lock = threading.Lock()
        self._digests = {}              # (normalised path, size, mtime_ns) -> digest
        self._loaded = store is None

    @staticmethod
    def _key(path):
        st = os.stat(path)
        return os.path.normcase(os.path.abspath(path)), st.st_size, st.st_mtime_ns

    def load(self):
        """Read the store now (a worker does, so that the GUI thread never reads the file)."""
        self._load()

    def _load(self):
        """Read the store once (outside the lock: it is a file read); entries of the wrong
        shape are skipped."""
        if self._loaded:
            return
        data = read_json_dict(_store_path(self._store))
        entries = data.get('files') if isinstance(data.get('files'), dict) else {}
        found = {}
        for path, entry in entries.items():
            if not isinstance(entry, dict):
                continue
            size, mtime, digest = entry.get('size'), entry.get('mtime_ns'), entry.get('sha256')
            if (isinstance(size, int) and isinstance(mtime, int) and isinstance(digest, str)
                    and len(digest) == 64):
                found[(path, size, mtime)] = digest.lower()
        with self._lock:
            if not self._loaded:
                for key, digest in found.items():
                    self._digests.setdefault(key, digest)
                self._loaded = True

    def _save(self):
        if self._store is None:
            return
        with self._save_lock:
            with self._lock:
                files = {path: {'size': size, 'mtime_ns': mtime, 'sha256': digest}
                         for (path, size, mtime), digest in self._digests.items()}
            write_json_atomic(_store_path(self._store), {'version': 1, 'files': files})

    def _put(self, key, value):
        with self._lock:
            # one entry per file: an older size/mtime of the same path is gone for good
            for old in [k for k in self._digests if k[0] == key[0] and k != key]:
                del self._digests[old]
            changed = self._digests.get(key) != value
            self._digests[key] = value
        if changed:
            self._save()

    def known(self, path):
        """The digest of `path` as it is now, if it was hashed (or recorded) before; else None.
        Never hashes: one stat."""
        self._load()
        try:
            key = self._key(path)
        except OSError:
            return None
        with self._lock:
            return self._digests.get(key)

    def digest(self, path, cancel=None, progress=None):
        known = self.known(path)
        if known is not None:
            return known
        try:
            key = self._key(path)
            if progress is not None and self._progressive:
                value = self._hasher(path, cancel, progress=progress)
            else:
                value = self._hasher(path, cancel)
        except OSError:
            return None
        if value is not None:
            try:
                after = self._key(path)
            except OSError:
                return None
            if after == key:            # changed while it was read: the digest is of neither
                self._put(key, value)
        return value

    def record(self, path, digest):
        """Remember `digest` for `path` as it is now (a download that was just verified)."""
        if not digest:
            return
        self._load()
        try:
            key = self._key(path)
        except OSError:
            return
        self._put(key, digest.lower())

    def forget(self, path):
        """Hash `path` again next time (the user asked for a new check)."""
        self._load()
        norm = os.path.normcase(os.path.abspath(path))
        with self._lock:
            gone = [k for k in self._digests if k[0] == norm]
            for k in gone:
                del self._digests[k]
        if gone:
            self._save()


def _default_digest_store():
    from whispernib import app_paths
    return app_paths.model_digests_path()


# the one the app uses: reopening the list does not rehash, and neither does a restart (#233)
DIGESTS = DigestCache(store=_default_digest_store)


class ResponseCache:
    """The bodies of the models releases and of their SHA256SUMS.txt as last fetched, with the
    ETag / Last-Modified they came with (#233). `updater.Updater` sends them back as
    If-None-Match / If-Modified-Since, and a 304 reuses the stored body; with no network the
    stored body is used and the answer says so. Thread-safe; with a `store` (a path, or a
    function returning one) the entries outlive the process (read on first use, written
    atomically after each change; a corrupt store is an empty one). `counts` says how each
    request ended: 'fetched', 'not_modified', 'reused' (no request at all), 'offline'."""

    def __init__(self, store=None):
        self._store = store
        self._lock = threading.Lock()
        self._save_lock = threading.Lock()
        self._entries = {}
        self._loaded = store is None
        self.counts = collections.Counter()

    def load(self):
        """Read the store now (on a worker)."""
        self._load()

    def _load(self):
        if self._loaded:
            return
        data = read_json_dict(_store_path(self._store))
        entries = data.get('entries') if isinstance(data.get('entries'), dict) else {}
        found = {k: v for k, v in entries.items()
                 if isinstance(v, dict) and isinstance(v.get('body'), str)}
        with self._lock:
            if not self._loaded:
                for k, v in found.items():
                    self._entries.setdefault(k, v)
                self._loaded = True

    def get(self, key):
        """A copy of the entry stored under `key` (a URL, or 'asset:<id>'), or None."""
        self._load()
        with self._lock:
            entry = self._entries.get(key)
            return dict(entry) if entry is not None else None

    def put(self, key, body, etag=None, last_modified=None, **extra):
        self._load()
        entry = {'body': body, 'etag': etag, 'last_modified': last_modified, **extra}
        with self._lock:
            if self._entries.get(key) == entry:
                return
            self._entries[key] = entry
        if self._store is None:
            return
        with self._save_lock:
            with self._lock:
                entries = dict(self._entries)
            write_json_atomic(_store_path(self._store), {'version': 1, 'entries': entries})

    def entries(self):
        self._load()
        with self._lock:
            return {k: dict(v) for k, v in self._entries.items()}

    def count(self, how):
        with self._lock:
            self.counts[how] += 1


def conditional_headers(entry):
    """If-None-Match / If-Modified-Since for a stored entry (none for None)."""
    headers = {}
    if entry:
        if entry.get('etag'):
            headers['If-None-Match'] = entry['etag']
        if entry.get('last_modified'):
            headers['If-Modified-Since'] = entry['last_modified']
    return headers


def _default_release_store():
    from whispernib import app_paths
    return app_paths.release_cache_path()


# the one the app uses (#233)
RELEASE_CACHE = ResponseCache(store=_default_release_store)

LocalCheck = collections.namedtuple('LocalCheck', 'state path')
# state: 'absent' (no local file), 'verified' (a file hashes to the release's digest),
# 'mismatch' (files are there and none does), 'unverified' (a file is there but the release
# has no digest to compare it with: no sums, or none for this name)


def local_candidates(remote, environ=None, frozen=None, executable=None, bundled=None):
    """The files that may be `remote` on this computer: its names in the models directories
    (every one of `model_dirs()`, the one in use first; in each the current name first, then the
    legacy ones, `asset_names`) and the model an rc.5 full install keeps under the install dir
    (when its variant.txt names this model). A preview adapter is where `find_adapter` looks
    (#208: the full portable zip keeps it under the install dir). Only non-empty files. `bundled`: what
    `bundled_here` said, for a caller that asks about many models."""
    found = []
    folders = model_dirs(environ)
    if is_adapter(remote.spec):
        from whispernib import app_paths
        folders = folders + [os.path.join(app_paths.install_dir(frozen, executable), 'models')]
    for folder in folders:
        for name in asset_names(remote.spec):
            path = os.path.join(folder, name)
            if _is_model_file(path):
                found.append(path)
    path, key = bundled if bundled is not None else bundled_here(frozen, executable)
    if key == remote.key and not any(_same_path(path, p) for p in found):
        found.append(path)
    return found


def bundled_here(frozen=None, executable=None):
    """(path, MODEL_ASSETS key) of the model under the install dir; (None, None) when there is none, or when
    its variant.txt names no model."""
    path = _bundled_model_file(frozen, executable)
    asset = _bundled_asset(frozen, executable, os.path.basename(path)) if path else None
    return (path, asset.key) if asset is not None else (None, None)


SUMS_KIND = 'sums'          # a ResponseCache entry that is a SHA256SUMS.txt (stored_expected)


def _sums_assets(listing):
    assets, seen = [], set()
    for asset in [m.sums for m in listing.files if m.sums] + [listing.sums]:
        ident = asset.get('id') if asset is not None and asset.get('id') is not None else id(asset)
        if asset is not None and ident not in seen:
            seen.add(ident)
            assets.append(asset)
    return assets


def _stored_copy_is_current(entry, asset):
    """Whether a stored SHA256SUMS.txt is the asset the release lists now, without asking:
    GitHub lists each asset's own SHA-256 (`digest`), else the same upload time and size."""
    if not entry:
        return False
    listed = asset.get('digest')
    if isinstance(listed, str) and listed.startswith('sha256:'):
        body = entry['body'].encode('utf-8')
        return listed[len('sha256:'):].lower() == hashlib.sha256(body).hexdigest()
    return (asset.get('updated_at') is not None and entry.get('updated_at') == asset.get('updated_at')
            and entry.get('size') == asset.get('size'))


def _sums_text(client, asset, cache, how):
    """One SHA256SUMS.txt: the stored copy when the release still lists the same one (no
    request), else a conditional request (a 304 reuses it); with no network the stored copy."""
    from whispernib import updater
    if cache is None:
        with client.open_asset(asset) as r:
            return r.read(1 << 20).decode('utf-8', 'replace')
    key = f'asset:{asset.get("id")}'
    entry = cache.get(key)
    if _stored_copy_is_current(entry, asset):
        cache.count('reused')
        how.append('reused')
        return entry['body']
    try:
        with client.open_asset(asset, extra=conditional_headers(entry)) as r:
            text = r.read(1 << 20).decode('utf-8', 'replace')
            headers = getattr(r, 'headers', None) or {}
            etag, modified = headers.get('ETag'), headers.get('Last-Modified')
    except updater.HttpStatusError as e:
        if e.code != 304 or entry is None:
            raise
        cache.count('not_modified')
        how.append('not_modified')
        return entry['body']
    except updater.UpdateError:
        if entry is None:
            raise
        print(f'models: {asset.get("name")} could not be fetched; using the stored copy')
        cache.count('offline')
        how.append('offline')
        return entry['body']
    cache.put(key, text, etag, modified, kind=SUMS_KIND, name=asset.get('name'),
              updated_at=asset.get('updated_at'), size=asset.get('size'))
    cache.count('fetched')
    how.append('fetched')
    return text


def fetch_expected(client, listing, cache=None, how=None):
    """{file name: sha256} from the SHA256SUMS.txt of every release of the listing (each round
    has its own, and its own file names, so the union loses nothing), through the updater's
    client. With a `cache` (#233) a SHA256SUMS.txt is requested only when the release lists a
    different one than the stored copy (`how`, a list, gets 'reused', 'not_modified',
    'fetched' or 'offline' per file)."""
    from whispernib import updater
    how = [] if how is None else how
    expected = {}
    for asset in _sums_assets(listing):
        expected.update(updater.parse_sums(_sums_text(client, asset, cache, how)))
    return expected


def stored_expected(cache):
    """{file name: sha256} from every SHA256SUMS.txt the cache holds: what the list compares
    with before (or without) the network answering (#233). {} when it holds none."""
    from whispernib import updater
    expected = {}
    for entry in cache.entries().values():
        if entry.get('kind') == SUMS_KIND:
            expected.update(updater.parse_sums(entry['body']))
    return expected


def verdict(remote, expected, digests):
    """The LocalCheck of `remote` from digests already known: `digests` is [(path, sha256 or
    None)] of its local candidates, in `local_candidates` order (None: not hashed, or not
    readable). `expected` is {name: sha256}, or None when the sums could not be had. One file
    that matches is enough for 'verified' (its path is reported)."""
    paths = [p for p, _d in digests]
    if not paths:
        return LocalCheck('absent', None)
    if not any(_wanted_digest(remote.spec, path, expected) for path in paths):
        return LocalCheck('unverified', paths[0])
    hashed = False
    for path, digest in digests:
        if digest is None:
            continue
        hashed = True
        want = _wanted_digest(remote.spec, path, expected)
        if want and digest == want.lower():
            return LocalCheck('verified', path)
    return LocalCheck('mismatch', paths[0]) if hashed else LocalCheck('absent', None)


def _wanted_digest(spec, path, expected):
    """The SHA-256 the file at `path` has to have to be the file of `spec`, or None when nothing
    says. An older preview adapter (#308) has its own, pinned in the catalogue; every other file
    the release's digest under the current name, else under a legacy one (the same bytes)."""
    if is_adapter(spec):
        name = os.path.basename(path)
        pinned = next((older.sha256 for older in spec.older if older.file == name), None)
        if pinned:
            return pinned
    expected = expected or {}
    return next((expected[n] for n in asset_names(spec) if expected.get(n)), None)


def check_local(remote, expected, cache=None, environ=None, frozen=None, executable=None,
                cancel=None):
    """The LocalCheck of `remote`: hash every candidate (through `cache`) and compare with
    `expected` ({name: sha256}, or None when the sums could not be had). One file that matches
    is enough for 'verified' (its path is reported)."""
    cache = DIGESTS if cache is None else cache
    paths = local_candidates(remote, environ, frozen, executable)
    if not paths:
        return LocalCheck('absent', None)
    if not any(_wanted_digest(remote.spec, path, expected) for path in paths):
        return LocalCheck('unverified', paths[0])
    digests = []
    for path in paths:
        digest = cache.digest(path, cancel)
        digests.append((path, digest))
        if digest is not None and verdict(remote, expected, digests).state == 'verified':
            break
    return verdict(remote, expected, digests)


KEEP_PARTS_S = 14 * 24 * 3600       # how long an interrupted download waits to be taken up (#274)


def _own_file_names():
    """Every file name the program itself writes into a models directory."""
    return {BUNDLED_FILE, *(name for asset in MODEL_ASSETS + ADAPTER_ASSETS
                            for name in asset_names(asset))}


def _installed_since(final, note, noted_at, digests):
    """Whether `final` is the file that the part with this `note` was to become. Its digest says
    so where it is known, and a damaged file that is being replaced is then no reason to drop the
    part. Else a file of the right size that is newer than the part."""
    known = digests.known(final) if digests is not None else None
    if known is not None:
        return known == note['asset'].get('sha256')
    try:
        there = os.stat(final)
    except OSError:
        return False
    return there.st_size == note['asset']['size'] and there.st_mtime > noted_at


def remove_partial_files(folder, keep=None, digests=None, now=None):
    """
    Delete the interrupted downloads in `folder` that nobody will take up again (#274): the model
    is here by now, the last byte came more than KEEP_PARTS_S ago, or there is no note that says
    what the bytes are (a crash; a version before 0.4.0). `keep` is the file name about to be
    downloaded, whose part is used now. A part that another download is writing stays, and so does
    one without a note under a name that is not the program's: another program's file.
    """
    from whispernib import resumable
    now = time.time() if now is None else now
    try:
        names = os.listdir(folder)
    except OSError:
        return
    # of `x.part.json` and its like the first suffix that fits is the longest one
    of = {name[:-len(suffix)] for name in names
          for suffix in [next((s for s in resumable.SUFFIXES if name.endswith(s)), None)] if suffix}
    for name in sorted(of - {keep}):
        final = os.path.join(folder, name)
        note = resumable.read_note(final)
        if note is None:
            if name in _own_file_names():
                resumable.discard(final)
            continue
        try:
            noted_at = os.path.getmtime(final + resumable.NOTE_SUFFIX)
        except OSError:
            continue                    # its download has just ended
        if now - noted_at > KEEP_PARTS_S or _installed_since(final, note, noted_at, digests):
            resumable.discard(final)


def download_model(client, listing, remote, dest_dir=None, progress=None, cancel=None,
                   disk_usage=shutil.disk_usage, name=None, digests=None, retrying=None,
                   fell_back=None):
    """
    Download `remote` into the models directory and return its path.

    `digests` (a DigestCache, #233) records the SHA-256 the download was verified with, under
    the final file as it lies on disk, so the model list never hashes a fresh download again.

    `name` (#62) is the file name to give it instead of `remote.file`: a corrupt model is
    replaced in place, under the name (and in the folder) it has, so the configured path stays
    right. Partial downloads are swept only from a models directory the program owns, not from
    a folder the user pointed the model path at.

    The bytes go to <name>.part, are checked against the release's SHA256SUMS.txt and renamed
    over the final name in one step; until then a model that was already there is untouched.
    #274 (resumable.py): a connection that breaks is taken up again, `retrying()` says so, and
    after an error or the end of the program the part stays for the next time. A cancel, and a
    mismatch of the whole file, remove it. Where the release has a packed copy, that one travels and
    is unpacked while it comes; `progress` counts its bytes. If it is damaged, `fell_back()` says so
    and the model itself is downloaded from zero.
    Raises updater.Cancelled or updater.UpdateError; neither carries the token.
    """
    dest_dir = dest_dir or models_dir()
    os.makedirs(dest_dir, exist_ok=True)
    if name is None:
        remove_partial_files(dest_dir, keep=remote.file, digests=digests)
    final = os.path.join(dest_dir, name or remote.file)
    sums = remote.sums or listing.sums         # the release the model itself is in
    extra = {} if digests is None else {'verified': digests.record}
    return client.fetch_resumable(remote.asset, sums, final, DISK_SLACK, progress=progress,
                                  cancel=cancel, disk_usage=disk_usage, retrying=retrying,
                                  packed=remote.packed, fell_back=fell_back, **extra)


# --- the copy made before the app-only MSI replaces a full install ---------------------------

def _bundled_variant(frozen=None, executable=None):
    from whispernib import app_paths
    folder = os.path.join(app_paths.install_dir(frozen, executable), 'models')
    try:
        with open(os.path.join(folder, 'variant.txt'), encoding='utf-8-sig') as f:
            value = f.read().strip()
    except OSError:
        return None
    # #208: the full portable zip says 'portable' (ci.py, so the MSI updater stays off) and carries
    # the q8_0 model with its preview adapter; the adapter beside it tells it from the program-only
    # zip, into which a user may have put any model under that name
    if value == 'portable' and any(os.path.isfile(os.path.join(folder, name))
                                   for a in ADAPTER_ASSETS for name in asset_names(a)):
        return 'q8_0'
    return value if value in {a.variant for a in MODEL_ASSETS} else None


def _bundled_asset(frozen=None, executable=None, name=None):
    """The catalogue entry of the model bundled under the install dir (named by its variant.txt):
    a file under a legacy name is what an rc.5 install left, the round of LEGACY_ROUND; one under
    the variant-neutral BUNDLED_FILE is what the full MSI of this version stages, the newest
    round's. `name` is the file's name (default: the one `bundled_model_path` finds). None when
    variant.txt names no model."""
    variant = _bundled_variant(frozen, executable)
    if variant is None:
        return None
    if name is None:
        name = os.path.basename(bundled_model_path(frozen, executable))
    round_key = LEGACY_ROUND if name in LEGACY_BUNDLED_FILES else NEWEST.key
    return next((a for a in assets_of(round_key) if a.variant == variant), None)


def preserve_bundled_model(configured, environ=None, frozen=None, executable=None,
                           disk_usage=shutil.disk_usage, log=print):
    """
    If the model in use is the one the full MSI bundles, copy it into the models directory and
    return the copy's path; None when nothing needed copying (another model is in use, or there
    is none). The updater calls this BEFORE it runs the app-only MSI, which removes the bundled
    file: the upgrade then never leaves the user without a model.

    The copy is named after the bundled variant (ggml-whisper-turbo-zhtw-r3.2-q8_0.bin), so it is
    the same file the download would have produced; made through <name>.part and renamed. A copy
    already there with the same size, under the current name or a legacy one (`asset_names`), is
    kept as it is and not copied again. Raises updater.UpdateError (no space, a failed copy) so
    the caller can stop the upgrade; no partial file is left.
    """
    choice = resolve_model(configured, environ, frozen, executable)
    if choice.source != 'bundled':
        return None
    spec = _bundled_asset(frozen, executable, os.path.basename(choice.path))
    names = asset_names(spec) if spec else (BUNDLED_FILE,)
    folder = models_dir(environ)            # the only folder written to
    size = os.path.getsize(choice.path)
    for other in model_dirs(environ):       # a copy in either folder is kept as it is
        for name in names:
            there = os.path.join(other, name)
            if _is_model_file(there) and os.path.getsize(there) == size:
                log(f'models: {name} is already in {other}')
                return there
    name = names[0]
    final = os.path.join(folder, name)
    from whispernib import updater
    os.makedirs(folder, exist_ok=True)
    updater.check_disk_space(folder, size + DISK_SLACK, disk_usage)
    part = final + PART_SUFFIX
    log(f'models: copying the bundled model to {final} before the upgrade ({size} bytes)')
    try:
        shutil.copyfile(choice.path, part)
        os.replace(part, final)
    except OSError as e:
        updater._remove(part)
        from whispernib.i18n import translate
        raise updater.UpdateError(translate(
            'models', 'Could not copy the model to {folder} ({reason})').format(
                folder=folder, reason=f'{type(e).__name__}: {e}')) from None
    return final
