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
import sys
import threading

from PySide6.QtCore import QObject, QProcess, QSize, Qt, QTimer, QUrl, Signal
from PySide6.QtGui import QAction, QDesktopServices
from PySide6.QtWidgets import QHBoxLayout, QLabel, QPushButton, QVBoxLayout, QWidget

import icons
import models
import updater
from i18n import QT_TRANSLATE_NOOP, translate
from semantic_qt import LoaderRing, Message, Modal, Progress, TextArea
from semantic_qt.modal import ACCEPT, REJECT
from semantic_qt.stylesheet import PRIMARY_VARIANT, ROLE, VARIANT

# English source texts (context 'update_ui'), translated where they are shown.
CHECK_LABEL = QT_TRANSLATE_NOOP('update_ui', 'Check for updates')
DIALOG_TITLE = QT_TRANSLATE_NOOP('update_ui', 'WhisperWriter update')
MODEL_DIALOG_TITLE = QT_TRANSLATE_NOOP('update_ui', 'Download model')
MISMATCH_WARNING = QT_TRANSLATE_NOOP(
    'update_ui', 'The file does not match the release; downloading it again is recommended')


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
        self.row_parts = {}           # model key -> ModelRow
        # No 「關閉」 button (rc.6 item 18b): the window's own close and Escape are the way out,
        # as in a Fomantic modal, so the actions bar has nothing to hold.
        self.actions.hide()

    def _say(self, variant, text):
        self.message.set_variant(variant)
        self.message.setText(text)
        self.message.setVisible(bool(text))

    def show_error(self, text):
        self._say('warning', text)

    def show_models(self, listing, environ=None, local=None):
        """One row per model. A model with a file on this computer starts as 'verifying' (its
        button disabled, a loader turning) until `set_check` brings the verdict; `local` is the
        set of model keys that have one (found from the disk when not given)."""
        self.message.hide()
        for remote in listing.models:
            if local is None:
                present = bool(models.local_candidates(remote, environ))
            else:
                present = remote.key in local
            row = ModelRow(remote)
            row.button.clicked.connect(lambda _checked=False, r=remote: self.chosen.emit(r))
            self.content_layout.addWidget(row)
            self.rows.append((remote, row.button))
            self.row_parts[remote.key] = row
            row.set_state('verifying' if present else 'absent')

    def row_state(self, key):
        return self.row_parts[key].state

    def set_check(self, remote, check):
        """The verdict (models.LocalCheck) of one row's local file."""
        row = self.row_parts.get(remote.key)
        if row is not None:
            row.set_state(check.state)


def _download_icon(button, inverted):
    """Phosphor `download-simple` on a download button; the weight follows the physical size."""
    from semantic_qt import tokens
    from semantic_qt.form import qcolor
    side = max(1, button.fontInfo().pixelSize())
    colour = tokens.BUTTON_TEXT_INVERTED if inverted else tokens.BUTTON_TEXT
    button.setIcon(icons.icon('download-simple', side, qcolor(colour), button.devicePixelRatioF()))
    button.setIconSize(QSize(side, side))


class ModelRow(QWidget):
    """One model of the list: title, description, a warning (a file that is not the release's),
    a loader while the file is hashed, and the button. `set_state` is the only thing that
    changes what they say (rc.6 item 16):

        absent      「下載」, as before (primary when recommended)
        verifying   a loader and 「驗證中…」; the button is disabled
        verified    the button reads 「已下載，已驗證」 and is disabled
        mismatch    「重新下載」 enabled and a warning 「檔案與發布版本不符，建議重新下載」
        unverified  the release gave nothing to compare with: 「重新下載」, noted as downloaded
    """

    def __init__(self, remote, parent=None):
        super().__init__(parent)
        self.remote = remote
        self.state = None
        layout = QHBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        text = QVBoxLayout()
        title = QLabel(translate('update_ui', '{file} ({size})').format(
            file=remote.file, size=human_size(remote.size)))
        title.setTextFormat(Qt.PlainText)
        title.setProperty(ROLE, 'field-label')
        text.addWidget(title)
        self.note = QLabel()
        self.note.setTextFormat(Qt.PlainText)
        self.note.setWordWrap(True)
        text.addWidget(self.note)
        self.warning = Message(None, translate('update_ui', MISMATCH_WARNING), variant='warning')
        self.warning.hide()
        text.addWidget(self.warning)
        layout.addLayout(text, 1)
        self.ring = LoaderRing(inverted=True)
        self.ring.hide()
        layout.addWidget(self.ring, 0, Qt.AlignVCenter)
        self.button = QPushButton()
        self.button.setObjectName('model_download_' + remote.key)
        self.button.setAutoDefault(False)
        layout.addWidget(self.button, 0, Qt.AlignVCenter)

    def set_state(self, state):
        remote, button = self.remote, self.button
        self.state = state
        description = remote.description
        verifying = state == 'verifying'
        if verifying:
            description = translate('update_ui', '{description} Verifying…').format(
                description=description)
            self.ring.show()
            self.ring.animation.start()
        else:
            self.ring.animation.stop()
            self.ring.hide()
        if state == 'unverified':
            description = translate('update_ui', '{description} (already downloaded)').format(
                description=description)
        self.note.setText(description)
        self.warning.setVisible(state == 'mismatch')
        if state == 'verified':
            text = translate('update_ui', 'Downloaded and verified')
        elif state == 'absent':
            text = translate('update_ui', 'Download')
        else:
            text = translate('update_ui', 'Download again')
        button.setText(text)
        button.setEnabled(state not in ('verifying', 'verified'))
        primary = remote.recommended and state in ('absent', 'mismatch')
        button.setProperty(VARIANT, PRIMARY_VARIANT if primary else None)
        button.style().unpolish(button)
        button.style().polish(button)
        _download_icon(button, primary)


def reveal_in_folder(path, platform=None, start_detached=None, open_url=None):
    """Show `path` in the file manager (#63): Explorer opens its folder with the file selected;
    elsewhere the folder is opened (there is no portable "select"). True when it was started."""
    platform = platform or sys.platform
    if platform == 'win32':
        start = start_detached or QProcess.startDetached
        return bool(start('explorer.exe', ['/select,', os.path.normpath(path)]))
    opener = open_url or QDesktopServices.openUrl
    return bool(opener(QUrl.fromLocalFile(os.path.dirname(os.path.abspath(path)))))


class DownloadedModal(Modal):
    """The finished download (#63): which file, where it is (the full path, selectable),
    「開啟資料夾」 (Explorer with the file selected; the dialog stays), and 「使用這個模型」, which
    sets the model path and rebuilds the engine. A model that is already the one in use says
    so instead, and offers no switch. 「關閉」 changes nothing."""

    useRequested = Signal(str)

    def __init__(self, path, in_use, reveal, parent=None):
        super().__init__(tr_models(MODEL_DIALOG_TITLE), translate(
            'update_ui', '{file} was downloaded and verified.').format(file=os.path.basename(path)),
            parent)
        self.setModal(False)
        self.path = path
        where = QLabel(translate('update_ui', 'Saved to'))
        where.setProperty(ROLE, 'field-label')
        self.content_layout.addWidget(where)
        # three lines: a Windows path under a long user name wraps to three in this dialog
        self.path_box = TextArea(path, rows=3)
        self.path_box.setReadOnly(True)
        self.content_layout.addWidget(self.path_box)
        self.in_use_message = None
        if in_use:
            self.in_use_message = Message(None, translate(
                'update_ui', 'This model is the one in use.'), variant='positive')
            self.content_layout.addWidget(self.in_use_message)
        # 「開啟資料夾」 does not close the dialog: the user may still want to use the model
        self.folder_button = QPushButton(translate('update_ui', 'Open folder'))
        self.folder_button.setAutoDefault(False)
        self.folder_button.clicked.connect(lambda _checked=False: reveal(path))
        self.actions_layout.addWidget(self.folder_button)
        self.close_button = self.add_action(translate('update_ui', 'Close'), REJECT,
                                            primary=in_use)
        self.use_button = None
        if not in_use:
            self.use_button = self.add_action(translate('update_ui', 'Use this model'), ACCEPT,
                                              primary=True)
            self.use_button.clicked.connect(lambda _checked=False: self.useRequested.emit(path))

    def path_text(self):
        return self.path_box.toPlainText()


class ModelController(QObject):
    """
    The 「下載模型」 flow: list the models release, let the user pick, download with progress
    and cancel, then hand the new file to `on_installed(path)` (main.py rebuilds the engine, no
    restart) and show the finished download (DownloadedModal). `client_factory()` returns
    (updater.Updater-like client or None, reason). Nothing is requested before the user clicks
    「下載模型」, and nothing is downloaded before a model is picked. The client's token never
    appears in anything shown or logged.

    `redownload()` (#62) downloads a catalogue model again over a corrupt file.
    """
    listFinished = Signal(object, object)           # listing, error
    relistFinished = Signal(object, object)         # listing, error (a redownload's)
    downloadProgress = Signal(object, object)       # done bytes, total bytes
    downloadFinished = Signal(object, object)       # path, error
    modelChecked = Signal(object, object)           # RemoteModel, models.LocalCheck (rc.6 item 16)
    stateChanged = Signal()

    def __init__(self, client_factory, notify, on_installed, parent=None, models_dir=None,
                 digests=None):
        super().__init__(parent)
        self.client_factory = client_factory
        self.notify = notify
        self.on_installed = on_installed
        self.models_dir = models_dir or models.models_dir
        self.digests = digests              # a models.DigestCache; the app-wide one when None
        self.check_cancel = None            # set to stop the hashing of a closed dialog
        self.modelChecked.connect(self.on_model_checked)
        self.client = None
        self.listing = None
        self.list_modal = None
        self.progress_modal = None
        self.downloaded_modal = None         # the finished download's dialog (#63)
        self.cancel_event = None
        self.downloading = False
        self._redownload = None              # (model key, path) while its listing is fetched
        # main.py hands over what the finished-download dialog does (bind_model_actions); until
        # then it only shows the file
        self.use_model = None                # use_model(path): set the model path, rebuild
        self.model_in_use = lambda: None     # the path of the model in use now
        self.reveal = reveal_in_folder
        self.listFinished.connect(self.on_list_finished)
        self.relistFinished.connect(self.on_relist_finished)
        self.downloadProgress.connect(self.on_download_progress)
        self.downloadFinished.connect(self.on_download_finished)

    def bind_model_actions(self, use_model=None, model_in_use=None, reveal=None):
        """What the finished-download dialog's buttons do (#63): `use_model(path)` (main.py:
        set model_options.whispercpp.model_path and rebuild the engine once), `model_in_use()`
        (the path of the model in use now, or None) and `reveal(path)` (Explorer)."""
        if use_model is not None:
            self.use_model = use_model
        if model_in_use is not None:
            self.model_in_use = model_in_use
        if reveal is not None:
            self.reveal = reveal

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
            self._stop_checks()

    def _close_list(self):
        modal, self.list_modal = self.list_modal, None
        self._stop_checks()
        if modal is not None:
            modal.close()
            modal.deleteLater()

    # -- verifying what is already there (rc.6 item 16) ---------------------------------------

    def _stop_checks(self):
        event, self.check_cancel = self.check_cancel, None
        if event is not None:
            event.set()

    def _start_checks(self, listing, modal):
        """Hash every local candidate of every listed model on a worker thread and compare it
        with the release's SHA256SUMS.txt; each verdict comes back through `modelChecked` (a
        queued signal), so the GUI thread only updates a row."""
        pending = [r for r in listing.models if models.local_candidates(r)]
        if not pending:
            return
        self._stop_checks()
        cancel = self.check_cancel = threading.Event()
        client, cache = self.client, self.digests or models.DIGESTS

        def work():
            try:
                expected = models.fetch_expected(client, listing)
            except Exception as e:          # no network, 401 ...: compare with nothing
                print(f'models: could not read the checksums to verify local files: '
                      f'{type(e).__name__}')
                expected = None
            for remote in pending:
                if cancel.is_set():
                    return
                try:
                    check = models.check_local(remote, expected, cache, cancel=cancel)
                except Exception as e:      # a file vanishing mid-way must not strand a loader
                    print(f'models: could not check {remote.file}: {type(e).__name__}')
                    check = models.LocalCheck('unverified', None)
                if not cancel.is_set():
                    self.modelChecked.emit(remote, check)

        threading.Thread(target=work, daemon=True, name='model-verify').start()

    def on_model_checked(self, remote, check):
        modal = self.list_modal
        if modal is not None:
            modal.set_check(remote, check)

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
        self._start_checks(listing, modal)

    # -- the download ------------------------------------------------------------------------

    def redownload(self, key, path):
        """#62: download the catalogue model `key` again over the file at `path`, a model that
        failed to load. It is replaced in place -- under its own name, in its own folder, so the
        configured path stays right -- through <name>.part and a rename once the checksum
        matched; a failed download leaves the file as it was. Nothing is written to the
        configuration. The engine is rebuilt afterwards like after any download."""
        if self.downloading:
            if self.progress_modal is not None:
                self.progress_modal.show()
                self.progress_modal.raise_()
            return
        client, reason = self.client_factory()
        if client is None:
            self.notify(tr_models(MODEL_DIALOG_TITLE), translate(
                'update_ui', 'This build cannot download models ({reason}). Copy a ggml model '
                             'file into {folder} instead.').format(
                    reason=reason, folder=self.models_dir()))
            return
        self.client = client
        self._redownload = (key, path)
        updater.Worker(lambda: models.fetch_listing(client), self.relistFinished.emit).start()

    def on_relist_finished(self, listing, error):
        target, self._redownload = self._redownload, None
        if target is None:
            return
        title = tr_models(MODEL_DIALOG_TITLE)
        if error is not None:
            print(f'models: listing failed: {error}')
            self.notify(title, translate('update_ui', 'Could not list the models: {error}').format(
                error=error))
            return
        key, path = target
        remote = next((r for r in listing.models if r.key == key), None)
        if remote is None:
            self.notify(title, translate('update_ui', 'The models release does not list this '
                                                      'model.'))
            return
        self.listing = listing
        self.start_download(remote, replace=path)

    def start_download(self, remote, replace=None):
        if self.downloading or self.client is None or self.listing is None:
            return
        self._close_list()
        self._close_downloaded()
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
        client, listing, event = self.client, self.listing, self.cancel_event
        if replace:
            folder, name = os.path.split(replace)
        else:
            folder, name = self.models_dir(), None
        updater.Worker(
            lambda: models.download_model(client, listing, remote, folder,
                                          progress=self.downloadProgress.emit, cancel=event,
                                          name=name),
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
        self._show_downloaded(path)

    # -- after the download (#63) -------------------------------------------------------------

    def _show_downloaded(self, path):
        self._close_downloaded()
        try:
            current = self.model_in_use()
        except Exception as e:      # noqa: BLE001 -- the dialog must not depend on the lookup
            print(f'models: could not tell which model is in use: {type(e).__name__}')
            current = None
        in_use = bool(current) and _same_file(current, path)
        modal = DownloadedModal(path, in_use, lambda p: self.reveal(p))
        modal.useRequested.connect(self._use_requested)
        self.downloaded_modal = modal
        modal.show()

    def _use_requested(self, path):
        if self.use_model is not None:
            self.use_model(path)

    def _close_downloaded(self):
        modal, self.downloaded_modal = self.downloaded_modal, None
        if modal is not None:
            modal.close()
            modal.deleteLater()


def _same_file(a, b):
    return os.path.normcase(os.path.abspath(a)) == os.path.normcase(os.path.abspath(b))
