# Copyright 2026 Iblis Lin <iblis@apache.org>
# SPDX-License-Identifier: Apache-2.0
"""
Windows: every tray click opens the window, even right after a double click (#191).

The symptom: now and then one click on the tray icon does nothing at all, and the next click
works; or, with the window already open, a click takes the focus away and does not give it back.

What Qt does (qwindowssystemtrayicon.cpp, Qt 6.12, the version the app ships): the shell tells
the icon's hidden message window about clicks with NOTIFYICON_VERSION_4 messages. Qt turns
NIN_SELECT (sent when the button comes up) into `Trigger`, and WM_LBUTTONDBLCLK (the button
going DOWN for the second time) into `DoubleClick`. Because a double click is followed by one
more button-up, Qt also sets a flag on WM_LBUTTONDBLCLK that makes it drop the NEXT NIN_SELECT,
whenever that comes. So:

- the second click of a double click runs our handler on the button-down, before the shell has
  handed over the right to take the foreground (it does that with the select on the button-up,
  which Qt drops); the taskbar has the focus at that moment, and keeps it;
- if no NIN_SELECT follows that double click, the flag stays set, and the next click, however
  much later, is dropped entirely: Tray._activated is never called.

Measured on a Windows test machine by posting the shell's messages to Qt's own window (Qt 6.12.1),
the maintainer's recipe (three clicks with the window open, 「確定」, repeat): when no select follows
a double click, the first click of 34 of 100 rounds opened nothing before this module and 0 after;
with the select, 0 either way. Whether the real shell ever leaves that select out could not be
measured there (its injected clicks reach the icon without any select at all), so that link is
still to be confirmed on a real desktop; the activation log lines (tray.py, main.show_window)
are there for that.

A native event filter cannot do this: the shell sends these messages (SendMessage-style), so they
never pass through the event loop where filters run; on the test machine a filter saw none of the
clicks that a subclass of the same window saw.

So this module subclasses Qt's tray message window (SetWindowSubclass, the documented way to
watch another window procedure of the same thread) and keeps WM_LBUTTONDBLCLK from Qt. Qt then
never sets its flag, and every NIN_SELECT, which is what Microsoft recommends version-4 icons
listen to, reaches Qt as `Trigger`. The app does the same for Trigger and DoubleClick (open the
window), so the only change is that the second click of a double click is handled on its
button-up, with the foreground right, instead of on its button-down without it. Every other
message passes through untouched.

The decision (`keep_from_qt`) is pure and tested on Linux, and so is SelectGuard with a fake
system; only _Win32 calls Windows, and only install() on Windows builds one.
"""
import logging
import os
import sys

_log = logging.getLogger(__name__)

WM_APP = 0x8000
QT_TRAY_MESSAGE = WM_APP + 101          # Qt's MYWM_NOTIFYICON, the icon's uCallbackMessage
WM_LBUTTONDBLCLK = 0x0203
NIN_SELECT = 0x0400
NIN_KEYSELECT = 0x0401
TRAY_WINDOW_TITLE = 'QTrayIconMessageWindow'    # the title Qt gives that hidden window
SUBCLASS_ID = 191


def keep_from_qt(message, lparam):
    """True for the one tray message Qt must not see: a left double click (see the docstring)."""
    return message == QT_TRAY_MESSAGE and (lparam & 0xFFFF) == WM_LBUTTONDBLCLK


class SelectGuard:
    """Holds the subclass of Qt's tray message window(s) of this process.

    `system` has find_tray_windows(pid) -> [hwnd] and subclass(hwnd, proc) -> bool, where
    proc(message, lparam) returns True to keep the message from Qt."""

    def __init__(self, system, log=None):
        self.system = system
        self.log = log or _log
        self.windows = []
        self.kept = 0

    def install(self, pid):
        """Subclass every tray window of `pid`; returns how many."""
        for hwnd in self.system.find_tray_windows(pid):
            if hwnd not in self.windows and self.system.subclass(hwnd, self.filter):
                self.windows.append(hwnd)
        return len(self.windows)

    def filter(self, message, lparam):
        if keep_from_qt(message, lparam):
            self.kept += 1
            self.log.info('tray: double click kept from Qt (%d so far), the select that follows '
                          'opens the window', self.kept)
            return True
        return False


class _Win32:
    """The Windows calls SelectGuard makes (Windows only)."""

    def __init__(self):
        import ctypes
        from ctypes import wintypes
        self._ctypes, self._w = ctypes, wintypes
        user32 = ctypes.WinDLL('user32')
        comctl32 = ctypes.WinDLL('comctl32')
        self.WNDENUMPROC = ctypes.WINFUNCTYPE(wintypes.BOOL, wintypes.HWND, wintypes.LPARAM)
        self.SUBCLASSPROC = ctypes.WINFUNCTYPE(
            ctypes.c_ssize_t, wintypes.HWND, wintypes.UINT, wintypes.WPARAM, wintypes.LPARAM,
            ctypes.c_size_t, ctypes.c_size_t)
        user32.EnumWindows.argtypes = [self.WNDENUMPROC, wintypes.LPARAM]
        user32.GetWindowThreadProcessId.argtypes = [wintypes.HWND, ctypes.POINTER(wintypes.DWORD)]
        user32.GetWindowTextW.argtypes = [wintypes.HWND, wintypes.LPWSTR, ctypes.c_int]
        comctl32.SetWindowSubclass.argtypes = [wintypes.HWND, self.SUBCLASSPROC, ctypes.c_size_t,
                                               ctypes.c_size_t]
        comctl32.SetWindowSubclass.restype = wintypes.BOOL
        comctl32.DefSubclassProc.argtypes = [wintypes.HWND, wintypes.UINT, wintypes.WPARAM,
                                             wintypes.LPARAM]
        comctl32.DefSubclassProc.restype = ctypes.c_ssize_t
        self._user32, self._comctl32 = user32, comctl32
        # The callbacks Windows holds pointers to: kept for the life of the process, so that a
        # window Qt destroys late (at exit) never calls freed memory.
        self._procs = []

    def find_tray_windows(self, pid):
        ctypes, w = self._ctypes, self._w
        found = []

        def visit(hwnd, _lparam):
            owner = w.DWORD()
            self._user32.GetWindowThreadProcessId(hwnd, ctypes.byref(owner))
            if owner.value == pid:
                title = ctypes.create_unicode_buffer(64)
                self._user32.GetWindowTextW(hwnd, title, 64)
                if title.value == TRAY_WINDOW_TITLE:
                    found.append(int(hwnd))
            return True
        self._user32.EnumWindows(self.WNDENUMPROC(visit), 0)
        return found

    def subclass(self, hwnd, decide):
        comctl32 = self._comctl32

        def proc(window, message, wparam, lparam, _id, _data):
            try:
                if decide(message, lparam):
                    return 0
            except Exception:   # noqa: BLE001 - never break Qt's tray over a logging problem
                pass
            return comctl32.DefSubclassProc(window, message, wparam, lparam)
        callback = self.SUBCLASSPROC(proc)
        self._procs.append(callback)
        return bool(comctl32.SetWindowSubclass(hwnd, callback, SUBCLASS_ID, 0))


def front_state(hwnd, platform=None, user32=None):
    """Windows: 'in front' / 'behind' / 'minimised' / 'hidden' for the window `hwnd`, as Windows
    sees it right now (the activation log line, #191); elsewhere None. Never raises."""
    if (platform or sys.platform) != 'win32' or not hwnd:
        return None
    try:
        if user32 is None:
            import ctypes
            from ctypes import wintypes
            user32 = ctypes.WinDLL('user32')
            user32.GetForegroundWindow.restype = wintypes.HWND
            user32.IsWindowVisible.argtypes = [wintypes.HWND]
            user32.IsIconic.argtypes = [wintypes.HWND]
        if not user32.IsWindowVisible(hwnd):
            return 'hidden'
        if user32.IsIconic(hwnd):
            return 'minimised'
        return 'in front' if int(user32.GetForegroundWindow() or 0) == int(hwnd) else 'behind'
    except Exception as error:  # noqa: BLE001
        return f'unknown ({type(error).__name__})'


def install(platform=None, system=None, pid=None):
    """On Windows, subclass this process's tray window (call it after the tray icon is shown,
    which is when Qt creates that window) and return the guard (the caller keeps it); elsewhere
    return None. Never raises: the tray must work without the fix rather than not at all."""
    if (platform or sys.platform) != 'win32':
        return None
    try:
        guard = SelectGuard(system or _Win32())
        count = guard.install(os.getpid() if pid is None else pid)
        _log.info('tray: click guard on %d tray window(s) (#191)', count)
        return guard
    except Exception as error:  # noqa: BLE001
        _log.warning('tray: click guard not installed (%s)', type(error).__name__)
        return None
