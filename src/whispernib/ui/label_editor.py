# Copyright 2026 Iblis Lin <iblis@apache.org>
# SPDX-License-Identifier: Apache-2.0
"""
The view in which a user puts the status label anywhere on the screen and sets the width of the
preview box (#254) and the label's size (#487): the two samples of ui/label_sample.py on the real
screen, and a small toolbar.

`LabelEditor` decides everything; its three windows only report. It has no window of its own, saves
nothing, and does not know the settings: `open(Start)` shows the view, `done(place, percent, size)`
says what the user kept, `ended` that the view is gone.

- **The size** is a slider in the toolbar. The samples change while it is dragged; the toolbar does not
  move away under the pointer until the button is let go. 「恢復預設」 puts 100 % back.

- **Dragging the label.** The place is computed from the pointer and the point where it took hold of the
  label, on the screen the pointer is on, and the label is then placed from that share like any
  recording. Near a side or the middle it goes there (SNAP_PX), not while Alt is held.
- **Keys.** The three windows hand their keys to one function: arrows 1 px, with Shift 10 px, Ctrl with
  left and right 1 % of the width, Enter keeps, Esc does not. On a button of the toolbar that has the
  focus, Enter and Space press it. Tab goes from the label or the box into the toolbar; on the slider
  the arrows change the size.
- **The toolbar** stays where it is until the label or the box comes near (EDITOR_GAP_EM). Then it goes
  to the middle or the outer end of its half of the screen, or else to the other half.
- **The end.** `end()` hides the windows and deletes them from Python (#131). Deleting the editor does
  the same.
- **A screen that goes away** sends the samples to the primary one, with the same shares.
"""
from typing import NamedTuple

import shiboken6
from PySide6.QtCore import QEvent, QObject, QPoint, QRect, QRectF, QSize, Qt, Signal
from PySide6.QtGui import QFontInfo, QFontMetrics, QGuiApplication, QPainter, QPen
from PySide6.QtWidgets import QHBoxLayout, QLabel, QVBoxLayout, QWidget

from whispernib.i18n import translate
from whispernib.ui.joined_shape import rounded_path, rounded_region
from whispernib.ui.label_place import (
    DEFAULT_PLACE, MIN_PERCENT, Place, box_above, place_near, spot, stepped,
)
from whispernib.ui.label_sample import Sample, SampleLabel
from whispernib.ui.label_scale import SIZE_DEFAULT, SIZE_MAX, SIZE_MIN
from whispernib.ui.label_style import LabelStyle
from whispernib.ui.rec_indicator import _delete_later
from whispernib.ui.tokens import (
    ABSOLUTE_RADIUS_PX, BORDER_SEGMENT, EDITOR_GAP_EM, EDITOR_PADDING_EM, KEY_LONG_STEP_PX, KEY_STEP_PX,
    PAGE_BACKGROUND, SNAP_PX, px, scaled,
)
from whispernib.ui.widgets.buttons import Button, Buttons
from whispernib.ui.widgets.colour import qcolor
from whispernib.ui.widgets.slider import LabeledSlider

MIDDLE = Place(.5, .5)
STEPS = {Qt.Key_Left: (-1, 0), Qt.Key_Right: (1, 0), Qt.Key_Up: (0, -1), Qt.Key_Down: (0, 1)}
BUTTON_KEYS = (Qt.Key_Return, Qt.Key_Enter, Qt.Key_Space, Qt.Key_Tab, Qt.Key_Backtab)


class Start(NamedTuple):
    """What the view opens with."""
    place: Place
    percent: int            # of the preview box
    style: LabelStyle
    opacity: int            # of the label's background, percent
    screen: object          # QScreen
    size: int = SIZE_DEFAULT    # of the label, percent (#487)


class Trimmed(QWidget):
    """`child` in a row `height` px high, centred: what it has above and below its middle is cut off.
    For the slider, a third of whose height is empty padding."""

    def __init__(self, child, height):
        super().__init__(None)
        self.child = child
        child.setParent(self)
        self.setFixedHeight(height)
        self.setFocusProxy(child)

    def sizeHint(self):     # noqa: N802
        return QSize(self.child.sizeHint().width(), self.height())

    def resizeEvent(self, event):       # noqa: N802
        super().resizeEvent(event)
        tall = self.child.sizeHint().height()
        self.child.setGeometry(0, (self.height() - tall) // 2, self.width(), tall)


class Toolbar(Sample, QWidget):
    """The sentence that says what to do, the slider of the size, the three buttons."""
    keyPressed = Signal(int, object, bool)
    closed = Signal()
    letGo = Signal()            # the pointer has let go of the slider

    def __init__(self, masked, size=SIZE_DEFAULT):
        """masked: X11 without a compositor, as the label decides it."""
        super().__init__(None)
        self.masked = masked
        self._take_part()
        self.setAttribute(Qt.WA_TranslucentBackground, not masked)
        em = self.em()
        column = QVBoxLayout(self)
        column.setContentsMargins(*[px(EDITOR_PADDING_EM, em)] * 4)
        column.setSpacing(px(EDITOR_PADDING_EM, em))
        self.sentence = QLabel(translate(
            'label_editor', 'Drag the label to where you want it. Drag the left or right side of the '
                            'preview box to change its width.'))
        self.sentence.setAlignment(Qt.AlignCenter)
        self.sentence.setWordWrap(True)
        column.addWidget(self.sentence, 0, Qt.AlignHCenter)
        self.holding = False        # the slider is held by the pointer
        # in one row with the buttons: a row of its own left no free place on a small screen
        controls = QHBoxLayout()
        controls.setSpacing(px(EDITOR_PADDING_EM, em))
        self.size_label = QLabel(translate('label_editor', 'Size'))
        self.size_slider = LabeledSlider(SIZE_MIN, SIZE_MAX, 1, size, '%')
        self.size_slider.slider.installEventFilter(self)
        self.size_slider.slider.setAccessibleName(self.size_label.text())
        row = Buttons()
        self.reset = row.add_button(Button(translate('label_editor', 'Restore default')))
        self.cancel = row.add_button(Button(translate('label_editor', 'Cancel')))
        self.done = row.add_button(Button(translate('label_editor', 'Done'), 'primary'))
        for button in row.buttons:
            # Only Tab brings the focus to a button: after a click Enter still means 「完成」
            button.setFocusPolicy(Qt.TabFocus)
            button.installEventFilter(self)
        controls.addWidget(self.size_label, 0, Qt.AlignVCenter)
        controls.addWidget(Trimmed(self.size_slider, row.sizeHint().height()), 0, Qt.AlignVCenter)
        controls.addSpacing(px(EDITOR_PADDING_EM, em))
        controls.addWidget(row, 0, Qt.AlignVCenter)
        controls.setAlignment(Qt.AlignHCenter)
        column.addLayout(controls)
        self.setFocus()         # else the first button has the focus as soon as this window is active

    def em(self):
        return max(1, QFontInfo(self.font()).pixelSize())

    def eventFilter(self, watched, event):      # noqa: N802
        """An arrow on a button would go to the next button; here it moves the label."""
        if watched is self.size_slider.slider:      # its keys are its own
            if event.type() == QEvent.MouseButtonPress:
                self.holding = True
            elif event.type() == QEvent.MouseButtonRelease and self.holding:
                self.holding = False
                self.letGo.emit()
            return False
        if event.type() == QEvent.KeyPress and event.key() not in BUTTON_KEYS:
            self.keyPressEvent(event)
            return True
        return False

    def take_keyboard(self, backwards):
        """Tab from a sample: the focus to the slider, Shift+Tab: to the last button."""
        self.activateWindow()
        target = self.done if backwards else self.size_slider.slider
        target.setFocus(Qt.BacktabFocusReason if backwards else Qt.TabFocusReason)

    def fitted(self, width):
        """The size of the toolbar where it may be `width` px wide: the sentence on one line if it
        fits."""
        self.sentence.ensurePolished()      # the style sheet sets its font, else only when it is shown
        around = 2 * px(EDITOR_PADDING_EM, self.em())
        line = QFontMetrics(self.sentence.font()).horizontalAdvance(self.sentence.text()) + 2
        self.sentence.setFixedWidth(max(1, min(line, width - around)))
        self.sentence.setFixedHeight(self.sentence.heightForWidth(self.sentence.width()))
        self.layout().activate()            # now, or the old least width keeps the window as wide as it was
        return self.layout().sizeHint()

    def _radius(self):
        return scaled(ABSOLUTE_RADIUS_PX, self.em())

    def resizeEvent(self, event):       # noqa: N802
        super().resizeEvent(event)
        if self.masked:
            self.setMask(rounded_region(self.rect(), self._radius()))

    def paintEvent(self, event):        # noqa: N802
        painter = QPainter(self)
        painter.setRenderHint(QPainter.Antialiasing)
        painter.setPen(QPen(qcolor(BORDER_SEGMENT), 1))
        painter.setBrush(qcolor(PAGE_BACKGROUND))
        painter.drawPath(rounded_path(QRectF(self.rect()).adjusted(.5, .5, -.5, -.5), self._radius()))
        painter.end()


def _put_away(windows):
    """Hide the windows and let Qt delete them; the list is empty afterwards."""
    gone, windows[:] = list(windows), []
    for window in gone:
        if shiboken6.isValid(window):
            window.hide()           # which stops its timers
            _delete_later(window)


class LabelEditor(QObject):
    done = Signal(object, int, int)     # what the user kept: a label_place.Place, the percent, the size
    ended = Signal()                    # always, once for each open(), when the windows are gone

    def __init__(self):
        super().__init__(None)
        self._place, self._percent = DEFAULT_PLACE, 100
        self._size = SIZE_DEFAULT
        self._screen = None
        self._label = self._toolbar = None
        self._grab = None               # from the label's corner to where the pointer took hold of it
        self._lower = True              # the half of the screen the toolbar is in
        self._windows = windows = []    # what is open
        self.destroyed.connect(lambda *_: _put_away(windows))       # (not self: it would live for ever)

    def place(self):
        return self._place

    def percent(self):
        return self._percent

    def size(self):
        return self._size

    def is_open(self):
        return bool(self._windows)

    def windows(self):
        """The label, the box and the toolbar; none when the view is not open."""
        return list(self._windows)

    def sample(self):
        """The sample label, None when the view is not open."""
        return self._label

    # -- opening and ending ----------------------------------------------------------------------

    def open(self, start):
        """Show the view with what `start` (a Start) says, and give the label the keyboard."""
        if self.is_open():
            return
        self._place, self._percent = Place(*start.place), start.percent
        self._size = start.size
        label = self._label = SampleLabel(self._place, self._percent, start.style, start.opacity,
                                          start.screen, self._size)
        box, bar = label.transcript_box(), Toolbar(label.masked, self._size)
        self._toolbar = bar
        self._windows[:] = [label, box, bar]
        label.pressed.connect(self._take_hold)
        label.dragged.connect(self._drag)
        label.released.connect(self._let_go)
        box.edgeDragged.connect(self._drag_edge)
        for window in self._windows:
            window.keyPressed.connect(self._key)
            window.closed.connect(self._cancel)
        bar.reset.clicked.connect(self._restore_default)
        bar.cancel.clicked.connect(self._cancel)
        bar.done.clicked.connect(self._keep)
        bar.size_slider.valueChanged.connect(self._set_size)
        bar.letGo.connect(self._size_let_go)
        QGuiApplication.instance().screenRemoved.connect(self._screen_removed)
        self._watch(start.screen)
        label.record()
        self._arrange(anew=True)
        bar.show()
        label.raise_()
        label.activateWindow()
        label.setFocus()

    def end(self, keep):
        """Close the view; `keep`: say `done` with what there is now. Nothing when it is not open."""
        if not self.is_open():
            return
        QGuiApplication.instance().screenRemoved.disconnect(self._screen_removed)
        self._watch(None)
        self._label = self._toolbar = self._grab = None
        _put_away(self._windows)
        if keep:
            self.done.emit(self._place, self._percent, self._size)
        self.ended.emit()

    def _keep(self, *_):
        self.end(True)

    def _cancel(self, *_):
        self.end(False)

    # -- the label and the box ---------------------------------------------------------------------

    def _take_hold(self, pointer):
        self._grab = pointer - self._label.asked().topLeft()

    def _let_go(self):
        self._grab = None

    def _drag(self, pointer, modifiers):
        if self._grab is None or not self._on_a_screen():
            return
        # no screen there: between two scaled ones under XWayland Qt's screens have a hole
        screen = QGuiApplication.screenAt(pointer) or self._screen
        if screen != self._screen:
            self._go_to(screen)
        area, margin, size, corner = self._label.room()
        self._move_to(place_near(area, margin, pointer - self._grab - corner, size,
                                 0 if modifiers & Qt.AltModifier else SNAP_PX))

    def _move_to(self, place):
        self._place = place
        self._label.put(place)
        self._arrange()

    def _drag_edge(self, side, x):
        if self.is_open() and self._on_a_screen():
            self._set_percent(self._label.percent_at(side, x))

    def _set_percent(self, percent):
        self._percent = min(100, max(MIN_PERCENT, percent))
        self._label.set_percent(self._percent)
        self._arrange()

    def _set_size(self, size):
        if not self.is_open() or not self._on_a_screen():
            return
        self._size = min(SIZE_MAX, max(SIZE_MIN, size))
        self._label.set_size(self._size)
        if self._toolbar.holding:       # it stays under the pointer, over the samples if need be
            self._toolbar.raise_()
        else:
            self._arrange()

    def _size_let_go(self):
        if self.is_open() and self._on_a_screen():
            self._arrange()

    def _restore_default(self, *_):
        self._move_to(DEFAULT_PLACE)
        self._set_percent(100)
        self._toolbar.size_slider.setValue(SIZE_DEFAULT)     # (which calls _set_size)

    def _key(self, key, modifiers, repeated):
        if not self.is_open() or not self._on_a_screen():
            return
        if key in (Qt.Key_Tab, Qt.Key_Backtab):
            self._toolbar.take_keyboard(key == Qt.Key_Backtab)
        elif key in (Qt.Key_Return, Qt.Key_Enter, Qt.Key_Escape):
            if not repeated:        # else the Enter that opened the view would end it while it is held
                self.end(key != Qt.Key_Escape)
        elif key in STEPS:
            right, down = STEPS[key]
            if modifiers & Qt.ControlModifier:
                if right:
                    self._set_percent(self._percent + right)
                return
            step = KEY_LONG_STEP_PX if modifiers & Qt.ShiftModifier else KEY_STEP_PX
            area, margin, size, _corner = self._label.room()
            self._move_to(stepped(area, margin, self._place, size, right * step, down * step))

    # -- the toolbar -----------------------------------------------------------------------------

    def _arrange(self, anew=False):
        """Keep the toolbar off the samples; `anew`: choose its place whatever it had."""
        area, bar = self._label.sample_screen.availableGeometry(), self._toolbar
        if not anew and self._free(bar.asked()):
            return
        if anew:
            self._lower = not box_above(self._place)        # away from the label
        margin = px(EDITOR_PADDING_EM, bar.em())
        size = bar.fitted(area.width() - 2 * margin)
        half = area.height() // 2
        spots = []
        for lower in (self._lower, not self._lower):
            top = area.top() + (area.height() - half if lower else 0)
            spots.append((lower, spot(QRect(area.left(), top, area.width(), half), 0, MIDDLE, size)))
            spots.append((lower, spot(area, margin, Place(.5, lower), size)))
        lower, corner = next(((lower, at) for lower, at in spots if self._free(QRect(at, size))),
                             min(spots, key=lambda s: self._covered(QRect(s[1], size))))
        self._lower = lower
        bar.setGeometry(QRect(corner, size))

    def _free(self, rect):
        gap = px(EDITOR_GAP_EM, self._toolbar.em())
        return not self._covered(rect.adjusted(-gap, -gap, gap, gap))

    def _covered(self, rect):
        """How many px of the samples `rect` covers."""
        parts = [rect & sample.asked() for sample in self._windows[:2]]
        return sum(part.width() * part.height() for part in parts if not part.isEmpty())

    # -- screens ---------------------------------------------------------------------------------

    def _watch(self, screen):
        """Follow the changes of `screen` (None: of none)."""
        old, self._screen = self._screen, screen
        if old is not None and shiboken6.isValid(old):
            old.geometryChanged.disconnect(self._screen_changed)
            old.availableGeometryChanged.disconnect(self._screen_changed)
        if screen is not None:
            screen.geometryChanged.connect(self._screen_changed)
            screen.availableGeometryChanged.connect(self._screen_changed)

    def _go_to(self, screen):
        """The samples to `screen`, with the size that screen asks for: the pointer keeps its hold on
        the same spot of the label."""
        before = self._label.scale()
        self._watch(screen)
        self._label.show_on(screen)
        if self._grab is not None:
            self._grab = QPoint(self._grab * (self._label.scale() / before))
        self._arrange(anew=True)

    def _screen_changed(self, *_):
        if self.is_open():
            self._label.show_on(self._screen)
            self._arrange(anew=True)

    def _on_a_screen(self):
        """Whether the view is open on a screen that exists; a dead one is left first."""
        if not shiboken6.isValid(self._screen):
            self._screen_removed(self._screen)
        return self.is_open()

    def _screen_removed(self, screen):
        if screen != self._screen:
            return
        primary = QGuiApplication.primaryScreen()
        if primary is None or primary == screen:        # no screen is left: nothing can be shown
            self.end(True)
        else:
            self._go_to(primary)
