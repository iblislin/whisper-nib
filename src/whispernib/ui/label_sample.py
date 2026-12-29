# Copyright 2026 Iblis Lin <iblis@apache.org>
# SPDX-License-Identifier: Apache-2.0
"""
The samples with which a user puts the status label where they want it (#254): `SampleLabel`, the
program's own label, and `SampleBox`, its preview box. They are drawn, sized and placed by the code of
the real ones, so what they show is what a recording shows. What is different:

- they take the mouse and the keyboard. The recording label must never do that; a sample exists for
  it. So the flags that keep input out are gone, and X11BypassWindowManagerHint with them: a window
  the window manager does not know lost the keyboard on GNOME (measured 2026-12-23);
- the label does not fade under the pointer, stands on the screen it is given, and says invented
  words with an invented voice;
- the left and right edges of the box can be dragged.

They only report (`pressed`, `dragged`, `edgeDragged`, `keyPressed`, `closed`); ui/label_editor.py
decides. Where a sample is, is always computed and never read back from the window manager (`asked()`):
awesome and i3 choose the first place of a window themselves, and awesome adds a border. A place that
nobody asked for is answered with the right one, at most ASK_AGAIN times for each showing, so that
the two can not go on for ever.
"""
from collections import deque

from PySide6.QtCore import QPoint, QRect, QSize, Qt, QTimer, Signal

from whispernib.i18n import translate
from whispernib.ui import motion
from whispernib.ui.label_place import CUSTOM, percent_for_edge
from whispernib.ui.label_scale import SIZE_DEFAULT
from whispernib.ui.preview_wave import SpeechFeed
from whispernib.ui.rec_indicator import RecIndicator
from whispernib.ui.round_label import inset_of
from whispernib.ui.setting_actions import SAMPLE_CONTEXT, SAMPLE_TEXT
from whispernib.ui.tokens import EDGE_GRAB_EM, px
from whispernib.ui.transcript_box import TranscriptBox

SAMPLE_FLAGS = Qt.FramelessWindowHint | Qt.WindowStaysOnTopHint | Qt.Tool
ASK_AGAIN = 2
RECENT = 32         # places asked for lately: the answers to a quick drag come late, and are no surprise


def take_input(widget):
    """Make a window like the label's one that the mouse and the keyboard reach."""
    widget.setAttribute(Qt.WA_ShowWithoutActivating, False)
    widget.setAttribute(Qt.WA_TransparentForMouseEvents, False)
    widget.setWindowFlags(SAMPLE_FLAGS)     # last: the attribute above has a flag of its own
    widget.setFocusPolicy(Qt.StrongFocus)


class Sample:
    """What the windows of the view have in common (a mixin, before the widget's class): input, a place
    that is only computed, and reports of keys and of a close by the system."""

    def _take_part(self):
        """Called by the widget's __init__, once the QWidget is there."""
        take_input(self)
        self._asked = QRect()
        self._recent = deque(maxlen=RECENT)
        self._tries = 0
        self._again = QTimer(self)
        self._again.setSingleShot(True)
        self._again.timeout.connect(self._ask_again)

    def asked(self):
        """Where this window belongs (QRect), whatever the window manager made of it."""
        return QRect(self._asked)

    def setGeometry(self, *rect):       # noqa: N802
        self._asked = QRect(*rect)
        self._recent.append(self._asked.topLeft())
        super().setGeometry(self._asked)

    def showEvent(self, event):         # noqa: N802
        self._tries = ASK_AGAIN
        super().showEvent(event)

    def moveEvent(self, event):         # noqa: N802
        super().moveEvent(event)
        if self._tries and self.isVisible() and event.pos() not in self._recent:
            self._tries -= 1
            self._again.start(0)        # not from inside the answer

    def _ask_again(self):
        if self.isVisible():
            super().setGeometry(self._asked)

    def hideEvent(self, event):         # noqa: N802
        self._again.stop()
        super().hideEvent(event)

    def keyPressEvent(self, event):     # noqa: N802
        self.keyPressed.emit(event.key(), event.modifiers(), event.isAutoRepeat())

    def closeEvent(self, event):        # noqa: N802
        super().closeEvent(event)
        self.closed.emit()


class SampleBox(Sample, TranscriptBox):
    edgeDragged = Signal(str, int)              # 'left' or 'right', and where that edge should be
    keyPressed = Signal(int, object, bool)      # key, modifiers, whether it repeats by itself
    closed = Signal()                           # by the system, not by hide()

    def __init__(self, masked, opacity_source):
        super().__init__(masked, opacity_source)
        self._take_part()
        self._held_edge = None                  # (side, how far from it the pointer took hold)
        self.setMouseTracking(True)             # the pointer shows where an edge can be taken

    def side_at(self, x):
        """The edge that a press at `x` (box coordinates) takes hold of, or None."""
        grab = px(EDGE_GRAB_EM, self._em())
        return 'left' if x < grab else 'right' if x >= self.width() - grab else None

    def mousePressEvent(self, event):   # noqa: N802
        side = self.side_at(event.position().x())
        if event.button() == Qt.LeftButton and side is not None:
            box = self.asked()
            edge = box.left() if side == 'left' else box.left() + box.width()
            self._held_edge = side, event.globalPosition().toPoint().x() - edge

    def mouseMoveEvent(self, event):    # noqa: N802
        if self._held_edge is not None:
            side, off = self._held_edge
            self.edgeDragged.emit(side, event.globalPosition().toPoint().x() - off)
            return
        shape = Qt.ArrowCursor if self.side_at(event.position().x()) is None else Qt.SizeHorCursor
        if self.cursor().shape() != shape:
            self.setCursor(shape)

    def mouseReleaseEvent(self, event):     # noqa: N802
        if event.button() == Qt.LeftButton:
            self._held_edge = None

    def hideEvent(self, event):         # noqa: N802
        self._held_edge = None
        super().hideEvent(event)


class SampleLabel(Sample, RecIndicator):
    pressed = Signal(QPoint)                    # where on the screen
    dragged = Signal(QPoint, object)            # ... and the modifier keys
    released = Signal()
    keyPressed = Signal(int, object, bool)
    closed = Signal()

    def __init__(self, place, percent, style, opacity, screen, size=SIZE_DEFAULT):
        self.sample_place, self.sample_percent = place, percent
        self.sample_size = size             # of the label, percent (#487)
        self.sample_style, self.sample_opacity = style, opacity
        self.sample_screen = screen
        super().__init__(position_source=lambda: CUSTOM,
                         place_source=lambda: self.sample_place._asdict(),
                         box_width_source=lambda: self.sample_percent,
                         style_source=lambda: self.sample_style,
                         opacity_source=lambda: self.sample_opacity,
                         size_source=lambda: self.sample_size,
                         transcript_typing_source=lambda: 0)
        self._take_part()
        self.setCursor(Qt.SizeAllCursor)
        self._dragging = False
        self.speech = SpeechFeed(self)

    def _make_box(self):
        return SampleBox(self.masked, self.background_opacity)

    # -- what the editor sets --------------------------------------------------------------------

    def record(self):
        """Show the sample (again) as a recording on its screen, with the size that screen asks for.
        With less motion asked for it stands still."""
        self.updateStatus('recording')
        self.set_session_text(translate(SAMPLE_CONTEXT, SAMPLE_TEXT))
        still = motion.motion_reduced()
        self.speech.start(moving=not still)
        if still:
            self.pulse.stop()
            self._level_timer.stop()
            self._repaint_levels()

    def show_on(self, screen):
        self.sample_screen = screen
        self.record()

    def put(self, place):
        """Move to `place` (a label_place.Place), the box too."""
        if place != self.sample_place:
            self.sample_place = self._place_now = place
            self._place(self.sizeHint().width())
            self.placed.emit()      # the small label of a window's recording goes along (#376)

    def set_size(self, size):
        """Make the label `size` percent of its usual size; its share of the screen stays (#487)."""
        if size != self.sample_size:
            self.sample_size = size
            self.resize_label()

    def set_percent(self, percent):
        """Give the box `percent` of the screen's width."""
        if percent != self.sample_percent:
            self.sample_percent = percent
            self._sync_box()

    def set_opacity(self, opacity):
        """Make the ground of the label and of the box `opacity` percent opaque (#506). Nothing moves:
        both are only painted again."""
        self.sample_opacity = opacity
        self._tick_opacity()

    def put_away(self):
        self.hide()
        self._box.hide()

    # -- what the editor asks ----------------------------------------------------------------------

    def room(self):
        """(area, margin, size, corner): what label_place needs to place this label, and where the
        window's corner is from the corner of the thing of `size` that is placed (a round label is
        placed as a square around its disc)."""
        area, margin = self._screen_rect, self._edge_margin()
        if not self._style.round:
            return area, margin, self.asked().size(), QPoint(0, 0)
        inset = inset_of(margin, self._disc_radius(), self._face.reach())
        off = inset - (self._layout.centre.x() - self._layout.window.left())
        return area, 0, QSize(2 * inset, 2 * inset), QPoint(off, off)

    def percent_at(self, side, x):
        """The width of the box, in percent, that puts its `side` edge at `x` on the screen."""
        return percent_for_edge(self._screen_rect, self._box.screen_margin(), self.room_taken(), side, x,
                                self._rec_width, self.sample_percent)

    # -- differences from the recording label ----------------------------------------------------

    def _screen_for_label(self):
        self._screen = self.sample_screen
        return self._screen

    def _fades_under_pointer(self):
        return False

    def room_taken(self):
        return super().room_taken() if self._style.round else self.asked()

    def hideEvent(self, event):         # noqa: N802
        self._dragging = False
        self.speech.stop()
        super().hideEvent(event)

    def mousePressEvent(self, event):   # noqa: N802
        if event.button() == Qt.LeftButton:
            self._dragging = True
            self.pressed.emit(event.globalPosition().toPoint())

    def mouseMoveEvent(self, event):    # noqa: N802
        if self._dragging:
            self.dragged.emit(event.globalPosition().toPoint(), event.modifiers())

    def mouseReleaseEvent(self, event):     # noqa: N802
        if event.button() == Qt.LeftButton and self._dragging:
            self._dragging = False
            self.released.emit()
