# Copyright 2026 Iblis Lin <iblis@apache.org>
# SPDX-License-Identifier: Apache-2.0
"""
`ui dividing header` (#16, Task F7): a bold section title with a thin rule under it, which groups
the fields that follow it (a settings section), drawn by fomantic-qt's `Header`.

fomantic-qt's `Header` is the header's border box alone: header.css's margin
(`calc(2rem - .14285714em) 0 1rem`) belongs to the container in the browser, so this widget
holds the `Header` inside a layout whose margins are that margin. The header follows its layout
(`width=None`): it is as wide as the column it sits in, wraps its text there, and `heightForWidth`
gives the height it has at that width.

The em size and the font come from `fomantic_qt.configure` (`ui.theme.configure_fomantic`), the
same base font as the rest of the window, so nothing here names a pixel size.

A screen reader gets the text as the name, but not that it is a heading: the role comes with the
library (fomantic-qt #104).
"""
from fomantic_qt.config import root_px
from fomantic_qt.header import Header
from PySide6.QtWidgets import QVBoxLayout, QWidget

from whispernib.ui import tokens


class DividingHeader(QWidget):
    """A dividing header with Fomantic's margins. `margin_em` is `(top, bottom)` in em of the
    root font and `side_em` the room left and right of it: the defaults are `.ui.header`'s, a
    caller that sits inside a padded column gives its own."""

    def __init__(self, text='', parent=None, margin_em=tokens.DIVIDING_HEADER_MARGIN_REM,
                 side_em=0.0):
        super().__init__(parent)
        root = root_px()
        top, bottom = (tokens.px(em, root) for em in margin_em)
        side = round(side_em * root)
        layout = QVBoxLayout(self)
        layout.setContentsMargins(side, top, side, bottom)
        self.header = Header(text, dividing=True, width=None)
        self.header.setAccessibleName(text)
        layout.addWidget(self.header)

    def text(self):
        return self.header.text()
