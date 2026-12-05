# Copyright 2026 Iblis Lin <iblis@apache.org>
# SPDX-License-Identifier: Apache-2.0
"""
The one WhisperWriter window (rc.4 wave E): the settings window with

- a status header on top: a dot, 「正在監聽：<keys>」 with the activation keys as keycaps, and a
  「暫停」/「繼續」 button (the key listener runs from launch; there is no Start any more);
- two more sections after the settings: 「關於」 (version facts, update check, licence) and
  「診斷」 (where settings got their values, the allow-listed environment, paths, runtime).

main.py owns the behaviour behind it (pausing activations, the updater, the log folder,
runtime facts) and hands it in with the set_* methods; the window only shows it.
"""
from PySide6.QtCore import QSize, Qt, QUrl, Signal
from PySide6.QtGui import QColor, QDesktopServices, QPainter
from PySide6.QtWidgets import (
    QApplication, QFrame, QGridLayout, QHBoxLayout, QLabel, QPushButton, QScrollArea,
    QSizePolicy, QVBoxLayout, QWidget,
)

import app_info
import diagnostics
import icons
from i18n import QT_TRANSLATE_NOOP, translate
from key_capture import chord_labels
from semantic_qt import Message
from semantic_qt.stylesheet import ROLE
from ui import theme
from ui.settings_window import SettingsWindow
from utils import ConfigManager

# English source texts (context 'app_window'); shown through tr().
WINDOW_TITLE = 'WhisperWriter'
ABOUT_TAB = QT_TRANSLATE_NOOP('app_window', 'About')
DIAGNOSTICS_TAB = QT_TRANSLATE_NOOP('app_window', 'Diagnostics')
LISTENING = QT_TRANSLATE_NOOP('app_window', 'Listening')
PAUSED = QT_TRANSLATE_NOOP('app_window', 'Paused')
PAUSE = QT_TRANSLATE_NOOP('app_window', 'Pause')
RESUME = QT_TRANSLATE_NOOP('app_window', 'Resume')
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


# -- the status header -----------------------------------------------------------------------

class StatusDot(QWidget):
    """Fomantic's `ui empty circular label` (label.css, @emptyCircleSize .5em): green while
    listening, grey while paused. Painted, not a ● glyph (ui-design.md: no glyph icons)."""

    def __init__(self, parent=None):
        super().__init__(parent)
        self.active = True
        size = theme.px(theme.EMPTY_CIRCLE_EM, _base(self))
        self.setFixedSize(size, size)

    def set_active(self, active):
        self.active = bool(active)
        self.update()

    def paintEvent(self, _event):
        painter = QPainter(self)
        painter.setRenderHint(QPainter.Antialiasing)
        painter.setPen(Qt.NoPen)
        painter.setBrush(QColor(theme.GREEN if self.active else theme.GREY))
        painter.drawEllipse(self.rect())
        painter.end()


class StatusHeader(QWidget):
    pauseToggled = Signal(bool)

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setObjectName('status_header')
        self._paused = False
        base = _base(self)
        row = QHBoxLayout(self)
        row.setContentsMargins(0, 0, 0, theme.px(theme.FIELD_MARGIN_EM * 0.5, base))
        row.setSpacing(theme.px(theme.LABEL_ICON_GAP_EM, base))
        self.dot = StatusDot()
        row.addWidget(self.dot, 0, Qt.AlignVCenter)
        self.state = _label(tr(LISTENING), 'field-label')
        self.state.setWordWrap(False)
        self.state.setObjectName('status_header_text')
        row.addWidget(self.state, 0, Qt.AlignVCenter)
        self.keys = QWidget()
        self.keys_layout = QHBoxLayout(self.keys)
        self.keys_layout.setContentsMargins(0, 0, 0, 0)
        self.keys_layout.setSpacing(theme.px(theme.KEYCAP_GAP_EM, base))
        row.addWidget(self.keys, 0, Qt.AlignVCenter)
        row.addStretch(1)
        self.button = QPushButton(tr(PAUSE))
        self.button.setObjectName('status_pause_button')
        icon_px = theme.px(1.0, base)
        self.button.setIconSize(QSize(icon_px, icon_px))
        self.button.clicked.connect(self._clicked)
        row.addWidget(self.button, 0, Qt.AlignVCenter)
        self._show()

    def set_hotkeys(self, activation_key):
        """The activation keys (comma-separated alternatives) as keycaps joined by +."""
        while self.keys_layout.count():
            widget = self.keys_layout.takeAt(0).widget()
            if widget is not None:
                widget.setParent(None)
                widget.deleteLater()
        chords = [c.strip() for c in (activation_key or '').split(',') if c.strip()]
        for n, chord in enumerate(chords):
            if n:
                self.keys_layout.addWidget(_label(translate('app_window', 'or'), 'key-plus'))
            for m, key in enumerate(chord_labels(chord)):
                if m:
                    self.keys_layout.addWidget(_label('+', 'key-plus'))
                cap = _label(key, 'key')
                cap.setWordWrap(False)
                # a keycap never shrinks below its text (they were clipped in a 150 % grab)
                cap.setSizePolicy(QSizePolicy.Fixed, QSizePolicy.Fixed)
                self.keys_layout.addWidget(cap)

    def state_text(self):
        return self.state.text().rstrip('：:')

    def is_paused(self):
        return self._paused

    def set_paused(self, paused):
        self._paused = bool(paused)
        self._show()

    def _clicked(self):
        self.set_paused(not self._paused)
        self.pauseToggled.emit(self._paused)

    def _show(self):
        self.dot.set_active(not self._paused)
        # 「● 正在監聽：<keys>」 (the dot is the painted StatusDot)
        self.state.setText(translate('app_window', '{state}:').format(
            state=tr(PAUSED if self._paused else LISTENING)))
        self.state.setToolTip(
            translate('app_window', 'The hotkeys do not start a recording for now; press '
                                    '"Resume" to go on.') if self._paused
            else translate('app_window', 'Press the recording hotkey to start dictating.'))
        self.button.setText(tr(RESUME if self._paused else PAUSE))
        size = self.button.iconSize().width()
        self.button.setIcon(icons.icon('play' if self._paused else 'pause', size, theme.BUTTON_TEXT))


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


# -- the window --------------------------------------------------------------------------------

class AppWindow(SettingsWindow):
    pauseToggled = Signal(bool)

    def __init__(self, environment=None):
        super().__init__(environment)
        self.setWindowTitle(WINDOW_TITLE)
        self.header = StatusHeader()
        self.header.set_hotkeys(ConfigManager.get_config_value('recording_options', 'activation_key'))
        self.header.pauseToggled.connect(self.pauseToggled)
        self.main_layout.insertWidget(0, self.header)

        self.about_page = AboutPage(app_info.current_facts(ConfigManager.get_config_section()))
        self.about_index = self.tabs.addTab(_scrolling(self.about_page), tr(ABOUT_TAB))
        self.diagnostics_page = DiagnosticsPage()
        self.diagnostics_index = self.tabs.addTab(_scrolling(self.diagnostics_page, sideways=True),
                                                 tr(DIAGNOSTICS_TAB))
        self.tabs.currentChanged.connect(self._tab_changed)
        # again, now that the header and the two extra tab titles need room too
        self.fit_to_screen()

    def set_paused(self, paused):
        """Show the pause state main.py has (no signal: the change came from there)."""
        self.header.set_paused(paused)

    def show_activation_keys(self):
        """The header shows the activation keys now in force (an Apply changed them live)."""
        self.header.set_hotkeys(
            ConfigManager.get_config_value('recording_options', 'activation_key'))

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
