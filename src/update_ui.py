# Copyright 2026 Iblis Lin <iblis@apache.org>
# SPDX-License-Identifier: Apache-2.0
"""
The tray side of the in-app updater (updater.py): menu items, notifications, the
confirmation dialog and the download progress. Nothing downloads until the user clicks
「更新到 X.Y.Z…」 and confirms.

Both dialogs are themed semantic_qt components (rc.4 wave E): the confirmation is a Modal, the
download a Modal holding a Progress (「已下載 X / Y MB」, red with the reason on failure).

rc.5 item 22 adds the model download (ModelController, below): the 「下載模型」 button of the
狀態 page lists the models release (src/models.py), the user picks one, and the same
Progress-in-Modal downloads it; afterwards the engine is rebuilt without a restart. The updater
itself now always fetches the app-only MSI, and copies the model in use into the models folder
first when it is the one the full MSI bundles (UpdateController's `before_install`).
"""
import os
import threading

from PySide6.QtCore import QObject, Qt, QTimer, Signal
from PySide6.QtGui import QAction
from PySide6.QtWidgets import QHBoxLayout, QLabel, QPushButton, QVBoxLayout, QWidget

import icons
import models
import updater
from i18n import QT_TRANSLATE_NOOP, translate
from semantic_qt import Message, Modal, Progress
from semantic_qt.modal import ACCEPT, REJECT
from semantic_qt.stylesheet import PRIMARY_VARIANT, ROLE, VARIANT

# English source texts (context 'update_ui'), translated where they are shown.
CHECK_LABEL = QT_TRANSLATE_NOOP('update_ui', 'Check for updates')
DIALOG_TITLE = QT_TRANSLATE_NOOP('update_ui', 'WhisperWriter update')
MODEL_DIALOG_TITLE = QT_TRANSLATE_NOOP('update_ui', 'Download model')


def tr(text):
    return translate('update_ui', text)


def confirm_update(update, installed, parent=None):
    """The themed 「要更新嗎？」 question; True when 「更新」 was chosen."""
    modal = Modal(tr(DIALOG_TITLE), confirm_text(update, installed), parent)
    modal.add_action(translate('update_ui', 'Cancel'), REJECT)
    modal.add_action(translate('update_ui', 'Update'), ACCEPT, primary=True)
    try:
        return modal.exec() == Modal.Accepted
    finally:
        modal.deleteLater()


class DownloadModal(Modal):
    """The download in progress: a Progress and 「取消」 (Esc too); on failure the bar turns
    red with the reason and the only action is 「關閉」."""

    def __init__(self, file_name, parent=None, title=None):
        super().__init__(title or tr(DIALOG_TITLE),
                         translate('update_ui', 'Downloading {file}…').format(file=file_name),
                         parent)
        self.setModal(False)          # the app keeps running while it downloads
        self.progress = Progress()
        self.content_layout.addWidget(self.progress)
        self.cancel_button = self.add_action(translate('update_ui', 'Cancel'), REJECT)

    def show_error(self, reason):
        self.progress.set_error(reason)
        self.cancel_button.setText(translate('update_ui', 'Close'))


def update_label(version):
    return translate('update_ui', 'Update to {version}…').format(version=version)


def human_size(n):
    return f'{n / 1e9:.2f} GB' if n >= 1e9 else f'{n / 1e6:.0f} MB'


def confirm_text(update, installed):
    return translate(
        'update_ui',
        'Update from {installed} to <b>{version}</b>?<br><br>'
        'WhisperWriter downloads {file} ({size}), checks its SHA-256, then quits and opens '
        'again once the installation has finished. Your settings are kept.<br><br>'
        'What is new: <a href="{url}">{url}</a>').format(
            installed=installed, version=update.version, file=update.msi.get('name'),
            size=human_size(update.size), url=update.html_url)


class UpdateController(QObject):
    """
    Owns the updater for one app run. `notify(title, message)` shows a tray notification;
    `quit_app()` ends the app cleanly (stopping whisper-server) once the helper is running.
    """
    checkFinished = Signal(object, object, bool)    # update, error, manual
    downloadProgress = Signal(object, object)       # done bytes, total bytes
    downloadFinished = Signal(object, object)       # path, error
    # something the Updates tab shows changed: a check began or ended, a download began or ended
    stateChanged = Signal()

    def __init__(self, notify, quit_app, auto_check=True, upd=None, reason='', parent=None,
                 updates_dir=None, before_install=None):
        super().__init__(parent)
        # called on the download's worker thread once the MSI is verified and BEFORE the helper
        # runs it; it may raise updater.UpdateError to stop the update (rc.5 item 22: the copy
        # of the bundled model into the models folder)
        self.before_install = before_install
        self.notify = notify
        self.quit_app = quit_app
        self.auto_check = auto_check
        self.updater = upd
        self.reason = reason
        self.updates_dir = updates_dir or updater.updates_dir()
        self.pending = None          # the Update on offer
        self.announced = set()       # versions already notified this run
        self.checking = False
        # What the last check found, for the Updates tab: ('available', Update),
        # ('latest', installed version) or ('error', message); None before the first check.
        self.last_check = None
        self.downloading = False
        self.cancel_event = None
        self.progress_modal = None
        self.timer = None
        self.check_action = None
        self.update_action = None
        self.checkFinished.connect(self.on_check_finished)
        self.downloadProgress.connect(self.on_download_progress)
        self.downloadFinished.connect(self.on_download_finished)

    # -- tray menu ---------------------------------------------------------------------------

    def add_actions(self, menu, parent):
        self.check_action = QAction(icons.menu_icon('arrows-clockwise', menu), tr(CHECK_LABEL), parent)
        self.check_action.triggered.connect(lambda: self.check(manual=True))
        if self.updater is None:
            self.check_action.setEnabled(False)
            self.check_action.setToolTip(self._cannot_update())
        menu.addAction(self.check_action)
        self.update_action = QAction(icons.menu_icon('download-simple', menu), '', parent)
        self.update_action.setVisible(False)
        self.update_action.triggered.connect(self.start_update)
        menu.addAction(self.update_action)

    def _cannot_update(self):
        return translate('update_ui', 'This version cannot update itself ({reason})').format(
            reason=self.reason)

    def start(self):
        """Report the previous update's outcome; schedule the automatic checks."""
        self.report_last_result()
        if self.updater is None or not self.auto_check:
            if self.updater is not None:
                print('updater: automatic checks off (updates.auto_check: false)')
            return
        QTimer.singleShot(updater.FIRST_CHECK_DELAY_S * 1000, lambda: self.check(manual=False))
        self.timer = QTimer(self)
        self.timer.setInterval(updater.CHECK_INTERVAL_S * 1000)
        self.timer.timeout.connect(lambda: self.check(manual=False))
        self.timer.start()

    def report_last_result(self):
        result = updater.take_last_result(self.updates_dir)
        if result is None:
            return
        ok, message = updater.describe_result(result)
        print(f'updater: previous update result {result.get("exit_code")!r} for {result.get("version")!r}')
        if ok:
            updater.prune(self.updates_dir, keep=None)   # the installed MSI is no longer needed
        self.notify(tr(DIALOG_TITLE), message)

    # -- check -------------------------------------------------------------------------------

    def check(self, manual):
        if self.updater is None:
            if manual:
                self.notify(tr(DIALOG_TITLE), translate(
                    'update_ui', 'This version cannot update itself ({reason}).').format(
                        reason=self.reason))
            return
        if self.checking or self.cancel_event is not None:
            return
        self.checking = True
        self.stateChanged.emit()
        if manual and self.check_action is not None:
            self.check_action.setEnabled(False)
        updater.Worker(lambda: self.updater.check()[0],
                       lambda result, error: self.checkFinished.emit(result, error, manual)).start()

    def on_check_finished(self, update, error, manual):
        self.checking = False
        if error is not None:
            self.last_check = ('error', str(error))
        elif update is None:
            self.last_check = ('latest', self.updater.installed)
        else:
            self.last_check = ('available', update)
        self.stateChanged.emit()
        if self.check_action is not None:
            self.check_action.setEnabled(True)
        if error is not None:
            print(f'updater: check failed: {error}')
            if manual:
                self.notify(tr(DIALOG_TITLE), translate(
                    'update_ui', 'Checking for updates failed: {error}').format(error=error))
            return
        if update is None:
            if manual:
                self.notify(tr(DIALOG_TITLE), translate(
                    'update_ui', '{version} is the latest version.').format(
                        version=self.updater.installed))
            return
        self.pending = update
        if self.update_action is not None:
            self.update_action.setText(update_label(update.version))
            self.update_action.setVisible(True)
        if manual or update.version not in self.announced:
            self.announced.add(update.version)
            self.notify(tr(DIALOG_TITLE), translate(
                'update_ui', 'Version {version} is available; choose "{item}" in the tray '
                             'menu.').format(version=update.version,
                                             item=update_label(update.version)))

    # -- download and install ----------------------------------------------------------------

    def start_update(self):
        update = self.pending
        if update is None or self.cancel_event is not None:
            return
        if not confirm_update(update, self.updater.installed):
            print(f'updater: update to {update.version} declined')
            return
        print(f'updater: update to {update.version} confirmed')
        self.cancel_event = threading.Event()
        self.downloading = True
        self.stateChanged.emit()
        self._close_progress()      # a failed attempt's modal may still be open
        self.progress_modal = DownloadModal(update.msi.get('name'))
        self.progress_modal.progress.set_bytes(0, update.size)
        self.progress_modal.rejected.connect(self.cancel_event.set)
        self.progress_modal.show()
        if self.update_action is not None:
            self.update_action.setEnabled(False)
        event = self.cancel_event

        def work():
            path = self.updater.download(update, self.updates_dir,
                                         progress=self.downloadProgress.emit, cancel=event)
            if self.before_install is not None:
                self.before_install()
            return path

        updater.Worker(work, self.downloadFinished.emit).start()

    def on_download_progress(self, done, total):
        modal = self.progress_modal
        if modal is not None:
            modal.progress.set_bytes(done, total)

    def _close_progress(self):
        modal, self.progress_modal = self.progress_modal, None
        if modal is not None:
            try:
                modal.rejected.disconnect()
            except (RuntimeError, TypeError):
                pass     # nothing connected (the failure state already disconnected it)
            modal.close()
            modal.deleteLater()

    def on_download_finished(self, path, error):
        cancelled = self.cancel_event is not None and self.cancel_event.is_set()
        self.cancel_event = None
        self.downloading = False
        self.stateChanged.emit()
        if self.update_action is not None:
            self.update_action.setEnabled(True)
        if error is not None and not (isinstance(error, updater.Cancelled) or cancelled):
            print(f'updater: download failed: {error}')
            # the reason stays in the dialog, red, until the user closes it
            modal = self.progress_modal
            if modal is not None:
                try:
                    modal.rejected.disconnect()
                except (RuntimeError, TypeError):
                    pass
                modal.show_error(translate('update_ui', 'Update failed: {error}').format(
                    error=error))
            self.notify(tr(DIALOG_TITLE), translate(
                'update_ui', 'Update failed: {error}. The current version stays in use.').format(
                    error=error))
            return
        self._close_progress()
        if error is not None:
            self.notify(tr(DIALOG_TITLE), translate(
                'update_ui', 'Update cancelled; the current version stays in use.'))
            return
        self.install(path)

    def install(self, path):
        version = self.pending.version
        try:
            proc = updater.launch_helper(path, version)
        except OSError as e:
            print(f'updater: could not start the install helper: {e}')
            self.notify(tr(DIALOG_TITLE), translate(
                'update_ui', 'Could not start the installer ({error}); the current version '
                             'stays in use.').format(error=e))
            return
        print(f'updater: install helper pid {getattr(proc, "pid", "?")} will install {path}; quitting')
        self.quit_app()


# --- rc.5 item 22: the model download ------------------------------------------------------------

def tr_models(text):
    return translate('update_ui', text)


class ModelListModal(Modal):
    """The models of the models release, each with its size, a short description and a button;
    `chosen` carries the RemoteModel picked. While the list is fetched it says so; when it
    cannot be fetched (no token, no network) it says why, in a warning Message."""

    chosen = Signal(object)

    def __init__(self, parent=None):
        super().__init__(tr_models(MODEL_DIALOG_TITLE), '', parent)
        self.setModal(False)          # the app keeps running while the list loads
        self.message = Message(None, translate('update_ui', 'Loading the model list…'),
                               variant='info')
        self.content_layout.addWidget(self.message)
        self.rows = []                # [(RemoteModel, QPushButton)]
        self.close_button = self.add_action(translate('update_ui', 'Close'), REJECT)

    def _say(self, variant, text):
        self.message.set_variant(variant)
        self.message.setText(text)
        self.message.setVisible(bool(text))

    def show_error(self, text):
        self._say('warning', text)

    def show_models(self, listing, environ=None):
        self.message.hide()
        for remote in listing.models:
            installed = models.is_installed(remote, environ)
            row = QWidget()
            layout = QHBoxLayout(row)
            layout.setContentsMargins(0, 0, 0, 0)
            text = QVBoxLayout()
            title = QLabel(translate('update_ui', '{file} ({size})').format(
                file=remote.file, size=human_size(remote.size)))
            title.setTextFormat(Qt.PlainText)
            title.setProperty(ROLE, 'field-label')
            text.addWidget(title)
            details = remote.description
            if installed:
                details = translate('update_ui', '{description} (already downloaded)').format(
                    description=details)
            note = QLabel(details)
            note.setTextFormat(Qt.PlainText)
            note.setWordWrap(True)
            text.addWidget(note)
            layout.addLayout(text, 1)
            button = QPushButton(translate('update_ui', 'Download again') if installed
                                 else translate('update_ui', 'Download'))
            button.setObjectName('model_download_' + remote.key)
            button.setAutoDefault(False)
            if remote.recommended and not installed:
                button.setProperty(VARIANT, PRIMARY_VARIANT)
            button.clicked.connect(lambda _checked=False, r=remote: self.chosen.emit(r))
            layout.addWidget(button, 0, Qt.AlignVCenter)
            self.content_layout.addWidget(row)
            self.rows.append((remote, button))


class ModelController(QObject):
    """
    The 「下載模型」 flow: list the models release, let the user pick, download with progress
    and cancel, then hand the new file to `on_installed(path)` (main.py rebuilds the engine, no
    restart). `client_factory()` returns (updater.Updater-like client or None, reason).
    Nothing is requested before the user clicks 「下載模型」, and nothing is downloaded before a
    model is picked. The client's token never appears in anything shown or logged.
    """
    listFinished = Signal(object, object)           # listing, error
    downloadProgress = Signal(object, object)       # done bytes, total bytes
    downloadFinished = Signal(object, object)       # path, error
    stateChanged = Signal()

    def __init__(self, client_factory, notify, on_installed, parent=None, models_dir=None):
        super().__init__(parent)
        self.client_factory = client_factory
        self.notify = notify
        self.on_installed = on_installed
        self.models_dir = models_dir or models.models_dir
        self.client = None
        self.listing = None
        self.list_modal = None
        self.progress_modal = None
        self.cancel_event = None
        self.downloading = False
        self.listFinished.connect(self.on_list_finished)
        self.downloadProgress.connect(self.on_download_progress)
        self.downloadFinished.connect(self.on_download_finished)

    # -- the list ----------------------------------------------------------------------------

    def open_dialog(self):
        if self.downloading:                 # one download at a time: show the one running
            if self.progress_modal is not None:
                self.progress_modal.show()
                self.progress_modal.raise_()
            return
        self._close_list()
        modal = ModelListModal()
        modal.chosen.connect(self.start_download)
        modal.finished.connect(lambda _r, m=modal: self._list_closed(m))
        self.list_modal = modal
        modal.show()
        client, reason = self.client_factory()
        self.client = client
        if client is None:
            modal.show_error(translate(
                'update_ui', 'This build cannot download models ({reason}). Copy a ggml model '
                             'file into {folder} instead.').format(
                    reason=reason, folder=self.models_dir()))
            return
        updater.Worker(lambda: models.fetch_listing(client), self.listFinished.emit).start()

    def _list_closed(self, modal):
        if self.list_modal is modal:
            self.list_modal = None

    def _close_list(self):
        modal, self.list_modal = self.list_modal, None
        if modal is not None:
            modal.close()
            modal.deleteLater()

    def on_list_finished(self, listing, error):
        modal = self.list_modal
        if modal is None:                    # closed meanwhile
            return
        if error is not None:
            print(f'models: listing failed: {error}')
            modal.show_error(translate('update_ui', 'Could not list the models: {error}').format(
                error=error))
            return
        self.listing = listing
        modal.show_models(listing)

    # -- the download ------------------------------------------------------------------------

    def start_download(self, remote):
        if self.downloading or self.client is None or self.listing is None:
            return
        self._close_list()
        print(f'models: downloading {remote.file}')
        self.cancel_event = threading.Event()
        self.downloading = True
        self.stateChanged.emit()
        self._close_progress()
        modal = DownloadModal(remote.file, title=tr_models(MODEL_DIALOG_TITLE))
        self.progress_modal = modal
        modal.progress.set_bytes(0, remote.size)
        modal.rejected.connect(self.cancel_event.set)
        modal.show()
        client, listing, event, folder = self.client, self.listing, self.cancel_event, self.models_dir()
        updater.Worker(
            lambda: models.download_model(client, listing, remote, folder,
                                          progress=self.downloadProgress.emit, cancel=event),
            self.downloadFinished.emit).start()

    def on_download_progress(self, done, total):
        modal = self.progress_modal
        if modal is not None:
            modal.progress.set_bytes(done, total)

    def _close_progress(self):
        modal, self.progress_modal = self.progress_modal, None
        if modal is not None:
            try:
                modal.rejected.disconnect()
            except (RuntimeError, TypeError):
                pass
            modal.close()
            modal.deleteLater()

    def on_download_finished(self, path, error):
        cancelled = self.cancel_event is not None and self.cancel_event.is_set()
        self.cancel_event = None
        self.downloading = False
        self.stateChanged.emit()
        title = tr_models(MODEL_DIALOG_TITLE)
        if error is not None and not (isinstance(error, updater.Cancelled) or cancelled):
            print(f'models: download failed: {error}')
            modal = self.progress_modal
            if modal is not None:
                try:
                    modal.rejected.disconnect()
                except (RuntimeError, TypeError):
                    pass
                modal.show_error(translate('update_ui', 'Download failed: {error}').format(
                    error=error))
            self.notify(title, translate('update_ui', 'Download failed: {error}').format(
                error=error))
            return
        self._close_progress()
        if error is not None:
            self.notify(title, translate('update_ui', 'Download cancelled; no model was added.'))
            return
        self.notify(title, translate('update_ui', '{file} downloaded; loading it now.').format(
            file=os.path.basename(path)))
        self.on_installed(path)
