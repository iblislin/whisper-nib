# Copyright 2026 Iblis Lin <iblis@apache.org>
# SPDX-License-Identifier: Apache-2.0
"""
The clipboard and the primary selection without a window: the data-control protocol, which KWin,
sway and Hyprland offer and GNOME does not (docs/research/wayland-input.md).

The program that set a selection is asked for its content at every paste, so the connection has to
stay open and read (compositor.py). What we set ends with this process, as it does for every
Wayland program that has no clipboard manager beside it.

A dictation is lent to the program in front (#267, as on X11: x11_loan.py): `lend(text, kept)` and later
`restore()`, once somebody has read it. The compositor passes on every request for our text, but it never
says WHOSE it is, so any request after the paste key counts (`Loan.was_read()`), and nobody is told that a
text was not pasted. A clipboard manager asks for every new text as well. How often it does so is seen
when an old text goes back: no key is pressed then, so whoever asks at once is no paste (`background`).
It has to be seen twice in a row, because the user may paste in that moment too.
"""
import os
import select
import threading
import time

from whisperwriter.clipboard_types import LOST, MAX_BYTES, TEXT, worth_keeping
from whisperwriter.wayland.wire import read_string, read_uint, string, uint

CLIPBOARD, PRIMARY = 'clipboard', 'primary'
BOTH = (CLIPBOARD, PRIMARY)
INTERFACES = ('ext_data_control_manager_v1', 'zwlr_data_control_manager_v1')

# Marks a selection as one of ours: asking ourselves for it would wait for our own answer.
OURS = 'application/x-whispernib'
# A text is offered under all of these, and read as the first one there is ("text/plain" alone may
# have lost what is not ASCII).
TEXT_TYPES = ('text/plain;charset=utf-8', 'UTF8_STRING', 'text/plain', 'STRING', 'TEXT')
# The rest is kept too (#257, clipboard_types.py), also x-kde-passwordManagerHint, which is how a password
# manager asks the clipboard history to leave its password out.

# Longest wait (s) for the owners of the selections to hand them over, both together.
READ_TIMEOUT_S = 1.0

# So long after an old text went back, requests for it are a clipboard manager's.
BACKGROUND_S = 0.4

# Requests and events of the protocol (the two interfaces number them alike)
_CREATE_SOURCE, _GET_DEVICE = 0, 1
_SET = {CLIPBOARD: 0, PRIMARY: 2}
_DATA_OFFER, _SELECTION, _FINISHED, _PRIMARY_SELECTION = 0, 1, 2, 3
_RECEIVE = _OFFER = 0
_DESTROY = 1                        # of an offer and of a source
_SEND, _CANCELLED = 0, 1


def text_content(text):
    """What set() takes, for a plain text."""
    return dict.fromkeys(TEXT_TYPES, text.encode('utf-8', 'surrogatepass'))


def offered(globals_):
    return any(interface in globals_ for interface in INTERFACES)


class Loan:
    """Our text on both selections. Written on the connection's thread, read on any."""

    def __init__(self, background):
        self._background = background       # selection -> how many requests are no paste
        self._count = dict.fromkeys(BOTH, 0)
        self.key_at = None                  # when the paste key went out
        self.read_at = None                 # the first request after it that may be the paste
        self.asked_at = time.monotonic()    # the last one of any kind
        self.gone = False                   # somebody has copied something else
        self.followed = False               # and that is our next text
        self.over = False                   # nobody waits for a reader any more

    def asked(self, which):
        self.asked_at = time.monotonic()
        self._count[which] += 1
        if self.key_at is not None and self.read_at is None and self._count[which] > self._background[which]:
            self.read_at = self.asked_at

    def key_is_next(self):
        self.key_at = time.monotonic()

    def was_read(self):
        return self.read_at is not None

    def first_read(self):
        return self.read_at

    def ours(self):
        return not self.gone


class DataControl:
    """Both selections. Every method runs on the thread of `client`. A content is a dict of MIME
    type -> bytes."""

    def __init__(self, client):
        self.client = client
        seat = client.bind('wl_seat', 1)
        interface = next(name for name in INTERFACES if name in client.globals)
        manager_version = client.globals[interface][1]
        # the first version of the older interface has no primary selection
        self.has_primary = interface == INTERFACES[0] or manager_version >= 2
        self.manager = client.bind(interface, 2)
        self.offers = {}                            # offer -> its MIME types
        self.current = dict.fromkeys(BOTH)          # what each selection holds now: an offer
        self.sources = {}                           # selection -> our source, while we own it
        self.contents = {}                          # source -> its content
        self.kept = {}                              # selection -> the user's content, while ours is there
        self._were = {}                             # selection -> _types() when read() was asked last
        self.loan = None                            # the last one
        self.background = dict.fromkeys(BOTH, 0)    # see Loan
        self._last_count = dict.fromkeys(BOTH, 0)
        self._after = {}                            # selection -> [when an old text went back, requests]
        self.device = client.new_id(self._on_device)
        client.send(self.manager, _GET_DEVICE, uint(self.device, seat))
        client.sync()

    # -- what others have copied ---------------------------------------------------------------

    def _on_device(self, opcode, body):
        if opcode == _DATA_OFFER:
            number = read_uint(body)
            types = self.offers[number] = []
            self.client.handlers[number] = \
                lambda event, data: types.append(read_string(data)[0]) if event == _OFFER else None
        elif opcode in (_SELECTION, _PRIMARY_SELECTION):
            which = CLIPBOARD if opcode == _SELECTION else PRIMARY
            old, self.current[which] = self.current[which], read_uint(body) or None
            if which == CLIPBOARD and self.loan is not None:
                self.loan.gone = OURS not in self._types(which)
            if old is not None:
                self.client.send(old, _DESTROY)
                self.client.forget(old)
                self.offers.pop(old, None)
        elif opcode == _FINISHED:
            raise ConnectionError('the seat of the clipboard went away')

    def _types(self, which):
        return self.offers.get(self.current[which], ())

    def read(self, selections=BOTH):
        """selection -> its content; None: empty; LOST: too large, or no answer in time."""
        self.client.sync()          # events that are on their way
        deadline = time.monotonic() + READ_TIMEOUT_S
        self._were = {which: self._types(which) for which in BOTH}
        return {which: self._read(which, deadline) for which in selections}

    def _read(self, which, deadline):
        types = self._types(which)
        if OURS in types:
            return self.kept.get(which)     # (a clipboard manager may have taken it over)
        content, left = {}, MAX_BYTES
        text = next((name for name in (*TEXT_TYPES, *types) if name in types and name in TEXT), None)
        for name in worth_keeping(types):
            if name in TEXT and name != text:
                continue                # the same text once more
            data = self._receive(self.current[which], name, deadline, left)
            if data is None:
                return LOST             # part of a copy would be worse than none
            left -= len(data)
            content.update(dict.fromkeys((*TEXT_TYPES, name) if name == text else (name,), data))
        return content or None

    def _receive(self, offer, name, deadline, most):
        """The bytes of one type; None: not in time, or more than `most`."""
        here, there = os.pipe()
        try:
            try:
                self.client.send(offer, _RECEIVE, string(name), fd=there)
            finally:
                os.close(there)
            chunks = []
            while select.select([here], [], [], max(0, deadline - time.monotonic()))[0]:
                chunk = os.read(here, 65536)
                if not chunk:
                    return b''.join(chunks)
                chunks.append(chunk)
                most -= len(chunk)
                if most < 0:
                    break
            return None
        finally:
            os.close(here)

    # -- what we set ---------------------------------------------------------------------------

    def set(self, contents):
        """Put each selection's content in place; afterwards every program sees it."""
        for which, content in contents.items():
            if which == PRIMARY and not self.has_primary:
                continue
            number = self.client.new_id()
            self.client.handlers[number] = \
                lambda opcode, body, number=number: self._on_source(number, opcode, body)
            self.contents[number] = content
            self.client.send(self.manager, _CREATE_SOURCE, uint(number))
            for name in (*content, OURS):
                self.client.send(number, _OFFER, string(name))
            self.client.send(self.device, _SET[which], uint(number))
            self.sources[which], self.kept[which] = number, content
        self.client.sync()

    def lend(self, text, kept):
        """Our text on both selections; `kept`: what read() found there. The Loan. What somebody has copied
        since then takes its place in `kept` (#353): it is what our text replaces."""
        deadline = time.monotonic() + READ_TIMEOUT_S
        for which in kept:
            types = self._types(which)
            if types is not self._were.get(which, types) and OURS not in types:     # (a list for each offer)
                kept[which] = self._read(which, deadline)
        self._were = {}
        for which, (since, count) in self._after.items():
            if time.monotonic() - since >= BACKGROUND_S:
                self.background[which] = min(count, self._last_count[which])
                self._last_count[which] = count
        self._after = {}
        if self.loan is not None:
            # nobody has to wait for its reader any more
            self.loan.gone = self.loan.followed = True
        self.loan = loan = Loan(dict(self.background))
        self.set(dict.fromkeys(BOTH, text_content(text)))
        self.kept.update(kept)
        return loan

    def restore(self, contents, loan):
        """Put back what was there before `loan`, None (it was empty) too, except where somebody copied
        something new since; nothing when another loan has begun. LOST: our text stays, and the next read()
        finds nothing. The selections that are as they were."""
        self.client.sync()
        if loan is not self.loan:
            return []
        self.loan = None
        ours = {which: content for which, content in contents.items()
                if which in self.sources or OURS in self._types(which)}
        for which, content in ours.items():
            if content is None or content is LOST:
                self.kept[which] = None
            elif set(content) <= TEXT:
                self._after[which] = [time.monotonic(), 0]
            if content is None:
                self.client.send(self.device, _SET[which], uint(0))
        self.set({which: content for which, content in ours.items() if content is not None and content is not LOST})
        return [which for which, content in ours.items() if content is not LOST]

    def _on_source(self, number, opcode, body):
        if opcode == _SEND:
            name = read_string(body)[0]
            data = self.contents.get(number, {}).get(name, b'')
            if name != OURS:
                self._asked(number)
            # on a thread of its own: a reader that does not read must not hold up everything else
            threading.Thread(target=_hand_over, args=(self.client.fds.pop(0), data),
                             daemon=True, name='wayland-selection').start()
        elif opcode == _CANCELLED:              # another program took the selection, or our next set()
            if self.contents.pop(number, None) is None:
                return      # KWin says so twice; a second destroy would end the connection
            self.sources = {which: source for which, source in self.sources.items()
                            if source != number}
            self.client.send(number, _DESTROY)

    def _asked(self, number):
        which = next((which for which, source in self.sources.items() if source == number), None)
        if which is None:
            return
        if self.loan is not None:
            self.loan.asked(which)
        elif which in self._after and time.monotonic() - self._after[which][0] < BACKGROUND_S:
            self._after[which][1] += 1


def _hand_over(fd, data):
    try:
        with open(fd, 'wb') as pipe:
            pipe.write(data)
    except OSError:
        pass                        # the reader gave up
