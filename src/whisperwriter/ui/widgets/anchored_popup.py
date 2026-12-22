# Copyright 2026 Iblis Lin <iblis@apache.org>
# SPDX-License-Identifier: Apache-2.0
"""
fomantic-qt's `Popup` for a rectangle INSIDE a widget (a cell, a selected word), kept on the screen
and out of the keyboard's way. The tooltips (tooltip_popup.py) and the correction box's candidates
(candidate_popup.py) are both one.

It is a child widget of its target's window, fomantic-qt's default, never a window of its own. So
it cannot take the focus or the activation on X11, Wayland or Windows, a focus-follows-mouse window
manager never sees the pointer leave, and it is placed the same way everywhere (a Wayland client
cannot place a window). Its boundary is the window cut to the screen it is on, so a window that is
partly off screen still gets a popup that is entirely on screen.
"""
from fomantic_qt import popup as fomantic_popup
from PySide6.QtCore import QPointF, QRect, QRectF, Qt


class AnchoredPopup(fomantic_popup.Popup):
    """A `Popup` at `anchor` (a QRect in the target's coordinates; None: the whole target)."""

    def __init__(self, target, *args, anchor=None, **kwargs):
        super().__init__(target, *args, **kwargs)
        self._anchor = QRect(anchor) if anchor is not None else None
        self.setFocusPolicy(Qt.NoFocus)
        self.setAttribute(Qt.WA_ShowWithoutActivating, True)

    def target_rect(self):
        if self._anchor is None:
            return super().target_rect()
        parent = self.parentWidget()
        return QRectF(self._target.mapTo(parent, self._anchor.topLeft()), self._anchor.size())

    def _boundary(self):
        """The window, cut to the screen it is on, in the parent's coordinates."""
        rect = super()._boundary()
        screen = self._target.screen()
        if screen is None:
            return rect
        parent = self.parentWidget()
        available = screen.availableGeometry()
        top_left = parent.mapFromGlobal(available.topLeft())
        return rect.intersected(QRectF(QPointF(top_left), available.size()))
