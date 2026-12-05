# Copyright 2026 Iblis Lin <iblis@apache.org>
# SPDX-License-Identifier: Apache-2.0
"""
On-demand popup to fix the latest dictation, re-paste it, and keep the fix as a label.

Why this exists: every correction the user makes by hand after a dictation is a free
(audio, right transcript) pair, and today it is thrown away. This popup turns the act
of fixing the text into that pair, at no extra cost to the user.

Focus is the hard part. The user runs a focus-follows-mouse window manager, so a window
that appears away from the pointer is immediately demoted again when focus follows the
pointer back to whatever lies under it. Unlike RecIndicator, which is made inert on
purpose, this popup is summoned deliberately and MUST take the keyboard, so it is
placed with the pointer inside it.

Two files are written, and the split matters:
- corrections.jsonl  -- the user changed the text: a real label (action "edit"). The
  review tools (bin/whisper-review, bin/whisper-review-web) treat ANY row carrying a
  `wav` as already reviewed, so only rows we are sure about may go there.
- corrections-weak.jsonl -- the user pressed Enter without changing anything. That is
  weak evidence the draft was right (they may simply not have read it), so it must not
  stand in for a reviewed label.
"""
import json
import os
import subprocess
import sys
import time
from collections import namedtuple
from datetime import datetime, timezone

from PySide6.QtCore import QEvent, QPoint, Qt, QTimer, Signal
from PySide6.QtCore import QSize
from PySide6.QtGui import QCursor, QFont, QFontMetrics, QIcon, QPainter, QPixmap, QTextCursor
from PySide6.QtWidgets import (
    QApplication, QHBoxLayout, QLabel, QListWidget, QListWidgetItem, QPlainTextEdit, QPushButton,
    QVBoxLayout, QWidget,
)

import app_paths
from input_simulation import active_window_id
from ui import theme

RECORDINGS_DIR_ENV = 'WHISPER_RECORDINGS_DIR'
DEFAULT_RECORDINGS_DIR = 'recordings'  # same relative default as transcription.RECORDINGS_DIR
# How many recent dictations the list holds (user, 2026-10-23: 10 → 100); the list shows
# VISIBLE_ROWS at a time and scrolls, so the window does not grow with it.
MAX_ENTRIES = 100
VISIBLE_ROWS = 10
NOT_COMMITTED = '（尚未送出）'
# Matched verbatim by an awesome rule (env-config awesome4/rc.lua) that floats the
# window under the mouse; change both together.
WINDOW_TITLE = 'WhisperWriter correction'
# Fixed, so the window manager floats it at this size instead of tiling it.
POPUP_WIDTH = 640
POPUP_HEIGHT = 640  # 520 before the read-only "last submitted" box (2026-10-23), 600 before the title strip
TITLE_TEXT = '修正最近的口述'
TITLE_TOOLTIP = '按住拖曳可以移動視窗'
BORDER_PX = 2  # the popup's own border (see its stylesheet); the title strip sits inside it
# Where the popup's last position is kept, in the per-user data dir the app already writes to
# (%APPDATA%\WhisperWriter, or ~/.config/WhisperWriter without APPDATA).
POSITION_FILE = 'correction-popup.json'
# After a drag the new position is written this long after the window stops moving, so a
# popup that is never closed cleanly (killed, crashed) still remembers where it was put.
SAVE_POSITION_DELAY_MS = 400
# Windows has no focus-follows-mouse, so a popup away from the pointer keeps the keyboard
# there; elsewhere the pointer is pulled into a window it would otherwise miss.
FOCUS_FOLLOWS_POINTER = sys.platform != 'win32'
# The application-wide base size (ui/theme.py, which took it from this popup); named here
# as well because the list's row height and the box heights are computed from it.
FONT_POINT_SIZE = theme.BASE_FONT_PT
# index.tsv grows without bound (hundreds of KB), so only its tail is read. Measured
# 2026-10-23: the newest 100 lines were ~7,200 characters (~21 KB as UTF-8 CJK), the
# longest 270 characters; 512 KB leaves room for runs of long dictations.
TAIL_BYTES = 512 * 1024
LABEL_CHARS = 30
# Delay between hiding the popup and pasting, so the window manager has handed focus
# away from the popup before xdotool activates the target window.
PASTE_DELAY_MS = 150
# Enter on the list fires submit twice (itemActivated + the propagated key); a second
# submit inside this window is that echo, not a new request.
SUBMIT_DEBOUNCE_S = 0.4
# Offset of the popup's top-left from the pointer: far enough in that the pointer is
# unambiguously inside the window, near enough that it starts at the pointer.
POINTER_INSET = 24
# Keys and clicks that reach the key listener this soon after the popup lost the keyboard
# (or hid) still count as the popup's: the listener sees the Enter that closed it a moment
# after Qt has already hidden the window, and that Enter must not look like typing in the
# target (see last_paste.py).
IN_USE_GRACE_S = 0.25

# What the owner needs to know about a submission beyond the text: `verified` is
# Shift+Enter, `row` the selected row, `original` the selected entry's text as listed.
Submission = namedtuple('Submission', 'verified row original')


def recordings_dir():
    """Resolved on every call, not at import, so a test can point it at a temp dir."""
    return os.environ.get(RECORDINGS_DIR_ENV) or DEFAULT_RECORDINGS_DIR


def read_recent(limit=MAX_ENTRIES):
    """
    Return up to `limit` (wav, text) pairs from index.tsv, newest first.

    Lines that do not parse (a truncated tail, a blank dictation) are skipped rather
    than shown: an empty row would be a useless thing to offer for correction.
    """
    path = os.path.join(recordings_dir(), 'index.tsv')
    try:
        with open(path, 'rb') as f:
            f.seek(0, os.SEEK_END)
            size = f.tell()
            start = max(0, size - TAIL_BYTES)
            f.seek(start)
            raw = f.read()
    except OSError:
        return []
    lines = raw.decode('utf-8', errors='replace').split('\n')
    if start > 0:
        lines = lines[1:]  # the first line of a mid-file read is almost surely cut off
    entries = []
    for line in reversed(lines):
        # Rows written on Windows before the writer forced '\n' end in '\r\n'.
        parts = line.rstrip('\r').split('\t', 2)
        if len(parts) < 3 or not parts[0].endswith('.wav') or not parts[2].strip():
            continue
        entries.append((parts[0], parts[2]))
        if len(entries) >= limit:
            break
    return entries


def display_text(indexed_text):
    """index.tsv text minus the single trailing space add_trailing_space appended."""
    return indexed_text[:-1] if indexed_text.endswith(' ') else indexed_text


# Label state shown in the list's first column. Keys are the `action` values written by
# this popup and by bin/whisper-review(-web). Emoji, at the user's request (2026-10-23);
# Noto Color Emoji is installed. ✏️ carries U+FE0F so it renders as emoji, not as the
# text-style pencil.
#
# Drawn as the item's ICON, not prefixed to its text: emoji and a padding space have no
# common width, so a text prefix misaligned the time column (user, 2026-10-23). The icon
# slot has one fixed size, so every row's text starts at the same x.
# Windows has no Noto Color Emoji; Segoe UI Emoji is its colour emoji font.
EMOJI_FONT = 'Segoe UI Emoji' if sys.platform == 'win32' else 'Noto Color Emoji'
STATUS_TEXT = {
    'edit': '✏️',
    'accept': '✅',
    'exclude': '❌',
    'weak': '❔',
}


def status_icon(action, size):
    """A size×size icon showing the status emoji; transparent when unlabelled."""
    pixmap = QPixmap(size, size)
    pixmap.fill(Qt.transparent)
    emoji = STATUS_TEXT.get(action)
    if emoji:
        painter = QPainter(pixmap)
        # Name the emoji font: with the default font Qt fell back to monochrome glyphs
        # and drew ❔ as tofu (seen in a rendered screenshot, 2026-10-23).
        font = QFont(EMOJI_FONT)
        font.setPixelSize(int(size * 0.8))
        painter.setFont(font)
        painter.drawText(pixmap.rect(), Qt.AlignCenter, emoji)
        painter.end()
    return QIcon(pixmap)


def _last_row_by_wav(path, wavs):
    """The LAST row (with an action) per wav in a jsonl file, for the wavs asked about."""
    found = {}
    try:
        with open(path, encoding='utf-8') as f:
            for line in f:
                try:
                    row = json.loads(line)
                except json.JSONDecodeError:
                    continue
                if row.get('wav') in wavs and row.get('action'):
                    found[row['wav']] = row
    except OSError:
        pass
    return found


def _last_rows(wavs):
    """wav -> last label row. corrections.jsonl wins; the weak file only fills gaps."""
    wavs = set(wavs)
    rows = _last_row_by_wav(os.path.join(recordings_dir(), 'corrections-weak.jsonl'), wavs)
    rows.update(_last_row_by_wav(os.path.join(recordings_dir(), 'corrections.jsonl'), wavs))
    return rows


def label_statuses(wavs):
    """wav -> action for the list. Read fresh on every open, so a new label shows."""
    return {wav: row['action'] for wav, row in _last_rows(wavs).items()}


def committed_texts(wavs):
    """wav -> the text last submitted for it (an exclude has none). Shown read-only so the
    user can look back at what was actually sent (user, 2026-10-23)."""
    return {wav: row.get('corrected') for wav, row in _last_rows(wavs).items()
            if row['action'] != 'exclude' and row.get('corrected')}


def row_label(wav, text):
    """'HH:MM  first chars' for the list; the time comes from the wav name. The label
    status is the item's icon (see STATUS_TEXT), not part of this text."""
    # 20261023-101512-123.wav -> HHMM at [9:13]
    stamp = wav[9:13]
    clock = f'{stamp[:2]}:{stamp[2:]}' if stamp.isdigit() and len(stamp) == 4 else '--:--'
    shown = text[:LABEL_CHARS] + ('…' if len(text) > LABEL_CHARS else '')
    return f'{clock}  {shown}'


def utc_ts():
    return datetime.now(timezone.utc).isoformat(timespec='seconds')


def append_jsonl(filename, row):
    """Open-append-close per row, so a crash never leaves a half-written buffer behind."""
    directory = recordings_dir()
    os.makedirs(directory, exist_ok=True)
    with open(os.path.join(directory, filename), 'a', encoding='utf-8', newline='\n') as f:
        f.write(json.dumps(row, ensure_ascii=False) + '\n')


def protect_labeled_wav(wav):
    """Hard-link a labelled wav into <recordings>/labeled/, out of retention's reach.

    Same logic as bin/whisper-review: the save_recordings cap prunes only top-level
    wavs, and it once deleted 17 labelled clips (2026-10-01). A hard link costs no
    space and survives the original being pruned.
    """
    src = os.path.join(recordings_dir(), wav)
    dst_dir = os.path.join(recordings_dir(), 'labeled')
    dst = os.path.join(dst_dir, wav)
    if os.path.exists(dst) or not os.path.exists(src):
        return
    os.makedirs(dst_dir, mode=0o700, exist_ok=True)
    os.link(src, dst)


def record_edit(wav, draft, corrected):
    """A changed text is a real label: protect the audio first, then record it."""
    protect_labeled_wav(wav)
    append_jsonl('corrections.jsonl', {
        'wav': wav, 'draft': draft, 'corrected': corrected,
        'action': 'edit', 'source': 'inline', 'ts': utc_ts(),
    })


def record_verified(wav, draft):
    """The user explicitly confirmed an unchanged text: a real label, unlike Enter.

    Plain Enter on unchanged text may only mean "paste it again", so it stays weak; the
    verify action exists because a transcript that was already right deserves a label
    too (user, 2026-10-23).
    """
    protect_labeled_wav(wav)
    append_jsonl('corrections.jsonl', {
        'wav': wav, 'draft': draft, 'corrected': draft,
        'action': 'accept', 'source': 'inline-verified', 'ts': utc_ts(),
    })


def record_weak(wav, draft):
    """Enter on unchanged text: weak evidence only, kept out of corrections.jsonl."""
    append_jsonl('corrections-weak.jsonl', {
        'wav': wav, 'draft': draft, 'corrected': draft,
        'action': 'weak', 'source': 'inline-unchanged', 'ts': utc_ts(),
    })


def play_wav(wav_path):
    """Non-blocking playback: pw-play first, aplay as a fallback (as bin/whisper-review)."""
    for cmd in (['pw-play', wav_path], ['aplay', '-q', wav_path]):
        try:
            subprocess.Popen(cmd, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
            return
        except FileNotFoundError:
            continue
    print('(no pw-play or aplay found; cannot play audio)')


def position_path():
    """Resolved on every call (APPDATA is read then), so a test can point it at a temp dir."""
    return os.path.join(app_paths.user_data_dir(), POSITION_FILE)


def load_position():
    """The saved top-left as a QPoint, or None (no file, unreadable, or not two integers)."""
    try:
        with open(position_path(), encoding='utf-8') as f:
            data = json.load(f)
        x, y = data['x'], data['y']
    except (OSError, ValueError, KeyError, TypeError):
        return None
    if any(isinstance(v, bool) or not isinstance(v, int) for v in (x, y)):
        return None
    return QPoint(x, y)


def save_position(point):
    """Remember the popup's top-left. Best effort: failing to write must never break it."""
    path = position_path()
    try:
        os.makedirs(os.path.dirname(path), exist_ok=True)
        with open(path, 'w', encoding='utf-8', newline='\n') as f:
            json.dump({'x': point.x(), 'y': point.y()}, f)
    except OSError as e:
        print(f'correction popup: could not save its position: {e}')


def fit_saved_position(point, size, title_height, screens):
    """
    Where to put a popup of `size` whose saved top-left is `point`, or None.

    `screens` are the available geometries (QRect). The saved spot is usable while the middle
    of the title strip, the part the user grabs, is still on some screen; the window is then
    clamped into that screen. A monitor that has gone away leaves the strip on none, so the
    caller falls back to placing the popup at the pointer.
    """
    grab = QPoint(point.x() + size.width() // 2, point.y() + title_height // 2)
    for screen in screens:
        if screen.contains(grab):
            x = min(max(point.x(), screen.left()), screen.right() - size.width() + 1)
            y = min(max(point.y(), screen.top()), screen.bottom() - size.height() + 1)
            return QPoint(x, y)
    return None


class _TitleStrip(QLabel):
    """
    The popup's only grab handle: it is frameless, so there is no native title bar.

    A press only reports; the popup decides how to move itself (native move first).
    """
    pressed = Signal(object)    # global position of a left-button press
    dragged = Signal(object)    # global position while the button stays down
    released = Signal()

    def __init__(self, text):
        super().__init__(text)
        self.setObjectName('correctionTitle')
        self.setCursor(Qt.SizeAllCursor)
        self.setToolTip(TITLE_TOOLTIP)
        self.setAlignment(Qt.AlignVCenter | Qt.AlignLeft)

    def mousePressEvent(self, event):
        if event.button() == Qt.LeftButton:
            self.pressed.emit(event.globalPosition().toPoint())
            event.accept()
        else:
            super().mousePressEvent(event)

    def mouseMoveEvent(self, event):
        if event.buttons() & Qt.LeftButton:
            self.dragged.emit(event.globalPosition().toPoint())
            event.accept()

    def mouseReleaseEvent(self, event):
        if event.button() == Qt.LeftButton:
            self.released.emit()
            event.accept()


class _TextEdit(QPlainTextEdit):
    """Enter submits, Shift+Enter submits as verified, Ctrl+Enter is the newline.

    Esc is left for the popup.
    """
    submitted = Signal()
    verified = Signal()

    def keyPressEvent(self, event):
        if event.key() in (Qt.Key_Return, Qt.Key_Enter):
            if event.modifiers() & Qt.ControlModifier:
                self.insertPlainText('\n')
            elif event.modifiers() & Qt.ShiftModifier:
                self.verified.emit()
            else:
                self.submitted.emit()
            return
        super().keyPressEvent(event)


class CorrectionPopup(QWidget):
    # (text to paste, window id to paste into). Emitted rather than pasted here so the
    # popup stays free of input simulation and the owner decides how text is inserted.
    paste_requested = Signal(str, object)

    def __init__(self):
        super().__init__(None)
        # Qt.Dialog rather than Qt.Tool/Popup: a Tool window is the kind a window manager
        # is most willing to leave unfocused, and we need the keyboard. Dialog type plus a
        # FIXED size (min == max in WM_NORMAL_HINTS, see setFixedSize below) is what makes
        # a tiling window manager float a window at its own size, as gnome-screenshot's
        # dialog does; a plain Qt.Window with only a fixed width was tiled full-size under
        # awesome (2026-10-23). The awesome title rule in env-config rc.lua is a backup.
        self.setWindowFlags(Qt.Dialog | Qt.FramelessWindowHint)
        self.setWindowTitle(WINDOW_TITLE)
        # WhisperWriter normally has no visible window, so this one closing would be
        # "the last window closed" and Qt would quit the whole app (it did, 2026-10-23).
        self.setAttribute(Qt.WA_QuitOnClose, False)
        self.setObjectName('correctionPopup')
        # A plain QWidget paints no stylesheet border or background unless asked to; without
        # this the 2 px border below was never drawn and the title strip sat in a blank gutter.
        self.setAttribute(Qt.WA_StyledBackground, True)
        self.setStyleSheet(
            f'#correctionPopup {{ background: #fafafa; border: {BORDER_PX}px solid {theme.PRIMARY}; }}'
            'QLabel, QListWidget, QPlainTextEdit { color: #212121; background: #ffffff; }'
            'QLabel { background: transparent; }'
            # The title strip: a Semantic UI primary block with the primary button's text.
            f'#correctionTitle {{ background: {theme.PRIMARY}; color: {theme.BUTTON_TEXT_INVERTED};'
            ' font-weight: bold; padding: 0px 10px; }')
        self.setFocusPolicy(Qt.StrongFocus)
        self.setFixedSize(POPUP_WIDTH, POPUP_HEIGHT)

        self._entries = []
        # Position bookkeeping. _user_moved is set by a press on the title strip and cleared
        # on every open: only a move the user made THERE is remembered, never the placement
        # at the pointer or a window manager's own move (Meta+drag under awesome).
        self._user_moved = False
        self._manual_origin = None      # global-press-minus-top-left, for the manual fallback
        self._save_timer = QTimer(self)
        self._save_timer.setSingleShot(True)
        self._save_timer.setInterval(SAVE_POSITION_DELAY_MS)
        self._save_timer.timeout.connect(self._save_position)
        self._prev = None
        self._empty = False
        self._last_submit = 0.0
        # Set for the duration of a paste_requested emission (None otherwise); a slot reads
        # it to learn whether this was Shift+Enter and which row. The signal itself keeps
        # its two arguments so existing connections are unaffected.
        self.submission = None
        # Plain-Python mirror of "the popup has the keyboard", readable from the key
        # listener's threads without touching Qt widgets there. See in_use().
        self._has_keyboard = False
        self._lost_keyboard_at = None

        # The window's own layout holds the title strip and, below it, the body; it keeps
        # clear of the border the stylesheet draws, which the strip would paint over.
        outer = QVBoxLayout(self)
        outer.setContentsMargins(BORDER_PX, BORDER_PX, BORDER_PX, BORDER_PX)
        outer.setSpacing(0)
        title_font = QFont()
        title_font.setPointSize(FONT_POINT_SIZE)
        title_font.setBold(True)
        self.title_strip = _TitleStrip(TITLE_TEXT)
        self.title_strip.setFont(title_font)
        self.title_strip.setFixedHeight(QFontMetrics(title_font).lineSpacing() + 14)
        self.title_strip.pressed.connect(self._begin_move)
        self.title_strip.dragged.connect(self._manual_move)
        self.title_strip.released.connect(self._end_manual_move)
        outer.addWidget(self.title_strip)
        body = QWidget()
        outer.addWidget(body, 1)

        layout = QVBoxLayout(body)
        layout.setContentsMargins(10, 10, 10, 8)
        layout.setSpacing(6)

        self.empty_label = QLabel('no recent dictation')
        self.empty_label.setAlignment(Qt.AlignCenter)
        layout.addWidget(self.empty_label)

        # One font for the list and the text box: the list used the small default and was
        # much harder to read than the box below it (user, 2026-10-23).
        font = QFont()
        font.setPointSize(FONT_POINT_SIZE)

        self.list = QListWidget()
        self.list.setFont(font)
        line = QFontMetrics(font).lineSpacing()
        self._icon_px = line
        self.list.setIconSize(QSize(line, line))
        # Every row is exactly _row_px tall (item size hint) and the list exactly VISIBLE_ROWS
        # of them plus its frame. The height used to be estimated as VISIBLE_ROWS * (line + 6)
        # + 6 while the delegate drew rows of its own height, so with more than ten entries a
        # sliver of the 11th row showed under the 10th (rc.2 screenshots, 2026-12-05).
        self._row_px = line + 6
        self.list.setUniformItemSizes(True)
        self.list.setSpacing(0)
        # Semantic's selectable row: the row under the pointer is highlighted (ui-design.md).
        self.list.setMouseTracking(True)
        self.list.setStyleSheet(
            f'QListWidget::item {{ height: {self._row_px}px; padding: 0px; border: none; }}'
            f'QListWidget::item:hover {{ background: {theme.ROW_HOVER}; color: {theme.ROW_HOVER_TEXT}; }}'
            f'QListWidget::item:selected {{ background: {theme.SELECTION_BACKGROUND}; color: #212121; }}')
        self.list.ensurePolished()   # the frame width comes from the stylesheet
        self.list.setFixedHeight(VISIBLE_ROWS * self._row_px + 2 * self.list.frameWidth())
        layout.addWidget(self.list)

        # What was last SUBMITTED for the selected entry, read-only, so a correction can be
        # checked after the fact (user, 2026-10-23). Not focusable: Tab still goes
        # list <-> edit box, and it can never be typed into by mistake.
        self.committed = QPlainTextEdit()
        self.committed.setReadOnly(True)
        self.committed.setFocusPolicy(Qt.NoFocus)
        self.committed.setFont(font)
        self.committed.setFixedHeight(line * 2 + 14)
        self.committed.setPlaceholderText(NOT_COMMITTED)
        self.committed.setStyleSheet('QPlainTextEdit { background: #eef3f8; color: #37474f; }')
        layout.addWidget(self.committed)
        self._committed = {}

        self.edit = _TextEdit()
        self.edit.setFont(font)
        self.edit.setFixedHeight(96)
        # Tab must move focus to the list; the default would insert a tab character.
        self.edit.setTabChangesFocus(True)
        layout.addWidget(self.edit)

        bottom = QHBoxLayout()
        self.play_button = QPushButton('▶')
        theme.mark(self.play_button, theme.ICON_VARIANT)  # Semantic's narrower icon padding
        self.play_button.setFixedWidth(40)
        # NoFocus so Enter never "presses" it by accident while it holds the focus.
        self.play_button.setFocusPolicy(Qt.NoFocus)
        bottom.addWidget(self.play_button)
        self.verify_button = QPushButton('✓ 標註')
        self.verify_button.setToolTip('只標註，不貼上、不關閉')
        self.verify_button.setFocusPolicy(Qt.NoFocus)  # same reason as the play button
        bottom.addWidget(self.verify_button)
        self.hint = QLabel('Enter 貼上　Shift+Enter 確認並取代上次貼上　Esc 關閉')
        bottom.addWidget(self.hint, 1)
        layout.addLayout(bottom)
        # The bottom row uses the same font as the list and text boxes (user, 2026-10-23);
        # the default was visibly smaller.
        for widget in (self.play_button, self.verify_button, self.hint, self.empty_label):
            widget.setFont(font)

        self.list.currentRowChanged.connect(self._on_row_changed)
        self.list.itemActivated.connect(lambda _item: self.submit())
        self.edit.submitted.connect(self.submit)
        self.edit.verified.connect(lambda: self.submit(verified=True))
        self.verify_button.clicked.connect(self.label_only)
        self.play_button.clicked.connect(self.play_current)

        # The list's height follows the real font's metrics, which differ between the
        # offscreen test platform and the user's X fonts; never fix the window smaller
        # than its content needs, or the bottom row is clipped.
        self.setFixedSize(POPUP_WIDTH, max(POPUP_HEIGHT, outer.minimumSize().height()))

    # -- keyboard ownership ----------------------------------------------------

    def _note_keyboard_state(self):
        has = self.isVisible() and self.isActiveWindow()
        if self._has_keyboard and not has:
            self._lost_keyboard_at = time.monotonic()
        self._has_keyboard = has

    def changeEvent(self, event):
        if event.type() == QEvent.ActivationChange:
            self._note_keyboard_state()
        super().changeEvent(event)

    def showEvent(self, event):
        super().showEvent(event)
        self._note_keyboard_state()

    def hideEvent(self, event):
        # isVisible() is already False here, so the state computes as "not in use".
        super().hideEvent(event)
        self._note_keyboard_state()
        self._save_timer.stop()
        if self._user_moved:
            self._save_position()

    def moveEvent(self, event):
        super().moveEvent(event)
        if self._user_moved and self.isVisible():
            self._save_timer.start()  # restarts: written once the drag has settled

    # -- moving ----------------------------------------------------------------

    def _begin_move(self, global_pos):
        """A press on the title strip: let the window system move the window (Qt 6
        startSystemMove: Windows snap, _NET_WM_MOVERESIZE on X11); only if it declines,
        follow the pointer by hand."""
        self._user_moved = True
        handle = self.windowHandle()
        if handle is not None and handle.startSystemMove():
            self._manual_origin = None
            return
        self._manual_origin = global_pos - self.pos()

    def _manual_move(self, global_pos):
        if self._manual_origin is not None:
            self.move(global_pos - self._manual_origin)

    def _end_manual_move(self):
        self._manual_origin = None

    def _save_position(self):
        save_position(self.pos())

    def in_use(self):
        """True while the popup holds the keyboard, and for IN_USE_GRACE_S after.

        Thread-safe by construction: it reads two plain attributes. Visible-but-inactive
        does NOT count: under a focus-follows-mouse window manager the popup can stay open
        while the pointer, and so the keyboard, has gone to the window being dictated into.
        """
        if self._has_keyboard:
            return True
        lost = self._lost_keyboard_at
        return lost is not None and time.monotonic() - lost < IN_USE_GRACE_S

    # -- opening ---------------------------------------------------------------

    def open_popup(self, prev=None):
        """
        Show the popup, to paste into `prev` (default: the window focused right now).

        The default is read BEFORE showing: once the popup is up, it is the focused
        window and there is nothing left to paste into.
        """
        if self.isVisible():
            # A second request while open must not re-read prev: it would now be us.
            self._take_focus()
            return
        self._prev = prev if prev else active_window_id()

        self._entries = read_recent()
        self._empty = not self._entries
        self.empty_label.setVisible(self._empty)
        for widget in (self.list, self.committed, self.edit, self.play_button, self.verify_button, self.hint):
            widget.setVisible(not self._empty)

        self.list.blockSignals(True)
        self.list.clear()
        statuses = label_statuses(wav for wav, _ in self._entries)
        self._committed = committed_texts(wav for wav, _ in self._entries)
        for wav, text in self._entries:
            self._add_row(wav, display_text(text), statuses.get(wav))
        self.list.blockSignals(False)
        if not self._empty:
            self.list.setCurrentRow(0)  # newest; fires _on_row_changed to fill the box

        self.adjustSize()
        self._user_moved = False  # before placing: the placement is not the user's move
        if not self._place_at_saved_position():
            self._place_at_pointer()
        self.show()
        self._take_focus()

    def toggle(self):
        """Mod4+q: open if closed; pull the focus back if open but unfocused; close if it
        already has the focus. Since the popup stays open after a paste (2026-10-23), a
        plain open/close toggle would close it exactly when the user wants to return."""
        if not self.isVisible():
            self.open_popup()
        elif self.isActiveWindow():
            self.close()  # same as Esc: records and pastes nothing
        else:
            # The window the user is in right now is where the next paste should go.
            prev = active_window_id()
            if prev:
                self._prev = prev
            self._take_focus()

    def _take_focus(self):
        self.raise_()
        self.activateWindow()
        if self._empty:
            self.setFocus()
        else:
            self.edit.setFocus()
            self.edit.moveCursor(QTextCursor.End)

    def _place_at_saved_position(self):
        """Move to where the user last dragged the popup, if that is still on a screen.

        Returns False (the caller then places it at the pointer) when nothing was saved or
        the saved spot is on no connected screen any more.
        """
        saved = load_position()
        if saved is None:
            return False
        screens = [s.availableGeometry() for s in QApplication.screens()]
        spot = fit_saved_position(saved, self.size(), self.title_strip.height(), screens)
        if spot is None:
            return False
        self.move(spot)
        # Where the window manager ties focus to the pointer, a popup that does not hold the
        # pointer is demoted at once; where it does not (Windows), the pointer is left alone.
        if FOCUS_FOLLOWS_POINTER and not self.geometry().contains(QCursor.pos()):
            QCursor.setPos(self.geometry().center())
        return True

    def _place_at_pointer(self):
        """Top-left near the pointer, clamped to the screen under it, pointer inside."""
        pos = QCursor.pos()
        screen = (QApplication.screenAt(pos) or QApplication.primaryScreen()).availableGeometry()
        x = min(max(pos.x() - POINTER_INSET, screen.left()), screen.right() - self.width() + 1)
        y = min(max(pos.y() - POINTER_INSET, screen.top()), screen.bottom() - self.height() + 1)
        self.move(x, y)
        # Clamping can in principle leave the pointer outside (a window larger than
        # the screen); focus-follows-mouse would then defeat the whole popup.
        if not self.geometry().contains(pos):
            QCursor.setPos(self.geometry().center())

    # -- selection / playback --------------------------------------------------

    def refresh(self):
        """Re-read the recent dictations while the popup stays open (live update).

        Called when a new transcription lands. The selected entry stays selected (it
        shifts down a row) and its text box is left exactly as it is, so an edit in
        progress is never overwritten; only if nothing was selected does the newest
        entry get selected.
        """
        if not self.isVisible():
            return
        row = self.list.currentRow()
        selected = self._entries[row][0] if 0 <= row < len(self._entries) else None
        self._entries = read_recent()
        statuses = label_statuses(wav for wav, _ in self._entries)
        self._committed = committed_texts(wav for wav, _ in self._entries)
        self.list.blockSignals(True)  # do not let a row change reset the text box
        self.list.clear()
        for wav, text in self._entries:
            self._add_row(wav, display_text(text), statuses.get(wav))
        wavs = [wav for wav, _ in self._entries]
        if selected in wavs:
            self.list.setCurrentRow(wavs.index(selected))
            self.list.blockSignals(False)
        else:
            self.list.blockSignals(False)
            if self._entries:
                self.list.setCurrentRow(0)
        if self._empty and self._entries:
            self._empty = False
            self.empty_label.setVisible(False)
            for widget in (self.list, self.committed, self.edit, self.play_button, self.verify_button, self.hint):
                widget.setVisible(True)

    def _on_row_changed(self, row):
        if 0 <= row < len(self._entries):
            # Replaces any edit in progress; switching entries starts that entry afresh.
            self.edit.setPlainText(display_text(self._entries[row][1]))
            self.edit.moveCursor(QTextCursor.End)
            self.play_button.setEnabled(
                os.path.exists(os.path.join(recordings_dir(), self._entries[row][0])))
            self._show_committed(row)

    def _show_committed(self, row):
        """Fill the read-only box with what was last submitted for row (empty shows the
        NOT_COMMITTED placeholder)."""
        if 0 <= row < len(self._entries):
            self.committed.setPlainText(self._committed.get(self._entries[row][0]) or '')

    def _note_committed(self, row, text):
        """Record `text` as just submitted for row and show it at once."""
        self._committed[self._entries[row][0]] = text
        if self.list.currentRow() == row:
            self._show_committed(row)

    def play_current(self):
        row = self.list.currentRow()
        if 0 <= row < len(self._entries):
            play_wav(os.path.join(recordings_dir(), self._entries[row][0]))

    # -- finishing -------------------------------------------------------------

    def label_only(self):
        """The ✓ button: record a strong label for the selected row, but neither paste nor
        close — the user may be going through several rows (user, 2026-10-23). Changed
        text is an edit; unchanged text is verified. An emptied box records nothing."""
        row = self.list.currentRow()
        if self._empty or not (0 <= row < len(self._entries)):
            return
        wav, indexed = self._entries[row]
        original = display_text(indexed)
        new = self.edit.toPlainText().strip()
        if not new:
            return
        try:
            if new != original.strip():
                record_edit(wav, original, new)
                action = 'edit'
            else:
                record_verified(wav, original)
                action = 'accept'
        except OSError as e:
            print(f'correction popup: could not record the label: {e}')
            return
        self._set_status(self.list.item(row), action)
        self._note_committed(row, new if action == 'edit' else original)
        self.edit.setFocus()

    def _add_row(self, wav, text, action):
        item = QListWidgetItem(row_label(wav, text))
        item.setSizeHint(QSize(0, self._row_px))
        self._set_status(item, action)
        self.list.addItem(item)

    def _set_status(self, item, action):
        # The action is also kept as item data, so it can be read back without pixels.
        item.setIcon(status_icon(action, self._icon_px))
        item.setData(Qt.UserRole, action)

    def submit(self, verified=False):
        # Enter on the list reaches here twice: QListWidget emits itemActivated and then
        # lets the key propagate to keyPressEvent. The popup used to close on submit, which
        # made the second call a no-op; it now stays open (user, 2026-10-23), so a short
        # debounce is what stops the same text being pasted twice.
        if not self.isVisible():
            return
        now = time.monotonic()
        if now - self._last_submit < SUBMIT_DEBOUNCE_S:
            return
        self._last_submit = now
        row = self.list.currentRow()
        if self._empty or not (0 <= row < len(self._entries)):
            self.close()
            return
        wav, indexed = self._entries[row]
        original = display_text(indexed)
        new = self.edit.toPlainText().strip()
        if not new:
            # An emptied box is a cancel, not a label: corrected="" would teach a trainer
            # that this audio contains no speech.
            self.close()
            return
        try:
            if new != original.strip():
                record_edit(wav, original, new)  # an edit outranks "verified"
                action = 'edit'
            elif verified:
                record_verified(wav, original)
                action = 'accept'
            else:
                record_weak(wav, original)
                action = 'weak'
            # Stays open (user, 2026-10-23): show the new label at once. A weak Enter never
            # downgrades a strong label already shown for this row.
            item = self.list.item(row)
            if action != 'weak' or item.data(Qt.UserRole) in (None, 'weak'):
                self._set_status(item, action)
            # What was pasted is what was submitted, whichever label it carries.
            self._note_committed(row, new)
        except OSError as e:
            # A label that could not be saved must not also lose the paste.
            print(f'correction popup: could not record the label: {e}')
        # The popup is NOT closed: the paste moves keyboard focus to the target window and
        # the popup stays on screen for further corrections. Esc (or Mod4+q while it has
        # focus) closes it.
        target = self._prev
        submission = Submission(verified, row, original)
        QTimer.singleShot(PASTE_DELAY_MS, lambda: self._emit_paste(new, target, submission))

    def _emit_paste(self, text, target, submission):
        self.submission = submission
        try:
            self.paste_requested.emit(text, target)
        finally:
            self.submission = None

    def keyPressEvent(self, event):
        key = event.key()
        if self._empty:
            self.close()  # "close on any key"
        elif key == Qt.Key_Escape:
            self.close()
        elif key in (Qt.Key_Return, Qt.Key_Enter):
            self.submit()
        else:
            super().keyPressEvent(event)
