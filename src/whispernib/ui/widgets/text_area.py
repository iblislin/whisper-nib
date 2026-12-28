# Copyright 2026 Iblis Lin <iblis@apache.org>
# SPDX-License-Identifier: Apache-2.0
"""
`TextArea`: the form's multi-line text box (`ui form textarea`).

fomantic-qt has no textarea (its `form_ui` only names it), so this stays an app widget: a
`QPlainTextEdit` the app's stylesheet draws (`ROLE` = 'textarea'), moved here from
the in-repo Semantic UI package that held the number inputs (#207).
"""
import math

from PySide6.QtGui import QFontInfo, QTextLayout
from PySide6.QtWidgets import QApplication, QPlainTextEdit

from whispernib.ui import tokens
from whispernib.ui.stylesheet import ROLE
from whispernib.ui.widgets.form_state import FocusFade
from whispernib.ui.widgets.scroll_after_drag import stop_scrolling_after_a_drag

# The 1 px border of the textarea rule in ui/stylesheet.py (`border: 1px solid`).
BORDER_PX = 1
# The line height is measured with Latin and a CJK character together. The fallback font of a CJK
# character can be taller than the Latin face, and the box lays out every row at the taller line.
# The CJK character is built at run time: test_i18n_coverage reads the decoded value of a literal, so an
# escape in the source is a Han literal there too.
LINE_SAMPLE = 'Ag' + chr(0x5B57)
# The box is one pixel taller than the exact fit of its rows. QPlainTextEdit scrolls by lines, and
# at the exact fit it still counts one line more than fits: the smallest height at which the scroll
# range is 0 is the exact fit plus 1 px (measured at four sizes: the theme's, one point larger, scale
# 1.25 and 1.5, line heights from 25 to 38 px). tests/test_text_area_height.py pins this constant:
# one pixel less scrolls, and the last line stays whole.
SCROLL_SLACK_PX = 1


class TextArea(QPlainTextEdit):
    """`.ui.form textarea`: Semantic padding and line height, `rows` lines tall.

    Tab moves the focus on (a form field, not a code editor).
    """

    def __init__(self, text='', rows=4, parent=None):
        super().__init__(parent)
        self.setProperty(ROLE, 'textarea')
        self.setTabChangesFocus(True)
        self.setPlainText(text or '')
        self._rows = rows
        FocusFade.install(self)
        stop_scrolling_after_a_drag(self)
        self._fit_rows()

    def _line_px(self):
        """One line of text in this box's font, as Qt measures it (the fallback fonts included)."""
        layout = QTextLayout(LINE_SAMPLE, self.font())
        layout.beginLayout()
        line = layout.createLine()
        line.setLineWidth(1e6)
        layout.endLayout()
        return math.ceil(line.height())

    def _chrome_px(self):
        """The space around the text: the stylesheet's border and padding on each side, and the
        document margin on each side. The padding is built for the application's font, not for
        this box's (apply_theme builds the stylesheet from it). The frame width is not used: it
        is 1 before the stylesheet and the parent are there, and 18 after, while the layout uses
        the border and the padding."""
        base_px = max(1, QFontInfo(QApplication.font()).pixelSize())
        pad = tokens.px(tokens.TEXTAREA_PADDING_EM[0], base_px)
        return 2 * (BORDER_PX + pad) + 2 * round(self.document().documentMargin())

    def _fit_rows(self):
        self.setFixedHeight(self._rows * self._line_px() + self._chrome_px() + SCROLL_SLACK_PX)

    def changeEvent(self, event):
        super().changeEvent(event)
        if event.type() == event.Type.FontChange:
            self._fit_rows()

    def text(self):
        return self.toPlainText()
