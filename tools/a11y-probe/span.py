# Copyright 2026 Iblis Lin <iblis@apache.org>
# SPDX-License-Identifier: Apache-2.0
"""
#85 spike: which characters of another program's text field are the ones we pasted, and may they be
replaced? The rules only; atspi.py asks Linux programs, uia_probe.py Windows ones.

The rules, all one-sided like last_paste.py (a wrong "no" costs a plain paste, a wrong "yes" costs
the user's text):

- a password field, or one that does not say what it is, is refused before any text is read;
- the span is remembered only if the text in front of the caret, right after the paste, IS the
  pasted text; later it is replaced only if it still is, character for character;
- if the field is as long as it was, only the span itself is read. If not, the whole field is read
  once, in memory, and the pasted text must be in it exactly once;
- nothing read is stored, printed or put into an exception: `Refused.reason` is a fixed word.

A `field` has: key, check_readable(), count(), caret(), read(start, end), and for replace():
insert(at, text), delete(start, end), set_caret(at); for select(): select(start, end), selection().
Offsets are the program's own: code points in some programs, UTF-16 units in others (`widths`).
"""
import time
from dataclasses import dataclass, field as dataclass_field

# A field longer than this is not searched: it is too much to read, and too slow.
MAX_SEARCH_CHARS = 200_000

# How long a program may take until its answers show what it was just told. Browsers answer from a
# copy in another process, which is late.
SETTLE_S = 1.0
POLL_S = 0.005


class Refused(Exception):
    """The span may not be replaced. `reason` is one of a fixed set of words, never any text."""

    def __init__(self, reason):
        super().__init__(reason)
        self.reason = reason


@dataclass(frozen=True)
class Anchor:
    """Where the paste went. `text` is our own text; it is left out of repr()."""
    key: object
    start: int
    end: int
    count: int
    text: str = dataclass_field(repr=False)


def utf16_len(text):
    return len(text.encode('utf-16-le')) // 2


def widths(text):
    """The lengths `text` may have in a program's own offsets: code points, UTF-16 units."""
    return sorted({len(text), utf16_len(text)})


def settled(answer):
    """Ask answer() until it says something true, at most SETTLE_S; its last word."""
    end = time.monotonic() + SETTLE_S
    while True:
        value = answer()
        if value or time.monotonic() >= end:
            return value
        time.sleep(POLL_S)


def remember(field, text):
    """The Anchor of `text`, pasted into `field` just now; Refused if it is not there."""
    if not text:
        raise Refused('empty')
    field.check_readable()

    def in_front_of_the_caret():
        caret, count = field.caret(), field.count()
        for width in widths(text):
            if 0 <= caret - width and field.read(caret - width, caret) == text:
                return Anchor(field.key, caret - width, caret, count, text)
        return None

    anchor = settled(in_front_of_the_caret)
    if anchor is None:
        raise Refused('not-in-front-of-caret')
    return anchor


def locate(field, anchor):
    """(start, end) of the anchor's text in `field` now, or Refused."""
    if field.key != anchor.key:
        raise Refused('another-field')
    field.check_readable()
    count = field.count()
    if count == anchor.count:
        if field.read(anchor.start, anchor.end) == anchor.text:
            return anchor.start, anchor.end
        # As long as before, but other text there: it was edited. Do not look for another copy.
        raise Refused('changed')
    if count > MAX_SEARCH_CHARS:
        raise Refused('too-long')
    whole = field.read(0, count)
    at = whole.find(anchor.text)
    if at < 0:
        raise Refused('changed')
    if whole.find(anchor.text, at + 1) >= 0:
        raise Refused('more-than-one')
    if count == len(whole):
        start, width = at, len(anchor.text)
    elif count == utf16_len(whole):
        start, width = utf16_len(whole[:at]), utf16_len(anchor.text)
    else:
        raise Refused('unknown-offsets')
    if field.read(start, start + width) != anchor.text:
        raise Refused('unknown-offsets')
    return start, start + width


def moved_caret(caret, start, end, new_width):
    """Where a caret at `caret` belongs after [start, end) became `new_width` long."""
    if caret <= start:
        return caret
    if caret >= end:
        return caret + new_width - (end - start)
    return start + new_width


def replace(field, anchor, new):
    """Replace the anchor's text by `new` with the field's own edit calls; the new Anchor.

    The new text goes in first and is read back before the old one is deleted: a program that
    takes the call and does nothing, or something else, never costs the user a character.
    """
    start, end = locate(field, anchor)
    before, caret = field.count(), field.caret()
    field.insert(end, new)
    settled(lambda: field.count() - before in widths(new)
            and field.read(end, end + field.count() - before) == new)
    width = field.count() - before
    if width not in widths(new) or field.read(end, end + width) != new:
        if width > 0 and field.read(start, end) == anchor.text:
            field.delete(end, end + width)          # take back what the program made of it
        raise Refused('insert-failed')
    if field.read(start, end) != anchor.text:
        raise Refused('changed-meanwhile')
    field.delete(start, end)
    if not settled(lambda: field.count() == before + width - (end - start)
                   and field.read(start, start + width) == new):
        raise Refused('delete-failed')
    field.set_caret(moved_caret(caret, start, end, width))
    return Anchor(field.key, start, start + width, field.count(), new)


def select(field, anchor):
    """Select exactly the anchor's text, for a paste over it: (start, end). Refused if the program
    does not say afterwards that exactly this is selected."""
    start, end = locate(field, anchor)
    caret = field.caret()
    field.select(start, end)
    if not settled(lambda: field.selection() == (start, end)
                   and field.read(start, end) == anchor.text):
        field.set_caret(caret)
        raise Refused('selection-failed')
    return start, end


def replace_by_paste(field, anchor, new, paste):
    """Select the anchor's text and let paste() put `new` over it; the new Anchor. The caret is put
    back only when the new text has been read in its place: the paste arrives when it likes."""
    before, caret = field.count(), field.caret()
    start, end = select(field, anchor)
    paste()

    def width_there():
        width = field.count() - before + end - start
        return width in widths(new) and field.read(start, start + width) == new and width

    width = settled(width_there)
    if not width:
        raise Refused('paste-not-seen')
    field.set_caret(moved_caret(caret, start, end, width))
    return Anchor(field.key, start, start + width, field.count(), new)
