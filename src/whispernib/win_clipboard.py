# Copyright 2026 Iblis Lin <iblis@apache.org>
# SPDX-License-Identifier: Apache-2.0
"""
The Windows clipboard for one paste (#256): lend it our text, know when the program in front has read
it, and only then put back what the user had.

Before this, the old content went back a fixed 0.4 s after Ctrl+V: a program that reads the clipboard
later (Word, up to 1.7 s) pasted the user's OLD clipboard. And a program that finds the clipboard
open in another process's hands pastes nothing at all.

The clipboard belongs to a window, and Windows talks to that window's thread. So one thread of its
own has the hidden windows and makes every call:

- `lend(text)` keeps what is on the clipboard and OFFERS the text without handing it over (delayed
  rendering: SetClipboardData without data). Windows asks our window for it at the moment somebody
  reads, and tells whose window has the clipboard open.
- `Loan.free()` is the moment for Ctrl+V: nobody has the clipboard open, and it is still ours.
- `Loan.key_is_next(window)`, the key, and `Loan.wait_read()` says whether the text was read.
- `Loan.give_back()` puts the old content back, only while the clipboard is still ours: what the user
  or another program copied meanwhile is newer and stays.

WHO reads. Windows asks for an offered text until it gets it, and then never again; so the first to
be served is the last we hear of. Measured on Windows Server 2022: the remote desktop's rdpclip.exe
asks within 20 ms of every change, always before the key. Therefore nobody is served before the key
goes out, and after it nobody who is known to read without pasting (MANAGERS). Everybody else is served
after the key, but only the program the key went to (Target) is the proof of the paste. When another
one took the text first (a clipboard manager, a translator), the target's own reading can only be seen
by chance, while it has the clipboard open; otherwise the old content waits for the caller's limit.
An asker who names no window (0) is nobody we know, so the same holds. That is every browser built on
Chromium 147 or later, and rightly: it reads at the key and AGAIN when the page pastes, seconds later when the page
is held up, and that second reading nobody tells us of. One read is not the end elsewhere either: Word
reads again a moment later (READ_AGAIN).

ELECTRON (#387) gives no name either, but it has no reading at the key: that one is Chrome's own, its search for
passwords that are used twice (OnPaste() in chrome/browser/safe_browsing/chrome_password_reuse_detection_manager_client.cc,
seen in Chromium 80 to 156; Electron does not build that file, seen in 28 to 45). So the old content goes back ELECTRON_S
after an Electron app has read. What tells it from a browser is the file resources\\app.asar beside its program.
Its version need not be asked for: up to Electron 41 (Chromium 146) it reads with its name. Three limits: an app of
that kind without the file waits as a browser does; one that asks for the text once more by itself, later
than ELECTRON_S, gets the old content; and a clipboard manager that gives no name and asks only after our key looks like
the app, so a page held up for more than ELECTRON_S after that can paste the old content (0.4.0 waited 3.8 s).

A REMOTE VIEWER (VIEWERS) is the exception: it reads the local clipboard when it changes and sends the text to
the other computer, and the paste key pastes what has arrived there. An offer that is refused before the key
sends nothing, so that computer pasted the dictation before. For such a program Loan.hand_to_viewer() really
puts the text there before the key; nobody can tell whether it was read, and the caller chooses the time.
The other computer may send the text back; then the viewer owns the clipboard, but the text is still ours.

WHEN to press. The clipboard service of Windows (cbdhsvc, in a svchost.exe) opens the clipboard 200 ms
after a change, whoever made it, and a program that pastes in that moment gets nothing. The key used to
come at 203 ms. So the thread notes when each change was, also those of other programs: when dictation
follows dictation, the old content that just went back is a change too. See SERVICE_S and
Loan.pause_before_key().

WHAT is kept (#257): every format of the old content, or nothing (win_clipboard_formats.py). Its owner may
make a format only when it is asked for, which takes time, so `read_ahead()` reads while the user is still
speaking: one format at a time, with the clipboard closed in between. Windows' sequence number tells
whether it is still the same content when the paste comes. `Loan.lost` says that it could not be kept.
An owner that does not hand over a format within READ_S costs the old content, not the paste
(Clipboard._interrupt). What stays impossible: an owner whose thread answers nothing at all. To take the
clipboard over, Windows itself asks it (EmptyClipboard) and waits, so that paste fails (#197).
An owner that is only busy (Excel, which makes a large format on its window's thread) lets lend() wait in the same
place: on the typing worker for LEND_S, on the GUI thread for ANSWER_S. The user may have gone to another
window by then, so the caller looks again (WindowsRoute._back_to_the_target).
While an owner makes a format the clipboard is open in our hands, and no other program can paste. A take that
is over therefore lets go at once; one that goes on does not, however long it takes, because WHOEVER GIVES UP
THE WAIT GIVES UP THE CONTENT: a format that is handed over after the asker has closed the clipboard is
refused (SetClipboardData fails with 1418, ERROR_CLIPBOARD_NOT_OPEN) and stays only promised. Measured on
Windows 2026-12-24 with an owner that needs 1200 ms: with a limit of 0.5 s here it was asked three times
during one take of 5 s, refused each time, and the user's picture was lost. The promise itself stays: the
next one who asks, for example the user's own paste after a cancelled take, waits the owner's time again.

WHOSE it is afterwards (#278): nobody's. Before anybody else gets the clipboard, Windows tells the owner's
window (WM_DESTROYCLIPBOARD) and waits until it has answered, and our window procedures are Python: they need
the GIL. 0.4.0-rc.1 left its window as the owner after each paste, and the next Ctrl+C in our own text box
stood for 3 to 5 s. As we read it, the GUI thread kept the GIL inside Qt's call while Windows waited for this
thread; the keyboard and mouse hooks are Python too, so the whole desktop stood with it. Therefore each write
has a window of its own, which is destroyed right after it, with the clipboard in our hands once more (#372,
_destroy_windows). The data are complete, and stay ("The clipboard
can still contain data even if the clipboard is not currently owned", says GetClipboardOwner's page);
pyperclip, which did this until 0.3.6, destroys its window too. Only the window of an OFFER lives on, until
the offer is over; in that time our own windows use the clipboard with the GIL free, so that this thread can
answer (ui/widgets/clipboard_calls.py).
What is really there is ours as long as Windows' sequence number is the one noted while the clipboard still
named our window as its owner. An offer goes by its owner: its number changes when somebody reads it.

WHAT STAYS OUT of Windows' clipboard history (Win+V) and its cloud clipboard (#420, the maintainer's decision):
everything that this module puts there, by two marks beside it (win_clipboard_formats.OURS). What the user copies,
also with a button of ours, does not come through here and is kept as ever. Two ways round it: a remote
viewer that sends our text back puts it there itself, without marks; and the other computer has a history of its own.
One exception (#472): the service looks SERVICE_S after a copy, and a dictation may take the copy's place before that.
Such a copy goes back without the marks, or it would never be in the history. When it was seen after all, it may be
there twice. Content that came with a mark of this kind goes back with ours all the same: it may be a password.

The rules of #197: every wait has a limit, a call that gets no answer raises Busy, and a call that
answers late changes nothing any more. A caller on the GUI thread goes on answering Windows' messages
while it waits, because the clipboard's owner may be our own Qt.

`Win32` is all that touches Windows; tests/test_win_clipboard.py gives `Clipboard` a fake one. No
text ever gets into a message, a log line or an exception.
"""
import ctypes
import fnmatch
import ntpath
import os
import queue
import threading
import time

from whispernib.win_clipboard_formats import CF_ENHMETAFILE, CF_UNICODETEXT, OURS, Content, TooLarge

# How long the thread tries to open a clipboard that somebody else has open (as pyperclip does).
OPEN_S = 0.5
OPEN_POLL_S = 0.005
# The longest a caller waits for the thread (#197).
ANSWER_S = 2.0
# But lend() on the typing worker, for an owner that is busy: Excel makes the RTF of 130,000 cells in 3.9 to 4.2 s
# (measured 2026-12-24), and lend() may ask for that format itself. Our windows must not stand behind this wait:
# only since a correction is pasted by the worker too (main.paste_correction) can it be so long.
LEND_S = 6.0
# How long a paste may be held up by the formats that read_ahead() has not read yet (#257).
READ_S = 0.5
INTERRUPT_EVERY_S = 0.05
# How often a Loan looks.
POLL_S = 0.001
# A program that has read the text may read it again: it is through when nobody has had the
# clipboard open for so long since then, and we wait for that at most so long.
QUIET_S = 0.4
QUIET_TIMEOUT_S = 1.5
# The same for a program that is known to read twice under its name: never sooner than in 0.4.0, where a fixed wait of
# 0.4 s came first. So it counts from the last reading, but not before the keys of the paste are up. Word: again up to
# 0.17 s later in 116 traced pastes, and once in 300 it pasted the old text, which nobody traced, so how late it can be
# is not known (#256). Outlook writes its mails with Word (from memory, not measured). And a window of Chromium up to
# 146, which reads at the key and again when the page pastes.
QUIET_LONG_S = 0.8
READ_AGAIN = frozenset({'winword.exe', 'outlook.exe'})
CHROMIUM_WINDOW = 'chrome_widgetwin_'
# How long after the last reading of an Electron app the old content goes back.
ELECTRON_S = 1.0
# From, to (s after a change): when the clipboard service of Windows has it open. Seen between 200 and
# 212 ms; the rest is room for a computer that is busy, and for a program that needs a moment to read.
SERVICE_S = (0.17, 0.25)
# How long the key keeps out of its way. The changes that are known are over after SERVICE_S[1]; as long again
# is for one that comes meanwhile. Longer than that helps nobody: with a change every 80 ms or less (the length
# of SERVICE_S) there is never a gap.
PAUSE_S = 2 * SERVICE_S[1]
# How long a clipboard manager gets to read a text it was refused before.
MANAGER_S = 0.3
# Programs that read every new clipboard and never paste it: the remote desktop's clipboard, and the
# service behind Windows' own clipboard history and cloud clipboard.
MANAGERS = frozenset({'rdpclip.exe', 'svchost.exe'})
# Remote viewers and the consoles of virtual machines: program files in lower case, `*` as in a file name.
# Not one list with x11_loan.MANAGERS: that one names Linux processes whose reading proves nothing; these
# are Windows programs that need the text before the key. Not mstsc.exe: RDP asks for the data at the paste.
# "source": the name is in the program's source or the maker's documentation. "not verified": from memory only.
# None of them was tried here; a wrong name does nothing.
VIEWERS = (
    'vncviewer.exe',        # source: UltraVNC, TigerVNC, TightVNC 1.x (installer scripts), RealVNC (help pages)
    'vncviewer-*.exe', 'vncviewer64-*.exe',     # source: TigerVNC's downloads that need no installation
    'tvnviewer.exe',        # TightVNC 2.x; not verified
    'vnc-viewer-*.exe',     # RealVNC's download that needs no installation; not verified
    'anydesk.exe',          # source: AnyDesk's documentation
    'teamviewer.exe',       # source: TeamViewer's documentation
    'rustdesk.exe',         # source: RustDesk
    'vmware.exe',           # source: VMware Workstation's documentation
    'vmrc.exe',             # source: VMware Remote Console's release notes
    'vmplayer.exe',         # VMware Player; not verified
    'virtualboxvm.exe',     # source: VirtualBox (the window of a machine)
    'vmconnect.exe',        # source: Microsoft's documentation of Hyper-V
)

# wait_read()'s answers
READ = 'read'           # the text was pasted
UNSURE = 'unsure'       # another program has read it; whether the target has, nobody can tell
UNREAD = 'unread'       # nobody has read it since the key


class Busy(Exception):
    """The clipboard did not answer in time."""


class _Interrupted(Exception):
    """This reading was given up while it waited for the owner; the clipboard is no longer its."""


class Target:
    """The program the paste key goes to; `window` None: not known. It is more than the process of its
    window: a Store program's window belongs to ApplicationFrameHost and only a child window to the
    program, and a browser is many processes of one program file."""

    def __init__(self, api, window):
        self._api, self._window = api, window
        self._processes = set(api.processes_of(window)) if window else set()
        self._programs = {api.program_of(process) for process in self._processes} - {None}
        self._others = set()

    def has(self, process):
        """Is `process` (None: unknown) this program's: its own, one of the same program file, or one it
        started? What Explorer started is every program of the user, so that does not count."""
        if process is None or process in self._others:
            return False
        if process not in self._processes:
            shell = any(ntpath.basename(program).lower() == 'explorer.exe' for program in self._programs)
            if self._api.program_of(process) in self._programs or (
                    not shell and self._api.parent_of(process) in self._processes):
                self._processes.add(process)
            else:
                self._others.add(process)
        return process in self._processes

    def is_viewer(self):
        """Is it one of VIEWERS? False when its program is not known."""
        return any(fnmatch.fnmatchcase(name, viewer) for name in self.names() for viewer in VIEWERS)

    def names(self):
        """The file names of its programs, in lower case; none when they are not known."""
        return sorted({ntpath.basename(program).lower() for program in self._programs})

    def reads_again(self):
        """Is it known to read the text twice, under its name (QUIET_LONG_S)?"""
        return bool(READ_AGAIN.intersection(self.names()) or self._window and any(
            kind.lower().startswith(CHROMIUM_WINDOW) for kind in self._api.classes_of(self._window)))

    def is_electron(self, known):
        """Is it an Electron app, and nothing else? Looks at the disk, so never on the GUI thread; `known`
        keeps the answers: {program file: bool}."""
        for program in self._programs - known.keys():
            try:
                known[program] = self._api.is_file(
                    ntpath.join(ntpath.dirname(program), 'resources', 'app.asar'))
            except OSError:
                known[program] = False
        return bool(self._programs) and all(known[program] for program in self._programs)


class Loan:
    """The clipboard while our text is on it. Used by the thread that pastes, but for hand_over_to()."""

    viewer = False              # the text is really there, for a remote viewer (hand_to_viewer)
    key_at = None               # when key_is_next() was called
    crowded = False             # somebody changes the clipboard all the time (pause_before_key)
    for_everybody = False       # the paste broke off: whoever asks gets the text, before a key or without one

    def __init__(self, clipboard, saved):
        self._clipboard, self._api = clipboard, clipboard._api
        self.saved = saved
        self._key_went, self._target = False, Target(self._api, None)
        self._early = set()         # who asked before the key (None: one who gives no name)
        self._readers = []          # who was served
        self._read_at = None        # when somebody was last seen reading, after the key
        self._served = []           # (process, when) of each who was served, for line()

    def hand_over_to(self, process):
        """On the clipboard's thread: `process` (None: it gives no name) asks for the text. Does it
        get it?"""
        if self.for_everybody:
            return True
        if not self._key_went:
            self._early.add(process)
            return False
        if self._clipboard.is_manager(process):
            return False
        self._read_at = time.monotonic()        # (before `_readers`, by which wait_read() hears of it)
        self._served.append((process, self._read_at))
        self._readers.append(process)
        return True

    def line(self, there, since_key=False):
        """The log line of this paste (#387): who read the text and when, and what is on the clipboard now
        (`there`; `since_key`: and after how long). Names of program files and numbers, nothing of any text."""
        def after(when):
            return f'{(when - self.key_at) * 1000:.0f} ms'
        name = self._clipboard.name_of
        read = ', '.join(f'read by {name(process)} {after(when)} after the key' for process, when in self._served)
        early = ', '.join(sorted(map(name, self._early)))
        target = ' + '.join(self._target.names())
        return ('Clipboard: ' + (f'the key went to {target}; ' if target else '')
                + f'{read or ("given to a remote viewer" if self.viewer else "nobody read it")}; {there}'
                + (f' after {after(time.monotonic())}' if since_key else '')
                + (f'; {early} asked before the key' if early else '') + '.')

    @property
    def lost(self):
        """The old content could not be kept: give_back() has nothing to give."""
        return self.saved.lost

    def ours(self):
        """Nobody has put anything else on the clipboard."""
        if self._clipboard.is_owner():
            return True
        if not self._clipboard.may_be_ours(self):
            return False
        try:
            return self._clipboard._ask(self._clipboard._has_come_back, self)
        except Busy:
            return False

    def waits_for_its_reader(self):
        """The paste key went to another program than this one, and nobody has read the text yet."""
        return self.key_at is not None and not self._readers and not self._target.has(os.getpid())

    def goes_to_viewer(self, window):
        """Is `window` that of a remote viewer?"""
        return Target(self._api, window).is_viewer()

    def is_our_own(self, window):
        """Is `window` one of this program's?"""
        return self._api.process_of(window) == os.getpid()

    def hand_to_viewer(self):
        """Really put the text there, before the key. False when the clipboard is not ours any more."""
        if not self._clipboard._ask(self._clipboard._hand_to_viewer, self):
            return False
        self._early.clear()         # who was refused can read it now
        return True

    def pause_before_key(self, hold):
        """Wait until a key that goes down `hold` seconds from now does not meet the clipboard
        service. After PAUSE_S it goes down all the same (`crowded`): it may be lost then, and without it
        the paste certainly is; the text itself would not stay on such a clipboard either."""
        first, last = SERVICE_S
        end = time.monotonic() + PAUSE_S
        while True:
            now = time.monotonic()
            down = now + hold
            meets = [change for change in self._clipboard.changes if first < down - change < last]
            if not meets:
                return
            if now >= end:
                self.crowded = True
                return
            time.sleep(max(meets) + last - down + POLL_S)

    def free(self, seconds, calm=0.0):
        """Wait until nobody has had the clipboard open for `calm` seconds; False when that did not
        happen within `seconds`."""
        end, since = time.monotonic() + seconds, None
        while True:
            now = time.monotonic()
            if self._api.open_window():
                since = None
            elif since is None:
                since = now
            if since is not None and now - since >= calm:
                return True
            if now >= end:
                return False
            time.sleep(POLL_S)

    def can_open(self, seconds):
        """Really open the clipboard, and close it again: the only way to notice a program that keeps it
        open without having named a window (free() takes that for nobody). False when it did not work
        within `seconds`."""
        end = time.monotonic() + seconds
        while not self._clipboard._ask(self._clipboard._try_open):
            if time.monotonic() >= end:
                return False
            time.sleep(POLL_S)
        return True

    def key_is_next(self, target=None):
        """The paste key goes out now, to the window `target`."""
        self._target = Target(self._api, target)
        self._key_went, self.key_at = True, time.monotonic()

    def wait_read(self, seconds, sure=True):
        """Was the text read since key_is_next()? Waits at most `seconds` for the program the key went
        to, and then until it is through. `sure` False: UNSURE is an answer too, at once."""
        end = time.monotonic() + seconds
        while True:
            verdict = self._verdict()
            if verdict == UNSURE and (not sure or self._electron_is_through()):
                return verdict
            if verdict == READ or time.monotonic() >= end:
                break
            time.sleep(POLL_S)
        if verdict == READ:
            self._wait_until_through()
        elif verdict == UNSURE:         # it may read again at any time, unseen: the whole time for it
            self.free(QUIET_TIMEOUT_S, calm=QUIET_S)
        return verdict

    def _wait_until_through(self):
        """Until QUIET_S (or QUIET_LONG_S) after the last moment at which somebody was seen reading, which may be
        over already (#387: it used to begin only when this was called)."""
        begun = time.monotonic()
        end, quiet = begun + QUIET_TIMEOUT_S, QUIET_S
        if self._target.reads_again():
            quiet = QUIET_LONG_S
            self._read_at = max(self._read_at, begun)       # (0.4.0 began to count here, when the keys were up)
        while (now := time.monotonic()) < min(end, self._read_at + quiet):
            if self._api.open_window():
                self._read_at = now
            time.sleep(POLL_S)

    def _electron_is_through(self):
        """Somebody without a name was served: was it the target, an Electron app, and is that ELECTRON_S ago? Not
        when such a one asked before the key already: it asks for every new text, and may be who was served."""
        if None not in self._readers or None in self._early or not self._target.is_electron(
                self._clipboard.electron):
            return False
        window = self._api.open_window()
        if window and self._target.has(self._api.process_of(window)):
            self._read_at = time.monotonic()
        return time.monotonic() >= self._read_at + ELECTRON_S

    def _verdict(self):
        readers = list(self._readers)
        if not readers:
            return UNREAD
        # In their order. Two are served when the first closed the clipboard before our text was there: Windows
        # refuses the text then, and asks for the next one again.
        for process in readers:
            if process is None:
                # Chromium: right after a reading without a name it opens the clipboard once more WITH its name, only to
                # ask where the text came from (#387). No name that comes later is a sign that the page has pasted.
                return UNSURE
            if self._target.has(process):
                return READ
        # Somebody else has the text, and Windows asks no more. The target can only be seen now while
        # it has the clipboard open.
        window = self._api.open_window()
        process = self._api.process_of(window) if window else None
        if self._target.has(process):
            self._read_at = time.monotonic()
            self._served.append((process, self._read_at))
            self._readers.append(process)
            return READ
        return UNSURE

    def give_back(self):
        """Put the old content back, unless the clipboard has got another one; whether it was. When it is
        `lost`, or gets lost now because Windows does not take it, the text stays."""
        if self.lost:
            self.keep()
            return False
        if any(not self._clipboard.is_manager(process) and not self._target.has(process)
               for process in self._early):
            # A clipboard manager was refused, and collects texts for the user: it gets this one now.
            if not self.keep():
                return False
            time.sleep(MANAGER_S)
        return self._clipboard._ask(self._clipboard._give_back, self)

    def keep(self):
        """The text stays on the clipboard for good: hand it over, because nobody would answer for an
        offer once this program has ended. False when the clipboard is not ours any more."""
        return self._clipboard._ask(self._clipboard._hand_over, self)


class Clipboard:
    """The thread and its windows. `api`: makes the Win32 object, on that thread."""

    def __init__(self, api=None):
        self._make = api or Win32
        self._api = None
        self._jobs = queue.SimpleQueue()
        self._thread = None
        self._start, self._ready = threading.Lock(), threading.Event()
        self._loan = None           # what is on offer: (Loan, text); the clipboard's thread only
        # Changed on the thread only (#278): the windows that own the clipboard or did, and still live; the one
        # of the opening under way (None: it only reads); the window that offers our text (None: nothing is on
        # offer); and the sequence number of what we last really put there.
        self._windows, self._writer = [], None
        self._lender = self._real = None
        self._unmarked = False      # and whether that went there without our marks (#472)
        self._names = {}            # process id -> name_of()
        self.electron = {}          # program file -> is it an Electron app (Target.is_electron)
        self.changes = ()           # when the last changes were; replaced on the clipboard's thread only
        self._ahead = None          # the Content read ahead, whole or in part; the thread only
        self._take = None           # stands for the take that read_ahead() was called for, until forget()
        self._late = None           # the _Answer of a caller that has waited for the thread for READ_S
        self._lending = None        # that of the lend() under way; the caller's thread sets it
        # The thread only: the job under way; which opening of the clipboard is the current one (None: it
        # is closed); and whether that one waits for the owner to hand over a format.
        self._job, self._opening, self._waits = None, None, False
        self._stuck = 0             # how many calls that _interrupt() gave up have not come back yet
        self._inside = False        # _interrupt() is doing jobs

    # -- the thread ------------------------------------------------------------------------------

    def _changed(self):
        self.changes = (*self.changes[-15:], time.monotonic())
        if self._ahead is not None and self._ahead.sequence != self._api.sequence():
            self._ahead = None

    def _tell(self, work, *arguments):
        """work(given_up, *arguments) on the thread, some time; nobody waits for it."""
        self.watch()
        self._jobs.put((work, arguments, _Answer()))
        if self._api is not None:       # else the thread looks once it has started
            self._api.wake()

    def _ask(self, work, *arguments, answer=None, within=None):
        """work(given_up, *arguments) on the thread; its value, or its exception, or Busy after `within`
        seconds (None: ANSWER_S).

        given_up(): the caller has gone. Asked before every step that changes the clipboard, so that a
        call which hung does not overwrite something newer when it comes back."""
        answer, within = answer or _Answer(), ANSWER_S if within is None else within
        ready = self.watch()
        with self._start:
            ready.wait(ANSWER_S)
            if self._api is None:
                raise Busy('the clipboard thread did not start')
            self._jobs.put((work, arguments, answer))
        self._api.wake()
        if self._stuck:
            self._api.interrupt()           # the wake only arrives when the call has come back
        end = time.monotonic() + within
        answered = self._api.wait(answer.done, min(READ_S, within))
        while not answered and time.monotonic() < end:
            self._late = answer
            self._api.interrupt()           # again and again: the reading may only be about to begin
            answered = self._api.wait(answer.done, INTERRUPT_EVERY_S)
        if self._late is answer:
            self._late = None               # (its value may hold what the user had)
        if answer.give_up():            # (or give_up_lending() has done it)
            raise Busy(f'the clipboard gave no answer within {within:g} s')
        answer.done.wait()
        if answer.error is not None:
            raise answer.error
        return answer.value

    def watch(self):
        """Start the thread, so that `changes` is known when the first paste comes. Waits for nothing."""
        with self._start:
            if self._thread is None:
                self._thread = threading.Thread(target=self._run, daemon=True, name='clipboard')
                self._thread.start()
        return self._ready

    def _run(self):
        try:
            self._api = self._make(self._asked_for_text, self._run_jobs, self._changed, self._interrupt)
        finally:
            self._ready.set()
        self._run_jobs()
        self._api.loop()

    def _run_jobs(self):
        while True:
            try:
                job = self._jobs.get_nowait()
            except queue.Empty:
                return
            self._do(job)

    def _do(self, job):
        work, arguments, answer = job
        if not answer.wanted():
            return                  # given up while it waited behind a call that hung
        self._job = job
        try:
            answer.finish(value=work(answer.given_up, *arguments))
        except _Interrupted:
            pass                    # _interrupt() has done the job
        except Exception as error:
            answer.finish(error=error)

    def _interrupt(self):
        """Somebody has waited long enough for an owner that does not hand over a format, or the take it was
        read for is over. This runs on the thread, INSIDE the call that waits: Windows delivers sent messages
        to a thread that waits for the answer to one. So the clipboard, which only this thread can close, is
        closed here, the content is given up, and the waiting jobs are done at once. The call that waited
        returns some time later and finds that nothing is left to do. Until then every job is done in here."""
        job = None
        if self._waits and self._enough():
            self._waits, job = False, self._job
            self._stuck += 1
            self._ahead.lose()          # with its sequence number, so no paste asks the owner again
            self._close(self._opening)
        elif not self._stuck or self._inside:
            return
        self._inside = True         # (a job in here may wait too, and get this message)
        try:
            if job is not None and job[0] == self._lend:
                self._do(job)
            self._run_jobs()
        finally:
            self._inside = False

    def _enough(self):
        """May the wait for an owner end? The end of a take ends only the reading for that take, not what a
        paste reads."""
        late, (work, arguments, _answer) = self._late, self._job
        return late is not None and late.wanted() or work == self._read_ahead and arguments[0] is not self._take

    def _asked_for_text(self, process):
        """Windows wants the text on offer for `process`: the text, or None."""
        if self._loan is None:
            return None
        loan, text = self._loan
        return text if loan.hand_over_to(process) else None

    # -- on the thread ---------------------------------------------------------------------------

    def _open(self, write=True):
        """`write`: with a window of its own, which becomes the owner when the clipboard is emptied."""
        window = self._api.new_window() if write else None
        end = time.monotonic() + OPEN_S
        while not self._api.open(window):
            if time.monotonic() >= end:
                if write:
                    self._api.destroy(window)       # (it never owned anything)
                raise Busy('another program keeps the clipboard open')
            # It may be our own GUI thread, taking the clipboard from our offer: it waits for our answer.
            self._api.rest(OPEN_POLL_S)
        self._opening, self._writer = object(), window
        return self._opening

    def _try_open(self, _given_up):
        if not self._api.open(None):
            return False
        self._api.close()
        return True

    def _close(self, opening):
        if opening is not self._opening:    # _interrupt() has closed it
            return
        self._opening = None
        self._api.close()
        writer, self._writer = self._writer, None
        if writer is None:
            return
        number = self._api.sequence()
        # the owner is asked after the number: if it is still our window, the number is that of our content
        if writer != self._lender and self._api.owner() == writer:
            self._real = number
        if writer not in self._windows:
            self._api.destroy(writer)       # it never owned anything: _interrupt() came first, or nobody wanted it
        if not self._destroy_windows():
            self._tell(self._destroy_later)     # (no paste waits for it)

    def _destroy_windows(self):
        """All but the one of an offer: what else we put on the clipboard has no owner from now on (#278).
        False: somebody has the clipboard open, so nothing is done.

        We must have it open ourselves meanwhile, with the window that never owns it (#372). A window that owns
        the clipboard or did, destroyed while another thread of this process is between OpenClipboard and
        CloseClipboard, damages the memory of the process: Windows ends it with 0xc0000374. (Measured on Windows,
        2026-12-25: 9 of 9 processes with such a reader died, 8 of them within 3 s, 2 of them without any code of
        ours. With one window that is kept: 600 changes, no fault.) Our GUI thread is such a reader when the
        user pastes into one of our text boxes."""
        gone = [window for window in self._windows if window != self._lender]
        if not gone:
            return True
        if not self._api.open(None):
            return False
        try:
            for window in gone:
                self._windows.remove(window)
                self._api.destroy(window)
        finally:
            self._api.close()
        return True

    def _destroy_later(self, _given_up):
        """While somebody keeps the clipboard open for longer than this, they stay until our next change of it."""
        end = time.monotonic() + OPEN_S
        while not self._destroy_windows() and time.monotonic() < end:
            self._api.rest(OPEN_POLL_S)

    def _empty(self):
        if self._writer not in self._windows:
            self._windows.append(self._writer)
        self._api.empty()       # waits for the owner's thread: this is where a call can hang
        self._lender = self._real = None

    def _ask_owner(self, number, most):
        opening, self._waits, inside = self._opening, True, self._inside
        try:
            return self._api.read(number, most, lambda: opening is self._opening)
        finally:
            if opening is not self._opening:
                self._stuck -= 1
                self._inside = inside       # back in the job that an _interrupt() further out was doing
                raise _Interrupted
            self._waits = False

    def _read(self, enough):
        """Go on reading what is on the clipboard, which is open: at least one format, then until
        enough(). What was read ahead counts if nothing has changed since."""
        content = self._ahead
        if content is None or content.sequence != self._api.sequence():
            content = self._ahead = Content(self._api.sequence(), self._api.listed())
        while content.todo:
            content.read_next(self._ask_owner)
            if enough():
                break
        return content

    def _read_ahead(self, _given_up, take):
        """One format, and then the next one, until `take` is over."""
        # what is there while a loan is out is ours, and a clipboard somebody uses is left to them
        if (take is not self._take or self._loan is not None and self.is_owner()
                or not self._api.open(None)):
            return
        opening = self._opening = object()
        try:
            content = self._read(lambda: True)      # (no limit: see "WHAT is kept" above)
        finally:
            self._close(opening)
        if content.todo:
            self._tell(self._read_ahead, take)

    def _forget(self, _given_up):
        self._ahead = None

    def _lend(self, given_up, text):
        opening = self._open()
        try:
            if self._loan is not None and (self.is_owner() or self._came_back()):
                saved = self._loan[0].saved     # our last text was never taken off: not the user's
            else:
                now = time.monotonic()      # (while we have it open, the service cannot look)
                just_now = bool(self.changes) and now - self.changes[-1] < SERVICE_S[1]
                saved = self._read(lambda: time.monotonic() >= now + READ_S)
                saved.unseen = (just_now and not saved.may_be_secret
                                and (self._unmarked or not self.is_owner()))    # (else it is a text of ours)
                if saved.todo:
                    saved.lose()
            if given_up():
                return None
            self._loan = self._ahead = None
            self._empty()
            if given_up():
                # (lost and emptied: the text, which was not pasted, is better than nothing)
                if saved.lost:
                    self._write({CF_UNICODETEXT: encode(text)})
                else:
                    self._write(saved.formats, saved.unseen)
                return None
            loan = Loan(self, saved)
            self._loan, self._lender = (loan, text), self._writer
            self._api.offer_text()
            self._api.mark()
            self._changed()         # Windows' own word of it comes only after this
            return loan
        finally:
            self._close(opening)

    def _replace(self, given_up, loan, formats, text, unseen=False):
        """Put `formats` there for good, if `loan` is still what is on the clipboard. When Windows does
        not take them all, none stays there but `text`, and the loan's content is lost. `unseen`: see _write()."""
        if self._loan is None or self._loan[0] is not loan or not (
                self.is_owner() or self.may_be_ours(loan)):
            return False
        opening = self._open()
        try:
            # asked again: between the first look and the opening somebody may have copied
            if not (self.is_owner() or self._came_back()) or given_up():
                return False
            self._empty()
            if not self._write(formats, unseen):
                loan.saved.lose()
                self._empty()
                self._write(text)
            return True
        finally:
            self._close(opening)

    def _give_back(self, given_up, loan):
        done = self._replace(given_up, loan, loan.saved.formats, self._text(), loan.saved.unseen)
        if done:
            self._loan = None
        return done and not loan.lost

    def _hand_over(self, given_up, loan):
        done = self._replace(given_up, loan, self._text(), self._text())
        if done and loan.lost:
            self._loan = None       # from now on the text is what the user has there
        return done

    def _hand_to_viewer(self, given_up, loan):
        loan.viewer = self._replace(given_up, loan, self._text(), self._text())
        return loan.viewer

    def _came_back(self):
        """The clipboard is open, and is_owner() says no: is it the text of our loan all the same (see
        may_be_ours())? Reads no format after the text."""
        loan, text = self._loan
        if not self.may_be_ours(loan):
            return False
        content, end = self._ahead, time.monotonic() + READ_S
        read_before = content is not None and content.sequence == self._api.sequence()
        if not read_before:
            content = self._ahead = Content(self._api.sequence(), self._api.listed())
        while CF_UNICODETEXT in content.todo and time.monotonic() < end:
            content.read_next(self._ask_owner)
        same = _same_text(content.formats.get(CF_UNICODETEXT), text)
        if not same and not read_before:
            self._ahead = None          # the user's; no paste has asked for it
        return same

    def _has_come_back(self, _given_up, loan):
        if self._loan is None or self._loan[0] is not loan:
            return False
        opening = self._open(write=False)
        try:
            return self._came_back()
        finally:
            self._close(opening)

    def _text(self):
        return {CF_UNICODETEXT: encode(self._loan[1] if self._loan is not None else '')}

    def _put(self, given_up, text):
        opening = self._open()
        try:
            if not given_up():
                self._loan = None
                self._empty()
                self._write({CF_UNICODETEXT: encode(text)})
        finally:
            self._close(opening)

    def _write(self, formats, unseen=False):
        """Put them there with our marks (#420), in the same opening, so nobody sees them without; whether Windows
        took `formats`. An empty clipboard stays empty. `unseen`: the user's own, which the history does not have
        yet, so without the marks (#472)."""
        taken = self._api.write(formats)
        self._unmarked = unseen
        if formats and not unseen:
            self._api.mark()            # (refused: the content is worth more than its marks)
        return taken

    # -- the interface ---------------------------------------------------------------------------

    def is_owner(self):
        """Is what is on the clipboard still what this object put there?"""
        if self._api is None:
            return False
        lender = self._lender
        if lender is not None:
            return self._api.owner() == lender
        return self._real is not None and self._api.sequence() == self._real

    def may_be_ours(self, loan):
        """is_owner() says no: is it worth reading whether the text of `loan` is there all the same? A viewer
        may have sent it back. And a text that nobody owns may be ours: whether Windows ever gives it another
        number of its own accord, for example when it makes ANSI text of it for a reader, is not measured."""
        return loan.viewer or self._api.owner() is None

    def nobody_asks_us(self):
        """No window of ours owns the clipboard or did, but for that of an offer."""
        return all(window == self._lender for window in tuple(self._windows))

    def let_it_be_read(self, seconds):
        """Our own window is about to put something newer there (#278): wait until the text of a paste under
        way has been read, at most until `seconds` after its key."""
        def read():
            offer = self._loan              # (one look: the thread may replace it)
            return (offer is None or not offer[0].waits_for_its_reader() or not self.is_owner()
                    or time.monotonic() >= offer[0].key_at + seconds)
        self.wait_until(read)

    def wait_until(self, done, seconds=None):
        """Wait for done(), for at most `seconds` (None: done() has a limit of its own); on the GUI thread
        too, which answers messages meanwhile."""
        never, end = threading.Event(), None if seconds is None else time.monotonic() + seconds
        while not done() and (end is None or time.monotonic() < end):
            self._api.wait(never, OPEN_POLL_S)

    def is_manager(self, process):
        """Is `process` one that reads every new clipboard and never pastes it?"""
        return process is not None and self.name_of(process) in MANAGERS

    def name_of(self, process):
        """The file name of its program, in lower case."""
        if process is None:
            return 'a program without a name'
        if process not in self._names:
            program = self._api.program_of(process)
            self._names[process] = ntpath.basename(program or '').lower() or 'an unknown program'
        return self._names[process]

    def read_ahead(self):
        """A paste will come: start to read what it has to keep. Waits for nothing."""
        self._take = take = object()
        self._tell(self._read_ahead, take)

    def forget(self):
        """No paste comes: what was read ahead does not stay in memory, and a reading under way lets go of
        the clipboard. Waits for nothing."""
        self._take = None
        if self._thread is not None:
            self._tell(self._forget)
            if self._api is not None:
                self._api.interrupt()

    def lend(self, text):
        """Offer `text`, and keep what is there now for Loan.give_back(); the Loan."""
        answer = self._lending = _Answer()
        try:
            gui = threading.current_thread() is threading.main_thread()
            return self._ask(self._lend, text, answer=answer, within=ANSWER_S if gui else LEND_S)
        finally:
            self._lending = None

    def give_up_lending(self):
        """The program ends: a lend() under way on another thread raises Busy now, and offers nothing any
        more when the owner answers. Whether there was one."""
        answer = self._lending
        if answer is None or not answer.give_up():
            return False
        answer.done.set()
        return True

    def put(self, text):
        """Put `text` there for good."""
        self._ask(self._put, text)


class _Answer:
    """One call between two threads: the caller may give it up, unless it is already answered."""

    def __init__(self):
        self.done = threading.Event()
        self.value = self.error = None
        self._lock, self._state = threading.Lock(), 'waiting'

    def wanted(self):
        with self._lock:
            return self._state == 'waiting'

    def given_up(self):
        return not self.wanted()

    def give_up(self):
        """True: the caller goes without the answer, and the work changes nothing any more."""
        with self._lock:
            if self._state == 'waiting':
                self._state = 'given up'
            return self._state == 'given up'

    def finish(self, value=None, error=None):
        with self._lock:
            if self._state == 'waiting':
                self._state, self.value, self.error = 'answered', value, error
        self.done.set()


class Win32:
    """The calls into Windows, made on the thread that made this object; wake(), wait(),
    open_window(), process_of(), program_of(), owner() and sequence() from any thread.

    asked(process): Windows wants the text that was offered; run_jobs(): wake() was called; changed():
    somebody, perhaps we, changed the clipboard; interrupted(): interrupt() was called."""

    WM_RENDERFORMAT, WM_CLIPBOARDUPDATE = 0x305, 0x31D
    WM_WAKE, WM_INTERRUPT = 0x8001, 0x8002              # WM_APP + 1, + 2
    GMEM_MOVEABLE = 2
    PEEK_SENT_ONLY = 0x40 << 16                         # PM_NOREMOVE | PM_QS_SENDMESSAGE
    PROCESS_QUERY_LIMITED_INFORMATION, TH32CS_SNAPPROCESS = 0x1000, 2

    def __init__(self, asked, run_jobs, changed, interrupted):
        from ctypes import wintypes as w
        self._w, self._asked, self._run_jobs, self._changed = w, asked, run_jobs, changed
        self._interrupted = interrupted
        self._each_window = ctypes.WINFUNCTYPE(w.BOOL, w.HWND, w.LPARAM)
        self._user, self._kernel, self._gdi = self._declare(w)
        self._user.EnumChildWindows.argtypes = [w.HWND, self._each_window, w.LPARAM]
        result = ctypes.c_ssize_t
        kind = ctypes.WINFUNCTYPE(result, w.HWND, w.UINT, w.WPARAM, w.LPARAM)
        self._procedure = kind(self._message)           # kept: Windows calls it as long as we live

        class WindowClass(ctypes.Structure):
            _fields_ = [('style', w.UINT), ('procedure', kind), ('class_extra', ctypes.c_int),
                        ('window_extra', ctypes.c_int), ('instance', w.HINSTANCE), ('icon', w.HICON),
                        ('cursor', w.HANDLE), ('background', w.HBRUSH), ('menu', w.LPCWSTR),
                        ('name', w.LPCWSTR)]

        instance = self._kernel.GetModuleHandleW(None)
        name = 'WhisperNibClipboard'
        self._instance, self._name = instance, name
        self._user.RegisterClassW(ctypes.byref(WindowClass(procedure=self._procedure,
                                                           instance=instance, name=name)))
        self._window = self.new_window()        # hears of jobs and of changes; never owns the clipboard
        self._user.AddClipboardFormatListener(self._window)

    @staticmethod
    def _declare(w):
        user = ctypes.WinDLL('user32', use_last_error=True)
        kernel = ctypes.WinDLL('kernel32', use_last_error=True)
        gdi = ctypes.WinDLL('gdi32', use_last_error=True)
        pointer, number = ctypes.c_void_p, ctypes.c_int
        for function, result, arguments in (
                (user.DefWindowProcW, ctypes.c_ssize_t, [w.HWND, w.UINT, w.WPARAM, w.LPARAM]),
                (user.RegisterClassW, w.ATOM, [pointer]),
                (user.CreateWindowExW, w.HWND, [w.DWORD, w.LPCWSTR, w.LPCWSTR, w.DWORD, number, number,
                                                number, number, w.HWND, w.HMENU, w.HINSTANCE, pointer]),
                (user.DestroyWindow, w.BOOL, [w.HWND]),
                (user.PostMessageW, w.BOOL, [w.HWND, w.UINT, w.WPARAM, w.LPARAM]),
                (user.SendNotifyMessageW, w.BOOL, [w.HWND, w.UINT, w.WPARAM, w.LPARAM]),
                (user.GetMessageW, number, [pointer, w.HWND, w.UINT, w.UINT]),
                (user.PeekMessageW, w.BOOL, [pointer, w.HWND, w.UINT, w.UINT, w.UINT]),
                (user.DispatchMessageW, ctypes.c_ssize_t, [pointer]),
                (user.OpenClipboard, w.BOOL, [w.HWND]), (user.CloseClipboard, w.BOOL, []),
                (user.EmptyClipboard, w.BOOL, []), (user.GetClipboardOwner, w.HWND, []),
                (user.GetOpenClipboardWindow, w.HWND, []),
                (user.AddClipboardFormatListener, w.BOOL, [w.HWND]),
                (user.GetClipboardData, w.HANDLE, [w.UINT]),
                (user.GetClipboardSequenceNumber, w.DWORD, []),
                (user.EnumClipboardFormats, w.UINT, [w.UINT]),
                (user.GetClipboardFormatNameW, number, [w.UINT, w.LPWSTR, number]),
                (user.RegisterClipboardFormatW, w.UINT, [w.LPCWSTR]),
                (gdi.GetEnhMetaFileBits, w.UINT, [w.HANDLE, w.UINT, pointer]),
                (gdi.SetEnhMetaFileBits, w.HANDLE, [w.UINT, pointer]),
                (gdi.DeleteEnhMetaFile, w.BOOL, [w.HANDLE]),
                (user.SetClipboardData, w.HANDLE, [w.UINT, w.HANDLE]),
                (user.GetWindowThreadProcessId, w.DWORD, [w.HWND, pointer]),
                (user.GetClassNameW, number, [w.HWND, w.LPWSTR, number]),
                (kernel.CreateToolhelp32Snapshot, w.HANDLE, [w.DWORD, w.DWORD]),
                (kernel.Process32FirstW, w.BOOL, [w.HANDLE, pointer]),
                (kernel.Process32NextW, w.BOOL, [w.HANDLE, pointer]),
                (kernel.GetModuleHandleW, w.HMODULE, [w.LPCWSTR]),
                (kernel.OpenProcess, w.HANDLE, [w.DWORD, w.BOOL, w.DWORD]),
                (kernel.CloseHandle, w.BOOL, [w.HANDLE]),
                (kernel.QueryFullProcessImageNameW, w.BOOL, [w.HANDLE, w.DWORD, w.LPWSTR, pointer]),
                (kernel.GlobalAlloc, pointer, [w.UINT, ctypes.c_size_t]),
                (kernel.GlobalFree, pointer, [pointer]), (kernel.GlobalLock, pointer, [pointer]),
                (kernel.GlobalUnlock, w.BOOL, [pointer]),
                (kernel.GlobalSize, ctypes.c_size_t, [pointer])):
            function.restype, function.argtypes = result, arguments
        return user, kernel, gdi

    # -- the thread's windows --------------------------------------------------------------------

    def new_window(self):
        window = self._user.CreateWindowExW(0, self._name, None, 0, 0, 0, 0, 0, None, None, self._instance,
                                            None)
        if not window:
            raise ctypes.WinError(ctypes.get_last_error())
        return window

    def destroy(self, window):
        self._user.DestroyWindow(window)

    def _message(self, window, message, wparam, lparam):
        if message == self.WM_RENDERFORMAT:
            if wparam == CF_UNICODETEXT:
                opener = self.open_window()
                text = self._asked(self.process_of(opener) if opener else None)
                if text is not None:
                    self._set(CF_UNICODETEXT, encode(text))
            return 0
        if message == self.WM_WAKE:
            self._run_jobs()
            return 0
        if message == self.WM_CLIPBOARDUPDATE:
            self._changed()
            return 0
        if message == self.WM_INTERRUPT:
            self._interrupted()
            return 0
        return self._user.DefWindowProcW(window, message, wparam, lparam)

    def loop(self):
        message = self._w.MSG()
        while self._user.GetMessageW(ctypes.byref(message), None, 0, 0) > 0:
            self._user.DispatchMessageW(ctypes.byref(message))

    def wake(self):
        self._user.PostMessageW(self._window, self.WM_WAKE, 0, 0)

    def interrupt(self):
        """Sent, not posted: it arrives also while the thread waits inside a call to another program."""
        self._user.SendNotifyMessageW(self._window, self.WM_INTERRUPT, 0, 0)

    def wait(self, done, seconds):
        """done.wait(seconds). On the GUI thread it answers sent messages meanwhile: Qt's clipboard
        belongs to that thread, and our own thread may be waiting for exactly that answer."""
        if threading.current_thread() is not threading.main_thread():
            return done.wait(seconds)
        message, end = self._w.MSG(), time.monotonic() + seconds
        while not done.wait(0.002):
            if time.monotonic() >= end:
                return done.is_set()
            self._user.PeekMessageW(ctypes.byref(message), None, 0, 0, self.PEEK_SENT_ONLY)
        return True

    def rest(self, seconds):
        """time.sleep(seconds) for the clipboard's thread, which answers first what was sent to it."""
        self._user.PeekMessageW(ctypes.byref(self._w.MSG()), None, 0, 0, self.PEEK_SENT_ONLY)
        time.sleep(seconds)

    # -- the clipboard ---------------------------------------------------------------------------

    def open(self, window):
        """`window`: who owns the clipboard once it is emptied; None: it will only be read."""
        return bool(self._user.OpenClipboard(window or self._window))

    def close(self):
        self._user.CloseClipboard()

    def empty(self):
        """Take the clipboard over. Sends a message to its owner and waits for the answer."""
        self._user.EmptyClipboard()

    def offer_text(self):
        self._user.SetClipboardData(CF_UNICODETEXT, None)

    def sequence(self):
        """A number that is another one after every change."""
        return self._user.GetClipboardSequenceNumber()

    def listed(self):
        """[(format, name of a registered format or '')], in the clipboard's order. Reads no data."""
        found, number, name = [], 0, ctypes.create_unicode_buffer(256)
        while number := self._user.EnumClipboardFormats(number):
            known = number >= 0xC000 and self._user.GetClipboardFormatNameW(number, name, 256)
            found.append((number, name.value if known else ''))
        return found

    def read(self, number, most, still_open):
        """The bytes of one format, or None when its owner gives nothing; TooLarge above `most`. Waits
        for an owner that makes the data only now. `still_open()`: false when _interrupt() has closed the clipboard
        during that wait. Then the handle, if one comes at all, is Windows' own again and may be freed already
        ("must not use the handle after ... CloseClipboard", says GetClipboardData's page): it is not touched (#372)."""
        handle = self._user.GetClipboardData(number)
        if not handle or not still_open():
            return None
        if number == CF_ENHMETAFILE:                    # a handle of its own kind, not global memory
            size = self._gdi.GetEnhMetaFileBits(handle, 0, None)
            if size > most:
                raise TooLarge
            data = ctypes.create_string_buffer(size)
            return data.raw if self._gdi.GetEnhMetaFileBits(handle, size, data) else None
        size = self._kernel.GlobalSize(handle)
        if size > most:
            raise TooLarge
        place = self._kernel.GlobalLock(handle)
        if not place:
            return None
        try:
            return ctypes.string_at(place, size)
        finally:
            self._kernel.GlobalUnlock(handle)

    def write(self, formats):
        """{format: bytes}; whether Windows took them all."""
        return all([self._set(number, data) for number, data in formats.items()])

    def mark(self):
        """Keep what is put there in this opening out of the clipboard history and the cloud clipboard; whether
        Windows took it. Real data, never only offered: Microsoft's page does not say that they are asked for."""
        numbers = [self._user.RegisterClipboardFormatW(name) for name in OURS]
        return all([bool(number) and self._set(number, bytes(4)) for number in numbers])

    def _set(self, number, data):
        if number == CF_ENHMETAFILE:
            handle = self._gdi.SetEnhMetaFileBits(len(data), data)
            free = self._gdi.DeleteEnhMetaFile
        else:
            handle = self._kernel.GlobalAlloc(self.GMEM_MOVEABLE, max(len(data), 1))
            free = self._kernel.GlobalFree
            if handle:
                ctypes.memmove(self._kernel.GlobalLock(handle), data, len(data))
                self._kernel.GlobalUnlock(handle)
        if not handle:
            return False
        if not self._user.SetClipboardData(number, handle):
            free(handle)                                # Windows took it over only on success
            return False
        return True

    # -- from any thread -------------------------------------------------------------------------

    def owner(self):
        """The window that owns the clipboard, or None."""
        return self._user.GetClipboardOwner()

    def open_window(self):
        """The window that has the clipboard open; None: nobody, or somebody who did not say."""
        return self._user.GetOpenClipboardWindow()

    def process_of(self, window):
        pid = self._w.DWORD()
        self._user.GetWindowThreadProcessId(int(window), ctypes.byref(pid))
        return pid.value or None

    def processes_of(self, window):
        """The processes of a window and of the windows inside it."""
        found = {self.process_of(window)}

        def child(handle, _):
            found.add(self.process_of(handle))
            return True
        self._user.EnumChildWindows(int(window), self._each_window(child), 0)
        return found - {None}

    def classes_of(self, window):
        """The names of the classes of a window and of the windows inside it; '' for one that is gone."""
        name, found = ctypes.create_unicode_buffer(257), set()

        def look(handle, _):
            found.add(name.value if self._user.GetClassNameW(handle, name, 257) else '')
            return True
        look(int(window), 0)
        self._user.EnumChildWindows(int(window), self._each_window(look), 0)
        return found

    is_file = staticmethod(os.path.isfile)

    def parent_of(self, process):
        """The process that started `process`, if Windows still knows it and it still runs."""
        w = self._w

        class Entry(ctypes.Structure):
            _fields_ = [('size', w.DWORD), ('usage', w.DWORD), ('process', w.DWORD),
                        ('heap', ctypes.c_size_t), ('module', w.DWORD), ('threads', w.DWORD),
                        ('parent', w.DWORD), ('priority', w.LONG), ('flags', w.DWORD),
                        ('file', w.WCHAR * 260)]
        snapshot = self._kernel.CreateToolhelp32Snapshot(self.TH32CS_SNAPPROCESS, 0)
        if snapshot in (None, w.HANDLE(-1).value):
            return None
        try:
            entry = Entry(size=ctypes.sizeof(Entry))
            more = self._kernel.Process32FirstW(snapshot, ctypes.byref(entry))
            while more:
                if entry.process == process:
                    return entry.parent
                more = self._kernel.Process32NextW(snapshot, ctypes.byref(entry))
            return None
        finally:
            self._kernel.CloseHandle(snapshot)

    def program_of(self, process):
        """The path of a process's program, or None when Windows does not tell."""
        handle = self._kernel.OpenProcess(self.PROCESS_QUERY_LIMITED_INFORMATION, False, process)
        if not handle:
            return None
        try:
            path, size = ctypes.create_unicode_buffer(1024), self._w.DWORD(1024)
            found = self._kernel.QueryFullProcessImageNameW(handle, 0, path, ctypes.byref(size))
            return path.value if found else None
        finally:
            self._kernel.CloseHandle(handle)


def _same_text(data, text):
    """Are these bytes of CF_UNICODETEXT `text`, but for the kind of line ends and white space at the end?
    Behind the first NUL there may be anything."""
    if data is None:
        return False
    there = data.decode('utf-16-le', 'replace').split('\0')[0]
    return there.replace('\r\n', '\n').rstrip() == text.replace('\r\n', '\n').rstrip()


def encode(text):
    """The bytes of CF_UNICODETEXT."""
    return (text + '\0').encode('utf-16-le', 'surrogatepass')
