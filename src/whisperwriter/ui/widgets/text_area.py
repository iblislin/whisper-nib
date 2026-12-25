# Copyright 2026 Iblis Lin <iblis@apache.org>
# SPDX-License-Identifier: Apache-2.0
"""
`TextArea`: the form's multi-line text box (`ui form textarea`).

fomantic-qt has no textarea (its `form_ui` only names it), so this stays an app widget: a
`QPlainTextEdit` the app's stylesheet draws (`ROLE` = 'textarea'), moved here from
the in-repo Semantic UI package that held the number inputs (#207).
"""
from PySide6.QtGui import QFontMetrics
from PySide6.QtWidgets import QPlainTextEdit

from whisperwriter.ui import tokens
from whisperwriter.ui.stylesheet import ROLE
from whisperwriter.ui.widgets.form_state import FocusFade
from whisperwriter.ui.widgets.scroll_after_drag import stop_scrolling_after_a_drag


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

    def _fit_rows(self):
        fm = QFontMetrics(self.font())
        base_px = max(1, self.fontInfo().pixelSize())
        line = max(fm.lineSpacing(), round(base_px * tokens.TEXTAREA_LINE_HEIGHT))
        pad = 2 * tokens.px(tokens.TEXTAREA_PADDING_EM[0], base_px)
        self.setFixedHeight(self._rows * line + pad + 2 * self.frameWidth() + 2 * round(self.document().documentMargin()))

    def changeEvent(self, event):
        super().changeEvent(event)
        if event.type() == event.Type.FontChange:
            self._fit_rows()

    def text(self):
        return self.toPlainText()
