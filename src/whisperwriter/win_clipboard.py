# Copyright 2026 Iblis Lin <iblis@apache.org>
# SPDX-License-Identifier: Apache-2.0
"""
The Windows clipboard for one paste (#256): lend it our text, know when the program in front has read
it, and only then put back what the user had.

Before this, the old content went back a fixed 0.4 s after Ctrl+V: a program that reads the clipboard
later (Word, up to 1.7 s) pasted the user's OLD clipboard. And a program that finds the clipboard
open in another process's hands pastes nothing at all.

The clipboard belongs to a window, and Windows talks to that window's thread. So one thread of its
own has a hidden window and makes every call:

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
An asker who names no window (0) is nobody we know, so the same holds, with one exception: a target
built on Chromium never names one, and there a nameless asker counts as the target, unless a nameless
one asked before the key too. One read is not the end either: Word reads again a moment later (QUIET_S).

WHEN to press. The clipboard service of Windows (cbdhsvc, in a svchost.exe) opens the clipboard 200 ms
after a change, whoever made it, and a program that pastes in that moment gets nothing. The key used to
come at 203 ms. So the thread notes when each change was, also those of other programs: when dictation
follows dictation, the old content that just went back is a change too. See SERVICE_S and
Loan.pause_before_key().

The rules of #197: every wait has a limit, a call that gets no answer raises Busy, and a call that
answers late changes nothing any more. A caller on the GUI thread goes on answering Windows' messages
while it waits, because the clipboard's owner may be our own Qt.

`Win32` is all that touches Windows; tests/test_win_clipboard.py gives `Clipboard` a fake one. No
text ever gets into a message, a log line or an exception.
"""
import ctypes
import ntpath
import queue
import threading
import time

CF_UNICODETEXT = 13

# How long the thread tries to open a clipboard that somebody else has open (as pyperclip does).
OPEN_S = 0.5
OPEN_POLL_S = 0.005
# The longest a caller waits for the thread (#197).
ANSWER_S = 2.0
# How often a Loan looks.
POLL_S = 0.001
# A program that has read the text may read it again (Word did 0.17 s later on a busy computer, and
# pasted the old text once in 300 when that was back too soon): it is through when nobody has had the
# clipboard open for so long, and we wait for that at most so long.
QUIET_S = 0.4
QUIET_TIMEOUT_S = 1.5
# From, to (s after a change): when the clipboard service of Windows has it open. Seen between 200 and
# 212 ms; the rest is room for a computer that is busy, and for a program that needs a moment to read.
SERVICE_S = (0.17, 0.25)
# How long a clipboard manager gets to read a text it was refused before.
MANAGER_S = 0.3
# Programs that read every new clipboard and never paste it: the remote desktop's clipboard, and the
# service behind Windows' own clipboard history and cloud clipboard.
MANAGERS = frozenset({'rdpclip.exe', 'svchost.exe'})

# wait_read()'s answers
READ = 'read'           # the text was pasted
UNSURE = 'unsure'       # another program has read it; whether the target has, nobody can tell
UNREAD = 'unread'       # nobody has read it since the key


class Busy(Exception):
    """The clipboard did not answer in time."""


class Target:
    """The program the paste key goes to; `window` None: not known. It is more than the process of its
    window: a Store program's window belongs to ApplicationFrameHost and only a child window to the
    program, and a browser is many processes of one program file."""

    def __init__(self, api, window):
        self._api = api
        self._processes = set(api.processes_of(window)) if window else set()
        self._programs = {api.program_of(process) for process in self._processes} - {None}
        self._others = set()
        # Programs built on Chromium open the clipboard without naming a window.
        self.nameless = bool(window) and api.class_of(window).startswith('Chrome_WidgetWin')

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


class Loan:
    """The clipboard while our text is on it. Used by the thread that pastes, but for hand_over_to()."""

    def __init__(self, clipboard, saved):
        self._clipboard, self._api = clipboard, clipboard._api
        self.saved = saved
        self._key_went, self._target = False, Target(self._api, None)
        self._early = set()         # who asked before the key (None: one who gives no name)
        self._readers = []          # who was served

    def hand_over_to(self, process):
        """On the clipboard's thread: `process` (None: it gives no name) asks for the text. Does it
        get it?"""
        if not self._key_went:
            self._early.add(process)
            return False
        if self._clipboard.is_manager(process):
            return False
        self._readers.append(process)
        return True

    def ours(self):
        """Nobody has put anything else on the clipboard."""
        return self._clipboard.is_owner()

    def pause_before_key(self, hold):
        """Wait until a key that goes down `hold` seconds from now does not meet the clipboard
        service."""
        first, last = SERVICE_S
        while True:
            down = time.monotonic() + hold
            meets = [change for change in self._clipboard.changes if first < down - change < last]
            if not meets:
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

    def key_is_next(self, target=None):
        """The paste key goes out now, to the window `target`."""
        self._target = Target(self._api, target)
        self._key_went = True

    def wait_read(self, seconds, sure=True):
        """Was the text read since key_is_next()? Waits at most `seconds` for the program the key went
        to, and then until it is through. `sure` False: UNSURE is an answer too, at once."""
        end = time.monotonic() + seconds
        while True:
            verdict = self._verdict()
            if verdict == UNSURE and not sure:
                return verdict
            if verdict == READ or time.monotonic() >= end:
                break
            time.sleep(POLL_S)
        if verdict != UNREAD:
            self.free(QUIET_TIMEOUT_S, calm=QUIET_S)
        return verdict

    def _verdict(self):
        readers = list(self._readers)
        if any(self._is_target(process) for process in readers):
            return READ
        if not readers:
            return UNREAD
        # Somebody else has the text, and Windows asks no more. The target can only be seen now while
        # it has the clipboard open.
        window = self._api.open_window()
        if window and self._is_target(self._api.process_of(window)):
            self._readers.append(self._api.process_of(window))
            return READ
        return UNSURE

    def _is_target(self, process):
        if process is None:
            return self._target.nameless and None not in self._early
        return self._target.has(process)

    def give_back(self):
        """Put the old content back, unless the clipboard has got another one; whether it was."""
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
    """The thread and its window. `api`: makes the Win32 object, on that thread."""

    def __init__(self, api=None):
        self._make = api or Win32
        self._api = None
        self._jobs = queue.SimpleQueue()
        self._thread = None
        self._start, self._ready = threading.Lock(), threading.Event()
        self._loan = None           # what is on offer: (Loan, text); the clipboard's thread only
        self._names = {}            # process id -> is it one of MANAGERS
        self.changes = ()           # when the last changes were; replaced on the clipboard's thread only

    # -- the thread ------------------------------------------------------------------------------

    def _changed(self):
        self.changes = (*self.changes[-15:], time.monotonic())

    def _ask(self, work, *arguments):
        """work(given_up, *arguments) on the thread; its value, or its exception, or Busy.

        given_up(): the caller has gone. Asked before every step that changes the clipboard, so that a
        call which hung does not overwrite something newer when it comes back."""
        answer = _Answer()
        ready = self.watch()
        with self._start:
            ready.wait(ANSWER_S)
            if self._api is None:
                raise Busy('the clipboard thread did not start')
            self._jobs.put((work, arguments, answer))
        self._api.wake()
        if not self._api.wait(answer.done, ANSWER_S) and answer.give_up():
            raise Busy(f'the clipboard gave no answer within {ANSWER_S:g} s')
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
            self._api = self._make(self._asked_for_text, self._run_jobs, self._changed)
        finally:
            self._ready.set()
        self._api.loop()

    def _run_jobs(self):
        while True:
            try:
                work, arguments, answer = self._jobs.get_nowait()
            except queue.Empty:
                return
            if not answer.wanted():
                continue            # given up while it waited behind a call that hung
            try:
                answer.finish(value=work(answer.given_up, *arguments))
            except Exception as error:
                answer.finish(error=error)

    def _asked_for_text(self, process):
        """Windows wants the text on offer for `process`: the text, or None."""
        if self._loan is None:
            return None
        loan, text = self._loan
        return text if loan.hand_over_to(process) else None

    # -- on the thread ---------------------------------------------------------------------------

    def _open(self):
        end = time.monotonic() + OPEN_S
        while not self._api.open():
            if time.monotonic() >= end:
                raise Busy('another program keeps the clipboard open')
            time.sleep(OPEN_POLL_S)

    def _lend(self, given_up, text):
        self._open()
        try:
            if self._loan is not None and self.is_owner():
                saved = self._loan[0].saved     # our last text was never taken off: not the user's
            else:
                saved = self._api.read()
            if given_up():
                return None
            self._loan = None
            self._api.empty()       # waits for the owner's thread: this is where a call can hang
            if given_up():
                self._api.write(saved)
                return None
            loan = Loan(self, saved)
            self._loan = loan, text
            self._api.offer_text()
            self._changed()         # Windows' own word of it comes only after this
            return loan
        finally:
            self._api.close()

    def _replace(self, given_up, loan, formats):
        """Put `formats` there for good, if `loan` is still what is on the clipboard."""
        if self._loan is None or self._loan[0] is not loan or not self.is_owner():
            return False
        self._open()
        try:
            # asked again: between the first look and the opening somebody may have copied
            if given_up() or not self.is_owner():
                return False
            self._api.empty()
            self._api.write(formats)
            return True
        finally:
            self._api.close()

    def _give_back(self, given_up, loan):
        done = self._replace(given_up, loan, loan.saved)
        if done:
            self._loan = None
        return done

    def _hand_over(self, given_up, loan):
        text = self._loan[1] if self._loan is not None else ''
        return self._replace(given_up, loan, {CF_UNICODETEXT: encode(text)})

    def _put(self, given_up, text):
        self._open()
        try:
            if not given_up():
                self._loan = None
                self._api.empty()
                self._api.write({CF_UNICODETEXT: encode(text)})
        finally:
            self._api.close()

    # -- the interface ---------------------------------------------------------------------------

    def is_owner(self):
        """Is what is on the clipboard still what this object put there?"""
        return self._api is not None and self._api.is_owner()

    def is_manager(self, process):
        """Is `process` one that reads every new clipboard and never pastes it?"""
        if process is None:
            return False
        if process not in self._names:
            program = self._api.program_of(process)
            self._names[process] = ntpath.basename(program or '').lower() in MANAGERS
        return self._names[process]

    def lend(self, text):
        """Offer `text`, and keep what is there now for Loan.give_back(); the Loan."""
        return self._ask(self._lend, text)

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
    open_window(), process_of(), program_of() and is_owner() from any thread.

    asked(process): Windows wants the text that was offered; run_jobs(): wake() was called; changed():
    somebody, perhaps we, changed the clipboard."""

    WM_RENDERFORMAT, WM_CLIPBOARDUPDATE = 0x305, 0x31D
    WM_WAKE = 0x8001                                    # WM_APP + 1
    GMEM_MOVEABLE = 2
    PEEK_SENT_ONLY = 0x40 << 16                         # PM_NOREMOVE | PM_QS_SENDMESSAGE
    PROCESS_QUERY_LIMITED_INFORMATION, TH32CS_SNAPPROCESS = 0x1000, 2

    def __init__(self, asked, run_jobs, changed):
        from ctypes import wintypes as w
        self._w, self._asked, self._run_jobs, self._changed = w, asked, run_jobs, changed
        self._each_window = ctypes.WINFUNCTYPE(w.BOOL, w.HWND, w.LPARAM)
        self._user, self._kernel = self._declare(w)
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
        self._user.RegisterClassW(ctypes.byref(WindowClass(procedure=self._procedure,
                                                           instance=instance, name=name)))
        self._window = self._user.CreateWindowExW(0, name, None, 0, 0, 0, 0, 0, None, None, instance,
                                                  None)
        if not self._window:
            raise ctypes.WinError(ctypes.get_last_error())
        self._user.AddClipboardFormatListener(self._window)

    @staticmethod
    def _declare(w):
        user = ctypes.WinDLL('user32', use_last_error=True)
        kernel = ctypes.WinDLL('kernel32', use_last_error=True)
        pointer, number = ctypes.c_void_p, ctypes.c_int
        for function, result, arguments in (
                (user.DefWindowProcW, ctypes.c_ssize_t, [w.HWND, w.UINT, w.WPARAM, w.LPARAM]),
                (user.RegisterClassW, w.ATOM, [pointer]),
                (user.CreateWindowExW, w.HWND, [w.DWORD, w.LPCWSTR, w.LPCWSTR, w.DWORD, number, number,
                                                number, number, w.HWND, w.HMENU, w.HINSTANCE, pointer]),
                (user.PostMessageW, w.BOOL, [w.HWND, w.UINT, w.WPARAM, w.LPARAM]),
                (user.GetMessageW, number, [pointer, w.HWND, w.UINT, w.UINT]),
                (user.PeekMessageW, w.BOOL, [pointer, w.HWND, w.UINT, w.UINT, w.UINT]),
                (user.DispatchMessageW, ctypes.c_ssize_t, [pointer]),
                (user.OpenClipboard, w.BOOL, [w.HWND]), (user.CloseClipboard, w.BOOL, []),
                (user.EmptyClipboard, w.BOOL, []), (user.GetClipboardOwner, w.HWND, []),
                (user.GetOpenClipboardWindow, w.HWND, []),
                (user.AddClipboardFormatListener, w.BOOL, [w.HWND]),
                (user.GetClipboardData, w.HANDLE, [w.UINT]),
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
        return user, kernel

    # -- the thread's window ---------------------------------------------------------------------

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
        return self._user.DefWindowProcW(window, message, wparam, lparam)

    def loop(self):
        message = self._w.MSG()
        while self._user.GetMessageW(ctypes.byref(message), None, 0, 0) > 0:
            self._user.DispatchMessageW(ctypes.byref(message))

    def wake(self):
        self._user.PostMessageW(self._window, self.WM_WAKE, 0, 0)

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

    # -- the clipboard ---------------------------------------------------------------------------

    def open(self):
        return bool(self._user.OpenClipboard(self._window))

    def close(self):
        self._user.CloseClipboard()

    def empty(self):
        """Take the clipboard over. Sends a message to its owner and waits for the answer."""
        self._user.EmptyClipboard()

    def offer_text(self):
        self._user.SetClipboardData(CF_UNICODETEXT, None)

    def read(self):
        """{format: bytes} of what is there; the text only, so far (#257)."""
        found = {}
        handle = self._user.GetClipboardData(CF_UNICODETEXT)
        place = self._kernel.GlobalLock(handle) if handle else None
        if place:
            try:
                found[CF_UNICODETEXT] = ctypes.string_at(place, self._kernel.GlobalSize(handle))
            finally:
                self._kernel.GlobalUnlock(handle)
        return found

    def write(self, formats):
        for number, data in formats.items():
            self._set(number, data)

    def _set(self, number, data):
        handle = self._kernel.GlobalAlloc(self.GMEM_MOVEABLE, len(data))
        if not handle:
            return
        ctypes.memmove(self._kernel.GlobalLock(handle), data, len(data))
        self._kernel.GlobalUnlock(handle)
        if not self._user.SetClipboardData(number, handle):
            self._kernel.GlobalFree(handle)             # Windows took it over only on success

    # -- from any thread -------------------------------------------------------------------------

    def is_owner(self):
        return self._user.GetClipboardOwner() == self._window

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

    def class_of(self, window):
        name = ctypes.create_unicode_buffer(256)
        self._user.GetClassNameW(int(window), name, 256)
        return name.value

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


def encode(text):
    """The bytes of CF_UNICODETEXT."""
    return (text + '\0').encode('utf-16-le', 'surrogatepass')
