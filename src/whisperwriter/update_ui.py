# Copyright 2026 Iblis Lin <iblis@apache.org>
# SPDX-License-Identifier: Apache-2.0
"""
The in-app updater's controller (updater.py does the work): the tray's menu items, the
notifications, and the STATE of an update, which the settings window's Updates page draws
(ui/app_window.py UpdatesBlock). Nothing downloads until the user has answered the question on
that page.

Since 0.3.4 (#144) an update opens no window: `UpdateController.state` says where it is and
`stateChanged` that it, or something the page shows with it, has changed. The states:

    idle         nothing is known, or the installed version is the latest (`last_check`)
    checking     a check is running
    available    a newer version was found (`pending`)
    asking       the page asks whether to update (`start_update`, from the page, the tray or a
                 notification); confirm() goes on, decline() goes back
    downloading  `progress` is (done, total) bytes; cancel() stops it
    verifying    the last byte is in: its checksum, and what else is done before the installation
    waiting      ready to install, but the user is in the middle of something: `blockers` names
                 it, and the installation begins by itself once it is empty; cancel() gives it up
    installing   the program ends now
    failed       `failure` is the reason; confirm() (「重試」) tries again
    cancelled    by the user; start_update() asks again

The page may not exist, or be hidden, in any of them: it reads the state when it is shown. The
warning about the next restart of Windows (RestartWarning, #133) stays a window of its own.

All download sizes are written by `format_size` / `format_progress` of fomantic-qt's download row
(#143): 1 MB is 1,000,000 bytes, with one decimal.

rc.5 item 22 added the model download; since 0.2.1 #65 it is the settings' model list
(ui/model_list.py) over ModelController, below: the list fetches the models release
(src/whisperwriter/models.py), each row downloads in place with its own progress and 「取消」, and no dialog
opens. The updater itself always fetches the app-only MSI, and copies the model in use into the
models folder first when it is the one the full MSI bundles (UpdateController's
`before_install`).
"""
import functools
import html
import os
import sys
import threading

from PySide6.QtCore import QCoreApplication, QObject, QTimer, Signal
from PySide6.QtGui import QAction

from whisperwriter import icons
from whisperwriter import install_files
from whisperwriter import models
from whisperwriter import updater
from whisperwriter.i18n import QT_TRANSLATE_NOOP, translate
from whisperwriter.semantic_qt import is_loading, set_loading
from whisperwriter.ui.widgets.content_modal import ContentModal
from whisperwriter.ui.widgets.modal import ACCEPT, REJECT, Modal
from whisperwriter.ui.widgets.worker_relay import WorkerRelay, reemit

# English source texts (context 'update_ui'), translated where they are shown.
CHECK_LABEL = QT_TRANSLATE_NOOP('update_ui', 'Check for updates')
DIALOG_TITLE = QT_TRANSLATE_NOOP('update_ui', 'WhisperNib update')
# the title of the model download's notifications
MODEL_DIALOG_TITLE = QT_TRANSLATE_NOOP('update_ui', 'Download model')


def tr(text):
    return translate('update_ui', text)


NEW_MODEL_TITLE = QT_TRANSLATE_NOOP('update_ui', 'New model')
NEW_MODEL_TEXT = QT_TRANSLATE_NOOP(
    'update_ui', 'There is a new model: <b>{name}</b>.<br><br>'
                 'Download it here, then switch to it with 「Use」 in the model list.')
NEW_MODEL_CARD = QT_TRANSLATE_NOOP('update_ui', 'Model card')


def new_model_modal(rnd, parent=None):
    """The one-time notice that round `rnd` (a models.ModelRound) of the model is out (#78,
    model_notice.py): its name, a link to its model card, 「稍後」 and the primary 「下載」."""
    text = translate('update_ui', NEW_MODEL_TEXT).format(name=html.escape(rnd.name))
    text += '<br><br><a href="{url}">{label}</a>'.format(
        url=html.escape(rnd.card, quote=True), label=translate('update_ui', NEW_MODEL_CARD))
    modal = ContentModal(tr(NEW_MODEL_TITLE), text, parent)
    modal.add_action(translate('update_ui', 'Later'), REJECT)
    modal.add_action(translate('update_ui', 'Download'), ACCEPT, primary=True)
    return modal


def ask_new_model(rnd, parent=None):
    """Show the new-model notice; True when 「下載」 was chosen, False for 「稍後」, Esc or a
    closed window."""
    modal = new_model_modal(rnd, parent)
    try:
        return modal.exec() == ContentModal.Accepted
    finally:
        modal.deleteLater()


def update_label(version):
    return translate('update_ui', 'Update to {version}…').format(version=version)


IDLE, CHECKING, AVAILABLE, ASKING = 'idle', 'checking', 'available', 'asking'
DOWNLOADING, VERIFYING_FILE, WAITING = 'downloading', 'verifying', 'waiting'
INSTALLING, FAILED, CANCELLED = 'installing', 'failed', 'cancelled'
# an update is under way: no check, no second one
UNDER_WAY = (DOWNLOADING, VERIFYING_FILE, WAITING, INSTALLING)

# What an update waits for before it ends the program, as main.py's `update_blockers` names it.
# Each text completes "As soon as the following is done, WhisperNib updates itself:".
BLOCKERS = {
    'dictation': QT_TRANSLATE_NOOP(
        'update_ui', 'the recording has ended and its text has been typed'),
    'clipboard': QT_TRANSLATE_NOOP(
        'update_ui', 'the screen is unlocked and you have had two minutes to paste the text that '
                     'was left on the clipboard'),
    'transcripts': QT_TRANSLATE_NOOP(
        'update_ui', 'the files on the Transcripts page have been transcribed'),
    'export': QT_TRANSLATE_NOOP('update_ui', 'the audio export has finished'),
    'model': QT_TRANSLATE_NOOP('update_ui', 'the model download has finished'),
    'engine': QT_TRANSLATE_NOOP('update_ui', 'the model has been loaded'),
    'settings': QT_TRANSLATE_NOOP(
        'update_ui', 'the settings you changed have been applied or reverted, with the buttons at '
                     'the bottom of the settings window'),
    'correction': QT_TRANSLATE_NOOP(
        'update_ui', 'the correction you are typing has been submitted or closed'),
    'dialog': QT_TRANSLATE_NOOP('update_ui', 'the open question window has been answered'),
}
# How often a waiting update looks whether it may go on.
LOOK_MS = 500
# The page says 「正在安裝」 this long before the program starts to end; what was queued for the GUI
# thread when the last look found nothing (a recorder's text) is delivered meanwhile, and the
# look is repeated after it.
INSTALL_DELAY_MS = 100


def blocker_text(name):
    return translate('update_ui', BLOCKERS[name])


# #130: when the running program asks what Windows has queued for its folder: after the start-up
# work, and off the GUI thread.
RESTART_CHECK_DELAY_S = 20
DOWNLOAD_PAGE = 'https://github.com/iblislin/whisper-nib/releases'


class RestartWarning(ContentModal):
    """
    The warning that the next restart of Windows stops this installation from starting (#130); it
    does not block the program. warn(True) offers 「立即修復」 (#133), which keeps the dialog open,
    emits repairRequested and waits for show_result(); with False, and after a repair that failed,
    the advice is to install again after the restart. One dialog serves the whole run: an update
    refused for the same reason calls warn() again.
    """
    repairRequested = Signal()

    def __init__(self, installed, parent=None):
        super().__init__(translate('update_ui', 'WhisperNib will not start after the next restart'),
                         parent=parent)
        self.title = self.windowTitle()
        self.advice = translate(
            'update_ui',
            'An earlier update could not replace a file that was in use, so Windows will put an '
            'old file back the next time it restarts. Until then WhisperNib keeps working.'
            '<br><br>After the restart, install version <b>{version}</b> again: that repairs it, '
            'and your settings are kept. Installing it before the restart does not help.<br><br>'
            'Download page: <a href="{url}">{url}</a>').format(
                version=installed or '', url=DOWNLOAD_PAGE)
        self.offer = translate(
            'update_ui',
            'An earlier update could not replace a file that was in use, so Windows will put an '
            'old file back the next time it restarts. Until then WhisperNib keeps working.'
            '<br><br>「Repair now」 replaces that waiting old file with a copy of the one in use, '
            'so the restart changes nothing. It takes a moment, needs no administrator rights, '
            'and your settings are kept.')
        self.setModal(False)
        self.close_button = self.add_action(translate('update_ui', 'Close'), REJECT)
        self.repair_button = self.add_action(
            translate('update_ui', 'Repair now'), ACCEPT, primary=True)

    def warn(self, repairable):
        """Show the warning, in front; a repair that is running goes on and keeps its text."""
        if not is_loading(self.repair_button):
            self._say(self.title, self.offer if repairable else self.advice, repairable)
        self.show()
        self.raise_()
        self.activateWindow()

    def _finish(self, role):
        if role != ACCEPT:
            super()._finish(role)
        elif not is_loading(self.repair_button):
            set_loading(self.repair_button, True)
            self.repairRequested.emit()

    def show_result(self, repaired):
        """Say how the repair ended, also when the dialog was closed meanwhile."""
        set_loading(self.repair_button, False)
        if repaired:
            self._say(translate('update_ui', 'Repaired: restarting Windows is safe now'), translate(
                'update_ui',
                'WhisperNib will start as usual after the restart. The next update can be '
                'installed once Windows has restarted.'))
        else:
            self._say(self.title, translate('update_ui', 'The repair did not succeed.')
                      + '<br><br>' + self.advice)
        self.show()

    def _say(self, title, text, repairable=False):
        self.setWindowTitle(title)
        self.header.setText(title)
        self.text_label.setText(text)
        self.text_label.show()
        self.repair_button.setVisible(repairable)
        self._main_button().setDefault(True)        # Qt takes it from the other one
        self._main_button().setFocus()
        self.adjustSize()

    def _main_button(self):
        return self.close_button if self.repair_button.isHidden() else self.repair_button

    def primary_button(self):
        return self._main_button()                  # what ContentModal gives the keyboard when shown


class UpdateController(QObject):
    """
    Owns the updater for one app run: the state of the update (the module docstring), which the
    Updates page draws. `notify(title, message)` shows a tray notification, `notify_click(title,
    message, on_click)` one that does something when it is clicked (default: `notify`);
    `show_page()` brings the window up on the Updates page. `find_blockers()` names what the user
    is in the middle of (BLOCKERS), for which a downloaded update waits. `quit_app()` ends the app
    cleanly (stopping whisper-server); an update ends it through `prepare_exit()` and
    `exit_now(code)` once msiexec is running (#77).
    """
    checkFinished = Signal(object, object, bool)    # update, error, manual
    downloadProgress = Signal(object, object)       # done bytes, total bytes
    downloadFinished = Signal(object, object)       # path, error
    _restartChecked = Signal(object, object)        # (broken files, repairable), error
    _restartRepaired = Signal(object, object)       # whether the repair worked, error
    # something the Updates page shows changed: the state, the progress, what is waited for
    stateChanged = Signal()

    def __init__(self, notify, quit_app, auto_check=True, upd=None, reason='', parent=None,
                 updates_dir=None, before_install=None, prepare_exit=None, exit_now=None,
                 installed=None, install_dir=None, show_page=None, find_blockers=None,
                 notify_click=None):
        super().__init__(parent)
        self.show_page = show_page or (lambda: None)
        self.find_blockers = find_blockers or (lambda: ())
        self.notify_click = notify_click or (lambda title, message, _on_click: notify(title, message))
        # #130: the folder whose files an update must find free, and whose files Windows may have
        # queued for the next restart; None (tests, no installation) checks neither
        self.install_dir = install_dir
        self.restart_modal = None
        # #77: called on the GUI thread right before msiexec starts, to release everything that
        # holds a file of the install dir (main.py: cleanup() and the tray icon); then
        # exit_now(code) ends the process (main.py: updater.hard_exit). Without them (tests)
        # the update ends with quit_app().
        self.prepare_exit = prepare_exit
        self.exit_now = exit_now
        # the running version, for the previous update's outcome; the updater's when there is one
        self.installed = installed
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
        # where the previous update's record may be (pending-update.json, or an older
        # program's last-update.json): both updates folders (#44), unless the caller pinned one
        self.updates_dirs = [updates_dir] if updates_dir else updater.updates_dirs()
        self.pending = None          # the Update on offer
        self.announced = set()       # versions already notified this run
        self.checking = False
        # What the last check found, for the Updates tab: ('available', Update),
        # ('latest', installed version) or ('error', message); None before the first check.
        self.last_check = None
        self._phase = None           # the states from ASKING on; None: `state` is the check's
        self._confirmed = False      # the question was answered: 「重試」 does not ask it again
        self.progress = (0, 0)       # bytes of the download, as reported last
        self.failure = ''            # why it failed, as rich text
        self.blockers = []           # what a waiting update waits for (BLOCKERS)
        self.cancel_event = None     # of the running worker; kept until it has really ended
        self._ready = None           # the verified file, until it is installed
        self._waited = False         # since the last checks before the installation
        self._announced_wait = False
        self._look_timer = QTimer(self)
        self._look_timer.setInterval(LOOK_MS)
        self._look_timer.timeout.connect(self._install_when_free)
        app = QCoreApplication.instance()
        if app is not None:         # 「結束」 while an update waits: its file is of no use any more
            app.aboutToQuit.connect(self.cancel)
        self.timer = None            # the daily check (_schedule_checks)
        self._first_check = None     # the check soon after start
        self._started = False        # start() has run
        self._recheck = False        # the channel changed while a check ran: ask again
        self.check_action = None
        self.update_action = None
        self.checkFinished.connect(self.on_check_finished)
        self.downloadProgress.connect(self.on_download_progress)
        self.downloadFinished.connect(self.on_download_finished)
        self._restartChecked.connect(self.on_restart_checked)
        self._restartRepaired.connect(self.on_restart_repaired)
        # every worker reports through this; the signals above are emitted on the GUI thread (#134)
        self._relay = WorkerRelay()
        self._relay.ready.connect(self._from_worker)

    def _from_worker(self, message):
        reemit(self, message)

    # -- the state ----------------------------------------------------------------------------

    @property
    def state(self):
        if self._phase is not None:
            return self._phase
        if self.checking:
            return CHECKING
        return AVAILABLE if self.last_check and self.last_check[0] == 'available' else IDLE

    @property
    def stopping(self):
        """A cancelled download whose worker has not ended yet: no new one may begin."""
        return self._phase == CANCELLED and self.cancel_event is not None

    def _enter(self, phase):
        self._phase = phase
        self.stateChanged.emit()

    def _fail(self, reason):
        """`reason` is rich text."""
        self.failure = reason
        self._enter(FAILED)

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
        if self.install_dir and sys.platform == 'win32':
            QTimer.singleShot(RESTART_CHECK_DELAY_S * 1000, self, self.check_restart)
        self._started = True
        if self.updater is None:
            return
        if self.auto_check:
            self._schedule_checks()
        else:
            print('updater: automatic checks off (updates.auto_check: false)')

    def _schedule_checks(self):
        """The first check soon, then one every CHECK_INTERVAL_S: both are timers of this
        object, so turning the setting off can stop them (#209). Idempotent."""
        if self._first_check is None:
            self._first_check = QTimer(self)
            self._first_check.setSingleShot(True)
            self._first_check.setInterval(updater.FIRST_CHECK_DELAY_S * 1000)
            self._first_check.timeout.connect(lambda: self.check(manual=False))
        if self.timer is None:
            self.timer = QTimer(self)
            self.timer.setInterval(updater.CHECK_INTERVAL_S * 1000)
            self.timer.timeout.connect(lambda: self.check(manual=False))
        if not self.timer.isActive():
            self._first_check.start()
            self.timer.start()

    def _stop_checks(self):
        for timer in (self._first_check, self.timer):
            if timer is not None:
                timer.stop()

    # -- the settings, applied live (#209) -----------------------------------------------------

    def apply_settings(self, auto_check, channel):
        """`updates.auto_check` and `updates.channel` changed (main.on_settings_applied).

        auto_check: turned on, the first check and the daily timer start as they do at start-up;
        turned off, both stop (a check that is running ends and reports as usual). channel: the
        next check uses it; a version announced on the old channel that the new one does not
        offer is withdrawn, and one check runs at once."""
        auto_check = auto_check is not False
        if auto_check != self.auto_check:
            self.auto_check = auto_check
            if self._started and self.updater is not None:
                if auto_check:
                    print('updater: automatic checks on')
                    self._schedule_checks()
                else:
                    print('updater: automatic checks off')
                    self._stop_checks()
        if self.updater is None:
            return
        channel = updater.normalize_channel(channel)
        if channel == self.updater.channel:
            return
        print(f'updater: channel {self.updater.channel} -> {channel}')
        self.updater.channel = channel
        self._withdraw_unoffered(channel)
        if not self._started:
            return                  # start() has not run: the first check is still to come
        if self.checking:
            self._recheck = True    # the running check asked the old channel: its answer is dropped
        else:
            self.check(manual=False)

    def _withdraw_unoffered(self, channel):
        """The announced version is gone when `channel` does not offer its tag (an -rc after the
        switch back to stable): the tray item, the page's state and its news dot, and the note that
        it was announced. A download under way is not touched: it is the user's decision."""
        pending = self.pending
        if pending is None or updater.tag_version(pending.tag, channel) is not None:
            return
        if self.state in UNDER_WAY:
            return
        print(f'updater: {pending.version} is not offered on the {channel} channel any more')
        self.announced.discard(pending.version)
        self.pending = None
        self._confirmed = False
        self._phase = None
        if self.last_check and self.last_check[0] == 'available':
            self.last_check = None
        if self.update_action is not None:
            self.update_action.setVisible(False)
        self.stateChanged.emit()

    def report_last_result(self):
        installed = getattr(self.updater, 'installed', None) or self.installed
        result = updater.take_outcome(self.updates_dirs, installed)
        if result is None:
            return
        ok, message = updater.describe_result(result)
        print(f'updater: previous update result {result.get("exit_code")!r} for {result.get("version")!r}')
        if ok:
            for folder in self.updates_dirs:
                updater.prune(folder, keep=None)   # the installed MSI is no longer needed
        self.notify(tr(DIALOG_TITLE), message)

    # -- what Windows has queued for the next restart (#130) ------------------------------------

    def check_restart(self):
        """Once per run: ask on a worker thread whether the next restart breaks the program."""
        updater.Worker(functools.partial(install_files.restart_outlook, self.install_dir),
                       functools.partial(self._relay.send, '_restartChecked')).start()

    def on_restart_checked(self, found, error=None):
        files, repairable = found or ([], False)
        if files and self.restart_modal is None:        # a refused update may have been first
            self.warn_restart(files, repairable)

    def warn_restart(self, files, repairable):
        """Open the warning, or bring it back: the check after the start asks for it once, every
        update refused because of `files` asks again (updater.RestartBreaks)."""
        print(f'updater: the next restart of Windows replaces or deletes {files}')
        if self.restart_modal is None:
            self.restart_modal = RestartWarning(
                getattr(self.updater, 'installed', None) or self.installed)
            self.restart_modal.repairRequested.connect(self.repair_restart)
        self.restart_modal.warn(repairable)

    def repair_restart(self):
        """#133, 「立即修復」: make the queued operations harmless on a worker thread."""
        updater.Worker(functools.partial(install_files.repair, self.install_dir),
                       functools.partial(self._relay.send, '_restartRepaired')).start()

    def on_restart_repaired(self, repaired, error=None):
        print(f'updater: repair before the restart {"succeeded" if repaired else "failed"}')
        self.restart_modal.show_result(bool(repaired))

    # -- check -------------------------------------------------------------------------------

    def check(self, manual):
        if self.updater is None:
            if manual:
                self.notify(tr(DIALOG_TITLE), translate(
                    'update_ui', 'This version cannot update itself ({reason}).').format(
                        reason=self.reason))
            return
        if self.checking or self.cancel_event is not None or self.state in UNDER_WAY:
            return
        self.checking = True
        if manual:
            self._phase = None      # what the page said about the last attempt is over
        self.stateChanged.emit()
        if manual and self.check_action is not None:
            self.check_action.setEnabled(False)
        upd, relay = self.updater, self._relay
        updater.Worker(lambda: upd.check()[0],
                       lambda result, error: relay.send('checkFinished', result, error, manual)
                       ).start()

    def on_check_finished(self, update, error, manual):
        self.checking = False
        if self.check_action is not None:
            self.check_action.setEnabled(True)
        if self.state in UNDER_WAY:
            # confirmed while this check ran: `pending` is what is being installed
            return
        if self._recheck:
            # the channel changed while it ran (#209): this answer is for the old one
            self._recheck = False
            self.stateChanged.emit()
            self.check(manual=False)
            return
        if error is not None:
            self.last_check = ('error', str(error))
        elif update is None:
            self.last_check = ('latest', self.updater.installed)
        else:
            self.last_check = ('available', update)
            self.pending = update
        self.stateChanged.emit()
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
        if self.update_action is not None:
            self.update_action.setText(update_label(update.version))
            self.update_action.setVisible(True)
        if manual or update.version not in self.announced:
            self.announced.add(update.version)
            self.notify_click(tr(DIALOG_TITLE), translate(
                'update_ui', 'Version {version} is available; choose "{item}" in the tray '
                             'menu.').format(version=update.version,
                                             item=update_label(update.version)), self.start_update)

    # -- download and install ----------------------------------------------------------------

    def refusal(self):
        """Why this installation cannot be updated at all, as rich text, or None: asked before the
        question and before a download."""
        return None

    def start_update(self):
        """「更新到 X.Y.Z…」 in the tray, a click on the notification, 「下載並更新」 on the page: the
        page asks. With an update under way, or one that is just being cancelled, it only comes
        to the front."""
        if self.pending is not None and self.state not in UNDER_WAY and not self.stopping:
            self._confirmed = False
            self._ask()
        self.show_page()

    def _ask(self):
        reason = self.refusal()
        if reason is not None:
            self._fail(reason)
        else:
            self._enter(ASKING)

    def decline(self):
        """「取消」 under the question, or Esc."""
        if self._phase == ASKING:
            print(f'updater: update to {self.pending.version} declined')
            self._enter(None)

    def confirm(self):
        """「更新」 under the question."""
        if self._phase == ASKING:
            print(f'updater: update to {self.pending.version} confirmed')
            self._confirmed = True
            self._download()

    def retry(self):
        """「重試」 after a failure: download again, or ask when nothing was confirmed yet."""
        if self._phase != FAILED or self.pending is None:
            return
        if self._confirmed and self.refusal() is None:
            self._download()
        else:
            self._ask()

    def cancel(self):
        """「取消」 of an update under way; the program that runs now stays in use. The worker may
        need a moment to end (`stopping`); whatever it reports after this is dropped."""
        if self._phase in (DOWNLOADING, VERIFYING_FILE):
            self.cancel_event.set()
        elif self._phase == WAITING:
            self._look_timer.stop()
            self._drop_file(self._ready)
        else:
            return
        print('updater: update cancelled')
        self._enter(CANCELLED)

    @staticmethod
    def _drop_file(path):
        if path:
            updater._remove(path)

    def _download(self):
        update = self.pending
        self.cancel_event = threading.Event()
        self.progress = (0, update.size)
        self._ready, self._waited, self._announced_wait = None, False, False
        self._enter(DOWNLOADING)
        self._run(self._download_job(update, self.cancel_event))

    def _run(self, work):
        updater.Worker(work, functools.partial(self._relay.send, 'downloadFinished')).start()

    def _download_job(self, update, event):
        """The function the worker runs: it returns the path install() gets, and holds the relay,
        never this object."""
        folder, relay = self.install_dir, self._relay
        upd, updates_dir, checks = self.updater, self.updates_dir, self._last_checks()

        def work():
            updater.check_installer_allowed()               # #164: a policy forbids it: no download
            if folder:
                updater.check_nothing_queued(folder)        # #130: before anything is downloaded
            path = upd.download(update, updates_dir, cancel=event,
                                progress=functools.partial(relay.send, 'downloadProgress'))
            checks()
            return path

        return work

    def _last_checks(self):
        """What a worker does right before the installation, while the program still runs, so that
        it can go on running when the answer is no: after the download, and once more when the
        update has waited for the user (hours, maybe, and another model may be in use by now)."""
        folder, before_install = self.install_dir, self.before_install

        def checks():
            updater.check_installer_allowed()               # #164: a policy may have come since
            if folder:
                updater.check_nothing_queued(folder)
            if before_install is not None:
                before_install()
            if folder:
                updater.check_files_free(folder, children_too=False)

        return checks

    def on_download_progress(self, done, total):
        if self._phase != DOWNLOADING:
            return                      # cancelled; the worker had this one on its way
        self.progress = (done, total)
        self._enter(VERIFYING_FILE if total and done >= total else DOWNLOADING)

    def on_download_finished(self, path, error):
        cancelled = self.cancel_event is not None and self.cancel_event.is_set()
        self.cancel_event = None
        if cancelled:
            # also when the download had just ended: what the user was told last is "cancelled"
            self._drop_file(path)
            self._enter(CANCELLED)
        elif isinstance(error, updater.Cancelled):
            self._enter(CANCELLED)
        elif error is not None:
            print(f'updater: download failed: {error}')
            self._fail(html.escape(str(error)))
        if isinstance(error, updater.RestartBreaks):
            # #133: "restart first" would be the very restart that breaks the program. Said even
            # when the user cancelled meanwhile: the danger is the same.
            self.warn_restart(error.files, error.repairable)
        elif self._phase == FAILED:
            self._notify_failure(error)
        elif error is None and not cancelled:
            self._ready = path
            self._install_when_free()

    def _notify_failure(self, error):
        self.notify_click(tr(DIALOG_TITLE), translate(
            'update_ui', 'Update failed: {error}. The current version stays in use.').format(
                error=error), self.show_page)

    # -- waiting for the user -------------------------------------------------------------------

    def _install_when_free(self):
        """Install, unless the user is in the middle of something (#144): the installation ends
        the program, so it waits and the page says for what."""
        blockers = list(self.find_blockers())
        if blockers:
            self._wait_for(blockers)
            return
        self._look_timer.stop()
        checks = self._last_checks() if self._waited else None
        if checks is not None:
            self._waited = False
            self.cancel_event, path = threading.Event(), self._ready
            self._enter(VERIFYING_FILE)
            self._run(lambda: (checks(), path)[1])
            return
        self.blockers = []
        self._enter(INSTALLING)
        QTimer.singleShot(INSTALL_DELAY_MS, self, self._install_ready)

    def _wait_for(self, blockers):
        self._waited = True
        self._look_timer.start()
        if self._phase == WAITING and blockers == self.blockers:
            return
        self.blockers = blockers
        self._enter(WAITING)
        if not self._announced_wait:        # the page may be closed
            self._announced_wait = True
            print(f'updater: the installation waits for: {", ".join(blockers)}')
            self.notify_click(tr(DIALOG_TITLE), translate(
                'update_ui', 'Version {version} is ready. WhisperNib updates itself as soon as {first}.'
            ).format(version=self.pending.version, first=blocker_text(blockers[0])), self.show_page)

    def _install_ready(self):
        blockers = list(self.find_blockers())
        if blockers:            # begun, or delivered, since the last look
            self._wait_for(blockers)
        else:
            self.install(self._ready)

    def _installer_failed(self, error):
        print(f'updater: could not start the installer: {error}')
        self._fail(html.escape(translate('update_ui', 'Could not start the installer ({error})').format(
            error=error)))
        self.notify(tr(DIALOG_TITLE), translate(
            'update_ui', 'Could not start the installer ({error}); the current version '
                         'stays in use.').format(error=error))

    def install(self, path):
        """
        #77: msiexec is started by this process, which then ends at once
        (updater.install_and_exit; why, in updater's docstring). `prepare_exit` releases
        everything that holds a file of the install dir first; `exit_now` ends the process.
        """
        version = self.pending.version
        installed = getattr(self.updater, 'installed', None)

        def launch_failed(error):
            # everything was already released: say why, then quit normally
            self._installer_failed(error)
            if isinstance(error, updater.UpdateError):
                # #130, files still in use: the tray icon, and its notifications, are gone by now
                Modal.message(None, tr(DIALOG_TITLE), translate(
                    'update_ui', 'Update failed: {error}. The current version stays in '
                                 'use.').format(error=error))
            self.quit_app()

        try:
            updater.install_and_exit(path, version, installed, self.updates_dir,
                                     prepare_exit=self.prepare_exit,
                                     on_launch_failed=launch_failed, exit_=self._exit_now,
                                     install_dir=self.install_dir)
        except updater.UpdateError as e:
            self._installer_failed(e)       # nothing was released: the program keeps running

    def _exit_now(self, code=0):
        print('updater: msiexec started; quitting')
        (self.exit_now or (lambda _code: self.quit_app()))(code)


# --- rc.5 item 22, 0.2.1 #65: the model download ---------------------------------------------

def tr_models(text):
    return translate('update_ui', text)


VERIFYING = 'verifying'     # check(key) while the row's local file is being hashed


class ModelController(QObject):
    """
    The state behind the settings' model list (0.2.1 #65, ui/model_list.py): the models release
    listing, each catalogue model's local check (rc.6 item 16) and the one download in flight.
    Nothing is requested before the list asks (`ensure_listing`, when it is first shown), and
    nothing downloads before a row's 「下載」. The client's token never appears in anything
    shown or logged. Every slow step runs on a worker thread; its result comes back through a
    queued signal, so the GUI thread only stores it and emits:

        listingChanged   the listing arrived, or failed (`list_error`)
        rowChanged(key)  a row's check, progress, download or error changed

    After a verified download `on_installed(path)` gets the file (main.py rebuilds the engine
    when that model becomes the one in use). `redownload()` (#62) downloads a catalogue model
    again over a corrupt file, in place. `client_factory()` returns (updater.Updater-like client
    or None, reason).
    """
    listingChanged = Signal()
    rowChanged = Signal(str)
    stateChanged = Signal()
    _listFinished = Signal(object, object)          # listing, error
    _downloadProgress = Signal(str, object, object)  # key, done bytes, total bytes
    _downloadFinished = Signal(str, object, object)  # key, path, error
    _modelChecked = Signal(object, object, object)   # cancel event, RemoteModel, LocalCheck

    def __init__(self, client_factory, notify, on_installed, parent=None, models_dir=None,
                 digests=None):
        super().__init__(parent)
        self.client_factory = client_factory
        self.notify = notify
        self.on_installed = on_installed
        self.models_dir = models_dir or models.models_dir
        self.digests = digests              # a models.DigestCache; the app-wide one when None
        self.client = None
        self.client_reason = None
        self.listing = None
        self.list_error = None
        self.listing_busy = False
        self.download_key = None
        self.cancel_event = None
        self.check_cancel = None
        self._checks = {}                   # key -> models.LocalCheck or VERIFYING
        self._progress = {}                 # key -> (done, total) of the running download
        self._errors = {}                   # key -> why its last download failed
        self._queued = None                 # (key, replace) waiting for the listing
        self._listFinished.connect(self.on_list_finished)
        self._downloadProgress.connect(self.on_download_progress)
        self._downloadFinished.connect(self.on_download_finished)
        self._modelChecked.connect(self.on_model_checked)
        self._relay = WorkerRelay()         # as UpdateController's
        self._relay.ready.connect(self._from_worker)

    def _from_worker(self, message):
        reemit(self, message)

    # -- what the list reads ------------------------------------------------------------------
    @property
    def downloading(self):
        return self.download_key is not None

    def check(self, key):
        """The row's models.LocalCheck, VERIFYING while it is hashed, None before any check."""
        return self._checks.get(key)

    def progress(self, key):
        """(done, total) bytes while `key` downloads, else None."""
        return self._progress.get(key) if key == self.download_key else None

    def error(self, key):
        """Why the last download of `key` failed (shown on its row), or None."""
        return self._errors.get(key)

    def remote(self, key):
        """The RemoteModel of `key` from the listing, or None before it arrived."""
        if self.listing is None:
            return None
        return next((r for r in self.listing.models if r.key == key), None)

    def can_download(self):
        """False only for a build with no client (no token): the list says why."""
        self._ensure_client()
        return self.client is not None

    # -- the listing ---------------------------------------------------------------------------
    def _ensure_client(self):
        if self.client is None and self.client_reason is None:
            self.client, reason = self.client_factory()
            self.client_reason = reason if self.client is None else ''
        return self.client

    def _cannot_download_text(self):
        return translate(
            'update_ui', 'This build cannot download models ({reason}). Copy a ggml model file '
                         'into {folder} instead.').format(reason=self.client_reason,
                                                          folder=self.models_dir())

    def ensure_listing(self):
        """Fetch the release's listing on a worker thread, unless it is here or on its way. A
        failed fetch is tried again on the next call."""
        if self.listing is not None or self.listing_busy:
            return
        client = self._ensure_client()
        if client is None:
            self.list_error = self._cannot_download_text()
            self.listingChanged.emit()
            return
        self.listing_busy = True
        updater.Worker(lambda: models.fetch_listing(client),
                       functools.partial(self._relay.send, '_listFinished')).start()

    def on_list_finished(self, listing, error):
        self.listing_busy = False
        queued, self._queued = self._queued, None
        if error is not None:
            print(f'models: listing failed: {error}')
            self.list_error = translate('update_ui', 'Could not list the models: {error}').format(
                error=error)
            self.listingChanged.emit()
            if queued is not None:
                self.notify(tr_models(MODEL_DIALOG_TITLE), self.list_error)
                self._drop_queued(queued[0])
            return
        self.listing, self.list_error = listing, None
        self.listingChanged.emit()
        if queued is not None:
            key, replace = queued
            self.download_key = None
            if self.remote(key) is None:
                self.notify(tr_models(MODEL_DIALOG_TITLE), translate(
                    'update_ui', 'The models release does not list this model.'))
                self._drop_queued(key)
                return
            self._start(key, replace)
        self.start_checks()

    def _drop_queued(self, key):
        self.download_key = None
        self.stateChanged.emit()
        self.rowChanged.emit(key)

    # -- verifying what is already there (rc.6 item 16) ---------------------------------------
    def start_checks(self):
        """Hash every local candidate of every listed model on a worker thread and compare it
        with the release's SHA256SUMS.txt; each verdict comes back through a queued signal.
        A file that did not change is not hashed again (the DigestCache)."""
        if self.listing is None:
            return
        pending = [r for r in self.listing.models
                   if r.key != self.download_key and models.local_candidates(r)]
        for remote in self.listing.models:
            if remote not in pending and remote.key != self.download_key:
                self._set_check(remote.key, None)
        if not pending:
            return
        self._stop_checks()
        cancel = self.check_cancel = threading.Event()
        client, listing = self.client, self.listing
        cache, relay = self.digests or models.DIGESTS, self._relay
        for remote in pending:
            self._set_check(remote.key, VERIFYING)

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
                except Exception as e:      # a file vanishing mid-way must not strand a row
                    print(f'models: could not check {remote.file}: {type(e).__name__}')
                    check = models.LocalCheck('unverified', None)
                if not cancel.is_set():
                    relay.send('_modelChecked', cancel, remote, check)

        threading.Thread(target=work, daemon=True, name='model-verify').start()

    def _set_check(self, key, check):
        if self._checks.get(key) != check:
            self._checks[key] = check
            self.rowChanged.emit(key)

    def _stop_checks(self):
        event, self.check_cancel = self.check_cancel, None
        if event is not None:
            event.set()

    def on_model_checked(self, cancel, remote, check):
        if cancel is not self.check_cancel or remote.key == self.download_key:
            return                          # a stale verdict
        self._set_check(remote.key, check)

    # -- the download ------------------------------------------------------------------------
    def download(self, key, replace=None):
        """Start downloading the catalogue model `key` (into the models folder, or over the file
        `replace` in place). A row whose file did not match the release is replaced in place.
        False when another download runs or this build cannot download."""
        if self.downloading or self._ensure_client() is None:
            return False
        if replace is None:
            check = self.check(key)
            if isinstance(check, models.LocalCheck) and check.state == 'mismatch':
                replace = check.path
        self._errors.pop(key, None)
        if self.listing is None:            # the row shows 「下載中」 while the listing comes
            self.download_key = key
            self._progress[key] = (0, 0)
            self._queued = (key, replace)
            self.stateChanged.emit()
            self.rowChanged.emit(key)
            self.ensure_listing()
            return True
        if self.remote(key) is None:
            return False
        self._start(key, replace)
        return True

    def _start(self, key, replace):
        remote = self.remote(key)
        print(f'models: downloading {remote.file}')
        self.download_key = key
        self.cancel_event = threading.Event()
        self._progress[key] = (0, remote.size)
        self.stateChanged.emit()
        self.rowChanged.emit(key)
        client, listing, event = self.client, self.listing, self.cancel_event
        relay = self._relay
        if replace:
            folder, name = os.path.split(replace)
        else:
            folder, name = self.models_dir(), None
        updater.Worker(
            lambda: models.download_model(
                client, listing, remote, folder, cancel=event, name=name,
                progress=functools.partial(relay.send, '_downloadProgress', key)),
            functools.partial(relay.send, '_downloadFinished', key)).start()

    def cancel(self):
        """「取消」 on the downloading row; the worker stops and removes its partial file."""
        if self.cancel_event is not None:
            self.cancel_event.set()
        elif self._queued is not None:        # still waiting for the listing
            key = self._queued[0]
            self._queued = None
            self._drop_queued(key)

    def redownload(self, key, path):
        """#62: download the catalogue model `key` again over the file at `path`, a model that
        failed to load. It is replaced in place -- under its own name, in its own folder, so the
        configured path stays right -- through <name>.part and a rename once the checksum
        matched; a failed download leaves the file as it was. Nothing is written to the
        configuration. The row of `key` in the model list shows the progress."""
        if self.downloading:
            return
        if self._ensure_client() is None:
            self.notify(tr_models(MODEL_DIALOG_TITLE), self._cannot_download_text())
            return
        self.download(key, replace=path)

    def on_download_progress(self, key, done, total):
        if key == self.download_key:
            self._progress[key] = (done, total)
            self.rowChanged.emit(key)

    def on_download_finished(self, key, path, error):
        cancelled = self.cancel_event is not None and self.cancel_event.is_set()
        self.cancel_event = None
        self.download_key = None
        self._progress.pop(key, None)
        title = tr_models(MODEL_DIALOG_TITLE)
        if error is not None and not (isinstance(error, updater.Cancelled) or cancelled):
            print(f'models: download failed: {error}')
            self._errors[key] = str(error)
            self.stateChanged.emit()
            self.rowChanged.emit(key)
            self.notify(title, translate('update_ui', 'Download failed: {error}').format(
                error=error))
            return
        if error is not None:
            print('models: download cancelled')
            self.stateChanged.emit()
            self.start_checks()             # what is on disk now (nothing new)
            self.rowChanged.emit(key)
            return
        # fetch_verified checked it against SHA256SUMS.txt before the rename
        self._checks[key] = models.LocalCheck('verified', path)
        self.stateChanged.emit()
        self.rowChanged.emit(key)
        self.notify(title, translate('update_ui', '{file} downloaded.').format(
            file=os.path.basename(path)))
        self.on_installed(path)

    def shutdown(self):
        """Stop the hashing and a running download (the app is quitting, a test ends)."""
        self._stop_checks()
        if self.cancel_event is not None:
            self.cancel_event.set()
