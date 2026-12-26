# Copyright 2026 Iblis Lin <iblis@apache.org>
# SPDX-License-Identifier: Apache-2.0
"""
The 「狀態」 page (rc.5 item 21): what is not a setting.

Two Fomantic tables (0.2.1 #53). The general one has two columns (item, value): the listening
key (the keycaps that used to sit in the window header), the recognition mode, the model, the
device it computes on and the last transcription's duration. Under a 「Memory」 heading the
memory table has three (item, value, share): the live memory of THIS program
(src/whisperwriter/resources.py) and the GPU memory (dedicated and shared in separate rows). The item column
is as wide in both, so the value columns start at one x.

Memory is a tree (0.2.1 #8): a total row, then one indented row per process (WhisperWriter and
its whisper-server child), each with its share of the total as a `ui tiny progress` bar in the
third column. The GPU rows are the same. The rows under a total come and go with the processes,
so a table is rebuilt only when its structure changes; a refresh with the same structure
only changes texts and bars. While the first model load reads the file (#51) the model row's
value cell holds the stage text and a tiny bar.

The cheap facts come from `main.py` through `set_facts_provider(callable)` and are read on the
GUI thread. The memory figures are measured by `ResourceSampler` on one worker thread
(a PDH collect can take hundreds of milliseconds) and come back as a signal; the page asks
for one every `REFRESH_MS` while it is visible -- not while another page is shown, the window
is hidden or minimised.
"""
import threading
from concurrent.futures import ThreadPoolExecutor

from PySide6.QtCore import QObject, Qt, QTimer, Signal
from PySide6.QtWidgets import QHBoxLayout, QLabel, QSizePolicy, QVBoxLayout, QWidget

from whisperwriter.ui.widgets.buttons import Button
from whisperwriter import config_models
from whisperwriter import resources
from whisperwriter.i18n import QT_TRANSLATE_NOOP, translate
from whisperwriter.key_capture import chord_labels
from whisperwriter import transcription_timing
from whisperwriter.ui.widgets.message import Message
from whisperwriter.ui.widgets.header import DividingHeader
from whisperwriter.ui.widgets.table import Block, Table
from whisperwriter.ui.widgets.tiny_progress import TinyProgress
from whisperwriter.ui.widgets.detach import detach
from whisperwriter.ui.stylesheet import ROLE
from whisperwriter.ui import theme
from whisperwriter.ui.activity_heatmap import ActivityHeatmap
from whisperwriter.ui.token_rate_chart import TokenRateChart
from whisperwriter.ui.unused_line import UnusedLine
from whisperwriter.ui.widgets.worker_relay import WorkerRelay

# The refresh interval: decided with the user (rc.5 item 21), not a Fomantic animation.
REFRESH_MS = 2000
DASH = '—'
RATE_SEPARATOR = ' \N{MIDDLE DOT} '     # between the two rates of 「最近一次轉寫」 (#26)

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
HEADING_MEMORY = QT_TRANSLATE_NOOP('status_page', 'Memory')     # the section's heading (#53)
APP_NAME = 'WhisperNib'    # the program's own name is not translated
GPU_NOT_USED = QT_TRANSLATE_NOOP('status_page', 'GPU not used')
RELOADING = QT_TRANSLATE_NOOP('status_page', 'Reloading the engine…')
# #51: the run's first load is not a reload
LOADING = QT_TRANSLATE_NOOP('status_page', 'Loading the model…')
# rc.5 item 22: the app-only install has no model until one is downloaded
NO_MODEL = QT_TRANSLATE_NOOP('status_page', 'No model downloaded yet')
# 0.2.1 #65: the download is the Model tab's list; the notice says where it is and goes there
NO_MODEL_HINT = QT_TRANSLATE_NOOP(
    'status_page', 'No model downloaded yet. Download one in Settings › Model options')
OPEN_MODEL_DOWNLOAD = QT_TRANSLATE_NOOP('status_page', 'Go to model download')
# 0.2.1 #13 (design section 7.4): a model's recommendations, never a modal and never at 0 rows
MODEL_REVIEW_OPEN = QT_TRANSLATE_NOOP('status_page', 'Review')
# #62: the engine could not load its model; the text says which file and why
REDOWNLOAD_MODEL = QT_TRANSLATE_NOOP('status_page', 'Download this model again')
OPEN_MODEL_SETTINGS = QT_TRANSLATE_NOOP('status_page', 'Open settings')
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


def last_transcription_text(seconds, audio_s, tokens=None):
    """「最近一次轉寫」 as RATES (#26): the time of one started 30 s window (transcription_timing:
    a 5 s clip is one window) and the output tokens per second. Either is left out when it
    cannot be told (no recording length, no tokenizer for the model); with neither, a dash --
    never the bare processing time, which reads as "slow" for a long recording."""
    if seconds is None:
        return DASH
    parts = []
    per_window = transcription_timing.per_window(seconds, audio_s)
    if per_window is not None:
        parts.append(translate('status_page', '{per_window:.1f} s per window').format(
            per_window=per_window))
    rate = transcription_timing.token_rate(tokens, seconds)
    if rate is not None:
        parts.append(translate('status_page', '{rate:.0f} tokens/s').format(rate=rate))
    return RATE_SEPARATOR.join(parts) or DASH


def last_transcription_tooltip(seconds, audio_s, tokens=None, api=None):
    """The detail behind the rates (#26), one fact per line: processing time, recording length,
    windows, output tokens; what is unknown is said, not left out. An API take (`api`:
    api_timing.ApiTiming.as_dict, #47) adds where the time went: the request's total, and the
    network, server queue and server decode parts of it."""
    if seconds is None:
        return DASH
    lines = [translate('status_page', 'Processing time {seconds:.2f} s').format(seconds=seconds)]
    windows = transcription_timing.window_count(audio_s)
    if windows is None:
        lines.append(translate('status_page', 'Recording length unknown'))
    else:
        lines.append(translate('status_page', 'Recording {audio:.1f} s').format(audio=audio_s))
        lines.append(translate('status_page', 'Windows of 30 s: {windows}').format(
            windows=windows))
    if transcription_timing.token_rate(tokens, 1.0) is None:
        lines.append(translate('status_page',
                               'Output tokens not counted (no tokenizer for this model)'))
    else:
        lines.append(translate('status_page', 'Output tokens: {tokens}').format(tokens=tokens))
    lines.extend(_api_timing_lines(api))
    return '\n'.join(lines)


def _api_timing_lines(api):
    """The API split of the last transcription, one fact per line (none for a local take):
    the request's total, then network, queue and decode when the server reported them."""
    if not api or api.get('total_s') is None:
        return []
    lines = [translate('status_page', 'Request total {seconds:.2f} s').format(
        seconds=api['total_s'])]
    if api.get('network_s') is None:
        lines.append(translate('status_page',
                               'The server reported no timing; network time unknown'))
        return lines
    # (literal source texts: lupdate extracts them from the calls)
    lines.append(translate('status_page', 'Network and transfer {seconds:.2f} s').format(
        seconds=api['network_s']))
    lines.append(translate('status_page', 'Server queue {seconds:.2f} s').format(
        seconds=api['queue_s']))
    lines.append(translate('status_page', 'Server decode {seconds:.2f} s').format(
        seconds=api['decode_s']))
    return lines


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
                detach(widget, delete=True)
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


class ModelCell(QWidget):
    """The model row's value while the first load reads the model file (#51, moved here by #53):
    the stage text and a tiny progress bar side by side, in one cell of the two-column table."""

    def __init__(self, text, percent, parent=None):
        super().__init__(parent)
        row = QHBoxLayout(self)
        row.setContentsMargins(0, 0, 0, 0)
        row.setSpacing(theme.px(theme.LABEL_ICON_GAP_EM, _base(self)))
        self.label = _label(text)
        self.bar = TinyProgress()
        self.bar.set_percent(percent)
        self.bar.setToolTip(f'{percent:.0f} %')
        row.addWidget(self.label, 0, Qt.AlignVCenter)
        row.addWidget(self.bar, 1, Qt.AlignVCenter)      # #451: the rest of the cell

    def set_text(self, text):
        self.label.setText(text)


class _Sampling:
    """What a `ResourceSampler` and its worker thread share; plain Python, so the worker holds it
    instead of the sampler (#134)."""

    def __init__(self, factory):
        self.factory = factory
        self.meter = None               # built, used and closed on the worker thread
        self.busy = False               # under `lock`
        self.lock = threading.Lock()


class ResourceSampler(QObject):
    """Runs `ResourceMeter.sample()` on ONE worker thread and emits the Snapshot as `sampled`
    on the GUI thread. The meter is built on that thread too (a PDH query is opened by the
    first sample and kept). A request while a sample is running is dropped."""

    sampled = Signal(object)

    def __init__(self, meter_factory=resources.ResourceMeter, parent=None):
        super().__init__(parent)
        self._sampling = _Sampling(meter_factory)
        self._executor = ThreadPoolExecutor(max_workers=1, thread_name_prefix='resources')
        # #117: the worker emits on this relay, never on `sampled` itself, which the GUI thread
        # may be deleting right now; the relay's queued delivery re-emits it on the GUI thread
        self._relay = WorkerRelay()
        self._relay.ready.connect(self.sampled)

    def request(self):
        sampling = self._sampling
        with sampling.lock:
            if sampling.busy:
                return
            sampling.busy = True
        try:
            self._executor.submit(self._work, sampling, self._relay)
        except RuntimeError:        # closed
            with sampling.lock:
                sampling.busy = False

    @staticmethod
    def _work(sampling, relay):
        # Runs on the worker thread. Static on purpose: the worker does not hold the sampler
        # (#134); the Snapshot goes out through `relay`, which this call keeps alive (#117).
        try:
            if sampling.meter is None:
                sampling.meter = sampling.factory()
            snapshot = sampling.meter.sample()
        except Exception as error:
            snapshot = resources.Snapshot(
                None, 'sample_failed',
                resources.GpuUsage(resources.GPU_UNAVAILABLE, reason='gpu_failed',
                                   detail=f'{type(error).__name__}: {error}'))
        with sampling.lock:
            sampling.busy = False
        relay.deliver(snapshot)

    def close(self):
        """Close the meter on its own thread (the PDH query was opened there) and stop it."""
        sampling = self._sampling

        def finish():
            if sampling.meter is not None:
                sampling.meter.close()
        try:
            self._executor.submit(finish)
        except RuntimeError:
            return
        self._executor.shutdown(wait=True)


class StatusPage(QWidget):
    # the 「檢視」 button of the recommended-settings notice (#13): main.py opens the review
    modelReviewRequested = Signal()
    # #62: the failed-engine notice's two actions: main.py downloads the model again; the window
    # itself switches to the model settings (also the no-model notice's button, #65)
    redownloadModelRequested = Signal()
    openSettingsRequested = Signal()
    # #307: a button of the question about the integrated graphics; what device_advice.answer() gets
    deviceAnswered = Signal(str)

    def __init__(self, parent=None):
        super().__init__(parent)
        base = _base(self)
        self._facts = lambda: {}
        self._sampler = None
        self._model_percent = None      # the model row's bar: the read stage of a first load (#51)
        layout = QVBoxLayout(self)
        layout.setSpacing(theme.px(theme.FIELD_MARGIN_EM, base))
        self.reloading_message = Message(None, tr(RELOADING), variant='info')
        self.reloading_message.hide()
        layout.addWidget(self.reloading_message)
        # #62: the engine did not load. Which file is corrupt, or why it would not load, and the
        # two things the user can do; nothing is switched or saved on its own.
        self.failure_message = Message(None, '', variant='warning')
        self.failure_message.setObjectName('status_engine_failure')
        self.redownload_button = Button(tr(REDOWNLOAD_MODEL), 'primary')
        self.redownload_button.setObjectName('status_redownload_model_button')
        self.redownload_button.clicked.connect(self.redownloadModelRequested)
        self.failure_message.add_action(self.redownload_button)
        self.failure_settings_button = Button(tr(OPEN_MODEL_SETTINGS))
        self.failure_settings_button.setObjectName('status_open_settings_button')
        self.failure_settings_button.clicked.connect(self.openSettingsRequested)
        self.failure_message.add_action(self.failure_settings_button)
        self.failure_message.hide()
        layout.addWidget(self.failure_message)
        # No model is a normal state (rc.5 item 22): say so, and offer the way out -- since
        # #65 the Model tab's 「可用的模型」, one click away
        self.no_model_message = Message(None, tr(NO_MODEL_HINT), variant='warning')
        self.no_model_message.setObjectName('status_no_model')
        self.no_model_button = Button(tr(OPEN_MODEL_DOWNLOAD), 'primary')
        self.no_model_button.setObjectName('status_open_model_download_button')
        self.no_model_button.clicked.connect(self.openSettingsRequested)
        self.no_model_message.add_action(self.no_model_button)
        self.no_model_message.hide()
        layout.addWidget(self.no_model_message)
        # #272: the engine is another one now; only where no balloon could say it
        self.engine_message = Message(None, '', variant='info')
        self.engine_message.setObjectName('status_engine_notice')
        self.engine_read_button = Button(translate('status_page', 'OK'))
        self.engine_read_button.setObjectName('status_engine_notice_read')
        self.engine_read_button.clicked.connect(self._engine_notice_read)
        self.engine_message.add_action(self.engine_read_button)
        self.engine_message.hide()
        layout.addWidget(self.engine_message)
        # #307: the processor is faster than the integrated graphics; built when it is first asked
        self.device_message = None
        self._device_question = None
        self._device_place = layout.count()
        # #13: the model in use recommends settings the user has not reviewed yet
        self.review_message = Message(None, '', variant='info')
        self.review_message.setObjectName('status_model_review')
        self.review_button = Button(tr(MODEL_REVIEW_OPEN), 'primary')
        self.review_button.setObjectName('status_model_review_button')
        self.review_button.clicked.connect(self.modelReviewRequested)
        self.review_message.add_action(self.review_button)
        self.review_message.hide()
        layout.addWidget(self.review_message)
        # 0.2.1 #59: one line, only while a whisper.cpp file the backend needs is missing
        # (whisper-server, or the VAD model while VAD filter is on); the details are on 「診斷」
        self.path_message = Message(None, '', variant='warning')
        self.path_message.setObjectName('status_path_hint')
        self.path_message.hide()
        layout.addWidget(self.path_message)
        # #208: why the live preview does not run, or runs as q8_0 instead of f16
        self.preview_message = Message(None, '', variant='warning')
        self.preview_message.setObjectName('status_preview_hint')
        self.preview_message.hide()
        layout.addWidget(self.preview_message)
        # #309: models that nobody has used for a long time; the last one, for nothing is wrong
        self.unused_line = UnusedLine()
        layout.addWidget(self.unused_line)

        # #53: the facts table has no use for a share column; the memory section (its own
        # heading and table) does. The item column takes only the width its labels need, the
        # same in both (`_align_item_columns`), so the value columns start at one x.
        # a model or device name breaks where it must (#374: the page has no horizontal scroll bar)
        self.table = Table([tr(HEADER_ITEM), tr(HEADER_CONTENT)], overflow_wrap='anywhere')
        self.memory_header = DividingHeader(tr(HEADING_MEMORY))
        self.memory_table = Table([tr(HEADER_ITEM), tr(HEADER_CONTENT), tr(HEADER_SHARE)])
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
        # A value cell's tooltip where it is not just its text (#26: the detail behind the rates)
        self._tips = {}
        self._children = {'memory': [], 'gpu_dedicated': [], 'gpu_shared': []}
        self._built = {}            # table -> [(key, label, indent, has_bar)] it was built from
        self._where = {}            # key -> (table, row)
        self._bars = {}             # key -> its TinyProgress
        self._model_cell = None     # the model row's value cell while it carries the bar
        self._sync()
        # #16 / #73: the dictation calendar with its three totals comes right after the notices
        # (so right under the logo when there is nothing to report), with no header of its own;
        # then the facts table, then the memory section
        self.heatmap = ActivityHeatmap()
        layout.addWidget(self.heatmap)
        layout.addWidget(self.table)
        # #27: the output token rate chart, between the facts table and the memory section
        self.token_rate_chart = TokenRateChart()
        layout.addWidget(self.token_rate_chart)
        layout.addWidget(self.memory_header)
        layout.addWidget(self.memory_table)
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

    def set_engine_notice(self, text):
        """engine_notice.text(), until 「確定」 is pressed."""
        self.engine_message.setText(text)
        self.engine_message.show()

    def _engine_notice_read(self):
        from whisperwriter import engine_notice
        engine_notice.dismiss()
        self.engine_message.hide()

    def set_device_question(self, question):
        """device_advice.question(): the text and two buttons, or None (#307)."""
        if question == self._device_question:
            return
        self._device_question = question
        if question is None:
            self.device_message.hide()
            return
        text, answers = question
        if self.device_message is None:
            self.device_message = Message(None, '', variant='info')
            self.device_message.setObjectName('status_device_question')
            self.device_buttons = [Button('', 'primary'), Button('')]
            for button, press in zip(self.device_buttons, (self._change_device, self._leave_device)):
                button.clicked.connect(press)
                self.device_message.add_action(button)
            self.layout().insertWidget(self._device_place, self.device_message)
        self.device_message.setText(text)
        for button, (label, _what) in zip(self.device_buttons, answers):
            button.setText(label)
        self.device_message.show()

    def _change_device(self):
        self.deviceAnswered.emit(self._device_question[1][0][1])

    def _leave_device(self):
        self.deviceAnswered.emit(self._device_question[1][1][1])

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

    def set_token_rate_source(self, source):
        """`source(n)` gives the last `n` output token rates (token_rate.TokenRateStore.rates)
        for the chart (#27); it is read on the GUI thread, only while the page is visible."""
        self.token_rate_chart.set_source(source)
        self.token_rate_chart.refresh()

    def set_unused_models(self, unused):
        """The unused_models.UnusedModels behind the line about them (#309)."""
        self.unused_line.set_source(unused)

    def set_listening_keys(self, activation_key):
        self.keys.set_chords(activation_key)

    def set_engine_failure(self, failure):
        """`failure`: {'text', 'redownload'} while the engine could not be loaded (#62), else
        None. 「重新下載這個模型」 is there only when the file is a catalogue model that is not
        known to be intact."""
        if not failure:
            self.failure_message.hide()
            return
        self.failure_message.setText(failure.get('text') or '')
        self.redownload_button.setVisible(bool(failure.get('redownload')))
        self.failure_message.show()

    def set_reloading(self, reloading, first=False):
        self.reloading_message.setText(tr(LOADING if first else RELOADING))
        self.reloading_message.setVisible(bool(reloading))

    # -- showing -----------------------------------------------------------------------------
    def _wanted(self):
        """{table: [(key, label, indent, has_bar)]}: the rows each table should have now."""
        general = [(key, tr(label), 0, key == 'model' and self._model_percent is not None)
                   for key, label in (('listening', ROW_LISTENING), ('mode', ROW_MODE),
                                      ('model', ROW_MODEL), ('device', ROW_DEVICE),
                                      ('last', ROW_LAST))]
        memory = []
        for key, label in (('memory', ROW_MEMORY), ('gpu_dedicated', ROW_GPU_DEDICATED),
                           ('gpu_shared', ROW_GPU_SHARED)):
            memory.append((key, tr(label), 0, False))
            memory += [(child, name, 1, share is not None)
                       for child, name, _text, share in self._children.get(key, ())]
        return {self.table: general, self.memory_table: memory}

    def _sync(self):
        """Make the tables agree with `_texts` / `_children`: a table is rebuilt when its rows
        (or which of them carry a bar) changed, otherwise only texts and bars are updated in
        place."""
        for key, children in self._children.items():
            for child, _name, text, _share in children:
                self._texts[child] = text
        rebuilt = False
        for table, wanted in self._wanted().items():
            if wanted != self._built.get(table):
                self._rebuild(table, wanted)
                rebuilt = True
                continue
            for key, _label, _indent, _bar in wanted:
                if key != 'listening':
                    self._put(key, self._texts.get(key, DASH))
        for children in self._children.values():
            for child, _name, _text, share in children:
                if share is not None and child in self._bars:
                    self._bars[child].set_percent(share)
                    self._bars[child].setToolTip(f'{share:.0f} %')
        if self._model_percent is not None and 'model' in self._bars:
            self._bars['model'].set_percent(self._model_percent)
            self._bars['model'].setToolTip(f'{self._model_percent:.0f} %')
        if rebuilt:
            self._align_item_columns()

    def _rebuild(self, table, wanted):
        shares = {child: share for children in self._children.values()
                  for child, _n, _t, share in children}
        shares['model'] = self._model_percent
        # the table deletes the widgets of the rows it drops, the keycaps must survive that
        if table is self.table:
            detach(self.listening)
            self._model_cell = None
        for key, *_rest in self._built.get(table, ()):
            self._bars.pop(key, None)
            self._where.pop(key, None)
        rows = []
        for key, label, _indent, has_bar in wanted:
            if key == 'listening':
                value, bar = self.listening, ''
            elif key == 'model' and has_bar:
                # #53: the read bar lives in the model row's value cell, not in a third column
                self._model_cell = ModelCell(self._texts.get(key, DASH), shares[key])
                self._bars[key] = self._model_cell.bar
                value, bar = Block(self._model_cell), ''
            else:
                value, bar = self._texts.get(key, DASH), ''
                if has_bar:
                    self._bars[key] = TinyProgress()
                    self._bars[key].set_percent(shares[key])
                    self._bars[key].setToolTip(f'{shares[key]:.0f} %')
                    # #451: as wide as its column, and never less than it was as a plain widget
                    # (a block's least width is the bar's minimum, which is smaller)
                    self._bars[key].setMinimumWidth(self._bars[key].sizeHint().width())
                    bar = Block(self._bars[key])
            rows.append((label, value, bar) if table.column_count() > 2 else (label, value))
        table.set_rows(rows, indents=[indent for _k, _l, indent, _b in wanted])
        if table is self.table:
            self.listening.show()      # detach() hid it on purpose; it is in a cell again
        self._built[table] = wanted
        for r, (key, *_rest) in enumerate(wanted):
            self._where[key] = (table, r)
            self._apply_tip(key)

    def _put(self, key, text):
        """Show `text` in the value cell of the row `key`, in place."""
        if key == 'model' and self._model_cell is not None:
            self._model_cell.set_text(text)
        elif key in self._where:
            table, row = self._where[key]
            table.set_text(row, 1, text)
            self._apply_tip(key)

    def _apply_tip(self, key):
        """Put `_tips[key]` on the row's value cell (the app table shows a text cell's own text otherwise)."""
        if key in self._tips and key in self._where:
            table, row = self._where[key]
            table.set_tooltip(row, 1, self._tips[key])

    def _set(self, key, text):
        self._texts[key] = text
        self._put(key, text)

    def _align_item_columns(self):
        """#53: the item column is as wide as the widest label of EITHER table needs, so the
        value columns of both start at the same x. Measured from the labels unwrapped (a px
        width of the column, #205), so it follows the font, the scale and the language; the
        column takes no extra width, the value column the rest."""
        width = max(table.column_max_content(0) for table in (self.table, self.memory_table))
        for table in (self.table, self.memory_table):
            if table.column_width(0) != width:
                table.set_column_width(0, width)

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
        problems = facts.get('path_problems') or []
        self.path_message.setText(' '.join(problems))
        self.path_message.setVisible(bool(problems))
        preview = facts.get('preview_problem') or ''
        self.preview_message.setText(preview)
        self.preview_message.setVisible(bool(preview))
        self.set_engine_failure(facts.get('engine_failure'))
        self._set('device', facts.get('device') or DASH)
        self.set_device_question(facts.get('device_question'))
        timing = (facts.get('last_transcription_s'), facts.get('last_audio_s'),
                  facts.get('last_output_tokens'))
        self._tips['last'] = last_transcription_tooltip(*timing, api=facts.get('last_api_timing'))
        self._set('last', last_transcription_text(*timing))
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
        self.token_rate_chart.refresh()

    def showEvent(self, event):
        super().showEvent(event)
        self._align_item_columns()
        self.refresh_facts()
        self.token_rate_chart.refresh()
        if self._sampler is not None:
            self._sampler.request()
        self.timer.start()
        self.unused_line.shown()

    def hideEvent(self, event):
        self.timer.stop()
        self.unused_line.left()
        super().hideEvent(event)
