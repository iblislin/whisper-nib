# Copyright 2026 Iblis Lin <iblis@apache.org>
# SPDX-License-Identifier: Apache-2.0
"""
Buttons, button groups and the loading button (#199, #16 Task F2): fomantic-qt's `ui button`
behind the call shapes the app has always used.

What fomantic-qt owns, and this module therefore neither repeats nor tests: the look of every
variant and state (colours, the one box size, the 100 ms transitions, the focus and pressed looks,
the faded disabled state), the icon forms, the loading ring (`Button.set_loading`) and the
`ui labeled button`. What this module adds:

* `Button`: a subclass of fomantic-qt's `Button` with the app's variants (`default`, `primary`,
  `basic`, and `red`, the destructive action: fomantic-qt has no red button, so it is the primary
  button's style with the app's red tokens, through `style_now` and `resolve_style`), the size
  policy of a `QPushButton` (never taller than its box), an accessible name for a button that
  shows only an icon, and the `autoDefault` / `default` flags the windows' specs read;
* `app_icon(name)`: the app's Phosphor files (`assets/phosphor/`) as icon names fomantic-qt's
  buttons accept (`fomantic_qt.icon.register`);
* `Buttons`: `ui buttons` for ACTIONS, every button its own tab stop, only the outer corners round;
* `ButtonGroup`: `ui buttons` that CHOOSE one state. The chosen member is the primary button; the
  group is ONE tab stop: Left / Right / Up / Down move the selection (no wrap), Home / End jump to
  the first and last choosable option, and the chosen member takes the focus colour while the
  group has the focus. An option can be greyed out (`set_option_enabled`) or hidden
  (`set_option_visible`); `attached='top'` is `ui top attached buttons`;
* `LabeledButtonGroup`: the same choice over fomantic-qt's `LabeledButton` (a button joined to a
  basic label that carries its unit).
"""
import os
from dataclasses import replace

from fomantic_qt import icon as fomantic_icon
from fomantic_qt.button import Button as FomanticButton
from fomantic_qt.button import LabeledButton as FomanticLabeledButton
from fomantic_qt.button import colour
from PySide6.QtCore import Qt, Signal
from PySide6.QtWidgets import QHBoxLayout, QSizePolicy, QWidget

from whisperwriter import app_paths
from whisperwriter.semantic_qt.detach import detach
from whisperwriter.ui import tokens

__all__ = ['Button', 'ButtonGroup', 'Buttons', 'LabeledButtonGroup', 'app_icon', 'is_loading',
           'set_loading']

VARIANTS = ('default', 'primary', 'basic', 'red')

# `ui red button` (button.css `.ui.red.button`): the primary button's cascade with the red of
# the app's tokens. The disabled state keeps the colour and fades the whole button, as a disabled
# primary one does (0.45 of RED over white is #EF9E9E, the old stylesheet's disabled red).
_RED = {'default': tokens.RED, 'hover': tokens.RED_HOVER, 'focus': tokens.RED_FOCUS,
        'active': tokens.RED_ACTIVE, 'disabled': tokens.RED}


def app_icon(name):
    """The icon name that draws the app's Phosphor icon `name` (`assets/phosphor/<name>.svg`,
    and `<name>-thin.svg` from 24 physical px up) in a fomantic-qt component. A fomantic-qt
    name has to be registered before a component accepts it; registering twice is harmless."""
    registered = f'phosphor-{name}'
    folder = os.path.join(app_paths.bundle_dir(), 'assets', 'phosphor')
    fomantic_icon.register(registered, regular=os.path.join(folder, f'{name}.svg'),
                           thin=os.path.join(folder, f'{name}-thin.svg'))
    return registered


class Button(FomanticButton):
    """`Button(text, variant, parent, icon=...)`. `icon` is the name of one of the app's
    Phosphor icons (`app_icon`) or of a fomantic-qt icon. A button with an icon and no text is a
    `ui icon button`; its tooltip is its accessible name."""

    def __init__(self, text='', variant='default', parent=None, *, icon=None, labeled=False,
                 icon_side='left'):
        if variant not in VARIANTS:
            raise ValueError(f'variant must be one of {VARIANTS}, not {variant!r}')
        self._red = variant == 'red'
        self.icon_name = icon       # what was asked for; fomantic-qt fixes the icon at construction
        self.group_focus = False    # the chosen member of a group that has the focus
        self._auto_default = False
        self._default = False
        if icon is not None and icon not in fomantic_icon.PHOSPHOR:
            icon = app_icon(icon) if not fomantic_icon.is_known(icon) else icon
        super().__init__(text, 'primary' if self._red else variant, parent, icon=icon,
                         labeled=labeled, icon_side=icon_side)
        self.kind = variant
        # a QPushButton is never taller than its box: a row taller than the button leaves it be
        self.setSizePolicy(QSizePolicy.Minimum, QSizePolicy.Fixed)
        self._name_from_tooltip = bool(icon and not text)

    # -- the app's variants ---------------------------------------------------------------
    def set_variant(self, variant):
        """Change the variant of a button that exists (a model list row turns primary when it
        is the one to click). The new look is there at once, with no fade."""
        if variant not in VARIANTS:
            raise ValueError(f'variant must be one of {VARIANTS}, not {variant!r}')
        self._red = variant == 'red'
        self.variant = 'primary' if self._red else variant
        self.kind = variant
        self._restyle_now()

    def set_group_focus(self, focused):
        """The chosen member of a group draws the focus colour while the group has the focus."""
        if bool(focused) != self.group_focus:
            self.group_focus = bool(focused)
            self._restyle_now()

    def _restyle_now(self):
        self.set_active(self.active)        # fomantic-qt: styles the button again
        if not self.isVisible():
            for track in self.tracks():
                track.jump(track.end)

    def state(self):
        state = super().state()
        if self.group_focus and state in ('default', 'hover'):
            return 'focus'
        return state

    def style_now(self):
        style = super().style_now()
        if not self._red:
            return style
        return replace(style, background=colour(_RED[self.state()]))

    # -- what a QPushButton had and the windows read ----------------------------------------
    def setAutoDefault(self, flag):  # noqa: N802
        self._auto_default = bool(flag)

    def autoDefault(self):  # noqa: N802
        return self._auto_default

    def setDefault(self, flag):  # noqa: N802
        self._default = bool(flag)

    def isDefault(self):  # noqa: N802
        return self._default

    def setToolTip(self, text):  # noqa: N802
        super().setToolTip(text)
        if self._name_from_tooltip and text and not self.accessibleName():
            self.setAccessibleName(text)

    def set_loading(self, loading):
        """`ui loading button`: the text and icon give way to a ring with a turning arc; the
        button keeps its size and stays enabled (whether a click still does something is the
        caller's decision)."""
        super().set_loading(loading)


def set_loading(button, loading):
    """Put `button` into (or out of) the loading state."""
    button.set_loading(loading)


def is_loading(button):
    return button.is_loading()


def _positions(count, attached=None):
    """The rounded corners (top-left, top-right, bottom-right, bottom-left) of each of `count`
    shown members of a group: only the group's outer corners are round."""
    out = []
    last = count - 1
    for i in range(count):
        if attached == 'top':       # `[class*="top attached"].buttons .button:first/last-child`
            out.append((i == 0, i == last, False, False))
        else:
            out.append((i == 0, i == last, i == last, i == 0))
    return out


class Buttons(QWidget):
    """`.ui.buttons` for ACTIONS: buttons that touch, with the inner corners square. Every
    button is its own action and its own tab stop, e.g. the 「套用」 (grey) and 「確定」 (primary)
    pair of a form's action bar. No `or` divider."""

    def __init__(self, parent=None):
        super().__init__(parent)
        layout = QHBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(0)
        self.buttons = []
        self._hidden = set()        # ids of the buttons not offered now (set_visible)

    def add_button(self, button):
        """Append a button; every button's corners are set again."""
        self.layout().addWidget(button)
        self.buttons.append(button)
        self._refresh_corners()
        return button

    def replace_button(self, old, new):
        """Put `new` where `old` is (same place, same visibility); `old` is deleted. A
        fomantic-qt button has its icon from construction on, so a button whose icon changes
        is made again."""
        index = self.buttons.index(old)
        self.layout().replaceWidget(old, new)
        self.buttons[index] = new
        if id(old) in self._hidden:
            self._hidden.discard(id(old))
            self._hidden.add(id(new))
        new.setVisible(id(new) not in self._hidden)
        detach(old, delete=True)
        self._refresh_corners()
        self.updateGeometry()

    def set_visible(self, button, visible):
        """Show or hide one button of the group (#122: the folder button joins 「匯出…」 only once
        something was exported). The shown buttons keep the group's rounded outer corners."""
        if visible:
            self._hidden.discard(id(button))
        else:
            self._hidden.add(id(button))
        button.setVisible(visible)
        self._refresh_corners()
        self.updateGeometry()

    def _refresh_corners(self):
        shown = [b for b in self.buttons if id(b) not in self._hidden]
        for button, corners in zip(shown, _positions(len(shown))):
            button.set_corners(corners)

    def button(self, index):
        return self.buttons[index]


class ButtonGroup(QWidget):
    """A segmented group of buttons choosing one of a few states. `options` are values or
    `(value, label)` pairs."""

    valueChanged = Signal(object)

    def __init__(self, options, value=None, parent=None, attached=None):
        super().__init__(parent)
        if attached not in (None, 'top'):
            raise ValueError(f"attached must be None or 'top', not {attached!r}")
        self.attached = attached
        self.setFocusPolicy(Qt.StrongFocus)
        self.setSizePolicy(QSizePolicy.Expanding if attached else QSizePolicy.Maximum,
                           QSizePolicy.Expanding if attached else QSizePolicy.Fixed)
        layout = QHBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(0)
        self._values = []
        self.buttons = []
        options = [o if isinstance(o, tuple) else (o, str(o)) for o in options]
        for option_value, label in options:
            button = self._make_member(label)
            button.clicked.connect(lambda _checked=False, v=option_value: self._select(v, user=True))
            layout.addWidget(button, 1 if attached else 0)
            self._values.append(option_value)
            self.buttons.append(button)
        self._index = -1
        self._disabled = set()       # options that cannot be chosen (set_option_enabled)
        self._hidden = set()         # options not offered now (set_option_visible)
        self._refresh_corners()
        self.set_value(value if value in self._values else (self._values[0] if self._values else None))

    def _make_member(self, label):
        button = Button(label, 'default', self)
        button.setFocusPolicy(Qt.NoFocus)       # the group is the keyboard stop
        if self.attached:
            # a row that is taller than the buttons (the form's minimum row height) is filled, so
            # the segment under the group touches it
            button.setSizePolicy(QSizePolicy.Minimum, QSizePolicy.Expanding)
        return button

    def options(self):
        return list(self._values)

    def set_option_enabled(self, value, enabled, tooltip=''):
        """Grey one option out (`.ui.disabled.button`) with the reason as its tooltip. The
        selection is left alone: a stored value stays selected even while it is greyed."""
        if value not in self._values:
            return
        if enabled:
            self._disabled.discard(value)
        else:
            self._disabled.add(value)
        button = self.buttons[self._values.index(value)]
        button.setEnabled(enabled)
        button.setToolTip(tooltip)

    def set_option_visible(self, value, visible):
        """Show or hide one option's button (an option not offered now, #51). The visible
        buttons keep the group's rounded outer corners; arrow keys skip a hidden option. The
        selection is left alone."""
        if value not in self._values:
            return
        if visible:
            self._hidden.discard(value)
        else:
            self._hidden.add(value)
        self.buttons[self._values.index(value)].setVisible(visible)
        self._refresh_corners()
        self.updateGeometry()

    def visible_options(self):
        return [v for v in self._values if v not in self._hidden]

    def _refresh_corners(self):
        shown = [b for v, b in zip(self._values, self.buttons) if v not in self._hidden]
        for button, corners in zip(shown, _positions(len(shown), self.attached)):
            button.set_corners(corners)

    def _step(self, start, direction):
        """The nearest choosable option from `start` in `direction` (or the current one)."""
        i = start
        while 0 <= i < len(self._values):
            if self._values[i] not in self._disabled and self._values[i] not in self._hidden:
                return self._values[i]
            i += direction
        return self.value()

    def value(self):
        return self._values[self._index] if self._index >= 0 else None

    def set_value(self, value):
        self._select(value, user=False)

    def currentText(self):  # noqa: N802
        """The selected label (compatibility with QComboBox-style callers)."""
        return self.buttons[self._index].text() if self._index >= 0 else ''

    def _member_variant(self, selected):
        return 'primary' if selected else 'default'

    def _select(self, value, user):
        if value not in self._values:
            return
        index = self._values.index(value)
        changed = index != self._index
        self._index = index
        for i, button in enumerate(self.buttons):
            button.set_variant(self._member_variant(i == index))
            button.set_group_focus(i == index and self.hasFocus())
        if user:
            self.setFocus(Qt.MouseFocusReason)
        if changed:
            self.valueChanged.emit(value)

    def keyPressEvent(self, event):  # noqa: N802
        key = event.key()
        if not self._values:
            return super().keyPressEvent(event)
        if key in (Qt.Key_Left, Qt.Key_Up):
            self._select(self._step(self._index - 1, -1), user=False)
        elif key in (Qt.Key_Right, Qt.Key_Down):
            self._select(self._step(self._index + 1, 1), user=False)
        elif key == Qt.Key_Home:
            self._select(self._step(0, 1), user=False)
        elif key == Qt.Key_End:
            self._select(self._step(len(self._values) - 1, -1), user=False)
        else:
            super().keyPressEvent(event)

    def _refresh_focus_look(self):
        for i, button in enumerate(self.buttons):
            button.set_group_focus(i == self._index and self.hasFocus())

    def focusInEvent(self, event):  # noqa: N802
        super().focusInEvent(event)
        self._refresh_focus_look()

    def focusOutEvent(self, event):  # noqa: N802
        super().focusOutEvent(event)
        self._refresh_focus_look()


class _Pair(FomanticLabeledButton):
    """fomantic-qt's `LabeledButton` whose button is the app's `Button` (the chosen option's
    primary look and the group's focus colour), still joined to its label and placed by it."""

    def __init__(self, text, unit, parent=None):
        super().__init__(text, unit, 'default', parent)
        joined = self.button
        member = Button(joined.text(), 'default', self)
        member.set_corners(joined.corners)
        member.clicked.connect(self.clicked)
        joined.clicked.disconnect(self.clicked)
        self.button = member
        joined.hide()
        joined.deleteLater()
        self._refresh()
        self.label_widget.raise_()


class LabeledButtonGroup(ButtonGroup):
    """`options`: (value, text, unit) triples. `gap` is the space between two pairs in px. The
    pairs share the row in equal columns; a click on a button or on its label chooses it."""

    def __init__(self, options, value=None, gap=0, parent=None):
        self.pairs = []
        options = list(options)
        super().__init__([(option_value, text) for option_value, text, _unit in options],
                         value, parent)
        self.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Fixed)
        row = self.layout()
        row.setSpacing(gap)
        for index, (option_value, text, unit) in enumerate(options):
            pair = _Pair(text, unit, self)
            pair.button.setFocusPolicy(Qt.NoFocus)
            pair.setFocusPolicy(Qt.NoFocus)
            pair.setCursor(Qt.PointingHandCursor)
            pair.clicked.connect(lambda v=option_value: self._select(v, user=True))
            old = self.buttons[index]
            row.removeWidget(old)
            old.hide()
            old.deleteLater()
            row.insertWidget(index, pair, 1)
            self.buttons[index] = pair.button
            self.pairs.append(pair)
        self._index = -1
        self._select(value if value in self._values else self._values[0], user=False)

    def _make_member(self, label):
        # replaced by the pair's button once the pairs exist (see __init__)
        return Button(label, 'default', self)

    # -- the parts of one option ------------------------------------------------------------
    def _index_of(self, value):
        return self._values.index(value)

    def button(self, value):
        return self.buttons[self._index_of(value)]

    def label(self, value):
        """The label widget (it carries the unit) of one option."""
        return self.pairs[self._index_of(value)].label_widget

    @property
    def labels(self):
        """The label widgets, one per option, in order."""
        return [pair.label_widget for pair in self.pairs]

    def text(self, value):
        return self.button(value).text()

    def set_text(self, value, text):
        self.pairs[self._index_of(value)].set_text(text)

    def unit(self, value):
        return self.pairs[self._index_of(value)].label()

    def set_unit(self, value, unit):
        self.pairs[self._index_of(value)].set_label(unit)

    def setToolTip(self, text):  # noqa: N802
        super().setToolTip(text)
        for pair in self.pairs:
            for part in (pair, pair.button, pair.label_widget):
                part.setToolTip(text)

    def _refresh_corners(self):
        pass        # a pair's button is square on the right where its label joins it

    def keyPressEvent(self, event):  # noqa: N802
        if event.key() in (Qt.Key_Return, Qt.Key_Enter, Qt.Key_Space) and self._index >= 0:
            event.accept()
            return
        super().keyPressEvent(event)
