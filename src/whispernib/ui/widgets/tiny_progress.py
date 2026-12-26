# Copyright 2026 Iblis Lin <iblis@apache.org>
# SPDX-License-Identifier: Apache-2.0
"""
`.ui.tiny.progress`: the thin share bar of the status page (#16 F5, #202). It is fomantic-qt's
`Progress(size='tiny')` (0.9.0, public API only) with no percentage text and no label, in the
primary colour, behind the call shape the program has always used: `set_percent(p)`, `percent()`,
a tooltip for the figure. The bar's height (0.5em of the tiny font, 7 px at the program's text
size), the track, the radius and the width transition (`.bar { transition: width .1s ease }`,
which the program's own bar did not have) are fomantic-qt's.

Where a cell hands a widget only its size hint (a table cell, the model row beside its stage
text) the bar needs a width of its own: `PROGRESS_TINY_WIDTH_EM` of the tiny font, as before.
Fomantic's bar takes the width of its container, so in a layout that gives it more it still
grows.
"""
from fomantic_qt.progress import Progress
from PySide6.QtCore import QSize
from PySide6.QtWidgets import QSizePolicy

from whisperwriter.ui import tokens


class TinyProgress(Progress):
    tiny = True

    def __init__(self, parent=None):
        super().__init__(0.0, width=None, show_percent=False, auto_success=False, size='tiny',
                         color='primary', parent=parent)
        self.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Fixed)

    def sizeHint(self):
        em = max(1, round(self.fontInfo().pixelSize() * tokens.PROGRESS_TINY_FONT_EM))
        return QSize(tokens.px(tokens.PROGRESS_TINY_WIDTH_EM, em), super().sizeHint().height())

    def minimumSizeHint(self):
        return super().sizeHint()
