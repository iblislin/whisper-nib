# Copyright 2026 Iblis Lin <iblis@apache.org>
# SPDX-License-Identifier: Apache-2.0
"""
What the live preview still needs (#235): a warning message right under its switch.

    ⬤━ 錄音時即時預覽（Whisper）
    ┌──────────────────────────────────────────────────────────┐
    │ 即時預覽目前不能用                                        │
    │ 即時預覽還需要模型 r7.1 的一個檔案…聽寫功能照常運作。     │
    │ [下載預覽檔（47.2 MB）]                                   │
    └──────────────────────────────────────────────────────────┘

The switch is on by default, always shown and never greyed, so that people learn that the preview
exists. While it is on and the preview cannot run with what the window shows, this message says why
in plain words and has the one button that helps, when a click can help:

    a file is missing      「下載…」; then the download itself, fomantic-qt's DownloadRow with 「取消」,
                           or the reason it failed with 「重試」. It is update_ui.ModelController's
                           download, the one of the model list's row, with its checks
    another model          「改用 r7.1 q8_0」 puts that file into the model path field, as the list's
                           「使用」 does: an edit, in effect after 套用
    the status window      「開啟狀態視窗」 switches that setting on: an edit too

The reason comes from one function, whispercpp_preview.need(). It looks at files, so it runs on a
worker thread: when the switch comes into view, when a value it depends on changes, when a download
starts or ends and when the engine changed (`engine_changed`, from main.py). Progress changes only the
bar. Showing the page asks GitHub nothing: the size in the button is the listing's when the model list
has one, else the catalogue's.

A setting gets this block by declaring `ui(panel='preview_needs')` (ui/model_list.py PANELS).
"""
import logging
import threading

from fomantic_qt.contrib.download import DownloadRow, format_size
from PySide6.QtCore import Signal
from PySide6.QtWidgets import QVBoxLayout, QWidget

from whispernib import models
from whispernib import whispercpp_preview as preview
from whispernib.i18n import QT_TRANSLATE_NOOP, join_sentences, translate
from whispernib.ui.block_glide import ClickGuard
from whispernib.ui.widgets.buttons import Button
from whispernib.ui.widgets.message import Message
from whispernib.ui.widgets.worker_relay import WorkerRelay

log = logging.getLogger('whisper_stream')

TITLE = QT_TRANSLATE_NOOP('preview_needs', 'The live preview cannot run at the moment')
DOWNLOAD_PREVIEW = QT_TRANSLATE_NOOP('preview_needs', 'Download the preview file ({size})')
DOWNLOAD_AGAIN = QT_TRANSLATE_NOOP('preview_needs', 'Download it again ({size})')
DOWNLOAD_MODEL = QT_TRANSLATE_NOOP('preview_needs', 'Download {model}')
DOWNLOAD_MODEL_SIZE = QT_TRANSLATE_NOOP('preview_needs', 'Download {model} ({size})')
USE_MODEL = QT_TRANSLATE_NOOP('preview_needs', 'Switch to {model}')
USE_MODEL_TIP = QT_TRANSLATE_NOOP(
    'preview_needs', 'Put this model into Model path on the Model options page; it is used once you apply '
                     'the settings')
SHOW_LABEL = QT_TRANSLATE_NOOP('preview_needs', 'Show the status window')
SHOW_LABEL_TIP = QT_TRANSLATE_NOOP(
    'preview_needs', 'Switch on "Show status window"; it is used once you apply the settings')
# #274: why the bar begins again at zero
FELL_BACK = QT_TRANSLATE_NOOP(
    'preview_needs', 'The packed file could not be used, so the original is being downloaded.')
# #246: the file waits for the downloads before it
LEAVE_QUEUE = QT_TRANSLATE_NOOP('preview_needs', 'Cancel the queued download')
QUEUED_TIP = QT_TRANSLATE_NOOP(
    'preview_needs', 'In the download queue: it starts when the files before it are done.')

SETTING = 'misc.whisper_stream_preview'
LABEL_SETTING = 'misc.status_indicator'
PATH_SETTING = 'model_options.whispercpp.model_path'
# every setting the answer depends on, besides the engine and the files
READS = (SETTING, LABEL_SETTING, 'model_options.use_api', 'model_options.local.backend',
         'model_options.common.language', PATH_SETTING, 'model_options.whispercpp.device',
         'model_options.whispercpp.stream_precision')


def tr(text):
    return translate('preview_needs', text)


class _Shown(QWidget):
    """An empty child of the setting's field that says when the field comes into view."""
    shown = Signal()

    def __init__(self, parent):
        super().__init__(parent)
        self.setMaximumSize(self.minimumSize())     # nothing at all: it covers no part of the field

    def showEvent(self, event):
        super().showEvent(event)
        self.shown.emit()


def _read(options, preview_on, label_on, facts, relay):
    """Worker thread: the Need for plain values. It holds no widget and no engine."""
    try:
        relay.deliver(preview.need(options, preview_on, label_on, facts))
    except Exception:      # noqa: BLE001 -- no answer means no message, never a broken page
        log.exception('whisper stream: could not find out what the preview needs')
        relay.deliver(None)


class PreviewNeeds(QWidget):
    """The block; hidden, and taking no place, while there is nothing to say."""

    def __init__(self, setting):
        super().__init__()
        self._window, self._field = setting.window, setting.field
        self.controller = None
        self.engine = lambda: None      # -> the running engine (set_engine_provider)
        self.needed = None              # the last whispercpp_preview.Need
        self._text = ''
        self._asked = None              # the key whose download was started here
        self._reading = self._again = False
        self._fell_back = False         # the message says that the download began again (#274)
        layout = QVBoxLayout(self)
        margins = self._field.layout().contentsMargins()
        layout.setContentsMargins(margins.left(), 0, margins.right(), 0)
        self.message = Message(tr(TITLE), '', variant='warning')
        self.message.setObjectName('preview_needs_message')
        self.button = Button('', 'primary')
        self.button.setObjectName('preview_needs_button')
        self.button.setAutoDefault(False)
        self.button.clicked.connect(self.act)
        self.message.add_action(self.button)
        self.download = DownloadRow({
            'waiting': translate('app_window', 'Connecting…'),
            'downloaded': translate('app_window', 'Downloaded'),
            'checking': translate('app_window', 'Checking the file…'),
            'cancel': translate('app_window', 'Cancel'),
            'retry': translate('app_window', 'Retry')}, color='primary', percent_position='center')
        self.download.setObjectName('preview_needs_download')
        self.download.cancelRequested.connect(self.cancel)
        self.download.retryRequested.connect(self.act)
        self.message.actions.insertWidget(0, self.download, 1)
        self.download.hide()
        layout.addWidget(self.message)
        self._relay = WorkerRelay()
        self._relay.ready.connect(self._answered)
        self._shown = _Shown(self._field)
        self._shown.shown.connect(self.read)

    # -- wiring ------------------------------------------------------------------------------
    def wire(self):
        """Follow the settings it reads: the window calls this once all of them are built."""
        for path in READS:
            other = self._window.settings.get(path)
            for signal in other.changed_signals() if other is not None else ():
                signal.connect(self.read)

    def set_controller(self, controller):
        """The update_ui.ModelController that downloads (None: nothing does)."""
        old, self.controller = self.controller, controller
        if old is not None:
            for signal, slot in self._slots(old):
                try:
                    signal.disconnect(slot)
                except (RuntimeError, TypeError):
                    pass
        if controller is not None:
            for signal, slot in self._slots(controller):
                signal.connect(slot)
        self._show()

    def _slots(self, controller):
        return ((controller.rowChanged, self._row_changed), (controller.stateChanged, self.read),
                (controller.listingChanged, self._show))

    def set_engine_provider(self, provider):
        self.engine = provider

    def engine_changed(self):
        self.read()

    # -- finding out ---------------------------------------------------------------------------
    def read(self, *_):
        """Ask what is needed now, on a worker; nothing while the page is not in view (it asks
        when it comes into view). One question at a time, and the last state is always asked."""
        if not self._field.isVisible():
            return
        self._show()                    # what is known from memory: a download that has begun
        if self._reading:
            self._again = True
            return
        self._reading, self._again = True, False
        value = self._window.shown_value
        options = {}
        for path in READS:
            section, *keys = path.split('.')
            if section == 'model_options':
                node = options
                for key in keys[:-1]:
                    node = node.setdefault(key, {})
                node[keys[-1]] = value(path)
        threading.Thread(
            target=_read, daemon=True, name='preview-needs',
            args=(options, value(SETTING) is True, value(LABEL_SETTING) is not False,
                  preview.engine_facts(self.engine()), self._relay)).start()

    def _answered(self, needed):
        self._reading = False
        if self._again:                 # a value changed meanwhile: this answer is an old one
            self.read()
            return
        if needed is None or needed.fix is None or needed.fix.key != self._asked:
            self._asked = None
        self.needed = needed
        self._show(answered=True)

    # -- showing -------------------------------------------------------------------------------
    def wanted(self):
        """Whether there is something to say, so whether the block takes a place on the page."""
        return bool(self._text)

    def _key(self):
        """The file the button downloads, or None."""
        fix = self.needed.fix if self.needed is not None else None
        return fix.key if fix is not None and fix.kind == preview.FIX_DOWNLOAD else None

    def _show(self, answered=False):
        """Bring the message up to date with the last answer and the controller; no I/O."""
        text = preview.need_text(self.needed) if self.needed is not None else ''
        fix, key, controller = self.needed.fix if text else None, self._key(), self.controller
        cannot = ''
        if key is not None:
            cannot = '' if controller is None else controller.cannot_download_text()
            if cannot:
                text = join_sentences((text, cannot))
        self._fell_back = controller is not None and key is not None and controller.fell_back(key)
        if self._fell_back:
            text = join_sentences((text, tr(FELL_BACK)))
        if text != self._text:
            self._text = text
            self.message.setText(text)
        self._show_download(key, answered)
        by_hand = key is not None and (controller is None or bool(cannot))
        shown = fix is not None and not by_hand and self.download.isHidden()
        if shown:
            self._show_button(fix)
        self.button.setVisible(shown)
        self.message.actions_widget.setVisible(shown or not self.download.isHidden())
        self.setVisible(self.wanted() and not self._field.isHidden())

    def _show_download(self, key, answered):
        """The download row: while the file comes, and when that failed. After the last byte it
        stays until the next answer says what is missing now."""
        controller, row = self.controller, self.download
        running = key is not None and controller is not None and controller.download_key == key
        failure = None
        if key is not None and controller is not None and not running:
            failure = controller.error(key) or (
                controller.list_error if key == self._asked else None)
        if running:
            if row.isHidden() or row.state not in ('waiting', 'running', 'checking'):
                row.set_waiting()
            self._show_progress(key)
        elif failure:
            if row.state != 'failed' or row.text() != failure:
                row.set_failed(failure)
        elif row.isHidden() or not (answered or self._queued(key)):
            return
        shown = bool(running or failure)
        row.setVisible(shown)
        # the row takes the whole width; a button alone stays at the left
        self.message.actions.setStretch(self.message.actions.count() - 1, 0 if shown else 1)

    def _show_progress(self, key):
        done, total = self.controller.progress(key) or (0, 0)
        if self.controller.retrying(key):           # #274: 「連線中…」 until bytes come again
            if self.download.state != 'waiting':
                self.download.set_waiting()
        elif total and done >= total:
            if self.download.state != 'checking':
                self.download.set_bytes(done, total)
                self.download.set_checking()
        elif done:
            self.download.set_bytes(done, total)

    def _show_button(self, fix):
        button, tip, icon = self.button, '', None
        asset = models.asset_by_key(fix.key) if fix.key is not None else None
        if fix.kind == preview.FIX_LABEL:
            text, tip = tr(SHOW_LABEL), tr(SHOW_LABEL_TIP)
        elif fix.kind == preview.FIX_USE:
            text, tip = tr(USE_MODEL).format(model=models.short_name(asset)), tr(USE_MODEL_TIP)
        elif self._queued(fix.key):
            text, tip = tr(LEAVE_QUEUE), tr(QUEUED_TIP)
        else:
            icon = 'download-simple'
            remote = self.controller.remote(fix.key)
            size = (remote.size if remote is not None else 0) or getattr(asset, 'size', 0)
            if models.is_adapter(asset):
                again = self.needed.state.reason == preview.ADAPTER_REFUSED
                text = tr(DOWNLOAD_AGAIN if again else DOWNLOAD_PREVIEW).format(
                    size=format_size(size))
            elif size:
                text = tr(DOWNLOAD_MODEL_SIZE).format(model=models.short_name(asset),
                                                      size=format_size(size))
            else:
                text = tr(DOWNLOAD_MODEL).format(model=models.short_name(asset))
        if text != button.text():
            button.setText(text)
            button.setAccessibleName(text)
            button.set_icon(icon)
        button.setToolTip(tip)

    def _queued(self, key):
        queued = getattr(self.controller, 'queued', None)
        return key is not None and queued is not None and queued(key)

    def _row_changed(self, key):
        """The controller has news of one file. Its progress moves the bar and nothing else."""
        if key != self._key():
            return
        if (self.controller.download_key == key and not self.download.isHidden()
                and self.controller.fell_back(key) == self._fell_back):
            self._show_progress(key)
        else:
            self._show()

    # -- the button ------------------------------------------------------------------------------
    def act(self):
        """Do the one thing that helps: a click is the only way anything is downloaded."""
        fix = self.needed.fix if self.needed is not None else None
        if fix is None:
            return
        if fix.kind == preview.FIX_DOWNLOAD:
            if self._queued(fix.key):
                self.controller.cancel(fix.key)
            elif self.controller is not None:
                self._asked = fix.key
                self.controller.download(fix.key)
                ClickGuard(self)    # #473: 「取消」 may be under the pointer now, and a double click goes on
        elif fix.kind == preview.FIX_USE:
            self._window.settings[PATH_SETTING].widget.set_value(fix.path, user=True)
        else:
            self._window.settings[LABEL_SETTING].widget.setChecked(True)

    def cancel(self):
        if self.controller is not None and self.controller.download_key == self._key():
            self.controller.cancel()


def attach(setting):
    """The block for `setting` (the live preview's switch)."""
    panel = PreviewNeeds(setting)
    panel.setObjectName(f'{setting.prefix}_needs')
    panel.set_controller(getattr(setting.window, 'model_controller', None))
    return panel
