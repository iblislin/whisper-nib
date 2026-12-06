# Copyright 2026 Iblis Lin <iblis@apache.org>
# SPDX-License-Identifier: Apache-2.0
"""
The 「狀態」 page (rc.5 item 21): what is not a setting.

A Fomantic table of the listening key (the keycaps that used to sit in the window header),
the recognition mode, the model, the device it computes on, the live memory of THIS program
(the app process plus its whisper-server child, summed -- src/resources.py), the GPU memory
(dedicated and shared in separate rows) and the last transcription's duration.

The cheap facts come from `main.py` through `set_facts_provider(callable)` and are read on the
GUI thread. The memory figures are measured by `ResourceSampler` on one worker thread
(a PDH collect can take hundreds of milliseconds) and come back as a signal; the page asks
for one every `REFRESH_MS` while it is visible -- not while another page is shown, the window
is hidden or minimised.
"""
import threading
from concurrent.futures import ThreadPoolExecutor

from PySide6.QtCore import QObject, Qt, QTimer, Signal
from PySide6.QtWidgets import QHBoxLayout, QLabel, QPushButton, QSizePolicy, QVBoxLayout, QWidget

import config_models
import resources
from i18n import QT_TRANSLATE_NOOP, translate
from key_capture import chord_labels
from semantic_qt import Message, Table
from semantic_qt.stylesheet import PRIMARY_VARIANT, ROLE
from ui import theme

# The refresh interval: decided with the user (rc.5 item 21), not a Fomantic animation.
REFRESH_MS = 2000
DASH = '—'

# English source texts (context 'status_page'), shown through tr().
TITLE = QT_TRANSLATE_NOOP('status_page', 'Status')
ROW_LISTENING = QT_TRANSLATE_NOOP('status_page', 'Listening')
ROW_MODE = QT_TRANSLATE_NOOP('status_page', 'Recognition')
ROW_MODEL = QT_TRANSLATE_NOOP('status_page', 'Model')
ROW_DEVICE = QT_TRANSLATE_NOOP('status_page', 'Compute device')
ROW_MEMORY = QT_TRANSLATE_NOOP('status_page', 'Memory')
ROW_GPU_DEDICATED = QT_TRANSLATE_NOOP('status_page', 'GPU memory (dedicated)')
ROW_GPU_SHARED = QT_TRANSLATE_NOOP('status_page', 'GPU memory (shared)')
ROW_LAST = QT_TRANSLATE_NOOP('status_page', 'Last transcription')
HEADER_ITEM = QT_TRANSLATE_NOOP('status_page', 'Item')
HEADER_CONTENT = QT_TRANSLATE_NOOP('status_page', 'Content')
GPU_NOT_USED = QT_TRANSLATE_NOOP('status_page', 'GPU not used')
RELOADING = QT_TRANSLATE_NOOP('status_page', 'Reloading the engine…')
# rc.5 item 22: the app-only install has no model until one is downloaded
NO_MODEL = QT_TRANSLATE_NOOP('status_page', 'No model downloaded yet')
DOWNLOAD_MODEL = QT_TRANSLATE_NOOP('status_page', 'Download model')
# Why a figure cannot be had: resources.py's reason codes.
REASONS = {
    'psutil_missing': QT_TRANSLATE_NOOP('status_page', 'the psutil package is not installed'),
    'ram_failed': QT_TRANSLATE_NOOP('status_page', 'the program\'s processes could not be read'),
    'sample_failed': QT_TRANSLATE_NOOP('status_page', 'the measurement failed'),
    'nvml_missing': QT_TRANSLATE_NOOP('status_page', 'the nvidia-ml-py package is not installed'),
    'nvml_init_failed': QT_TRANSLATE_NOOP('status_page',
                                          'the NVIDIA driver could not be loaded ({detail})'),
    'nvml_no_device': QT_TRANSLATE_NOOP('status_page', 'no NVIDIA GPU was found'),
    'nvml_no_per_process': QT_TRANSLATE_NOOP(
        'status_page', 'the driver does not report memory per process'),
    'nvml_failed': QT_TRANSLATE_NOOP('status_page', 'the GPU query failed ({detail})'),
    'pdh_no_counters': QT_TRANSLATE_NOOP(
        'status_page', 'this Windows has no GPU performance counters (no WDDM GPU, or '
                       'Windows older than 10 version 1709)'),
    'pdh_failed': QT_TRANSLATE_NOOP('status_page', 'the GPU query failed ({detail})'),
    'gpu_failed': QT_TRANSLATE_NOOP('status_page', 'the GPU query failed ({detail})'),
    'unsupported': QT_TRANSLATE_NOOP('status_page',
                                     'this platform cannot report GPU memory'),
}


def tr(text):
    return translate('status_page', text)


def reason_text(code, detail=''):
    """A resources.py reason code in the interface language."""
    code = (code or '').split(':', 1)[0]
    source = REASONS.get(code)
    if source is None:
        return code or DASH
    return tr(source).format(detail=detail or code)


def unavailable(code, detail=''):
    return translate('status_page', 'Unavailable: {reason}').format(reason=reason_text(code, detail))


def _base(widget):
    return max(1, widget.fontInfo().pixelSize())


def _label(text, role=None):
    label = QLabel(text)
    label.setTextFormat(Qt.PlainText)
    label.setWordWrap(False)
    if role:
        label.setProperty(ROLE, role)
    return label


class StatusDot(QWidget):
    """Fomantic's `ui empty circular label` (label.css, @emptyCircleSize .5em), green: the
    program is listening. Painted, not a ● glyph (ui-design.md: no glyph icons)."""

    def __init__(self, parent=None):
        super().__init__(parent)
        size = theme.px(theme.EMPTY_CIRCLE_EM, _base(self))
        self.setFixedSize(size, size)

    def paintEvent(self, _event):
        from PySide6.QtGui import QColor, QPainter
        painter = QPainter(self)
        painter.setRenderHint(QPainter.Antialiasing)
        painter.setPen(Qt.NoPen)
        painter.setBrush(QColor(theme.GREEN))
        painter.drawEllipse(self.rect())
        painter.end()


class KeyCaps(QWidget):
    """The activation key(s) as keycaps joined by +, alternatives (comma-separated in the
    configuration) separated by 「或」."""

    def __init__(self, parent=None):
        super().__init__(parent)
        self._layout = QHBoxLayout(self)
        self._layout.setContentsMargins(0, 0, 0, 0)
        self._layout.setSpacing(theme.px(theme.KEYCAP_GAP_EM, _base(self)))
        self.chords = None

    def set_chords(self, activation_key):
        """`activation_key`: the list of chords ('ctrl+shift+space'); a comma-separated string
        is read the same way."""
        chords = config_models.list_items(activation_key)
        if chords == self.chords:
            return
        self.chords = chords
        while self._layout.count():
            widget = self._layout.takeAt(0).widget()
            if widget is not None:
                widget.setParent(None)
                widget.deleteLater()
        for n, chord in enumerate(chords):
            if n:
                self._layout.addWidget(_label(translate('status_page', 'or'), 'key-plus'))
            for m, key in enumerate(chord_labels(chord)):
                if m:
                    self._layout.addWidget(_label('+', 'key-plus'))
                cap = _label(key, 'key')
                # a keycap never shrinks below its text (they were clipped in a 150 % grab)
                cap.setSizePolicy(QSizePolicy.Fixed, QSizePolicy.Fixed)
                self._layout.addWidget(cap)
        self._layout.addStretch(1)


class ResourceSampler(QObject):
    """Runs `ResourceMeter.sample()` on ONE worker thread and emits the Snapshot as `sampled`
    on the GUI thread. The meter is built on that thread too (a PDH query is opened by the
    first sample and kept). A request while a sample is running is dropped."""

    sampled = Signal(object)

    def __init__(self, meter_factory=resources.ResourceMeter, parent=None):
        super().__init__(parent)
        self._factory = meter_factory
        self._meter = None
        self._busy = False
        self._lock = threading.Lock()
        self._executor = ThreadPoolExecutor(max_workers=1, thread_name_prefix='resources')

    def request(self):
        with self._lock:
            if self._busy:
                return
            self._busy = True
        try:
            self._executor.submit(self._work)
        except RuntimeError:        # closed
            with self._lock:
                self._busy = False

    def _work(self):
        try:
            if self._meter is None:
                self._meter = self._factory()
            snapshot = self._meter.sample()
        except Exception as error:
            snapshot = resources.Snapshot(
                None, 'sample_failed',
                resources.GpuUsage(resources.GPU_UNAVAILABLE, reason='gpu_failed',
                                   detail=f'{type(error).__name__}: {error}'))
        with self._lock:
            self._busy = False
        self.sampled.emit(snapshot)

    def close(self):
        """Close the meter on its own thread (the PDH query was opened there) and stop it."""
        def finish():
            if self._meter is not None:
                self._meter.close()
        try:
            self._executor.submit(finish)
        except RuntimeError:
            return
        self._executor.shutdown(wait=True)


class StatusPage(QWidget):
    # the 「下載模型」 button: main.py opens the model list (update_ui.ModelController)
    downloadModelRequested = Signal()

    def __init__(self, parent=None):
        super().__init__(parent)
        base = _base(self)
        self._facts = lambda: {}
        self._sampler = None
        self._model_missing = None      # what the download button is currently styled for
        layout = QVBoxLayout(self)
        layout.setSpacing(theme.px(theme.FIELD_MARGIN_EM, base))
        self.reloading_message = Message(None, tr(RELOADING), variant='info')
        self.reloading_message.hide()
        layout.addWidget(self.reloading_message)
        # No model is a normal state (rc.5 item 22): say so, and offer the way out
        self.no_model_message = Message(None, tr(NO_MODEL), variant='warning')
        self.no_model_message.hide()
        layout.addWidget(self.no_model_message)

        self.table = Table([tr(HEADER_ITEM), tr(HEADER_CONTENT)], stretch=(2, 5))
        self.dot = StatusDot()
        self.keys = KeyCaps()
        listening = QWidget()
        row = QHBoxLayout(listening)
        row.setContentsMargins(0, 0, 0, 0)
        row.setSpacing(theme.px(theme.LABEL_ICON_GAP_EM, base))
        row.addWidget(self.dot, 0, Qt.AlignVCenter)
        row.addWidget(self.keys, 1, Qt.AlignVCenter)
        self.keys.setToolTip(translate('status_page', 'Press the recording hotkey to start dictating.'))
        self._order = ('listening', 'mode', 'model', 'device', 'memory', 'gpu_dedicated',
                       'gpu_shared', 'last')
        labels = {'listening': ROW_LISTENING, 'mode': ROW_MODE, 'model': ROW_MODEL,
                  'device': ROW_DEVICE, 'memory': ROW_MEMORY, 'gpu_dedicated': ROW_GPU_DEDICATED,
                  'gpu_shared': ROW_GPU_SHARED, 'last': ROW_LAST}
        self.table.set_rows([(tr(labels[key]), listening if key == 'listening' else DASH)
                             for key in self._order])
        layout.addWidget(self.table)
        buttons = QHBoxLayout()
        self.download_button = QPushButton(tr(DOWNLOAD_MODEL))
        self.download_button.setObjectName('status_download_model_button')
        self.download_button.clicked.connect(self.downloadModelRequested)
        buttons.addWidget(self.download_button)
        buttons.addStretch(1)
        layout.addLayout(buttons)
        layout.addStretch(1)

        self.timer = QTimer(self)
        self.timer.setInterval(REFRESH_MS)
        self.timer.timeout.connect(self._tick)

    # -- wiring ------------------------------------------------------------------------------
    def set_facts_provider(self, provider):
        self._facts = provider

    def set_sampler(self, sampler):
        self._sampler = sampler
        sampler.sampled.connect(self.show_snapshot)

    def set_listening_keys(self, activation_key):
        self.keys.set_chords(activation_key)

    def set_reloading(self, reloading):
        self.reloading_message.setVisible(bool(reloading))

    # -- showing -----------------------------------------------------------------------------
    def _set(self, key, text):
        self.table.set_text(self._order.index(key), 1, text)

    def refresh_facts(self):
        """The cheap rows, from main.py (GUI thread)."""
        facts = self._facts() or {}
        self.set_listening_keys(facts.get('activation_key'))
        self._set('mode', facts.get('mode') or DASH)
        missing = bool(facts.get('model_missing'))
        self._set('model', tr(NO_MODEL) if missing else facts.get('model') or DASH)
        self.no_model_message.setVisible(missing)
        # the main action while there is no model; a plain button once there is one (another
        # model can still be fetched)
        if missing != self._model_missing:
            self._model_missing = missing
            theme.mark(self.download_button, PRIMARY_VARIANT if missing else '')
        self._set('device', facts.get('device') or DASH)
        seconds = facts.get('last_transcription_s')
        self._set('last', DASH if seconds is None else translate('status_page', '{seconds:.1f} s').format(seconds=seconds))
        self.set_reloading(facts.get('reloading'))

    def show_snapshot(self, snapshot):
        """The measured rows."""
        ram = snapshot.ram
        if ram is None:
            self._set('memory', unavailable(snapshot.ram_reason or 'sample_failed'))
        else:
            parts = ' + '.join(f'{p.name} {resources.format_bytes(p.rss)}' for p in ram.processes)
            self._set('memory', translate('status_page', '{total} ({parts})').format(
                total=resources.format_bytes(ram.total), parts=parts))
        gpu = snapshot.gpu
        if gpu.state == resources.GPU_OK:
            self._set('gpu_dedicated', resources.format_bytes(gpu.dedicated))
            self._set('gpu_shared', resources.format_bytes(gpu.shared))
        elif gpu.state == resources.GPU_UNUSED:
            self._set('gpu_dedicated', tr(GPU_NOT_USED))
            self._set('gpu_shared', tr(GPU_NOT_USED))
        else:
            text = unavailable(gpu.reason, gpu.detail)
            self._set('gpu_dedicated', text)
            self._set('gpu_shared', text)

    # -- refreshing only while visible -------------------------------------------------------
    def _tick(self):
        if self.window().isMinimized():
            return
        self.refresh_facts()
        if self._sampler is not None:
            self._sampler.request()

    def showEvent(self, event):
        super().showEvent(event)
        self.refresh_facts()
        if self._sampler is not None:
            self._sampler.request()
        self.timer.start()

    def hideEvent(self, event):
        self.timer.stop()
        super().hideEvent(event)
