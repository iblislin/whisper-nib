# Copyright 2026 Iblis Lin <iblis@apache.org>
# SPDX-License-Identifier: Apache-2.0
"""
The 「狀態」 page (rc.5 item 21): what is not a setting.

A Fomantic table of the listening key (the keycaps that used to sit in the window header),
the recognition mode, the model, the device it computes on, the live memory of THIS program
(src/resources.py), the GPU memory (dedicated and shared in separate rows) and the last
transcription's duration.

Memory is a tree (0.2.1 #8): a total row, then one indented row per process (WhisperWriter and
its whisper-server child), each with its share of the total as a `ui tiny progress` bar in the
third column. The GPU rows are the same. The rows under a total come and go with the processes,
so the table is rebuilt only when that structure changes; a refresh with the same structure
only changes texts and bars.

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
import transcription_timing
from semantic_qt import Message, Progress, Table
from semantic_qt.stylesheet import PRIMARY_VARIANT, ROLE
from ui import theme
from ui.activity_heatmap import ActivityHeatmap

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
HEADER_SHARE = QT_TRANSLATE_NOOP('status_page', 'Share')
APP_NAME = 'WhisperWriter'      # the program's own name is not translated
GPU_NOT_USED = QT_TRANSLATE_NOOP('status_page', 'GPU not used')
RELOADING = QT_TRANSLATE_NOOP('status_page', 'Reloading the engine…')
# #51: the run's first load is not a reload
LOADING = QT_TRANSLATE_NOOP('status_page', 'Loading the model…')
# rc.5 item 22: the app-only install has no model until one is downloaded
NO_MODEL = QT_TRANSLATE_NOOP('status_page', 'No model downloaded yet')
DOWNLOAD_MODEL = QT_TRANSLATE_NOOP('status_page', 'Download model')
# 0.2.1 #13 (design section 7.4): a model's recommendations, never a modal and never at 0 rows
MODEL_REVIEW_OPEN = QT_TRANSLATE_NOOP('status_page', 'Review')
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


def share(part, total):
    """`part` as a percentage of `total` (0 when there is no total), for the share bar."""
    return 0.0 if not total else max(0.0, min(100.0, 100.0 * part / total))


def process_label(process, app_pid):
    """The row label of a process: WhisperWriter itself, or a child by its program name
    (whisper-server.exe -> whisper-server)."""
    if process.pid == app_pid:
        return APP_NAME
    name = process.name or str(process.pid)
    return name[:-4] if name.lower().endswith('.exe') else name


def last_transcription_text(seconds, audio_s):
    """「最近一次轉寫」: the wall time, and when the recording's length is known the time of one
    started 30 s window (transcription_timing: a 5 s clip is one window)."""
    if seconds is None:
        return DASH
    per_window = transcription_timing.per_window(seconds, audio_s)
    if per_window is None:
        return translate('status_page', '{seconds:.1f} s').format(seconds=seconds)
    return translate('status_page', '{seconds:.1f} s (recording {audio:.1f} s, '
                                    '{windows} × 30 s → {per_window:.1f} s per window)').format(
        seconds=seconds, audio=audio_s, windows=transcription_timing.window_count(audio_s),
        per_window=per_window)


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
    # the 「檢視」 button of the recommended-settings notice (#13): main.py opens the review
    modelReviewRequested = Signal()

    def __init__(self, parent=None):
        super().__init__(parent)
        base = _base(self)
        self._facts = lambda: {}
        self._sampler = None
        self._model_missing = None      # what the download button is currently styled for
        self._model_percent = None      # the model row's bar: the read stage of a first load (#51)
        layout = QVBoxLayout(self)
        layout.setSpacing(theme.px(theme.FIELD_MARGIN_EM, base))
        self.reloading_message = Message(None, tr(RELOADING), variant='info')
        self.reloading_message.hide()
        layout.addWidget(self.reloading_message)
        # No model is a normal state (rc.5 item 22): say so, and offer the way out
        self.no_model_message = Message(None, tr(NO_MODEL), variant='warning')
        self.no_model_message.hide()
        layout.addWidget(self.no_model_message)
        # #13: the model in use recommends settings the user has not reviewed yet
        self.review_message = Message(None, '', variant='info')
        self.review_message.setObjectName('status_model_review')
        self.review_message.content.setTextFormat(Qt.PlainText)    # a model id from a file name
        self.review_button = QPushButton(tr(MODEL_REVIEW_OPEN))
        self.review_button.setObjectName('status_model_review_button')
        theme.mark(self.review_button, PRIMARY_VARIANT)
        self.review_button.clicked.connect(self.modelReviewRequested)
        self.review_message.add_action(self.review_button)
        self.review_message.hide()
        layout.addWidget(self.review_message)

        self.table = Table([tr(HEADER_ITEM), tr(HEADER_CONTENT), tr(HEADER_SHARE)],
                           stretch=(3, 5, 3))
        self.dot = StatusDot()
        self.keys = KeyCaps()
        self.listening = QWidget()
        row = QHBoxLayout(self.listening)
        row.setContentsMargins(0, 0, 0, 0)
        row.setSpacing(theme.px(theme.LABEL_ICON_GAP_EM, base))
        row.addWidget(self.dot, 0, Qt.AlignVCenter)
        row.addWidget(self.keys, 1, Qt.AlignVCenter)
        self.keys.setToolTip(translate('status_page', 'Press the recording hotkey to start dictating.'))
        # What the rows say, by key; the rows under a total (a process) are added by
        # show_snapshot as (key, label, text, share) in `_children[total key]`.
        self._texts = {}
        self._children = {'memory': [], 'gpu_dedicated': [], 'gpu_shared': []}
        self._built = None          # [(key, label, indent, has_bar)] the table was built from
        self._row_of = {}           # key -> table row
        self._bars = {}             # key -> its tiny Progress
        self._sync()
        layout.addWidget(self.table)
        buttons = QHBoxLayout()
        self.download_button = QPushButton(tr(DOWNLOAD_MODEL))
        self.download_button.setObjectName('status_download_model_button')
        self.download_button.clicked.connect(self.downloadModelRequested)
        buttons.addWidget(self.download_button)
        buttons.addStretch(1)
        layout.addLayout(buttons)
        # #16: the dictation calendar under the table, the last 365 days
        self.heatmap = ActivityHeatmap()
        layout.addWidget(self.heatmap)
        layout.addStretch(1)

        self.timer = QTimer(self)
        self.timer.setInterval(REFRESH_MS)
        self.timer.timeout.connect(self._tick)

    def set_model_review(self, model, count):
        """「<model> 有 N 項建議設定」 with a 「檢視」 button; nothing at all when there is no row to
        review (design section 7.4)."""
        if not model or count <= 0:
            self.review_message.hide()
            return
        self.review_message.setText(
            translate('status_page', '%n recommended setting(s) for {model}', '', count)
            .format(model=model))
        self.review_message.show()

    # -- wiring ------------------------------------------------------------------------------
    def set_facts_provider(self, provider):
        self._facts = provider

    def set_sampler(self, sampler):
        self._sampler = sampler
        sampler.sampled.connect(self.show_snapshot)

    def set_activity_source(self, source):
        """`source()` -> {iso date: counters} (daily_stats.DailyStats.snapshot), called on the
        heatmap's worker thread."""
        self.heatmap.set_source(source)

    def set_listening_keys(self, activation_key):
        self.keys.set_chords(activation_key)

    def set_reloading(self, reloading, first=False):
        self.reloading_message.setText(tr(LOADING if first else RELOADING))
        self.reloading_message.setVisible(bool(reloading))

    # -- showing -----------------------------------------------------------------------------
    def _wanted(self):
        """[(key, label, indent, has_bar)]: the rows the table should have now."""
        labels = (('listening', ROW_LISTENING), ('mode', ROW_MODE), ('model', ROW_MODEL),
                  ('device', ROW_DEVICE), ('memory', ROW_MEMORY),
                  ('gpu_dedicated', ROW_GPU_DEDICATED), ('gpu_shared', ROW_GPU_SHARED),
                  ('last', ROW_LAST))
        rows = []
        for key, label in labels:
            rows.append((key, tr(label), 0, key == 'model' and self._model_percent is not None))
            rows += [(child, name, 1, share is not None)
                     for child, name, _text, share in self._children.get(key, ())]
        return rows

    def _sync(self):
        """Make the table agree with `_texts` / `_children`: rebuilt when the rows (or which of
        them carry a bar) changed, otherwise only the texts and bars are updated in place."""
        for key, children in self._children.items():
            for child, _name, text, _share in children:
                self._texts[child] = text
        wanted = self._wanted()
        if wanted != self._built:
            self._rebuild(wanted)
            return
        for key, _label, _indent, _bar in wanted:
            if key != 'listening':
                self.table.set_text(self._row_of[key], 1, self._texts.get(key, DASH))
        for children in self._children.values():
            for child, _name, _text, share in children:
                if share is not None:
                    self._bars[child].set_percent(share)
                    self._bars[child].setToolTip(f'{share:.0f} %')
        if self._model_percent is not None and 'model' in self._bars:
            self._bars['model'].set_percent(self._model_percent)
            self._bars['model'].setToolTip(f'{self._model_percent:.0f} %')

    def _rebuild(self, wanted):
        shares = {child: share for children in self._children.values()
                  for child, _n, _t, share in children}
        shares['model'] = self._model_percent
        # the table deletes the widgets of the rows it drops, the keycaps must survive that
        self.listening.setParent(None)
        self._bars, rows = {}, []
        for key, label, _indent, has_bar in wanted:
            bar = ''
            if has_bar:
                bar = Progress(animated=False, tiny=True)
                bar.set_percent(shares[key])
                bar.setToolTip(f'{shares[key]:.0f} %')
                self._bars[key] = bar
            rows.append((label, self.listening if key == 'listening' else self._texts.get(key, DASH),
                         bar))
        self.table.set_rows(rows, indents=[indent for _k, _l, indent, _b in wanted])
        self._built = wanted
        self._row_of = {key: r for r, (key, _l, _i, _b) in enumerate(wanted)}

    def _set(self, key, text):
        self._texts[key] = text
        if key in self._row_of:
            self.table.set_text(self._row_of[key], 1, text)

    def refresh_facts(self):
        """The cheap rows, from main.py (GUI thread)."""
        facts = self._facts() or {}
        self.set_listening_keys(facts.get('activation_key'))
        self._set('mode', facts.get('mode') or DASH)
        missing = bool(facts.get('model_missing'))
        # While the first engine loads, the row says which stage it is in (#51); the read stage
        # also carries the bar. No bar and no figure otherwise: nothing here is an estimate.
        stage = None if missing else facts.get('load_stage_text')
        percent = facts.get('load_percent') if stage else None
        self._set('model', stage or (tr(NO_MODEL) if missing else facts.get('model') or DASH))
        if percent != self._model_percent:
            self._model_percent = percent
            self._sync()
        self.no_model_message.setVisible(missing)
        # the main action while there is no model; a plain button once there is one (another
        # model can still be fetched)
        if missing != self._model_missing:
            self._model_missing = missing
            theme.mark(self.download_button, PRIMARY_VARIANT if missing else '')
        self._set('device', facts.get('device') or DASH)
        self._set('last', last_transcription_text(facts.get('last_transcription_s'),
                                                  facts.get('last_audio_s')))
        self.set_reloading(facts.get('reloading'), first=bool(facts.get('first_load')))

    def show_snapshot(self, snapshot):
        """The measured rows: a total, and under it one row per process with its share."""
        ram = snapshot.ram
        names = {}
        if ram is None:
            self._set('memory', unavailable(snapshot.ram_reason or 'sample_failed'))
            self._children['memory'] = []
        else:
            names = {p.pid: process_label(p, ram.app_pid) for p in ram.processes}
            self._set('memory', resources.format_bytes(ram.total))
            self._children['memory'] = [
                (f'memory:{p.pid}', names[p.pid], resources.format_bytes(p.rss),
                 share(p.rss, ram.total)) for p in ram.processes]
        gpu = snapshot.gpu
        if gpu.state == resources.GPU_OK:
            self._gpu_rows('gpu_dedicated', gpu.dedicated, gpu.dedicated_by_pid, names)
            self._gpu_rows('gpu_shared', gpu.shared, gpu.shared_by_pid, names)
        elif gpu.state == resources.GPU_UNUSED:
            for key in ('gpu_dedicated', 'gpu_shared'):
                self._set(key, tr(GPU_NOT_USED))
                self._children[key] = []
        else:
            text = unavailable(gpu.reason, gpu.detail)
            for key in ('gpu_dedicated', 'gpu_shared'):
                self._set(key, text)
                self._children[key] = []
        self._sync()

    def _gpu_rows(self, key, total, by_pid, names):
        """One GPU section: its total, and a row per process when the source gave per-process
        figures (NVML has none for the shared memory: a dash, no rows). A process the source
        lists no instance for holds none (0 MB); one whose figure the driver hides says so."""
        self._set(key, resources.format_bytes(total))
        children = []
        if by_pid is not None and total is not None:
            for pid, name in names.items():
                used = by_pid.get(pid, 0)
                if used is None:
                    children.append((f'{key}:{pid}', name,
                                     unavailable('nvml_no_per_process'), None))
                else:
                    children.append((f'{key}:{pid}', name, resources.format_bytes(used),
                                     share(used, total)))
        self._children[key] = children

    # -- refreshing only while visible -------------------------------------------------------
    def _tick(self):
        if self.window().isMinimized():
            return
        self.refresh_facts()
        if self._sampler is not None:
            self._sampler.request()
        self.heatmap.refresh()

    def showEvent(self, event):
        super().showEvent(event)
        self.refresh_facts()
        if self._sampler is not None:
            self._sampler.request()
        self.timer.start()

    def hideEvent(self, event):
        self.timer.stop()
        super().hideEvent(event)
