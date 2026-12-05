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
from key_capture import chord_labels
from semantic_qt import Message
from semantic_qt.stylesheet import ROLE
from ui import theme
from ui.settings_window import SettingsWindow
from utils import ConfigManager

WINDOW_TITLE = 'WhisperWriter'
ABOUT_TAB = '關於'
DIAGNOSTICS_TAB = '診斷'
LISTENING = '正在監聽'
PAUSED = '已暫停'
PAUSE = '暫停'
RESUME = '繼續'
NO_UPDATER = '這個版本沒有更新程式（從原始碼執行，或不是 Windows 安裝版）'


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
        self.state = _label(LISTENING, 'field-label')
        self.state.setWordWrap(False)
        self.state.setObjectName('status_header_text')
        row.addWidget(self.state, 0, Qt.AlignVCenter)
        self.keys = QWidget()
        self.keys_layout = QHBoxLayout(self.keys)
        self.keys_layout.setContentsMargins(0, 0, 0, 0)
        self.keys_layout.setSpacing(theme.px(theme.KEYCAP_GAP_EM, base))
        row.addWidget(self.keys, 0, Qt.AlignVCenter)
        row.addStretch(1)
        self.button = QPushButton(PAUSE)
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
                self.keys_layout.addWidget(_label('或', 'key-plus'))
            for m, key in enumerate(chord_labels(chord)):
                if m:
                    self.keys_layout.addWidget(_label('+', 'key-plus'))
                cap = _label(key, 'key')
                cap.setWordWrap(False)
                # a keycap never shrinks below its text (they were clipped in a 150 % grab)
                cap.setSizePolicy(QSizePolicy.Fixed, QSizePolicy.Fixed)
                self.keys_layout.addWidget(cap)

    def state_text(self):
        return self.state.text().rstrip('：')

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
        self.state.setText((PAUSED if self._paused else LISTENING) + '：')
        self.state.setToolTip('快捷鍵暫時不會開始錄音；按「繼續」恢復。' if self._paused
                              else '按下錄音快捷鍵就會開始口述。')
        self.button.setText(RESUME if self._paused else PAUSE)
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
        copy = QPushButton('複製版本資訊')
        copy.setObjectName('about_copy_button')
        copy.clicked.connect(self.copy)
        buttons.addWidget(copy)
        self.check_button = QPushButton('檢查更新')
        self.check_button.setObjectName('about_check_updates_button')
        self.check_button.clicked.connect(self._check_clicked)
        buttons.addWidget(self.check_button)
        buttons.addStretch(1)
        layout.addLayout(buttons)
        self.set_update_check(None, '')

        licence = Message('授權', app_info.LICENCE_NOTICE)
        licence.content.setTextFormat(Qt.PlainText)
        for kind, text in (('gpl', 'GPL-3.0 全文'), ('apache', 'Apache-2.0 全文'),
                           ('notices', '第三方元件授權')):
            button = QPushButton(text)
            button.setObjectName(f'about_licence_{kind}_button')
            path = app_info.licence_path(kind)
            if path:
                button.setToolTip(path)
                button.clicked.connect(lambda _c=False, p=path: _open_file(p))
            else:
                button.setEnabled(False)
                button.setToolTip('只有 Windows 安裝版附有這個檔案；從原始碼執行時請看 LICENSING.md。')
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
            self.check_button.setToolTip(f'{NO_UPDATER}（{reason}）' if reason else NO_UPDATER)
        else:
            self.check_button.setToolTip('立刻檢查有沒有新版本；結果會以系統匣通知顯示。')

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
        intro = _label('問題回報時可以附上這些資訊。API key 之類的機密只顯示有沒有設定與長度，'
                       '不會顯示內容；環境變數只列出程式會讀的那幾個。', 'count')
        layout.addWidget(intro)
        buttons = QHBoxLayout()
        copy = QPushButton('複製診斷資訊')
        copy.setObjectName('diagnostics_copy_button')
        copy.clicked.connect(self.copy)
        buttons.addWidget(copy)
        logs = QPushButton('開啟 log 資料夾')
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
            block_layout.addWidget(_label(title, 'field-label'))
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
        self.about_index = self.tabs.addTab(_scrolling(self.about_page), ABOUT_TAB)
        self.diagnostics_page = DiagnosticsPage()
        self.diagnostics_index = self.tabs.addTab(_scrolling(self.diagnostics_page, sideways=True),
                                                 DIAGNOSTICS_TAB)
        self.tabs.currentChanged.connect(self._tab_changed)
        # again, now that the header and the two extra tab titles need room too
        self.fit_to_screen()

    def set_paused(self, paused):
        """Show the pause state main.py has (no signal: the change came from there)."""
        self.header.set_paused(paused)

    def set_update_check(self, check, reason):
        self.about_page.set_update_check(check, reason)

    def set_runtime_provider(self, provider):
        self.diagnostics_page.set_runtime_provider(provider)

    def set_log_folder_opener(self, opener):
        self.diagnostics_page.set_log_folder_opener(opener)

    def show_section(self, title):
        for i in range(self.tabs.count()):
            if self.tabs.tabText(i) == title:
                self.tabs.setCurrentIndex(i)
                return

    def _tab_changed(self, index):
        if index == getattr(self, 'diagnostics_index', None):
            self.diagnostics_page.refresh()
