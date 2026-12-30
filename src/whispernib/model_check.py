# Copyright 2026 Iblis Lin <iblis@apache.org>
# SPDX-License-Identifier: Apache-2.0
"""
A model that fails to load is verified and reported (#62), never replaced.

When the whisper.cpp engine cannot load its model, `diagnose()` finds out, on a worker thread,
whether the file is the release's file: a catalogue model (its file name, or any size the models
release lists) is hashed (`models.sha256_file`, through a DigestCache) and compared with the
release's SHA256SUMS.txt. The answer is a `Diagnosis`; `failure_text()` words it for the notice
and the 「狀態」 page, and `can_redownload()` says whether 「重新下載這個模型」 is offered.

Nothing here switches to another model or writes the configuration: the user decides (the
download replaces the failing file in place, update_ui.ModelController.redownload; the only
configuration write is 「使用這個模型」, main.py use_model).

Importing needs the standard library and models (which needs nothing else at import time).
"""
import collections
import os

from whispernib import models

CORRUPT = 'corrupt'              # a catalogue model whose checksum is not the release's
LOAD_FAILED = 'load_failed'      # a catalogue model whose checksum IS the release's: not the file
UNVERIFIED = 'unverified'        # a catalogue model, but the release's checksums were unavailable
OTHER = 'other'                  # not a catalogue model, no file, or an error of something else: the error text only

# kind, the file's name, its path, the catalogue entry (models.ModelAsset, None for OTHER), the
# engine's error (the exception the build raised)
Diagnosis = collections.namedtuple('Diagnosis', 'kind name path spec error')


def failed_beside(engine):
    """(path, error) of the live preview's model file that did not load while `engine` runs the
    selected one instead (WhisperCppBackend.failed_model, #208), or None."""
    failed = getattr(engine, 'failed_model', None)
    return failed if isinstance(failed, tuple) else None


def failing_model_path(model_options, environ=None, frozen=None, executable=None, engine=None):
    """The model file the local whisper.cpp engine was loading (the rule the engine builder
    uses, models.resolve_model), or None: API mode, another engine, or no model on disk. With an
    `engine` that runs, the file it could not load, which is not the configured one."""
    if engine is not None:
        failed = failed_beside(engine)
        return failed[0] if failed else None
    options = model_options or {}
    if options.get('use_api'):
        return None
    if (options.get('local') or {}).get('backend') != 'whispercpp':
        return None
    return models.resolve_model(models.configured_model_path(options), environ, frozen,
                                executable).path


def _spec_by_name(path):
    name = os.path.basename(path)
    return next((spec for spec in models.MODEL_ASSETS if name in models.asset_names(spec)), None)


def _client_and_listing(client_factory):
    """(client, listing) or (None, None): the release could not be read (no token, no network)."""
    try:
        client, _reason = client_factory()
        if client is None:
            return None, None
        return client, models.fetch_listing(client)
    except Exception as e:      # noqa: BLE001 -- offline, 401, a malformed release: cannot verify
        print(f'models: could not read the models release to verify a model: {type(e).__name__}')
        return None, None


def diagnose(path, error, client_factory, cache=None):
    """The Diagnosis of the model file `path` that failed to load with `error`. Blocking (it
    reads the release and hashes a model of up to 1.5 GB): call it off the GUI thread.
    `client_factory()` is the updater's (client or None, reason).

    An error that says itself that the file is not to blame (WhisperCppError.model_not_to_blame, #517) is no
    reason to look at the file or to ask the release: it stays the only thing that the user is told."""
    name = os.path.basename(path or '')
    if getattr(error, 'model_not_to_blame', False):
        return Diagnosis(OTHER, name, path, None, error)
    try:
        size = os.path.getsize(path)
        if not os.path.isfile(path):
            raise OSError(path)
    except (OSError, TypeError):
        return Diagnosis(OTHER, name, path, None, error)
    spec = _spec_by_name(path)
    client, listing = _client_and_listing(client_factory)
    if spec is None and listing is not None:
        # a file under a name of the user's own: it is the catalogue's when its size is
        remote = next((r for r in listing.models if r.size and r.size == size), None)
        spec = remote.spec if remote is not None else None
    if spec is None:
        return Diagnosis(OTHER, name, path, None, error)
    if listing is None:
        return Diagnosis(UNVERIFIED, name, path, spec, error)
    try:
        expected = models.fetch_expected(client, listing)
    except Exception as e:      # noqa: BLE001 -- the checksums could not be read
        print(f'models: could not read the checksums to verify a model: {type(e).__name__}')
        return Diagnosis(UNVERIFIED, name, path, spec, error)
    want = next((expected[n] for n in models.asset_names(spec) if expected.get(n)), None)
    if not want:
        return Diagnosis(UNVERIFIED, name, path, spec, error)
    try:
        digest = (cache or models.DIGESTS).digest(path)
    except Exception:           # noqa: BLE001 -- a file that vanished while it was hashed
        digest = None
    if digest is None:
        return Diagnosis(UNVERIFIED, name, path, spec, error)
    kind = LOAD_FAILED if digest == want.lower() else CORRUPT
    return Diagnosis(kind, name, path, spec, error)


def can_redownload(diagnosis):
    """Whether 「重新下載這個模型」 is offered: the file is a catalogue model that is not known
    to be intact. A file whose checksum matched fails for another reason; downloading it again
    would change nothing."""
    return diagnosis is not None and diagnosis.kind in (CORRUPT, UNVERIFIED)


def failure_text(diagnosis):
    """The notice and status-page text of a Diagnosis, in the interface language."""
    from whispernib.i18n import translate
    name, error = diagnosis.name, diagnosis.error
    if diagnosis.kind == CORRUPT:
        return translate('model_check', 'Model file {name} is corrupt (checksum mismatch)').format(
            name=name)
    if diagnosis.kind == UNVERIFIED:
        return translate('model_check', 'Cannot load {name}: {error} (the file could not be '
                                        'verified)').format(name=name, error=error)
    if diagnosis.kind == LOAD_FAILED:
        return translate('model_check', 'Cannot load {name}: {error}').format(name=name,
                                                                              error=error)
    return translate('main', 'The transcription engine could not be loaded: {error}').format(
        error=error)
