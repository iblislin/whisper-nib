# Copyright 2026 Iblis Lin <iblis@apache.org>
# SPDX-License-Identifier: Apache-2.0
"""
Every message of the program as a Fomantic `ui message` (#16 F5, #202): fomantic-qt's `Message`
(0.10.0: a content widget, rich text, selectable text) behind the call shape the program has
always used. It takes fomantic-qt's public API only.

    note = Message('Update ready', 'The new version is ready.', variant='info')
    note.add_action(button)               # a row of buttons inside the box, under the text
    note.set_variant('warning')           # None is the grey message
    note.set_header('')                   # no header
    note.setText('...')

The options the program chose (the defaults of fomantic-qt are Fomantic's)
- `selectable=True`: every text can be selected and copied (an error message), as before.
- `rich=True` (a text with links; `open_links=True`) for the one message that has a link.
- The actions row is the message's content widget. It is hidden until the first `add_action`, and
  the owner shows or hides it with `actions_widget.setVisible(...)`; a hidden row takes no place.
- The text is plain unless `rich`: a text that looks like HTML is shown as it is typed.
- The variants are fomantic-qt's kinds: `None` is `default`, then `info`, `warning`, `positive`.
- `close_name='Close'` (translated): a message that is only to be read gets the close icon in place of a
  button, for the mouse and the keyboard, and a screen reader says that name (#460). Store that it was read on
  `closeClicked`: `closed` comes after the fade, and the program can have ended by then. Show it again with
  `show_now()`: after a fade `show()` alone shows nothing.
"""
from fomantic_qt.message import Message as FomanticMessage
from PySide6.QtWidgets import QHBoxLayout, QWidget

from whispernib.ui import tokens

VARIANTS = (None, 'info', 'warning', 'positive')


class Message(FomanticMessage):
    def __init__(self, header=None, text='', variant=None, parent=None, *, rich=False,
                 open_links=True, close_name=None):
        row = QWidget()
        actions = QHBoxLayout(row)
        actions.setContentsMargins(0, 0, 0, 0)
        actions.setSpacing(tokens.px(tokens.MODAL_ACTION_GAP_EM, max(1, row.fontInfo().pixelSize())))
        actions.addStretch(1)
        row.hide()
        closing = {} if close_name is None else dict(closable=True, focusable_close=True, close_name=close_name)
        super().__init__(header or '', text or '', kind=_kind(variant), width=None, parent=parent,
                         content=row, text_format='rich' if rich else 'plain', selectable=True,
                         open_links=open_links, **closing)
        self.actions_widget, self.actions, self._variant = row, actions, variant
        self._is_rich, self._links_open = bool(rich), bool(open_links)

    def set_variant(self, variant):
        """None (grey), 'info', 'warning' or 'positive'."""
        self._variant = variant
        self.set_kind(_kind(variant))

    def variant(self):
        return self._variant

    def is_rich(self):
        """Whether the text is shown as HTML (links, bold) and not as it is typed."""
        return self._is_rich

    def opens_links(self):
        return self._is_rich and self._links_open

    def set_header(self, text):
        super().set_header(text or '')

    def header_text(self):
        return self.header()

    def setText(self, text):
        self.set_text(text or '')

    def add_action(self, button):
        """Append a button to the actions row (left-aligned)."""
        self.actions.insertWidget(self.actions.count() - 1, button)
        self.actions_widget.show()
        return button


def _kind(variant):
    if variant not in VARIANTS:
        raise ValueError(f'unknown message variant {variant!r}')
    return 'default' if variant is None else variant
