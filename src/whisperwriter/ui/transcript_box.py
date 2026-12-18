# Copyright 2026 Iblis Lin <iblis@apache.org>
# SPDX-License-Identifier: Apache-2.0
"""
The transcript box (#89): what a continuous session has said so far, in a window of its own beside
the REC label (it used to pile up inside the label, which squeezed long sentences out).

It is a Fomantic `ui label` look like the REC label: the same rounded fill at the opacity setting,
the label's padding and grey text (`TRANSCRIPT_BOX_TEXT`), and the label's inertness -- never
focusable, never activated, always on top, input-transparent (the same window flags, see
rec_indicator.py for why each one is there). The text flows on up to the whole width of the one
screen the label is on and shows the newest SESSION_TEXT_MAX_LINES lines.

This module only draws and places. The owner (`RecIndicator`) decides WHEN the box shows, which
font it has, its typing speed and where the label is: it hands all of them to `place()`.

New text types in one character at a time (#89 follow-up): `place()` is given the full text, the box
shows the part typed so far, and its own timer types the next character (`advance_typing()`).

While a segment is being recognised (#108) `place(..., recognising=True)` makes the box draw a
spinner (ui/widgets/spinner.py) right after the last shown character, one line high. The box always
keeps the spinner's width free after the last character, shown or not, so the box never changes
size when the spinner comes and goes: it wraps and sizes as if the spinner were there. An empty box
with a segment in flight is closed and shows nothing until its text arrives (#108). One timer
repaints the turn, and runs only while the spinner is on and the box is shown.
"""
import time

from PySide6.QtCore import QPointF, QRectF, QTextBoundaryFinder, QTimer, Qt
from PySide6.QtGui import (
    QFont, QFontInfo, QFontMetrics, QFontMetricsF, QPainter, QTextLayout, QTextOption,
)
from PySide6.QtWidgets import QApplication, QWidget

from whisperwriter.ui.joined_shape import EDGE_CORNERS, rounded_path, rounded_region
from whisperwriter.ui.theme import (
    ABSOLUTE_RADIUS_PX, BADGE_MARGIN_EM, BASE_FONT_PT, LABEL_BACKGROUND, LABEL_PADDING_EM,
    PARTIAL_TEXT_OPACITY, SEMANTIC_REM_PX, SESSION_TEXT_MAX_LINES, TRANSCRIPT_BOX_TEXT,
)
from whisperwriter.ui.tokens import (
    SPINNER_FRAME_MS, TRANSCRIPT_SPINNER_GAP_EM, TYPING_CATCH_UP_MS, TYPING_CHAR_MS,
)
from whisperwriter.ui.widgets.colour import qcolor
from whisperwriter.ui.widgets.spinner import NibSpinnerPainter


def wrap_lines_reserving(text, font, width, reserve):
    """`wrap_lines`, with `reserve` px kept free after the last character: when the last line
    would leave less room than that, it is wrapped again `reserve` px narrower (the lines above it
    are as `wrap_lines` broke them), so a spinner that follows the text never leaves the box."""
    lines = wrap_lines(text, font, width)
    if not lines:
        return lines
    if QFontMetrics(font).horizontalAdvance(lines[-1]) + reserve <= width:
        return lines
    return lines[:-1] + wrap_lines(lines[-1], font, max(1, width - reserve))


def wrap_lines(text, font, width):
    """`text` broken into lines no wider than `width` px in `font`: a Han text anywhere, a Latin
    one between words, and Qt's line-breaking rules keep a closing mark (」，。) off the start of
    a line and an opening one (「) off its end. The lines joined are the text (#75)."""
    if not text:
        return []
    layout = QTextLayout(text, font)
    option = QTextOption()
    option.setWrapMode(QTextOption.WrapAtWordBoundaryOrAnywhere)
    layout.setTextOption(option)
    lines = []
    layout.beginLayout()
    while True:
        line = layout.createLine()
        if not line.isValid():
            break
        line.setLineWidth(width)
        lines.append(text[line.textStart():line.textStart() + line.textLength()])
    layout.endLayout()
    return lines


def grapheme_ends(text):
    """The index just past each user-perceived character of `text`, ascending; the last one is
    len(text). A surrogate pair or a combining sequence is one character, never split."""
    if not text:
        return []
    # QTextBoundaryFinder counts UTF-16 code units: map its positions back to indices of `text`.
    unit_index = {}
    units = 0
    for index, char in enumerate(text):
        unit_index[units] = index
        units += 2 if ord(char) > 0xFFFF else 1
    unit_index[units] = len(text)
    finder = QTextBoundaryFinder(QTextBoundaryFinder.Grapheme, text)
    ends = []
    position = finder.toNextBoundary()
    while position != -1:
        ends.append(unit_index[position])
        position = finder.toNextBoundary()
    return ends


class TranscriptBox(QWidget):
    def __init__(self, masked, opacity_source):
        """masked: the window is opaque and cut to the box's shape (X11 without a compositor, as
        the label decides it); opacity_source: a callable returning the fill's opacity, 0..1."""
        super().__init__(None)
        self.masked = masked
        self._opacity_source = opacity_source
        self.setWindowFlags(
            Qt.FramelessWindowHint
            | Qt.WindowStaysOnTopHint
            | Qt.X11BypassWindowManagerHint
            | Qt.WindowTransparentForInput
            | Qt.WindowDoesNotAcceptFocus
            | Qt.Tool
        )
        self.setAttribute(Qt.WA_ShowWithoutActivating)
        self.setAttribute(Qt.WA_TransparentForMouseEvents)
        self.setAttribute(Qt.WA_TranslucentBackground, not masked)
        self.setFocusPolicy(Qt.NoFocus)
        self._text = ''
        self._final_len = 0         # _text[:_final_len] is settled, the rest provisional (#71)
        self._lines = []
        self._wrap_width = 0
        self._wrapped = None        # ((text, font key, width), all the wrapped lines): kept
        self._single_line = False   # the shown text is one line: centred in the box (#93 follow-up)
        self._ends = []             # grapheme_ends(self._text): where each character ends
        self._shown = 0             # the shown part is _text[:_shown], always a character boundary
        self._placement = None      # (font, label rect, above, screen) of the last place() with text
        self._step_ms = 0           # the interval between two characters now (see _take_new_text)
        self._typing_ms = TYPING_CHAR_MS    # the step per character for the next text (see place)
        self._timer = QTimer(self)  # types the next character when it fires (advance_typing)
        self._timer.setSingleShot(True)
        self._timer.timeout.connect(self.advance_typing)
        self._square = frozenset()  # the corners on the edge shared with REC (#93), square
        self._recognising = False   # a segment is being recognised: the spinner shows (#108)
        self._spinner = NibSpinnerPainter()     # how a frame looks and how the turn is paced
        self._clock = time.monotonic            # seconds; tests replace it
        self._spin_started = 0.0                # the clock when the spinner came on
        self._painted_phase = None              # the phase of the last frame the timer asked for
        self._spin_timer = QTimer(self)         # repaints the turn; runs only while it is seen
        self._spin_timer.setInterval(SPINNER_FRAME_MS)
        self._spin_timer.timeout.connect(self._tick_spinner)

    # -- what it holds ---------------------------------------------------------------------------

    def text(self):
        return self._text

    def lines(self):
        """The lines drawn: the newest SESSION_TEXT_MAX_LINES of the wrapped text."""
        return list(self._lines)

    def text_color(self):
        return qcolor(TRANSCRIPT_BOX_TEXT)

    def provisional(self):
        """The grey end of the text (#71): what the live preview may still change; '' when none."""
        return self._text[self._final_len:]

    def provisional_color(self):
        """The text colour at the opacity of the label's partial text (#66), so the preview's
        unsettled words are the grey the label used for them."""
        color = self.text_color()
        color.setAlphaF(color.alphaF() * PARTIAL_TEXT_OPACITY)
        return color

    def line_runs(self, index):
        """Line `index` of `lines()` as [(text, provisional)] runs, in order (#71): the part of it
        that belongs to the settled text, then the part that is provisional; an empty run is left
        out."""
        start = len(self.shown_text()) - sum(len(line) for line in self._lines[index:])
        line = self._lines[index]
        split = min(max(self._final_len - start, 0), len(line))
        return [(part, grey) for part, grey in ((line[:split], False), (line[split:], True)) if part]

    def square_corners(self):
        """The corners drawn square: the ones on the edge it shares with REC that lie under REC's
        width (#93). Empty while the box is closed."""
        return set(self._square)

    # -- the spinner (#108) -----------------------------------------------------------------------

    def recognising(self):
        """Whether the spinner is on: a segment is being recognised."""
        return self._recognising

    def spinner_side(self):
        """The spinner's side in px: one line, the line's height."""
        return QFontMetrics(self.font()).height()

    def spinner_reserve(self):
        """The width kept free after the last character: the gap and the spinner, always, so the
        box does not change size when the spinner toggles."""
        return round(TRANSCRIPT_SPINNER_GAP_EM * self._em()) + self.spinner_side()

    def spinner_timer_active(self):
        """Whether the timer that repaints the turn is running (only while the spinner is on and
        the box is shown)."""
        return self._spin_timer.isActive()

    def spinner_phase(self):
        """How far through its turn the nib is now, 0..1 (eased, 0 while it rests between turns)."""
        period = self._spinner.period_ms
        elapsed_ms = (self._clock() - self._spin_started) * 1000.0
        return self._spinner.ease((elapsed_ms % period) / period)

    def spinner_rect(self):
        """Where the spinner is drawn (box coordinates): a square one line high, right after the
        last shown character on the last line, vertically centred on that line; alone and centred
        while the box has text but none of it is typed yet (an empty box is closed). None while the
        spinner is off."""
        if not self._recognising:
            return None
        pad_v, _pad_h = self._padding()
        side = self.spinner_side()
        dpr = self.devicePixelRatioF()
        if self._lines:
            index = len(self._lines) - 1
            advance = QFontMetricsF(self.font()).horizontalAdvance(self._lines[index])
            gap = self.spinner_reserve() - side
            left = self.line_x(index) + advance + gap
            top = pad_v + index * side
        else:
            left = (self.width() - side) / 2
            top = pad_v
        return QRectF(round(left * dpr) / dpr, round(top * dpr) / dpr, side, side)

    def _tick_spinner(self):
        """The timer's frame: repaint the spinner's square, unless the nib has not moved since the
        last frame (the rest between two turns)."""
        rect = self.spinner_rect()
        phase = self.spinner_phase()
        if rect is None or phase == self._painted_phase:
            return
        self._painted_phase = phase
        self.update(rect.toAlignedRect())

    def _sync_spinner_timer(self):
        if self._recognising and self.isVisible():
            if not self._spin_timer.isActive():
                self._spin_timer.start()
        else:
            self._spin_timer.stop()

    def showEvent(self, event):
        super().showEvent(event)
        self._sync_spinner_timer()

    def hideEvent(self, event):
        super().hideEvent(event)
        self._sync_spinner_timer()

    # -- geometry --------------------------------------------------------------------------------

    def _em(self):
        return QFontInfo(self.font()).pixelSize()

    def _padding(self):
        """(vertical, horizontal) padding in px: the label's, in em of the box's own font."""
        return tuple(round(e * self._em()) for e in LABEL_PADDING_EM)

    @staticmethod
    def screen_margin():
        """The gap kept to the screen's sides: the label's own margin to its edge."""
        return round(BADGE_MARGIN_EM * QFontInfo(QApplication.font()).pixelSize())

    def _max_width(self, screen):
        return max(1, screen.width() - 2 * self.screen_margin())

    def wrap_width(self):
        """How wide a line of text may be: the whole width of the screen less the margins and the
        box's own padding (what it was last placed on)."""
        return self._wrap_width

    def corner_radius(self):
        """4 px at the 14 px rem, at the base font: the label's radius."""
        base = QFont()
        base.setPointSize(BASE_FONT_PT)
        return ABSOLUTE_RADIUS_PX * QFontInfo(base).pixelSize() / SEMANTIC_REM_PX

    # -- placing ---------------------------------------------------------------------------------

    def place(self, text, font, label_rect, above, screen, typing_ms=TYPING_CHAR_MS,
              recognising=False, provisional=''):
        """Show `text` in `font` touching the label at `label_rect` (global px): directly above it
        when `above`, else directly below it, with no gap (#93), on `screen` (the available area of
        the label's screen). Nothing to show closes the box. The width is the text's until it fills
        a line, then the whole screen's less its margins, so a long text never makes the box jump
        as it grows; it is never narrower than the label, and is centred on the label (its middle
        is the label's middle, so a box of the label's width lands exactly on its left edge), unless
        the screen's edge moves it back inside the margin. `typing_ms` is the milliseconds per
        character for the text this call takes (misc.transcript_typing_ms, handed in by the owner the
        way it hands the font); 0 shows the whole text at once. `recognising` (#108) is whether a
        segment is being recognised: the spinner then follows the last shown character. With no text
        at all the box closes, recognising or not: a segment in flight shows nothing until its text
        arrives (#108). `provisional` (#71) follows the text and is drawn in grey
        (`provisional_color`): the live preview's text that may still change. The two are typed,
        wrapped and laid out as one text."""
        if recognising and not self._recognising:
            self._spin_started = self._clock()      # a turn starts when the spinner comes on
        self._recognising = recognising             # kept while the box is closed (no text yet)
        self._final_len = len(text)
        text = text + provisional
        if not text:
            self._text, self._ends, self._shown, self._lines = '', [], 0, []
            self._square = frozenset()
            self._placement = None
            self._timer.stop()
            self._spin_timer.stop()
            self.hide()
            return
        self._placement = (font, label_rect, above, screen)
        self._typing_ms = typing_ms
        if text != self._text:
            self._take_new_text(text)
        self._relayout()
        self._sync_spinner_timer()

    def shown_text(self):
        """The part of the text drawn so far: all of it once typed out, a prefix of it while typing."""
        return self._text[:self._shown]

    def typing_pending(self):
        """Whether characters are still waiting to be typed out (the timer is then running)."""
        return self._shown < len(self._text)

    def typing_step_ms(self):
        """The interval between two characters now: the step the box was given (place's typing_ms), or
        less while a backlog has to be typed out within TYPING_CATCH_UP_MS (see _take_new_text)."""
        return self._step_ms

    def advance_typing(self):
        """Type the next character: one user-perceived character more is shown, the box is laid out
        again, and the timer is re-armed while characters still wait. The timer calls this; tests call
        it directly. Returns whether a character was shown."""
        if not self.typing_pending():
            self._timer.stop()
            return False
        self._shown = next(end for end in self._ends if end > self._shown)
        self._relayout()
        if self.typing_pending():
            self._timer.start(self._step_ms)
        else:
            self._timer.stop()
        return True

    def _take_new_text(self, text):
        """Take a new full text. The part already shown stays shown while the new text starts with it,
        so typing carries on past it; a text that does not start with it (replaced or corrected) shows
        at once, with no retyping. The characters still waiting are typed one per step, every
        the box's step (place's typing_ms), and the step is shortened when a backlog of N characters
        would take longer than TYPING_CATCH_UP_MS at that speed: the step becomes TYPING_CATCH_UP_MS // N,
        so the backlog is typed in TYPING_CATCH_UP_MS. With the effect off (a step of 0) the text shows
        at once."""
        ends = grapheme_ends(text)
        if self._typing_ms == 0 or not text.startswith(self.shown_text()):
            shown = len(text)
        else:
            # The new text may have joined the last shown character to a combining mark: keep the
            # shown part on a character boundary of the new text.
            shown = max((end for end in ends if end <= self._shown), default=0)
        self._text, self._ends, self._shown = text, ends, shown
        waiting = sum(1 for end in ends if end > shown)
        if waiting:
            self._step_ms = max(1, min(self._typing_ms, TYPING_CATCH_UP_MS // waiting))
            self._timer.start(self._step_ms)
        else:
            self._timer.stop()

    def _relayout(self):
        """Lay the box out from the shown part of the text and place it touching REC, as the last
        place() with text asked: the width is the shown text's, and the box is centred on REC."""
        font, label_rect, above, screen = self._placement
        if font != self.font():
            self.setFont(font)
        pad_v, pad_h = self._padding()
        max_width = self._max_width(screen)
        self._wrap_width = max_width - 2 * pad_h
        shown = self.shown_text()
        reserve = self.spinner_reserve()
        key = (shown, font.key(), self._wrap_width, reserve)
        if self._wrapped is None or self._wrapped[0] != key:
            self._wrapped = (key, wrap_lines_reserving(shown, self.font(), self._wrap_width, reserve))
        wrapped = self._wrapped[1]
        self._lines = wrapped[-SESSION_TEXT_MAX_LINES:]
        self._single_line = len(wrapped) == 1
        metrics = QFontMetrics(self.font())
        if len(wrapped) > 1:
            width = max_width
        else:
            widest = self._lines[0] if self._lines else ''
            width = min(max_width, metrics.horizontalAdvance(widest) + reserve + 2 * pad_h)
        width = max(width, label_rect.width())
        height = max(1, len(self._lines)) * metrics.height() + 2 * pad_v
        margin = self.screen_margin()
        # Centred on REC (#93): the floor division puts a box of REC's width exactly on REC's left
        # edge for odd and even widths alike. The screen's edge then moves it.
        centred = label_rect.left() + (label_rect.width() - width) // 2
        left = min(max(centred, screen.left() + margin),
                   screen.left() + screen.width() - margin - width)
        top = label_rect.top() - height if above else label_rect.bottom() + 1
        top = min(max(top, screen.top()), screen.top() + screen.height() - height)
        self.setGeometry(left, top, width, height)
        self._square = self._joined_corners(label_rect, above)
        self._refresh_shape()
        if not self.isVisible():
            self.show()
            self.raise_()

    def _joined_corners(self, label_rect, above):
        """The corners of the edge the box shares with the label that lie under the label's
        width: square. A box corner beyond the label's width keeps its radius (#93)."""
        left_corner, right_corner = EDGE_CORNERS['bottom' if above else 'top']
        box = self.geometry()
        square = set()
        if label_rect.left() <= box.left() <= label_rect.right():
            square.add(left_corner)
        if label_rect.left() <= box.right() <= label_rect.right():
            square.add(right_corner)
        return frozenset(square)

    def _refresh_shape(self):
        """Repaint, and re-cut the window to the current shape when there is no compositor."""
        if self.masked:
            self.setMask(self.label_region())
        self.update()

    # -- painting --------------------------------------------------------------------------------

    def fill_color(self):
        """The fill as painted: the label colour, at the opacity setting (unless the window is
        masked: without a compositor an alpha fill would just darken to black)."""
        fill = qcolor(LABEL_BACKGROUND)
        if not self.masked:
            fill.setAlphaF(fill.alphaF() * self._opacity_source())
        return fill

    def line_x(self, index):
        """Where line `index` starts, in px from the box's left. A single line is centred in the
        padded area (when the box is only as wide as its text, that is the padding alone); wrapped
        text is left-aligned. Snapped to a device pixel, like the baselines."""
        pad_h = self._padding()[1]
        if not self._single_line:
            return pad_h
        dpr = self.devicePixelRatioF()
        advance = QFontMetricsF(self.font()).horizontalAdvance(self._lines[index])
        if self._recognising:
            advance += self.spinner_reserve()       # the line and its spinner are centred together
        return round((pad_h + (self.width() - 2 * pad_h - advance) / 2) * dpr) / dpr

    def paintEvent(self, event):
        painter = QPainter(self)
        painter.setFont(self.font())
        painter.setRenderHint(QPainter.Antialiasing)
        painter.setPen(Qt.NoPen)
        painter.setBrush(self.fill_color())
        painter.drawPath(rounded_path(QRectF(self.rect()), self.corner_radius(), self._square))
        pad_v, _pad_h = self._padding()
        colors = {False: self.text_color(), True: self.provisional_color()}
        metrics = QFontMetricsF(self.font())
        dpr = self.devicePixelRatioF()
        for index in range(len(self._lines)):
            baseline = round((pad_v + index * QFontMetrics(self.font()).height() + metrics.ascent())
                             * dpr) / dpr
            x = self.line_x(index)
            for part, grey in self.line_runs(index):
                painter.setPen(colors[grey])
                painter.drawText(QPointF(x, baseline), part)
                x += metrics.horizontalAdvance(part)
        spinner = self.spinner_rect()
        if spinner is not None:
            self._spinner.paint(painter, spinner, self.spinner_phase())
        painter.end()

    def label_region(self):
        """The box's shape as a QRegion (the mask when there is no compositor)."""
        return rounded_region(self.rect(), self.corner_radius(), self._square)

    def resizeEvent(self, event):
        super().resizeEvent(event)
        if self.masked:
            self.setMask(self.label_region())
