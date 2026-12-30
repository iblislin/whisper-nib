# Copyright 2026 Iblis Lin <iblis@apache.org>
# SPDX-License-Identifier: Apache-2.0
"""
Selectable plain text that breaks inside a word that is wider than its line (#510): a path.

A QLabel breaks between words only (it sets its own wrap mode), and the zero-width spaces that used to
give it places to break went along with what the user copied. This is a read-only text control that
looks like the label: no frame, no margin, no scroll bar, the same line box, font and colour. What it
copies (Ctrl+C, its menu, the X11 selection, a drag) is the text as it is.

It has no `keyPressEvent` and no `contextMenuEvent` of its own, so the clipboard is used by Qt's code
alone (.claude/rules/pyside-pitfalls.md, rule 11).
"""
import math

from PySide6.QtCore import QSize, Qt
from PySide6.QtGui import QPalette, QTextBlockFormat, QTextCursor, QTextDocument, QTextOption
from PySide6.QtWidgets import QFrame, QSizePolicy, QTextEdit

# the application's stylesheet gives a text box a border
_NO_BOX = 'QTextEdit { border: 0; border-radius: 0; padding: 0; background: transparent; }'


def font_px(font):
    """The CSS pixel size of `font`: fractional sizes are set as points at 96 DPI."""
    return font.pixelSize() if font.pixelSize() > 0 else font.pointSizeF() * 96 / 72


class WrappingText(QTextEdit):
    def __init__(self, line_height, parent=None):
        """`line_height`: the CSS value of a line, as '20px' or '140%'."""
        super().__init__(parent)
        self._line_height, self._said = line_height, ''
        self._measure = QTextDocument(self)
        self.setReadOnly(True)
        self.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
        self.setFocusPolicy(Qt.FocusPolicy.ClickFocus)          # as a selectable label
        self.setFrameShape(QFrame.Shape.NoFrame)
        self.setStyleSheet(_NO_BOX)
        self.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self.setVerticalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        for document in (self.document(), self._measure):
            document.setDocumentMargin(0)
            option = document.defaultTextOption()
            option.setWrapMode(QTextOption.WrapMode.WrapAtWordBoundaryOrAnywhere)
            document.setDefaultTextOption(option)
        policy = QSizePolicy(QSizePolicy.Policy.Preferred, QSizePolicy.Policy.Preferred)
        policy.setHeightForWidth(True)
        self.setSizePolicy(policy)

    def set_line_height(self, line_height):
        self._line_height = line_height

    def said(self):
        return self._said

    def say(self, text):
        self._said = text
        # as plain text: HTML makes one space of several and drops those at the ends of a line
        value = self._line_height.removesuffix('%').removesuffix('px')
        kind = (QTextBlockFormat.LineHeightTypes.ProportionalHeight if self._line_height.endswith('%')
                else QTextBlockFormat.LineHeightTypes.MinimumHeight)   # what CSS `px` becomes
        line = QTextBlockFormat()
        line.setLineHeight(float(value or 0), kind.value)
        for document in (self.document(), self._measure):
            document.setDefaultFont(self.font())
            document.setPlainText(text)
            cursor = QTextCursor(document)
            cursor.select(QTextCursor.SelectionType.Document)
            cursor.mergeBlockFormat(line)
        self.updateGeometry()

    def look_like(self, label):
        """Take `label`'s font and text colour."""
        self.setFont(label.font())
        # in the stylesheet: the application's rules give a text box a colour, above its palette
        colour = label.palette().color(QPalette.ColorRole.WindowText)
        rgba = f'rgba({colour.red()}, {colour.green()}, {colour.blue()}, {colour.alpha()})'
        self.setStyleSheet(f'{_NO_BOX} QTextEdit {{ color: {rgba}; }}')
        self.say(self._said)

    def _height_at(self, width):
        self._measure.setTextWidth(width)
        return math.ceil(self._measure.size().height())

    def hasHeightForWidth(self):  # noqa: N802
        return True

    def heightForWidth(self, width):  # noqa: N802
        return self._height_at(max(1, width))

    def sizeHint(self):  # noqa: N802
        self._measure.setTextWidth(-1)
        width = math.ceil(self._measure.idealWidth())
        return QSize(width, self._height_at(width))

    def minimumSizeHint(self):  # noqa: N802
        em = max(1, self.fontInfo().pixelSize())
        return QSize(em, em)                    # any word breaks: one character is enough
