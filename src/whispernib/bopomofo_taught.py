# Copyright 2026 Iblis Lin <iblis@apache.org>
# SPDX-License-Identifier: Apache-2.0
"""
The words a person has taught Microsoft Bopomofo (微軟注音), out of the file in which it keeps them itself, for the
list of candidates (#439). A `terms.TermSource` beside input_method_words.ChewingWords. The input method itself is
never asked: that disturbed the person's own typing.

**Only while the switch is on** (`misc.bopomofo_direct`, off by default), on Windows, and under the account that is
signed in at the desktop, elevated or not: another account has another person's words. Nothing is written, and no word, sound or path goes into a log or an error text.

**Nobody may lose a word because we read.** The input method and its tool for user phrases open the file for
themselves alone. Whoever has it open then without a lock makes them lose what the person just taught, without a
message (tried on Windows Server 2022 and Windows 11, every time). So there is one way in, `read_guarded`:

1. a handle that may only see attributes, which is in nobody's way;
2. a filter oplock on it: from here on Windows lets another program that wants the file wait, and tells us;
3. only then the handle that reads, one reading, and everything is closed.

Refused, broken or late: nothing was read, and a later look tries again. There is never a plain opening. While
somebody waits for our lock, our own opening of step 3 waits for them, so an alarm ends each opening that is late
(`_Alarm`); without one nothing is opened. The order
matters: the first opening after a save takes about 10 ms on Windows 11 (else under 1 ms), and with one handle
for both, the file was open and not guarded for that time (another program was refused in 149 of 300 openings, with
this order in 0 of 300). What is left is the end of our process in the middle of it.

**When it is read:** only when somebody asks (the list of candidates, the page), when its time or size is another
one, when it has rested for QUIET_S, when Microsoft's tool does not run, and when nothing is recorded or
recognised. What the person taught by typing reaches the file late with the new Microsoft Bopomofo: when its tool is
opened. Before that nobody can see it here.

**The form** is not documented by Microsoft. It was read from files with invented words, and is the same on Windows
Server 2022 and Windows 11 26H2. It has no checksum that we know of. Checked are the head, each size, the end of each
text, that there are as many sounds as characters, and the number of words; a file that fails there gives no words
at all. A change that keeps to all this, another character in a word for example, is not noticed. A word with a
sound that is not in our table is left out and counted; with more than MOST_ODD of them the file is one that is not
known.

**The disk is touched by a thread of its own.** Who asks waits WAIT_S at most and gets the words that are held. The
thread is a daemon, so it does not hold up the end of the program either.
"""
import functools
import math
import os
import stat
import struct
import threading
import time
from collections import namedtuple

from whispernib.input_method_words import LENGTHS, MAX_SOUNDS, MAX_WORDS, UnknownForm
from whispernib.lock_rests import beside_a_window, with_rests
from whispernib.terms import Term, TermSource
from whispernib.word_cutting import is_han

PLACE = 'Microsoft', 'IME', '15.0', 'IMETC', 'TCEUDP.UPT'      # under %APPDATA%
TOOL = 'imccphr.exe'
MAX_BYTES = 5_000_000   # 400 words are 0.16 MB, and 0.15 of that is there without a word
# Without a change for so long before it is opened. In the trial 3 s were enough (60 rounds, the tool opened again 0
# to 5 s later). Three times as much costs nobody anything: a word taught now is offered 10 s later.
QUIET_S = 10.0
LIMIT_S = 1.0           # a reading takes 1 to 17 ms; whoever wants the file waits about this long for us at most
AGAIN_S = 0.05          # how often an opening that is late is ended, until it has come back
ALARM = 'bopomofo-alarm'
FAULTS = 3              # after so many in a row the pauses begin
PAUSE_S, LONGEST_S = 60.0, 3600.0       # the first one; each further fault doubles it up to the longest
WAIT_S = 0.1            # how long one who asks waits for a look at the file
MOST_ODD = 3            # words with a sound that is not known, in a form that has nothing odd otherwise

State = namedtuple('State', 'kind count odd', defaults=(0, 0))
# kind: 'none' (switched off, or nothing was ever taught), 'reading' (the first look has not ended), 'read', 'waiting'
# (not possible now, tried again later), 'other account', 'unreadable' or 'unknown' (another form). count: the words
# that can be offered now. odd: those that were left out for a sound that is not known


class NotNow(Exception):
    """The file is not to be had now: somebody uses it, or it took too long. No fault."""


# -- the sound ----------------------------------------------------------------------------------

INITIAL_OF = dict(zip('ㄅㄆㄇㄈㄉㄊㄋㄌㄍㄎㄏㄐㄑㄒㄓㄔㄕㄖㄗㄘㄙ',
                      'b p m f d t n l g k h j q x zh ch sh r z c s'.split()))
FINAL_OF = dict(zip('ㄚㄛㄜㄝㄞㄟㄠㄡㄢㄣㄤㄥㄦ', 'a o e eh ai ei ao ou an en ang eng er'.split()))
TONE_OF = {'ˉ': '1', 'ˊ': '2', 'ˇ': '3', 'ˋ': '4', '˙': '5'}
EMPTY = '\u3000'
# medial -> final -> the pinyin final written in full, as lexicon.split_syllable has it
WITH_MEDIAL = {
    'ㄧ': dict(zip((EMPTY, *'ㄚㄛㄝㄞㄠㄡㄢㄣㄤㄥ'), 'i ia io ie iai iao iou ian in iang ing'.split())),
    'ㄨ': dict(zip((EMPTY, *'ㄚㄛㄞㄟㄢㄣㄤㄥ'), 'u ua uo uai uei uan uen uang ong'.split())),
    'ㄩ': dict(zip((EMPTY, *'ㄝㄢㄣㄥ'), 'v ve van vn iong'.split())),
}
ALONE = 'ㄓㄔㄕㄖㄗㄘㄙ'         # an initial that is a syllable without a final
PALATAL = 'ㄐㄑㄒ'              # one that needs ㄧ or ㄩ


def pinyin_of(syllable):
    """The numbered pinyin (as own_terms.typed_reading takes it) of three slots and a tone; None when that is no
    syllable."""
    initial, medial, final, tone = syllable
    if tone not in TONE_OF or (initial != EMPTY and initial not in INITIAL_OF):
        return None
    if initial in PALATAL and medial not in 'ㄧㄩ':
        return None
    if medial != EMPTY:
        full = WITH_MEDIAL.get(medial, {}).get(final)
    elif final != EMPTY:
        full = FINAL_OF.get(final)
    else:
        full = 'i' if initial in ALONE else None
    if full is None:
        return None
    if initial != EMPTY:
        spelt = INITIAL_OF[initial] + full
    elif medial == 'ㄨ':
        spelt = 'weng' if full == 'ong' else 'w' + (full[1:] or 'u')
    elif full.startswith('v'):
        spelt = 'yu' + full[1:]
    else:
        spelt = full if medial == EMPTY else 'y' + full
    return spelt + TONE_OF[tone]


# -- the form -----------------------------------------------------------------------------------

HEAD = struct.Struct('<8s8I')
MAGIC, VERSION, FIRST = b'USERDEFP', 13, 128
INITIALS, MEDIALS = EMPTY + 'ㄅㄆㄇㄈㄉㄊㄋㄌㄍㄎㄏㄐㄑㄒㄓㄔㄕㄖㄗㄘㄙ', EMPTY + 'ㄧㄨㄩ'
FINALS, TONES = EMPTY + 'ㄚㄛㄜㄝㄞㄟㄠㄡㄢㄣㄤㄥㄦ', 'ˉˊˇˋ˙'


def sound_of(number):
    """The numbered pinyin of a syllable: 5 bits initial, 2 medial, 4 final, 3 tone, 2 that are 0. None when it has
    this form and is no syllable that we know."""
    initial, medial, final, tone = number >> 11, number >> 9 & 3, number >> 5 & 15, number >> 2 & 7
    if number & 3 or not 1 <= tone <= len(TONES):
        raise UnknownForm('a sound')
    if initial >= len(INITIALS) or final >= len(FINALS):
        return None
    return pinyin_of((INITIALS[initial], MEDIALS[medial], FINALS[final], TONES[tone - 1]))


def _text_at(units, at):
    """(the text that begins at `at`, the place behind the 0 that ends it)."""
    if 0 not in units[at:]:
        raise UnknownForm('a text without an end')
    end = units.index(0, at)
    try:
        text = struct.pack(f'<{end - at}H', *units[at:end]).decode('utf-16-le')
    except UnicodeDecodeError:
        text = None                 # raised below and not here: that error holds the text
    if text is None:
        raise UnknownForm('no text')
    return text, end + 1


def _entry(units):
    """(word, its sounds, its shortcut key) of an entry: the size, two numbers a syllable, two 0, the word, 0, the
    key, 0, and what fills it up to four bytes. A word with a key has no sounds."""
    sounds, at = [], 1
    while at + 1 < len(units) and units[at]:
        if units[at + 1]:
            raise UnknownForm('a syllable')
        sounds.append(sound_of(units[at]))
        at += 2
    if units[at:at + 2] != (0, 0):
        raise UnknownForm('no end of the sounds')
    word, at = _text_at(units, at + 2)
    key, at = _text_at(units, at)
    if not word or bool(sounds) == bool(key) or (sounds and len(sounds) != len(word)):
        raise UnknownForm('a word')
    if len(units) != at + at % 2:
        raise UnknownForm('a size')
    return word, sounds, key


def read_words(data):
    """({word: its sounds} that the row can offer, how many were left out for a sound that is not known). Raises
    UnknownForm for anything else that is not as known."""
    if len(data) < FIRST:
        raise UnknownForm('too short')
    magic, zero, version, first, end, size, count, _other, _last = HEAD.unpack(data[:HEAD.size])
    if (magic, zero, version, first, size) != (MAGIC, 0, VERSION, FIRST, len(data)) or not first <= end <= size:
        raise UnknownForm('the head')
    if count > MAX_WORDS:
        raise UnknownForm('too many words')
    words, odd, at = {}, 0, first
    for _ in with_rests(range(count)):
        length = int.from_bytes(data[at:at + 2], 'little')
        if length < 12 or length % 4 or at + length > end:
            raise UnknownForm('a size')
        word, sounds, key = _entry(struct.unpack(f'<{length // 2}H', data[at:at + length]))
        at += length
        if None in sounds:
            odd += 1
            if odd > MOST_ODD:
                raise UnknownForm('the sounds')
            continue
        if key or len(word) not in LENGTHS or not all(map(is_han, word)):
            continue
        sound, known = ' '.join(sounds), words.get(word, ())
        if sound not in known:
            if len(known) >= MAX_SOUNDS:
                raise UnknownForm('too many sounds')
            words[word] = (*known, sound)
    if at != end:
        raise UnknownForm('the number of words')
    return words, odd


# -- the way in ---------------------------------------------------------------------------------

GENERIC_READ, SHARE_ALL, OPEN_EXISTING = 0x80000000, 0x1 | 0x2 | 0x4, 3
FILE_FLAG_OVERLAPPED = 0x40000000
FSCTL_REQUEST_FILTER_OPLOCK = 0x9005C
ERROR_SHARING_VIOLATION, ERROR_OPERATION_ABORTED, ERROR_IO_PENDING = 32, 995, 997
ERROR_OPLOCK_NOT_GRANTED = 300
IN_USE = ERROR_SHARING_VIOLATION, ERROR_OPERATION_ABORTED, ERROR_OPLOCK_NOT_GRANTED     # not now, and no fault
THREAD_TERMINATE = 0x1          # the right that CancelSynchronousIo asks for
WAIT_OBJECT_0 = 0
_KEPT = []                      # what Windows may still write to, should a request never end


class Windows:
    """The calls of `read_guarded`. Whatever can be made before the lock is there is made before it."""

    def __init__(self):
        import ctypes
        from ctypes import wintypes as w

        class Overlapped(ctypes.Structure):
            _fields_ = [('Internal', ctypes.c_size_t), ('InternalHigh', ctypes.c_size_t), ('Offset', w.DWORD),
                        ('OffsetHigh', w.DWORD), ('hEvent', w.HANDLE)]
        self._c, self._w, self._overlapped = ctypes, w, Overlapped
        k = self._k = ctypes.WinDLL('kernel32', use_last_error=True)
        pointer = ctypes.POINTER(Overlapped)
        k.CreateFileW.argtypes = [w.LPCWSTR, w.DWORD, w.DWORD, ctypes.c_void_p, w.DWORD, w.DWORD, w.HANDLE]
        k.CreateFileW.restype = k.CreateEventW.restype = k.OpenThread.restype = w.HANDLE
        k.CreateEventW.argtypes = [ctypes.c_void_p, w.BOOL, w.BOOL, w.LPCWSTR]
        k.DeviceIoControl.argtypes = [w.HANDLE, w.DWORD, ctypes.c_void_p, w.DWORD, ctypes.c_void_p, w.DWORD,
                                      ctypes.c_void_p, pointer]
        k.ReadFile.argtypes = [w.HANDLE, ctypes.c_void_p, w.DWORD, ctypes.c_void_p, pointer]
        k.GetOverlappedResult.argtypes = [w.HANDLE, pointer, ctypes.POINTER(w.DWORD), w.BOOL]
        k.WaitForMultipleObjects.argtypes = [w.DWORD, ctypes.POINTER(w.HANDLE), w.BOOL, w.DWORD]
        k.WaitForSingleObject.argtypes = [w.HANDLE, w.DWORD]
        k.CancelIoEx.argtypes = [w.HANDLE, pointer]
        k.OpenThread.argtypes = [w.DWORD, w.BOOL, w.DWORD]
        k.CancelSynchronousIo.argtypes = [w.HANDLE]
        k.CloseHandle.argtypes = [w.HANDLE]

    def _refused(self):
        error = self._c.get_last_error()
        if error in IN_USE:
            raise NotNow
        raise self._c.WinError(error)

    def _open(self, path, access):
        handle = self._k.CreateFileW(path, access, SHARE_ALL, None, OPEN_EXISTING, FILE_FLAG_OVERLAPPED, None)
        if handle is None or handle == self._c.c_void_p(-1).value:
            self._refused()
        return handle

    def prepare(self, size):
        """What a reading of `size` bytes needs: the buffer, the request for the lock, the one for the bytes."""
        kit = self._c.create_string_buffer(size), self._overlapped(), self._overlapped()
        made = []
        for request in kit[1:]:
            event = self._k.CreateEventW(None, True, False, None)
            if not event:
                error = self._c.get_last_error()
                for other in made:
                    self._k.CloseHandle(other)
                raise self._c.WinError(error)
            request.hEvent = event
            made.append(event)
        return kit

    def open_attributes(self, path):
        return self._open(path, 0)

    def lock(self, handle, kit):
        """The filter oplock; it stays until somebody else wants the file or `handle` is closed. NotNow when somebody
        has the file; another refusal is an error: a disk that knows no such lock will not know it later either."""
        done = self._k.DeviceIoControl(handle, FSCTL_REQUEST_FILTER_OPLOCK, None, 0, None, 0, None,
                                       self._c.byref(kit[1]))
        if done:
            raise NotNow
        if self._c.get_last_error() != ERROR_IO_PENDING:
            self._refused()

    def open_to_read(self, path):
        return self._open(path, GENERIC_READ)

    def read(self, handle, kit, seconds):
        """How many bytes are there now. NotNow when somebody wants the file before, or after `seconds`."""
        c, (buffer, lock, request) = self._c, kit
        if not self._k.ReadFile(handle, buffer, len(buffer), None, c.byref(request)) \
                and c.get_last_error() != ERROR_IO_PENDING:
            self._refused()
        both = (self._w.HANDLE * 2)(request.hEvent, lock.hEvent)
        first = self._k.WaitForMultipleObjects(2, both, False, round(max(0.0, seconds) * 1000))
        if first != WAIT_OBJECT_0:
            self._k.CancelIoEx(handle, c.byref(request))
        got = self._w.DWORD()       # after this call Windows is done with the buffer
        whole = self._k.GetOverlappedResult(handle, c.byref(request), c.byref(got), True)
        if first != WAIT_OBJECT_0:
            raise NotNow
        if not whole:
            self._refused()
        return got.value

    def broken(self, kit):
        return self._k.WaitForSingleObject(kit[1].hEvent, 0) == WAIT_OBJECT_0

    def content(self, kit, size):
        return kit[0].raw[:size]

    def close(self, handle):
        self._k.CloseHandle(handle)

    def drop(self, kit, locked):
        """After the handles are closed. The request for the lock ends with its handle."""
        if locked and self._k.WaitForSingleObject(kit[1].hEvent, 5000) != WAIT_OBJECT_0:
            _KEPT.append(kit)
            return
        for request in kit[1:]:
            self._k.CloseHandle(request.hEvent)

    def this_thread(self):
        return self._k.OpenThread(THREAD_TERMINATE, False, threading.get_native_id())

    def wake(self, thread):
        """End the call of Windows in which `thread` is."""
        self._k.CancelSynchronousIo(thread)


class _Alarm:
    """Ends an opening that does not come back within `seconds`: meanwhile we could be in somebody's way. One ring is
    not enough: it can fall between two calls, and the next opening would wait for ever. So it rings on every AGAIN_S
    until `off`. NotNow when there can be no alarm; then nothing may be opened."""

    def __init__(self, calls, seconds):
        self._calls, self._on, self._lock = calls, True, threading.Lock()
        self._off = threading.Event()
        self._thread = calls.this_thread()
        if not self._thread:
            raise NotNow
        try:
            threading.Thread(target=self._run, args=(seconds,), name=ALARM, daemon=True).start()
        except RuntimeError:        # no more threads, or the program ends
            calls.close(self._thread)
            raise NotNow from None

    def _run(self, seconds):
        while not self._off.wait(seconds):
            self._ring()
            seconds = AGAIN_S

    def _ring(self):
        with self._lock:
            if self._on:
                self._calls.wake(self._thread)

    def off(self):
        self._off.set()
        with self._lock:            # never into a later call of this thread
            self._on = False
            self._calls.close(self._thread)


@functools.cache
def _windows():
    return Windows()


def read_guarded(path, size, calls=None, seconds=LIMIT_S):
    """The bytes of the file at `path`, `size` + 1 at most. Raises NotNow, or OSError. While the lock is held, nothing
    is done but this: open, read, close."""
    calls = calls or _windows()
    kit = calls.prepare(size + 1)
    guard = file = got = None
    locked = False
    try:
        until = time.monotonic() + seconds
        alarm = _Alarm(calls, seconds)
        try:
            guard = calls.open_attributes(path)
            calls.lock(guard, kit)
            locked = True
            if time.monotonic() >= until:
                raise NotNow
            file = calls.open_to_read(path)
            if not calls.broken(kit):
                read = calls.read(file, kit, until - time.monotonic())
                if not calls.broken(kit):
                    got = read
        finally:
            for handle in (file, guard):
                if handle is not None:
                    calls.close(handle)
            alarm.off()
        if got is None:
            raise NotNow
        return calls.content(kit, got)
    finally:
        calls.drop(kit, locked)


# -- who else is at work ------------------------------------------------------------------------

def tool_runs():
    """Whether Microsoft's tool for user phrases runs: it writes when it is closed. Windows only."""
    import ctypes
    from ctypes import wintypes as w

    class Entry(ctypes.Structure):
        _fields_ = [('dwSize', w.DWORD), ('cntUsage', w.DWORD), ('th32ProcessID', w.DWORD),
                    ('th32DefaultHeapID', ctypes.c_size_t), ('th32ModuleID', w.DWORD), ('cntThreads', w.DWORD),
                    ('th32ParentProcessID', w.DWORD), ('pcPriClassBase', w.LONG), ('dwFlags', w.DWORD),
                    ('szExeFile', w.WCHAR * 260)]
    k = ctypes.WinDLL('kernel32', use_last_error=True)
    k.CreateToolhelp32Snapshot.argtypes = [w.DWORD, w.DWORD]
    k.CreateToolhelp32Snapshot.restype = w.HANDLE
    k.Process32FirstW.argtypes = k.Process32NextW.argtypes = [w.HANDLE, ctypes.POINTER(Entry)]
    k.CloseHandle.argtypes = [w.HANDLE]
    every = k.CreateToolhelp32Snapshot(0x2, 0)      # TH32CS_SNAPPROCESS
    entry, seen, found = Entry(dwSize=ctypes.sizeof(Entry)), 0, False
    try:
        more = k.Process32FirstW(every, ctypes.byref(entry))
        while more and not found:
            seen += 1
            found = entry.szExeFile.lower() == TOOL
            more = k.Process32NextW(every, ctypes.byref(entry))
    finally:
        k.CloseHandle(every)
    if not seen:
        raise OSError('no list of the processes')       # an empty list is no answer
    return found


def accounts():
    """(the account of this process, that of the desktop it is on), each the bytes of its SID; None for a desktop
    without a shell. The desktop's is that of the process that shows it (Explorer). Raises OSError; another account may
    not ask that process, which is an answer too. Windows only.

    Not by name: a session and a token can name one person in two ways (a Microsoft account, Entra ID); Microsoft does
    not say that they do not."""
    import ctypes
    from ctypes import wintypes as w
    k, u, a = (ctypes.WinDLL(name, use_last_error=True) for name in ('kernel32', 'user32', 'advapi32'))
    k.GetCurrentProcess.restype = k.OpenProcess.restype = u.GetShellWindow.restype = w.HANDLE
    k.OpenProcess.argtypes = [w.DWORD, w.BOOL, w.DWORD]
    k.CloseHandle.argtypes = [w.HANDLE]
    u.GetWindowThreadProcessId.argtypes = [w.HWND, ctypes.POINTER(w.DWORD)]
    a.OpenProcessToken.argtypes = [w.HANDLE, w.DWORD, ctypes.POINTER(w.HANDLE)]
    a.GetTokenInformation.argtypes = [w.HANDLE, ctypes.c_int, ctypes.c_void_p, w.DWORD, ctypes.POINTER(w.DWORD)]
    a.GetLengthSid.argtypes = [ctypes.c_void_p]
    a.GetLengthSid.restype = w.DWORD

    def checked(value):
        if not value:
            raise ctypes.WinError(ctypes.get_last_error())
        return value

    def account_of(process):
        token, size = w.HANDLE(), w.DWORD()
        checked(a.OpenProcessToken(process, 0x8, ctypes.byref(token)))              # TOKEN_QUERY
        try:
            info = (ctypes.c_void_p * 32)()         # TOKEN_USER: where the SID is, then the SID (68 bytes at most)
            checked(a.GetTokenInformation(token, 1, info, ctypes.sizeof(info), ctypes.byref(size)))
            return ctypes.string_at(info[0], a.GetLengthSid(info[0]))
        finally:
            k.CloseHandle(token)

    own, pid = account_of(k.GetCurrentProcess()), w.DWORD()
    shell = u.GetShellWindow()
    if not shell or not u.GetWindowThreadProcessId(shell, ctypes.byref(pid)):
        return own, None
    process = checked(k.OpenProcess(0x1000, False, pid.value))      # PROCESS_QUERY_LIMITED_INFORMATION
    try:
        return own, account_of(process)
    finally:
        k.CloseHandle(process)


def of_the_person():
    """Whether WhisperNib runs under the account that is signed in at the desktop, so that the file is that of the
    person who dictates. Elevated or not makes no difference: the account is the same, and only a file is read. False
    when it cannot be found out."""
    try:
        own, desktop = accounts()
    except OSError:
        return False
    return desktop is not None and own == desktop


def work_runs():
    """Whether a dictation is recorded, or anything is recognised now."""
    from whispernib import engine_gate
    now = engine_gate.GATE.state()
    return bool(now['holder'] or now['waiting_dictation'] or now['paused_reasons'])


# -- one file -------------------------------------------------------------------------------------

def _stamp(info):
    return info.st_mtime_ns, info.st_size, info.st_ino


class _File:
    """The file at one path, and what was read of it. A look (`_look`, of the class below) runs on a thread of its
    own, one at a time; `held` is replaced as a whole, so it is read without a lock."""
    SAID = 'the words in the file of Microsoft Bopomofo were not read'
    THREAD = 'bopomofo-taught'

    def __init__(self, path, clock):
        self.path, self._clock = path, clock
        self.held = (), State('reading')    # (the terms, the State)
        self._good = None           # the State of the reading that the terms are from
        self._read = None           # the stamp of the file that was read last
        self._said = None           # the fault that is in the log already
        self._lock = threading.Lock()
        self._ended = None          # the Event of the look that runs, or None
        self._late = False          # somebody has waited for it in vain

    def busy(self):
        return self._ended is not None

    def look(self, wait):
        with self._lock:
            ended = self._ended
            if ended is None:
                ended = self._ended = threading.Event()
                self._late = False
                try:
                    threading.Thread(target=self._work, args=(ended,), name=self.THREAD, daemon=True).start()
                except RuntimeError as error:       # no more threads, or the program ends
                    self._ended = None
                    self._fault(error)
                    return
            if self._late or not wait:
                return
        if not ended.wait(wait):
            self._late = True

    def _work(self, ended):
        try:
            with beside_a_window():
                self._look()
        except Exception as error:      # any: no fault of a file may get out (#439)
            self._fault(error)
        else:
            self._said = None
        finally:
            self._ended = None
            ended.set()

    def _fault(self, error):
        fault = type(error).__name__        # never its text, which can hold a word or the path
        if fault != self._said:
            print(f'{self.SAID} ({fault})')
        self._said = fault
        self._keep('unreadable')

    def _keep(self, kind):
        """The words stay; `kind` says why no others came."""
        terms = self.held[0]
        self.held = terms, State(kind, len(terms))

    def _take(self, stamp, terms, state):
        self._read, self._good = stamp, state
        self.held = terms, state


class _OwnFile(_File):
    """When the file is read, and how."""

    def __init__(self, path, clock):
        super().__init__(path, clock)
        self._seen = None           # (the stamp at the last look, since when)
        self._faults = 0            # in a row
        self._again = -math.inf     # before this time nobody looks
        self._unknown_said = self._other_said = False

    def look(self, wait):
        if self._clock() >= self._again:
            super().look(wait)

    def _fault(self, error):
        self._faults += 1
        super()._fault(error)
        if self._faults >= FAULTS:
            self._again = self._clock() + min(PAUSE_S * 2 ** min(self._faults - FAULTS, 20), LONGEST_S)
        if self._faults == FAULTS:
            print('they are tried again after longer and longer pauses')

    def _rested(self, info, stamp):
        """Nothing has changed for QUIET_S, by its own time or since we look (its time can lie in the future)."""
        if self._seen is None or self._seen[0] != stamp:
            self._seen = stamp, self._clock()
        return time.time() - info.st_mtime >= QUIET_S or self._clock() - self._seen[1] >= QUIET_S

    def _look(self):
        self._look_once()
        self._faults = 0

    def _look_once(self):
        if not of_the_person():
            if not self._other_said:
                print('the words of Microsoft Bopomofo are not read: WhisperNib does not run under the account that is '
                      'signed in at the desktop')
            self._other_said = True
            self._read, self.held = None, ((), State('other account'))
            return
        try:
            info = os.stat(self.path)
        except FileNotFoundError:       # nothing was ever taught
            self._read, self.held = None, ((), State('none'))
            return
        stamp = _stamp(info)
        if stamp == self._read:
            self.held = self.held[0], self._good
        elif not stat.S_ISREG(info.st_mode) or info.st_size > MAX_BYTES:
            self._not_known(stamp)
        elif not self._rested(info, stamp) or work_runs() or tool_runs():
            self._keep('waiting')
        elif not info.st_size:          # (there is nothing to read, which Windows calls an error)
            self._not_known(stamp)
        else:
            self._read_it(stamp, info.st_size)

    def _read_it(self, stamp, size):
        try:
            data = read_guarded(self.path, size)
        except NotNow:
            self._keep('waiting')
            return
        if len(data) != size or tool_runs() or _stamp(os.stat(self.path)) != stamp:
            self._keep('waiting')
            return
        try:
            words, odd = read_words(data)
        except UnknownForm:
            self._not_known(stamp)
            return
        terms = tuple(Term(w, 0.0, sounds, 'input method', None, True) for w, sounds in with_rests(words.items()))
        self._take(stamp, terms, State('read', len(terms), odd))

    def _not_known(self, stamp):
        if not self._unknown_said:
            print('the file of Microsoft Bopomofo has a form that is not known here; it is not used')
        self._unknown_said = True
        self._take(stamp, (), State('unknown'))


# -- the source -----------------------------------------------------------------------------------

class TaughtDirectly(TermSource):
    """`chosen()`: the place of the file while the switch is on, else None, asked each time. `terms()` and `state()`
    cause a look at the file, wait for it WAIT_S at most, and never raise. While the file is the same, a look reads its
    time and size only. Another path is another `_OwnFile`: what a look at the old one still finds goes nowhere."""

    def __init__(self, chosen, clock=time.monotonic):
        self._chosen, self._clock = chosen, clock
        self._lock = threading.Lock()
        self._file = None

    def _current(self):
        try:
            path = self._chosen()
        except Exception:           # a configuration that cannot be asked: as if it was off
            path = None
        with self._lock:
            if not path:
                self._file = None
            elif self._file is None or self._file.path != path:
                self._file = _OwnFile(path, self._clock)
            return self._file

    def _held(self, wait):
        file = self._current()
        if file is None:
            return (), State('none')
        if wait is not None:
            file.look(wait)
        return file.held

    def terms(self):
        return self._held(WAIT_S)[0]

    def state(self, wait=WAIT_S):
        """The `State` after a look; `wait` 0 is for the GUI thread."""
        return self._held(wait)[1]

    def held(self):
        """The `State` as it is known, without a look: no file is touched."""
        return self._held(None)[1]

    def busy(self):
        """Whether a look at the file still runs."""
        file = self._file
        return file is not None and file.busy()


SETTING = ('misc', 'bopomofo_direct')
_DEFAULT = []


def offered_here():
    """Whether this system has the setting (Windows)."""
    from whispernib import config_models
    return config_models.applicability(SETTING, {}).applies


def place(environ=None):
    """Where the file is, or None without a folder for the settings of the person."""
    roaming = (os.environ if environ is None else environ).get('APPDATA')
    return os.path.join(roaming, *PLACE) if roaming else None


def switched_on():
    from whispernib.utils import ConfigManager
    return offered_here() and ConfigManager.get_config_value(*SETTING) is True


def file_in_use():
    """The place while the switch is on; None: then nothing is opened, and nobody looks."""
    return place() if switched_on() else None


def default_words():
    """The app's one source: the engine and the page share it."""
    if not _DEFAULT:
        _DEFAULT.append(TaughtDirectly(file_in_use))
    return _DEFAULT[0]
