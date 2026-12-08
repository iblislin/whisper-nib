# Copyright 2026 Iblis Lin <iblis@apache.org>
# SPDX-License-Identifier: Apache-2.0
"""
`ui tiny modal` (Fomantic 2.9.4 modal.css) as a QDialog, for messages and confirmations in
place of a platform QMessageBox: a bold header over a divider, the content, and an actions bar
(#F9FAFB, divider above, buttons on the right .75em apart). The primary action is a primary
button and the dialog's default (Enter); Esc closes it (reject).

    m = Modal('有新版本', '要現在下載嗎？', parent)
    m.add_action('稍後', 'reject')
    m.add_action('下載', 'accept', primary=True)
    if m.exec() == QDialog.Accepted: ...

`Modal.confirm(...)` and `Modal.message(...)` cover the common cases. The width is the tiny
modal's 510 px (at a 14 px rem, scaled to the base font), never wider than the screen.
"""
from PySide6.QtCore import QCoreApplication, Qt
from PySide6.QtWidgets import QDialog, QHBoxLayout, QLabel, QPushButton, QVBoxLayout, QWidget

from . import tokens
from .dimmer import dim
from .stylesheet import PRIMARY_VARIANT, ROLE, VARIANT

ACCEPT = 'accept'
REJECT = 'reject'


class Modal(QDialog):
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

    # helpers -------------------------------------------------------------------------------
    @classmethod
    def confirm(cls, parent, title, text, yes=None, no=None):
        """Ask; True when the primary action (`yes`, default OK) was chosen."""
        yes = yes if yes is not None else QCoreApplication.translate('semantic_qt', 'OK')
        no = no if no is not None else QCoreApplication.translate('semantic_qt', 'Cancel')
        m = cls(title, text, parent)
        m.add_action(no, REJECT)
        m.add_action(yes, ACCEPT, primary=True)
        try:
            return m.exec() == QDialog.Accepted
        finally:
            m.deleteLater()

    @classmethod
    def message(cls, parent, title, text, ok=None):
        """Tell; one primary action (default OK) closes it."""
        ok = ok if ok is not None else QCoreApplication.translate('semantic_qt', 'OK')
        m = cls(title, text, parent)
        m.add_action(ok, ACCEPT, primary=True)
        try:
            m.exec()
        finally:
            m.deleteLater()
