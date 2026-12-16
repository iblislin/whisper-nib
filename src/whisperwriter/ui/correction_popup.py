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
sounddevice), drawn as a waveform that is also the scrubber (ui.widgets.waveform). Only the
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

from PySide6.QtCore import QEvent, QPoint, Qt, QTimer, Signal
from PySide6.QtCore import QSize
from PySide6.QtGui import QCursor, QFont, QFontInfo, QFontMetrics, QTextCursor
from PySide6.QtWidgets import QApplication, QLabel, QVBoxLayout, QWidget

from whisperwriter import app_paths
from whisperwriter.i18n import QT_TRANSLATE_NOOP
from whisperwriter.input_simulation import MODIFIER_RELEASE_TIMEOUT_S, active_window_id
from whisperwriter.ui import theme
from whisperwriter.wayland.session import is_wayland
# The content of the window is the correction panel (rc.5 item 5); everything that used to
# be defined here for it stays importable from here (tests, main.py, tools).
from whisperwriter.ui.correction_panel import (  # noqa: F401
    BODY_BACKGROUND, BODY_SPACING_EM, BOX_EXTRA_EM, CELL_PADDING_EM, COMMITTED_LINES, EDIT_LINES,
    FONT_POINT_SIZE, HOTKEY, KEYCAP_FONT_EM, KEYCAP_PADDING_EM, LABEL_CHARS, LIGHT_TEXT,
    MAX_ENTRIES, MIN_VISIBLE_ROWS, MISSING_AUDIO, NO_AUDIO_OUTPUT, PEAK_COUNT,
    PHOSPHOR_DIR, READONLY_BACKGROUND, READONLY_TEXT, RECORDINGS_DIR_ENV, ROLE, ROW_EXTRA_EM,
    SHORTCUTS, STATUS_ICONS, SUBMIT_DEBOUNCE_S, TABLE_ROW_BORDER,
    THIN_MIN_PHYSICAL_PX, UNREADABLE_AUDIO, VERIFY_TEXT, VISIBLE_ROWS, CorrectionPanel,
    CorrectionState, Submission, _ShortcutTable, _TextEdit, append_jsonl, committed_texts,
    display_text, label_statuses, phosphor_icon, phosphor_weight, popup_hotkey_keys,
    panel_font, protect_labeled_wav, read_recent, recordings_dir, record_edit, record_verified, record_weak,
    row_label, set_active_hotkey, status_icon, tr, utc_ts, waveform_peaks,
)

# English source texts (context 'correction_popup'), translated where they are shown.
# Matched verbatim by an awesome rule (env-config awesome4/rc.lua) that floats the
# window under the mouse; change both together. (The title was 'WhisperWriter correction'
# until the 0.2.2 rename, #44: a rule still matching that needs the new title.)
WINDOW_TITLE = 'WhisperNib correction'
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
# The screen the popup is designed for, in logical px: the available height of 1920 x 1080 at
# 150 % scaling minus a 48 px taskbar (1032 / 1.5); at the offscreen test metrics the whole
# popup, all ten rows, fits it with FIT_MARGIN_PX to spare (pinned by a test). A shorter screen,
# or taller real fonts, are handled by fitting to availableGeometry() on every open.
FIT_HEIGHT_PX = 688
FIT_MARGIN_PX = 10

# Where the popup's last position is kept, in the per-user data dir the app already writes to
# (%APPDATA%\WhisperWriter, or ~/.config/WhisperWriter without APPDATA).
POSITION_FILE = 'correction-popup.json'
# After a drag the new position is written this long after the window stops moving, so a
# popup that is never closed cleanly (killed, crashed) still remembers where it was put.
SAVE_POSITION_DELAY_MS = 400
# Windows has no focus-follows-mouse, so a popup away from the pointer keeps the keyboard
# there; elsewhere the pointer is pulled into a window it would otherwise miss.
FOCUS_FOLLOWS_POINTER = sys.platform != 'win32'
# Delay between hiding the popup and pasting, so the window manager has handed focus
# away from the popup before xdotool activates the target window.
PASTE_DELAY_MS = 150
# In a Wayland session: the longest the hidden popup waits for the focus to leave this program, and
# how often it looks.
FOCUS_LEAVES_MS = 500
POLL_MS = 20
# Offset of the popup's top-left from the pointer: far enough in that the pointer is
# unambiguously inside the window, near enough that it starts at the pointer.
POINTER_INSET = 24
# Keys and clicks that reach the key listener this soon after the popup lost the keyboard
# (or hid) still count as the popup's: the listener sees the Enter that closed it a moment
# after Qt has already hidden the window, and that Enter must not look like typing in the
# target (see last_paste.py).
IN_USE_GRACE_S = 0.25


def available_geometry(point):
    """The available geometry (QRect, logical px) of the screen holding `point`, or of the
    primary screen. A function of its own so a test can pretend to have a small screen."""
    screen = QApplication.screenAt(point) or QApplication.primaryScreen()
    return screen.availableGeometry()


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


class CorrectionPopup(QWidget):
    # (text to paste, window id to paste into). Emitted rather than pasted here so the
    # popup stays free of input simulation and the owner decides how text is inserted.
    paste_requested = Signal(str, object)

    def __init__(self, player=None, state=None):
        """`player`: an AudioPlayer (tests pass one with a fake output stream). `state`: the
        CorrectionState shared with the panel embedded in the main window (rc.5 item 5); the
        popup makes its own when none is given."""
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
        font = panel_font()
        self._font = font
        self._base_px = base = QFontInfo(font).pixelSize()
        title_v, title_h = (theme.px(e, base) for e in TITLE_PADDING_EM)
        # (The content's own colours are the panel's stylesheet.)
        self.setStyleSheet(
            f'#correctionPopup {{ background: {BODY_BACKGROUND};'
            f' border: {BORDER_PX}px solid {theme.PRIMARY}; }}'
            # The title strip: a Semantic UI primary block with the primary button's text.
            f'#correctionTitle {{ background: {theme.PRIMARY}; color: {theme.BUTTON_TEXT_INVERTED};'
            f' font-weight: bold; padding: 0px {title_h}px; }}')
        self.setFocusPolicy(Qt.StrongFocus)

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
        # Set for the duration of a paste_requested emission (None otherwise); a slot reads
        # it to learn whether this was Shift+Enter and which row. The signal itself keeps
        # its two arguments so existing connections are unaffected.
        self.submission = None
        # Submitted texts whose paste has not gone out yet (update_blockers.py, #144).
        self.pastes_pending = 0
        # Plain-Python mirror of "the popup has the keyboard", readable from the key
        # listener's threads without touching Qt widgets there. See in_use().
        self._has_keyboard = False
        self._lost_keyboard_at = None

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

        # Everything below the title strip is the correction view, shared with the main window.
        self.panel = CorrectionPanel(state=state, player=player, parent=body)
        layout.addWidget(self.panel)
        self.panel.submitted.connect(self._submitted)
        self.panel.closeRequested.connect(self.close)
        # The panel's parts, under the names the popup has always had.
        self.state = self.panel.state
        for name in ('empty_label', 'list', 'committed', 'edit', 'player', 'timeline',
                     'play_button', 'verify_button', 'shortcuts'):
            setattr(self, name, getattr(self.panel, name))

        # The content's height follows the real font's metrics, which differ between the
        # offscreen test platform and the user's X / Windows fonts; never fix the window
        # smaller than its content needs, or the bottom rows are clipped.
        self._outer = outer
        self.setFixedSize(self.popup_size())

    # -- the panel's state under the popup's old names --------------------------------------

    @property
    def _entries(self):
        return self.state.entries

    @property
    def _empty(self):
        return self.panel.is_empty

    @property
    def _row_px(self):
        return self.panel.row_px()

    @property
    def _last_submit(self):
        return self.panel._last_submit

    @_last_submit.setter
    def _last_submit(self, value):
        self.panel._last_submit = value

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
            self.panel.layout().invalidate()
            self.panel.updateGeometry()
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
        self.panel.set_visible_rows(rows)

    def visible_rows(self):
        return self.panel.visible_rows()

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
        # (The panel stops the player and keeps the draft when it is hidden with the popup.)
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

        self.shortcuts.set_hotkey(popup_hotkey_keys())  # it may have changed in Settings
        # Read fresh on every open, so a new label shows; both views follow the state.
        self.state.reload()
        self.panel.show_history(select_newest=True)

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
            return
        # The window system's active window counts too (maintainer 2026-12-14): with fcitx5's
        # Chinese input on in the edit box, the window manager's grab of Mod4+q made Qt report
        # the popup inactive for that moment, so the first press only re-focused it.
        prev = active_window_id()
        if self.isActiveWindow() or prev == str(int(self.winId())):
            self.close()  # same as Esc: records and pastes nothing
        else:
            # The window the user is in right now is where the next paste should go.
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
        """Re-read the recent dictations (live update): called when a new transcription lands.

        Both views of the shared state follow; the selected entry stays selected (it shifts
        down a row) and its text box is left exactly as it is, so an edit in progress is
        never overwritten; only if nothing was selected does the newest entry get selected."""
        self.state.reload()

    def toggle_playback(self):
        """Play / pause the selected recording (the timeline's button)."""
        self.panel.toggle_playback()

    # -- finishing -------------------------------------------------------------

    def label_only(self):
        """The 標註 (check) button; see CorrectionPanel.label_only."""
        self.panel.label_only()

    def submit(self, verified=False):
        self.panel.submit(verified)

    def _submitted(self, text, submission):
        """The panel recorded the label: the paste goes out after a short delay. The popup is
        NOT closed: the paste moves keyboard focus to the target window and the popup stays on
        screen for further corrections. Esc (or Mod4+q while it has focus) closes it.

        Not so in a Wayland session (#141): a program cannot give the focus to a Wayland window,
        so the popup hides and the desktop gives it back to the window that had it before."""
        target = self._prev
        self.pastes_pending += 1

        def paste():
            self.pastes_pending -= 1
            self._emit_paste(text, target, submission)
        QTimer.singleShot(PASTE_DELAY_MS,
                          (lambda: self._leave_then(paste)) if is_wayland() else paste)

    def _leave_then(self, paste):
        """Hide once Shift+Enter has been let go (in a Wayland window nobody can ask whether Shift
        is still down, and it would change the paste key), and paste when no window of ours has
        the focus any more. If one keeps it, the paste itself sees that and sends no key."""
        def hide():
            self.hide()
            self._when(lambda: QApplication.applicationState() != Qt.ApplicationActive,
                       FOCUS_LEAVES_MS, paste)
        self._when(lambda: QApplication.queryKeyboardModifiers() == Qt.NoModifier,
                   int(MODIFIER_RELEASE_TIMEOUT_S * 1000), hide)

    def _when(self, condition, limit_ms, then):
        """`then()` as soon as `condition()` holds, after `limit_ms` at the latest."""
        if limit_ms <= 0 or condition():
            then()
        else:
            QTimer.singleShot(POLL_MS, lambda: self._when(condition, limit_ms - POLL_MS, then))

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
