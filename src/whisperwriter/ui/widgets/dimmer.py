# Copyright 2026 Iblis Lin <iblis@apache.org>
# SPDX-License-Identifier: Apache-2.0
"""
`.ui.inverted.dimmer`: the dimmer of the engine-reload overlay (#16 F5, #202). It is
fomantic-qt's `Dimmer` (0.9.0, public API only: the fade is the dimmer module's 500 ms `fadeIn`,
the colour is rgba(255,255,255,.85) inverted) behind the call shape the program
has always used.

    dimmer = Dimmer(window, inverted=True, region=content_area)
    Loader(dimmer, 'Reloading…')       # a fomantic-qt loader centres itself in its parent
    dimmer.fade_in()
    ...
    dimmer.remove()

What fomantic-qt's dimmer leaves to the owner, and this class does
- It covers an area of its host (`set_area`) and never follows the host; this one follows the
  window (or the `region`, a child of the window beside which it sits) while that is resized or
  moved, and stays above the widgets added to the window later.
- It lets the mouse through; a dimmer that hides a page has to take the clicks (the page behind
  it is disabled too, but a click must not land on the tab column's neighbours or select text).
- `region`: put the dimmer BESIDE what it covers, never inside it. A QStackedWidget raises the page
  it shows above every other child of its own, so a dimmer that is a child of the stack ends up
  under the next page, and the loader in it with it.
"""
from fomantic_qt import dimmer as fomantic_dimmer
from PySide6.QtCore import QEvent, QObject, QRectF, Qt
from PySide6.QtGui import QPainter
from shiboken6 import isValid

from whisperwriter.ui.widgets.detach import detach
from whisperwriter.ui.widgets.page_picture import fade_over_picture


class Dimmer(fomantic_dimmer.Dimmer):
    def __init__(self, window, inverted=False, region=None):
        super().__init__(window, '', inverted)
        self.region = region
        self._backdrop = None
        self.phaseChanged.connect(self._drop_backdrop)
        self.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents, False)
        self._follow = _Follow(self)
        window.installEventFilter(self._follow)
        if region is not None:
            region.installEventFilter(self._follow)
        self.cover()

    def cover(self):
        """Take the whole window, or the region's place in it, and come to the front."""
        area = self.parentWidget().rect() if self.region is None else self.region.geometry()
        self.set_area(QRectF(area))
        self.raise_()

    def fade_in(self):
        """The page under it is a picture for these 500 ms, not painted again for each frame (#345)."""
        starts = self.phase() in ('hidden', 'out')
        self.show_dimmer()
        if starts and self.phase() == 'in' and self.isVisible():
            self._drop_backdrop()
            self._backdrop = fade_over_picture(self)

    def _drop_backdrop(self, phase=None):
        if phase == 'in':
            return
        backdrop, self._backdrop = self._backdrop, None
        if backdrop is not None and isValid(backdrop):
            backdrop.remove()

    def paintEvent(self, event):  # noqa: N802
        """fomantic-qt makes a layer as large as the dimmer for each paint, also for the few pixels of
        a loader that turns on it. This one has no text and no corners: it is one colour."""
        painter = QPainter(self)
        painter.setOpacity(self.opacity())
        for rect in event.region():
            painter.fillRect(rect, self.background())
        painter.end()

    def finish(self):
        """Jump to the end of the fade (tests, and a modal opened while animations are off)."""
        for animation in self.animations():
            animation.setCurrentTime(animation.duration())

    def remove(self):
        for animation in self.animations():
            animation.stop()
        self._drop_backdrop()
        window = self.parentWidget()
        if window is not None:
            window.removeEventFilter(self._follow)
        if self.region is not None:
            self.region.removeEventFilter(self._follow)
        detach(self, delete=True)

    def mousePressEvent(self, event):
        event.accept()


class _Follow(QObject):
    """Resizes the dimmer with its window and keeps it on top of new children."""

    def __init__(self, dimmer):
        super().__init__(dimmer)
        self.dimmer = dimmer

    def eventFilter(self, obj, event):
        kind = event.type()
        if kind == QEvent.Type.Resize or (kind == QEvent.Type.Move and obj is self.dimmer.region):
            self.dimmer.cover()
        elif kind == QEvent.Type.ChildAdded:
            self.dimmer.raise_()
        return False
