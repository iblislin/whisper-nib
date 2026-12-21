# Copyright 2026 Iblis Lin <iblis@apache.org>
# SPDX-License-Identifier: Apache-2.0
"""
Semantic UI form pieces: a stacked field (`.ui.form .field`), its error prompt
(`.field .prompt.label`), the error state, the focus fade and tooltip text in the
`.ui.popup` look.
"""
from PySide6.QtCore import QEvent, QObject, QPointF, QRectF, QSize, Qt, QVariantAnimation
from PySide6.QtGui import QColor, QFontMetrics, QPainter, QPainterPath, QPen
from PySide6.QtWidgets import (
    QApplication, QComboBox, QHBoxLayout, QLabel, QLineEdit, QSizePolicy, QSpacerItem,
    QVBoxLayout, QWidget,
)

from . import motion, tokens
from .detach import detach
from .stylesheet import ERROR, NOTE_LEVEL, ROLE
# #16 (Task A2): the colour and popup helpers moved to the app; the names stay importable here
# for the widgets that are not migrated yet, and go with this package in Task Z.
from whisperwriter.ui.widgets.action_row import ActionRowLayout
from whisperwriter.ui.widgets.colour import css_color, popup_text, qcolor, set_note  # noqa: F401


# -- colours -----------------------------------------------------------------------------------

def _mix(a, b, t):
    return QColor(*(round(x + (y - x) * t) for x, y in zip(a.getRgb(), b.getRgb())))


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
        return qcolor(tokens.FOCUS_DROPDOWN if isinstance(self.widget, QComboBox) else tokens.FOCUS_INPUT)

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
        elif self.widget.property(ROLE) == 'left-labeled-input-control':
            # `ui labeled input`, label first: the same seam on the input's left edge
            edge = css_color(self.focus_color()) if self._focused() else 'transparent'
            extra = f' border-left-color: {edge};'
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


# -- field -------------------------------------------------------------------------------------

class _SideBar(QWidget):
    """The strip `Field.set_bar` draws: a filled rectangle that passes mouse events through."""

    def __init__(self, parent):
        super().__init__(parent)
        self.colour = None
        self.setAttribute(Qt.WA_TransparentForMouseEvents)

    def paintEvent(self, _event):
        painter = QPainter(self)
        painter.fillRect(self.rect(), QColor(self.colour))
        painter.end()


class Field(QWidget):
    """A stacked Semantic form field: bold label above, full-width control, error prompt below.

    The whole field is one hover target (Semantic's selectable table row background) and is
    at least `min_control_height` tall in its control area, so a toggle or button-group field
    is never visibly thinner than a single-line input field. Pass `label=None` for a control
    that carries its own label (a toggle).
    """

    def __init__(self, label, control, description='', min_control_height=0,
                 stretch_control=True, parent=None):
        super().__init__(parent)
        self.setProperty(ROLE, 'field')
        self.setAttribute(Qt.WA_StyledBackground, True)
        self.setAttribute(Qt.WA_Hover, True)
        self.control = control
        self.min_control_height = min_control_height
        self.action_buttons = []        # add_action_button
        self._actions_box = None        # the holder of the action buttons, made with the first
        self._action_row = None         # ... and the widget laying the control and it out
        self._stretch_control = stretch_control
        self._description = description or ''
        self._disabled_reason = ''
        self._error = ''
        self.error_targets = [control]
        self._bar = None                # set_bar: the strip at the left edge, made on first use

        layout = QVBoxLayout(self)
        base_px = max(1, self.fontInfo().pixelSize())
        pad = tokens.px(0.35, base_px)
        layout.setContentsMargins(pad, pad, pad, pad)
        layout.setSpacing(tokens.px(tokens.FIELD_LABEL_GAP_REM, base_px))

        self.label = None
        self.badge = None
        self._title_row = None
        if label is not None:
            self.label = QLabel(label)
            self.label.setProperty(ROLE, 'field-label')
            self.label.setBuddy(control)
            # the title sits in a row of its own so a badge (set_badge) can stand beside it
            self._title_row = QWidget()
            self._title_row.setAttribute(Qt.WA_TranslucentBackground, True)
            title_layout = QHBoxLayout(self._title_row)
            title_layout.setContentsMargins(0, 0, 0, 0)
            title_layout.setSpacing(tokens.px(tokens.LABELS_GAP_EM, base_px))
            title_layout.addWidget(self.label)
            title_layout.addStretch(1)
            layout.addWidget(self._title_row)

        self.body = QWidget()
        self.body.setAttribute(Qt.WA_TranslucentBackground, True)
        body_layout = QHBoxLayout(self.body)
        body_layout.setContentsMargins(0, 0, 0, 0)
        body_layout.setSpacing(0)
        if stretch_control:
            body_layout.addWidget(control, 1)
        else:
            body_layout.addWidget(control, 0, Qt.AlignLeft | Qt.AlignVCenter)
            body_layout.addStretch(1)
        # A zero-width strut: the control area is at least min_control_height tall, while a
        # taller control (textarea, list editor) still sets its own height.
        body_layout.addSpacerItem(QSpacerItem(0, min_control_height, QSizePolicy.Fixed, QSizePolicy.Fixed))
        layout.addWidget(self.body)

        # A line under the control that says what the current choice means (set_hint).
        self.hint_label = QLabel()
        self.hint_label.setProperty(ROLE, 'field-hint')
        self.hint_label.setWordWrap(True)
        self.hint_label.hide()
        layout.addWidget(self.hint_label)

        # Lines of live information under the control (add_note): a counter, a total.
        self.notes = []
        self.companions = []          # widgets after the control in its row (add_companion)
        self._enabled = True
        self._control_gate = None

        self.prompt = PromptLabel()
        self.prompt.hide()
        layout.addWidget(self.prompt)
        self._apply_tooltips()

    # action button ---------------------------------------------------------------------------
    def _wrap_in_action_row(self):
        """Put the control's row in an `ActionRowLayout` with a holder for the buttons: the
        buttons follow the control in the same row while both fit the width, and sit on a line
        of their own under it, left-aligned, when they do not (#56)."""
        base_px = max(1, self.fontInfo().pixelSize())
        gap = tokens.px(tokens.ACTION_GAP_EM, base_px)
        row = QWidget()
        row.setAttribute(Qt.WA_TranslucentBackground, True)
        row_layout = ActionRowLayout(row, gap=gap, line_gap=tokens.px(tokens.LABELS_GAP_EM, base_px),
                                     stretch=self._stretch_control)
        outer = self.layout()
        outer.replaceWidget(self.body, row)
        row_layout.addWidget(self.body)
        self._actions_box = QWidget()
        self._actions_box.setAttribute(Qt.WA_TranslucentBackground, True)
        box_layout = QHBoxLayout(self._actions_box)
        box_layout.setContentsMargins(0, 0, 0, 0)
        box_layout.setSpacing(gap)
        row_layout.addWidget(self._actions_box)
        self._action_row = row

    def add_action_button(self, button):
        """A button of its own after the control (「試聽」 beside a toggle): in the control's
        row while the control and the buttons fit it, else on a line of their own under the
        control, left-aligned (`ActionRowLayout`), at the button's natural width either way.
        Like a companion (add_companion, which this one is, but placed beside a control that
        does not stretch) it shares the field's tooltip and is greyed with it."""
        self.action_buttons.append(button)
        return self.add_beside(button)

    def add_beside(self, widget):
        """A widget of its own after the control, a button (add_action_button) or a sample line
        (#93): placed as an action button is, and it shares the field's tooltip and is greyed
        with it. Returns it."""
        if self._actions_box is None:
            self._wrap_in_action_row()
        self._actions_box.layout().addWidget(widget, 0, Qt.AlignVCenter)
        self.companions.append(widget)
        self._apply_tooltips()
        return widget

    # bar -----------------------------------------------------------------------------------
    def set_bar(self, colour):
        """A thin strip of `colour` down the field's left edge, in its margin so nothing moves:
        the field has a change not yet applied. None removes it."""
        if colour is None:
            if self._bar is not None:
                self._bar.hide()
            return
        if self._bar is None:
            self._bar = _SideBar(self)
        self._bar.colour = colour
        self._bar.show()
        self._place_bar()

    def bar_colour(self):
        shown = self._bar is not None and not self._bar.isHidden()
        return self._bar.colour if shown else None

    def _place_bar(self):
        base_px = max(1, self.fontInfo().pixelSize())
        self._bar.setGeometry(0, 0, tokens.px(tokens.FIELD_BAR_EM, base_px), self.height())
        self._bar.raise_()

    def resizeEvent(self, event):
        super().resizeEvent(event)
        if self._bar is not None:
            self._place_bar()

    # badge ---------------------------------------------------------------------------------
    def set_badge(self, text):
        """A small basic label beside the title (after the switch, for a field with no title
        of its own), e.g. 「需要重新啟動」 on a setting that only applies after a restart;
        '' or None removes it."""
        if not text:
            if self.badge is not None:
                self.badge.hide()
                holder = (self._title_row or self.body).layout()
                holder.removeWidget(self.badge)
                if self._title_row is None:
                    holder.takeAt(1)           # the gap set_badge put before it
                detach(self.badge, delete=True)
                self.badge = None
            return
        if self.badge is None:
            self.badge = QLabel()
            self.badge.setProperty(ROLE, 'field-badge')
            if self._title_row is not None:
                self._title_row.layout().insertWidget(1, self.badge)
            else:
                layout = self.body.layout()
                base_px = max(1, self.fontInfo().pixelSize())
                layout.insertSpacing(1, tokens.px(tokens.LABELS_GAP_EM * 2, base_px))
                layout.insertWidget(2, self.badge)
        self.badge.setText(text)

    def badge_text(self):
        return self.badge.text() if self.badge is not None else None

    # hint ----------------------------------------------------------------------------------
    def set_hint(self, text):
        """The one-line description of what the control's current value means, under it
        (hidden when empty). Not the tooltip: this one is always in view."""
        self.hint_label.setText(text or '')
        self.hint_label.setVisible(bool(text))

    def hint(self):
        return self.hint_label.text()

    # notes ---------------------------------------------------------------------------------
    def add_note(self):
        """A line of live information under the control (after the hint, before the error
        prompt), e.g. a token counter. Returns its label; change it with `set_note`."""
        label = QLabel()
        label.setProperty(ROLE, 'field-note')
        label.setProperty(NOTE_LEVEL, 'normal')
        label.setWordWrap(True)
        layout = self.layout()
        layout.insertWidget(layout.indexOf(self.prompt), label)
        self.notes.append(label)
        return label

    def add_line(self, widget):
        """A widget on its own line under the control, where a note goes (e.g. a row of small
        controls that belong to the field). Returns it."""
        layout = self.layout()
        layout.insertWidget(layout.indexOf(self.prompt), widget)
        return widget

    # help ----------------------------------------------------------------------------------
    def description(self):
        return self._description

    def set_description(self, text):
        self._description = text or ''
        self._apply_tooltips()

    def _apply_tooltips(self):
        parts = [p for p in (self._disabled_reason, self._description) if p]
        # Plain text: the tooltip popup (ui/widgets/tooltip_popup.py) wraps it at its max width.
        text = '\n\n'.join(parts)
        targets = [self.control, *self.companions] + ([self.label] if self.label else [])
        for widget in targets:
            widget.setToolTip(text)
        if self.label is not None:
            if parts:
                self.label.setCursor(Qt.WhatsThisCursor)
            else:
                self.label.unsetCursor()

    # enabled -------------------------------------------------------------------------------
    def set_enabled_with_reason(self, enabled, reason=''):
        """Disable (grey out) the field and say why in its tooltip; the value is kept."""
        self._disabled_reason = '' if enabled else reason
        self._enabled = enabled
        self.refresh_enabled()
        self.hint_label.setEnabled(enabled)
        for note in self.notes:
            note.setEnabled(enabled)
        for companion in self.companions:
            companion.setEnabled(enabled)
        if self.label is not None:
            self.label.setEnabled(enabled)
        self._apply_tooltips()

    def set_control_gate(self, gate):
        """A callable, asked whenever the field is enabled: the control is enabled only while
        the field is AND the gate says so (e.g. a number that an `Unlimited` toggle switches
        off must stay off when the field is re-enabled)."""
        self._control_gate = gate
        self.refresh_enabled()

    def refresh_enabled(self):
        gate = self._control_gate
        self.control.setEnabled(self._enabled and (gate() if gate else True))

    # companions ----------------------------------------------------------------------------
    def add_companion(self, widget):
        """A small widget after the control in the same row (an `Unlimited` toggle). It shares
        the field's tooltip and is greyed with it."""
        layout = self.body.layout()
        base_px = max(1, self.fontInfo().pixelSize())
        layout.insertSpacing(layout.count() - 1, tokens.px(tokens.LABELS_GAP_EM * 2, base_px))
        layout.insertWidget(layout.count() - 1, widget)
        self.companions.append(widget)
        self._apply_tooltips()
        return widget

    def add_title_companion(self, widget):
        """A small widget at the RIGHT end of the title row (an `Unlimited` toggle). Like a
        companion it shares the field's tooltip and is greyed with it. A field with no title
        row of its own (a toggle) gets it as a plain companion."""
        if self._title_row is None:
            return self.add_companion(widget)
        self._title_row.layout().addWidget(widget, 0, Qt.AlignRight | Qt.AlignVCenter)
        self.companions.append(widget)
        self._apply_tooltips()
        return widget

    def disabled_reason(self):
        return self._disabled_reason

    # error ---------------------------------------------------------------------------------
    def set_error(self, message):
        """Show `message` under the field in Semantic's error state; None/'' clears it."""
        self._error = message or ''
        for widget in self.error_targets:
            set_error_state(widget, bool(self._error))
        self.prompt.setText(self._error)
        self.prompt.setVisible(bool(self._error))

    def error(self):
        return self._error
