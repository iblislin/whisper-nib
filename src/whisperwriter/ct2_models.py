# Copyright 2026 Iblis Lin <iblis@apache.org>
# SPDX-License-Identifier: Apache-2.0
"""
The models of the CT2 (faster-whisper) backend, as a catalogue with downloads (#54), the
counterpart of models.py for the whisper.cpp backend.

A CT2 model is a FOLDER (model.bin, config.json, tokenizer.json, ...). The catalogue lists

- the original OpenAI Whisper sizes (origin `openai`), as faster-whisper's own conversions, pinned
  to one commit of their Hugging Face repository with every file's size and SHA-256 written
  down in ct2_catalogue.json (tools/ct2_catalogue.py regenerates it): the app downloads exactly
  those bytes and checks each file before the folder is put in place;
- our own whisper-turbo-zhtw model (origin `whispernib`), read from the models release
  (models.MODELS_TAG) like the whisper.cpp ones: its files are release assets named
  `ct2-whisper-turbo-zhtw-r3.2-<file name>` (model.bin, config.json, ...), listed with their
  SHA-256 in the release's SHA256SUMS.txt. Until the assets are uploaded the row says so and
  offers no download.

Every model lives in the app's models folder, in `<models dir>/ct2/<key>/` (models.models_dir();
whisper.cpp's files stay where they are), is written to `<key>.part` first and renamed in one
step, and a failed or cancelled download leaves nothing behind.

Reading old configurations: `local.model` names a stock size (`large` and `turbo` are aliases,
`stock_key`) and `local.model_path` a folder; both keep working, the row "in use" is the one
they resolve to (`in_use_key`).

Importing this module needs nothing but the standard library (and models.py).
"""
import collections
import hashlib
import json
import os
import shutil
import urllib.error
import urllib.request

from whisperwriter import models

CATALOGUE_FILE = 'ct2_catalogue.json'
HF = 'https://huggingface.co'
SUBDIR = 'ct2'                      # under the models folder
WEIGHTS = 'model.bin'               # what makes a folder a CT2 model
OPENAI = 'openai'                   # the original models
WHISPERNIB = 'whispernib'           # our own
CHUNK = 1 << 20

# faster-whisper's own aliases (faster_whisper.utils._MODELS): the same model under two names
ALIASES = {'large': 'large-v3', 'turbo': 'large-v3-turbo'}

# our own model: release assets `<prefix><file name>` of the models release
OWN_KEY = 'whisper-turbo-zhtw-r3.2'
OWN_NAME = 'zhtw r3.2'          # whisper-turbo-zhtw r3.2: the list's group says it is ours
OWN_PREFIX = 'ct2-whisper-turbo-zhtw-r3.2-'

Ct2File = collections.namedtuple('Ct2File', 'path size sha256')
Ct2Spec = collections.namedtuple('Ct2Spec', 'key name origin source repo revision files recommended')
# source: 'hf' (a pinned Hugging Face revision, files known) or 'release' (the models release)


def stock_key(name):
    """The catalogue key of a faster-whisper size name (`large` is large-v3, `turbo` the turbo)."""
    return ALIASES.get(name, name)


def _load_stock():
    path = os.path.join(os.path.dirname(os.path.abspath(__file__)), CATALOGUE_FILE)
    with open(path, encoding='utf-8') as f:
        data = json.load(f)
    return [Ct2Spec(m['key'], m['key'], OPENAI, 'hf', m['repo'], m['revision'],
                    tuple(Ct2File(x['path'], x['size'], x['sha256']) for x in m['files']),
                    m['key'] == 'large-v3-turbo')
            for m in data['models']]


_STOCK = None


def stock_models():
    global _STOCK
    if _STOCK is None:
        _STOCK = _load_stock()
    return list(_STOCK)


def own_model():
    return Ct2Spec(OWN_KEY, OWN_NAME, WHISPERNIB, 'release', None, None, (), True)


def catalogue():
    """Every row, our own model first, then the original models smallest to largest."""
    return [own_model()] + stock_models()


def spec_of(key):
    return next((s for s in catalogue() if s.key == key), None)


def total_size(spec):
    return sum(f.size for f in spec.files)


# --- where a model is ----------------------------------------------------------------------------

def ct2_root(environ=None):
    """The folder the downloads go to: <models dir>/ct2."""
    return os.path.join(models.models_dir(environ), SUBDIR)


def folder_of(spec, environ=None):
    return os.path.join(ct2_root(environ), spec.key)


def _is_model_folder(folder):
    try:
        return os.path.getsize(os.path.join(folder, WEIGHTS)) > 0
    except OSError:
        return False


def local_folders(spec, environ=None):
    """The folders that hold this model on this computer (every models directory's `ct2/<key>`,
    the one downloads go to first); only those with a model.bin."""
    folders = [os.path.join(d, SUBDIR, spec.key) for d in models.model_dirs(environ)]
    return [f for f in folders if _is_model_folder(f)]


def _norm(path):
    return os.path.normcase(os.path.normpath(os.path.abspath(path)))


def folder_key(path, environ=None):
    """The catalogue key of the model whose folder `path` is (a model.bin inside it counts as
    its folder, like an old config that named the file), or None for any other folder."""
    if not path:
        return None
    target = _norm(path)
    if os.path.basename(target) == WEIGHTS:
        target = os.path.dirname(target)
    for spec in catalogue():
        for folder in [os.path.join(d, SUBDIR, spec.key) for d in models.model_dirs(environ)]:
            if _norm(folder) == target:
                return spec.key
    return None


def in_use_key(model_path, model_name, environ=None):
    """The key of the row the configuration resolves to: the folder `model_path` is, else (no
    path) the stock size `model_name`; None for a custom folder or an unknown name."""
    if model_path:
        return folder_key(model_path, environ)
    key = stock_key(model_name) if model_name else None
    return key if any(s.key == key for s in stock_models()) else None


# --- is what is there the real file --------------------------------------------------------------

def expected_digest(spec, sums=None):
    """model.bin's SHA-256 the row is checked against: written down for a stock model, from the
    release's SHA256SUMS.txt ({asset name: digest}) for ours; None when unknown."""
    if spec.source == 'hf':
        return next((f.sha256 for f in spec.files if f.path == WEIGHTS), None)
    return (sums or {}).get(OWN_PREFIX + WEIGHTS)


def check_local(spec, expected, cache=None, environ=None, cancel=None):
    """The models.LocalCheck of a row: 'absent' (no folder), 'verified' (model.bin hashes to
    `expected`), 'mismatch', or 'unverified' (nothing to compare with). Hashing a model takes
    seconds: the caller runs this on a worker thread; digests are cached by (path, size, mtime)."""
    cache = models.DIGESTS if cache is None else cache
    folders = local_folders(spec, environ)
    if not folders:
        return models.LocalCheck('absent', None)
    if not expected:
        return models.LocalCheck('unverified', folders[0])
    hashed = False
    for folder in folders:
        digest = cache.digest(os.path.join(folder, WEIGHTS), cancel)
        if digest is None:
            continue
        hashed = True
        if digest == expected.lower():
            return models.LocalCheck('verified', folder)
    return models.LocalCheck('mismatch', folders[0]) if hashed else models.LocalCheck('absent', None)


# --- the models release (our own model) ---------------------------------------------------------

def own_assets(release):
    """{file name: asset} of our model in a models release JSON (`ct2-whisper-turbo-zhtw-r3.2-<name>`
    assets that are uploaded), or {} unless model.bin is among them."""
    found = {}
    for asset in (release or {}).get('assets') or []:
        name = asset.get('name') or ''
        if (isinstance(asset, dict) and name.startswith(OWN_PREFIX) and name != OWN_PREFIX
                and asset.get('state', 'uploaded') == 'uploaded'):
            found[name[len(OWN_PREFIX):]] = asset
    return found if WEIGHTS in found else {}


# --- downloading ---------------------------------------------------------------------------------

def _updater():
    from whisperwriter import updater           # lazily: CI imports this module before Qt exists
    return updater


def _swap_in(part, final):
    """Put the finished folder in place in one rename; an older folder (a corrupt copy being
    replaced) is moved aside first and removed once the new one is there."""
    old = None
    if os.path.exists(final):
        old = final + '.old'
        shutil.rmtree(old, ignore_errors=True)
        os.replace(final, old)
    try:
        os.replace(part, final)
    except OSError:
        if old:
            os.replace(old, final)
        raise
    if old:
        shutil.rmtree(old, ignore_errors=True)


def _open(url, opener=None, timeout=30):
    from whisperwriter.i18n import translate
    updater = _updater()
    try:
        return (opener or urllib.request.build_opener()).open(
            urllib.request.Request(url, method='GET'), timeout=timeout)
    except urllib.error.HTTPError as e:
        raise updater.UpdateError(translate(
            'ct2_models', 'Hugging Face answered HTTP {code} {reason}').format(
                code=e.code, reason=e.reason)) from None
    except (urllib.error.URLError, OSError) as e:
        raise updater.UpdateError(translate(
            'ct2_models', 'Cannot connect to Hugging Face ({reason})').format(
                reason=type(getattr(e, 'reason', e)).__name__)) from None


def download_stock(spec, dest_root=None, progress=None, cancel=None, opener=None, base=HF,
                   disk_usage=shutil.disk_usage):
    """Download the pinned files of a stock model into `<dest_root>/<key>` and return that
    folder. Every file is checked (size and SHA-256 from the catalogue) while it is written, the
    folder is complete before it appears, and a failure or `cancel` (a threading.Event) leaves no
    partial folder and an existing one untouched. Raises updater.Cancelled / UpdateError."""
    from whisperwriter.i18n import translate
    updater = _updater()
    dest_root = dest_root or ct2_root()
    os.makedirs(dest_root, exist_ok=True)
    final = os.path.join(dest_root, spec.key)
    part = final + '.part'
    total = total_size(spec)
    updater.check_disk_space(dest_root, total + models.DISK_SLACK, disk_usage)
    shutil.rmtree(part, ignore_errors=True)
    os.makedirs(part)
    done = 0
    try:
        for f in spec.files:
            url = f'{base}/{spec.repo}/resolve/{spec.revision}/{f.path}'
            digest, got = hashlib.sha256(), 0
            with _open(url, opener) as r, open(os.path.join(part, f.path), 'wb') as out:
                while True:
                    if cancel is not None and cancel.is_set():
                        raise updater.Cancelled(translate('updater', 'Download cancelled'))
                    block = r.read(CHUNK)
                    if not block:
                        break
                    out.write(block)
                    digest.update(block)
                    got += len(block)
                    done += len(block)
                    if progress:
                        progress(done, total)
            if got != f.size or digest.hexdigest() != f.sha256:
                raise updater.UpdateError(translate(
                    'updater', 'The SHA-256 of {name} does not match (the download may be '
                               'damaged)').format(name=f.path))
        _swap_in(part, final)
    except BaseException as e:
        shutil.rmtree(part, ignore_errors=True)
        if isinstance(e, (updater.UpdateError, KeyboardInterrupt, SystemExit)):
            raise
        raise updater.UpdateError(translate('updater', 'Download failed ({reason})').format(
            reason=type(e).__name__)) from None
    return final


def download_own(client, assets, sums_asset, dest_root=None, progress=None, cancel=None,
                 disk_usage=shutil.disk_usage):
    """Download our model's release assets into `<dest_root>/<OWN_KEY>` through the release
    client (`fetch_verified`: each file against SHA256SUMS.txt) and return that folder; the same
    all-or-nothing rules as `download_stock`. `assets` is {file name: asset}."""
    updater = _updater()
    dest_root = dest_root or ct2_root()
    os.makedirs(dest_root, exist_ok=True)
    final = os.path.join(dest_root, OWN_KEY)
    part = final + '.part'
    total = sum(int(a.get('size') or 0) for a in assets.values())
    updater.check_disk_space(dest_root, total + models.DISK_SLACK, disk_usage)
    shutil.rmtree(part, ignore_errors=True)
    os.makedirs(part)
    before = 0
    try:
        for name, asset in sorted(assets.items(), key=lambda i: i[0] != WEIGHTS):
            size = int(asset.get('size') or 0)
            client.fetch_verified(
                asset, sums_asset, os.path.join(part, name), need=0, cancel=cancel,
                progress=(lambda d, t, b=before: progress(b + d, total)) if progress else None,
                disk_usage=disk_usage)
            before += size
        _swap_in(part, final)
    except BaseException:
        shutil.rmtree(part, ignore_errors=True)
        raise
    return final
