# Copyright 2026 Iblis Lin <iblis@apache.org>
# SPDX-License-Identifier: Apache-2.0
"""
The `ui tiny modal` (Fomantic 2.9.4 modal.css) as a QDialog, for the modals that hold more than a
title, a plain text and actions (#16 F6, #203): widgets in the content (`content_layout`: a
scrolling list of rows, a toggle, the questions of ChoiceModal), a text with links or bold, a
title and text that change while it is up, a non-blocking window (`setModal(False)`).
fomantic-qt's `Modal` paints its title and text and takes only buttons, so these stay here
(ui/widgets/modal.py is the adapter over fomantic-qt's for the plain ones, and is what a new
confirmation or message uses). A bold header over a divider, the content, and an actions bar
(#F9FAFB, divider above, buttons on the right .75em apart). The primary action is a primary
button and the dialog's default (Enter); Esc closes it (reject).

    m = ContentModal('有新版本', '要現在下載嗎？', parent)
    m.add_action('稍後', 'reject')
    m.add_action('下載', 'accept', primary=True)
    if m.exec() == QDialog.Accepted: ...

The width is the tiny modal's 510 px (at a 14 px rem, scaled to the base font), never wider than
the screen.
"""
from PySide6.QtCore import Qt
from PySide6.QtWidgets import QDialog, QHBoxLayout, QLabel, QPushButton, QVBoxLayout, QWidget

from whisperwriter.semantic_qt.dimmer import dim
from whisperwriter.ui import tokens
from whisperwriter.ui.stylesheet import PRIMARY_VARIANT, ROLE, VARIANT
from whisperwriter.ui.widgets.modal import ACCEPT, REJECT


class ContentModal(QDialog):
    def __init__(self, title, text='', parent=None):
        super().__init__(parent)
        self.setProperty(ROLE, 'modal')
        self.setWindowTitle(title)
        self.setModal(True)
        self._role = None
        self._dimmer = None
        self._buttons = []
        base = max(1, self.fontInfo().pixelSize())

        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(0)

        self.header = QLabel(title)
        self.header.setProperty(ROLE, 'modal-header')
        self.header.setWordWrap(True)
        layout.addWidget(self.header)

        self.content = QWidget()
        self.content.setProperty(ROLE, 'modal-content')
        self.content.setAttribute(Qt.WA_StyledBackground, True)
        self.content_layout = QVBoxLayout(self.content)
        pad = tokens.px(tokens.MODAL_CONTENT_PADDING_REM, base)
        self.content_layout.setContentsMargins(pad, pad, pad, pad)
        self.content_layout.setSpacing(tokens.px(tokens.FIELD_MARGIN_EM, base))
        self.text_label = QLabel(text)
        self.text_label.setProperty(ROLE, 'modal-text')
        self.text_label.setWordWrap(True)
        self.text_label.setTextInteractionFlags(Qt.TextSelectableByMouse | Qt.LinksAccessibleByMouse)
        self.text_label.setOpenExternalLinks(True)
        self.text_label.setVisible(bool(text))
        self.content_layout.addWidget(self.text_label)
        layout.addWidget(self.content, 1)

        self.actions = QWidget()
        self.actions.setProperty(ROLE, 'modal-actions')
        self.actions.setAttribute(Qt.WA_StyledBackground, True)
        self.actions_layout = QHBoxLayout(self.actions)
        bar = tokens.px(tokens.MODAL_ACTIONS_PADDING_REM, base)
        self.actions_layout.setContentsMargins(bar, bar, bar, bar)
        self.actions_layout.setSpacing(tokens.px(tokens.MODAL_ACTION_GAP_EM, base))
        self.actions_layout.addStretch(1)
        layout.addWidget(self.actions)

        width = tokens.scaled(tokens.MODAL_WIDTH_PX, base)
        screen = self.screen()
        if screen is not None:
            width = min(width, screen.availableGeometry().width())
        self.setFixedWidth(width)

    # actions -------------------------------------------------------------------------------
    def add_action(self, text, role=REJECT, primary=False):
        """A button in the actions bar; clicking it closes the dialog with `role`
        ('accept' accepts, anything else rejects; `clicked_role()` says which)."""
        button = QPushButton(text)
        button.setAutoDefault(False)
        if primary:
            button.setProperty(VARIANT, PRIMARY_VARIANT)
            button.setDefault(True)
        button.clicked.connect(lambda _checked=False, r=role: self._finish(r))
        self.actions_layout.addWidget(button)
        self._buttons.append(button)
        return button

    def buttons(self):
        return list(self._buttons)

    def primary_button(self):
        for button in self._buttons:
            if button.property(VARIANT) == PRIMARY_VARIANT:
                return button
        return self._buttons[-1] if self._buttons else None

    def clicked_role(self):
        """The role of the action that closed the dialog; None after Esc or close."""
        return self._role

    def _finish(self, role):
        self._role = role
        if role == ACCEPT:
            self.accept()
        else:
            self.reject()

    def exec(self):
        self._role = None
        return super().exec()

    def showEvent(self, event):
        super().showEvent(event)
        # the page dimmer behind the modal (dimmer.css); nothing to dim without a parent window
        parent = self.parentWidget()
        if getattr(self, '_dimmer', None) is None and parent is not None:
            self._dimmer = dim(parent.window())
        # The primary action takes the keyboard (QDialog would give it to the first button).
        primary = self.primary_button()
        if primary is not None:
            primary.setFocus(Qt.OtherFocusReason)

    def hideEvent(self, event):
        dimmer, self._dimmer = getattr(self, '_dimmer', None), None
        if dimmer is not None:
            dimmer.remove()
        super().hideEvent(event)
