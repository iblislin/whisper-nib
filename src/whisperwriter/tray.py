# Copyright 2026 Iblis Lin <iblis@apache.org>
# SPDX-License-Identifier: Apache-2.0
"""
The system tray icon and its context menu.

Written clean-room in rc.5 from a description of the behaviour (the rc.5 item 15 spec), not
from the code it replaces in main.py. `Tray` owns one QSystemTrayIcon whose picture follows the
recording state, a click that opens the window, and a menu of callbacks supplied by the
application. Every menu item has a Phosphor icon (`icons.menu_icon`) but the last, a line with the
program's name and version that cannot be chosen (#362); the menu is a plain QMenu,
so the application's theme styles it like every other menu. The idle picture is the app logo
(the 0.3.0 icon, #124); the recording and transcribing pictures are drawn by `tray_icon` (white
line art on a solid rounded square, #77).
"""
import logging
import os
import re

from PySide6.QtGui import QAction, QIcon
from PySide6.QtWidgets import QMenu, QSystemTrayIcon
from PySide6.QtCore import QObject

from whisperwriter import app_paths
from whisperwriter import gui_thread
from whisperwriter import icons
from whisperwriter import tray_icon
from whisperwriter import win_tray_select
from whisperwriter.i18n import QT_TRANSLATE_NOOP, translate
from whisperwriter.ui.widgets.left_click_menu import left_click_only

# English source texts (context 'main', where they were before the tray moved out of it).
OPEN_LOGS_LABEL = QT_TRANSLATE_NOOP('main', 'Open log folder')
SETTINGS_LABEL = QT_TRANSLATE_NOOP('main', 'Settings')
EXIT_LABEL = QT_TRANSLATE_NOOP('main', 'Exit')
CORRECT_LABEL = QT_TRANSLATE_NOOP('main', 'Correct recent dictation')
TRANSCRIPTS_LABEL = QT_TRANSLATE_NOOP('main', 'Transcripts')
STOP_RECORDING_LABEL = QT_TRANSLATE_NOOP('main', "Stop recording the window's sound")
RECORDING_LINE = QT_TRANSLATE_NOOP('main', 'Recording the sound of {name}')
RECORDING_NAME_MAX = 30         # characters: Windows cuts a tooltip off after 127
# The tooltip's state words (the status names ResultThread emits).
TRAY_STATES = {
    'idle': QT_TRANSLATE_NOOP('main', 'idle'),
    'recording': QT_TRANSLATE_NOOP('main', 'recording'),
    'transcribing': QT_TRANSLATE_NOOP('main', 'transcribing'),
    'error': QT_TRANSLATE_NOOP('main', 'error'),
    # The first engine of the run is still being built (#50); the picture is the idle logo.
    'loading': QT_TRANSLATE_NOOP('main', 'loading the model…'),
}
# Statuses that have a tooltip word of their own; any other status reads as idle.
TOOLTIP_STATUSES = ('recording', 'transcribing', 'error', 'loading')
MESSAGE_MS = 10000
_log = logging.getLogger(__name__)


def tr(text):
    return translate('main', text)


PRODUCT_NAME = 'WhisperNib'     # the product's name is not translated


def message_tooltip(text):
    """'WhisperNib — <text>' for a text that is already in the interface language. The one place
    that builds a tooltip, so a tray tooltip never names the product differently from another."""
    return f'{PRODUCT_NAME} — {text}'


def tray_tooltip(state):
    """'WhisperNib — <state>' with the state word in the interface language."""
    return message_tooltip(tr(TRAY_STATES.get(state, state)))


def loading_tooltip(stage_text):
    """'WhisperNib — <stage text>' for a stage the text of which is already translated."""
    return message_tooltip(stage_text)


def version_text():
    """'WhisperNib 0.4.1', the version as 「關於」 has it but without the tag's 'v'; the name alone
    when nothing knows the version."""
    try:
        from whisperwriter import app_info
        version = app_info.current_build().get('version') or ''
    except Exception:   # noqa: BLE001 - a missing build-info or git must not cost the tray
        version = ''
    return f'{PRODUCT_NAME} {re.sub(r"^(win-)?v(?=[0-9])", "", version)}'.strip()


def _asset(name):
    return os.path.join(app_paths.bundle_dir(), 'assets', name)


def logo_icon():
    """The app logo: the .ico, which carries artwork per size, else the 256 px PNG. The idle
    picture, exactly as 0.3.0 showed it (#124: the 0.3.1-rc.1 solid square of #77 is for the two
    active states only)."""
    ico = QIcon(_asset('whispernib-logo.ico'))
    if ico.availableSizes():
        return ico
    return QIcon(_asset('whispernib-logo.png'))


class Tray(QObject):
    """The tray icon, its menu and its status pictures.

    Callbacks take no arguments. `add_update_actions(menu)`, if given, appends the update
    controller's items to the menu. `log_dir_text` is shown as the log item's tooltip.
    `on_transcripts`, if given, adds the 「逐字稿」 item after the correction item (#14).

    The tooltip is the status line plus, when `set_extra_line` gave one, a second line (the
    transcript progress). Every setter below goes through `_apply_tooltip`, so a status change
    never drops that line. While a window's sound is recorded (#376, `set_recording`) there is one more line,
    and, with `on_stop_recording`, an item that stops it.
    """

    def __init__(self, app, *, on_open_window, on_correct, on_open_logs, on_exit,
                 add_update_actions=None, log_dir_text='', on_transcripts=None, on_stop_recording=None):
        super().__init__(app)
        self._on_open_window = on_open_window
        self._tooltip = ''
        self._extra_line = None
        self._recording_line = None
        self.icons = {'idle': logo_icon()}
        self.icons.update({state: tray_icon.make_icon(state) for state in tray_icon.ACTIVE_STATES})
        self.icon = QSystemTrayIcon(self.icons['idle'], app)
        self._apply_tooltip(tray_tooltip('idle'))
        self.icon.activated.connect(self._activated)
        self._on_message_click = None       # what a click on the last message does
        self.icon.messageClicked.connect(self._message_clicked)

        self.menu = left_click_only(QMenu())
        self._add_item(SETTINGS_LABEL, 'gear-six', on_open_window, app)
        self._add_item(CORRECT_LABEL, 'pencil-simple', on_correct, app)
        if on_transcripts is not None:
            self._add_item(TRANSCRIPTS_LABEL, 'subtitles', on_transcripts, app)
        self.stop_recording = None
        if on_stop_recording is not None:
            self.stop_recording = self._add_item(STOP_RECORDING_LABEL, 'record', on_stop_recording, app)
            self.stop_recording.setVisible(False)
        logs = self._add_item(OPEN_LOGS_LABEL, 'folder-open', on_open_logs, app)
        if log_dir_text:
            logs.setToolTip(log_dir_text)
        if add_update_actions is not None:
            add_update_actions(self.menu)
        self._add_item(EXIT_LABEL, 'power', on_exit, app)
        # #362: the menu opens upwards with its lower edge at the pointer, on Windows, so its last item
        # is what a second click of a hand that moved a little meets. This line does nothing.
        self.version_line = QAction(version_text(), self.menu)
        self.version_line.setEnabled(False)
        self.menu.addAction(self.version_line)
        self.icon.setContextMenu(self.menu)

    def _add_item(self, label, icon_name, callback, parent):
        action = QAction(icons.menu_icon(icon_name, self.menu), tr(label), parent)
        action.triggered.connect(lambda checked=False: callback())
        self.menu.addAction(action)
        return action

    def _activated(self, reason):
        # A single left click opens the window (rc.5); a double click arrives after a Trigger
        # and opening an open window just brings it to the front.
        # #191: every activation is logged, so a click that "did nothing" leaves evidence of
        # whether it reached us at all.
        _log.info('tray: activated (%s)', getattr(reason, 'name', reason))
        if reason in (QSystemTrayIcon.Trigger, QSystemTrayIcon.DoubleClick):
            self._on_open_window()

    def show(self):
        self.icon.show()
        # #191, Windows only: after show(), because Qt creates the icon's message window then.
        if getattr(self, 'click_guard', None) is None:
            self.click_guard = win_tray_select.install()

    def set_status(self, status):
        """Picture and tooltip for a status. Only recording and transcribing have a picture of
        their own (loading and error show the idle picture); an unknown status reads as idle."""
        gui_thread.assert_gui_thread('Tray.set_status')
        self.icon.setIcon(self.icons.get(status, self.icons['idle']))
        self._apply_tooltip(tray_tooltip(status if status in TOOLTIP_STATUSES else 'idle'))

    def set_loading_stage(self, text):
        """While the first engine loads: the stage it is in (load_progress.stage_text) in the
        tooltip, 'WhisperNib — <text>' (#51). The picture stays the idle logo."""
        self._apply_tooltip(loading_tooltip(text))

    def set_tooltip(self, text):
        gui_thread.assert_gui_thread('Tray.set_tooltip')
        self._apply_tooltip(text)

    def set_extra_line(self, text):
        """One more line under the status tooltip (the transcript progress, #14); None or ''
        takes it away. Status changes keep it."""
        gui_thread.assert_gui_thread('Tray.set_extra_line')
        text = text or None
        if text == self._extra_line:
            return
        self._extra_line = text
        self._apply_tooltip(self._tooltip)

    def set_recording(self, name):
        """The program whose sound is being recorded (#376), or None. No time: the tooltip would have to
        be handed to the system every second."""
        gui_thread.assert_gui_thread('Tray.set_recording')
        if name is not None and len(name) > RECORDING_NAME_MAX:
            name = name[:RECORDING_NAME_MAX - 1].rstrip() + '…'
        line = None if name is None else tr(RECORDING_LINE).format(name=name)
        if line == self._recording_line:
            return
        self._recording_line = line
        if self.stop_recording is not None:
            self.stop_recording.setVisible(line is not None)
        self._apply_tooltip(self._tooltip)

    def _apply_tooltip(self, status_text):
        self._tooltip = status_text
        self.icon.setToolTip('\n'.join(
            line for line in (status_text, self._recording_line, self._extra_line) if line))

    def _message_clicked(self):
        if self._on_message_click is not None:
            self._on_message_click()

    def show_message(self, title, message, on_click=None):
        """A notification; `on_click()` is called when it is clicked while it is the newest one
        (Qt does not say which one was). False when this desktop shows none."""
        gui_thread.assert_gui_thread('Tray.show_message')
        self._on_message_click = on_click
        if not QSystemTrayIcon.supportsMessages():
            return False
        self.icon.showMessage(title, message, QSystemTrayIcon.Information, MESSAGE_MS)
        return True
