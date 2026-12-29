# Copyright 2026 Iblis Lin <iblis@apache.org>
# SPDX-License-Identifier: Apache-2.0
"""
The message of the 修正 page about a missing or damaged file of the list of candidates (#534), with the one button
that helps.

    ┌────────────────────────────────────────────────────────┐
    │ 候選字的排序會比較不準。有一個檔案不見了或已損壞。     │
    │ [下載缺少的檔案（50 MB）]                              │
    └────────────────────────────────────────────────────────┘

`FilesMessage` is the message; a download is shown as everywhere (ui/preview_needs.py): fomantic-qt's DownloadRow
with 「取消」, or the reason why it failed with 「重試」.

`FilesDownload` is the download. There is one for the program (`the_download`), so it goes on when the page or the
window is closed, and ends with the program (`end_download`). What a worker does: `_fetch` asks the network, only
after a click; then `_take` lets the engine open the new file, on the worker of the candidates.
"""
import functools

from fomantic_qt.contrib.download import DownloadRow
from PySide6.QtCore import QObject, Signal

from whispernib import candidate_files, resumable, updater
from whispernib.i18n import QT_TRANSLATE_NOOP, join_sentences, translate
from whispernib.lock_rests import beside_a_window
from whispernib.ui import correction_panel
from whispernib.ui.block_glide import ClickGuard
from whispernib.ui.widgets.buttons import Button
from whispernib.ui.widgets.message import Message
from whispernib.ui.widgets.worker_relay import WorkerRelay, reemit

# What is wrong for the person, by CandidateEngine.faults
FAULTS = {
    frozenset({'model'}): QT_TRANSLATE_NOOP(
        'candidate_files', 'The suggested words are in a less accurate order. A file is missing or damaged.'),
    frozenset({'dictionary'}): QT_TRANSLATE_NOOP(
        'candidate_files', 'The list of suggested words cannot open. A file is missing or damaged.'),
    frozenset({'dictionary', 'model'}): QT_TRANSLATE_NOOP(
        'candidate_files', 'The list of suggested words cannot open. Two files are missing or damaged.'),
}
DOWNLOAD_ONE = QT_TRANSLATE_NOOP('candidate_files', 'Download the missing file ({size})')
DOWNLOAD_MORE = QT_TRANSLATE_NOOP('candidate_files', 'Download the missing files ({size})')
FAILURES = {
    candidate_files.OFFLINE: QT_TRANSLATE_NOOP('candidate_files', 'Download failed: cannot connect to GitHub.'),
    candidate_files.REFUSED: QT_TRANSLATE_NOOP('candidate_files', 'Download failed: GitHub did not give the file.'),
    candidate_files.WRONG: QT_TRANSLATE_NOOP('candidate_files', 'Download failed: it was not the right file.'),
    candidate_files.FULL: QT_TRANSLATE_NOOP('candidate_files', 'Download failed: not enough disk space.'),
    candidate_files.FOLDER: QT_TRANSLATE_NOOP('candidate_files', 'Download failed: cannot write the file.'),
    candidate_files.OTHER: QT_TRANSLATE_NOOP('candidate_files', 'Download failed.'),
}       # one line under the bar each, also in the smallest window
# In the text of the message: the folder when the disk is the reason, else the other way out
THE_FOLDER = QT_TRANSLATE_NOOP('candidate_files', 'The folder for the file: {folder}')
# (measured on Windows 11: the same MSI over itself brings back a missing file and leaves a damaged one as it is)
INSTALL_AGAIN = QT_TRANSLATE_NOOP(
    'candidate_files', 'You can also uninstall WhisperNib and install the same version again. Your settings stay.')
GET_AGAIN = QT_TRANSLATE_NOOP(
    'candidate_files', 'You can also download the same version of WhisperNib again.')     # portable, AppImage


def tr(text):
    return translate('candidate_files', text)


def _fetch(keys, folder, cancel, relay):
    """Worker thread: the Failure, or None. Raises updater.Cancelled."""
    try:
        candidate_files.fetch(keys, folder, functools.partial(relay.send, '_progressed'), cancel,
                              functools.partial(relay.send, '_broken'))
    except updater.Cancelled:
        raise
    except updater.UpdateError as error:
        print(f'candidates: the download failed: {error}')
        return candidate_files.failure_of(error, folder)
    return None


def _take(engine, relay):
    """The candidates' worker: the engine opens what has come."""
    try:
        with beside_a_window():
            engine.reload()
    except Exception as error:      # noqa: BLE001 -- the engine knows what is still missing (`faults`)
        print(f'candidates: {error}')
    relay.send('_taken')


class FilesDownload(QObject):
    """The one download of the missing files. GUI thread; it has no timer."""
    changed = Signal()                      # it began, ended, or waits for its connection
    progressed = Signal()                   # only `done` is another one
    _progressed = Signal(object, object)    # bytes, of how many
    _broken = Signal()
    _fetched = Signal(object, object)       # the Failure or None, an error
    _taken = Signal()

    def __init__(self, parent=None):
        super().__init__(parent)
        self.keys = frozenset()     # what it is about, while it runs and until the engine has opened it
        self.done = self.total = 0
        self.waiting = False        # for the first byte, or for a connection that broke
        self.failure = None         # why the last one failed: a candidate_files.Failure
        self._engine = self._cancel = None
        self._over = False
        self._relay = WorkerRelay()
        self._relay.ready.connect(self._from_worker)
        self._progressed.connect(self._on_progress)
        self._broken.connect(self._on_broken)
        self._fetched.connect(self._on_fetched)
        self._taken.connect(self._on_taken)

    def _from_worker(self, message):
        reemit(self, message)

    def start(self, keys, engine):
        """After a click. False when one runs already, or there is nothing to download."""
        if self.keys or self._over or not keys:
            return False
        from whispernib.homophone_candidates import dictionary_dir
        self.keys, self._engine, self.failure = frozenset(keys), engine, None
        self.done, self.total, self.waiting = 0, candidate_files.total_size(keys), True
        self._cancel = resumable.CancelEvent()
        cancel, relay, folder = self._cancel, self._relay, dictionary_dir()
        wanted = sorted(self.keys)      # the dictionary first: without it there is no list
        updater.Worker(functools.partial(_fetch, wanted, folder, cancel, relay),
                       functools.partial(relay.send, '_fetched')).start()
        self.changed.emit()
        return True

    def cancel(self):
        if self._cancel is not None:
            self._cancel.set()

    def shutdown(self):
        """The program ends. What has come of a file stays for the next time (resumable.py)."""
        self._over = True
        if self._cancel is not None:
            self._cancel.pause()

    def _on_progress(self, done, total):
        waited, self.waiting = self.waiting, False
        self.done, self.total = done, total
        (self.changed if waited else self.progressed).emit()

    def _on_broken(self):
        self.waiting = True
        self.changed.emit()

    def _on_fetched(self, failure, error):
        cancelled, self._cancel = self._cancel.is_set(), None
        if self._over:
            return
        if error is not None and not cancelled:
            failure = candidate_files.Failure(candidate_files.OTHER, '', False)
        self.failure = None if cancelled else failure
        # also after a failure: the first of two files may be here
        correction_panel._candidate_pool().submit(_take, self._engine, self._relay)

    def _on_taken(self):
        if not self._engine.faults:
            self.failure = None
        self.keys, self._engine = frozenset(), None
        self.changed.emit()


_DOWNLOAD = []


def the_download():
    """The one of the program, made when it is first asked for."""
    if not _DOWNLOAD:
        _DOWNLOAD.append(FilesDownload())
    return _DOWNLOAD[0]


def end_download():
    """The program ends."""
    for download in _DOWNLOAD:
        download.shutdown()


class FilesMessage(Message):
    """Hidden, and without height, while the files are in order. `engine()` is the CandidateEngine or None; only its
    `faults` are read here, no file."""

    def __init__(self, engine, download=None):
        super().__init__(variant='warning')
        self._engine = engine
        self._files = download or the_download()
        self.setObjectName('correction_files_message')
        self.hide()
        self.button = self.row = None       # made when there is something to say: almost nobody needs them
        self._files.changed.connect(self.refresh)
        self._files.progressed.connect(self._show_progress)

    def _build(self):
        self.button = Button('', 'primary', icon='download-simple')
        self.button.setObjectName('correction_files_button')
        self.button.setAutoDefault(False)
        self.button.clicked.connect(self.act)
        self.add_action(self.button)
        self.row = DownloadRow({
            'waiting': translate('app_window', 'Connecting…'),
            'downloaded': translate('app_window', 'Downloaded'),
            'checking': translate('app_window', 'Checking the file…'),
            'cancel': translate('app_window', 'Cancel'),
            'retry': translate('app_window', 'Retry')}, color='primary', percent_position='center')
        self.row.setObjectName('correction_files_download')
        self.row.cancelRequested.connect(self._files.cancel)
        self.row.retryRequested.connect(self.act)
        self.actions.insertWidget(0, self.row, 1)
        self.row.hide()

    def _faults(self):
        return getattr(self._engine(), 'faults', frozenset())

    def act(self):
        """The click, the only thing that downloads anything."""
        if self._files.start(self._faults(), self._engine()):
            ClickGuard(self)        # 「取消」 may be under the pointer now, and a double click goes on

    def refresh(self):
        files = self._files
        running = bool(files.keys)
        keys = files.keys or self._faults()
        failure = None if running else files.failure
        text = FAULTS.get(keys)
        if text is not None:
            if self.row is None:
                self._build()
            words = join_sentences((tr(text), self._also(failure)))
            if words != self.text():
                self.setText(words)
            self._show_button(keys)
            if running:
                self._show_progress()
            elif failure is not None:
                reason = tr(FAILURES[failure.kind])
                if (self.row.state, self.row.text()) != ('failed', reason):
                    self.row.set_failed(reason)
            as_row = running or failure is not None
            self.button.setVisible(not as_row)
            self.row.setVisible(as_row)
            # the row takes the whole width; a button alone stays at the left
            self.actions.setStretch(self.actions.count() - 1, 0 if as_row else 1)
        self.setVisible(text is not None)

    @staticmethod
    def _also(failure):
        """What helps besides another try."""
        if failure is None:
            return ''
        if failure.kind in (candidate_files.FULL, candidate_files.FOLDER):
            return tr(THE_FOLDER).format(folder=failure.folder)
        return tr(GET_AGAIN if failure.by_hand else INSTALL_AGAIN)

    def _show_button(self, keys):
        size = f'{round(candidate_files.total_size(keys) / 1e6)} MB'
        text = tr(DOWNLOAD_ONE if len(keys) == 1 else DOWNLOAD_MORE).format(size=size)
        if text != self.button.text():
            self.button.setText(text)
            self.button.setAccessibleName(text)
        names = '\n'.join(candidate_files.FILES[key].name for key in sorted(keys))
        self.button.setToolTip(names)
        self.row.retry_button.setToolTip(names)

    def _show_progress(self):
        """Moves the bar and nothing else."""
        files, row = self._files, self.row
        if row is None:         # the page was made while a download ran, and has not been shown
            return
        if files.waiting:
            if row.state != 'waiting':
                row.set_waiting()
        elif files.done >= files.total:
            if row.state != 'checking':
                row.set_bytes(files.done, files.total)
                row.set_checking()
        else:
            row.set_bytes(files.done, files.total)
