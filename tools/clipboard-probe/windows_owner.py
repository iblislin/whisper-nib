# Copyright 2026 Iblis Lin <iblis@apache.org>
# SPDX-License-Identifier: Apache-2.0
"""
#278 on a real Windows: how long our own windows stand when they use the clipboard while it belongs to our
`clipboard` thread, and what the whole desktop feels meanwhile. Read windows_owner.md first: what it needs,
what it touches, and the results expected of each row.

    python windows_owner.py --src <checkout>\\src --the-clipboard-will-be-lost [--rounds 5] [--pastes 20]

Synthetic text only. It prints numbers and never what is on the clipboard.
"""
import argparse
import ctypes
import faulthandler
import os
import queue
import subprocess
import sys
import threading
import time

OLD, NEW, OWN = 'probe: the old content', 'probe: the dictation', 'probe: our own box'
UNUSED_KEY = 0xE8               # "unassigned" in Microsoft's list of virtual keys: does nothing anywhere
KEY_EVERY_S = 0.02
GIVE_UP_S = 90                  # the longest one row may stand; then every stack is printed and it ends
SLOW_READER_S = 1.0


# -- Windows ---------------------------------------------------------------------------------------

def user32():
    from ctypes import wintypes as w
    user = ctypes.WinDLL('user32', use_last_error=True)
    user.CallNextHookEx.argtypes = [w.HANDLE, ctypes.c_int, w.WPARAM, w.LPARAM]
    user.CallNextHookEx.restype = ctypes.c_ssize_t
    user.SetWindowsHookExW.argtypes = [ctypes.c_int, ctypes.c_void_p, w.HINSTANCE, w.DWORD]
    user.SetWindowsHookExW.restype = w.HANDLE
    user.UnhookWindowsHookEx.argtypes = [w.HANDLE]
    user.GetMessageW.argtypes = [ctypes.c_void_p, w.HWND, w.UINT, w.UINT]
    user.PostThreadMessageW.argtypes = [w.DWORD, w.UINT, w.WPARAM, w.LPARAM]
    user.keybd_event.argtypes = [w.BYTE, w.BYTE, w.DWORD, ctypes.c_size_t]
    user.keybd_event.restype = None
    user.GetForegroundWindow.restype = w.HWND
    user.GetWindowThreadProcessId.argtypes = [w.HWND, ctypes.c_void_p]
    user.GetWindowThreadProcessId.restype = w.DWORD
    return user


class Hook:
    """A keyboard hook in Python on a thread of its own, as the program has through pynput."""

    def __init__(self):
        self.seen, self._ready = 0, threading.Event()
        self._thread = threading.Thread(target=self._run, daemon=True)
        self._thread.start()
        if not self._ready.wait(10) or not self._handle:
            raise SystemExit('no keyboard hook: nothing can be measured')

    def _run(self):
        from ctypes import wintypes as w
        user, kernel = user32(), ctypes.WinDLL('kernel32')
        kind = ctypes.WINFUNCTYPE(ctypes.c_ssize_t, ctypes.c_int, w.WPARAM, w.LPARAM)

        def called(code, wparam, lparam):
            self.seen += 1
            return user.CallNextHookEx(None, code, wparam, lparam)
        procedure = kind(called)
        self._id = kernel.GetCurrentThreadId()
        self._handle = user.SetWindowsHookExW(13, ctypes.cast(procedure, ctypes.c_void_p), None, 0)
        self._ready.set()
        message = w.MSG()
        while self._handle and user.GetMessageW(ctypes.byref(message), None, 0, 0) > 0:
            pass
        user.UnhookWindowsHookEx(self._handle)

    def end(self):
        user32().PostThreadMessageW(self._id, 0x12, 0, 0)       # WM_QUIT
        self._thread.join(5)


def inject():
    """The other process: a key that does nothing, again and again, and how long Windows took for it. That
    is what any program's input would wait. A line on stdin: tell the longest since the last line."""
    user, lines = user32(), queue.SimpleQueue()

    def read():
        for line in sys.stdin:
            lines.put(line)
        lines.put('')
    threading.Thread(target=read, daemon=True).start()
    longest = 0.0
    while True:
        for flags in (0, 2):                                    # down, up
            began = time.perf_counter()
            user.keybd_event(UNUSED_KEY, 0, flags, 0)
            longest = max(longest, time.perf_counter() - began)
        try:
            line = lines.get(timeout=KEY_EVERY_S)
        except queue.Empty:
            continue
        if not line:
            return
        print(f'{longest:.6f}', flush=True)
        longest = 0.0


class Keys:
    def __init__(self):
        self._process = subprocess.Popen([sys.executable, __file__, '--inject'], stdin=subprocess.PIPE,
                                         stdout=subprocess.PIPE, text=True)
        self.longest()

    def longest(self):
        """The longest that one key took since the last call, in seconds."""
        time.sleep(KEY_EVERY_S * 3)
        self._process.stdin.write('\n')
        self._process.stdin.flush()
        return float(self._process.stdout.readline())

    def end(self):
        self._process.stdin.close()
        try:
            self._process.wait(5)
        except subprocess.TimeoutExpired:
            self._process.kill()


# -- the rows --------------------------------------------------------------------------------------

def rows(clipboard, win_clipboard, app, keys, hook, rounds):
    from PySide6.QtCore import QEvent, QPoint, Qt
    from PySide6.QtGui import QContextMenuEvent, QKeyEvent
    from PySide6.QtWidgets import QMenu, QPlainTextEdit
    try:
        from whisperwriter.ui.widgets import clipboard_calls
    except ImportError:
        clipboard_calls = None              # a source from before the repair

    class Raw(QPlainTextEdit):
        def keyPressEvent(self, event):
            super().keyPressEvent(event)

        def contextMenuEvent(self, event):
            super().contextMenuEvent(event)

    class Repaired(QPlainTextEdit):
        def keyPressEvent(self, event):
            if not clipboard_calls.clipboard_key(self, event):
                super().keyPressEvent(event)

    def box(kind):
        edit = kind()
        edit.setPlainText(OWN)
        edit.selectAll()
        edit.show()
        app.processEvents()
        return edit

    def key(edit, code):
        app.postEvent(edit, QKeyEvent(QEvent.KeyPress, code, Qt.ControlModifier))
        app.processEvents()

    def menu(edit):
        app.postEvent(edit.viewport(), QContextMenuEvent(
            QContextMenuEvent.Mouse, QPoint(5, 5), edit.viewport().mapToGlobal(QPoint(5, 5))))
        app.processEvents()

    def close_menus():
        for widget in app.topLevelWidgets():
            if isinstance(widget, QMenu):
                widget.close()

    raw, plain = box(Raw), box(QPlainTextEdit)
    actions = [
        ('Ctrl+C, raw override', lambda: key(raw, Qt.Key_C)),
        ('Ctrl+X, raw override', lambda: key(raw, Qt.Key_X)),
        ('Ctrl+V, raw override', lambda: key(raw, Qt.Key_V)),
        ('clipboard().setText', lambda: app.clipboard().setText(OWN)),
        ('clipboard().text', lambda: app.clipboard().text()),
        ('right click, raw override', lambda: menu(raw)),
        ('Ctrl+C, no override', lambda: key(plain, Qt.Key_C)),
        ('Ctrl+V, no override', lambda: key(plain, Qt.Key_V)),
        ('right click, no override', lambda: menu(plain)),
    ]
    if clipboard_calls is not None:
        repaired = box(Repaired)
        # no paste of the program is under way here, so this is the call alone, without its wait
        clipboard_calls._let_the_paste_arrive = lambda: None
        actions += [
            ('Ctrl+C, clipboard_key', lambda: key(repaired, Qt.Key_C)),
            ('Ctrl+X, clipboard_key', lambda: key(repaired, Qt.Key_X)),
            ('Ctrl+V, clipboard_key', lambda: key(repaired, Qt.Key_V)),
            ('copy_text', lambda: clipboard_calls.copy_text(OWN)),
        ]

    def nobody():
        """The control: a text that no window owns, written without the module."""
        user, kernel = ctypes.WinDLL('user32'), ctypes.WinDLL('kernel32')
        from ctypes import wintypes as w
        user.CreateWindowExW.restype = w.HWND
        user.CreateWindowExW.argtypes = [w.DWORD, w.LPCWSTR, w.LPCWSTR, w.DWORD, *[ctypes.c_int] * 4,
                                         w.HWND, w.HMENU, w.HINSTANCE, ctypes.c_void_p]
        user.OpenClipboard.argtypes = user.DestroyWindow.argtypes = [w.HWND]
        user.SetClipboardData.argtypes = [w.UINT, w.HANDLE]
        user.SetClipboardData.restype = w.HANDLE
        kernel.GlobalAlloc.argtypes, kernel.GlobalAlloc.restype = [w.UINT, ctypes.c_size_t], ctypes.c_void_p
        kernel.GlobalLock.argtypes, kernel.GlobalLock.restype = [ctypes.c_void_p], ctypes.c_void_p
        kernel.GlobalUnlock.argtypes = [ctypes.c_void_p]
        window = user.CreateWindowExW(0, 'STATIC', None, 0, 0, 0, 0, 0, None, None, None, None)
        while not user.OpenClipboard(window):
            time.sleep(0.005)
        user.EmptyClipboard()
        data = win_clipboard.encode(OLD)
        handle = kernel.GlobalAlloc(2, len(data))
        ctypes.memmove(kernel.GlobalLock(handle), data, len(data))
        kernel.GlobalUnlock(handle)
        user.SetClipboardData(13, handle)
        user.CloseClipboard()
        user.DestroyWindow(window)

    def after_a_paste():
        nobody()
        loan = clipboard.lend(NEW)
        loan.key_is_next(None)
        loan.give_back()

    def on_offer():
        nobody()
        clipboard.lend(NEW).key_is_next(None)

    print(f'{"clipboard belongs to":22} {"what our window does":28} {"it stands (ms)":>18} '
          f'{"a key waits (ms)":>18}  hook calls')
    print(f'{"":22} {"":28} {"median":>9}{"longest":>9} {"median":>9}{"longest":>9}  least')
    sleep = ctypes.PyDLL('kernel32').Sleep          # (PyDLL: it keeps the GIL)
    plans = [('-', 'the GIL is kept for 200 ms', nobody, lambda: sleep(200))]
    plans += [(owner, name, prepare, act) for owner, prepare in (
        ('nobody (control)', nobody), ('after a paste', after_a_paste), ('our offer', on_offer))
        for name, act in actions]
    for owner, name, prepare, act in plans:
        stood, waited, calls = [], [], []
        for _ in range(rounds):
            for edit in (raw, plain, *([repaired] if clipboard_calls else [])):
                edit.setPlainText(OWN)
                edit.selectAll()
            prepare()
            app.processEvents()
            keys.longest()
            seen = hook.seen
            faulthandler.dump_traceback_later(GIVE_UP_S, exit=True)
            began = time.perf_counter()
            act()
            stood.append((time.perf_counter() - began) * 1000)
            waited.append(keys.longest() * 1000)
            faulthandler.cancel_dump_traceback_later()
            calls.append(hook.seen - seen)
            close_menus()
        stood.sort()
        waited.sort()
        half = rounds // 2
        print(f'{owner:22} {name:28} {stood[half]:9.1f}{stood[-1]:9.1f} {waited[half]:9.1f}{waited[-1]:9.1f}'
              f'  {min(calls)}', flush=True)


def facts(clipboard):
    """What the repair relies on, asked of Windows itself."""
    api = clipboard._ask(lambda given_up: clipboard._api)
    user = ctypes.WinDLL('user32')
    user.GetClipboardOwner.restype = ctypes.c_void_p

    def number():
        return api.sequence()

    def there():
        def read(given_up):
            opening = clipboard._open()
            try:
                return api.read(13, 10_000), api.read(1, 10_000)        # Unicode; and ANSI, made by Windows
            finally:
                clipboard._close(opening)
        return clipboard._ask(read)
    clipboard.put(NEW)
    before, owner = number(), user.GetClipboardOwner()
    text, ansi = there()
    after = number()
    time.sleep(1)                   # the clipboard service, and the remote desktop's
    print('after put(): the clipboard has', 'no owner' if owner is None else 'an owner')
    print('  the text is there:', bool(text) and text.decode('utf-16-le').startswith(NEW),
          '| ANSI text too:', bool(ansi) and ansi.startswith(NEW.encode()))
    print('  the sequence number changed by reading:', after - before, '| within 1 s:', number() - after)
    print('  the module still knows it as its own:', clipboard.is_owner())


# -- the paste, as #256 tested it ------------------------------------------------------------------

def target(slow):
    """The program that is pasted into: tells what each paste brought, never the text itself."""
    from PySide6.QtCore import QTimer
    from PySide6.QtGui import QKeySequence
    from PySide6.QtWidgets import QApplication, QPlainTextEdit

    class Box(QPlainTextEdit):
        def keyPressEvent(self, event):
            if event.matches(QKeySequence.StandardKey.Paste):
                time.sleep(slow)
                self.clear()
                super().keyPressEvent(event)
                print({NEW: 'new', OLD: 'OLD', '': 'NOTHING'}.get(self.toPlainText(), 'ANOTHER'), flush=True)
    app = QApplication([])
    box = Box()
    box.setWindowTitle('probe target')
    box.show()
    box.raise_()
    box.activateWindow()
    print(int(box.winId()), flush=True)
    QTimer.singleShot(300_000, app.quit)
    app.exec()


def pastes(clipboard, count, slow):
    user = user32()
    user.AllowSetForegroundWindow(-1)
    process = subprocess.Popen([sys.executable, __file__, '--target', str(slow)], stdout=subprocess.PIPE, text=True)
    came, verdicts, back, skipped = [], [], 0, 0
    lines = queue.SimpleQueue()
    threading.Thread(target=lambda: [lines.put(line.strip()) for line in process.stdout], daemon=True).start()
    try:
        window = int(lines.get(timeout=30))
        time.sleep(1)
        for _ in range(count):
            clipboard.put(OLD)
            time.sleep(0.4)
            loan = clipboard.lend(NEW)
            time.sleep(0.05)
            loan.pause_before_key(0)
            front = user.GetForegroundWindow()
            if front != window or not loan.free(2) or not loan.ours():
                skipped += 1                # never a key into a window that is not ours
                loan.give_back()
                continue
            loan.key_is_next(window)
            for code, flags in ((0x11, 0), (0x56, 0), (0x56, 2), (0x11, 2)):
                user.keybd_event(code, 0, flags, 0)
            verdicts.append(loan.wait_read(3.4))
            try:
                came.append(lines.get(timeout=5))
            except queue.Empty:
                came.append('NO KEY')
            loan.give_back()
            after = clipboard.lend('probe: look')       # what a lend keeps is what was there
            back += after.saved.formats.get(13, b'').decode('utf-16-le').split('\0')[0] == OLD
            after.give_back()
    finally:
        process.kill()
    print(f'{count} pastes, the target reads after {slow:g} s:',
          ', '.join(f'{word} {came.count(word)}' for word in ('new', 'OLD', 'NOTHING', 'ANOTHER', 'NO KEY')),
          f'| seen as read {verdicts.count("read")} | old content back {back} | not tried (not in front) {skipped}')


def main():
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument('--src')
    parser.add_argument('--the-clipboard-will-be-lost', action='store_true')
    parser.add_argument('--rounds', type=int, default=5)
    parser.add_argument('--pastes', type=int, default=20)
    parser.add_argument('--inject', action='store_true', help=argparse.SUPPRESS)
    parser.add_argument('--target', type=float, help=argparse.SUPPRESS)
    options = parser.parse_args()
    if sys.platform != 'win32':
        sys.exit('This probe is for Windows.')
    if options.inject:
        return inject()
    if options.target is not None:
        return target(options.target)
    if not options.src or not options.the_clipboard_will_be_lost:
        sys.exit('Say which source with --src, and --the-clipboard-will-be-lost: what is on the clipboard now '
                 'is overwritten.')
    faulthandler.enable()
    sys.path.insert(0, os.path.abspath(options.src))
    import PySide6
    from PySide6.QtWidgets import QApplication

    from whisperwriter import win_clipboard
    build = sys.getwindowsversion().build
    print(f'Python {sys.version.split()[0]}, PySide {PySide6.__version__}, Windows build {build}, '
          f'module {"with" if hasattr(win_clipboard.Clipboard, "let_it_be_read") else "WITHOUT"} the repair of #278')
    app = QApplication([])
    clipboard = win_clipboard.Clipboard()
    try:
        facts(clipboard)
        # before the hook and the keys: they are no part of it
        for slow in (0, SLOW_READER_S):
            pastes(clipboard, options.pastes, slow)
        hook, keys = Hook(), Keys()
        try:
            rows(clipboard, win_clipboard, app, keys, hook, options.rounds)
        finally:
            keys.end()
            hook.end()
    finally:
        clipboard.put('')               # nothing of the probe stays
        app.closeAllWindows()


if __name__ == '__main__':
    main()
