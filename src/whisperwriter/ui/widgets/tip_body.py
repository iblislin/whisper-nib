# Copyright 2026 Iblis Lin <iblis@apache.org>
# SPDX-License-Identifier: Apache-2.0
"""
The body of a tooltip that has structure (#55): paragraphs and bulleted lists in a Fomantic popup.

A tooltip is plain text (`setToolTip(text)`, ui/widgets/tooltip_popup.py), with two bits of
structure that `parse_tip` reads:

- a blank line is a paragraph break;
- a line that starts with '• ' is an item of a list, and the consecutive items are one list.

`TipBody` is the content widget fomantic-qt's `Popup` holds (0.3.0: a popup holds any QWidget, as
Fomantic's holds any HTML): a stack of `ParagraphBlock`s, the popup's own text, and fomantic-qt
`List`s (`ui bulleted list`, drawn with list.css's bullet, indent and item gap). The gap between
two blocks is `1em`: site.css gives a `p` `margin: 0 0 1em`, list.css a `.ui.list` `margin: 1rem 0`,
and the first and the last block of the popup have none (`:first-child` / `:last-child`).

It answers the protocol of a popup's content widget (`preferred_width`, `minimum_width`,
`height_for_width`, fomantic_qt.popup.content_widths) so that the popup is shrink-to-fit like a
`.ui.popup`.
"""
from fomantic_qt import popup as fomantic_popup
from fomantic_qt.list import List
from PySide6.QtCore import QPointF, QSize
from PySide6.QtGui import QPainter
from PySide6.QtWidgets import QWidget

BULLET = '• '

PARAGRAPH, LIST = 'p', 'ul'

# Where `break_word` prefers to break a word wider than a line: after the last path separator,
# hyphen or underscore that fits (a path's and a file name's own parts), and only when there is
# none, or it would leave a stub, between any two characters.
BREAK_AFTER = '/\\-_'


def parse_tip(text):
    """`text` as blocks: [('p', paragraph text)] and [('ul', [item text, ...])], in order.

    A blank line ends a paragraph; a single newline stays a line break inside it. A line that
    starts with '• ' is a list item (the bullet and its space are not part of the item), and a
    list needs no blank line around it. Blank lines at the ends and doubled ones are dropped."""
    blocks, lines, items = [], [], []

    def flush():
        if lines:
            blocks.append((PARAGRAPH, '\n'.join(lines)))
            lines.clear()
        if items:
            blocks.append((LIST, list(items)))
            items.clear()

    for line in text.split('\n'):
        if not line.strip():
            flush()
        elif line.startswith(BULLET):
            if lines:
                flush()
            item = line[len(BULLET):].strip()
            if item:
                items.append(item)
        else:
            if items:
                flush()
            lines.append(line.rstrip())
    flush()
    return blocks


def is_structured(blocks):
    """Does a tooltip need a body of its own: a list, or more than one paragraph?"""
    return len(blocks) > 1 or any(kind == LIST for kind, _ in blocks)


def _longest_prefix(word, width, fits):
    """The number of leading characters of `word` that `fits` in `width` (at least one)."""
    low, high = 1, len(word)
    while low < high:
        mid = (low + high + 1) // 2
        if fits(word[:mid], width):
            low = mid
        else:
            high = mid - 1
    return low


def break_word(word, width, fits):
    """`word` as pieces that each fit `width` (a lone character wider than it stays whole)."""
    pieces = []
    while not fits(word, width):
        count = _longest_prefix(word, width, fits)
        cut = max(word.rfind(mark, 0, count) for mark in BREAK_AFTER) + 1
        if cut * 3 < count:     # a separator so early that the piece would be a stub
            cut = count
        pieces.append(word[:cut])
        word = word[cut:]
    return pieces + [word]


class ParagraphBlock(QWidget):
    """A paragraph of the popup's text: its font, colour and line height, wrapped at the width it
    is given (CJK between characters, a newline a line break, a word wider than a line broken)."""

    def __init__(self, text, style, limit, parent=None):
        super().__init__(parent)
        self._text = text
        self._style = style
        self._limit = limit
        self._lines = {}

    def text(self):
        return self._text

    # -- measuring ---------------------------------------------------------------------
    def _box(self):
        return self._style.box

    def advance(self, text):
        box = self._box()
        return fomantic_popup.max_content(text, box.font_px, box.font_weight)

    def lines(self, width):
        """The lines at `width`: the library's wrapping, then every word still wider than
        `width` broken into pieces."""
        key = round(width * 64)
        if key not in self._lines:
            box = self._box()
            lines = []
            for line in fomantic_popup.wrap(self._text, width, box.font_px, box.font_weight,
                                            hard_breaks=True):
                if self.advance(line) <= width + 1e-6:
                    lines.append(line)
                else:       # a line of more than one word fits, so this is one word
                    lines.extend(break_word(
                        line, width, lambda piece, limit: self.advance(piece) <= limit + 1e-6))
            self._lines[key] = lines
        return self._lines[key]

    def line_height(self):
        return fomantic_popup.lu_round(self._style.line_height)

    def preferred_width(self):
        box = self._box()
        return fomantic_popup.max_content(self._text, box.font_px, box.font_weight,
                                          hard_breaks=True)

    def minimum_width(self):
        """The widest unbreakable unit, but never more than the column: a longer word is broken."""
        box = self._box()
        return min(fomantic_popup.min_content(self._text, box.font_px, box.font_weight,
                                              hard_breaks=True), self._limit)

    def height_for_width(self, width):
        return len(self.lines(width)) * self.line_height()

    def sizeHint(self):  # noqa: N802
        return QSize(round(self.preferred_width()), round(self.height_for_width(
            self.preferred_width())))

    # -- painting ----------------------------------------------------------------------
    def paintEvent(self, event):  # noqa: N802
        box = self._box()
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.TextAntialiasing, True)
        p.setPen(box.color)
        p.setFont(fomantic_popup.font(box.font_px, box.font_weight))
        step = self.line_height()
        y = 0.0
        for line in self.lines(self.width()):
            fomantic_popup.draw_text(p, QPointF(0.0, fomantic_popup.baseline(
                y, self._style.line_height, box.font_px, box.font_weight)), line)
            y += step
        p.end()


class TipBody(QWidget):
    """The content widget of a structured tooltip's popup: `blocks` (from `parse_tip`) as
    paragraphs and bulleted lists one under the other, a gap of 1em between two of them."""

    def __init__(self, blocks, style, limit, parent=None):
        super().__init__(parent)
        self._style = style
        self._blocks = []
        for kind, content in blocks:
            if kind == LIST:
                block = List(content, 'bulleted', width=None, parent=self)
            else:
                block = ParagraphBlock(content, style, limit, parent=self)
            self._blocks.append(block)

    def blocks(self):
        return list(self._blocks)

    def gap(self):
        return self._style.box.font_px      # 1em of the popup's text

    # -- the popup's content protocol ---------------------------------------------------------
    def preferred_width(self):
        return max((b.preferred_width() for b in self._blocks), default=0.0)

    def minimum_width(self):
        return max((b.minimum_width() for b in self._blocks), default=0.0)

    def height_for_width(self, width):
        heights = [b.height_for_width(width) for b in self._blocks]
        return sum(heights) + self.gap() * max(len(heights) - 1, 0)

    def hasHeightForWidth(self):  # noqa: N802
        return True

    def heightForWidth(self, width):  # noqa: N802
        return round(self.height_for_width(float(width)))

    def sizeHint(self):  # noqa: N802
        width = self.preferred_width()
        return QSize(round(width), round(self.height_for_width(width)))

    def minimumSizeHint(self):  # noqa: N802
        return QSize(round(self.minimum_width()), 0)

    # -- layout ------------------------------------------------------------------------
    def resizeEvent(self, event):  # noqa: N802
        self.arrange()
        super().resizeEvent(event)

    def arrange(self):
        width = self.width()
        y = 0.0
        for block in self._blocks:
            height = block.height_for_width(float(width))
            block.setGeometry(0, round(y), width, round(height))
            y += height + self.gap()
