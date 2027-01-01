# Copyright 2026 Iblis Lin <iblis@apache.org>
# SPDX-License-Identifier: Apache-2.0
"""
The content of the main window's 「逐字稿」 page (#14, plan Task 10, spec 5.5; moved into the page
in #80).

The drop zone (#98, `ui.drop_zone`) is the top of the queue column: the whole page takes dropped
recordings, and the zone says so, full while the queue is empty and a slim strip over the queue
when it is not. The page's 「加入檔案」 button, which the zone's words name (#459), and a drop both go through
`add_files`, which takes the types in `MEDIA_EXTENSIONS` and says 「不支援這種檔案」 about the rest.

Two areas. One holds the drop zone, the queue and the list: a `ui buttons` group of two icon-only
buttons, 「加入檔案」 (a native file dialog) and the red 「刪除選取」 (enabled while a transcript is
ticked; their words are the tooltips and the accessible names), the files waiting or being
transcribed (each two rows: the file name, then the progress, the time left and 「取消」, the one
button; a click shows its detail), and the past transcripts, which can be opened, resumed when
interrupted, and deleted several at a time after a confirmation. The other holds the review: the
same `CorrectionPanel` the dictation history uses, over a `TranscriptSource`, so every row is one
subtitle with its time range, a click selects it, Shift+click a range; under it, last, the export
toolbox (#103, `ui.export_toolbox`) writes all of it or the selected range in the chosen format
and style, or, with 「匯出音訊」 (#123), the audio of each line of the range as a file of its own
(`export_audio`: FFmpeg cuts the SOURCE file on a thread, the toolbox shows the progress and
「取消」, a cancel or a failure leaves nothing on disk). While the transcript being read is still running, a notice sits above its rows and the
list follows the new rows to the bottom, unless the user has scrolled up.

The sound of a window is recorded from the block 「錄製視窗的聲音」. With live text (#218) its transcript is in
the list from the start: a row that says so, without a tick box, whose lines can be read and corrected but not
exported yet. No notice sits above them: the block says that it records. While the text is still made after the
recording it is in the queue's rows, although the queue does not know it: `ProgramRecording.texts` does.

The two areas are columns of a `ui.widgets.field_row.FieldRow`, the settings window's own rule for a row
of fields: side by side when each can have `COLUMN_EM`, otherwise stacked, the queue above its
detail (#122: so a narrow page reads drop zone, queue, list, sentences, toolbox). Side by side the
columns are as tall as the page, and the sentence list takes the height the review has left (the
two text boxes under it keep their height) with the toolbox under it. Nothing is rebuilt to
switch: the same widgets are placed again.

The view only shows and asks. The queue (`transcripts.queue.TranscriptQueue`) runs the jobs and
is the single writer of a running transcript; an edit made here goes through the store as well,
on the same thread, so neither can overwrite the other. Hiding the page (another tab, closing the
window) keeps the queue running (spec 5.5) and saves a draft in progress.

Starting needs the local engine and FFmpeg (spec 5.3.1). `engine_status()` says what is wrong:
`'api'` (API mode), `'no_model'` (nothing to load) or None when it is fine; `'cpu'` is accepted as
"fine, but slow" and shows the hint. The view is built in every case; only 「加入檔案」, the drop
zone, dropping files and 「繼續」 are disabled, with the reason and the action that fixes it.
"""
import functools
import os
import time

from PySide6.QtCore import QSize, Qt, QTimer, Signal, Slot
from PySide6.QtWidgets import (
    QFileDialog, QFrame, QHBoxLayout, QLabel, QScrollArea, QSizePolicy, QVBoxLayout, QWidget,
)

from whispernib.ui.widgets.buttons import Button, Buttons
from whispernib.ui.widgets.checkbox import RowCheck
from whispernib import config_models, error_log
from whispernib.i18n import QT_TRANSLATE_NOOP, translate
from whispernib.ui.widgets.field_row import FieldRow
from whispernib.ui.widgets.message import Message
from whispernib.ui.widgets.header import DividingHeader
from whispernib.ui.widgets.labelled_progress import LabelledProgress
from whispernib.ui.widgets.long_table import LongTable
from whispernib.ui.widgets.table import scroll_area_of
from whispernib.ui.widgets.modal import Modal
from whispernib.ui.stylesheet import ROLE
from whispernib.transcripts import audio_export, failure, media, store as transcript_store
from whispernib.transcripts.queue import CHANGED
from whispernib.ui import audio_export_job, dialog_folder, drop_zone, motion, theme
from whispernib.ui.audio_export_job import AudioExportJob
from whispernib.ui.block_glide import BlockGlide, ClickGuard
from whispernib.ui.capture_block import CaptureBlock
from whispernib.ui.correction_panel import CorrectionPanel
from whispernib.ui.drop_zone import DropZone
from whispernib.ui.export_toolbox import ExportToolbox, open_in_file_manager
from whispernib.ui.failure_words import (
    DETAIL_HINT, FAILED_DETAIL_HINT, detail, failure_text, no_ffmpeg_text, recording_end,
)
from whispernib.ui.kept_copies import KeptCopies
from whispernib.ui.queue_list import QueueList
from whispernib.ui.transcript_source import TranscriptSource, is_another_file, source_problem
from whispernib.ui.window_base import em

CONTEXT = 'transcripts'

COLUMN_EM = 30              # what a column needs: below twice this the two columns stack
# Every type the bundled Windows FFmpeg can open (packaging/windows/build-ffmpeg.sh: demuxers
# mov, matroska, mp3, wav, flac, ogg, aac). AVI, WMA and MPEG need demuxers it does not have.
MEDIA_EXTENSIONS = ('mp4', 'm4v', 'mkv', 'mov', 'webm', '3gp', 'm4a', 'aac', 'mp3', 'wav', 'flac',
                    'ogg', 'opus')
TICK_COLUMN = 0             # of the list: the tick box
RESUME_COLUMN = 5           # and the cell with 「繼續」
AT_BOTTOM_PX = 2          # a list this close to its end counts as scrolled to the bottom

# engine_status() values (the caller's words, not the queue's notice codes)
API = 'api'
NO_MODEL = 'no_model'
CPU = 'cpu'
BLOCKING = (API, NO_MODEL)
# a transcript still being made
LIVE = (transcript_store.RUNNING, transcript_store.QUEUED, transcript_store.RECORDING)

ADD_FILES = QT_TRANSLATE_NOOP('transcripts', 'Add files')
OPEN_CAPTION = QT_TRANSLATE_NOOP('transcripts', 'Add files')
MEDIA_FILES = QT_TRANSLATE_NOOP('transcripts', 'Audio and video files')
ALL_FILES = QT_TRANSLATE_NOOP('transcripts', 'All files')
RESUME = QT_TRANSLATE_NOOP('transcripts', 'Resume')
CANCEL = QT_TRANSLATE_NOOP('transcripts', 'Cancel')
DELETE_SELECTED = QT_TRANSLATE_NOOP('transcripts', 'Delete selected')
DELETE = QT_TRANSLATE_NOOP('transcripts', 'Delete')
DELETE_TITLE = QT_TRANSLATE_NOOP('transcripts', 'Delete transcripts')
DELETE_TEXT = QT_TRANSLATE_NOOP(
    'transcripts', 'Delete the {count} selected transcript(s)? This cannot be undone.')
OTHERS_STAY_TITLE = QT_TRANSLATE_NOOP('transcripts', 'Some files were not deleted')
OTHERS_STAY_TEXT = QT_TRANSLATE_NOOP(
    'transcripts', 'WhisperNib deletes only its own files. The others are still here:\n{folders}')
QUEUE_HEADER = QT_TRANSLATE_NOOP('transcripts', 'Queue')
COL_FILE = QT_TRANSLATE_NOOP('transcripts', 'File')
COL_DATE = QT_TRANSLATE_NOOP('transcripts', 'Date')
COL_LENGTH = QT_TRANSLATE_NOOP('transcripts', 'Length')
COL_CUES = QT_TRANSLATE_NOOP('transcripts', 'Lines')
WAITING = QT_TRANSLATE_NOOP('transcripts', 'Waiting')
DECODING = QT_TRANSLATE_NOOP('transcripts', 'Reading audio')
EMPTY_HINT = QT_TRANSLATE_NOOP(
    'transcripts', 'No transcripts yet. Add a recording, or drop it on this page.')
REVIEW_HINT = QT_TRANSLATE_NOOP(
    'transcripts', 'Click a transcript to read and correct it.')
NO_SUBTITLES = QT_TRANSLATE_NOOP('transcripts', 'No subtitles yet')
SELECT_FILES_TIP = QT_TRANSLATE_NOOP('transcripts', 'Choose one or more recordings to transcribe')

NEEDS_LOCAL_HEADER = QT_TRANSLATE_NOOP('transcripts', 'Transcribing needs the local model')
NEEDS_LOCAL_TEXT = QT_TRANSLATE_NOOP(
    'transcripts', 'API mode sends audio to a server, so recordings are transcribed only '
                   'by the local engine.')
SWITCH_LOCAL = QT_TRANSLATE_NOOP('transcripts', 'Switch to local mode')
NO_MODEL_HEADER = QT_TRANSLATE_NOOP('transcripts', 'No local model yet')
NO_MODEL_TEXT = QT_TRANSLATE_NOOP(
    'transcripts', 'Recordings are transcribed by the local model, which has to be downloaded '
                   'first.')
DOWNLOAD_MODEL = QT_TRANSLATE_NOOP('transcripts', 'Download model')
NO_FFMPEG_HEADER = QT_TRANSLATE_NOOP('transcripts', 'FFmpeg not found')
CPU_HINT = QT_TRANSLATE_NOOP(
    'transcripts', 'Running on the CPU: transcribing is slow, and dictation still goes first.')
ETA = QT_TRANSLATE_NOOP('transcripts', 'About {time} left.')
ETA_LEFT = QT_TRANSLATE_NOOP('transcripts', 'About {time} left')    # a queue item's own label

# engine notice codes of TranscriptQueue.engineNotice -> the line the window shows
NOTICES = {
    'changed': QT_TRANSLATE_NOOP('transcripts',
                                 'Settings changed; later sentences use the new settings.'),
    'api': QT_TRANSLATE_NOOP('transcripts',
                             'Paused: API mode is on. It continues in local mode.'),
    'no_model': QT_TRANSLATE_NOOP('transcripts',
                                  'Paused: there is no local model. It continues once one is '
                                  'loaded.'),
    'reloading': QT_TRANSLATE_NOOP('transcripts',
                                   'Paused: the engine is reloading. It continues by itself.'),
    'error': QT_TRANSLATE_NOOP('transcripts',
                               'Paused: the engine failed. It tries again in a moment.'),
}
FALLBACK_NOTICE = 'error'

STATUS_SUFFIX = {
    transcript_store.INTERRUPTED: QT_TRANSLATE_NOOP('transcripts', 'interrupted'),
    transcript_store.FAILED: QT_TRANSLATE_NOOP('transcripts', 'failed'),
    transcript_store.CANCELLED: QT_TRANSLATE_NOOP('transcripts', 'cancelled'),
    transcript_store.RECORDING: QT_TRANSLATE_NOOP('transcripts', 'recording'),
}
FAILED_HEADER = QT_TRANSLATE_NOOP('transcripts', 'Transcribing failed')
INTERRUPTED_HEADER = QT_TRANSLATE_NOOP('transcripts', 'Transcribing was interrupted')
INTERRUPTED_TEXT = QT_TRANSLATE_NOOP(
    'transcripts', 'The finished subtitles are kept. Use Resume in the list to continue.')
CANCELLED_HEADER = QT_TRANSLATE_NOOP('transcripts', 'Transcribing was cancelled')
RUNNING_TEXT = QT_TRANSLATE_NOOP('transcripts', 'Transcribing; new subtitles will keep appearing.')

MISSING_HEADER = QT_TRANSLATE_NOOP('transcripts', 'Source file not found')
MISSING_TEXT = QT_TRANSLATE_NOOP(
    'transcripts', 'The text is kept, but there is no audio to play until you point to the '
                   'recording again.')
SOUND_GONE_TEXT = QT_TRANSLATE_NOOP(
    'transcripts', 'Its sound file was deleted or moved outside WhisperNib. The text is still here, and '
                   'you can correct and export it. It cannot be played any more.')
CHANGED_TEXT = QT_TRANSLATE_NOOP(
    'transcripts', 'Its size or its time is not what it was. The text is kept, but it cannot be played '
                   'or resumed. If it is the same recording, choose it again.')
RELOCATE = QT_TRANSLATE_NOOP('transcripts', 'Choose the file again')
RELOCATE_CAPTION = QT_TRANSLATE_NOOP('transcripts', 'Choose the recording')
RELOCATE_REFUSED = QT_TRANSLATE_NOOP('transcripts', 'This is not the same recording')
RELOCATE_REFUSED_TEXT = QT_TRANSLATE_NOOP(
    'transcripts', 'Its size or length differs from the file that was transcribed.')
RELOCATE_UNREADABLE = QT_TRANSLATE_NOOP('transcripts', 'Cannot read this file')
UNREADABLE_HEADER = QT_TRANSLATE_NOOP('transcripts', 'This transcript cannot be read')
UNREADABLE_TEXT = QT_TRANSLATE_NOOP(
    'transcripts', 'Its file is damaged or cannot be opened. WhisperNib has not changed the file. '
                   'It is here:')
GONE_HEADER = QT_TRANSLATE_NOOP('transcripts', 'This transcript is no longer there')
GONE_TEXT = QT_TRANSLATE_NOOP(
    'transcripts', 'Its file was deleted or moved outside WhisperNib. It was here:')
OPEN_FOLDER = QT_TRANSLATE_NOOP('transcripts', 'Open folder')
UNSAVED_HEADER = QT_TRANSLATE_NOOP('transcripts', 'Not saved yet: {names}')
UNSAVED_TEXT = QT_TRANSLATE_NOOP(
    'transcripts', 'The text is still there while WhisperNib runs, and saving is tried again every 30 '
                   'seconds. Check that the disk has room and that you may write to the folder.')
TRY_AGAIN = QT_TRANSLATE_NOOP('transcripts', 'Try again')
EXPORT_AUDIO_MISSING = QT_TRANSLATE_NOOP(
    'transcripts', 'The audio is cut from the recording, and the recording was not found. Choose '
                   'the file again, then export.')


def hms(seconds):
    """`H:MM:SS`; an unknown length is an em dash."""
    if seconds is None:
        return '—'
    whole = max(0, int(round(seconds)))
    hours, rest = divmod(whole, 3600)
    minutes, secs = divmod(rest, 60)
    return f'{hours}:{minutes:02d}:{secs:02d}'


def joined(names):
    """`names` in a sentence, at most five of them."""
    return config_models.list_separator().join(names[:5]) + ('…' if len(names) > 5 else '')


class _Column(QWidget):
    """One of the two columns of the page. Its width hint is `COLUMN_EM` whatever it holds, so
    the switch between one and two columns is one number, not the size of a table's header."""

    def sizeHint(self):
        return QSize(em(COLUMN_EM, self.font()), super().sizeHint().height())


class _ElidedLabel(QLabel):
    """A one-line label that cuts its text in the middle (the extension of a file name stays)
    to the width it has; `text()` is the whole text."""

    def __init__(self, text='', parent=None):
        super().__init__(parent)
        self._whole = ''
        self.setSizePolicy(QSizePolicy.Ignored, QSizePolicy.Preferred)
        self.setText(text)

    def text(self):
        return self._whole

    def setText(self, text):
        self._whole = text
        self._elide()

    def resizeEvent(self, event):
        super().resizeEvent(event)
        self._elide()

    def _elide(self):
        QLabel.setText(self, self.fontMetrics().elidedText(
            self._whole, Qt.ElideMiddle, max(0, self.width())))


class QueueItem(QFrame):
    """A file waiting or being transcribed, in two rows: its name alone (the full path is the
    tooltip), then the progress bar, the time left and 「取消」, the item's one button. A click
    anywhere else on the item, or Enter on it, shows its detail (`clicked(tid)`)."""
    clicked = Signal(str)
    cancelClicked = Signal(str)

    def __init__(self, tid, name, path, parent=None):
        super().__init__(parent)
        self.tid = tid
        self._running = None
        self.setObjectName('transcripts_queue_item')
        self.setFocusPolicy(Qt.StrongFocus)
        self.setCursor(Qt.PointingHandCursor)
        self.setProperty('open', False)
        self.setStyleSheet(
            f'QFrame#transcripts_queue_item {{ background: transparent;'
            f' border-bottom: 1px solid {theme.TABLE_ROW_BORDER}; }}'
            f'QFrame#transcripts_queue_item:hover {{ background: {theme.ROW_HOVER}; }}'
            f'QFrame#transcripts_queue_item[open="true"] {{'
            f' background: {theme.SELECTION_BACKGROUND}; }}')
        base = max(1, self.fontInfo().pixelSize())
        pad_v, pad_h = (theme.px(e, base) for e in theme.CELL_PADDING_EM)
        layout = QVBoxLayout(self)
        layout.setContentsMargins(pad_h, pad_v, pad_h, pad_v)
        layout.setSpacing(pad_v)
        self.name_label = _ElidedLabel(name)
        self.name_label.setToolTip(path)
        layout.addWidget(self.name_label)
        row = QHBoxLayout()
        row.setSpacing(pad_h)
        self.progress = LabelledProgress()
        row.addWidget(self.progress, 1)
        self.eta_label = QLabel()
        self.eta_label.setProperty(ROLE, 'field-hint')
        # as wide as its longest text, so the bars of all items end in one line
        self.eta_label.setMinimumWidth(self.eta_label.fontMetrics().horizontalAdvance(
            translate(CONTEXT, ETA_LEFT).format(time='0:00:00')))
        self.eta_label.setAlignment(Qt.AlignRight | Qt.AlignVCenter)
        row.addWidget(self.eta_label)
        self.cancel_button = Button(translate(CONTEXT, CANCEL))
        self.cancel_button.clicked.connect(self._cancel)
        row.addWidget(self.cancel_button)
        layout.addLayout(row)

    @Slot()
    def _cancel(self):
        self.cancelClicked.emit(self.tid)

    def set_file(self, name, path, running):
        """What the queue says of the file now. A file that begins to run starts from nothing."""
        if (name, path) != (self.name_label.text(), self.name_label.toolTip()):
            self.name_label.setText(name)
            self.name_label.setToolTip(path)
        if running != self._running:
            self._running = running
            self.progress.set_percent(0, '' if running else translate(CONTEXT, WAITING))
            self.eta_label.setText('')

    def is_open(self):
        return bool(self.property('open'))

    def set_open(self, on):
        """Mark the item whose detail is shown."""
        if bool(on) == self.is_open():
            return
        self.setProperty('open', bool(on))
        self.style().unpolish(self)
        self.style().polish(self)

    def mousePressEvent(self, event):
        if event.button() == Qt.LeftButton:
            self.clicked.emit(self.tid)
        super().mousePressEvent(event)

    def keyPressEvent(self, event):
        if event.key() in (Qt.Key_Return, Qt.Key_Enter, Qt.Key_Space):
            if not event.isAutoRepeat():    # a held key acts once (#400)
                self.clicked.emit(self.tid)
        else:
            super().keyPressEvent(event)


def _filter_text():
    patterns = ' '.join(f'*.{ext}' for ext in MEDIA_EXTENSIONS)
    return (f"{translate(CONTEXT, MEDIA_FILES)} ({patterns});;"
            f"{translate(CONTEXT, ALL_FILES)} (*)")


class TranscriptsView(QWidget):
    """`queue`: the TranscriptQueue; `store`: its TranscriptStore; `engine_status()`: None, 'api',
    'no_model' or 'cpu' (see the module docstring). `on_switch_to_local()` and
    `on_download_model()` are the actions of the two messages. `ffmpeg` (keyword) returns the
    FFmpeg path or None, `player_factory` (keyword) the AudioPlayer of a review panel,
    `open_folder` (keyword) what the export's folder button calls with the last file written, and the
    message about a damaged transcript with its file (the file manager by default), `keeper` (keyword)
    the recording_files.FlacKeeper, which may be reading the sound of a transcript that is deleted,
    `recording` (keyword) the program_recording.ProgramRecording behind 「錄製視窗的聲音」 (#376).
    `at_once` (keyword) False: whoever makes the view runs `building` to its end, and calls `begin()` when
    somebody opens the page (#409). Until then it holds widgets only: it asks the store and the engine
    nothing, because the store's first look repairs files, and it hears no signal of theirs."""

    recordingShown = Signal(bool)       # a window's sound is recorded, or no longer

    def __init__(self, queue, store, engine_status, on_switch_to_local, on_download_model,
                 parent=None, *, ffmpeg=None, player_factory=None, open_folder=None, keeper=None,
                 recording=None, at_once=True):
        super().__init__(parent)
        self._begun = self._follows = False
        self.queue = queue
        self.store = store
        self.keeper = keeper
        self.recording = recording if recording is not None and recording.available() else None
        self.capture_block = None   # 「錄製視窗的聲音」, where this computer can
        self.engine_status = engine_status
        self._on_switch_to_local = on_switch_to_local
        self._on_download_model = on_download_model
        self._ffmpeg_lookup = ffmpeg if ffmpeg is not None else (lambda: media.ffmpeg_path())
        self._player_factory = player_factory
        self.source = None          # the TranscriptSource of the transcript being reviewed
        self.panel = None           # and its CorrectionPanel
        self._unreadable = None     # the id of the one asked for whose lines cannot be read
        self._gone = False          # because somebody else has deleted its file
        self._open_folder = open_folder or open_in_file_manager
        self._notice = ''           # the queue's last engine notice code
        self._exports = {}          # transcript id -> the files exported for it, oldest first
        self._audio_job = None      # the AudioExportJob running (#123), one at a time
        self._audio_tid = None      # and the transcript it exports
        self._audio_what = None     # (format, number of clips, target) of it, for the log line
        self._checked = set()       # ids ticked in the list, for 「刪除選取」
        self._past_ids = []         # the id of each row of the list
        self._stale = False         # the queue or the store went on while the page was hidden
        self._past_said = None      # what each row of the list says, to build it only for a change
        self._offered = {}          # id -> (what it was made of, whether 「繼續」 is offered)
        self._queued = {}           # id -> (name, path, whether it runs) of the queue's rows
        self._texts = {}            # id -> SessionState of the recordings whose text is still made (#218)
        self._text_from = {}        # id -> (when, how far) the text was at the first look, for the time left
        self._recorded = None       # the id of the one being recorded that is in the list
        self._adding = False        # files are being added: the lists are looked at once, after the last
        self._last_progress = {}    # id -> (processed_s, total_s) the queue last reported
        self._ready_state = None
        self._scroll = None         # (following the newest row, scroll offset) of the open list
        self.setAcceptDrops(True)
        self.building = self._build(open_folder)
        if at_once:
            for _ in self.building:
                pass
            self.begin()

    def _build(self, open_folder):
        """The widgets, a yield after each piece."""
        store = self.store
        base = max(1, self.fontInfo().pixelSize())
        gap = theme.px(theme.FIELD_MARGIN_EM, base)
        self.main_layout = QVBoxLayout(self)
        self.main_layout.setContentsMargins(0, 0, 0, 0)
        self.main_layout.setSpacing(gap)

        # what could not be saved (#351): over both columns, for it need not be the open one
        self.unsaved_message = Message(variant='warning')
        self.unsaved_message.setObjectName('transcripts_unsaved')
        self.retry_button = Button(translate(CONTEXT, TRY_AGAIN), 'basic')
        self.retry_button.clicked.connect(store.retry)
        self.unsaved_folder_button = Button(translate(CONTEXT, OPEN_FOLDER), 'basic')
        self.unsaved_folder_button.clicked.connect(self._open_unsaved_folder)
        self.unsaved_message.add_action(self.retry_button)
        self.unsaved_message.add_action(self.unsaved_folder_button)
        self.unsaved_message.hide()
        self.main_layout.addWidget(self.unsaved_message)
        yield
        # what an earlier end of the program saved elsewhere and nobody could put back (#369)
        self.kept_message = KeptCopies(store.copy_places(), store.delete_copies, self._open_folder)
        self.main_layout.addWidget(self.kept_message)
        yield

        # the drop zone (#98) and what stops us from starting: the top of the queue column (#122),
        # so a wide page has it over the queue only and a narrow one over everything
        self.drop_zone = DropZone(MEDIA_EXTENSIONS)
        yield

        self.requirement = Message(variant='warning')
        self.requirement.setObjectName('transcripts_requirement')
        self.switch_button = Button(translate(CONTEXT, SWITCH_LOCAL), 'basic')
        self.switch_button.clicked.connect(lambda: self._on_switch_to_local())
        self.download_button = Button(translate(CONTEXT, DOWNLOAD_MODEL), 'basic')
        self.download_button.clicked.connect(lambda: self._on_download_model())
        self.requirement.add_action(self.switch_button)
        self.requirement.add_action(self.download_button)
        self.requirement.hide()
        yield

        self.status_line = QLabel()
        self.status_line.setObjectName('transcripts_status')
        self.status_line.setProperty(ROLE, 'field-hint')
        self.status_line.setWordWrap(True)
        self.status_line.hide()

        # one column: the drop zone, the queue and the list -----------------------------------
        self.queue_column = _Column()
        left_layout = QVBoxLayout(self.queue_column)
        left_layout.setContentsMargins(0, 0, 0, 0)
        left_layout.addWidget(self.drop_zone)
        if self.recording is not None:
            self.capture_block = CaptureBlock(room=self.recording.room)
            self.capture_block.startRequested.connect(self._start_recording)
            self.capture_block.stopRequested.connect(self._stop_recording)
            left_layout.addWidget(self.capture_block)
            yield
        left_layout.addWidget(self.requirement)
        left_layout.addWidget(self.status_line)
        # #103: one `ui buttons` group of two icon-only buttons, 「加入檔案」 and the red 「刪除選取」
        # (greyed until a transcript is ticked). No text: the words are the tooltip (the add
        # button's tooltip is set in refresh_engine) and the accessible name.
        self.file_buttons = Buttons()
        self.add_button = Button('', 'primary', icon='plus')
        self.add_button.setObjectName('transcripts_add_button')
        self.add_button.setAccessibleName(translate(CONTEXT, ADD_FILES))
        self.add_button.clicked.connect(self.choose_files)
        self.delete_button = Button('', 'red', icon='trash')
        self.delete_button.setObjectName('transcripts_delete_button')
        self.delete_button.setAccessibleName(translate(CONTEXT, DELETE_SELECTED))
        self.delete_button.setToolTip(translate(CONTEXT, DELETE_SELECTED))
        self.delete_button.clicked.connect(self.delete_selected)
        self.file_buttons.add_button(self.add_button)
        self.file_buttons.add_button(self.delete_button)
        left_layout.addWidget(self.file_buttons, 0, Qt.AlignLeft)
        self.queue_header = DividingHeader(translate(CONTEXT, QUEUE_HEADER))
        self.queue_box = QueueList(self._queue_item)        # a row's widgets are made when it is seen (#456)
        left_layout.addWidget(self.queue_header)
        left_layout.addWidget(self.queue_box)
        self.queue_header.hide()        # nothing is in the queue or the list before `begin`
        self.queue_box.hide()
        yield
        # no header over the list: the tab in the column on the left already says 「逐字稿」 (#103)
        # a click on a cell but the tick box's (and Up / Down, Enter, Space) opens the transcript; a row's
        # widgets are made when it is seen (#497)
        self.past_table = LongTable(['', translate(CONTEXT, COL_FILE), translate(CONTEXT, COL_DATE),
                                     translate(CONTEXT, COL_LENGTH), translate(CONTEXT, COL_CUES), ''],
                                    self._past_widget, wrapping=1, inert_columns=(TICK_COLUMN,))
        # a name breaks where it must: its longest word would otherwise set the width of the page,
        # which has no horizontal scroll bar (#374)
        # (the tick box, the date, the length, the cue count and the buttons on one line each,
        # as wide as their text: only the file name gives way and wraps)
        self.past_table.rowActivated.connect(self._past_row_activated)
        self.past_table.inertCellClicked.connect(self._box_cell_clicked)
        left_layout.addWidget(self.past_table)
        self.past_table.hide()
        yield
        self.empty_hint = QLabel(translate(CONTEXT, EMPTY_HINT))
        self.empty_hint.setProperty(ROLE, 'field-hint')
        self.empty_hint.setWordWrap(True)
        left_layout.addWidget(self.empty_hint)
        left_layout.addStretch(1)

        # the other: the review ---------------------------------------------------------------
        self.detail_column = _Column()
        right_layout = QVBoxLayout(self.detail_column)
        right_layout.setContentsMargins(0, 0, 0, 0)
        self.review_status = Message(variant='info')
        self.review_status.setObjectName('transcripts_review_status')
        right_layout.addWidget(self.review_status)
        yield
        self.missing_message = Message(translate(CONTEXT, MISSING_HEADER),
                                       translate(CONTEXT, MISSING_TEXT), variant='warning')
        self.missing_message.setObjectName('transcripts_missing')
        self.relocate_button = Button(translate(CONTEXT, RELOCATE), 'basic')
        self.relocate_button.clicked.connect(self.relocate)
        self.missing_message.add_action(self.relocate_button)
        right_layout.addWidget(self.missing_message)
        yield
        # in place of the review: a transcript that is in the list, but its lines cannot be read (#324)
        self.unreadable_message = Message(translate(CONTEXT, UNREADABLE_HEADER), variant='warning', anywhere=True)
        self.unreadable_message.setObjectName('transcripts_unreadable')
        self.unreadable_button = Button(translate(CONTEXT, OPEN_FOLDER), 'basic')
        self.unreadable_button.clicked.connect(self._open_unreadable_folder)
        self.unreadable_message.add_action(self.unreadable_button)
        right_layout.addWidget(self.unreadable_message)
        # the sentences (#122): they take all the height the column has, and the export toolbox
        # is the last thing under them
        self.review_box = QWidget()
        self.review_host = QVBoxLayout(self.review_box)
        self.review_host.setContentsMargins(0, 0, 0, 0)
        right_layout.addWidget(self.review_box)
        self.review_hint = QLabel(translate(CONTEXT, REVIEW_HINT))
        self.review_hint.setProperty(ROLE, 'field-hint')
        self.review_hint.setWordWrap(True)
        right_layout.addWidget(self.review_hint)
        yield
        self.toolbox = ExportToolbox(opener=open_folder, at_once=False)
        yield from self.toolbox.building
        self.export_button = self.toolbox.export_button
        self.export_audio_button = self.toolbox.export_audio_button
        self.toolbox.exportRequested.connect(self.export)
        self.toolbox.exportAudioRequested.connect(self.export_audio)
        self.toolbox.audioCancelRequested.connect(self.cancel_audio_export)
        right_layout.addWidget(self.toolbox)
        yield
        right_layout.addStretch(0)
        self._detail_layout = right_layout
        self._detail_spacer = right_layout.count() - 1

        # the settings rows' rule: side by side while each column can have COLUMN_EM
        self.columns = FieldRow(gap * 2, fill_height=True)
        self.columns.add_field(self.queue_column)
        yield
        self.columns.add_field(self.detail_column)
        yield
        self.main_layout.addWidget(self.columns, 1)
        yield
        self._show_review(None)
        yield

    def begin(self):
        """Somebody opens the page: from now on it follows the queue and the store. Once; but when the first
        look at the lists fails, the next visit calls it again (#472)."""
        if self._begun:
            return
        if not self._follows:
            self._follows = True
            self._follow()
        self.refresh_engine()
        self.refresh_lists()
        if self.recording is not None:
            self._sources_changed()
            self._recording_changed()
        self._begun = True
        if self.isVisible():            # its page was opened, and that is what asks for `begin`
            self._shown()

    def _follow(self):
        """Before the first look at the lists, which can already say something (a file that is not saved)."""
        queue, store = self.queue, self.store
        queue.queueChanged.connect(self._queue_changed)
        queue.jobProgress.connect(self._on_progress)
        queue.jobFinished.connect(lambda _tid, _status: self.refresh_lists())
        queue.engineNotice.connect(self._on_notice)
        store.listChanged.connect(self._list_changed)
        store.transcriptChanged.connect(self._on_transcript_changed)
        store.saveFailed.connect(self._on_save_failed)
        store.saveWorked.connect(self._show_unsaved)
        if self.recording is not None:
            self.recording.changed.connect(self._recording_changed)
            self.recording.sourcesChanged.connect(self._sources_changed)
            self.recording.ended.connect(self._recording_ended)

    def two_columns(self):
        """Whether the queue and the detail are side by side at the width the page has now."""
        return self.columns.side_by_side()

    def showEvent(self, event):
        """The lists are looked at if the queue or the store went on meanwhile. That builds only what
        changed, so showing the page again builds nothing (ui-design.md, 'Pages are built once')."""
        super().showEvent(event)
        if self._begun:
            self._shown()

    def _shown(self):
        if self._stale:
            self.refresh_lists()
        self.kept_message.refresh()         # after the store has looked, which keeps or puts back
        if self.recording is not None:
            self.recording.watch(True)
        if self.panel is not None:
            QTimer.singleShot(0, self._apply_scroll)    # the list is rebuilt once it shows

    def hideEvent(self, event):
        """Another page, or the window closed: the queue goes on (spec 5.5) and a draft in
        progress is saved."""
        super().hideEvent(event)
        self.flush_drafts()
        if self.recording is not None:
            self.recording.watch(False)

    def flush_drafts(self):
        """Give the store the text that was typed a moment ago (main.py at the end, too)."""
        if self.source is not None:
            self.source.flush_drafts()

    # -- the sound of a window (#376) --------------------------------------------------------

    def records(self):
        """Whether a window's sound is being recorded."""
        return self.recording is not None and self.recording.recording()

    @Slot()
    def _sources_changed(self):
        self.capture_block.set_sources(self.recording.sources(), self.recording.why_unknown())

    @Slot()
    def _recording_changed(self):
        """Some times a second while one runs. The block stands at the top of the page then, and under
        the drop zone at all other times."""
        block, source = self.capture_block, self.recording.source()
        if (source is not None) != block.is_live():
            if self.isVisible() and not self.findChildren(ClickGuard):
                ClickGuard(self)        # it ended by itself: a hand may be on its way to 「停止」 (#448)
            block.set_live(source)
            column = self.queue_column.layout()
            column.removeWidget(block)
            column.insertWidget(0 if source is not None else 1, block)      # (1: the drop zone is 0)
            self.refresh_lists()
            self.recordingShown.emit(source is not None)
            tid = self.recording.live_tid()
            if tid is not None and self.source is None and self._unreadable is None:
                self._show_review(tid)      # (and the page stays where it is: the user looks at the block)
        elif self.recording.texts().keys() != self._texts.keys():
            self.refresh_lists()
        if source is not None and self.isVisible():
            state = self.recording.state()
            block.show_state(state, self.recording.live_tid() is not None,
                             state.engine_notice and self.notice_text(state.engine_notice))
        self._show_texts()              # also while hidden: a text that waits for the engine says so only once

    def _show_texts(self):
        """How far the text of the ended recordings is, and why it waits: about once a second. A transcript
        that is still made is in the store's memory, so no file is read."""
        waited, now = self._text_notices(), self.recording.texts()
        self._texts = {tid: now.get(tid, state) for tid, state in self._texts.items()}
        for tid, state in self._texts.items():
            item = self.queue_item(tid)
            if item is not None and state.elapsed_s:
                done_s = self._head_processed(tid)
                item.progress.set_percent(100.0 * done_s / state.elapsed_s, '')
                left = self._text_left(tid, state, done_s)
                item.eta_label.setText('' if left is None else translate(CONTEXT, ETA_LEFT).format(time=hms(left)))
        if self._text_notices() != waited:
            self._update_status_line()

    def _text_left(self, tid, state, done_s):
        """Seconds left for the text of an ended recording at its speed since the end; None while nobody knows. A
        wait for the engine says nothing about its speed: the look begins again after it."""
        now = time.monotonic()
        if state.engine_notice not in ('', CHANGED):
            self._text_from.pop(tid, None)
            return None
        began, from_s = self._text_from.setdefault(tid, (now, done_s))
        if now <= began or done_s <= from_s:
            return None
        return max(0.0, state.elapsed_s - done_s) * (now - began) / (done_s - from_s)

    def _head_processed(self, tid):
        try:
            return self.store.head(tid).processed_s
        except (KeyError, OSError, ValueError):     # deleted a moment ago
            return 0.0

    def _text_notices(self):
        """Why the text of ended recordings waits: codes as those of the queue's `engineNotice`."""
        return {state.engine_notice for state in self._texts.values()} - {''}

    @Slot(str, str)
    def _recording_ended(self, tid, reason):
        words = recording_end(self.store, tid, reason)
        if words is not None:
            self.capture_block.show_end(words)

    def _start_recording(self, source):
        def start():
            try:
                self.recording.start(source)
            except OSError as e:            # no folder for it: a full disk, or no right to write
                error_log.report(e, stage=error_log.TRANSCRIPT_SAVE)
        self._move_block(start)

    def _stop_recording(self):
        self._move_block(self.recording.stop)

    def _move_block(self, action):
        """`action`, a click of the user's, moves the block (_recording_changed): it glides (#146), and
        what comes to lie under the pointer does not get the second half of a double click."""
        ClickGuard(self)
        area = scroll_area_of(self)
        if area is None:
            action()
        else:
            BlockGlide.start(area, self.capture_block, action)

    # -- what could not be saved (#351) ------------------------------------------------------

    @Slot(str)
    def _on_save_failed(self, tid):
        """Once for a transcript: the toast and 診斷's list. The message on the page stays until all
        are saved."""
        self._show_unsaved()
        error_log.report(self.store.save_error(tid), stage=error_log.TRANSCRIPT_SAVE)

    @Slot(str)
    def _show_unsaved(self, _tid=None):
        ids = self.store.told_unsaved()
        if ids:
            self.unsaved_message.set_header(translate(CONTEXT, UNSAVED_HEADER).format(
                names=joined(self.store.names(ids))))
            self.unsaved_message.setText(translate(CONTEXT, UNSAVED_TEXT))
        self.unsaved_message.setVisible(bool(ids))

    def _open_unsaved_folder(self):
        """The folder of the first one; the folder of all transcripts when that could not be made."""
        ids = self.store.told_unsaved()
        folder = self.store.folder(ids[0]) if ids else self.store.root
        self._open_folder(os.path.join(folder if os.path.isdir(folder) else self.store.root,
                                       transcript_store.FILE_NAME))

    # -- what stops us from starting ---------------------------------------------------------

    def ffmpeg(self):
        return self._ffmpeg_lookup()

    def can_start(self):
        """True when files may be added now: the engine is usable and FFmpeg is there."""
        return self._blocker() is None

    def _blocker(self):
        """('api' | 'no_model' | 'ffmpeg') or None."""
        status = self.engine_status()
        if status in BLOCKING:
            return status
        if not self.ffmpeg():
            return 'ffmpeg'
        return None

    def refresh_engine(self):
        """Re-ask what stops us from starting (the engine may have been switched or a model
        downloaded since); the caller invokes it after such a change."""
        blocker = self._blocker()
        header = text = ''
        if blocker == API:
            header = translate(CONTEXT, NEEDS_LOCAL_HEADER)
            text = translate(CONTEXT, NEEDS_LOCAL_TEXT)
        elif blocker == NO_MODEL:
            header, text = translate(CONTEXT, NO_MODEL_HEADER), translate(CONTEXT, NO_MODEL_TEXT)
        elif blocker == 'ffmpeg':
            header, text = translate(CONTEXT, NO_FFMPEG_HEADER), no_ffmpeg_text()
        self.requirement.set_header(header)
        self.requirement.setText(text)
        self.requirement.setVisible(blocker is not None)
        self.switch_button.setVisible(blocker == API)
        self.download_button.setVisible(blocker == NO_MODEL)
        self.requirement.actions_widget.setVisible(blocker in (API, NO_MODEL))
        self.add_button.setEnabled(blocker is None)
        # enabled: the button's words, then what it takes; disabled: the reason (the same as the
        # text under the requirement message)
        self.add_button.setToolTip(text if blocker else
                                   translate(CONTEXT, ADD_FILES) + '\n\n'
                                   + translate(CONTEXT, SELECT_FILES_TIP))
        self.drop_zone.set_available(blocker is None, text)
        if blocker != self._ready_state:
            self._ready_state = blocker
            self.refresh_lists()        # 「繼續」 follows the same condition
        self._update_status_line()

    def requirement_text(self):
        """The header of the message that says why we cannot start; '' when we can."""
        return self.requirement.header_text() if not self.requirement.isHidden() else ''

    # -- the status line ---------------------------------------------------------------------

    def _on_notice(self, code):
        self._notice = code
        self._update_status_line()

    @staticmethod
    def notice_text(code):
        """The line for an engine notice code; a code this window does not know reads as a
        failed engine, never as the bare code."""
        return translate(CONTEXT, NOTICES.get(code, NOTICES[FALLBACK_NOTICE]))

    def _update_status_line(self):
        lines = [self.notice_text(code) for code in sorted({self._notice, *self._text_notices()} - {''})]
        if self.engine_status() == CPU and (self.queue.current_id() is not None or self._texts):
            line = translate(CONTEXT, CPU_HINT)
            left = self.queue.remaining_s()
            if left is not None:
                line += ' ' + translate(CONTEXT, ETA).format(time=hms(left))
            lines.append(line)
        self.status_line.setText('\n'.join(lines))
        self.status_line.setVisible(bool(lines))

    def status_text(self):
        return self.status_line.text() if not self.status_line.isHidden() else ''

    # -- the queue and the list --------------------------------------------------------------

    def _queue_changed(self):
        self.refresh_engine()
        self.refresh_lists()

    def _list_changed(self):
        self.refresh_lists()
        shown = self.source.tid if self.source is not None else self._unreadable
        if shown is not None:
            try:
                self.store.head(shown)
            except (KeyError, OSError, ValueError):
                self._show_review(None)

    def refresh_lists(self):
        """The queue's items and the list, from the queue and the store. Once they are built, a hidden
        page only remembers that it has to look when it is shown."""
        if self._adding:
            return
        self._stale = not self.isVisible() and self._past_said is not None
        if self._stale:
            return
        current = self.queue.current_id()
        self._texts = self.recording.texts() if self.recording is not None else {}
        self._text_from = {tid: at for tid, at in self._text_from.items() if tid in self._texts}
        self._recorded = self.recording.live_tid() if self.recording is not None else None
        active = [*self._texts, *([current] if current is not None else []), *self.queue.queued_ids()]
        rows = {}
        for tid in active:
            try:
                transcript = self.store.head(tid)
            except (KeyError, OSError, ValueError):
                continue
            rows[tid] = transcript.source_name, transcript.source_path, tid == current or tid in self._texts
        if rows != self._queued:
            self._queued = rows
            for tid, item in self.queue_box.made().items():
                if tid in rows:
                    item.set_file(*rows[tid])
            self.queue_box.set_rows({tid: name for tid, (name, _path, _running) in rows.items()})
        self._show_progress_now(current)
        has_queue = bool(rows)
        self.queue_header.setVisible(has_queue)
        self.queue_box.setVisible(has_queue)
        self.drop_zone.set_compact(has_queue or self.records())     # the full zone while nothing goes on

        # (what is being recorded is in the block at the top, and in the list only when its text is made now)
        shown = [t for t in self.store.list() if t.id not in set(active)
                 and (t.status != transcript_store.RECORDING or t.id == self._recorded)]
        self._checked &= {t.id for t in shown} - {self._recorded}
        self._show_past(shown)
        self._sync_open_row()
        self.past_table.setVisible(bool(shown))
        self.delete_button.setEnabled(bool(self._checked))
        self.empty_hint.setVisible(not rows and not shown)
        self._update_status_line()
        if self._texts:
            self._show_texts()

    def _show_past(self, shown):
        """The rows of the list. Every step of the queue comes here, and hardly any changes a row: the table
        is built only for a change, and a transcript that stays keeps its widgets."""
        can_start = self.can_start()
        said = []
        for t in shown:
            records = t.id == self._recorded        # its lines are counted at the end, not at each new one
            action = (translate(CONTEXT, RESUME), can_start) if not records and self._can_continue(t) else None
            said.append((t.id, self._name_text(t), time.strftime('%Y-%m-%d', time.localtime(t.created)),
                         hms(t.duration_s), hms(None) if records else str(t.line_count), action))
        if said != self._past_said:
            self._past_said = said
            self._past_ids = [tid for tid, *_rest in said]
            # (no tick box for what is being recorded: it cannot be deleted)
            self.past_table.set_rows([(tid, ('' if tid == self._recorded else (name,), name, *texts, action or ''))
                                      for tid, name, *texts, action in said])
        for tid, box in self.past_table.widgets_of(TICK_COLUMN).items():
            box.setChecked(tid in self._checked)

    def _past_widget(self, tid, column, value, old):
        """A widget of the list (`LongTable`): the tick box, whose value is the name of its row, or
        「繼續」."""
        if column == TICK_COLUMN:
            box = old[1] if old is not None else self._check_box(tid)
            box.setAccessibleName(*value)
            return box
        return old[1] if old is not None and old[0] == value else self._past_action(tid, value)

    def _queue_item(self, tid):
        """The widget of a row of the queue (`QueueList`)."""
        name, path, running = self._queued[tid]
        item = QueueItem(tid, name, path)
        item.clicked.connect(self.open_transcript)
        item.cancelClicked.connect(self._cancel_file)
        item.set_file(name, path, running)
        item.set_open(self.source is not None and self.source.tid == tid)
        return item

    @Slot(str)
    def _cancel_file(self, tid):
        if not self.queue.cancel(tid) and self.recording is not None:
            self.recording.cancel_text(tid)

    def queue_ids(self):
        """The ids of the queue's items, from the top (the running file first)."""
        return self.queue_box.ids()

    def queue_item(self, tid):
        return self.queue_box.item(tid)

    @staticmethod
    def _name_text(transcript):
        suffix = STATUS_SUFFIX.get(transcript.status)
        if suffix is None:
            return transcript.source_name
        return f'{transcript.source_name} ({translate(CONTEXT, suffix)})'

    def _check_box(self, tid):
        box = RowCheck()
        box.setProperty('tid', tid)
        box.setChecked(tid in self._checked)
        box.toggled.connect(lambda on, t=tid: self._set_checked(t, on))
        return box

    def _box_cell_clicked(self, row, _column):
        """The whole cell of a tick box is the box (#460), which has the focus after a click."""
        box = self.past_table.cell_widget(row, 0)
        if box is not None:         # (what is being recorded has none)
            box.click()
            box.setFocus(Qt.MouseFocusReason)

    def _set_checked(self, tid, on):
        if on:
            self._checked.add(tid)
        else:
            self._checked.discard(tid)
        self.delete_button.setEnabled(bool(self._checked))

    def set_checked(self, tid, on=True):
        """Tick or untick a past transcript in the list (what clicking its box does)."""
        if tid in self._past_ids and tid != self._recorded:
            box = self.past_table.widgets_of(TICK_COLUMN).get(tid)
            if box is not None:
                box.setChecked(on)
            self._set_checked(tid, on)      # also where nobody has seen the row yet

    def _buttons(self, entries):
        """A cell of icon buttons (Phosphor icon, the word as tooltip and accessible name, as
        the settings window's refresh button): (icon name, word, handler, enabled) each."""
        host = QWidget()
        layout = QHBoxLayout(host)
        layout.setContentsMargins(0, 0, 0, 0)
        for name, word, handler, enabled in entries:
            button = Button(icon=name)
            button.setToolTip(word)
            button.setAccessibleName(word)
            button.clicked.connect(handler)
            button.setEnabled(enabled)
            layout.addWidget(button)
        return host

    def _past_action(self, tid, action):
        """The last cell: 「繼續」 for a transcript that the queue can continue (interrupted, or failed
        on the way, #271); the other rows have none (a click on the row opens it, #122). `action`: (the
        word, whether it can be pressed)."""
        word, enabled = action
        host = self._buttons([('play', word, lambda _=False: self._resume(tid), enabled)])
        host.setProperty('tid', tid)
        return host

    def _can_continue(self, transcript, look=False):
        """`failure.can_continue`, which looks for the source file. The list is built again at every
        step of the queue, so the answer is kept while the transcript says the same; `look` asks the
        disk again (the one that the user opens)."""
        said = (transcript.status, transcript.error, transcript.source_path, transcript.processed_s,
                transcript.duration_s, bool(transcript.pending), transcript.audio,
                transcript.audio_removed)
        kept = self._offered.get(transcript.id)
        if look or kept is None or kept[0] != said:
            kept = self._offered[transcript.id] = (said, failure.can_continue(self.store, transcript))
        return kept[1]

    def _resume(self, tid):
        if not self.queue.resume(tid):      # something went away since the list was built
            self._offered.pop(tid, None)
            self.open_transcript(tid)       # which says what: the file, its source, its lines (#359)
            self.refresh_lists()

    def _sync_resume(self, tid, offered):
        """The text over the lines speaks of 「繼續」 or not: the list is built again when its row says
        something else, for example because the source file went away since."""
        if tid in self._past_ids:
            cell = self.past_table.cell_widget(self._past_ids.index(tid), RESUME_COLUMN)
            if (cell is not None) != offered:
                self.refresh_lists()

    def _past_row_activated(self, row):
        """A click, Up / Down, Enter or Space on a row of the list."""
        if 0 <= row < len(self._past_ids):
            self.open_transcript(self._past_ids[row])

    def _sync_open_row(self):
        """The row of the open transcript is the highlighted one; none when it is not in the list
        (a file still in the queue, nothing open). Also of one that cannot be read: Up and Down go on
        from it."""
        tid = self.source.tid if self.source is not None else self._unreadable
        row = self._past_ids.index(tid) if tid in self._past_ids else None
        self.past_table.set_active_row(row)

    def _on_progress(self, tid, processed_s, total_s):
        self._last_progress = {tid: (processed_s, total_s)}
        item = self.queue_item(tid)
        if item is not None:
            self._show_progress(item, processed_s, total_s)
        self._update_status_line()

    def _show_progress_now(self, current):
        """A new item starts from the last progress the running file reported."""
        if current is None or current not in self._queued or current not in self._last_progress:
            return
        processed_s, total_s = self._last_progress[current]
        self._show_progress(self.queue_item(current), processed_s, total_s)

    def _show_progress(self, item, processed_s, total_s):
        percent = 100.0 * processed_s / total_s if total_s and total_s > 0 else 0.0
        decoding = self.queue.phase() == 'decoding'
        item.progress.set_percent(percent, translate(CONTEXT, DECODING) if decoding else '')
        left = None if decoding else self.queue.remaining_s()
        item.eta_label.setText('' if left is None else translate(CONTEXT, ETA_LEFT).format(
            time=hms(left)))

    # -- adding files ------------------------------------------------------------------------

    def choose_files(self):
        """The native file dialog, then the queue."""
        if not self.can_start():
            return []
        paths, _selected = QFileDialog.getOpenFileNames(
            self, translate(CONTEXT, OPEN_CAPTION), dialog_folder.folder('media_open'), _filter_text())
        return self.add_files(paths)

    @staticmethod
    def is_supported(path):
        """Whether `path` has one of the types in `MEDIA_EXTENSIONS` (any case)."""
        return os.path.splitext(path)[1].lower().lstrip('.') in MEDIA_EXTENSIONS

    def add_files(self, paths):
        """The one way into the queue: 「加入檔案」 and a drop both end here. Queues
        the files of `paths` of a supported type when we may start and returns the new transcript
        ids; a file of another type is left out and the drop zone says 「不支援這種檔案」."""
        files = [p for p in paths if os.path.isfile(p)]
        if not files or not self.can_start():
            return []
        supported = [p for p in files if self.is_supported(p)]
        if len(supported) < len(files):
            self.drop_zone.flash_refused()
        if not supported:
            return []
        dialog_folder.used('media_open', supported[-1])
        self._adding = True         # the store and the queue speak after each file
        try:
            return self.queue.add(supported)
        finally:
            self._adding = False
            self.refresh_lists()

    @staticmethod
    def _dropped_paths(mime):
        if not mime.hasUrls():
            return []
        return [url.toLocalFile() for url in mime.urls() if url.isLocalFile()]

    def dragEnterEvent(self, event):
        """A drag over the page (not only over the zone): the zone shows whether it will be taken."""
        paths = self._dropped_paths(event.mimeData())
        files = [p for p in paths if os.path.isfile(p)]
        if not self.can_start() or not paths:
            event.ignore()
        elif any(self.is_supported(p) for p in files):
            self.drop_zone.set_state(drop_zone.OVER)
            event.acceptProposedAction()
        else:
            self.drop_zone.set_state(drop_zone.REFUSED)     # nothing here can be transcribed
            event.ignore()

    def dragLeaveEvent(self, event):
        self.drop_zone.set_state(drop_zone.IDLE)
        super().dragLeaveEvent(event)

    def dropEvent(self, event):
        paths = self._dropped_paths(event.mimeData())
        self.drop_zone.set_state(drop_zone.IDLE)
        if paths and self.can_start():
            event.acceptProposedAction()
            self.add_files(paths)
        else:
            event.ignore()

    # -- deleting ----------------------------------------------------------------------------

    def delete_selected(self):
        """Delete the ticked transcripts after asking; True when they were deleted. One that could
        not be deleted is reported (#354), and stays in the list and ticked."""
        ids = sorted(self._checked)
        if not ids:
            return False
        text = translate(CONTEXT, DELETE_TEXT).format(count=len(ids))
        if not Modal.confirm(self, translate(CONTEXT, DELETE_TITLE), text,
                             yes=translate(CONTEXT, DELETE), no=translate(CONTEXT, CANCEL),
                             variant='red'):
            return False
        # The program went on during the question: a recording can have ended and be in the queue.
        held = {self.queue.current_id(), *self.queue.queued_ids(), *self._texts}
        held.update(t.id for t in self.store.list() if t.status == transcript_store.RECORDING)
        ids = [tid for tid in ids if tid not in held]
        if not ids:
            return False
        if self.source is not None and self.source.tid in ids:
            self._show_review(None)     # saves its drafts BEFORE the folder goes
        self._checked -= set(ids)
        if self.keeper is not None:
            for tid in ids:
                self.keeper.release(tid)        # Windows removes no file that is open
        failed = self.store.delete(ids)
        self.kept_message.refresh()         # their copies went with them
        if self.keeper is not None:
            for tid in failed:
                self.keeper.keep(tid)
        for tid in set(ids) - set(failed):
            self._exports.pop(tid, None)
        if failed:
            for tid in failed:
                self.set_checked(tid)
            error_log.report(self.store.delete_error, stage=error_log.TRANSCRIPT_DELETE)
        # a folder that is still there holds files of the user's: an export that was saved into it
        kept = [self.store.folder(tid) for tid in ids if tid not in failed]
        kept = [folder for folder in kept if os.path.isdir(folder)]
        if kept:
            Modal.message(self, translate(CONTEXT, OTHERS_STAY_TITLE),
                          translate(CONTEXT, OTHERS_STAY_TEXT).format(folders='\n'.join(kept)), anywhere=True)
        return not failed

    # -- the review --------------------------------------------------------------------------

    def open_transcript(self, tid):
        """Show a transcript (finished, interrupted or still running) in the review area."""
        try:
            transcript = self.store.load(tid)       # held here: the page must not read it twice
        except KeyError:
            if tid in self._past_ids:       # deleted, not by us: its row is still there, and marked
                self._show_review(None, unreadable=tid, gone=True)
            return False
        except (OSError, ValueError) as e:
            print(f'transcripts: cannot open {tid!r}: {type(e).__name__}')
            transcript = None
        self._show_review(tid if transcript is not None else None,
                          unreadable=tid if transcript is None else None)
        if not self.two_columns():
            QTimer.singleShot(0, self._reveal_detail)
        return transcript is not None

    def _open_unreadable_folder(self):
        """The folder of the transcript that cannot be read, as the export's folder button does it."""
        if self._unreadable is not None:
            self._open_folder(self._unreadable_path())

    def _unreadable_path(self):
        return os.path.join(self.store.folder(self._unreadable), transcript_store.FILE_NAME)

    def _reveal_detail(self):
        """In one column the detail sits under the queue and the list, below what the page
        shows: scroll the page that hosts this view to it, with a glide (#146). The detail itself
        is complete before that; its height may still change on the way, which the glide follows."""
        area = self.parentWidget()
        while area is not None and not isinstance(area, QScrollArea):
            area = area.parentWidget()
        if area is not None:
            # higher than the view: from its first line, with the page's usual gap over it
            motion.glide_to(area, self.detail_column, theme.SCROLL_GLIDE_MS, theme.EASE_IN_OUT,
                            above=self.main_layout.spacing())

    def _close_review(self):
        self.toolbox.flush()
        self.toolbox.clear_source()
        if self.panel is not None:
            self.review_host.removeWidget(self.panel)
            self.panel.hide()
            self.panel.deleteLater()
        if self.source is not None:
            self.source.close()
            self.source.deleteLater()
        self.panel = self.source = None
        self._scroll = None

    def _show_review(self, tid, unreadable=None, gone=False):
        """The transcript `tid`, or none; `unreadable`: the one that was asked for and is damaged, or
        `gone`."""
        self._close_review()
        self._unreadable, self._gone = unreadable, gone
        if tid is not None:
            self.source = TranscriptSource(self.store, tid, ffmpeg=self.ffmpeg, parent=self)
            player = self._player_factory() if self._player_factory is not None else None
            self.panel = CorrectionPanel(state=self.source, pastes=False, shortcuts=False,
                                         player=player, stretch_list=True)
            self.panel.empty_label.setText(translate(CONTEXT, NO_SUBTITLES))
            self.source.labelChanged.connect(self._row_label_changed)
            transcript = self.source.transcript()
            self.toolbox.set_source(transcript.source_name, self._all_cues, self._selected_cues,
                                    self.store.dialog_start(transcript), self._selected_numbers)
            self.toolbox.set_exported(self._exports.get(tid, []))
            self.panel.list.itemSelectionChanged.connect(self.toolbox.refresh)
            self.review_host.addWidget(self.panel)
            self.panel.show()
            self.panel.show_history(select_newest=True)
            # a transcript still being made opens at its newest line, a finished one at its first
            self._scroll = (self.source.transcript().status in LIVE, 0)
            self._apply_scroll()
            QTimer.singleShot(0, self._apply_scroll)    # the list has its size only after this
        for item_id, item in self.queue_box.made().items():
            item.set_open(item_id == tid)
        self._sync_open_row()
        self._refresh_review()

    def _row_label_changed(self, key):
        """An edit changes the text a row's label starts with."""
        if self.panel is None or self.source is None:
            return
        index = int(key)
        item = self.panel.list.item(index)
        if item is not None and index < len(self.source.entries):
            item.setText(self.source.row_label(key, self.source.entries[index][1]))

    def _on_transcript_changed(self, tid):
        if self.source is None or tid != self.source.tid:
            return
        self._remember_scroll()
        added = self.source.add_new()
        if added is not None:       # nearly always new lines at the end: the old ones are not made again (#218)
            if added:
                self._apply_scroll()
            self._refresh_review()
            return
        keys = self.panel.selected_keys()
        changed = self.source.refresh()
        if changed:
            if len(keys) > 1:
                self._reselect(keys)
            self._apply_scroll()
        self._refresh_review()

    # -- following the new lines -------------------------------------------------------------

    def _remember_scroll(self):
        """Where the list is before it is rebuilt: at the bottom (then it follows the new rows)
        or the row offset the user scrolled to (then it stays there)."""
        bar = self.panel.list.verticalScrollBar()
        self._scroll = (bar.value() >= bar.maximum() - AT_BOTTOM_PX, bar.value())

    def _apply_scroll(self):
        if self.panel is None or self._scroll is None:
            return
        following, value = self._scroll
        bar = self.panel.list.verticalScrollBar()
        if following:
            self.panel.list.scrollToBottom()        # (lays out the rows that are new, which `maximum` does not)
        else:
            bar.setValue(value)

    def _reselect(self, keys):
        """A rebuild of the list keeps one selected row; give the Shift range back."""
        wanted = set(keys)
        for index, (key, _text) in enumerate(self.source.entries):
            item = self.panel.list.item(index)
            if item is not None and key in wanted:
                item.setSelected(True)

    def _refresh_review(self):
        """The title, the notices and the export button for the transcript shown."""
        has = self.source is not None
        self.toolbox.setVisible(has)
        damaged = self._unreadable is not None
        if damaged:
            path = self._unreadable_path()
            self.unreadable_message.set_header(
                translate(CONTEXT, GONE_HEADER if self._gone else UNREADABLE_HEADER))
            self.unreadable_message.setText(
                translate(CONTEXT, GONE_TEXT if self._gone else UNREADABLE_TEXT) + '\n' + path)
            self.unreadable_message.setToolTip(path)
            self.unreadable_button.setVisible(os.path.isdir(os.path.dirname(path)))
        self.unreadable_message.setVisible(damaged)
        self.review_hint.setVisible(not has and not damaged)
        # the sentences take the height of the column; with none open the hint is all there is
        self._detail_layout.setStretchFactor(self.review_box, 1 if has else 0)
        self._detail_layout.setStretch(self._detail_spacer, 0 if has else 1)
        if not has:
            self.review_status.hide()
            self.missing_message.hide()
            return
        transcript = self.source.transcript()
        # no title over the sentences (#122): the highlighted row of the list says which file is
        # open, and a screen reader gets the name as the description of the area
        self.review_box.setAccessibleDescription(self._name_text(transcript))
        if self.panel is not None:
            self.panel.setAccessibleDescription(self._name_text(transcript))
        self.toolbox.refresh()          # the lines to write, and how many rows are selected
        status = transcript.status
        header = text = more = ''
        variant = 'info'
        if status == transcript_store.FAILED:
            header, text, variant = (translate(CONTEXT, FAILED_HEADER), failure_text(transcript.error),
                                     'warning')
        elif status == transcript_store.INTERRUPTED:
            header = translate(CONTEXT, INTERRUPTED_HEADER)
            text = failure_text(transcript.error) if transcript.error else ''
        elif status == transcript_store.CANCELLED:
            header = translate(CONTEXT, CANCELLED_HEADER)
        elif status in LIVE and status != transcript_store.RECORDING:   # (the block says that it records)
            text = translate(CONTEXT, RUNNING_TEXT)
        if status in (transcript_store.FAILED, transcript_store.INTERRUPTED):
            offered = self._can_continue(transcript, look=True)
            more = detail(transcript.error)
            text = '\n'.join(filter(None, (
                text, offered and translate(CONTEXT, INTERRUPTED_TEXT),
                more and translate(CONTEXT, FAILED_DETAIL_HINT
                                   if status == transcript_store.FAILED else DETAIL_HINT))))
            self._sync_resume(transcript.id, offered)
        self.review_status.setToolTip(more)
        self.review_status.set_variant(variant)
        self.review_status.set_header(header)
        self.review_status.setText(text)
        self.review_status.setVisible(bool(header or text))
        # (the sound file of a recording comes with its first sound)
        missing = (status != transcript_store.RECORDING
                   and self.store.source_state(transcript) == 'missing')
        if missing:
            self.missing_message.set_header(source_problem(transcript))
            recorded = transcript.kind == transcript_store.KIND_RECORDING   # (no file to choose again)
            self.missing_message.setText(translate(CONTEXT, (
                SOUND_GONE_TEXT if recorded
                else CHANGED_TEXT if is_another_file(transcript) else MISSING_TEXT)))
            self.missing_message.actions_widget.setVisible(not recorded)
        self.missing_message.setVisible(missing)

    def relocate(self):
        """「重新指定位置」: point the transcript at the file again when it is the same one."""
        if self.source is None:
            return False
        transcript = self.source.transcript()
        paths = QFileDialog.getOpenFileName(
            self, translate(CONTEXT, RELOCATE_CAPTION),
            dialog_folder.folder('relocate', own=self.store.dialog_start(transcript)),
            _filter_text())
        path = paths[0] if isinstance(paths, tuple) else paths
        if not path:
            return False
        dialog_folder.used('relocate', path)
        ffmpeg = self.ffmpeg()
        try:
            if not ffmpeg:
                raise media.MediaError('no_ffmpeg')
            duration = media.probe_duration(path, ffmpeg)
        except media.MediaError as e:
            Modal.message(self, translate(CONTEXT, RELOCATE_UNREADABLE), failure_text(str(e)))
            return False
        if not self.store.relocate(transcript.id, path, duration):
            Modal.message(self, translate(CONTEXT, RELOCATE_REFUSED),
                          translate(CONTEXT, RELOCATE_REFUSED_TEXT))
            return False
        self._show_review(transcript.id)        # the audio of the row shown can be loaded now
        return True

    # -- exporting ---------------------------------------------------------------------------

    def _all_cues(self):
        """Every line of the transcript shown, as it is now (the toolbox asks when it writes)."""
        return self.source.cues() if self._can_export() else []

    def _can_export(self):
        """Whether the toolbox has something to write: not before a recording has ended."""
        return self.source is not None and self.source.transcript().status != transcript_store.RECORDING

    def _selected_cues(self):
        """The lines of the rows selected in the list."""
        if not self._can_export() or self.panel is None:
            return []
        return self.source.cues(self.panel.selected_keys())

    def _selected_numbers(self):
        """The place in the transcript (the first line is 1) of each selected row, in the order
        of `_selected_cues`: the number an audio file carries."""
        if self.source is None or self.panel is None:
            return []
        count = len(self.source.transcript().cues)
        return [index + 1 for index in sorted({int(key) for key in self.panel.selected_keys()})
                if 0 <= index < count]

    def export(self):
        """「匯出字幕」: the toolbox asks where, in the platform's dialog, and writes the file;
        returns the path or None. A written file is not announced (#122): the folder button
        joins 「匯出字幕」 and lists it in its tooltip, and stays with this transcript."""
        if self.source is None:
            return None
        path = self.toolbox.export()
        if path:
            self._remember_exports(self.source.tid, [path])
        return path

    def _remember_exports(self, tid, paths):
        """The files written for transcript `tid`, last at the end of its list (the folder button
        opens the folder of the last one)."""
        files = self._exports.setdefault(tid, [])
        fresh = set(paths)
        files[:] = [path for path in files if path not in fresh] + list(paths)
        if self.source is not None and self.source.tid == tid:
            self.toolbox.set_exported(files)

    # -- the audio of each line (#123) -------------------------------------------------------

    def audio_exporting(self):
        """Whether an audio export is running."""
        return self._audio_job is not None

    def export_audio(self):
        """「匯出音訊」: one line asks for a file name, several ask for a folder (and make a new
        one inside it); then FFmpeg cuts the clips from the SOURCE file on a thread of its own,
        and the toolbox shows its progress and 「取消」. Returns the job started, None when
        nothing was started (nothing to write, the recording is gone, no FFmpeg, one is running,
        the dialog was cancelled)."""
        if self.source is None or self._audio_job is not None:
            return None
        clips = self.toolbox.audio_clips()
        if not clips:
            return None
        transcript = self.source.transcript()
        gone = self.store.source_state(transcript) == 'missing'
        if gone and transcript.kind == transcript_store.KIND_RECORDING:
            Modal.message(self, source_problem(transcript), translate(CONTEXT, SOUND_GONE_TEXT))
            return None
        if gone:
            # the same as the playback of a row: no audio without the file, and the way to point
            # at it again (the message above the sentences has the same button)
            if Modal.confirm(self, source_problem(transcript),
                             translate(CONTEXT, CHANGED_TEXT if is_another_file(transcript)
                                       else EXPORT_AUDIO_MISSING),
                             yes=translate(CONTEXT, RELOCATE), no=translate(CONTEXT, CANCEL)):
                self.relocate()
            return None
        ffmpeg = self.ffmpeg()
        if not ffmpeg:
            Modal.message(self, translate(CONTEXT, NO_FFMPEG_HEADER), no_ffmpeg_text())
            return None
        fmt = self.toolbox.audio_format()
        target = self.toolbox.ask_audio_target(clips)
        if target is None:
            print(f'transcripts: export: audio save cancelled ({fmt})')
            return None
        source, count = transcript.source_path, len(clips)
        find = functools.partial(self.store.sound_path, transcript)     # it can become a FLAC meanwhile
        if count == 1:
            def work(on_progress, cancelled):
                on_progress(0, 1)
                files = audio_export.export_single(clips[0], source, ffmpeg, fmt, target, cancelled,
                                                   find=find)
                on_progress(1, 1)
                return files
        else:
            folder_name = self.toolbox.audio_folder_name()

            def work(on_progress, cancelled):
                return audio_export.export_many(clips, source, ffmpeg, fmt, target, folder_name,
                                                on_progress, cancelled, find=find)
        job = AudioExportJob(work, parent=self)
        job.progress.connect(self._on_audio_progress)
        job.finished.connect(self._on_audio_finished)
        self._audio_job, self._audio_tid, self._audio_what = job, transcript.id, (fmt, count)
        self.toolbox.set_audio_busy(True)
        job.start()
        return job

    def cancel_audio_export(self):
        """「取消」 of the progress row: FFmpeg is stopped and nothing is left on disk."""
        if self._audio_job is not None:
            self._audio_job.cancel()

    @Slot(int, int)
    def _on_audio_progress(self, done, total):
        self.toolbox.set_audio_progress(done, total)

    @Slot(object)
    def _on_audio_finished(self, outcome):
        """On the GUI thread: the busy state ends, and the files are the folder button's. One log
        line, never with the transcript's text; a failure goes through `error_log.report` (the
        toast and the 診斷 page)."""
        job, tid, (fmt, count) = self._audio_job, self._audio_tid, self._audio_what
        self._audio_job = self._audio_tid = self._audio_what = None
        self.toolbox.set_audio_busy(False)
        if job is not None:
            job.deleteLater()
        if self.keeper is not None:
            self.keeper.reader_done(tid)    # #574: its FFmpeg had the WAV open
        if outcome.kind == audio_export_job.DONE:
            print(f'transcripts: export: wrote {count} audio file(s) ({fmt}) to '
                  f'{os.path.dirname(outcome.files[-1]) if outcome.files else ""}')
            try:
                self.store.head(tid)
            except (KeyError, OSError, ValueError):
                return          # the transcript was deleted meanwhile: nothing to attach them to
            self._remember_exports(tid, outcome.files)
        elif outcome.kind == audio_export_job.CANCELLED:
            print(f'transcripts: export: audio export cancelled ({fmt}); nothing was kept')
        else:
            print(f'transcripts: export: audio export failed ({fmt}): {outcome.error}')
            error_log.report(outcome.error, stage=error_log.EXPORT)

    def wait_for_audio_export(self, timeout_s=30.0):
        """Block until the export thread is gone (tests, shutdown)."""
        job = self._audio_job
        return True if job is None else job.wait(timeout_s)
