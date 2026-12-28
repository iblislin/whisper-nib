# Copyright 2026 Iblis Lin <iblis@apache.org>
# SPDX-License-Identifier: Apache-2.0
"""
`RowGlow(view)`: Fomantic's transition `glow` for one row of a list view (#482): the ground of the row lights up
once and fades. fomantic-qt has it for a row of its table (`Table.glow_row`); a row of a QListView is no widget,
so its delegate paints the light. The time, the curve and the colour are fomantic-qt's.

    glow.start(index)               # from the start again, if the row is lit already
    glow.light(index)               # 0 .. 1, for the delegate
    glow.tint(light, ground)        # what the delegate fills over the ground, under the text

A light belongs to its row: it moves with it, and ends when the row leaves the list. A frame paints the row
alone, nothing runs for a row that is not in view, and none with less motion asked for.
"""
from fomantic_qt.transition import STATIC, glow_light, glow_tint
from PySide6.QtCore import QModelIndex, QPersistentModelIndex

from whispernib.ui import motion
from whispernib.ui.widgets.live_animation import live_animation, while_alive

GLOW = STATIC['glow']


class _Light:
    """One animation, used again for the next row that is lit: labels are given by the hundred."""

    def __init__(self, glow, view):
        self._glow, self.row, self.light = glow, QPersistentModelIndex(), 0.0
        self.run = live_animation(view)
        self.run.setStartValue(0.0)
        self.run.setEndValue(1.0)
        self.run.setDuration(round(GLOW.duration_ms()))
        self.run.valueChanged.connect(while_alive(view, self.frame))
        self.run.finished.connect(while_alive(view, self.end))

    def start(self, index):
        self.row, self.light = QPersistentModelIndex(index), 0.0
        self.run.start()

    def frame(self, at):
        if self not in self._glow.lit:
            return
        if not self.row.isValid():          # the row has left the list
            self.end()
            return
        self.light = glow_light(at, GLOW.easing_spec())     # (the curve is applied to each half of it)
        self._glow.paint(self.row)

    def end(self):
        if self in self._glow.lit:
            self._glow.lit.remove(self)
            self._glow.idle.append(self)
            self.run.stop()
            self.light = 0.0
            self._glow.paint(self.row)


class RowGlow:
    tint = staticmethod(glow_tint)

    def __init__(self, view):
        self._view = view
        self.lit, self.idle = [], []

    def _of(self, index):
        return next((one for one in self.lit if QModelIndex(one.row) == index), None) if self.lit else None

    def light(self, index):
        one = self._of(index)
        return 0.0 if one is None else one.light

    def animation(self, index):
        """The animation of the row while it is lit (a test steps it), else None."""
        one = self._of(index)
        return None if one is None else one.run

    def count(self):
        return len(self.lit)

    def start(self, index):
        view = self._view
        one = self._of(index)
        if one is not None:
            one.end()
        if (motion.motion_reduced() or not view.isVisible()
                or not view.viewport().rect().intersects(view.visualRect(index))):
            return
        one = self.idle.pop() if self.idle else _Light(self, view)
        self.lit.append(one)
        one.start(index)

    def clear(self):
        for one in list(self.lit):
            one.end()

    def paint(self, row):
        if row.isValid():
            self._view.viewport().update(self._view.visualRect(QModelIndex(row)))
