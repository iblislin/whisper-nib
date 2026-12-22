# Copyright 2026 Iblis Lin <iblis@apache.org>
# SPDX-License-Identifier: Apache-2.0
"""
The numbered list beside a selected word (#242): a Fomantic `ui popup` that holds the rows of a
dropdown menu, without ever taking the keyboard.

The text box keeps the focus while the list is up, so typing (an input method's composition too)
replaces the selection as in any editor. The owner reads the keys the list wants from the box's
own key events and calls `step` / `active` / `close_list`; the list itself answers only the mouse:

- a press outside it, the wheel outside it, the window losing the activation or changing its size,
  and the box being hidden all close it;
- a click on a row emits `chosen(row)`.

`open_list` shows as many rows as fit between the window's and the screen's edges (Fomantic's own
position search puts the list below the word, else above it), and says how many those are.
"""
from PySide6.QtCore import QEvent, QRect, QRectF, QSize, Qt, Signal
from PySide6.QtGui import QFont, QFontInfo, QFontMetrics, QPainter
from PySide6.QtWidgets import QApplication, QWidget

from whisperwriter.ui import tokens
from .anchored_popup import AnchoredPopup
from .colour import qcolor

MIN_ROWS = 3        # with less room than this there is no list

# In em of the list's font. The row's height is the correction view's own history row.
ROW_EXTRA_EM = 0.3
ROW_PADDING_EM = 0.5
COLUMN_GAP_EM = 0.7


class CandidateList(QWidget):
    """The rows: a number, the text, and what kind of replacement it is; or one line of text."""
    chosen = Signal(int)

    def __init__(self, font, parent=None):
        super().__init__(parent)
        self.setFont(font)
        self.setFocusPolicy(Qt.NoFocus)
        self.setMouseTracking(True)
        self._rows = []         # [(text, note)]
        self._message = ''
        self._shown = 0
        self._active = 0
        self._pressed = None
        self._base_px = QFontInfo(font).pixelSize()
        self._note_font = QFont(font)
        self._note_font.setPixelSize(max(1, round(self._base_px * tokens.KEYCAP_FONT_EM)))
        self.row_px = QFontMetrics(font).lineSpacing() + tokens.px(ROW_EXTRA_EM, self._base_px)

    # -- content -----------------------------------------------------------------------
    def set_rows(self, rows, message=''):
        self._rows, self._message = list(rows), message
        self._shown, self._active, self._pressed = len(self._rows), 0, None
        self.update()

    def set_shown(self, count):
        """Show only the first `count` rows (there is no room for more)."""
        self._shown = min(count, len(self._rows))

    def rows(self):
        return self._rows[:self._shown]

    def message(self):
        return self._message

    def active(self):
        return self._active

    def set_active(self, row):
        if row != self._active and 0 <= row < self._shown:
            self._active = row
            self.update()

    def row_rect(self, row):
        return QRect(0, row * self.row_px, self.width(), self.row_px)

    def row_at(self, point):
        row = point.y() // self.row_px
        return row if self.rect().contains(point) and 0 <= row < self._shown else None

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
        return float(padding + sum(self._columns())
                     + 2 * tokens.px(COLUMN_GAP_EM, self._base_px))

    minimum_width = preferred_width

    def height_for_width(self, _width):
        return float(self.row_px * (1 if self._message else self._shown))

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
        painter.end()


class CandidatePopup(AnchoredPopup):
    """The list at a rectangle of `target` (the text box's viewport); built once per box."""
    chosen = Signal(int)
    _watched = None     # the application, while the list is up (the base's __init__ asks already)

    def __init__(self, target, font):
        self._list = CandidateList(font)
        super().__init__(target, position='bottom left', hover=False, width='flowing',
                         widget=self._list, accessible_text='')
        self.setObjectName('candidate_popup')
        # A tip lets the mouse through; this one is clicked. (`hoverable` would close it as soon
        # as the pointer left it.)
        self.setAttribute(Qt.WA_TransparentForMouseEvents, False)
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

    def active(self):
        return self._list.active()

    def row_rect(self, row):
        """Row `row` in the popup's coordinates."""
        return self._list.row_rect(row).translated(self._list.pos())

    def step(self, by):
        """Move the highlight, round the ends."""
        if self.count():
            self._list.set_active((self._list.active() + by) % self.count())

    # -- showing -------------------------------------------------------------------------
    def open_list(self, anchor, rows, message=''):
        """Show `rows` ([(text, note)], at most nine) or one line `message` at `anchor`, a QRect in
        the target's coordinates; a list that is up is changed in place. False when not even
        MIN_ROWS of them fit."""
        if self.phase() == 'out':       # the last one is still fading: end that now
            for animation in self.animations():
                animation.setCurrentTime(animation.duration())
        self._anchor = QRect(anchor)
        self._list.set_rows(rows, message)
        least = min(MIN_ROWS, len(rows))
        for shown in range(len(rows), least - 1, -1):
            self._list.set_shown(shown)
            if self._find_position() is not None:
                break
        else:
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
        return True

    def close_list(self):
        """Fade out; the mouse goes through at once."""
        if self.is_open():
            self._watch(False)
            self.setAttribute(Qt.WA_TransparentForMouseEvents, True)
            self.hide_popup()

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
                if not self._box_contains(event.globalPosition().toPoint()):
                    self.close_list()
            elif kind in (QEvent.WindowDeactivate, QEvent.Resize):
                if watched is self.window():
                    self.close_list()
            elif kind == QEvent.Hide and watched is self._target:
                self.close_list()
        return super().eventFilter(watched, event)
