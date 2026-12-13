# Copyright 2026 Iblis Lin <iblis@apache.org>
# SPDX-License-Identifier: Apache-2.0
"""
`ColourSwatches`: a row of colour squares choosing one colour of a short palette (#103: the text
and background colours of the export toolbox). Fomantic has no such component; it is built the
way `ButtonGroup` is, so it behaves like the other choosers of the app: one tab stop, Left/Right
(and Home/End) move the selection, the selected swatch carries a PRIMARY ring that takes the
focus colour while the group has focus, and a greyed group paints at `DISABLED_OPACITY`.

A palette, not a colour dialog: every window is themed (ui-design.md), and the platform's colour
dialog is not on the list of native exceptions. The colours are the user's data, so they are
given by the caller, not theme tokens; the ring, border and corner radius are.
"""
from PySide6.QtCore import QRectF, QSize, Qt, Signal
from PySide6.QtGui import QColor, QPainter, QPen
from PySide6.QtWidgets import QHBoxLayout, QPushButton, QSizePolicy, QWidget

from whisperwriter.ui import tokens
from whisperwriter.ui.widgets.colour import qcolor


class _Swatch(QPushButton):
    """One colour square. It is a QPushButton so that the application stylesheet's button rule
    reaches it (the theme-coverage test), but it paints itself."""

    def __init__(self, colour, name, side, parent=None):
        super().__init__(parent)
        self.colour = colour
        self._side = side
        self.setCheckable(True)
        self.setFocusPolicy(Qt.NoFocus)             # the group is the keyboard stop
        self.setCursor(Qt.PointingHandCursor)
        self.setToolTip(name)
        self.setAccessibleName(name)
        self.setSizePolicy(QSizePolicy.Fixed, QSizePolicy.Fixed)

    def sizeHint(self):
        return QSize(self._side, self._side)

    def minimumSizeHint(self):
        return self.sizeHint()

    def paintEvent(self, _event):
        painter = QPainter(self)
        painter.setRenderHint(QPainter.Antialiasing)
        if not self.isEnabled():
            painter.setOpacity(tokens.DISABLED_OPACITY)
        ring = max(1, round(tokens.SWATCH_RING_EM * self.fontInfo().pixelSize()))
        outer = QRectF(self.rect()).adjusted(0.5, 0.5, -0.5, -0.5)
        group = self.parentWidget()
        if self.isChecked():
            focused = group is not None and group.hasFocus()
            pen = QPen(qcolor(tokens.PRIMARY_FOCUS if focused else tokens.PRIMARY), ring)
            painter.setPen(pen)
            painter.setBrush(Qt.NoBrush)
            half = ring / 2
            painter.drawRoundedRect(outer.adjusted(half, half, -half, -half),
                                    tokens.RADIUS_PX, tokens.RADIUS_PX)
            inner = outer.adjusted(ring * 1.6, ring * 1.6, -ring * 1.6, -ring * 1.6)
        else:
            inner = outer.adjusted(ring * 0.5, ring * 0.5, -ring * 0.5, -ring * 0.5)
        painter.setPen(QPen(qcolor(tokens.BORDER_SEGMENT), 1))
        painter.setBrush(QColor(self.colour))
        painter.drawRoundedRect(inner, tokens.RADIUS_PX - 1, tokens.RADIUS_PX - 1)


class ColourSwatches(QWidget):
    valueChanged = Signal(str)

    def __init__(self, options, value=None, parent=None):
        """options: (colour '#RRGGBB', name) pairs; `value` is selected (the first when it is not
        one of them)."""
        super().__init__(parent)
        options = list(options)
        if not options:
            raise ValueError('a palette needs a colour')
        self.setFocusPolicy(Qt.StrongFocus)
        self.setSizePolicy(QSizePolicy.Maximum, QSizePolicy.Fixed)
        base = max(1, self.fontInfo().pixelSize())
        layout = QHBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(tokens.px(tokens.SWATCH_GAP_EM, base))
        side = tokens.px(tokens.SWATCH_EM, base)
        self._values, self.buttons = [], []
        for colour, name in options:
            button = _Swatch(colour, name, side)
            button.clicked.connect(lambda _checked=False, c=colour: self._select(c, user=True))
            layout.addWidget(button)
            self._values.append(colour)
            self.buttons.append(button)
        self._index = -1
        self._select(value if value in self._values else self._values[0], user=False)

    def set_available(self, available, reason=''):
        """Grey the whole group out with the reason as the tooltip of the group and of every
        swatch (a hovered swatch would otherwise name its colour and say nothing of why it does
        nothing); available again, every swatch names its colour once more. The selection stays."""
        self.setEnabled(available)
        self.setToolTip('' if available else reason)
        for button in self.buttons:
            button.setToolTip(button.accessibleName() if available else reason)

    def options(self):
        return list(self._values)

    def value(self):
        return self._values[self._index] if self._index >= 0 else None

    def set_value(self, colour):
        self._select(colour, user=False)

    def _select(self, colour, user):
        if colour not in self._values:
            if not user and self._index >= 0:       # a colour the palette lacks: nothing selected
                self._index = -1
                for button in self.buttons:
                    button.setChecked(False)
                    button.update()
            return
        index = self._values.index(colour)
        changed = index != self._index
        self._index = index
        for i, button in enumerate(self.buttons):
            button.setChecked(i == index)
            button.update()
        if user:
            self.setFocus(Qt.MouseFocusReason)
        if changed:
            self.valueChanged.emit(colour)

    def keyPressEvent(self, event):
        key = event.key()
        last = len(self._values) - 1
        if key in (Qt.Key_Left, Qt.Key_Up):
            self._select(self._values[max(0, self._index - 1)], user=False)
        elif key in (Qt.Key_Right, Qt.Key_Down):
            self._select(self._values[min(last, self._index + 1)], user=False)
        elif key == Qt.Key_Home:
            self._select(self._values[0], user=False)
        elif key == Qt.Key_End:
            self._select(self._values[last], user=False)
        else:
            super().keyPressEvent(event)

    def focusInEvent(self, event):
        super().focusInEvent(event)
        self._repaint()

    def focusOutEvent(self, event):
        super().focusOutEvent(event)
        self._repaint()

    def _repaint(self):
        for button in self.buttons:
            button.update()
