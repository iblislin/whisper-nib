# Copyright 2026 Iblis Lin <iblis@apache.org>
# SPDX-License-Identifier: Apache-2.0
"""
The X11 clipboard for one paste (#263): lend it our text, know when the program in front has read it, and
only then put back what the user had. The same idea as win_clipboard.py (#256), and its names.

Before this, the old content went back a fixed 0.4 s after the key, so a program that was busy for longer
(an Electron one) pasted the user's OLD clipboard.

An X11 clipboard is not a store: the program that owns the selection is asked at every paste, by a window
of the program that pastes. So one thread of its own, with its own connection and an invisible window,
owns the selection and answers:

- `lend(text, saved)` takes the selection; `saved` is what goes back later.
- `Loan.key_is_next(window)`, the key, and `Loan.wait_read()` says whether the text was read.
- `Loan.give_back()` offers `saved` instead, only while the selection is still ours: what the user or
  another program copied meanwhile is newer and stays. The server itself refuses a late take-over.

WHO reads. The server tells the process of the asking window (X-Resource), or at least which windows
belong to one client. Unlike Windows, X11 asks us every time, so nobody has to be refused and nobody hides
the target: everybody gets the text, and only the program the key went to is the proof of the paste.
Clipboard managers and remote desktop clients read every new clipboard; who asked before the key, or is
known for it (MANAGERS), is not even a hint. Asking which types there are (TARGETS) is not reading.

What is lent or given back is served until somebody else copies; after that nobody asks us. It would end
with this program, so `text_to_leave()` lets the caller hand it to a tool that stays.

The rules of #197: every wait has a limit, and a call that gets no answer raises Busy. A large text goes
in pieces (INCR), ICCCM 2.7.2. No text ever gets into a message, a log line or an exception.
"""
import array
import os
import queue
import select
import threading
import time

from whisperwriter.win_clipboard import READ, UNREAD, UNSURE, Busy, Target, _Answer

# The longest a caller waits for the thread.
ANSWER_S = 2.0
# How often a Loan looks.
POLL_S = 0.005
# A program that has read the text may ask again (Chromium asks for several types): it is through when
# nobody has asked for so long, and we wait for that at most so long.
QUIET_S = 0.4
QUIET_TIMEOUT_S = 1.5
# Bytes in one request; every server takes at least 262,140. More goes in pieces.
PIECE = 200_000
# A receiver that asks for no more pieces is given up after this.
IDLE_S = 30.0
# Programs that read new clipboards and do not paste them: clipboard managers, remote desktops, virtual
# machines.
MANAGERS = frozenset({
    'copyq', 'klipper', 'plasmashell', 'parcellite', 'clipit', 'xfce4-clipman', 'gpaste-daemon', 'diodon',
    'greenclip', 'remmina', 'xfreerdp', 'vncviewer', 'spice-vdagent', 'VBoxClient', 'vmtoolsd'})
# A Chromium BROWSER reads the text at once when Ctrl+V comes, whatever its page does, and once more when
# the page pastes (measured 2026-12-23 with Chromium 159, tools/clipboard-probe/chromium_x11.py: 12 ms, and
# 1008 ms for a page that was busy for 1 s). So the first look proves nothing. Electron 45 and Firefox
# read only when the page pastes.
BROWSERS = frozenset({'chromium', 'chrome', 'brave', 'msedge', 'vivaldi-bin', 'opera'})
LOOKED = 'looked'


def text_content(text):
    """{target: (type, format, bytes)} of a plain text."""
    data = text.encode('utf-8', 'surrogatepass')
    content = {'UTF8_STRING': ('UTF8_STRING', 8, data)}
    for name in ('text/plain;charset=utf-8', 'text/plain'):
        content[name] = (name, 8, data)
    content['TEXT'] = ('UTF8_STRING', 8, data)
    try:
        content['STRING'] = ('STRING', 8, text.encode('latin-1'))       # what the type means
    except UnicodeEncodeError:
        pass
    return content


class Loan:
    """The clipboard while our text is on it."""

    def __init__(self, clipboard, text, saved, why):
        self._clipboard, self._api = clipboard, clipboard._x
        self.saved, self.why = saved, why       # a text, or None and the reason why not
        self.text = text                        # what is served now: ours, then `saved`
        self.content = text_content(text)
        self.key_at = None                      # when the key went out
        self.sent = False                       # the key was sent
        self.over = False                       # nobody waits for a reader any more
        self._target = Target(self._api, None)
        self._early = set()                     # who has read the text before the key
        self._names = {}                        # process -> its program (it may have ended since)
        self.readers = []                       # (process, when), after it
        self.asked_at = time.monotonic()        # the last request of any kind

    def asked(self, process, read):
        """On the clipboard's thread: `process` asked for something; `read`: and got the text."""
        self.asked_at = time.monotonic()
        if not read or self.over:
            return
        self._names[process] = self._api.name_of(process)
        if self.key_at is None:
            self._early.add(process)
        else:
            self.readers.append((process, self.asked_at))

    def ours(self):
        """Nobody has put anything else on the clipboard, nor have we."""
        return self._clipboard.holds(self)

    def key_is_next(self, target=None):
        """The paste key goes out now, to the window `target`."""
        self._clipboard._ask(self._clipboard._key_is_next, self, target)

    def verdict(self):
        """READ: the target has the text. LOOKED: it has only had its first look (BROWSERS). UNSURE:
        somebody has it who may work for the target, or the target took it before the key already.
        UNREAD: neither."""
        readers = [process for process, _when in list(self.readers)]
        by_target = [process for process in readers if self._target.has(process)]
        if by_target:
            return LOOKED if len(by_target) == 1 and self._names[by_target[0]] in BROWSERS else READ
        early = set(self._early)
        if any(self._target.has(process) for process in early) or any(
                process not in early and not self._is_manager(process) for process in readers):
            return UNSURE
        return UNREAD

    def wait_read(self, seconds):
        """Was the text read since key_is_next()? Waits at most `seconds` after the key for the program
        it went to, and then until that is through. Ends at once when something else is there."""
        end = self.key_at + seconds
        while (verdict := self.verdict()) != READ and time.monotonic() < end and self.ours():
            time.sleep(POLL_S)
        if verdict != UNREAD:
            end = time.monotonic() + QUIET_TIMEOUT_S
            while self.ours() and time.monotonic() < min(end, self.asked_at + QUIET_S):
                time.sleep(POLL_S)
        return verdict

    def reader(self):
        """(program, seconds after the key) of the reader that decided verdict(), its last time; or None."""
        for process, when in sorted(reversed(list(self.readers)), key=lambda each: not self._target.has(each[0])):
            if self._target.has(process) or not self._is_manager(process):
                return self._names[process], when - self.key_at
        return None

    def _is_manager(self, process):
        return process == os.getpid() or self._names[process] in MANAGERS

    def give_back(self):
        """Put the old content back, unless the clipboard has got another one; whether it was."""
        return self._clipboard._ask(self._clipboard._give_back, self)


class Clipboard:
    """The thread. `api`: makes the connection, on that thread."""

    def __init__(self, api=None):
        self._make = api or X11
        self._x = self._thread = None
        self._jobs, self._start = queue.SimpleQueue(), threading.Lock()
        self._loan = None               # replaced on the clipboard's thread only
        self._owner = False

    # -- the interface ---------------------------------------------------------------------------

    def loan(self):
        """The last Loan while the clipboard is still ours, given back or not; else None."""
        return self._loan if self._owner else None

    def holds(self, loan):
        return self.loan() is loan

    def lend(self, text, saved, why=''):
        """Offer `text`; the Loan. Raises Busy when the clipboard cannot be had."""
        return self._ask(self._lend, text, saved, why)

    def text_to_leave(self):
        """What should be on the clipboard once this program has ended; None: it is not ours."""
        loan = self.loan()
        if loan is None:
            return None
        return loan.saved if loan.saved is not None and loan.sent and loan.verdict() == READ else loan.text

    def wait_for_the_last(self, seconds):
        """Until the program the last key went to has read its text, or the wait for it is over (at most
        `seconds` after that key): it would paste the next text twice."""
        while ((loan := self.loan()) is not None and loan.key_at is not None and loan.sent
               and not loan.over and loan.verdict() in (UNREAD, LOOKED)
               and time.monotonic() < loan.key_at + seconds):
            time.sleep(POLL_S)

    # -- the thread ------------------------------------------------------------------------------

    def _ask(self, work, *arguments):
        """work(given_up, *arguments) on the thread; its value, or its exception, or Busy."""
        answer = _Answer()
        with self._start:
            if self._thread is None or not self._thread.is_alive():
                self._jobs, ready = queue.SimpleQueue(), threading.Event()
                self._x = None
                self._thread = threading.Thread(target=self._run, args=(self._jobs, ready), daemon=True,
                                                name='x11-clipboard')
                self._thread.start()
                ready.wait(ANSWER_S)
            if self._x is None:
                raise Busy('there is no connection to the X server')
            self._jobs.put((work, arguments, answer))
            self._x.wake()
        if not answer.done.wait(ANSWER_S) and answer.give_up():
            raise Busy(f'the X server gave no answer within {ANSWER_S:g} s')
        answer.done.wait()
        if answer.error is not None:
            raise answer.error
        return answer.value

    def _run(self, jobs, ready):
        x = None
        try:
            x = self._make(self._asked, self._lost)
            self._x = x
            ready.set()
            while True:
                x.serve()               # until wake()
                self._run_jobs(jobs)
        except Exception:               # the X server went away, and the clipboard with it
            pass
        finally:
            self._owner = False
            ready.set()
            if x is not None:
                x.close()

    @staticmethod
    def _run_jobs(jobs):
        while True:
            try:
                work, arguments, answer = jobs.get_nowait()
            except queue.Empty:
                return
            if not answer.wanted():
                continue
            try:
                answer.finish(value=work(answer.given_up, *arguments))
            except Busy as error:
                answer.finish(error=error)
            except Exception as error:
                answer.finish(error=Busy(f'the X server refused ({type(error).__name__})'))
                raise

    # -- on the thread ---------------------------------------------------------------------------

    def _asked(self, target, process):
        """`process` wants `target`: its (type, format, bytes); TARGETS: None, and it is only noted."""
        found = self._loan.content.get(target)
        self._loan.asked(process, found is not None)
        return found

    def _lost(self):
        self._owner = False

    def _lend(self, given_up, text, saved, why):
        loan = Loan(self, text, saved, why)
        if given_up():
            return None
        if not self._x.take(loan.content):
            raise Busy('another program keeps the clipboard')
        self._loan, self._owner = loan, True
        return loan

    def _key_is_next(self, _given_up, loan, target):
        loan._target = Target(self._x, target)
        loan.key_at = loan.asked_at = time.monotonic()

    def _give_back(self, given_up, loan):
        if given_up() or not self.holds(loan) or loan.saved is None:
            return False
        content = text_content(loan.saved)
        if not self._x.take_again(content):
            self._owner = False
            return False
        loan.text, loan.content = loan.saved, content
        return True


class X11:
    """The connection, made and used on the clipboard's thread; wake() and
    what Target asks for a process from any thread.

    asked(target, process): the content for a request; lost(): somebody else owns the clipboard."""

    def __init__(self, asked, lost):
        from Xlib import X, Xatom, display
        from Xlib.protocol import event
        self.X, self.Xatom, self._events = X, Xatom, event
        self._asked, self._lost = asked, lost
        self._display = display.Display()
        self._display.set_error_handler(lambda *_: None)    # a program that closed its window meanwhile
        self._window = self._display.screen().root.create_window(
            -10, -10, 1, 1, 0, X.CopyFromParent, event_mask=X.PropertyChangeMask)
        self._clipboard, self._incr = self._atom('CLIPBOARD'), self._atom('INCR')
        self._targets, self._timestamp = self._atom('TARGETS'), self._atom('TIMESTAMP')
        self._sending = {}          # (window, property) -> [type, format, what is left, idle since]
        self._types, self._since = (), 0
        self._wakes, self._wake = os.pipe()

    def _atom(self, name):
        return self._display.intern_atom(name)

    def close(self):
        # (not the pipe: a wake() may be on its way, and would write into somebody else's file)
        try:
            self._display.close()
        except Exception:
            pass

    def wake(self):
        os.write(self._wake, b'.')

    # -- the selection ---------------------------------------------------------------------------

    def _event(self, seconds, also=()):
        """The next event; None after `seconds`, or when one of `also` can be read."""
        self._display.flush()       # it may read events too, so they are looked for only after it
        if not self._display.pending_events():
            ready = select.select([self._display.fileno(), *also], [], [], seconds)[0]
            if not ready or ready[0] in also or not self._display.pending_events():
                return None
        return self._display.next_event()

    def _own(self, moment):
        self._window.set_selection_owner(self._clipboard, moment)
        return self._display.get_selection_owner(self._clipboard) == self._window

    def take(self, content):
        """Own the selection from now on; whether it worked."""
        # ICCCM 2.1: the time of the change is the server's, which a change of a property tells
        self._window.change_property(self._targets, self.Xatom.ATOM, 32, [])
        end = time.monotonic() + ANSWER_S / 2
        while (left := end - time.monotonic()) > 0:
            event = self._event(left)
            if event is None:
                continue
            if event.type == self.X.PropertyNotify and event.window == self._window:
                self._since, self._types = event.time, tuple(content)
                return self._own(self._since)
            self._handle(event)
        return False

    def take_again(self, content):
        """The same with another content, for those who keep a copy of the last one. The time given is
        next to that of take(), so that the server refuses when anybody has copied since."""
        if not self._own(self._since + 1):
            return False
        self._since, self._types = self._since + 1, tuple(content)
        return True

    def serve(self):
        """Answer requests until wake()."""
        while True:
            event = self._event(IDLE_S if self._sending else None, also=(self._wakes,))
            now = time.monotonic()
            self._sending = {to: rest for to, rest in self._sending.items() if now - rest[3] < IDLE_S}
            if event is not None:
                self._handle(event)
            elif select.select([self._wakes], [], [], 0)[0]:
                os.read(self._wakes, 4096)
                return

    def _handle(self, event):
        if event.type == self.X.SelectionClear:
            # (one that was on its way when we took the selection again says nothing)
            if self._display.get_selection_owner(self._clipboard) != self._window:
                self._lost()
        elif event.type == self.X.SelectionRequest:
            self._answer(event)
        elif event.type == self.X.PropertyNotify and event.state == self.X.PropertyDelete:
            self._next_piece(event.window, event.atom)

    def _write(self, window, prop, kind, size, data):
        window.change_property(prop, kind, size, data if size == 8 else array.array('I', data))

    def _answer(self, request):
        window, prop = request.requestor, request.property or request.target    # (an old client's 0)
        found = self._asked(self._display.get_atom_name(request.target), self.process_of(window.id))
        if request.target == self._targets:
            names = [self._targets, self._timestamp, *(self._atom(name) for name in self._types)]
            self._write(window, prop, self.Xatom.ATOM, 32, names)
        elif request.target == self._timestamp:
            self._write(window, prop, self.Xatom.INTEGER, 32, [self._since])
        elif found is None:
            prop = self.X.NONE
        else:
            kind, size, data = self._atom(found[0]), *found[1:]
            if len(data) <= PIECE:
                self._write(window, prop, kind, size, data)
            else:
                window.change_attributes(event_mask=self.X.PropertyChangeMask)
                self._write(window, prop, self._incr, 32, [len(data)])
                self._sending[window.id, prop] = [kind, size, memoryview(data), time.monotonic()]
        window.send_event(self._events.SelectionNotify(
            time=request.time, requestor=window, selection=request.selection, target=request.target,
            property=prop))
        self._display.flush()

    def _next_piece(self, window, prop):
        rest = self._sending.get((window.id, prop))
        if rest is None:
            return
        kind, size, data, _since = rest
        self._write(window, prop, kind, size, bytes(data[:PIECE]))
        if data:
            self._sending[window.id, prop] = [kind, size, data[PIECE:], time.monotonic()]
        else:                       # the empty piece was the last
            del self._sending[window.id, prop]
        self._display.flush()

    # -- who is who: what Target asks ------------------------------------------------------------

    def process_of(self, window):
        """The process of the client that made `window`. Where the server cannot tell (a program on
        another computer): a negative number, the same for every window of that client."""
        from Xlib.ext import res
        client = int(window) & ~self._display.display.info.resource_id_mask
        try:
            answer = self._display.res_query_client_ids(
                [{'client': int(window), 'mask': res.LocalClientPIDMask}])
            for each in answer.ids:
                if each.value:
                    return int(each.value[0])
        except Exception:           # no such extension, or the window is gone
            pass
        return -client

    def processes_of(self, window):
        """The processes of a window and of the windows inside it."""
        number = int(window)
        found = {self.process_of(number)}
        try:
            children = self._display.create_resource_object('window', number).query_tree().children
        except Exception:
            children = ()
        mask = ~self._display.display.info.resource_id_mask
        return found | {self.process_of(child.id)
                        for child in {each.id & mask: each for each in children}.values()}

    @staticmethod
    def _file_of(process):
        try:
            return os.readlink(f'/proc/{process}/exe').removesuffix(' (deleted)') if process > 0 else ''
        except OSError:
            return ''

    def program_of(self, process):
        """For Target, to which two processes of one program file are one program. Here that is so only
        in Wine, where one process has the clipboard for all; two Electron or Python programs share a
        file and nothing else."""
        path = self._file_of(process)
        return path if os.path.basename(path).startswith('wine') else None

    def parent_of(self, process):
        """An X11 program reads for itself, and what a file manager started is any program."""

    def class_of(self, window):
        """(Only Windows has programs without a name.)"""
        return ''

    def name_of(self, process):
        return os.path.basename(self._file_of(process)) or 'an unknown program'
