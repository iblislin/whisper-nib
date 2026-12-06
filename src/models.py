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

- `models_dir()`: %LOCALAPPDATA%\\WhisperWriter\\models; under the app's data dir elsewhere;
- `resolve_model()`: the model in use -- the configured path, else the newest model of the
  models directory, else the model bundled by the full MSI; None is a NORMAL state ("no model
  yet"), never an error (`model_missing()` is the question the app asks);
- `fetch_listing()` / `list_models()`: the models of the models release (MODELS_TAG) through the
  GitHub API, in the order of MODEL_ASSETS, with their size and a short description;
- `check_local()` / `DigestCache` (rc.6 item 16): hash the local candidates (the models directory
  and an rc.5 install's bundled model) and compare them with the release's SHA256SUMS.txt;
  digests are cached by (path, size, mtime), and the caller runs it on a worker thread;
- `download_model()`: to a temp file, SHA-256 against the release's SHA256SUMS.txt, then an
  atomic rename; a failed or cancelled download leaves no partial file;
- `preserve_bundled_model()`: the copy made before the updater runs the app-only MSI.

MODELS_TAG and MODEL_ASSETS are THE constant the CI workflow and the app share (packaging/
windows/ci.py imports this module); nothing else spells a model name out. The HTTP side is
`updater.Updater` (same read-only token, redirects followed by hand, token never logged): the
client passed to the functions below is an Updater, or anything with its `release_by_tag`,
`open_asset` and `fetch_verified`.

Importing this module needs nothing but the standard library (CI imports it before Qt exists);
updater, i18n and app_paths are imported where they are used.
"""
import collections
import hashlib
import os
import shutil
import threading

# --- the constant shared by CI and the app --------------------------------------------------

MODELS_TAG = 'models-r32'                       # the release holding the models
SUMS_FILE = 'SHA256SUMS.txt'
VAD_FILE = 'ggml-silero-v6.2.0.bin'             # small; bundled by both MSIs
BUNDLED_FILE = 'ggml-breeze-turbo-r32.bin'      # the full MSI's model, under a variant-neutral name
BUNDLED_RELATIVE = 'models/' + BUNDLED_FILE     # what the shipped default config says
FULL_VARIANT = 'q8_0'                           # the model the full MSI carries
APP_VARIANT = 'app'                             # the app-only MSI's name in file names

ModelAsset = collections.namedtuple('ModelAsset', 'key file recommended')
MODEL_ASSETS = (
    ModelAsset('q8_0', 'ggml-breeze-turbo-r32-q8_0.bin', True),
    ModelAsset('f16', 'ggml-breeze-turbo-r32-f16.bin', False),
)

# Free space kept beyond the model itself while downloading or copying one.
DISK_SLACK = 256 * 1024 * 1024
PART_SUFFIX = '.part'


class NoModel(RuntimeError):
    """The local engine was asked to work with no model on disk (a normal state; the caller
    shows `no_model_notice()`)."""


# --- where models live ----------------------------------------------------------------------

def models_dir(environ=None):
    """%LOCALAPPDATA%\\WhisperWriter\\models; where LOCALAPPDATA is unset (Linux) the models
    folder of the app's data dir (app_paths.user_data_dir). Never inside the install dir."""
    environ = os.environ if environ is None else environ
    local = environ.get('LOCALAPPDATA')
    if local:
        return os.path.join(local, 'WhisperWriter', 'models')
    import app_paths
    return os.path.join(app_paths.user_data_dir(environ), 'models')


def bundled_model_path(frozen=None, executable=None):
    """Where an rc.5 full MSI put its model: <install dir>\\models\\ggml-breeze-turbo-r32.bin.
    (rc.6 full MSIs install it into the models directory instead; this path is still read, and
    it is where a staged or source-tree package keeps it.)"""
    import app_paths
    return os.path.join(app_paths.install_dir(frozen, executable), 'models', BUNDLED_FILE)


def _same_path(a, b):
    return os.path.normcase(os.path.normpath(a)) == os.path.normcase(os.path.normpath(b))


def _is_model_file(path):
    try:
        return os.path.isfile(path) and os.path.getsize(path) > 0
    except OSError:
        return False


def is_model_name(name):
    """A file name that can be a model: ggml-*.bin, not the VAD, not a partial download."""
    return (name.startswith('ggml-') and name.endswith('.bin') and name != VAD_FILE
            and not name.startswith('ggml-silero'))


def downloaded_models(environ=None):
    """[(path, mtime)] of the models in the models directory, newest first."""
    folder = models_dir(environ)
    try:
        names = os.listdir(folder)
    except OSError:
        return []
    found = []
    for name in names:
        path = os.path.join(folder, name)
        if is_model_name(name) and _is_model_file(path):
            found.append((path, os.path.getmtime(path)))
    found.sort(key=lambda item: (-item[1], item[0]))
    return found


ModelChoice = collections.namedtuple('ModelChoice', 'path source')
NO_MODEL = ModelChoice(None, None)


def resolve_model(configured, environ=None, frozen=None, executable=None):
    """
    The model in use: ModelChoice(path, source), or (None, None) when there is none.

    1. 'configured': model_options.whispercpp.model_path, when it is a file. The shipped default
       config names the bundled file (BUNDLED_RELATIVE); that is "not set", not a choice, or a
       downloaded model could never win over it. ~ and %VAR% are expanded, a relative path is
       relative to the install dir (app_paths.resolve_install_path).
    2. 'models_dir': the newest model in the models directory -- what the user downloaded last
       (or dropped there by hand).
    3. 'bundled': the model of the full MSI.
    """
    import app_paths
    bundled = bundled_model_path(frozen, executable)
    if configured:
        path = app_paths.resolve_install_path(configured, frozen, executable)
        if not _same_path(path, bundled) and _is_model_file(path):
            return ModelChoice(path, 'configured')
    downloaded = downloaded_models(environ)
    if downloaded:
        return ModelChoice(downloaded[0][0], 'models_dir')
    if _is_model_file(bundled):
        return ModelChoice(bundled, 'bundled')
    return NO_MODEL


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
    from i18n import translate
    return translate('models', 'Please download a model first, or switch to API mode in Settings')


# --- the models release ---------------------------------------------------------------------

class RemoteModel(collections.namedtuple('RemoteModel', 'spec asset size')):
    """One model of the models release: its constant entry, the GitHub asset, the size in bytes."""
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
        from i18n import translate
        if self.spec.key == 'q8_0':
            return translate('models', 'Recommended: smaller and faster, accurate enough for '
                                       'everyday dictation')
        if self.spec.key == 'f16':
            return translate('models', 'More accurate, but larger: needs about 0.7 GB more GPU '
                                       'memory')
        return ''


Listing = collections.namedtuple('Listing', 'models sums')


def list_models(release):
    """
    The downloadable models of a GitHub release JSON: Listing(models, sums asset).

    Only the assets named in MODEL_ASSETS are offered, in that order, and only once uploaded; the
    VAD, the checksums and anything else in the release are not. A release without
    SHA256SUMS.txt offers nothing (a download that cannot be verified is not offered).
    Raises UpdateError for the wrong shape, no checksums or no model.
    """
    import updater
    from i18n import translate
    if not isinstance(release, dict) or not isinstance(release.get('assets'), list):
        raise updater.UpdateError(translate(
            'models', 'GitHub returned a model release of the wrong shape'))
    assets = {a.get('name'): a for a in release['assets']
              if isinstance(a, dict) and a.get('state', 'uploaded') == 'uploaded'}
    sums = assets.get(SUMS_FILE)
    if sums is None:
        raise updater.UpdateError(translate(
            'models', 'The models release has no SHA256SUMS.txt, so no model can be verified'))
    found = [RemoteModel(spec, assets[spec.file], int(assets[spec.file].get('size') or 0))
             for spec in MODEL_ASSETS if spec.file in assets]
    if not found:
        raise updater.UpdateError(translate('models', 'The models release lists no model'))
    return Listing(found, sums)


def fetch_listing(client):
    """The models release's Listing, through the updater's client (token, redirects)."""
    return list_models(client.release_by_tag(MODELS_TAG))


def is_installed(remote, environ=None):
    """Whether the models directory already holds this model."""
    return _is_model_file(os.path.join(models_dir(environ), remote.file))


# --- what is already on this computer, and whether it is the release's file (rc.6 item 16) ----

def sha256_file(path, cancel=None, block=1 << 22):
    """The SHA-256 hex digest of a file, or None when `cancel` (a threading.Event) was set
    between two blocks. Reads in blocks: a model is 0.8-1.5 GB."""
    h = hashlib.sha256()
    with open(path, 'rb') as f:
        for chunk in iter(lambda: f.read(block), b''):
            if cancel is not None and cancel.is_set():
                return None
            h.update(chunk)
    return h.hexdigest()


class DigestCache:
    """SHA-256 digests of files, kept by (path, size, modification time): a file that did not
    change is not hashed again (hashing a model takes seconds). Thread-safe; `hasher(path,
    cancel)` is the hashing function (tests count its calls). A cancelled or failed hash is not
    stored. Two threads asking for the same new file may both hash it; the answer is the same."""

    def __init__(self, hasher=None):
        self._hasher = hasher or sha256_file
        self._lock = threading.Lock()
        self._digests = {}

    @staticmethod
    def _key(path):
        st = os.stat(path)
        return os.path.normcase(os.path.abspath(path)), st.st_size, st.st_mtime_ns

    def digest(self, path, cancel=None):
        try:
            key = self._key(path)
        except OSError:
            return None
        with self._lock:
            known = self._digests.get(key)
        if known is not None:
            return known
        try:
            value = self._hasher(path, cancel)
        except OSError:
            return None
        if value is not None:
            with self._lock:
                self._digests[key] = value
        return value


DIGESTS = DigestCache()          # the one the app uses, so reopening the dialog does not rehash

LocalCheck = collections.namedtuple('LocalCheck', 'state path')
# state: 'absent' (no local file), 'verified' (a file hashes to the release's digest),
# 'mismatch' (files are there and none does), 'unverified' (a file is there but the release
# has no digest to compare it with: no sums, or none for this name)


def local_candidates(remote, environ=None, frozen=None, executable=None):
    """The files that may be `remote` on this computer: its name in the models directory and
    the model an rc.5 full install keeps under the install dir (when its variant.txt names this
    model). Only non-empty files."""
    found = []
    path = os.path.join(models_dir(environ), remote.file)
    if _is_model_file(path):
        found.append(path)
    bundled = bundled_model_path(frozen, executable)
    if (_is_model_file(bundled) and _bundled_variant(frozen, executable) == remote.key
            and not any(_same_path(bundled, p) for p in found)):
        found.append(bundled)
    return found


def fetch_expected(client, listing):
    """{file name: sha256} from the release's SHA256SUMS.txt, through the updater's client."""
    import updater
    with client.open_asset(listing.sums) as r:
        return updater.parse_sums(r.read(1 << 20).decode('utf-8', 'replace'))


def check_local(remote, expected, cache=None, environ=None, frozen=None, executable=None,
                cancel=None):
    """The LocalCheck of `remote`: hash every candidate (through `cache`) and compare with
    `expected` ({name: sha256}, or None when the sums could not be had). One file that matches
    is enough for 'verified' (its path is reported)."""
    cache = DIGESTS if cache is None else cache
    paths = local_candidates(remote, environ, frozen, executable)
    if not paths:
        return LocalCheck('absent', None)
    want = (expected or {}).get(remote.file)
    if not want:
        return LocalCheck('unverified', paths[0])
    hashed = False
    for path in paths:
        digest = cache.digest(path, cancel)
        if digest is None:
            continue
        hashed = True
        if digest == want.lower():
            return LocalCheck('verified', path)
    return LocalCheck('mismatch', paths[0]) if hashed else LocalCheck('absent', None)


def remove_partial_files(folder):
    """Delete the partial downloads a crashed run may have left in `folder`."""
    try:
        names = os.listdir(folder)
    except OSError:
        return
    for name in names:
        if name.endswith(PART_SUFFIX):
            try:
                os.remove(os.path.join(folder, name))
            except OSError:
                pass


def download_model(client, listing, remote, dest_dir=None, progress=None, cancel=None,
                   disk_usage=shutil.disk_usage):
    """
    Download `remote` into the models directory and return its path.

    The bytes go to <name>.part, are checked against the release's SHA256SUMS.txt and renamed
    over the final name in one step; any failure (Cancelled, a network error, a mismatch, a
    full disk) removes the partial file and leaves a model that was already there untouched.
    Raises updater.Cancelled or updater.UpdateError; neither carries the token.
    """
    dest_dir = dest_dir or models_dir()
    os.makedirs(dest_dir, exist_ok=True)
    remove_partial_files(dest_dir)
    final = os.path.join(dest_dir, remote.file)
    return client.fetch_verified(remote.asset, listing.sums, final, need=remote.size + DISK_SLACK,
                                 progress=progress, cancel=cancel, disk_usage=disk_usage)


# --- the copy made before the app-only MSI replaces a full install ---------------------------

def _bundled_variant(frozen=None, executable=None):
    import app_paths
    try:
        with open(os.path.join(app_paths.install_dir(frozen, executable), 'models', 'variant.txt'),
                  encoding='utf-8-sig') as f:
            value = f.read().strip()
    except OSError:
        return None
    return value if value in {a.key for a in MODEL_ASSETS} else None


def preserve_bundled_model(configured, environ=None, frozen=None, executable=None,
                           disk_usage=shutil.disk_usage, log=print):
    """
    If the model in use is the one the full MSI bundles, copy it into the models directory and
    return the copy's path; None when nothing needed copying (another model is in use, or there
    is none). The updater calls this BEFORE it runs the app-only MSI, which removes the bundled
    file: the upgrade then never leaves the user without a model.

    The copy is named after the bundled variant (ggml-breeze-turbo-r32-q8_0.bin), so it is the
    same file the download would have produced; made through <name>.part and renamed. A copy
    already there with the same size is kept as it is. Raises updater.UpdateError (no space, a
    failed copy) so the caller can stop the upgrade; no partial file is left.
    """
    choice = resolve_model(configured, environ, frozen, executable)
    if choice.source != 'bundled':
        return None
    variant = _bundled_variant(frozen, executable)
    spec = next((a for a in MODEL_ASSETS if a.key == variant), None)
    name = spec.file if spec else BUNDLED_FILE
    folder = models_dir(environ)
    final = os.path.join(folder, name)
    size = os.path.getsize(choice.path)
    if _is_model_file(final) and os.path.getsize(final) == size:
        log(f'models: {name} is already in {folder}')
        return final
    import updater
    os.makedirs(folder, exist_ok=True)
    updater.check_disk_space(folder, size + DISK_SLACK, disk_usage)
    part = final + PART_SUFFIX
    log(f'models: copying the bundled model to {final} before the upgrade ({size} bytes)')
    try:
        shutil.copyfile(choice.path, part)
        os.replace(part, final)
    except OSError as e:
        updater._remove(part)
        from i18n import translate
        raise updater.UpdateError(translate(
            'models', 'Could not copy the model to {folder} ({reason})').format(
                folder=folder, reason=f'{type(e).__name__}: {e}')) from None
    return final
