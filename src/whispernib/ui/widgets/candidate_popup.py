# Copyright 2026 Iblis Lin <iblis@apache.org>
# SPDX-License-Identifier: Apache-2.0
"""
The numbered list beside a selected word (#242): a Fomantic `ui popup` that holds the rows of a
dropdown menu, without ever taking the keyboard.

The text box keeps the focus while the list is up, so typing (an input method's composition too)
replaces the selection as in any editor. The owner reads the keys the list wants from the box's
own key events and calls `step` / `turn` / `active` / `close_list`; the list itself answers only the mouse:

- a press outside it, the wheel outside it, its owner's window losing the activation, moving or
  changing its size, and the box being hidden all close it;
- a click on a row emits `chosen(row)`; a click on the arrows and the wheel over the list turn its pages.

**Where it is** (maintainer, 2026-12-23, who tried it): row 1, the likeliest, is always the row next
to the word, or next to the row apart when that is there.
- It is a small window of its own (`Qt.ToolTip`, which no platform activates or lists in a task
  bar), so it goes past the edge of the owner's window: the text box is near that window's lower
  edge, and inside it there was room only above, which put row 1 farthest away. Its parent is the
  owner's window, so it dies with it. In a native Wayland session, where a program cannot say where
  a window goes, it stays inside the owner's window.
- Below the word when the screen's available area has room for a full page there. Else above it, with
  the rows turned round (1 at the bottom). Else on the side with more room, with shorter pages.
- Its left edge is at the word; near the right edge of the screen its right edge is.
- While it is open it stays on its side, whatever its length becomes.
- One column, never a row of words: words of different length with a note do not line up in a row,
  and nine of them would be as wide as the window.

**The row apart** (#406, maintainer 2026-12-26): a tenth row with the number 0, for one word that may be meant
although it sounds different, or for a word of the user (#440). It stands next to the word on both sides, then a thin
line, then rows 1 to 9 (maintainer, 2026-12-29; until then it was the farthest one, and its 0 far from the 1). The nine
keep their digits and the highlight still begins on row 1, except when the user has corrected exactly this text to that
word before (`begin_apart`, maintainer 2026-12-29). With too little room for a full page a row apart that only sounds
close is the first to go; a word of the user stays (`keep_apart`).

**The pages** (#537, maintainer 2026-12-29). More rows than MAX_ROWS, or than there is room for, are pages:
- The control (page_control.py) has a line of its own at the very end away from the word, at its right edge, behind the
  hint. With one page it is not there, and the list is the one of before.
- The box keeps its place and size: as high as a full page, as wide as the widest row of all pages. The row apart is the
  same on each page, the digits begin at 1, and the highlight goes to row 1.
- "Next" is always the less likely words: ›, the wheel down, `turn(1)`. At the ends nothing happens.
- A pointer that stands on a row after a turn has not chosen it (`CandidateList.turn`).
"""
from collections import namedtuple

from fomantic_qt import popup as fomantic_popup
from PySide6.QtCore import QEvent, QPointF, QRect, QRectF, QSize, Qt, Signal
from PySide6.QtGui import (
    QCursor, QFont, QFontInfo, QFontMetrics, QGuiApplication, QPainter, QPainterPath, QRegion, QTransform,
)
from PySide6.QtWidgets import QApplication, QWidget

from whispernib.ui import tokens
from whispernib.ui.rec_indicator import needs_mask, x11_compositor_running
from .anchored_popup import AnchoredPopup
from .colour import qcolor
from .page_control import PageControl, page_text

MAX_ROWS = 9        # of a page: the digits 1 to 9; 0 is the row apart
MIN_ROWS = 3        # with less room than this the hint goes, and then there is no list
NOTCH = 120         # of the wheel, in Qt's eighths of a degree

# In em of the list's font. The row's height is the correction view's own history row.
ROW_EXTRA_EM = 0.3
ROW_PADDING_EM = 0.5
COLUMN_GAP_EM = 0.7
APART_EM = 0.4      # between the rows and the row apart; the line is in the middle of it
CONTROL_GAP_EM = 0.2    # between the control of the pages and what is above it

Shape = namedtuple('Shape', 'rows apart hint')
# rows: of a page. apart, hint: whether the row apart and the line with the keys are shown


class CandidateList(QWidget):
    """The rows: a number, the text, and what kind of replacement it is; then, in small print at
    the end away from the word, a hint about the keys. Or one line of text."""
    chosen = Signal(int)
    turned = Signal()       # another page is shown

    def __init__(self, font, parent=None):
        super().__init__(parent)
        self.setFont(font)
        self.setFocusPolicy(Qt.NoFocus)
        self.setMouseTracking(True)
        self._rows = []         # [(text, note)] of all pages
        self._apart = None      # (text, note, the hint while it is shown), or None
        self._keep_apart = False
        self._message = ''
        self._hint = ''
        self._shown = 0         # the rows of a full page
        self._page = 0
        self._apart_shown = False
        self._hint_shown = True
        self._upwards = False
        self._active = 0
        self._pressed = None
        self._measured = {}     # `_columns` of this list
        self._wheel = 0         # what of a notch the wheel has turned
        self._pointer = None    # where the pointer was last, on the screen
        self._standing = ()     # and where it may stand since the page was turned
        self._base_px = QFontInfo(font).pixelSize()
        self._note_font = QFont(font)
        self._note_font.setPixelSize(max(1, round(self._base_px * tokens.KEYCAP_FONT_EM)))
        self.row_px = QFontMetrics(font).lineSpacing() + tokens.px(ROW_EXTRA_EM, self._base_px)
        self._gap_px = tokens.px(APART_EM, self._base_px)

        self._control_gap_px = tokens.px(CONTROL_GAP_EM, self._base_px)
        self._control = PageControl(self._note_font, self)
        self._control.hide()
        self._control.turned.connect(self.turn)

    # -- content -----------------------------------------------------------------------
    def set_rows(self, rows, message='', hint='', apart=None, keep_apart=False):
        self._rows, self._message, self._hint, self._apart = list(rows), message, hint, apart
        self._keep_apart = keep_apart
        self._measured, self._standing = {}, ()
        self._shown = min(len(self._rows), MAX_ROWS)
        self.set_page(0)

    def set_shape(self, shape, upwards):
        """`shape`: a `Shape`, how much is shown. The first row is the nearest one to the word: on top, or
        (`upwards`) at the bottom. The row apart is between them and the word."""
        self._shown, self._apart_shown, self._hint_shown = shape
        self._upwards = upwards
        self.set_page(self._page if self._page < self.pages() else 0)

    # -- the pages (#537) ----------------------------------------------------------------
    def pages(self):
        return -(-len(self._rows) // self._shown) if self._shown else 1

    def page(self):
        return self._page

    def rows_of_a_page(self):
        return self._shown

    def set_page(self, page):
        """Show a page, the highlight on its first row. Nothing changes its size."""
        self._page = page
        self._active = 0
        self._pressed = None
        self._wheel = 0
        if self.pages() > 1:
            self._control.set_page(page, self.pages())
            self._place_control()
        self._control.setVisible(self.pages() > 1)
        self.update()

    def turn(self, by):
        """Go on by `by` pages; not past the first and the last one. The pointer may stand on a row now, by
        accident: only a real move of it highlights one."""
        page = min(max(self._page + by, 0), self.pages() - 1)
        self._wheel = 0
        if page != self._page:
            self._standing = self._pointer, QCursor.pos()
            self.set_page(page)
            self.turned.emit()

    def _place_control(self):
        size = self._control.sizeHint()
        top = 0 if self._upwards else self.height() - size.height()
        self._control.setGeometry(self.width() - size.width(), top, size.width(), size.height())

    def resizeEvent(self, event):  # noqa: N802
        super().resizeEvent(event)
        self._place_control()

    def rows(self):
        """[(text, note)] of the rows of this page. The row apart has the last index, wherever it stands."""
        first = self._page * self._shown
        return self._rows[first:first + self._shown] + ([self._apart[:2]] if self._apart_shown else [])

    def number(self, row):
        """The digit of a row."""
        return 0 if self.is_apart(row) else row + 1

    def is_apart(self, row):
        return self._apart_shown and row == len(self.rows()) - 1

    def message(self):
        return self._message

    def hint(self):
        if not self._hint_shown:
            return ''
        return self._apart[2] if self._apart_shown else self._hint

    def upwards(self):
        return self._upwards

    def active(self):
        return self._active

    def set_active(self, row):
        if row != self._active and 0 <= row < len(self.rows()):
            self._active = row
            self.update()

    def hint_px(self):
        return self.row_px if self.hint() and not self._message else 0

    def control_px(self):
        """The height of the line with the control that turns the pages, at the very end away from the word."""
        return self._control.sizeHint().height() + self._control_gap_px

    def apart_px(self):
        """The height that the row apart adds."""
        return self.row_px + (self._gap_px if self._shown else 0) if self._apart_shown else 0

    def rows_px(self):
        """The height of the rows of a full page: the last page has blank ones."""
        return self._shown * self.row_px + self.apart_px()

    def _away_px(self):
        """The height of what is farther from the word than the rows."""
        return self.hint_px() + (self.control_px() if self.pages() > 1 else 0)

    def height_of(self, shape):
        """The height that the rows would need in this `Shape`."""
        apart = self.row_px + (self._gap_px if shape.rows else 0) if shape.apart else 0
        hint = self.row_px if shape.hint and (self._apart[2] if shape.apart else self._hint) else 0
        return shape.rows * self.row_px + apart + hint + (self.control_px() if len(self._rows) > shape.rows else 0)

    def shape_for(self, room):
        """The `Shape` for so much height, or None. A full page with everything, if that is possible. Else a row 0 that
        only sounds close goes first; then the pages get shorter; the hint goes before a page has less than MIN_ROWS
        rows, and without it a page may have one less. A row 0 that has to stay counts as one of them."""
        if self.height_of(self.full_shape()) <= room:
            return self.full_shape()
        count = len(self._rows)
        for apart in (True, False) if self._apart is not None and self._keep_apart else (False,):
            for hint, least in ((True, MIN_ROWS), (False, MIN_ROWS - 1)):
                for rows in range(min(MAX_ROWS, count), 0, -1):
                    shape = Shape(rows, apart, hint)
                    if (rows + apart >= least or rows == count) and self.height_of(shape) <= room:
                        return shape
        return None

    def full_shape(self):
        """The one with nothing left out, if there is room."""
        return Shape(min(len(self._rows), MAX_ROWS), self._apart is not None, True)

    def most_px(self):
        """The height of the longest list there can be."""
        return (MAX_ROWS + 2) * self.row_px + self._gap_px + self.control_px()

    def from_the_word(self):
        """The rows in the order in which they stand, the one next to the word first."""
        rows = [*range(len(self.rows()))]
        return [rows.pop(), *rows] if self._apart_shown else rows

    def row_rect(self, row):
        away = 0 if self.is_apart(row) else self.apart_px() + row * self.row_px     # from the word's end
        top = self._away_px() + self.rows_px() - self.row_px - away if self._upwards else away
        return QRect(0, top, self.width(), self.row_px)

    def hint_rect(self):
        top = self._away_px() - self.hint_px() if self._upwards else self.rows_px()
        return QRect(0, top, self.width(), self.hint_px())

    def row_at(self, point):
        return next((row for row in range(len(self.rows())) if self.row_rect(row).contains(point)),
                    None)

    # -- the popup's content protocol ----------------------------------------------------
    def _columns(self):
        """(width of the numbers, of the texts, of the notes), px, over all pages. Measured once for a list."""
        if self._apart_shown not in self._measured:
            text, note = QFontMetrics(self.font()), QFontMetrics(self._note_font)
            rows = self._rows + ([self._apart[:2]] if self._apart_shown else [])
            self._measured[self._apart_shown] = (
                max(text.horizontalAdvance(digit) for digit in '09'),
                max((text.horizontalAdvance(t) for t, _ in rows), default=0),
                max((note.horizontalAdvance(n) for _, n in rows), default=0))
        return self._measured[self._apart_shown]

    def preferred_width(self):
        padding = 2 * tokens.px(ROW_PADDING_EM, self._base_px)
        if self._message:
            return float(padding + QFontMetrics(self.font()).horizontalAdvance(self._message))
        rows = sum(self._columns()) + 2 * tokens.px(COLUMN_GAP_EM, self._base_px)
        width = padding + max(rows, QFontMetrics(self._note_font).horizontalAdvance(self.hint()))
        return float(max(width, self._control.sizeHint().width()) if self.pages() > 1 else width)

    minimum_width = preferred_width

    def height_for_width(self, _width):
        return float(self.row_px if self._message else self.rows_px() + self._away_px())

    def sizeHint(self):  # noqa: N802
        return QSize(round(self.preferred_width()), round(self.height_for_width(0)))

    # -- the mouse -----------------------------------------------------------------------
    def mouseMoveEvent(self, event):  # noqa: N802
        self._pointer = event.globalPosition().toPoint()
        if self._pointer in self._standing:
            return              # the page was turned under it
        self._standing = ()
        row = self.row_at(event.position().toPoint())
        if row is not None:
            self.set_active(row)

    def mousePressEvent(self, event):  # noqa: N802
        self._pointer = event.globalPosition().toPoint()
        if event.button() == Qt.LeftButton:
            self._pressed = self.row_at(event.position().toPoint())
        event.accept()

    def wheelEvent(self, event):  # noqa: N802
        """Down is the next page, one notch one page; the small steps of a touchpad add up to a notch. Taken at the
        ends too, or the text behind the list would scroll."""
        if self._message:
            super().wheelEvent(event)
            return
        event.accept()
        self._pointer = event.globalPosition().toPoint()
        by = event.angleDelta().y()
        if by * self._wheel < 0:        # the other way: what was left of the last turn does not count
            self._wheel = 0
        total = self._wheel + by
        notches = int(total / NOTCH)
        self.turn(-notches)
        at_the_end = self._page == (0 if total > 0 else self.pages() - 1)
        self._wheel = 0 if at_the_end else total - notches * NOTCH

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
            painter.drawText(inner, Qt.AlignLeft | Qt.AlignVCenter, str(self.number(row)))
            painter.setPen(qcolor(tokens.TEXT))
            painter.drawText(inner.adjusted(number_width + gap, 0, 0, 0),
                             Qt.AlignLeft | Qt.AlignVCenter, text)
            painter.setFont(self._note_font)
            painter.setPen(qcolor(tokens.HINT_TEXT))
            painter.drawText(inner, Qt.AlignRight | Qt.AlignVCenter, note)
        if self._apart_shown and self._shown:
            rect = self.row_rect(len(self.rows()) - 1)
            middle = rect.top() - self._gap_px / 2 if self._upwards else rect.bottom() + 1 + self._gap_px / 2
            ratio = self.devicePixelRatioF()
            line = max(1, round(ratio)) / ratio         # whole device pixels, on their grid
            painter.fillRect(QRectF(padding, round((middle - line / 2) * ratio) / ratio,
                                    self.width() - 2 * padding, line), qcolor(tokens.MENU_DIVIDER))
        if self.hint() and self.hint_rect().intersects(event.rect()):
            painter.setFont(self._note_font)
            painter.setPen(qcolor(tokens.HINT_TEXT))
            painter.drawText(self.hint_rect().adjusted(padding, 0, -padding, 0),
                             Qt.AlignLeft | Qt.AlignVCenter, self.hint())
        painter.end()


class CandidatePopup(AnchoredPopup):
    """The list at a rectangle of `target` (the text box's viewport); built once per box."""
    chosen = Signal(int)        # a row of the page on show
    turned = Signal()           # another page is shown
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
        self._list.turned.connect(self._has_turned)

    # -- state ---------------------------------------------------------------------------
    def is_open(self):
        return self.state() == 'visible'

    def count(self):
        """How many rows of this page can be picked: 0 when closed or showing a message."""
        return len(self._list.rows()) if self.is_open() else 0

    def pages(self):
        return self._list.pages() if self.is_open() else 1

    def page(self):
        """The page on show, from 0."""
        return self._list.page()

    def rows_of_a_page(self):
        """How many rows a full page has, without the row apart."""
        return self._list.rows_of_a_page()

    def turn(self, by):
        """Show the next page (1) or the one before (-1): 'next' is always the less likely words, above the word too.
        At an end nothing happens."""
        if self.is_open():
            self._list.turn(by)

    def wheelEvent(self, event):  # noqa: N802
        """On the edge around the rows: as over the rows."""
        self._list.wheelEvent(event)

    def _has_turned(self):
        self._describe()
        self.turned.emit()

    def _describe(self):
        """What a screen reader says of the list."""
        shown = self._list.rows()
        words = ', '.join(f'{self._list.number(row)} {shown[row][0]}' for row in self._list.from_the_word())
        if self._list.pages() > 1:
            words = f'{page_text(self._list.page(), self._list.pages())}: {words}'
        self.setAccessibleDescription(self._list.message() or words)

    def rows(self):
        return self._list.rows()

    def has_apart(self):
        """Whether the last of the rows on show is the row apart, the key 0."""
        return bool(self.count()) and self._list.is_apart(self.count() - 1)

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
            order = self._list.from_the_word()
            at = order.index(self._list.active()) + (-by if self.upwards() else by)
            self._list.set_active(order[at % len(order)])

    # -- the place -----------------------------------------------------------------------
    def find_place(self):
        return self._place

    def _arrange(self):
        """Choose the side, the `Shape` and the place (see the module docstring). False when there is no room."""
        target, area = self.target_rect(), self.boundary()
        everything = self._list.full_shape()
        self._list.set_shape(everything, False)
        rows = bool(self._list.rows())
        style, _width, height = self.measure('bottom left')
        full = self._list.height_for_width(0)
        chrome = height - full
        space = {'bottom': area.bottom() - target.bottom(), 'top': target.top() - area.top()}
        room = {side: px - style.distance - chrome for side, px in space.items()}

        def shape_at(side):
            if rows:
                return self._list.shape_for(room[side])
            return everything if room[side] >= full else None
        side = self._place[0].split()[0] if self.is_open() and self._place else None
        if side is None or shape_at(side) is None:
            # a message is followed by a list, which must find its room on the same side
            need = full if rows else self._list.most_px()
            side = next((s for s in ('bottom', 'top') if room[s] >= need),
                        max(('bottom', 'top'), key=room.get))
        shape = shape_at(side)
        if shape is None:
            return False
        self._list.set_shape(shape, side == 'top')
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

    def open_list(self, anchor, rows, message='', hint='', apart=None, keep_apart=False, begin_apart=False):
        """Show the first page of `rows` ([(text, note)]) with `hint` under them, or one line
        `message`, at `anchor`, a QRect in the target's coordinates; a list that is up is changed
        in place. `apart`: the row apart, (text, note, the hint that is there with it). `keep_apart`: it does not
        make room for the others. `begin_apart`: the highlight begins on it and not on row 1. False when there is
        no room for a list."""
        if self.phase() == 'out':       # the last one is still fading: end that now
            self._finish_fading()
        self._anchor = QRect(anchor)
        self._list.set_rows(rows, message, hint, apart, keep_apart)
        if not self._arrange():
            self.close_list()
            return False
        if begin_apart and self._list.is_apart(len(self._list.rows()) - 1):
            self._list.set_active(len(self._list.rows()) - 1)
        self._describe()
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
