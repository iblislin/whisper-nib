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

Listening back (rc.4): the selected row's wav plays in-process (audio_player.AudioPlayer,
sounddevice), drawn as a waveform that is also the scrubber (semantic_qt.waveform). Only the
button plays / pauses: no key does, because Ctrl+Space toggles the input method (user,
2026-12-05). Playback stops when the selected row changes or the popup hides. Alt+Up /
Alt+Down in the text box select the row above / below; an unsubmitted edit is kept as that
row's draft. A table under the timeline lists the keys. The popup fits the screen it opens on:
on a short one the history list shows fewer rows.
"""
import json
import os
import sys
import time
from collections import namedtuple
from datetime import datetime, timezone

import numpy as np
from PySide6.QtCore import QEvent, QPoint, QRectF, Qt, QTimer, Signal
from PySide6.QtCore import QSize
from PySide6.QtGui import (
    QCursor, QFont, QFontInfo, QFontMetrics, QIcon, QPainter, QPixmap, QTextCursor,
)
from PySide6.QtSvg import QSvgRenderer
from PySide6.QtWidgets import (
    QApplication, QGridLayout, QHBoxLayout, QLabel, QListWidget, QListWidgetItem, QPlainTextEdit,
    QPushButton, QVBoxLayout, QWidget,
)

import app_paths
from audio_player import AudioPlayer
from i18n import QT_TRANSLATE_NOOP, translate
from input_simulation import active_window_id
from semantic_qt.form import qcolor
from semantic_qt.waveform import AudioTimeline
from ui import theme

RECORDINGS_DIR_ENV = 'WHISPER_RECORDINGS_DIR'   # app_paths.RECORDINGS_ENV; tests set it
# How many recent dictations the list holds (user, 2026-10-23: 10 → 100); the list shows
# VISIBLE_ROWS at a time and scrolls, so the window does not grow with it.
MAX_ENTRIES = 100
VISIBLE_ROWS = 10
# English source texts (context 'correction_popup'), translated where they are shown.
NOT_COMMITTED = QT_TRANSLATE_NOOP('correction_popup', '(not submitted yet)')
# Matched verbatim by an awesome rule (env-config awesome4/rc.lua) that floats the
# window under the mouse; change both together.
WINDOW_TITLE = 'WhisperWriter correction'
# Fixed, so the window manager floats it at this size instead of tiling it. Lengths are in em
# of the popup's base font (ui-design.md: sizes are relative, like CSS rem) and converted with
# theme.px(); the window is never fixed smaller than its content needs (see __init__).
# History: 640 x 640 px at a 17 px base (2026-10-23 .. rc.3); rc.4 adds the waveform timeline
# and the shortcut table, so the history list, the boxes and the table were re-measured.
POPUP_WIDTH_EM = 45
POPUP_HEIGHT_EM = 38
TITLE_TEXT = QT_TRANSLATE_NOOP('correction_popup', 'Correct recent dictation')
TITLE_TOOLTIP = QT_TRANSLATE_NOOP('correction_popup', 'Drag to move the window')
# The popup's own border (see its stylesheet); the title strip sits inside it. A border width,
# which CSS gives in px too (Semantic's borders are 1px/2px), so it stays a pixel count.
BORDER_PX = 2
# The title strip's padding, the body's margins and spacing, the extra height of a list row and
# of the boxes, in em (were 7/10, 10/10/10/8, 6, 6 and 14 px at a 17 px base; the row and box
# extras were trimmed by a pixel each so the popup fits a 1280 x 688 logical screen, i.e.
# 1920 x 1080 at 150 % with a taskbar).
TITLE_PADDING_EM = (0.3, 0.6)
BODY_MARGINS_EM = (0.6, 0.4, 0.6, 0.4)
BODY_SPACING_EM = 0.3
ROW_EXTRA_EM = 0.3
BOX_EXTRA_EM = 0.7
# The screen the popup is designed for, in logical px: the available height of 1920 x 1080 at
# 150 % scaling minus a 48 px taskbar (1032 / 1.5); at the offscreen test metrics the whole
# popup, all ten rows, fits it with FIT_MARGIN_PX to spare (pinned by a test). A shorter screen,
# or taller real fonts, are handled by fitting to availableGeometry() on every open.
FIT_HEIGHT_PX = 688
FIT_MARGIN_PX = 10
COMMITTED_LINES = 2
EDIT_LINES = 3

# Colours and lengths are theme tokens (sources in semantic_qt/tokens.py, docs/ui-theme.md):
# the body behind the white boxes (BODY_BACKGROUND, `.ui.table thead th`), the read-only "last
# submitted" box (READONLY_*, `.ui.secondary.segment`), the shortcut table's row divider
# (TABLE_ROW_BORDER) and cell padding (CELL_PADDING_EM, `.ui.compact.table td`; `very basic`
# drops the outer left/right padding), the keycaps (KEYCAP_*, `.ui.small.basic.label`; small,
# because the default label made the table too tall for a 720 px high screen) and the light
# "+" between them (LIGHT_TEXT).
from ui.theme import (  # noqa: E402
    BODY_BACKGROUND, CELL_PADDING_EM, KEYCAP_FONT_EM, KEYCAP_PADDING_EM, LIGHT_TEXT, ROLE,  # noqa: F401
    READONLY_BACKGROUND, READONLY_TEXT, TABLE_ROW_BORDER,
)

# Phosphor icons (assets/phosphor/<name>.svg Regular, <name>-thin.svg Thin). Weight by PHYSICAL size
# (ui-design.md): Thin from 24 device pixels up, Regular below.
PHOSPHOR_DIR = ('assets', 'phosphor')
THIN_MIN_PHYSICAL_PX = 24

MISSING_AUDIO = QT_TRANSLATE_NOOP('correction_popup', "This recording's audio file was not found")
UNREADABLE_AUDIO = QT_TRANSLATE_NOOP('correction_popup',
                                     "This recording's audio file cannot be read")
NO_AUDIO_OUTPUT = QT_TRANSLATE_NOOP('correction_popup', 'Cannot play: no audio output device')
VERIFY_TEXT = QT_TRANSLATE_NOOP('correction_popup', 'Label')


def tr(text):
    """One of this module's source texts in the interface language."""
    return translate('correction_popup', text)
# The waveform is drawn from this many peak levels, resampled to its bar count.
PEAK_COUNT = 400
# On a screen too short for the whole popup, the history list gives up rows (down to this
# many) rather than the window clipping its bottom rows.
MIN_VISIBLE_ROWS = 3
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
    """Resolved on every call, not at import, so a test can point it at a temp dir:
    $WHISPER_RECORDINGS_DIR > misc.recordings_dir > the default (app_paths)."""
    import app_paths
    return app_paths.recordings_dir()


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
# this popup and by bin/whisper-review(-web). Phosphor icons in Fomantic colours (rc.4; they
# were colour emoji until then, which the no-emoji rule of ui-design.md replaced).
#
# Drawn as the item's ICON, not prefixed to its text, so every row's text starts at the same
# x whatever its status (user, 2026-10-23).
STATUS_ICONS = {
    'edit': ('pencil-simple', theme.BLUE),
    'accept': ('check-circle', theme.GREEN),
    'exclude': ('x-circle', theme.RED),
    'weak': ('question', theme.GREY),
}


def status_icon(action, size, device_pixel_ratio=1.0):
    """A size×size icon for a label status (weight by physical size); transparent when
    unlabelled."""
    entry = STATUS_ICONS.get(action)
    if entry is None:
        pixmap = QPixmap(max(1, round(size * device_pixel_ratio)), max(1, round(size * device_pixel_ratio)))
        pixmap.fill(Qt.transparent)
        pixmap.setDevicePixelRatio(device_pixel_ratio)
        return QIcon(pixmap)
    name, colour = entry
    return phosphor_icon(name, colour, size, device_pixel_ratio)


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


def phosphor_weight(logical_px, device_pixel_ratio):
    """'thin' or 'regular' for an icon drawn logical_px wide on a screen of that ratio."""
    return 'thin' if logical_px * device_pixel_ratio >= THIN_MIN_PHYSICAL_PX else 'regular'


def phosphor_icon(name, colour, logical_px, device_pixel_ratio=1.0):
    """A Phosphor icon in `colour` (a theme token), rendered from its SVG at the physical size.

    The SVGs paint in currentColor, which Qt's renderer treats as black, so the glyph is drawn
    black and then tinted (SourceIn); that also handles rgba() tokens.
    """
    weight = phosphor_weight(logical_px, device_pixel_ratio)
    # Repo convention (assets/phosphor/README.md): <name>.svg is Regular, <name>-thin.svg Thin.
    file_name = f'{name}-thin.svg' if weight == 'thin' else f'{name}.svg'
    path = os.path.join(app_paths.bundle_dir(), *PHOSPHOR_DIR, file_name)
    side = max(1, round(logical_px * device_pixel_ratio))
    pixmap = QPixmap(side, side)
    pixmap.fill(Qt.transparent)
    painter = QPainter(pixmap)
    QSvgRenderer(path).render(painter, QRectF(0, 0, side, side))
    painter.setCompositionMode(QPainter.CompositionMode_SourceIn)
    painter.fillRect(pixmap.rect(), qcolor(colour))
    painter.end()
    pixmap.setDevicePixelRatio(device_pixel_ratio)
    return QIcon(pixmap)


def waveform_peaks(samples, count=PEAK_COUNT):
    """`count` peak levels (0..1) of int16 samples, scaled so the loudest is 1."""
    if len(samples) == 0:
        return []
    levels = np.abs(samples.astype(np.int32))
    edges = np.linspace(0, len(levels), min(count, len(levels)) + 1).astype(int)
    peaks = np.maximum.reduceat(levels, edges[:-1])
    top = int(peaks.max())
    return (peaks / top).tolist() if top else [0.0] * len(peaks)


def available_geometry(point):
    """The available geometry (QRect, logical px) of the screen holding `point`, or of the
    primary screen. A function of its own so a test can pretend to have a small screen."""
    screen = QApplication.screenAt(point) or QApplication.primaryScreen()
    return screen.availableGeometry()


# The hotkey actually registered (Windows: main.py passes it from win_hotkey.HotkeyController,
# e.g. Ctrl+Alt+Q when Explorer holds Win+Q); None = show the configured one.
_active_hotkey = [None]


def set_active_hotkey(spec):
    _active_hotkey[0] = spec or None


def popup_hotkey_keys():
    """The open/close hotkey as key names, e.g. ['Win', 'Q']: the one registered when main.py
    has said so, else the configured one (the default when the configuration is not loaded or
    the value does not parse)."""
    from win_hotkey import DEFAULT_HOTKEY, display_hotkey
    spec = _active_hotkey[0]
    if spec is None:
        try:
            from utils import ConfigManager
            spec = ConfigManager.get_config_value('correction_popup', 'hotkey')
        except Exception:       # no ConfigManager (tests, tools): show the default
            spec = None
    try:
        return display_hotkey(spec or DEFAULT_HOTKEY).split('+')
    except ValueError:
        return display_hotkey(DEFAULT_HOTKEY).split('+')


# The shortcut table, in reading order (two per row). Each entry is a chord, its keys joined by
# a light "+". A key is its name, ('icon', <phosphor name>) for an arrow key (no Unicode arrows
# standing in for icons), or ('any', key, key, ...) for alternatives drawn side by side without a
# "+" (Alt + [Up] [Down] reads "Alt with Up or Down"). HOTKEY is replaced by the configured
# open/close hotkey on every open. There is no play/pause key (see CorrectionPopup.__init__).
HOTKEY = object()
UP, DOWN = ('icon', 'arrow-up'), ('icon', 'arrow-down')
SHORTCUTS = (
    # key names stay as on the keycaps; the actions are English source texts, translated
    # where the table shows them
    (('Enter',), QT_TRANSLATE_NOOP('correction_popup', 'Paste the corrected text')),
    (('Shift', 'Enter'), QT_TRANSLATE_NOOP('correction_popup',
                                           'Confirm and replace the last paste')),
    ((('any', UP, DOWN),), QT_TRANSLATE_NOOP('correction_popup', 'Previous / next in the list')),
    (('Alt', ('any', UP, DOWN)), QT_TRANSLATE_NOOP('correction_popup',
                                                   'Previous / next from the text box')),
    (('Esc',), QT_TRANSLATE_NOOP('correction_popup', 'Close the window')),
    (HOTKEY, QT_TRANSLATE_NOOP('correction_popup', 'Open / close this window')),
)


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
        self.setToolTip(tr(TITLE_TOOLTIP))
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


class _ShortcutTable(QWidget):
    """Fomantic `ui very basic compact table` of keyboard shortcuts, two (keys, action) pairs
    per row, keys drawn as `ui basic label` keycaps joined by a light "+"."""

    def __init__(self, font, columns=2):
        super().__init__()
        self.setObjectName('shortcutTable')
        self._font = font
        self._columns = columns
        self._base_px = QFontInfo(font).pixelSize()
        self._grid = QGridLayout(self)
        self._grid.setContentsMargins(0, 0, 0, 0)
        self._grid.setHorizontalSpacing(0)
        self._grid.setVerticalSpacing(0)
        self._key_cells = {}      # shortcut index -> its keys cell
        self._icon_labels = []    # (label, phosphor name, logical px) to re-render per screen
        self._hotkey = ['Win', 'Q']
        for index, (keys, text) in enumerate(SHORTCUTS):
            row, pair = divmod(index, columns)
            cell = QWidget()
            self._key_cells[index] = cell
            QHBoxLayout(cell)
            self._fill_keys(index)
            label = QLabel(tr(text))
            label.setFont(font)
            label.setObjectName('shortcutAction')
            self._place(cell, row, pair * 2, first=pair == 0, last=False)
            self._place(label, row, pair * 2 + 1, first=False, last=pair == columns - 1)
        for pair in range(columns):
            self._grid.setColumnStretch(pair * 2 + 1, 1)

    def _place(self, widget, row, column, first, last):
        v, h = (theme.px(e, self._base_px) for e in CELL_PADDING_EM)
        # `very basic`: no padding outside the first and last column.
        widget.setContentsMargins(0 if first else h, v, 0 if last else h, v)
        self._grid.addWidget(widget, row, column, Qt.AlignVCenter)

    def _keycap(self):
        # The app theme's `key` role (semantic_qt stylesheet: Fomantic `ui basic label`, the
        # keycap font and padding, the button's darker bottom edge); rc.4 wave E replaced the
        # inline stylesheet each keycap carried.
        cap = QLabel()
        cap.setObjectName('keycap')
        cap.setProperty(ROLE, 'key')
        size = theme.px(KEYCAP_FONT_EM, self._base_px)
        v = theme.px(KEYCAP_PADDING_EM[0], size)
        cap.setAlignment(Qt.AlignCenter)
        # `line-height: 1`: the box is the font size plus the padding, not the font's (taller)
        # line spacing, which a QLabel would otherwise use. Same total height as before the
        # role (so the popup still fits a 150 % 1080p screen); the role's thicker bottom edge
        # takes one pixel of the text box, which the glyphs do not need (checked in a grab).
        cap.setFixedHeight(size + 2 * v + 2)
        return cap, size

    def _keys_for(self, index):
        keys = SHORTCUTS[index][0]
        return self._hotkey if keys is HOTKEY else keys

    def _fill_keys(self, index):
        layout = self._key_cells[index].layout()
        old = set()
        while layout.count():
            widget = layout.takeAt(0).widget()
            if widget is not None:
                old.add(widget)
                widget.setParent(None)   # gone from the cell now, not at deleteLater
                widget.deleteLater()
        self._icon_labels = [entry for entry in self._icon_labels if entry[0] not in old]
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(theme.px(0.25, self._base_px))
        for n, key in enumerate(self._keys_for(index)):
            if n:
                plus = QLabel('+')
                plus.setFont(self._font)
                plus.setProperty(ROLE, 'key-plus')      # LIGHT_TEXT, from the app theme
                layout.addWidget(plus)
            choices = key[1:] if isinstance(key, tuple) and key[0] == 'any' else (key,)
            for choice in choices:
                layout.addWidget(self._keycap_for(choice))
        layout.addStretch(1)

    def _keycap_for(self, key):
        cap, size = self._keycap()
        if isinstance(key, tuple):      # ('icon', name)
            cap.setProperty('key', key[1])
            self._icon_labels.append((cap, key[1], size))
            self._render_icon(cap, key[1], size)
        else:
            cap.setText(key)
            cap.setProperty('key', key)
        return cap

    def _render_icon(self, cap, name, size):
        ratio = self.devicePixelRatioF() if self.isVisible() else 1.0
        cap.setPixmap(phosphor_icon(name, theme.TEXT, size, ratio).pixmap(QSize(size, size)))

    def refresh_icons(self):
        for cap, name, size in self._icon_labels:
            self._render_icon(cap, name, size)

    def set_hotkey(self, keys):
        keys = list(keys)
        if keys != self._hotkey:
            self._hotkey = keys
            for index, (spec, _text) in enumerate(SHORTCUTS):
                if spec is HOTKEY:
                    self._fill_keys(index)

    def rows(self):
        """[(key names, action text)] as shown, for tests and tools."""
        out = []
        for index, (_keys, text) in enumerate(SHORTCUTS):
            caps = self._key_cells[index].findChildren(QLabel, 'keycap')
            out.append(([cap.property('key') for cap in caps], tr(text)))
        return out

    def paintEvent(self, event):
        # Row dividers: every row but the first has a 1px top border (table.css).
        painter = QPainter(self)
        painter.setPen(qcolor(TABLE_ROW_BORDER))
        for row in range(1, self._grid.rowCount()):
            y = self._grid.cellRect(row, 0).top()
            painter.drawLine(0, y, self.width(), y)
        painter.end()


class _TextEdit(QPlainTextEdit):
    """Enter submits, Shift+Enter submits as verified, Ctrl+Enter is the newline; Alt+Up /
    Alt+Down ask for the previous / next row (plain Up/Down still move the caret).

    Esc is left for the popup.
    """
    submitted = Signal()
    verified = Signal()
    row_step = Signal(int)      # -1: the row above (newer), +1: the row below (older)

    def keyPressEvent(self, event):
        if event.key() in (Qt.Key_Up, Qt.Key_Down) and event.modifiers() == Qt.AltModifier:
            self.row_step.emit(-1 if event.key() == Qt.Key_Up else 1)
            return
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

    def __init__(self, player=None):
        """`player`: an AudioPlayer (tests pass one with a fake output stream)."""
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
        # One font for every part of the popup: the list used the small default and was much
        # harder to read than the box below it (user, 2026-10-23). Every length below is in
        # em of this font.
        font = QFont()
        font.setPointSize(FONT_POINT_SIZE)
        self._font = font
        self._base_px = base = QFontInfo(font).pixelSize()
        title_v, title_h = (theme.px(e, base) for e in TITLE_PADDING_EM)
        self.setStyleSheet(
            f'#correctionPopup {{ background: {BODY_BACKGROUND};'
            f' border: {BORDER_PX}px solid {theme.PRIMARY}; }}'
            f'QLabel, QListWidget, QPlainTextEdit {{ color: {theme.TEXT};'
            f' background: {theme.PAGE_BACKGROUND}; }}'
            'QLabel { background: transparent; }'
            # The title strip: a Semantic UI primary block with the primary button's text.
            f'#correctionTitle {{ background: {theme.PRIMARY}; color: {theme.BUTTON_TEXT_INVERTED};'
            f' font-weight: bold; padding: 0px {title_h}px; }}')
        self.setFocusPolicy(Qt.StrongFocus)
        self.setFixedSize(self.popup_size())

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
        # wav -> unsubmitted text of that row, kept while other rows are looked at and across
        # a close (an edit is never lost; it is still never recorded until submitted).
        self._drafts = {}
        self._shown_wav = None      # the row whose text the box holds

        # The window's own layout holds the title strip and, below it, the body; it keeps
        # clear of the border the stylesheet draws, which the strip would paint over.
        outer = QVBoxLayout(self)
        outer.setContentsMargins(BORDER_PX, BORDER_PX, BORDER_PX, BORDER_PX)
        outer.setSpacing(0)
        title_font = QFont(font)
        title_font.setBold(True)
        self.title_strip = _TitleStrip(tr(TITLE_TEXT))
        self.title_strip.setFont(title_font)
        self.title_strip.setFixedHeight(QFontMetrics(title_font).lineSpacing() + 2 * title_v)
        self.title_strip.pressed.connect(self._begin_move)
        self.title_strip.dragged.connect(self._manual_move)
        self.title_strip.released.connect(self._end_manual_move)
        outer.addWidget(self.title_strip)
        body = QWidget()
        outer.addWidget(body, 1)

        layout = QVBoxLayout(body)
        self._body_layout = layout
        layout.setContentsMargins(*(theme.px(e, base) for e in BODY_MARGINS_EM))
        layout.setSpacing(theme.px(BODY_SPACING_EM, base))

        self.empty_label = QLabel(translate('correction_popup', 'no recent dictation'))
        self.empty_label.setAlignment(Qt.AlignCenter)
        # Hidden until open_popup finds nothing to list, so the size computed below is that
        # of the list view, which is the one that has to fit.
        self.empty_label.setVisible(False)
        layout.addWidget(self.empty_label)

        self.list = QListWidget()
        self.list.setFont(font)
        line = QFontMetrics(font).lineSpacing()
        self._icon_px = line
        self.list.setIconSize(QSize(line, line))
        # Every row is exactly _row_px tall (item size hint) and the list exactly VISIBLE_ROWS
        # of them plus its frame. The height used to be estimated as VISIBLE_ROWS * (line + 6)
        # + 6 while the delegate drew rows of its own height, so with more than ten entries a
        # sliver of the 11th row showed under the 10th (rc.2 screenshots, 2026-12-05).
        self._row_px = line + theme.px(ROW_EXTRA_EM, base)
        self.list.setUniformItemSizes(True)
        self.list.setSpacing(0)
        # Semantic's selectable row: the row under the pointer is highlighted (ui-design.md).
        self.list.setMouseTracking(True)
        self.list.setStyleSheet(
            f'QListWidget::item {{ height: {self._row_px}px; padding: 0px; border: none; }}'
            f'QListWidget::item:hover {{ background: {theme.ROW_HOVER}; color: {theme.ROW_HOVER_TEXT}; }}'
            f'QListWidget::item:selected {{ background: {theme.SELECTION_BACKGROUND}; color: {theme.TEXT}; }}')
        self.list.ensurePolished()   # the frame width comes from the stylesheet
        self._set_visible_rows(VISIBLE_ROWS)
        layout.addWidget(self.list)

        # What was last SUBMITTED for the selected entry, read-only, so a correction can be
        # checked after the fact (user, 2026-10-23). Not focusable: Tab still goes
        # list <-> edit box, and it can never be typed into by mistake.
        self.committed = QPlainTextEdit()
        self.committed.setReadOnly(True)
        self.committed.setFocusPolicy(Qt.NoFocus)
        self.committed.setFont(font)
        box_extra = theme.px(BOX_EXTRA_EM, base)
        self.committed.setFixedHeight(line * COMMITTED_LINES + box_extra)
        self.committed.setPlaceholderText(tr(NOT_COMMITTED))
        self.committed.setStyleSheet(
            f'QPlainTextEdit {{ background: {READONLY_BACKGROUND}; color: {READONLY_TEXT}; }}')
        layout.addWidget(self.committed)
        self._committed = {}

        self.edit = _TextEdit()
        self.edit.setFont(font)
        self.edit.setFixedHeight(line * EDIT_LINES + box_extra)
        # Tab must move focus to the list; the default would insert a tab character.
        self.edit.setTabChangesFocus(True)
        layout.addWidget(self.edit)

        # The recording: [play/pause] [waveform = scrubber] [0:03 / 0:12] [標註]. The play
        # button (inside the timeline) and the label button are NoFocus so Enter never
        # "presses" them by accident.
        self.player = player if player is not None else AudioPlayer(self)
        if self.player.parent() is None:
            self.player.setParent(self)
        self.timeline = AudioTimeline(QIcon(), QIcon())
        self.timeline.setFont(font)
        self.play_button = self.timeline.play_button
        self.play_button.setToolTip(translate('correction_popup',
                                              'Play / pause this recording'))
        self.verify_button = QPushButton(tr(VERIFY_TEXT))
        self.verify_button.setToolTip(translate('correction_popup',
                                                'Label only: no paste, the window stays open'))
        self.verify_button.setFocusPolicy(Qt.NoFocus)
        self.verify_button.setFont(font)
        # A Semantic button is 1em (its line-height) + 2 x .78571429em tall, the same as the
        # circular play button; Qt would size it from the font's taller line spacing.
        self.verify_button.setFixedHeight(self.timeline.diameter())
        recording = QHBoxLayout()
        recording.setSpacing(theme.px(0.5, base))
        recording.addWidget(self.timeline, 1)
        recording.addWidget(self.verify_button)
        layout.addLayout(recording)

        # What the keys do: a table instead of the one-line hint (rc.4).
        self.shortcuts = _ShortcutTable(font)
        layout.addWidget(self.shortcuts)
        self.empty_label.setFont(font)
        self._render_icons()

        self.list.currentRowChanged.connect(self._on_row_changed)
        self.list.itemActivated.connect(lambda _item: self.submit())
        self.edit.submitted.connect(self.submit)
        self.edit.verified.connect(lambda: self.submit(verified=True))
        self.verify_button.clicked.connect(self.label_only)
        self.timeline.playPauseRequested.connect(self.toggle_playback)
        self.timeline.seekRequested.connect(self.player.setPosition)
        self.player.positionChanged.connect(self.timeline.setPosition)
        self.player.durationChanged.connect(self.timeline.setDuration)
        self.player.stateChanged.connect(
            lambda state: self.timeline.setPlaying(state == AudioPlayer.PlayingState))
        self.player.errorOccurred.connect(self._on_player_error)
        # No keyboard shortcut plays: Ctrl+Space, the obvious one, toggles the input method
        # under fcitx and the Windows Chinese IMEs (user, 2026-12-05). The button plays.
        self.edit.row_step.connect(self._step_row)
        # Tab: text box -> list -> waveform (whose Left/Right seek) -> text box.
        QWidget.setTabOrder(self.edit, self.list)
        QWidget.setTabOrder(self.list, self.timeline.waveform)

        # The content's height follows the real font's metrics, which differ between the
        # offscreen test platform and the user's X / Windows fonts; never fix the window
        # smaller than its content needs, or the bottom rows are clipped.
        self._outer = outer
        self.setFixedSize(self.popup_size())

    # -- size and icons ----------------------------------------------------------

    def popup_size(self, max_height=None):
        """The fixed size: POPUP_WIDTH_EM x POPUP_HEIGHT_EM, but never less than the content,
        and (when max_height is given) no taller than that unless the content needs it."""
        base = self._base_px
        width, height = theme.px(POPUP_WIDTH_EM, base), theme.px(POPUP_HEIGHT_EM, base)
        outer = getattr(self, '_outer', None)
        if outer is not None:
            # A child's new fixed height reaches the layouts only on their next activation, and
            # the outer layout caches the body's minimum: invalidate both so it is current now.
            self._body_layout.invalidate()
            self._body_layout.parentWidget().updateGeometry()
            outer.invalidate()
            minimum = outer.minimumSize()
            width, height = max(width, minimum.width()), max(height, minimum.height())
            if max_height is not None:
                height = max(minimum.height(), min(height, max_height))
        return QSize(width, height)

    def _set_visible_rows(self, rows):
        """Show exactly `rows` history rows (plus the list's frame); more entries scroll."""
        self._visible_rows = rows
        self.list.setFixedHeight(rows * self._row_px + 2 * self.list.frameWidth())

    def visible_rows(self):
        return self._visible_rows

    def fit_to_screen(self, available):
        """Size the popup for a screen whose available geometry is `available` (QRect).

        All VISIBLE_ROWS rows when the whole popup fits; otherwise the history list gives up
        rows, down to MIN_VISIBLE_ROWS, so the text box, the timeline and the table are never
        clipped (ui-design.md: size windows against availableGeometry)."""
        self._set_visible_rows(VISIBLE_ROWS)
        excess = self.popup_size().height() - available.height()
        if excess > 0:
            rows = VISIBLE_ROWS - -(-excess // self._row_px)       # ceil
            self._set_visible_rows(max(MIN_VISIBLE_ROWS, rows))
        self.setFixedSize(self.popup_size(available.height()))

    def _render_icons(self):
        """(Re)render the Phosphor icons for the screen the popup is on (weight by physical
        size; ui-design.md)."""
        ratio = self.devicePixelRatioF()
        size = self.timeline.icon_px()
        self.timeline.setIcons(
            phosphor_icon('play', theme.BUTTON_TEXT_INVERTED, size, ratio),
            phosphor_icon('pause', theme.BUTTON_TEXT_INVERTED, size, ratio))
        self.verify_button.setIcon(phosphor_icon('check', theme.BUTTON_TEXT, size, ratio))
        self.verify_button.setIconSize(QSize(size, size))
        self.shortcuts.refresh_icons()

    def event(self, event):
        if event.type() == QEvent.DevicePixelRatioChange:
            self._render_icons()
        return super().event(event)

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
        self._render_icons()    # the screen (and so its pixel ratio) is known only now

    def hideEvent(self, event):
        # isVisible() is already False here, so the state computes as "not in use".
        super().hideEvent(event)
        self._note_keyboard_state()
        self.player.stop()      # a hidden popup never keeps talking
        if not self._empty:
            self._keep_draft()  # Esc / Win+Q close, but the edit comes back on the next open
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
        for widget in self._content_widgets():
            widget.setVisible(not self._empty)
        self.shortcuts.set_hotkey(popup_hotkey_keys())  # it may have changed in Settings

        self.list.blockSignals(True)
        self.list.clear()
        statuses = label_statuses(wav for wav, _ in self._entries)
        self._committed = committed_texts(wav for wav, _ in self._entries)
        for wav, text in self._entries:
            self._add_row(wav, display_text(text), statuses.get(wav))
        self.list.blockSignals(False)
        if not self._empty:
            self.list.setCurrentRow(0)  # newest; fires _on_row_changed to fill the box

        # Fit the screen it is about to appear on: where it was last put, else the pointer's.
        saved = load_position()
        self.fit_to_screen(available_geometry(saved if saved is not None else QCursor.pos()))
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
            for widget in self._content_widgets():
                widget.setVisible(True)

    def _content_widgets(self):
        """Everything but the empty-state message."""
        return (self.list, self.committed, self.edit, self.timeline, self.verify_button,
                self.shortcuts)

    def _on_row_changed(self, row):
        if 0 <= row < len(self._entries):
            # An edit in progress is never lost (user, 2026-12-05): it is kept as the old
            # row's draft and comes back when that row is selected again.
            self._keep_draft()
            wav, indexed = self._entries[row]
            self.edit.setPlainText(self._drafts.get(wav, display_text(indexed)))
            self._shown_wav = wav
            self.edit.moveCursor(QTextCursor.End)
            self._load_audio(row)
            self._show_committed(row)

    def _keep_draft(self):
        """Remember the text box as the draft of the row it belongs to, unless it holds nothing
        new: the transcript itself, what was last submitted for that row, or nothing at all."""
        wav = self._shown_wav
        if wav is None:
            return
        text = self.edit.toPlainText()
        original = next((display_text(t) for w, t in self._entries if w == wav), None)
        unchanged = {(original or '').strip(), (self._committed.get(wav) or '').strip(), ''}
        if text.strip() in unchanged:
            self._drafts.pop(wav, None)
        else:
            self._drafts[wav] = text

    def _step_row(self, step):
        """Alt+Up / Alt+Down in the text box: select the row above / below; the keyboard
        stays in the text box."""
        row = self.list.currentRow() + step
        if not self._empty and 0 <= row < self.list.count():
            self.list.setCurrentRow(row)
            self.edit.setFocus()

    def _load_audio(self, row):
        """Point the player at row's wav (stopping whatever played) and draw its waveform; a
        missing or unreadable file shows a message in the timeline instead."""
        path = os.path.join(recordings_dir(), self._entries[row][0])
        if not os.path.exists(path):
            self.player.clearSource()
            message = tr(MISSING_AUDIO)
        elif not self.player.setSource(path):
            message = tr(UNREADABLE_AUDIO)
        else:
            message = ''
        self.timeline.setPeaks(waveform_peaks(self.player.samples()))
        self.timeline.setMessage(message)

    def _on_player_error(self, error):
        print(f'correction popup: {error}')
        if self.player.source() is not None:    # loaded fine, so the output failed
            self.timeline.setMessage(tr(NO_AUDIO_OUTPUT))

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

    def toggle_playback(self):
        """Play / pause the selected recording (the timeline's button)."""
        if self._empty or not self.play_button.isEnabled():
            return
        if self.player.playbackState() == AudioPlayer.PlayingState:
            self.player.pause()
        else:
            self.player.play()

    # -- finishing -------------------------------------------------------------

    def label_only(self):
        """The 標註 (check) button: record a strong label for the selected row, but neither paste nor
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
        ratio = self.devicePixelRatioF() if self.isVisible() else 1.0
        item.setIcon(status_icon(action, self._icon_px, ratio))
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
