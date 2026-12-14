# Copyright 2026 Iblis Lin <iblis@apache.org>
# SPDX-License-Identifier: Apache-2.0
"""
The one WhisperWriter window (rc.4 wave E): the settings window with

- a column of tabs at the left (rc.5 items 16 and 21): the pages that are not settings first,
  with no header over them -- 「狀態」 (the listening key, backend and model, GPU or CPU, live
  memory, the last transcription), 「修正」, 「診斷」 (where settings got their values, the
  allow-listed environment, paths, runtime) and 「關於」 (version facts, update check, licence;
  last, rc.8 item 9) -- then a 「設定」 header over the settings tabs, and nothing after them.
  The key listener runs from launch: there is no Start and no pause.

main.py owns the behaviour behind it (the updater, the log folder,
runtime facts) and hands it in with the set_* methods; the window only shows it.
"""
import logging
import time

from PySide6.QtCore import (
    QAbstractAnimation, QEvent, QObject, QSize, Qt, QTimer, QUrl, QVariantAnimation, Signal,
)
from PySide6.QtGui import QDesktopServices, QPainter
from PySide6.QtWidgets import (
    QApplication, QFrame, QHBoxLayout, QLabel, QPushButton, QScrollArea,
    QVBoxLayout, QWidget,
)

from whisperwriter import app_info
from whisperwriter import diagnostics
from whisperwriter import icons
from whisperwriter.i18n import QT_TRANSLATE_NOOP, translate
from whisperwriter.semantic_qt import Dimmer, Loader, Message, Table
from whisperwriter.ui import motion
from whisperwriter.ui.stylesheet import ROLE
from whisperwriter.ui.widgets.colour import qcolor
from whisperwriter.ui import theme
from whisperwriter.ui.settings_window import SettingsWindow, tab_icon
from whisperwriter.ui.correction_panel import CorrectionPanel, CorrectionState
from whisperwriter.ui.label_stats import LabelStats
from whisperwriter.ui.recent_errors import RecentErrorsBlock
from whisperwriter.ui.status_page import StatusPage, TITLE as STATUS_TITLE
from whisperwriter.utils import ConfigManager

# English source texts (context 'app_window'); shown through tr().
WINDOW_TITLE = 'WhisperNib'
ABOUT_TAB = QT_TRANSLATE_NOOP('app_window', 'About')
DIAGNOSTICS_TAB = QT_TRANSLATE_NOOP('app_window', 'Diagnostics')
NAME_HEADER = QT_TRANSLATE_NOOP('app_window', 'Name')
VALUE_HEADER = QT_TRANSLATE_NOOP('app_window', 'Value')
SOURCE_HEADER = QT_TRANSLATE_NOOP('app_window', 'Source')
SETTINGS_HEADER = QT_TRANSLATE_NOOP('app_window', 'Settings')
CORRECTION_TAB = QT_TRANSLATE_NOOP('app_window', 'Correction')
# #14: the Transcripts page's tab, button and the queue line when nothing runs
TRANSCRIPTS_TAB = QT_TRANSLATE_NOOP('app_window', 'Transcripts')
# rc.5 item 23: the overlay over the content area while the engine reloads
RELOADING_TEXT = QT_TRANSLATE_NOOP('app_window', 'Reloading the engine…')
# #51: the same overlay during the run's first load, which is not a reload
LOADING_TEXT = QT_TRANSLATE_NOOP('app_window', 'Loading the model…')
RELOAD_ELAPSED = QT_TRANSLATE_NOOP('app_window', '{seconds} s elapsed')
RELOAD_LAST = QT_TRANSLATE_NOOP('app_window', 'Last time about {seconds} s')
NO_UPDATER = QT_TRANSLATE_NOOP(
    'app_window', 'This version has no updater (running from source, or not the Windows installer)')


def tr(text):
    """One of this module's source texts in the interface language."""
    return translate('app_window', text)


def _base(widget):
    return max(1, widget.fontInfo().pixelSize())


def logo_side(base_px):
    """The big logo's side in logical px: LOGO_SIZE_EM of the base font (96 at 13 pt, 96 dpi)."""
    return theme.px(theme.LOGO_SIZE_EM, base_px)


class LogoBanner(QWidget):
    """The app logo (C2-high, engraved) at the top of the 狀態 and 診斷 pages (rc.6 item 4).

    Drawn from the SVG for the physical size of the screen the window is on (icons.logo_pixmap
    at the widget's devicePixelRatio, asked again on every paint, so moving the window to
    another monitor re-renders it): never a bitmap scaled from another ratio.

    `spin=True` (the 狀態 page only, #75, user 2026-12-08) makes it an easter egg: a left click
    turns the pen nib one full turn about the vertical axis through its own centre (a turntable
    seen in perspective: it narrows to edge-on and widens again; the microphone stands upright,
    its Z axis is that line) while the microphone stays still, LOGO_SPIN_MS long, CSS
    `ease-in-out`. There is no hover cue (no cursor, no tooltip); a click
    during the turn is ignored; with the system's animations off it does not turn.
    """

    def __init__(self, parent=None, spin=False):
        super().__init__(parent)
        self.setObjectName('page_logo')
        self.setAccessibleName(WINDOW_TITLE)
        self._side = logo_side(_base(self))
        self.setFixedSize(self._side, self._side)
        self._nib_angle = 0.0       # degrees, clockwise; 0 is the logo at rest
        self._pressed = False
        self._spin = None
        if spin:
            self._spin = QVariantAnimation(self)
            self._spin.setStartValue(0.0)
            self._spin.setEndValue(360.0)
            self._spin.setDuration(theme.LOGO_SPIN_MS)
            self._spin.setEasingCurve(motion.cubic_bezier_curve(*theme.EASE_IN_OUT))
            self._spin.valueChanged.connect(self._set_nib_angle)
            self._spin.finished.connect(self._rest)
        else:
            self.setAttribute(Qt.WA_TransparentForMouseEvents)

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
                                 self._nib_angle if nib_angle is None else nib_angle)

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


def add_logo(page, spin=False):
    """Put a LogoBanner at the top of `page`'s vertical layout, centred; the content follows."""
    banner = LogoBanner(spin=spin)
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
    # 「檢查更新」 here only jumps to the Updates tab (rc.5 item 11), where the check happens
    updatesRequested = Signal()

    def __init__(self, facts, parent=None):
        super().__init__(parent)
        base = _base(self)
        self.facts = list(facts)
        layout = QVBoxLayout(self)
        layout.setSpacing(theme.px(theme.FIELD_MARGIN_EM, base))

        layout.addWidget(_label(app_info.TITLE, 'field-label'))
        # #9: facts are a `ui compact celled striped selectable table` (ui-design.md), the same
        # semantic_qt.Table as the updates tab, the status and the diagnostics pages
        self.table = Table([tr(NAME_HEADER), tr(VALUE_HEADER)], stretch=(2, 7))
        self.table.set_rows([(name, str(value)) for name, value in self.facts])
        layout.addWidget(self.table)

        buttons = QHBoxLayout()
        copy = QPushButton(translate('app_window', 'Copy version info'))
        copy.setObjectName('about_copy_button')
        copy.clicked.connect(self.copy)
        buttons.addWidget(copy)
        self.check_button = QPushButton(translate('app_window', 'Check for updates'))
        self.check_button.setObjectName('about_check_updates_button')
        self.check_button.setToolTip(translate(
            'app_window', 'Open the Updates tab: check for a new version and install it.'))
        self.check_button.clicked.connect(self.updatesRequested)
        buttons.addWidget(self.check_button)
        buttons.addStretch(1)
        layout.addLayout(buttons)

        licence = Message(translate('app_window', 'Licence'), app_info.licence_notice())
        licence.content.setTextFormat(Qt.PlainText)
        for kind, text in (('apache', translate('app_window', 'Apache-2.0 full text')),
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


# -- 「更新」: what goes above the update settings --------------------------------------------------

class UpdatesBlock(QWidget):
    """The Updates tab's top (rc.5 item 11): the version and the channel in a table,
    「檢查更新」 with a Message that says what the check found, and 「下載並更新」, which starts
    the updater's existing confirm -> Progress-in-Modal -> install flow (update_ui.py). It reads
    and drives an update_ui.UpdateController; without one (a source run, a build with no update
    token) it says why and offers nothing. The tray's menu items stay as they were."""

    def __init__(self, facts, parent=None):
        super().__init__(parent)
        base = _base(self)
        self._controller = None
        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(theme.px(theme.FIELD_MARGIN_EM, base))
        self.table = Table([tr(NAME_HEADER), tr(VALUE_HEADER)], stretch=(2, 7))
        self.table.set_rows([(name, str(value)) for name, value in facts])
        layout.addWidget(self.table)
        buttons = QHBoxLayout()
        self.check_button = QPushButton(translate('app_window', 'Check for updates'))
        self.check_button.setObjectName('updates_check_button')
        self.check_button.clicked.connect(self._check)
        buttons.addWidget(self.check_button)
        self.install_button = QPushButton(translate('app_window', 'Download and update'))
        self.install_button.setObjectName('updates_install_button')
        theme.mark(self.install_button, theme.PRIMARY_VARIANT)
        self.install_button.clicked.connect(self._install)
        buttons.addWidget(self.install_button)
        buttons.addStretch(1)
        layout.addLayout(buttons)
        self.message = Message(None, '', variant='info')
        layout.addWidget(self.message)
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

    def _check(self):
        if self._controller is not None:
            self._controller.check(manual=True)

    def _install(self):
        if self._controller is not None:
            self._controller.start_update()

    def _say(self, variant, text):
        self.message.set_variant(variant)
        self.message.setText(text)
        self.message.setVisible(bool(text))

    def refresh(self):
        """Show the controller's state."""
        controller = self._controller
        if controller is None:
            self.check_button.setEnabled(False)
            self.install_button.setVisible(False)
            text = tr(NO_UPDATER)
            self._say('warning', translate('app_window', '{text} ({reason})').format(
                text=text, reason=self._reason) if self._reason else text)
            return
        found = controller.last_check
        update = found[1] if found and found[0] == 'available' else None
        self.check_button.setEnabled(not controller.checking and not controller.downloading)
        self.install_button.setVisible(update is not None)
        self.install_button.setEnabled(update is not None and not controller.downloading)
        if controller.checking:
            self._say('info', translate('app_window', 'Checking for updates…'))
        elif found is None:
            self._say('info', '')
        elif found[0] == 'latest':
            self._say('positive', translate(
                'app_window', 'The installed version {version} is the latest.').format(
                    version=found[1]))
        elif found[0] == 'error':
            self._say('warning', translate(
                'app_window', 'Checking for updates failed: {error}').format(error=found[1]))
        else:
            self._say('info', translate(
                'app_window', 'Version {version} is available (installed: {installed}).').format(
                    version=update.version, installed=controller.updater.installed))


# -- 「診斷」 -----------------------------------------------------------------------------------

class DiagnosticsPage(QWidget):
    # the dev-only 「觸發測試錯誤」 menu armed a simulated failure (0.3.0 #69, simulate.py)
    simulateRequested = Signal(str)

    def __init__(self, parent=None, error_log_source=None, dev_mode=None):
        """error_log_source: a callable returning the ErrorLog behind 「最近的錯誤」 (default:
        the app's); dev_mode: whether the test-error menu shows (default: simulate.dev_mode())."""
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
        # 0.3.0 #69: the failures come first, they are what someone opening this page is after
        self.errors = RecentErrorsBlock(
            log=error_log_source() if error_log_source is not None else None, dev_mode=dev_mode)
        self.errors.simulateRequested.connect(self.simulateRequested)
        layout.addWidget(self.errors)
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
        self.errors.refresh()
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
                widget.setParent(None)
                widget.deleteLater()
        self._tables = []
        for title, rows in shown:
            block = QWidget()
            block_layout = QVBoxLayout(block)
            block_layout.setContentsMargins(0, 0, 0, 0)
            block_layout.addWidget(_label(diagnostics.section_title(title), 'field-label'))
            # rc.5 item 6: a Fomantic table (name | value | source); a section whose rows
            # carry no source (the runtime facts) has two columns. Values wrap in their cell,
            # the page never scrolls sideways.
            with_source = any(len(row) == 3 for row in rows)
            headers = [tr(NAME_HEADER), tr(VALUE_HEADER)] + ([tr(SOURCE_HEADER)] if with_source else [])
            table = Table(headers, stretch=(2, 5, 2) if with_source else (2, 7))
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
        QApplication.clipboard().setText(self.text())

    def _logs_clicked(self):
        if self._open_logs is not None:
            self._open_logs()
        else:
            from whisperwriter import app_paths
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
        # The toolbar (#105): the floating-window button and the label statistics, which sit beside
        # the button while both fit the page's width, and on a line of their own under it otherwise
        # (`_fit_toolbar`). Two rows, so the statistics can move between them.
        self._gap = theme.px(theme.ACTION_GAP_EM, base)
        self._line_gap = theme.px(theme.LABELS_GAP_EM, base)
        toolbar = QWidget()
        toolbar.setAttribute(Qt.WA_TranslucentBackground, True)
        self._toolbar_layout = QVBoxLayout(toolbar)
        self._toolbar_layout.setContentsMargins(0, 0, 0, 0)
        self._toolbar_layout.setSpacing(self._line_gap)
        self._button_row = QHBoxLayout()
        self._button_row.setContentsMargins(0, 0, 0, 0)
        self._button_row.setSpacing(self._gap)
        self._stats_row = QHBoxLayout()
        self._stats_row.setContentsMargins(0, 0, 0, 0)
        self._toolbar_layout.addLayout(self._button_row)
        self._toolbar_layout.addLayout(self._stats_row)
        self.popup_button = QPushButton(translate('app_window', 'Open as a floating window'))
        self.popup_button.setObjectName('correction_open_popup_button')
        self.popup_button.setToolTip(translate(
            'app_window', 'The floating window pastes the corrected text into the window you '
                          'were dictating into; this page only records the label.'))
        self.popup_button.clicked.connect(self.openPopupRequested)
        self.render_icon()
        self._button_row.addWidget(self.popup_button)
        self._button_row.addStretch(1)      # keeps the button at its size; the statistics go before it
        self.label_stats = LabelStats(state)
        # a stretch factor: the statistics take the whole row, so their flow lays out in one line
        # whenever the line is wide enough, not in the width of their size hint
        self._stats_row.addWidget(self.label_stats, 1)
        self._stats_beside = False
        layout.addWidget(toolbar)
        self.panel = CorrectionPanel(state=state, pastes=False, shortcuts=False)
        layout.addWidget(self.panel, 1)

    def render_icon(self, dpr=None):
        """Phosphor `arrow-square-out` before the button's text (rc.6 item 18d): 1 em, in the
        button's text colour, drawn for the screen's pixel ratio (the weight follows the
        physical size, ui-design.md)."""
        side = _base(self.popup_button)
        self.popup_button.setIconSize(QSize(side, side))
        self.popup_button.setIcon(icons.icon(
            'arrow-square-out', side, qcolor(theme.BUTTON_TEXT),
            self.devicePixelRatioF() if dpr is None else dpr))

    def event(self, event):
        if event.type() == QEvent.DevicePixelRatioChange:
            self.render_icon()
        return super().event(event)

    def resizeEvent(self, event):
        super().resizeEvent(event)
        self._fit_toolbar()

    def _fit_toolbar(self):
        """The statistics beside the button while the two fit the page's width, else on a line of
        their own under it, where they take the whole width and wrap inside it (#105). They are
        moved between the rows, not left in one row to be squeezed: a row that cannot give them
        their natural width would clip them, and a row that asks for it widens the whole page."""
        margins = self.layout().contentsMargins()
        width = self.width() - margins.left() - margins.right()
        needed = self.popup_button.sizeHint().width() + self._gap + self.label_stats.sizeHint().width()
        beside = width >= needed
        if beside == self._stats_beside:
            return
        self._stats_beside = beside
        self._button_row.removeWidget(self.label_stats)
        self._stats_row.removeWidget(self.label_stats)
        if beside:
            self._button_row.insertWidget(1, self.label_stats, 1)
        else:
            self._stats_row.insertWidget(0, self.label_stats, 1)
        # The trailing stretch keeps the button at its size; while the statistics sit beside it they
        # take ALL the spare width, or the stretch would halve it and wrap them for no reason.
        self._button_row.setStretch(self._button_row.count() - 1, 0 if beside else 1)
        self._toolbar_layout.setSpacing(0 if beside else self._line_gap)

    def showEvent(self, event):
        super().showEvent(event)
        self.render_icon()              # the screen, and so its pixel ratio, is known only now
        self.panel.state.reload()       # whatever was dictated since the page was last shown


# -- 「逐字稿」 ---------------------------------------------------------------------------------

class TranscriptsPage(QWidget):
    """The 「逐字稿」 page (#14; #80 moved the whole feature into it): the queue, the list and the
    detail of a transcript, which are `ui.transcripts_view.TranscriptsView`.

    The page knows nothing of the transcriber: main.py builds the view on the first visit and
    hands it in with `set_view`, so this page costs nothing at start-up and the transcript
    modules stay unloaded until the user opens the page. Built once, it is never rebuilt."""

    def __init__(self, parent=None):
        super().__init__(parent)
        self.view = None
        layout = QVBoxLayout(self)
        layout.setSpacing(theme.px(theme.FIELD_MARGIN_EM, _base(self)))

    def set_view(self, view):
        """Put the page's content in; calling it again with the same view does nothing."""
        if view is self.view:
            return
        self.view = view
        self.layout().addWidget(view)


# -- the engine-reload overlay (rc.5 item 23) --------------------------------------------------

class ReloadOverlay(QObject):
    """A Fomantic `ui active inverted dimmer` with a `ui text loader` over the window's content
    area while the engine reloads: 「正在重新載入引擎…」, the seconds so far and, when this model's
    previous load time is known, 「上次約 N 秒」. No percentage: neither whisper-server nor
    faster-whisper reports load progress.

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
        self.loader = Loader(self.text(), inverted=True)
        # BESIDE the pages, not inside the stack that shows them: the stack raises the page it
        # switches to above all its other children, which put the dimmer and its loader under
        # the page after a tab change while the reload ran
        self.dimmer = Dimmer(area.parentWidget(), inverted=True, region=area)
        self.dimmer.set_content(self.loader)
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
    visit|revisit)`, one line in the application log, when the time from the click (the tab
    column's `switching` signal, before the page is switched in) to the end of the page's first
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
        self.pending = None         # (index, started, first visit, the widget watched)
        tabs.switching.connect(self.begin)

    def begin(self, index):
        self.cancel()
        page = self.tabs.widget(index)
        target = page.viewport() if hasattr(page, 'viewport') else page
        self.pending = (index, self.clock(), index not in self.visited, target)
        self.visited.add(index)
        target.installEventFilter(self)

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
                             round(elapsed), 'first visit' if first else 'revisit')


# -- the window --------------------------------------------------------------------------------

class AppWindow(SettingsWindow):
    # the 「修正」 page's button: main.py opens the floating popup
    correctionPopupRequested = Signal()
    # the 「狀態」 page's recommended-settings notice (#13): main.py opens the review
    modelReviewRequested = Signal()
    # the 「狀態」 page's 「重新下載這個模型」 (#62): main.py downloads the failed model again
    redownloadModelRequested = Signal()
    # the 「逐字稿」 page is shown and has no content yet: main.py builds the queue and the view
    transcriptsRequested = Signal()
    # the dev-only menu of the 「診斷」 page armed a simulated failure (0.3.0 #69): main.py reloads
    # the engine for the `model-load` kind
    simulateErrorRequested = Signal(str)

    def __init__(self, environment=None):
        super().__init__(environment)
        self.setWindowTitle(WINDOW_TITLE)
        base = _base(self)

        # The status group goes in front of the settings tabs (item 21), a dividing header
        # 「設定」 between the two groups.
        self.status_page = StatusPage()
        add_logo(self.status_page, spin=True)       # the easter egg is on this page only (#75)
        self.status_page.modelReviewRequested.connect(self.modelReviewRequested)
        self.status_page.redownloadModelRequested.connect(self.redownloadModelRequested)
        self.status_page.openSettingsRequested.connect(self.show_model_settings)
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
        # 「逐字稿」 (#14, #80): the queue and the detail of a transcript, after 「修正」 in the first
        # group; its content is handed in on the first visit (set_transcripts_view)
        self.transcripts_page = TranscriptsPage()
        self.transcripts_index = self.tabs.insertTab(
            2, _scrolling(self.transcripts_page), tr(TRANSCRIPTS_TAB), tab_icon('subtitles', base))
        # 「診斷」 and 「關於」 are not settings (rc.8 item 9): they close the first group, About last
        # as most programs have it, and the 「設定」 header comes after them.
        facts = app_info.current_facts(ConfigManager.get_config_section())
        self.diagnostics_page = DiagnosticsPage()
        self.diagnostics_page.simulateRequested.connect(self.simulateErrorRequested)
        add_logo(self.diagnostics_page)
        self.diagnostics_index = self.tabs.insertTab(
            3, _scrolling(self.diagnostics_page), tr(DIAGNOSTICS_TAB), tab_icon('stethoscope', base))
        self.about_page = AboutPage(facts)
        self.about_page.updatesRequested.connect(self.show_updates)
        self.about_index = self.tabs.insertTab(
            4, _scrolling(self.about_page), tr(ABOUT_TAB), tab_icon('info', base))
        self.tabs.insert_header(self.tabs.count() - len(self.tab_categories), tr(SETTINGS_HEADER))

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

    def show_activation_keys(self):
        """The 「狀態」 page shows the activation keys now in force (an Apply changed them live)."""
        self.status_page.set_listening_keys(
            ConfigManager.get_config_value('recording_options', 'activation_key'))

    def set_model_review(self, model, count):
        """The 「狀態」 page's notice of `count` recommended settings for `model` (#13)."""
        self.status_page.set_model_review(model, count)

    def set_transcripts_view(self, view):
        """The 「逐字稿」 page's content (#80): main.py builds it on the first visit."""
        self.transcripts_page.set_view(view)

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

    def unlock_action_bar(self):
        self.reset_button.setEnabled(True)
        self.refresh_validation()       # Apply and OK as the form's state says

    def refresh_validation(self, *args):
        super().refresh_validation(*args)
        overlay = getattr(self, 'reload_overlay', None)
        if overlay is not None and overlay.is_active():
            self.lock_action_bar()      # nothing wakes the bar while the engine reloads

    def set_update_controller(self, controller, reason=''):
        """The update_ui.UpdateController the Updates tab reads and drives; None (with the
        reason) for a build that cannot update itself."""
        self.updates_block.set_controller(controller, reason)

    def show_model_settings(self):
        """Switch to the model's settings tab, at the model list (0.2.1 #65), and bring the
        window up: the 狀態 page's no-model notice, the failed-engine notice's 「開啟設定」 and
        「重新下載這個模型」 all come here."""
        self.bring_to_front()
        super().show_model_settings()

    def show_updates(self):
        """Switch to the Updates tab (「關於」's button comes here)."""
        self.tabs.setCurrentIndex(self.tabs.indexOf(self.tab_pages['updates']))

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
