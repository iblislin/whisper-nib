# Copyright 2026 Iblis Lin <iblis@apache.org>
# SPDX-License-Identifier: Apache-2.0
"""
#257: the clipboard of an X11 session with everything on it, not only text. xclip and pyperclip offer one
type at a time; a copied picture, file list or formatted text is several.

`read(seconds)` asks the owner for each type. `offer(content)` makes this program the owner until
somebody copies something else: a thread of its own answers every program that pastes, over its own
connection, so neither the GUI thread nor a dictation is involved. What is offered ends with this
program, as for every X11 program without a clipboard manager beside it.

A plain text does not come here: input_simulation.py hands it to xclip, as it always did.

The rules are ICCCM's (section 2). A large content goes in pieces (INCR): the receiver deletes each one to
ask for the next. Nothing of a content ever gets into a message or a log.
"""
import array
import select
import threading
import time

from whisperwriter.clipboard_types import LOST, MAX_BYTES, TEXT, worth_keeping

PIECE = 200_000                 # bytes in one request; a server takes at least 262,140
IDLE_S = 30.0                   # a receiver that asks for no more pieces is given up after this


class Late(Exception):
    """The owner did not answer in time."""


class _Selection:
    """A connection with an invisible window, for the CLIPBOARD selection."""

    def __init__(self):
        from Xlib import X, Xatom, display
        self.X, self.Xatom = X, Xatom
        self.display = display.Display()
        self.display.set_error_handler(lambda *_: None)     # a program that closed its window meanwhile
        self.window = self.display.screen().root.create_window(
            -10, -10, 1, 1, 0, X.CopyFromParent, event_mask=X.PropertyChangeMask)
        self.clipboard, self.incr = self.atom('CLIPBOARD'), self.atom('INCR')

    def atom(self, name):
        return self.display.intern_atom(name)

    def close(self):
        self.display.close()

    def event(self, seconds):
        """The next event, or None after `seconds`."""
        self.display.flush()        # it may read events too, so they are looked for only after it
        if not self.display.pending_events():
            if not select.select([self.display.fileno()], [], [], max(0, seconds))[0]:
                return None
            if not self.display.pending_events():
                return None                 # only part of one so far
        return self.display.next_event()


class _Reader(_Selection):
    def __init__(self, seconds):
        super().__init__()
        self.end = time.monotonic() + seconds
        self.property = self.atom('WHISPERNIB_CLIPBOARD')

    def wait(self, wanted):
        while True:
            event = self.event(self.end - time.monotonic())
            if event is not None and wanted(event):
                return event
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

    def ask(self, target, most=MAX_BYTES):
        """(type, format, bytes) of one target; None when the owner refuses it, LOST above `most`."""
        X = self.X
        self.window.convert_selection(self.clipboard, self.atom(target), self.property, X.CurrentTime)
        answer = self.wait(lambda event: event.type == X.SelectionNotify)
        found = self.take() if answer.property else None
        if found is None or found[0] != self.incr:
            return LOST if found and len(found[2]) > most else found
        pieces, size = [], 0
        while True:
            self.wait(lambda event: event.type == X.PropertyNotify and event.atom == self.property
                      and event.state == X.PropertyNewValue)
            piece = self.take()
            if piece is None or not piece[2]:
                return (*kind, b''.join(pieces)) if pieces else None
            kind, size = piece[:2], size + len(piece[2])
            if size > most:
                return LOST
            pieces.append(piece[2])


def read(seconds):
    """What is on the clipboard: {target: (type, format, bytes)}; LOST when it is there and cannot be
    kept; None when it is empty or only a text, or when the X server cannot be asked."""
    try:
        reader = _Reader(seconds)
    except Exception:           # no display, or none that lets us in
        return None
    try:
        listed = reader.ask('TARGETS')
        if listed is None or listed is LOST:
            return None
        names = worth_keeping([reader.display.get_atom_name(number) for number in
                               array.array('I', listed[2])])
        if all(name in TEXT for name in names):
            return None
        content, left = {}, MAX_BYTES
        for name in names:
            found = reader.ask(name, left)
            if found is LOST:
                return LOST
            if found is not None:
                content[name] = (reader.display.get_atom_name(found[0]), *found[1:])
                left -= len(found[2])
        return content or None
    except Late:
        return LOST
    finally:
        reader.close()


class _Owner(_Selection):
    def __init__(self, content):
        super().__init__()
        self.content = {self.atom(name): (self.atom(kind), size, data)
                        for name, (kind, size, data) in content.items()}
        self.targets, self.timestamp = self.atom('TARGETS'), self.atom('TIMESTAMP')
        self.sending = {}           # (window, property) -> [type, format, what is left, idle since]
        self.owns = False

    def take_over(self):
        X = self.X
        # ICCCM: the time of the change is the server's, which a change of a property tells
        self.window.change_property(self.targets, self.Xatom.ATOM, 32, [])
        while (event := self.event(1.0)) is not None:
            if event.type == X.PropertyNotify:
                self.since = event.time
                self.window.set_selection_owner(self.clipboard, self.since)
                self.owns = self.display.get_selection_owner(self.clipboard) == self.window
                break
        return self.owns

    def serve(self):
        """Answer until somebody else owns the clipboard and has got all the pieces."""
        X = self.X
        while self.owns or self.sending:
            event = self.event(IDLE_S)
            now = time.monotonic()
            self.sending = {to: rest for to, rest in self.sending.items() if now - rest[3] < IDLE_S}
            if event is None:
                continue
            if event.type == X.SelectionClear:
                self.owns = False
            elif event.type == X.SelectionRequest:
                self.answer(event)
            elif event.type == X.PropertyNotify and event.state == X.PropertyDelete:
                self.next_piece(event.window, event.atom)

    def write(self, window, prop, kind, size, data):
        if size != 8:
            data = array.array('I' if size == 32 else 'H', data)
        window.change_property(prop, kind, size, data)

    def answer(self, request):
        from Xlib.protocol import event as events
        window, prop = request.requestor, request.property or request.target    # (an old client's 0)
        kind, size, data = self.content.get(request.target, (None, 0, b''))
        if request.target == self.targets:
            self.write(window, prop, self.Xatom.ATOM, 32,
                       array.array('I', [self.targets, self.timestamp, *self.content]).tobytes())
        elif request.target == self.timestamp:
            self.write(window, prop, self.Xatom.INTEGER, 32, array.array('I', [self.since]).tobytes())
        elif kind is None:
            prop = self.X.NONE
        elif len(data) <= PIECE:
            self.write(window, prop, kind, size, data)
        else:
            window.change_attributes(event_mask=self.X.PropertyChangeMask)
            self.write(window, prop, self.incr, 32, array.array('I', [len(data)]).tobytes())
            self.sending[window.id, prop] = [kind, size, memoryview(data), time.monotonic()]
        window.send_event(events.SelectionNotify(
            time=request.time, requestor=window, selection=request.selection, target=request.target,
            property=prop))
        self.display.flush()

    def next_piece(self, window, prop):
        rest = self.sending.get((window.id, prop))
        if rest is None:
            return
        kind, size, data, _since = rest
        self.write(window, prop, kind, size, bytes(data[:PIECE]))
        if data:
            self.sending[window.id, prop] = [kind, size, data[PIECE:], time.monotonic()]
        else:                       # the empty piece was the last
            del self.sending[window.id, prop]
        self.display.flush()


def offer(content):
    """Put a read() content on the clipboard; whether it is there. Comes back when it is in place."""
    ready, placed = threading.Event(), []

    def run():
        owner = None
        try:
            owner = _Owner(content)
            placed.append(owner.take_over())
            ready.set()
            owner.serve()
        except Exception:           # the X server went away: so did the clipboard
            pass
        finally:
            ready.set()
            if owner is not None:
                try:
                    owner.close()
                except Exception:
                    pass
    threading.Thread(target=run, name='x11-clipboard', daemon=True).start()
    ready.wait(2.0)
    return bool(placed and placed[0])
