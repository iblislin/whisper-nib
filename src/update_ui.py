# Copyright 2026 Iblis Lin <iblis@apache.org>
# SPDX-License-Identifier: Apache-2.0
"""
The tray side of the in-app updater (updater.py): menu items, notifications, the
confirmation dialog and the download progress. Nothing downloads until the user clicks
「更新到 X.Y.Z…」 and confirms.
"""
import threading

from PySide6.QtCore import QObject, QTimer, Qt, Signal
from PySide6.QtGui import QAction
from PySide6.QtWidgets import QMessageBox, QProgressDialog

import updater
from ui import theme

CHECK_LABEL = '檢查更新'
DIALOG_TITLE = 'WhisperWriter 更新'


def update_label(version):
    return f'更新到 {version}…'


def human_size(n):
    return f'{n / 1e9:.2f} GB' if n >= 1e9 else f'{n / 1e6:.0f} MB'


def confirm_text(update, installed):
    return (f'要從 {installed} 更新到 <b>{update.version}</b> 嗎？<br><br>'
            f'下載 {update.msi.get("name")}（{human_size(update.size)}），核對 SHA-256 後，'
            'WhisperWriter 會先結束，安裝完成後自動重新開啟。設定會保留。<br><br>'
            f'更新內容：<a href="{update.html_url}">{update.html_url}</a>')


class UpdateController(QObject):
    """
    Owns the updater for one app run. `notify(title, message)` shows a tray notification;
    `quit_app()` ends the app cleanly (stopping whisper-server) once the helper is running.
    """
    checkFinished = Signal(object, object, bool)    # update, error, manual
    downloadProgress = Signal(object, object)       # done bytes, total bytes
    downloadFinished = Signal(object, object)       # path, error

    def __init__(self, notify, quit_app, auto_check=True, upd=None, reason='', parent=None,
                 updates_dir=None):
        super().__init__(parent)
        self.notify = notify
        self.quit_app = quit_app
        self.auto_check = auto_check
        self.updater = upd
        self.reason = reason
        self.updates_dir = updates_dir or updater.updates_dir()
        self.pending = None          # the Update on offer
        self.announced = set()       # versions already notified this run
        self.checking = False
        self.cancel_event = None
        self.progress_dialog = None
        self.timer = None
        self.check_action = None
        self.update_action = None
        self.checkFinished.connect(self.on_check_finished)
        self.downloadProgress.connect(self.on_download_progress)
        self.downloadFinished.connect(self.on_download_finished)

    # -- tray menu ---------------------------------------------------------------------------

    def add_actions(self, menu, parent):
        self.check_action = QAction(CHECK_LABEL, parent)
        self.check_action.triggered.connect(lambda: self.check(manual=True))
        if self.updater is None:
            self.check_action.setEnabled(False)
            self.check_action.setToolTip(f'這個版本無法自動更新（{self.reason}）')
        menu.addAction(self.check_action)
        self.update_action = QAction('', parent)
        self.update_action.setVisible(False)
        self.update_action.triggered.connect(self.start_update)
        menu.addAction(self.update_action)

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
        self.notify(DIALOG_TITLE, message)

    # -- check -------------------------------------------------------------------------------

    def check(self, manual):
        if self.updater is None:
            if manual:
                self.notify(DIALOG_TITLE, f'這個版本無法自動更新（{self.reason}）。')
            return
        if self.checking or self.cancel_event is not None:
            return
        self.checking = True
        if manual and self.check_action is not None:
            self.check_action.setEnabled(False)
        updater.Worker(lambda: self.updater.check()[0],
                       lambda result, error: self.checkFinished.emit(result, error, manual)).start()

    def on_check_finished(self, update, error, manual):
        self.checking = False
        if self.check_action is not None:
            self.check_action.setEnabled(True)
        if error is not None:
            print(f'updater: check failed: {error}')
            if manual:
                self.notify(DIALOG_TITLE, f'檢查更新失敗：{error}')
            return
        if update is None:
            if manual:
                self.notify(DIALOG_TITLE, f'目前的 {self.updater.installed} 已是最新版本。')
            return
        self.pending = update
        if self.update_action is not None:
            self.update_action.setText(update_label(update.version))
            self.update_action.setVisible(True)
        if manual or update.version not in self.announced:
            self.announced.add(update.version)
            self.notify(DIALOG_TITLE, f'有新版本 {update.version} 可以更新，'
                                      f'請從系統匣選單選「{update_label(update.version)}」。')

    # -- download and install ----------------------------------------------------------------

    def start_update(self):
        update = self.pending
        if update is None or self.cancel_event is not None:
            return
        box = QMessageBox(QMessageBox.Question, DIALOG_TITLE,
                          confirm_text(update, self.updater.installed),
                          QMessageBox.Yes | QMessageBox.No)
        box.setTextFormat(Qt.RichText)
        box.setTextInteractionFlags(Qt.TextBrowserInteraction)
        box.setDefaultButton(QMessageBox.No)
        theme.mark(box.button(QMessageBox.Yes), theme.PRIMARY_VARIANT)
        if box.exec() != QMessageBox.Yes:
            print(f'updater: update to {update.version} declined')
            return
        print(f'updater: update to {update.version} confirmed')
        self.cancel_event = threading.Event()
        self.progress_dialog = QProgressDialog(f'下載 {update.msi.get("name")}…', '取消', 0, 1000)
        self.progress_dialog.setWindowTitle(DIALOG_TITLE)
        self.progress_dialog.setMinimumDuration(0)
        self.progress_dialog.setAutoClose(False)
        self.progress_dialog.setAutoReset(False)
        self.progress_dialog.canceled.connect(self.cancel_event.set)
        self.progress_dialog.setValue(0)
        self.progress_dialog.show()
        if self.update_action is not None:
            self.update_action.setEnabled(False)
        event = self.cancel_event
        updater.Worker(
            lambda: self.updater.download(update, self.updates_dir,
                                          progress=self.downloadProgress.emit, cancel=event),
            self.downloadFinished.emit).start()

    def on_download_progress(self, done, total):
        dlg = self.progress_dialog
        if dlg is None:
            return
        if total:
            dlg.setValue(min(1000, int(done * 1000 / total)))
            dlg.setLabelText(f'下載 {self.pending.msi.get("name")}：'
                             f'{human_size(done)} / {human_size(total)}')

    def _close_progress(self):
        if self.progress_dialog is not None:
            self.progress_dialog.canceled.disconnect()
            self.progress_dialog.close()
            self.progress_dialog = None

    def on_download_finished(self, path, error):
        cancelled = self.cancel_event is not None and self.cancel_event.is_set()
        self.cancel_event = None
        self._close_progress()
        if self.update_action is not None:
            self.update_action.setEnabled(True)
        if error is not None:
            if isinstance(error, updater.Cancelled) or cancelled:
                self.notify(DIALOG_TITLE, '已取消更新，仍使用目前的版本。')
            else:
                print(f'updater: download failed: {error}')
                self.notify(DIALOG_TITLE, f'更新失敗：{error}。仍使用目前的版本。')
            return
        self.install(path)

    def install(self, path):
        version = self.pending.version
        try:
            proc = updater.launch_helper(path, version)
        except OSError as e:
            print(f'updater: could not start the install helper: {e}')
            self.notify(DIALOG_TITLE, f'無法啟動安裝程式（{e}），仍使用目前的版本。')
            return
        print(f'updater: install helper pid {getattr(proc, "pid", "?")} will install {path}; quitting')
        self.quit_app()
