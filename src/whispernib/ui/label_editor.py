# Copyright 2026 Iblis Lin <iblis@apache.org>
# SPDX-License-Identifier: Apache-2.0
"""
The view in which a user puts the status label anywhere on the screen (#254) and sets its size (#487),
its opacity and the width of the preview box (#506): the two samples of ui/label_sample.py on the real
screen, and a small card with three sliders and three buttons.

`LabelEditor` decides everything; its three windows only report. It has no window of its own and saves
nothing: `open(Start)` shows the view, `done(place, percent, size, opacity)` says what the user kept,
`ended` that the view is gone.

- **The sliders.** The samples change while one is dragged; the card does not move away under the pointer
  until the button is let go. Range, step, unit, name and default are the settings' own (`definition`).
  「恢復預設」 puts all four values back to their defaults.
- **Dragging the label.** The place is computed from the pointer and the point where it took hold of the
  label, on the screen the pointer is on, and the label is then placed from that share like any
  recording. Near a side or the middle it goes there (SNAP_PX), not while Alt is held.
- **Keys.** The three windows hand their keys to one function: arrows 1 px, with Shift 10 px, Ctrl with
  left and right 1 % of the width, Enter keeps, Esc does not. The card hands on no arrow without Ctrl:
  the label moves only while a sample has the focus. On a button that has the focus, Enter and Space
  press it. Tab goes from the label or the box into the card; on a slider the arrows change its value.
- **The card** stays where it is until the label or the box comes near (EDITOR_GAP_EM). Then it goes to
  the first free one of `corners`. Where the screen is too small it gives up the gap, then its sentence
  and a part of its width; where even that has no room, it lies over the samples and covers as little of them as it can.
- **The end.** `end()` hides the windows and deletes them from Python (#131). Deleting the editor does
  the same.
- **A screen that goes away** sends the samples to the primary one, with the same shares.
"""
from typing import NamedTuple

import shiboken6
from PySide6.QtCore import QEvent, QObject, QPoint, QRect, QRectF, QSignalBlocker, QSize, Qt, Signal
from PySide6.QtGui import QFontInfo, QGuiApplication, QPainter, QPen
from PySide6.QtWidgets import QGridLayout, QLabel, QVBoxLayout, QWidget

from whispernib import config_models
from whispernib.i18n import translate
from whispernib.ui.joined_shape import rounded_path, rounded_region
from whispernib.ui.label_place import (
    DEFAULT_PLACE, MIN_PERCENT, Place, box_above, place_near, spot, stepped,
)
from whispernib.ui.label_sample import Sample, SampleLabel
from whispernib.ui.label_scale import SIZE_DEFAULT
from whispernib.ui.label_style import LabelStyle
from whispernib.ui.rec_indicator import _delete_later
from whispernib.ui.setting_actions import BOX_WIDTH_PATH, OPACITY_PATH, SIZE_PATH
from whispernib.ui.tokens import (
    ABSOLUTE_RADIUS_PX, BORDER_SEGMENT, EDITOR_BRIEF_WIDTH_EM, EDITOR_CARD_WIDTH_EM, EDITOR_GAP_EM,
    EDITOR_PADDING_EM, EDITOR_ROW_EM, KEY_LONG_STEP_PX, KEY_STEP_PX, PAGE_BACKGROUND, SNAP_PX, px, scaled,
)
from whispernib.ui.widgets.buttons import Button, Buttons
from whispernib.ui.widgets.colour import qcolor
from whispernib.ui.widgets.slider import LabeledSlider

MIDDLE = Place(.5, .5)
STEPS = {Qt.Key_Left: (-1, 0), Qt.Key_Right: (1, 0), Qt.Key_Up: (0, -1), Qt.Key_Down: (0, 1)}
BUTTON_KEYS = (Qt.Key_Return, Qt.Key_Enter, Qt.Key_Space, Qt.Key_Tab, Qt.Key_Backtab)
# How well the card stands, the best first: whole and clear of the samples, whole and close to them,
# without its sentence and clear, without it and close, over them
CLEAR, CLOSE, BRIEF_CLEAR, BRIEF_CLOSE, OVER = range(5)


def definition(path):
    """What the settings say about the setting at `path`: its title, `min`, `max`, `step`, ..."""
    node = config_models.ui_schema()
    for key in path.split('.'):
        node = node[key]
    return node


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

    def minimumSizeHint(self):      # noqa: N802
        return QSize(self.child.minimumSizeHint().width(), self.height())

    def resizeEvent(self, event):       # noqa: N802
        super().resizeEvent(event)
        tall = self.child.sizeHint().height()
        self.child.setGeometry(0, (self.height() - tall) // 2, self.width(), tall)


class Card(Sample, QWidget):
    """The sentence that says what to do, the three sliders one under the other, the three buttons."""
    keyPressed = Signal(int, object, bool)
    closed = Signal()
    letGo = Signal()            # the pointer has let go of a slider

    def __init__(self, masked, size, opacity, percent):
        """masked: X11 without a compositor, as the label decides it."""
        super().__init__(None)
        self.masked = masked
        self._take_part()
        self.setAttribute(Qt.WA_TranslucentBackground, not masked)
        self.holding = False        # a slider is held by the pointer
        self.brief = False          # it stands without its sentence
        em = self.em()
        column = QVBoxLayout(self)
        column.setContentsMargins(*[px(EDITOR_PADDING_EM, em)] * 4)
        column.setSpacing(px(EDITOR_PADDING_EM, em))
        self.sentence = QLabel(translate(
            'label_editor', 'Drag the label to where you want it. Drag the left or right side of the '
                            'preview box to change its width.'))
        self.sentence.setAlignment(Qt.AlignCenter)
        self.sentence.setWordWrap(True)
        column.addWidget(self.sentence)
        self._names = {}            # of the sliders, as the form has them
        self._rows = QGridLayout()
        self._rows.setHorizontalSpacing(px(EDITOR_PADDING_EM, em))
        self._rows.setVerticalSpacing(0)
        self._rows.setColumnStretch(1, 1)
        self.size_slider = self._slider(SIZE_PATH, size)
        self.opacity_slider = self._slider(OPACITY_PATH, opacity)
        self.width_slider = self._slider(BOX_WIDTH_PATH, percent)
        self._name_sliders()
        for labeled in self.sliders():      # (all three are there: the filter asks for them)
            labeled.slider.installEventFilter(self)
        column.addLayout(self._rows)
        row = self._buttons = Buttons()
        self.reset = row.add_button(Button(translate('label_editor', 'Restore default')))
        self.cancel = row.add_button(Button(translate('label_editor', 'Cancel')))
        self.done = row.add_button(Button(translate('label_editor', 'Done'), 'primary'))
        for button in row.buttons:
            # Only Tab brings the focus to a button: after a click Enter still means 「完成」
            button.setFocusPolicy(Qt.TabFocus)
            button.installEventFilter(self)
        column.addWidget(row, 0, Qt.AlignHCenter)
        self.setFocus()         # else the first slider has the focus as soon as this window is active

    def _slider(self, path, value):
        """A row for the setting at `path`, with the name, range, step and unit that it has in the form."""
        setting = definition(path)
        name = translate(f'config:{path}', setting['title'])
        labeled = LabeledSlider(setting['min'], setting['max'], setting['step'], value, setting['suffix'])
        labeled.slider.valueChanged.connect(self._name_sliders)
        self._names[labeled] = name
        row = self._rows.rowCount()
        self._rows.addWidget(QLabel(name), row, 0, Qt.AlignVCenter)
        self._rows.addWidget(Trimmed(labeled, px(EDITOR_ROW_EM, self.em())), row, 1)
        return labeled

    def _name_sliders(self, *_):
        """What a screen reader says for each: its name with its value (it asks this slider for no value)."""
        for labeled, name in self._names.items():
            said = f'{name} {labeled.text()}'
            if labeled.slider.accessibleName() != said:
                labeled.slider.setAccessibleName(said)

    def sliders(self):
        return self.size_slider, self.opacity_slider, self.width_slider

    def em(self):
        return max(1, QFontInfo(self.font()).pixelSize())

    def eventFilter(self, watched, event):      # noqa: N802
        """An arrow on a button would go to the next button; here it does nothing."""
        if any(watched is labeled.slider for labeled in self.sliders()):    # its keys are its own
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

    def keyPressEvent(self, event):     # noqa: N802
        if event.key() in STEPS and not event.modifiers() & Qt.ControlModifier:
            return              # the label moves only while a sample has the focus (#506)
        super().keyPressEvent(event)

    def take_keyboard(self, backwards):
        """Tab from a sample: the focus to the first slider, Shift+Tab: to the last button."""
        self.activateWindow()
        target = self.done if backwards else self.size_slider.slider
        target.setFocus(Qt.BacktabFocusReason if backwards else Qt.TabFocusReason)

    def show_value(self, labeled, value):
        """Let one of the sliders show `value`, which came another way."""
        with QSignalBlocker(labeled):
            labeled.setValue(value)

    def sizes(self, width):
        """(whole, without the sentence): the sizes of the card where it may be `width` px wide."""
        self.sentence.ensurePolished()      # the style sheet sets its font, else only when it is shown
        around, gap = 2 * px(EDITOR_PADDING_EM, self.em()), self.layout().spacing()
        rows, buttons = self._rows.minimumSize(), self._buttons.sizeHint()
        rest = rows.height() + gap + buttons.height() + around
        whole, brief = (max(rows.width() + around, buttons.width() + around, min(px(wide, self.em()), width))
                        for wide in (EDITOR_CARD_WIDTH_EM, EDITOR_BRIEF_WIDTH_EM))
        high = self.sentence.heightForWidth(whole - around)
        return QSize(whole, rest + gap + high), QSize(brief, rest)

    def stand(self, rect, brief):
        """Go to `rect`, one of sizes() somewhere; `brief`: without the sentence."""
        self.brief = brief
        self.sentence.setVisible(not brief)
        self.sentence.setFixedHeight(self.sentence.heightForWidth(rect.width() - 2 * px(
            EDITOR_PADDING_EM, self.em())))
        self.layout().activate()            # now, or the old least height keeps the window as high as it was
        self.setGeometry(rect)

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


def corners(area, size, gap, lower, taken):
    """[(lower, top left corner)]: where something of `size` can stand in `area` (QRect), the best first.
    In the middle of the half that `lower` names, at the outer end of it, then so in the other half; then
    at the sides; then right beside what is `taken` (QRects), `gap` px from it."""
    half = area.height() // 2
    halves = {low: QRect(area.left(), area.top() + (area.height() - half if low else 0), area.width(), half)
              for low in (False, True)}

    def inside(x, y):
        return QPoint(max(min(x, area.left() + area.width() - size.width()), area.left()),
                      max(min(y, area.top() + area.height() - size.height()), area.top()))

    rows = [(low, y) for low in (lower, not lower)
            for y in (spot(halves[low], 0, MIDDLE, size).y(), spot(area, 0, Place(.5, low), size).y())]
    rows.append((lower, spot(area, 0, MIDDLE, size).y()))
    columns = [spot(area, 0, Place(x, .5), size).x() for x in (.5, 0, 1)]
    found = [(low, inside(columns[0], y)) for low, y in rows[:4]]
    found += [(low, inside(x, y)) for x in columns for low, y in rows]
    beside = [at for rect in taken for at in (rect.right() + 1 + gap, rect.left() - gap - size.width())]
    under = [at for rect in taken for at in (rect.bottom() + 1 + gap, rect.top() - gap - size.height())]
    middle = area.center().y()
    for x in columns + beside:
        for y in under + [y for _low, y in rows]:
            at = inside(x, y)
            found.append((at.y() + size.height() // 2 > middle, at))
    return found


def _put_away(windows):
    """Hide the windows and let Qt delete them; the list is empty afterwards."""
    gone, windows[:] = list(windows), []
    for window in gone:
        if shiboken6.isValid(window):
            window.hide()           # which stops its timers
            _delete_later(window)


class LabelEditor(QObject):
    done = Signal(object, int, int, int)    # what the user kept: a label_place.Place, percent, size, opacity
    ended = Signal()                    # always, once for each open(), when the windows are gone

    def __init__(self):
        super().__init__(None)
        self._place, self._percent = DEFAULT_PLACE, 100
        self._size, self._opacity = SIZE_DEFAULT, 100
        self._screen = None
        self._label = self._card = None
        self._grab = None               # from the label's corner to where the pointer took hold of it
        self._lower = True              # the half of the screen the card is in
        self._windows = windows = []    # what is open
        self.destroyed.connect(lambda *_: _put_away(windows))       # (not self: it would live for ever)

    def place(self):
        return self._place

    def percent(self):
        return self._percent

    def size(self):
        return self._size

    def opacity(self):
        return self._opacity

    def is_open(self):
        return bool(self._windows)

    def windows(self):
        """The label, the box and the card; none when the view is not open."""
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
        self._size, self._opacity = start.size, start.opacity
        label = self._label = SampleLabel(self._place, self._percent, start.style, start.opacity,
                                          start.screen, self._size)
        box, card = label.transcript_box(), Card(label.masked, self._size, self._opacity, self._percent)
        self._card = card
        self._windows[:] = [label, box, card]
        label.pressed.connect(self._take_hold)
        label.dragged.connect(self._drag)
        label.released.connect(self._let_go)
        box.edgeDragged.connect(self._drag_edge)
        for window in self._windows:
            window.keyPressed.connect(self._key)
            window.closed.connect(self._cancel)
        card.reset.clicked.connect(self._restore_default)
        card.cancel.clicked.connect(self._cancel)
        card.done.clicked.connect(self._keep)
        card.size_slider.valueChanged.connect(self._set_size)
        card.opacity_slider.valueChanged.connect(self._set_opacity)
        card.width_slider.valueChanged.connect(self._slide_width)
        card.letGo.connect(self._slider_let_go)
        QGuiApplication.instance().screenRemoved.connect(self._screen_removed)
        self._watch(start.screen)
        label.record()
        self._arrange(anew=True)
        card.show()
        label.raise_()
        self._keep_in_reach()
        label.activateWindow()
        label.setFocus()

    def end(self, keep):
        """Close the view; `keep`: say `done` with what there is now. Nothing when it is not open."""
        if not self.is_open():
            return
        QGuiApplication.instance().screenRemoved.disconnect(self._screen_removed)
        self._watch(None)
        self._label = self._card = self._grab = None
        _put_away(self._windows)
        if keep:
            self.done.emit(self._place, self._percent, self._size, self._opacity)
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
        self._card.show_value(self._card.width_slider, self._percent)
        self._label.set_percent(self._percent)
        self._arrange()

    # -- the sliders -----------------------------------------------------------------------------

    def _slide_width(self, percent):
        if self.is_open() and self._on_a_screen():
            self._set_percent(percent)

    def _set_size(self, size):
        if self.is_open() and self._on_a_screen():
            self._size = size
            self._label.set_size(size)
            self._arrange()

    def _set_opacity(self, opacity):
        if self.is_open():          # nothing changes its size or its place
            self._opacity = opacity
            self._label.set_opacity(opacity)

    def _slider_let_go(self):
        if self.is_open() and self._on_a_screen():
            self._arrange()

    def _restore_default(self, *_):
        self._move_to(DEFAULT_PLACE)
        for path, slider in zip((SIZE_PATH, OPACITY_PATH, BOX_WIDTH_PATH), self._card.sliders()):
            slider.setValue(definition(path)['value'])      # (which sets the value here)

    def _key(self, key, modifiers, repeated):
        if not self.is_open() or not self._on_a_screen():
            return
        if key in (Qt.Key_Tab, Qt.Key_Backtab):
            self._card.take_keyboard(key == Qt.Key_Backtab)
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

    # -- the card --------------------------------------------------------------------------------

    def _arrange(self, anew=False):
        """Keep the card off the samples; `anew`: choose its place whatever it had."""
        card = self._card
        if card.holding and not anew:       # it stays under the pointer, over the samples if need be
            self._keep_in_reach()
            return
        now = self._standing(card.asked(), card.brief)
        if not anew and now[0] == CLEAR:
            return
        if anew:
            self._lower = not box_above(self._place)        # away from the label
        standing, lower, rect, brief = self._best()
        if anew or standing < now:
            self._lower = lower
            card.stand(rect, brief)
        self._keep_in_reach()

    def _keep_in_reach(self):
        """Where the card has to lie over a sample, it lies above it: it can always be used."""
        if self._covered(self._card.asked()):
            self._card.raise_()

    def _best(self):
        """(how it stands, lower, rect, brief) of the best place there is for the card."""
        area, card = self._label.sample_screen.availableGeometry(), self._card
        margin, gap = px(EDITOR_PADDING_EM, card.em()), px(EDITOR_GAP_EM, card.em())
        taken = [sample.asked() for sample in self._windows[:2]]
        inner = area.adjusted(margin, margin, -margin, -margin)
        found = []
        for brief, size in zip((False, True), card.sizes(inner.width())):
            for room, space, wanted in ((inner, gap, BRIEF_CLEAR if brief else CLEAR),
                                        (area, 0, BRIEF_CLOSE if brief else CLOSE)):
                if wanted != BRIEF_CLOSE and not room.contains(QRect(room.topLeft(), size)):
                    continue            # (the smallest is tried on every screen: there is one answer at least)
                for lower, corner in corners(room, size, space, self._lower, taken):
                    rect = QRect(corner, size)
                    standing = self._standing(rect, brief)
                    if standing[0] <= wanted:
                        return standing, lower, rect, brief
                    found.append((standing, lower, rect, brief))
        return min(found, key=lambda one: one[0])

    def _standing(self, rect, brief):
        """How the card stands at `rect` (CLEAR ... OVER), and how many px of the samples it covers. Less
        is better."""
        covered = self._covered(rect)
        if covered:
            return OVER, covered
        gap = px(EDITOR_GAP_EM, self._card.em())
        clear = not self._covered(rect.adjusted(-gap, -gap, gap, gap))
        return {(False, True): CLEAR, (False, False): CLOSE, (True, True): BRIEF_CLEAR,
                (True, False): BRIEF_CLOSE}[brief, clear], 0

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
