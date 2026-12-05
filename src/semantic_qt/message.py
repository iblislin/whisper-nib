# Copyright 2026 Iblis Lin <iblis@apache.org>
# SPDX-License-Identifier: Apache-2.0
"""
`ui message` (Fomantic 2.9.4 message.css): a framed block with an optional bold header, a
text, and optionally a row of buttons, in the default grey or an `info` / `warning` /
`positive` colour. The colours are in the stylesheet (tokens.MESSAGE_*); the variant is the
`semanticMessage` dynamic property.
"""
from PySide6.QtCore import Qt
from PySide6.QtWidgets import QFrame, QHBoxLayout, QLabel, QSizePolicy, QVBoxLayout, QWidget

from . import tokens
from .stylesheet import ROLE

VARIANT_PROPERTY = 'semanticMessage'


def _repolish(widget):
    widget.style().unpolish(widget)
    widget.style().polish(widget)
    for child in widget.findChildren(QWidget):
        child.style().unpolish(child)
        child.style().polish(child)
    widget.update()


class Message(QFrame):
    def __init__(self, header=None, text='', variant=None, parent=None):
        super().__init__(parent)
        self.setProperty(ROLE, 'message')
        # as tall as its content, never stretched by the form around it
        self.setSizePolicy(QSizePolicy.Preferred, QSizePolicy.Maximum)
        base = max(1, self.fontInfo().pixelSize())
        layout = QVBoxLayout(self)
        # the padding is the stylesheet's; the gaps between parts are Fomantic's
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(tokens.px(tokens.MESSAGE_HEADER_GAP_EM, base))
        self.header = QLabel()
        self.header.setProperty(ROLE, 'message-header')
        self.header.setWordWrap(True)
        self.content = QLabel()
        self.content.setProperty(ROLE, 'message-text')
        self.content.setWordWrap(True)
        self.content.setTextInteractionFlags(Qt.TextSelectableByMouse)
        layout.addWidget(self.header)
        layout.addWidget(self.content)
        self.actions_widget = QWidget()
        self.actions = QHBoxLayout(self.actions_widget)
        self.actions.setContentsMargins(0, tokens.px(tokens.MESSAGE_HEADER_GAP_EM, base), 0, 0)
        self.actions.setSpacing(tokens.px(tokens.MODAL_ACTION_GAP_EM, base))
        self.actions.addStretch(1)
        self.actions_widget.hide()
        layout.addWidget(self.actions_widget)
        self.set_header(header)
        self.setText(text)
        self.set_variant(variant)

    def set_variant(self, variant):
        """None (grey), 'info', 'warning' or 'positive'."""
        self.setProperty(VARIANT_PROPERTY, variant)
        _repolish(self)

    def variant(self):
        return self.property(VARIANT_PROPERTY)

    def set_header(self, text):
        self.header.setText(text or '')
        self.header.setVisible(bool(text))

    def header_text(self):
        return self.header.text()

    def setText(self, text):
        self.content.setText(text or '')
        self.content.setVisible(bool(text))

    def text(self):
        return self.content.text()

    def add_action(self, button):
        """Append a button to the actions row (left-aligned, Fomantic's .75em gap)."""
        self.actions.insertWidget(self.actions.count() - 1, button)
        self.actions_widget.show()
        return button
