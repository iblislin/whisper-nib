# Copyright 2026 Iblis Lin <iblis@apache.org>
# SPDX-License-Identifier: Apache-2.0
"""
「錄製視窗的聲音」 on the 「逐字稿」 page (#376): choose a program that plays sound, start, stop. One
`ui segment`, a `ui red segment` while it records (#460), with two faces, both built once:

- to choose: the title, a dropdown of the programs with 「開始錄製」 beside it, and one line below. With a
  program chosen the line says that others may have to be told; before the very first recording that
  is a message to be confirmed, once (`capture_notice_seen` in ui-state.json). A second line when the disk
  has room for less than the longest time. After a recording that nobody stopped, why it ended;
- while it records: the sign, the program, the time, the level of the last seconds, 「停止」,
  and one line that says whether sound arrives, and with live text (#218) how far the text is behind.

The title says 視窗 (the maintainer's word), the list has programs, because that is what is captured: all
windows of a program come in together, and `AudioSource.name` says so where it matters (「所有分頁」).

The block only shows and asks (`startRequested`, `stopRequested`). The page records, and decides where the
block stands.
"""
import re
import time

from PySide6.QtCore import QEvent, QSize, Qt, Signal, Slot
from PySide6.QtGui import QFontInfo, QPainter
from PySide6.QtWidgets import QHBoxLayout, QLabel, QSizePolicy, QVBoxLayout, QWidget
from fomantic_qt.contrib.download import format_size
from fomantic_qt.segment import Segment

from whispernib import icons, ui_state
from whispernib.i18n import QT_TRANSLATE_NOOP, translate
from whispernib.transcripts import live_session
from whispernib.transcripts.queue import CHANGED
from whispernib.ui import tokens
from whispernib.ui.failure_words import failure_text
from whispernib.ui.label_scale import label_scale, size_percent
from whispernib.ui.rec_indicator import WAVE_FPS, WAVE_PEAK_MS, RecIndicator, plain_label_font, wave_bar
from whispernib.ui.stylesheet import ROLE
from whispernib.ui.widgets.bar_picture import BarPicture
from whispernib.ui.widgets.buttons import Button
from whispernib.ui.widgets.colour import qcolor, set_note
from whispernib.ui.widgets.inputs import Dropdown
from whispernib.ui.widgets.message import Message
from whispernib.ui.widgets.screen_beat import ScreenBeat
from whispernib.ui.widgets.waveform import LevelGlide

CONTEXT = 'transcripts'
STATE_KEY = 'capture_notice_seen'

SILENT_AFTER_S = 30.0           # this long without sound is worth a word
LEAST_S = 600.0                 # with room for less than this a recording does not begin
BEHIND_S = 5.0                  # text this far behind the sound is worth a word
LEVELS = 400                    # levels kept, 4 a second: more than a wide page has room for
QUIET_DBFS, LOUD_DBFS = live_session.QUIET_DBFS, -6.0       # the lowest bar, and the highest

TITLE = QT_TRANSLATE_NOOP('transcripts', "Record a window's sound")
CHOOSE = QT_TRANSLATE_NOOP('transcripts', 'Choose a program')
START = QT_TRANSLATE_NOOP('transcripts', 'Start recording')
STOP = QT_TRANSLATE_NOOP('transcripts', 'Stop')
STOP_WHOLE = QT_TRANSLATE_NOOP('transcripts', 'Stop recording')     # its tooltip and accessible name
PLAYS = QT_TRANSLATE_NOOP('transcripts', '{name}: playing')
IS_SILENT = QT_TRANSLATE_NOOP('transcripts', '{name}: silent now')
CONSENT = QT_TRANSLATE_NOOP(
    'transcripts', 'Tell the others first if they will be recorded. Your microphone is not recorded.')
FIRST_HEADER = QT_TRANSLATE_NOOP('transcripts', 'Before your first recording')
UNDERSTOOD = QT_TRANSLATE_NOOP('transcripts', 'Got it')
NOTHING_PLAYS = QT_TRANSLATE_NOOP('transcripts', 'No program is playing sound')
NOTHING_HELP = QT_TRANSLATE_NOOP('transcripts', 'Play something in the program, and it appears here.')
ALL_TABS = QT_TRANSLATE_NOOP('transcripts', '{name} (all tabs)')
CANNOT = QT_TRANSLATE_NOOP('transcripts', 'Recording is not possible now')
UNKNOWN = QT_TRANSLATE_NOOP(
    'transcripts', 'Windows does not say which programs play sound. This is tried again by itself.')
RECORDING = QT_TRANSLATE_NOOP('transcripts', 'Recording {name}')
STARTING = QT_TRANSLATE_NOOP('transcripts', 'Starting…')
ARRIVES = QT_TRANSLATE_NOOP('transcripts', 'Sound arrives. The transcript is made after you stop.')
ARRIVES_LIVE = QT_TRANSLATE_NOOP('transcripts', 'Sound arrives. The transcript is made while it records.')
BEHIND_SECONDS = QT_TRANSLATE_NOOP('transcripts', 'Sound arrives. The transcript is {count} seconds behind.')
BEHIND_MINUTES = QT_TRANSLATE_NOOP('transcripts', 'Sound arrives. The transcript is {count} minutes behind.')
SILENT_SECONDS = QT_TRANSLATE_NOOP('transcripts', 'No sound for {count} seconds. Still recording.')
SILENT_MINUTES = QT_TRANSLATE_NOOP('transcripts', 'No sound for {count} minutes. Still recording.')
NO_ROOM = QT_TRANSLATE_NOOP(
    'transcripts', 'The disk has too little room. Free at least {size}, then start again.')
ROOM_FOR = QT_TRANSLATE_NOOP(
    'transcripts', 'The disk has room for about {time}. The recording then stops by itself and is kept.')
HOURS = QT_TRANSLATE_NOOP('transcripts', '{count} hours')
MINUTES = QT_TRANSLATE_NOOP('transcripts', '{count} minutes')


# -- the question before the first recording --------------------------------------------------------

def notice_seen():
    """Whether the user has confirmed that others may have to be told."""
    return ui_state.read().get(STATE_KEY) is True


def remember_notice():
    """Not asked again. Best effort: a file that cannot be written only means one more question."""
    error = ui_state.remember(STATE_KEY, True)
    if error is not None:
        print(f'recording: could not remember the notice: {type(error).__name__}')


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


def _how_long(seconds, in_seconds, in_minutes):
    count, text = (int(seconds), in_seconds) if seconds < 120 else (int(seconds // 60), in_minutes)
    return translate(CONTEXT, text).format(count=count)


def silent_for(state):
    """For how many seconds no sound has arrived in a live_session.SessionState."""
    return 0.0 if state.silent_since_s is None else state.elapsed_s - state.silent_since_s


class LevelBars(QWidget):
    """How loud it was, the newest at the right. Silence is a dotted line.

    The wave runs like the one of the status label on this screen (#544): the same bars, and a level
    needs WAVE_PEAK_MS from one bar to the next. The bars themselves stand still, as there. A `push` comes only
    each live_session.TICK_MS, so the levels between two are a glide (LevelGlide), and the wave is that
    much behind the sound. It repaints WAVE_FPS times a second, as the label does for the voice: more would
    make it smoother than the label, and the pace of the screen costs twice as much for a recording of hours.
    The clock runs only while a bar moves and somebody can see it: not in silence, not on a hidden page or in
    a minimised window."""

    def __init__(self, parent=None, clock=time.monotonic, ground=None):
        """`ground`: the colour of what it stands on. With it nothing behind the wave is painted in a frame."""
        super().__init__(parent)
        self._clock = clock
        self._ground = ground
        if ground is not None:
            self.setAttribute(Qt.WidgetAttribute.WA_OpaquePaintEvent)
        self.glide = LevelGlide(live_session.TICK_MS / 1000, LEVELS)
        self._bar = self._gap = 1.0
        self._picture = None
        self.beat = ScreenBeat(self, round(1000 / WAVE_FPS))
        self.beat.timeout.connect(self._frame)
        self.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Expanding)

    def sizeHint(self):  # noqa: N802
        return QSize(_px(tokens.DROPDOWN_MIN_WIDTH_EM, self), _px(tokens.STYLE_CARD_PADDING_EM, self))

    def clear(self):
        self.glide.clear()
        self._look()
        self.update()

    def push(self, dbfs):
        height = (dbfs - QUIET_DBFS) / (LOUD_DBFS - QUIET_DBFS)
        self.glide.report(self._clock(), min(1.0, max(0.0, height)))
        self._look()

    def speed(self):
        """Logical px a second."""
        return (self._bar + self._gap) / (WAVE_PEAK_MS / 1000)

    def heights(self):
        """The bars as they stand now (0..1), oldest first, as many as fit."""
        newest = self.glide.shown_until(self._clock())
        return self.glide.at([newest - i * WAVE_PEAK_MS / 1000 for i in range(self._bars().count)])[::-1]

    def _bars(self):
        """The BarPicture for this size; made again only when that changes."""
        dpr = self.devicePixelRatioF()
        shape = (round(self.width() * dpr), round(self.height() * dpr), self._bar * dpr, self._gap * dpr)
        if self._picture is None or self._picture.shape[:4] != shape:
            self._picture = BarPicture(*shape, qcolor(tokens.PRIMARY))
        return self._picture

    def _look(self):
        """The bars of the label on this screen, and whether there is something to move. Some times a second:
        the screen and the label's size can change meanwhile."""
        scale = label_scale(self.screen().geometry(), size_percent(RecIndicator._configured_size()))
        self._bar, self._gap = wave_bar(QFontInfo(plain_label_font(scale)).pixelSize(), self.devicePixelRatioF())
        if self._seen() and self._moves():
            self.beat.start()
        else:
            self.beat.stop()

    def _seen(self):
        return self.isVisible() and not self.window().isMinimized()

    def _moves(self):
        """Whether a bar that is not 0 is in sight, or on its way."""
        oldest = self.glide.shown_until(self._clock()) - self.width() / self.speed()
        return self.glide.flat_from() > oldest

    def _frame(self):
        if not self._seen():
            self.beat.stop()
            return
        self.update()
        if not self._moves():       # (this frame paints the last of it)
            self.beat.stop()

    def showEvent(self, event):  # noqa: N802
        super().showEvent(event)
        self._look()

    def hideEvent(self, event):  # noqa: N802
        super().hideEvent(event)
        self.beat.stop()

    def paintEvent(self, _event):  # noqa: N802
        picture = self._bars()
        image = picture.image(self.heights())
        image.setDevicePixelRatio(self.devicePixelRatioF())
        painter = QPainter(self)
        if self._ground is not None:
            painter.fillRect(self.rect(), self._ground)
        painter.drawImage(0, 0, image)
        painter.end()


class CaptureBlock(QWidget):
    startRequested = Signal(object)     # the live_session.AudioSource to record
    stopRequested = Signal()

    def __init__(self, parent=None, room=None):
        """`room()` returns the program_recording.Room on the disk, or None; asked when a program is chosen
        and at each press of the start button."""
        super().__init__(parent)
        self._room = room or (lambda: None)
        self._room_for = None           # the key of the program that the room was looked at for
        self.setObjectName('transcripts_capture')
        self._sources = None            # None: not known yet, or never, for the reason `_why`
        self._why = None                # the code of a live_session.CaptureUnavailable
        self._shown = None              # what the dropdown says now
        self._live = False
        # not Fixed: that caps the height at the hint, and a text that wraps once more is cut
        self.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Preferred)
        around = QVBoxLayout(self)
        around.setContentsMargins(0, 0, 0, 0)
        self.segment = Segment(width=None, flush=True)
        around.addWidget(self.segment)
        layout = self.segment.content_layout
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
        column.setSpacing(_px(tokens.CAPTURE_GAP_EM, self))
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
        self.start_button = Button(translate(CONTEXT, START), 'primary', icon='record', labeled=True)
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
        head = self._row(tokens.CAPTURE_GAP_EM)
        self.sign = QLabel()
        self.name_label = _label(role='field-label')
        self.time_label = _label(role='field-label', wrap=False)
        head.addWidget(self.sign)
        head.addWidget(self.name_label, 1)
        head.addWidget(self.time_label)
        column.addLayout(head)
        row = self._row(tokens.ACTION_GAP_EM)
        self.level_bars = LevelBars(ground=self.segment.style_now().box.background)
        self.stop_button = Button(translate(CONTEXT, STOP), 'primary', icon='stop', labeled=True)
        self.stop_button.setToolTip(translate(CONTEXT, STOP_WHOLE))
        self.stop_button.setAccessibleName(translate(CONTEXT, STOP_WHOLE))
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

    def set_sources(self, sources, why=None):
        """The programs of the list (AudioSource), None while they are not known yet; `why`: the code that says
        why they cannot be known. The chosen one stays chosen for as long as it is in the list."""
        self._sources, self._why = sources, why
        self._show_choice()

    def chosen(self):
        """The AudioSource that is chosen, or None."""
        key = self.dropdown.value()
        return next((s for s in self._sources or () if s.key == key), None)

    def _show_choice(self):
        nothing = self._sources is not None and not self._sources
        first = translate(CONTEXT, CANNOT if self._why else NOTHING_PLAYS if nothing else CHOOSE)
        items = [(None, first)] + [
            (s.key, translate(CONTEXT, PLAYS if s.playing else IS_SILENT).format(
                name=translate(CONTEXT, ALL_TABS).format(name=s.name) if s.all_tabs else s.name))
            for s in self._sources or ()]
        if items != self._shown:
            self._shown = items
            self.dropdown.set_items(items)          # (comes back here when the chosen one has gone)
            self.dropdown.set_item_hidden(0, True)  # what the box says before a choice is no choice
        self.dropdown.setEnabled(not nothing and not self._why)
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
        note = translate(CONTEXT, NOTHING_HELP if nothing else CONSENT)
        if self._why:
            note = (failure_text(self._why) if self._why in live_session.KNOWN_REASONS
                    else translate(CONTEXT, UNKNOWN))
        set_note(self.choice_note, note, 'warning' if self._why else 'normal')
        self.choice_note.setVisible(bool(self._why) or nothing or (chosen and self._notice_seen))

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
        self.segment.set_colour('red' if live else None)

    def show_state(self, state, live_text=False, notice=''):
        """The live_session.SessionState, some times a second: only what differs is painted. `live_text`: the
        text is made while it records; `notice`: its `engine_notice` in words. In the one line the sound goes
        first: what is not recorded is lost, and the text can still be made later."""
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
            note = _how_long(silent, SILENT_SECONDS, SILENT_MINUTES)
        elif notice and state.engine_notice != CHANGED:
            note = notice
        elif state.lag_s >= BEHIND_S:
            note = _how_long(state.lag_s, BEHIND_SECONDS, BEHIND_MINUTES)
        else:                       # (that the settings changed is true until the end, so it goes last)
            note = notice or translate(CONTEXT, ARRIVES_LIVE if live_text else ARRIVES)
        if note != self.state_note.text():
            set_note(self.state_note, note, level)
