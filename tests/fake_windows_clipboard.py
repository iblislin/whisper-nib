# Copyright 2026 Iblis Lin <iblis@apache.org>
# SPDX-License-Identifier: Apache-2.0
"""
The clipboard of a Windows computer, for tests on any system (#256): it stands in for
whisperwriter.win_clipboard.Win32 and plays the other programs.

It keeps the rules of the real one that matter: Windows asks the owner's window for an offered text at
every read until it gets it, and then never again; it says whose window has the clipboard open, if
that program named one; a program that finds the clipboard open gets nothing.

A window is a number, and the process of window n is n * 10.
"""
import collections
import threading
import time

from whisperwriter.win_clipboard import CF_UNICODETEXT, READ, TooLarge, encode

OURS, WORD, MANAGER, RDPCLIP, SERVICE = 1, 2, 3, 4, 5
ERROR_CLIPBOARD_NOT_OPEN = 1418
PROGRAMS = {WORD: 'WINWORD.EXE', MANAGER: 'Ditto.exe', RDPCLIP: 'rdpclip.exe', SERVICE: 'svchost.exe'}


class RecordingClipboard:
    """In place of input_simulation._windows_clipboard where only the order of the steps matters:
    every change of the clipboard is ('copy', text) in `events`, as it was with pyperclip. `verdict`:
    what wait_read() finds. It is its own Loan."""

    def __init__(self, events, saved='OLD', verdict=READ):
        self.events, self.saved, self.verdict = events, saved, verdict

    def lend(self, text):
        self.events.append(('copy', text))
        return self

    put = lend

    def give_back(self):
        self.events.append(('copy', self.saved))
        return True

    def keep(self):
        return True

    ours = keep
    lost = viewer = crowded = False

    def goes_to_viewer(self, window):
        return False

    def read_ahead(self):
        pass

    forget = read_ahead

    def free(self, seconds):
        return True

    can_open = free

    def wait_read(self, seconds, sure=True):
        return self.verdict

    def line(self, there, since_key=False):
        return f'Clipboard: {there}.'

    def pause_before_key(self, hold):
        pass

    key_is_next = pause_before_key


class FakeWindows:
    """`text`: what the user has on the clipboard. Give the object to Clipboard as its `api`."""

    def __init__(self, text='OLD'):
        self.formats, self.owned_by, self.opened = {CF_UNICODETEXT: encode(text)}, None, None
        self.made = 0               # windows of ours that write; they are 101, 102 ...
        self.living = set()         # and those of them that are not destroyed
        self.owned = set()          # and those that have owned the clipboard at some time
        self.damage = []            # what would damage the memory on a real Windows (#372): end() looks
        self.lock = threading.RLock()
        self.wakes = threading.Semaphore(0)
        self.over = False
        self.programs = dict(PROGRAMS)
        self.inside, self.parents = {}, {}      # window -> the windows in it; process -> who started it
        self.classes, self.files = {}, set()    # window -> its class; the files that is_file() finds
        self.noticed = None         # tells the Clipboard of a change; None until it listens
        self.hang = None            # an Event: EmptyClipboard waits for it, as for an owner that hangs
        self.on_change = None       # called after every change of the clipboard
        self.closed_with = []       # the text there each time we closed it: what others could see
        self.sent = collections.deque()     # messages on their way to our thread: functions
        self.names, self.number = {}, 1    # names of registered formats; the sequence number
        self.reads = []             # every format we read
        self.refused = set()        # formats Windows does not take from us
        self.openings = 0           # how often somebody has opened it
        self.errors = []            # what an owner's SetClipboardData failed with

    # -- as Win32 ---------------------------------------------------------------------------------

    def __call__(self, asked, run_jobs, noticed, interrupted):
        self.asked, self.run_jobs, self.noticed, self.interrupted = asked, run_jobs, noticed, interrupted
        return self

    def loop(self):
        while not self.over:
            self.wakes.acquire()
            self.receive()
            self.run_jobs()

    def wake(self):
        self.wakes.release()

    def interrupt(self):
        self.send(self.interrupted)

    def send(self, message):
        self.sent.append(message)
        self.wakes.release()

    def receive(self):
        """Windows hands over what was sent to our thread, also while it waits for another program."""
        while self.sent:
            self.sent.pop()()

    def slow(self, data, go_on, busy=False):
        """A format whose owner gives it only after `go_on`. `busy`: until then the owner's thread answers
        nothing else either, so nobody can take the clipboard from it."""
        def make():
            if busy:
                self.hang = go_on
            while not go_on.wait(0.002):
                self.receive()
            return data
        return make

    def wait(self, done, seconds):
        return done.wait(seconds)

    def rest(self, seconds):
        self.receive()
        time.sleep(seconds)

    def new_window(self):
        self.made += 1
        self.living.add(100 + self.made)
        return 100 + self.made

    def destroy(self, window):
        # #372: while another thread of our own process reads the clipboard, this damages the memory (0xc0000374).
        # Nobody can when we have it open ourselves.
        if window in self.owned and self.opened != OURS:
            self.damage.append(window)
        self.living.remove(window)
        if self.owned_by == window:         # the clipboard keeps its data, but not what was only offered
            self.owned_by = None
            self.formats = {number: data for number, data in self.formats.items() if data is not None}

    def open(self, window):
        with self.lock:
            if self.opened is not None:
                return False
            self.opened, self.changed = window or OURS, False
            self.openings += 1
            return True

    def close(self):
        self.opened = None
        if self.changed:
            self.closed_with.append(self.text())
            self.noticed()
            if self.on_change is not None:
                self.on_change()

    def empty(self):
        if self.hang is not None:
            self.hang.wait(30)
        self.formats, self.owned_by, self.changed = {}, self.opened, True
        self.owned.add(self.opened)
        self.number += 1

    def offer_text(self):
        self.formats[CF_UNICODETEXT] = None

    def sequence(self):
        return self.number

    def listed(self):
        return [(number, self.names.get(number, '')) for number in self.formats]

    def read(self, number, most, still_open):
        opening = self.openings
        data = self.promised(number)
        self.reads.append(number)
        if still_open() and (self.opened is None or self.openings != opening):
            self.damage.append(f'the handle of format {number}, used after the clipboard was closed')
        if not still_open():
            return None
        if data is not None and len(data) > most:
            raise TooLarge
        return data

    def promised(self, number):
        """GetClipboardData: the bytes of a format, which its owner may make only now. When the one who
        asked has closed the clipboard meanwhile, they are refused, the asker gets nothing, and the format stays
        promised: the next one asks the owner again (measured on Windows, 2026-12-24)."""
        data, opening = self.formats[number], self.openings
        if callable(data):
            data = data()
            if self.opened is None or self.openings != opening:
                self.errors.append(ERROR_CLIPBOARD_NOT_OPEN)
                return None
            if data is not None:
                self.formats[number] = data
        return data

    def write(self, formats):
        self.formats.update({number: data for number, data in formats.items() if number not in self.refused})
        return not self.refused & set(formats)

    def mark(self):
        """(What the two marks do: test_windows_clipboard_history.py.)"""
        assert self.opened is not None, 'the clipboard is not open'
        return True

    def owner(self):
        return self.owned_by

    nameless = False            # has the one who has it open named no window

    def open_window(self):
        return None if self.nameless else self.opened

    def process_of(self, window):
        return int(window) * 10

    def program_of(self, process):
        name = self.programs.get(process // 10)
        return 'C:\\Programs\\' + name if name else None

    def processes_of(self, window):
        return {self.process_of(each) for each in (window, *self.inside.get(int(window), ()))}

    def classes_of(self, window):
        return {self.classes.get(int(each), '') for each in (window, *self.inside.get(int(window), ()))}

    def is_file(self, name):
        return name in self.files

    def parent_of(self, process):
        return self.parents.get(process)

    # -- the other programs -----------------------------------------------------------------------

    def paste(self, window, named=True, open_for=0.01):
        """The program of `window` reads the text once: the text; None when the clipboard is open in
        other hands; '' when there is no text or it was refused."""
        with self.lock:
            if self.opened is not None:
                return None
            self.opened, self.nameless = window, not named
            self.openings += 1
        try:
            if callable(self.formats.get(CF_UNICODETEXT)):
                self.promised(CF_UNICODETEXT)
            elif self.formats.get(CF_UNICODETEXT, b'') is None:
                text = self.asked(window * 10 if named else None)
                if text is not None:
                    self.formats[CF_UNICODETEXT] = encode(text)
                    self.number += 1        # "not incremented until the changes are rendered"
            time.sleep(open_for)
            return self.text() or ''
        finally:
            self.opened, self.nameless = None, False

    def copy(self, text):
        """The user copies something in another program."""
        self.copy_all({CF_UNICODETEXT: encode(text)})

    def copy_all(self, formats, names=None):
        """The same in several formats: {number: bytes, None (offered, never given) or a function that
        makes the bytes when somebody asks}."""
        self.formats, self.owned_by, self.names =dict(formats), WORD, dict(names or {})
        self.number += 1
        if self.noticed is not None:
            self.noticed()

    def text(self):
        """The text that is there; None: nothing, or only offered."""
        data = self.formats.get(CF_UNICODETEXT)
        return data.decode('utf-16-le', 'surrogatepass')[:-1] if data and not callable(data) else None

    def end(self, clipboard):
        """Stop `clipboard`'s thread (a test's cleanup)."""
        if self.hang is not None:
            self.hang.set()
        self.over = True
        self.wake()
        if clipboard._thread is not None:
            clipboard._thread.join(10)
            assert not clipboard._thread.is_alive()
        # (#372; a number: a window that owned the clipboard, destroyed while others could read)
        assert not self.damage, f'this damages the memory: {self.damage}'

    def left_behind(self):
        """What of ours Windows would still have to ask (#278): windows that live or own the clipboard."""
        return self.living | ({self.owned_by} if (self.owned_by or 0) > 100 else set())
