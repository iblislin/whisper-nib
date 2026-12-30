# Copyright 2026 Iblis Lin <iblis@apache.org>
# SPDX-License-Identifier: Apache-2.0
"""
The X11 clipboard for one paste (#263): lend it our text, know when the program in front has read it, and
only then put back what the user had. The same idea as win_clipboard.py (#256), and its names. What the
user had, read by x11_clipboard.py, may be any content (#257).

Before this, the old content went back a fixed 0.4 s after the key, so a program that was busy for longer
(an Electron one) pasted the user's OLD clipboard.

An X11 clipboard is not a store: the program that owns the selection is asked at every paste, by a window
of the program that pastes. So one thread of its own, with its own connection and an invisible window,
owns the selection and answers. It is the only owner this program has:

- `lend(text, saved)` takes the selection; `saved` is what goes back later: a text, a content of
  x11_clipboard.read(), None (the clipboard was empty, and will be again) or LOST (it cannot go back).
- `Loan.key_is_next(window)`, the key, and `Loan.wait_read()` says whether the text was read.
- `Loan.give_back()` offers `saved` instead, only while the selection is still ours: what the user or
  another program copied meanwhile is newer and stays. The server itself refuses a late take-over.

WHO reads. The server tells the process of the asking window (X-Resource), or at least which windows
belong to one client. Unlike Windows, X11 asks us every time, so nobody has to be refused and nobody hides
the target: everybody gets the text, and only the program the key went to is the proof of the paste.
Clipboard managers and remote desktop clients read every new clipboard; who asked before the key, or is
known for it (MANAGERS), is not even a hint. Asking which types there are (TARGETS) is not reading.

A dictation is never the user's content. The Loan stays known after the paste, so that the next one takes
over its `saved` and does not read our text for it. And a remote desktop client or a clipboard manager may
take the selection to offer the same text itself: that echo is not a newer copy (`Clipboard.echo()`), and
the old content goes back all the same.

What is lent or given back is served until somebody else copies; after that nobody asks us. It would end
with this program, so an old content that is plain text goes on to a tool that stays (xclip, xsel) as soon
as it is back: `Clipboard.hand_over()`. We stay the owner only of what such a tool cannot hold, several
types at once, of a dictation that has to stay, and of an empty clipboard, which others would fill with the
dictation (`_give_back()`); `text_to_leave()` is for the end of the program.

The rules of #197: every wait has a limit, and a call that gets no answer raises Busy. A large content goes
in pieces (INCR), ICCCM 2.7.2. No text ever gets into a message, a log line or an exception.
"""
import array
import os
import queue
import select
import threading
import time

from whispernib import x11_clipboard
from whispernib.clipboard_types import LOST
from whispernib.win_clipboard import READ, UNREAD, UNSURE, Busy, Target, _Answer

# The longest a caller waits for the thread.
ANSWER_S = 2.0
# How often a Loan looks.
POLL_S = 0.005
# A program that has read the text may ask again (Chromium asks for several types): it is through when
# nobody has asked for so long, and we wait for that at most so long.
QUIET_S = 0.4
QUIET_TIMEOUT_S = 1.5
# So long after the paste a text like ours in another program's hands is an echo, and no copy of the
# user's. guard() looks out for one that comes after the old content has gone back.
ECHO_S = 10.0
GUARD_S = 3.0
# So long such a program may take to hand its text over. Later, it is taken for a copy of the user's, and what
# the user had is lost. 0.5 s was too short on a busy computer. Nobody waits for it after the paste; before the
# next one a dictation waits, and the clipboard is read once more anyway (X11Route.read_selections). The GUI
# thread, which pastes a correction, gives it less: the window stands still meanwhile.
ECHO_READ_S = 2.0
ECHO_FIRST_READ_S = 1.0
ECHO_GUI_READ_S = 0.5
# So often a paste puts its text back while it waits, when somebody empties the clipboard (#301). A program
# that empties it each time is not fought any longer.
EMPTIED_TIMES = 3
# The window of another computer may leave out a text that comes so soon after the one before: Remmina 1.4.39 does for
# 1 s in a VNC session (#299; with 1.2 s none of 10 was left out, docs/clipboard-programs.md).
SENT_ON_S = 1.2
# Bytes in one request; every server takes at least 262,140. More goes in pieces.
PIECE = 200_000
# A receiver that asks for no more pieces is given up after this.
IDLE_S = 30.0
# Programs that read new clipboards and do not paste them: clipboard managers, remote desktops, virtual
# machines. The names are those of the program files (/proc/<pid>/exe), which a distribution may change.
# Most of them read at once, before the key, and count for nothing anyway; the names matter for one that
# asks now and then: autocutsel every 0.5 s, x11vnc every 1 to 2 s. Without its name its reading was taken
# for the paste (5 and 10 of 10 pastes that no program took; docs/clipboard-programs.md). A new name needs
# to have been seen there reading by itself, or its source quoted. Never one that can be the program in
# front: gnome-shell, Xwayland, xclip, python3.
MANAGERS = frozenset({
    'copyq', 'klipper', 'plasmashell', 'parcellite', 'clipit', 'xfce4-clipman', 'gpaste-daemon', 'diodon',
    'greenclip', 'remmina', 'xfreerdp', 'vncviewer', 'spice-vdagent', 'VBoxClient', 'vmtoolsd',
    # seen on 2026-12-24 (tools/clipboard-probe/x11_managers.py)
    'autocutsel', 'x11vnc', 'krfb', 'kdeconnectd', 'qlipper', 'clipcatd', 'krdc', 'gnome-connections',
    # Debian's names for clipit, xfreerdp and vncviewer
    'clipit.real', 'xfreerdp3', 'xtigervncviewer'})
# A Chromium BROWSER reads the text at once when Ctrl+V comes, whatever its page does, and once more when
# the page pastes (measured 2026-12-23 with Chromium 159, tools/clipboard-probe/chromium_x11.py: 12 ms, and
# 1008 ms for a page that was busy for 1 s). So the first look proves nothing. Electron 45 and Firefox
# read only when the page pastes.
BROWSERS = frozenset({'chromium', 'chrome', 'brave', 'msedge', 'vivaldi-bin', 'opera'})
LOOKED = 'looked'


class Newer(Busy):
    """Somebody has copied since the old content was read (Clipboard.lend)."""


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


def _same_text(found, text):
    """Is the text `found` (LOST, None: there is none) the same as `text`? Line ends may have changed."""
    return (found is not None and found is not LOST
            and found.replace('\r\n', '\n').rstrip() == text.replace('\r\n', '\n').rstrip())


class Loan:
    """The clipboard while our text is on it."""

    def __init__(self, clipboard, text, saved, why):
        self._clipboard, self._api = clipboard, clipboard._x
        self.saved, self.why = saved, why       # what was there, and for LOST the reason
        self.dictated = text
        self.content = text_content(text)       # what is served now: ours, then `saved`
        self.back = False                       # `saved` is served, or the clipboard is empty again
        self.told = False                       # the user knows that `saved` is LOST
        self.emptied = 0                        # how often take_again() had to put the text back
        self.key_at = None                      # when the key went out
        self.lent_at = time.monotonic()
        self.before_at = None                   # when the clipboard last changed before that; None: not known
        self.sent = False                      # the key was sent
        self.over = False                       # nobody waits for a reader any more
        self.left = False                       # the program ends, and the text stays there (Clipboard.leave())
        self._target = Target(self._api, None)
        self._early = set()                     # who has read the text before the key
        self._took = set()                      # who has had the clipboard since (Clipboard.echo())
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

    def follows(self, before):
        """This Loan takes the place of `before` in the same paste, whose key has not gone out yet: who has read
        the text there has read it before the key (#301)."""
        self._early |= before._early

    def offer_again(self, target):
        """Before the key: when the program in front has read the text already, it reads each new clipboard, to send
        it on. It may have left this one out, because it came too soon after the one before (SENT_ON_S). So offer the
        text once more when that time is over; whether that was done. Nobody else waits, and nobody has to be known
        by name."""
        if not self._early or self.before_at is not None and self.lent_at - self.before_at >= SENT_ON_S:
            return False
        front = self._clipboard._ask(lambda _given_up: Target(self._api, target))
        if not any(front.has(process) for process in list(self._early)):
            return False
        end = (self.before_at or self.lent_at) + SENT_ON_S
        while self.ours() and not self.left and time.monotonic() < end:
            time.sleep(POLL_S * 10)
        return self._clipboard._ask(self._clipboard._offer_again, self)

    def key_is_next(self, target=None):
        """The paste key goes out now, to the window `target`."""
        self._clipboard._ask(self._clipboard._key_is_next, self, target)

    def key_came_late(self, at):
        """The key of key_is_next() went out only `at` (#405). Who has read the text until now is no proof that
        the target has it; when it was the target itself, verdict() is UNSURE and nobody waits for it."""
        if self.key_at is None:
            return
        readers, self.readers = self.readers, []
        self._early.update(process for process, _when in readers)
        self.key_at, self.sent = at, True

    def verdict(self):
        """READ: the target has the text. LOOKED: it has only had its first look (BROWSERS). UNSURE:
        somebody has it who may work for the target, or the target took it before the key already.
        UNREAD: neither.

        Programs behind one ssh are one process here, so there a manager that took our text over hides the paste of
        a Vim beside it, and the user is told "not pasted" (the text stays). A manager that reads with one process
        and offers with another (a script around xclip or xsel) is not found, and the text can go without a word."""
        readers = [process for process, _when in list(self.readers)]
        if self._clipboard.anybody:
            return READ if any(not self._is_manager(process) for process in readers) else UNREAD
        by_target = [process for process in readers if self._target.has(process)]
        if by_target:
            return LOOKED if len(by_target) == 1 and self._names[by_target[0]] in BROWSERS else READ
        early = set(self._early)
        if self.emptied:            # who took the text over read it for that, and it is gone from there (#302)
            readers = [process for process in readers if process not in self._took]
        if any(self._target.has(process) for process in early) or any(
                process not in early and not self._is_manager(process) for process in readers):
            return UNSURE
        return UNREAD

    def was_read(self):
        return self.verdict() == READ

    @property
    def followed(self):
        """The next text of ours has taken its place."""
        return self._clipboard.last() is not self

    def first_read(self):
        return self.readers[0][1] if self.was_read() else None

    def wait_read(self, seconds):
        """Was the text read since key_is_next()? Waits at most `seconds` after the key for the program
        it went to, and then until that is through. Ends at once when something newer is there. Whoever
        echoes our text answers for it too, so UNREAD becomes UNSURE then. When the clipboard was only
        emptied, whoever had it, the text is put there again for the program that has yet to read it
        (#301). From then on an echo excuses nothing: there may be no old content to make room for, and the
        text would go without a word."""
        end, echo = self.key_at + seconds, False
        while (verdict := self.verdict()) != READ and time.monotonic() < end and not self.left:
            if not self.ours() and (not echo or self._clipboard.is_empty()):
                if self._clipboard.echo(self) is not None:
                    echo = True
                    continue
                echo = False
                if self.emptied >= EMPTIED_TIMES or not self.take_again():
                    return self.verdict()       # (it may have been read right before it was replaced)
            time.sleep(POLL_S * 10 if echo else POLL_S)     # (is_empty() asks the server)
        if verdict != UNREAD:
            end = time.monotonic() + QUIET_TIMEOUT_S
            while self.ours() and time.monotonic() < min(end, self.asked_at + QUIET_S):
                time.sleep(POLL_S)
        return UNSURE if echo and verdict == UNREAD and not self.emptied else verdict

    def take_again(self):
        """When nobody owns the clipboard: put our text there again; whether that was done. Nothing newer is
        lost then, and the server refuses when somebody copies meanwhile.

        A password manager empties it when its time is over (KeePassXC, #301). What it means to remove may
        be `saved`, so that does not go back any more. It does when the owner has only ended, as a clipboard
        manager can that had taken our text over (Clipboard.owner_ended())."""
        try:
            taken, ended = self._clipboard._ask(self._clipboard._take_again, self)
        except Busy:
            return False
        if not taken:
            return False
        if not ended:
            self.saved, self.why = None, ''
        self.emptied += 1
        return True

    def still_there(self):
        """Is our text on the clipboard, in our hands or in an echo's? Put there again when nothing is."""
        return self.ours() or self._clipboard.echo(self) is not None or self.take_again()

    def reader(self):
        """(program, seconds after the key) of the reader that decided verdict(), its last time; or None."""
        for process, when in sorted(reversed(list(self.readers)), key=lambda each: not self._target.has(each[0])):
            if self._target.has(process) or not self._is_manager(process):
                return self._names[process], when - self.key_at
        return None

    def _is_manager(self, process):
        return process == os.getpid() or self._names[process] in MANAGERS

    def give_back(self):
        """Put the old content back, unless the clipboard has got a newer one or it is LOST; whether it
        was."""
        if self.saved is LOST:
            return False
        if self.ours() and self._clipboard._ask(self._clipboard._give_back, self, None):
            return True
        for _ in range(3):              # (the owner may change while it is looked at)
            moment = self._clipboard.echo(self)
            if moment is None:
                return False
            if self._clipboard._ask(self._clipboard._give_back, self, moment):
                return True
        return False

    def guard(self, seconds):
        """After give_back(): an echo of our text that comes only now is put right, once; whether there was
        one. Ends when the next paste begins."""
        end, seen = time.monotonic() + seconds, None
        while time.monotonic() < end and self._clipboard.last() is self:
            # each new owner is looked at once: it may be the user, with a large copy
            if not self.ours() and (change := self._clipboard.changes()) != seen:
                seen = change
                if self._clipboard.echo(self) is not None and self.give_back():
                    return True
            time.sleep(POLL_S * 10)
        return False


class Clipboard:
    """The thread. `api`: makes the connection, on that thread. `anybody`: whoever reads after the key has
    pasted, because nobody can tell who it is (XWayland, #267: a Wayland program reads through the
    compositor, which reads every new text for itself too, before the key)."""

    def __init__(self, api=None, selection='CLIPBOARD', anybody=False):
        self._make = api or (lambda asked, lost: X11(asked, lost, selection))
        self._selection, self.anybody = selection, anybody
        self._x = self._thread = None
        self._jobs, self._start = queue.SimpleQueue(), threading.Lock()
        self._loan = None               # replaced on the clipboard's thread only
        self._owner = False
        self._handing = threading.Lock()        # no lend() while a tool is about to take the clipboard
        self._starting = threading.Lock()       # for the next three: hand_over() starts a tool, or leave() has it done
        self._left = False                      # leave() has given a text to somebody who starts a tool for it
        self._tool = None                       # the last one of hand_over()
        self._on_its_way = False                # it runs, and hand_over() still looks after it

    # -- the interface ---------------------------------------------------------------------------

    def last(self):
        """The last Loan, whoever has the clipboard now; or None."""
        return self._loan

    def loan(self):
        """The last Loan while the clipboard is still ours, given back or not; else None."""
        return self._loan if self._owner else None

    def holds(self, loan):
        return self.loan() is loan

    def moment(self):
        """The server's time now, for lend(); None when it cannot be had."""
        try:
            return self._ask(lambda _given_up: self._x.now())
        except Busy:
            return None

    def lend(self, text, saved, why='', since=None):
        """Offer `text`; the Loan. Raises Busy when the clipboard cannot be had. `since`: a moment() from
        before `saved` was read. When somebody has copied after it, Newer: read again (#353). It is the
        server that refuses, so nothing gets lost in between."""
        with self._handing:
            return self._ask(self._lend, text, saved, why, since)

    def hand_over(self, loan, start):
        """`loan` has given back a plain text: start(text) starts a tool that offers it from now on, and gives
        its process (None: there is no tool). Returns whether the tool has the clipboard; else we go on.

        A tool takes the clipboard whenever it gets to it, on a busy computer seconds later, and then from
        whatever is there: the next dictation, or what the user has copied. So one that is late, or that
        somebody else was faster than, is ended before anybody goes on. (Between our last look and the
        tool's taking it are a few ms in which a copy of the user's would be lost.)

        Never two tools for one text (#528): each takes the clipboard from the other, and that one ends by itself. When
        the program ends, leave() sees to the text, or leaves it to the tool that is on its way from here."""
        with self._handing:
            if not isinstance(loan.saved, str) or not self.holds(loan):
                return False
            with self._starting:
                if self._left:
                    return False
                tool = self._tool = start(loan.saved)
                self._on_its_way = tool is not None
            try:
                return tool is not None and self._look_after(tool, loan)
            finally:
                self._on_its_way = False

    def _look_after(self, tool, loan):
        """The rest of hand_over(): until `tool` has the clipboard, or is ended."""
        end = time.monotonic() + ANSWER_S
        while tool.poll() is None and time.monotonic() < end:
            owner = self._ask(lambda _given_up: self._x.owner())
            if owner == tool.pid or owner is not None and owner < 0:    # (< 0: the server names nobody)
                return True
            if owner != os.getpid():
                break                       # somebody has copied something newer
            time.sleep(POLL_S)
        tool.kill()
        tool.wait()
        # it may have had the clipboard at the very end; that is empty now
        moment, owner = self._ask(lambda _given_up: (self._x.now(), self._x.owner()))
        if owner is None:
            self._ask(self._give_back, loan, moment)
        return False

    def changes(self):
        """How often the clipboard has got an owner so far. (Not which window it is: the server gives the
        numbers of an ended program to the next one.)"""
        return self._x.changes

    def is_empty(self):
        """Nobody owns the clipboard. (True as well when nobody can tell.)"""
        try:
            return self._ask(lambda _given_up: self._x.owner() is None)
        except Busy:
            return True

    def owner_ended(self):
        """Nobody owns the clipboard, because the program that did has ended or closed its window. False when
        somebody emptied it, as a password manager does, and when the server does not say which."""
        try:
            return self._ask(lambda _given_up: self._x.owner() is None and self._x.owner_ended())
        except Busy:
            return False

    def echo_ended(self, loan):
        """The program that had the clipboard has ended, and so soon after the paste of `loan`, the last one, that it
        may have offered the text of it: then what that paste kept is still what the user had (#386)."""
        return loan is self._loan and self._in_echo_time(loan) and self.owner_ended()

    def is_gone(self, loan, found):
        """`found` was just read, it is the text of `loan`, the last one, and by now nobody has the clipboard. Then
        echo() finds nobody to look at, but it was an echo all the same (#386)."""
        return (loan is self._loan and self._in_echo_time(loan) and _same_text(found, loan.dictated)
                and self.is_empty())

    @staticmethod
    def _in_echo_time(loan):
        return time.monotonic() <= (loan.key_at or loan.lent_at) + ECHO_S

    def echo(self, loan, seconds=None, found=None):
        """Has another program than the target taken the clipboard to offer the text of `loan`, the last one?
        The time (the server's) at which that was so, for _give_back(); else None. It has `seconds`
        (ECHO_READ_S) to hand the text over, and only while it has the clipboard: whoever empties it meanwhile
        would else keep us waiting for nothing, and the program in front finds no text (#301). `found`: what
        somebody has read there already.

        Our own tool is no echo, and is not read: xclip dies when who asks it is gone before the answer, and with it
        what the user had, when the program ends right then (#528)."""
        end = time.monotonic() + (seconds or ECHO_READ_S)
        # (left: the tool that was started for it at the end offers it, or the old content)
        while loan is self._loan and not (loan.left or self._left) and self._in_echo_time(loan):
            try:
                moment, owner = self._ask(lambda _given_up: (self._x.now(), self._x.owner()))
            except Busy:
                return None
            if self._tool is not None and owner == self._tool.pid:
                return None
            if owner in (None, os.getpid()) or loan._target.has(owner):
                return None             # what is copied in the target or in our own window, the user copied
            loan._took.add(owner)
            if found is None:
                try:
                    found = x11_clipboard.read_text(end - time.monotonic(), self._selection, self.changes)
                except x11_clipboard.OwnerChanged:
                    if time.monotonic() < end:
                        continue        # the next owner may be an echo as well
                    return None
            if _same_text(found, loan.dictated):
                return moment
            if found is not LOST:       # it offers something else: it did not take our text over (#302)
                loan._took.discard(owner)
            return None
        return None

    def text_to_leave(self, read=False):
        """The text that should be on the clipboard once this program has ended; None: it is not ours, or
        there is none. `read`: somebody has read it, from the other selection of the same paste."""
        loan = self.loan()
        if loan is None:
            return None
        if loan.back or loan.saved is not LOST and loan.sent and (read or loan.verdict() == READ):
            return loan.saved if isinstance(loan.saved, str) else None
        return loan.dictated

    def leave(self, read=False):
        """The program ends: text_to_leave(), for a tool that stays. When that is the dictation, nothing of ours
        takes it off the clipboard any more. The end may take long, and the thread that waits for the reader
        would see the same text in the tool's hands, an echo, and put the old content over it (#380). It may be
        in the middle of that: so this is decided on the clipboard's thread, as _give_back() is. When there is
        nothing of ours, no connection is made for the answer. Nothing either when hand_over() has a tool on its way:
        that one stays, with the same text (#528)."""
        with self._starting:        # (as long as it takes to start a tool, which we need not do then)
            if self._on_its_way and self._tool.poll() is None or self.loan() is None:
                return None
            try:
                text = self._ask(self._leave, read)
            except Busy:
                text = self.text_to_leave(read)
            self._left = self._left or text is not None
            return text

    def _leave(self, _given_up, read):
        text, loan = self.text_to_leave(read), self.loan()
        if loan is not None and not loan.back and text == loan.dictated:
            loan.left = True
        return text

    def wait_for_the_last(self, seconds):
        """Until the program the last key went to has read its text, or the wait for it is over (at most
        `seconds` after that key): it would paste the next text twice."""
        while self.not_read_yet(seconds):
            time.sleep(POLL_S)

    def not_read_yet(self, seconds=ECHO_S):
        """Is the last key (not older than `seconds`) still on its way to a program that will read its text?"""
        loan = self._loan
        return (loan is not None and loan.key_at is not None and loan.sent
                and not loan.over and loan.verdict() in (UNREAD, LOOKED)
                and time.monotonic() < loan.key_at + seconds)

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

    def _lend(self, given_up, text, saved, why, since):
        loan = Loan(self, text, saved, why)
        if given_up():
            return None
        moment = self._x.now() if since is None else since
        loan.before_at = self._x.changed_at     # (whatever came after `moment` makes the server refuse)
        if not self._x.take(loan.content, moment):
            raise Busy('another program keeps the clipboard') if since is None else Newer('something was copied')
        self._loan, self._owner = loan, True
        return loan

    def _offer_again(self, given_up, loan):
        if given_up() or loan is not self._loan or loan.left or not self._owner or loan._api is not self._x:
            return False
        self._owner = self._x.take(loan.content, None)
        return self._owner

    def _take_again(self, given_up, loan):
        """(whether our text is there again, whether the owner before had ended)."""
        # (after a lost connection there is another _x: nobody has emptied anything then)
        if given_up() or loan is not self._loan or loan.back or loan.left or loan._api is not self._x:
            return False, False
        moment = self._x.now()          # first: a copy made after it makes the server refuse
        if self._x.owner() is not None:
            return False, False
        ended = self._x.owner_ended()   # before take(), which is the next change
        self._owner = self._x.take(loan.content, moment)
        return self._owner, ended

    def _key_is_next(self, _given_up, loan, target):
        loan._target = Target(self._x, target)
        loan.key_at = loan.asked_at = time.monotonic()

    def _give_back(self, given_up, loan, moment):
        """`moment`: when the clipboard was seen in the hands of an echo; None: it is ours. The server
        refuses when anybody has copied since."""
        if given_up() or loan is not self._loan or loan.left or moment is None and not self._owner:
            return False
        if loan.saved is None and self.anybody:     # (a compositor hands on what has an owner, types or not)
            self._owner = False
            loan.back = self._x.let_go(moment)
            return loan.back
        if loan.saved is None:
            # Empty, and we stay its owner: seven clipboard managers fill one that nobody owns, with the last text
            # they have read, which is the dictation (#298). Without a type there is nothing to read or to paste.
            content = {}
        else:
            content = text_content(loan.saved) if isinstance(loan.saved, str) else loan.saved
        self._owner = self._x.take(content, moment)
        if self._owner:
            loan.back, loan.content = True, content
        return self._owner


class X11(x11_clipboard.Selection):
    """The connection, made and used on the clipboard's thread; wake() and what Target asks for a process
    from any thread.

    asked(target, process): the content for a request; lost(): somebody else owns the clipboard."""

    def __init__(self, asked, lost, selection='CLIPBOARD'):
        from Xlib.ext import xfixes
        from Xlib.protocol import event, request
        super().__init__(selection)
        self._events, self._requests = event, request
        self._asked, self._lost = asked, lost
        self._targets, self._timestamp = self.atom('TARGETS'), self.atom('TIMESTAMP')
        self._sending = {}          # (window, property) -> [type, format, what is left, idle since]
        self._types, self._since = (), 0
        self._wakes, self._wake = os.pipe()
        self.changes, self._change = 0, None        # Clipboard.changes(); the number of its event
        self.changed_at = None                      # when we heard of the last of them
        self._set, self._ended = None, False        # owner_ended()
        if self.display.has_extension('XFIXES'):
            self.display.xfixes_query_version()
            self.display.xfixes_select_selection_input(
                self.window, self.clipboard,
                xfixes.XFixesSetSelectionOwnerNotifyMask | xfixes.XFixesSelectionWindowDestroyNotifyMask
                | xfixes.XFixesSelectionClientCloseNotifyMask)
            # one number for the three; the sub-code says which
            self._change, self._set = self.display.extension_event.SetSelectionOwnerNotify

    def close(self):
        # (not the pipe: a wake() may be on its way, and would write into somebody else's file)
        try:
            super().close()
        except Exception:
            pass

    def wake(self):
        os.write(self._wake, b'.')

    # -- the selection ---------------------------------------------------------------------------

    def owner(self):
        """The process that owns the clipboard, or None."""
        window = self.display.get_selection_owner(self.clipboard)
        return self.process_of(window.id) if window else None

    def owner_ended(self):
        """The last change of the clipboard was that its owner went away. (Asks for the time, for the notices
        that are on their way.)"""
        self.now()
        return self._ended

    def now(self):
        """The server's time (ICCCM 2.1: a change of a property tells it)."""
        self.window.change_property(self._targets, self.Xatom.ATOM, 32, [])
        end = time.monotonic() + ANSWER_S / 2
        while (left := end - time.monotonic()) > 0:
            event = self.event(left)
            if event is None:
                continue
            if event.type == self.X.PropertyNotify and event.window == self.window:
                return event.time
            self._handle(event)
        raise Busy('the X server does not tell the time')

    def take(self, content, moment):
        """Offer `content` from now on; whether it worked. `moment` None: the clipboard is ours, and the
        time given is next to that of the last take(). Either way the server refuses when anybody has
        copied since then."""
        moment = self._next_moment() if moment is None else moment
        self.window.set_selection_owner(self.clipboard, moment)
        if self.display.get_selection_owner(self.clipboard) != self.window:
            return False
        self._since, self._types = moment, tuple(content)
        return True

    def _next_moment(self):
        """The one after the last take(). Not before it has come: the server ignores a time ahead of its own.
        (It counts 32 bits of milliseconds, so "later" is "not the same", and 0 means now.)"""
        while self.now() == self._since:
            time.sleep(0.001)
        return (self._since + 1) & 0xFFFFFFFF or 1

    def let_go(self, moment):
        """Make the clipboard empty, by the same rule as take()."""
        self._requests.SetSelectionOwner(
            display=self.display.display, onerror=None, window=self.X.NONE, selection=self.clipboard,
            time=self._next_moment() if moment is None else moment)
        return not self.display.get_selection_owner(self.clipboard)

    def serve(self):
        """Answer requests until wake()."""
        while True:
            event = self.event(IDLE_S if self._sending else None, also=(self._wakes,))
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
            if self.display.get_selection_owner(self.clipboard) != self.window:
                self._lost()
        elif event.type == self._change:
            self._ended = event.sub_code != self._set
            if not self._ended:
                self.changes, self.changed_at = self.changes + 1, time.monotonic()
        elif event.type == self.X.SelectionRequest:
            self.answer(event)
        elif event.type == self.X.PropertyNotify and event.state == self.X.PropertyDelete:
            self._next_piece(event.window, event.atom)

    @staticmethod
    def _write(window, prop, kind, size, data):
        """`data`: bytes, or numbers for size 32."""
        window.change_property(prop, kind, size, data if size == 8 else array.array('I' if size == 32 else 'H', data))

    def answer(self, request):
        window, prop = request.requestor, request.property or request.target    # (an old client's 0)
        found = self._asked(self.display.get_atom_name(request.target), self.process_of(window.id))
        if request.target == self._targets:
            names = [self._targets, self._timestamp, *(self.atom(name) for name in self._types)]
            self._write(window, prop, self.Xatom.ATOM, 32, names)
        elif request.target == self._timestamp:
            self._write(window, prop, self.Xatom.INTEGER, 32, [self._since])
        elif found is None:
            prop = self.X.NONE
        else:
            kind, size, data = self.atom(found[0]), *found[1:]
            if len(data) <= PIECE:
                self._write(window, prop, kind, size, data)
            else:
                window.change_attributes(event_mask=self.X.PropertyChangeMask)
                self._write(window, prop, self.incr, 32, [len(data)])
                self._sending[window.id, prop] = [kind, size, memoryview(data), time.monotonic()]
        window.send_event(self._events.SelectionNotify(
            time=request.time, requestor=window, selection=request.selection, target=request.target,
            property=prop))
        self.display.flush()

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
        self.display.flush()

    # -- who is who: what Target asks ------------------------------------------------------------

    def process_of(self, window):
        """The process of the client that made `window`. Where the server cannot tell (a program on
        another computer): a negative number, the same for every window of that client."""
        from Xlib.ext import res
        client = int(window) & ~self.display.display.info.resource_id_mask
        try:
            answer = self.display.res_query_client_ids(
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
            children = self.display.create_resource_object('window', number).query_tree().children
        except Exception:
            children = ()
        mask = ~self.display.display.info.resource_id_mask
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

    def name_of(self, process):
        return os.path.basename(self._file_of(process)) or 'an unknown program'
