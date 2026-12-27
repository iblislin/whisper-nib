# Copyright 2026 Iblis Lin <iblis@apache.org>
# SPDX-License-Identifier: Apache-2.0
"""
A window that draws itself, in the font it was given and no other.

Qt keeps the font that a widget had when a style sheet of the application first reached it, and puts that
font back when the style is applied again. The status label is made at one size and shown at another (#253,
#487), so it was then drawn with the font of its construction in a window of the right size: at 200 % half
of the label was empty, at 70 % the wave was cut off (seen on Windows, in the first dictation of a run).

Everything such a window measures and draws asks `font()`, so it is enough to answer that from here.
"""
from PySide6.QtGui import QFont
from PySide6.QtWidgets import QWidget


class OwnFontWidget(QWidget):
    _own_font = None

    def setFont(self, font):    # noqa: N802 (Qt's name)
        self._own_font = QFont(font)
        super().setFont(font)

    def font(self):
        return super().font() if self._own_font is None else QFont(self._own_font)
