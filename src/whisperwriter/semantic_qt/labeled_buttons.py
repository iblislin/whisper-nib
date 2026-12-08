# Copyright 2026 Iblis Lin <iblis@apache.org>
# SPDX-License-Identifier: Apache-2.0
"""
`LabeledButtonGroup`: a row of Fomantic `ui labeled button`s that work as one single-choice group
(WhisperNib #73).

Each option is a `ui button` showing a text (a number) joined to a `ui basic label` carrying its
unit on the right (button.css `.ui.labeled.button`: the button's right corners are square, the
label's left corners are square, the label overlaps the button's last pixel column by 1 px and
is as tall as the button). The chosen option's button is PRIMARY, the others the default grey.

Keyboard and mouse are `ButtonGroup`'s: the group is ONE tab stop, Left/Right (and Home/End)
move the selection, a click on a button or on its label chooses it, and Enter / Space choose the
current option (it already is, so nothing changes). The pairs share the row in equal columns.

Self-contained: imports only PySide6 and this package.
"""
from PySide6.QtCore import QEvent, QSize, Qt
from PySide6.QtWidgets import QLabel, QSizePolicy, QWidget

from .button_group import ButtonGroup, _repolish
from .stylesheet import GROUP_POSITION, ROLE

LABEL_ROLE = 'labeled-button-label'
# GROUP_POSITION value of the button of a labeled button: round on the left, square on the
# right where the label joins it
LABELED_POSITION = 'labeled'
# `.ui.labeled.button > .label { margin: 0 0 0 -1px }`
LABEL_OVERLAP_PX = 1


class _Pair(QWidget):
    """One `ui labeled button`: `button` filling the width, `label` at the right edge on top of
    the button's last column. Placed by hand because a layout cannot overlap its items."""

    def __init__(self, button, label):
        super().__init__()
        self.button, self.label = button, label
        button.setParent(self)
        label.setParent(self)
        label.raise_()
        self.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Fixed)

    def _label_width(self):
        self.label.ensurePolished()
        return self.label.sizeHint().width()

    def refresh(self):
        self.updateGeometry()
        self._place()

    def _place(self):
        label_width = self._label_width()
        self.button.setGeometry(0, 0, max(1, self.width() - label_width + LABEL_OVERLAP_PX),
                                self.height())
        self.label.setGeometry(max(0, self.width() - label_width), 0, label_width, self.height())

    def resizeEvent(self, event):
        super().resizeEvent(event)
        self._place()

    def sizeHint(self):
        self.button.ensurePolished()
        hint = self.button.sizeHint()
        return QSize(hint.width() + self._label_width() - LABEL_OVERLAP_PX, hint.height())

    def minimumSizeHint(self):
        return self.sizeHint()


class LabeledButtonGroup(ButtonGroup):
    """`options`: (value, text, unit) triples. `gap` is the space between two pairs in px."""

    def __init__(self, options, value=None, gap=0, parent=None):
        options = list(options)
        super().__init__([(option_value, text) for option_value, text, _unit in options],
                         value, parent)
        self.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Fixed)
        row = self.layout()
        row.setSpacing(gap)
        self.labels = []
        self.pairs = []
        for index, (button, (_value, _text, unit)) in enumerate(zip(self.buttons, options)):
            label = QLabel(unit)
            label.setProperty(ROLE, LABEL_ROLE)
            label.setAlignment(Qt.AlignCenter)
            label.setTextFormat(Qt.PlainText)
            label.setCursor(Qt.PointingHandCursor)
            # Ignored vertically: the label takes the button's height instead of its own.
            label.setSizePolicy(QSizePolicy.Fixed, QSizePolicy.Ignored)
            label.installEventFilter(self)
            button.setProperty(GROUP_POSITION, LABELED_POSITION)
            _repolish(button)
            button.setCursor(Qt.PointingHandCursor)
            button.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Fixed)
            # the pair is one equal column of the row
            row.removeWidget(button)
            pair = _Pair(button, label)
            row.insertWidget(index, pair, 1)
            self.pairs.append(pair)
            self.labels.append(label)

    # -- the parts of one option ------------------------------------------------------------
    def _index_of(self, value):
        return self._values.index(value)

    def button(self, value):
        return self.buttons[self._index_of(value)]

    def label(self, value):
        return self.labels[self._index_of(value)]

    def text(self, value):
        return self.button(value).text()

    def set_text(self, value, text):
        self.button(value).setText(text)
        self.pairs[self._index_of(value)].refresh()

    def unit(self, value):
        return self.label(value).text()

    def set_unit(self, value, unit):
        self.label(value).setText(unit)
        self.pairs[self._index_of(value)].refresh()

    def setToolTip(self, text):
        super().setToolTip(text)
        for part in (*self.buttons, *self.labels):
            part.setToolTip(text)

    # -- events -----------------------------------------------------------------------------
    def eventFilter(self, obj, event):
        if event.type() == QEvent.MouseButtonRelease and obj in self.labels:
            if event.button() == Qt.LeftButton and obj.rect().contains(event.position().toPoint()):
                self._select(self._values[self.labels.index(obj)], user=True)
        return False

    def keyPressEvent(self, event):
        if event.key() in (Qt.Key_Return, Qt.Key_Enter, Qt.Key_Space) and self._index >= 0:
            if not event.isAutoRepeat():
                self._select(self._values[self._index], user=False)
            event.accept()
            return
        super().keyPressEvent(event)
