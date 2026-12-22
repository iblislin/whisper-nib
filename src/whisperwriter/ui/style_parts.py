# Copyright 2026 Iblis Lin <iblis@apache.org>
# SPDX-License-Identifier: Apache-2.0
"""
The line under 「進階：自己搭配」 (#255): what the parts below it start from, and the button back.

The parts of the status window's style are settings of their own (config_models: waveform, ripples,
their irregularity, whether that follows the voice). This panel ties them to the cards:

- switching the advanced part on, or choosing another card while it is on, fills the parts in from
  that style, so the user always starts from something that works;
- the chosen card shows what the parts add up to, at every change;
- 「恢復成原本的樣式」 fills them in again.

It only edits the form; nothing is stored before 套用, like every edit there.
"""
from PySide6.QtCore import Qt
from PySide6.QtWidgets import QHBoxLayout, QLabel, QWidget

from whisperwriter.i18n import QT_TRANSLATE_NOOP, translate
from whisperwriter.ui.label_style import (
    CUSTOM, PARTS, STYLE, parts_of, style_from, style_named,
)
from whisperwriter.ui.stylesheet import ROLE
from whisperwriter.ui.widgets.buttons import Button

NO_PARTS = QT_TRANSLATE_NOOP(
    'style_parts', 'The bar has no parts to combine. Choose one of the round styles above.')
AS_IT_IS = QT_TRANSLATE_NOOP(
    'style_parts', 'This is {style} as it is. Change a part below to make it your own.')
YOUR_OWN = QT_TRANSLATE_NOOP('style_parts', 'Your own combination, started from {style}.')
BACK = QT_TRANSLATE_NOOP('style_parts', 'Back to the original style')


def tr(text):
    return translate('style_parts', text)


class StyleParts(QWidget):
    def __init__(self, setting):
        super().__init__()
        self._window = setting.window
        self._setting = setting
        layout = QHBoxLayout(self)
        margins = setting.field.layout().contentsMargins()
        layout.setContentsMargins(margins.left(), 0, margins.right(), 0)
        self.note = QLabel()
        self.note.setObjectName('style_parts_note')
        self.note.setProperty(ROLE, 'field-hint')
        self.note.setTextFormat(Qt.PlainText)
        self.note.setWordWrap(True)
        layout.addWidget(self.note, 1)
        self.back = Button(tr(BACK), icon='arrow-counter-clockwise')
        self.back.setObjectName('style_parts_back')
        self.back.setAutoDefault(False)
        self.back.clicked.connect(self.fill_in)
        layout.addWidget(self.back, 0, Qt.AlignTop)

    def wire(self):
        """Follow the cards and the parts: the window calls this once all of them are built."""
        self._parts = {path: self._window.settings[path] for path in PARTS}
        self._cards = self._window.settings[STYLE]
        for signal in self._cards.changed_signals() + self._setting.changed_signals():
            signal.connect(self._start_again)
        for part in self._parts.values():
            for signal in part.changed_signals():
                signal.connect(self.refresh)
        self.refresh()

    def wanted(self):
        return bool(self._setting.peek())

    def _start_again(self, *_):
        """Another style, or the advanced part switched on: its parts are the style's own."""
        if self.wanted():
            self.fill_in()
        self.refresh()

    def fill_in(self, *_):
        for path, value in parts_of(style_named(self._cards.peek())).items():
            if path in self._parts:
                self._parts[path].set_value(value)
        self.refresh()

    def refresh(self, *_):
        """Bring the card, the line and the button up to date with the form."""
        preset = style_named(self._cards.peek())
        own = style_from(self._window.shown_value)
        changed = own != preset
        self._cards.widget.set_custom(own if changed else None)
        name = self._cards.widget.title()
        if not preset.round:
            text = tr(NO_PARTS)
        else:
            text = tr(YOUR_OWN if changed else AS_IT_IS).format(style=name)
        self.note.setText(text)
        self.back.setVisible(preset.round)
        self.back.setEnabled(changed)


def attach(setting):
    panel = StyleParts(setting)
    panel.setObjectName(f'{setting.prefix}_parts')
    return panel
