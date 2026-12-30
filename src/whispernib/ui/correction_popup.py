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
row's draft. A table under the timeline lists the keys.

The window (#258, maintainer 2026-12-23): an ordinary window with the system's own title bar and X
(which does what Esc does), without minimise and maximise.
- **On Windows it can be resized at every edge and is remembered; elsewhere it cannot and is not**
  (`FREE_SIZE`). The maintainer's tiling window manager needs the fixed size hints, and there each
  open is at the default size at the pointer. A window manager can still give it another size, and
  the content follows.
- **Where the room goes** (`_rows_at`): the timeline and the key table keep their height. A window
  lower than the default takes rows from the history list, down to MIN_VISIBLE_ROWS at the smallest
  size; a higher one gives half of the extra height to the list, in whole rows, and half to the two
  text boxes, which stay equally high (#96). The width goes to everything.
- **What is remembered** (Windows): the position (of the frame) and the size, once the user changed
  one of them. A size that was only cut to a small screen is not the user's. Ctrl+0, or the button
  that appears beside the label button while the size is not the default, goes back to the default.
"""
import json
import os
import sys
import time

from PySide6.QtCore import QEvent, QMargins, QPoint, QRect, Qt, QTimer, Signal
from PySide6.QtCore import QSize
from PySide6.QtGui import QCursor, QFontInfo, QGuiApplication, QKeySequence, QShortcut, QTextCursor
from PySide6.QtWidgets import QApplication, QStyle, QVBoxLayout, QWidget

from whispernib import app_paths, window_here
from whispernib.i18n import QT_TRANSLATE_NOOP
from whispernib.input_simulation import MODIFIER_RELEASE_TIMEOUT_S, NO_WINDOW, active_window_id
from whispernib.ui import theme
from whispernib.ui.widgets.buttons import Button
from whispernib.ui.widgets.widget_lists import top_level_widgets
from whispernib.wayland.session import is_wayland
# The content of the window is the correction panel (rc.5 item 5); everything that used to
# be defined here for it stays importable from here (tests, main.py, tools).
from whispernib.ui.correction_panel import (  # noqa: F401
    BODY_BACKGROUND, BODY_SPACING_EM, BOX_EXTRA_EM, CELL_PADDING_EM, COMMITTED_LINES, EDIT_LINES,
    FONT_POINT_SIZE, HOTKEY, KEYCAP_FONT_EM, KEYCAP_PADDING_EM, LIGHT_TEXT,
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
# until the 0.2.2 rename, #44: a rule still matching that needs the new title.) On Windows no
# such rule exists and the title bar shows TITLE_TEXT in the interface language.
WINDOW_TITLE = 'WhisperNib correction'
TITLE_TEXT = QT_TRANSLATE_NOOP('correction_popup', 'Correct recent dictation')
RESET_TEXT = QT_TRANSLATE_NOOP('correction_popup', 'Default window size (Ctrl+0)')
RESET_KEY = 'Ctrl+0'
# The default size, without the frame. Lengths are in em of the popup's base font (ui-design.md:
# sizes are relative, like CSS rem) and converted with theme.px(); the window is never smaller
# than its content needs. Until #258 it was 45 x 38 em with a title strip of our own in it.
POPUP_WIDTH_EM = 45
POPUP_HEIGHT_EM = 36
# The body's margins, in em.
BODY_MARGINS_EM = (0.6, 0.4, 0.6, 0.4)
# The screen the popup is designed for, in logical px: the available height of 1920 x 1080 at
# 150 % scaling minus a 48 px taskbar (1032 / 1.5); at the offscreen test metrics the whole
# popup, all ten rows, fits it with the title bar and FIT_MARGIN_PX to spare (pinned by a test).
# A shorter screen, or taller real fonts, are handled by fitting to availableGeometry() on every
# open.
FIT_HEIGHT_PX = 688
FIT_MARGIN_PX = 10

# Where the popup's last position and size are kept, in the per-user data dir the app already
# writes to (%APPDATA%\WhisperWriter, or ~/.config/WhisperWriter without APPDATA).
POSITION_FILE = 'correction-popup.json'
# After a drag the new geometry is written this long after the window stops changing, so a
# popup that is never closed cleanly (killed, crashed) still remembers where it was put.
SAVE_POSITION_DELAY_MS = 400
# A window manager may place or size a window its own way just after it is shown. What changes in
# this time is not the user's doing and is not remembered; a drag that goes on after it is.
SETTLE_MS = 500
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
# The longest the popup waits for the system to say that it can come to another virtual desktop, and
# when it looks whether it has come (#564; under awesome on a busy computer: up to 0.18 s).
BRING_MS = 200
ARRIVED_MS = 500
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


def _load_pair(first, second):
    """Two integers of the saved file, or None (no file, unreadable, or not two integers)."""
    try:
        with open(position_path(), encoding='utf-8') as f:
            data = json.load(f)
        pair = data[first], data[second]
    except (OSError, ValueError, KeyError, TypeError):
        return None
    if any(isinstance(v, bool) or not isinstance(v, int) for v in pair):
        return None
    return pair


def load_position():
    """The saved top-left of the window with its frame as a QPoint, or None. A file from before
    #258 has the top-left of the frameless window: the same corner, whose own title strip was
    where the title bar is now."""
    pair = _load_pair('x', 'y')
    return None if pair is None else QPoint(*pair)


def load_size():
    """The saved size (without the frame) as a QSize, or None: the default size."""
    pair = _load_pair('w', 'h')
    return None if pair is None or min(pair) <= 0 else QSize(*pair)


def save_position(point, size=None):
    """Remember the popup's top-left (None: the platform does not say, Wayland) and its size (None:
    the default). Best effort: failing to write must never break it."""
    data = {}
    if point is not None:
        data.update(x=point.x(), y=point.y())
    if size is not None:
        data.update(w=size.width(), h=size.height())
    path = position_path()
    try:
        os.makedirs(os.path.dirname(path), exist_ok=True)
        with open(path, 'w', encoding='utf-8', newline='\n') as f:
            json.dump(data, f)
    except OSError as e:
        print(f'correction popup: could not save its position: {e}')


def fit_saved_position(point, size, title_height, screens):
    """
    Where to put a popup of `size` (with its frame) whose saved top-left is `point`, or None.

    `screens` are the available geometries (QRect). The saved spot is usable while the middle
    of the title bar, the part the user grabs, is still on some screen; the window is then
    clamped into that screen. A monitor that has gone away leaves the bar on none, so the
    caller falls back to placing the popup at the pointer.
    """
    grab = QPoint(point.x() + size.width() // 2, point.y() + title_height // 2)
    for screen in screens:
        if screen.contains(grab):
            x = min(max(point.x(), screen.left()), screen.right() - size.width() + 1)
            y = min(max(point.y(), screen.top()), screen.bottom() - size.height() + 1)
            return QPoint(x, y)
    return None


def same_spot(frame, old, new, size):
    """Where a window of `size` stands on the screen area `new` as `frame` stands on `old` (QRects): the
    same share of the free room at its left and above it. Whole on `new` where it fits."""
    def along(at, room, start, new_start, new_room):
        share = min(max((at - start) / room, 0), 1) if room > 0 else 0
        return new_start + round(share * max(new_room, 0))
    return QPoint(
        along(frame.x(), old.width() - frame.width(), old.x(), new.x(), new.width() - size.width()),
        along(frame.y(), old.height() - frame.height(), old.y(), new.y(), new.height() - size.height()))


def _in_pixels(screen):
    """(x, y, width, height) of a QScreen as the window system counts them: Qt scales the size only."""
    place, scale = screen.geometry(), screen.devicePixelRatio()
    return place.x(), place.y(), round(place.width() * scale), round(place.height() * scale)


# Whether the user can size the window, and where and how large it was is remembered (#258).
FREE_SIZE = sys.platform == 'win32'


class CorrectionPopup(QWidget):
    # (text to paste, window id to paste into). Emitted rather than pasted here so the
    # popup stays free of input simulation and the owner decides how text is inserted.
    paste_requested = Signal(str, object)

    # Read by the overrides below, which Qt may call before __init__ has come to them.
    _free = False           # FREE_SIZE as it was when the window was built
    _heights = None         # (height of everything but the list's rows, default height), px
    _settle_timer = None    # running: the window manager may still be placing the window

    def __init__(self, player=None, state=None):
        """`player`: an AudioPlayer (tests pass one with a fake output stream). `state`: the
        CorrectionState shared with the panel embedded in the main window (rc.5 item 5); the
        popup makes its own when none is given."""
        super().__init__(None)
        # Qt.Dialog rather than Qt.Tool/Popup: a Tool window is the kind a window manager
        # is most willing to leave unfocused, and we need the keyboard. Dialog type plus a
        # FIXED size (min == max in WM_NORMAL_HINTS, see fit_to_screen) is what makes
        # a tiling window manager float a window at its own size, as gnome-screenshot's
        # dialog does; a plain Qt.Window with only a fixed width was tiled full-size under
        # awesome (2026-10-23). The awesome title rule in env-config rc.lua is a backup.
        # CustomizeWindowHint: exactly the named parts of the frame, so no minimise and no
        # maximise (nor a double click on the title bar, Win+Up or a drag to the screen's edge).
        self.setWindowFlags(Qt.Dialog | Qt.CustomizeWindowHint | Qt.WindowTitleHint
                            | Qt.WindowSystemMenuHint | Qt.WindowCloseButtonHint)
        self.setWindowTitle(tr(TITLE_TEXT) if sys.platform == 'win32' else WINDOW_TITLE)
        # WhisperWriter normally has no visible window, so this one closing would be
        # "the last window closed" and Qt would quit the whole app (it did, 2026-10-23).
        self.setAttribute(Qt.WA_QuitOnClose, False)
        self.setObjectName('correctionPopup')
        # A plain QWidget paints no stylesheet background unless asked to.
        self.setAttribute(Qt.WA_StyledBackground, True)
        # One font for every part of the popup: the list used the small default and was much
        # harder to read than the box below it (user, 2026-10-23). Every length below is in
        # em of this font.
        font = panel_font()
        self._font = font
        self._base_px = base = QFontInfo(font).pixelSize()
        # (The content's own colours are the panel's stylesheet.)
        self.setStyleSheet(f'#correctionPopup {{ background: {BODY_BACKGROUND}; }}')
        self.setFocusPolicy(Qt.StrongFocus)

        # What the user did to the window since it was opened (cleared on every open): only that
        # is remembered, never the placement at the pointer or a size cut to a small screen.
        # The native frame moves and sizes the window without telling us, so that is told from the
        # window manager's own placement and from ours by time (SETTLE_MS).
        self._user_moved = False
        self._user_sized = False        # sized, and _chosen_size does not know yet
        self._chosen_size = None        # the size the user chose, None: the default
        self._default_here = None       # the default size as it fits the screen it opened on
        self._settle_timer = QTimer(self)
        self._settle_timer.setSingleShot(True)
        self._settle_timer.setInterval(SETTLE_MS)
        self._last_margins = None       # the frame's, once a window manager has said so
        self._settle_timer.timeout.connect(self.frame_margins)
        self._save_timer = QTimer(self)
        self._save_timer.setSingleShot(True)
        self._save_timer.setInterval(SAVE_POSITION_DELAY_MS)
        self._save_timer.timeout.connect(self._save_position)
        self._prev = None
        self._not_meant = False         # nobody chose `_prev` for a text, see _submitted()
        self._newest_then = ''          # the newest entry when `_prev` was set ('': there was none)
        # What to note for the window that has the focus: main.py gives the simulator's target_for,
        # which knows the windows that no text may go to (#254).
        self.target_for = lambda window: window
        # Where a window is, asked of the window system (#564).
        self.desktops = window_here.this_system(QGuiApplication.platformName())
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

        layout = QVBoxLayout(self)
        layout.setContentsMargins(*(theme.px(e, base) for e in BODY_MARGINS_EM))

        # The window's content is the correction view, shared with the main window.
        self.panel = CorrectionPanel(state=state, player=player, parent=self)
        layout.addWidget(self.panel)
        self.panel.submitted.connect(self._submitted)
        self.panel.closeRequested.connect(self.close)
        # The panel's parts, under the names the popup has always had.
        self.state = self.panel.state
        for name in ('empty_label', 'list', 'committed', 'edit', 'player', 'timeline',
                     'play_button', 'verify_button', 'shortcuts'):
            setattr(self, name, getattr(self.panel, name))

        # The way back to the default size: there only while there is something to go back from.
        self.reset_button = Button('', icon='arrow-counter-clockwise')
        self.reset_button.setToolTip(tr(RESET_TEXT))
        self.reset_button.setFocusPolicy(Qt.NoFocus)
        self.reset_button.clicked.connect(lambda _checked=False: self.reset_size())
        self.reset_button.hide()
        self.panel.recording_row.addWidget(self.reset_button)
        self.reset_shortcut = QShortcut(QKeySequence(RESET_KEY), self)
        self.reset_shortcut.activated.connect(self.reset_size)
        self._free = FREE_SIZE
        self.reset_shortcut.setEnabled(self._free)

        # The content's height follows the real font's metrics, which differ between the
        # offscreen test platform and the user's X / Windows fonts; the window is never
        # smaller than its content needs, or the bottom rows would be clipped.
        self._measure()
        self._set_size(self.default_size())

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

    def _measure(self):
        """Ask the layouts what the content needs, also at the smallest size: every part whole, the
        history list with MIN_VISIBLE_ROWS rows."""
        if self._empty:         # only the message is there; what was measured before stays
            return
        # A child's new fixed height reaches the layouts only on their next activation, and the
        # window's layout caches the panel's minimum: invalidate both so it is current now.
        self.panel.layout().invalidate()
        self.panel.updateGeometry()
        self.layout().invalidate()
        needed = self.layout().minimumSize()
        others = needed.height() - self.visible_rows() * self._row_px
        self._heights = (others, max(theme.px(POPUP_HEIGHT_EM, self._base_px),
                                     others + VISIBLE_ROWS * self._row_px))
        self._smallest = QSize(needed.width(), others + MIN_VISIBLE_ROWS * self._row_px)

    def default_size(self):
        """POPUP_WIDTH_EM x POPUP_HEIGHT_EM, but never less than the content with all its
        VISIBLE_ROWS rows."""
        return QSize(max(theme.px(POPUP_WIDTH_EM, self._base_px), self._smallest.width()),
                     self._heights[1])

    def _rows_at(self, height):
        """How many history rows a window `height` px high shows (see the module docstring)."""
        others, default = self._heights
        if height >= default:
            return VISIBLE_ROWS + (height - default) // (2 * self._row_px)
        return max(MIN_VISIBLE_ROWS, min(VISIBLE_ROWS, (height - others) // self._row_px))

    def _share_height(self, height):
        """Give the list its rows for a window `height` px high; the boxes take what is left."""
        rows = self._rows_at(height)
        if rows != self.visible_rows():
            self.panel.set_visible_rows(rows)

    def visible_rows(self):
        return self.panel.visible_rows()

    def frame_margins(self):
        """What the window system's frame adds on each side: as it is, else as it was when the
        window was last open. Before the first show only Windows knows (of a window that exists
        already); elsewhere the style's title bar height stands in for it."""
        if sys.platform == 'win32':
            self.winId()
        handle = self.windowHandle()
        margins = handle.frameMargins() if handle is not None else QMargins()
        if margins.top() > 0:
            self._last_margins = margins
        return self._last_margins or QMargins(
            0, self.style().pixelMetric(QStyle.PM_TitleBarHeight), 0, 0)

    def _fitted(self, size, available):
        """`size` cut to what the screen area `available` (QRect) has beside the frame, but not
        below the smallest size."""
        margins = self.frame_margins()
        room = QSize(available.width() - margins.left() - margins.right(),
                     available.height() - margins.top() - margins.bottom())
        return size.boundedTo(room).expandedTo(self._smallest)

    def fit_to_screen(self, available):
        """Size the popup for a screen whose available geometry is `available` (QRect): the size
        the user chose, else the default (ui-design.md: size windows against
        availableGeometry)."""
        self._measure()
        self._default_here = self._fitted(self.default_size(), available)
        size = (self._default_here if self._chosen_size is None
                else self._fitted(self._chosen_size, available))
        self._share_height(size.height())   # a hidden window hears of its size only when shown
        self._change(lambda: self._set_size(size))
        self._show_reset_button()

    def _set_size(self, size):
        if self._free:
            self.setMinimumSize(self._smallest)
            self.resize(size)
        else:
            self.setFixedSize(size)

    def _change(self, change):
        """Move or size the window without that counting as the user's doing. (Under X11 the
        event comes back from the window manager later, so a flag around the call is no use.)"""
        self._settle_timer.start()
        change()

    def _show_reset_button(self):
        wanted = (self._free and self._default_here is not None
                  and self.size() != self._default_here)
        if wanted == self.reset_button.isHidden():
            self.reset_button.setVisible(wanted)

    def reset_size(self):
        """Back to the default size (Ctrl+0 or the button), still whole on its screen, and
        remember that."""
        self._chosen_size = None
        self._user_sized = False
        margins = self.frame_margins()
        screen = self.screen().availableGeometry()
        self.fit_to_screen(screen)
        size = self.size().grownBy(margins)
        spot = fit_saved_position(self.pos(), size, margins.top(), [screen])
        if spot is not None and spot != self.pos():
            self._change(lambda: self.move(spot))
        self._user_moved = True
        self._save_timer.start()

    def resizeEvent(self, event):
        super().resizeEvent(event)
        if self._heights is None:
            return
        self._share_height(event.size().height())
        self._show_reset_button()
        if self._changed_by_user():
            self._user_sized = self._user_moved = True
            self._save_timer.start()

    # -- keyboard ownership ----------------------------------------------------

    def _note_keyboard_state(self):
        has = self.isVisible() and self.isActiveWindow()
        if self._has_keyboard and not has:
            self._lost_keyboard_at = time.monotonic()
        self._has_keyboard = has

    def changeEvent(self, event):
        if event.type() == QEvent.ActivationChange:
            self._note_keyboard_state()
        elif (event.type() == QEvent.WindowStateChange and self._free and self.isMaximized()):
            # Another program or a key can still do it; not from inside its event.
            QTimer.singleShot(0, self, self._unmaximise)
        super().changeEvent(event)

    def _unmaximise(self):
        """Back to the state and the size it had; the size it has now is not the user's choice (it
        may have arrived before the state)."""
        self._save_timer.stop()
        self._user_sized = False
        self.setWindowState(self.windowState() & ~Qt.WindowMaximized)
        self.fit_to_screen(self.screen().availableGeometry())

    def showEvent(self, event):
        super().showEvent(event)
        if self._settle_timer is not None:
            self._settle_timer.start()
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
        if self._changed_by_user():
            self._user_moved = True
            self._save_timer.start()  # restarts: written once the drag has settled

    def _changed_by_user(self):
        """Whether a move or a size that arrives now is the user's doing and to be remembered (see
        SETTLE_MS, FREE_SIZE). A maximised window is on its way back (changeEvent)."""
        timer = self._settle_timer
        return (self._free and timer is not None and not timer.isActive() and self.isVisible()
                and not self.isMaximized() and not self.isMinimized())

    def _save_position(self):
        if self._user_sized:
            self._user_sized = False
            self._chosen_size = self.size() if self.size() != self._default_here else None
        # A Wayland client is not told where its window is.
        known = not QGuiApplication.platformName().startswith('wayland')
        save_position(self.pos() if known else None, self._chosen_size)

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

    def open_popup(self, prev=None, from_tray=False):
        """
        Show the popup, to paste into `prev` (default: the window focused right now).

        The default is read BEFORE showing: once the popup is up, it is the focused
        window and there is nothing left to paste into.

        `from_tray`: `prev` is not the window the user is in, but that of the newest dictation; see _target().
        """
        if self.isVisible():
            front = self._front()
            away, screen = self._where(front, at_pointer=from_tray)     # the tray is where the pointer is
            if not away:
                # A second request while open must not re-read prev: it would now be us.
                self._take_focus()
                return
            if prev or front not in (None, str(int(self.winId()))):
                self._aim(prev, front, from_tray)
                self._newest_then = self._newest_wav()
            self._summon(front, screen)
            return
        self._aim(prev, None if prev else active_window_id(), from_tray)

        self.shortcuts.set_hotkey(popup_hotkey_keys())  # it may have changed in Settings
        # Read fresh on every open, so a new label shows; both views follow the state.
        self.state.reload()
        self._newest_then = self._newest_wav()
        self.panel.show_history(select_newest=True)

        # Fit the screen it is about to appear on: where it was last put, else the pointer's.
        saved = load_position() if self._free else None
        self._chosen_size = load_size() if self._free else None
        self.fit_to_screen(available_geometry(saved if saved is not None else QCursor.pos()))
        self._user_moved = self._user_sized = False
        if not self._place_at_saved_position():
            self._place_at_pointer()
        self.show()
        self._take_focus()

    def toggle(self):
        """Mod4+q: open if closed; pull the focus back if open but unfocused; close if it
        already has the focus. Since the popup stays open after a paste (2026-10-23), a
        plain open/close toggle would close it exactly when the user wants to return.
        Open on another virtual desktop or another monitor it comes to the user (#564): it is
        closed only where they can see it."""
        if not self.isVisible():
            self.open_popup()
            return
        # The window system's active window counts too (maintainer 2026-12-14): with fcitx5's
        # Chinese input on in the edit box, the window manager's grab of Mod4+q made Qt report
        # the popup inactive for that moment, so the first press only re-focused it.
        prev = self._front()
        away, screen = self._where(prev)
        if not away and self._holds_keyboard(prev, known=away is not None):
            self.close()  # same as Esc: records and pastes nothing
            return
        # The window the user is in right now is where the next paste should go.
        if prev:
            self._note_front(prev)
            self._newest_then = self._newest_wav()
        if away:
            self._summon(prev, screen)
        else:
            self._take_focus(keep=True)     # they see it: what they selected there stays

    def _aim(self, prev, front, from_tray):
        """Where the next paste goes: into `prev`, else into `front`, the window that the user is in."""
        if prev:
            self._prev, self._not_meant = prev, False
        else:
            self._note_front(front)
        self._not_meant |= from_tray

    # -- coming to the user (#564) ---------------------------------------------

    def _front(self):
        """The window system's active window, or None."""
        return active_window_id() or self.desktops.foreground()

    def _holds_keyboard(self, front, known):
        """`front`: the window system's active window; `known`: whether this system can be asked where a window
        is. Then only its word counts: after a request that a window manager refused, Qt goes on taking the
        popup for the active window, and the next key closed it unseen."""
        return front == str(int(self.winId())) or (not known and self.isActiveWindow())

    def _where(self, front, at_pointer=False):
        """(whether the popup is away from the user, their screen). Away is None on a system that cannot be
        asked. The user is on the monitor of the window in front, else (or with `at_pointer`) on that of the
        pointer."""
        if not self.desktops.can_tell:
            return None, None
        own = str(int(self.winId()))
        # No answer: it comes. Unless it has the keyboard, or no key would ever close it.
        found = self.desktops.look(own, front) or (
            window_here.HERE if front == own else window_here.AWAY)
        if found == window_here.HERE and front == own and not at_pointer:
            return False, self._own_screen()    # the user is in it, also when it lies across two monitors
        screens = QApplication.screens()
        number = None if at_pointer else window_here.monitor_of(
            self.desktops.place_of(front), [_in_pixels(screen) for screen in screens])
        users = (screens[number] if number is not None
                 else QApplication.screenAt(QCursor.pos()) or QApplication.primaryScreen())
        # In sight on the other monitor it comes too (#564). To leave a window there that somebody parked: False.
        on_another_monitor = users.geometry() != self._own_screen().geometry()
        return found == window_here.AWAY or on_another_monitor, users

    def _own_screen(self):
        return QApplication.screenAt(self.frameGeometry().center()) or self.screen()

    def _summon(self, front, screen):
        """Bring the open popup to the desktop that is shown and to `screen`, with the work in it as it is."""
        if self._save_timer.isActive():
            self._save_timer.stop()
            self._save_position()       # what the user did just before is theirs
        self._user_moved = False        # these moves are ours: not remembered
        start = self.pos()
        if front or self._free:
            self._go_to(screen)
        else:
            # awesome counts the desktops of each monitor apart. With no window in front it names the first
            # monitor's as the current one, and the popup goes there: so its place has to be asked for AFTER
            # the desktop, and Qt asks only for a place that differs from the last one.
            self.move(start + QPoint(0, 1))
        brought = self.desktops.bring(int(self.winId()), front)

        def arrive():
            if not self.isVisible():        # closed meanwhile
                return
            if brought() is False:          # this system cannot be asked, or not now
                self._show_anew(screen)
                return
            if not (front or self._free):
                self.move(start)
                self._go_to(screen)
            QTimer.singleShot(ARRIVED_MS, self, lambda: self._look_again(screen))
            self._take_focus(keep=True)
        self._when(lambda: brought() is not None, BRING_MS, arrive)

    def _look_again(self, screen):
        """A window manager may take no notice of the request: then the way that always works."""
        if self.isVisible() and self.desktops.look(int(self.winId()), self._front()) == window_here.AWAY:
            self._show_anew(screen)

    def _show_anew(self, screen):
        """As at every open: a new window comes up where the user is. close() and not hide(): the old window
        keeps its desktop (openbox), and Qt would go on taking it for the one with the keyboard. The panel is
        told that this is no end: what it plays goes on."""
        self.panel.moves_house = True
        try:
            self.close()
            self._go_to(screen)
            self.show()
        finally:
            self.panel.moves_house = False
        self._take_focus(keep=True)

    def _go_to(self, screen):
        """To its place on `screen`, the user's. On the monitor where it is it stays, unless the focus follows
        the pointer and the pointer is outside. Where the user's own place is remembered: that place when it is
        on `screen`, else the same spot as on the monitor it comes from."""
        there, here = self._own_screen().availableGeometry(), screen.availableGeometry()
        other = there != here
        if other:
            self.fit_to_screen(here)
        if not self._free:
            if other or not self.geometry().contains(QCursor.pos()):
                self._place_at_pointer(screen)
        elif other:
            margins, saved = self.frame_margins(), load_position()
            size = self.size().grownBy(margins)
            spot = saved and fit_saved_position(saved, size, margins.top(), [here])
            self._change(lambda: self._put(spot or same_spot(self.frameGeometry(), there, here, size)))

    def _note_front(self, front):
        """The next paste goes into `front`, the window that the user is in, unless that is one of ours: they
        looked something up there, and it may have no text box (#519). Then each entry goes into the window it
        was dictated in, and nowhere when nobody knows that one."""
        self._prev = self.target_for(front)
        self._not_meant = front is not None and any(
            window.isVisible() and str(int(window.winId())) == front for window in top_level_widgets())
        if self._not_meant and self._prev == front:
            self._prev = NO_WINDOW

    def _newest_wav(self):
        return self._entries[0][0] if self._entries else ''

    def _take_focus(self, keep=False):
        """`keep`: the cursor, the selection and the part that has the focus stay as they are."""
        if self.isMinimized():      # "show desktop" can do that although there is no button for it
            self.setWindowState(self.windowState() & ~Qt.WindowMinimized)
        self.raise_()
        self.activateWindow()
        if keep and self.focusWidget() is not None:
            self.focusWidget().setFocus()
        elif self._empty:
            self.setFocus()
        elif self.edit.isHidden():      # a recording without a text is shown (#296)
            self.list.setFocus()
        else:
            self.edit.setFocus()
            self.edit.moveCursor(QTextCursor.End)

    def _put(self, spot):
        """Put the frame's top-left at `spot`."""
        self.move(spot)
        if QGuiApplication.platformName() == 'xcb' and not self.isVisible():
            # From the second show on QWidget.move asks X11 for a place of the content, next to
            # the frame it remembers (gravity Static); i3, and awesome at times, take that for the
            # place of the frame, and the window came back lower by its title bar. This asks for
            # the frame's place (gravity NorthWest); the window must exist for that, and each
            # close destroys it (measured with tools/wm-test).
            self.winId()
            self.setGeometry(QRect(spot, self.size()))
            self.windowHandle().setFramePosition(spot)

    def _place_at_saved_position(self):
        """Move to where the user last dragged the popup, if that is still on a screen.

        Returns False (the caller then places it at the pointer) when nothing was saved or
        the saved spot is on no connected screen any more.
        """
        saved = load_position() if self._free else None
        if saved is None:
            return False
        screens = [s.availableGeometry() for s in QApplication.screens()]
        margins = self.frame_margins()
        spot = fit_saved_position(saved, self.size().grownBy(margins), margins.top(), screens)
        if spot is None:
            return False
        self._put(spot)
        # Where the window manager ties focus to the pointer, a popup that does not hold the
        # pointer is demoted at once; where it does not (Windows), the pointer is left alone.
        if FOCUS_FOLLOWS_POINTER and not self.geometry().contains(QCursor.pos()):
            QCursor.setPos(self.geometry().center())
        return True

    def _place_at_pointer(self, on=None):
        """Top-left near the pointer, clamped to the screen under it, pointer inside (below the
        title bar). `on`: the screen (QScreen) it has to be on, in whose middle it opens when the
        pointer is on another one."""
        pos = QCursor.pos()
        if on is not None and not on.geometry().contains(pos):
            pos = on.availableGeometry().center() - self.rect().center()
        screen = (on or QApplication.screenAt(pos) or QApplication.primaryScreen()).availableGeometry()
        margins = self.frame_margins()
        size = self.size().grownBy(margins)
        x = min(max(pos.x() - margins.left() - POINTER_INSET, screen.left()),
                screen.right() - size.width() + 1)
        y = min(max(pos.y() - margins.top() - POINTER_INSET, screen.top()),
                screen.bottom() - size.height() + 1)
        self._put(QPoint(x, y))
        # Clamping can in principle leave the pointer outside (a window larger than
        # the screen); focus-follows-mouse would then defeat the whole popup.
        if not self.geometry().contains(QCursor.pos()):
            QCursor.setPos(self.geometry().center())

    # -- selection / playback --------------------------------------------------

    def refresh(self):
        """Re-read the recent dictations (live update): called when a new transcription lands.

        Both views of the shared state follow; the selected entry stays selected (it shifts
        down a row) and its text box is left exactly as it is, so an edit in progress is
        never overwritten; only if nothing was selected does the newest entry get selected.
        With both closed nothing is read: each reads when it opens (#337)."""
        self.state.dictated()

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
        # #289, #296: nobody chose `_prev` for this entry when the popup was opened from the tray or over a window
        # of ours (#519), or before the entry was there (names are times). The paste goes into the window it was
        # dictated in then.
        if submission is not None and submission.wav is not None:
            submission = submission._replace(unrelated=self._not_meant or submission.wav > self._newest_then)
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
        if event.isAutoRepeat() and (
                self._empty or key in (Qt.Key_Escape, Qt.Key_Return, Qt.Key_Enter)):
            event.accept()  # a held key acts once (#400)
        elif self._empty:
            self.close()  # "close on any key"
        elif key == Qt.Key_Escape:
            self.close()
        elif key in (Qt.Key_Return, Qt.Key_Enter):
            self.submit()
        else:
            super().keyPressEvent(event)
