# Copyright 2026 Iblis Lin <iblis@apache.org>
# SPDX-License-Identifier: Apache-2.0
"""
The one WhisperWriter window (rc.4 wave E): the settings window with

- a column of tabs at the left (rc.5 items 16 and 21): the pages that are not settings first,
  with no header over them -- 「狀態」 (the listening key, backend and model, GPU or CPU, live
  memory, the last transcription), 「修正」, 「詞庫」 (#224), 「逐字稿」, 「診斷」 (where settings got their values, the
  allow-listed environment, paths, runtime) and 「關於」 (version facts, update check, licence;
  last, rc.8 item 9) -- then a 「設定」 header over the settings tabs, and nothing after them.
  The key listener runs from launch: there is no Start and no pause.

main.py owns the behaviour behind it (the updater, the log folder,
runtime facts) and hands it in with the set_* methods; the window only shows it.
"""
import functools
import logging
import os
import time

from PySide6.QtCore import (
    QAbstractAnimation, QEvent, QObject, QSize, Qt, QTimer, QUrl, Signal,
)
from PySide6.QtGui import QDesktopServices, QPainter
from PySide6.QtWidgets import (
    QFrame, QHBoxLayout, QLabel, QScrollArea,
    QVBoxLayout, QWidget,
)

from whispernib import app_info
from whispernib import app_paths
from whispernib import bopomofo_export
from whispernib import bopomofo_taught
from whispernib import diagnostics
from whispernib import icons
from whispernib import input_method_words
from whispernib import personal_dictionary
from whispernib import prompt_budget
from whispernib import shipped_files
from whispernib import simulate
from whispernib.i18n import QT_TRANSLATE_NOOP, translate
from whispernib.ui import logo_light
from whispernib.ui import prepared_page
from whispernib.ui.widgets.clipboard_calls import copy_text
from whispernib.ui.widgets.message import Message
from whispernib.ui.widgets.dimmer import Dimmer
from whispernib.ui.widgets.loader import Loader
from whispernib.ui.widgets.table import Table
from whispernib.ui.widgets.detach import detach
from whispernib.ui.widgets.flow_layout import FlowLayout
from whispernib.ui.widgets.header import DividingHeader
from whispernib.ui.widgets.live_animation import live_animation, while_alive
from whispernib.ui.tokens import ACTION_GAP_EM, px
from whispernib.ui import motion
from whispernib.ui.stylesheet import ROLE
from whispernib.ui.widgets.buttons import Button
from whispernib.ui.widgets.toggle import Toggle
from whispernib.ui import theme
from whispernib.ui.settings_window import SettingsWindow, tab_icon
from whispernib.ui.correction_panel import VISIBLE_ROWS, CorrectionPanel, CorrectionState
from whispernib.ui.cursor_trace_block import CursorTraceBlock
from whispernib.ui.dictionary_page import DictionaryPage
from whispernib.ui.event_counter_block import EventCounterBlock
from whispernib.ui.label_stats import LabelStats
from whispernib.ui.recent_errors import RecentErrorsBlock
from whispernib.ui.status_page import StatusPage, TITLE as STATUS_TITLE
from whispernib.ui.training_skill_row import TrainingSkillRow
from whispernib.ui.updates_block import UpdatesBlock
from whispernib.utils import ConfigManager

# English source texts (context 'app_window'); shown through tr().
WINDOW_TITLE = 'WhisperNib'
ABOUT_TAB = QT_TRANSLATE_NOOP('app_window', 'About')
DIAGNOSTICS_TAB = QT_TRANSLATE_NOOP('app_window', 'Diagnostics')
NAME_HEADER = QT_TRANSLATE_NOOP('app_window', 'Name')
VALUE_HEADER = QT_TRANSLATE_NOOP('app_window', 'Value')
SOURCE_HEADER = QT_TRANSLATE_NOOP('app_window', 'Source')
SETTINGS_HEADER = QT_TRANSLATE_NOOP('app_window', 'Settings')
CORRECTION_TAB = QT_TRANSLATE_NOOP('app_window', 'Correction')
RECORDING_MARK = QT_TRANSLATE_NOOP('app_window', "A window's sound is being recorded")
# #68 (maintainer 2026-12-19): the 修正 page's floating-window button says only that; the
# longer sentence is its tooltip. The note under the row says what a saved correction is for.
FLOATING_WINDOW = QT_TRANSLATE_NOOP('app_window', 'Floating window')
FLOATING_WINDOW_TIP = QT_TRANSLATE_NOOP(
    'app_window', 'Open this view as a floating window. The floating window pastes the corrected '
                  'text into the window you were dictating into; this page only records the '
                  'label.')
LEAST_ROWS = 4      # #518: the 修正 page's list shows VISIBLE_ROWS, on a low window fewer, down to this
LABELS_FOR_TRAINING = QT_TRANSLATE_NOOP(
    'app_window', 'A correction saved here does not change the current model right away: it is '
                  'kept as a label. Once you have enough of them, the training skill (the buttons '
                  'above) can train a personal model from them.')
# #534: a file of the list of candidates is missing from the installation or damaged (CandidateEngine.faults)
FILE_FAULTS = {
    frozenset({'model'}): QT_TRANSLATE_NOOP(
        'app_window', 'The suggested words are in a less accurate order. A file is missing or damaged. Install the '
                      'same version of WhisperNib again.'),
    frozenset({'dictionary'}): QT_TRANSLATE_NOOP(
        'app_window', 'The list of suggested words opens more slowly the first time and may need the network. A file '
                      'is missing or damaged. Install the same version of WhisperNib again.'),
    frozenset({'dictionary', 'model'}): QT_TRANSLATE_NOOP(
        'app_window', 'The list of suggested words is slower and its order less accurate. Two files are missing or '
                      'damaged. Install the same version of WhisperNib again.'),
}
# #322: the switch over the list of the 修正 page, and the count at the right end of its line
ONLY_UNLABELLED = QT_TRANSLATE_NOOP('app_window', 'Only entries without a label')
UNLABELLED_LEFT = QT_TRANSLATE_NOOP('app_window', '{count} left')   # shown with the switch off too
# #14: the Transcripts page's tab, button and the queue line when nothing runs
TRANSCRIPTS_TAB = QT_TRANSLATE_NOOP('app_window', 'Transcripts')
DICTIONARY_TAB = QT_TRANSLATE_NOOP('app_window', 'Dictionary')
# rc.5 item 23: the overlay over the content area while the engine reloads
RELOADING_TEXT = QT_TRANSLATE_NOOP('app_window', 'Reloading the engine…')
# #51: the same overlay during the run's first load, which is not a reload
LOADING_TEXT = QT_TRANSLATE_NOOP('app_window', 'Loading the model…')
# #156: the blue dots' tooltip and accessible text on 「更新」 and 「模型」
NEW_VERSION = QT_TRANSLATE_NOOP('app_window', 'New version {version}')
NEW_MODEL = QT_TRANSLATE_NOOP('app_window', 'New model {name}')
RELOAD_ELAPSED = QT_TRANSLATE_NOOP('app_window', '{seconds} s elapsed')
RELOAD_LAST = QT_TRANSLATE_NOOP('app_window', 'Last time about {seconds} s')


def tr(text):
    """One of this module's source texts in the interface language."""
    return translate('app_window', text)


def _base(widget):
    return max(1, widget.fontInfo().pixelSize())


def logo_side(base_px):
    """The big logo's side in logical px: LOGO_SIZE_EM of the base font (96 at 13 pt, 96 dpi)."""
    return theme.px(theme.LOGO_SIZE_EM, base_px)


class LogoBanner(QWidget):
    """The app logo (C2-high, engraved) at the top of the 狀態, 診斷 (rc.6 item 4) and 關於 pages.

    Drawn from the SVG for the physical size of the screen the window is on (icons.logo_pixmap
    at the widget's devicePixelRatio, asked again on every paint, so moving the window to
    another monitor re-renders it): never a bitmap scaled from another ratio.

    `spin=True` (#75, user 2026-12-08; on every page with the logo since 2026-12-23) makes it an easter egg: a left click
    turns the pen nib one full turn about the vertical axis through its own centre (a turntable
    seen in perspective: it narrows to edge-on and widens again; the microphone stands upright,
    its Z axis is that line) while the microphone stays still, LOGO_SPIN_MS long, CSS
    `ease-in-out`. There is no hover cue (no cursor, no tooltip); a click
    during the turn is ignored; with the system's animations off it does not turn.

    `light=True` (#273, logo_light.FOLLOWS_THE_WINDOW) lights it from a lamp over
    the screen's upper edge, so its shadows turn smoothly as the window moves; the turning nib
    has the same light. Without it the light stays straight above, and the shadows fade all the same.
    """

    def __init__(self, parent=None, spin=False, light=False):
        super().__init__(parent)
        self.setObjectName('page_logo')
        self.setAccessibleName(WINDOW_TITLE)
        self._side = logo_side(_base(self))
        self.setFixedSize(self._side, self._side)
        self._nib_angle = 0.0       # degrees, clockwise; 0 is the logo at rest
        self._pressed = False
        self._spin = None
        if spin:
            self._spin = live_animation(self)
            self._spin.setStartValue(0.0)
            self._spin.setEndValue(360.0)
            self._spin.setDuration(theme.LOGO_SPIN_MS)
            self._spin.setEasingCurve(motion.cubic_bezier_curve(*theme.EASE_IN_OUT))
            self._spin.valueChanged.connect(while_alive(self, self._set_nib_angle))
            self._spin.finished.connect(while_alive(self, self._rest))
        else:
            self.setAttribute(Qt.WA_TransparentForMouseEvents)
        self.light = logo_light.LogoLight(self) if light else None

    def nib_angle(self):
        return self._nib_angle

    def is_spinning(self):
        return self._spin is not None and self._spin.state() == QAbstractAnimation.Running

    def spin(self):
        """Turn the nib once, unless a turn is under way, the banner does not spin, or the
        system asks for no animations. Returns whether a turn started."""
        if self._spin is None or self.is_spinning() or motion.animations_reduced():
            return False
        self._spin.start()
        return True

    def _set_nib_angle(self, angle):
        self._nib_angle = float(angle)
        self.update()

    def _rest(self):
        self._set_nib_angle(0.0)        # a full turn is the resting logo, exactly

    def logo_pixmap(self, dpr=None, nib_angle=None):
        """The pixmap painted at device ratio `dpr` (this widget's own by default), the nib at
        `nib_angle` degrees (the current one by default)."""
        return icons.logo_pixmap(self._side, self.devicePixelRatioF() if dpr is None else dpr,
                                 self._nib_angle if nib_angle is None else nib_angle,
                                 0 if self.light is None else self.light.shown())

    def _on_logo(self, pos):
        """Whether `pos` is on the rounded square rather than a transparent corner."""
        pm = icons.logo_pixmap(self._side, 1.0)
        return pm.rect().contains(pos) and pm.toImage().pixelColor(pos).alpha() > 0

    def mousePressEvent(self, event):
        self._pressed = (self._spin is not None and event.button() == Qt.LeftButton
                         and self._on_logo(event.position().toPoint()))
        event.accept()

    def mouseReleaseEvent(self, event):
        pressed, self._pressed = self._pressed, False
        if pressed and event.button() == Qt.LeftButton and self._on_logo(event.position().toPoint()):
            self.spin()

    def paintEvent(self, event):
        painter = QPainter(self)
        painter.drawPixmap(0, 0, self.logo_pixmap())
        painter.end()
        if self.light is not None:
            self.light.was_painted()


def add_logo(page, spin=False, light=False):
    """Put a LogoBanner at the top of `page`'s vertical layout, centred; the content follows."""
    banner = LogoBanner(spin=spin, light=light)
    page.layout().insertWidget(0, banner, 0, Qt.AlignHCenter)
    return banner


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
    # 「檢查更新」 here opens the Updates tab and starts the check its own button starts (rc.5 item 11, #244)
    updatesRequested = Signal()

    def __init__(self, facts, parent=None):
        super().__init__(parent)
        base = _base(self)
        self.facts = list(facts)
        layout = QVBoxLayout(self)
        layout.setSpacing(theme.px(theme.FIELD_MARGIN_EM, base))

        layout.addWidget(DividingHeader(app_info.TITLE))
        # #9: facts are a `ui compact celled striped selectable table` (ui-design.md), the same
        # app table (fomantic-qt's, #205) as the updates tab, the status and the diagnostics pages
        self.table = Table([tr(NAME_HEADER), tr(VALUE_HEADER)], overflow_wrap='anywhere', definition=True)
        self.table.set_rows([(name, str(value)) for name, value in self.facts])
        layout.addWidget(self.table)

        buttons = QHBoxLayout()
        copy = Button(translate('app_window', 'Copy version info'))
        copy.setObjectName('about_copy_button')
        copy.clicked.connect(self.copy)
        buttons.addWidget(copy)
        self.check_button = Button(translate('app_window', 'Check for updates'))
        self.check_button.setObjectName('about_check_updates_button')
        self.check_button.setToolTip(translate(
            'app_window', 'Open the Updates tab: check for a new version and install it.'))
        self.check_button.clicked.connect(self.updatesRequested)
        buttons.addWidget(self.check_button)
        buttons.addStretch(1)
        layout.addLayout(buttons)

        licence = Message(translate('app_window', 'Licence'), app_info.licence_notice())
        for kind, text in (('apache', translate('app_window', 'Apache-2.0 full text')),
                           ('notices', translate('app_window', 'Third-party licences'))):
            button = Button(text)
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
        copy_text(self.text())


# -- 「診斷」 -----------------------------------------------------------------------------------

class DiagnosticsPage(QWidget):
    # the dev-only 「觸發測試錯誤」 menu armed a simulated failure (0.3.0 #69, simulate.py)
    simulateRequested = Signal(str)
    # #252: a whisper.cpp path was set to the shipped file: the engine is to be rebuilt
    shippedFileChosen = Signal()

    def __init__(self, parent=None, error_log_source=None, dev_mode=None, cursor_tracer=None):
        """error_log_source: a callable returning the ErrorLog behind 「最近的錯誤」 (default:
        the app's); dev_mode: whether the test-error menu and the repaint counter show (default:
        simulate.dev_mode()); cursor_tracer: the CursorTracer behind the cursor-trace switch
        (default: the process's)."""
        super().__init__(parent)
        base = _base(self)
        self._runtime = lambda: {}
        self._open_logs = None
        self.sections = []
        self._shown = []        # #88: the table rows on screen, to see what a refresh changes
        self._tables = []       # one Table per shown section
        layout = QVBoxLayout(self)
        layout.setSpacing(theme.px(theme.FIELD_MARGIN_EM, base))
        intro = _label(translate(
            'app_window', 'Attach this information when reporting a problem. Secrets such as '
                          'the API key only show whether they are set and their length, never '
                          'their content; only the environment variables the program reads are '
                          'listed.'), 'count')
        layout.addWidget(intro)
        # #252: they wrap, so that the two below never make the page wider than its viewport
        buttons = FlowLayout(spacing=px(ACTION_GAP_EM, base))
        copy = Button(translate('app_window', 'Copy diagnostics'))
        copy.setObjectName('diagnostics_copy_button')
        copy.clicked.connect(self.copy)
        buttons.addWidget(copy)
        logs = Button(translate('app_window', 'Open log folder'))
        logs.setObjectName('diagnostics_open_logs_button')
        logs.clicked.connect(self._logs_clicked)
        buttons.addWidget(logs)
        # #252: shown only when the shipped file would change something (refresh)
        self.shipped_buttons = {}
        for key, text in (('server_path', QT_TRANSLATE_NOOP('app_window',
                                                           'Use the shipped whisper-server')),
                          ('vad_model_path', QT_TRANSLATE_NOOP('app_window',
                                                               'Use the shipped VAD model'))):
            button = Button(translate('app_window', text))
            button.setObjectName(f'diagnostics_shipped_{key}_button')
            button.clicked.connect(lambda _checked=False, key=key: self._use_shipped(key))
            button.setVisible(False)
            buttons.addWidget(button)
            self.shipped_buttons[key] = button
        layout.addLayout(buttons)
        # 0.3.0 #69: the failures come first, they are what someone opening this page is after
        self.errors = RecentErrorsBlock(
            log=error_log_source() if error_log_source is not None else None, dev_mode=dev_mode)
        self.errors.simulateRequested.connect(self.simulateRequested)
        layout.addWidget(self.errors)
        # #120: the mouse-cursor trace switch, always shown (not dev mode only), off by default
        self.cursor_trace = CursorTraceBlock(tracer=cursor_tracer, open_folder=self._logs_clicked)
        layout.addWidget(self.cursor_trace)
        # #331: how often each widget was painted, in developer mode only
        self.event_counter = None
        if simulate.dev_mode() if dev_mode is None else dev_mode:
            self.event_counter = EventCounterBlock()
            layout.addWidget(self.event_counter)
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

    def _use_shipped(self, key):
        shipped_files.use(key)
        self.refresh()
        self.shippedFileChosen.emit()

    def refresh(self):
        self.errors.refresh()
        offers = diagnostics.shipped_offers(ConfigManager.get_config_section())
        for key, button in self.shipped_buttons.items():
            button.setVisible(key in offers)
        self.sections = diagnostics.collect_current(ConfigManager.get_config_section(),
                                                    self._runtime() or {})
        shown = [(title, self._table_rows(rows)) for title, rows in self.sections]
        if shown == self._shown:
            return        # #88: nothing changed since the last visit, so nothing is touched
        shape = [(title, len(rows[0]) if rows else 0, len(rows)) for title, rows in shown]
        if shape == [(title, len(rows[0]) if rows else 0, len(rows))
                     for title, rows in self._shown] and self._tables:
            # #88: same sections, same row counts: rewrite only the cells whose text changed
            for table, (_, rows), (_, old) in zip(self._tables, shown, self._shown):
                for r, (row, old_row) in enumerate(zip(rows, old)):
                    for c, (value, old_value) in enumerate(zip(row, old_row)):
                        if value != old_value:
                            table.set_text(r, c, value)
        else:
            self._rebuild(shown)
        self._shown = shown

    @staticmethod
    def _table_rows(rows):
        """A section's rows as the strings its table shows, padded to the table's columns."""
        columns = 3 if any(len(row) == 3 for row in rows) else 2
        return [tuple(str(v) for v in row) + ('',) * (columns - len(row)) for row in rows]

    def _rebuild(self, shown):
        """Build the section blocks from scratch (first visit, or the sections' shape changed)."""
        while self.body_layout.count():
            widget = self.body_layout.takeAt(0).widget()
            if widget is not None:
                detach(widget, delete=True)
        self._tables = []
        for title, rows in shown:
            block = QWidget()
            block_layout = QVBoxLayout(block)
            block_layout.setContentsMargins(0, 0, 0, 0)
            block_layout.addWidget(DividingHeader(diagnostics.section_title(title)))
            # rc.5 item 6: a Fomantic table (name | value | source); a section whose rows
            # carry no source (the runtime facts) has two columns. Values wrap in their cell,
            # the page never scrolls sideways.
            with_source = any(len(row) == 3 for row in rows)
            headers = [tr(NAME_HEADER), tr(VALUE_HEADER)] + ([tr(SOURCE_HEADER)] if with_source else [])
            table = Table(headers, overflow_wrap='anywhere', definition=True)    # a path breaks in its cell
            table.set_rows(rows)
            block_layout.addWidget(table)
            self.body_layout.addWidget(block)
            self._tables.append(table)

    def text(self):
        if not self.sections:
            self.refresh()
        return diagnostics.as_text(self.sections)

    def copy(self):
        self.refresh()
        copy_text(self.text())

    def _logs_clicked(self):
        if self._open_logs is not None:
            self._open_logs()
        else:
            from whispernib import app_paths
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
        self._usual_heights = {}        # width -> usual_height
        layout = QVBoxLayout(self)
        layout.setSpacing(theme.px(theme.FIELD_MARGIN_EM, base))
        # #534: hidden, and without height, while the files of the list of candidates are in order
        self.files_message = Message(variant='warning')
        self.files_message.setObjectName('correction_files_message')
        self.files_message.hide()
        layout.addWidget(self.files_message)
        # Row 1 (#105, #68): the floating-window button, then the training skill's buttons
        # (download, install to Claude Code, remove), left-aligned at their natural sizes and
        # wrapping when the page is narrow (TrainingSkillRow). Under it one line saying that a
        # correction is a label for training, not a change of the model now (#68).
        # Then the label statistics, which use the whole width of the page (LabelStats).
        self.popup_button = Button(tr(FLOATING_WINDOW), icon='arrow-square-out')
        self.popup_button.setObjectName('correction_open_popup_button')
        self.popup_button.setToolTip(tr(FLOATING_WINDOW_TIP))
        self.popup_button.setAccessibleDescription(tr(FLOATING_WINDOW_TIP))
        self.popup_button.clicked.connect(self.openPopupRequested)
        self.actions = TrainingSkillRow(self.popup_button)
        layout.addWidget(self.actions)
        self.training_note = _label(tr(LABELS_FOR_TRAINING), 'count')
        self.training_note.setObjectName('correction_training_note')
        layout.addWidget(self.training_note)
        self.label_stats = LabelStats(state)
        layout.addWidget(self.label_stats)
        self.panel = CorrectionPanel(state=state, pastes=False, shortcuts=False)
        # #322: a line of its own between the bar of shares and the list: the switch on the
        # left, what is left to label on the right. Off at every start; not a setting.
        row = QHBoxLayout()
        self.unlabelled_toggle = Toggle(tr(ONLY_UNLABELLED))
        self.unlabelled_toggle.setObjectName('correction_only_unlabelled')
        self.unlabelled_toggle.toggled.connect(self.panel.set_unlabelled_only)
        row.addWidget(self.unlabelled_toggle)
        row.addStretch(1)
        self.unlabelled_count = _label('', 'count')
        self.unlabelled_count.setObjectName('correction_unlabelled_count')
        self.unlabelled_count.setWordWrap(False)
        row.addWidget(self.unlabelled_count)
        layout.addLayout(row)
        layout.addWidget(self.panel, 1)
        self.panel.listed.connect(self._show_unlabelled_count)
        self.panel.faultsFound.connect(self._show_file_faults)
        state.readingChanged.connect(self._show_unlabelled_count)
        self._show_unlabelled_count()

    def _show_file_faults(self):
        """What the worker has met so far; no file is looked at here."""
        text = FILE_FAULTS.get(self.panel.candidate_faults())
        if text is not None:
            self.files_message.setText(tr(text))
        self.files_message.setVisible(text is not None)

    def _show_unlabelled_count(self):
        state = self.panel.state
        known = not state.is_first_reading() and not state.is_unread()      # else there is no list yet (#373)
        self.unlabelled_toggle.setEnabled(known)
        self.unlabelled_count.setText(
            tr(UNLABELLED_LEFT).format(count=self.panel.unlabelled_count()) if known else '')

    # -- how high it is (#518): the boxes give way first, to their minimum, then the list row by row

    def _spare_rows(self):
        """The height of the rows that the list shows now and could give away."""
        panel = getattr(self, 'panel', None)
        if panel is None or panel.list.isHidden():
            return 0
        return (panel.visible_rows() - LEAST_ROWS) * panel.row_px()

    def heightForWidth(self, width):  # noqa: N802
        """The least height at `width`, which is what the scroll area asks for. Qt's own answer adds up the
        parts' size hints, and the hint of the two boxes is 0 (CorrectionPanel): 128 px too few, so the
        boxes stood on the list where there should have been a scroll bar."""
        layout = QWidget.layout(self)
        if layout is None:
            return super().heightForWidth(width)
        return layout.totalMinimumHeightForWidth(width) - self._spare_rows()

    def minimumSizeHint(self):  # noqa: N802
        hint = super().minimumSizeHint()
        return QSize(hint.width(), hint.height() - self._spare_rows())

    def resizeEvent(self, event):
        super().resizeEvent(event)
        self._fit_rows()

    def event(self, event):
        done = super().event(event)
        if event.type() == QEvent.Type.LayoutRequest:   # a message came or went, a line wraps
            self._fit_rows()
        return done

    def _fit_rows(self):
        """As many whole rows as the page has room for. At once, before anything is painted."""
        panel = getattr(self, 'panel', None)
        if panel is None or panel.list.isHidden():
            return
        room = self.height() - self.heightForWidth(self.width())
        rows = max(LEAST_ROWS, min(VISIBLE_ROWS, LEAST_ROWS + room // panel.row_px()))
        if rows == panel.visible_rows():
            return
        chosen = panel.list.currentItem()
        seen = (chosen is not None
                and panel.list.viewport().rect().intersects(panel.list.visualItemRect(chosen)))
        panel.set_visible_rows(rows)
        panel.layout().activate()       # else a hidden page goes on with the height of the rows before
        self.layout().activate()
        if seen:        # (one that the user scrolled away from stays where it is)
            panel.list.scrollToItem(chosen)

    def usual_height(self, width, rows=LEAST_ROWS):
        """What the page needs at `width` with `rows` rows, as it was made. Kept: a message that is shown at
        the moment does not make the window's smallest size another one."""
        if width not in self._usual_heights:
            for widget in self.findChildren(QWidget):
                widget.ensurePolished()         # the page was never shown: its fonts and borders
            height = self.heightForWidth(width)
            if not self.files_message.isHidden():
                height -= self.files_message.heightForWidth(width) + self.layout().spacing()
            self._usual_heights[width] = height
        return self._usual_heights[width] + (rows - LEAST_ROWS) * self.panel.row_px()

    def showEvent(self, event):
        super().showEvent(event)
        self.panel.state.refresh()      # whatever was dictated since the page was last shown
        self._show_file_faults()        # the Win+Q window may have met one since


# -- 「逐字稿」 ---------------------------------------------------------------------------------

class TranscriptsPage(QWidget):
    """The 「逐字稿」 page (#14; #80 moved the whole feature into it): the queue, the list and the
    detail of a transcript, which are `ui.transcripts_view.TranscriptsView`.

    The page knows nothing of the transcriber: main.py makes the view in quiet moments after the start
    (#409), or on the first visit when that comes first, and hands it in with `set_view`, so this page
    costs nothing at start-up. Built once, it is never rebuilt."""

    def __init__(self, parent=None):
        super().__init__(parent)
        self.view = None            # the view, once somebody has opened the page
        self._placed = None
        layout = QVBoxLayout(self)
        layout.setSpacing(theme.px(theme.FIELD_MARGIN_EM, _base(self)))

    def place(self, view):
        """Put `view` in its place, to be laid out before anybody opens the page."""
        if view is not self._placed:
            self._placed = view
            self.layout().addWidget(view)

    def set_view(self, view):
        """Put the page's content in; calling it again with the same view does nothing."""
        if view is self.view:
            return
        self.view = view
        self.place(view)


# -- the engine-reload overlay (rc.5 item 23) --------------------------------------------------

class ReloadOverlay(QObject):
    """A Fomantic `ui active inverted dimmer` with a `ui text loader` over the window's content
    area while the engine reloads: 「正在重新載入引擎…」, the seconds so far and, when this model's
    previous load time is known, 「上次約 N 秒」. No percentage: whisper-server
    reports no load progress.

    The tab column stays usable (the dimmer covers the pages only); the pages are disabled so a
    key cannot edit what the dimmer hides, and the bottom action bar is disabled until it is
    over. The widgets exist only while it is up, and also when the window is in the tray: a
    window opened mid-reload shows it. `clock` is injectable for tests."""
    TICK_MS = 500       # the text counts whole seconds; twice a second keeps it from lagging

    def __init__(self, window, clock=time.monotonic):
        super().__init__(window)
        self.window = window
        self.clock = clock
        self.dimmer = None
        self.loader = None
        self.started = None
        self.last_seconds = None
        self.first = False      # the run's first load: 'Loading', not 'Reloading'
        self.timer = QTimer(self)
        self.timer.setInterval(self.TICK_MS)
        self.timer.timeout.connect(self.tick)

    def is_active(self):
        return self.dimmer is not None

    def elapsed(self):
        return 0 if self.started is None else max(0, int(self.clock() - self.started))

    def text(self):
        lines = [tr(LOADING_TEXT if self.first else RELOADING_TEXT), tr(RELOAD_ELAPSED).format(seconds=self.elapsed())]
        if self.last_seconds is not None:
            lines.append(tr(RELOAD_LAST).format(seconds=max(1, round(self.last_seconds))))
        return '\n'.join(lines)

    def tick(self):
        if self.loader is not None:
            self.loader.set_text(self.text())

    def start(self, last_seconds=None, first=False):
        self.last_seconds = last_seconds
        self.first = bool(first)
        if self.is_active():
            self.tick()
            return
        self.started = self.clock()
        area = self.window.content_area()
        # BESIDE the pages, not inside the stack that shows them: the stack raises the page it
        # switches to above all its other children, which put the dimmer and its loader under
        # the page after a tab change while the reload ran
        self.dimmer = Dimmer(area.parentWidget(), inverted=True, region=area)
        self.loader = Loader(self.dimmer, self.text(), inverted=True)     # centres itself in it
        self.dimmer.fade_in()
        self.window.set_content_enabled(False)
        self.window.lock_action_bar()
        self.timer.start()

    def stop(self):
        if not self.is_active():
            return
        self.timer.stop()
        dimmer, self.dimmer, self.loader, self.started = self.dimmer, None, None, None
        dimmer.remove()
        self.window.set_content_enabled(True)
        self.window.unlock_action_bar()


# -- how long a page switch takes ---------------------------------------------------------------

log = logging.getLogger('app_window')


class PageSwitchTimer(QObject):
    """Logs a page switch that is slow to show: `ui: page '<name>' shown in N ms (first
    visit|first visit, prepared|revisit)`, one line in the application log, when the time from the
    click (the tab column's `switching` signal, before the page is switched in) to the end of the page's first
    paint is over `THRESHOLD_MS`. For measuring on a machine the developers do not have
    (tools/tab_switch_probe.py is the Linux counterpart). A switch of a window nobody sees never
    paints, so it is dropped at the next one."""
    THRESHOLD_MS = 100

    def __init__(self, tabs, clock=time.perf_counter, logger=None):
        super().__init__(tabs)
        self.tabs = tabs
        self.clock = clock
        self.logger = logger if logger is not None else log
        self.visited = set()
        self.prepared = set()       # the pages that were laid out before anybody opened them (#409)
        self.pending = None         # (index, started, first visit, the widget watched)
        tabs.switching.connect(self.begin)

    def begin(self, index):
        self.cancel()
        page = self.tabs.widget(index)
        target = page.viewport() if hasattr(page, 'viewport') else page
        self.pending = (index, self.clock(), index not in self.visited, target)
        self.visited.add(index)
        target.installEventFilter(self)

    def was_visited(self, page):
        return self.tabs.indexOf(page) in self.visited

    def cancel(self):
        if self.pending is not None:
            self.pending[3].removeEventFilter(self)
            self.pending = None

    def eventFilter(self, obj, event):
        if self.pending is not None and obj is self.pending[3] and event.type() == QEvent.Paint:
            pending = self.pending
            obj.removeEventFilter(self)
            # the filter runs before the paint is done: finish after it, from the event loop
            QTimer.singleShot(0, lambda: self.finish(pending))
        return False

    def finish(self, pending):
        if pending is not self.pending:
            return                  # another switch began meanwhile
        index, started, first, _target = pending
        self.pending = None
        elapsed = (self.clock() - started) * 1000
        if elapsed > self.THRESHOLD_MS:
            self.logger.info("ui: page '%s' shown in %d ms (%s)", self.tabs.tabText(index),
                             round(elapsed), 'revisit' if not first else 'first visit, prepared'
                             if self.tabs.widget(index) in self.prepared else 'first visit')


# -- the window --------------------------------------------------------------------------------

class AppWindow(SettingsWindow):
    # the 「修正」 page's button: main.py opens the floating popup
    correctionPopupRequested = Signal()
    # the 「狀態」 page's recommended-settings notice (#13): main.py opens the review
    modelReviewRequested = Signal()
    # the 「狀態」 page's 「重新下載這個模型」 (#62): main.py downloads the failed model again
    redownloadModelRequested = Signal()
    # the 「狀態」 page's question about the integrated graphics (#307)
    deviceAnswered = Signal(str)
    # the 「逐字稿」 page is shown and has no content yet: main.py builds the queue and the view
    transcriptsRequested = Signal()
    # the dev-only menu of the 「診斷」 page armed a simulated failure (0.3.0 #69): main.py reloads
    # the engine for the `model-load` kind
    simulateErrorRequested = Signal(str)
    shippedFileChosen = Signal()    # #252: main.py rebuilds the engine

    def _build(self):
        yield from super()._build()
        yield
        self.setWindowTitle(WINDOW_TITLE)
        base = _base(self)

        # The status group goes in front of the settings tabs (item 21), a dividing header
        # 「設定」 between the two groups.
        self.status_page = StatusPage()
        yield
        # spin: an easter egg (#75); the lamp's light (#273) is on this page only
        add_logo(self.status_page, spin=True, light=logo_light.FOLLOWS_THE_WINDOW)
        yield
        self.status_page.modelReviewRequested.connect(self.modelReviewRequested)
        self.status_page.redownloadModelRequested.connect(self.redownloadModelRequested)
        self.status_page.openSettingsRequested.connect(self.show_model_settings)
        self.status_page.deviceAnswered.connect(self.deviceAnswered)
        self.status_page.set_listening_keys(
            ConfigManager.get_config_value('recording_options', 'activation_key'))
        self.status_index = self.tabs.insertTab(
            0, _scrolling(self.status_page), translate('status_page', STATUS_TITLE),
            tab_icon('gauge', base))
        yield
        # 「修正」: the correction view, over a state the floating popup shares (main.py)
        self.correction_state = CorrectionState(self)
        yield
        self.correction_page = CorrectionPage(self.correction_state)
        yield
        self.correction_page.openPopupRequested.connect(self.correctionPopupRequested)
        self.correction_index = self.tabs.insertTab(
            1, _scrolling(self.correction_page), tr(CORRECTION_TAB), tab_icon('pencil-simple', base))
        yield
        # 「詞庫」 (#224): next to 「修正」, where most of its words come from (maintainer, 2026-12-24); read
        # on a worker thread when the page is shown. The buttons of the hotwords and the replacements on
        # the settings pages open its tabs. What an input method was taught (#439) serves only the candidate
        # list; what is about Bopomofo is there on Windows only.
        bopomofo = bopomofo_export.offered_here()
        self.dictionary_page = DictionaryPage(
            personal_dictionary.default_dictionary, self.hotwords_context,
            taught=input_method_words.default_words(),
            exported=bopomofo_export.default_words() if bopomofo else None,
            direct=bopomofo_taught.default_words() if bopomofo else None)
        yield
        self.dictionary_page.listsChanged.connect(self.lists_changed)
        self.page_requested.connect(self.show_dictionary)
        self.dictionary_index = self.tabs.insertTab(
            2, _scrolling(self.dictionary_page), tr(DICTIONARY_TAB), tab_icon('book-open-text', base))
        yield
        # 「逐字稿」 (#14, #80): the queue and the detail of a transcript, in the first group; its
        # content is handed in on the first visit (set_transcripts_view)
        self.transcripts_page = TranscriptsPage()
        self.transcripts_index = self.tabs.insertTab(
            3, _scrolling(self.transcripts_page), tr(TRANSCRIPTS_TAB), tab_icon('subtitles', base))
        # 「診斷」 and 「關於」 are not settings (rc.8 item 9): they close the first group, About last
        # as most programs have it, and the 「設定」 header comes after them.
        facts = app_info.current_facts(ConfigManager.get_config_section())
        self.diagnostics_page = DiagnosticsPage()
        yield
        self.diagnostics_page.simulateRequested.connect(self.simulateErrorRequested)
        self.diagnostics_page.shippedFileChosen.connect(self.shippedFileChosen)
        add_logo(self.diagnostics_page, spin=True)
        self.diagnostics_index = self.tabs.insertTab(
            4, _scrolling(self.diagnostics_page), tr(DIAGNOSTICS_TAB), tab_icon('stethoscope', base))
        yield
        self.about_page = AboutPage(facts)
        yield
        self.about_page.updatesRequested.connect(self.check_for_updates)
        add_logo(self.about_page, spin=True)
        self.about_index = self.tabs.insertTab(
            5, _scrolling(self.about_page), tr(ABOUT_TAB), tab_icon('info', base))
        self.tabs.insert_header(self.tabs.count() - len(self.tab_categories), tr(SETTINGS_HEADER))
        yield

        # 「更新」: version, channel and the check on top of the update settings
        self.updates_block = UpdatesBlock(facts[:2])
        self.tab_pages['updates'].widget().layout().insertWidget(0, self.updates_block)
        self.refresh_tabs()     # the tab now has something of its own to show
        self.tabs.currentChanged.connect(self._tab_changed)
        self.tabs.setCurrentIndex(self.status_index)
        self.page_timer = PageSwitchTimer(self.tabs)    # after the first page: only later switches
        self.reload_overlay = ReloadOverlay(self)
        # again, now that the column and the extra tab titles need room too
        self.fit_to_screen()

    def minimum_room(self):
        """#374: room for ordinary file names in the list of the 「逐字稿」 page."""
        return theme.px(theme.MAIN_WINDOW_ROOM_EM, _base(self))

    def minimum_height(self, width):
        """#518: 「修正」 stands in the window without a scroll bar, its list with LEAST_ROWS rows."""
        return max(super().minimum_height(width), self._height_for_correction(width, LEAST_ROWS))

    def opening_height(self, width):
        """... and with all its rows when the window opens."""
        return max(super().opening_height(width), self._height_for_correction(width, VISIBLE_ROWS))

    def _height_for_correction(self, width, rows):
        """Asked of the page itself, which the window has made by now, without showing it (under 1 ms). What
        comes seldom does not count: the list could not be read, the line under the skill's buttons, the
        notice about the settings file."""
        page = getattr(self, 'correction_page', None)
        if page is None:        # the settings window's own part of _build
            return 0
        margins = self.main_layout.contentsMargins()
        inner = (width - margins.left() - margins.right() - self.tabs.column_width()
                 - self.tabs.pane_frame_width())
        around = (margins.top() + margins.bottom() + self.main_layout.spacing()
                  + self.action_row.minimumSize().height() + self.tabs.pane_frame_height())
        return page.usual_height(inner, rows) + around

    def show_activation_keys(self):
        """The 「狀態」 page shows the activation keys now in force (an Apply changed them live)."""
        self.status_page.set_listening_keys(
            ConfigManager.get_config_value('recording_options', 'activation_key'))

    def show_update_channel(self):
        """#314: the tables of 「更新」 and 「關於」 show the channel now in force (an Apply changed it
        live). Run from source the row says that instead of a channel, and stays."""
        if not app_paths.is_frozen():
            return
        channel = ConfigManager.get_config_value('updates', 'channel') or 'stable'
        row = app_info.CHANNEL_ROW
        self.about_page.facts[row] = (self.about_page.facts[row][0], channel)   # 「複製」 too
        for table in (self.updates_block.table, self.about_page.table):
            table.set_text(row, 1, channel)

    def set_model_review(self, model, count):
        """The 「狀態」 page's notice of `count` recommended settings for `model` (#13)."""
        self.status_page.set_model_review(model, count)

    def set_engine_notice(self, text):
        """The notice about the new engine (#272), on the 「狀態」 page until it was read."""
        self.status_page.set_engine_notice(text)

    def show_dictionary(self, tab):
        """The 「詞庫」 page on one of its tabs (dictionary_page.TABS)."""
        self.dictionary_page.show_tab(tab)
        self.tabs.setCurrentIndex(self.dictionary_index)

    def lists_changed(self):
        """The 「詞庫」 page stored other hotwords or replacements."""
        self.refresh_links()
        self.token_budget.schedule()

    def hotwords_context(self):
        """What decides how many hotwords the model takes and which tokenizer counts them, for the
        settings as they are saved."""
        value = ConfigManager.get_config_value
        return prompt_budget.context({name: value(*path.split('.')) for name, path in
                                      prompt_budget.CONTEXT_SETTINGS.items()})

    def set_transcripts_view(self, view):
        """The 「逐字稿」 page's content (#80): main.py builds it on the first visit."""
        if view is self.transcripts_page.view:
            return
        self.transcripts_page.set_view(view)
        shown = getattr(view, 'recordingShown', None)
        if shown is not None:
            shown.connect(self._mark_recording)
            self._mark_recording(view.records())

    def _mark_recording(self, on):
        """#376: a red dot on the tab while a window's sound is recorded, seen from every page."""
        self.tabs.set_tab_mark(self.transcripts_index, theme.RED if on else None,
                               tr(RECORDING_MARK) if on else '')

    def show_transcripts(self):
        """Bring the window up on the 「逐字稿」 page (the tray's item comes here)."""
        self.bring_to_front()
        self.tabs.setCurrentIndex(self.transcripts_index)

    def set_status_provider(self, provider):
        """`provider()` -> {'activation_key', 'mode', 'model', 'device', 'last_transcription_s',
        'reloading'}: the cheap facts of the 「狀態」 page, read on the GUI thread."""
        self.status_page.set_facts_provider(provider)

    def set_activity_source(self, source):
        """The per-day dictation counters for the 「狀態」 page's heatmap (#16)."""
        self.status_page.set_activity_source(source)

    def set_token_rate_source(self, source):
        """`source(n)`: the last n output token rates, for the 「狀態」 page's chart (#27)."""
        self.status_page.set_token_rate_source(source)

    def set_unused_models(self, unused):
        """The line about models nobody uses (#309): on the 「狀態」 page too."""
        super().set_unused_models(unused)
        self.status_page.set_unused_models(unused)

    def set_resource_sampler(self, sampler):
        """The ResourceSampler (ui.status_page) that measures memory off the GUI thread."""
        self.status_page.set_sampler(sampler)

    def refresh_status(self):
        """Re-read the 「狀態」 page's facts now (a load stage changed, #51); a page nobody sees
        refreshes when it is shown."""
        if self.status_page.isVisible():
            self.status_page.refresh_facts()

    def set_reloading(self, reloading, last_seconds=None, first=False):
        """While the engine is rebuilt: 「正在重新載入引擎…」 on the 「狀態」 page, and the overlay over
        the content area (rc.5 item 23) -- with 「上次約 N 秒」 when `last_seconds`, how long this
        model took to load last time, is known. `first`: it is the run's first load, so both say
        「正在載入模型…」 instead (#51)."""
        self.status_page.set_reloading(reloading, first=first)
        if reloading:
            self.reload_overlay.start(last_seconds, first=first)
        else:
            self.reload_overlay.stop()

    def content_area(self):
        """The widget the tab column's pages sit in: what the reload overlay covers (the overlay
        itself is a child of this widget's parent, see ReloadOverlay.start)."""
        return self.tabs.currentWidget().parentWidget()

    def set_content_enabled(self, enabled):
        """Enable or disable every page (the tab column itself is untouched)."""
        for index in range(self.tabs.count()):
            self.tabs.widget(index).setEnabled(enabled)

    def lock_action_bar(self):
        for button in (self.reset_button, self.apply_button, self.ok_button):
            button.setEnabled(False)
        if self.unapplied:              # #505: it would apply them; with nothing to apply it may restart
            self.restart_now_button.setEnabled(False)

    def unlock_action_bar(self):
        self.reset_button.setEnabled(True)
        self.refresh_validation()       # Apply and OK as the form's state says

    def show_form_state(self, invalid):
        super().show_form_state(invalid)
        overlay = getattr(self, 'reload_overlay', None)
        if overlay is not None and overlay.is_active():
            self.lock_action_bar()      # nothing wakes the bar while the engine reloads

    def set_update_controller(self, controller, reason=''):
        """The update_ui.UpdateController the Updates tab reads and drives; None (with the
        reason) for a build that cannot update itself."""
        self.updates_block.set_controller(controller, reason)
        if controller is not None:
            # #156: the blue dot on 「更新」 follows the last check (none without an updater)
            controller.stateChanged.connect(lambda: self.show_update_news(controller))
            self.show_update_news(controller)

    def show_update_news(self, controller):
        """A blue dot on 「更新」 while the last check found a newer version (#156); a failed
        check or the latest version shows none. The channel set decides what is newer."""
        last = getattr(controller, 'last_check', None)
        if last and last[0] == 'available':
            version = last[1].version
            self.set_news('updates', version, tr(NEW_VERSION).format(version=version))
        else:
            self.set_news('updates', None)

    def show_model_news(self, rnd):
        """A blue dot on 「模型」 while round `rnd` (model_notice.newer_round, or None) is newer
        than the model in use and not on this computer (#156)."""
        if rnd is None:
            self.set_news('model_options', None)
        else:
            self.set_news('model_options', rnd.key, tr(NEW_MODEL).format(name=rnd.name))

    def show_model_settings(self):
        """Switch to the model's settings tab, at the model list (0.2.1 #65), and bring the
        window up: the 狀態 page's no-model notice, the failed-engine notice's 「開啟設定」 and
        「重新下載這個模型」 all come here."""
        self.bring_to_front()
        super().show_model_settings()

    def show_updates(self):
        """Switch to the Updates tab (`check_for_updates` and `open_updates` come here)."""
        self.tabs.setCurrentIndex(self.tabs.indexOf(self.tab_pages['updates']))

    def check_for_updates(self):
        """「關於」's 「檢查更新」: the Updates tab, and the check its own button starts (#244). A
        check already running is only shown; `open_updates` (the tray's way) starts none."""
        self.show_updates()
        self.updates_block.check_now()

    def open_status(self):
        """Bring the window up on the 「狀態」 page (a click on the notice of #307)."""
        self.bring_to_front()
        self.tabs.setCurrentIndex(self.status_index)

    def open_updates(self):
        """Bring the window up on the Updates page, at its top, with the focus on what the page
        asks: the tray's 「更新到 X…」 and a click on an update notification come here (#144)."""
        self.bring_to_front()
        self.show_updates()
        self.tab_pages['updates'].verticalScrollBar().setValue(0)
        self.updates_block.focus_main()

    def keyPressEvent(self, event):
        # Esc leaves the Updates page's question first; the next one closes the window
        if (event.key() == Qt.Key_Escape and self.updates_block.isVisible()
                and self.updates_block.leave_question()):
            event.accept()
            return
        super().keyPressEvent(event)

    def show_diagnostics(self):
        """Bring the window up on the 「診斷」 page, at 「最近的錯誤」: the failure toast's 「詳細」
        comes here (0.3.0 #69)."""
        self.bring_to_front()
        self.tabs.setCurrentIndex(self.diagnostics_index)
        self.diagnostics_page.refresh()

    def refresh_recent_errors(self):
        """A failure was just logged: re-read the list when the page is showing it."""
        if self.diagnostics_page.isVisible():
            self.diagnostics_page.errors.refresh()

    def tab_has_extra(self, category):
        # the Updates tab always shows the version, even where the update settings are hidden
        return category == 'updates'

    def set_runtime_provider(self, provider):
        self.diagnostics_page.set_runtime_provider(provider)

    def set_log_folder_opener(self, opener):
        self.diagnostics_page.set_log_folder_opener(opener)

    def quiet_jobs(self):
        """[(name, function)] for the IdleQueue (#409): the window itself with the page it opens on, while it
        waits in the tray, then the pages that are slow to open for the first time. 「詞庫」 asks its worker for
        the words at the beginning and shows them at the end. Not here: 「修正」, whose rows are read on a
        visit, and 「逐字稿」, whose content main.py makes (`prepare_transcripts`)."""
        settings = [self.tab_pages.get(category) for category in ('model_options', 'recording_options')]
        rest = [self.tab_pages.get(category) for category in ('post_processing', 'misc')]
        words = self.tabs.widget(self.dictionary_index)
        pages = [*settings, self.tabs.widget(self.diagnostics_index), *rest, self.tabs.widget(self.about_index),
                 words]
        return [('window', self._prepare_window), ('words', functools.partial(self._ask_for_words, words))] + [
                (self.tabs.tabText(self.tabs.indexOf(page)), functools.partial(self._prepare, page))
                for page in pages if page is not None and self.tabs.isTabVisible(self.tabs.indexOf(page))]

    def _was_opened(self, page):
        return page.isVisible() or page is self.tabs.currentWidget() or self.page_timer.was_visited(page)

    def _ask_for_words(self, page):
        if not self._was_opened(page):
            self.dictionary_page.ask_early()

    def prepare_transcripts(self, view):
        """`view`, which nobody has opened yet, laid out in its page in pieces (#409)."""
        self.transcripts_page.place(view)
        yield
        yield from self._prepare(self.tabs.widget(self.transcripts_index))

    def _prepare_window(self):
        return None if self.isVisible() else prepared_page.pieces(self, self.size())

    def _prepare(self, page):
        if self._was_opened(page):
            return
        if page is self.tabs.widget(self.diagnostics_index):
            self.diagnostics_page.refresh()     # makes its tables; a visit looks again and changes the cells
            yield
        yield from prepared_page.pieces(page, self.tabs.page_room())
        if page is self.tabs.widget(self.dictionary_index) and not self._was_opened(page):
            yield from self.dictionary_page.show_early()    # the table asks how wide the page is
            yield from prepared_page.pieces(page, self.tabs.page_room())
        self.page_timer.prepared.add(page)

    def show_section(self, title):
        """Switch to the tab titled `title` (shown text, or one of the source texts above)."""
        for i in range(self.tabs.count()):
            if self.tabs.tabText(i) in (title, tr(title)):
                self.tabs.setCurrentIndex(i)
                return

    def _tab_changed(self, index):
        if index == getattr(self, 'transcripts_index', None) and self.transcripts_page.view is None:
            self.transcriptsRequested.emit()
        if index == getattr(self, 'diagnostics_index', None):
            self.diagnostics_page.refresh()
