# Copyright 2026 Iblis Lin <iblis@apache.org>
# SPDX-License-Identifier: Apache-2.0
"""
「相容性」 (Compatibility) at the end of the Misc tab, Windows only (#159; it sat at the top of
Recording options until the maintainer moved it, 2026-12-20): the two ways to run
WhisperNib as administrator, so that the hotkey works while a program run as administrator is in
front (run_as_admin.py has the mechanism and the measurements).

- 「以系統管理員身分執行」: a toggle that sets or clears the current user's RUNASADMIN layer on the
  installed exe at once (no administrator rights needed). It takes effect at the next start, so it
  carries the label 「需要重新啟動」 like a setting; that a restart waits is said by the window's one
  notice (#486), which learns the layer from `layerKnown`.
- 「登入時以最高權限自動啟動（不再詢問）」: a toggle that registers or removes a logon task with
  highest privileges; one UAC prompt per change, run on a worker thread so the window does not
  freeze while the prompt waits. Offered only to an administrator account (greyed with the reason
  otherwise: a standard account's highest privileges are the standard ones). Its risk is written
  on the page under it (#445). In the portable version it cannot be turned on, and says why under it
  (#475); a task that exists can be turned off there.

The layer is kept under the program's full path, so a moved or deleted folder leaves it behind
(#475): a message names the paths of programs that are gone and offers to remove it there. The task
has one name for each user, so its toggle turns it off wherever it points.

The state lives outside the form, so the block is not part of Apply: like the skill buttons (#128)
it is read on a worker thread when the block is shown and after each change, never on the GUI
thread and never at start-up. Until the answer is in, both toggles are disabled. From source (no
installed exe) both are greyed with the reason. Built once; a state change only updates the
toggles (their notes are their tooltips) and the result message (ui-design.md, 'Pages are built
once').
"""
import os
import subprocess
import threading

from fomantic_qt.label import Label
from PySide6.QtCore import Signal
from PySide6.QtWidgets import QHBoxLayout

from whispernib import run_as_admin
from whispernib.i18n import QT_TRANSLATE_NOOP, translate
from whispernib.ui.widgets.buttons import Button
from whispernib.ui.widgets.message import Message
from whispernib.ui.widgets.header import DividingHeader
from whispernib.ui import theme
from whispernib.ui.widgets.toggle import InkColumn, InkRoom, Toggle
from whispernib.ui.widgets.worker_relay import WorkerRelay

CONTEXT = 'run_as_admin_block'
HEADER = QT_TRANSLATE_NOOP('run_as_admin_block', 'Compatibility')
RUN_AS = QT_TRANSLATE_NOOP('run_as_admin_block', 'Run as administrator')
RUN_AS_NOTE = QT_TRANSLATE_NOOP(
    'run_as_admin_block',
    'Lets the hotkey work while a program that runs as administrator is in front. Takes effect at '
    'the next start.\n\n'
    'Every start then shows the Windows UAC prompt. A standard account needs an administrator\'s '
    'password there, and WhisperNib then runs as that administrator, with that account\'s settings. '
    'While WhisperNib runs as administrator, files cannot be dragged from Explorer into it.')
LOGON = QT_TRANSLATE_NOOP('run_as_admin_block', 'Start at logon with highest privileges (no prompt)')
LOGON_NOTE = QT_TRANSLATE_NOOP(
    'run_as_admin_block',
    'Only works for an administrator account. A Task Scheduler task starts WhisperNib as '
    'administrator each time you log on, without the UAC prompt. Turning it on or off asks UAC '
    'once.')
# #445: on the page itself, not a tooltip, so it is read before the switch is turned on
LOGON_RISK = QT_TRANSLATE_NOOP(
    'run_as_admin_block',
    'This switch has a risk: malware on this computer could use it to get administrator rights. '
    'Turn it on only when you need it.')
NOT_ADMIN = QT_TRANSLATE_NOOP(
    'run_as_admin_block',
    'Only for an administrator account; this Windows account is a standard one.')
NOT_INSTALLED = QT_TRANSLATE_NOOP('run_as_admin_block', 'Only for the installed program.')
# #475: the portable folder can be moved or deleted, and the task would go on acting at each logon
NOT_PORTABLE = QT_TRANSLATE_NOOP(
    'run_as_admin_block',
    'Cannot be turned on in the portable version: the logon task would stay behind when the folder '
    'is moved or deleted.')
LEFTOVER = QT_TRANSLATE_NOOP(
    'run_as_admin_block',
    '"Run as administrator" is still set for a WhisperNib that is no longer there:\n{paths}')
LEFTOVER_REMOVE = QT_TRANSLATE_NOOP('run_as_admin_block', 'Remove')
RESTART_BADGE = QT_TRANSLATE_NOOP('settings_window', 'Restart required')    # the settings' own label
FAILED = QT_TRANSLATE_NOOP('run_as_admin_block', 'The setting could not be changed')
DECLINED = QT_TRANSLATE_NOOP('run_as_admin_block', 'Nothing was changed: the UAC prompt was declined.')
TASK_EXIT = QT_TRANSLATE_NOOP('run_as_admin_block', 'Task Scheduler ended with exit code {code}.')


def tr(text):
    return translate(CONTEXT, text)


def read_state(exe, system, winreg=None, run=subprocess.run, environ=None, exists=os.path.isfile):
    """What the block shows (worker thread): the layer, the task, the account, and the layers that
    a program which is gone left behind."""
    return {'layer': run_as_admin.layer_set(exe, winreg),
            'portable': run_as_admin.portable(exe),
            'stale': run_as_admin.stale_layers(exe, winreg, exists),
            'task': run_as_admin.task_exists(run_as_admin.task_name(environ), run),
            'admin': bool(system.is_admin_account())}


def change_task(exe, system, on, environ=None):
    """Create or delete the logon task (worker thread): None when done, else the reason."""
    try:
        code = (run_as_admin.create_task(exe, system, environ) if on
                else run_as_admin.delete_task(system, environ))
    except OSError as error:
        if getattr(error, 'winerror', None) == run_as_admin.ERROR_CANCELLED:
            return tr(DECLINED)
        return str(error)
    return None if code == 0 else tr(TASK_EXIT).format(code=code)


class RunAsAdminBlock(InkRoom):
    """The header, two toggles (their notes are their tooltips), and a message for a failure.

    exe: the installed WhisperNib.exe (None from source: both toggles greyed); system: the Win32
    calls (run_as_admin.default_system()); winreg, run, environ: passed on, for the tests."""
    layerKnown = Signal(bool)       # the RUNASADMIN layer as it is now: read, or just written

    def __init__(self, exe, system, winreg=None, run=subprocess.run, environ=None, parent=None,
                 header=True):
        super().__init__(parent)
        self.setObjectName('run_as_admin_block')
        self.exe, self.system, self.winreg, self.run, self.environ = exe, system, winreg, run, environ
        self.exists = os.path.isfile      # asked for the paths of other layers (#475)
        self.state = None
        self._busy = False
        self._again = False
        self._following = False
        layout = InkColumn(self)
        layout.setContentsMargins(0, 0, 0, 0)
        base = max(1, self.fontInfo().pixelSize())
        layout.setSpacing(theme.px(theme.FIELD_MARGIN_EM, base))
        if header:      # the settings window omits it: the section's own header is above (#184)
            layout.addWidget(DividingHeader(tr(HEADER)))
        self.layer_toggle = self._row(layout, 'run_as_admin_toggle', RUN_AS, RUN_AS_NOTE,
                                      badge=translate('settings_window', RESTART_BADGE))
        self.leftover_message = Message(None, '', variant='warning')
        self.leftover_message.setObjectName('run_as_admin_leftover')
        self.leftover_button = self.leftover_message.add_action(Button(tr(LEFTOVER_REMOVE), 'red'))
        self.leftover_button.clicked.connect(self._remove_leftover)
        layout.addWidget(self.leftover_message)
        self.leftover_message.hide()
        self.task_toggle = self._row(layout, 'run_as_admin_logon_toggle', LOGON, LOGON_NOTE)
        self.portable_message = Message(None, tr(NOT_PORTABLE))
        self.portable_message.setObjectName('run_as_admin_logon_portable')
        layout.addWidget(self.portable_message)
        self.portable_message.hide()
        self.risk_message = Message(None, tr(LOGON_RISK), variant='warning')
        self.risk_message.setObjectName('run_as_admin_logon_risk')
        layout.addWidget(self.risk_message)
        self.layer_toggle.toggled.connect(self._layer_toggled)
        self.task_toggle.toggled.connect(self._task_toggled)
        self.message = Message(None, '', variant='warning')
        self.message.setObjectName('run_as_admin_message')
        layout.addWidget(self.message)
        self.message.hide()
        self._relay = WorkerRelay()           # no parent; the worker holds it too (rule 3)
        self._relay.ready.connect(self._answered)
        self.apply_state(None)

    def _row(self, layout, name, text, note_text, badge=None):
        row = QHBoxLayout()
        row.setSpacing(0)
        toggle = Toggle(tr(text))
        toggle.setObjectName(name)
        toggle.setToolTip(tr(note_text))     # the note is the tooltip: no label of its own (#210)
        row.addWidget(toggle)
        if badge:       # as form.Field.set_badge places it after a switch
            row.addSpacing(theme.px(theme.LABELS_GAP_EM * 2, max(1, self.fontInfo().pixelSize())))
            label = Label(badge, 'orange', basic=True, size='small')
            label.setObjectName(f'{name}_restart_badge')
            row.addWidget(label)
        row.addStretch(1)
        layout.addLayout(row)
        return toggle

    # state -----------------------------------------------------------------------------------
    def apply_state(self, state):
        """Show `state` (None: not known yet, or from source)."""
        self.state = state
        self._following = True
        try:
            self.layer_toggle.setChecked(bool(state and state['layer']))
            self.task_toggle.setChecked(bool(state and state['task']))
        finally:
            self._following = False
        known = state is not None and not self._busy
        self.layer_toggle.setEnabled(known)
        admin = bool(state and state['admin'])
        portable = bool(state and state.get('portable'))
        task = bool(state and state['task'])
        # a task that exists stays switchable off: in the portable version (#475), and also when the
        # account is no longer an admin
        self.task_toggle.setEnabled(known and (task or (admin and not portable)))
        self.portable_message.setVisible(portable)
        self.risk_message.setVisible(task or not portable)
        stale = state['stale'] if state and 'stale' in state else []
        if stale:       # a place to break a long path after each folder
            paths = '\n'.join(path.replace('\\', '\\\u200b') for path in stale)
            self.leftover_message.setText(tr(LEFTOVER).format(paths=paths))
        self.leftover_message.setVisible(bool(stale))
        self.leftover_button.setEnabled(known)
        if self.exe is None:
            reason = tr(NOT_INSTALLED)
            for toggle, note in ((self.layer_toggle, RUN_AS_NOTE), (self.task_toggle, LOGON_NOTE)):
                toggle.setToolTip(f'{reason}\n\n{tr(note)}')
        elif portable:
            self.task_toggle.setToolTip(f'{tr(NOT_PORTABLE)}\n\n{tr(LOGON_NOTE)}')
        elif state is not None and not admin:
            self.task_toggle.setToolTip(f'{tr(NOT_ADMIN)}\n\n{tr(LOGON_NOTE)}')
        else:
            self.task_toggle.setToolTip(tr(LOGON_NOTE))

    def refresh(self):
        """Read the state again on a worker thread (not from source); not doubled while one runs."""
        if self.exe is None or self.system is None:
            return
        if self._busy:
            self._again = True
            return
        self._busy = True
        threading.Thread(target=self._read_work,
                         args=(self._relay, self.exe, self.system, self.winreg, self.run, self.environ,
                               self.exists),
                         name='run-as-admin-read', daemon=True).start()

    def busy(self):
        return self._busy

    @staticmethod
    def _read_work(relay, exe, system, winreg, run, environ, exists):  # worker: holds no widget
        try:
            result = ('read', read_state(exe, system, winreg, run, environ, exists), None)
        except Exception as error:      # noqa: BLE001 -- shown as "not known"; printed below
            result = ('read', None, error)
        relay.deliver(result)

    @staticmethod
    def _task_work(relay, exe, system, on, environ):             # worker: holds no widget
        relay.deliver(('task', change_task(exe, system, on, environ), None))

    def _answered(self, message):
        kind, value, error = message
        self._busy = False
        if kind == 'read':
            if error is not None:
                print(f'settings: run as administrator: could not read the state: {error}')
            self.apply_state(value)
            if value is not None:
                self.layerKnown.emit(bool(value['layer']))
            if self._again:
                self._again = False
                self.refresh()
            return
        if value is not None:               # the task change failed or was declined
            self.show_message(tr(FAILED), value)
        else:
            self.message.hide()             # an earlier failure is over
        self.refresh()

    # actions ---------------------------------------------------------------------------------
    def _layer_toggled(self, on):
        if self._following or self.exe is None:
            return
        try:
            run_as_admin.set_layer(self.exe, on, self.winreg)
        except OSError as error:
            self.show_message(tr(FAILED), str(error))
        else:
            self.message.hide()         # an earlier failure is over
            self.layerKnown.emit(on)
        self.refresh()

    def _remove_leftover(self):
        try:
            for path in (self.state or {}).get('stale', []):
                run_as_admin.set_layer(path, False, self.winreg)
        except OSError as error:
            self.show_message(tr(FAILED), str(error))
        else:
            self.message.hide()
        self.refresh()

    def _task_toggled(self, on):
        if self._following or self.exe is None or self._busy:
            return
        if on and self.state and self.state.get('portable'):
            return
        self._busy = True
        self.layer_toggle.setEnabled(False)
        self.task_toggle.setEnabled(False)
        threading.Thread(target=self._task_work,
                         args=(self._relay, self.exe, self.system, on, self.environ),
                         name='run-as-admin-task', daemon=True).start()

    def show_message(self, header, text):
        self.message.set_header(header)
        self.message.setText(text)
        self.message.set_variant(None)          # a failure: the grey message
        self.message.show()

    def showEvent(self, event):
        """The Misc page comes into view: read the state again (on a worker thread)."""
        super().showEvent(event)
        self.refresh()
