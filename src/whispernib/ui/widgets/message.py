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
- `anywhere=True` for a text that names a path (#510): it breaks inside a long word, and what is copied is
  the text as it is. A `WrappingText` in the content then draws it, not the library's label. Plain text only.
"""
import math

from fomantic_qt import message as fomantic_message
from fomantic_qt.message import Message as FomanticMessage
from PySide6.QtCore import Qt
from PySide6.QtWidgets import QHBoxLayout, QLabel, QVBoxLayout, QWidget

from whispernib.ui import tokens
from whispernib.ui.widgets.wrapping_text import WrappingText, font_px

VARIANTS = (None, 'info', 'warning', 'positive')


class Message(FomanticMessage):
    def __init__(self, header=None, text='', variant=None, parent=None, *, rich=False,
                 open_links=True, close_name=None, anywhere=False):
        if anywhere and rich:
            raise ValueError('a text that breaks anywhere is plain')
        row = QWidget()
        actions = QHBoxLayout(row)
        actions.setContentsMargins(0, 0, 0, 0)
        actions.setSpacing(tokens.px(tokens.MODAL_ACTION_GAP_EM, max(1, row.fontInfo().pixelSize())))
        actions.addStretch(1)
        row.hide()
        closing = {} if close_name is None else dict(closable=True, focusable_close=True, close_name=close_name)
        self._body = self._column = None
        content = row
        if anywhere:
            content = QWidget()
            self._column = QVBoxLayout(content)
            self._column.setContentsMargins(0, 0, 0, 0)
            line = fomantic_message.LINE_HEIGHT_EM
            self._body = WrappingText('', content)
            self._column.addWidget(self._body)
            self._column.addWidget(row)
        super().__init__(header or '', '' if anywhere else text or '', kind=_kind(variant), width=None,
                         parent=parent, content=content, text_format='rich' if rich else 'plain',
                         selectable=True, open_links=open_links, **closing)
        self.actions_widget, self.actions, self._variant = row, actions, variant
        self._is_rich, self._links_open = bool(rich), bool(open_links)
        self._auto_said = ''
        if anywhere:
            # the label that the library made, and leaves empty here, has the font and the colour
            self._like = self.findChild(QLabel, options=Qt.FindChildOption.FindDirectChildrenOnly)
            em = font_px(self._like.font())
            self._body.set_line_height(f'{round(line * em)}px')
            # the margin of a paragraph, between the text and the buttons under it
            margin, unit = (float(fomantic_message.TOKENS[name].removesuffix('px'))
                            for name in ('messageParagraphMargin', 'emSize'))
            self._column.setSpacing(math.ceil(margin / unit * em))  # 10.5: up, as the box's height is
            self._body.look_like(self._like)
            self.setText(text)

    def text(self):
        return self._body.said() if self._body is not None else super().text()

    def set_variant(self, variant):
        """None (grey), 'info', 'warning' or 'positive'."""
        self._variant = variant
        self.set_kind(_kind(variant))
        if self._body is not None:
            self._body.look_like(self._like)

    def variant(self):
        return self._variant

    def is_rich(self):
        """Whether the text is shown as HTML (links, bold) and not as it is typed."""
        return self._is_rich

    def opens_links(self):
        return self._is_rich and self._links_open

    def set_header(self, text):
        super().set_header(text or '')
        if self._body is not None:
            self._say_name()

    def header_text(self):
        return self.header()

    def setText(self, text):
        self.set_text(text or '')

    def set_text(self, text):
        if self._body is None:
            super().set_text(text)
            return
        if text != self._body.said():
            self._body.say(text)
        self._body.setVisible(bool(text))
        self._show_content()
        self._say_name()

    def add_action(self, button):
        """Append a button to the actions row (left-aligned)."""
        self.actions.insertWidget(self.actions.count() - 1, button)
        self.actions_widget.show()
        if self._body is not None:
            self._show_content()
        return button

    def _show_content(self):
        """An empty content takes no place, not even its margin."""
        self.content().setVisible(bool(self._body.said()) or not self.actions_widget.isHidden())

    def _say_name(self):
        """The accessible name the library gives: the header, then the text it does not know of."""
        header, text = self.header(), self._body.said()
        gap = '' if not (header and text) else ' ' if header[-1] in '.!?:;。！？：；' else '. '
        name = header + gap + text
        if self.accessibleName() in ('', self._auto_said, header):
            self._auto_said = name
            self.setAccessibleName(name)


def _kind(variant):
    if variant not in VARIANTS:
        raise ValueError(f'unknown message variant {variant!r}')
    return 'default' if variant is None else variant
