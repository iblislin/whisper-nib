# Copyright 2026 Iblis Lin <iblis@apache.org>
# SPDX-License-Identifier: Apache-2.0
"""
The small label of a message while somebody is speaking (#434). The status label belongs to the take then
(#433), so what a correction paste did, or that a text was not pasted, stands beside it.

- One message at a time; a newer one takes its place. It goes when its own time is over. When the take
  ends before, it stays where it is until then.
- Beside a bar the whole label has the message's colour, with white text. Beside a round label it is grey
  and only the icon has the colour, as in the round label's own messages.
- It says the short sentence of a message that has one (notice.Notice). A text without room is cut.
- Where it stands: label_place.beside(), beyond the small label of a window's recording (#376). Once there,
  it moves only when something else needs the place.
- A take that begins while the status label shows a message sends that message here. It glides out from
  behind the status label, for the rest of its time; the status label does not wait for it. The labels are
  translucent, so the part that lies behind another one is not painted.

It takes neither the focus nor a click. The RecIndicator makes it with the first message, holds it, and it
goes with that one (rec_indicator.py); it refers to the RecIndicator weakly.
"""
import weakref

import shiboken6
from PySide6.QtCore import QPoint, QRect, QSize, Qt, QTimer
from PySide6.QtGui import QFontInfo, QFontMetrics, QPainter, QRegion

from whisperwriter.notice import short_form
from whisperwriter.ui import motion, tokens
from whisperwriter.ui.label_place import beside, small_label_below
from whisperwriter.ui.small_label import Line, SmallLabel, icon_and_text, measures
from whisperwriter.ui.widgets.colour import qcolor


def lay_out(text, font, height, room=None):
    """The Line of `text`, `height` px high; with `room` it is cut until it fits."""
    em, metrics = QFontInfo(font).pixelSize(), QFontMetrics(font)
    icon_x, text_x = icon_and_text(em)
    around = text_x + icon_x + 1        # (one px more than measured, or the last edge may be lost)
    if room is not None:
        text = metrics.elidedText(text, Qt.TextElideMode.ElideRight, max(0, room - around))
    return Line(QSize(around + metrics.horizontalAdvance(text), height), font, em, [(text_x, text)], icon_x)


class MessageLabel(SmallLabel):
    def __init__(self, status_label):
        super().__init__(status_label.masked, Qt.WindowType.WindowTransparentForInput)
        self.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents)
        self._owner = weakref.ref(status_label)
        self._said = None               # (text, colour, icon)
        self._solid = True              # the look beside a bar
        self._measures = None           # of the screen it is on
        self._stood_by = None           # (place, room, whether it is above) of the status label then
        self._end = QTimer(self)
        self._end.setSingleShot(True)
        self._end.timeout.connect(self.hide)
        status_label.placed.connect(self._follow)
        status_label.company_placed.connect(self._follow)

    def text(self):
        """What it shows, perhaps cut."""
        return '' if self._line is None else self._line.cells[0][1]

    def say(self, text, color, icon, ms, comes_out=False):
        """Show `text` for `ms`; `comes_out`: the status label has shown it until now."""
        label = self._status_label()
        if label is None or label.area() is None:
            return
        self._said = (' '.join(short_form(text).split()), color, icon)
        self.setAccessibleName(self._said[0])
        self.glide.stop()
        self._goal = None               # a new message is at its place at once
        goal = self._find(label)
        if comes_out and not motion.motion_reduced():
            start = QRect(QPoint(), goal.size())
            start.moveCenter(label.middle())
            self.setGeometry(start)
            self._appear()
            self._go(goal, glide=True)
        else:
            self._go(goal, glide=False)
            self._appear()
        self._refresh()
        self._end.start(ms)

    def _appear(self):
        if not self.isVisible():
            self.show()
            self.raise_()

    def hideEvent(self, event):  # noqa: N802
        super().hideEvent(event)
        if '_end' not in self.__dict__:
            return
        self.glide.stop()
        self._end.stop()
        self._said = self._line = self._goal = None

    # -- its place ---------------------------------------------------------------------------------

    def _status_label(self):
        label = self._owner()
        return label if label is not None and shiboken6.isValid(label) else None

    def _follow(self):
        """The status label or the small label of a recording has come, moved or gone."""
        label = self._status_label()
        if self._goal is None or label is None:
            return
        if not label.isVisible():       # the take is over: it stays, unless a recording begins right here
            company = label.company_stands()
            if company is not None and company.intersects(self._goal):
                place, room, above = self._stood_by
                self._go(self._beside(place, room.united(company), room.center(), above, None), glide=True)
                self._refresh()
            return
        same_screen = label.area() == self._measures.area
        if same_screen and self._may_stay(label):
            return
        if not same_screen:             # it appears there, without a way across the desktop
            self.glide.stop()
        self._go(self._find(label), glide=same_screen)
        self._refresh()

    def _may_stay(self, label):
        """Whether it keeps clear of everything where it stands, on the side where it belongs."""
        place, _room, above = self._stood_by
        if place != label.stands_at() or small_label_below(place) and above == label.box_is_above():
            return False
        gap = self._measures.margin - 1
        around, company = self._goal.adjusted(-gap, -gap, gap, gap), label.company_stands()
        return not around.intersects(label.room_ahead()) and (company is None or not around.intersects(company))

    def _find(self, label):
        """The QRect where the message belongs beside `label`; lays its text out for that."""
        # (not of its QScreen: the object can be gone during a take, and the message would be lost)
        self._measures = measures(label.area(), label.scale(), label.playful())
        self._scale, self._solid = self._measures.scale, not label.style().round
        self._stood_by = label.stands_at(), label.room_ahead(), not label.box_is_above()
        company = label.company_stands()
        if company is not None and not company.intersects(self._measures.area):
            company = None              # (it is on another screen)
        place, room, above = self._stood_by
        return self._beside(place, room, label.middle(), above, company)

    def _beside(self, place, room, middle, above, company):
        area, margin, _scale, font, height = self._measures

        def line(width=None):
            return lay_out(self._said[0], font, height, width)
        self._line, corner = beside(area, margin, place, room, middle, above, line, company)
        return QRect(corner, self._line.size)

    def _glided(self, part):
        super()._glided(part)
        self._refresh()

    # -- the look ----------------------------------------------------------------------------------

    def _behind(self):
        """The part of its window that lies behind the other labels, as a QRegion."""
        behind, label = QRegion(), self._status_label()
        if label is not None:
            for window in (label, label.transcript_box(), label.company()):
                if window is not None and window.isVisible() and window.geometry().intersects(self.geometry()):
                    region = window.label_region() if window is label else QRegion(window.rect())
                    behind += region.translated(window.pos() - self.pos())
        return behind

    def shape(self):
        """What is painted of it now, as a QRegion."""
        return self.outline() - self._behind()

    def _refresh(self):
        if self.masked:
            shape = self.shape()        # (an empty mask is no mask: the whole window would show)
            self.setMask(QRegion(-2, -2, 1, 1) if shape.isEmpty() else shape)
        self.update()

    def paintEvent(self, _event):  # noqa: N802
        label = self._status_label()
        if self._line is None or label is None:
            return
        _text, color, icon = self._said
        accent, white = qcolor(color), qcolor(tokens.BUTTON_TEXT_INVERTED)
        fill = qcolor(color if self._solid else tokens.LABEL_BACKGROUND)
        ink, icon_ink = (white, white) if self._solid else (qcolor(tokens.LABEL_TEXT), accent)
        if not self.masked:
            fill.setAlphaF(fill.alphaF() * label.background_opacity())
        painter = QPainter(self)
        behind = self._behind()
        if not behind.isEmpty():
            painter.setClipRegion(QRegion(self.rect()) - behind)
        self._draw(painter, fill, ink, icon, icon_ink)
        painter.end()
