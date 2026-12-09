# Copyright 2026 Iblis Lin <iblis@apache.org>
# SPDX-License-Identifier: Apache-2.0
#
# Values derived from Fomantic-UI 2.9.4 slider.variables, slider.css and the slider module's
# default settings (MIT); see LICENSES/.
"""
`.ui.slider`: a horizontal single-thumb slider, plus `LabeledSlider`, the slider with the live
value read-out (「80%」) the settings window shows beside it.

Looks follow slider.css, every length in rem of the application's base font (see tokens.py).
Behaviour follows the Fomantic slider module, not a native QSlider:

* ArrowRight / ArrowUp step up, ArrowLeft / ArrowDown step down, PageUp and PageDown move
  `SLIDER_PAGE_STEPS` steps; the module defines no Home or End.
* A mouse press does not move the value; the value follows the pointer while the button is held
  (rounded to a step, a pointer beyond the track gives the minimum or maximum) and is set once
  more on release, so a click on the track jumps there. The press does not focus the slider (the
  module's mousedown calls preventDefault); Tab does.
* The module listens on the whole document: with the pointer over the slider and no focus, the
  first movement key focuses it and steps once. One deviation: not while a text box, spin box,
  drop-down or list has the focus, because the same arrow keys belong to it there.
* A disabled slider does nothing and paints at the disabled opacity as one group.

Not ported: vertical, reversed, range, inverted, coloured and sized sliders, labels and ticks,
`smooth`, tooltips on the thumb. Qt cannot paint outside the widget, so the root's side padding
is the thumb's radius (the thumb overhangs the track's ends in the browser), and the root's 1em
vertical padding, a CSS layout margin, is left to the form.

Self-contained: PySide6 and the standard library only.
"""
import math
from typing import NamedTuple

from PySide6.QtCore import QEvent, QPointF, QRectF, QSize, Qt, QVariantAnimation, Signal
from PySide6.QtGui import QColor, QImage, QLinearGradient, QPainter, QPainterPath
from PySide6.QtWidgets import (
    QAbstractItemView, QAbstractSpinBox, QApplication, QComboBox, QHBoxLayout, QLabel, QSizePolicy,
    QWidget,
)

from . import motion, tokens
from .form import qcolor

SHADOW_PX = 2          # room below the thumb for its `0 1px 2px` drop shadow


def lu_floor(v):
    """A length as Chromium's LayoutUnit stores it: a multiple of 1/64 px, rounded down."""
    return math.floor(v * 64 + 1e-9) / 64


class SliderGeometry(NamedTuple):
    inner: QRectF       # the line the thumb's centre travels along (and the track's extent)
    track: QRectF
    fill: QRectF
    thumb: QRectF


def thumb_size(base_px):
    return tokens.SLIDER_THUMB_REM * base_px


def slider_height(base_px):
    """The widget's height: the thumb plus room for its shadow."""
    return math.ceil(thumb_size(base_px)) + SHADOW_PX


def layout(width, height, minimum, maximum, value, base_px):
    """Where slider.css puts the track, its fill and the thumb in a widget `width` x `height`."""
    size = thumb_size(base_px)
    inner = QRectF(size / 2, (height - SHADOW_PX - size) / 2, width - size, size)
    track = QRectF(inner.x(), inner.y() + lu_floor(tokens.SLIDER_TRACK_TOP_REM * base_px),
                   inner.width(), lu_floor(tokens.SLIDER_TRACK_HEIGHT_REM * base_px))
    percent = 100.0 * (value - minimum) / (maximum - minimum)
    fill = QRectF(track.x(), track.y(), lu_floor(inner.width() * percent / 100.0), track.height())
    centre = inner.x() + inner.width() * percent / 100.0
    thumb = QRectF(centre - size / 2, inner.y(), size, size)
    return SliderGeometry(inner, track, fill, thumb)


def value_from_position(x, track_left, track_length, minimum, maximum, step):
    """`determine.valueFromEvent`: a pointer beyond the track gives the end value, inside it the
    position rounded to the closest step (JS Math.round: halves go up)."""
    if x < track_left:
        return minimum
    if x > track_left + track_length:
        return maximum
    value = (x - track_left) / track_length * (maximum - minimum)
    diff = value if step == 0 else math.floor(value / step + 0.5) * step
    return diff + minimum


def key_steps(key):
    """`determine.keyMovement`: the steps (signed) a key makes, None for any other key."""
    k = Qt.Key
    if key in (k.Key_Down, k.Key_Left):
        return -1.0
    if key in (k.Key_Up, k.Key_Right):
        return 1.0
    if key == k.Key_PageDown:
        return -float(tokens.SLIDER_PAGE_STEPS)
    if key == k.Key_PageUp:
        return float(tokens.SLIDER_PAGE_STEPS)
    return None


def _owns_arrow_keys(widget):
    """Whether `widget` uses the arrow keys itself (a text box, spin box, drop-down or list)."""
    if widget is None:
        return False
    if isinstance(widget, (QAbstractSpinBox, QComboBox, QAbstractItemView)):
        return True
    return bool(widget.inputMethodQuery(Qt.InputMethodQuery.ImEnabled))


class Slider(QWidget):
    """A `.ui.slider` (horizontal, one thumb)."""

    valueChanged = Signal(float)

    def __init__(self, minimum=0, maximum=100, value=0, step=1, parent=None):
        super().__init__(parent)
        if maximum <= minimum:
            raise ValueError('maximum must exceed minimum')
        self.minimum, self.maximum, self.step = minimum, maximum, step
        self._value = float(min(max(value, minimum), maximum))
        self._dragging = False
        self._hover_thumb = False
        self.setMouseTracking(True)
        self.setAttribute(Qt.WidgetAttribute.WA_Hover, True)
        # A press does not focus it (the module's mousedown preventDefault), Tab does.
        self.setFocusPolicy(Qt.FocusPolicy.TabFocus)
        self.setSizePolicy(QSizePolicy.Preferred, QSizePolicy.Fixed)
        self._thumb_colour = qcolor(tokens.SLIDER_THUMB)
        self._fade = QVariantAnimation(self)
        self._fade.setDuration(tokens.SLIDER_THUMB_FADE_MS)
        self._fade.setEasingCurve(motion.cubic_bezier_curve(*tokens.EASE))   # CSS `ease`
        self._fade.valueChanged.connect(self._set_thumb_colour)

    # value ---------------------------------------------------------------------------------
    def value(self):
        v = self._value
        return int(v) if float(v).is_integer() else v

    def setValue(self, value):  # noqa: N802
        value = float(min(max(value, self.minimum), self.maximum))
        if value == self._value:
            return
        self._value = value
        self.update()
        self.valueChanged.emit(value)

    def _jump(self, steps):
        if self.step > 0:
            self.setValue(self._value + self.step * steps)

    # state ---------------------------------------------------------------------------------
    def _base_px(self):
        return max(1, self.fontInfo().pixelSize())

    def thumb_lit(self):
        """`.thumb:hover` or the slider's `:focus`, never on a disabled slider."""
        return self.isEnabled() and (self._hover_thumb or self.hasFocus())

    def thumb_colour(self):
        """The thumb's background being drawn (it fades between rest and lit over 0.3 s)."""
        return QColor(self._thumb_colour)

    def _restyle(self):
        target = qcolor(tokens.SLIDER_THUMB_HOVER if self.thumb_lit() else tokens.SLIDER_THUMB)
        self._fade.stop()
        if self.isVisible():
            self._fade.setStartValue(self._thumb_colour)
            self._fade.setEndValue(target)
            self._fade.start()
        else:
            self._set_thumb_colour(target)

    def _set_thumb_colour(self, colour):
        self._thumb_colour = QColor(colour)
        self.update()

    # geometry ------------------------------------------------------------------------------
    def geometry_parts(self):
        return layout(self.width(), self.height(), self.minimum, self.maximum, self._value,
                      self._base_px())

    def sizeHint(self):  # noqa: N802
        base = self._base_px()
        return QSize(tokens.px(tokens.SLIDER_WIDTH_EM, base), slider_height(base))

    def minimumSizeHint(self):  # noqa: N802
        base = self._base_px()
        return QSize(tokens.px(tokens.SLIDER_MIN_WIDTH_EM, base), slider_height(base))

    def thumb_rect(self):
        return self.geometry_parts().thumb

    def _over_thumb(self, pos):
        rect = self.thumb_rect()
        d = QPointF(pos) - rect.center()
        return math.hypot(d.x(), d.y()) <= rect.width() / 2

    def _value_at(self, x):
        g = self.geometry_parts()
        return value_from_position(x, g.inner.x(), g.inner.width(), self.minimum, self.maximum,
                                   self.step)

    # events --------------------------------------------------------------------------------
    def enterEvent(self, event):  # noqa: N802
        # A hidden slider can still be sent an enter (Qt keeps a stale under-mouse widget when
        # one is hidden or awaits deletion) and would then hold the application filter, with
        # no leave or hide ever coming to remove it.
        if self.isVisible():
            QApplication.instance().installEventFilter(self)     # the module's document keydown
        super().enterEvent(event)

    def _stop_listening(self):
        app = QApplication.instance()
        if app is not None:
            app.removeEventFilter(self)

    def leaveEvent(self, event):  # noqa: N802
        self._stop_listening()
        if self._hover_thumb:
            self._hover_thumb = False
            self._restyle()
        super().leaveEvent(event)

    def hideEvent(self, event):  # noqa: N802
        self._stop_listening()      # a hidden widget gets no leaveEvent
        super().hideEvent(event)

    def mouseMoveEvent(self, event):  # noqa: N802
        over = self.isEnabled() and self._over_thumb(event.position())
        if over != self._hover_thumb:
            self._hover_thumb = over
            self._restyle()
        if self._dragging and self.isEnabled():
            self.setValue(self._value_at(event.position().x()))
        super().mouseMoveEvent(event)

    def mousePressEvent(self, event):  # noqa: N802
        if event.button() == Qt.MouseButton.LeftButton:
            self._dragging = self.isEnabled()      # no value change, no focus
            event.accept()
            return
        super().mousePressEvent(event)

    def mouseReleaseEvent(self, event):  # noqa: N802
        if event.button() == Qt.MouseButton.LeftButton:
            if self._dragging and self.isEnabled():
                self.setValue(self._value_at(event.position().x()))
            self._dragging = False
            over = self.isEnabled() and self._over_thumb(event.position())
            if over != self._hover_thumb:
                self._hover_thumb = over
                self._restyle()
            event.accept()
            return
        super().mouseReleaseEvent(event)

    def focusInEvent(self, event):  # noqa: N802
        self._restyle()
        super().focusInEvent(event)

    def focusOutEvent(self, event):  # noqa: N802
        self._restyle()
        super().focusOutEvent(event)

    def changeEvent(self, event):  # noqa: N802
        if event.type() == QEvent.Type.EnabledChange:
            self._restyle()
        super().changeEvent(event)

    def keyPressEvent(self, event):  # noqa: N802
        steps = key_steps(event.key())
        if steps is None or not self.isEnabled():
            super().keyPressEvent(event)
            return
        self._jump(steps)
        event.accept()

    def eventFilter(self, obj, event):  # noqa: N802
        """`activateFocus`: over the slider, without focus, a movement key focuses it and takes
        its first step (unless the focused widget uses that key itself)."""
        if (event.type() == QEvent.Type.KeyPress and self.isVisible() and self.isEnabled()
                and not self.hasFocus() and self.underMouse() and key_steps(event.key()) is not None
                and not _owns_arrow_keys(QApplication.focusWidget())):
            self._jump(key_steps(event.key()))
            self.setFocus(Qt.FocusReason.OtherFocusReason)
            return True
        return False

    # painting ------------------------------------------------------------------------------
    def paintEvent(self, _event):  # noqa: N802
        if self.isEnabled():
            painter = QPainter(self)
            self._paint(painter)
            painter.end()
            return
        # `.ui.disabled.slider { opacity: 0.5 }` composites the whole slider as one group.
        dpr = self.devicePixelRatioF()
        layer = QImage(self.size() * dpr, QImage.Format.Format_ARGB32_Premultiplied)
        layer.setDevicePixelRatio(dpr)
        layer.fill(Qt.GlobalColor.transparent)
        group = QPainter(layer)
        self._paint(group)
        group.end()
        painter = QPainter(self)
        painter.setOpacity(tokens.DISABLED_OPACITY)
        painter.drawImage(0, 0, layer)
        painter.end()

    def fill_colour(self):
        return qcolor(tokens.SLIDER_FILL if self.isEnabled() else tokens.SLIDER_FILL_DISABLED)

    def _paint(self, painter):
        painter.setRenderHint(QPainter.RenderHint.Antialiasing, True)
        g = self.geometry_parts()
        radius = tokens.scaled(tokens.SLIDER_TRACK_RADIUS_PX, self._base_px())
        for rect, colour in ((g.track, qcolor(tokens.SLIDER_TRACK)), (g.fill, self.fill_colour())):
            if rect.width() <= 0:
                continue
            path = QPainterPath()
            path.addRoundedRect(rect, radius, radius)
            painter.fillPath(path, colour)
        self._paint_thumb(painter, g.thumb)

    def _paint_thumb(self, painter, rect):
        edge = qcolor(tokens.SLIDER_THUMB_EDGE)
        shadow = QPainterPath()                       # `0 1px 2px 0`: a soft edge one px lower
        shadow.addEllipse(rect.translated(0, 1).adjusted(-0.5, -0.5, 0.5, 0.5))
        soft = QColor(edge)
        soft.setAlphaF(edge.alphaF() * 0.6)
        painter.fillPath(shadow, soft)
        circle = QPainterPath()
        circle.addEllipse(rect)
        painter.fillPath(circle, self._thumb_colour)
        gradient = QLinearGradient(rect.topLeft(), rect.bottomLeft())
        gradient.setColorAt(0.0, QColor(0, 0, 0, 0))
        gradient.setColorAt(1.0, QColor(0, 0, 0, round(tokens.SLIDER_THUMB_SHADE * 255)))
        painter.fillPath(circle, gradient)
        inner = QPainterPath()
        inner.addEllipse(rect.adjusted(1, 1, -1, -1))          # the 1px inset ring
        painter.fillPath(circle.subtracted(inner), edge)


class LabeledSlider(QWidget):
    """A `Slider` with its value read in text right after it (「80%」): the form a setting that is
    judged by eye between hard bounds takes. The value is an int when the step is one.

    The read-out keeps the width of the largest value, so the slider never moves while it is
    dragged."""

    valueChanged = Signal(int)

    def __init__(self, minimum, maximum, step, value, suffix='', parent=None):
        super().__init__(parent)
        self.suffix = suffix
        self.slider = Slider(minimum, maximum, value, step)
        self.readout = QLabel()
        self.readout.setObjectName('slider_readout')
        self.readout.setAlignment(Qt.AlignRight | Qt.AlignVCenter)
        box = QHBoxLayout(self)
        box.setContentsMargins(0, 0, 0, 0)
        box.setSpacing(0)
        box.addWidget(self.slider, 1)
        box.addWidget(self.readout, 0)
        self.setFocusProxy(self.slider)
        self.setSizePolicy(QSizePolicy.Preferred, QSizePolicy.Fixed)
        self.slider.valueChanged.connect(self._changed)
        self._show_value()

    def _text(self, value):
        return f'{int(value)}{self.suffix}'

    def _show_value(self):
        self.readout.setText(self._text(self.slider.value()))
        metrics = self.readout.fontMetrics()
        widest = max(metrics.horizontalAdvance(self._text(v))
                     for v in (self.slider.minimum, self.slider.maximum))
        gap = tokens.px(tokens.LABEL_GAP_EM * 4, max(1, self.fontInfo().pixelSize()))
        self.readout.setMinimumWidth(widest + gap)

    def _changed(self, value):
        self._show_value()
        self.valueChanged.emit(int(value))

    def value(self):
        return int(self.slider.value())

    def setValue(self, value):  # noqa: N802
        self.slider.setValue(value)

    def minimum(self):
        return self.slider.minimum

    def maximum(self):
        return self.slider.maximum

    def text(self):
        """The read-out as shown."""
        return self.readout.text()

    def changeEvent(self, event):  # noqa: N802
        if event.type() in (QEvent.Type.FontChange, QEvent.Type.EnabledChange):
            self._show_value()
        super().changeEvent(event)
