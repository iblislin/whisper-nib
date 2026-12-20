# Copyright 2026 Iblis Lin <iblis@apache.org>
# SPDX-License-Identifier: Apache-2.0
"""
A `ContentModal` that asks several multiple-choice questions at once: one row per question,
a bold title (`field-label`), a muted explanation (`field-hint`) and a ButtonGroup of the
options with one preselected. The actions bar is the caller's (`add_action`), as for ContentModal.

    m = ChoiceModal('Settings need your choice', 'Choose how ...', parent)
    m.add_choice('speed', 'Speed', 'Where does the old setting go?',
                 [('fast', 'Fast'), ('slow', 'Slow (recommended)')], value='slow')
    m.add_action('Later', 'reject')
    m.add_action('Apply', 'accept', primary=True)
    if m.exec() == QDialog.Accepted:
        answers = m.choices()          # {'speed': 'slow'}
"""
from PySide6.QtCore import Qt
from PySide6.QtWidgets import QLabel, QVBoxLayout, QWidget

from whisperwriter.semantic_qt.button_group import ButtonGroup
from whisperwriter.ui import tokens
from whisperwriter.ui.stylesheet import ROLE
from whisperwriter.ui.widgets.content_modal import ContentModal


class ChoiceModal(ContentModal):
    def __init__(self, title, text='', parent=None):
        super().__init__(title, text, parent)
        self._groups = {}

    def add_choice(self, key, title, explanation, options, value=None):
        """One question row. `options` are (value, label) pairs; `value` is preselected (the
        first option when it is not one of them). Returns the row's ButtonGroup."""
        options = list(options)
        if not options:
            raise ValueError(f'choice {key!r} has no options')
        base = max(1, self.fontInfo().pixelSize())
        row = QWidget()
        layout = QVBoxLayout(row)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(tokens.px(tokens.FIELD_MARGIN_EM * 0.4, base))
        heading = QLabel(title)
        heading.setProperty(ROLE, 'field-label')
        heading.setWordWrap(True)
        layout.addWidget(heading)
        if explanation:
            hint = QLabel(explanation)
            hint.setProperty(ROLE, 'field-hint')
            hint.setWordWrap(True)
            layout.addWidget(hint)
        group = ButtonGroup(options, value)
        layout.addWidget(group, 0, Qt.AlignLeft)
        self.content_layout.addWidget(row)
        self._groups[key] = group
        return group

    def group(self, key):
        return self._groups[key]

    def choices(self):
        """{key: the chosen option's value}, in the order the rows were added."""
        return {key: group.value() for key, group in self._groups.items()}
