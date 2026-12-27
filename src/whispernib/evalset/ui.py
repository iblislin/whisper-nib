# Copyright 2026 Iblis Lin <iblis@apache.org>
# SPDX-License-Identifier: Apache-2.0
"""
Qt front end for building the eval set: blind listening and read-aloud.

Two windows, one store (``evalset.store``):

- ``ListenWindow``: plays one of the user's own past recordings and asks what was said.
  Nothing the app's own models heard is ever shown; this module never reads index.tsv itself
  (only the store does, and it returns file names and durations, never text), so the typed
  reference cannot be anchored by their transcripts. The one exception is a DRAFT from a
  third-party model (the stock large-v3-turbo, in no comparison) that tools/evalset_drafts.py
  may have left in ``<recordings>/evalset/drafts.jsonl``: it prefills the box, a line says so,
  and the saved row is flagged ``assisted`` so scoring can split it from the blind clips.
- ``ReadWindow``: shows a script sentence, records the user reading it, and saves the take
  with an editable reference (the user may read something other than what was printed).

Both windows end with a 「已完成」 list of the clips saved so far. Opening one (a click) plays
its saved audio, puts its text in the box and turns Save into 「更新」: an update appends a new
version of the row (``store.update_clip``), and 「退回待標清單」 withdraws the clip back to the
to-do queue (``store.withdraw_clip``) after a confirmation. History is never rewritten. The
clip that was being labelled is parked meanwhile and comes back, with its typed text, when
the edit is over.

References are typed WITHOUT filler words (a hint under the box says so); scoring drops the
same fillers from both sides (``metrics.strip_fillers``). Saving a long clip with (nearly)
the draft as it was asks first, because a draft shown but not really checked is the one way
a blind-ish label goes wrong.

Audio playback and recording sit behind ``new_player`` and ``Recorder`` so tests can swap them.
Playback is the app's own ``AudioPlayer`` (sounddevice), the one the correction view uses, so it
works on Windows as well as Linux. Every temporary wav (a ±3 s seek slice, a replay of a fresh
take) lives in ``<recordings>/evalset/`` (mode 700) as a mode-600 file and is deleted when it is
no longer playing.
"""
import glob
import os
import re
import tempfile
import threading
import time

import numpy as np
import sounddevice as sd
import soundfile as sf
from PySide6.QtCore import Qt
from PySide6.QtGui import QCursor, QFont, QGuiApplication, QShortcut, QTextCursor
from PySide6.QtWidgets import (
    QApplication, QFrame, QHBoxLayout, QLabel, QPlainTextEdit, QScrollArea,
    QVBoxLayout, QWidget,
)

from whispernib import audio_clip, sound_devices
from whispernib.audio_player import AudioPlayer
from whispernib.ui.widgets.buttons import Button
from whispernib.ui.widgets.clipboard_calls import clipboard_key
from whispernib.evalset import metrics, store
from whispernib.ui.widgets.modal import Modal
from whispernib.ui.widgets.table import Table
from whispernib.ui.tokens import (
    BODY_BACKGROUND, ERROR_TEXT, LABEL_TEXT, PAGE_BACKGROUND, TEXT, px,
)
from whispernib.ui.widgets.worker_relay import WorkerRelay

# Same size as the correction popup (src/whispernib/ui/correction_popup.py).
FONT_POINT_SIZE = 13
SEEK_SECONDS = 3.0
PAUSE_SHORTCUT = 'Ctrl+P'
DRAFT_TEXT = '草稿：原版 large-v3-turbo（請改到正確）'
DRAFT_FONT_EM = 0.85
PAUSE_TEXT = '暫停 (Ctrl+P)'
RESUME_TEXT = '繼續 (Ctrl+P)'
SAMPLE_RATE = 16000  # what src/whispernib/result_thread.py records at
TMP_PREFIX = '.tmp-'
FILLER_HINT = '贅詞（嗯、呃…）不用打'
# Saving a clip longer than this with the draft left within this many edits of itself asks
# first (2026-12-11: a 48 s clip was saved with one character changed, 16 s after the last).
LONG_CLIP_SECONDS = 20.0
NEAR_DRAFT_EDITS = 2
SAVE_TEXT = '儲存'
UPDATE_TEXT = '更新'
DONE_COLUMNS = ('編號', '類型', '長度', '內容')
DONE_COLLAPSING = (0, 1, 2)     # number, kind, length: one line each; the text takes the rest
DONE_SNIPPET_CHARS = 20
KIND_BLIND = '盲聽'
KIND_ASSISTED = '有草稿'
# Lengths in em of the window's 13 pt font (ui-design.md: sizes are relative, like CSS rem);
# at 13 pt / 96 DPI (17 px) they are the earlier 640 px width, 120 px reference box,
# 10/10/10/8 px margins, 8 px spacing and 24 px pointer inset.
WINDOW_WIDTH_EM = 37.6
REF_EDIT_HEIGHT_EM = 7.0
MARGINS_EM = (0.6, 0.6, 0.6, 0.47)
SPACING_EM = 0.47
POINTER_INSET_EM = 1.4
DONE_LIST_MIN_HEIGHT_EM = 12.0
DONE_LIST_MAX_HEIGHT_EM = 16.0

BUCKET_LABELS = (('short', '短'), ('mid', '中'), ('long', '長'))
BUCKET_RANGES = {'short': '短（3–10 秒）', 'mid': '中（10–30 秒）', 'long': '長（超過 30 秒）'}
# Theme tokens (rc.4 wave E; were Material #c62828 / #37474f): Semantic's form error text and
# the secondary-text grey of a label.
ERROR_STYLE = f'color: {ERROR_TEXT};'
INFO_STYLE = f'color: {LABEL_TEXT};'


def new_player(parent):
    """The clip player of a window: the app's own AudioPlayer, the one the correction view plays
    through. Tests replace this with a player whose output stream makes no sound."""
    return AudioPlayer(parent)


def confirm(parent, title, text, yes=None, no=None):
    """Ask a yes/no question in the themed modal; True when ``yes`` was chosen.

    The windows reach the modal only through this function, so a test can replace it.
    """
    return Modal.confirm(parent, title, text, yes=yes, no=no)


def input_device_of(stream, sd_module=sd):
    """``{'name', 'host_api'}`` of the input device an open stream records from, or None.

    The name is the one sound_devices gives the device; the host API is its name (MME, WASAPI,
    ALSA ...). Windows lists one device once per host API under the same name, so the pair is
    what tells two microphones apart. Only the stream's device index is read: nothing is opened.
    """
    try:
        index = stream.device
        if isinstance(index, (tuple, list)):     # a duplex stream: the input comes first
            index = index[0]
        name = sound_devices.stored_device_name(index, sd_module)
        host_api = sd_module.query_hostapis(sd_module.query_devices(index)['hostapi'])['name']
    except Exception as e:   # recorded as unknown; the take itself is not a failure
        print(f'evalset: cannot name the input device: {e}')
        return None
    return {'name': name, 'host_api': host_api} if name else None


def configured_device(value):
    """How the recorder opens the stored ``recording_options.sound_device``: ``(index, missing)``.

    ``index`` is what sounddevice gets, resolved as result_thread resolves it (None: the system
    default input). ``missing`` is the stored value when it names a device that is not present
    now, else None. A missing device is never swapped for another one here: the caller shows it
    and lets the user choose the default.
    """
    if value is None or (isinstance(value, str) and not value.strip()):
        return None, None
    index = sound_devices.resolve_input_device(value)
    if index is None or sound_devices.stored_device_name(index) is None:
        return None, value
    return index, None


def configured_sound_device():
    """The stored ``recording_options.sound_device`` (None: the system default). The launcher
    reads it once when a read window is made; tests pass the value in instead."""
    from whispernib.utils import ConfigManager
    ConfigManager.initialize()
    return ConfigManager.get_config_value('recording_options', 'sound_device')


class Recorder:
    """Microphone capture, 16 kHz mono int16 (same as src/whispernib/result_thread.py).

    ``device`` is the sounddevice index to open (from ``configured_device``); None is the system
    default input. ``self.device`` is the device the stream really opened, once ``start()`` has
    run (``input_device_of``), else None.
    """

    def __init__(self, device=None):
        self._chunks = []
        self._stream = None
        self.requested = device
        self.device = None

    def start(self):
        self._chunks = []
        self.device = None

        def on_audio(indata, frames, time_info, status):
            self._chunks.append(indata[:, 0].copy())

        stream = sd.InputStream(samplerate=SAMPLE_RATE, channels=1, dtype='int16',
                                device=self.requested, callback=on_audio)
        try:
            stream.start()
        except BaseException:
            stream.close()
            raise
        self._stream = stream
        self.device = input_device_of(stream)

    def stop(self):
        """Stop capturing and return everything heard since start() as an int16 array."""
        stream, self._stream = self._stream, None
        if stream is not None:
            stream.stop()
            stream.close()
        if not self._chunks:
            return np.zeros(0, dtype=np.int16)
        return np.concatenate(self._chunks).astype(np.int16)


class _RefEdit(QPlainTextEdit):
    """Esc gives the keyboard back to the window (Read mode uses bare Space to record)."""

    def keyPressEvent(self, event):
        if event.key() == Qt.Key_Escape:
            self.clearFocus()
            return
        if not clipboard_key(self, event):
            super().keyPressEvent(event)


def _clip_number(row):
    """The number in a clip id ('free-007' -> '7'), or '' for a row without one."""
    found = re.search(r'(\d+)$', str(row.get('id') or ''))
    return str(int(found.group(1))) if found else ''


class _EvalWindow(QWidget):
    """What both windows share: look, status line, playback and temp-file hygiene, and the
    「已完成」 list with the edit mode that opens a saved clip again."""

    # what the subclass's clips are, and what its buttons say while editing
    _done_kind = None
    _save_text = SAVE_TEXT
    _update_text = UPDATE_TEXT
    _withdraw_text = '退回待標清單'

    def __init__(self, rec_dir, title):
        super().__init__(None)
        self._rec_dir = rec_dir
        self._tmp = None
        self._editing = None         # latest row of the saved clip being edited, else None
        self._stash = None           # the clip that was being labelled while one is edited
        self._done_ids = []
        self._done_shown = None      # (rows, ids) the 「已完成」 table was last built from
        # Owned by the window (a child QObject), so closing the window ends its sound too.
        self.player = new_player(self)
        self.player.errorOccurred.connect(self._on_player_error)
        # A plain Dialog window, as the correction popup: a tiling window manager floats it
        # at its own size. Unlike the popup this is the application's only window, so the
        # default WA_QuitOnClose stays on: closing it ends the program.
        self.setWindowFlags(Qt.Dialog)
        self.setWindowTitle(title)
        self.setObjectName('evalWindow')
        # BODY_BACKGROUND behind white boxes, as in the correction popup (were #fafafa,
        # #212121, #ffffff)
        # Only the labels marked evalPlain are restyled here: the 「已完成」 table's cells are
        # labels too, and a window rule on every QLabel would paint over the table's stripes.
        self.setStyleSheet(
            f'#evalWindow {{ background: {BODY_BACKGROUND}; }}'
            f'QPlainTextEdit {{ color: {TEXT}; background: {PAGE_BACKGROUND}; }}'
            f'QLabel[evalPlain="true"] {{ color: {TEXT}; background: transparent; }}')
        font = QFont()
        font.setPointSize(FONT_POINT_SIZE)
        self.setFont(font)
        self.setMinimumWidth(self.em(WINDOW_WIDTH_EM))

        self.layout_ = QVBoxLayout(self)
        self.layout_.setContentsMargins(*(self.em(m) for m in MARGINS_EM))
        self.layout_.setSpacing(self.em(SPACING_EM))

        self.progress_label = self._plain_label('')
        self.layout_.addWidget(self.progress_label)

        self.done_label = self._plain_label('')
        self.done_label.setAlignment(Qt.AlignCenter)
        self.done_label.setWordWrap(True)
        self.done_label.hide()
        self.layout_.addWidget(self.done_label)

        self.ref_edit = _RefEdit()
        self.ref_edit.setFixedHeight(self.em(REF_EDIT_HEIGHT_EM))
        self.ref_edit.setTabChangesFocus(True)
        self.layout_.addWidget(self.ref_edit)

        # Right under the box: references are typed without filler words.
        self.filler_hint_label = self._plain_label(FILLER_HINT)
        self.filler_hint_label.setStyleSheet(
            INFO_STYLE + f'font-size: {self.em(DRAFT_FONT_EM)}px;')
        self.layout_.insertWidget(self.layout_.indexOf(self.ref_edit) + 1,
                                  self.filler_hint_label)

        # Appended by the subclass between the editor and the status line.
        self.status_label = self._plain_label('')
        self.status_label.setWordWrap(True)
        self.status_label.setStyleSheet(INFO_STYLE)

        self._build_edit_widgets()
        self._build_done_list()

        self._drop_stale_tmp()

    def em(self, value):
        """An em length in logical pixels of this window's font."""
        return px(value, max(1, self.fontInfo().pixelSize()))

    def _plain_label(self, text):
        label = QLabel(text)
        label.setProperty('evalPlain', True)
        return label

    # -- the 「已完成」 list and edit mode ------------------------------------------------

    def _build_edit_widgets(self):
        """The parts that only show while a saved clip is open: a line saying so, 「返回」 and
        the withdraw button. The subclass puts ``edit_label`` near the box and ``edit_bar``
        under its own buttons."""
        self.edit_label = self._plain_label('')
        self.edit_label.setStyleSheet(INFO_STYLE + f'font-size: {self.em(DRAFT_FONT_EM)}px;')
        self.edit_label.hide()
        self.cancel_edit_button = self._make_button('返回', self.cancel_edit)
        self.withdraw_button = self._make_button(self._withdraw_text, self.withdraw)
        self.edit_bar = QHBoxLayout()
        self.edit_bar.addWidget(self.cancel_edit_button)
        self.edit_bar.addWidget(self.withdraw_button)
        self.edit_bar.addStretch(1)
        self.cancel_edit_button.hide()
        self.withdraw_button.hide()

    def _build_done_list(self):
        self.done_title = self._plain_label('')
        self.done_table = Table(list(DONE_COLUMNS), collapsing=DONE_COLLAPSING)
        # a click on a saved clip's row (or Up / Down, Enter) opens it
        self.done_table.enable_row_activation()
        self.done_table.rowActivated.connect(self._done_row_activated)
        self._done_scroll = QScrollArea()
        self._done_scroll.setWidgetResizable(True)
        self._done_scroll.setFrameShape(QFrame.NoFrame)
        self._done_scroll.setWidget(self.done_table)
        self._done_scroll.setMinimumHeight(self.em(DONE_LIST_MIN_HEIGHT_EM))
        self._done_scroll.setMaximumHeight(self.em(DONE_LIST_MAX_HEIGHT_EM))

    def _finish_layout(self):
        """Called by the subclass once its own rows are in: the edit buttons, then the list."""
        self.layout_.addLayout(self.edit_bar)
        self.layout_.addWidget(self.status_label)
        self.layout_.addWidget(self.done_title)
        self.layout_.addWidget(self._done_scroll)
        self._refresh_done_list()

    @property
    def editing_id(self):
        return None if self._editing is None else self._editing.get('id')

    def _refresh_done_list(self):
        clips = store.saved_clips(self._rec_dir, self._done_kind)
        rows, self._done_ids = [], []
        for clip in clips:
            ref = ' '.join(str(clip.get('ref') or '').split())
            if len(ref) > DONE_SNIPPET_CHARS:
                ref = ref[:DONE_SNIPPET_CHARS] + '…'
            rows.append([_clip_number(clip),
                         KIND_ASSISTED if store.is_assisted(clip) else KIND_BLIND,
                         f"{float(clip.get('duration') or 0.0):.1f} 秒", ref])
            self._done_ids.append(clip.get('id'))
        self.done_title.setText(f'已完成（{len(clips)} 段）')
        shown = (rows, list(self._done_ids))
        if shown == self._done_shown:
            return           # Table.set_rows reparents every old cell: do not pay for no change
        self._done_shown = shown
        self.done_table.set_rows(rows)
        self.done_table.setCursor(Qt.PointingHandCursor if any(self._done_ids)
                                  else Qt.ArrowCursor)
        self._done_scroll.setVisible(bool(rows))

    def _done_row_activated(self, row):
        if 0 <= row < len(self._done_ids) and self._done_ids[row]:
            self.open_done(self._done_ids[row])

    def _can_open(self):
        """Whether a saved clip may be opened right now (the subclass says no while it is
        loading or recording)."""
        return True

    def open_done(self, clip_id):
        """Open the saved clip ``clip_id``: play it, load its text, turn Save into 「更新」."""
        if not self._can_open():
            return
        row = store.get_clip(self._rec_dir, clip_id)
        if row is None or row.get('kind') != self._done_kind:
            return
        if self._editing is None:
            self._stash = self._stash_pending()
        self._editing = row
        self._hide_done_screen()
        # Cleared before the clip starts: a playback error it raises must stay on the line.
        self._set_status('')
        self._begin_edit(row)
        self.ref_edit.setPlainText(row.get('ref') or '')
        self.ref_edit.moveCursor(QTextCursor.End)
        self.edit_label.setText(f'編輯已儲存的第 {_clip_number(row)} 段（改完按「{UPDATE_TEXT}」）')
        self.edit_label.show()
        self.cancel_edit_button.show()
        self.withdraw_button.show()
        self.cancel_edit_button.setEnabled(True)
        self.withdraw_button.setEnabled(True)
        self.save_button.setText(self._update_text)
        self._after_edit_state()
        self.ref_edit.setFocus()

    def _hide_done_screen(self):
        self.done_label.hide()
        self.ref_edit.show()
        self.ref_edit.setEnabled(True)
        self.filler_hint_label.show()

    def _leave_edit(self):
        """Back to what was being labelled before the clip was opened."""
        self._editing = None
        self.edit_label.hide()
        self.cancel_edit_button.hide()
        self.withdraw_button.hide()
        self.save_button.setText(self._save_text)
        stash, self._stash = self._stash, None
        self._restore_pending(stash)
        self._refresh_done_list()

    def cancel_edit(self):
        if self._editing is not None:
            self._leave_edit()

    def _update(self):
        """Save the edited text of the open clip as a new version of its row."""
        row = self._editing
        ref = self._reference_text()
        if row is None or not ref or ref == (row.get('ref') or '').strip():
            return
        try:
            store.update_clip(self._rec_dir, row['id'], ref)
        except (ValueError, OSError) as exc:
            self._set_status(f'更新失敗：{exc}', error=True)
            return
        self._leave_edit()
        self._set_status(f'已更新第 {_clip_number(row)} 段')

    def withdraw(self):
        """Take the open clip back out of the eval set, after asking."""
        row = self._editing
        if row is None:
            return
        number = _clip_number(row)
        if not confirm(self, '退回待標清單',
                       f'把第 {number} 段退回待標清單？它會從「已完成」拿掉，錄音之後可以重新標。\n'
                       '已存的文字和這次的修改都還留在紀錄檔裡，不會被刪掉。',
                       yes='退回', no='不要'):
            return
        try:
            store.withdraw_clip(self._rec_dir, row['id'])
        except (ValueError, OSError) as exc:
            self._set_status(f'退回失敗：{exc}', error=True)
            return
        self._after_withdraw(row)
        self._leave_edit()
        self._set_status(f'已把第 {number} 段退回待標清單')

    # Hooks the two windows fill in.
    def _stash_pending(self):
        return None

    def _begin_edit(self, row):
        """Start playing the clip and park whatever the window was doing."""

    def _after_edit_state(self):
        """Refresh buttons after the edit widgets changed."""

    def _restore_pending(self, stash):
        """Put back what ``_stash_pending`` returned."""

    def _after_withdraw(self, row):
        """Make the withdrawn clip available to this window's queue again."""

    # -- status ----------------------------------------------------------------

    def _set_status(self, message, error=False):
        self.status_label.setStyleSheet(ERROR_STYLE if error else INFO_STYLE)
        self.status_label.setText(message)

    def _show_done(self, message):
        self.done_label.setText(message)
        self.done_label.show()
        self.ref_edit.hide()
        self.filler_hint_label.hide()
        for button in self._action_buttons():
            button.setEnabled(False)

    def _reference_text(self):
        """The typed reference, stripped. Commits any IME preedit first: Ctrl+Enter or a
        click while characters are still being composed would otherwise lose them."""
        QGuiApplication.inputMethod().commit()
        return self.ref_edit.toPlainText().strip()

    def _action_buttons(self):
        return [b for b in self.findChildren(Button) if b is not self.quit_button]

    def _make_button(self, text, slot, icon=None):
        button = Button(text, icon=icon)
        # NoFocus so Space/Enter never "press" a button by accident while typing.
        button.setFocusPolicy(Qt.NoFocus)
        button.clicked.connect(lambda _checked=False: slot())
        return button

    def _make_quit_button(self):
        self.quit_button = self._make_button('離開', self.close)
        return self.quit_button

    def _place_at_pointer(self):
        """Top-left near the pointer, clamped to its screen. The user's window manager
        focuses what is under the pointer, and this window needs the keyboard."""
        pos = QCursor.pos()
        screen = (QApplication.screenAt(pos) or QApplication.primaryScreen()).availableGeometry()
        inset = self.em(POINTER_INSET_EM)
        x = min(max(pos.x() - inset, screen.left()),
                max(screen.left(), screen.right() - self.width() + 1))
        y = min(max(pos.y() - inset, screen.top()),
                max(screen.top(), screen.bottom() - self.height() + 1))
        self.move(x, y)

    # -- playback and temp files ------------------------------------------------

    def _play(self, path):
        """Play the wav at ``path`` from its beginning and return whether it is playing.

        ``setSource`` stops whatever plays, so two clips never overlap. A failure reaches the
        window through ``_on_player_error`` (a red status line, never an exit).
        """
        if not self.player.setSource(path):
            return False
        self.player.play()
        if self.player.playbackState() == AudioPlayer.PlayingState:
            return True
        if not self.player.errorString():    # no output error, so the clip itself is empty
            self._set_status('這段錄音沒有聲音可以播放', error=True)
        return False

    def _on_player_error(self, message):
        self._set_status(f'無法播放：{message}', error=True)

    def _drop_stale_tmp(self):
        """Remove temp wavs a crashed earlier run left behind."""
        pattern = os.path.join(self._rec_dir, store.EVAL_SUBDIR, TMP_PREFIX + '*.wav')
        for path in glob.glob(pattern):
            try:
                os.unlink(path)
            except OSError:
                pass

    def _drop_tmp(self):
        """Delete the current temp wav. The player may still be reading it: stop it first."""
        if self._tmp is None:
            return
        self.player.stop()
        try:
            os.unlink(self._tmp)
        except OSError:
            pass
        self._tmp = None

    def _write_tmp(self, data, sample_rate):
        """Write ``data`` to a fresh mode-600 temp wav inside evalset/ and return its path."""
        self._drop_tmp()
        directory = store.ensure_dir(self._rec_dir)
        fd, path = tempfile.mkstemp(prefix=TMP_PREFIX, suffix='.wav', dir=directory)
        try:
            with os.fdopen(fd, 'wb') as f:
                sf.write(f, data, sample_rate, format='WAV', subtype='PCM_16')
            os.chmod(path, 0o600)
        except BaseException:
            try:
                os.unlink(path)
            except OSError:
                pass
            raise
        self._tmp = path
        return path

    def _release(self):
        """Stop sound and delete temp files; called when the window goes away."""
        self.player.stop()
        self._drop_tmp()

    def closeEvent(self, event):
        self._release()
        super().closeEvent(event)


class ListenWindow(_EvalWindow):
    """Blind listening: hear a past recording, type what was said."""

    _done_kind = 'free'
    _save_text = '儲存 (Ctrl+Enter)'
    _update_text = '更新 (Ctrl+Enter)'

    def __init__(self, rec_dir):
        super().__init__(rec_dir, 'WhisperNib evalset - listen')
        self.current_wav = None
        self._duration = 0.0
        self._queue = []
        self._initial_candidates = 0
        self.is_ready = False
        self._play_offset = 0.0
        self._play_started = None
        self._paused_at = None       # seconds into the clip while paused, else None
        self._drafts = {}            # wav -> {'draft', 'draft_model'} from evalset/drafts.jsonl
        self._draft = None           # the draft shown with the current clip, else None

        row = QHBoxLayout()
        self.play_button = self._make_button('播放', self.replay, 'play')
        self.pause_button = self._make_button(PAUSE_TEXT, self.toggle_pause)
        self.back_button = self._make_button('−3 秒', lambda: self.seek(-SEEK_SECONDS))
        self.forward_button = self._make_button('+3 秒', lambda: self.seek(SEEK_SECONDS))
        for button in (self.play_button, self.pause_button, self.back_button,
                       self.forward_button):
            row.addWidget(button)
        row.addStretch(1)
        self.layout_.insertLayout(self.layout_.indexOf(self.ref_edit), row)

        # Says that the box holds a third-party model's draft; shown only with one.
        self.draft_label = self._plain_label('')
        self.draft_label.setStyleSheet(INFO_STYLE + f'font-size: {self.em(DRAFT_FONT_EM)}px;')
        self.draft_label.hide()
        self.layout_.insertWidget(self.layout_.indexOf(self.ref_edit), self.draft_label)
        # Same place, same look: says that the box holds a saved clip, not a new one.
        self.layout_.insertWidget(self.layout_.indexOf(self.ref_edit), self.edit_label)

        bottom = QHBoxLayout()
        self.save_button = self._make_button(self._save_text, self.save)
        self.skip_button = self._make_button('略過', self.skip)
        bottom.addWidget(self.save_button)
        bottom.addWidget(self.skip_button)
        bottom.addStretch(1)
        bottom.addWidget(self._make_quit_button())
        self.layout_.addLayout(bottom)
        self._finish_layout()

        self.ref_edit.textChanged.connect(self._update_save_enabled)
        # autoRepeat=False: held down, Ctrl+Enter would save one clip after another (#400)
        QShortcut('Ctrl+Return', self, activated=self.save, autoRepeat=False)
        QShortcut('Ctrl+Enter', self, activated=self.save, autoRepeat=False)
        # Pause while typing without leaving the text box. Not Ctrl+Space: Chinese input
        # methods use it to switch modes.
        QShortcut(PAUSE_SHORTCUT, self, activated=self.toggle_pause, autoRepeat=False)

        self._set_controls_enabled(False)
        self.ref_edit.setEnabled(False)
        self.progress_label.setText('載入中…（第一次可能要幾十秒）')
        self._place_at_pointer()

        # listen_queue reads every candidate's wav header (~20 s on a cold cache with the
        # real ~10k files), so it runs once, off the GUI thread; Save/Skip then pop from
        # the in-memory list. A daemon thread, so closing the window mid-load never waits.
        self._relay = WorkerRelay()         # no parent: the worker keeps it alive
        self._relay.ready.connect(self._on_queue_read)
        threading.Thread(target=self._load_queue, args=(rec_dir, self._relay),
                         daemon=True).start()

    @staticmethod
    def _load_queue(rec_dir, relay):
        try:
            result = (store.listen_queue(rec_dir), None)
        except Exception as exc:  # reported in the window; the thread must not die silently
            result = (None, str(exc) or type(exc).__name__)
        relay.deliver(result)  # dropped by Qt when the window was closed while loading

    def _on_queue_read(self, result):
        queue, problem = result
        if problem is None:
            self._on_loaded(queue)
        else:
            self._on_load_failed(problem)

    def _on_loaded(self, queue):
        self._queue = list(queue)
        self._initial_candidates = len(self._queue)
        self._drafts = store.load_drafts(self._rec_dir)
        self.is_ready = True
        self.ref_edit.setEnabled(True)
        self._load_next()

    def _on_load_failed(self, message):
        self.is_ready = True
        self._refresh_progress()
        self._set_status(f'無法載入錄音清單：{message}', error=True)
        self._show_done('無法載入錄音清單')

    # -- state -------------------------------------------------------------------

    def _refresh_progress(self):
        done = store.progress(self._rec_dir)
        total = sum(store.QUOTA.values())
        counts = '　'.join(f'{label} {done[key]}/{store.QUOTA[key]}'
                          for key, label in BUCKET_LABELS)
        self.progress_label.setText(f'{done["free"]} / {total}　　{counts}')

    def _set_controls_enabled(self, enabled):
        for button in (self.play_button, self.pause_button, self.back_button, self.forward_button,
                       self.skip_button):
            button.setEnabled(enabled)
        self._update_save_enabled()

    def _update_save_enabled(self):
        text = self.ref_edit.toPlainText().strip()
        enabled = self.current_wav is not None and bool(text)
        if self._editing is not None:
            # 「更新」 has nothing to do until the text differs from the saved one
            enabled = enabled and text != (self._editing.get('ref') or '').strip()
        self.save_button.setEnabled(enabled)

    def _next_clip(self, done):
        """Pop the next queued clip whose bucket still has quota left, or None.

        The queue holds every candidate, not just a quota's worth: a skip does not count
        towards the quota, so the quota is checked here against what is saved on disk
        (``done``, which includes this session's saves).
        """
        while self._queue:
            wav, duration = self._queue.pop(0)
            bucket = store.bucket_of(duration)
            if bucket is not None and done[bucket] < store.QUOTA[bucket]:
                return wav, duration
        return None

    def _done_message(self, done):
        """Done-screen wording for the three ways the queue can run out."""
        short_of = [key for key, _ in BUCKET_LABELS if done[key] < store.QUOTA[key]]
        if not short_of:
            return f'{sum(store.QUOTA.values())} 段都完成了，謝謝！'
        if self._initial_candidates == 0:
            return ('找不到可用的錄音，請確認 --recordings-dir 指到對的資料夾：\n'
                    f'{self._rec_dir}')
        ranges = '、'.join(BUCKET_RANGES[key] for key in short_of)
        return (f'已儲存 {done["free"]} 段，但 {ranges} 的長度範圍內'
                '已經沒有更多還沒標過的錄音了。')

    def _load_next(self):
        self._refresh_progress()
        self._refresh_done_list()
        self._release()
        done = store.progress(self._rec_dir)
        clip = self._next_clip(done)
        if clip is None:
            self.current_wav = None
            self._show_draft(None)
            self._show_done(self._done_message(done))
            return
        self.current_wav, self._duration = clip
        self._show_draft(self._drafts.get(self.current_wav))
        self._set_controls_enabled(True)
        self._set_status('')
        self.ref_edit.setFocus()
        self._start_playback(0.0)

    def _show_draft(self, draft):
        """Fill the box for the clip that is about to be shown.

        ``draft`` is the clip's ``{'draft', 'draft_model'}`` or None. With one the box holds
        the draft (cursor at the start, still editable) under a line saying what it is;
        without one the box is empty and the line hidden, so a draft never carries over from
        the previous clip. Only the clip's own draft is ever looked up, by its wav name.
        """
        self._draft = draft
        if draft is None:
            self.ref_edit.clear()
            self.draft_label.setText('')
            self.draft_label.hide()
            return
        self.ref_edit.setPlainText(draft['draft'])
        self.ref_edit.moveCursor(QTextCursor.Start)
        self.draft_label.setText(DRAFT_TEXT)
        self.draft_label.show()

    # -- playback ----------------------------------------------------------------

    def _clip_path(self):
        if self._editing is not None:      # a saved clip lives in evalset/, not in rec_dir
            return os.path.join(self._rec_dir, store.EVAL_SUBDIR, self.current_wav)
        return os.path.join(self._rec_dir, self.current_wav)

    def _start_playback(self, offset):
        """Play the current clip from ``offset`` seconds.

        The player plays a file from its beginning, so a non-zero offset is cut out into a
        temp wav, at the recording's own rate. The original recording is only ever read.
        """
        if self.current_wav is None:
            return
        self.player.stop()
        self._drop_tmp()
        path = self._clip_path()
        try:
            if offset > 0:
                data, rate = audio_clip.read_original(path, start_s=offset)
                if len(data) == 0:
                    return
                path = self._write_tmp(data, rate)
        except (RuntimeError, OSError) as exc:
            self._set_status(f'無法讀取錄音：{exc}', error=True)
            return
        if self._play(path):
            self._play_offset = offset
            self._play_started = time.monotonic()
            self._set_paused(None)

    def _set_paused(self, at):
        self._paused_at = at
        if hasattr(self, 'pause_button'):
            self.pause_button.setText(RESUME_TEXT if at is not None else PAUSE_TEXT)

    def toggle_pause(self):
        """Pause where the clip is now, or resume from there (the seek path, so it works with
        players that cannot pause)."""
        if self.current_wav is None:
            return
        if self._paused_at is not None:
            self._start_playback(self._paused_at)
            return
        if self._play_started is None:
            return
        at = self._position()
        self.player.stop()
        self._drop_tmp()
        self._play_started = None
        self._set_paused(at)

    def _position(self):
        if self._paused_at is not None:
            return self._paused_at
        if self._play_started is None:
            return 0.0
        pos = self._play_offset + (time.monotonic() - self._play_started)
        return min(max(pos, 0.0), self._duration)

    def replay(self):
        self._start_playback(0.0)

    def seek(self, delta):
        """Restart playback ``delta`` seconds from where it is now."""
        if self.current_wav is None:
            return
        target = self._position() + delta
        # Leave a sliver to play, so seeking past the end is not a silent no-op.
        target = min(max(target, 0.0), max(0.0, self._duration - 0.2))
        self._start_playback(target)

    # -- decisions ---------------------------------------------------------------

    def _near_draft(self, ref):
        """Whether ``ref`` is the draft shown for a long clip, give or take a character or two.

        A clip over ``LONG_CLIP_SECONDS`` with a draft whose text was left (nearly) as it came
        is the mis-click this guards against: nobody checks 48 s of speech in 16 s.
        """
        if self._draft is None or self._duration <= LONG_CLIP_SECONDS:
            return False
        return metrics.edit_distance(ref, self._draft['draft'].strip()) <= NEAR_DRAFT_EDITS

    def save(self):
        if self._editing is not None:
            self._update()
            return
        ref = self._reference_text()
        if self.current_wav is None or not ref:
            return
        if self._near_draft(ref) and not confirm(
                self, '確認儲存',
                f'這段錄音有 {self._duration:.0f} 秒，你打的字和草稿幾乎一樣'
                f'（最多差 {NEAR_DRAFT_EDITS} 個字）。\n整段都聽過、確定草稿是對的嗎？',
                yes='確定，儲存', no='再聽一次'):
            return
        try:
            # A shown draft makes the clip assisted even if the box was cleared and retyped:
            # the person saw it either way.
            extra = ({} if self._draft is None else
                     {'draft': self._draft['draft'], 'draft_model': self._draft['draft_model']})
            store.save_clip(self._rec_dir, kind='free', ref=ref, source_wav=self.current_wav,
                            **extra)
        except (ValueError, OSError, RuntimeError) as exc:
            self._set_status(f'儲存失敗：{exc}', error=True)
            return
        self._load_next()

    def skip(self):
        if self.current_wav is None:
            return
        try:
            store.skip_clip(self._rec_dir, self.current_wav)
        except OSError as exc:
            self._set_status(f'略過失敗：{exc}', error=True)
            return
        self._load_next()

    # -- editing a saved clip ----------------------------------------------------------

    def _can_open(self):
        return self.is_ready

    def _stash_pending(self):
        """Park the clip being labelled, with the text typed so far. It was already popped
        off the queue, so it goes back on the queue's head when the edit is over."""
        clip = None if self.current_wav is None else (self.current_wav, self._duration)
        return {'clip': clip, 'text': self.ref_edit.toPlainText()}

    def _begin_edit(self, row):
        self._release()
        self.current_wav = row['wav']
        self._duration = float(row.get('duration') or 0.0)
        self._show_draft(None)
        self._set_controls_enabled(True)
        self.skip_button.setEnabled(False)
        self._start_playback(0.0)

    def _after_edit_state(self):
        self._update_save_enabled()

    def _restore_pending(self, stash):
        if stash is not None and stash['clip'] is not None:
            self._queue.insert(0, stash['clip'])
        self._load_next()
        if stash is not None and stash['clip'] is not None \
                and self.current_wav == stash['clip'][0]:
            self.ref_edit.setPlainText(stash['text'])

    def _after_withdraw(self, row):
        # Behind the clip that was being labelled (put back at the head by _restore_pending).
        self._queue.insert(0, (row['source_wav'], float(row.get('duration') or 0.0)))


def load_script(path):
    """(line index, sentence) for every non-blank line of the script.

    The index is the 0-based line number in the file, blank lines included. It stays
    stable only while the script is extended at the end: inserting or deleting a line (blank
    or not) anywhere earlier shifts every later index and would misattribute saved clips.
    """
    with open(path, encoding='utf-8') as f:
        lines = f.read().splitlines()
    return [(i, line.strip()) for i, line in enumerate(lines) if line.strip()]


class ReadWindow(_EvalWindow):
    """Read-aloud: record the user reading a script sentence."""

    _done_kind = 'read'
    _withdraw_text = '退回待念'

    def __init__(self, rec_dir, script_path, sound_device=None):
        """``sound_device``: the stored recording_options.sound_device (None: system default)."""
        super().__init__(rec_dir, 'WhisperNib evalset - read')
        self._script_total = 0
        self._pending = []
        self._script_text = {}       # script line -> sentence, to put a withdrawn line back
        self._line = None
        self._audio = None
        self._take_device = None     # the input device of the take in _audio, else None
        self._recorder = None
        self._sound_device = sound_device
        self._use_default = False    # the user chose the system default for this window
        # The window itself, not the text box, holds the keyboard by default, so a bare
        # Space starts the recording instead of typing a space into the reference.
        self.setFocusPolicy(Qt.StrongFocus)

        hint = self._plain_label('Space 開始／停止錄音　Esc 離開文字框　Ctrl+Enter 儲存')
        hint.setWordWrap(True)
        self.layout_.insertWidget(self.layout_.indexOf(self.ref_edit), hint)
        self.hint_label = hint
        self.layout_.insertWidget(self.layout_.indexOf(self.ref_edit), self.edit_label)
        # Which microphone the takes come from (the stored one, or the default); shown in
        # error style when the stored one is not present.
        self.mic_label = self._plain_label('')
        self.layout_.insertWidget(self.layout_.indexOf(self.ref_edit), self.mic_label)

        row = QHBoxLayout()
        self.record_button = self._make_button('錄音', self.toggle_record, 'record')
        self.replay_button = self._make_button('重播', self.replay, 'play')
        self.rerecord_button = self._make_button('重錄', self.rerecord)
        self.save_button = self._make_button(self._save_text, self.save)
        self.default_mic_button = self._make_button('改用系統預設麥克風',
                                                    self.use_default_microphone)
        self.default_mic_button.hide()
        for button in (self.record_button, self.replay_button, self.rerecord_button,
                       self.save_button, self.default_mic_button):
            row.addWidget(button)
        row.addStretch(1)
        row.addWidget(self._make_quit_button())
        self.layout_.addLayout(row)
        self._finish_layout()
        self._refresh_mic()

        self.ref_edit.textChanged.connect(self._refresh_buttons)
        QShortcut('Ctrl+Return', self, activated=self.save, autoRepeat=False)
        QShortcut('Ctrl+Enter', self, activated=self.save, autoRepeat=False)

        self._place_at_pointer()
        try:
            script = load_script(script_path)
        except (OSError, UnicodeDecodeError) as exc:
            self._set_status(f'無法讀取句子檔：{exc}', error=True)
            self._show_done('沒有句子可念')
            return
        self._script_total = len(script)
        self._script_text = dict(script)
        saved = store.saved_script_lines(rec_dir)
        self._pending = [(i, s) for i, s in script if i not in saved]
        self._load_next()

    # -- state -------------------------------------------------------------------

    @property
    def recording(self):
        return self._recorder is not None

    def _refresh_buttons(self):
        have_line = self._line is not None
        idle = have_line and not self.recording
        has_audio = self._audio is not None
        self.record_button.setEnabled(have_line)
        self.default_mic_button.setEnabled(have_line)
        self.record_button.set_icon('stop' if self.recording else 'record')
        self.record_button.setText('停止 (Space)' if self.recording else '錄音 (Space)')
        self.replay_button.setEnabled(idle and has_audio)
        self.rerecord_button.setEnabled(idle and has_audio)
        self.save_button.setEnabled(
            idle and has_audio and bool(self.ref_edit.toPlainText().strip()))
        if self._editing is not None:
            # An open saved clip has no line and no take: replay plays the saved audio and
            # 「更新」 waits for a changed text. (_begin_edit clears the line, so the
            # recording buttons above are already off.)
            text = self.ref_edit.toPlainText().strip()
            self.replay_button.setEnabled(True)
            self.save_button.setEnabled(
                bool(text) and text != (self._editing.get('ref') or '').strip())

    def _load_next(self):
        self._release()
        self._refresh_done_list()
        self._audio = None
        self._take_device = None
        if not self._pending:
            self._line = None
            self.progress_label.setText(f'{self._script_total} / {self._script_total}')
            self._refresh_buttons()
            self._show_done('全部念完了。')
            return
        done = self._script_total - len(self._pending)
        self._line, sentence = self._pending.pop(0)
        self.progress_label.setText(f'第 {done + 1} / {self._script_total} 句')
        self.ref_edit.setPlainText(sentence)
        self.ref_edit.clearFocus()
        self.setFocus()
        self._set_status('')
        self._refresh_buttons()

    # -- recording ---------------------------------------------------------------

    def keyPressEvent(self, event):
        # A bare Space reaches the window only when the text box does not have the keyboard
        # (Esc releases it); inside the box Space stays an ordinary space.
        if event.key() == Qt.Key_Space and not event.isAutoRepeat():
            self.toggle_record()
            return
        super().keyPressEvent(event)

    def showEvent(self, event):
        super().showEvent(event)
        if not self.ref_edit.hasFocus():
            self.setFocus()

    def toggle_record(self):
        if self._line is None:
            return
        if self.recording:
            self._stop_recording()
        else:
            self._start_recording()

    def _microphone(self):
        """``(index, missing)`` the next take is opened from: the stored device, or the system
        default once the user chose it (see ``configured_device``)."""
        if self._use_default:
            return None, None
        return configured_device(self._sound_device)

    def _refresh_mic(self):
        """Say which microphone the next take uses, and offer the default when the stored one
        is missing. The default's name is what the system default is right now."""
        index, missing = self._microphone()
        if missing is not None:
            self.mic_label.setText(f'找不到設定的麥克風：{missing}')
            self.mic_label.setStyleSheet(ERROR_STYLE)
            self.default_mic_button.show()
            return
        self.default_mic_button.hide()
        self.mic_label.setStyleSheet(INFO_STYLE)
        if index is not None:
            self.mic_label.setText(f'麥克風：{sound_devices.stored_device_name(index)}')
            return
        _names, default = sound_devices.list_input_devices()
        note = f'（設定的 {self._sound_device} 找不到）' if self._use_default and self._sound_device else ''
        self.mic_label.setText(f'系統預設（目前：{default or "沒有麥克風"}）{note}')

    def use_default_microphone(self):
        """Take the takes from the system default for this window. The stored setting is not
        changed; the next window goes back to it."""
        self._use_default = True
        self._refresh_mic()
        self._set_status('之後的錄音改用系統預設麥克風（設定沒有改）')
        self._refresh_buttons()

    def _start_recording(self):
        self._release()
        index, missing = self._microphone()
        self._refresh_mic()
        if missing is not None:
            self._set_status(f'沒有開始錄音：找不到設定的麥克風「{missing}」。'
                             '接好麥克風，或按「改用系統預設麥克風」。', error=True)
            self._refresh_buttons()
            return
        recorder = Recorder(index)
        try:
            recorder.start()
        except Exception as exc:  # PortAudioError, no device, busy device, ...
            self._set_status(f'無法錄音：{exc}', error=True)
            self._refresh_buttons()
            return
        self._recorder = recorder
        self._audio = None
        self._take_device = None
        self._set_status('錄音中…')
        self._refresh_buttons()

    def _stop_recording(self):
        recorder, self._recorder = self._recorder, None
        try:
            audio = recorder.stop()
        except Exception as exc:
            self._set_status(f'停止錄音時出錯：{exc}', error=True)
            self._refresh_buttons()
            return
        audio = np.asarray(audio)
        if audio.size == 0:
            self._set_status('沒有錄到聲音，請再錄一次。', error=True)
        else:
            self._audio = audio.astype(np.int16, copy=False)
            self._take_device = recorder.device
            self._set_status(f'錄到 {len(self._audio) / SAMPLE_RATE:.1f} 秒')
        self._refresh_buttons()

    def replay(self):
        if self._editing is not None:      # the saved take, straight from evalset/
            self._play(os.path.join(self._rec_dir, store.EVAL_SUBDIR, self._editing['wav']))
            return
        if self._audio is None or self.recording:
            return
        try:
            path = self._write_tmp(self._audio, SAMPLE_RATE)
        except (RuntimeError, OSError) as exc:
            self._set_status(f'無法重播：{exc}', error=True)
            return
        self._play(path)

    def rerecord(self):
        if self._line is None or self.recording:
            return
        self._audio = None
        self._start_recording()

    # -- decision ----------------------------------------------------------------

    def save(self):
        if self._editing is not None:
            self._update()
            return
        ref = self._reference_text()
        if self._line is None or self._audio is None or self.recording or not ref:
            return
        device = self._take_device or {}
        try:
            store.save_clip(self._rec_dir, kind='read', ref=ref, source_wav=None,
                            audio=self._audio, sample_rate=SAMPLE_RATE,
                            script_line=self._line, input_device=device.get('name'),
                            host_api=device.get('host_api'))
        except (ValueError, OSError, RuntimeError) as exc:
            self._set_status(f'儲存失敗：{exc}', error=True)
            return
        self._load_next()

    # -- editing a saved clip ----------------------------------------------------------

    def _can_open(self):
        return not self.recording

    def _stash_pending(self):
        """Park the line being read with its take and the text typed so far."""
        return {'line': self._line, 'audio': self._audio, 'device': self._take_device,
                'text': self.ref_edit.toPlainText()}

    def _begin_edit(self, row):
        # No line and no take while a saved clip is open: nothing can be recorded over it.
        self._release()
        self._line = None
        self._audio = None
        self._take_device = None
        self._play(os.path.join(self._rec_dir, store.EVAL_SUBDIR, row['wav']))

    def _after_edit_state(self):
        self._refresh_buttons()

    def _restore_pending(self, stash):
        if stash is None or stash['line'] is None:
            self._load_next()
            return
        self._release()
        self._line, self._audio = stash['line'], stash['audio']
        self._take_device = stash.get('device')
        self.progress_label.setText(
            f'第 {self._script_total - len(self._pending)} / {self._script_total} 句')
        self.ref_edit.setPlainText(stash['text'])
        self.ref_edit.clearFocus()
        self.setFocus()
        self._set_status('')
        self._refresh_buttons()

    def _after_withdraw(self, row):
        line = row.get('script_line')
        if line in self._script_text:
            self._pending.insert(0, (line, self._script_text[line]))

    def _release(self):
        super()._release()
        recorder, self._recorder = getattr(self, '_recorder', None), None
        if recorder is not None:
            try:
                recorder.stop()
            except Exception:
                pass
