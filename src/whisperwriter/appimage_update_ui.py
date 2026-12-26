# Copyright 2026 Iblis Lin <iblis@apache.org>
# SPDX-License-Identifier: Apache-2.0
"""
The updater's window side in the Linux AppImage (#33): update_ui.UpdateController with another
installation step. The check, the tray items, the question, the download and its cancel, on the
Updates page (#144), are the Windows ones; the steps are in appimage_update.py.
"""
import contextlib
import functools
import html
import os

from PySide6.QtCore import QTimer

from whisperwriter import appimage
from whisperwriter import appimage_update
from whisperwriter import single_instance
from whisperwriter import updater
from whisperwriter import update_ui
from whisperwriter.i18n import translate
from whisperwriter.ui.widgets.modal import Modal

WATCH_INTERVAL_MS = 200


def cannot_update_text(reason, url):
    return translate(
        'appimage_update', 'WhisperNib cannot replace its own file: {reason}.<br><br>Download the new '
                           'version here and put it in the place of the old one; your settings and '
                           'recordings are kept: <a href="{url}">{url}</a>').format(
            reason=html.escape(reason), url=html.escape(url, quote=True))


class AppImageUpdateController(update_ui.UpdateController):
    """`running`: the appimage.RunningFile, or None for an unpacked copy."""

    def __init__(self, *args, running=None, start_args=(), environ=None, **kwargs):
        super().__init__(*args, **kwargs)
        self.running = running
        self.start_args = list(start_args)
        self.environ = os.environ if environ is None else environ
        self._watch = self._watch_timer = None
        self._popen = None          # the tests' stand-in for subprocess.Popen

    def _own_file(self):
        return self.running.path() if self.running is not None else None

    def start(self):
        """The engine is loaded, or failed: only now is the update over (appimage_update, step 6)."""
        super().start()
        appimage_update.finish(self.updates_dir, self._own_file())

    def report_last_result(self):
        result = appimage_update.outcome(self.updates_dir, self.installed, self._own_file())
        if result is None:
            return None
        ok, message = result
        print(f'updater: previous update {"succeeded" if ok else "failed"}: {message}')
        return self._tell_outcome(ok, message)

    def check(self, manual):
        """Nothing is asked and nothing offered while the old file runs under its second name (#401): the
        start has said what to do. Who asks is told that again."""
        text = appimage_update.kept_file_text(self.updates_dir, self.installed, self._own_file())
        if text is None:
            super().check(manual)
            return
        print('updater: no check: this is the old file of an update, under its second name')
        if manual:
            self.last_check = ('told', text)
            self.stateChanged.emit()
            self.notify(update_ui.tr(update_ui.DIALOG_TITLE), text)

    def refusal(self):
        reason = appimage_update.problem(self.running)
        if reason is None:
            return None
        print(f'updater: cannot replace the AppImage: {reason}')
        return cannot_update_text(reason, self.pending.html_url or update_ui.DOWNLOAD_PAGE)

    def _last_checks(self):
        return None         # replace() looks at everything itself, and can be undone

    def _download_job(self, update, event):
        return functools.partial(
            appimage_update.download, self.updater, update, self.running, self.environ,
            progress=functools.partial(self._relay.send, 'downloadProgress'), cancel=event)

    def install(self, path):
        """Replace the file, let go of everything, start the new version and wait for its report
        before this process ends (appimage_update, steps 4 to 7)."""
        # #355: the last look, and no dictation may begin from here to the end of the program
        self.hold_dictations(True)
        try:
            blockers = self._blockers()
        except Exception as error:      # noqa: BLE001 -- the program goes on, and so must dictations (#401)
            self.hold_dictations(False)
            updater._remove(path)
            self._fail(html.escape(str(error)))
            self._notify_failure(error)
            return
        if blockers:
            self.hold_dictations(False)
            self._wait_for(blockers)
            return
        try:
            image = appimage_update.replace(self.running, path, self.pending.version,
                                            self.installed, self.updates_dir)
        except updater.UpdateError as error:        # nothing was released: the program goes on
            self.hold_dictations(False)
            print(f'updater: could not replace the AppImage: {error}')
            self._fail(html.escape(str(error)))
            self._notify_failure(error)
            return
        # The file is replaced and this program ends: from here on nothing may stop before a version runs or
        # the user was told, also no line of the log that cannot be written (#401).
        updater.say(f'updater: {image} is now {self.pending.version}; starting it')
        if self.prepare_exit is not None:
            try:
                self.prepare_exit()
            except Exception as error:      # noqa: BLE001 -- see above
                updater.say(f'updater: the release failed: {type(error).__name__}: {error}')
                with contextlib.suppress(Exception):
                    single_instance.release()       # its last step: else the new version finds this one
        self._image = image
        process = self._start(image)
        if process is None:
            self._take_back(image, 'not started')
            return
        self._watch = appimage_update.Watch(process, self.updates_dir)
        self._look_again(self._look)

    def _look_again(self, look):
        self._watch_timer = QTimer(self)
        self._watch_timer.setInterval(WATCH_INTERVAL_MS)
        self._watch_timer.timeout.connect(look)
        self._watch_timer.start()

    def _start(self, image):
        kwargs = {} if self._popen is None else {'popen': self._popen}
        try:
            return appimage_update.start(image, self.start_args, self.environ, **kwargs)
        except Exception as error:      # noqa: BLE001 -- whatever it is, that file does not run
            updater.say(f'updater: could not start {image}: {error}')
            return None

    def _look(self):
        state = self._watch.state()
        if state == appimage_update.WAITING:
            return
        self._watch_timer.stop()
        updater.say(f'updater: the new version: {state}')
        if state == appimage_update.FAILED:
            self._take_back(self._image, self._watch.process.returncode)
        else:
            self._exit_now(0)

    def _take_back(self, image, status):
        """The old file returns and is started; it tells the user (outcome). When there is none to start,
        this process does, which is the last one (#401). It looks for a moment whether the old version comes
        up: it ran until now, but nobody else would see that it does not."""
        old = appimage_update.put_back(image, self.updates_dir, status)
        process = None if old is None else self._start(old)
        if process is None:
            self._nothing_runs(image)
            return
        self._watch = appimage_update.Watch(process, self.updates_dir,
                                            timeout_s=appimage_update.OLD_VERSION_WATCH_S)
        self._look_again(self._look_at_the_old_one)

    def _look_at_the_old_one(self):
        state = self._watch.state()
        if state == appimage_update.WAITING:
            return
        self._watch_timer.stop()
        updater.say(f'updater: the old version, started again: {state}')
        if state == appimage_update.FAILED:
            self._nothing_runs(self._image)
        else:
            self._exit_now(0)

    def _nothing_runs(self, image):
        """In a box of its own: the tray icon, which shows the notifications, is gone."""
        try:
            Modal.message(None, update_ui.tr(update_ui.DIALOG_TITLE), appimage_update.nothing_runs_text(
                image, self.pending.version, self.pending.html_url or update_ui.DOWNLOAD_PAGE))
        finally:
            self._exit_now(0)

    def _exit_now(self, code=0):
        updater.say('updater: quitting')
        (self.exit_now or (lambda _code: self.quit_app()))(code)


def controller(notify, quit_app, start_args=(), **kwargs):
    """What main.setup_updater makes in the AppImage."""
    return AppImageUpdateController(notify, quit_app, running=appimage.running_file(),
                                    start_args=start_args, **kwargs)
