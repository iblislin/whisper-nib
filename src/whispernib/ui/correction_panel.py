# Copyright 2026 Iblis Lin <iblis@apache.org>
# SPDX-License-Identifier: Apache-2.0
"""
The correction view (rc.5 item 5), extracted from the floating popup so the same widget also
sits in the main window: the recent dictations, what was recognised for the selected one, with
a diff against the text box below it (#106), a text box that keeps a draft per row, the recording's waveform and the key table.

`CorrectionSource` is the interface the panel reads and writes through (rows, labels, audio,
persisting a submission); `CorrectionState` is its dictation implementation, and the only code
here that writes the two files below. `CorrectionState` is the one history / label / draft
state both views render and write to (live sync: a label set in one view is in the other at
once, an edit typed in one shows in the other, a new dictation lands in both). `CorrectionPanel` is the widget; the popup
(ui/correction_popup.py) adds the window, its position and size and its hotkey, and pastes
what the panel submits.

Two files are written, and the split matters:
- corrections.jsonl  -- the user changed the text: a real label (action "edit"). The
  review tools (bin/whisper-review, bin/whisper-review-web) treat ANY row carrying a
  `wav` as already reviewed, so only rows we are sure about may go there.
- corrections-weak.jsonl -- the user pressed Enter without changing anything. That is
  weak evidence the draft was right (they may simply not have read it), so it must not
  stand in for a reviewed label.

A record's right-click menu (#186) adds three things a submission cannot say:
- 「這段沒有說話」 ("No speech in this segment"): a corrections.jsonl row with action "silence"
  and an empty `corrected`, the deliberate way to say the right text is nothing (an emptied box
  is still a cancel). Training uses it as a silence example. Undoing it brings back the
  record's previous strong label (copied as a new row), else appends a "clear" row, which
  reads as "no strong label" (the weak file shows through again).
- 「不要用於訓練」 / 「用於訓練」: the record's name in training-exclusions.jsonl
  (whispernib.training_exclusion, the one module every label path asks); nothing else is
  rewritten, so un-excluding restores every label the record had. An excluded record is
  never given a new label here and is shown with the exclude icon.
- 「刪除這筆的聲音與文字」: after a confirmation, whispernib.record_delete removes its
  audio and every stored copy of its text. Not undoable.

A continuous recording of several segments was pasted in one piece, so where the panel pastes, Enter
and Shift+Enter send all of it (#321, `_submit_session`): each segment's text as its box would show
it, joined as the paste was. The segments that were edited get their labels then; one that nobody
touched is never called right. 「只貼這一段」 in the menu sends the one segment.

Shift+Enter without a change, in a dictation or in all of such a recording, only labels the selected
one and sends nothing (#519).
"""
import errno
import functools
import json
import logging
import os
import threading
import time
import weakref
from collections import namedtuple
from datetime import datetime, timezone
from difflib import SequenceMatcher
from operator import itemgetter

import numpy as np
from PySide6.QtCore import QEvent, QObject, QRectF, QSignalBlocker, Qt, QTimer, Signal
from PySide6.QtCore import QPoint, QSize
from PySide6.QtGui import (
    QClipboard, QContextMenuEvent, QFont, QFontInfo, QFontMetrics, QIcon, QPainter, QPixmap, QTextCursor,
)
from PySide6.QtSvg import QSvgRenderer
from PySide6.QtWidgets import (
    QAbstractItemView, QApplication, QGridLayout, QHBoxLayout, QLabel, QListWidget, QListWidgetItem,
    QPlainTextEdit, QSizePolicy, QStyle, QStyledItemDelegate, QStyleOptionViewItem, QVBoxLayout, QWidget,
)
from shiboken6 import isValid

from whispernib.ui.widgets.buttons import Button
from whispernib import app_paths
from whispernib import audio_clip
from whispernib import (
    error_log, late_transcription, line_files, pace_watch, record_delete, simulate, training_exclusion, unfinished,
)
from whispernib.audio_player import AudioPlayer
from whispernib.candidate_files import DICTIONARY
from whispernib.continuous_session import stitch
from whispernib.i18n import QT_TRANSLATE_NOOP, translate
from whispernib.lock_rests import beside_a_window, with_rests
from whispernib import text_diff
from whispernib.ui.widgets.clipboard_calls import clipboard_key
from whispernib.ui.widgets.detach import detach
from whispernib.ui.widgets.colour import qcolor
from whispernib.ui.widgets.diff_highlight import DiffPlainTextEdit
from whispernib.ui.widgets.fonts import base_font
from whispernib.ui.widgets.leaving_rows import LeavingRows
from whispernib.ui.widgets.loader import Loader
from whispernib.ui.widgets.message import Message
from whispernib.ui.widgets.row_glow import RowGlow
from whispernib.ui.widgets.waveform import AudioTimeline
from whispernib.ui.widgets.worker_relay import WorkerRelay
from whispernib.ui import history_files, motion, theme, waiting_note
from whispernib.ui.waiting_note import WaitingNote

log = logging.getLogger('correction_panel')

BODY_SPACING_EM = 0.3

RECORDINGS_DIR_ENV = 'WHISPER_RECORDINGS_DIR'   # app_paths.RECORDINGS_ENV; tests set it
# How many recent dictations the list holds by default (user, 2026-10-23: 10 → 100); since rc.5
# item 25 the setting correction_popup.history_length decides, this is its default and the
# fallback. The list shows VISIBLE_ROWS at a time and scrolls, so the window does not grow with it.
MAX_ENTRIES = 100
VISIBLE_ROWS = 10
QWIDGETSIZE_MAX = 16777215      # Qt's "no maximum" for a widget's height
ROW_EXTRA_EM = 0.3
BOX_EXTRA_EM = 0.7
COMMITTED_LINES = 2
EDIT_LINES = 3
# The two boxes share one minimum, the mean of the two above, and their size hint is that
# minimum: they can then be equal at every size, and the popup's default height still fits them (#96).
BOX_MIN_LINES = (COMMITTED_LINES + EDIT_LINES) / 2

# Colours and lengths are theme tokens (sources in ui/tokens.py, docs/ui-theme.md):
# the body behind the white boxes (BODY_BACKGROUND, `.ui.table thead th`), the read-only "last
# submitted" box (READONLY_*, `.ui.secondary.segment`), the shortcut table's row divider
# (TABLE_ROW_BORDER) and cell padding (CELL_PADDING_EM, `.ui.compact.table td`; `very basic`
# drops the outer left/right padding), the keycaps (KEYCAP_*, `.ui.small.basic.label`; small,
# because the default label made the table too tall for a 720 px high screen) and the light
# "+" between them (LIGHT_TEXT).
from whispernib.ui.theme import (  # noqa: E402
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
# A recording without a text (#296): its row in the list, and why its button waits (waiting_note.py)
NO_TEXT_YET = QT_TRANSLATE_NOOP('correction_popup', 'not transcribed yet')
NOT_TRANSCRIBED = QT_TRANSLATE_NOOP('correction_popup', 'could not be transcribed')
ANOTHER_RUNS = QT_TRANSLATE_NOOP('correction_popup', 'Another recording is being transcribed.')
NOT_SAVED_TIP = QT_TRANSLATE_NOOP(
    'correction_popup', 'This label could not be saved. Your text is still here: label it again.')
SAVING_TIP = QT_TRANSLATE_NOOP('correction_popup', 'This label is being saved.')
# The list while it is read, and when it could not be (#373)
READING = QT_TRANSLATE_NOOP('correction_popup', 'Loading')
NOT_READ = QT_TRANSLATE_NOOP('correction_popup', 'The list could not be read.')
READ_AGAIN = QT_TRANSLATE_NOOP('correction_popup', 'Try again')
VERIFY_TEXT = QT_TRANSLATE_NOOP('correction_popup', 'Label')
# The right-click menu of a record (#186)
MENU_NO_SPEECH = QT_TRANSLATE_NOOP('correction_popup', 'No speech in this segment')
MENU_UNDO_NO_SPEECH = QT_TRANSLATE_NOOP('correction_popup', 'Undo "No speech in this segment"')
MENU_EXCLUDE = QT_TRANSLATE_NOOP('correction_popup', 'Exclude from training')
MENU_INCLUDE = QT_TRANSLATE_NOOP('correction_popup', 'Use for training')
MENU_DELETE = QT_TRANSLATE_NOOP('correction_popup', 'Delete the audio and text of this record')
DELETE_TITLE = QT_TRANSLATE_NOOP('correction_popup', 'Delete this record')
DELETE_TEXT = QT_TRANSLATE_NOOP(
    'correction_popup',
    "This record's audio and every copy of its text that WhisperNib keeps (the history, the "
    'corrections and labels, the review and evaluation files) are deleted from this computer.'
    '\n\nThis cannot be undone.')
DELETE_YES = QT_TRANSLATE_NOOP('correction_popup', 'Delete')
DELETE_NO = QT_TRANSLATE_NOOP('correction_popup', 'Cancel')
# The list of candidates (#242): how a candidate sounds like the selected word, or
# that the user made this very replacement before
CANDIDATE_SOUNDS = {
    'homophone': QT_TRANSLATE_NOOP('correction_popup', 'same sound'),
    'tw-near': QT_TRANSLATE_NOOP('correction_popup', 'near sound'),
    'fused': QT_TRANSLATE_NOOP('correction_popup', 'run together'),
    'close': QT_TRANSLATE_NOOP('correction_popup', 'near sound'),
    'taught': QT_TRANSLATE_NOOP('correction_popup', 'my word'),       # as the tab "My words"
}
CANDIDATE_LEARNED = QT_TRANSLATE_NOOP('correction_popup', 'corrected before')
# A Zhuyin input method takes the plain digits as symbols (measured with Microsoft Bopomofo: 1 begins
# a syllable and replaces the selection), and they must stay typable, since many syllables begin
# with one; Alt and a digit, Enter and the mouse pick with it. So the Alt keys come first where such
# an input method may be on (candidate_keys).
CANDIDATE_KEYS = QT_TRANSLATE_NOOP('correction_popup', '1-9 or Alt+1-9')
CANDIDATE_KEYS_ZHUYIN = QT_TRANSLATE_NOOP('correction_popup', 'Alt+1-9; 1-9 when not in Zhuyin')
# and while the list has the row apart, a close sound (#406) or a word of the user (#440)
CANDIDATE_KEYS_CLOSE = QT_TRANSLATE_NOOP('correction_popup', '0-9 or Alt+0-9')
CANDIDATE_KEYS_CLOSE_ZHUYIN = QT_TRANSLATE_NOOP('correction_popup', 'Alt+0-9; 0-9 when not in Zhuyin')
PAGE_KEYS = {Qt.Key_PageUp: -1, Qt.Key_Left: -1, Qt.Key_PageDown: 1, Qt.Key_Right: 1}
CANDIDATES_LOADING = QT_TRANSLATE_NOOP('correction_popup', 'Loading the pronunciation dictionary')
# The dictionary comes with the program. It is asked for again after a minute (CandidateEngine.RETRY_S). In an
# installed program a missing or damaged one is downloaded on the 修正 page, after a click (#534); from source it is
# downloaded by itself.
CANDIDATES_NO_FILE = QT_TRANSLATE_NOOP(
    'correction_popup', 'The list cannot open. See the Correction page.')
CANDIDATES_LATER = QT_TRANSLATE_NOOP(
    'correction_popup', 'The list cannot open. Try again in one minute.')
CANDIDATES_NO_DOWNLOAD = QT_TRANSLATE_NOOP(
    'correction_popup', 'The dictionary cannot be downloaded. Check the network. Try again in one minute.')
CANDIDATES_FAILED = QT_TRANSLATE_NOOP(
    'correction_popup', 'The dictionary cannot be read. Install WhisperNib again.')
CANDIDATES_NONE = QT_TRANSLATE_NOOP('correction_popup', 'No suggestions; just type')
# A segment of a continuous recording (#321): the menu entry and the label button's tooltip
MENU_ONLY_THIS = QT_TRANSLATE_NOOP('correction_popup', 'Paste this segment only')
VERIFY_TIP = QT_TRANSLATE_NOOP('correction_popup', 'Label only: no paste, the window stays open')
VERIFY_SEGMENT_TIP = QT_TRANSLATE_NOOP(
    'correction_popup', 'Label this segment only: no paste, the window stays open')
# (action, Phosphor icon) of each menu entry; the text depends on the record's state
MENU_ICONS = {
    'only_this': 'copy',
    'no_speech': 'microphone-slash', 'undo_no_speech': 'arrow-counter-clockwise',
    'exclude': 'x-circle', 'include': 'arrow-counter-clockwise', 'delete': 'trash',
}


def tr(text):
    """One of this module's source texts in the interface language."""
    return translate('correction_popup', text)
# The waveform is drawn from this many peak levels, resampled to its bar count.
PEAK_COUNT = 400
# On a screen too short for the whole popup, the history list gives up rows (down to this
# many) rather than the window clipping its bottom rows.
MIN_VISIBLE_ROWS = 3
# The application-wide base size (ui/theme.py, which took it from this popup); named here
# as well because the list's row height and the box heights are computed from it.
FONT_POINT_SIZE = theme.BASE_FONT_PT
# index.tsv grows without bound, so it is read backwards from its end in chunks of this size
# until the list is full (read_recent); it is never read whole.
READ_CHUNK_BYTES = 64 * 1024
# The most elided row texts the delegate keeps (one per row, width and font).
ELIDE_CACHE_ROWS = 2000
# So many dictations may have come since the list was filled for it to be moved on (#516); more: compared as a whole.
FEW_ENTRIES = 50
# A second submit inside this window (a held-down Enter, a double tap) is an echo, not a new
# request. It is NOT what makes one Enter on the list submit once: that is the list's event
# filter (CorrectionPanel.eventFilter, #187), because the window is measured from the START of
# the first submit, and a first submit that took longer than this (a slow label write) let the
# echo through.
SUBMIT_DEBOUNCE_S = 0.4
# #373: how long another writer of the label files, or a deletion, waits for the labels that are being
# written, and from how long on a save is worth a line in the log (only times, never a text).
LABEL_WAIT_S = 5.0
SLOW_SAVE_MS = 50
SAVING_SHOWN_AFTER_MS = 200     # the grey icon of a label that is being written
# #373: a page that is opened waits this long for its list, which is read on a worker. Nearly always it is there
# by then, with the first picture of the page, and nothing flashes. A list that takes longer gets a loader.
READ_WAIT_S = 0.1
LOADER_AFTER_MS = 300
# A source hands the panel raw audio at this rate (16-bit mono), the engines' input format.
PCM_RATE = 16000
# What the owner needs to know about a submission beyond the text: `verified` is
# Shift+Enter, `row` the selected row, `original` the selected entry's text as listed.
# A whole continuous recording (#321) has a `session_id`; `row` is then the row of its newest
# segment, `original` the text as it was pasted, spaces included, `segments` how many there are and
# `missing` whether a part of it is known not to be among them. `wav`: the file name of the entry in
# `row`, by which its window is known (#289, entry_windows.py); `unrelated`: the window that the popup was
# opened for was not chosen for this entry (only the popup says so). `on_top`: whether no newer text had been
# pasted when the user pressed the key, for a correction that waits for its turn (main.paste_correction; None: not
# noted, so it is asked when it is pasted).
Submission = namedtuple('Submission', 'verified row original session_id segments missing wav unrelated on_top',
                        defaults=(None, 1, False, None, False, None))


def panel_font():
    """The font every part of the correction view is drawn in, whichever window hosts it
    (rc.6 item 2): the theme's base size, with the family and size set explicitly so that a
    class font the platform gives list views (Windows does) cannot win on one host only."""
    font = base_font()
    font.setPointSizeF(FONT_POINT_SIZE)
    return font


def recordings_dir():
    """Resolved on every call, not at import, so a test can point it at a temp dir:
    $WHISPER_RECORDINGS_DIR > misc.recordings_dir > the default (app_paths)."""
    from whispernib import app_paths
    return app_paths.recordings_dir()


def history_length():
    """correction_popup.history_length (rc.5 item 25), read on every call so a change applies
    to the next reload; the default when the configuration is not loaded or the value is not a
    usable count (tests, tools, a hand-edited file)."""
    try:
        from whispernib.utils import ConfigManager
        value = ConfigManager.get_config_value('correction_popup', 'history_length')
    except Exception:       # no ConfigManager (tests, tools)
        return MAX_ENTRIES
    if isinstance(value, int) and not isinstance(value, bool) and value > 0:
        return value
    return MAX_ENTRIES


def _lines_backwards(path):
    """The lines of a file as bytes, last first, reading it from its end one chunk at a time
    so only as much as is asked for is read. A line is split on b'\\n' BEFORE decoding, so a
    multi-byte character is never cut at a chunk edge."""
    with open(path, 'rb') as f:
        position = f.seek(0, os.SEEK_END)
        pending = b''
        while position > 0:
            step = min(READ_CHUNK_BYTES, position)
            position -= step
            f.seek(position)
            pending = f.read(step) + pending
            lines = pending.split(b'\n')
            pending = lines[0]          # may continue in the chunk before
            yield from reversed(lines[1:])
        yield pending


def _entry_of(raw):
    """(wav, text) of a line of index.tsv, or None: it does not parse, or holds no words."""
    # Rows written on Windows before the writer forced '\n' end in '\r\n'.
    parts = raw.decode('utf-8', errors='replace').rstrip('\r').split('\t', 2)
    if len(parts) < 3 or not audio_clip.is_clip_name(parts[0]) or not parts[2].strip():
        return None
    return parts[0], parts[2]


def read_recent(limit=None, also=(), strict=False):
    """
    Return up to `limit` (wav, text) pairs from index.tsv, newest first; `limit` defaults to
    the history_length setting.

    index.tsv is read from its end, chunk by chunk, until `limit` entries parsed -- no fixed
    byte window (rc.5 item 25). Lines that do not parse (a truncated tail, a blank dictation)
    are skipped rather than shown: an empty row would be a useless thing to offer for
    correction, and it does not count towards the limit.

    `also`: names of recordings that are returned as well when they are older than that (#296).
    A file that cannot be read gives no entries; with `strict` it raises, unless there is none yet.
    """
    if limit is None:
        limit = history_length()
    path = os.path.join(recordings_dir(), 'index.tsv')
    entries = []
    also = set(also)
    try:
        for raw in with_rests(_lines_backwards(path)):
            entry = _entry_of(raw)
            if entry is None:
                continue
            if len(entries) < limit or entry[0] in also:
                entries.append(entry)
                also.discard(entry[0])
            if len(entries) >= limit and not also:
                break
    except FileNotFoundError:
        return []
    except OSError:
        if strict:
            raise
        return []
    return entries


# -- continuous sessions (rc.5 item 26) ---------------------------------------------------------
# recordings/sessions.tsv, written by the continuous recorder next to index.tsv:
# '<wav>\t<session id>\t<segment number, from 1>\t<context sent to the model>'. A wav that is not
# in it is a single take, and so is every wav when the file is missing or unreadable: a reader
# never fails on it.
SESSIONS_FILE = 'sessions.tsv'
SessionInfo = namedtuple('SessionInfo', 'session_id number context')
# read_sessions stops reading backwards once this many lines in a row are older than the oldest
# wav asked about (the file is in recording order, give or take the seconds a transcription takes).
SESSIONS_LOOKBACK_LINES = 50


def _session_of(raw):
    """(wav, SessionInfo) of a line of sessions.tsv, or None for one that does not parse."""
    parts = raw.decode('utf-8', errors='replace').rstrip('\r').split('\t', 3)
    if len(parts) < 3:
        return None
    wav, session_id, number = parts[:3]
    if not audio_clip.is_clip_name(wav) or not session_id or not number.isdigit() or int(number) < 1:
        return None
    return wav, SessionInfo(session_id, int(number), parts[3] if len(parts) > 3 else '')


def read_sessions(wavs):
    """wav -> SessionInfo for those of `wavs` the sidecar names; the rest are single takes.

    Read from the end of the file like index.tsv, newest line first (so a wav named twice takes
    its latest line). A line that does not parse -- too few fields, no session id, a segment
    number that is not a positive integer -- is skipped; a missing or unreadable file is {}.
    """
    wanted = set(wavs)
    found = {}
    if not wanted:
        return found
    oldest = min(wanted)
    older = 0
    try:
        for raw in with_rests(_lines_backwards(os.path.join(recordings_dir(), SESSIONS_FILE))):
            line = _session_of(raw)
            if line is None:
                continue
            wav, info = line
            if wav in wanted and wav not in found:
                found[wav] = info
            if wav < oldest:
                older += 1
                if older >= SESSIONS_LOOKBACK_LINES:
                    break
    except OSError:
        return {}
    return found


SessionText = namedtuple('SessionText', 'session_id segments missing')


def read_session(session_id):
    """The whole continuous session `session_id` as a SessionText, whatever the list's limit is
    (#321): `segments` is [(wav, indexed text)] in the order they were spoken, without the blank
    ones, which were not pasted either. `missing`: a segment's number or its text is not there (it was
    deleted, failed, or is not written yet)."""
    numbers, texts = {}, {}

    def lines(name, oldest):
        """The rows of a file from its end, until they are older than `oldest` (see
        SESSIONS_LOOKBACK_LINES)."""
        older = 0
        for raw in _lines_backwards(os.path.join(recordings_dir(), name)):
            parts = raw.decode('utf-8', errors='replace').rstrip('\r').split('\t', 3)
            if len(parts) < 3 or not audio_clip.is_clip_name(parts[0]):
                continue
            yield parts
            older += parts[0] < oldest
            if older >= SESSIONS_LOOKBACK_LINES:
                return

    try:
        for wav, sid, number, *_context in lines(SESSIONS_FILE, session_id):
            if sid == session_id and number.isdigit() and int(number) >= 1:
                numbers.setdefault(wav, int(number))
        if numbers:
            for wav, _seconds, *text in lines('index.tsv', min(numbers)):
                if wav in numbers:
                    texts.setdefault(wav, '\t'.join(text))
                    if len(texts) == len(numbers):
                        break
    except OSError:
        return SessionText(session_id, [], True)
    spoken = sorted(numbers, key=numbers.get)
    return SessionText(
        session_id, [(wav, texts[wav]) for wav in spoken if texts.get(wav, '').strip()],
        len(texts) < len(numbers) or sorted(numbers.values()) != list(range(1, len(numbers) + 1)))


def session_layout(entries, sessions):
    """The list's rows for `entries` (newest first): [('entry', index, grouped)] with a
    [('header', session id, count)] in front of the top row of every run of neighbouring
    entries of one session. A run of one counts too (#125): a continuous session the VAD never
    split is still a session, so its single row is labelled. `grouped` says the entry's row
    carries the session's line. An entry whose wav is not in `sessions` (a single take, a
    toggle, hold or auto-stop take) is a plain, unmarked row."""
    rows = []
    start = 0
    while start < len(entries):
        info = sessions.get(entries[start][0])
        stop = start + 1
        if info is not None:
            while stop < len(entries):
                nxt = sessions.get(entries[stop][0])
                if nxt is None or nxt.session_id != info.session_id:
                    break
                stop += 1
        grouped = info is not None
        if grouped:
            rows.append(('header', info.session_id, stop - start))
        rows += [('entry', index, grouped) for index in range(start, stop)]
        start = stop
    return rows


def filtered_layout(layout, unlabelled, listed):
    """`layout` (session_layout's rows) with only the entries `listed(index)` is true for (#322).
    A continuous session with an entry that `unlabelled(index)` is true for keeps all its rows
    (#344), also those of another run of it. A session's header counts what is left of its rows,
    and goes with the last one."""
    whole = {row[1] for position, row in enumerate(layout) if row[0] == 'header'
             and any(unlabelled(member[1])
                     for member in layout[position + 1:position + 1 + row[2]])}
    rows = []
    position = 0
    while position < len(layout):
        row = layout[position]
        if row[0] == 'header':
            members = layout[position + 1:position + 1 + row[2]]
            kept = [member for member in members if row[1] in whole or listed(member[1])]
            if kept:
                rows.append(('header', row[1], len(kept)))
                rows += kept
            position += 1 + row[2]
        else:
            if listed(row[1]):
                rows.append(row)
            position += 1
    return rows


def next_listed(order, gone, listed, sessions):
    """Which entry is next when `gone` leaves the list: of `order` (the keys as listed before,
    newest first) the nearest newer one that is in `listed`, the one above, else the nearest older
    one; None when `gone` was not listed or nothing is left (#322, #327).

    Upwards, because new dictations come in there, and a recording is heard in the order in which it
    was said (maintainer, 2026-12-25, #392). For the same reason a continuous recording that is
    entered from above begins at its bottom, its first sentence. `sessions`: {key: session id}."""
    if gone not in order:
        return None
    at = order.index(gone)
    for key in reversed(order[:at]):
        if key in listed:
            return key
    older = order[at + 1:]
    start = next((i for i, key in enumerate(older) if key in listed), None)
    if start is None:
        return None
    found, session = older[start], sessions.get(older[start])
    if session is not None and session != sessions.get(gone):
        for key in older[start:]:
            if sessions.get(key) != session:
                break
            if key in listed:
                found = key
    return found


def session_header(session_id, count):
    """「連續錄音 HH:MM · N 段」: the header of a session's rows; the time is the session's
    start, taken from its id (the shape of a wav name, 'YYYYMMDD-HHMMSS-mmm'). One segment
    has its own source text, 'segment' in the singular (#125); lupdate needs both literals."""
    stamp = session_id[9:13]
    clock = f'{stamp[:2]}:{stamp[2:]}' if stamp.isdigit() and len(stamp) == 4 else '--:--'
    if count == 1:
        text = translate('correction_popup', 'Continuous {time} · 1 segment')
    else:
        text = translate('correction_popup', 'Continuous {time} · {count} segments')
    return text.format(time=clock, count=count)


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
    # #186: 「這段沒有說話」, a correction whose right text is nothing (blue like an edit)
    'silence': ('microphone-slash', theme.BLUE),
    # #296: a recording without a text yet; no label, and never written to a file
    'waiting': ('clock', theme.GREY),
    # #373: its label could not be written; no label either, and never written to a file
    'unsaved': ('warning-circle', theme.RED),
    # its label is being written: only shown (`shown_status`); it counts as labelled already
    'saving': ('dots-three-circle', theme.GREY),
}
WAITING_STATUS = 'waiting'
UNSAVED_STATUS = 'unsaved'
SAVING_STATUS = 'saving'
STATUS_TIPS = {UNSAVED_STATUS: NOT_SAVED_TIP, SAVING_STATUS: SAVING_TIP}
# The corrections.jsonl actions of the right-click menu (#186). SILENCE is a strong label with an
# empty text; CLEAR undoes one when the record had no earlier strong label: it reads as "no
# strong label", so the weak file shows through again.
SILENCE_ACTION = 'silence'
CLEAR_ACTION = 'clear'
EXCLUDE_ACTION = 'exclude'
# What counts as labelled for 「只看還沒標註的」 (#322): corrected, verified, marked as without speech,
# or kept out of training. Weak evidence ('weak') is no label.
GIVEN_LABELS = ('edit', 'accept', SILENCE_ACTION, EXCLUDE_ACTION)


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


def _label_of(line):
    """The label row in a line (str or bytes) of the corrections, or None."""
    try:
        # #354: a line that was cut off, also inside a character, is skipped
        row = json.loads(line if isinstance(line, str) else line.decode('utf-8', errors='replace'))
    except (json.JSONDecodeError, RecursionError):
        return None
    return row if isinstance(row, dict) and row.get('action') and isinstance(row.get('wav'), str) else None


def _last_row_by_wav(path, wavs):
    """The LAST row (with an action) per wav in a jsonl file, for the wavs asked about (every
    wav when `wavs` is None)."""
    found = {}
    one = next(iter(wavs)) if wavs is not None and len(wavs) == 1 else ''
    try:
        with line_files.reading(), open(path, encoding='utf-8', errors='replace') as f:
            for line in with_rests(f):
                if one not in line:   # not even parsed: a worker asks for one record after a mark (#373)
                    continue
                row = _label_of(line)
                if row is not None and (wavs is None or row['wav'] in wavs):
                    found[row['wav']] = row
    except OSError:
        pass
    return found


def _last_rows(wavs=None, directory=None):
    """wav -> last label row. corrections.jsonl wins; the weak file only fills gaps. `wavs`
    None means every labelled wav in the recordings (the label statistics, #105)."""
    if wavs is not None:
        wavs = set(wavs)
    directory = directory or recordings_dir()
    rows = _last_row_by_wav(os.path.join(directory, 'corrections-weak.jsonl'), wavs)
    for wav, row in _last_row_by_wav(os.path.join(directory, 'corrections.jsonl'), wavs).items():
        if row['action'] != CLEAR_ACTION:   # a clear row lets the weak one show through (#186)
            rows[wav] = row
    return rows


def label_statuses(wavs=None, rows=None, excluded=None):
    """wav -> action. Read fresh on every call, so a new label shows. For the list, `wavs` is the
    listed wavs; None reads every labelled clip (#105: the statistics count all of them).
    A record excluded from training (#186) reads 'exclude' whatever its label, so nothing that
    counts labels counts it. `rows` (_last_rows(wavs)) and `excluded` (the excluded wavs): where the
    caller has read them already."""
    rows = _last_rows(wavs) if rows is None else rows
    if excluded is None:
        excluded = training_exclusion.excluded_wavs(recordings_dir())
    statuses = {wav: row['action'] for wav, row in rows.items()}
    for wav in excluded:
        if wavs is None or wav in wavs:
            statuses[wav] = EXCLUDE_ACTION
    return statuses


def label_marks():
    """What tells the files behind label_statuses() from what they will be after the next label; None when one
    of them was written a moment ago."""
    marks = [history_files.file_mark(os.path.join(recordings_dir(), name))
             for name in (history_files.LABELS, history_files.WEAK, history_files.EXCLUSIONS)]
    return None if None in marks else marks


def committed_texts(wavs, rows=None):
    """wav -> the text last submitted for it (an exclude has none). Shown read-only so the
    user can look back at what was actually sent (user, 2026-10-23). `rows` as label_statuses'."""
    rows = _last_rows(wavs) if rows is None else rows
    return {wav: row.get('corrected') for wav, row in rows.items()
            if row['action'] != 'exclude' and row.get('corrected')}


def row_label(wav, text):
    """'HH:MM  first chars' for the list; the time comes from the wav name. The label
    status is the item's icon (see STATUS_TEXT), not part of this text."""
    # 20261023-101512-123.wav -> HHMM at [9:13]
    stamp = wav[9:13]
    clock = f'{stamp[:2]}:{stamp[2:]}' if stamp.isdigit() and len(stamp) == 4 else '--:--'
    return f'{clock}  {text}'


def utc_ts():
    return datetime.now(timezone.utc).isoformat(timespec='seconds')


def append_jsonl(filename, row, directory=None):
    """Open-append-close per row, so a crash never leaves a half-written buffer behind."""
    append_rows(filename, [row], directory)


def append_rows(filename, rows, directory=None):
    """append_jsonl for several rows in one write (the labels of a whole session, #321)."""
    directory = directory or recordings_dir()
    os.makedirs(directory, exist_ok=True)
    # #186: a record being deleted rewrites these files under this lock
    with record_delete.WRITE_LOCK:
        line_files.append(os.path.join(directory, filename),
                          ''.join(json.dumps(row, ensure_ascii=False) + '\n' for row in rows))


def protect_labeled_wav(wav, directory=None):
    """Hard-link a labelled wav into <recordings>/labeled/, out of retention's reach.

    Same logic as bin/whisper-review: the save_recordings cap prunes only top-level
    wavs, and it once deleted 17 labelled clips (2026-10-01). A hard link costs no
    space and survives the original being pruned.
    """
    directory = directory or recordings_dir()
    src = os.path.join(directory, wav)
    dst_dir = os.path.join(directory, 'labeled')
    dst = os.path.join(dst_dir, wav)
    if os.path.exists(dst) or not os.path.exists(src):
        return
    os.makedirs(dst_dir, mode=0o700, exist_ok=True)
    os.link(src, dst)


class ClipFile(namedtuple('ClipFile', 'places')):
    """A clip on the disk: the first of the paths `places` that exists."""

    def path(self):
        return next((path for path in self.places if os.path.exists(path)), None)


def clip_file(wav):
    """Where `wav` can be played from: <recordings>/<wav>, else <recordings>/labeled/<wav>
    (protect_labeled_wav's link, which outlives the top-level file)."""
    directory = recordings_dir()
    return ClipFile((os.path.join(directory, wav), os.path.join(directory, 'labeled', wav)))


def audio_path(wav):
    """The path of clip_file(wav) now; None when there is none."""
    return clip_file(wav).path()


# A label is a file and a row of it. The record_* functions write one at once; the views hand theirs to a
# worker (CorrectionState.record, write_labels).

def edit_label(wav, draft, corrected, choices=None):
    """The label of a changed text. `choices` (#242):
    the candidates picked in the popup on the way, each a dict with `kind` 'candidate', the span
    (`start`, `end` in the text it was picked in, `old`, `new`), its `rank` among the `shown` ones,
    how it sounds (`sound`), the length change (`change`), whether the user had made the same
    replacement before (`learned`) and what made and ordered the list (`source`). Only written when
    there are some, so every reader of the file sees the rows it always saw."""
    row = {
        'wav': wav, 'draft': draft, 'corrected': corrected,
        'action': 'edit', 'source': 'inline', 'ts': utc_ts(),
    }
    if choices:
        row['choices'] = list(choices)
    return 'corrections.jsonl', row


def verified_label(wav, draft):
    return 'corrections.jsonl', {
        'wav': wav, 'draft': draft, 'corrected': draft,
        'action': 'accept', 'source': 'inline-verified', 'ts': utc_ts(),
    }


def weak_label(wav, draft):
    return 'corrections-weak.jsonl', {
        'wav': wav, 'draft': draft, 'corrected': draft,
        'action': 'weak', 'source': 'inline-unchanged', 'ts': utc_ts(),
    }


def record_edit(wav, draft, corrected, choices=None):
    """A changed text is a real label: protect the audio first, then record it."""
    protect_labeled_wav(wav)
    append_jsonl(*edit_label(wav, draft, corrected, choices))


def record_verified(wav, draft):
    """The user explicitly confirmed an unchanged text: a real label, unlike Enter.

    Plain Enter on unchanged text may only mean "paste it again", so it stays weak; the
    verify action exists because a transcript that was already right deserves a label
    too (user, 2026-10-23).
    """
    protect_labeled_wav(wav)
    append_jsonl(*verified_label(wav, draft))


def record_weak(wav, draft):
    """Enter on unchanged text: weak evidence only, kept out of corrections.jsonl."""
    append_jsonl(*weak_label(wav, draft))


# `label`: only of a mark, see write_mark
Written = namedtuple('Written', 'saved excluded error ms label', defaults=(None,))


def write_labels(directory, labels):
    """Worker thread (#373): write `labels`, [(file, row)], the corrections first. Returns which records'
    labels are on the disk, which records are excluded from training (#186: they get none; asked of the
    file, so an exclusion made elsewhere counts too), the error that kept the others, and the time it took.

    The audio is protected BEFORE the row that names it. After a crash between the two there is a link too
    many; the other way round there would be a label whose audio the save_recordings cap deletes."""
    started = time.perf_counter()
    saved, excluded, error = set(), set(), None
    try:
        simulate.fire('label-save')
        excluded = training_exclusion.excluded_wavs(directory, {row['wav'] for _name, row in labels})
        for name in ('corrections.jsonl', 'corrections-weak.jsonl'):
            rows = [row for file, row in labels if file == name and row['wav'] not in excluded]
            if name == 'corrections.jsonl':
                for row in rows:
                    protect_labeled_wav(row['wav'], directory)
            if rows:
                append_rows(name, rows, directory)
                saved.update(row['wav'] for row in rows)
    except Exception as e:      # OSError, or a bug: the rows say so, and no label is lost in silence
        error = e
    return Written(saved, excluded, error, (time.perf_counter() - started) * 1000)


# The marks of the right-click menu (#186)
NO_SPEECH, SPEECH, EXCLUDE, INCLUDE = 'no_speech', 'speech', 'exclude', 'include'


def write_mark(directory, wav, mark, draft):
    """Worker thread (#373): write one of the marks above. As write_labels (an excluded record gets no mark
    about its speech), and `label` is what the files say of the record now, (status, submitted text): only
    they know which label it has when a mark is taken back."""
    started = time.perf_counter()
    saved, excluded, error, label = set(), set(), None, None
    try:
        simulate.fire('label-save')
        if mark in (EXCLUDE, INCLUDE):
            training_exclusion.set_excluded(directory, wav, mark == EXCLUDE)
        elif training_exclusion.is_excluded(directory, wav):
            excluded.add(wav)
        elif mark == NO_SPEECH:
            record_silence(wav, draft, directory)
        else:
            undo_silence(wav, directory)
        saved.update({wav} - excluded)
        rows = _last_rows([wav], directory)
        out = training_exclusion.excluded_wavs(directory, (wav,))
        label = label_statuses([wav], rows, out).get(wav), committed_texts([wav], rows).get(wav)
    except Exception as e:      # as in write_labels
        error = e
    return Written(saved, excluded, error, (time.perf_counter() - started) * 1000, label)


def record_silence(wav, draft, directory=None):
    """「這段沒有說話」 (#186): the right text of this recording is nothing. A strong label with an
    empty `corrected`, so the audio is protected like any other labelled clip."""
    protect_labeled_wav(wav, directory)
    append_jsonl('corrections.jsonl', {
        'wav': wav, 'draft': draft, 'corrected': '',
        'action': SILENCE_ACTION, 'source': 'inline-no-speech', 'ts': utc_ts(),
    }, directory)


def undo_silence(wav, directory=None):
    """Undo 「這段沒有說話」: append a copy of the record's last strong label before it (that
    label is current again), else a clear row (no strong label; a weak one shows through).
    Returns the action now in force for corrections.jsonl ('edit', 'accept', ... or 'clear')."""
    previous = None
    directory = directory or recordings_dir()
    try:
        with open(os.path.join(directory, 'corrections.jsonl'), encoding='utf-8', errors='replace') as f:
            for line in f:
                if wav not in line:
                    continue
                try:
                    row = json.loads(line)
                except (json.JSONDecodeError, RecursionError):
                    continue
                if isinstance(row, dict) and row.get('wav') == wav and row.get('action') \
                        and row['action'] not in (SILENCE_ACTION, CLEAR_ACTION):
                    previous = row
                elif isinstance(row, dict) and row.get('wav') == wav \
                        and row.get('action') == CLEAR_ACTION:
                    previous = None
    except OSError:
        pass
    if previous is not None:
        restored = dict(previous, ts=utc_ts(), restored=True)
        append_jsonl('corrections.jsonl', restored, directory)
        return restored['action']
    append_jsonl('corrections.jsonl', {
        'wav': wav, 'action': CLEAR_ACTION, 'source': 'inline-no-speech-undone', 'ts': utc_ts(),
    }, directory)
    return CLEAR_ACTION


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


# The hotkey actually registered (Windows: main.py passes it from win_hotkey.HotkeyController,
# e.g. Ctrl+Alt+Q when Explorer holds Win+Q); None = show the configured one.
_active_hotkey = [None]


def set_active_hotkey(spec):
    _active_hotkey[0] = spec or None


def popup_hotkey_keys():
    """The open/close hotkey as key names, e.g. ['Win', 'Q']: the one registered when main.py
    has said so, else the configured one (the default when the configuration is not loaded or
    the value does not parse)."""
    from whispernib.win_hotkey import DEFAULT_HOTKEY, display_hotkey
    spec = _active_hotkey[0]
    if spec is None:
        try:
            from whispernib.utils import ConfigManager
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
# What Enter and Shift+Enter (by their place above) do on a segment of a continuous recording (#321)
WHOLE_ACTIONS = {
    0: QT_TRANSLATE_NOOP('correction_popup', 'Paste the whole recording'),
    1: QT_TRANSLATE_NOOP('correction_popup', 'Replace the whole recording'),
}


class _ShortcutTable(QWidget):
    """Fomantic `ui very basic compact table` of keyboard shortcuts, two (keys, action) pairs
    per row, keys drawn as `ui basic label` keycaps joined by a light "+"."""

    def __init__(self, font, columns=2):
        super().__init__()
        self.setObjectName('shortcutTable')
        self._actions = {}        # shortcut index -> the label with what it does
        self._whole = False       # Enter and Shift+Enter send a whole continuous recording (#321)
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
            self._actions[index] = label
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
        # The app theme's `key` role (ui stylesheet: Fomantic `ui basic label`, the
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
                detach(widget, delete=True)   # gone from the cell now, not at deleteLater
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

    def set_whole(self, whole):
        """Say what Enter and Shift+Enter send: the selected dictation, or the whole continuous
        recording it is a segment of (#321)."""
        if whole != self._whole:
            self._whole = whole
            for index, text in WHOLE_ACTIONS.items():
                self._actions[index].setText(tr(text if whole else SHORTCUTS[index][1]))

    def rows(self):
        """[(key names, action text)] as shown, for tests and tools."""
        out = []
        for index in range(len(SHORTCUTS)):
            caps = self._key_cells[index].findChildren(QLabel, 'keycap')
            out.append(([cap.property('key') for cap in caps], self._actions[index].text()))
        return out

    def paintEvent(self, event):
        # Row dividers: every row but the first has a 1px top border (table.css).
        painter = QPainter(self)
        painter.setPen(qcolor(TABLE_ROW_BORDER))
        for row in range(1, self._grid.rowCount()):
            y = self._grid.cellRect(row, 0).top()
            painter.drawLine(0, y, self.width(), y)
        painter.end()


class _TextEdit(DiffPlainTextEdit):
    """Enter submits, Shift+Enter submits as verified, Ctrl+Enter is the newline; Alt+Up /
    Alt+Down ask for the previous / next row (plain Up/Down still move the caret).

    Esc is left for the popup.
    """
    submitted = Signal()
    verified = Signal()
    row_step = Signal(int)      # -1: the row above (newer), +1: the row below (older)

    # No contextMenuEvent here: Qt reads the clipboard to build the menu, and an override would hold the
    # GIL meanwhile (#278, clipboard_calls.py). The panel's eventFilter takes what is ours.

    def keyPressEvent(self, event):
        if event.key() in (Qt.Key_Up, Qt.Key_Down) and event.modifiers() == Qt.AltModifier:
            self.row_step.emit(-1 if event.key() == Qt.Key_Up else 1)
            return
        if event.key() in (Qt.Key_Return, Qt.Key_Enter):
            if event.modifiers() & Qt.ControlModifier:
                self.insertPlainText('\n')
            elif event.isAutoRepeat():
                pass            # held down, it would label one row after another (#400)
            elif event.modifiers() & Qt.ShiftModifier:
                self.verified.emit()
            else:
                self.submitted.emit()
            return
        if not clipboard_key(self, event):
            super().keyPressEvent(event)


HEADER_ROLE = Qt.UserRole + 1       # item data: True on a session header (not an entry)
GROUP_ROLE = Qt.UserRole + 2        # item data: True on the row of a session (one row or more)


class _RowDelegate(QStyledItemDelegate):
    """Draws the list's rows as the stylesheet does, plus what a continuous session adds: the
    PRIMARY line on the left of its rows and its header (rc.5 item 26). Every item keeps the one
    row height, so the list still shows exactly VISIBLE_ROWS of them."""

    def __init__(self, base_px, parent=None, glow=None):
        super().__init__(parent)
        self._base_px, self._glow = base_px, glow
        self._elided = {}       # (text, room, font) -> the text as drawn

    def elided(self, text, font, room):
        """`text` as one line cut to `room` pixels. Measured once for a text, width and font:
        a repaint of an unchanged row costs nothing (#245)."""
        key = (text, room, font.key())
        shown = self._elided.get(key)
        if shown is None:
            if len(self._elided) >= ELIDE_CACHE_ROWS:
                self._elided.clear()
            # no glyph is under half a pixel: the rest of a very long text cannot be seen
            line = ' '.join(text[:2 * max(0, room) + 2].splitlines())
            shown = self._elided[key] = self._measure(line, font, room)
        return shown

    def _measure(self, line, font, room):
        return QFontMetrics(font).elidedText(line, Qt.ElideRight, room)

    def initStyleOption(self, option, index):
        """The row holds its whole text (search, copy, screen readers); what is drawn is cut to
        the width the row really has. Only rows being painted come here."""
        super().initStyleOption(option, index)
        if index.data(HEADER_ROLE) or not option.text:
            return
        widget = option.widget
        style = widget.style() if widget is not None else QApplication.style()
        text, option.text = option.text, 'x'    # the style must not lay the whole text out
        rect = style.subElementRect(QStyle.SE_ItemViewItemText, option, widget)
        margin = style.pixelMetric(QStyle.PM_FocusFrameHMargin, option, widget) + 1
        option.text = self.elided(text, option.font, rect.width() - 2 * margin)

    def line_px(self):
        return theme.scaled(theme.SESSION_LINE_PX, self._base_px)

    def paint(self, painter, option, index):
        if index.data(HEADER_ROLE):
            self._paint_header(painter, option, index.data(Qt.DisplayRole) or '')
            return
        light = self._glow.light(index) if self._glow is not None else 0.0
        if light:
            self._paint_lit(painter, option, index, light)
        else:
            super().paint(painter, option, index)
        if index.data(GROUP_ROLE):
            rect = option.rect
            painter.fillRect(rect.left(), rect.top(), self.line_px(), rect.height(),
                             qcolor(theme.PRIMARY))

    def _paint_lit(self, painter, option, index, light):
        """The row in the light of its label (#482): the ground that it has now, the light, and on it the mark
        and the text, which stay as they are."""
        row = QStyleOptionViewItem(option)
        self.initStyleOption(row, index)
        style = row.widget.style() if row.widget is not None else QApplication.style()
        ground = QStyleOptionViewItem(row)
        ground.text, ground.icon = '', QIcon()
        ground.state &= ~QStyle.State_HasFocus
        style.drawControl(QStyle.CE_ItemViewItem, ground, painter, row.widget)
        painter.fillRect(row.rect, self._glow.tint(light, qcolor(theme.PAGE_BACKGROUND)))
        row.state &= ~(QStyle.State_Selected | QStyle.State_MouseOver)      # that is their ground
        style.drawControl(QStyle.CE_ItemViewItem, row, painter, row.widget)

    def _paint_header(self, painter, option, text):
        rect = option.rect
        painter.save()
        painter.fillRect(rect, qcolor(theme.PAGE_BACKGROUND))
        font = QFont(option.font)
        font.setPixelSize(max(1, round(theme.SESSION_HEADER_FONT_EM * self._base_px)))
        font.setBold(True)
        painter.setFont(font)
        painter.setPen(qcolor(theme.SESSION_HEADER_TEXT))
        left = rect.left() + self.line_px() + theme.px(theme.SESSION_HEADER_GAP_EM, self._base_px)
        text_rect = rect.adjusted(left - rect.left(), 0, 0, 0)
        shown = self.elided(text, font, text_rect.width())
        painter.drawText(text_rect, Qt.AlignLeft | Qt.AlignVCenter, shown)
        painter.restore()


class CorrectionSource(QObject):
    """What CorrectionPanel talks to: the rows it lists, their labels and drafts, where a row's
    audio comes from, and where a submission goes (#14, spec 5.5).

    The panel never reads or writes a file of its own: the dictation history is one source
    (CorrectionState, below) and a transcript is another. Only a source decides what persisting
    a submission means, which is why the corrections*.jsonl writers are called from
    CorrectionState alone. A "key" is the source's id of a row (a wav name for dictation).
    This base class holds the shared state and the defaults; `reload`, `load_audio` and `record`
    are what a subclass must provide.
    """
    historyChanged = Signal()           # `entries` (and statuses / committed texts) were re-read
    rowsAdded = Signal()                # `entries` has more rows at its end, and nothing else is new (#218)
    labelChanged = Signal(str)          # a key's label status / submitted text changed
    draftTyped = Signal(str, str, object)   # (key, text, the panel it was typed in)
    recordDeleting = Signal(str)        # a key's audio and text are about to be deleted (#186)
    waitingChanged = Signal()           # `waiting_facts` of some row may say something else (#296)
    statusShown = Signal(object)        # `shown_status` of these keys may say something else (#373)
    labelsWritten = Signal()            # labels shown before are in the files now, or could not be (#373)
    labelGiven = Signal(str)            # the row of this key shows the label that a press has just given it (#482)
    readingChanged = Signal()           # `is_first_reading`, `read_failed` or `is_unread` (#373)

    # What the panel offers for this source.
    can_verify = True       # the 標註 button (label without pasting)
    multi_select = False    # Shift+click range selection (ExtendedSelection)
    pastes = True           # the panel's default for handing a submitted text on
    # The right-click menu of a row (#186): no speech, exclude from training, delete. A source
    # that offers it implements is_excluded, set_excluded, set_no_speech and delete.
    manages_records = False

    def __init__(self, parent=None):
        super().__init__(parent)
        self.entries = []       # [(key, original text)], in list order
        self.statuses = {}      # key -> label action ('edit', 'accept', 'weak', 'exclude')
        self.committed = {}     # key -> the text last submitted for it
        # key -> unsubmitted text of that row, kept while other rows are looked at and across a
        # close (an edit is never lost; it is still never recorded until submitted).
        self.drafts = {}
        # key -> [(text before, the pick)]: the candidates picked in a draft (#242), for the record
        # of its submission. Kept with the drafts, so it does not matter which view submits.
        self.picks = {}
        # key -> the text before the first one that was stored without a paste, until the row is handed on:
        # what the document has (#519). Not kept over a restart: a stored correction then counts as sent.
        self.sent_before = {}
        self.views = weakref.WeakSet()      # the panels that show this source
        self.read_failed = False            # the last reading of the rows failed

    def is_first_reading(self):
        """Whether the rows are being read and none are known yet: a view shows that it loads."""
        return False

    def is_unread(self):
        """Whether the rows could not be read and none are known."""
        return False

    def refresh(self):
        """Have the rows read again, beside the view where the source can."""
        self.reload()

    def in_view(self):
        """Whether a panel that shows this source is open (a minimised window counts). Only panels are
        asked. LabelStats hears historyChanged too, and is covered because it is on the page of a panel:
        a view of this source WITHOUT a panel beside it would not hear of a dictation (`dictated`)
        until it adds itself to `views`."""
        return any(isValid(view) and view.isVisible() for view in self.views)

    def pick(self, key, before, choice):
        """A candidate was picked in the text `before` of the row `key` (record_edit's dict)."""
        self.picks.setdefault(key, []).append((before, choice))

    def drop_undone_picks(self, key, text):
        """`text` is what the box of `key` holds now: a pick whose text before it is back has been
        undone."""
        picks = self.picks.get(key)
        while picks and picks[-1][0] == text:
            picks.pop()

    def reload(self):
        """Re-read the rows and labels, then emit historyChanged."""
        raise NotImplementedError

    def layout(self):
        """The list's rows: [('entry', entry index, grouped)] and, in front of a group,
        [('header', group id, count)] (what session_layout returns). Plain rows by default."""
        return [('entry', index, False) for index in range(len(self.entries))]

    def display_text(self, key, original):
        """The text the box starts with for a row whose listed text is `original`."""
        return original

    def recognised_text(self, key, original):
        """What the engine recognised for a row whose listed text is `original`: the panel's top
        box and the left side of its diff (#106). A source whose listed text can be an edit of
        the recognition overrides this; by default the listed text is the recognition. A row
        that was never submitted starts its correction box from it, so it shows no marks."""
        return self.display_text(key, original)

    def row_label(self, key, text):
        """The list row's text, whole (the view cuts it to its width); `text` is already the
        display_text."""
        return text

    def load_audio(self, key, done):
        """Hand the row's audio to `done(key, data, message)`: `data` is a WAV or FLAC on the disk (its
        path, or a ClipFile), which the panel reads on a worker; sound at its own rate and channels
        (audio_clip.Original); raw 16 kHz mono 16-bit PCM (bytes); or None with `message` saying why
        there is none. May call back later; doing the work off the GUI thread is the source's job. The panel ignores a
        callback for a row it no longer shows."""
        raise NotImplementedError

    def record(self, key, original, new, verified, strong, choices=None):
        """Persist a submission of `new` for the row whose text was `original`. `verified`: the
        user confirmed an unchanged text on purpose (Shift+Enter, the 標註 button). `strong`: a
        deliberate label request with no paste (the 標註 button), so unchanged text is never
        recorded as merely weak. `choices`: the candidates picked on the way (#242, see
        record_edit); the panel passes it only when there are some. Returns the label action
        ('edit', 'accept', 'weak') for the panel to show, or None when nothing was recorded. May
        raise OSError; a source that writes later says so with labelChanged."""
        raise NotImplementedError

    def saving(self):
        """How many labels are not on the disk yet, for a source that writes them later (#373)."""
        return 0

    def shown_status(self, key):
        """The status that the row shows; `statuses` says what it counts as."""
        return self.statuses.get(key)

    def before_submit(self):
        """The user submits the shown row: called before anything of it is read."""

    def is_silent(self, key):
        """Whether the row is marked 「這段沒有說話」."""
        return False

    def is_waiting(self, key):
        """Whether the row is a recording that has no text yet (#296)."""
        return False

    def waiting_facts(self, key):
        """The waiting_note.Facts of a row that `is_waiting`."""
        return waiting_note.Facts()

    def ask_transcribe(self, key):
        """The user wants the text of a row that `is_waiting`."""

    def is_segment(self, key):
        """Whether the row is one of several segments that were pasted as one text (#321). A source
        that says so implements session_of and record_together."""
        return False

    def set_label(self, key, action=None, committed=None):
        """A label was recorded for `key`: its status (when given) and the submitted text."""
        if action is not None:
            self.statuses[key] = action
        if committed is not None:
            self.committed[key] = committed
        self.labelChanged.emit(key)

    # -- the right-click menu (#186), for a source with `manages_records` ---------------------

    def is_excluded(self, key):
        return False

    def set_excluded(self, key, excluded):
        raise NotImplementedError

    def set_no_speech(self, key, original, on):
        raise NotImplementedError

    def delete(self, key):
        raise NotImplementedError


class CorrectionState(CorrectionSource):
    """The dictation history: the one history / label / draft state both views of the correction
    UI show, and the only code that writes corrections.jsonl / corrections-weak.jsonl.

    The floating popup and the panel embedded in the main window each render this object and
    write back into it, so a label set in one is in the other at once, an edit typed in one
    appears in the other, and a new dictation lands in both. Nothing here touches widgets.
    """

    manages_records = True

    def __init__(self, parent=None):
        super().__init__(parent)
        self.sessions = {}      # wav -> SessionInfo, for the segments of continuous sessions
        self._segment_count = (None, {})    # see is_segment
        self.excluded = set()   # wavs excluded from training (#186), read with the history
        # key -> the draft that was there when the row was marked 「這段沒有說話」 (#350, #361)
        self.drafts_before_mark = {}
        # #296: {wav: its place in a continuous recording, {} for a single one} of the recordings
        # without a text, and what the button does with them. In memory: no reload looks for them.
        self.waiting = {}
        self.waiting_states = {}        # wav -> waiting_note.RUNNING, FAILED or SILENT
        # The wavs that got their text in this run. They stay in the list until the program ends, however old
        # they are: nothing else shows that text, and a row must not go while somebody reads or edits it.
        self.late = set()
        self.transcriber = None         # callable(wav): starts it; None: nothing can yet
        self.transcriber_refusal = lambda: ''       # why it cannot now, in the interface language
        self._saves = []        # #373: the _Saves without an answer, the oldest first
        self._saving = {}       # the keys in them -> (their status before, since when)
        self._late = set()      # those of them that show it (shown_status)
        self._clock = time.monotonic
        self._late_timer = QTimer(self)
        self._late_timer.setSingleShot(True)
        self._late_timer.timeout.connect(self._some_are_late)
        self._stored = {}       # key -> (status, submitted text) in the files, of the keys in `_saves`
        self.unsaved = {}       # the same for each key whose label could not be written
        self.failed_marks = 0   # how many marks could not be, since the start
        self._handed_over, self._held_ms = None, 0.0    # for the log: see _window_goes_on
        self._save_relay = WorkerRelay()
        # always queued: a write that is over before `_hand_over` asks to be told is told of at once, on this
        # thread, and the answer must not come before the view has shown the label
        self._save_relay.ready.connect(self._take_answers, Qt.QueuedConnection)
        self._read = None               # the _Read under way, for `refresh`
        self._read_again = False        # and something was added since it began
        self._labels_written = 0        # how many saves have been answered
        self._known = False             # whether the files have ever been read
        self._taken = None              # the version of the History shown, and what stood beside it
        self._reading_told = (False, False, False)
        self._read_relay = WorkerRelay()
        self._read_relay.ready.connect(self._read_done, Qt.QueuedConnection)

    def update_waiting(self, waiting):
        """{wav: its place (unfinished.read)}, or None for one that waits no more: from an earlier run
        (unfinished.look), or a dictation whose recognition has just failed."""
        for wav, place in waiting.items():
            if place is None:
                self._waits_no_more(wav)
            else:
                self.waiting[wav] = place
        if self.in_view():
            self.reload()       # at once: a row that waits no more must not be there without its text
        self.waitingChanged.emit()

    def _waits_no_more(self, wav):
        self.waiting.pop(wav, None)
        if self.waiting_states.get(wav) != waiting_note.RUNNING:    # until the answer comes, no other can start
            self.waiting_states.pop(wav, None)

    def is_waiting(self, key):
        return key in self.waiting

    def waiting_facts(self, key):
        state = self.waiting_states.get(key, waiting_note.NOT_YET)
        refusal = self.transcriber_refusal()
        if not refusal and waiting_note.RUNNING in self.waiting_states.values() and state != waiting_note.RUNNING:
            refusal = tr(ANOTHER_RUNS)
        place = self.waiting.get(key, {})
        return waiting_note.Facts(state, refusal, bool(place.get('failed')),
                                  place.get('reason') == unfinished.TOO_LONG)

    def ask_transcribe(self, key):
        facts = self.waiting_facts(key)
        if (self.transcriber is not None and self.is_waiting(key) and not facts.refusal
                and facts.state != waiting_note.RUNNING and self.transcriber(key)):
            self.set_waiting_state(key, waiting_note.RUNNING)

    def set_waiting_state(self, key, state):
        """`state`: one of waiting_note's."""
        self.waiting_states[key] = state
        self.waitingChanged.emit()

    def transcribed(self, key, outcome):
        """The answer of the transcriber (late_transcription)."""
        self.waiting_states.pop(key, None)
        if outcome == late_transcription.DONE and self.is_waiting(key):
            self.late.add(key)
        if outcome in (late_transcription.DONE, late_transcription.GONE) or not self.is_waiting(key):
            self.update_waiting({key: None})
        else:
            self.set_waiting_state(key, {late_transcription.SILENT: waiting_note.SILENT,
                                         late_transcription.FAILED: waiting_note.FAILED,
                                         late_transcription.LEFT: waiting_note.NOT_YET}[outcome])

    def _add_waiting(self):
        """Put the recordings without a text among the others, each at its time, also those that are older
        than the list goes back: nothing else would show them. Their names are times."""
        for wav in [wav for wav, state in self.waiting_states.items() if state == waiting_note.SILENT]:
            del self.waiting_states[wav]        # it has its line, an empty one: not listed any more
            self.waiting.pop(wav, None)
        listed = {wav for wav, _text in self.entries}
        waiting = sorted((wav for wav in self.waiting if wav not in listed), reverse=True)
        entries = []
        for wav, text in self.entries:
            while waiting and waiting[0] > wav:
                entries.append((waiting.pop(0), ''))
            entries.append((wav, text))
        self.entries = entries + [(wav, '') for wav in waiting]
        for wav, place in self.waiting.items():
            if wav not in listed:
                self.statuses[wav] = WAITING_STATUS
                if 'session' in place:
                    self.sessions[wav] = SessionInfo(place['session'], place['number'], '')

    def reload(self):
        """Re-read the recent dictations and their labels from the recordings folder, here and now: for the
        popup, which opens on the newest, and after a deletion."""
        if self._read is not None:
            self._read.window_goes_on = False           # the window may wait for it now: no rests any more
        self._read, self._read_again = None, False      # an answer that is still to come is older
        try:
            history = _read_history(self.late)
        except OSError as error:
            self._not_read(error)
        else:
            self._take(history)

    def refresh(self):
        """`reload` on a worker (#373): the rows of now stay until the new ones are there. It waits
        READ_WAIT_S for them, so that a page that has just been opened normally has them at once."""
        if self._read is not None:
            self._read_again = True
            return
        self._begin_read()
        if self._read.done.wait(READ_WAIT_S):
            self._read_done(self._read)
        else:
            self._read.window_goes_on = True
            self._tell_reading()

    def is_reading(self):
        return self._read is not None

    def is_first_reading(self):
        return self._read is not None and not self._known

    def is_unread(self):
        return self.read_failed and not self._known

    def _begin_read(self):
        self._read = _Read(frozenset(self.late), self._labels_written)
        threading.Thread(target=_read_beside, args=(self._read, self._read_relay), name='history', daemon=True).start()

    def _read_done(self, read):
        if read is not self._read:
            return              # taken already, or something newer was read
        self._read = None
        if read.error is not None:
            again, self._read_again = self._read_again, False
            if again:           # asked for since it began: nobody else would ask, and it may go well now
                self._begin_read()
                self._read.window_goes_on = True
            else:
                self._not_read(read.error)
        elif read.labels_written != self._labels_written:       # it may hold the labels of before
            self._read_again = False
            self._begin_read()
            self._read.window_goes_on = True
        else:
            again, self._read_again = self._read_again, False
            if self.read_failed or self._taken != self._beside(read.history):
                self._take(read.history)        # else it is what is shown already, and nobody has work (#516)
            if again and self._read is None:
                self._begin_read()
                self._read.window_goes_on = True

    def _not_read(self, error):
        log.warning('the list of dictations could not be read (%s)', type(error).__name__)
        self.read_failed = True
        self._tell_reading()

    def _tell_reading(self):
        shown = self.is_first_reading(), self.read_failed, self.is_unread()
        if shown != self._reading_told:
            self._reading_told = shown
            self.readingChanged.emit()

    def _beside(self, history):
        """All that the list is made of: which reading, and the recordings without a text."""
        return history.version, dict(self.waiting), dict(self.waiting_states)

    def _take(self, history):
        self.entries, self.excluded = history.entries, history.excluded
        self.statuses, self.committed, self.sessions = history.statuses, history.committed, history.sessions
        if self._saving or self.unsaved:
            self._lay_over([wav for wav, _ in self.entries])
        if self.waiting:
            self._add_waiting()
        self._taken = self._beside(history)
        self._known, self.read_failed = True, False
        self._tell_reading()
        self.historyChanged.emit()

    def dictated(self):
        """A dictation was added to the files. They are read now only for an open view: the others
        read them when they open (CorrectionPage.showEvent, CorrectionPopup.open_popup; #337)."""
        if self.in_view():
            self.refresh()

    # -- #186 ----------------------------------------------------------------------------------

    def is_excluded(self, key):
        return key in self.excluded

    def set_excluded(self, key, excluded):
        """「不要用於訓練」 / 「用於訓練」, written on the worker of the labels (#373). An exclusion counts at
        once; which label the record has when it is included again comes with the answer."""
        self._mark(key, EXCLUDE if excluded else INCLUDE)

    def set_no_speech(self, key, original, on):
        """「這段沒有說話」 on (a silence label, counts at once) or off (undone: its label comes with the
        answer), written likewise. Nothing is recorded for an excluded record."""
        if key not in self.excluded:
            self._mark(key, NO_SPEECH if on else SPEECH, original)

    def _mark(self, key, mark, original=''):
        before = _Before(self.unsaved.get(key), self.drafts_before_mark.get(key))
        self._hand_over([key], write_mark, key, mark, original, mark=mark, before=before, pressed=key)
        if mark == NO_SPEECH:
            self.drafts_before_mark.pop(key, None)
            if key in self.drafts:
                self.drafts_before_mark[key] = self.drafts[key]
        elif mark == EXCLUDE:
            self.excluded.add(key)
        elif mark == INCLUDE:
            self.excluded.discard(key)
        if mark in (NO_SPEECH, EXCLUDE):
            self._show_stored(key, _with_mark((self.statuses.get(key), self.committed.get(key)), mark))

    def before_submit(self):
        """What a record is again when a mark was taken back is known when that is written. Nothing is sent or
        labelled before (a few ms, unless the disk hangs): its box may still show the mark's text."""
        if any(save.mark in (SPEECH, INCLUDE) for save in self._saves):
            self.settle()

    def is_silent(self, key):
        """Whether the row is marked 「這段沒有說話」, also while its exclusion hides that status."""
        if self.statuses.get(key) != EXCLUDE_ACTION:
            return self.statuses.get(key) == SILENCE_ACTION
        waiting = [mark for mark in self._marks_waiting(key) if mark not in (EXCLUDE, INCLUDE)]
        if waiting:
            return waiting[-1] == NO_SPEECH
        return _last_rows([key]).get(key, {}).get('action') == SILENCE_ACTION

    def delete(self, key):
        """Delete the record's audio and every stored copy of its text (record_delete), forget
        its draft, and re-read the history. May raise OSError (what was removed stays removed): the
        row is still there then, and so is what was typed for it (#354)."""
        self._settled()                     # a label written afterwards would bring its text back
        if self._read is not None:
            self._read.window_goes_on = False       # on Windows it is waited for: no rests any more
        self.recordDeleting.emit(key)       # the views let go of its audio first
        try:
            record_delete.delete_record(recordings_dir(), key)
            self.unsaved.pop(key, None)
            self.drafts.pop(key, None)
            self.drafts_before_mark.pop(key, None)
            self.picks.pop(key, None)
            self.sent_before.pop(key, None)
            self._waits_no_more(key)
            self.late.discard(key)
        finally:
            self.reload()

    def layout(self):
        return session_layout(self.entries, self.sessions)

    def display_text(self, key, original):
        return display_text(original)

    def row_label(self, key, text):
        if self.is_waiting(key):
            text = tr(NOT_TRANSCRIBED if self.waiting[key].get('failed') else NO_TEXT_YET)
        return row_label(key, text)

    def load_audio(self, key, done):
        """The file is the top-level wav, else its hard link in labeled/ (the 「儲存錄音」 cap
        prunes only the top level, rc.6 item 11)."""
        done(key, clip_file(key), '')

    # -- #321: a continuous session as a whole ---------------------------------------------------

    def is_segment(self, key):
        info = self.sessions.get(key)
        if info is None or self.is_waiting(key):
            return False
        if self._segment_count[0] is not self.sessions:     # the history was read again
            listed = {}
            for wav, _text in self.entries:
                if wav in self.sessions and not self.is_waiting(wav):
                    sid = self.sessions[wav].session_id
                    listed[sid] = listed.get(sid, 0) + 1
            self._segment_count = (self.sessions, listed)
        counts = self._segment_count[1]
        if counts.get(info.session_id, 0) == 1:     # others may be beyond the list's limit
            many = len(read_session(info.session_id).segments)
            counts[info.session_id] = many if many > 1 else -1
        return counts.get(info.session_id, 0) > 1

    def session_of(self, key):
        """The SessionText the row `key` belongs to, read now. The labels of the segments beyond the
        list's limit are known afterwards, like those of the listed ones."""
        session = read_session(self.sessions[key].session_id)
        listed = {wav for wav, _text in self.entries}
        others = [wav for wav, _text in session.segments if wav not in listed]
        if others:
            self.statuses.update(label_statuses(others))
            self.committed.update(committed_texts(others))
            self._lay_over(others)
        return session

    # -- writing the labels, on a worker (#373) --------------------------------------------------
    #
    # A label is four files opened, on Windows up to 50 ms each. So the view shows it at once and
    # write_labels, or write_mark for the menu, stores it, one after the other in the order of the clicks.
    # Until its answer is here, a save is in `_saves`: whoever reads the files meanwhile lays it over what
    # they say (_lay_over), and whoever writes them otherwise waits for it first (_settled).

    def record_together(self, submissions, pressed):
        """`record` for several rows, [(key, original, new, verified, choices)], in one write for each
        file, the corrections first; `pressed`: the key of the row it was asked for on. Returns their label
        actions."""
        labels = [self._label_for(key, original, new, verified, choices)
                  for key, original, new, verified, choices in submissions]
        given = [label for label in labels if label is not None]
        if given:
            rows = {row['wav']: row for _file, row in given}
            picks = {key: list(self.picks[key]) for key in rows if self.picks.get(key)}
            self._hand_over(rows, write_labels, given, rows=rows, picks=picks, pressed=pressed)
        return [None if label is None else label[1]['action'] for label in labels]

    def record(self, key, original, new, verified, strong, choices=None):
        """See CorrectionSource. Nothing is raised: a label that cannot be written comes back to its row
        (_not_saved)."""
        return self.record_together([(key, original, new, verified or strong, choices)], key)[0]

    def _label_for(self, key, original, new, verified, choices):
        """(file, row); None for a record excluded from training, which is never given a label, strong or
        weak (#186; the paste still goes out)."""
        if key in self.excluded:
            return None
        if new != original.strip():
            return edit_label(key, original, new, choices)      # an edit outranks "verified"
        return (verified_label if verified else weak_label)(key, original)

    def _hand_over(self, keys, write, *args, **about):
        """Have the worker do write(<the recordings folder>, *args), which is about the records `keys`;
        `about`: what _Save keeps of it."""
        for key in keys:
            self._saving.setdefault(key, (self.statuses.get(key), self._clock()))
            # a label that is waiting or could not be written was laid over what the files say
            self._stored.setdefault(
                key, self.unsaved.pop(key, (self.statuses.get(key), self.committed.get(key))))
        future = _label_pool().submit(write, recordings_dir(), *args)
        self._saves.append(_Save(future, set(keys), **about))
        if not self._late_timer.isActive():
            self._late_timer.start(SAVING_SHOWN_AFTER_MS)
        future.add_done_callback(functools.partial(_tell, self._save_relay))
        self._handed_over = time.perf_counter()
        QTimer.singleShot(0, self, self._window_goes_on)

    def _window_goes_on(self):
        """The event loop turns again after a save: the time since was all that the window stood still."""
        if self._handed_over is not None:
            self._held_ms = (time.perf_counter() - self._handed_over) * 1000
            self._handed_over = None

    def saving(self):
        """How many labels are not known to be on the disk yet, without those that could not be written."""
        return len(self._saving)

    def shown_status(self, key):
        """Nothing looks saved before it is: the row keeps the look it had before the label, and says that it
        is being saved when that takes long. So a normal save changes it once."""
        if key not in self._saving:
            return self.statuses.get(key)
        return SAVING_STATUS if key in self._late else self._saving[key][0]

    def _some_are_late(self):
        """The one timer for all rows: these labels take long."""
        due = self._clock() - SAVING_SHOWN_AFTER_MS / 1000
        late = {key for key, (_look, since) in self._saving.items() if since <= due} - self._late
        self._late |= late
        others = [since for key, (_look, since) in self._saving.items() if key not in self._late]
        if others:
            self._late_timer.start(max(1, round((min(others) - due) * 1000)))
        if late:
            self.statusShown.emit(late)

    def settle(self, limit=LABEL_WAIT_S):
        """Wait until the labels are written, at most `limit` seconds. Whether none is left."""
        if self._saves:
            from concurrent.futures import wait
            wait([save.future for save in self._saves], limit)
            self._take_answers()
        return not self._saves

    def _settled(self):
        """Before another writer: its lines come after those of the labels given before. (No TimeoutError: the
        error log takes that for the network.)"""
        if not self.settle():
            raise OSError(errno.EBUSY, 'the labels before this one are still being written')

    def _take_answers(self, _told=None):
        """GUI thread: what became of the saves, in their order."""
        self._window_goes_on()
        while self._saves and self._saves[0].future.done():
            self._answered(self._saves.pop(0))

    def _answered(self, save):
        written = save.future.result()
        self._labels_written += 1
        for key in save.keys:
            if not any(key in later.keys for later in self._saves):
                del self._saving[key]
                self._late.discard(key)
        if not self._saving:
            self._late_timer.stop()
        if max(written.ms, self._held_ms) >= SLOW_SAVE_MS:
            log.info('ui: a label took %d ms to write, and held the window for %d ms',
                     round(written.ms), round(self._held_ms))
        if save.mark is None:
            self._labels_answered(save, written)
        else:
            self._mark_answered(save, written)
        self.statusShown.emit(set(save.keys))
        key = save.pressed
        given = (save.rows.get(key, {}).get('action') if save.mark is None
                 else {NO_SPEECH: SILENCE_ACTION, EXCLUDE: EXCLUDE_ACTION}.get(save.mark))
        if key in written.saved and given is not None and self.shown_status(key) == given:
            self.labelGiven.emit(key)       # (not a weak one under a label that says more, nor one taken back)
        self.labelsWritten.emit()

    def _mark_answered(self, save, written):
        (key,) = save.keys
        if written.label is not None:
            self._stored[key] = written.label
        if key in written.saved:
            self.unsaved.pop(key, None)     # a label that failed while the mark was waiting
        else:                               # all is as it was
            if save.before.unsaved is not None:
                self.unsaved[key] = self._stored[key]
            if save.mark == NO_SPEECH and NO_SPEECH not in self._marks_waiting(key):
                self.drafts_before_mark.pop(key, None)
                if save.before.draft is not None:
                    self.drafts_before_mark[key] = save.before.draft
        if key not in self._saving:         # else a newer one is on its way, and says what is shown
            shown = self._stored.pop(key)
            if key in self.unsaved:
                self.unsaved[key] = shown
                if shown[0] != EXCLUDE_ACTION:
                    shown = UNSAVED_STATUS, shown[1]
            (self.excluded.add if shown[0] == EXCLUDE_ACTION else self.excluded.discard)(key)
            if shown != (self.statuses.get(key), self.committed.get(key)):
                self._show_stored(key, shown)
        if written.error is not None:
            print(f'correction popup: could not record the mark: {written.error}')
            self.failed_marks += 1
            error_log.report(written.error, stage=error_log.MARK)

    def _labels_answered(self, save, written):
        failed = []
        for key, row in save.rows.items():
            if key in written.saved:
                self._stored[key] = _with_label(self._stored[key], row)
                self.unsaved.pop(key, None)
            marks = self._marks_waiting(key)
            if None in marks:
                continue                    # the newer label is on its way, and says what is shown
            stored = self._stored[key]
            if not marks:
                del self._stored[key]
            if key in written.excluded:     # elsewhere, since the list was read
                if not marks:
                    self.excluded.add(key)
                self._not_saved(key, row, save, (EXCLUDE_ACTION, stored[1]), marks)
            elif key not in written.saved:
                if row['action'] == 'weak' and stored[0] in GIVEN_LABELS:
                    if not marks:
                        self._show_stored(key, stored)      # nothing is lost: the label it has says more
                else:
                    self.unsaved[key] = stored
                    self._not_saved(key, row, save, (UNSAVED_STATUS, stored[1]), marks)
                    failed.append(key)
            elif not marks and self.statuses.get(key) == EXCLUDE_ACTION != stored[0]:
                self._show_stored(key, stored)      # read again before 「用於訓練」 was written (_lay_over)
        if written.error is not None:
            print(f'correction popup: could not record the label: {written.error}')
        if failed:
            error_log.report(written.error, stage=error_log.LABEL)

    def _marks_waiting(self, key):
        """What is still to be written for `key`: its marks, None for a label."""
        return [save.mark for save in self._saves if key in save.keys]

    def _not_saved(self, key, row, save, shown, marks):
        """The label is not in the files: its text is a draft again, unless something was typed since, and
        its row shows `shown`, (status, submitted text), or the `marks` given after it."""
        original = next((self.display_text(key, text) for wav, text in self.entries if wav == key), row['draft'])
        if key not in self.drafts and row['corrected'].strip() != (shown[1] or original).strip():
            self.drafts[key] = row['corrected']
            if NO_SPEECH in marks:          # older than the mark, so it is not sent in its place
                self.drafts_before_mark[key] = row['corrected']
                self.draftTyped.emit(key, row['corrected'], None)       # the mark took it out of the box
        if save.picks.get(key):
            self.picks[key] = save.picks[key] + self.picks.get(key, [])
        for mark in marks:
            shown = _with_mark(shown, mark)
        self._show_stored(key, shown)

    def _show_stored(self, key, shown):
        self._put(key, shown)
        self.labelChanged.emit(key)

    def _put(self, key, shown):
        for known, value in zip((self.statuses, self.committed), shown):
            if value is None:
                known.pop(key, None)
            else:
                known[key] = value

    def _lay_over(self, wavs):
        """The labels of `wavs` were just read from the files: the ones that are not there yet count too."""
        fresh = set(self._saving).intersection(wavs)
        for key in fresh:
            self._stored[key] = self.statuses.get(key), self.committed.get(key)
        for save in self._saves:
            for key in fresh.intersection(save.keys):
                if save.mark in (EXCLUDE, INCLUDE):
                    (self.excluded.add if save.mark == EXCLUDE else self.excluded.discard)(key)
                shown = self.statuses.get(key), self.committed.get(key)
                if save.mark is not None:
                    shown = _with_mark(shown, save.mark)
                elif shown[0] != EXCLUDE_ACTION:
                    shown = _with_label(shown, save.rows[key])
                self._put(key, shown)
        for key in set(self.unsaved).intersection(wavs) - fresh:
            self.unsaved[key] = self.statuses.get(key), self.committed.get(key)
            if self.statuses.get(key) != EXCLUDE_ACTION:
                self.statuses[key] = UNSAVED_STATUS


def _read_all(also):
    """For HistoryFiles: the files from their beginning. Raises OSError when the dictations cannot be read."""
    entries = read_recent(also=also, strict=True)
    return (entries, _last_rows(), training_exclusion.excluded_wavs(recordings_dir()),
            read_sessions([wav for wav, _ in entries]))


# One for the program: every CorrectionState is about the same files.
_FILES = history_files.HistoryFiles(_read_all, _entry_of, _label_of, _session_of)


def _read_history(also):
    """The recent dictations and their labels, from the recordings folder, as a History; of the files only what
    is new is read (#516). Raises OSError when the dictations cannot be read; labels that cannot are none."""
    with line_files.reading():      # as one: what is deleted between two of the files would come back half
        return _FILES.read(recordings_dir(), history_length(), also,
                           lambda: training_exclusion.excluded_wavs(recordings_dir()))


class _Read:
    """One reading by a worker, and its answer. It holds no widget."""

    def __init__(self, also, labels_written):
        self.also, self.labels_written = also, labels_written
        self.done = threading.Event()
        self.window_goes_on = False     # the window does not wait for it (any more): the worker rests
        self.history = self.error = None


def _read_beside(read, relay):
    """Worker thread. A daemon: a drive that hangs does not hold up the end of the program."""
    try:
        with beside_a_window(window_goes_on=lambda: read.window_goes_on):
            read.history = _read_history(read.also)
    except Exception as error:          # any: the page has to say that there is no list
        read.error = error
    read.done.set()
    relay.deliver(read)


# A save: its Future and the keys it is about. Of labels: {key: its row}, and the candidates picked for them
# (`picks`). Of a mark: which one, and what was there before, for the case that it fails.
# `pressed`: the key of the row that the user pressed it on.
_Save = namedtuple('_Save', 'future keys rows picks mark before pressed', defaults=(None,) * 5)
_Before = namedtuple('_Before', 'unsaved draft')
_LABEL_POOL = []


def _label_pool():
    """One worker thread for the labels, so they are written in the order they were given. The interpreter
    waits for it at its end."""
    if not _LABEL_POOL:
        from concurrent.futures import ThreadPoolExecutor
        _LABEL_POOL.append(ThreadPoolExecutor(1, thread_name_prefix='labels'))
    return _LABEL_POOL[0]


def _tell(relay, _future):
    """Worker thread: an answer is there."""
    relay.deliver(None)


def _with_mark(shown, mark):
    """(status, submitted text) of a record once the mark counts. One that is taken back changes nothing
    here: what comes out is known when the files have been asked."""
    if mark == EXCLUDE:
        return EXCLUDE_ACTION, shown[1]
    if mark == NO_SPEECH and shown[0] != EXCLUDE_ACTION:
        return SILENCE_ACTION, None
    return shown


def _with_label(shown, row):
    """(status, submitted text) of a record once `row` is in its file too: weak evidence does not stand in
    for a label (_last_rows)."""
    if row['action'] == 'weak' and shown[0] not in (None, 'weak'):
        return shown
    return row['action'], row['corrected']


def candidate_keys(close=False):
    """The list's hint for the input method that is on now, `close`: with the key 0. Qt tells its
    language only, and Zhuyin is one of several for Taiwan's."""
    from PySide6.QtGui import QGuiApplication
    zhuyin = QGuiApplication.inputMethod().locale().name() == 'zh_TW'
    if close:
        return CANDIDATE_KEYS_CLOSE_ZHUYIN if zhuyin else CANDIDATE_KEYS_CLOSE
    return CANDIDATE_KEYS_ZHUYIN if zhuyin else CANDIDATE_KEYS


def text_index(text, position):
    """The index in `text` of a QTextCursor position: Qt counts UTF-16 units, in which an emoji or
    a rare Han character is two."""
    return len(text.encode('utf-16-le')[:2 * position].decode('utf-16-le', 'ignore'))


def cursor_position(text, index):
    """The QTextCursor position of an index in `text` (see text_index)."""
    return len(text[:index].encode('utf-16-le')) // 2


_CANDIDATE_ENGINE = []
_CANDIDATE_POOL = []
_LISTS_WAITED_FOR = []      # one entry for each list that was asked for and is not made yet


def default_candidate_engine():
    """One engine for every panel (the dictionary is read once, on the first request)."""
    if not _CANDIDATE_ENGINE:
        from whispernib import homophone_candidates
        _CANDIDATE_ENGINE.append(homophone_candidates.default_engine())
    return _CANDIDATE_ENGINE[0]


def _candidate_pool():
    """One worker thread for the candidates: requests run in order, the newest answer wins."""
    if not _CANDIDATE_POOL:
        from concurrent.futures import ThreadPoolExecutor
        _CANDIDATE_POOL.append(ThreadPoolExecutor(1, thread_name_prefix='candidates'))
    return _CANDIDATE_POOL[0]


def prepare_candidates():
    """Read what the first list needs, before a Correction page is opened (#373): for a quiet moment after the
    start. It returns at once; the reading is on the candidates' own worker, with rests. Nothing depends on it:
    a page that is shown asks for the same."""
    _candidate_pool().submit(CorrectionPanel._warm_work, default_candidate_engine())


# Every clip on the disk is read on a worker thread (#247, #373): a FLAC of five minutes took 140 ms, and on
# Windows opening any file can take 50.
# Until the clip is here (or a transcript's line, cut by FFmpeg) the row before is silent at once, but
# its waveform stays this long, so going through the lines does not flicker. A line from an hour of
# M4A, MP4, MP3 or FLAC took 0.10 to 0.24 s on a slow server core (2026-12-23).
BLANK_AFTER_MS = 300
# How long a deletion waits for a decode in progress: Windows does not delete an open file.
CLIP_READ_WAIT_S = 2.0
_CLIP_POOL = []


def _clip_pool():
    """One worker thread for the clips of every panel."""
    if not _CLIP_POOL:
        from concurrent.futures import ThreadPoolExecutor
        _CLIP_POOL.append(ThreadPoolExecutor(1, thread_name_prefix='clips'))
    return _CLIP_POOL[0]


class CorrectionPanel(QWidget):
    """The correction view: history list, what was recognised, the text box (a draft is
    kept per row), the recording's waveform and the key table.

    Extracted from CorrectionPopup (rc.5 item 5) so the same view can sit in the main window.
    `pastes` says whether Enter hands the text on (`submitted`): the popup pastes it into the
    window it came from; the embedded view only records the label. All data lives in the
    shared CorrectionState.
    """
    # (text, Submission): a label was recorded and the owner may paste the text
    submitted = Signal(str, object)
    # an emptied box, or any key on the empty message: the popup closes (the embedded view
    # does not connect this)
    closeRequested = Signal()
    # the list was filled again or a label changed (the 「修正」 page shows unlabelled_count, #322)
    listed = Signal()
    faultsFound = Signal()      # noqa: N815  see candidate_faults(); after the reading and after each list

    # True while its window is only closed to be shown at another place at once (#564): nothing ends then.
    moves_house = False

    def __init__(self, state=None, player=None, font=None, pastes=None, shortcuts=True,
                 parent=None, stretch_list=False, candidates=None):
        """`state`: the CorrectionSource to show (the dictation history when none is given).
        `pastes`: whether Enter hands the text on; None takes the source's default.
        `player`: an AudioPlayer (tests pass one with a fake output stream).
        `stretch_list` (the 逐字稿 page, #122): the list takes all the height the panel is given
        (never fewer rows than `visible_rows()`) and the two text boxes keep one fixed height,
        instead of the two boxes sharing it (#96) under a list of fixed height.
        `candidates` (#242): a homophone_candidates.CandidateEngine for the list of candidates;
        None takes the default one. Pass False to have no list."""
        super().__init__(parent)
        self._stretch_list = stretch_list
        self.state = state if state is not None else CorrectionState(self)
        self.pastes = self.state.pastes if pastes is None else pastes
        font = font if font is not None else panel_font()
        self._font = font
        self._base_px = base = QFontInfo(font).pixelSize()
        self._last_submit = 0.0
        self._empty = False
        self._shown_wav = None      # the key of the row whose text the box holds
        self._seed_shown = ''       # that row's _seed_text when the box last agreed with it
        self._audio_token = 0       # which load_audio request may still answer (see _load_audio)
        # #247: a clip on the disk is read by a worker (_read_clip). `_clip_wanted` holds the token
        # of the newest one, so that the worker leaves out the rows the user has already left.
        self._clip_wanted = [0]
        self._clip_reading = None
        self._clip_awaited = False      # the shown row's clip is not here yet
        self._play_when_read = False    # and play was pressed meanwhile
        self._blank_timer = QTimer(self)
        self._blank_timer.setSingleShot(True)
        self._blank_timer.setInterval(BLANK_AFTER_MS)
        self._blank_timer.timeout.connect(self._blank_timeline)
        self._clip_relay = WorkerRelay()
        self._clip_relay.ready.connect(self._clip_ready)
        self._loading = False       # the box is being filled by code, not typed in
        self._stale = False         # the state changed while this view was hidden
        # The list's rows: session_layout(); a continuous session adds a header row, so a list
        # row is not an entry index (see _entry_at / _row_of_entry).
        self._layout_rows = []
        self._entry_rows = {}       # entry index -> list row
        # What each list row shows now (_row_spec), so a reload only touches the rows that
        # changed (#320), and what the icons in them were drawn for.
        self._row_specs = []
        self._listed_from = None    # the state's `entries` that they were made from
        self._listed_beside = None  # and what else (_beside_entries)
        self._edited_listed = False     # a labelled entry is among the unlabelled, because it is being edited
        self._icons = {}            # (action, size, pixel ratio) -> QIcon, for this filling
        self._icons_for = None
        self._unlabelled_only = False   # #322: see set_unlabelled_only
        self._leaving = None            # the key of the shown row while it is being deleted
        self._deleting = False          # a record is being deleted: its row goes visibly (#346)
        self._deletes = False           # and it was asked for in this view
        self._not_chosen = False        # see _rebuild: Enter does nothing (#296)
        self._question = None           # the box that asked for it
        # #373: the rows are being read for the first time, or could not be. Both widgets come with their first use
        self._unready = False
        self.loader = self.reading_note = self.read_again = None
        self.reading_timer = QTimer(self)
        self.reading_timer.setSingleShot(True)
        self.reading_timer.setInterval(max(0, LOADER_AFTER_MS - round(READ_WAIT_S * 1000)))
        self.reading_timer.timeout.connect(self._show_loader)
        # Color the content like the popup always did, and the same wherever it sits.
        self.setStyleSheet(
            f'QLabel, QListWidget, QPlainTextEdit {{ color: {theme.TEXT};'
            f' background: {theme.PAGE_BACKGROUND}; }}'
            'QLabel { background: transparent; }')

        layout = QVBoxLayout(self)
        self._layout = layout
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(theme.px(BODY_SPACING_EM, base))

        self.empty_label = QLabel(translate('correction_popup', 'no recent dictation'))
        self.empty_label.setAlignment(Qt.AlignCenter)
        # Hidden until the history is found empty, so the size computed by the popup is that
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
        if self.state.multi_select:     # click, then Shift+click for a range
            self.list.setSelectionMode(QAbstractItemView.ExtendedSelection)
        # Semantic's selectable row: the row under the pointer is highlighted (ui-design.md).
        self.list.setMouseTracking(True)
        self.list.setStyleSheet(
            f'QListWidget::item {{ height: {self._row_px}px; padding: 0px; border: none; }}'
            f'QListWidget::item:hover {{ background: {theme.ROW_HOVER}; color: {theme.ROW_HOVER_TEXT}; }}'
            f'QListWidget::item:selected {{ background: {theme.SELECTION_BACKGROUND}; color: {theme.TEXT}; }}')
        self.row_glow = RowGlow(self.list)      # #482
        self.list.setItemDelegate(_RowDelegate(base, self.list, self.row_glow))   # session line + header
        self.leaving_rows = LeavingRows(self.list, qcolor(theme.PAGE_BACKGROUND))      # #346
        self.list.ensurePolished()   # the frame width comes from the stylesheet
        self._set_visible_rows(VISIBLE_ROWS)
        layout.addWidget(self.list, 1 if stretch_list else 0)
        # A record's right-click menu (#186), built once; a source without it has none.
        self.record_menu = None
        self._menu_key = None
        if self.state.manages_records:
            self._build_record_menu()

        # What the engine RECOGNISED for the selected entry, read-only, always (#106, maintainer
        # 2026-12-14; until then it was what was last submitted, so a correction could be checked
        # after the fact, user 2026-10-23: whether a row was submitted is now its status icon).
        # The correction box is compared with it. Not focusable: Tab still goes
        # list <-> edit box, and it can never be typed into by mistake. The attribute keeps its
        # old name, `committed`, which the popup, the tests and the docs use.
        # The result box and the correction box share the height the page leaves over, equally
        # (#96): one minimum for both, and a size hint of that minimum (Ignored) so that a
        # parent that gives the panel no extra space sizes both boxes the same.
        box_extra = theme.px(BOX_EXTRA_EM, base)
        box_min = line * BOX_MIN_LINES + box_extra
        self.committed = DiffPlainTextEdit()
        self.committed.setReadOnly(True)
        self.committed.setFocusPolicy(Qt.NoFocus)
        self.committed.setFont(font)
        self.committed.setMinimumHeight(box_min)
        self.committed.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Ignored)
        if stretch_list:       # a fixed height the layout can count on (not Ignored)
            self.committed.setFixedHeight(box_min)
            self.committed.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Fixed)
        self.committed.setStyleSheet(
            f'QPlainTextEdit {{ background: {READONLY_BACKGROUND}; color: {READONLY_TEXT}; }}')
        layout.addWidget(self.committed, 0 if stretch_list else 1)

        self.edit = _TextEdit()
        self.edit.setFont(font)
        self.edit.setMinimumHeight(box_min)
        self.edit.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Ignored)
        if stretch_list:       # a fixed height the layout can count on (not Ignored)
            self.edit.setFixedHeight(box_min)
            self.edit.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Fixed)
        # Tab must move focus to the list; the default would insert a tab character.
        self.edit.setTabChangesFocus(True)
        layout.addWidget(self.edit, 0 if stretch_list else 1)

        # #296: in the place of the two boxes, and as high, for a recording without a text.
        self.waiting_note = None
        self._waits = False             # the row shown is one
        self._readable = True           # and its audio can be read, as far as is known
        if self.state.manages_records:
            self.waiting_note = WaitingNote(font, 2 * self.edit.minimumHeight() + layout.spacing())
            self.waiting_note.hide()
            self.waiting_note.pressed.connect(lambda: self.state.ask_transcribe(self._shown_wav))
            layout.addWidget(self.waiting_note, 1)

        # The recording: [play/pause] [waveform = scrubber] [0:03 / 0:12] [標註]. The play
        # button (inside the timeline) and the label button are NoFocus so Enter never
        # "presses" them by accident.
        self.player = player if player is not None else AudioPlayer(self)
        if self.player.parent() is None:
            self.player.setParent(self)
        self.timeline = AudioTimeline()
        self.timeline.setFont(font)
        self.play_button = self.timeline.play_button
        self.play_button.setToolTip(translate('correction_popup',
                                              'Play / pause this recording'))
        self.verify_button = Button(tr(VERIFY_TEXT), icon='check')
        self.verify_button.setToolTip(tr(VERIFY_TIP))
        self.verify_button.setFocusPolicy(Qt.NoFocus)
        self.recording_row = recording = QHBoxLayout()      # (the popup adds a button to it)
        recording.setSpacing(theme.px(0.5, base))
        recording.addWidget(self.timeline, 1)
        recording.addWidget(self.verify_button)
        layout.addLayout(recording)
        # only now, with the button inside the panel: setVisible(True) on a widget that has no
        # parent yet shows it as a top-level window of its own (#14)
        self.verify_button.setVisible(self.state.can_verify)

        # What the keys do: a table instead of the one-line hint (rc.4).
        self.shortcuts = _ShortcutTable(font)
        self._has_shortcuts = shortcuts
        self.shortcuts.setVisible(shortcuts)
        layout.addWidget(self.shortcuts)
        self.empty_label.setFont(font)
        self._render_icons()

        self.list.currentRowChanged.connect(self._on_row_changed)
        self.list.selectionModel().selectionChanged.connect(self._follow_selection)
        # Enter on the list is taken by eventFilter below. What is left of `itemActivated` is
        # the mouse (a double click on the platforms where that activates).
        self.list.itemActivated.connect(lambda _item: self.submit())
        self.list.itemPressed.connect(self._chosen)
        self.list.installEventFilter(self)
        self.edit.submitted.connect(self.submit)
        self.edit.verified.connect(lambda: self.submit(verified=True))
        self.edit.textChanged.connect(self._text_typed)
        # The diff blocks (#106): the two boxes are compared a moment after the last change of
        # the correction, and at once when a row or a result is put in.
        self._diff_timer = QTimer(self)
        self._diff_timer.setSingleShot(True)
        self._diff_timer.setInterval(theme.DIFF_DEBOUNCE_MS)
        self._diff_timer.timeout.connect(self.update_diff)
        self.edit.textChanged.connect(self._diff_timer.start)
        self.verify_button.clicked.connect(self.label_only)
        self.timeline.playPauseRequested.connect(self.toggle_playback)
        self.timeline.seekRequested.connect(self.player.setPosition)
        self.player.positionChanged.connect(self.timeline.setPosition)
        pace_watch.follow('playhead', self.timeline.waveform, self.player.animation())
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

        self.state.views.add(self)
        self.state.historyChanged.connect(self._history_changed)
        self.state.rowsAdded.connect(self._rows_added)
        self.state.labelChanged.connect(self._label_changed)
        self.state.statusShown.connect(self._show_status)
        self.state.labelGiven.connect(self._light_up)
        self.state.draftTyped.connect(self._draft_typed)
        self.state.recordDeleting.connect(self._record_deleting)
        self.state.waitingChanged.connect(self._show_waiting)
        self.state.readingChanged.connect(self._show_reading)
        self._show_reading()
        self._setup_candidates(candidates)

    # -- the shared state, as the popup and its tests know it ----------------------------------

    @property
    def entries(self):
        return self.state.entries

    @property
    def is_empty(self):
        return self._empty

    # -- size and icons ------------------------------------------------------------------------

    def _set_visible_rows(self, rows):
        """Show exactly `rows` history rows (plus the list's frame); more entries scroll."""
        self._visible_rows = rows
        height = rows * self._row_px + 2 * self.list.frameWidth()
        if getattr(self, '_stretch_list', False):
            self.list.setMinimumHeight(height)      # the list grows from here (#122)
            self.list.setMaximumHeight(QWIDGETSIZE_MAX)
            self.list.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Expanding)
        else:
            self.list.setFixedHeight(height)

    def set_visible_rows(self, rows):
        self._set_visible_rows(rows)

    def visible_rows(self):
        return self._visible_rows

    def row_px(self):
        return self._row_px

    def _render_icons(self):
        """(Re)render the Phosphor icons for the screen the view is on (weight by physical
        size; ui-design.md)."""
        self.shortcuts.refresh_icons()
        self._menu_icons = {}       # rendered again on the next menu (the screen may differ)

    def event(self, event):
        if event.type() == QEvent.DevicePixelRatioChange:
            self._render_icons()
        return super().event(event)

    def showEvent(self, event):
        super().showEvent(event)
        self._render_icons()    # the screen (and so its pixel ratio) is known only now
        self._warm_candidates()
        motion.ask_for_reduced_motion()     # so that the first deletion has an answer
        if self._stale:
            self._stale = False
            self._rebuild()

    def hideEvent(self, event):
        super().hideEvent(event)
        if self.moves_house:
            return
        self.row_glow.clear()   # nothing runs that nobody sees
        self.player.stop()      # a hidden view never keeps talking
        self._set_play_when_read(False)     # nor starts to
        if not self._empty:
            self._keep_draft()  # Esc / Win+Q close, but the edit comes back on the next open

    # -- while the rows are not there (#373) ---------------------------------------------------

    def _show_reading(self):
        """What needs the list is greyed until it is read the first time, and a loader stands in its place when
        that takes long. A reading that failed says so; rows that are known stay."""
        unready = self.state.is_first_reading()
        if unready != self._unready:
            self._unready = unready
            for widget in (self.list, self.committed, self.edit, self.timeline):
                widget.setEnabled(not unready)
            self.verify_button.setEnabled(not unready and not self._waits)
            if unready:
                self.reading_timer.start()
            else:
                self.reading_timer.stop()
                if self.loader is not None:
                    self.loader.hide()
        if self.state.read_failed and self.reading_note is None:
            self._build_reading_note()
        if self.reading_note is not None:
            self.reading_note.setVisible(self.state.read_failed and not unready)
        if unready or self.state.is_unread():
            self.empty_label.hide()
            for widget in self._content_widgets():
                widget.setVisible(unready)

    def _show_loader(self):
        if self.loader is None:
            self.loader = Loader(self.list, tr(READING))
            self.loader.setAccessibleName(tr(READING))
        self.loader.show()
        self.loader.raise_()

    def _build_reading_note(self):
        self.reading_note = Message(text=tr(NOT_READ), variant='warning')
        self.read_again = self.reading_note.add_action(Button(tr(READ_AGAIN), 'primary'))
        self.read_again.setAutoDefault(False)
        self.read_again.clicked.connect(self.state.refresh)
        self.reading_note.hide()
        self._layout.insertWidget(0, self.reading_note)

    # -- showing the history -------------------------------------------------------------------

    def show_history(self, select_newest=True):
        """(Re)build the list from the state; the newest row is selected."""
        self._rebuild(select_newest=select_newest)

    def _history_changed(self):
        if self.isVisible():
            self._rebuild(seen=True)
        else:
            self._stale = True
            self._deleting = False

    def _rows_added(self):
        """The source has more rows at its end, and nothing else is new (a transcript that grows, #218): only
        these are made. The others, the selection, the text box and the place of the list stay."""
        entries, have = self.state.entries, len(self._layout_rows)
        if (not self.isVisible() or self._stale or self._unlabelled_only or not have
                or self.list.count() != have or len(self._entry_rows) != have
                or self._icons_for != self._drawn_for()):
            self._history_changed()
            return
        self.leaving_rows.finish()
        rows = [('entry', index, False) for index in range(have, len(entries))]
        self._layout_rows = self._layout_rows + rows
        self._entry_rows.update((index, index) for _kind, index, _extra in rows)
        specs = [self._row_spec(*row) for row in rows]
        self._row_specs = self._row_specs + specs
        self._listed_from = entries
        for spec in specs:
            self.list.addItem(self._make_item(spec))
        self.listed.emit()

    def set_unlabelled_only(self, on):
        """「只看還沒標註的」 (#322): list only the entries without a label (GIVEN_LABELS), and a
        continuous session whole while one of its segments has none (#344). The selected one also
        stays while a correction is being typed in it. Not kept or stored."""
        if on == self._unlabelled_only:
            return
        self._unlabelled_only = on
        if not on:
            self.empty_label.setText(translate('correction_popup', 'no recent dictation'))
        self._rebuild(switched=True)

    def _rebuild(self, select_newest=False, labelled_now=None, switched=False, seen=False):
        """Fill the list from the state. The selected entry stays selected (it may shift down a
        row) and its text box is left exactly as it is, so an edit in progress is never
        overwritten; only if nothing was selected, or `select_newest`, is the newest selected.
        A selected entry that leaves the list (deleted, labelled with only the unlabelled listed,
        pushed out by the limit) hands the selection on (next_listed), and the list stays where it
        stands (#327), or moves as little as shows the new one and the one above it (#392).
        `labelled_now`: the entry whose label has just been written. With only the unlabelled
        listed, a selection handed on goes to an entry without a label, and the one just labelled
        hands on also when its session keeps its row (#344). `switched`: 「只看還沒標註的」 was just
        turned.

        In the dictation history, a selection that is handed on without the user's doing in this view is not
        what they mean with the next Enter (#296): that does nothing until they select a row, or click in the
        list or the box. Typing is no choice, it may have been meant for the entry that went. The same for an
        entry that comes into the empty list while the user looks at it (`seen`): their Enter was to close the
        window (#398)."""
        # #373: a label given while only the unlabelled are listed takes rows away and changes nothing else,
        # so what is listed is filtered on, and only rows that changed are described anew
        goes_on = (labelled_now is not None and self._unlabelled_only and not self._stale
                   and self._listed_from is self.state.entries and not select_newest
                   and self._icons_for == self._drawn_for())
        # nearly always it is this one row, and all the others are unlabelled: then none of them is looked at
        one = self._only_row_to_go(labelled_now) if goes_on else None
        self._stale = False    # so that showEvent does not fill the list a second time
        self._follow_seed()     # before the selection moves and keeps the box as a draft
        self.leaving_rows.finish()
        # Only a deletion is animated (#346). Until the next entry is on the screen a label would take
        # 4 to 7 ms of 80 longer (10,000 entries, 2026-12-25), and labelling must not get slower.
        goes, self._deleting = self._deleting and not select_newest, False
        entries = self.state.entries
        row = self.list.currentRow()
        selected = self._leaving or (
            self._shown_wav if 0 <= row or self._unlabelled_only else None)
        self._leaving = None
        was_empty = self._empty
        old_layout, old_specs = self._layout_rows, self._row_specs
        top = self.list.verticalScrollBar().value()
        in_view = self.list.currentItem() is not None and self.list.viewport().rect().contains(
            self.list.visualItemRect(self.list.currentItem()).center())
        moved = None if goes_on or switched else self._moved_on(entries)
        layout = old_layout if goes_on else moved[0] if moved else self.state.layout()

        def unlabelled(index):
            return self.state.statuses.get(entries[index][0]) not in GIVEN_LABELS

        if one is not None:
            layout = old_layout[:one] + old_layout[one + 1:]
        elif self._unlabelled_only:
            self._edited_listed = False

            def listed(index):
                wav = entries[index][0]
                if unlabelled(index):
                    return True
                edited = wav == selected and wav != labelled_now and wav in self.state.drafts
                self._edited_listed |= edited
                return edited
            layout = filtered_layout(layout, unlabelled, listed)
        self._empty = not layout
        if self._unlabelled_only:       # else the source's own text stays (逐字稿 sets one)
            self.empty_label.setText(translate('correction_popup', 'no recent dictation')
                                     if not entries else
                                     translate('correction_popup', 'everything here has a label'))
        self.empty_label.setVisible(self._empty and not self.state.is_unread())
        for widget in self._content_widgets():
            widget.setVisible(not self._empty)
        self.list.blockSignals(True)     # do not let a row change reset the text box
        self._layout_rows = layout
        self._entry_rows = {value: row for row, (kind, value, _extra)
                            in enumerate(self._layout_rows) if kind == 'entry'}
        self._listed_from = entries
        if one is not None:
            specs = old_specs[:one] + old_specs[one + 1:]
        elif goes_on:
            specs = self._specs_left(old_layout, old_specs, layout)
        elif moved:
            specs = moved[1]
        else:
            specs = [self._row_spec(*row) for row in layout]
        # Comparing thousands of rows that come or go costs more than making all new. Where the
        # recordings stay whole (#344) few do, and those that stay are cheaper kept.
        if switched and abs(len(specs) - len(self._row_specs)) > len(specs) // 10:
            self._icons_for = None
        wavs = [wav for wav, _ in entries]
        self._listed_beside = self._beside_entries(wavs)
        listed_keys = {wavs[index]: index for index in self._entry_rows}
        gap = self._rows_that_go(listed_keys) if goes else None
        if one is not None:
            self.list.takeItem(one)
            self._row_specs = specs
        else:
            self._fill_list(specs, *moved[2:] if moved else ())
        follow =selected is not None and not select_newest and not was_empty
        keep = follow and selected in listed_keys and not (
            self._unlabelled_only and selected == labelled_now)
        # what a selection goes to, if there is one
        wanted = listed_keys
        if self._unlabelled_only and (one is None or self._sessions_listed(layout)):
            wanted = {wav: index for wav, index in listed_keys.items() if unlabelled(index)}
        after = None
        if follow and not keep:
            order = [s[1] for s in old_specs if s[0] == 'entry']
            sessions = self._sessions_of(old_layout, old_specs)
            after = (next_listed(order, selected, wanted, sessions)
                     or next_listed(order, selected, listed_keys, sessions))
        if keep or after is not None:
            self._stay_at(old_specs, top)
        if keep:
            current = self._row_of_entry(listed_keys[selected])
            self.list.setCurrentRow(current)
            if in_view:     # a list the user has scrolled away from the selection does not move
                self.list.scrollToItem(self.list.item(current))
        self.list.blockSignals(False)
        self.listed.emit()
        if self._empty:
            if entries:
                self._let_go()
            return
        if keep:
            if self._shown_wav is None:     # its deletion failed (#354): show it again, with its draft
                self._on_row_changed(current)
            self._show_what_is_sent()       # a segment may have come to the session
            self._show_waiting()            # and the row its text
            self._close_gap(gap, listed_keys)
            return
        entry = (listed_keys[after] if after is not None
                 else min((wanted or listed_keys).values()))
        target = self._row_of_entry(entry)
        self.list.setCurrentRow(-1)
        self.list.setCurrentRow(target)     # fires _on_row_changed to fill the box
        if after is None:
            self.list.scrollToTop()         # the newest, with its session's header in sight
        else:                               # what comes after it is in sight too (#392)
            above = next((r for r in range(target - 1, -1, -1) if layout[r][0] == 'entry'), None)
            if above is not None and target - above < self._visible_rows:
                self.list.scrollToItem(self.list.item(above))
        self.list.scrollToItem(self.list.item(target))
        # the signal fires only on a change: fill by hand when that row was already current
        if self._shown_wav != wavs[entry] or select_newest:
            self._on_row_changed(target)
        if ((follow or (seen and was_empty)) and self.state.manages_records
                and not (self._deletes or labelled_now or switched)):
            self._not_chosen = True
            self.edit.viewport().installEventFilter(self)
        self._close_gap(gap, listed_keys)

    @staticmethod
    def _sessions_of(layout, specs):
        """{key: session id} of the entries in continuous recordings, from the rows of a list."""
        sessions, session = {}, None
        for row, spec in zip(layout, specs):
            if row[0] == 'header':
                session = row[1]
            elif spec[4]:
                sessions[spec[1]] = session
        return sessions

    # Rows that leave go visibly (#346). The list is always in its final state first; what moves is a
    # picture over it (LeavingRows).

    def _rows_that_go(self, listed):
        """Before the list is filled again: take the picture of the rows in view whose entries are not
        in `listed` any more, one block with its session's header when that goes too. Returns the
        entries that stay next to it, for _close_gap: [(key, how far its row is from the block)].
        None when nothing in view goes."""
        view, specs = self.list.viewport(), self._row_specs
        if not self.list.count() or not view.isVisible() or motion.motion_reduced():
            return None

        def goes(row):
            return specs[row][0] == 'entry' and specs[row][1] not in listed

        def y(row):
            return self.list.visualItemRect(self.list.item(row)).top()
        first = max(0, self.list.indexAt(QPoint(0, 0)).row())
        last = self.list.indexAt(QPoint(0, view.height() - 1)).row()
        last = last if last >= 0 else len(specs) - 1
        gone = [row for row in range(first, last + 1) if goes(row)]
        if not gone or not all(goes(row) for row in range(gone[0], gone[-1] + 1)):
            return None
        start, stop = gone[0], gone[-1] + 1
        while stop < len(specs) and goes(stop):         # out of view, but of the same block
            stop += 1
        while start > 0 and goes(start - 1):
            start -= 1
        if start > 0 and specs[start - 1][0] == 'header' and not (
                stop < len(specs) and specs[stop][0] == 'entry' and specs[stop][4]):
            start -= 1                                  # none of its rows is left
        top, bottom = y(start), y(stop - 1) + self._row_px
        beside = []
        for rows, edge in ((range(stop, len(specs)), bottom), (range(start - 1, -1, -1), top)):
            row = next((row for row in rows if specs[row][0] == 'entry' and specs[row][1] in listed), None)
            if row is not None:
                beside.append((specs[row][1], y(row) - edge))
        self.leaving_rows.take(top, bottom)
        return beside

    def _close_gap(self, beside, listed):
        """The list is in its final state: let the rows of _rows_that_go leave, unless it did more
        than close their gap."""
        question, self._question = self._question, None
        if not beside:
            return
        gaps = {self.list.visualItemRect(self.list.item(self._row_of_entry(listed[key]))).top() - far
                for key, far in beside}
        if len(gaps) == 1:
            self.leaving_rows.play(gaps.pop(), wait_for=question)

    def _stay_at(self, old_specs, top):
        """Put the list, just filled again, where it stood with row `top` of `old_specs` first:
        what came or went above it moves the scroll value with it, the rest does not (#327).
        Where rows from `top` on went together with rows above it (a whole session, #344), the
        first row left of them is at the top."""
        if top > 0:
            old_top = top
            rows = {spec[1]: row for row, spec in enumerate(self._row_specs) if spec[0] == 'entry'}
            for row in range(min(top, len(old_specs)) - 1, -1, -1):     # the nearest one above
                spec = old_specs[row]
                if spec[0] == 'entry' and spec[1] in rows:
                    top += rows[spec[1]] - row
                    break
            for row in range(old_top, len(old_specs)):      # the nearest one from there on
                spec = old_specs[row]
                if spec[0] == 'entry' and spec[1] in rows:
                    header_in_view = row > old_top and old_specs[row - 1][0] == 'header'
                    top = min(top, rows[spec[1]] - header_in_view)
                    break
        self.list.doItemsLayout()           # the scroll bar's range is that of the new rows
        self.list.verticalScrollBar().setValue(top)

    def _let_go(self):
        """Nothing is listed: no row's text or sound stays behind (its draft is kept already)."""
        self._shown_wav = None
        self._audio_token += 1          # an answer still on its way is dropped
        self._clip_wanted[0] = 0
        self._clip_awaited = False
        self._set_play_when_read(False)
        self.player.stop()
        self.player.clearSource()

    def _content_widgets(self):
        """Everything but the empty-state message."""
        widgets = [self.list, self.timeline]
        widgets += [self.waiting_note] if self._waits else [self.committed, self.edit]
        if self.state.can_verify:
            widgets.append(self.verify_button)
        if self._has_shortcuts:
            widgets.append(self.shortcuts)
        return widgets

    def _show_waiting(self):
        """The message in the place of the two boxes when the row shown has no text yet (#296), else the
        boxes. Its audio plays all the same."""
        if self.waiting_note is None:
            return
        waits = self._shown_wav is not None and self.state.is_waiting(self._shown_wav)
        if waits:
            self.waiting_note.show_facts(self.state.waiting_facts(self._shown_wav), self._readable)
        if waits == self._waits:
            return
        if waits and self.edit.hasFocus():
            self.list.setFocus()        # so that the arrow keys go on
        self._waits = waits
        self.verify_button.setEnabled(not waits)
        boxes, note = (self.committed, self.edit), (self.waiting_note,)
        for widget in boxes if waits else note:     # first: with both there the window would grow
            widget.hide()
        for widget in note if waits else boxes:
            widget.setVisible(not self._empty)

    def _set_readable(self, readable):
        self._readable = readable
        self._show_waiting()

    def unlabelled_count(self):
        """How many entries of the history have no label (GIVEN_LABELS)."""
        entries = self.state.entries
        statuses = map(self.state.statuses.get, map(itemgetter(0), entries))    # (at each label: no Python loop)
        return len(entries) - sum(map(GIVEN_LABELS.__contains__, statuses))

    def _label_changed(self, wav):
        self.leaving_rows.finish()
        if wav == self._shown_wav:
            self._follow_seed()
        if self._unlabelled_only:           # the row may leave the list, or come back
            if not self.isVisible():
                self._stale = True
                return
            if wav == self._shown_wav:
                self._keep_draft()          # what was submitted is no draft any more
            labelled = self.state.statuses.get(wav) in GIVEN_LABELS
            self._rebuild(labelled_now=wav if labelled else None)
            return
        self._show_status({wav})
        self.listed.emit()
        # the top box is the recognition, which a label does not change (#106)

    def _show_status(self, keys):
        """Draw the status of these entries again, where it is another one."""
        rows = [row for row, spec in enumerate(self._row_specs) if spec[0] == 'entry' and spec[1] in keys]
        for row in rows:
            spec = self._row_specs[row]
            action = self.state.shown_status(spec[1])
            if action != spec[3]:
                self._set_status(self.list.item(row), action)
                self._row_specs[row] = spec[:3] + (action,) + spec[4:]

    def _light_up(self, key):
        """The row of `key`, where it is listed, lights up once (#482)."""
        row = next((row for row, spec in enumerate(self._row_specs) if spec[0] == 'entry' and spec[1] == key), None)
        if row is not None:
            self.row_glow.start(self.list.model().index(row, 0))

    def _entries_wav(self, row):
        """The wav of list row `row`; None for a header (or no such row)."""
        entry = self._entry_at(row)
        return self.state.entries[entry][0] if entry is not None else None

    # A list row is an entry or a session header; the rest of the view thinks in entry indexes
    # (state.entries), so rows are translated here and only here.

    def _entry_at(self, row):
        """The entry index shown at list row `row`; None for a header or an unknown row."""
        if 0 <= row < len(self._layout_rows) and self._layout_rows[row][0] == 'entry':
            return self._layout_rows[row][1]
        return None

    def _row_of_entry(self, entry):
        return self._entry_rows[entry]

    def _current_entry(self):
        """The selected entry's index, -1 when nothing (or no entry) is selected."""
        entry = self._entry_at(self.list.currentRow())
        return -1 if entry is None else entry

    # -- selection / playback ------------------------------------------------------------------

    def _chosen(self, *_item):
        self._not_chosen = False

    def _follow_selection(self, added, _removed):
        """The text box, and so the correction, belongs to the row that is marked. A screen reader marks a row
        and leaves the current one where it was (#442); the mouse, the keys and setCurrentRow move that one
        first, so there is nothing to do for them. Nor when rows were only taken out: moving the current row
        inside a Ctrl+click would mark the clicked one again."""
        if added.isEmpty() or self.list.signalsBlocked():       # blocked: _rebuild
            return
        marked = self.list.selectedIndexes()
        if len(marked) == 1 and marked[0].row() != self.list.currentRow():
            self.list.setCurrentRow(marked[0].row())

    def _on_row_changed(self, row):
        self._chosen()         # (_rebuild takes it back)
        entries = self.state.entries
        if 0 <= row < len(self._layout_rows) and self._layout_rows[row][0] == 'header':
            # A header is never selected (it is not selectable); should a key or a click land
            # on it anyway, the session's top row is what the user meant.
            self.list.setCurrentRow(row + 1)
            return
        row = self._entry_at(row)
        if row is not None:
            # An edit in progress is never lost (user, 2026-12-05): it is kept as the old
            # row's draft and comes back when that row is selected again.
            self._keep_draft()
            wav, indexed = entries[row]
            self._loading = True
            try:
                self._seed_shown = self._seed_text(wav, indexed)
                self.edit.setPlainText(self.state.drafts.get(wav, self._seed_shown))
            finally:
                self._loading = False
            self._shown_wav = wav
            self.edit.moveCursor(QTextCursor.End)
            self._readable = True
            self._load_audio(row)
            self._show_waiting()
            self._show_recognised(row)
            self._show_what_is_sent()

    def _seed_text(self, wav, indexed):
        """What the correction box starts with for a row that has no draft: what was last
        submitted for it, else the recognition (#106: the top box shows the recognition, so a
        submitted correction stays visible below it, with its marks, after a restart too)."""
        return self.state.committed.get(wav) or self.state.display_text(wav, indexed)

    def _follow_seed(self):
        """The label or the recognition of the row shown may have changed (#350). A box that still
        holds what the row started with, untouched, takes the new start: kept as it is, the old
        text would become a draft that nobody typed, and be sent as one. Typed text stays."""
        wav = self._shown_wav
        row = next((i for i, (w, _text) in enumerate(self.state.entries) if w == wav), None)
        if wav is None or row is None:
            return
        old, self._seed_shown = self._seed_shown, self._seed_text(wav, self.state.entries[row][1])
        text = self.edit.toPlainText().strip()
        if text != self._seed_shown.strip():
            if (old == self._seed_shown or text != old.strip()
                    or wav in self.state.drafts):       # typed under a mark, see _draft_of_a_mark
                return
            self._loading = True
            try:
                self.edit.setPlainText(self._seed_shown)
            finally:
                self._loading = False
            self.edit.moveCursor(QTextCursor.End)
            self._show_recognised(row)
        if not self._draft_of_a_mark(wav):
            self.state.drafts.pop(wav, None)    # what was submitted is no draft any more

    def _draft_of_a_mark(self, wav):
        """Whether `wav` has a draft that was there when it was marked 「這段沒有說話」. Then the draft
        stays, also when it is the recognised text: the mark hides the correction it differs from, and
        undoing the mark brings that one back. Without such a draft the recognised text is only what
        the mark shows, and no draft: a letter was typed and undone (#361)."""
        return (wav in self.state.drafts and self.state.is_silent(wav)
                and wav in self.state.drafts_before_mark)

    def _keep_draft(self):
        """Remember the text box as the draft of the row it belongs to, unless it holds nothing
        new: what the box starts with (the last submitted text, else the transcript itself), or
        nothing at all."""
        wav = self._shown_wav
        if wav is None:
            return
        text = self.edit.toPlainText()
        seed = next((self._seed_text(w, t) for w, t in self.state.entries if w == wav), None)
        unchanged = {(seed or '').strip(), ''}
        if text.strip() in unchanged:
            if text.strip() and self._draft_of_a_mark(wav):
                self.state.drafts[wav] = text
            else:
                self.state.drafts.pop(wav, None)
        else:
            self.state.drafts[wav] = text

    def has_draft_in_view(self):
        """Whether a correction is being typed here: on screen, and not submitted. The shown row's,
        or that of another listed one (#355): a draft is in memory only, so the end of the program
        loses it, whichever row is selected."""
        if not self.isVisible():
            return False
        drafts = self.state.drafts
        # for the others: a text that was sent since is no draft, though the box has not let go of it
        return self._shown_wav in drafts or any(
            key in drafts and drafts[key].strip() != (self._seed_text(key, indexed) or '').strip()
            for key, indexed in self.state.entries)

    def _text_typed(self):
        """Every keystroke: the draft goes into the shared state and shows in the other view."""
        self._close_candidates()
        if self._loading or self._shown_wav is None:
            return
        self.state.drop_undone_picks(self._shown_wav, self.edit.toPlainText())
        self._keep_draft()
        self.state.draftTyped.emit(self._shown_wav, self.edit.toPlainText(), self)

    def _draft_typed(self, wav, text, source):
        """Another view's edit of the row this one shows."""
        if source is self or wav != self._shown_wav or text == self.edit.toPlainText():
            return
        self._loading = True
        try:
            self.edit.setPlainText(text)
        finally:
            self._loading = False
        self.edit.moveCursor(QTextCursor.End)

    def _step_row(self, step):
        """Alt+Up / Alt+Down in the text box: select the row above / below; the keyboard
        stays in the text box."""
        row = self.list.currentRow() + step
        while 0 <= row < len(self._layout_rows) and self._layout_rows[row][0] == 'header':
            row += step
        if not self._empty and 0 <= row < len(self._layout_rows):
            self.list.setCurrentRow(row)
            self.edit.setFocus()

    def _load_audio(self, row):
        """Ask the source for row's audio; what it hands back (now or later) is pointed at by
        the player (stopping whatever played) and drawn as the waveform. No audio, or an
        unreadable file, shows a message in the timeline instead.

        Only the latest request may answer: a source can call back after the user has moved to
        another row (or back to this one), and that answer is dropped. Until it comes there is
        nothing to play: never the row before."""
        self._audio_token += 1
        token = self._clip_wanted[0] = self._audio_token
        self._clip_awaited = True
        self._set_play_when_read(False)
        self.state.load_audio(
            self.state.entries[row][0],
            lambda key, data, message: self._audio_ready(token, key, data, message))
        if self._clip_awaited:
            self.player.stop()
            with QSignalBlocker(self.player):       # the drawing goes a little later, see BLANK_AFTER_MS
                self.player.clearSource()
            if not self._blank_timer.isActive():    # rows passed quickly do not put it off for ever
                self._blank_timer.start()

    def _blank_timeline(self):
        """The shown row's clip takes its time: do not draw the one of the row before any longer."""
        if self._clip_awaited:
            self.timeline.setDuration(0)
            self.timeline.setPeaks([])
            self.timeline.setMessage('')

    def _clip_arrived(self):
        """The shown row's answer is here. Whether play was pressed while it was awaited."""
        play = self._play_when_read
        self._clip_awaited = False
        self._blank_timer.stop()
        self._set_play_when_read(False)
        return play

    def _audio_ready(self, token, key, data, message):
        """A source's answer for `key`, as load_audio describes it."""
        if token != self._audio_token or key != self._shown_wav:
            return
        if isinstance(data, (str, ClipFile)):       # the row goes on waiting, for _clip_ready
            clip = ClipFile((data,)) if isinstance(data, str) else data
            self._clip_reading = _clip_pool().submit(
                CorrectionPanel._read_clip, clip, token, self._clip_wanted, self._clip_relay)
            return
        play = self._clip_arrived()
        if data is None:
            self.player.clearSource()
        else:
            samples, rate = data if isinstance(data, audio_clip.Original) else (None, PCM_RATE)
            self.player.setPcm(bytes(data) if samples is None else samples.tobytes(), rate,
                               1 if samples is None else samples.shape[1], label=key)
            message = message or ''
        self._set_readable(self.player.source() is not None)
        self.timeline.setPeaks(waveform_peaks(self.player.samples()))
        self.timeline.setMessage(message)
        if play and self.player.source() is not None:
            self.player.play()

    @staticmethod
    def _read_clip(file, token, wanted, relay):
        """Worker thread: it holds no widget (pyside-pitfalls.md rule 3). Everything that asks the disk or
        grows with the clip's length is done here."""
        if wanted[0] != token:
            return              # the user has moved on while this one waited its turn
        path = clip = None
        try:
            path = file.path()
            if path is not None:
                samples, rate = audio_clip.read_original(path)
                clip = samples.tobytes(), rate, samples.shape[1], waveform_peaks(samples[:, 0])
        except Exception as error:      # unreadable, or a bug: the row says so, the thread lives on
            print(f'correction popup: {error}')
        relay.deliver((token, path, clip))

    def _clip_ready(self, answer):
        token, path, clip = answer
        if token != self._audio_token or self._shown_wav is None:
            return              # the newest row wins, and a deleted one shows nothing
        play = self._clip_arrived()
        if clip is None:
            self.player.clearSource()
            self._set_readable(False)
            self.timeline.setPeaks([])
            self.timeline.setMessage(tr(MISSING_AUDIO if path is None else UNREADABLE_AUDIO))
            return
        pcm, rate, channels, peaks = clip
        self.player.setPcm(pcm, rate, channels, label=path)
        self.timeline.setPeaks(peaks)
        self.timeline.setMessage('')
        if play:
            self.player.play()

    def _set_play_when_read(self, on):
        """Remember (or forget) that play was pressed before the clip was there; the button shows
        the pause icon meanwhile, so the press is seen and a second one takes it back."""
        if on != self._play_when_read:
            self._play_when_read = on
            self.timeline.setPlaying(on)

    def _on_player_error(self, error):
        print(f'correction popup: {error}')
        if self.player.source() is not None:    # loaded fine, so the output failed
            self.timeline.setMessage(tr(NO_AUDIO_OUTPUT))

    def _show_recognised(self, row):
        """Fill the read-only box with what was recognised for entry `row`, always (#106): the
        recognition itself, never a draft or a submitted edit (those are the correction box's);
        whether the row was submitted is its status icon. Then compare."""
        if 0 <= row < len(self.state.entries):
            key, listed = self.state.entries[row]
            self.committed.setPlainText(self.state.recognised_text(key, listed))
            self.update_diff()

    def diff_pending(self):
        """Whether a change of the correction is waiting for its comparison."""
        return self._diff_timer.isActive()

    def update_diff(self):
        """Compare the recognised text (top) with the correction box and give each box its blocks
        (#106): the top one what was removed, the bottom one what was added. Nothing is marked
        while the texts are the same, so an untouched entry shows no marks."""
        self._diff_timer.stop()
        removed, added = text_diff.diff_ranges(self.committed.toPlainText(),
                                               self.edit.toPlainText())
        self.committed.set_diff(removed, theme.DIFF_DELETED_BACKGROUND)
        self.edit.set_diff(added, theme.DIFF_INSERTED_BACKGROUND)

    def toggle_playback(self):
        """Play / pause the selected recording (the timeline's button)."""
        if self._empty or not self.play_button.isEnabled():
            return
        if self._clip_awaited:
            self._set_play_when_read(not self._play_when_read)
        elif self.player.playbackState() == AudioPlayer.PlayingState:
            self.player.pause()
        else:
            self.player.play()

    # -- finishing -----------------------------------------------------------------------------

    def _record(self, wav, original, new, verified, strong):
        """state.record with the candidates picked on the way (#242), which are done with once the
        label is written. May raise OSError; the picks then wait for the next try."""
        choices = [choice for _before, choice in self.state.picks.get(wav, ())]
        extra = {'choices': choices} if choices and new != original.strip() else {}
        action = self.state.record(wav, original, new, verified, strong, **extra)
        self.state.picks.pop(wav, None)
        return action

    def label_only(self):
        """The 標註 (check) button: record a strong label for the selected row, but neither paste nor
        close — the user may be going through several rows (user, 2026-10-23). Changed
        text is an edit; unchanged text is verified. An emptied box records nothing."""
        self.state.before_submit()
        row = self._current_entry()
        if self._empty or not self.state.can_verify or not (0 <= row < len(self.state.entries)):
            return
        wav, indexed = self.state.entries[row]
        original = self.state.display_text(wav, indexed)
        new = self.edit.toPlainText().strip()
        if not new:
            return
        try:
            action = self._record(wav, original, new, True, True)
        except OSError as e:
            print(f'correction popup: could not record the label: {e}')
            return
        if action is None:
            return
        self.state.sent_before.setdefault(wav, self._seed_text(wav, indexed).strip())
        self.state.set_label(wav, action, new if action == 'edit' else original)
        self.edit.setFocus()

    # -- a record's right-click menu (#186) ----------------------------------------------------

    def _build_record_menu(self):
        """The menu, built once: 「這段沒有說話」, 「不要用於訓練」, a separator, 「刪除這筆的聲音與
        文字」. Its texts follow the record it is opened on (_prepare_record_menu). Opened by a
        right click on a row, or by the keyboard's menu key / Shift+F10 on the selected one."""
        from PySide6.QtGui import QAction
        from whispernib.ui.widgets.danger_menu import DangerMenu
        self._menu_icons = {}
        menu = DangerMenu(self)
        menu.setObjectName('correction_record_menu')
        self.no_speech_action = QAction(menu)
        self.no_speech_action.triggered.connect(lambda _checked=False: self._menu_no_speech())
        self.exclude_action = QAction(menu)
        self.exclude_action.triggered.connect(lambda _checked=False: self._menu_exclude())
        self.delete_action = QAction(tr(MENU_DELETE), menu)
        self.delete_action.triggered.connect(lambda _checked=False: self._menu_delete())
        menu.addAction(self.no_speech_action)
        menu.addAction(self.exclude_action)
        menu.addSeparator()
        menu.addAction(self.delete_action)
        menu.set_danger(self.delete_action)     # it cannot be undone (#327)
        self.only_this_action = QAction(tr(MENU_ONLY_THIS), menu)       # #321
        self.only_this_action.triggered.connect(lambda _checked=False: self._menu_only_this())
        self.only_this_separator = menu.insertSeparator(self.no_speech_action)
        menu.insertAction(self.only_this_separator, self.only_this_action)
        self.record_menu = menu
        self.list.setContextMenuPolicy(Qt.CustomContextMenu)
        self.list.customContextMenuRequested.connect(self._record_menu_requested)

    def _menu_icon(self, kind):
        """The menu entry's Phosphor icon (icons.menu_icon: the menu's size and text colour)."""
        if kind not in self._menu_icons:
            from whispernib import icons
            self._menu_icons[kind] = icons.menu_icon(
                MENU_ICONS[kind], self.record_menu,
                theme.ERROR_TEXT if kind == 'delete' else None)
        return self._menu_icons[kind]

    def _prepare_record_menu(self, key):
        """Set the entries for `key`: undo instead of do for a record marked 「這段沒有說話」 or
        excluded; 「這段沒有說話」 is greyed for an excluded record (it would record no label)."""
        self._menu_key = key
        excluded = self.state.is_excluded(key)
        silence = self.state.statuses.get(key) == SILENCE_ACTION
        kind = 'undo_no_speech' if silence else 'no_speech'
        self.no_speech_action.setText(tr(MENU_UNDO_NO_SPEECH if silence else MENU_NO_SPEECH))
        self.no_speech_action.setIcon(self._menu_icon(kind))
        waits = self.state.is_waiting(key)      # nothing to label, or to keep out, until it has a text
        self.no_speech_action.setEnabled(not excluded and not waits)
        self.exclude_action.setEnabled(not waits)
        self.exclude_action.setText(tr(MENU_INCLUDE if excluded else MENU_EXCLUDE))
        self.exclude_action.setIcon(self._menu_icon('include' if excluded else 'exclude'))
        segment = self._sends_whole(key)
        self.only_this_action.setVisible(segment)
        self.only_this_separator.setVisible(segment)
        if segment:
            self.only_this_action.setIcon(self._menu_icon('only_this'))
        self.delete_action.setText(tr(MENU_DELETE))
        self.delete_action.setIcon(self._menu_icon('delete'))

    def _record_menu_requested(self, pos):
        """A right click at `pos` (viewport coordinates) or the keyboard's menu key: the row under
        the pointer, else the selected one, is selected and its menu opens there."""
        index = self.list.indexAt(pos)
        row = index.row() if index.isValid() else self.list.currentRow()
        key = self._entries_wav(row)
        if key is None or self._empty:
            return
        if row != self.list.currentRow():
            self.list.setCurrentRow(row)
        if not index.isValid():
            pos = self.list.visualItemRect(self.list.item(row)).center()
        self.open_record_menu(key, self.list.viewport().mapToGlobal(pos))

    def open_record_menu(self, key, global_pos):
        """Open the menu for the record `key` at `global_pos` (without blocking)."""
        if self.record_menu is None:
            return
        self._prepare_record_menu(key)
        self.record_menu.popup(global_pos)

    def _original_of(self, key):
        for wav, indexed in self.state.entries:
            if wav == key:
                return self.state.display_text(wav, indexed)
        return None

    # A new dictation can push the menu's row past the list's limit while the menu is open. Then its
    # entries do nothing; only the deletion, which asks first, still finds the record by its key.

    def _menu_only_this(self):
        """Send the segment the menu was opened on, which need not be the selected one any more."""
        row = next((row for row in range(self.list.count())
                    if self._entries_wav(row) == self._menu_key), None)
        if self._menu_key is None or row is None:
            return
        if row != self.list.currentRow():
            self.list.setCurrentRow(row)
        self.submit(only_this=True)

    def _menu_no_speech(self):
        key = self._menu_key
        original = self._original_of(key)
        if original is None:
            return
        on = self.state.statuses.get(key) != SILENCE_ACTION
        self.state.set_no_speech(key, original, on)

    def _menu_exclude(self):
        key = self._menu_key
        if self._original_of(key) is None:      # and is_excluded does not know it any more
            return
        self.state.set_excluded(key, not self.state.is_excluded(key))

    def _menu_delete(self):
        if self._menu_key is not None:
            self.delete_record(self._menu_key)

    def ask_delete(self):
        """The confirmation before a delete; True to go on. A themed Modal (ui-design.md)."""
        from whispernib.ui.widgets.modal import ACCEPT, REJECT, Modal
        box = Modal(tr(DELETE_TITLE), tr(DELETE_TEXT), self.window())
        box.add_action(tr(DELETE_NO), REJECT)
        box.add_action(tr(DELETE_YES), ACCEPT, primary=True, variant='red')
        try:
            return box.exec() == Modal.Accepted
        finally:
            self._question = box        # it still fades out: the row goes after that (#346)
            box.dispose()

    def delete_record(self, key):
        """Ask, then delete the record `key`'s audio and text. True when it was deleted."""
        try:
            if not self.ask_delete():
                return False
            self._deletes = True
            self.state.delete(key)
        except OSError as e:
            print(f'correction popup: could not delete the record: {e}')
            error_log.report(e, stage=error_log.RECORD_DELETE)      # #354: it is still in the list
            return False
        finally:
            self._question, self._deletes = None, False
        return True

    def _record_deleting(self, key):
        """The record shown here is going: let go of its audio and its text box."""
        self._deleting = True
        if self._shown_wav == key:
            self._keep_draft()          # it may not go (#354)
            self._leaving = key         # the rebuild to come hands the selection on from here
            self.player.clearSource()
            self._shown_wav = None
            self._clip_wanted[0] = 0
            self._clip_awaited = False
            self._set_play_when_read(False)
            if self._clip_reading is not None:      # #247: the worker may have the file open
                from concurrent.futures import wait
                wait([self._clip_reading], CLIP_READ_WAIT_S)

    def selected_keys(self):
        """The keys of the selected rows, in list order (headers are never selected). One key
        for a single-select source; empty when nothing is selected."""
        keys = []
        for row in range(self.list.count()):
            if self.list.item(row).isSelected():
                key = self._entries_wav(row)
                if key is not None:
                    keys.append(key)
        return keys

    def _row_spec(self, kind, value, extra):
        """Everything that the list row of one layout() row shows: ('header', text) or
        ('entry', key, label, status, grouped)."""
        if kind == 'header':
            return ('header', session_header(value, extra))
        key, text = self.state.entries[value]
        label = self.state.row_label(key, self.state.display_text(key, text))
        return ('entry', key, label, self.state.shown_status(key), bool(extra))

    def _only_row_to_go(self, wav):
        """The list row of `wav`, which has a label now, when no other row changes by that: it is no part of
        a continuous recording, and no labelled entry is listed because it is being edited. Else None."""
        if self._edited_listed or self.state.multi_select or self.list.count() != len(self._row_specs):
            return None
        rows = (self.list.currentRow(), *range(len(self._row_specs)))       # nearly always the first look
        row = next((row for row in rows if self._row_specs[row:row + 1] and self._row_specs[row][0] == 'entry'
                    and self._row_specs[row][1] == wav), None)
        return None if row is None or self._row_specs[row][4] else row

    @staticmethod
    def _sessions_listed(layout):
        """Whether a continuous recording is listed: whole, so also those of its rows that have a label."""
        return any(row[0] == 'header' for row in layout)

    def _specs_left(self, old_layout, old_specs, layout):
        """The _row_spec of each row of `layout`, which is `old_layout` without some of its rows: the old
        ones, but for a status or a header's count that changed."""
        shown, specs = self.state.shown_status, []
        for old, spec in zip(old_layout, old_specs):
            if len(specs) == len(layout):
                break
            row = layout[len(specs)]
            if row[:2] != old[:2]:
                continue                # it is gone
            if row != old or (row[0] == 'entry' and spec[3] != shown(spec[1])):
                spec = self._row_spec(*row)
            specs.append(spec)
        return specs

    def _beside_entries(self, wavs):
        """What else than the entries the rows of the dictation history come from, but for the labels."""
        if self.state.manages_records:
            return list(map(self.state.sessions.get, wavs)), dict(self.state.waiting)
        return None

    def _moved_on(self, entries):
        """#516: nearly always the dictation history is the one that is listed, with a few entries more at its top
        and as many fewer at its end. Then only those rows are described, and the continuous recording at either
        end, whose header counts its rows: (layout, specs, and the last three arguments of _fill_list). What
        stays is compared as whole lists, which takes no Python for each row. None: not this case."""
        old, rows, specs = self._listed_from, self._layout_rows, self._row_specs
        if (self._unlabelled_only or not self.state.manages_records or not old or not entries
                or len(self._entry_rows) != len(old) or self.list.count() != len(specs)
                or self._icons_for != self._drawn_for()):
            return None
        more = next((index for index, entry in enumerate(entries[:FEW_ENTRIES + 1]) if entry == old[0]), None)
        if more is None:
            return None
        stay = len(entries) - more
        if not 0 <= len(old) - stay <= FEW_ENTRIES or entries[more:] != old[:stay]:
            return None
        wavs = [wav for wav, _text in entries]
        (sessions, waiting), (old_sessions, old_waiting) = self._beside_entries(wavs), self._listed_beside
        if waiting != old_waiting or sessions[more:] != old_sessions[:stay]:
            return None
        # rows[head:end] are the ones that stay as they are, from the entries first ... last - 1 of the old list
        first = rows[0][2] if rows[0][0] == 'header' else 0
        head, end, last = first + 1 if first else 0, len(rows), stay
        if stay < len(old):
            end = self._entry_rows[stay]
            if specs[end][4]:
                end = next(row for row in range(end - 1, -1, -1) if rows[row][0] == 'header')
                last = rows[end + 1][1]
        if end < head:
            return None                 # one continuous recording is all that is listed

        def described(layout):
            return [specs[self._entry_rows[row[1] - more]] if row[0] == 'entry' and row[1] >= more
                    else self._row_spec(*row) for row in layout]

        def further(layout, by):
            return [(kind, value + by, extra) if kind == 'entry' else (kind, value, extra)
                    for kind, value, extra in layout]
        top = session_layout(entries[:more + first], self.state.sessions)
        bottom = further(session_layout(entries[more + last:], self.state.sessions), more + last)
        layout = top + (further(rows[head:end], more) if more else rows[head:end]) + bottom
        return layout, described(top) + specs[head:end] + described(bottom), head, end, len(bottom)

    def _drawn_for(self):
        """What the icons in the list depend on."""
        return self._icon_px, self.devicePixelRatioF() if self.isVisible() else 1.0

    def _fill_list(self, specs, head=None, end=0, at_the_end=0):
        """Make the list show `specs`. Rows that are there already stay (#320: thousands of
        rows made again after each dictation held the window for a quarter of a second); only
        new, gone and changed ones are touched. A source with a range selection gets all of
        them new, which drops its selection, as it expects.
        `head`, `end`: the rows between them stay, but for their labels, and `at_the_end` rows of `specs`
        come after them (_moved_on)."""
        drawn_for = self._drawn_for()
        if (self.state.multi_select or drawn_for != self._icons_for
                or self.list.count() != len(self._row_specs)):
            self.list.clear()
            self._row_specs = []
        self._icons_for = drawn_for
        self._icons = {}
        old, self._row_specs = self._row_specs, specs
        if head is None:
            self._swap_rows(0, old, specs)
            return
        after = len(specs) - at_the_end
        self._swap_rows(end, old[end:], specs[after:])
        self._swap_rows(0, old[:head], specs[:after - (end - head)])
        entries = self.state.entries
        shown = [spec[3] for spec in specs if spec[0] == 'entry']
        now = list(map(self.state.statuses.get, map(itemgetter(0), entries)))
        if shown != now:
            self._show_status({entry[0] for entry, was, is_ in zip(entries, shown, now) if was != is_})

    def _swap_rows(self, at, old, specs):
        """The list shows `old` from row `at` on: make it show `specs` there."""
        # what is the same at both ends needs no comparison (#373): after a label that is all but one row
        most = min(len(old), len(specs))
        head = next((row for row in range(most) if old[row] != specs[row]), most)
        tail = next((row for row in range(most - head) if old[-1 - row] != specs[-1 - row]), most - head)
        matcher = SequenceMatcher(None, old[head:len(old) - tail], specs[head:len(specs) - tail],
                                  autojunk=False)
        # from the end, so the row numbers of the changes before stay true
        for tag, start, stop, new_start, new_stop in reversed(matcher.get_opcodes()):
            if tag == 'equal':
                continue
            for _ in range(start, stop):
                self.list.takeItem(at + head + start)
            for offset, spec in enumerate(specs[head + new_start:head + new_stop]):
                self.list.insertItem(at + head + start + offset, self._make_item(spec))

    def _make_item(self, spec):
        """A list row of the one height. A session's header cannot be selected."""
        if spec[0] == 'header':
            item = QListWidgetItem(spec[1])
            item.setFlags(Qt.NoItemFlags)
            item.setData(HEADER_ROLE, True)
        else:
            _kind, _key, label, action, grouped = spec
            item = QListWidgetItem(label)
            item.setData(GROUP_ROLE, grouped)
            self._set_status(item, action)
        item.setSizeHint(QSize(0, self._row_px))
        return item

    def _set_status(self, item, action):
        # The action is also kept as item data, so it can be read back without pixels.
        ratio = self.devicePixelRatioF() if self.isVisible() else 1.0
        key = (action, self._icon_px, ratio)
        icon = self._icons.get(key)
        if icon is None:        # drawing the SVG once per row was half of the filling (#320)
            icon = self._icons[key] = status_icon(action, self._icon_px, ratio)
        item.setIcon(icon)
        item.setData(Qt.UserRole, action)
        if action in STATUS_TIPS or item.toolTip():
            item.setToolTip(tr(STATUS_TIPS[action]) if action in STATUS_TIPS else '')

    # -- #242: pick a candidate instead of typing ------------------------------------------------
    #
    # A double click on a wrong word (it selects the word as a browser does, on the press; the
    # character while the dictionary is not read yet, the word as soon as it is) or a selection
    # made with the mouse opens the list at once; the menu key asks for the word at the caret or a
    # selection made with the keyboard. A click elsewhere lets go of both. The box keeps the focus:
    # the list only takes the keys below, and everything else, an input method's composition
    # included, goes on editing the text, where the selection is replaced as in any editor.
    #
    #   1-9           pick that row (Alt+1-9 too: a Zhuyin input method takes the plain digits)
    #   0             pick row 0, a word of the user or one of a close sound (Alt+0 too)
    #   a digit without a row   close the list and type nothing; the next digit is typed
    #   Enter         pick the highlighted row: row 1, or row 0 when this text was corrected to that word before,
    #                 unless Up / Down moved it
    #   PageDown / PageUp, Right / Left     the next page and the one before (#537); only while the list has pages.
    #                 At the ends nothing happens. After Esc they move the caret again
    #   Shift+arrows  change the selection; the list follows
    #   Esc           close the list, keep the selection
    #
    # When there is nothing to offer, one line says so (the maintainer took an empty answer for a
    # fault): it takes no key but Esc, and goes at the first key, press or turn of the wheel.
    #
    # After a pick the list is closed and the caret stands behind the new word, so Enter submits.

    def _setup_candidates(self, engine):
        """Nothing of the list exists without an engine; its popup is built with the first one."""
        if engine is None:
            engine = default_candidate_engine()
        self.candidates = engine or None
        self.candidate_popup = None
        self._list_key = None       # the key that the list took last, while it may be held
        self._candidate_token = 0       # which request may still answer
        self._asked = None              # (text, selection start, end) of that request
        self._asked_at = None           # and the position of its double click
        self._found = (), ()            # (the Suggestions of all pages, the one of row 0 in a list) of the open list
        self._suggestions = []          # what its page shows; [] while a new one is made
        self._suggested_by = ''
        self._selecting = False         # the selection is being set by code
        self._drag = None               # (kind, text position, its piece) while the button is held
        self._clicked_word = None       # the text position of a double click that was let go
        self._clicked_twice = None      # (when, where) of a double click: a third press is near it
        self._warmed = False
        self._faults_said = frozenset()
        if self.candidates is None:
            return
        self._candidate_relay = WorkerRelay()
        self._candidate_relay.ready.connect(self._candidates_ready)
        self._warm_relay = WorkerRelay()
        self._warm_relay.ready.connect(self._say_faults)
        self._mouse_timer = QTimer(self)
        self._mouse_timer.setSingleShot(True)
        self._mouse_timer.setInterval(0)
        self._mouse_timer.timeout.connect(self._mouse_selected)
        self.edit.installEventFilter(self)
        self.edit.viewport().installEventFilter(self)
        self.edit.selectionChanged.connect(self._selection_changed)

    def _warm_candidates(self):
        """Read the dictionary and the model when the view is first shown, so the first list does
        not wait for them."""
        if self.candidates is not None and not self._warmed:
            self._warmed = True
            _candidate_pool().submit(CorrectionPanel._warm_work, self.candidates, self._warm_relay)

    def candidate_faults(self):
        """The files of the list that are missing or damaged, as far as the worker has met them (#534). Nothing is
        looked up here."""
        return getattr(self.candidates, 'faults', frozenset())

    def _say_faults(self, _answer=None):
        faults = self.candidate_faults()
        if faults != self._faults_said:
            self._faults_said = faults
            self.faultsFound.emit()

    @staticmethod
    def _warm_work(engine, relay=None):
        """Worker thread. A failure is met again, and said, when a list is asked for. It rests much, or the
        page that is just opening waits for the interpreter lock (#373), and less once a list waits for it.
        The page hears of a missing file before all of the model is read (`CandidateEngine.check`)."""
        for part in (engine.warm, getattr(engine, 'check', None)):
            if part is None:
                continue
            try:
                with beside_a_window(urgent=lambda: bool(_LISTS_WAITED_FOR)):
                    part()
            except Exception as error:
                print(f'correction popup: the candidates are not ready: {error}')
            if relay is not None:
                relay.deliver(None)

    def _why_no_list(self):
        """The one line in the place of a list that has no dictionary."""
        if self.candidates.download_failed:
            return CANDIDATES_NO_DOWNLOAD
        if DICTIONARY in self.candidate_faults():
            return CANDIDATES_NO_FILE
        return CANDIDATES_LATER if getattr(self.candidates, 'installed', False) else CANDIDATES_FAILED

    def ask_candidates(self, position=None):
        """Ask the worker for the candidates of the word at `position`; None: of the selection, or
        of the word at the caret when nothing is selected. The answer opens the list unless the
        text or the selection changed meanwhile."""
        if self.candidates is None:
            return
        cursor = self.edit.textCursor()
        start, end = cursor.selectionStart(), cursor.selectionEnd()
        text = self.edit.toPlainText()
        if position is None and start != end:
            from whispernib.homophone_candidates import snap_span
            if snap_span(text, text_index(text, start), text_index(text, end)) is None:
                self._close_candidates()    # only marks, or too much to be a word
                return
        self._candidate_token += 1
        self._asked = (text, start, end)
        self._asked_at = position
        self._suggestions = []
        if self.candidates.lexicon is None:
            self._open_candidates([], tr(CANDIDATES_LOADING))
        if position is not None:
            start = end = position
        _LISTS_WAITED_FOR.append(self._candidate_token)
        _candidate_pool().submit(CorrectionPanel._candidate_work, self.candidates, text,
                                 text_index(text, start), text_index(text, end),
                                 self._candidate_token, self._candidate_relay)

    @staticmethod
    def _candidate_work(engine, text, start, end, token, relay):
        """Worker thread: it holds no widget (pyside-pitfalls.md rule 3). After a save it reads the user's
        corrections and words again, with rests."""
        try:
            with beside_a_window():
                found, error = engine.suggest(text, start, end), ''
        except Exception as e:      # no dictionary (offline first run), a broken model
            found, error = [], str(e) or type(e).__name__
        if _LISTS_WAITED_FOR:
            _LISTS_WAITED_FOR.pop()
        relay.deliver((token, found, error, engine.source))

    def _candidates_ready(self, answer):
        token, found, error, source = answer
        self._say_faults()      # a damaged place of the model is met only by a list
        if error:
            print(f'correction popup: no candidates: {error}')
        cursor = self.edit.textCursor()
        if token != self._candidate_token or not self.edit.hasFocus() or self._asked != (
                self.edit.toPlainText(), cursor.selectionStart(), cursor.selectionEnd()):
            return
        if error and self.candidates.lexicon is None:
            self._open_candidates([], tr(self._why_no_list()))
            return
        if self._asked_at is not None:      # the dictionary may have come after the click
            self._select_span(*self._piece_at('word', self._asked_at))
        if not found:
            if self._wants_a_word():
                self._open_candidates([], tr(CANDIDATES_NONE))
            else:
                self._close_candidates()
            return
        # A list may replace more than the word that was clicked (`CandidateEngine.word_at`). The
        # selection stays on the word until a pick: a longer one 6 to 12 ms later is a visible jump,
        # and it came with one in seven wrong words.
        if not cursor.hasSelection():       # the menu key at a caret
            self._select(found[0].start, found[0].end)
        # by the rank: a close sound can stand among the rows too (#543)
        from whispernib.homophone_candidates import CLOSE_RANK
        rows, apart = ([s for s in found if (s.rank == CLOSE_RANK) == wanted] for wanted in (False, True))
        if self._open_candidates(rows, apart=apart[0] if apart else None):
            self._found = rows, apart
            self._suggestions = self._on_the_page()
            self._suggested_by = source

    def _on_the_page(self):
        """The Suggestions of the rows of the page on show, in the order of `CandidatePopup.rows`."""
        popup, (rows, apart) = self.candidate_popup, self._found
        first = popup.page() * popup.rows_of_a_page()
        return rows[first:first + popup.count() - popup.has_apart()] + (apart if popup.has_apart() else [])

    def _page_turned(self):
        if self._suggestions:       # else the list of a changed selection is still being made
            self._suggestions = self._on_the_page()

    def _wants_a_word(self):
        """Whether the user pointed at something the list could have had an answer for: a double
        click on a word, or a selection that is not a whole sentence."""
        from whispernib.homophone_candidates import is_whole_sentence
        cursor, text = self.edit.textCursor(), self.edit.toPlainText()
        return cursor.hasSelection() and (self._asked_at is not None or not is_whole_sentence(
            text, text_index(text, cursor.selectionStart()),
            text_index(text, cursor.selectionEnd())))

    def _open_candidates(self, found, message='', apart=None):
        """Show the list of the Suggestions `found`, `apart` as the row apart (or the one line `message`), at
        the selection, else at the caret. False: no room."""
        def row(s):
            return s.text, tr(CANDIDATE_LEARNED if s.learned else CANDIDATE_SOUNDS[s.sound])
        rows = [row(s) for s in found]
        own = apart is not None and apart.sound == 'taught'
        repeated = own and apart.first      # exactly this text was corrected to it: Enter does it again
        if apart is not None:
            apart = *row(apart), tr(candidate_keys(close=True))
        if self.candidate_popup is None:
            from whispernib.ui.widgets.candidate_popup import CandidatePopup
            self.candidate_popup = CandidatePopup(self.edit.viewport(), self._font)
            self.candidate_popup.chosen.connect(self.choose_candidate)
            self.candidate_popup.turned.connect(self._page_turned)
        ends = []
        cursor = self.edit.textCursor()
        for position in (cursor.selectionStart(), cursor.selectionEnd()):
            at = QTextCursor(self.edit.document())
            at.setPosition(position)
            ends.append(self.edit.cursorRect(at))
        return self.candidate_popup.open_list(ends[0].united(ends[1]), rows, message,
                                              tr(candidate_keys()), apart, keep_apart=own, begin_apart=repeated)

    def _close_candidates(self):
        """Close the list and drop an answer that is still on its way."""
        self._candidate_token += 1
        self._suggestions = []
        if self.candidate_popup is not None:
            self.candidate_popup.close_list()

    def _select(self, start, end):
        """Select [start, end), indexes in the text (see `cursor_position`)."""
        text = self.edit.toPlainText()
        self._select_span(cursor_position(text, start), cursor_position(text, end))

    def _select_span(self, anchor, caret):
        """Select from the text position `anchor` to `caret` without that counting as the user's
        new selection."""
        cursor = self.edit.textCursor()
        if (cursor.anchor(), cursor.position()) == (anchor, caret):
            return
        cursor.setPosition(anchor)
        cursor.setPosition(caret, QTextCursor.KeepAnchor)
        self._selecting = True
        try:
            self.edit.setTextCursor(cursor)
        finally:
            self._selecting = False

    def _word_position(self, position):
        """`position` when there is a word at it, else None."""
        from whispernib.homophone_candidates import unit_at
        text = self.edit.toPlainText()
        return None if unit_at(text, text_index(text, position)) is None else position

    def _selection_changed(self):
        """The list goes with its selection. A selection changed from the keyboard while it is up
        (Shift+arrows) gets the list of the new one."""
        if self._selecting or self.candidate_popup is None or not self.candidate_popup.is_open():
            return
        if self.edit.textCursor().hasSelection() and not QApplication.mouseButtons():
            self.ask_candidates()
        else:
            self._close_candidates()

    def _text_position(self, point):
        """The position of the character under `point` (viewport coordinates): cursorForPosition
        rounds to the nearest gap between two characters."""
        cursor = self.edit.cursorForPosition(point)
        if point.x() < self.edit.cursorRect(cursor).left() and not cursor.atBlockStart():
            return cursor.position() - 1
        return cursor.position()

    # The mouse's second and third press are taken from Qt (`_candidate_mouse`): its double click
    # selects the whole run of Han characters and paints that until something corrects it. What Qt
    # does with them is done here: the word (or on the third press the line) is selected at the
    # press, a drag extends by whole words (or lines) in both directions and back, and the
    # selection goes to X11's primary selection at the release.

    def _piece_at(self, kind, position):
        """(start, end), text positions, of the 'word' or the 'line' at `position`. A mark that
        belongs to no word is a piece of its own."""
        if kind == 'line':
            block = self.edit.document().findBlock(position)
            return block.position(), block.position() + block.length() - 1
        from whispernib.homophone_candidates import dictionary_word
        text = self.edit.toPlainText()
        at = text_index(text, position)
        lexicon = self.candidates.lexicon           # None while it is read; `base`: the engine cuts with it too
        start, end = dictionary_word(lexicon and lexicon.base, text, at) or (
            at, at + (text[at:at + 1] not in ('', '\n')))
        return cursor_position(text, start), cursor_position(text, end)

    def _drag_from(self, kind, point):
        """Begin a selection by whole pieces of `kind` with the one under `point`."""
        self.edit.setFocus(Qt.MouseFocusReason)
        position = self._text_position(point)
        self._drag = (kind, position, self._piece_at(kind, position))
        self._select_span(*self._drag[2])

    def _drag_to(self, point):
        kind, _, (start, end) = self._drag
        there = self._piece_at(kind, self._text_position(point))
        if there[0] < start:
            self._select_span(end, there[0])        # the caret goes with the pointer
        else:
            self._select_span(start, there[1])

    def _mouse_selected(self):
        """The left button was let go, and the selection is set."""
        position, self._clicked_word = self._clicked_word, None
        if position is not None or self.edit.textCursor().hasSelection():
            self.ask_candidates(position)

    def _candidate_mouse(self, event):
        """The mouse in the correction box; True: taken, Qt does not see it."""
        kind = event.type()
        if kind == QEvent.MouseMove:
            if self._drag is None or not event.buttons() & Qt.LeftButton:
                return False
            self._drag_to(event.position().toPoint())
            return True
        if kind not in (QEvent.MouseButtonPress, QEvent.MouseButtonDblClick,
                        QEvent.MouseButtonRelease) or event.button() != Qt.LeftButton:
            return False
        point = event.position().toPoint()
        if kind == QEvent.MouseButtonRelease:
            drag, self._drag = self._drag, None
            self._clicked_word = None
            if drag is not None:
                cursor = self.edit.textCursor()
                if drag[0] == 'word' and drag[2] == (cursor.selectionStart(),
                                                     cursor.selectionEnd()):
                    self._clicked_word = self._word_position(drag[1])
                clipboard = QApplication.clipboard()
                if clipboard.supportsSelection() and cursor.hasSelection():
                    clipboard.setText(cursor.selection().toPlainText(), QClipboard.Selection)
            self._mouse_timer.start()
            # Qt did not see the press, so it must not see the release: when the first click was on
            # a selection it still thinks of a drag, and lets go of the selection here
            return drag is not None
        twice, self._clicked_twice = self._clicked_twice, None
        self._drag = None
        if kind == QEvent.MouseButtonDblClick:
            self._clicked_twice = (event.timestamp(), point)
            self._drag_from('word', point)
            return True
        if (twice is not None and event.modifiers() == Qt.NoModifier
                and event.timestamp() - twice[0] < QApplication.doubleClickInterval()
                and (point - twice[1]).manhattanLength() < QApplication.startDragDistance()):
            self._drag_from('line', point)
            return True
        return False

    def _candidate_key(self, event):
        """A key pressed in the correction box while the list is up; True when the list took it."""
        popup = self.candidate_popup
        if popup.message() == tr(CANDIDATES_NONE):
            self._close_candidates()
            return event.key() == Qt.Key_Escape     # which would close the window as well
        key, modifiers = event.key(), event.modifiers() & ~Qt.KeypadModifier
        if key == Qt.Key_Escape and modifiers == Qt.NoModifier:
            self._close_candidates()
            return True
        rows = popup.count()
        if not rows:            # a message, not a list
            return False
        if modifiers == Qt.NoModifier and key in (Qt.Key_Up, Qt.Key_Down):
            popup.step(-1 if key == Qt.Key_Up else 1)
            return True
        if modifiers == Qt.NoModifier and key in PAGE_KEYS and popup.pages() > 1:
            popup.turn(PAGE_KEYS[key])
            return True
        if modifiers == Qt.NoModifier and key in (Qt.Key_Return, Qt.Key_Enter):
            self.choose_candidate(popup.active())
            return True
        if modifiers in (Qt.NoModifier, Qt.AltModifier):
            if Qt.Key_0 <= key <= Qt.Key_9:
                apart = popup.has_apart()
                row = rows - 1 if key == Qt.Key_0 and apart else key - Qt.Key_1
                if key == Qt.Key_0 and not apart or key != Qt.Key_0 and row >= rows - apart:
                    self._close_candidates()    # no such row: the user looked for one, so nothing is
                else:                           # typed over the word; the next digit is text again
                    self.choose_candidate(row)
                return True
        return False

    def choose_candidate(self, index):
        """Replace the selection with the row `index` of the list (one undo step) and keep the pick
        for the record the next submission writes. Nothing while the list of a changed selection is
        still being made: the rows on the screen are not about it."""
        if not 0 <= index < len(self._suggestions):
            return
        picked, shown = self._suggestions[index], len(self._suggestions)
        text = self.edit.toPlainText()
        self._select(picked.start, picked.end)
        self.edit.insertPlainText(picked.text)      # its textChanged closes the list
        if self._shown_wav is not None:
            self.state.pick(self._shown_wav, text, {
                'kind': 'candidate', 'start': picked.start, 'end': picked.end,
                'old': text[picked.start:picked.end], 'new': picked.text,
                'rank': picked.rank, 'shown': shown, 'sound': picked.sound,
                'change': picked.kind, 'learned': picked.learned,
                'source': self._suggested_by, 'ts': utc_ts(),
            })

    def eventFilter(self, watched, event):
        """Enter on the list submits once (#187). QListWidget answers the key by emitting
        `itemActivated` and then IGNORING it, so it propagated to keyPressEvent: two submits for
        one key. Only a debounce kept the second out, and a first submit that took longer than
        the debounce (a slow label write, a stalled GUI thread) let it through: two weak labels
        and two pastes for one Enter. The key is taken here instead, so it is one event with
        one handler."""
        if (watched is self.list and event.type() == QEvent.KeyPress
                and event.key() in (Qt.Key_Return, Qt.Key_Enter)):
            if not event.isAutoRepeat():    # (#400)
                self.submit()
            return True
        if watched is self.edit.viewport() and event.type() == QEvent.MouseButtonPress:
            self._chosen()
        if self.candidates is not None:     # #242
            if watched is self.edit and event.type() == QEvent.KeyPress:
                if event.isAutoRepeat() and event.key() == self._list_key:
                    return True     # still held after the list took it: not typed or sent (#400)
                self._list_key = None
            if watched is self.edit.viewport():
                if self._candidate_mouse(event):
                    return True
            elif (watched is self.edit and event.type() == QEvent.ContextMenu
                    and event.reason() == QContextMenuEvent.Keyboard):
                # the menu key or Shift+F10; a right click keeps the usual copy / paste menu
                self.ask_candidates()
                return True
            elif (watched is self.edit and self.candidate_popup is not None
                    and self.candidate_popup.is_open()):
                # (an input method's composition replaces the selection: that closes the list)
                if event.type() == QEvent.KeyPress:
                    took = self._candidate_key(event)
                    if took and event.key() not in (Qt.Key_Up, Qt.Key_Down, *PAGE_KEYS):
                        self._list_key = event.key()
                    return took
                if event.type() == QEvent.FocusOut:
                    self._close_candidates()
        return super().eventFilter(watched, event)

    # A continuous recording of several segments is sent as a whole (#321)

    def _sends_whole(self, key):
        return self.pastes and key is not None and self.state.is_segment(key)

    def _show_what_is_sent(self):
        """The key table and the label button's tooltip, for the row shown."""
        whole = self._sends_whole(self._shown_wav)
        self.shortcuts.set_whole(whole)
        tip = tr(VERIFY_SEGMENT_TIP if whole else VERIFY_TIP)
        if self.verify_button.toolTip() != tip:
            self.verify_button.setToolTip(tip)

    def _submit_session(self, wav, new, verified):
        """Label and hand on the whole session of `wav`, the selected segment, whose box holds `new`.
        False when the files have less than two segments of it (then it is a single dictation).

        A segment's text is what its box would show: its draft, else what was submitted for it, else
        what was recognised; one marked 「這段沒有說話」 is left out unless it was edited after the
        mark, or is the selected one and was edited (#350). Labels: the selected segment gets what a submission of it alone gives.
        Of the others, one with a draft likewise (as with Enter), and one that nobody touched counts
        as weak evidence, once: a label it has already says more."""
        state = self.state
        session = state.session_of(wav)
        if len(session.segments) < 2 or wav not in dict(session.segments):
            return False
        if verified and all(self._unchanged(key, indexed, new if key == wav else state.drafts.get(key))
                            for key, indexed in session.segments):
            self._only_mark(wav, state.display_text(wav, dict(session.segments)[wav]), new)
            return True
        pieces, texts, submissions = [], {}, []
        for key, indexed in session.segments:
            original = state.display_text(key, indexed)
            draft = (new if key == wav else state.drafts.get(key, '')).strip()
            text = texts[key] = draft or self._seed_text(key, indexed).strip()
            if state.is_silent(key) and (text == original.strip() or (
                    key != wav and key in state.drafts
                    and state.drafts[key] == state.drafts_before_mark.get(key))):
                continue        # its right text is nothing; the label stays, also of the selected one
            # (an unchanged one exactly as it was pasted, and the space behind it stays)
            pieces.append(indexed if text == original.strip()
                          else text + indexed[len(original):])
            state.sent_before.pop(key, None)
            if verified and key == wav and self._has_label(key, original, text):
                state.labelGiven.emit(key)
            elif draft or key not in state.statuses:
                choices = [choice for _before, choice in state.picks.get(key, ())]
                submissions.append((key, original, text, verified and key == wav,
                                    choices if text != original.strip() else None))
        try:
            actions = state.record_together(submissions, wav)
        except OSError as e:
            # As in submit(): the paste goes out. The drafts stay, for the next try.
            print(f'correction popup: could not record the labels: {e}')
            error_log.report(e, stage=error_log.LABEL)
        else:
            for (key, *_rest), action in zip(submissions, actions):
                state.picks.pop(key, None)
                if action is not None:
                    self._show_label(key, action, texts[key])
                    if key != wav:
                        state.drafts.pop(key, None)
            self._keep_draft()
        rows = [index for index, (key, _text) in enumerate(state.entries) if key in texts]
        self.submitted.emit(stitch(pieces), Submission(
            verified, min(rows), stitch(indexed for _key, indexed in session.segments),
            session.session_id, len(session.segments), session.missing, state.entries[min(rows)][0]))
        return True

    def _show_label(self, wav, action, new):
        """A submission of `new` was recorded: show its label at once. A weak Enter never downgrades
        a strong label already shown for this row."""
        shown = self.state.statuses.get(wav)
        # What was pasted is what was submitted, whichever label it carries.
        self.state.set_label(
            wav, action if action != 'weak' or shown in (None, 'weak') else None, new)

    # Shift+Enter without a change only marks (#519, the maintainer 2026-12-28); Enter pastes again.

    def _unchanged(self, key, indexed, typed):
        """Whether `typed` (None or empty: nothing) is what the box of this entry starts with (its stored
        correction, else the recognition), and the document has that already. One marked 「這段沒有說話」 is
        a change: its text is to go."""
        seed = self._seed_text(key, indexed).strip()
        return ((typed or '').strip() in ('', seed) and self.state.sent_before.get(key, seed) == seed
                and not self.state.is_silent(key))

    def _has_label(self, key, original, text):
        """Whether the strong label that `text` would get is there already, with this text."""
        status = self.state.statuses.get(key)
        if text == original.strip():
            return status == 'accept'
        return status == 'edit' and self.state.committed.get(key) == text

    def _only_mark(self, wav, original, new):
        if self._has_label(wav, original, new):
            self.state.labelGiven.emit(wav)         # no second row; the light says that the key was heard
            return
        try:
            action = self._record(wav, original, new, True, False)
            if action is not None:
                self._show_label(wav, action, new)
        except OSError as e:
            print(f'correction popup: could not record the label: {e}')

    def submit(self, verified=False, only_this=False):
        """Label the selected row and hand its text on, or that of the whole continuous recording it
        is a segment of (#321), unless `only_this`. `verified` (Shift+Enter) and nothing changed: only the
        label."""
        # The debounce below is for a key tapped twice (a held one does not get here); one Enter on the list is
        # kept to one submit by eventFilter (#187).
        if not self.isVisible():
            return
        self._close_candidates()
        now = time.monotonic()
        if now - self._last_submit < SUBMIT_DEBOUNCE_S:
            return
        self._last_submit = now
        self.state.before_submit()
        row = self._current_entry()
        if self._empty or not (0 <= row < len(self.state.entries)):
            self.closeRequested.emit()
            return
        if self._not_chosen and not only_this:
            return
        wav, indexed = self.state.entries[row]
        if self.state.is_waiting(wav):
            return          # no text to send, and no box that the user has emptied (#296)
        original = self.state.display_text(wav, indexed)
        new = self.edit.toPlainText().strip()
        if not new:
            # An emptied box is a cancel, not a label: corrected="" would teach a trainer
            # that this audio contains no speech.
            self.closeRequested.emit()
            return
        if not only_this and self._sends_whole(wav) and self._submit_session(wav, new, verified):
            return
        if new == original.strip() and self.state.is_silent(wav):
            # As in _submit_session (#350): its right text is nothing, so the label stays and there
            # is nothing to paste, as with an emptied box.
            self.closeRequested.emit()
            return
        before = self._seed_text(wav, indexed).strip()
        unchanged = self._unchanged(wav, indexed, new)
        if verified and self.state.manages_records and (unchanged or self._has_label(wav, original, new)):
            self._only_mark(wav, original, new)
            if unchanged:
                return
        else:
            try:
                action = self._record(wav, original, new, verified, False)
                if action is not None:
                    self._show_label(wav, action, new)      # stays open (user, 2026-10-23)
            except OSError as e:
                # A label that could not be saved must not also lose the paste.
                print(f'correction popup: could not record the label: {e}')
        if not self.pastes:
            self.state.sent_before.setdefault(wav, before)
        else:
            self.state.sent_before.pop(wav, None)
            self.submitted.emit(new, Submission(verified, row, original, wav=wav))

    def keyPressEvent(self, event):
        key = event.key()
        if event.isAutoRepeat() and (self._empty or key in (Qt.Key_Return, Qt.Key_Enter)):
            event.accept()              # a held key acts once (#400)
        elif self._empty:
            self.closeRequested.emit()  # "close on any key"
            event.accept()
        elif key in (Qt.Key_Return, Qt.Key_Enter):
            self.submit()
            event.accept()
        else:
            super().keyPressEvent(event)
