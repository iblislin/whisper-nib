# Copyright 2026 Iblis Lin <iblis@apache.org>
# SPDX-License-Identifier: Apache-2.0
"""
The numbered list beside a selected word (#242): a Fomantic `ui popup` that holds the rows of a
dropdown menu, without ever taking the keyboard.

The text box keeps the focus while the list is up, so typing (an input method's composition too)
replaces the selection as in any editor. The owner reads the keys the list wants from the box's
own key events and calls `step` / `active` / `close_list`; the list itself answers only the mouse:

- a press outside it, the wheel outside it, its owner's window losing the activation, moving or
  changing its size, and the box being hidden all close it;
- a click on a row emits `chosen(row)`.

**Where it is** (maintainer, 2026-12-23, who tried it): row 1, the likeliest, is always the row next
to the word.
- It is a small window of its own (`Qt.ToolTip`, which no platform activates or lists in a task
  bar), so it goes past the edge of the owner's window: the text box is near that window's lower
  edge, and inside it there was room only above, which put row 1 farthest away. Its parent is the
  owner's window, so it dies with it. In a native Wayland session, where a program cannot say where
  a window goes, it stays inside the owner's window.
- Below the word when the screen's available area has room for all rows there. Else above it, with
  the rows turned round (1 at the bottom). Else on the side with room for more rows, with fewer.
- Its left edge is at the word; near the right edge of the screen its right edge is.
- While it is open it stays on its side, whatever its length becomes.
- One column, never a row of words: words of different length with a note do not line up in a row,
  and nine of them would be as wide as the window.
"""
from fomantic_qt import popup as fomantic_popup
from PySide6.QtCore import QEvent, QPointF, QRect, QRectF, QSize, Qt, Signal
from PySide6.QtGui import (
    QFont, QFontInfo, QFontMetrics, QGuiApplication, QPainter, QPainterPath, QRegion, QTransform,
)
from PySide6.QtWidgets import QApplication, QWidget

from whisperwriter.ui import tokens
from whisperwriter.ui.rec_indicator import needs_mask, x11_compositor_running
from .anchored_popup import AnchoredPopup
from .colour import qcolor

MAX_ROWS = 9        # the digits
MIN_ROWS = 3        # with less room than this there is no list

# In em of the list's font. The row's height is the correction view's own history row.
ROW_EXTRA_EM = 0.3
ROW_PADDING_EM = 0.5
COLUMN_GAP_EM = 0.7


class CandidateList(QWidget):
    """The rows: a number, the text, and what kind of replacement it is; then, in small print at
    the end away from the word, a hint about the keys. Or one line of text."""
    chosen = Signal(int)

    def __init__(self, font, parent=None):
        super().__init__(parent)
        self.setFont(font)
        self.setFocusPolicy(Qt.NoFocus)
        self.setMouseTracking(True)
        self._rows = []         # [(text, note)]
        self._message = ''
        self._hint = ''
        self._shown = 0
        self._upwards = False
        self._active = 0
        self._pressed = None
        self._base_px = QFontInfo(font).pixelSize()
        self._note_font = QFont(font)
        self._note_font.setPixelSize(max(1, round(self._base_px * tokens.KEYCAP_FONT_EM)))
        self.row_px = QFontMetrics(font).lineSpacing() + tokens.px(ROW_EXTRA_EM, self._base_px)

    # -- content -----------------------------------------------------------------------
    def set_rows(self, rows, message='', hint=''):
        self._rows, self._message, self._hint = list(rows), message, hint
        self._active, self._pressed = 0, None
        self.update()

    def set_shape(self, count, upwards):
        """Show the first `count` rows, the first one on top or (`upwards`) at the bottom."""
        self._shown, self._upwards = min(count, len(self._rows)), upwards
        self.update()

    def rows(self):
        return self._rows[:self._shown]

    def message(self):
        return self._message

    def hint(self):
        return self._hint

    def upwards(self):
        return self._upwards

    def active(self):
        return self._active

    def set_active(self, row):
        if row != self._active and 0 <= row < self._shown:
            self._active = row
            self.update()

    def hint_px(self):
        return self.row_px if self._hint and not self._message else 0

    def row_rect(self, row):
        place = self._shown - 1 - row if self._upwards else row
        top = self.hint_px() if self._upwards else 0
        return QRect(0, top + place * self.row_px, self.width(), self.row_px)

    def hint_rect(self):
        top = 0 if self._upwards else self._shown * self.row_px
        return QRect(0, top, self.width(), self.hint_px())

    def row_at(self, point):
        return next((row for row in range(self._shown) if self.row_rect(row).contains(point)),
                    None)

    # -- the popup's content protocol ----------------------------------------------------
    def _columns(self):
        """(width of the numbers, of the texts, of the notes), px."""
        text, note = QFontMetrics(self.font()), QFontMetrics(self._note_font)
        return (text.horizontalAdvance('9'),
                max((text.horizontalAdvance(t) for t, _ in self.rows()), default=0),
                max((note.horizontalAdvance(n) for _, n in self.rows()), default=0))

    def preferred_width(self):
        padding = 2 * tokens.px(ROW_PADDING_EM, self._base_px)
        if self._message:
            return float(padding + QFontMetrics(self.font()).horizontalAdvance(self._message))
        rows = sum(self._columns()) + 2 * tokens.px(COLUMN_GAP_EM, self._base_px)
        return float(padding + max(rows, QFontMetrics(self._note_font).horizontalAdvance(
            self._hint)))

    minimum_width = preferred_width

    def height_for_width(self, _width):
        return float(self.row_px * (1 if self._message else self._shown) + self.hint_px())

    def sizeHint(self):  # noqa: N802
        return QSize(round(self.preferred_width()), round(self.height_for_width(0)))

    # -- the mouse -----------------------------------------------------------------------
    def mouseMoveEvent(self, event):  # noqa: N802
        row = self.row_at(event.position().toPoint())
        if row is not None:
            self.set_active(row)

    def mousePressEvent(self, event):  # noqa: N802
        if event.button() == Qt.LeftButton:
            self._pressed = self.row_at(event.position().toPoint())
        event.accept()

    def mouseReleaseEvent(self, event):  # noqa: N802
        pressed, self._pressed = self._pressed, None
        if event.button() == Qt.LeftButton and pressed is not None \
                and self.row_at(event.position().toPoint()) == pressed:
            self.chosen.emit(pressed)
        event.accept()

    # -- painting ------------------------------------------------------------------------
    def paintEvent(self, event):  # noqa: N802
        painter = QPainter(self)
        painter.setRenderHint(QPainter.Antialiasing)
        padding = tokens.px(ROW_PADDING_EM, self._base_px)
        if self._message:
            painter.setPen(qcolor(tokens.HINT_TEXT))
            painter.drawText(self.rect().adjusted(padding, 0, -padding, 0),
                             Qt.AlignLeft | Qt.AlignVCenter, self._message)
            painter.end()
            return
        gap = tokens.px(COLUMN_GAP_EM, self._base_px)
        number_width = self._columns()[0]
        radius = tokens.scaled(tokens.RADIUS_PX, self._base_px)
        for row, (text, note) in enumerate(self.rows()):
            rect = self.row_rect(row)
            if not rect.intersects(event.rect()):
                continue
            if row == self._active:
                painter.setPen(Qt.NoPen)
                painter.setBrush(qcolor(tokens.SELECTION_BACKGROUND))
                painter.drawRoundedRect(QRectF(rect), radius, radius)
            inner = rect.adjusted(padding, 0, -padding, 0)
            painter.setFont(self.font())
            painter.setPen(qcolor(tokens.HINT_TEXT))
            painter.drawText(inner, Qt.AlignLeft | Qt.AlignVCenter, str(row + 1))
            painter.setPen(qcolor(tokens.TEXT))
            painter.drawText(inner.adjusted(number_width + gap, 0, 0, 0),
                             Qt.AlignLeft | Qt.AlignVCenter, text)
            painter.setFont(self._note_font)
            painter.setPen(qcolor(tokens.HINT_TEXT))
            painter.drawText(inner, Qt.AlignRight | Qt.AlignVCenter, note)
        if self._hint and self.hint_rect().intersects(event.rect()):
            painter.setFont(self._note_font)
            painter.setPen(qcolor(tokens.HINT_TEXT))
            painter.drawText(self.hint_rect().adjusted(padding, 0, -padding, 0),
                             Qt.AlignLeft | Qt.AlignVCenter, self._hint)
        painter.end()


class CandidatePopup(AnchoredPopup):
    """The list at a rectangle of `target` (the text box's viewport); built once per box."""
    chosen = Signal(int)
    _watched = None     # the application, while the list is up (the base's __init__ asks already)
    _place = None       # (Fomantic position, the box) of the list as it is now

    def __init__(self, target, font):
        self._list = CandidateList(font)
        platform = QGuiApplication.platformName()
        super().__init__(target, position='bottom left', hover=False, width='flowing',
                         widget=self._list, accessible_text='',
                         top_level=not platform.startswith('wayland'))
        self.setObjectName('candidate_popup')
        # A tip lets the mouse through; this one is clicked. (`hoverable` would close it as soon
        # as the pointer left it.) The attribute goes first: with it Qt sets the flag again.
        self.setAttribute(Qt.WA_TransparentForMouseEvents, False)
        if self.isWindow():
            self.setWindowFlag(Qt.WindowTransparentForInput, False)
            self.setWindowFlag(Qt.WindowDoesNotAcceptFocus, True)
            self.setAttribute(Qt.WA_QuitOnClose, False)
        # X11 without a compositing manager: a translucent window is black where nothing is
        # painted, so it is cut to the box and its arrow, without shadow and fading.
        self.masked = self.isWindow() and needs_mask(
            platform, x11_compositor_running() if platform == 'xcb' else True)
        self._list.chosen.connect(self.chosen)

    # -- state ---------------------------------------------------------------------------
    def is_open(self):
        return self.state() == 'visible'

    def count(self):
        """How many rows can be picked: 0 when closed or showing a message."""
        return len(self._list.rows()) if self.is_open() else 0

    def rows(self):
        return self._list.rows()

    def message(self):
        return self._list.message()

    def hint(self):
        return self._list.hint()

    def upwards(self):
        """Whether the list is above the word, row 1 at its bottom."""
        return self._list.upwards()

    def active(self):
        return self._list.active()

    def row_rect(self, row):
        """Row `row` in the popup's coordinates."""
        return self._list.row_rect(row).translated(self._list.pos())

    def screen_box(self):
        """The list's box, without its shadow, in screen coordinates."""
        box = self.box_rect().toAlignedRect()
        return QRect(self.mapToGlobal(box.topLeft()), box.size())

    def step(self, by):
        """Move the highlight by rows as the eye sees them, down for a positive number, round the
        ends."""
        if self.count():
            by = -by if self.upwards() else by
            self._list.set_active((self._list.active() + by) % self.count())

    # -- the place -----------------------------------------------------------------------
    def find_place(self):
        return self._place

    def _arrange(self):
        """Choose the side, the number of rows and the place (see the module docstring). False
        when not even MIN_ROWS fit."""
        target, area = self.target_rect(), self.boundary()
        self._list.set_shape(MAX_ROWS, False)
        rows = self._list.rows()
        wanted = len(rows) or 1
        style, _width, height = self.measure('bottom left')
        chrome = height - wanted * self._list.row_px
        space = {'bottom': area.bottom() - target.bottom(), 'top': target.top() - area.top()}
        fits = {side: int((room - style.distance - chrome) // self._list.row_px)
                for side, room in space.items()}
        least = min(MIN_ROWS, wanted)
        side = self._place[0].split()[0] if self.is_open() and self._place else None
        if side is None or fits[side] < least:
            # a message is followed by a list, which must find its room on the same side
            full = wanted if rows else MAX_ROWS
            side = next((s for s in ('bottom', 'top') if fits[s] >= full),
                        max(('bottom', 'top'), key=fits.get))
        if fits[side] < least:
            return False
        self._list.set_shape(min(wanted, fits[side]), side == 'top')
        _style, width, height = self.measure('bottom left')      # with the rows it shows now
        position = f'{side} left'
        box = fomantic_popup.place(position, target, width, height, style.distance)
        if box.right() > area.right():
            position = f'{side} right'
            box = fomantic_popup.place(position, target, width, height, style.distance)
        box.moveLeft(max(area.left(), min(box.left(), area.right() - box.width())))
        self._place = (position, box)
        return True

    def _cut(self):
        """The mask of a window that cannot be translucent."""
        path = QPainterPath()
        style = self.style_now()
        path.addRoundedRect(self.box_rect(), style.box.radius, style.box.radius)
        half = style.arrow.size / 2 + 1
        arrow = QPainterPath()
        arrow.addRect(QRectF(-half, -half, 2 * half, 2 * half))
        centre = fomantic_popup.arrow_centre(style, self.box_rect(), self.position())
        turned = QTransform().translate(centre.x(), centre.y()).rotate(45)
        path = path.united(turned.map(arrow))
        self.setMask(QRegion(path.toFillPolygon().toPolygon()))

    # -- showing -------------------------------------------------------------------------
    def _finish_fading(self):
        for animation in self.animations():
            animation.setCurrentTime(animation.duration())

    def open_list(self, anchor, rows, message='', hint=''):
        """Show `rows` ([(text, note)], at most MAX_ROWS) with `hint` under them, or one line
        `message`, at `anchor`, a QRect in the target's coordinates; a list that is up is changed
        in place. False when not even MIN_ROWS of them fit."""
        if self.phase() == 'out':       # the last one is still fading: end that now
            self._finish_fading()
        self._anchor = QRect(anchor)
        self._list.set_rows(rows, message, hint)
        if not self._arrange():
            self.close_list()
            return False
        self.setAccessibleDescription(message or ', '.join(
            f'{number} {text}' for number, (text, _) in enumerate(self._list.rows(), 1)))
        if self.is_open():
            self.relayout_popup()
            self._list.update()
        else:
            self.setAttribute(Qt.WA_TransparentForMouseEvents, False)
            self.show_popup()
            self._watch(True)
            if self.masked:
                self._finish_fading()
        if self.masked:
            self._cut()
        return True

    def close_list(self):
        """Fade out; inside the owner's window the mouse goes through at once. (On a window that
        attribute would change its flags, for good.)"""
        if self.is_open():
            self._watch(False)
            if not self.isWindow():
                self.setAttribute(Qt.WA_TransparentForMouseEvents, True)
            self.hide_popup()
            if self.masked:
                self._finish_fading()

    def closeEvent(self, event):  # noqa: N802
        """Closed by the system or by the program's end: at once. The base class refuses a close and
        fades out instead, and one window that refuses keeps QApplication.quit() from ending the
        program, whenever Qt asked this window before its owner's."""
        self.close_list()
        self._finish_fading()
        super().closeEvent(event)

    def _watch(self, on):
        if on and self._watched is None:
            self._watched = QApplication.instance()
            self._watched.installEventFilter(self)
        elif not on and self._watched is not None:
            self._watched.removeEventFilter(self)
            self._watched = None

    def eventFilter(self, watched, event):  # noqa: N802
        kind = event.type()
        if self._watched is not None:
            if kind in (QEvent.MouseButtonPress, QEvent.Wheel):
                if not self.box_rect().contains(QPointF(self.mapFromGlobal(event.globalPosition().toPoint()))):
                    self.close_list()
            elif kind in (QEvent.WindowDeactivate, QEvent.Resize, QEvent.Move):
                if watched is self.target().window():
                    self.close_list()
            elif kind == QEvent.Hide and watched is self.target():
                self.close_list()
        return super().eventFilter(watched, event)
