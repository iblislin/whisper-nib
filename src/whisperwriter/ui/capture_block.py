# Copyright 2026 Iblis Lin <iblis@apache.org>
# SPDX-License-Identifier: Apache-2.0
"""
「錄製視窗的聲音」 on the 「逐字稿」 page (#376): choose a program that plays sound, start, stop. One box
with two faces, both built once:

- to choose: the title, a dropdown of the programs with 「開始錄製」 beside it, and one line below. With a
  program chosen the line says that others may have to be told; before the very first recording that
  is a message to be confirmed, once (`capture_notice_seen` in ui-state.json). A second line when the disk
  has room for less than the longest time. After a recording that nobody stopped, why it ended;
- while it records: the sign, the program, the time, the level of the last half minute, 「停止錄製」,
  and one line that says whether sound arrives.

The title says 視窗 (the maintainer's word), the list has programs, because that is what is captured: all
windows of a program come in together, and `AudioSource.name` says so where it matters (「所有分頁」).

The block only shows and asks (`startRequested`, `stopRequested`). The page records, and decides where the
block stands.
"""
import contextlib
import json
import os
import re
import tempfile

from PySide6.QtCore import QEvent, QRectF, QSize, Qt, Signal, Slot
from PySide6.QtGui import QPainter
from PySide6.QtWidgets import QFrame, QHBoxLayout, QLabel, QSizePolicy, QVBoxLayout, QWidget
from fomantic_qt.contrib.download import format_size

from whisperwriter import app_paths, icons
from whisperwriter.i18n import QT_TRANSLATE_NOOP, translate
from whisperwriter.transcripts import live_session
from whisperwriter.ui import tokens
from whisperwriter.ui.stylesheet import ROLE
from whisperwriter.ui.widgets.buttons import Button
from whisperwriter.ui.widgets.colour import qcolor, set_note
from whisperwriter.ui.widgets.inputs import Dropdown
from whisperwriter.ui.widgets.message import Message
from whisperwriter.ui.widgets.waveform import paint_peak_bars

CONTEXT = 'transcripts'
STATE_KEY = 'capture_notice_seen'

SILENT_AFTER_S = 30.0           # this long without sound is worth a word
LEAST_S = 600.0                 # with room for less than this a recording does not begin
LEVELS = 400                    # bars kept: more than a wide page has room for
QUIET_DBFS, LOUD_DBFS = live_session.QUIET_DBFS, -6.0       # the lowest bar, and the highest

TITLE = QT_TRANSLATE_NOOP('transcripts', "Record a window's sound")
CHOOSE = QT_TRANSLATE_NOOP('transcripts', 'Choose a program')
START = QT_TRANSLATE_NOOP('transcripts', 'Start recording')
STOP = QT_TRANSLATE_NOOP('transcripts', 'Stop recording')
PLAYS = QT_TRANSLATE_NOOP('transcripts', '{name}: playing')
IS_SILENT = QT_TRANSLATE_NOOP('transcripts', '{name}: silent now')
CONSENT = QT_TRANSLATE_NOOP(
    'transcripts', 'Tell the others first if they will be recorded. Your microphone is not recorded.')
FIRST_HEADER = QT_TRANSLATE_NOOP('transcripts', 'Before your first recording')
UNDERSTOOD = QT_TRANSLATE_NOOP('transcripts', 'Got it')
NOTHING_PLAYS = QT_TRANSLATE_NOOP('transcripts', 'No program is playing sound')
NOTHING_HELP = QT_TRANSLATE_NOOP('transcripts', 'Play something in the program, and it appears here.')
RECORDING = QT_TRANSLATE_NOOP('transcripts', 'Recording {name}')
STARTING = QT_TRANSLATE_NOOP('transcripts', 'Starting…')
ARRIVES = QT_TRANSLATE_NOOP('transcripts', 'Sound arrives. The transcript is made after you stop.')
SILENT_SECONDS = QT_TRANSLATE_NOOP('transcripts', 'No sound for {count} seconds. Still recording.')
SILENT_MINUTES = QT_TRANSLATE_NOOP('transcripts', 'No sound for {count} minutes. Still recording.')
NO_ROOM = QT_TRANSLATE_NOOP(
    'transcripts', 'The disk has too little room. Free at least {size}, then start again.')
ROOM_FOR = QT_TRANSLATE_NOOP(
    'transcripts', 'The disk has room for about {time}. The recording then stops by itself and is kept.')
HOURS = QT_TRANSLATE_NOOP('transcripts', '{count} hours')
MINUTES = QT_TRANSLATE_NOOP('transcripts', '{count} minutes')


# -- the question before the first recording --------------------------------------------------------

def _ui_state():
    try:
        with open(app_paths.ui_state_path(), encoding='utf-8') as f:
            state = json.load(f)
    except (OSError, ValueError):
        return {}
    return state if isinstance(state, dict) else {}


def notice_seen():
    """Whether the user has confirmed that others may have to be told."""
    return _ui_state().get(STATE_KEY) is True


def remember_notice():
    """Not asked again. Best effort: a file that cannot be written only means one more question. The other
    pages keep their choices in the same file, so it is replaced whole or stays as it is."""
    path = app_paths.ui_state_path()
    folder, part = os.path.dirname(path), None
    try:
        os.makedirs(folder, exist_ok=True)
        state = {**_ui_state(), STATE_KEY: True}
        handle, part = tempfile.mkstemp(prefix=os.path.basename(path) + '.', suffix='.tmp', dir=folder)
        with os.fdopen(handle, 'w', encoding='utf-8', newline='\n') as f:
            json.dump(state, f)
        os.replace(part, path)
    except OSError as e:
        print(f'recording: could not remember the notice: {type(e).__name__}')
        if part is not None:
            with contextlib.suppress(OSError):
                os.remove(part)


# -- the parts --------------------------------------------------------------------------------------

def _px(em, widget):
    return tokens.px(em, max(1, widget.fontInfo().pixelSize()))


def _label(text='', role='field-note', wrap=True):
    label = QLabel(text)
    label.setProperty(ROLE, role)
    label.setTextFormat(Qt.TextFormat.PlainText)        # the name of a program is anybody's text
    label.setWordWrap(wrap)
    return label


def _breakable(name):
    """`name` with places to break in a very long word, or it would make the page wider than the window."""
    return re.sub(r'(\S{24})(?=\S)', '\\1\u200b', name)


def clock_text(seconds):
    whole = max(0, int(seconds))
    return f'{whole // 3600}:{whole // 60 % 60:02d}:{whole % 60:02d}'


def silent_for(state):
    """For how many seconds no sound has arrived in a live_session.SessionState."""
    return 0.0 if state.silent_since_s is None else state.elapsed_s - state.silent_since_s


class LevelBars(QWidget):
    """How loud it was, one bar for each `push`, the newest at the right. Silence is a dotted line."""

    def __init__(self, parent=None):
        super().__init__(parent)
        self.levels = []
        self.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Expanding)

    def sizeHint(self):  # noqa: N802
        return QSize(_px(tokens.DROPDOWN_MIN_WIDTH_EM, self), _px(tokens.STYLE_CARD_PADDING_EM, self))

    def clear(self):
        self.levels = []
        self.update()

    def push(self, dbfs):
        height = (dbfs - QUIET_DBFS) / (LOUD_DBFS - QUIET_DBFS)
        self.levels = [*self.levels[1 - LEVELS:], min(1.0, max(0.0, height))]
        self.update()

    def paintEvent(self, _event):  # noqa: N802
        painter = QPainter(self)
        painter.setRenderHint(QPainter.Antialiasing)
        ratio = max(1, self.fontInfo().pixelSize()) / tokens.SEMANTIC_REM_PX
        bar, gap = tokens.WAVE_BAR_PX * ratio, tokens.WAVE_GAP_PX * ratio
        paint_peak_bars(painter, QRectF(self.rect()), self.levels, bar, gap, qcolor(tokens.PRIMARY))
        painter.end()


class CaptureBlock(QFrame):
    startRequested = Signal(object)     # the live_session.AudioSource to record
    stopRequested = Signal()

    def __init__(self, parent=None, room=None):
        """`room()` returns the program_recording.Room on the disk, or None; asked when a program is chosen
        and at each press of the start button."""
        super().__init__(parent)
        self._room = room or (lambda: None)
        self._room_for = None           # the key of the program that the room was looked at for
        self.setObjectName('transcripts_capture')
        self.setProperty('recording', False)
        self._sources = None            # None: not known yet
        self._shown = None              # what the dropdown says now
        self._live = False
        strip = _px(tokens.FIELD_BAR_EM, self)
        self.setStyleSheet(
            f'QFrame#transcripts_capture {{ background: {tokens.BODY_BACKGROUND};'
            f' border: 1px solid {tokens.BORDER_SEGMENT}; border-radius: {tokens.RADIUS_PX}px; }}'
            f'QFrame#transcripts_capture[recording="true"] {{ background: {tokens.PAGE_BACKGROUND};'
            f' border-left: {strip}px solid {tokens.RED}; }}')
        # not Fixed: that caps the height at the hint, and a text that wraps once more is cut
        self.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Preferred)
        layout = QVBoxLayout(self)
        layout.setContentsMargins(*(4 * (_px(tokens.SEGMENT_PADDING_EM, self),)))
        layout.setSpacing(0)
        self.chooser, self.recorder = QWidget(), QWidget()
        self._build_chooser()
        self._build_recorder()
        layout.addWidget(self.chooser)
        layout.addWidget(self.recorder)
        self.recorder.hide()
        self._show_choice()

    def _column(self, host):
        column = QVBoxLayout(host)
        column.setContentsMargins(0, 0, 0, 0)
        column.setSpacing(_px(tokens.DROP_ZONE_ICON_GAP_EM, self))
        return column

    def _row(self, gap_em):
        row = QHBoxLayout()
        row.setSpacing(_px(gap_em, self))
        return row

    def _build_chooser(self):
        column = self._column(self.chooser)
        column.addWidget(_label(translate(CONTEXT, TITLE), 'field-label'))
        row = self._row(tokens.ACTION_GAP_EM)
        self.dropdown = Dropdown([(None, translate(CONTEXT, CHOOSE))])
        self.dropdown.setObjectName('transcripts_capture_programs')
        self.dropdown.setAccessibleName(translate(CONTEXT, TITLE))
        self.dropdown.valueChanged.connect(lambda _key: self._show_choice())
        self.start_button = Button(translate(CONTEXT, START), 'primary')
        self.start_button.setObjectName('transcripts_capture_start')
        self.start_button.setFixedHeight(self.dropdown.sizeHint().height())     # one height in the row
        self.start_button.clicked.connect(self._start)
        row.addWidget(self.dropdown, 1)
        row.addWidget(self.start_button)
        column.addLayout(row)
        self.choice_note = _label()
        column.addWidget(self.choice_note)
        self.first_notice = Message(translate(CONTEXT, FIRST_HEADER), translate(CONTEXT, CONSENT),
                                    variant='info')
        self.first_notice.setObjectName('transcripts_capture_first')
        self.understood_button = self.first_notice.add_action(
            Button(translate(CONTEXT, UNDERSTOOD), 'primary'))
        self.understood_button.clicked.connect(self._confirm_notice)
        column.addWidget(self.first_notice)
        self._notice_seen = notice_seen()
        self.room_note = _label()
        self.room_note.hide()
        column.addWidget(self.room_note)
        self.end_notice = Message('', '', variant='info')
        self.end_notice.setObjectName('transcripts_capture_end')
        self.end_button = self.end_notice.add_action(Button(translate(CONTEXT, UNDERSTOOD)))
        self.end_button.clicked.connect(self._end_read)
        self.end_notice.hide()
        column.addWidget(self.end_notice)

    def _build_recorder(self):
        column = self._column(self.recorder)
        head = self._row(tokens.DROP_ZONE_ICON_GAP_EM)
        self.sign = QLabel()
        self.name_label = _label(role='field-label')
        self.time_label = _label(role='field-label', wrap=False)
        head.addWidget(self.sign)
        head.addWidget(self.name_label, 1)
        head.addWidget(self.time_label)
        column.addLayout(head)
        row = self._row(tokens.ACTION_GAP_EM)
        self.level_bars = LevelBars()
        self.stop_button = Button(translate(CONTEXT, STOP), 'primary')
        self.stop_button.setObjectName('transcripts_capture_stop')
        self.stop_button.clicked.connect(lambda: self.stopRequested.emit())
        row.addWidget(self.level_bars, 1)
        row.addWidget(self.stop_button)
        column.addLayout(row)
        self.state_note = _label()
        column.addWidget(self.state_note)
        self.render_icons()

    def render_icons(self, dpr=None):
        side = _px(tokens.VTAB_ICON_EM, self)
        ratio = self.devicePixelRatioF() if dpr is None else dpr
        self.sign.setPixmap(icons.pixmap('record', side, qcolor(tokens.RED), ratio))
        self.sign.setFixedSize(QSize(side, side))

    def event(self, event):
        if event.type() == QEvent.Type.DevicePixelRatioChange and hasattr(self, 'state_note'):
            self.render_icons()
        return super().event(event)

    # -- to choose -------------------------------------------------------------------------------

    def set_sources(self, sources):
        """The programs of the list (AudioSource), None while they are not known yet. The chosen one
        stays chosen for as long as it is in the list."""
        self._sources = sources
        self._show_choice()

    def chosen(self):
        """The AudioSource that is chosen, or None."""
        key = self.dropdown.value()
        return next((s for s in self._sources or () if s.key == key), None)

    def _show_choice(self):
        nothing = self._sources is not None and not self._sources
        first = translate(CONTEXT, NOTHING_PLAYS if nothing else CHOOSE)
        items = [(None, first)] + [
            (s.key, translate(CONTEXT, PLAYS if s.playing else IS_SILENT).format(name=s.name))
            for s in self._sources or ()]
        if items != self._shown:
            self._shown = items
            self.dropdown.set_items(items)          # (comes back here when the chosen one has gone)
            self.dropdown.set_item_hidden(0, True)  # what the box says before a choice is no choice
        self.dropdown.setEnabled(not nothing)
        key = self.dropdown.value()
        chosen = self.chosen() is not None
        if not chosen:
            self._room_for = None
            self.room_note.hide()
        elif key != self._room_for:
            self._room_for = key
            self._look_at_room()
        self.start_button.setEnabled(chosen and self._notice_seen)
        self.first_notice.setVisible(chosen and not self._notice_seen)
        self.choice_note.setText(translate(CONTEXT, NOTHING_HELP if nothing else CONSENT))
        self.choice_note.setVisible(nothing or (chosen and self._notice_seen))

    def _confirm_notice(self):
        self._notice_seen = True
        remember_notice()
        self._show_choice()
        self.start_button.setFocus(Qt.FocusReason.OtherFocusReason)

    def _look_at_room(self):
        """Say what the disk has room for when that is less than the longest time; whether it is enough to
        begin. The start button stays as it is: the next press looks again."""
        room = self._room()
        note, level = '', 'normal'
        if room is not None and room.seconds < LEAST_S:
            level = 'warning'
            note = translate(CONTEXT, NO_ROOM).format(size=format_size(room.missing_for(LEAST_S)))
        elif room is not None and room.seconds < (room.limit_s or live_session.MAX_SESSION_S):
            count, words = ((int(room.seconds // 3600), HOURS) if room.seconds >= 2 * 3600
                            else (int(room.seconds // 600) * 10, MINUTES))
            note = translate(CONTEXT, ROOM_FOR).format(time=translate(CONTEXT, words).format(count=count))
        set_note(self.room_note, note, level)
        self.room_note.setVisible(bool(note))
        return level == 'normal'

    def _start(self):
        source = self.chosen()
        if source is not None and self._look_at_room():
            self.startRequested.emit(source)

    def show_end(self, ended):
        """Why the last recording stopped, although nobody stopped it (a failure_words.Ended), until it is
        read or the next one begins."""
        self.end_notice.set_variant('warning' if ended.wrong else 'info')
        self.end_notice.set_header(ended.header)
        self.end_notice.setText(ended.text)
        self.end_notice.show()

    @Slot()
    def _end_read(self):
        self.dropdown.setFocus(Qt.FocusReason.OtherFocusReason)     # (as in set_live)
        self.end_notice.hide()

    # -- while it records ------------------------------------------------------------------------

    def is_live(self):
        """Whether the block shows a recording."""
        return self._live

    def set_live(self, source):
        """Show the recording of `source`, or with None the choice again."""
        live = source is not None
        if live:
            self.name_label.setText(translate(CONTEXT, RECORDING).format(name=_breakable(source.name)))
            self.level_bars.clear()
            self.end_notice.hide()
        if live == self._live:
            return
        self._live = live
        had_focus = self.isAncestorOf(self.window().focusWidget()) if self.window().focusWidget() else False
        comes, goes = (self.recorder, self.chooser) if live else (self.chooser, self.recorder)
        comes.show()
        if had_focus:           # before the other goes: Qt would give it to whatever is next, and scroll there
            (self.stop_button if live else self.dropdown).setFocus(Qt.FocusReason.OtherFocusReason)
        goes.hide()
        self.setProperty('recording', live)
        self.style().unpolish(self)
        self.style().polish(self)

    def show_state(self, state):
        """The live_session.SessionState, some times a second: only what differs is painted."""
        time_text = clock_text(state.elapsed_s)
        if time_text != self.time_label.text():
            self.time_label.setText(time_text)
        starting = state.phase == live_session.STARTING
        if not starting:
            self.level_bars.push(state.level_dbfs)
        silent = silent_for(state)
        level = 'normal'
        if starting:
            note = translate(CONTEXT, STARTING)
        elif silent >= SILENT_AFTER_S:
            level = 'warning'
            count, text = ((int(silent), SILENT_SECONDS) if silent < 120
                           else (int(silent // 60), SILENT_MINUTES))
            note = translate(CONTEXT, text).format(count=count)
        else:
            note = translate(CONTEXT, ARRIVES)
        if note != self.state_note.text():
            set_note(self.state_note, note, level)
