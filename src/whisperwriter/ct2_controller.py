# Copyright 2026 Iblis Lin <iblis@apache.org>
# SPDX-License-Identifier: Apache-2.0
"""
The state behind the settings' CT2 model list (#54, ui/model_list.py `Ct2ModelList`): the
counterpart of update_ui.ModelController, with the same surface the list reads (listing,
check, progress, error, remote, download, cancel, ...), for the catalogue of ct2_models.

- The original models (origin `openai`) need no listing: their files, sizes and digests are in
  ct2_models' catalogue, so they can be downloaded at once and without a GitHub token (the bytes
  come from Hugging Face).
- Each of our own rounds (r7.1, r6, r4, ...; ct2_models.own_models) is read from its models release
  through the same `client_factory` as the whisper.cpp list (#154: also on a source install).
  `listings` holds one `Ct2Listing` per round that was read (its `assets` is empty while the
  release does not carry the round yet); `listing` is None until every round was read, so a
  failed read is asked again the next time the list is shown. A round that could not be read
  (offline, GitHub's rate limit) is in `read_failed` with the reason: its row stays visible,
  its download is off, and `list_error` says why.
- Every slow step (the listing, hashing a folder, the download) runs on a worker thread; the
  result comes back through a queued signal. Nothing is requested before the list is shown
  (`ensure_listing`) and nothing downloads before a row's 「下載」.

After a verified download `on_installed(path)` gets the folder.
"""
import collections
import functools
import os
import threading

from PySide6.QtCore import QObject, Signal

from whisperwriter import ct2_models
from whisperwriter import model_delete
from whisperwriter import models
from whisperwriter import updater
from whisperwriter.download_queue import DownloadQueue
from whisperwriter.i18n import translate
from whisperwriter.ui.widgets.worker_relay import WorkerRelay, reemit

VERIFYING = 'verifying'
Ct2Listing = collections.namedtuple('Ct2Listing', 'assets sums_asset expected')
Remote = collections.namedtuple('Remote', 'key size')


class Ct2ModelController(QObject):
    listingChanged = Signal()
    rowChanged = Signal(str)
    stateChanged = Signal()
    _listFinished = Signal(object, object)           # Ct2Listing, error
    _downloadProgress = Signal(str, object, object)  # key, done bytes, total bytes
    _downloadFinished = Signal(str, object, object)  # key, folder, error
    _modelChecked = Signal(object, str, object)      # cancel event, key, LocalCheck

    def __init__(self, client_factory, notify, on_installed, parent=None, models_dir=None,
                 digests=None, opener=None, hf_base=ct2_models.HF, queue=None):
        super().__init__(parent)
        self.client_factory = client_factory
        self.notify = notify
        self.on_installed = on_installed
        self.queue = queue or DownloadQueue()      # #246: main shares one between the lists
        self.models_dir = models_dir or models.models_dir
        self.digests = digests
        self.opener, self.hf_base = opener, hf_base      # tests point these at a local server
        self.client = None
        self.client_reason = None
        self.listings = {}                  # round key -> Ct2Listing of the rounds that were read
        self.read_failed = {}               # round key -> why its release could not be read
        self.list_error = None
        self.listing_busy = False
        self.download_key = None
        self.cancel_event = None
        self.check_cancel = None
        self._checks = {}
        self._progress = {}
        self._errors = {}
        self._listFinished.connect(self.on_list_finished)
        self._downloadProgress.connect(self.on_download_progress)
        self._downloadFinished.connect(self.on_download_finished)
        self._modelChecked.connect(self.on_model_checked)
        # every worker reports through this; the signals above are emitted on the GUI thread (#134)
        self._relay = WorkerRelay()
        self._relay.ready.connect(self._from_worker)

    def _from_worker(self, message):
        reemit(self, message)

    # -- what the list reads ------------------------------------------------------------------
    @property
    def downloading(self):
        return self.download_key is not None

    @property
    def listing(self):
        """None until every own round was read, then {round key: Ct2Listing}."""
        if all(spec.key in self.listings for spec in ct2_models.own_models()):
            return self.listings
        return None

    def dest_root(self):
        return os.path.join(self.models_dir(), ct2_models.SUBDIR)

    def check(self, key):
        return self._checks.get(key)

    def progress(self, key):
        return self._progress.get(key) if key == self.download_key else None

    def error(self, key):
        return self._errors.get(key)

    def remote(self, key):
        """The size of the row's download (a Remote), or None when it is not known (our model
        before the release was read, or while the release does not carry it)."""
        spec = ct2_models.spec_of(key)
        if spec is None:
            return None
        if spec.source == 'hf':
            return Remote(key, ct2_models.total_size(spec))
        listing = self.listings.get(key)
        if listing is None or not listing.assets:
            return None
        return Remote(key, sum(int(a.get('size') or 0) for a in listing.assets.values()))

    def can_download(self):
        """The original models always can (no token); the list asks `can_download_key`."""
        return True

    def can_download_key(self, key):
        spec = ct2_models.spec_of(key)
        if spec is None:
            return False
        if spec.source == 'hf':
            return True
        return key in self.listings and bool(self.listings[key].assets) \
            and self._ensure_client() is not None

    def published(self, key):
        """Whether the release carries the row's files (a stock model is always `published`)."""
        spec = ct2_models.spec_of(key)
        if spec is None:
            return False
        if spec.source == 'hf':
            return True
        return key in self.listings and bool(self.listings[key].assets)

    def unreadable(self, key):
        """Whether the row's release could not be asked (offline, GitHub's rate limit, no client):
        the list keeps the row and `list_error` says why it cannot be downloaded (#154)."""
        return key in self.read_failed

    # -- the listing (our own rounds) ------------------------------------------------------------
    def _ensure_client(self):
        if self.client is None and self.client_reason is None:
            self.client, reason = self.client_factory()
            self.client_reason = reason if self.client is None else ''
        return self.client

    def ensure_listing(self):
        """Read the models releases of the rounds not read yet on a worker thread, unless that is
        done or on its way; a failed read is tried again on the next call. The original models are
        usable meanwhile."""
        if self.listing is not None or self.listing_busy:
            self.start_checks()
            return
        pending = [s for s in ct2_models.own_models() if s.key not in self.listings]
        client = self._ensure_client()
        if client is None:
            reason = translate('ct2_controller',
                               'This build cannot download our models ({reason})').format(
                reason=self.client_reason)
            self.read_failed = {s.key: reason for s in pending}
            self.list_error = reason
            self.listingChanged.emit()
            self.start_checks()
            return
        self.listing_busy = True
        self.start_checks()

        def read_one(spec):
            try:
                release = client.release_by_tag(spec.tag)
            except updater.HttpStatusError as e:
                if e.code == 404:           # no such release yet: the round is not published
                    return Ct2Listing({}, None, {})
                raise
            assets = ct2_models.own_assets(release, spec)
            sums = next((a for a in release.get('assets', [])
                         if a.get('name') == models.SUMS_FILE), None)
            if not assets or sums is None:
                return Ct2Listing({}, None, {})
            expected = models.fetch_expected(client, models.Listing([], sums))
            return Ct2Listing(assets, sums, expected)

        def read():
            """{round key: Ct2Listing, or the error that stopped it}: one round that cannot be
            read leaves the others usable."""
            found = {}
            for spec in pending:
                try:
                    found[spec.key] = read_one(spec)
                except Exception as e:      # noqa: BLE001 -- shown on the row, never raised
                    found[spec.key] = e
            return found

        updater.Worker(read, functools.partial(self._relay.send, '_listFinished')).start()

    def on_list_finished(self, found, error):
        self.listing_busy = False
        if error is not None:      # read() itself failed: every round still to read has the error
            found = {s.key: error for s in ct2_models.own_models() if s.key not in self.listings}
        for key, value in (found or {}).items():
            if isinstance(value, Exception):
                print(f'ct2 models: could not read the models release of {key}: {value}')
                self.read_failed[key] = translate(
                    'ct2_controller',
                    'Could not read the models release: {error}').format(error=value)
            else:
                self.listings[key] = value
                self.read_failed.pop(key, None)
        self.list_error = next(iter(self.read_failed.values()), None)
        self.listingChanged.emit()
        self.start_checks()

    # -- verifying what is already there --------------------------------------------------------
    def _expected(self, spec):
        listing = self.listings.get(spec.key)
        sums = listing.expected if listing is not None else None
        return ct2_models.expected_digest(spec, {k: v for k, v in (sums or {}).items()})

    def start_checks(self):
        """Hash the model.bin of every row that has a folder on a worker thread and compare it
        with the digest written down (or the release's); each verdict comes back through a queued
        signal. A file that did not change is not hashed again (the DigestCache)."""
        specs = ct2_models.catalogue()
        pending = [s for s in specs if s.key != self.download_key and ct2_models.local_folders(s)]
        for spec in specs:
            if spec not in pending and spec.key != self.download_key:
                self._set_check(spec.key, None)
        if not pending:
            return
        self._stop_checks()
        cancel = self.check_cancel = threading.Event()
        cache, relay = self.digests or models.DIGESTS, self._relay
        expected = {s.key: self._expected(s) for s in pending}
        for spec in pending:
            self._set_check(spec.key, VERIFYING)

        def work():
            for spec in pending:
                if cancel.is_set():
                    return
                try:
                    check = ct2_models.check_local(spec, expected[spec.key], cache, cancel=cancel)
                except Exception as e:      # a file vanishing mid-way must not strand a row
                    print(f'ct2 models: could not check {spec.key}: {type(e).__name__}')
                    check = models.LocalCheck('unverified', None)
                if not cancel.is_set():
                    relay.send('_modelChecked', cancel, spec.key, check)

        threading.Thread(target=work, daemon=True, name='ct2-model-verify').start()

    def _set_check(self, key, check):
        if self._checks.get(key) != check:
            self._checks[key] = check
            self.rowChanged.emit(key)

    def _stop_checks(self):
        event, self.check_cancel = self.check_cancel, None
        if event is not None:
            event.set()

    def on_model_checked(self, cancel, key, check):
        if cancel is not self.check_cancel or key == self.download_key:
            return
        self._set_check(key, check)

    # -- the download ------------------------------------------------------------------------
    def download(self, key):
        """Download the row `key` into <models dir>/ct2/<key> (over a folder that did not match,
        in one rename): now, or after the downloads asked for before it (#246). False when the
        row cannot download; asking again for one that runs or waits changes nothing."""
        if not self.can_download_key(key):
            return False
        if not self.queue.add(self, key, functools.partial(self._begin, key)):
            return False
        if self.queue.waiting(self, key):
            self._errors.pop(key, None)
            self.stateChanged.emit()
            self.rowChanged.emit(key)
        return True

    def queued(self, key):
        """Whether `key` waits for the downloads before it."""
        return self.queue.waiting(self, key)

    def _begin(self, key):
        """`key`'s turn has come."""
        spec = ct2_models.spec_of(key)
        self._errors.pop(key, None)
        print(f'ct2 models: downloading {key}')
        self.download_key = key
        self.cancel_event = event = threading.Event()
        remote = self.remote(key)
        self._progress[key] = (0, remote.size if remote else 0)
        self.stateChanged.emit()
        self.rowChanged.emit(key)

        relay, folder = self._relay, self.dest_root()
        progress = functools.partial(relay.send, '_downloadProgress', key)

        if spec.source == 'hf':
            opener, base = self.opener, self.hf_base

            def run():
                return ct2_models.download_stock(spec, folder, progress, event,
                                                 opener=opener, base=base)
        else:
            client, listing = self.client, self.listings[key]

            def run():
                return ct2_models.download_own(client, listing.assets, listing.sums_asset,
                                               folder, progress, event, spec=spec)
        updater.Worker(run, functools.partial(relay.send, '_downloadFinished', key)).start()

    def cancel(self, key=None):
        """「取消」: a waiting `key` leaves the queue; else the running download stops (its
        worker removes the partial folder) and the next one starts."""
        if key is not None:
            if self.queue.remove(self, key):
                self.stateChanged.emit()
                self.rowChanged.emit(key)
                return
            if key != self.download_key:
                return
        if self.cancel_event is not None:
            self.cancel_event.set()

    def on_download_progress(self, key, done, total):
        if key == self.download_key:
            self._progress[key] = (done, total)
            self.rowChanged.emit(key)

    def on_download_finished(self, key, path, error):
        try:
            self._show_finished(key, path, error)
        finally:                    # #246: the next one starts however this one ended
            self.queue.done(self, key)

    def _show_finished(self, key, path, error):
        cancelled = self.cancel_event is not None and self.cancel_event.is_set()
        self.cancel_event = None
        self.download_key = None
        self._progress.pop(key, None)
        title = translate('update_ui', 'Download model')    # the whisper.cpp list's notes' title
        if error is not None and not (isinstance(error, updater.Cancelled) or cancelled):
            print(f'ct2 models: download failed: {error}')
            self._errors[key] = str(error)
            self.stateChanged.emit()
            self.rowChanged.emit(key)
            self.notify(title, translate('update_ui', 'Download failed: {error}').format(
                error=error))
            return
        if error is not None:
            print('ct2 models: download cancelled')
            self.stateChanged.emit()
            self.start_checks()
            self.rowChanged.emit(key)
            return
        # every file was checked against its digest before the folder was put in place
        self._checks[key] = models.LocalCheck('verified', path)
        self.stateChanged.emit()
        self.rowChanged.emit(key)
        spec = ct2_models.spec_of(key)
        self.notify(title, translate('update_ui', '{file} downloaded.').format(
            file=spec.name if spec else key))
        self.on_installed(path)

    # -- deleting (#232) ------------------------------------------------------------------------
    held = None     # what the program is using (model_delete.in_use), set by main

    def delete(self, key):
        """Remove the files of the row `key` (model_delete.delete); returns the bytes freed."""
        try:
            return model_delete.delete(ct2_models.spec_of(key))
        finally:                    # whatever is left on disk is what the row shows now
            self._checks.pop(key, None)
            self._errors.pop(key, None)
            self.stateChanged.emit()
            self.rowChanged.emit(key)
            self.start_checks()

    def shutdown(self):
        """Stop the hashing, a running download and the queue (the app is quitting, a test
        ends)."""
        self._stop_checks()
        self.queue.close()
        if self.cancel_event is not None:
            self.cancel_event.set()
