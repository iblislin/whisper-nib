# Copyright 2026 Iblis Lin <iblis@apache.org>
# SPDX-License-Identifier: Apache-2.0
"""
#257: read the clipboard of an X11 session with everything on it, not only text: a copied picture, file
list or formatted text is several types at once, and xclip gives one at a time.

`read(seconds)` asks the owner for each type that matters, over a connection of its own. x11_loan.py is
the other direction, the one owner this program has: it puts a dictation there and offers what was read
here again. Both speak through `Selection`.

The rules are ICCCM's (section 2). A large content comes in pieces (INCR): the receiver deletes each one to
ask for the next. Nothing of a content ever gets into a message or a log.

A reading that gives up leaves a question behind, and the owner answers it as soon as it can. When the window
that asked is gone by then, the owner gets an X error, and xclip and other simple programs end by that: what the
user had copied was lost (#386). So that window stays until the answer has come (_Reader.close()).
"""
import array
import random
import select
import threading
import time

from whisperwriter.clipboard_types import LOST, MAX_BYTES, TEXT, worth_keeping

# Why read() last said LOST, for the log line of a paste.
lost_because = ''

# A refusal may mean "not yet": Remmina's RDP plugin refuses every other request at once while it fetches the
# content for one (for up to 6 s), and so does xfreerdp (measured: asked again after that, the text comes).
# So an owner that refuses everything is asked again after these pauses. An owner that refuses for good costs
# a paste their sum, 0.5 s.
ASK_AGAIN_AFTER_S = (0.05, 0.1, 0.15, 0.2)
# What the last read() had to do to get its answer, for the log: '' when the first asking was enough.
asked_again = ''


class Late(Exception):
    """The owner did not answer in time."""


class OwnerChanged(Exception):
    """While read_text() waited for the owner's answer, the clipboard got another one, or none."""


# So long the window of a reading that gave up waits for the late answer, and so many may wait at once. With that
# many, nobody is asked any more: the content counts as one that cannot be read.
LATE_S = 10.0
MOST_LATE = 16
_late = set()       # the _Readers that wait so
# How lost_because begins when the owner was silent.
NO_ANSWER = 'its owner gave no answer'

# So often read_text() looks whether the program that it waits for still has the clipboard.
LOOK_AT_OWNER_S = 0.03


class Selection:
    """A connection with an invisible window, for one selection."""

    def __init__(self, selection='CLIPBOARD'):
        from Xlib import X, Xatom, display
        self.X, self.Xatom = X, Xatom
        self.display = display.Display()
        self.display.set_error_handler(lambda *_: None)     # a program that closed its window meanwhile
        # The server gives the numbers of a closed connection to the next one. An answer that comes even after LATE_S
        # must not find a new window of ours under the old number, so each gets one by chance out of two million.
        self.display.display.last_resource_id = random.randrange(1, self.display.display.info.resource_id_mask)
        self.window = self.display.screen().root.create_window(
            -10, -10, 1, 1, 0, X.CopyFromParent, event_mask=X.PropertyChangeMask)
        self.clipboard, self.incr = self.atom(selection), self.atom('INCR')

    def atom(self, name):
        return self.display.intern_atom(name)

    def close(self):
        self.display.close()

    def event(self, seconds, also=()):
        """The next event; None after `seconds` (None: no limit), or when one of `also` can be read."""
        self.display.flush()        # it may read events too, so they are looked for only after it
        if not self.display.pending_events():
            limit = None if seconds is None else max(0, seconds)
            ready = select.select([self.display.fileno(), *also], [], [], limit)[0]
            if self.display.fileno() not in ready or not self.display.pending_events():
                return None                 # (or only part of one so far)
        return self.display.next_event()


class _Reader(Selection):
    def __init__(self, seconds, selection, changes=None):
        super().__init__(selection)
        self.end = time.monotonic() + seconds
        self.property = self.atom('WHISPERNIB_CLIPBOARD')
        # `changes` (read_text): wait only while the owner of now has the clipboard
        self.changes = changes
        self.first_owner = self.owner_now() if changes else None
        self.owed = None        # the method that takes what the owner has yet to write into our window

    def owner_now(self):
        """(its window, how often the clipboard got an owner): one that takes it anew has the same window."""
        return getattr(self.display.get_selection_owner(self.clipboard), 'id', None), self.changes()

    def wait(self, wanted):
        while True:
            left = self.end - time.monotonic()
            event = self.event(min(left, LOOK_AT_OWNER_S) if self.changes else left)
            if event is not None and wanted(event):
                return event
            if event is None and self.changes and self.owner_now() != self.first_owner:
                raise OwnerChanged
            if time.monotonic() >= self.end:
                raise Late

    def take(self):
        """(type, format, bytes) of the property the owner wrote; None when there is none."""
        value = self.window.get_full_property(self.property, self.X.AnyPropertyType)
        self.window.delete_property(self.property)
        if value is None:
            return None
        data = value.value if isinstance(value.value, bytes) else (
            value.value.encode('latin-1') if isinstance(value.value, str) else value.value.tobytes())
        return value.property_type, value.format, data

    def answer(self):
        """What take() says of the answer to the last question; None: refused."""
        event = self.wait(lambda event: event.type == self.X.SelectionNotify)
        found = self.take() if event.property else None
        self.owed = self.piece if found and found[0] == self.incr else None     # (deleted: go on)
        return found

    def piece(self):
        """The next piece of a large content; None after the last."""
        self.wait(lambda event: event.type == self.X.PropertyNotify and event.atom == self.property
                  and event.state == self.X.PropertyNewValue)
        piece = self.take()
        if piece is None or not piece[2]:
            self.owed = piece = None
        return piece

    def close(self):
        """At once, unless the owner still has to write into our window: then on a thread of its own when it has."""
        if self.owed is None:
            super().close()
            return
        # when our program ends first, the window stays in the X server
        self.display.set_close_down_mode(self.X.RetainTemporary)
        self.display.flush()
        _late.add(self)
        threading.Thread(target=self._close_later, name='clipboard-late', daemon=True).start()

    def _close_later(self):
        self.end, self.changes = time.monotonic() + LATE_S, None
        try:
            while self.owed is not None:    # (all pieces: xclip serves nobody else before the last one)
                self.owed()
        except Exception:                   # Late, or the X server went away
            pass
        finally:
            _late.discard(self)
            try:
                self.display.set_close_down_mode(self.X.DestroyAll)
                super().close()
            except Exception:
                pass

    def ask(self, target, most=MAX_BYTES):
        """(type, format, bytes) of one target; None when the owner refuses it, LOST above `most`."""
        self.window.convert_selection(self.clipboard, self.atom(target), self.property, self.X.CurrentTime)
        self.owed = self.answer
        found = self.answer()
        if self.owed is None:
            return LOST if found and len(found[2]) > most else found
        pieces, size = [], 0
        while True:
            piece = self.piece()
            if piece is None:
                return (*kind, b''.join(pieces)) if pieces else None
            kind, size = piece[:2], size + len(piece[2])
            if size > most:
                return LOST
            pieces.append(piece[2])


def read(seconds, selection='CLIPBOARD'):
    """What is on the clipboard (or on the PRIMARY selection): {target: (type, format, bytes)}, or a text (str) when it offers nothing
    else; LOST when it is there and cannot be kept; None when it is empty, or when nobody can tell: its
    owner does not list its types, or the X server cannot be asked. An empty dict: there is an owner, it
    lists types and refuses each of them, so nobody could paste anything from it and there is nothing to
    keep or to lose."""
    global asked_again
    asked_again = ''
    return _with_reader(seconds, _everything, selection)


def read_text(seconds, selection='CLIPBOARD', changes=lambda: 0):
    """The text alone, whatever other types its owner gives it; None when the clipboard is empty, or holds
    a picture, files or formatted text: those are not read, they may be large. None too when its owner
    refuses every text type. Raises OwnerChanged as soon as the program that is asked has the clipboard no
    more, or has taken it anew: it may never answer. `changes`: a number that is another one after each time
    that the clipboard gets an owner; without it one that takes it anew is not noticed."""
    def text(reader):
        names = _names(reader)
        if names is None or any(name.startswith(('image/', 'text/html', 'text/uri-list')) for name in names):
            return None
        found = _text(reader, [name for name in names if name in TEXT])
        return None if found == {} else found
    return _with_reader(seconds, text, selection, changes)


def _with_reader(seconds, work, selection, changes=None):
    if len(_late) >= MOST_LATE:
        return _lost(f'{NO_ANSWER} to the last {MOST_LATE} questions')
    try:
        reader = _Reader(seconds, selection, changes)
    except Exception:           # no display, or none that lets us in
        return None
    try:
        return work(reader)
    except Late:
        return _lost(f'{NO_ANSWER} within {seconds:g} s')
    except OwnerChanged:
        raise
    except Exception as error:      # the X server went away
        return _lost(f'the reading failed ({type(error).__name__})')
    finally:
        try:
            reader.close()
        except Exception:
            pass


def _names(reader):
    """The types that matter, or None when the owner does not list them."""
    listed = reader.ask('TARGETS')
    if listed is None or listed is LOST:
        return None
    return worth_keeping([reader.display.get_atom_name(number) for number in array.array('I', listed[2])])


def _everything(reader):
    """What read() says. An owner that refuses everything is asked again after each of ASK_AGAIN_AFTER_S,
    while the reading has time for it; only one that has refused all along gives nothing."""
    global asked_again
    started = time.monotonic()
    names = _names(reader)
    if names is None:
        return None
    content, askings = _content(reader, names), 1
    for pause in ASK_AGAIN_AFTER_S:
        if content != {} or reader.end - time.monotonic() < 2 * pause:     # (time for the answer too)
            break
        time.sleep(pause)
        names = _names(reader)          # somebody else may have copied meanwhile
        if names is None:
            return None
        content, askings = _content(reader, names), askings + 1
    waited = time.monotonic() - started
    if content == {}:
        asked_again = f'its owner refused for {waited:.1f} s in {askings} askings, taken for empty'
    elif askings > 1 and content is not None and content is not LOST:
        asked_again = f'its content came at asking {askings}, after {waited:.1f} s'
        # The owner may have become free in the middle of that asking: what it still refused then is
        # asked for once more.
        if isinstance(content, dict):
            content = _content(reader, names, content)
        else:
            better = _text(reader, names)
            content = better if isinstance(better, str) else content     # (LOST is no str)
    return content


def _content(reader, names, have=None):
    """One asking for what `names` lists, but for what `have` holds already."""
    if not have and all(name in TEXT for name in names):
        return _text(reader, names)
    content = dict(have or {})
    left = MAX_BYTES - sum(len(found[2]) for found in content.values())
    for name in names:
        if name in content:
            continue
        found = reader.ask(name, left)
        if found is LOST:
            return _lost('it was too large')
        if found is not None:
            content[name] = (reader.display.get_atom_name(found[0]), *found[1:])
            left -= len(found[2])
    return {name: content[name] for name in names if name in content}    # empty: every one was refused


def _lost(reason):
    global lost_because
    lost_because = reason
    return LOST


def _text(reader, names):
    """The text of an owner that offers nothing else. STRING is Latin-1 by its rules. An empty dict when
    every type is refused; None when it offers none."""
    came = False        # bytes came that are no text
    for name in sorted(names, key=lambda name: (name != 'UTF8_STRING', 'utf' not in name.lower(), name == 'STRING')):
        found = reader.ask(name)
        if found is LOST:
            return _lost('it was too large')
        if found is not None:
            try:
                return found[2].decode('latin-1' if name == 'STRING' and found[0] == reader.Xatom.STRING
                                       else 'utf-8')
            except UnicodeDecodeError:
                came = True
    if came:
        return _lost('it was no readable text')
    return {} if names else None
