# Copyright 2026 Iblis Lin <iblis@apache.org>
# SPDX-License-Identifier: Apache-2.0
"""
Buttons, button groups and the loading button (#199, #16 Task F2): fomantic-qt's `ui button`
behind the call shapes the app has always used.

What fomantic-qt owns, and this module therefore neither repeats nor tests: the look of every
variant and state (colours, the one box size, the 100 ms transitions, the focus and pressed looks,
the faded disabled state), the icon forms, the loading ring (`Button.set_loading`) and the
`ui labeled button`. What this module adds:

* `Button`: a subclass of fomantic-qt's `Button` that takes the app's icon names (`icon='trash'`,
  `set_icon`, `icon_name()`), changes its variant after it exists (`set_variant`), names an
  icon-only button by its tooltip, and keeps the `autoDefault` / `default` flags the windows'
  specs read. The variants (default, primary, basic, red), `active`, `circular`, `set_menu` and
  `set_loading` are fomantic-qt's;
* `app_icon(name)`: the app's Phosphor files (`assets/phosphor/`) as icon names fomantic-qt's
  buttons accept (`fomantic_qt.icon.register`);
* `Buttons`: `ui buttons` for ACTIONS, every button its own tab stop, only the outer corners round;
* `ButtonGroup`: `ui buttons` that CHOOSE one state. The chosen member is the primary button, `active`; the
  group is ONE tab stop: Left / Right / Up / Down move the selection (no wrap), Home / End jump to
  the first and last choosable option. The chosen member looks the same with or without the
  focus, as in Fomantic. An option can be greyed out (`set_option_enabled`) or hidden
  (`set_option_visible`); `attached='top'` is `ui top attached buttons`;
* `LabeledButtonGroup`: the same choice over fomantic-qt's `LabeledButton` (a button joined to a
  basic label that carries its unit);
* `LabeledButton`: one such pair with a coloured label, for a notice and the button that answers it;
* `AnyButton`: what every button here is, the one inside a `LabeledButton` too. Only for `isinstance`.
"""
import os

from fomantic_qt import icon as fomantic_icon
from fomantic_qt.button import Button as FomanticButton
from fomantic_qt.button import LabeledButton as FomanticLabeledButton
from PySide6.QtCore import Qt, Signal
from PySide6.QtWidgets import QHBoxLayout, QLayout, QSizePolicy, QWidget

from whispernib import app_paths
from whispernib.ui.widgets.equal_columns_layout import RowOrStackLayout

__all__ = ['AnyButton', 'Button', 'ButtonGroup', 'Buttons', 'LabeledButton', 'LabeledButtonGroup',
           'app_icon', 'is_loading', 'set_loading']

AnyButton = FomanticButton

VARIANTS = ('default', 'primary', 'basic', 'red')
_registered_from = {}       # app icon name -> the folder its files were read from (app_icon)


def app_icon(name):
    """The icon name that draws the app's Phosphor icon `name` (`assets/phosphor/<name>.svg`,
    and `<name>-thin.svg` from 24 physical px up) in a fomantic-qt component. A fomantic-qt
    name has to be registered before a component accepts it. The two files are read the first
    time only: a list that is refreshed asks for the same icons again and again."""
    registered = f'phosphor-{name}'
    folder = os.path.join(app_paths.bundle_dir(), 'assets', 'phosphor')
    if _registered_from.get(name) != folder:
        fomantic_icon.register(registered, regular=os.path.join(folder, f'{name}.svg'),
                               thin=os.path.join(folder, f'{name}-thin.svg'))
        _registered_from[name] = folder
    return registered


def _settle(button):
    """A button that cannot be seen has its new colours at once, with no fade running."""
    if not button.isVisible():
        for track in button.tracks():
            track.jump(track.end)


def _icon_for_fomantic(name):
    """`name` as a fomantic-qt component takes it: its own icon names as they are, the app's
    Phosphor icons registered first (`app_icon`)."""
    if name is None or fomantic_icon.is_known(name):
        return name
    return app_icon(name)


class Button(FomanticButton):
    """`Button(text, variant, parent, icon=...)`. `icon` is the name of one of the app's
    Phosphor icons (`app_icon`) or of a fomantic-qt icon; `set_icon` changes it later. The
    variants are fomantic-qt's: default, primary, basic and red (the destructive action).
    A button with an icon and no text is a `ui icon button`; its tooltip is its accessible name.
    A button with an icon AND a text is a `ui labeled icon button`, whenever it gets both (#450,
    ui-design.md). `labeled=False` is the exception and needs its reason beside it."""

    _form_follows = False       # True once fomantic-qt's constructor is through

    def __init__(self, text='', variant='default', parent=None, *, icon=None, labeled=True,
                 icon_side='left', circular=False):
        if variant not in VARIANTS:
            raise ValueError(f'variant must be one of {VARIANTS}, not {variant!r}')
        self._asked_icon = icon     # what was asked for, by the app's name
        self._auto_default = False
        self._default = False
        # fomantic-qt takes `labeled` in its constructor only, and only with an icon: a button
        # that gets its icon later is made with a stand-in that is taken away again.
        stand_in = labeled and icon is None
        super().__init__(text, variant, parent,
                         icon=_icon_for_fomantic('plus' if stand_in else icon), labeled=labeled,
                         icon_side=icon_side, circular=circular)
        if stand_in:
            super().set_icon(None)
        self._name_from_tooltip = bool(icon and not text)
        self._form_follows = True

    def setText(self, text):  # noqa: N802
        """fomantic-qt 0.22.0 looks at the text for the form in the constructor and in
        `set_icon` only, so a text that comes after the icon sets the icon again."""
        came = not self.text() and bool(text)
        super().setText(text)
        icon = super().icon_name()
        if came and icon and self._form_follows:
            super().set_icon(None)
            super().set_icon(icon)

    # -- the icon, by the app's names -------------------------------------------------------
    def icon_name(self):
        """The icon as the app named it (`'trash'`), or None."""
        return self._asked_icon

    def set_icon(self, name):
        """Change the icon of a button that exists (None removes it)."""
        super().set_icon(_icon_for_fomantic(name))
        self._asked_icon = name
        self._name_from_tooltip = bool(name and not self.text())

    # -- the app's variants ---------------------------------------------------------------
    @property
    def kind(self):
        """The variant, by the name the app's tests and windows use for it."""
        return self.variant

    def set_variant(self, variant):
        """Change the variant of a button that exists (a model list row turns primary when it
        is the one to click). The new look is there at once, with no fade. The variant it has
        already is not styled again: that would repaint the button."""
        if variant not in VARIANTS:
            raise ValueError(f'variant must be one of {VARIANTS}, not {variant!r}')
        if variant != self.variant:
            self.variant = variant
            self.set_active(self.active)    # fomantic-qt: styles the button again
        _settle(self)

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

    def set_visible(self, button, visible):
        """Show or hide one button of the group (#122: the folder button joins 「匯出字幕」 only once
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
        layout = self._make_layout()
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(0)
        self._values = []
        self.buttons = []
        options = [o if isinstance(o, tuple) else (o, str(o)) for o in options]
        for option_value, label in options:
            button = self._make_member(label)
            button.clicked.connect(lambda _checked=False, v=option_value: self._select(v, user=True))
            if attached:
                layout.addWidget(button, 1)
            else:
                layout.addWidget(button)
            self._values.append(option_value)
            self.buttons.append(button)
        self._index = -1
        self._disabled = set()       # options that cannot be chosen (set_option_enabled)
        self._hidden = set()         # options not offered now (set_option_visible)
        self._refresh_corners()
        self.set_value(value if value in self._values else (self._values[0] if self._values else None))

    def _make_layout(self) -> QLayout:
        """Of the members. An attached group stretches them, which only a box layout can."""
        return QHBoxLayout(self)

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

    def _select(self, value, user):
        if value not in self._values:
            return
        index = self._values.index(value)
        changed = index != self._index
        self._index = index
        for i, button in enumerate(self.buttons):
            self._show_member(button, i == index)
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

    @staticmethod
    def _show_member(button, chosen):
        """The chosen member is the primary button, `active` (fomantic-qt's look of the chosen
        member of a group). The look does not change with the keyboard focus, as Fomantic's does
        not: the group is not drawn differently while it has the focus."""
        button.variant = 'primary' if chosen else 'default'
        button.set_active(chosen)
        _settle(button)


class LabeledButton(FomanticLabeledButton):
    """`ui labeled button` whose label may have a Fomantic `colour`. Its `clicked` comes for a click on the label
    too (unless `label_link=False`); `button.clicked` for the button alone. `icon` (a fomantic-qt name), `size` and
    `add_button` are fomantic-qt's: the page control (page_control.py) is an icon alone on each side of a number."""

    def __init__(self, text='', label='', colour=None, parent=None, *, icon=None, label_link=True, size='medium'):
        super().__init__(text, label, 'default', parent, icon=icon, label_link=label_link, size=size)
        if colour is not None:
            self.label_widget.variant['colour'] = colour    # (the library has no argument for it)


class LabeledButtonGroup(ButtonGroup):
    """`options`: (value, text, unit) triples. `gap` is the space between two pairs in px. The
    pairs share the row in equal columns, or stand one under another where the row is too narrow
    for them (#374); a click on a button or on its label chooses it."""

    def __init__(self, options, value=None, gap=0, parent=None):
        self.pairs = []
        options = list(options)
        super().__init__([(option_value, text) for option_value, text, _unit in options],
                         value, parent)
        # (not Fixed: that is the height of ONE row whatever the width, and a column was cut off)
        self.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Minimum)
        row = self.layout()
        row.setSpacing(gap)
        while row.count():
            row.takeAt(0)
        for index, (option_value, text, unit) in enumerate(options):
            pair = FomanticLabeledButton(text, unit, 'default', self)
            pair.button.setFocusPolicy(Qt.NoFocus)
            pair.setFocusPolicy(Qt.NoFocus)
            pair.setCursor(Qt.PointingHandCursor)
            pair.clicked.connect(lambda v=option_value: self._select(v, user=True))
            old = self.buttons[index]
            old.hide()
            old.deleteLater()
            row.addWidget(pair)
            self.buttons[index] = pair.button
            self.pairs.append(pair)
        self._index = -1
        self._select(value if value in self._values else self._values[0], user=False)

    def _make_layout(self) -> QLayout:
        return RowOrStackLayout(self)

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
