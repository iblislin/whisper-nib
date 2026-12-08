# Copyright 2026 Iblis Lin <iblis@apache.org>
# SPDX-License-Identifier: Apache-2.0
"""
「可用的模型」 (0.2.1 #65): the catalogue models under the whisper.cpp model path, in the Model
tab, where the download used to be the 狀態 page's button and dialog.

    模型路徑  [E:/models/…r3.2-q8_0.bin   ][瀏覽…]
    可用的模型
     r3.2 q8_0   874 MB  使用中
     r3.2 f16   1.6 GB  已下載        [使用]
     r3.2 q5_0     ...  下載中 42% ██░  [取消]
    下載位置：%LOCALAPPDATA%\\WhisperWriter\\models  [開啟資料夾]

One row per models.MODEL_ASSETS entry (a semantic_qt Table): its name, size and state, and one
action. The states, strongest first:

    downloading  「下載中 N%」 and a tiny Progress            「取消」
    failed       「下載失敗」, the reason in its tooltip       「下載」
    mismatch     「檢查碼不符」 (the file is not the release's) 「下載」 (replaces it in place)
    in_use       「使用中」: the model the field's path resolves to (models.resolve_model, so
                 with no path set the newest model of the models folder)   no button
    verifying    「檢查中…」 while the file is hashed            「使用」, disabled
    downloaded   「已下載」                                    「使用」
    absent       「未下載」                                    「下載」

「使用」 puts the file's path into the model path field, as 「瀏覽…」 would: it is an edit like
any other, stored by 套用 (which rebuilds the engine, the setting's reload_backend level) and
undone by 還原. The list follows the field, not the stored value.

The rows read update_ui.ModelController, which does every slow thing on a worker thread (the
listing, hashing, the download); the list only looks at the disk with cheap stat calls.

A setting gets this block by declaring `ui(panel='model_list')` (PANELS below); the settings
window never names the setting.
"""
import os

from PySide6.QtCore import QSize, Qt, QUrl, Signal
from PySide6.QtGui import QDesktopServices, QIcon
from PySide6.QtWidgets import (QGridLayout, QHBoxLayout, QLabel, QPushButton, QSizePolicy,
                               QVBoxLayout, QWidget)

from whisperwriter import icons
from whisperwriter import models
from whisperwriter.i18n import QT_TRANSLATE_NOOP, translate
from whisperwriter.semantic_qt import Message, Progress, Table
from whisperwriter.semantic_qt.form import qcolor
from whisperwriter.semantic_qt.stylesheet import PRIMARY_VARIANT, ROLE
from whisperwriter.ui import theme

CONTEXT = 'model_list'
TITLE = QT_TRANSLATE_NOOP('model_list', 'Available models')
HEADER_MODEL = QT_TRANSLATE_NOOP('model_list', 'Model')
HEADER_SIZE = QT_TRANSLATE_NOOP('model_list', 'Size')
HEADER_STATE = QT_TRANSLATE_NOOP('model_list', 'State')
HEADER_ACTION = QT_TRANSLATE_NOOP('model_list', 'Action')
STATE_TEXT = {
    'absent': QT_TRANSLATE_NOOP('model_list', 'Not downloaded'),
    'downloaded': QT_TRANSLATE_NOOP('model_list', 'Downloaded'),
    'in_use': QT_TRANSLATE_NOOP('model_list', 'In use'),
    'mismatch': QT_TRANSLATE_NOOP('model_list', 'Checksum mismatch'),
    'verifying': QT_TRANSLATE_NOOP('model_list', 'Checking…'),
    'failed': QT_TRANSLATE_NOOP('model_list', 'Download failed'),
}
DOWNLOADING = QT_TRANSLATE_NOOP('model_list', 'Downloading {percent}%')
DOWNLOADING_START = QT_TRANSLATE_NOOP('model_list', 'Downloading…')
MISMATCH_TIP = QT_TRANSLATE_NOOP(
    'model_list', 'The file does not match the release; downloading it again is recommended')
DOWNLOAD = QT_TRANSLATE_NOOP('model_list', 'Download')
CANCEL = QT_TRANSLATE_NOOP('model_list', 'Cancel')
USE = QT_TRANSLATE_NOOP('model_list', 'Use')
USE_TIP = QT_TRANSLATE_NOOP(
    'model_list', 'Put this model into Model path; it is used once you apply the settings')
FOLDER = QT_TRANSLATE_NOOP('model_list', 'Download location: {folder}')
OPEN_FOLDER = QT_TRANSLATE_NOOP('model_list', 'Open folder')
NO_CONTROLLER = QT_TRANSLATE_NOOP('model_list', 'Models cannot be downloaded from here')
DASH = '—'


def tr(text):
    return translate(CONTEXT, text)


def _base(widget):
    return max(1, widget.fontInfo().pixelSize())


def _catalogue_remote(spec):
    """A RemoteModel of `spec` with no asset, for the local look-ups (models.local_candidates)."""
    return models.RemoteModel(spec, None, 0)


class MiddleElidedLabel(QLabel):
    """One line that shows as much of its text as fits, eliding the MIDDLE (a folder keeps its
    start and its last part: 「下載位置：C:\\Users\\…\\WhisperWriter\\models」); never wraps.
    The caller puts the full value in the tooltip."""

    def __init__(self, text='', parent=None):
        super().__init__(parent)
        self.setTextFormat(Qt.PlainText)
        self.setWordWrap(False)
        self.setSizePolicy(QSizePolicy.Ignored, QSizePolicy.Preferred)
        self._full = ''
        self.set_full_text(text)

    def full_text(self):
        return self._full

    def set_full_text(self, text):
        self._full = text or ''
        self._elide()

    def minimumSizeHint(self):
        return QSize(0, super().minimumSizeHint().height())

    def sizeHint(self):
        return QSize(self.fontMetrics().horizontalAdvance(self._full), super().sizeHint().height())

    def resizeEvent(self, event):
        super().resizeEvent(event)
        self._elide()

    def _elide(self):
        self.setText(self.fontMetrics().elidedText(self._full, Qt.ElideMiddle, max(0, self.width())))


class StateCell(QWidget):
    """The state column: the text and, while downloading, a tiny Progress beside it."""

    def __init__(self, parent=None):
        super().__init__(parent)
        row = QHBoxLayout(self)
        row.setContentsMargins(0, 0, 0, 0)
        row.setSpacing(theme.px(theme.LABEL_ICON_GAP_EM, _base(self)))
        self.label = QLabel()
        self.label.setTextFormat(Qt.PlainText)
        self.bar = Progress(animated=False, tiny=True)
        self.bar.hide()
        row.addWidget(self.label, 0, Qt.AlignVCenter)
        row.addWidget(self.bar, 1, Qt.AlignVCenter)


class ModelList(QWidget):
    """The block itself. `path_value()` is the model path field's current value (None when
    unset); `useRequested(path)` asks the owner to put `path` into that field."""

    useRequested = Signal(str)

    def __init__(self, path_value=None, parent=None):
        super().__init__(parent)
        self.path_value = path_value or (lambda: None)
        self.controller = None
        self.specs = list(models.MODEL_ASSETS)
        base = _base(self)
        layout = QVBoxLayout(self)
        # its own block under the field, not inside it (the field's hover and focus highlight
        # is the path input's only); attach_model_list indents it by the field's own padding
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(theme.px(theme.LABELS_GAP_EM, base))
        self.title = QLabel(tr(TITLE))
        self.title.setObjectName('model_list_title')
        self.title.setProperty(ROLE, 'field-label')
        layout.addWidget(self.title)
        # the name and the size never wrap (_fit_columns); the state takes the rest
        self.table = Table([tr(HEADER_MODEL), tr(HEADER_SIZE), tr(HEADER_STATE), tr(HEADER_ACTION)],
                           stretch=(0, 0, 1, 0))
        self.table.setObjectName('model_list_table')
        self._cells = {}            # key -> StateCell
        self._buttons = {}          # key -> QPushButton
        self._states = {}           # key -> the state shown
        rows = []
        for spec in self.specs:
            cell = StateCell()
            button = QPushButton()
            button.setObjectName(f'model_list_{spec.key}_button')
            button.setAutoDefault(False)
            button.clicked.connect(lambda _checked=False, key=spec.key: self.act(key))
            self._cells[spec.key] = cell
            self._buttons[spec.key] = button
            rows.append([models.short_name(spec), DASH, cell, button])
        self.table.set_rows(rows)
        for r, spec in enumerate(self.specs):
            self.table.cell(r, 0).setToolTip(spec.file)
        layout.addWidget(self.table)
        # why nothing can be listed or downloaded (no token, no network): one warning line
        self.message = Message(None, '', variant='warning')
        self.message.setObjectName('model_list_message')
        self.message.content.setTextFormat(Qt.PlainText)
        self.message.hide()
        layout.addWidget(self.message)
        folder_row = QHBoxLayout()
        folder_row.setContentsMargins(0, 0, 0, 0)
        folder_row.setSpacing(theme.px(theme.LABELS_GAP_EM * 2, base))
        self.folder_label = MiddleElidedLabel()
        self.folder_label.setObjectName('model_list_folder')
        self.folder_label.setProperty(ROLE, 'field-hint')
        self.open_button = QPushButton(tr(OPEN_FOLDER))
        self.open_button.setObjectName('model_list_open_folder')
        self.open_button.setAutoDefault(False)
        self.open_button.clicked.connect(self.open_folder)
        folder_row.addWidget(self.folder_label, 1, Qt.AlignVCenter)
        folder_row.addWidget(self.open_button, 0, Qt.AlignVCenter)
        layout.addLayout(folder_row)
        self.refresh()

    # -- wiring ------------------------------------------------------------------------------
    def set_controller(self, controller):
        """The update_ui.ModelController the rows read and drive (None: nothing downloads)."""
        old, self.controller = self.controller, controller
        if old is not None:
            for signal in (old.listingChanged, old.rowChanged, old.stateChanged):
                try:
                    signal.disconnect(self._changed)
                except (RuntimeError, TypeError):
                    pass
        if controller is not None:
            controller.listingChanged.connect(self._changed)
            controller.rowChanged.connect(self._changed)
            controller.stateChanged.connect(self._changed)
            if self.isVisible():
                controller.ensure_listing()
        self.refresh()

    def _changed(self, *_):
        self.refresh()

    def showEvent(self, event):
        super().showEvent(event)
        controller = self.controller
        if controller is not None:
            if controller.listing is None:
                controller.ensure_listing()
            else:
                controller.start_checks()       # a file may have changed; cached when not
        self.refresh()

    # -- reading -----------------------------------------------------------------------------
    def keys(self):
        return [spec.key for spec in self.specs]

    def row_state(self, key):
        return self._states[key]

    def status_label(self, key):
        return self._cells[key].label

    def status_text(self, key):
        return self._cells[key].label.text()

    def bar(self, key):
        return self._cells[key].bar

    def button(self, key):
        return self._buttons[key]

    def in_use_key(self):
        """The catalogue key of the model the field's path resolves to, or None."""
        choice = models.resolve_model(self.path_value())
        return models.catalogue_key(choice.path) if choice.path else None

    def state_of(self, spec, in_use):
        controller, key = self.controller, spec.key
        check = controller.check(key) if controller is not None else None
        if controller is not None and controller.download_key == key:
            return 'downloading'
        if controller is not None and controller.error(key):
            return 'failed'
        if isinstance(check, models.LocalCheck) and check.state == 'mismatch':
            return 'mismatch'
        if key == in_use:
            return 'in_use'
        if check == 'verifying':
            return 'verifying'
        if models.local_candidates(_catalogue_remote(spec)):
            return 'downloaded'
        return 'absent'

    def local_path(self, spec):
        """The file 「使用」 puts into the field: the verified one, else the first found."""
        check = self.controller.check(spec.key) if self.controller is not None else None
        if isinstance(check, models.LocalCheck) and check.state == 'verified' and check.path:
            return check.path
        found = models.local_candidates(_catalogue_remote(spec))
        return found[0] if found else None

    # -- showing -----------------------------------------------------------------------------
    def refresh(self):
        controller = self.controller
        in_use = self.in_use_key()
        can_download = controller is not None and controller.can_download()
        for r, spec in enumerate(self.specs):
            state = self._states[spec.key] = self.state_of(spec, in_use)
            self.table.set_text(r, 1, self.size_text(spec))
            self._show_state(spec, state)
            self._show_button(spec, state, can_download)
        reason = None
        if controller is None:
            reason = tr(NO_CONTROLLER)
        elif controller.list_error:
            reason = controller.list_error
        self.message.setText(reason or '')
        self.message.setVisible(bool(reason))
        folder = self.folder()
        self.folder_label.set_full_text(tr(FOLDER).format(folder=folder))
        self.folder_label.setToolTip(folder)
        self._fit_columns()

    def _fit_columns(self):
        """The name and size columns as wide as their widest cell unwrapped (as the 狀態 page's
        item column, #53): a column of Ignored-policy cells otherwise shrinks until a short
        name like 「r3.2 q8_0」 breaks in two. Follows the font, the scale and the language."""
        grid = self.table.findChild(QGridLayout)
        for column in (0, 1):
            width = 0
            for cell in [self.table.header_cell(column)] + [
                    self.table.cell(r, column) for r in range(self.table.row_count())]:
                wrapped = cell.wordWrap()
                cell.setWordWrap(False)
                width = max(width, cell.sizeHint().width())
                cell.setWordWrap(wrapped)
            grid.setColumnMinimumWidth(column, width)

    def size_text(self, spec):
        from whisperwriter.update_ui import human_size
        remote = self.controller.remote(spec.key) if self.controller is not None else None
        if remote is not None and remote.size:
            return human_size(remote.size)
        found = models.local_candidates(_catalogue_remote(spec))
        if found:
            try:
                return human_size(os.path.getsize(found[0]))
            except OSError:
                pass
        return DASH

    def _show_state(self, spec, state):
        cell = self._cells[spec.key]
        tip = ''
        if state == 'downloading':
            done, total = self.controller.progress(spec.key) or (0, 0)
            if total:
                percent = 100.0 * done / total
                text = tr(DOWNLOADING).format(percent=int(percent))
                cell.bar.set_percent(percent)
            else:
                text = tr(DOWNLOADING_START)
                cell.bar.set_percent(0)
            cell.bar.show()
        else:
            text = tr(STATE_TEXT[state])
            cell.bar.hide()
            if state == 'failed':
                tip = self.controller.error(spec.key)
            elif state == 'mismatch':
                tip = tr(MISMATCH_TIP)
        cell.label.setText(text)
        cell.label.setToolTip(tip)

    def _show_button(self, spec, state, can_download):
        button = self._buttons[spec.key]
        if state == 'in_use':
            button.hide()
            return
        button.show()
        if state == 'downloading':
            button.setText(tr(CANCEL))
            button.setEnabled(True)
            button.setToolTip('')
            self._style(button, primary=False, download=False)
        elif state in ('downloaded', 'verifying'):
            button.setText(tr(USE))
            button.setEnabled(state == 'downloaded')
            button.setToolTip(tr(USE_TIP))
            self._style(button, primary=False, download=False)
        else:                                   # absent, mismatch, failed
            button.setText(tr(DOWNLOAD))
            busy = self.controller is not None and self.controller.downloading
            button.setEnabled(can_download and not busy)
            button.setToolTip('' if can_download else self.message.text())
            self._style(button, primary=spec.recommended and state == 'absent', download=True)

    @staticmethod
    def _style(button, primary, download):
        theme.mark(button, PRIMARY_VARIANT if primary else None)
        if download:
            side = max(1, button.fontInfo().pixelSize())
            colour = theme.BUTTON_TEXT_INVERTED if primary else theme.BUTTON_TEXT
            button.setIcon(icons.icon('download-simple', side, qcolor(colour),
                                      button.devicePixelRatioF()))
            button.setIconSize(QSize(side, side))
        else:
            button.setIcon(QIcon())

    # -- actions -----------------------------------------------------------------------------
    def act(self, key):
        state = self._states.get(key)
        spec = next(s for s in self.specs if s.key == key)
        if state == 'downloading':
            self.controller.cancel()
        elif state in ('absent', 'mismatch', 'failed'):
            if self.controller is not None:
                self.controller.download(key)
        elif state == 'downloaded':
            path = self.local_path(spec)
            if path:
                self.useRequested.emit(path)
        self.refresh()

    def folder(self):
        controller = self.controller
        return controller.models_dir() if controller is not None else models.models_dir()

    def open_folder(self):
        folder = self.folder()
        try:
            os.makedirs(folder, exist_ok=True)
        except OSError as e:
            print(f'Cannot create the models folder {folder}: {e}')
        QDesktopServices.openUrl(QUrl.fromLocalFile(folder))


# -- the panels a setting may declare (`ui(panel=...)`) ------------------------------------------

def attach_model_list(setting):
    """The model list for `setting` (a path setting): 「使用」 sets the field's value as a user
    edit, and the list follows every change of the field. The settings window places it right
    after the field, as a block of its own (it is not part of the field, so the field's hover
    and focus highlight stays on the path input), and shows or hides it with the field."""
    panel = ModelList(path_value=setting.peek)
    panel.setObjectName(f'{setting.prefix}_model_list')
    margins = setting.field.layout().contentsMargins()
    panel.layout().setContentsMargins(margins.left(), 0, margins.right(), 0)
    panel.useRequested.connect(lambda path: setting.widget.set_value(path, user=True))
    for signal in setting.changed_signals():
        signal.connect(panel.refresh)
    panel.set_controller(getattr(setting.window, 'model_controller', None))
    return panel


PANELS = {'model_list': attach_model_list}


def attach(name, setting):
    """The panel `name` under `setting`, or None for a name nobody defined."""
    build = PANELS.get(name)
    return build(setting) if build is not None else None
