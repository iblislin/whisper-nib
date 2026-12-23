#!/usr/bin/env python3
# Copyright 2026 Iblis Lin <iblis@apache.org>
# SPDX-License-Identifier: Apache-2.0
"""
#85 spike, Windows TEST machines only: uia_probe.py's rules on several programs, again and again.

  python uia_matrix.py --out results.jsonl [--repeat 30] [--only notepad,chrome-textarea] [--clipboard]

Run it in the logged-on desktop session (a scheduled task with LogonType Interactive), in a folder
of its own: every program gets a file or a profile there. It needs `comtypes` and nothing else.

Without --clipboard it NEVER touches the clipboard, because a remote desktop shares that with the
computer in front of the user: the text goes in as Unicode key events, and over the selected span
the same way. So that measures finding, selecting and replacing.

--clipboard, only when the user of BOTH computers has agreed: the text is pasted with Ctrl+V as the
program does it (copy, 150 ms, the keys held 50 ms each, 400 ms, the old text back), it is checked
that the old text is back, and a second round counts the Ctrl+Z it takes to undo a replacement. What
was on the clipboard is kept in memory during the run and put back at the end; it is never written.

Somebody else's windows may be open. Before every key the window in front must be the probe's own;
anything else, or a key or mouse event that was not injected (a person), ends the whole run.

What a program shows is read without UI Automation where that is possible: the saved file, or for a
browser the window's title, where page.html puts the field's text. One JSON line per program:
verdicts, counts, times.
"""
import argparse
import ctypes
import json
import os
import re
import shutil
import statistics
import subprocess
import sys
import threading
import time
import traceback
import zipfile
from collections import Counter
from ctypes import wintypes as W

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
from span import Refused, settled  # noqa: E402
import uia_probe as rules  # noqa: E402
from uia_probe import BEFORE, FIXED, PASTED  # noqa: E402

user32 = ctypes.WinDLL('user32', use_last_error=True)
kernel32 = ctypes.WinDLL('kernel32', use_last_error=True)
LRESULT = ctypes.c_ssize_t
HOOKPROC = ctypes.WINFUNCTYPE(LRESULT, ctypes.c_int, W.WPARAM, W.LPARAM)
ENUMPROC = ctypes.WINFUNCTYPE(W.BOOL, W.HWND, W.LPARAM)
CTRL, DELETE, HOME, END, LEFT, BACK = 0x11, 0x2E, 0x24, 0x23, 0x25, 0x08
EXTENDED = {DELETE, HOME, END, LEFT}
KEYUP, UNICODE, EXTENDEDKEY = 2, 4, 1
WM_CLOSE = 0x10


class KEYBDINPUT(ctypes.Structure):
    _fields_ = [('wVk', W.WORD), ('wScan', W.WORD), ('dwFlags', W.DWORD), ('time', W.DWORD),
                ('dwExtraInfo', ctypes.c_size_t)]


class INPUT(ctypes.Structure):
    class Either(ctypes.Union):
        _fields_ = [('ki', KEYBDINPUT), ('as_large_as_a_mouse_event', ctypes.c_byte * 32)]
    _fields_ = [('type', W.DWORD), ('u', Either)]


class LASTINPUTINFO(ctypes.Structure):
    _fields_ = [('cbSize', W.UINT), ('dwTime', W.DWORD)]


user32.SendInput.argtypes = [W.UINT, ctypes.POINTER(INPUT), ctypes.c_int]
user32.GetForegroundWindow.restype = W.HWND
user32.GetWindowThreadProcessId.argtypes = [W.HWND, ctypes.POINTER(W.DWORD)]
user32.GetWindowTextW.argtypes = [W.HWND, W.LPWSTR, ctypes.c_int]
user32.IsWindowVisible.argtypes = [W.HWND]
user32.SetForegroundWindow.argtypes = user32.BringWindowToTop.argtypes = [W.HWND]
user32.PostMessageW.argtypes = [W.HWND, W.UINT, W.WPARAM, W.LPARAM]
user32.EnumWindows.argtypes = [ENUMPROC, W.LPARAM]
user32.SetWindowsHookExW.argtypes = [ctypes.c_int, HOOKPROC, W.HINSTANCE, W.DWORD]
user32.SetWindowsHookExW.restype = W.HANDLE
user32.CallNextHookEx.argtypes = [W.HANDLE, ctypes.c_int, W.WPARAM, W.LPARAM]
user32.CallNextHookEx.restype = LRESULT


class Stop(BaseException):
    """End the whole run: not our window in front, or a person at the desk."""


class Person:
    """Notices a key or mouse event nobody injected. Which one is neither looked at nor kept."""

    def __init__(self):
        self.seen = False
        self.procs = [HOOKPROC(self._watch(8, 0x10)), HOOKPROC(self._watch(12, 0x01))]
        ready = threading.Event()
        threading.Thread(target=self._run, args=(ready,), daemon=True).start()
        if not ready.wait(5) or not self.hooked:
            raise Stop('cannot watch for a person')

    def _watch(self, flags_at, injected):
        def hook(code, wparam, lparam):
            if code >= 0 and not W.DWORD.from_address(lparam + flags_at).value & injected:
                self.seen = True
            return user32.CallNextHookEx(None, code, wparam, lparam)
        return hook

    def _run(self, ready):
        self.hooked = all([user32.SetWindowsHookExW(number, proc, None, 0)
                           for number, proc in zip((13, 14), self.procs)])
        ready.set()
        message = W.MSG()
        while user32.GetMessageW(ctypes.byref(message), None, 0, 0) > 0:
            pass


def idle_seconds():
    info = LASTINPUTINFO(ctypes.sizeof(LASTINPUTINFO))
    user32.GetLastInputInfo(ctypes.byref(info))
    return ((kernel32.GetTickCount() - info.dwTime) & 0xffffffff) / 1000


def title(window):
    text = ctypes.create_unicode_buffer(1024)
    user32.GetWindowTextW(window, text, 1024)
    return text.value


def windows():
    found = []

    def one(window, _):
        if user32.IsWindowVisible(window) and title(window):
            found.append(window)
        return True

    user32.EnumWindows(ENUMPROC(one), 0)
    return found


class Clipboard:
    """The Windows clipboard. `spoilt` counts the pastes after which the old text was not back."""
    UNICODETEXT, MOVEABLE = 13, 2
    # handles that are not memory: bitmaps, metafiles, palettes, what only its owner can draw
    NO_MEMORY = {2, 3, 9, 14} | set(range(0x80, 0x90)) | set(range(0x300, 0x400))

    def __init__(self, when_seen):
        user32.CreateWindowExW.restype = W.HWND
        user32.CreateWindowExW.argtypes = [W.DWORD, W.LPCWSTR, W.LPCWSTR, W.DWORD] + [ctypes.c_int] * 4 + [
            W.HWND, W.HMENU, W.HINSTANCE, W.LPVOID]
        user32.OpenClipboard.argtypes = [W.HWND]
        user32.GetClipboardData.restype = user32.SetClipboardData.restype = W.HANDLE
        user32.SetClipboardData.argtypes = [W.UINT, W.HANDLE]
        kernel32.GlobalAlloc.restype = kernel32.GlobalLock.restype = ctypes.c_void_p
        kernel32.GlobalAlloc.argtypes = [W.UINT, ctypes.c_size_t]
        kernel32.GlobalSize.restype = ctypes.c_size_t
        for call in (kernel32.GlobalLock, kernel32.GlobalUnlock, kernel32.GlobalSize):
            call.argtypes = [ctypes.c_void_p]
        self.window = user32.CreateWindowExW(0, 'STATIC', None, 0, 0, 0, 0, 0, None, None, None, None)
        self.when_seen = when_seen
        self.start()

    def start(self):
        self.pastes = self.spoilt = self.slowest = 0
        self.seen = Counter()

    def _open(self):
        for _ in range(100):
            if user32.OpenClipboard(self.window):
                return
            time.sleep(0.02)
        raise Stop('the clipboard is in use')

    def read(self):
        """{format: bytes} of all that is memory."""
        self._open()
        try:
            found, number = {}, user32.EnumClipboardFormats(0)
            while number:
                handle = None if number in self.NO_MEMORY else user32.GetClipboardData(number)
                size = kernel32.GlobalSize(handle) if handle else 0
                place = kernel32.GlobalLock(handle) if size else None
                if place:
                    found[number] = ctypes.string_at(place, size)
                    kernel32.GlobalUnlock(handle)
                number = user32.EnumClipboardFormats(number)
            return found
        finally:
            user32.CloseClipboard()

    def write(self, formats):
        self._open()
        try:
            user32.EmptyClipboard()
            for number, data in formats.items():
                handle = kernel32.GlobalAlloc(self.MOVEABLE, len(data))
                ctypes.memmove(kernel32.GlobalLock(handle), data, len(data))
                kernel32.GlobalUnlock(handle)
                user32.SetClipboardData(number, handle)
        finally:
            user32.CloseClipboard()

    def text(self):
        raw = self.read().get(self.UNICODETEXT, b'')
        return raw.decode('utf-16-le', 'replace').split('\0')[0]

    def copy(self, text):
        self.write({self.UNICODETEXT: (text + '\0').encode('utf-16-le')})

    def paste(self, hands, text, there):
        """As input_simulation.py does it: the old text is back 0.4 s after the keys. With
        --restore-when-seen it is back as soon as there() says the new text is in the field."""
        old = f'a11y-old-{self.pastes}'
        self.copy(old)
        previous = self.text()
        self.copy(text)
        mine = user32.GetClipboardSequenceNumber()
        time.sleep(0.15)
        before_keys = user32.GetClipboardSequenceNumber() != mine
        hands.chord(CTRL, ord('V'), hold=0.05)
        if self.when_seen:
            began = time.monotonic()
            while not there() and time.monotonic() - began < 10:
                time.sleep(0.02)
            self.slowest = max(self.slowest, time.monotonic() - began + 0.1)
        else:
            time.sleep(0.3)                     # and 0.1 in chord()
        # Did somebody else (a remote desktop's clipboard) write to it, and did the paste arrive?
        others = ('others-before-the-keys' if before_keys else 'others-later'
                  if user32.GetClipboardSequenceNumber() != mine else 'nobody-else')
        self.seen[f'{others}: {"arrived" if there() else "NOT arrived"}'] += 1
        self.copy(previous)
        self.pastes += 1
        time.sleep(0.05)
        self.spoilt += self.text() != old


class Hands:
    """The keyboard, for one window only. `clipboard`: put() pastes instead of typing."""

    def __init__(self, person, window, clipboard=None):
        self.person, self.window, self.clipboard = person, window, clipboard

    def check(self):
        if self.person.seen:
            raise Stop('a person is using the desktop')
        if user32.GetForegroundWindow() != self.window:
            raise Stop('another window is in front')

    def _send(self, events, look=True):
        if look:
            self.check()
        array = (INPUT * len(events))()
        for item, (vk, scan, flags) in zip(array, events):
            item.type, item.u.ki = 1, KEYBDINPUT(vk, scan, flags, 0, 0)
        if user32.SendInput(len(events), array, ctypes.sizeof(INPUT)) != len(events):
            raise Stop('the input was not taken')

    def chord(self, *keys, hold=0):
        down = [(k, user32.MapVirtualKeyW(k, 0), EXTENDEDKEY if k in EXTENDED else 0) for k in keys]
        up = [(k, s, f | KEYUP) for k, s, f in reversed(down)]
        if hold:
            sent = 0
            try:
                for event in down:
                    self._send([event])
                    sent += 1
                    time.sleep(hold)
            finally:                            # whatever happens, no key stays down
                for event in up[len(up) - sent:]:
                    self._send([event], look=False)
                    time.sleep(hold)
        else:
            self._send(down + up)
        time.sleep(0.1)

    def put(self, text, there):
        if self.clipboard:
            self.clipboard.paste(self, text, there)
        else:
            self.type(text)

    def type(self, text):
        raw = text.encode('utf-16-le')
        units = [int.from_bytes(raw[i:i + 2], 'little') for i in range(0, len(raw), 2)]
        self._send([(0, u, UNICODE | up) for u in units for up in (0, KEYUP)])
        time.sleep(0.1)


# -- the programs ------------------------------------------------------------------------------

def first(*paths):
    paths = [os.path.expandvars(p) for p in paths]
    return next((p for p in paths if os.path.exists(p)), None)


def docx(path):
    """The smallest document Word opens."""
    kind = 'application/vnd.openxmlformats-officedocument.wordprocessingml.document.main+xml'
    office = 'http://schemas.openxmlformats.org/officeDocument/2006/relationships/officeDocument'
    with zipfile.ZipFile(path, 'w') as z:
        z.writestr('[Content_Types].xml', '<Types xmlns="http://schemas.openxmlformats.org/package/'
                   '2006/content-types"><Default Extension="rels" ContentType="application/vnd.'
                   'openxmlformats-package.relationships+xml"/><Override PartName="/word/document'
                   f'.xml" ContentType="{kind}"/></Types>')
        z.writestr('_rels/.rels', '<Relationships xmlns="http://schemas.openxmlformats.org/package/'
                   f'2006/relationships"><Relationship Id="rId1" Type="{office}" '
                   'Target="word/document.xml"/></Relationships>')
        z.writestr('word/document.xml', '<w:document xmlns:w="http://schemas.openxmlformats.org/'
                   'wordprocessingml/2006/main"><w:body><w:p/></w:body></w:document>')


def docx_text(path):
    with zipfile.ZipFile(path) as z:
        xml = z.read('word/document.xml').decode()
    return ''.join(re.findall(r'<w:t(?: [^>]*)?>([^<]*)</w:t>', xml))


def plain_text(path):
    with open(path, encoding='utf-8-sig') as f:
        return f.read()


def programs(work):
    """name: (command, kind, how to read back: a path and its reader, 'title', or None)"""
    note, vsnote, word = (os.path.join(work, n) for n in ('a11y-note.txt', 'a11y-code.txt',
                                                          'a11y-word.docx'))
    for path in (note, vsnote):
        with open(path, 'w', encoding='utf-8-sig') as f:
            f.write('')
    docx(word)
    page = 'file:///' + os.path.join(HERE, 'page.html').replace('\\', '/')
    all_of_them = {}

    def add(name, exe, arguments, kind='text', back=None):
        if exe:
            all_of_them[name] = ([exe, *arguments], kind, back)

    add('notepad', first(r'%SystemRoot%\System32\notepad.exe'), [note], back=(note, plain_text))
    for name, exe in (('chrome', first(r'%ProgramFiles%\Google\Chrome\Application\chrome.exe')),
                      ('edge', first(r'%ProgramFiles(x86)%\Microsoft\Edge\Application\msedge.exe'))):
        for field in ('textarea', 'input', 'editable', 'textbox', 'password'):
            add(f'{name}-{field}', exe, [
                f'--user-data-dir={os.path.join(work, name)}', '--no-first-run',
                '--no-default-browser-check', '--disable-sync', f'--app={page}#{field}'],
                'password' if field == 'password' else 'text', 'title')
    add('wordpad', first(r'%ProgramFiles%\Windows NT\Accessories\wordpad.exe'), [])
    add('word', first(r'%ProgramFiles%\Microsoft Office\root\Office16\WINWORD.EXE'),
        ['/a', '/q', word], back=(word, docx_text))
    add('vscode', first(r'%LOCALAPPDATA%\Programs\Microsoft VS Code\Code.exe'), [
        f'--user-data-dir={os.path.join(work, "code")}',
        f'--extensions-dir={os.path.join(work, "code-ext")}', '--skip-welcome',
        '--skip-release-notes', '--disable-workspace-trust', '--disable-telemetry', vsnote],
        back=(vsnote, plain_text))
    return all_of_them


class Run:
    def __init__(self, desktop, hands, back, result):
        self.desktop, self.hands, self.back, self.r = desktop, hands, back, result

    def shown(self, want):
        """What the program shows; waits for `want`, and returns what there is in the end."""
        if self.back is None:
            read = self.pattern().DocumentRange.GetText
            settled(lambda: read(-1).strip('\r\n') == want)
            return read(-1).strip('\r\n')
        if self.back == 'title':
            settled(lambda: title(self.hands.window) == 'a11y:' + want)
            return title(self.hands.window).removeprefix('a11y:')
        path, reader = self.back
        self.hands.chord(CTRL, ord('S'))
        last = ['']

        def saved():
            try:
                last[0] = reader(path).strip('\r\n')
            except (OSError, KeyError, zipfile.BadZipFile):
                return False
            return last[0] == want

        settled(saved)
        return last[0]

    def element(self):
        return self.desktop.focused()

    def pattern(self):
        pattern = self.desktop.pattern(self.element(), rules.TEXT_PATTERN, 'IUIAutomationTextPattern')
        if not pattern:
            raise Refused('no-text-pattern')
        return pattern

    def describe(self):
        began = time.perf_counter()
        element = None
        while element is None:          # Word gives a COM error while it is still starting
            try:
                element = self.element()
            except Exception:
                if time.perf_counter() - began > 20:
                    raise
                time.sleep(0.5)
                self.hands.check()
        took = time.perf_counter() - began
        # A browser makes its objects when somebody first asks: until then its window is the answer.
        while (not element.CurrentIsPassword
               and element.CurrentControlType not in (rules.EDIT, rules.DOCUMENT)
               and time.perf_counter() - began < 10):
            time.sleep(0.05)
            self.hands.check()
            element = self.element()
        self.r['field_after_ms'] = round((time.perf_counter() - began) * 1000, 1)
        if element.CurrentIsPassword:
            raise Refused('password')
        value = self.desktop.pattern(element, rules.VALUE_PATTERN, 'IUIAutomationValuePattern')
        self.r.update({'class': element.CurrentClassName, 'framework': element.CurrentFrameworkId,
                       'control_type': element.CurrentControlType, 'value_pattern': bool(value),
                       'find_focus_ms': round(took * 1000, 1)})
        rules.check_readable(element, value.CurrentIsReadOnly if value else None)
        self.pattern()

    def fresh(self, before=BEFORE):
        self.hands.chord(CTRL, ord('A'))
        self.hands.chord(DELETE)
        self.hands.type(before)
        def there():
            return rules.in_front_of_caret(self.pattern(), PASTED)

        self.hands.put(PASTED, there)
        if not settled(there):
            raise Refused('not-in-front-of-caret')

    def replaced(self, front, times):
        """The user typed `12`, in front or behind; replace, put the caret back; was it seen?
        (Digits: of `xy` Word makes `Xy`.)"""
        self.fresh()
        if front:
            self.hands.chord(CTRL, HOME)
        self.hands.type('12')
        time.sleep(0.1)
        began = time.perf_counter()
        caret = rules.caret_beside(self.pattern(), PASTED)
        rules.select_only(self.pattern, PASTED)
        selected = time.perf_counter()

        def there():
            try:
                return rules.find_only(self.pattern().DocumentRange, FIXED)
            except Refused:
                return None

        self.hands.put(FIXED, there)
        seen = settled(there)
        times.append((selected - began, time.perf_counter() - selected - 0.1))
        if seen:
            rules.put_caret_beside(self.pattern(), FIXED, *caret)
        time.sleep(0.1)
        return seen

    def undone(self, front):
        """How many Ctrl+Z bring the old text back after a replacement; None: not in four."""
        arrived = '' if self.replaced(front, []) else ' (the paste had not arrived)'
        want = '12' + BEFORE + PASTED if front else BEFORE + PASTED + '12'
        for step in range(1, 5):
            self.hands.chord(CTRL, ord('Z'))
            if self.shown(want) == want:
                return f'{step}{arrived}'
        return f'None{arrived}'

    def once(self, front, times):
        """Replace; is the text right, and the caret?"""
        seen = self.replaced(front, times)
        self.hands.type('|')
        want = '12|' + BEFORE + FIXED if front else BEFORE + FIXED + '12|'
        text = self.shown(want)
        if text.replace('|', '') != want.replace('|', ''):
            self.r.setdefault('first_wrong', text)      # the probe's own document, its own text
            return 'WRONG' if seen else 'wrong-and-noticed'
        return 'right' if text == want else 'caret-wrong'

    def text(self, repeat):
        count, times = Counter(), []
        for n in range(repeat):
            try:
                count[self.once(n % 2 == 0, times)] += 1
            except Refused as error:
                count['refused: ' + error.reason] += 1
        self.r['repeat'] = dict(count)
        if times:
            for name, values in zip(('select_ms', 'replace_ms'), zip(*times)):
                self.r[name] = [round(f(values) * 1000, 1) for f in (min, statistics.median, max)]
        if self.hands.clipboard:
            self.r.pop('replace_ms', None)      # mostly the fixed waits of paste()
            steps = Counter()
            for n in range(repeat):
                try:
                    steps[str(self.undone(n % 2 == 0))] += 1
                except Refused as error:
                    steps['refused: ' + error.reason] += 1
            self.r['undo_steps'] = dict(steps)
        self.r['changed_must_refuse'] = self.must_refuse(BEFORE, change=True)
        self.r['twice_must_refuse'] = self.must_refuse(PASTED, change=False)
        if self.hands.clipboard:
            self.r['pastes'] = self.hands.clipboard.pastes
            self.r['old_clipboard_not_back'] = self.hands.clipboard.spoilt
            self.r['clipboard_written_by'] = dict(self.hands.clipboard.seen)
            if self.hands.clipboard.when_seen:
                self.r['slowest_paste_ms'] = round(self.hands.clipboard.slowest * 1000)

    def must_refuse(self, before, change):
        want = before + PASTED
        try:
            self.fresh(before)
            if change:
                self.hands.chord(LEFT)
                self.hands.chord(BACK)
                self.hands.type('z')
                time.sleep(0.3)
                want = want[:-2] + 'z' + want[-1]
            if self.shown(want) != want:        # control: the text is what this case is about
                return 'not tried: the keys did something else'
            rules.find_only(self.pattern().DocumentRange, PASTED)
            return 'FOUND'
        except Refused as error:
            return error.reason


def to_front(window):
    """As tools/windows-hook-probe does it: borrow the input state of the thread in front."""
    thread = user32.GetWindowThreadProcessId(user32.GetForegroundWindow(), None)
    me = kernel32.GetCurrentThreadId()
    attached = user32.AttachThreadInput(me, thread, True)
    user32.BringWindowToTop(window)
    user32.SetForegroundWindow(window)
    if attached:
        user32.AttachThreadInput(me, thread, False)


def try_program(desktop, person, name, command, kind, back, repeat, clipboard):
    result = {'program': name}
    before = set(windows())
    process = subprocess.Popen(command)
    window = None
    try:
        end = time.monotonic() + 60
        while window is None and time.monotonic() < end:
            time.sleep(0.5)
            mine = ('a11y', 'WordPad') if name == 'wordpad' else ('a11y',)
            window = next((w for w in windows() if w not in before
                           and any(m in title(w) for m in mine)), None)
        if window is None:
            return dict(result, error='no window')
        time.sleep(12 if name in ('word', 'vscode') else 4)
        to_front(window)
        time.sleep(1)
        if clipboard:
            clipboard.start()
        hands = Hands(person, window, clipboard)
        hands.check()
        run = Run(desktop, hands, back, result)
        try:
            run.describe()
            if kind == 'text':
                run.text(repeat)
            else:
                result['verdict'] = 'NOT REFUSED'
        except Refused as error:
            result['verdict'] = error.reason
        return result
    finally:
        if name == 'word' and window:       # closed, not killed: a kill leaves a recovery file
            if user32.GetForegroundWindow() == window and not person.seen:
                hands.chord(CTRL, ord('S'))
                time.sleep(1)
            user32.PostMessageW(window, WM_CLOSE, 0, 0)
            try:
                process.wait(15)
            except subprocess.TimeoutExpired:
                result['left_open'] = True
        else:
            subprocess.run(['taskkill', '/F', '/T', '/PID', str(process.pid)], capture_output=True)
        time.sleep(1)


def main():
    parser = argparse.ArgumentParser(description=__doc__.split('\n\n')[0])
    parser.add_argument('--out', required=True)
    parser.add_argument('--only', default='')
    parser.add_argument('--repeat', type=int, default=30)
    parser.add_argument('--idle', type=float, default=600,
                        help='seconds without input before the start; less only right after a run '
                             'of your own, whose keys count as input')
    parser.add_argument('--clipboard', action='store_true',
                        help='paste with Ctrl+V: overwrites the clipboard, also of a computer that '
                             'shares it through a remote desktop')
    parser.add_argument('--restore-when-seen', action='store_true',
                        help='with --clipboard: put the old text back when the new one has been '
                             'read in the field, instead of after 0.4 s')
    options = parser.parse_args()
    clipboard = theirs = None

    def say(result):
        with open(options.out, 'a', encoding='utf-8') as out:
            out.write(json.dumps(result, ensure_ascii=False) + '\n')

    try:
        if idle_seconds() < options.idle:
            raise Stop('somebody used this desktop a moment ago')
        person = Person()
        work = os.path.join(HERE, 'work')
        shutil.rmtree(work, ignore_errors=True)
        os.makedirs(work)
        desktop = rules.Automation()
        if options.clipboard:
            clipboard = Clipboard(options.restore_when_seen)
            theirs = clipboard.read()
        for name, (command, kind, back) in programs(work).items():
            if options.only and name not in options.only.split(','):
                continue
            try:
                say(try_program(desktop, person, name, command, kind, back, options.repeat,
                                clipboard))
            except Exception as error:      # one program's failure is not the others'
                where = traceback.extract_tb(error.__traceback__)[-1]
                say({'program': name, 'error': type(error).__name__,
                     'at': f'{os.path.basename(where.filename)}:{where.lineno}'})
        end = {'finished': True}
    except Stop as error:
        end = {'stopped': str(error)}
    if theirs is not None:
        clipboard.write(theirs)
        back = clipboard.read()
        end['clipboard_put_back'] = all(back.get(n) == data for n, data in theirs.items())
        end['clipboard_was_empty'] = not theirs
    say(end)


if __name__ == '__main__':
    main()
