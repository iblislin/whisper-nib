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

Audio playback and recording sit behind ``play`` and ``Recorder`` so tests can swap them.
Every temporary wav (a ±3 s seek slice, a replay of a fresh take) lives in
``<recordings>/evalset/`` (mode 700) as a mode-600 file and is deleted when it is no
longer playing.
"""
import glob
import os
import subprocess
import tempfile
import threading
import time

import numpy as np
import sounddevice as sd
import soundfile as sf
from PySide6.QtCore import QObject, Qt, Signal
from PySide6.QtGui import QCursor, QFont, QGuiApplication, QShortcut, QTextCursor
from PySide6.QtWidgets import (
    QApplication, QHBoxLayout, QLabel, QPlainTextEdit, QPushButton, QVBoxLayout, QWidget,
)

from whisperwriter.evalset import store
from whisperwriter.ui.tokens import (
    BODY_BACKGROUND, ERROR_TEXT, LABEL_TEXT, PAGE_BACKGROUND, TEXT, px,
)

# Same size as the correction popup (src/whisperwriter/ui/correction_popup.py).
FONT_POINT_SIZE = 13
SEEK_SECONDS = 3.0
PAUSE_SHORTCUT = 'Ctrl+P'
DRAFT_TEXT = '草稿：原版 large-v3-turbo（請改到正確）'
DRAFT_FONT_EM = 0.85
PAUSE_TEXT = '暫停 (Ctrl+P)'
RESUME_TEXT = '繼續 (Ctrl+P)'
SAMPLE_RATE = 16000  # what src/whisperwriter/result_thread.py records at
TMP_PREFIX = '.tmp-'
# Lengths in em of the window's 13 pt font (ui-design.md: sizes are relative, like CSS rem);
# at 13 pt / 96 DPI (17 px) they are the earlier 640 px width, 120 px reference box,
# 10/10/10/8 px margins, 8 px spacing and 24 px pointer inset.
WINDOW_WIDTH_EM = 37.6
REF_EDIT_HEIGHT_EM = 7.0
MARGINS_EM = (0.6, 0.6, 0.6, 0.47)
SPACING_EM = 0.47
POINTER_INSET_EM = 1.4

BUCKET_LABELS = (('short', '短'), ('mid', '中'), ('long', '長'))
BUCKET_RANGES = {'short': '短（3–10 秒）', 'mid': '中（10–30 秒）', 'long': '長（超過 30 秒）'}
# Theme tokens (rc.4 wave E; were Material #c62828 / #37474f): Semantic's form error text and
# the secondary-text grey of a label.
ERROR_STYLE = f'color: {ERROR_TEXT};'
INFO_STYLE = f'color: {LABEL_TEXT};'


class PlaybackError(RuntimeError):
    """No player could be started."""


_player = None


def stop_playback():
    """Stop the player started by ``play``, if one is still running."""
    global _player
    proc, _player = _player, None
    if proc is None or proc.poll() is not None:
        return
    proc.terminate()
    try:
        proc.wait(timeout=1)
    except subprocess.TimeoutExpired:
        proc.kill()
        proc.wait()


def play(wav_path):
    """Non-blocking playback: pw-play first, aplay as a fallback (as bin/whisper-review).

    A previous playback is stopped first, so two clips never overlap. Raises
    PlaybackError when neither player is installed.
    """
    global _player
    stop_playback()
    for cmd in (['pw-play', wav_path], ['aplay', '-q', wav_path]):
        try:
            _player = subprocess.Popen(cmd, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
            return
        except FileNotFoundError:
            continue
    raise PlaybackError('找不到 pw-play 或 aplay，無法播放')


class Recorder:
    """Microphone capture, 16 kHz mono int16 (same as src/whisperwriter/result_thread.py)."""

    def __init__(self):
        self._chunks = []
        self._stream = None

    def start(self):
        self._chunks = []

        def on_audio(indata, frames, time_info, status):
            self._chunks.append(indata[:, 0].copy())

        stream = sd.InputStream(samplerate=SAMPLE_RATE, channels=1, dtype='int16',
                                callback=on_audio)
        try:
            stream.start()
        except BaseException:
            stream.close()
            raise
        self._stream = stream

    def stop(self):
        """Stop capturing and return everything heard since start() as an int16 array."""
        stream, self._stream = self._stream, None
        if stream is not None:
            stream.stop()
            stream.close()
        if not self._chunks:
            return np.zeros(0, dtype=np.int16)
        return np.concatenate(self._chunks).astype(np.int16)


class _Bridge(QObject):
    """Carries a result from a worker thread to the GUI thread (queued connection)."""
    loaded = Signal(list)
    failed = Signal(str)


class _RefEdit(QPlainTextEdit):
    """Esc gives the keyboard back to the window (Read mode uses bare Space to record)."""

    def keyPressEvent(self, event):
        if event.key() == Qt.Key_Escape:
            self.clearFocus()
            return
        super().keyPressEvent(event)


class _EvalWindow(QWidget):
    """What both windows share: look, status line, playback and temp-file hygiene."""

    def __init__(self, rec_dir, title):
        super().__init__(None)
        self._rec_dir = rec_dir
        self._tmp = None
        # A plain Dialog window, as the correction popup: a tiling window manager floats it
        # at its own size. Unlike the popup this is the application's only window, so the
        # default WA_QuitOnClose stays on: closing it ends the program.
        self.setWindowFlags(Qt.Dialog)
        self.setWindowTitle(title)
        self.setObjectName('evalWindow')
        # BODY_BACKGROUND behind white boxes, as in the correction popup (were #fafafa,
        # #212121, #ffffff)
        self.setStyleSheet(
            f'#evalWindow {{ background: {BODY_BACKGROUND}; }}'
            f'QLabel, QPlainTextEdit {{ color: {TEXT}; background: {PAGE_BACKGROUND}; }}'
            'QLabel { background: transparent; }')
        font = QFont()
        font.setPointSize(FONT_POINT_SIZE)
        self.setFont(font)
        self.setMinimumWidth(self.em(WINDOW_WIDTH_EM))

        self.layout_ = QVBoxLayout(self)
        self.layout_.setContentsMargins(*(self.em(m) for m in MARGINS_EM))
        self.layout_.setSpacing(self.em(SPACING_EM))

        self.progress_label = QLabel('')
        self.layout_.addWidget(self.progress_label)

        self.done_label = QLabel('')
        self.done_label.setAlignment(Qt.AlignCenter)
        self.done_label.setWordWrap(True)
        self.done_label.hide()
        self.layout_.addWidget(self.done_label)

        self.ref_edit = _RefEdit()
        self.ref_edit.setFixedHeight(self.em(REF_EDIT_HEIGHT_EM))
        self.ref_edit.setTabChangesFocus(True)
        self.layout_.addWidget(self.ref_edit)

        # Appended by the subclass between the editor and the status line.
        self.status_label = QLabel('')
        self.status_label.setWordWrap(True)
        self.status_label.setStyleSheet(INFO_STYLE)

        self._drop_stale_tmp()

    def em(self, value):
        """An em length in logical pixels of this window's font."""
        return px(value, max(1, self.fontInfo().pixelSize()))

    # -- status ----------------------------------------------------------------

    def _set_status(self, message, error=False):
        self.status_label.setStyleSheet(ERROR_STYLE if error else INFO_STYLE)
        self.status_label.setText(message)

    def _show_done(self, message):
        self.done_label.setText(message)
        self.done_label.show()
        self.ref_edit.hide()
        for button in self._action_buttons():
            button.setEnabled(False)

    def _reference_text(self):
        """The typed reference, stripped. Commits any IME preedit first: Ctrl+Enter or a
        click while characters are still being composed would otherwise lose them."""
        QGuiApplication.inputMethod().commit()
        return self.ref_edit.toPlainText().strip()

    def _action_buttons(self):
        return [b for b in self.findChildren(QPushButton) if b is not self.quit_button]

    def _make_button(self, text, slot):
        button = QPushButton(text)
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
        """Start playback; a missing player is a red status line, never an exit."""
        try:
            play(path)
        except (PlaybackError, OSError) as exc:
            self._set_status(f'無法播放：{exc}', error=True)
            return False
        return True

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
        stop_playback()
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
        stop_playback()
        self._drop_tmp()

    def closeEvent(self, event):
        self._release()
        super().closeEvent(event)


class ListenWindow(_EvalWindow):
    """Blind listening: hear a past recording, type what was said."""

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
        self.play_button = self._make_button('▶ 播放', self.replay)
        self.pause_button = self._make_button(PAUSE_TEXT, self.toggle_pause)
        self.back_button = self._make_button('−3 秒', lambda: self.seek(-SEEK_SECONDS))
        self.forward_button = self._make_button('+3 秒', lambda: self.seek(SEEK_SECONDS))
        for button in (self.play_button, self.pause_button, self.back_button,
                       self.forward_button):
            row.addWidget(button)
        row.addStretch(1)
        self.layout_.insertLayout(self.layout_.indexOf(self.ref_edit), row)

        # Says that the box holds a third-party model's draft; shown only with one.
        self.draft_label = QLabel('')
        self.draft_label.setStyleSheet(INFO_STYLE + f'font-size: {self.em(DRAFT_FONT_EM)}px;')
        self.draft_label.hide()
        self.layout_.insertWidget(self.layout_.indexOf(self.ref_edit), self.draft_label)

        bottom = QHBoxLayout()
        self.save_button = self._make_button('儲存 (Ctrl+Enter)', self.save)
        self.skip_button = self._make_button('略過', self.skip)
        bottom.addWidget(self.save_button)
        bottom.addWidget(self.skip_button)
        bottom.addStretch(1)
        bottom.addWidget(self._make_quit_button())
        self.layout_.addLayout(bottom)
        self.layout_.addWidget(self.status_label)

        self.ref_edit.textChanged.connect(self._update_save_enabled)
        QShortcut('Ctrl+Return', self, activated=self.save)
        QShortcut('Ctrl+Enter', self, activated=self.save)
        # Pause while typing without leaving the text box. Not Ctrl+Space: Chinese input
        # methods use it to switch modes.
        QShortcut(PAUSE_SHORTCUT, self, activated=self.toggle_pause)

        self._set_controls_enabled(False)
        self.ref_edit.setEnabled(False)
        self.progress_label.setText('載入中…（第一次可能要幾十秒）')
        self._place_at_pointer()

        # listen_queue reads every candidate's wav header (~20 s on a cold cache with the
        # real ~10k files), so it runs once, off the GUI thread; Save/Skip then pop from
        # the in-memory list. A daemon thread, so closing the window mid-load never waits.
        self._bridge = _Bridge(self)
        self._bridge.loaded.connect(self._on_loaded)
        self._bridge.failed.connect(self._on_load_failed)
        threading.Thread(target=self._load_queue, args=(rec_dir, self._bridge),
                         daemon=True).start()

    @staticmethod
    def _load_queue(rec_dir, bridge):
        try:
            queue = store.listen_queue(rec_dir)
        except Exception as exc:  # reported in the window; the thread must not die silently
            message, signal = str(exc) or type(exc).__name__, bridge.failed
        else:
            message, signal = queue, bridge.loaded
        try:
            signal.emit(message)
        except RuntimeError:
            pass  # the window was closed while loading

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
        for button in (self.play_button, self.back_button, self.forward_button,
                       self.skip_button):
            button.setEnabled(enabled)
        self._update_save_enabled()

    def _update_save_enabled(self):
        self.save_button.setEnabled(
            self.current_wav is not None and bool(self.ref_edit.toPlainText().strip()))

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
        return os.path.join(self._rec_dir, self.current_wav)

    def _start_playback(self, offset):
        """Play the current clip from ``offset`` seconds.

        pw-play cannot seek, so a non-zero offset is cut out with soundfile into a temp
        wav. The original recording is only ever read.
        """
        if self.current_wav is None:
            return
        stop_playback()
        self._drop_tmp()
        path = self._clip_path()
        try:
            if offset > 0:
                info = sf.info(path)
                data, rate = sf.read(path, start=int(offset * info.samplerate), dtype='int16')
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
        stop_playback()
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

    def save(self):
        ref = self._reference_text()
        if self.current_wav is None or not ref:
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

    def __init__(self, rec_dir, script_path):
        super().__init__(rec_dir, 'WhisperNib evalset - read')
        self._script_total = 0
        self._pending = []
        self._line = None
        self._audio = None
        self._recorder = None
        # The window itself, not the text box, holds the keyboard by default, so a bare
        # Space starts the recording instead of typing a space into the reference.
        self.setFocusPolicy(Qt.StrongFocus)

        hint = QLabel('Space 開始／停止錄音　Esc 離開文字框　Ctrl+Enter 儲存')
        hint.setWordWrap(True)
        self.layout_.insertWidget(self.layout_.indexOf(self.ref_edit), hint)
        self.hint_label = hint

        row = QHBoxLayout()
        self.record_button = self._make_button('● 錄音', self.toggle_record)
        self.replay_button = self._make_button('▶ 重播', self.replay)
        self.rerecord_button = self._make_button('重錄', self.rerecord)
        self.save_button = self._make_button('儲存', self.save)
        for button in (self.record_button, self.replay_button, self.rerecord_button,
                       self.save_button):
            row.addWidget(button)
        row.addStretch(1)
        row.addWidget(self._make_quit_button())
        self.layout_.addLayout(row)
        self.layout_.addWidget(self.status_label)

        self.ref_edit.textChanged.connect(self._refresh_buttons)
        QShortcut('Ctrl+Return', self, activated=self.save)
        QShortcut('Ctrl+Enter', self, activated=self.save)

        self._place_at_pointer()
        try:
            script = load_script(script_path)
        except (OSError, UnicodeDecodeError) as exc:
            self._set_status(f'無法讀取句子檔：{exc}', error=True)
            self._show_done('沒有句子可念')
            return
        self._script_total = len(script)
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
        self.record_button.setText('■ 停止 (Space)' if self.recording else '● 錄音 (Space)')
        self.replay_button.setEnabled(idle and has_audio)
        self.rerecord_button.setEnabled(idle and has_audio)
        self.save_button.setEnabled(
            idle and has_audio and bool(self.ref_edit.toPlainText().strip()))

    def _load_next(self):
        self._release()
        self._audio = None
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

    def _start_recording(self):
        self._release()
        recorder = Recorder()
        try:
            recorder.start()
        except Exception as exc:  # PortAudioError, no device, busy device, ...
            self._set_status(f'無法錄音：{exc}', error=True)
            self._refresh_buttons()
            return
        self._recorder = recorder
        self._audio = None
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
            self._set_status(f'錄到 {len(self._audio) / SAMPLE_RATE:.1f} 秒')
        self._refresh_buttons()

    def replay(self):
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
        ref = self._reference_text()
        if self._line is None or self._audio is None or self.recording or not ref:
            return
        try:
            store.save_clip(self._rec_dir, kind='read', ref=ref, source_wav=None,
                            audio=self._audio, sample_rate=SAMPLE_RATE,
                            script_line=self._line)
        except (ValueError, OSError, RuntimeError) as exc:
            self._set_status(f'儲存失敗：{exc}', error=True)
            return
        self._load_next()

    def _release(self):
        super()._release()
        recorder, self._recorder = getattr(self, '_recorder', None), None
        if recorder is not None:
            try:
                recorder.stop()
            except Exception:
                pass
