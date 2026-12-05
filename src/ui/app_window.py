# Copyright 2026 Iblis Lin <iblis@apache.org>
# SPDX-License-Identifier: Apache-2.0
"""
The one WhisperWriter window (rc.4 wave E): the settings window with

- a column of tabs at the left (rc.5 items 16 and 21): a status group first (「狀態」: the
  listening key, backend and model, GPU or CPU, live memory, the last transcription), then a
  「設定」 header over the settings tabs;
- two more sections after the settings: 「關於」 (version facts, update check, licence) and
  「診斷」 (where settings got their values, the allow-listed environment, paths, runtime).
  The key listener runs from launch: there is no Start and no pause.

main.py owns the behaviour behind it (the updater, the log folder,
runtime facts) and hands it in with the set_* methods; the window only shows it.
"""
from PySide6.QtCore import Qt, QUrl, Signal
from PySide6.QtGui import QDesktopServices
from PySide6.QtWidgets import (
    QApplication, QFrame, QGridLayout, QHBoxLayout, QLabel, QPushButton, QScrollArea,
    QVBoxLayout, QWidget,
)

import app_info
import diagnostics
from i18n import QT_TRANSLATE_NOOP, translate
from semantic_qt import Message
from semantic_qt.stylesheet import ROLE
from ui import theme
from ui.settings_window import SettingsWindow, tab_icon
from ui.correction_panel import CorrectionPanel, CorrectionState
from ui.status_page import StatusPage, TITLE as STATUS_TITLE
from utils import ConfigManager

# English source texts (context 'app_window'); shown through tr().
WINDOW_TITLE = 'WhisperWriter'
ABOUT_TAB = QT_TRANSLATE_NOOP('app_window', 'About')
DIAGNOSTICS_TAB = QT_TRANSLATE_NOOP('app_window', 'Diagnostics')
SETTINGS_HEADER = QT_TRANSLATE_NOOP('app_window', 'Settings')
CORRECTION_TAB = QT_TRANSLATE_NOOP('app_window', 'Correction')
NO_UPDATER = QT_TRANSLATE_NOOP(
    'app_window', 'This version has no updater (running from source, or not the Windows installer)')


def tr(text):
    """One of this module's source texts in the interface language."""
    return translate('app_window', text)


def _base(widget):
    return max(1, widget.fontInfo().pixelSize())


def _label(text, role=None, selectable=False):
    label = QLabel(text)
    label.setTextFormat(Qt.PlainText)
    label.setWordWrap(True)
    if role:
        label.setProperty(ROLE, role)
    if selectable:
        label.setTextInteractionFlags(Qt.TextSelectableByMouse)
    return label


def _scrolling(page, sideways=False):
    scroll = QScrollArea()
    scroll.setWidgetResizable(True)
    scroll.setFrameShape(QFrame.NoFrame)
    scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarAsNeeded if sideways else Qt.ScrollBarAlwaysOff)
    scroll.setWidget(page)
    return scroll


def _open_file(path):
    return QDesktopServices.openUrl(QUrl.fromLocalFile(path))


# -- 「關於」 -----------------------------------------------------------------------------------

class AboutPage(QWidget):
    def __init__(self, facts, parent=None):
        super().__init__(parent)
        base = _base(self)
        self.facts = list(facts)
        self._check = None
        layout = QVBoxLayout(self)
        layout.setSpacing(theme.px(theme.FIELD_MARGIN_EM, base))

        layout.addWidget(_label(app_info.TITLE, 'field-label'))
        grid = QGridLayout()
        grid.setHorizontalSpacing(theme.px(theme.FIELD_MARGIN_EM, base))
        for row, (name, value) in enumerate(self.facts):
            grid.addWidget(_label(name, 'count'), row, 0, Qt.AlignTop)
            grid.addWidget(_label(str(value), selectable=True), row, 1)
        grid.setColumnStretch(1, 1)
        layout.addLayout(grid)

        buttons = QHBoxLayout()
        copy = QPushButton(translate('app_window', 'Copy version info'))
        copy.setObjectName('about_copy_button')
        copy.clicked.connect(self.copy)
        buttons.addWidget(copy)
        self.check_button = QPushButton(translate('app_window', 'Check for updates'))
        self.check_button.setObjectName('about_check_updates_button')
        self.check_button.clicked.connect(self._check_clicked)
        buttons.addWidget(self.check_button)
        buttons.addStretch(1)
        layout.addLayout(buttons)
        self.set_update_check(None, '')

        licence = Message(translate('app_window', 'Licence'), app_info.licence_notice())
        licence.content.setTextFormat(Qt.PlainText)
        for kind, text in (('gpl', translate('app_window', 'GPL-3.0 full text')),
                           ('apache', translate('app_window', 'Apache-2.0 full text')),
                           ('notices', translate('app_window', 'Third-party licences'))):
            button = QPushButton(text)
            button.setObjectName(f'about_licence_{kind}_button')
            path = app_info.licence_path(kind)
            if path:
                button.setToolTip(path)
                button.clicked.connect(lambda _c=False, p=path: _open_file(p))
            else:
                button.setEnabled(False)
                button.setToolTip(translate(
                    'app_window', 'Only the Windows installer ships this file; when running '
                                  'from source, see LICENSING.md.'))
            licence.add_action(button)
        layout.addWidget(licence)
        layout.addStretch(1)

    def text(self):
        return app_info.facts_text(self.facts)

    def copy(self):
        QApplication.clipboard().setText(self.text())

    def set_update_check(self, check, reason):
        self._check = check
        self.check_button.setEnabled(check is not None)
        if check is None:
            self.check_button.setToolTip(
                translate('app_window', '{text} ({reason})').format(text=tr(NO_UPDATER),
                                                                    reason=reason)
                if reason else tr(NO_UPDATER))
        else:
            self.check_button.setToolTip(translate(
                'app_window', 'Check for a new version now; the result is shown as a tray '
                              'notification.'))

    def _check_clicked(self):
        if self._check is not None:
            self._check()


# -- 「診斷」 -----------------------------------------------------------------------------------

class DiagnosticsPage(QWidget):
    def __init__(self, parent=None):
        super().__init__(parent)
        base = _base(self)
        self._runtime = lambda: {}
        self._open_logs = None
        self.sections = []
        layout = QVBoxLayout(self)
        layout.setSpacing(theme.px(theme.FIELD_MARGIN_EM, base))
        intro = _label(translate(
            'app_window', 'Attach this information when reporting a problem. Secrets such as '
                          'the API key only show whether they are set and their length, never '
                          'their content; only the environment variables the program reads are '
                          'listed.'), 'count')
        layout.addWidget(intro)
        buttons = QHBoxLayout()
        copy = QPushButton(translate('app_window', 'Copy diagnostics'))
        copy.setObjectName('diagnostics_copy_button')
        copy.clicked.connect(self.copy)
        buttons.addWidget(copy)
        logs = QPushButton(translate('app_window', 'Open log folder'))
        logs.setObjectName('diagnostics_open_logs_button')
        logs.clicked.connect(self._logs_clicked)
        buttons.addWidget(logs)
        buttons.addStretch(1)
        layout.addLayout(buttons)
        self.body = QWidget()
        self.body_layout = QVBoxLayout(self.body)
        self.body_layout.setContentsMargins(0, 0, 0, 0)
        self.body_layout.setSpacing(theme.px(theme.FIELD_MARGIN_EM, base))
        layout.addWidget(self.body)
        layout.addStretch(1)

    def set_runtime_provider(self, provider):
        self._runtime = provider

    def set_log_folder_opener(self, opener):
        self._open_logs = opener

    def refresh(self):
        self.sections = diagnostics.collect_current(ConfigManager.get_config_section(),
                                                    self._runtime() or {})
        while self.body_layout.count():
            widget = self.body_layout.takeAt(0).widget()
            if widget is not None:
                widget.setParent(None)
                widget.deleteLater()
        base = _base(self)
        for title, rows in self.sections:
            block = QWidget()
            block_layout = QVBoxLayout(block)
            block_layout.setContentsMargins(0, 0, 0, 0)
            block_layout.addWidget(_label(diagnostics.section_title(title), 'field-label'))
            grid = QGridLayout()
            grid.setHorizontalSpacing(theme.px(theme.FIELD_MARGIN_EM, base))
            for r, row in enumerate(rows):
                grid.addWidget(_label(row[0], 'count'), r, 0, Qt.AlignTop)
                # One line per value: a word-wrapped QLabel's height-for-width is not honoured
                # inside a QScrollArea (the rows overlapped in the offscreen grab), and long
                # paths have no spaces anyway; the tab scrolls sideways instead.
                value = _label(str(row[1]), selectable=True)
                value.setWordWrap(False)
                grid.addWidget(value, r, 1, Qt.AlignTop)
                if len(row) == 3:
                    source = _label(row[2], 'count')
                    source.setWordWrap(False)
                    grid.addWidget(source, r, 2, Qt.AlignTop)
            grid.setColumnStretch(1, 1)
            block_layout.addLayout(grid)
            self.body_layout.addWidget(block)

    def text(self):
        if not self.sections:
            self.refresh()
        return diagnostics.as_text(self.sections)

    def copy(self):
        self.refresh()
        QApplication.clipboard().setText(self.text())

    def _logs_clicked(self):
        if self._open_logs is not None:
            self._open_logs()
        else:
            import app_paths
            import os
            path = app_paths.log_dir()
            os.makedirs(path, exist_ok=True)
            _open_file(path)


# -- 「修正」 -----------------------------------------------------------------------------------

class CorrectionPage(QWidget):
    """The correction view as a page of the window (rc.5 item 5): the same CorrectionPanel the
    floating popup holds, over the same CorrectionState, plus a button that opens the popup.
    Enter here records the label; only the popup pastes (the text goes into another window)."""
    openPopupRequested = Signal()

    def __init__(self, state, parent=None):
        super().__init__(parent)
        base = _base(self)
        layout = QVBoxLayout(self)
        layout.setSpacing(theme.px(theme.FIELD_MARGIN_EM, base))
        row = QHBoxLayout()
        self.popup_button = QPushButton(translate('app_window', 'Open as a floating window'))
        self.popup_button.setObjectName('correction_open_popup_button')
        self.popup_button.setToolTip(translate(
            'app_window', 'The floating window pastes the corrected text into the window you '
                          'were dictating into; this page only records the label.'))
        self.popup_button.clicked.connect(self.openPopupRequested)
        row.addWidget(self.popup_button)
        row.addStretch(1)
        layout.addLayout(row)
        self.panel = CorrectionPanel(state=state, pastes=False, shortcuts=False)
        layout.addWidget(self.panel)
        layout.addStretch(1)

    def showEvent(self, event):
        super().showEvent(event)
        self.panel.state.reload()       # whatever was dictated since the page was last shown


# -- the window --------------------------------------------------------------------------------

class AppWindow(SettingsWindow):
    # the 「修正」 page's button: main.py opens the floating popup
    correctionPopupRequested = Signal()

    def __init__(self, environment=None):
        super().__init__(environment)
        self.setWindowTitle(WINDOW_TITLE)
        base = _base(self)

        # The status group goes in front of the settings tabs (item 21), a dividing header
        # 「設定」 between the two groups.
        self.status_page = StatusPage()
        self.status_page.set_listening_keys(
            ConfigManager.get_config_value('recording_options', 'activation_key'))
        self.status_index = self.tabs.insertTab(
            0, _scrolling(self.status_page), translate('status_page', STATUS_TITLE),
            tab_icon('gauge', base))
        # 「修正」: the correction view, over a state the floating popup shares (main.py)
        self.correction_state = CorrectionState(self)
        self.correction_page = CorrectionPage(self.correction_state)
        self.correction_page.openPopupRequested.connect(self.correctionPopupRequested)
        self.correction_index = self.tabs.insertTab(
            1, _scrolling(self.correction_page), tr(CORRECTION_TAB), tab_icon('pencil-simple', base))
        self.tabs.insert_header(self.tabs.count() - len(self.tab_categories), tr(SETTINGS_HEADER))

        self.about_page = AboutPage(app_info.current_facts(ConfigManager.get_config_section()))
        self.about_index = self.tabs.addTab(_scrolling(self.about_page), tr(ABOUT_TAB),
                                            tab_icon('info', base))
        self.diagnostics_page = DiagnosticsPage()
        self.diagnostics_index = self.tabs.addTab(
            _scrolling(self.diagnostics_page, sideways=True), tr(DIAGNOSTICS_TAB),
            tab_icon('stethoscope', base))
        self.tabs.currentChanged.connect(self._tab_changed)
        self.tabs.setCurrentIndex(self.status_index)
        # again, now that the column and the extra tab titles need room too
        self.fit_to_screen()

    def show_activation_keys(self):
        """The 「狀態」 page shows the activation keys now in force (an Apply changed them live)."""
        self.status_page.set_listening_keys(
            ConfigManager.get_config_value('recording_options', 'activation_key'))

    def set_status_provider(self, provider):
        """`provider()` -> {'activation_key', 'mode', 'model', 'device', 'last_transcription_s',
        'reloading'}: the cheap facts of the 「狀態」 page, read on the GUI thread."""
        self.status_page.set_facts_provider(provider)

    def set_resource_sampler(self, sampler):
        """The ResourceSampler (ui.status_page) that measures memory off the GUI thread."""
        self.status_page.set_sampler(sampler)

    def set_reloading(self, reloading):
        """「正在重新載入引擎…」 on the 「狀態」 page while the engine is rebuilt."""
        self.status_page.set_reloading(reloading)

    def set_update_check(self, check, reason):
        self.about_page.set_update_check(check, reason)

    def set_runtime_provider(self, provider):
        self.diagnostics_page.set_runtime_provider(provider)

    def set_log_folder_opener(self, opener):
        self.diagnostics_page.set_log_folder_opener(opener)

    def show_section(self, title):
        """Switch to the tab titled `title` (shown text, or one of the source texts above)."""
        for i in range(self.tabs.count()):
            if self.tabs.tabText(i) in (title, tr(title)):
                self.tabs.setCurrentIndex(i)
                return

    def _tab_changed(self, index):
        if index == getattr(self, 'diagnostics_index', None):
            self.diagnostics_page.refresh()
