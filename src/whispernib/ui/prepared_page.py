# Copyright 2026 Iblis Lin <iblis@apache.org>
# SPDX-License-Identifier: Apache-2.0
"""
A page of the main window is laid out and painted before anybody opens it (#409), in short pieces.

The first opening of a page costs 0.1 to 0.3 s on an old processor: every widget gets its size for the
first time, hundreds of heights are asked for, and Qt lays all of it out once more because the page was
hidden until now. `pieces(area, room)` does that work on the hidden page; the opening then costs what any
later one costs. It is a generator: whoever drives it (idle_queue.IdleQueue) goes on with the next piece
when the program is idle, and may stop for ever after any piece. A page that is half ready is an ordinary
page that was not opened yet.

How: `grab()` lays out a hidden widget as if it were shown, but all of the page at once. So the sizes are
handed down here first, widget by widget, exactly as Qt does it when it shows a widget
(QWidgetPrivate::sendPendingMoveAndResizeEvents): the move and the size that a hidden widget was given but
not told, then its layout. The `grab()` at the end finds next to nothing left. The strips that are painted
into memory load the icons, the fonts and the shadows of what is in view first.
"""
import time

import shiboken6
from PySide6.QtCore import QEvent, QPoint, QRect, QSize, Qt
from PySide6.QtGui import QMoveEvent, QResizeEvent
from PySide6.QtWidgets import QApplication, QScrollArea, QWidget

from whispernib.ui.widgets.vertical_tabs import bar_from_the_start

PIECE_S = 0.015         # a piece ends with the first widget after this; one widget cannot be cut
STRIP_PX = 150          # what is painted in one piece


def pieces(area, room, clock=time.perf_counter):
    """Prepare the page `area` (a QScrollArea that is not shown, or a whole window) for `room` (a QSize).
    Yields after each piece."""
    with bar_from_the_start(area, room):
        area.resize(room)
        started = clock()
        waiting = [area, area]      # twice: some widgets ask for another size when they hear of theirs
        while waiting:
            widget = waiting.pop()
            if not shiboken6.isValid(widget):
                continue
            _tell_its_size(widget)
            waiting += [child for child in reversed(widget.children())
                        if isinstance(child, QWidget) and not child.isWindow() and not child.isHidden()]
            if clock() - started > PIECE_S:
                yield
                if not _still_hidden(area):
                    return
                started = clock()
        yield
        for _ in range(2):      # the second one lays out what the first one changed
            if not _still_hidden(area):
                return
            _size_scrolled_parts(area)
            area.grab(QRect(0, 0, 1, 1))
            yield
    for top in range(0, room.height(), STRIP_PX):
        if not _still_hidden(area):
            return
        area.grab(QRect(0, top, room.width(), STRIP_PX))
        yield


def _size_scrolled_parts(area):
    """Each scroll area of the page, the page itself included, gives its content the height it needs now.

    A scroll area does that when it is told of a new layout, and Qt tells nothing of what changes in a
    hidden page: the words that came to 「詞庫」 after its first piece stood in a part as high as the empty
    list, cut and with no scroll bar, at every later visit too (#494). Inner areas first."""
    for scroll in reversed([area, *area.findChildren(QScrollArea)]):
        if isinstance(scroll, QScrollArea):
            QApplication.sendEvent(scroll, QEvent(QEvent.Type.LayoutRequest))


def _still_hidden(area):
    """False when somebody opened the page meanwhile (or it is gone): Qt has done the rest then."""
    return shiboken6.isValid(area) and not area.isVisible()


def _tell_its_size(widget):
    pending = Qt.WidgetAttribute
    widget.ensurePolished()
    if widget.testAttribute(pending.WA_PendingMoveEvent):
        widget.setAttribute(pending.WA_PendingMoveEvent, False)
        QApplication.sendEvent(widget, QMoveEvent(widget.pos(), QPoint()))
    if widget.testAttribute(pending.WA_PendingResizeEvent):
        widget.setAttribute(pending.WA_PendingResizeEvent, False)
        QApplication.sendEvent(widget, QResizeEvent(widget.size(), QSize()))
    layout = QWidget.layout(widget)     # (some widgets have an attribute of that name)
    if layout is not None:
        layout.activate()
