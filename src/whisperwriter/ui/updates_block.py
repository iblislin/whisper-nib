# Copyright 2026 Iblis Lin <iblis@apache.org>
# SPDX-License-Identifier: Apache-2.0
"""
The top of the 「更新」 page (rc.5 item 11): the version and the channel in a table, 「檢查更新」,
and the whole update (0.3.4 #144), which used to ask and to download in windows of its own:

    available    「有新版本 X（目前 Y）」 and a link to its notes        「下載並更新」
    asking       the size, and that the program closes and opens again   「取消」 「更新」
    downloading  fomantic-qt's DownloadRow: 「已下載 49.5 / 109.8 MB」     「取消」
    verifying    the steps until the program closes (update_steps.py, #250)  「取消更新」
    waiting      what the user has to finish first                        「取消更新」
    installing   the same steps, now without a way back
    failed       the reason, and the row in red                           「重試」
    cancelled    that the installed version stays in use                 「下載並更新」

It draws an update_ui.UpdateController's state and holds none of its own, so the page is right
however long it was hidden and whenever it was built; the controller goes on without it. Without
one (a source run) it says why and offers nothing. Every widget is built once and shown or hidden
(ui-design.md, "Pages are built once").

Keyboard: the question gives the focus to 「更新」, so Enter confirms, and Esc leaves the question
(AppWindow.keyPressEvent; anywhere else Esc closes the window). While an update is under way the
focus rests on this block, not on 「取消」, which an Enter pressed twice would otherwise press.
"""
import html

from fomantic_qt.contrib.download import DownloadRow, format_size
from PySide6.QtCore import QEvent, Qt
from PySide6.QtGui import QTextDocumentFragment
from PySide6.QtWidgets import QApplication, QHBoxLayout, QVBoxLayout, QWidget

from whisperwriter import update_ui
from whisperwriter.i18n import QT_TRANSLATE_NOOP, translate
from whisperwriter.ui.widgets.message import Message
from whisperwriter.ui.widgets.buttons import Button
from whisperwriter.ui.widgets.table import Table
from whisperwriter.ui import theme
from whisperwriter.ui import update_steps

# (context 'app_window', where these texts were before the block moved out of it)
NAME_HEADER = QT_TRANSLATE_NOOP('app_window', 'Name')
VALUE_HEADER = QT_TRANSLATE_NOOP('app_window', 'Value')
NO_UPDATER = QT_TRANSLATE_NOOP(
    'app_window', 'This version has no updater (running from source, or not the Windows installer)')

ENTER_KEYS = (Qt.Key_Return, Qt.Key_Enter)


def tr(text):
    return translate('app_window', text)


def _button(text, name, slot, primary=False):
    button = Button(text, 'primary' if primary else 'default')
    button.setObjectName(name)
    button.setAutoDefault(True)         # Enter presses the one that has the focus
    button.clicked.connect(slot)
    return button


class UpdatesBlock(QWidget):
    def __init__(self, facts, parent=None):
        super().__init__(parent)
        self._controller, self._reason = None, ''
        self._state = None
        self._said = None
        self.setFocusPolicy(Qt.ClickFocus)
        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(theme.px(theme.FIELD_MARGIN_EM, max(1, self.fontInfo().pixelSize())))
        self.table = Table([tr(NAME_HEADER), tr(VALUE_HEADER)])
        self.table.set_rows([(name, str(value)) for name, value in facts])
        layout.addWidget(self.table)
        buttons = QHBoxLayout()
        self.check_button = _button(
            translate('app_window', 'Check for updates'), 'updates_check_button', self.check_now)
        self.install_button = _button(
            translate('app_window', 'Download and update'), 'updates_install_button',
            lambda: self._controller.start_update(), primary=True)
        for button in (self.check_button, self.install_button):
            buttons.addWidget(button)
        buttons.addStretch(1)
        layout.addLayout(buttons)

        self.message = Message(None, '', variant='info', rich=True)
        layout.addWidget(self.message)
        self.decline_button = _button(
            translate('app_window', 'Cancel'), 'updates_decline_button',
            lambda: self._controller.decline())
        self.confirm_button = _button(
            translate('app_window', 'Update'), 'updates_confirm_button',
            lambda: self._controller.confirm(), primary=True)
        # the key that opened the question, still held down, does not answer it
        self.confirm_button.installEventFilter(self)
        self.stop_button = _button(
            translate('app_window', 'Cancel the update'), 'updates_stop_button',
            lambda: self._controller.cancel())
        for button in (self.decline_button, self.confirm_button, self.stop_button):
            self.message.add_action(button)

        self.row = DownloadRow({
            'waiting': translate('app_window', 'Connecting…'),
            'downloaded': translate('app_window', 'Downloaded'),
            'checking': translate('app_window', 'Checking the file…'),
            'failed': translate('app_window', 'Not updated'),
            'cancel': translate('app_window', 'Cancel'),
            'retry': translate('app_window', 'Retry')}, color='primary', percent_position='center')
        self.row.setObjectName('updates_download_row')
        self.row.cancelRequested.connect(lambda: self._controller.cancel())
        self.row.retryRequested.connect(lambda: self._controller.retry())
        layout.addWidget(self.row)
        self.steps = update_steps.UpdateSteps(self)
        layout.addWidget(self.steps)
        self.set_controller(None, '')

    def set_controller(self, controller, reason):
        if self._controller is not None:
            try:
                self._controller.stateChanged.disconnect(self.refresh)
            except (RuntimeError, TypeError):
                pass
        self._controller, self._reason = controller, reason
        if controller is not None:
            controller.stateChanged.connect(self.refresh)
        self.refresh()

    def can_check(self):
        """Whether 「檢查更新」 is on: there is a controller, and no check or update is under way."""
        controller = self._controller
        if controller is None:
            return False
        state = controller.state
        return state not in update_ui.UNDER_WAY and state != update_ui.CHECKING and not controller.stopping

    def check_now(self):
        """Start the check 「檢查更新」 starts, unless the button is off (a check is running or an
        update is under way, and then the page only shows it). The About page's button calls this
        too (#244), so there is one check and one rule for when it may start."""
        if self.can_check():
            self._controller.check(manual=True)

    # -- keyboard -----------------------------------------------------------------------------

    def eventFilter(self, obj, event):
        return (obj is self.confirm_button and event.type() == QEvent.KeyPress
                and event.isAutoRepeat() and event.key() in (*ENTER_KEYS, Qt.Key_Space))

    def keyPressEvent(self, event):
        if event.key() in ENTER_KEYS:
            event.accept()              # not the window's OK, which would close it
        else:
            super().keyPressEvent(event)

    def leave_question(self):
        """Esc on this page; whether there was a question to leave."""
        asking = self._state == update_ui.ASKING
        if asking:
            self._controller.decline()
        return asking

    def _main_widget(self):
        """What Enter should press in the state shown, or this block when it is nothing."""
        button = {update_ui.ASKING: self.confirm_button, update_ui.AVAILABLE: self.install_button,
                  update_ui.CANCELLED: self.install_button, update_ui.FAILED: self.row.retry_button,
                  update_ui.IDLE: self.check_button}.get(self._state, self)
        return button if button.isEnabled() else self

    def focus_main(self):
        self._main_widget().setFocus(Qt.OtherFocusReason)

    # -- showing ------------------------------------------------------------------------------

    def _say(self, variant, text, header=None):
        """The message, without a line of it when it says this already (a progress report comes
        ten times a second)."""
        if (variant, text, header) != self._said:
            self._said = (variant, text, header)
            self.message.set_variant(variant)
            self.message.set_header(header)
            self.message.setText(text)
            self.message.setVisible(bool(text))
            plain = ' '.join(filter(None, (
                header, QTextDocumentFragment.fromHtml(text).toPlainText())))
            self.message.setAccessibleName(plain)
            self.setAccessibleName(plain)               # read when the focus rests here
            self.confirm_button.setAccessibleDescription(plain)

    def refresh(self):
        """Show the controller's state."""
        controller = self._controller
        state = controller.state if controller is not None else None
        focus = QApplication.focusWidget()
        follow = state != self._state and focus is not None and (
            focus is self or self.isAncestorOf(focus))
        self._state = state
        self._show_message(controller, state)
        self._show_row(controller, state)
        self._show_steps(controller, state)
        self.check_button.setEnabled(self.can_check())
        self.install_button.setVisible(state in (update_ui.AVAILABLE, update_ui.CANCELLED))
        self.install_button.setEnabled(controller is not None and not controller.stopping)
        for button in (self.decline_button, self.confirm_button):
            button.setVisible(state == update_ui.ASKING)
        self.stop_button.setVisible(state in (update_ui.VERIFYING_FILE, update_ui.WAITING))
        self.message.actions_widget.setVisible(state in (
            update_ui.ASKING, update_ui.VERIFYING_FILE, update_ui.WAITING))
        if follow:
            self.focus_main()           # the button that had the focus may just have gone

    def _show_message(self, controller, state):
        if controller is None:
            text = tr(NO_UPDATER)
            self._say('warning', html.escape(translate('app_window', '{text} ({reason})').format(
                text=text, reason=self._reason) if self._reason else text))
        elif state == update_ui.CHECKING:
            self._say('info', translate('app_window', 'Checking for updates…'))
        elif state == update_ui.AVAILABLE:
            update = controller.last_check[1]
            self._say('info', self._with_notes(html.escape(translate(
                'app_window', 'Version {version} is available (installed: {installed}).').format(
                    version=update.version, installed=controller.updater.installed)), update))
        elif state == update_ui.ASKING:
            update = controller.pending
            self._say('info', self._with_notes(html.escape(translate(
                'app_window', 'The download is {size}. WhisperNib checks it, then closes and opens '
                              'again by itself. Your settings are kept.').format(
                                  size=format_size(update.size))), update),
                      header=translate('app_window', 'Update to {version}?').format(
                          version=update.version))
        elif state == update_ui.DOWNLOADING:
            self._say('info', html.escape(translate(
                'app_window', 'Version {version} is being downloaded. You can go on working, also on '
                              'another page or with this window closed.').format(
                                  version=controller.pending.version)))
        elif state in (update_ui.VERIFYING_FILE, update_ui.INSTALLING):
            self._say('info', html.escape(translate(
                'app_window', 'WhisperNib closes by itself and opens again when the update is done, '
                              'after about half a minute.')),
                header=translate('app_window', 'Updating to {version}').format(
                    version=controller.pending.version))
        elif state == update_ui.WAITING:
            self._say('warning', '<br>'.join(
                [translate('app_window', 'WhisperNib updates itself as soon as:')]
                + ['• ' + html.escape(update_ui.blocker_text(name)) for name in controller.blockers]),
                header=translate('app_window', 'Version {version} is ready').format(
                    version=controller.pending.version))
        elif state == update_ui.FAILED:
            self._say('warning', controller.failure + '<br>' + translate(
                'app_window', 'The installed version stays in use.'),
                header=translate('app_window', 'The update did not succeed'))
        elif state == update_ui.CANCELLED:
            self._say('info', translate(
                'app_window', 'Update cancelled; the installed version stays in use.'))
        else:
            self._show_last_check(controller.last_check)

    def _show_last_check(self, found):
        if found is None:
            self._say('info', '')
        elif found[0] == 'latest':
            self._say('positive', html.escape(translate(
                'app_window', 'The installed version {version} is the latest.').format(
                    version=found[1])))
        elif found[0] == 'told':            # the reason why nothing was checked (#401)
            self._say('warning', html.escape(found[1]))
        else:
            self._say('warning', html.escape(translate(
                'app_window', 'Checking for updates failed: {error}').format(error=found[1])))

    @staticmethod
    def _with_notes(text, update):
        if not update.html_url:
            return text
        return '{text}<br><a href="{url}">{label}</a>'.format(
            text=text, url=html.escape(update.html_url, quote=True), label=html.escape(translate(
                'app_window', 'What is new in {version}').format(version=update.version)))

    def _show_row(self, controller, state):
        row = self.row
        row.setVisible(state in (update_ui.DOWNLOADING, update_ui.FAILED))
        if state == update_ui.DOWNLOADING:
            if row.state not in ('waiting', 'running'):
                row.set_waiting()
            if controller.progress[0]:
                row.set_bytes(*controller.progress)
        elif state == update_ui.FAILED:
            if row.state != 'failed':
                row.set_waiting()       # also right when the page was built after the download
                row.set_bytes(*controller.progress)
                row.set_failed()
        elif row.state != 'cancelled':
            row.set_cancelled()         # nothing of this download is left for the next one

    def _show_steps(self, controller, state):
        installing = state == update_ui.INSTALLING
        if installing or state == update_ui.VERIFYING_FILE:
            self.steps.setAccessibleName(self.steps.set_step(
                update_steps.step_of(controller.step, installing), controller.programs))
            self.steps.setVisible(True)
        else:
            self.steps.setVisible(False)
