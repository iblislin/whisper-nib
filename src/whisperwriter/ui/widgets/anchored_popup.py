# Copyright 2026 Iblis Lin <iblis@apache.org>
# SPDX-License-Identifier: Apache-2.0
"""
fomantic-qt's `Popup` for a rectangle INSIDE a widget (a cell, a selected word), kept on the screen
and out of the keyboard's way. The tooltips (tooltip_popup.py) and the correction box's candidates
(candidate_popup.py) are both one.

By default it is a child widget of its target's window, fomantic-qt's default, and no window. So
it cannot take the focus or the activation on X11, Wayland or Windows, a focus-follows-mouse window
manager never sees the pointer leave, and it is placed the same way everywhere (a Wayland client
cannot place a window). Its boundary is the window cut to the screen it is on, so a window that is
partly off screen still gets a popup that is entirely on screen. `top_level=True` makes it a window
of its own (see candidate_popup.py for why that one is).
"""
from fomantic_qt import popup as fomantic_popup
from PySide6.QtCore import QPointF, QRect, QRectF, Qt
from PySide6.QtGui import QGuiApplication


def available_area(point, widget):
    """The available geometry (without the task bar; QRect, logical px) of the screen that holds
    `point`, else of the one `widget` is on. A function of its own so a test can pretend to have
    other screens."""
    return (QGuiApplication.screenAt(point) or widget.screen()).availableGeometry()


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
        corner = self._anchor.topLeft()
        spot = (self.target().mapToGlobal(corner) if self.isWindow()
                else self.target().mapTo(self.parentWidget(), corner))
        return QRectF(spot, self._anchor.size())

    def boundary(self):
        """The window, cut to the screen it is on, in the parent's coordinates; for a window of its
        own (`top_level`) the available area of the screen the anchor is on."""
        if self.isWindow():
            return QRectF(available_area(self.target_rect().center().toPoint(), self.target()))
        rect = super().boundary()
        screen = self.target().screen()
        if screen is None:
            return rect
        parent = self.parentWidget()
        available = screen.availableGeometry()
        top_left = parent.mapFromGlobal(available.topLeft())
        return rect.intersected(QRectF(QPointF(top_left), available.size()))
