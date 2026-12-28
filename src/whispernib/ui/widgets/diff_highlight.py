# Copyright 2026 Iblis Lin <iblis@apache.org>
# SPDX-License-Identifier: Apache-2.0
"""
Rounded background blocks under a text box's text (#106): the correction panel marks what the
correction changed the way GitHub and GitLab do, a block behind each changed run.

`QTextCharFormat.setBackground` cannot do this (it fills a square), so the blocks are painted by
the viewport's `paintEvent`, before the text, from the text layout's lines: a range that wraps
is one block per line, and a run on one line is one block. Nothing is written to the document, so
the text, the undo stack and the cursor never know the blocks are there.

The radius is the label's (`ABSOLUTE_RADIUS_PX`, Fomantic's `@absoluteBorderRadius`, stated at
the 14 px rem and scaled to the box's font like the label's own corners).
"""
from PySide6.QtCore import QPointF, QRectF, Qt
from PySide6.QtGui import QColor, QFontInfo, QPainter, QTextCursor
from PySide6.QtWidgets import QPlainTextEdit

from whispernib.ui.tokens import ABSOLUTE_RADIUS_PX, SEMANTIC_REM_PX
from whispernib.ui.widgets.scroll_after_drag import stop_scrolling_after_a_drag


class DiffHighlightMixin:
    """For a `QPlainTextEdit`: `set_diff(ranges, colour)` and the painting that goes with it."""

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self._diff_ranges = []
        self._diff_colour = QColor()

    def set_diff(self, ranges, colour):
        """Mark `ranges` (character `(start, end)` pairs, end excluded) with `colour`."""
        self._diff_ranges = [tuple(span) for span in ranges]
        self._diff_colour = QColor(colour)
        self.viewport().update()

    def diff_ranges(self):
        return list(self._diff_ranges)

    def diff_colour(self):
        return QColor(self._diff_colour)

    def diff_radius(self):
        return ABSOLUTE_RADIUS_PX * QFontInfo(self.font()).pixelSize() / SEMANTIC_REM_PX

    def diff_rects(self):
        """The blocks to paint, in viewport coordinates: one rectangle per line a range
        touches, from the range's first character on that line to its last."""
        rects = []
        document = self.document()
        length = document.characterCount() - 1
        offset = self.contentOffset()
        for start, end in self._diff_ranges:
            start, end = max(0, start), min(length, end)
            block = document.findBlock(start) if start < end else QTextCursor().block()
            while block.isValid() and block.position() < end:
                # the geometry call lays the block out; its lines exist only after it
                origin = self.blockBoundingGeometry(block).translated(offset).topLeft()
                layout = block.layout()
                first = max(start, block.position()) - block.position()
                last = min(end, block.position() + block.length() - 1) - block.position()
                at = layout.lineForTextPosition(first)
                for number in range(at.lineNumber() if at.isValid() else 0, layout.lineCount()):
                    line = layout.lineAt(number)
                    if line.textStart() >= last:
                        break
                    begin = max(first, line.textStart())
                    stop = min(last, line.textStart() + line.textLength())
                    if begin >= stop:
                        continue
                    left = line.cursorToX(begin)[0]
                    right = line.cursorToX(stop)[0]
                    rects.append(QRectF(origin + QPointF(left, line.y()),
                                        origin + QPointF(right, line.y() + line.height())))
                block = block.next()
        return rects

    def paintEvent(self, event):
        if self._diff_ranges:
            painter = QPainter(self.viewport())
            painter.setRenderHint(QPainter.Antialiasing)
            painter.setPen(Qt.NoPen)
            painter.setBrush(self._diff_colour)
            radius = self.diff_radius()
            for rect in self.diff_rects():
                painter.drawRoundedRect(rect, radius, radius)
            painter.end()
        super().paintEvent(event)


class DiffPlainTextEdit(DiffHighlightMixin, QPlainTextEdit):
    """A plain text box that can carry the blocks."""

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        stop_scrolling_after_a_drag(self)
