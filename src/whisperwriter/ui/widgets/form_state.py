# Copyright 2026 Iblis Lin <iblis@apache.org>
# SPDX-License-Identifier: Apache-2.0
"""
The form states of the inputs that fomantic-qt does not draw (#16, Task F4): the error state of
a stylesheet input, the focus fade that QSS cannot express, and the red pointing prompt label
that the list editors, the chip editor and the path field show under themselves.

They were part of the former in-repo form module. A fomantic-qt input (`TextInput`, `Dropdown` of
`ui/widgets/inputs.py`) has its own error and focus look; `set_error_state` reaches it through its
`apply_error_state(bool)`. The number inputs, the text area and the editors are Qt widgets that
the application stylesheet draws, so they keep this module until fomantic-qt has their
counterparts (`docs/superpowers/plans/2026-12-09-adopt-fomantic-qt.md`, U5c).
"""
from PySide6.QtCore import QEvent, QObject, QPointF, QRectF, QSize, Qt, QVariantAnimation
from PySide6.QtGui import QColor, QFontMetrics, QPainter, QPainterPath, QPen
from PySide6.QtWidgets import QApplication, QLineEdit, QSizePolicy, QWidget

from whisperwriter.ui import motion, tokens
from whisperwriter.ui.stylesheet import ERROR, ROLE
from whisperwriter.ui.widgets.colour import css_color, qcolor

__all__ = ['FocusFade', 'PromptLabel', 'has_error_state', 'set_error_state']


# -- error state -------------------------------------------------------------------------------

def set_error_state(widget, error):
    """Put widget into (or out of) Semantic's form error state (red-tinted field).

    A composite widget lists its parts in `error_parts()` (e.g. a labeled input's control and
    label); they change state with it. A widget that draws itself (a fomantic-qt input, the
    dropdown of `ui/widgets/inputs.py`) has no stylesheet to carry the state and gets it through
    `apply_error_state(bool)`."""
    parts = getattr(widget, 'error_parts', None)
    if callable(parts):
        for part in parts():
            set_error_state(part, error)
    if bool(widget.property(ERROR)) == bool(error):
        return
    widget.setProperty(ERROR, bool(error))
    apply = getattr(widget, 'apply_error_state', None)
    if callable(apply):
        apply(bool(error))
    widget.style().unpolish(widget)
    widget.style().polish(widget)
    widget.update()
    fade = FocusFade.of(widget)
    if fade is not None:
        fade.refresh(animate=False)


def has_error_state(widget):
    return bool(widget.property(ERROR))


# -- focus fade --------------------------------------------------------------------------------

class FocusFade(QObject):
    """Semantic's `transition: border-color .1s ease` on focus, which QSS cannot express.

    One helper for every input type: install it with `FocusFade.install(widget)`. On focus in
    and out it animates the widget's border colour between the resting colour (BORDER, or
    ERROR_BORDER in the error state) and the focus colour (FOCUS_INPUT; FOCUS_DROPDOWN for a
    dropdown) over FOCUS_FADE_MS, by setting a one-property stylesheet on the widget's own
    class. At rest the widget's own stylesheet is cleared, so the application stylesheet
    (hover colours and all) applies unchanged.
    """

    _PROPERTY = '_semantic_focus_fade'

    @classmethod
    def install(cls, widget, duration_ms=tokens.FOCUS_FADE_MS):
        fade = cls(widget, duration_ms)
        widget.setProperty(cls._PROPERTY, True)
        widget._semantic_focus_fade = fade   # keep a Python reference with the widget
        return fade

    @classmethod
    def of(cls, widget):
        return getattr(widget, '_semantic_focus_fade', None)

    def __init__(self, widget, duration_ms):
        super().__init__(widget)
        self.widget = widget
        self.animation = QVariantAnimation(self)
        self.animation.setDuration(duration_ms)
        self.animation.setEasingCurve(motion.cubic_bezier_curve(*tokens.EASE))   # CSS `ease`
        self.animation.valueChanged.connect(self._apply)
        self.animation.finished.connect(self._finished)
        self._current = self._target()
        widget.installEventFilter(self)
        # The focus may sit on a child (an editable combo box's line edit).
        for child in widget.findChildren(QLineEdit):
            child.installEventFilter(self)

    def focus_color(self):
        return qcolor(tokens.FOCUS_INPUT)

    def rest_color(self):
        return qcolor(tokens.ERROR_BORDER if has_error_state(self.widget) else tokens.BORDER)

    def _focused(self):
        focus = QApplication.focusWidget()
        return focus is not None and (focus is self.widget or self.widget.isAncestorOf(focus))

    def _target(self):
        if has_error_state(self.widget):
            return self.rest_color()
        return self.focus_color() if self._focused() else self.rest_color()

    def eventFilter(self, obj, event):
        if event.type() in (QEvent.FocusIn, QEvent.FocusOut):
            try:
                self.refresh(animate=True)
            except RuntimeError:
                pass    # the widget is being destroyed (application shutdown)
        return False

    def refresh(self, animate=True):
        target = self._target()
        if not animate:
            self.animation.stop()
            self._current = target
            self._finished()
            return
        self.animation.stop()
        self.animation.setStartValue(self._current)
        self.animation.setEndValue(target)
        self.animation.start()

    def is_animating(self):
        return self.animation.state() == QVariantAnimation.Running

    def _apply(self, color):
        self._current = QColor(color)
        name = self.widget.metaObject().className()
        extra = ''
        if self.widget.property(ROLE) == 'labeled-input-control':
            # `ui right labeled input`: the edge against the label is transparent, and the
            # focus colour while focused (`border-right-color: #85b7d9 !important`).
            edge = tokens.FOCUS_INPUT if self._focused() else 'transparent'
            extra = f' border-right-color: {edge};'
        elif self.widget.property(ROLE) == 'both-labeled-input-control':
            # a label on both sides: the same seam on each edge
            edge = tokens.FOCUS_INPUT if self._focused() else 'transparent'
            extra = f' border-left-color: {edge}; border-right-color: {edge};'
        self.widget.setStyleSheet(f'{name} {{ border-color: {css_color(self._current)};{extra} }}')

    def _finished(self):
        # At rest with no error, give the widget back to the application stylesheet.
        if not self._focused() and not has_error_state(self.widget):
            self.widget.setStyleSheet('')
        else:
            self._apply(self._target())


# -- prompt label ------------------------------------------------------------------------------

class PromptLabel(QWidget):
    """`.ui.form .field .prompt.label`: a basic red label pointing up at its field."""

    def __init__(self, text='', parent=None):
        super().__init__(parent)
        self._text = text
        policy = QSizePolicy(QSizePolicy.Preferred, QSizePolicy.Fixed)
        policy.setHeightForWidth(True)
        self.setSizePolicy(policy)
        self.setAttribute(Qt.WA_TransparentForMouseEvents)

    def text(self):
        return self._text

    def setText(self, text):
        self._text = text
        self.updateGeometry()
        self.update()

    def _font(self):
        font = self.font()
        font.setPixelSize(max(9, round(tokens.PROMPT_FONT_REM * self.fontInfo().pixelSize())))
        font.setBold(True)
        return font

    def _metrics(self):
        font = self._font()
        fm = QFontMetrics(font)
        em = font.pixelSize()
        pad_v, pad_h = (tokens.px(v, em) for v in tokens.PROMPT_PADDING_EM)
        arrow = tokens.px(tokens.PROMPT_ARROW_EM, em)
        return font, fm, pad_v, pad_h, arrow

    def hasHeightForWidth(self):
        return True

    def heightForWidth(self, width):
        _font, fm, pad_v, pad_h, arrow = self._metrics()
        rect = fm.boundingRect(0, 0, max(1, width - 2 * pad_h - 2), 10000, Qt.TextWordWrap, self._text)
        return rect.height() + 2 * pad_v + 2 + arrow // 2 + 1

    def sizeHint(self):
        _font, fm, _pad_v, pad_h, _arrow = self._metrics()
        width = fm.horizontalAdvance(self._text) + 2 * pad_h + 2
        return QSize(width, self.heightForWidth(width))

    def minimumSizeHint(self):
        return QSize(0, self.heightForWidth(max(1, self.width())))

    def paintEvent(self, _event):
        font, fm, pad_v, pad_h, arrow = self._metrics()
        painter = QPainter(self)
        painter.setRenderHint(QPainter.Antialiasing)
        top = arrow // 2 + 1
        text_rect = fm.boundingRect(0, 0, max(1, self.width() - 2 * pad_h - 2), 10000,
                                    Qt.TextWordWrap, self._text)
        box = QRectF(0.5, top + 0.5, min(self.width() - 1, text_rect.width() + 2 * pad_h + 1),
                     text_rect.height() + 2 * pad_v + 1)
        path = QPainterPath()
        path.addRoundedRect(box, tokens.RADIUS_PX, tokens.RADIUS_PX)
        # The arrow: a square rotated 45deg, half above the box, near the left edge.
        cx = box.left() + pad_h + arrow
        half = arrow / 2
        diamond = QPainterPath()
        diamond.moveTo(QPointF(cx - half, top + 0.5))
        diamond.lineTo(QPointF(cx, top + 0.5 - half))
        diamond.lineTo(QPointF(cx + half, top + 0.5))
        diamond.closeSubpath()
        shape = path.united(diamond)
        painter.setPen(QPen(qcolor(tokens.PROMPT_BORDER), 1))
        painter.setBrush(qcolor(tokens.PROMPT_BACKGROUND))
        painter.drawPath(shape)
        painter.setPen(qcolor(tokens.PROMPT_TEXT))
        painter.setFont(font)
        painter.drawText(box.adjusted(pad_h, pad_v, -pad_h, -pad_v), Qt.TextWordWrap | Qt.AlignLeft | Qt.AlignVCenter,
                         self._text)
