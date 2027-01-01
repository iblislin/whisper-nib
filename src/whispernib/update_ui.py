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
    installing   the program ends now: a worker lets go of the files and starts the installer
                 (#250); `step` says which of the two it is at, and `programs` who else holds a file
    failed      `failure` is the reason; retry() (「重試」) downloads the agreed version again, and
                asks again when a check has found another one since
    cancelled    by the user; start_update() asks again

The page may not exist, or be hidden, in any of them: it reads the state when it is shown. The
warning about the next restart of Windows (RestartWarning, #133) stays a window of its own.

All download sizes are written by `format_size` / `format_progress` of fomantic-qt's download row
(#143): 1 MB is 1,000,000 bytes, with one decimal.

rc.5 item 22 added the model download; since 0.2.1 #65 it is the settings' model list
(ui/model_list.py) over ModelController, below: the list fetches the models release
(src/whispernib/models.py), each row downloads in place with its own progress and 「取消」, and no dialog
opens. The updater itself always fetches the app-only MSI, and copies the model in use into the
models folder first when it is the one the full MSI bundles (UpdateController's
`before_install`).
"""
import contextlib
import functools
import html
import os
import sys
import threading

from PySide6.QtCore import QCoreApplication, QEvent, QObject, QTimer, Signal
from PySide6.QtGui import QAction

from whispernib import icons
from whispernib import install_files
from whispernib import model_delete
from whispernib import models
from whispernib import msi_ready
from whispernib import resumable
from whispernib import update_toast
from whispernib import updater
from whispernib.download_queue import DownloadQueue
from whispernib.i18n import QT_TRANSLATE_NOOP, join_sentences, translate
from whispernib.ui.widgets.modal import ACCEPT, REJECT, Modal
from whispernib.ui.widgets.worker_relay import WorkerRelay, reemit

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
                 'Download it here. Then press the check mark (Use this model) in the model list.')
NEW_MODEL_CARD = QT_TRANSLATE_NOOP('update_ui', 'Model card')


def new_model_modal(rnd, parent=None):
    """The one-time notice that round `rnd` (a models.ModelRound) of the model is out (#78,
    model_notice.py): its name, a link to its model card, 「稍後」 and the primary 「下載」."""
    text = translate('update_ui', NEW_MODEL_TEXT).format(name=html.escape(rnd.name))
    text += '<br><br><a href="{url}">{label}</a>'.format(
        url=html.escape(rnd.card, quote=True), label=translate('update_ui', NEW_MODEL_CARD))
    modal = Modal(tr(NEW_MODEL_TITLE), text, parent, rich=True)
    modal.add_action(translate('update_ui', 'Later'), REJECT)
    modal.add_action(translate('update_ui', 'Download'), ACCEPT, primary=True)
    return modal


def ask_new_model(rnd, parent=None):
    """Show the new-model notice; True when 「下載」 was chosen, False for 「稍後」, Esc or a
    closed window."""
    modal = new_model_modal(rnd, parent)
    try:
        return modal.exec() == Modal.Accepted
    finally:
        modal.dispose()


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
    'recording': QT_TRANSLATE_NOOP(
        'update_ui', 'the recording of a window\'s sound, on the Transcripts page, has been stopped'),
    'transcripts': QT_TRANSLATE_NOOP(
        'update_ui', 'the files on the Transcripts page have been transcribed'),
    'unsaved': QT_TRANSLATE_NOOP(
        'update_ui', 'the transcript that could not be saved has been saved; the Transcripts page says '
                     'which one'),
    'export': QT_TRANSLATE_NOOP('update_ui', 'the audio export has finished'),
    'model': QT_TRANSLATE_NOOP('update_ui', 'the model download has finished'),
    'engine': QT_TRANSLATE_NOOP('update_ui', 'the model has been loaded'),
    'settings': QT_TRANSLATE_NOOP(
        'update_ui', 'the settings you changed have been applied or reverted, with the buttons at '
                     'the bottom of the settings window'),
    'correction': QT_TRANSLATE_NOOP(
        'update_ui', 'the correction you are typing has been submitted or closed'),
    'dialog': QT_TRANSLATE_NOOP('update_ui', 'the open question window has been answered'),
    # named by the controller itself (msi_ready.BusyWait), not by main.py
    'installer': QT_TRANSLATE_NOOP(
        'update_ui', 'another installation, which is running on this computer now, has finished'),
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


class RestartWarning(Modal):
    """
    The warning that the next restart of Windows stops this installation from starting (#130); it
    does not block the program. warn(True) offers 「立即修復」 (#133), which keeps the dialog open,
    emits repairRequested and waits for show_result(); with False, and after a repair that failed,
    the advice is to install again after the restart. One dialog serves the whole run: an update
    refused for the same reason calls warn() again. It has no parent, so it is a window of its own
    (a modal of fomantic-qt that does not block, `blocking=False`).
    """
    repairRequested = Signal()

    def __init__(self, installed, parent=None):
        super().__init__(translate('update_ui', 'WhisperNib will not start after the next restart'),
                         '', parent, rich=True, blocking=False)
        self.first_title = self.title()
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
        self.repairable = False
        self.close_button = self.add_action(translate('update_ui', 'Close'), REJECT)
        self.repair_button = self.add_action(
            translate('update_ui', 'Repair now'), ACCEPT, primary=True)

    def warn(self, repairable):
        """Show the warning, in front; a repair that is running goes on and keeps its text."""
        if not self.repair_button.is_loading():
            self._say(self.first_title, self.offer if repairable else self.advice, repairable)
        self.show_modal()
        window = self.window()
        window.raise_()
        window.activateWindow()

    def finish_with(self, role):
        if role != ACCEPT:
            super().finish_with(role)
        elif not self.repair_button.is_loading():
            self.repair_button.set_loading(True)
            self.repairRequested.emit()

    def show_result(self, repaired):
        """Say how the repair ended, also when the dialog was closed meanwhile."""
        self.repair_button.set_loading(False)
        if repaired:
            self._say(translate('update_ui', 'Repaired: restarting Windows is safe now'), translate(
                'update_ui',
                'WhisperNib will start as usual after the restart. The next update can be '
                'installed once Windows has restarted.'))
        else:
            self._say(self.first_title, translate('update_ui', 'The repair did not succeed.')
                      + '<br><br>' + self.advice)
        self.show_modal()

    def _say(self, title, text, repairable=False):
        self.repairable = repairable
        self.set_title(title)
        self.set_text(text)
        self.set_button_visible(self.repair_button, repairable)
        main = self._main_button()
        self.set_default_button(main)
        if self.phase() == 'shown':
            main.setFocus()

    def _main_button(self):
        return self.repair_button if self.repairable else self.close_button

    def primary_button(self):
        return self._main_button()


class Handover:
    """
    What the installation's worker calls when the program must let go of its files (#250). The
    part of the release that touches Qt belongs to the GUI thread: the worker asks for it and waits
    here. The answer is what is left to do off the GUI thread (waiting for whisper-server to
    end), which the worker then runs; or an error, which it raises. Plain Python (no QObject): a
    worker holds it (.claude/rules/pyside-pitfalls.md rule 3).
    """

    def __init__(self, relay):
        self._relay = relay
        self._answered = threading.Event()
        self._rest = self._error = None
        self.released = False           # the program is half shut down: it cannot go on

    def __call__(self):
        self._relay.send('_releaseAsked', self)
        self._answered.wait()
        if self._error is not None:
            raise self._error
        if self._rest is not None:
            self._rest()

    def answered(self):
        return self._answered.is_set()

    def answer(self, rest=None, error=None):
        """GUI thread; the first answer stands."""
        if not self.answered():
            self._rest, self._error = rest, error
            self._answered.set()


class NoInput(QObject):
    """
    Swallows the user's clicks and keys in the program's own windows while the installation's
    worker is ending it (#250): the windows still show the progress, but what they would start needs
    the engine and the listeners that are gone. An application event filter, there for seconds.
    """
    EVENTS = frozenset({
        QEvent.MouseButtonPress, QEvent.MouseButtonRelease, QEvent.MouseButtonDblClick,
        QEvent.Wheel, QEvent.KeyPress, QEvent.KeyRelease, QEvent.Shortcut, QEvent.ShortcutOverride,
        QEvent.ContextMenu, QEvent.DragEnter, QEvent.Drop, QEvent.TouchBegin})

    def eventFilter(self, _obj, event):
        return event.type() in self.EVENTS

    def begin(self):
        QCoreApplication.instance().installEventFilter(self)

    def end(self):
        QCoreApplication.instance().removeEventFilter(self)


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
    # from the installation's worker (#250)
    _installStep = Signal(str, object)              # updater.STEP_*, names of other programs
    _releaseAsked = Signal(object)                  # the Handover that waits for an answer
    _installEnded = Signal(object, object)          # why msiexec did not start, error
    # something the Updates page shows changed: the state, the progress, what is waited for
    stateChanged = Signal()

    def __init__(self, notify, quit_app, auto_check=True, upd=None, reason='', parent=None,
                 updates_dir=None, before_install=None, prepare_exit=None, exit_now=None,
                 installed=None, install_dir=None, show_page=None, find_blockers=None,
                 notify_click=None, installer_busy=msi_ready.installer_busy, hold_dictations=None):
        super().__init__(parent)
        self.show_page = show_page or (lambda: None)
        self.find_blockers = find_blockers or (lambda: ())
        # #355: True before the last look at the blockers: no dictation may begin after it
        self.hold_dictations = hold_dictations or (lambda _held: None)
        self._other_installation = msi_ready.BusyWait(installer_busy)       # #211
        self.notify_click = notify_click or (lambda title, message, _on_click: notify(title, message))
        # #130: the folder whose files an update must find free, and whose files Windows may have
        # queued for the next restart; None (tests, no installation) checks neither
        self.install_dir = install_dir
        self.restart_modal = None
        # #77: called on the GUI thread before msiexec starts, to release everything that holds a
        # file of the install dir (main.py: begin_cleanup() and the tray icon). What takes long
        # and needs no Qt it may return as a function, which the worker runs (#250). Then
        # exit_now(code) ends the process, called by the worker (main.py: updater.hard_exit).
        # Without them (tests) the update ends with quit_app().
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
        # the version the question was answered for: 「重試」 downloads that one without asking again
        self._confirmed = None
        self.progress = (0, 0)       # bytes of the download, as reported last
        self.failure = ''            # why it failed, as rich text
        self.blockers = []           # what a waiting update waits for (BLOCKERS)
        self.step, self.programs = None, []     # of the installation (_installStep)
        self.times = updater.StepTimes()
        self._handover = None        # of the installation under way
        self._no_input = NoInput(self)
        self._outcome_told = False   # the previous update's result, once per run
        self._success = ''           # what it said about one that succeeded, for tell_ready()
        self._loading = False        # it is told while the model is still loading (#250)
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
        self._installStep.connect(self.on_install_step)
        self._releaseAsked.connect(self.on_release_asked)
        self._installEnded.connect(self.on_install_ended)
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
        if phase != self._phase:
            self.step, self.programs = None, []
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
        """Report the previous update's outcome, unless announce_outcome() has; schedule the
        automatic checks."""
        if not self._outcome_told:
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
        self._confirmed = None
        self._phase = None
        if self.last_check and self.last_check[0] == 'available':
            self.last_check = None
        if self.update_action is not None:
            self.update_action.setVisible(False)
        self.stateChanged.emit()

    def announce_outcome(self, loading=True):
        """As soon as there is a tray icon (#250): the first start after an update takes many
        seconds until one can dictate, and the installer's window is gone by then. `loading`: a
        model is being loaded, and the notification says so. True when it said that an update
        succeeded."""
        self._loading = loading
        try:
            return bool(self.report_last_result())
        finally:
            self._loading = False

    def _tell_outcome(self, ok, message):
        self._outcome_told = True
        if ok:
            self._success = message
        if ok and self._loading:
            message = translate(
                'update_ui', '{result} The model is being loaded; you can dictate as soon as that is '
                             'done.').format(result=message)
        self.notify(tr(DIALOG_TITLE), message)
        return ok

    def tell_ready(self):
        """After announce_outcome(): the model is loaded. It says the update again (#575): other
        notices of the start follow the first one at once, and Windows shows one at a time."""
        self.notify(tr(DIALOG_TITLE), join_sentences(
            [self._success, translate('update_ui', 'Ready: you can dictate now.')]))

    def report_last_result(self):
        """Tell the user how the previous update ended; whether it succeeded, None without one."""
        installed = getattr(self.updater, 'installed', None) or self.installed
        result = updater.take_outcome(self.updates_dirs, installed,
                                      failed=updater.UPDATE_FAILED_FLAG in sys.argv[1:])
        if result is None:
            return None
        ok, message = updater.describe_result(result)
        print(f'updater: previous update result {result.get("exit_code")!r} for {result.get("version")!r}')
        if ok:
            for folder in self.updates_dirs:
                updater.prune(folder, keep=None)   # the installed MSI is no longer needed
        return self._tell_outcome(ok, message)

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
            self._confirmed = None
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
            self._confirmed = self.pending.version
            self._download()

    def retry(self):
        """「重試」 after a failure: download again, or ask when nothing was confirmed yet, or when a
        check has offered another version since (#355)."""
        if self._phase != FAILED or self.pending is None:
            return
        if self._confirmed == self.pending.version and self.refusal() is None:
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
        elif self._phase == INSTALLING and self._handover is not None:
            # 「結束」 before the worker got its answer: it must neither wait for ever nor start
            # the installer behind an exit. Once answered this does nothing.
            self._handover.answer(error=updater.Cancelled('exit'))
            return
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
        self._other_installation.begin()
        self._enter(DOWNLOADING)
        self._run(self._download_job(update, self.cancel_event))

    def _run(self, work):
        updater.Worker(work, functools.partial(self._relay.send, 'downloadFinished')).start()

    def _download_job(self, update, event):
        """The function the worker runs: it returns the path install() gets, and holds the relay,
        never this object."""
        folder, relay = self.install_dir, self._relay
        upd, updates_dir, checks = self.updater, self.updates_dir, self._last_checks()
        times = self.times = updater.StepTimes()

        def progress(done, total):
            if total and done >= total:
                times.begin()                               # #250: from the last byte on
            relay.send('downloadProgress', done, total)

        def work():
            updater.check_installer_allowed()               # #164: a policy forbids it: no download
            if folder:
                updater.check_nothing_queued(folder)        # #130: before anything is downloaded
            path = upd.download(update, updates_dir, cancel=event, progress=progress)
            times.done('download verified')
            checks(path)
            times.done('last checks')
            return path

        return work

    def _last_checks(self):
        """What a worker does right before the installation, while the program still runs, so that
        it can go on running when the answer is no: after the download, and once more when the
        update has waited for the user (hours, maybe, and another model may be in use by now)."""
        folder, before_install = self.install_dir, self.before_install
        waits_for = functools.partial(self._relay.send, '_installStep', updater.STEP_FILES)

        def checks(path):
            updater.check_installer_allowed()               # #164: a policy may have come since
            updater.check_package(path)                     # #211: msiexec would end at once
            if folder:
                updater.check_nothing_queued(folder)
            if before_install is not None:
                before_install()
            if folder:
                updater.check_files_free(folder, children_too=False, on_wait=waits_for)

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
        blockers = self._blockers()
        if blockers:
            self._wait_for(blockers)
            return
        self._look_timer.stop()
        checks = self._last_checks() if self._waited else None
        if checks is not None:
            self._waited = False
            self.cancel_event, path = threading.Event(), self._ready
            times = self.times = updater.StepTimes()        # the wait was the user's
            self._enter(VERIFYING_FILE)

            def work():
                checks(path)
                times.done('last checks')
                return path
            self._run(work)
            return
        self.blockers = []
        self._enter(INSTALLING)
        QTimer.singleShot(INSTALL_DELAY_MS, self, self._install_ready)

    def _blockers(self):
        """What the user is in the middle of, and another installation: msiexec would end at once
        (1618), with this program already gone (#211)."""
        return [*self.find_blockers(), *(['installer'] if self._other_installation.blocks() else [])]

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
        blockers = self._blockers()
        if blockers:            # begun, or delivered, since the last look
            self._wait_for(blockers)
        else:
            self.install(self._ready)

    def _installer_failed(self, error, released):
        updater.say(f'updater: could not start the installer: {error}')
        self._fail(html.escape(translate('update_ui', 'Could not start the installer ({error})').format(
            error=error)))
        if released:
            # the tray icon, and its notifications, are gone by now (#130), and the program ends after
            # this box (_quit_half_shut_down), so it must not say that a version stays in use (#401)
            Modal.message(None, tr(DIALOG_TITLE), translate(
                'update_ui', 'The update did not finish. WhisperNib ends now. Please start it again.\n\n'
                             'Reason: {error}').format(error=error))
            return
        self.notify(tr(DIALOG_TITLE), translate(
            'update_ui', 'Could not start the installer ({error}); the current version '
                         'stays in use.').format(error=error))

    def install(self, path):
        """
        #77: msiexec is started by this process, which then ends at once
        (updater.install_and_exit; why, in updater's docstring). `prepare_exit` releases
        everything that holds a file of the install dir first; `exit_now` ends the process.
        All of it runs on a worker (#250), so that the page goes on moving; only the part of the
        release that needs Qt comes back to this thread (on_release_asked).
        """
        handover = self._handover = Handover(self._relay)
        relay, exit_now, times = self._relay, self.exit_now, self.times
        version, installed = self.pending.version, getattr(self.updater, 'installed', None)
        updates_dir, install_dir = self.updates_dir, self.install_dir
        notice = update_toast.Notice(
            translate('update_ui', 'Updating to {version}').format(version=version),
            # msiexec shows no error (/passive), and nobody is left who could. A late failure may have
            # taken the old version away, so the Start menu alone is not enough.
            translate('update_ui', 'This takes about half a minute; then WhisperNib opens again by '
                                   'itself. If it has not opened after a few minutes, start it from '
                                   'the Start menu, or install it again.'),
            translate('update_ui', 'Close'), updates_dir)

        def end(code):
            updater.say('updater: msiexec started; quitting')
            if exit_now is not None:
                exit_now(code)              # on this thread: every ms counts (install_and_exit)

        def work():
            failures = []
            updater.install_and_exit(
                path, version, installed, updates_dir, prepare_exit=handover,
                on_launch_failed=failures.append, exit_=end, install_dir=install_dir,
                on_step=lambda step, programs=(): relay.send('_installStep', step, list(programs)),
                before_start=notice.show, times=times)
            if failures:
                with contextlib.suppress(Exception):
                    notice.clear()
                return failures[0]
            return None

        updater.Worker(work, functools.partial(relay.send, '_installEnded')).start()

    def on_install_step(self, step, programs):
        if self._phase in (VERIFYING_FILE, INSTALLING) and (step, programs) != (
                self.step, self.programs):
            self.step, self.programs = step, programs
            self.stateChanged.emit()

    def on_release_asked(self, handover):
        """The worker is ready to install and waits. The last moment to say no: from here on the
        program cannot go on."""
        if handover.answered():             # 「結束」 was first
            return
        self.hold_dictations(True)          # first, so that nothing begins after the look (#355)
        try:
            blockers = self._blockers()
        except Exception as error:      # noqa: BLE001 -- nothing is released: the program goes on (#401)
            self.hold_dictations(False)
            handover.answer(error=updater.UpdateError(f'{type(error).__name__}: {error}'))
            return
        if blockers:
            self.hold_dictations(False)
            handover.answer(error=updater.Cancelled('begun meanwhile'))
            return
        handover.released = True
        self._no_input.begin()
        rest = None
        try:
            if self.prepare_exit is not None:
                rest = self.prepare_exit()
        except Exception as error:      # noqa: BLE001 -- the worker waits; it reports this
            handover.answer(error=error)
            raise
        handover.answer(rest if callable(rest) else None)

    def on_install_ended(self, failure, error):
        """The worker is done and this process still runs: msiexec did not start, or there is no
        `exit_now` (tests)."""
        handover, self._handover = self._handover, None
        self._no_input.end()
        if isinstance(error, updater.Cancelled):
            print('updater: the installation waits after all')
            self._install_when_free()
            return
        reason = error if error is not None else failure
        if reason is None:
            if self.exit_now is None:
                self.quit_app()
            return
        try:
            self._installer_failed(reason, handover.released)
        finally:
            if handover.released:           # else the program keeps running
                self._quit_half_shut_down()

    def _quit_half_shut_down(self):
        """The engine and the tray icon are gone: the program must end. quit_app() does the clean-up
        again, so what failed in the release may fail there too."""
        try:
            self.quit_app()
        except Exception as error:      # noqa: BLE001 -- see above
            updater.say(f'updater: could not quit: {type(error).__name__}: {error}')
            if self.exit_now is None:
                raise
            self.exit_now(1)


# --- rc.5 item 22, 0.2.1 #65: the model download ---------------------------------------------

def tr_models(text):
    return translate('update_ui', text)


VERIFYING = 'verifying'     # check(key) while the row's local file is being hashed (or its
                            # digest waits for the release's SHA256SUMS.txt)
QUEUED = 'queued'           # check(key) while its file waits for its turn to be hashed (#233)

FELL_BACK_SHOWN_MS = 6000   # how long a download's row says that it began again (#274)

# the user-visible offline note of the model list (#233)
LISTING_OFFLINE = QT_TRANSLATE_NOOP(
    'update_ui', 'GitHub cannot be reached: the models and checksums are as last fetched.')


class HashJobs:
    """The files the one hashing thread still has to read (#233), in order: (key, paths).
    Plain Python, so a worker may hold it (.claude/rules/pyside-pitfalls.md rule 3). `add`
    says whether a thread must be started; `next` hands out the next job, and None (after
    which the thread ends) once there is none, atomically with `add`."""

    def __init__(self):
        self._lock = threading.Lock()
        self._jobs = []
        self._running = False

    def add(self, jobs):
        with self._lock:
            self._jobs.extend(jobs)
            start = bool(self._jobs) and not self._running
            self._running = self._running or start
            return start

    def next(self):
        with self._lock:
            if not self._jobs:
                self._running = False
                return None
            return self._jobs.pop(0)


def _hash_work(jobs, cache, relay, cancel):
    """The hashing thread: one file after another, each row's percentage on the relay. Holds
    no widget and no controller (rule 3): the queue, the cache, the relay and the event."""
    while not cancel.is_set():
        job = jobs.next()
        if job is None:
            return
        key, paths = job
        relay.send('_hashProgress', cancel, key, 0)
        last = [0]

        def progress(done, total, key=key, last=last):
            percent = int(done * 100 / total) if total else 0
            if percent != last[0]:
                last[0] = percent
                relay.send('_hashProgress', cancel, key, percent)
        for path in paths:
            if cancel.is_set():
                return
            try:
                cache.digest(path, cancel, progress)
            except Exception as e:      # a file vanishing mid-way must not strand a row
                print(f'models: could not check {os.path.basename(path)}: {type(e).__name__}')
        if not cancel.is_set():
            relay.send('_hashDone', cancel, key)


def _load_stores(cache, release_cache):
    """The digests and the stored SHA256SUMS.txt read from their files, on a worker (#88: no
    file read on show): the stored sums, for comparing before the network answers."""
    cache.load()
    return models.stored_expected(release_cache)


def _tells_checking(step):
    """A step of ModelController that can start or end a check: `checkingChanged` after it.
    Every time, not only when `checking()` turned: a list that drew itself in the middle of a
    step read the answer of that moment."""
    @functools.wraps(step)
    def told(self, *args):
        try:
            return step(self, *args)
        finally:
            self.checkingChanged.emit()
    return told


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
        checkingChanged  `checking()` may say something else now (#432)

    After a verified download `on_installed(path)` gets the file (main.py rebuilds the engine
    when that model becomes the one in use). `redownload()` (#62) downloads a catalogue model
    again over a corrupt file, in place. `client_factory()` returns (updater.Updater-like client
    or None, reason).

    Verifying what is already on disk (#233) costs nothing when nothing changed: the digests
    (`digests`, models.DIGESTS, kept in a file) and the release's SHA256SUMS.txt
    (`release_cache`, models.RELEASE_CACHE, with their ETags) outlive the process, so a row
    whose file did not change shows its verdict as soon as the list is shown, with no network
    and no hashing; the listing asks GitHub only whether a release changed, and a
    SHA256SUMS.txt the release still lists is not requested. Showing the list again (a tab
    switch) only looks at the files (stat); a file that changed or is new is hashed on the one
    hashing thread, one after another: the row being read shows its percentage, the others
    「等待檢查」. Hashing does not wait for the network, and a row is compared once both the
    digest and the sums are there. `recheck()` (the list's 「重新檢查」) fetches the sums again
    and hashes every file anew.
    """
    listingChanged = Signal()
    rowChanged = Signal(str)
    stateChanged = Signal()
    checkingChanged = Signal()
    _listFinished = Signal(object, object)          # listing, error
    _releaseFinished = Signal(str, object, object, object)  # key, the question, its release's Listing, error (#473)
    _downloadProgress = Signal(str, object, object)  # key, done bytes, total bytes
    _downloadRetrying = Signal(str)                 # key: its connection broke (#274)
    _downloadFellBack = Signal(str)                 # key: its packed copy is of no use (#274)
    _downloadFinished = Signal(str, object, object)  # key, path, error
    _storesLoaded = Signal(object, object)          # stored sums, error
    _sumsFinished = Signal(object, object, object)  # token, {name: sha256}, error
    _hashProgress = Signal(object, str, int)        # cancel event, key, percent
    _hashDone = Signal(object, str)                 # cancel event, key

    def __init__(self, client_factory, notify, on_installed, parent=None, models_dir=None,
                 digests=None, release_cache=None, queue=None):
        super().__init__(parent)
        self.client_factory = client_factory
        self.notify = notify
        self.on_installed = on_installed
        self.before_download = None         # set by main (#545): keep the model in use
        self.arrived = set()                # keys whose download ended well in this run (#545)
        self.queue = queue or DownloadQueue()      # #246: main shares one between the lists
        self.models_dir = models_dir or models.models_dir
        self.digests = digests              # a models.DigestCache; the app-wide one when None
        # a models.ResponseCache; the app-wide one when None
        self.release_cache = release_cache
        self.client = None
        self.client_reason = None
        self.listing = None
        self.list_error = None
        self.list_notice = None             # the listing came from the stored copy: why
        self.listing_busy = False
        self.download_key = None
        self.cancel_event = None
        self.check_cancel = None
        self._checks = {}                   # key -> models.LocalCheck, VERIFYING or QUEUED
        self._progress = {}                 # key -> (done, total) of the running download
        self._retrying = False              # it waits for its connection to come back (#274)
        self._fell_back = QTimer(self)      # runs while the row says that it began again (#274)
        self._fell_back.setSingleShot(True)
        self._fell_back.setInterval(FELL_BACK_SHOWN_MS)
        self._fell_back.timeout.connect(self._fell_back_shown)
        self._errors = {}                   # key -> why its last download failed
        self._failed_beside = {}            # key -> the files of the row at that moment (#473)
        self._queued = None                 # (key, replace) waiting for the listing
        self._question = None               # which call of _ask_release() the queued key waits for (#477)
        # #233: the checks
        self._stores = None                 # None, 'loading', 'loaded'
        self._expected = None               # {name: sha256}: fetched, else stored; None: none yet
        self._sums = None                   # None (not fetched this run), 'busy', 'done', 'failed'
        self._sums_token = None
        self._jobs = HashJobs()
        self._waiting = set()               # keys queued for, or in, the hashing thread
        self._percent = {}                  # key -> percent of the file being hashed
        self._listFinished.connect(self.on_list_finished)
        self._releaseFinished.connect(self._on_release_finished)
        self._downloadProgress.connect(self.on_download_progress)
        self._downloadRetrying.connect(self.on_download_retrying)
        self._downloadFellBack.connect(self.on_download_fell_back)
        self._downloadFinished.connect(self.on_download_finished)
        self._storesLoaded.connect(self._on_stores_loaded)
        self._sumsFinished.connect(self._on_sums_finished)
        self._hashProgress.connect(self._on_hash_progress)
        self._hashDone.connect(self._on_hash_done)
        self._relay = WorkerRelay()         # as UpdateController's
        self._relay.ready.connect(self._from_worker)

    def _from_worker(self, message):
        reemit(self, message)

    # -- what the list reads ------------------------------------------------------------------
    @property
    def downloading(self):
        return self.download_key is not None

    def check(self, key):
        """The row's models.LocalCheck; VERIFYING while it is hashed (or waits for the sums),
        QUEUED while it waits for its turn; None before any check or with no file."""
        return self._checks.get(key)

    def check_percent(self, key):
        """How much of the row's file the hashing thread has read (0-100), or None when it is
        not the one being read (#233)."""
        return self._percent.get(key) if self._checks.get(key) == VERIFYING else None

    def checking(self):
        """Whether a check runs (#432): a file waits to be hashed or is being hashed, or the
        checksums are being asked for (the stored ones, the listing that names them, the sums).
        Not read off the rows: one can stay on 「檢查中」 with nothing left to do."""
        return (self._stores == 'loading' or self.listing_busy or self._sums == 'busy'
                or bool(self._waiting))

    def progress(self, key):
        """(done, total) bytes while `key` downloads, else None."""
        return self._progress.get(key) if key == self.download_key else None

    def retrying(self, key):
        """Whether the connection of `key`'s download broke and no byte has come since (#274)."""
        return self._retrying and key == self.download_key

    def fell_back(self, key):
        """Whether `key`'s download has just begun again from zero, with the original in place of
        a packed copy that is of no use (#274): true for FELL_BACK_SHOWN_MS, time to read it."""
        return self._fell_back.isActive() and key == self.download_key

    def error(self, key):
        """Why the last download of `key` failed (shown on its row), or None."""
        return self._errors.get(key)

    def remote(self, key):
        """The RemoteModel of `key` from the listing, or None before it arrived."""
        if self.listing is None:
            return None
        return next((r for r in self.listing.files if r.key == key), None)

    def can_download(self):
        """False only for a build with no client (no token): the list says why."""
        self._ensure_client()
        return self.client is not None

    def cannot_download_text(self):
        """Why this build cannot download, or '' when it can."""
        return '' if self.can_download() else self._cannot_download_text()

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
        failed fetch is tried again on the next call. The local files are checked meanwhile
        (#233: hashing does not wait for the network)."""
        if self.listing is not None or self.listing_busy:
            return
        client = self._ensure_client()
        if client is None:
            self.list_error = self._cannot_download_text()
            self.listingChanged.emit()
            self._no_sums()
            self.start_checks()
            return
        self.listing_busy = True
        cache = self._release_cache()
        updater.Worker(lambda: models.fetch_listing(client, cache),
                       functools.partial(self._relay.send, '_listFinished')).start()
        self.start_checks()

    def _release_cache(self):
        return models.RELEASE_CACHE if self.release_cache is None else self.release_cache

    def _cache(self):
        return self.digests or models.DIGESTS

    @_tells_checking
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
            self._no_sums()
            return
        self.listing, self.list_error = listing, None
        self.list_notice = tr_models(LISTING_OFFLINE) if getattr(listing, 'offline', False) else None
        if self._sums == 'failed':          # the listing failed before: the sums may come now
            self._sums = None
        self.listingChanged.emit()
        if queued is not None:
            key, replace = queued
            self.download_key = None
            if self.remote(key) is None:
                self._ask_release(key, replace)
            else:
                self._start(key, replace)
        self.start_checks()

    def _ask_release(self, key, replace):
        """The listing has no `key`, whose release could not be read then, or lacks the file: that one
        release is asked for again, once for each click (#473). The row shows a download that begins."""
        self.download_key = key
        self._progress[key] = (0, 0)
        self._queued = (key, replace)
        self._question = question = object()    # a cancelled one's answer is still to come (#477)
        self.stateChanged.emit()
        self.rowChanged.emit(key)
        client, spec, cache = self.client, models.asset_by_key(key), self._release_cache()
        updater.Worker(lambda: models.fetch_release_of(client, spec, cache),
                       functools.partial(self._relay.send, '_releaseFinished', key, question)).start()

    @_tells_checking
    def _on_release_finished(self, key, question, release, error):
        if release is not None:     # (there is a listing: `_ask_release` needs one, and it is never taken away)
            self.listing = models.with_release(self.listing, release)
            self._sums = self._sums_token = None        # those of this release are wanted too
            self.listingChanged.emit()
            self.start_checks()
        if self._queued is None or question is not self._question:
            return                              # cancelled meanwhile, or asked again
        (key, replace), self._queued = self._queued, None
        if self.remote(key) is not None:        # by this answer, or an earlier question's when this one failed
            self._start(key, replace)
            return
        if error is not None:
            print(f'models: the release of {key} could not be listed: {error}')
            reason = translate('update_ui', 'Could not list the models: {error}').format(error=error)
        else:
            reason = translate('update_ui', 'The models release does not list this model.')
        self._note_failure(key, reason)
        self.notify(tr_models(MODEL_DIALOG_TITLE), reason)
        self._drop_queued(key)

    def _drop_queued(self, key):
        """A download that waited for the listing ends without having started."""
        self.download_key = None
        self.stateChanged.emit()
        self.rowChanged.emit(key)
        self.queue.done(self, key)

    # -- verifying what is already there (rc.6 item 16) ---------------------------------------
    def _remotes(self):
        """The models and preview adapters (#235) whose files are checked: the listing's, or before
        it arrived every one of the catalogue (only its spec is needed to find its files)."""
        if self.listing is not None:
            return self.listing.files
        return [models.RemoteModel(spec, None, 0) for spec in models.downloadable_assets()]

    def _files_now(self, key):
        """What is on disk for the row `key`: (path, size, time) of each file."""
        found = []
        for path in models.local_candidates(models.RemoteModel(models.asset_by_key(key), None, 0)):
            try:
                st = os.stat(path)
            except OSError:
                continue
            found.append((path, st.st_size, st.st_mtime_ns))
        return found

    def _note_failure(self, key, reason):
        self._errors[key] = reason
        self._failed_beside[key] = self._files_now(key)

    def _forget_old_failures(self):
        """A row whose files are others than when its download failed, put there by hand for example,
        shows what is there and no longer the failure (#473)."""
        for key in list(self._errors):
            if key in self._failed_beside and self._files_now(key) != self._failed_beside[key]:
                del self._errors[key]
                self.rowChanged.emit(key)

    @_tells_checking
    def start_checks(self):
        """Bring every row's check up to date with what is on disk (the list is shown, a
        download ended). Cheap when nothing changed (#233): a stat per file and a look into the
        digests; a file that is new or changed is queued for the hashing thread, and a row that
        is waiting or being hashed is left to it. The release's SHA256SUMS.txt is asked for
        once per run (when the listing is there)."""
        self._forget_old_failures()
        if self._stores != 'loaded':
            self._load_stores()
            return
        self._fetch_sums()
        cache = self._cache()
        jobs = []
        for remote in self._remotes():
            key = remote.key
            if key == self.download_key or key in self._waiting:
                continue
            paths = models.local_candidates(remote)
            if not paths:
                self._set_check(key, None)
                continue
            known = [(p, cache.known(p)) for p in paths]
            unknown = [p for p, digest in known if digest is None]
            check = self._verdict(remote, known)
            if unknown and not (isinstance(check, models.LocalCheck) and check.state == 'verified'):
                self._waiting.add(key)
                jobs.append((key, unknown))
                self._set_check(key, QUEUED)
            else:
                self._set_check(key, check)
        if jobs:
            if self.check_cancel is None:
                self.check_cancel = threading.Event()
            if self._jobs.add(jobs):
                threading.Thread(target=_hash_work, daemon=True, name='model-verify',
                                 args=(self._jobs, cache, self._relay, self.check_cancel)).start()

    def recheck(self):
        """「重新檢查」 (#233): ask for the release's SHA256SUMS.txt again and hash every local
        file anew, whatever the digests say. Not while a download runs. Without a listing that is asked
        for first: it names the sums, and when it fails the rows are told not to wait for them (#473)."""
        if self.downloading:
            return
        self._stop_checks()
        cache = self._cache()
        for remote in self._remotes():
            for path in models.local_candidates(remote):
                cache.forget(path)
        if self._sums != 'busy':
            self._sums = None
        self.ensure_listing()
        self.start_checks()

    def _verdict(self, remote, known):
        """The check of a row whose digests are `known` ([(path, sha256 or None)]): VERIFYING
        while the sums are still on their way and there is nothing stored to compare with."""
        if self._expected is None and self._sums in (None, 'busy'):
            return VERIFYING
        return models.verdict(remote, self._expected, known)

    def _refresh_verdicts(self):
        """The sums changed: compare again every row that is not waiting for its hash."""
        cache = self._cache()
        for remote in self._remotes():
            key = remote.key
            if key == self.download_key or key in self._waiting:
                continue
            paths = models.local_candidates(remote)
            if paths:
                self._set_check(key, self._verdict(remote, [(p, cache.known(p)) for p in paths]))

    def _load_stores(self):
        """Read the digests and the stored sums on a worker (#88: no file read on show); the
        rows with a file show 「檢查中…」 until then (milliseconds)."""
        if self._stores is not None:
            return
        self._stores = 'loading'
        for remote in self._remotes():
            if remote.key != self.download_key and models.local_candidates(remote):
                self._set_check(remote.key, VERIFYING)
        cache, release_cache = self._cache(), self._release_cache()
        updater.Worker(lambda: _load_stores(cache, release_cache),
                       functools.partial(self._relay.send, '_storesLoaded')).start()

    def _on_stores_loaded(self, stored, error):
        self._stores = 'loaded'
        if error is None and stored and self._expected is None:
            self._expected = stored
        self.start_checks()

    def _fetch_sums(self):
        if self._sums is not None or self.listing is None or self.client is None:
            return
        self._sums = 'busy'
        token = self._sums_token = object()
        client, listing, cache = self.client, self.listing, self._release_cache()
        updater.Worker(lambda: models.fetch_expected(client, listing, cache),
                       functools.partial(self._relay.send, '_sumsFinished', token)).start()

    @_tells_checking
    def _on_sums_finished(self, token, expected, error):
        if token is not self._sums_token:
            return                          # a re-check asked again meanwhile
        if error is not None or expected is None:
            # no network, 401 ...: compare with what is stored, else with nothing
            print(f'models: could not read the checksums to verify local files: '
                  f'{type(error).__name__}')
            self._sums = 'failed'
        else:
            self._sums, self._expected = 'done', expected
        self._refresh_verdicts()

    def _no_sums(self):
        """No listing, so no sums this time: rows compare with what is stored, or say
        unverified, instead of waiting."""
        if self._sums in (None, 'busy'):
            self._sums = 'failed'
            self._sums_token = None
            self._refresh_verdicts()

    def _on_hash_progress(self, cancel, key, percent):
        if cancel is not self.check_cancel or key not in self._waiting:
            return
        self._percent[key] = percent
        if self._checks.get(key) != VERIFYING:
            self._checks[key] = VERIFYING
        self.rowChanged.emit(key)

    @_tells_checking
    def _on_hash_done(self, cancel, key):
        if cancel is not self.check_cancel:
            return
        self._waiting.discard(key)
        self._percent.pop(key, None)
        if key == self.download_key:
            return
        remote = next((r for r in self._remotes() if r.key == key), None)
        if remote is None:
            return
        cache = self._cache()
        # a file that could not be read, or changed while it was, has no digest: it counts as
        # not there (models.verdict) until the list looks again
        known = [(p, cache.known(p)) for p in models.local_candidates(remote)]
        check = self._verdict(remote, known) if known else None
        if check == VERIFYING == self._checks.get(key):
            self.rowChanged.emit(key)       # it waits for the sums now: the percentage goes (#432)
        self._set_check(key, check)

    def _set_check(self, key, check):
        if self._checks.get(key) != check:
            self._checks[key] = check
            self.rowChanged.emit(key)

    def _stop_checks(self):
        """Stop the hashing thread; what it had not read is forgotten (not in the digests)."""
        event, self.check_cancel = self.check_cancel, None
        if event is not None:
            event.set()
        self._jobs = HashJobs()
        self._waiting.clear()
        self._percent.clear()

    # -- the download ------------------------------------------------------------------------
    def download(self, key, replace=None):
        """Download the catalogue model `key` (into the models folder, or over the file `replace`
        in place): now, or after the downloads asked for before it (#246). A row whose file did
        not match the release is replaced in place. False when this build cannot download anything (the
        list says so, `cannot_download_text`) or the program ends; every other reason comes later, as
        `error(key)` and a notification. Asking again for one that runs or waits changes nothing."""
        if self._ensure_client() is None:
            return False
        if self.before_download is not None:
            try:
                self.before_download()
            except Exception as error:      # noqa: BLE001 -- the download does not depend on it
                print(f'models: could not keep the model in use: {error}')
        if not self.queue.add(self, key, functools.partial(self._begin, key, replace)):
            return False
        if self.queue.waiting(self, key):
            self._errors.pop(key, None)
            self.stateChanged.emit()
            self.rowChanged.emit(key)
        return True

    def queued(self, key):
        """Whether `key` waits for the downloads before it."""
        return self.queue.waiting(self, key)

    def _begin(self, key, replace):
        """`key`'s turn has come."""
        if replace is None:
            check = self.check(key)
            if (isinstance(check, models.LocalCheck) and check.state == 'mismatch'
                    and not models.is_older_adapter(check.path)):
                replace = check.path
        self._errors.pop(key, None)
        if self.listing is None:            # the row shows 「下載中」 while the listing comes
            self.download_key = key
            self._progress[key] = (0, 0)
            self._queued = (key, replace)
            self.stateChanged.emit()
            self.rowChanged.emit(key)
            self.ensure_listing()
            return
        if self.remote(key) is None:
            self._ask_release(key, replace)
            return
        self._start(key, replace)

    def _start(self, key, replace):
        remote = self.remote(key)
        print(f'models: downloading {remote.file}')
        self.download_key = key
        self.cancel_event = resumable.CancelEvent()
        self._retrying = False
        self._fell_back.stop()
        self._progress[key] = (0, remote.size)
        self.stateChanged.emit()
        self.rowChanged.emit(key)
        client, listing, event = self.client, self.listing, self.cancel_event
        relay, digests = self._relay, self._cache()
        if replace:
            folder, name = os.path.split(replace)
        else:
            folder, name = self.models_dir(), None
        updater.Worker(
            lambda: models.download_model(
                client, listing, remote, folder, cancel=event, name=name, digests=digests,
                retrying=functools.partial(relay.send, '_downloadRetrying', key),
                fell_back=functools.partial(relay.send, '_downloadFellBack', key),
                progress=functools.partial(relay.send, '_downloadProgress', key)),
            functools.partial(relay.send, '_downloadFinished', key)).start()

    def cancel(self, key=None):
        """「取消」: a waiting `key` leaves the queue; else the running download stops (its
        worker removes the partial file) and the next one starts."""
        if key is not None:
            if self.queue.remove(self, key):
                self.stateChanged.emit()
                self.rowChanged.emit(key)
                return
            if key != self.download_key:
                return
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
        configuration. The row of `key` in the model list shows the progress (or its place in
        the queue)."""
        if self._ensure_client() is None:
            self.notify(tr_models(MODEL_DIALOG_TITLE), self._cannot_download_text())
            return
        self.download(key, replace=path)

    def on_download_progress(self, key, done, total):
        if key == self.download_key:
            self._progress[key] = (done, total)
            self._retrying = False
            self.rowChanged.emit(key)

    def on_download_retrying(self, key):
        if key == self.download_key:
            self._retrying = True
            self.rowChanged.emit(key)

    def on_download_fell_back(self, key):
        if key == self.download_key:
            self._fell_back.start()
            self.rowChanged.emit(key)

    def _fell_back_shown(self):
        if self.download_key is not None:
            self.rowChanged.emit(self.download_key)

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
        title = tr_models(MODEL_DIALOG_TITLE)
        if error is not None and not (isinstance(error, updater.Cancelled) or cancelled):
            print(f'models: download failed: {error}')
            self._note_failure(key, str(error))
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
        self.arrived.add(key)
        self.stateChanged.emit()
        self.rowChanged.emit(key)
        self.notify(title, translate('update_ui', '{file} downloaded.').format(
            file=os.path.basename(path)))
        self.on_installed(path)

    # -- deleting (#232) ----------------------------------------------------------------------
    held = None     # what the program is using (model_delete.in_use), set by main

    def delete(self, key):
        """Remove the files of the row `key` (model_delete.delete); returns the bytes freed."""
        try:
            return model_delete.delete(models.asset_by_key(key))
        finally:                    # whatever is left on disk is what the row shows now
            self._checks.pop(key, None)
            self._errors.pop(key, None)
            self.stateChanged.emit()
            self.rowChanged.emit(key)
            self.start_checks()

    def shutdown(self):
        """Stop the hashing, a running download and the queue (the app is quitting, a test
        ends). What came of the download stays for the next time (#274)."""
        self._stop_checks()
        self.queue.close()
        if self.cancel_event is not None:
            self.cancel_event.pause()
