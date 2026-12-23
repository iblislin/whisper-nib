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
font it has, its typing speed, where the label is and how large the label is on its screen (`scale`,
#253: the font it hands over already has it; the corner radius and the margin to the screen's sides,
which come from the base font, are multiplied by it here): it hands all of them to `place()`.

New text types in one character at a time (#89 follow-up): `place()` is given the full text, the box
shows the part typed so far, and its own timer types the next character (`advance_typing()`).

While a segment is being recognised (#108) `place(..., recognising=True)` makes the box draw a
spinner (ui/widgets/spinner.py) right after the last shown character, one line high. The box always
keeps the spinner's width free after the last character, shown or not, so the box never changes
size when the spinner comes and goes: it wraps and sizes as if the spinner were there. An empty box
with a segment in flight is closed and shows nothing until its text arrives (#108). One timer
repaints the turn, and runs only while the spinner is on and the box is shown.

A new text never retypes what is on screen (#234). It animates like an editor's replace mode, then
insert mode, in user-perceived characters: what is drawn and the new text are compared (the longest
common prefix and suffix, and every other common run, stay where they are); each changed span, left
to right, is overtyped in place one character per typing step for the positions both have, then the
extra characters are typed in after them, or the leftover old ones are removed from the span's end;
a character that only settles (grey to the normal colour) is recoloured in its place, in the same
left-to-right order and pace (`plan_steps`). With less motion asked for (the system's animation
setting), or the typing effect off, every change is at once. Grey runs need not be at the end: `place(..., grey=[(start, end), ...])` names them, so a continuous session can
show the preview of a segment it has cut (kept by RecIndicator until that segment's text arrives)
between settled text.
"""
import time

from PySide6.QtCore import QPointF, QRectF, QTextBoundaryFinder, QTimer, Qt
from PySide6.QtGui import (
    QFont, QFontInfo, QFontMetrics, QFontMetricsF, QPainter, QTextLayout, QTextOption,
)
from PySide6.QtWidgets import QApplication, QWidget

from whisperwriter.ui import motion
from whisperwriter.ui.label_place import box_limit
from whisperwriter.ui.joined_shape import EDGE_CORNERS, rounded_path, rounded_region
from whisperwriter.ui.theme import (
    ABSOLUTE_RADIUS_PX, BADGE_MARGIN_EM, BASE_FONT_PT, LABEL_BACKGROUND, LABEL_PADDING_EM,
    PARTIAL_TEXT_OPACITY, SEMANTIC_REM_PX, SESSION_TEXT_MAX_LINES, TRANSCRIPT_BOX_TEXT,
)
from whisperwriter.ui.tokens import (
    DURATION_BASE_MS, SPINNER_FRAME_MS, TRANSCRIPT_SPINNER_GAP_EM, TYPING_CATCH_UP_MS, TYPING_CHAR_MS,
)

# #234 round 3: how long a take's final text stays whole after its last step before the box
# closes. WhisperNib's own choice (the scale's base step), so the last settled character is seen.
CLOSE_DWELL_MS = DURATION_BASE_MS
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


def plan_steps(screen, graphemes, settled):
    """The steps that turn `screen` ([grapheme, settled] pairs, what is drawn) into `graphemes`
    with the colours `settled` (#234), in the order they are taken, one per typing step:

    - ('colour', i, settled): recolour the character at i (an unchanged character that settles);
    - ('put', i, grapheme, settled): overtype the character at i (replace mode);
    - ('insert', i, grapheme, settled): insert before i (insert mode; what follows shifts right);
    - ('delete', i): remove the character at i (what follows closes up).

    Indexes count graphemes of the screen as it is when the step is taken. The comparison is
    difflib's on the graphemes alone (no junk heuristic), so every common run, the longest common
    prefix and suffix included, stays; each changed span is overtyped for min(old, new) positions,
    then the rest is inserted after them or the leftover is removed from the span's end backwards.
    Spans and recolourings go left to right."""
    import difflib
    old = [g for g, _s in screen]
    steps, at = [], 0       # at: where the current block starts on the screen as it will be then
    opcodes = difflib.SequenceMatcher(None, old, graphemes, autojunk=False).get_opcodes()
    for tag, i1, i2, j1, j2 in opcodes:
        if tag == 'equal':
            for k in range(i2 - i1):
                if screen[i1 + k][1] != settled[j1 + k]:
                    steps.append(('colour', at + k, settled[j1 + k]))
            at += i2 - i1
            continue
        m, n = i2 - i1, j2 - j1
        for k in range(min(m, n)):
            steps.append(('put', at + k, graphemes[j1 + k], settled[j1 + k]))
        for k in range(m, n):
            steps.append(('insert', at + k, graphemes[j1 + k], settled[j1 + k]))
        for k in reversed(range(n, m)):
            steps.append(('delete', at + k))
        at += n
    return steps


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
        self._target = []           # per character of _text: 1.0 settled, 0.0 provisional (#71)
        self._screen = []           # what is drawn: [grapheme, settled] per character (#234)
        self._plan = []             # the steps that turn _screen into _text (#234, see _take_new_text)
        self._then_close = None     # close_when_done's callback while it waits for the animation
        self._reduced_motion = lambda: motion.motion_reduced()     # looked up each time: patchable
        self._lines = []
        self._wrap_width = 0
        self._wrapped = None        # ((text, font key, width), all the wrapped lines): kept
        self._single_line = False   # the shown text is one line: centred in the box (#93 follow-up)
        self._scale = 1.0           # the label's size on its screen (#253), from the last place()
        self._joined = True         # it touches the label and the two read as one shape (#93)
        self._width_percent = 100   # misc.transcript_box_width (#254), from the last place()
        self._least = 0             # ... and the width the limit does not go under
        self._ends = []             # grapheme_ends(self._text): where each character ends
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
        """The grey characters of the text (#71), in order: what the live preview may still change;
        '' when none."""
        return ''.join(c for c, t in zip(self._text, self._target) if not t)

    def settled_mask(self):
        """Per shown character: whether it is drawn as settled text (#234: a grapheme's characters
        share its colour)."""
        return [settled for grapheme, settled in self._screen for _ in grapheme]

    def settled_weights(self):
        """Per shown character: 1.0 drawn as settled, 0.0 as provisional (no fades since #234's
        second round: a colour changes character by character, at the typing pace)."""
        return [1.0 if settled else 0.0 for settled in self.settled_mask()]

    def pending_steps(self):
        """The steps still to animate, in order (#234): ('colour' | 'put' | 'insert' | 'delete',
        grapheme index, ...). Tests read it."""
        return [tuple(step) for step in self._plan]

    def provisional_color(self):
        """The text colour at the opacity of the label's partial text (#66), so the preview's
        unsettled words are the grey the label used for them."""
        color = self.text_color()
        color.setAlphaF(color.alphaF() * PARTIAL_TEXT_OPACITY)
        return color

    def _line_start(self, index):
        """Where line `index` of `lines()` starts in the shown text."""
        return len(self.shown_text()) - sum(len(line) for line in self._lines[index:])

    def line_runs(self, index):
        """Line `index` of `lines()` as [(text, provisional)] runs, in order (#71): the stretches of
        it drawn as settled text and as provisional text."""
        start = self._line_start(index)
        mask = self.settled_mask()
        return [(part, not settled) for part, settled in
                self._runs(self._lines[index], start, lambda i: mask[i])]

    @staticmethod
    def _runs(line, start, key):
        """`line` (starting at `start` of the text) cut where `key(index)` changes: [(part, key)]."""
        runs = []
        for offset, char in enumerate(line):
            k = key(start + offset)
            if runs and runs[-1][1] == k:
                runs[-1][0].append(char)
            else:
                runs.append(([char], k))
        return [(''.join(chars), k) for chars, k in runs]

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

    def screen_margin(self):
        """The gap kept to the screen's sides: the label's own margin to its edge."""
        return round(BADGE_MARGIN_EM * QFontInfo(QApplication.font()).pixelSize() * self._scale)

    def _max_width(self, screen):
        margin = self.screen_margin()
        least = min(self._least, box_limit(screen.width(), 100, margin))
        return max(box_limit(screen.width(), self._width_percent, margin), least)

    def wrap_width(self):
        """How wide a line of text may be: the whole width of the screen less the margins and the
        box's own padding (what it was last placed on)."""
        return self._wrap_width

    def corner_radius(self):
        """4 px at the 14 px rem, at the base font times the label's scale: the label's radius."""
        base = QFont()
        base.setPointSize(BASE_FONT_PT)
        return ABSOLUTE_RADIUS_PX * (QFontInfo(base).pixelSize() * self._scale) / SEMANTIC_REM_PX

    # -- placing ---------------------------------------------------------------------------------

    def place(self, text, font, label_rect, above, screen, typing_ms=TYPING_CHAR_MS,
              recognising=False, provisional='', grey=None, scale=1.0, joined=True,
              width_percent=100, least=0):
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
        wrapped and laid out as one text. `grey` (#234), when given, names the provisional
        stretches of text + provisional as [(start, end)] instead (a held segment's preview between
        settled text). `scale` (#253) is the label's size on its screen, for the lengths that do not
        come from `font`. With `joined` False (#255, a round label) `label_rect` is only the room
        to keep clear of: the box is as narrow as its text and keeps its four rounded corners.
        `width_percent` (#254) is how much of the screen's width a line may take, and `least` the
        width that limit does not go under (REC's), as far as the whole screen allows."""
        self._scale = scale
        self._joined = joined
        self._width_percent = width_percent
        self._least = least
        if recognising and not self._recognising:
            self._spin_started = self._clock()      # a turn starts when the spinner comes on
        self._recognising = recognising             # kept while the box is closed (no text yet)
        if grey is None:
            grey = [(len(text), len(text) + len(provisional))]
        text = text + provisional
        if not text:
            self._close()
            return
        target = [1.0] * len(text)
        for start, end in grey:
            target[start:end] = [0.0] * len(target[start:end])
        self._placement = (font, label_rect, above, screen)
        self._typing_ms = typing_ms
        if text != self._text or target != self._target:
            self._then_close = None         # a new text: whoever asked for the close asks again
            self._take_new_text(text, target)
        self._relayout()
        self._sync_spinner_timer()

    def _close(self):
        self._text, self._ends, self._lines = '', [], []
        self._target, self._screen, self._plan = [], [], []
        self._then_close = None
        self._square = frozenset()
        self._placement = None
        self._timer.stop()
        self._spin_timer.stop()
        self.hide()

    def close_when_done(self, then=None):
        """Close once the animation has reached the text placed last and that text has stood whole
        for CLOSE_DWELL_MS (#234 round 3: the end of a take is one more update, so its last
        characters settle, and are seen, before the box goes). With nothing left to animate (less
        motion, no typing, or already there) it closes at once, as it always did. `then()` is
        called when it closes; a new text cancels the request."""
        if self._plan:
            self._then_close = then or (lambda: None)
            return
        self._close()
        if then is not None:
            then()

    def closing(self):
        """Whether the box closes when its animation is done (close_when_done)."""
        return self._then_close is not None

    def shown_text(self):
        """The text drawn now: all of it once the animation is over; on the way, the old text with
        the steps taken so far (#234)."""
        return ''.join(grapheme for grapheme, _settled in self._screen)

    def typing_pending(self):
        """Whether steps are still waiting (the timer is then running)."""
        return bool(self._plan)

    def typing_step_ms(self):
        """The interval between two characters now: the step the box was given (place's typing_ms), or
        less while a backlog has to be typed out within TYPING_CATCH_UP_MS (see _take_new_text)."""
        return self._step_ms

    def advance_typing(self):
        """Take the next step (#234): recolour, overtype, insert or remove one user-perceived
        character; the box is laid out again, and the timer is re-armed while steps still wait. The
        timer calls this; tests call it directly. Returns whether a step was taken. After the last
        step of a text the box was asked to close (close_when_done), the timer comes back once more,
        CLOSE_DWELL_MS later, and that call closes it: the final text is seen whole."""
        if not self.typing_pending():
            self._timer.stop()
            if self._then_close is not None:
                then = self._then_close
                self._close()
                then()
            return False
        self._apply(self._plan.pop(0))
        self._relayout()
        if self.typing_pending():
            self._timer.start(self._step_ms)
        elif self._then_close is not None:
            self._timer.start(CLOSE_DWELL_MS)
        else:
            self._timer.stop()
        return True

    def _take_new_text(self, text, target):
        """Take a new full text and the colour each character should end up in (#234), and plan
        how what is drawn becomes it: like an editor's replace mode, then insert mode, counted in
        user-perceived characters (graphemes).

        What is drawn and the new text are compared grapheme by grapheme (difflib's opcodes, which
        put the longest common prefix and suffix, and every other common run, in `equal` blocks).
        Equal characters never move except by the count inserted or removed before them. Each
        changed span, left to right, is overtyped in place for the positions both have, then the
        extra new characters are inserted after them (what follows shifts right), or the leftover
        old ones are removed from the span's end backwards (what follows closes up). A character of
        an equal block whose colour changes (grey to the normal colour when the preview settles) is
        recoloured in its place, in the same left-to-right order. One step per typing step (place's
        typing_ms); a backlog of N steps that would take longer than TYPING_CATCH_UP_MS at that
        speed takes TYPING_CATCH_UP_MS // N each. With the effect off (a step of 0) or less motion
        asked for, the new text shows at once."""
        ends = grapheme_ends(text)
        graphemes, settled, start = [], [], 0
        for end in ends:
            graphemes.append(text[start:end])
            settled.append(bool(target[start]))
            start = end
        self._text, self._ends, self._target = text, ends, list(target)
        if self._typing_ms == 0 or self._reduced_motion():
            self._screen = [[g, s] for g, s in zip(graphemes, settled)]
            self._plan = []
        else:
            self._plan = plan_steps(self._screen, graphemes, settled)
        if self._plan:
            self._step_ms = max(1, min(self._typing_ms, TYPING_CATCH_UP_MS // len(self._plan)))
            self._timer.start(self._step_ms)
        else:
            self._timer.stop()

    def _apply(self, step):
        """One step of the plan on what is drawn."""
        kind, index = step[0], step[1]
        if kind == 'colour':
            self._screen[index][1] = step[2]
        elif kind == 'put':
            self._screen[index] = [step[2], step[3]]
        elif kind == 'insert':
            self._screen.insert(index, [step[2], step[3]])
        else:       # 'delete'
            del self._screen[index]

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
        if self._joined:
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
        self._square = self._joined_corners(label_rect, above) if self._joined else frozenset()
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
        metrics = QFontMetricsF(self.font())
        colors = {False: self.text_color(), True: self.provisional_color()}
        for index in range(len(self._lines)):
            baseline = self._baseline(index)
            x = self.line_x(index)
            for part, grey in self.line_runs(index):
                painter.setPen(colors[grey])
                painter.drawText(QPointF(x, baseline), part)
                x += metrics.horizontalAdvance(part)
        spinner = self.spinner_rect()
        if spinner is not None:
            self._spinner.paint(painter, spinner, self.spinner_phase())
        painter.end()

    def _baseline(self, index):
        pad_v, _pad_h = self._padding()
        metrics = QFontMetricsF(self.font())
        dpr = self.devicePixelRatioF()
        return round((pad_v + index * QFontMetrics(self.font()).height() + metrics.ascent()) * dpr) / dpr

    def label_region(self):
        """The box's shape as a QRegion (the mask when there is no compositor)."""
        return rounded_region(self.rect(), self.corner_radius(), self._square)

    def resizeEvent(self, event):
        super().resizeEvent(event)
        if self.masked:
            self.setMask(self.label_region())
