# Copyright 2026 Iblis Lin <iblis@apache.org>
# SPDX-License-Identifier: Apache-2.0
"""
#257: what of a Linux clipboard is kept while a dictation is pasted, for X11 (x11_clipboard.py) and
Wayland (wayland/data_control.py). Windows has its own rules (win_clipboard_formats.py).

One copy is offered in many types, which its owner makes only when somebody asks. As on Windows, all
that matters comes back, or nothing does and the user is told (LOST).
"""

class _Lost:
    """The mark for a content that is there and could not be kept; compared by identity only."""
    __slots__ = ()

    def __repr__(self):
        return 'LOST'


# In place of a content that is there and could not be kept: too large, or its owner did not answer.
# Not a string, because a user may have copied that very word: compare with `is`, never with `==`.
LOST = _Lost()

MAX_BYTES = 200_000_000

TEXT = frozenset({'UTF8_STRING', 'STRING', 'TEXT', 'text/plain', 'text/plain;charset=utf-8',
                  'text/plain;charset=UTF-8'})
# Questions to the owner of an X11 selection and orders for it, no content; and COMPOUND_TEXT, an old
# form of a text that is there in Unicode too.
_NO_CONTENT = frozenset({'TARGETS', 'TIMESTAMP', 'MULTIPLE', 'SAVE_TARGETS', 'DELETE', 'INSERT_SELECTION',
                         'INSERT_PROPERTY', 'INCR', 'NULL', 'COMPOUND_TEXT'})      # (xsel lists INCR)
_LIVE_LINK = 'application/x-openoffice-link'


def worth_keeping(names):
    """Those of the offered types that are read, in their order. A picture is offered as PNG, BMP, TIFF
    and more, each made from the same one, which takes seconds for a large one: PNG is enough, or else the
    first. A drawing (SVG) is not the same as its picture."""
    pictures = [name for name in names if name.startswith('image/') and name != 'image/svg+xml']
    picture = 'image/png' if 'image/png' in pictures else pictures[0] if pictures else None
    return [name for name in dict.fromkeys(names)
            if name not in _NO_CONTENT and not name.startswith(_LIVE_LINK)
            and (name not in pictures or name == picture)]
