# Copyright 2026 Iblis Lin <iblis@apache.org>
# SPDX-License-Identifier: Apache-2.0
"""
Semantic UI form field: a stacked field (`.ui.form .field`) with its error prompt, hint, notes and
buttons. The error state, the focus fade and the prompt label moved to `ui/widgets/form_state.py`
(#16, Task F4); their names stay importable here until Task Z.
"""
from PySide6.QtCore import Qt
from PySide6.QtGui import QColor, QPainter
from PySide6.QtWidgets import QHBoxLayout, QLabel, QSizePolicy, QSpacerItem, QVBoxLayout, QWidget

from . import tokens
from .detach import detach
from .stylesheet import NOTE_LEVEL, ROLE
# #16 (Tasks A2, F4): the colour and popup helpers and the form states moved to the app; the
# names stay importable here for the widgets that are not migrated yet, and go with this package
# in Task Z.
from whisperwriter.ui.widgets.action_row import ActionRowLayout
from whisperwriter.ui.widgets.colour import css_color, popup_text, qcolor, set_note  # noqa: F401
from whisperwriter.ui.widgets.form_state import (  # noqa: F401
    FocusFade, PromptLabel, has_error_state, set_error_state,
)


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
