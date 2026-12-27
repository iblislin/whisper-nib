# Copyright 2026 Iblis Lin <iblis@apache.org>
# SPDX-License-Identifier: Apache-2.0
"""
#257: which formats of the Windows clipboard are kept while a dictation is pasted. No Windows calls: the
policy only, for win_clipboard.py.

One copy is many formats: Word offers RTF, HTML, a metafile and plain text; Explorer a file list and
its own; a browser a picture and HTML. All of them go back, in the same order, or none: a copy that came
back without its formatting would be pasted by somebody who does not know. When something of it cannot
be kept, the user is told.

Not read, and not missed:
- what Windows makes itself from another format (a bitmap from a DIB, ANSI text from Unicode);
- pictures of a format for the owner's own window (CF_OWNERDISPLAY, CF_DSP...);
- UNWANTED: live links to the document, and OLE's own notes on the object. Reading some of these makes
  Word set bookmarks and Outlook show an error dialog (known from AutoHotkey, which leaves them out as
  well), and they mean nothing without the program that offered them. So "Paste special" as an embedded or
  linked object is not possible after a dictation; the formatted text, the picture and the table are.

Cannot be kept, so nothing is: private formats, whose data only their owner understands, and the content
of files that exist only on the clipboard (an e-mail attachment, a file inside a ZIP).
"""
CF_TEXT, CF_BITMAP, CF_METAFILEPICT, CF_OEMTEXT, CF_DIB, CF_PALETTE = 1, 2, 3, 7, 8, 9
CF_UNICODETEXT, CF_ENHMETAFILE, CF_HDROP, CF_DIBV5 = 13, 14, 15, 17
FOR_DISPLAY = range(0x80, 0x90)         # CF_OWNERDISPLAY, CF_DSPTEXT, CF_DSPBITMAP ...
PRIVATE = range(0x200, 0x400)           # CF_PRIVATEFIRST .. CF_GDIOBJLAST

UNWANTED = frozenset({'objectlink', 'ownerlink', 'native', 'embed source', 'dataobject',
                      'ole private data'})
FILE_CONTENTS = 'filecontents'
# Formats that only have to be there; some programs offer them without any data. The first keeps a
# password out of the clipboard history.
KEEPS_OUT = 'excludeclipboardcontentfrommonitorprocessing'
MARKS = frozenset({KEEPS_OUT, 'msdevcolumnselect', 'msdevlineselect'})
# What we put beside everything that we put there (#420), each a DWORD of 0: not into the clipboard history (Win+V),
# not into the cloud clipboard ("Clipboard Formats", Microsoft). A dictation belongs in neither, and the user's
# content, when it goes back, is in the history already, since they copied it. So these two are not kept from the old
# content: a 0 is written again, and a 1 ("include it") would ask for a second entry. Not the first of MARKS: from
# memory, clipboard managers such as Ditto obey it too, and those get the dictation on purpose (Loan.give_back).
# "Already" is not so in the first moment after a copy (#472, Content.unseen): then it goes back without them.
OURS = ('CanIncludeInClipboardHistory', 'CanUploadToCloudClipboard')

# All formats of one copy together. A 4K screenshot is 33 MB, and may be there twice.
MAX_BYTES = 200_000_000


class TooLarge(Exception):
    """A format is larger than what is left of MAX_BYTES."""


class Content:
    """What the user had on the clipboard, or as much as has been read. Never written to a log or a
    file; repr() says nothing about it."""

    unseen = False                      # Windows' history may not have looked at it yet (#472)

    def __init__(self, sequence, listed):
        """`listed`: [(number, name)] in the clipboard's order; the name of a registered format, else
        ''. `sequence`: Windows' number of this state of the clipboard."""
        self.sequence = sequence
        self.formats = {}               # number -> bytes, in the clipboard's order
        self.todo, self.lost = _plan(listed)
        self._marks = {number for number, name in listed if name.lower() in MARKS}
        # Its program has a mark there that can keep it out of the history, for a password for example: one of the
        # kind of OURS (whose value is not read), or KEEPS_OUT.
        self.may_be_secret = bool({KEEPS_OUT, *(name.lower() for name in OURS)}
                                  & {name.lower() for _number, name in listed})
        self._left = MAX_BYTES

    def read_next(self, read):
        """Read one more format with `read(number, most bytes)`: its bytes, None (its owner gives
        nothing, so there is nothing to lose), or TooLarge."""
        number = self.todo.pop(0)
        try:
            data = read(number, self._left)
        except TooLarge:
            self.lose()
            return
        if data is None and number in self._marks:
            data = b''
        if data is not None:
            self.formats[number] = data
            self._left -= len(data)

    def lose(self):
        """It cannot be kept: forget it all."""
        self.lost, self.todo, self.formats = True, [], {}


def _plan(listed):
    """(the formats to read, is something there that cannot be kept)."""
    numbers = [number for number, _name in listed]
    names = {name.lower() for _number, name in listed}
    if any(number in PRIVATE for number in numbers) or (
            FILE_CONTENTS in names and CF_HDROP not in numbers):
        return [], True
    leave = {*FOR_DISPLAY, CF_BITMAP, CF_PALETTE}
    pictures = [number for number in numbers if number in (CF_BITMAP, CF_DIB, CF_DIBV5)]
    # Windows lists what a program put there first, and then what it makes of that.
    if pictures and pictures[0] == CF_DIBV5:
        leave.add(CF_DIB)
    elif pictures and pictures[0] == CF_BITMAP:
        leave.add(CF_DIBV5)
    if CF_ENHMETAFILE in numbers:
        leave.add(CF_METAFILEPICT)
    if CF_UNICODETEXT in numbers:
        leave |= {CF_TEXT, CF_OEMTEXT}
    unwanted = UNWANTED | {FILE_CONTENTS, *(name.lower() for name in OURS)}
    return [number for number, name in listed
            if number not in leave and name.lower() not in unwanted
            and not name.lower().startswith('link source')], False
