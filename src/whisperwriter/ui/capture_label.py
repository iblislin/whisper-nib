# Copyright 2026 Iblis Lin <iblis@apache.org>
# SPDX-License-Identifier: Apache-2.0
"""
The small label that stays on top while a window's sound is recorded (#376): the program's name and the
time, or in orange that no sound arrives. A click opens the 「逐字稿」 page, where 「停止錄製」 is; it does
not stop anything by itself.

It looks as the status label (rec_indicator.py) does while it transcribes, whatever that one's style: the
grey, the ink, and the font of `misc.playful_status_text`, at SIZE of its size. It has no microphone,
because it does not listen to the user.

Where it stands (the maintainer, 2026-12-25):

- alone, at the status label's place (`misc.status_position`, a custom one of `misc.status_place` too),
  also with the status label switched off;
- while the status label shows, aside: right of it (left of it where the right side has no room), but
  below it at the positions left and right. There the transcript box opens above the status label meanwhile
  (`RecIndicator.set_company`); a box that stood below it already keeps its place until the dictation is
  over, and this label goes above;
- while the user places the status label (ui/label_editor.py), aside of that sample, and along with it.

It glides there and back in DURATION_FAST_MS, at once with less motion; the status label never waits for
it. It goes back RETURN_MS after the status label has gone, and does not come nearer when the status label
gets narrower: two dictations close together, or a short word after a long one, do not move it.

With several screens it goes with the eyes: a dictation that begins on another screen brings it there. It
appears beside the status label, without a way across the desktop, and stays on that screen afterwards. The
pointer alone does not move it, nor does a recording that begins while somebody dictates elsewhere.

It is a window that never takes the focus, as the toast of an error is (error_toast.py), but it takes the
click. A widget of its own and no RecIndicator, because that one has a repaint timer 30 times a second
for the voice and the pointer. This one is painted when its text changes, once a second.
"""
from collections import namedtuple

import shiboken6
from PySide6.QtCore import QAbstractAnimation, QPoint, QPointF, QRect, QRectF, QSize, Qt, QTimer, Signal, Slot
from PySide6.QtGui import QCursor, QFontInfo, QFontMetrics, QFontMetricsF, QGuiApplication, QPainter
from PySide6.QtWidgets import QApplication, QWidget

from whisperwriter import icons
from whisperwriter.i18n import QT_TRANSLATE_NOOP, translate
from whisperwriter.ui import motion, tokens
from whisperwriter.ui.capture_block import SILENT_AFTER_S, clock_text, silent_for
from whisperwriter.ui.joined_shape import rounded_path, rounded_region
from whisperwriter.ui.label_place import place_for, read_place, small_label_below, spot
from whisperwriter.ui.label_scale import label_scale
from whisperwriter.ui.rec_indicator import (
    RecIndicator, needs_mask, plain_label_font, playful_label_font, x11_compositor_running,
)
from whisperwriter.ui.widgets.colour import qcolor
from whisperwriter.ui.widgets.live_animation import live_animation, while_alive

SIZE = 0.75             # of the status label; smaller, and the thin strokes of its font fade
NAME_EM = 12            # a longer name is cut; the page has it whole
GLIDE_MS = tokens.DURATION_FAST_MS
RETURN_MS = tokens.DURATION_SLOW_MS
GAP = '  '              # between the name and the time

NO_SOUND = QT_TRANSLATE_NOOP('transcripts', 'no sound')

# A text laid out: `cells` are (x, text) with the clock's digits in places of one width, so that the label
# does not change its size every second.
Line = namedtuple('Line', 'size font em cells icon_x')
# What it makes room for: the room of the status label, all that it has taken since it appeared, its middle,
# and whether this label goes above it (at the left and the right). `place`: the status label's.
Aside = namedtuple('Aside', 'place room middle above')


def _slot(metrics):
    return max(metrics.horizontalAdvance(digit) for digit in '0123456789')


def lay_out(name, told, font, height, room=None):
    """The Line of `name` and `told`, `height` px high; with `room` the name is cut until it fits."""
    em, metrics = QFontInfo(font).pixelSize(), QFontMetrics(font)
    pad = round(tokens.LABEL_PADDING_EM[1] * em)
    before = pad + em + round(tokens.LABEL_ICON_GAP_EM * em)
    slot = _slot(metrics)
    widths = [slot if c.isdigit() else metrics.horizontalAdvance(c) for c in told]
    rest = metrics.horizontalAdvance(GAP) + sum(widths) + pad
    longest = NAME_EM * em if room is None else min(NAME_EM * em, room - before - rest)
    name = metrics.elidedText(name, Qt.TextElideMode.ElideRight, max(0, longest))
    cells, x = [(before, name)], before + metrics.horizontalAdvance(name + GAP)
    for char, width in zip(told, widths):
        cells.append((x + (width - metrics.horizontalAdvance(char)) / 2, char))
        x += width
    return Line(QSize(x + pad, height), font, em, cells, pad)


class CaptureLabel(QWidget):
    """`recording`: the program_recording.ProgramRecording it shows for as long as one runs. The sources are
    those of RecIndicator: what the settings say now."""

    clicked = Signal()

    def __init__(self, recording, status_label=None, *, platform_name=None,
                 compositor_probe=x11_compositor_running, position_source=None, playful_source=None,
                 opacity_source=None, cursor_source=None, place_source=None):
        super().__init__(None)
        platform = platform_name or QGuiApplication.platformName()
        self.masked = needs_mask(platform, compositor_probe() if platform == 'xcb' else True)
        self.setWindowFlags(Qt.WindowType.FramelessWindowHint | Qt.WindowType.WindowStaysOnTopHint
                            | Qt.WindowType.X11BypassWindowManagerHint
                            | Qt.WindowType.WindowDoesNotAcceptFocus | Qt.WindowType.Tool)
        self.setAttribute(Qt.WidgetAttribute.WA_ShowWithoutActivating)
        self.setAttribute(Qt.WidgetAttribute.WA_TranslucentBackground, not self.masked)
        self.setFocusPolicy(Qt.FocusPolicy.NoFocus)
        self.setCursor(Qt.CursorShape.PointingHandCursor)
        self._position_source = position_source or RecIndicator._configured_position
        self._place_source = place_source or RecIndicator._configured_place
        self._playful_source = playful_source or RecIndicator._configured_playful
        self._opacity_source = opacity_source or RecIndicator._configured_opacity
        self._cursor_source = cursor_source or QCursor.pos
        self._recording = recording
        self._status_label = None
        self._said = None               # (name, the time or that there is none, silent)
        self._line = None
        self._aside = None
        self._goal = None               # the QRect it stands at, or glides to
        self._from = QPoint()
        self._screen = None
        self._dictated_on = None        # the screen of the status label while it shows
        self._dictates = False
        self._pressed = False
        self._scale = 1.0
        self._sign = None               # (key, pixmap)
        self._return = QTimer(self)
        self._return.setSingleShot(True)
        self._return.setInterval(RETURN_MS)
        self._return.timeout.connect(self._go_back)
        self.glide = live_animation(self)
        self.glide.setStartValue(0.0)
        self.glide.setEndValue(1.0)
        self.glide.setDuration(GLIDE_MS)
        self.glide.setEasingCurve(motion.cubic_bezier_curve(*tokens.EASE_IN_OUT))
        self.glide.valueChanged.connect(while_alive(self, self._glided))
        recording.changed.connect(self._follow)
        self.set_status_label(status_label)
        self._follow()

    # -- the recording -----------------------------------------------------------------------------

    def _follow(self):
        """The recording has something new, some times a second."""
        state, source = self._recording.state(), self._recording.source()
        if state is None or source is None:
            self.hide()
            return
        silent = silent_for(state) >= SILENT_AFTER_S
        said = (' '.join(source.name.split()),
                translate('transcripts', NO_SOUND) if silent else clock_text(state.elapsed_s), silent)
        if said == self._said and self.isVisible():
            return
        self._said = said
        self.setAccessibleName(f'{said[0]} {said[1]}')
        self._place()
        self.update()
        if not self.isVisible():
            self._make_room()           # a dictation may be running already
            self.show()
            self.raise_()

    def text(self):
        """What it shows, the name perhaps cut."""
        return '' if self._line is None else (
            self._line.cells[0][1] + GAP + ''.join(text for _x, text in self._line.cells[1:]))

    def hideEvent(self, event):  # noqa: N802
        super().hideEvent(event)
        if '_from' not in self.__dict__:
            return
        self.glide.stop()
        self._return.stop()
        self._said = self._line = self._aside = self._goal = self._screen = None

    # -- the status label --------------------------------------------------------------------------

    def set_status_label(self, label):
        """The RecIndicator to make room for; None while the setting has it off."""
        old, self._status_label = self._status_label, label
        if old is not None and old is not label and shiboken6.isValid(old):
            old.placed.disconnect(self._make_room)
            old.set_company(None)
        if label is not None and old is not label:
            label.placed.connect(self._make_room)
            label.set_company(self._recording.recording)
        self._make_room()

    def _make_room(self):
        """The status label has come, moved or gone."""
        label = self._status_label
        if label is None or not shiboken6.isValid(label) or not label.isVisible():
            label = None
        screen = None if label is None else label.stands_on()
        came, self._dictated_on = screen is not None and screen is not self._dictated_on, screen
        if self._said is None:
            return
        glide = not (came and self._come_to(screen))
        if label is None or screen is not self._its_screen():
            if self._aside is not None and not self._return.isActive():
                self._return.start()
            return
        self._return.stop()
        # (its room is what the box keeps clear of; the words of an error stand beside a round one)
        room, place = label.room_taken().united(label.geometry()), label.stands_at()
        if self._aside is not None and self._aside.place == place:
            self._aside = self._aside._replace(room=self._aside.room.united(room))
        else:
            self._aside = Aside(place, room, label.middle(), not label.box_is_above())
        self._place(glide)

    def _come_to(self, screen):
        """Leave the screen it is on for `screen`; whether that is another one. The next _place() puts it
        there at once, in the size of that screen."""
        if screen is self._its_screen():
            return False
        self.glide.stop()
        self._return.stop()
        self._screen, self._aside, self._goal = screen, None, None
        self.update()
        return True

    @Slot(str)
    def dictation(self, status):
        """The status of a dictation, for a status label that is switched off: this one goes to the screen
        under the pointer when it begins, as the status label would."""
        begins = status == 'recording' and not self._dictates
        self._dictates = status in ('recording', 'transcribing')
        if begins and self._said is not None and self._status_label is None:
            screen = QApplication.screenAt(self._cursor_source())
            if screen is not None and self._come_to(screen):
                self._place()

    def _go_back(self):
        label = self._status_label
        if label is not None and shiboken6.isValid(label) and label.transcript_box().isVisible():
            self._return.start()        # the last words of the dictation still stand there
            return
        self._aside = None
        self._place(glide=True)

    # -- its place ---------------------------------------------------------------------------------

    def place(self):
        """The label_place.Place it stands at alone."""
        return place_for(self._position_source(), read_place(self._place_source()))

    def _its_screen(self):
        """Chosen when the label appears, under the pointer as the status label's (#72), and kept until a
        dictation begins on another one (_come_to)."""
        screens = QGuiApplication.screens()
        if self._screen is None or not shiboken6.isValid(self._screen) or self._screen not in screens:
            self._screen = QApplication.screenAt(self._cursor_source()) or QApplication.primaryScreen()
        return self._screen

    def _place(self, glide=False):
        """Lay the text out and stand where the label belongs now; `glide`: on the way there."""
        chosen = self._its_screen()
        screen, full = chosen.availableGeometry(), label_scale(chosen.geometry())
        margin = round(tokens.BADGE_MARGIN_EM * QFontInfo(QApplication.font()).pixelSize() * full)
        scale = max(tokens.LABEL_SCALE_MIN, full * SIZE)
        plain = plain_label_font(scale)
        font = playful_label_font(scale) if self._playful_source() else plain
        pad = round(tokens.LABEL_PADDING_EM[0] * QFontInfo(font).pixelSize())
        height = 2 * pad + QFontMetrics(plain).height()     # one height for both fonts, as the status label

        def line(room=None):
            return lay_out(*self._said[:2], font, height, room)
        self._scale = scale
        if self._aside is None:
            self._line = line()
            corner = spot(screen, margin, self.place(), self._line.size)
        else:
            self._line, corner = self._beside(line, screen, margin)
        self._go(QRect(corner, self._line.size), glide)

    def _beside(self, line, screen, margin):
        """(Line, corner) next to the status label."""
        place, room, middle, above = self._aside
        left, right = screen.left() + margin, screen.right() + 1 - margin
        found = line()
        width, height = found.size.width(), found.size.height()
        if small_label_below(place):
            x = min(max(middle.x() - width // 2, left), right - width)
            y = room.top() - margin - height if above else room.bottom() + 1 + margin
            return found, QPoint(x, y)
        y = middle.y() - height // 2
        # a custom place (#254) can be near a corner: never past the screen's edge
        y = min(max(y, screen.top() + margin), screen.bottom() + 1 - margin - height)
        x, end = room.right() + 1 + margin, room.left() - margin
        if x + width > right:
            if end - width >= left:
                x = end - width
            elif right - x >= end - left:       # no side has room for all of the name: the wider one
                found = line(right - x)
            else:
                found = line(end - left)
                x = end - found.size.width()
        return found, QPoint(x, y)

    def _go(self, goal, glide):
        if goal == self._goal:
            return              # it stands there, or is on its way
        running = self.glide.state() == QAbstractAnimation.State.Running
        self._goal = goal
        if glide and self.isVisible() and not motion.motion_reduced():
            self.resize(goal.size())
            self._from = self.pos()
            self.glide.stop()
            self.glide.start()
        elif running:           # a new text on the way: the way goes on, to the new place
            self.resize(goal.size())
        else:
            self.setGeometry(goal)

    def _glided(self, part):
        if self._goal is not None:
            way = self._goal.topLeft() - self._from
            self.move(self._from + QPoint(round(way.x() * part), round(way.y() * part)))

    # -- the look ----------------------------------------------------------------------------------

    def corner_radius(self):
        base = QFontInfo(plain_label_font()).pixelSize() / 2 * self._scale      # (it is twice the base font)
        return tokens.ABSOLUTE_RADIUS_PX * base / tokens.SEMANTIC_REM_PX

    def resizeEvent(self, event):  # noqa: N802
        super().resizeEvent(event)
        if self.__dict__.get('_line') is not None and self.masked:
            self.setMask(rounded_region(self.rect(), self.corner_radius()))

    def paintEvent(self, _event):  # noqa: N802
        if self._line is None:
            return
        line, silent = self._line, self._said[2]
        fill = qcolor(tokens.ORANGE if silent else tokens.LABEL_BACKGROUND)
        ink = qcolor(tokens.BUTTON_TEXT_INVERTED if silent else tokens.LABEL_TEXT)
        if not self.masked:
            fill.setAlphaF(fill.alphaF() * self._opacity())
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        painter.setPen(Qt.PenStyle.NoPen)
        painter.setBrush(fill)
        painter.drawPath(rounded_path(QRectF(self.rect()), self.corner_radius()))
        ratio = self.devicePixelRatioF()
        key = ('warning-circle' if silent else 'record', line.em, ink.rgba(), ratio)
        if self._sign is None or self._sign[0] != key:      # (it is read from a file)
            self._sign = (key, icons.pixmap(key[0], line.em, ink, ratio))
        sign = self._sign[1]
        painter.drawPixmap(QRectF(line.icon_x, (self.height() - line.em) / 2, line.em, line.em), sign,
                           QRectF(sign.rect()))
        metrics = QFontMetricsF(line.font)
        baseline = round(((self.height() - metrics.height()) / 2 + metrics.ascent()) * ratio) / ratio
        painter.setFont(line.font)
        painter.setPen(ink)
        for x, text in line.cells:
            painter.drawText(QPointF(x, baseline), text)
        painter.end()

    def _opacity(self):
        percent = self._opacity_source()
        if isinstance(percent, bool) or not isinstance(percent, (int, float)) or not 1 <= percent <= 100:
            percent = tokens.BADGE_BACKGROUND_OPACITY_DEFAULT_PCT
        return percent / 100

    # -- the click ---------------------------------------------------------------------------------

    def mousePressEvent(self, event):  # noqa: N802
        self._pressed = event.button() == Qt.MouseButton.LeftButton
        event.accept()

    def mouseReleaseEvent(self, event):  # noqa: N802
        pressed, self._pressed = self._pressed, False
        event.accept()
        inside = self.rect().contains(event.position().toPoint())
        if pressed and inside and event.button() == Qt.MouseButton.LeftButton:
            self.clicked.emit()
