# Copyright 2026 Iblis Lin <iblis@apache.org>
# SPDX-License-Identifier: Apache-2.0
"""
The form field of the settings window (#16, Task F4), over fomantic-qt's `FormField`.

What fomantic-qt owns, and this module therefore does not draw or test: the label (its font
through the theme variable `form.labelFontSize`, bold, the gap to the control), the red label and
the pointing prompt of the error state with its scale-in and scale-out (`show_prompt`,
`hide_prompt`), the label row's widgets (`add_label_widget`: the restart badge after the title,
the 「不限」 toggle at its right end), a field with no label (`FormField(None)`, the toggle
fields) and a control whose height follows its width (the buttons beside a control that wrap
under it).

What the app adds around it, because Fomantic has no counterpart:

* the whole field is one hover target (Semantic's selectable table row, the stylesheet's rule for
  the role `field`) and its control area is at least `min_control_height` tall, so a toggle or a
  button-group field is never thinner than a single-line input field;
* one description, as the tooltip of the field's label area, its control and its companions;
* `set_enabled_with_reason`: the field greyed with the reason in its tooltip, and a gate that
  keeps the control off while another control (the 「不限」 toggle) says so;
* a hint, notes and lines of live information under the field (Fomantic has no such line), so in
  the error state the pointing prompt sits right under the control and the hint below it;
* action buttons and companions beside the control, `set_bar`: the strip at the left edge that
  marks a change not applied yet;
* a control that the stylesheet draws (number input, text area, an editor) gets the error state
  through `set_error_state`, as before; a fomantic-qt control draws its own.
"""
from fomantic_qt.form import FormField
from fomantic_qt.label import Label
from PySide6.QtCore import QSize, Qt
from PySide6.QtGui import QColor, QPainter
from PySide6.QtWidgets import QHBoxLayout, QLabel, QSizePolicy, QSpacerItem, QVBoxLayout, QWidget

from whispernib.ui import tokens
from whispernib.ui.stylesheet import NOTE_LEVEL, ROLE
from whispernib.ui.widgets.action_row import ActionRowLayout
from whispernib.ui.widgets.detach import detach
from whispernib.ui.widgets.form_state import set_error_state
from whispernib.ui.widgets.toggle import InkOverhang, InkRoom, Toggle, toggle_ink_margins

__all__ = ['Field']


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


class _Host(QWidget):
    """What the `FormField` wraps: the control's row, and the action buttons that follow it while
    they fit. It stretches with the field (a dropdown) or keeps its size hint (a toggle, a button
    group), and its height follows its width (the buttons wrap under the control)."""

    def __init__(self, stretch):
        super().__init__()
        self.setAttribute(Qt.WA_TranslucentBackground, True)
        policy = QSizePolicy(QSizePolicy.Expanding if stretch else QSizePolicy.Preferred,
                             QSizePolicy.Preferred)
        policy.setHeightForWidth(True)
        self.setSizePolicy(policy)


class _ToggleForm(InkOverhang, FormField):
    """The FormField of a toggle field, until fomantic-qt #55 (see ui/widgets/toggle.py)."""

    def minimumSizeHint(self):  # noqa: N802
        # FormField takes the height from `self.sizeHint()`, which is the slot's already
        return QSize(super().minimumSizeHint().width(), self.sizeHint().height())


class Field(QWidget):
    """A stacked form field: bold label above, full-width control, error prompt below.

    The whole field is one hover target and is at least `min_control_height` tall in its control
    area. Pass `label=None` for a control that carries its own label (a toggle).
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
        self._stretch_control = stretch_control
        self._description = description or ''
        self._disabled_reason = ''
        self._error = ''
        self.error_targets = [control]
        self._bar = None                # set_bar: the strip at the left edge, made on first use
        base_px = max(1, self.fontInfo().pixelSize())
        self._gap = tokens.px(tokens.ACTION_GAP_EM, base_px)

        # the control's row: the control, then what follows it, then a strut that keeps the
        # control area at least min_control_height tall
        # A toggle's knob hangs out of its row into this field's padding, and Qt cuts a child at
        # every ancestor on the way there. So the row and the form are larger than their slots by
        # the ink margin (ui/widgets/toggle.py), and the host between them has it as its margins.
        toggle = label is None and isinstance(control, Toggle)
        self.body = InkRoom() if toggle else QWidget()
        self.body.setAttribute(Qt.WA_TranslucentBackground, True)
        body_layout = QHBoxLayout(self.body)
        body_layout.setContentsMargins(0, 0, 0, 0)
        body_layout.setSpacing(0)
        if stretch_control:
            body_layout.addWidget(control, 1)
        else:
            body_layout.addWidget(control, 0, Qt.AlignLeft | Qt.AlignVCenter)
            body_layout.addStretch(1)
        body_layout.addSpacerItem(QSpacerItem(0, min_control_height, QSizePolicy.Fixed,
                                              QSizePolicy.Fixed))
        self._host = _Host(stretch_control)
        if toggle:
            top, right, bottom, left = toggle_ink_margins()
            self._host.setContentsMargins(left, top, right, bottom)
        self._row = ActionRowLayout(self._host, gap=self._gap,
                                    line_gap=tokens.px(tokens.LABELS_GAP_EM, base_px),
                                    stretch=stretch_control)
        self._row.addWidget(self.body)
        self._host.setFocusProxy(control)

        self.form = (_ToggleForm if toggle else FormField)(label, width=None, control=self._host)
        self.badge = None
        self.notes = []
        self.companions = []          # widgets after the control (add_companion, add_beside, ...)
        self._enabled = True
        self._control_gate = None

        layout = QVBoxLayout(self)
        pad = tokens.px(0.35, base_px)
        layout.setContentsMargins(pad, pad, pad, pad)
        layout.setSpacing(tokens.px(tokens.FIELD_LABEL_GAP_REM, base_px))
        layout.addWidget(self.form)
        # A line under the control that says what the current choice means (set_hint).
        self.hint_label = QLabel()
        self.hint_label.setTextFormat(Qt.PlainText)     # (it can hold the name of a file, or an address out of one)
        self.hint_label.setProperty(ROLE, 'field-hint')
        self.hint_label.setWordWrap(True)
        self.hint_label.hide()
        layout.addWidget(self.hint_label)
        self._apply_tooltips()

    # label ---------------------------------------------------------------------------------
    def has_label(self):
        return self.form.has_label()

    def label_text(self):
        """The field's title, or None for a field that carries its own label."""
        return self.form.label_text if self.has_label() else None

    # action button ---------------------------------------------------------------------------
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
            self._actions_box = QWidget()
            self._actions_box.setAttribute(Qt.WA_TranslucentBackground, True)
            box_layout = QHBoxLayout(self._actions_box)
            box_layout.setContentsMargins(0, 0, 0, 0)
            box_layout.setSpacing(self._gap)
            self._row.addWidget(self._actions_box)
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
        """A small basic orange label beside the title (after the switch, for a field with no
        title of its own), e.g. 「需要重新啟動」 on a setting that only applies after a restart;
        '' or None removes it."""
        if not text:
            if self.badge is not None:
                badge, self.badge = self.badge, None
                badge.hide()
                if self.has_label():
                    self.form.remove_label_widget(badge)
                else:
                    layout = self.body.layout()
                    layout.removeWidget(badge)
                    layout.takeAt(1)           # the gap set_badge put before it
                detach(badge, delete=True)
            return
        if self.badge is None:
            self.badge = Label(text, 'orange', basic=True, size='small')
            if self.has_label():
                self.form.add_label_widget(self.badge, 'after')
            else:
                layout = self.body.layout()
                base_px = max(1, self.fontInfo().pixelSize())
                layout.insertSpacing(1, tokens.px(tokens.LABELS_GAP_EM * 2, base_px))
                layout.insertWidget(2, self.badge)
        self.badge.set_text(text)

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
        """A line of live information under the control (after the hint), e.g. a token counter.
        Returns its label; change it with `set_note`."""
        label = QLabel()
        label.setProperty(ROLE, 'field-note')
        label.setProperty(NOTE_LEVEL, 'normal')
        label.setWordWrap(True)
        self.layout().addWidget(label)
        self.notes.append(label)
        return label

    def add_line(self, widget):
        """A widget on its own line under the control, where a note goes (e.g. a row of small
        controls that belong to the field). Returns it."""
        self.layout().addWidget(widget)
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
        # the field itself answers over its label; the control and what follows it have their own
        for widget in (self.form, self.control, *self.companions):
            widget.setToolTip(text)

    # enabled -------------------------------------------------------------------------------
    def set_enabled_with_reason(self, enabled, reason=''):
        """Disable (grey out) the field and say why in its tooltip; the value is kept."""
        self._disabled_reason = '' if enabled else reason
        self._enabled = enabled
        self.form.setEnabled(enabled)           # the label, the control, what is beside it
        self.refresh_enabled()
        self.hint_label.setEnabled(enabled)
        for note in self.notes:
            note.setEnabled(enabled)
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
        """A small widget after the control in the same row. It shares the field's tooltip and is
        greyed with it."""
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
        if not self.has_label():
            return self.add_companion(widget)
        self.form.add_label_widget(widget, 'end')
        self.companions.append(widget)
        self._apply_tooltips()
        return widget

    def disabled_reason(self):
        return self._disabled_reason

    # error ---------------------------------------------------------------------------------
    def set_error(self, message):
        """Show `message` under the control in the error state (the label turns red and the
        prompt scales in); None / '' clears it."""
        shown, self._error = self._error, message or ''
        for widget in self.error_targets:
            set_error_state(widget, bool(self._error))
        if self._error == shown:        # the form would style and place itself again (#337)
            return
        if self._error:
            self.form.show_prompt(self._error)
        else:
            self.form.hide_prompt()

    def error(self):
        return self._error
