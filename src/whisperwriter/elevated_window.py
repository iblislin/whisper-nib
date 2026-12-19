# Copyright 2026 Iblis Lin <iblis@apache.org>
# SPDX-License-Identifier: Apache-2.0
"""
A program run as administrator in front keeps the hotkey from WhisperNib (#159), said once.

The hotkey comes through a low-level keyboard hook, and Windows does not call the hook of a process
that is not elevated while a window of an elevated one is in front. Measured on a Windows test
machine (tools/windows-hook-probe, the results are in the issue): with notepad started as
administrator in front, a non-elevated hook saw 0 of 3 right-Ctrl presses and an elevated one 3 of 3;
with an ordinary window in front, both saw 3 of 3. A window that swallows Ctrl itself does not stop
the hook. The keys were injected by an elevated process, so the difference is the window in front.

So on Windows the app looks at the program in front, once a second (WhisperWriterApp starts the
timer): when it runs elevated and WhisperNib does not, the tray says so, ONCE per program in a run
(by its file name; by its window class when the file cannot be read, and then the notice says
"the program in front": a window title may carry personal data), with the two ways out: start
WhisperNib as administrator, or that program without. Whether it is elevated is its token's
TokenElevation, read with OpenProcess(PROCESS_QUERY_LIMITED_INFORMATION); access denied on the way
counts as elevated (a process may not open what runs above it); any other failure (the process is
gone) says nothing.

The logic takes the Windows calls as an object (`system`), so it is tested with a fake on Linux;
only _Win32 calls Windows, and only default_system() on Windows builds one.
"""
import collections
import logging
import ntpath
import os
import sys

from whisperwriter.i18n import QT_TRANSLATE_NOOP, translate

_log = logging.getLogger(__name__)

POLL_MS = 1000
ERROR_ACCESS_DENIED = 5

TITLE = QT_TRANSLATE_NOOP('elevated_window', 'The hotkey does not work in {program}')
MESSAGE = QT_TRANSLATE_NOOP(
    'elevated_window',
    '{program} runs as administrator and WhisperNib does not, so Windows does not pass WhisperNib '
    'the keys pressed while {program} is in front. To dictate into it, start WhisperNib with '
    '「Run as administrator」, or start {program} without administrator rights if it does not need '
    'them.')
# When the file cannot be read: never the window's title, which may carry personal data, and
# notify() prints what it shows.
UNNAMED_TITLE = QT_TRANSLATE_NOOP('elevated_window', 'The hotkey does not work in the program in front')
UNNAMED_MESSAGE = QT_TRANSLATE_NOOP(
    'elevated_window',
    'The program in front runs as administrator and WhisperNib does not, so Windows does not pass '
    'WhisperNib the keys pressed while it is in front. To dictate into it, start WhisperNib with '
    '「Run as administrator」, or start that program without administrator rights if it does not '
    'need them.')

# #159, the installed program: the notice itself is the way to 「以系統管理員身分執行」 in the settings
# (a click opens the question; main.offer_run_as_admin), so it says so instead of the right-click.
OFFER_MESSAGE = QT_TRANSLATE_NOOP(
    'elevated_window',
    '{program} runs as administrator and WhisperNib does not, so Windows does not pass WhisperNib '
    'the keys pressed while {program} is in front. Click this notice to switch WhisperNib to '
    '「Run as administrator」, or start {program} without administrator rights if it does not need '
    'them.')
UNNAMED_OFFER_MESSAGE = QT_TRANSLATE_NOOP(
    'elevated_window',
    'The program in front runs as administrator and WhisperNib does not, so Windows does not pass '
    'WhisperNib the keys pressed while it is in front. Click this notice to switch WhisperNib to '
    '「Run as administrator」, or start that program without administrator rights if it does not '
    'need them.')

Foreground = collections.namedtuple('Foreground', 'pid window_class')


def _denied(error):
    return getattr(error, 'winerror', None) == ERROR_ACCESS_DENIED


def inspect(pid, system):
    """(elevated, file path or None) of process `pid`; elevated is True, False or None (unknown)."""
    try:
        handle = system.open_process(pid)
    except OSError as error:
        return (True if _denied(error) else None), None
    try:
        try:
            path = system.image_path(handle)
        except OSError:
            path = None
        try:
            return bool(system.token_elevation(handle)), path
        except OSError as error:
            return (True if _denied(error) else None), path
    finally:
        system.close(handle)


class Watcher:
    """poll() looks at the window in front and tells notify(title, message) about an elevated
    program, once per program; it returns what identifies the program ('file:<name>' or
    'class:<window class>') when it told, else None. With `offer` (the installed program), the
    notice says that a click switches to 「Run as administrator」 and notify gets `offer` as its
    third argument, called when the notice is clicked."""

    def __init__(self, notify, system=None, own_pid=None, offer=None):
        self._notify = notify
        self._offer = offer
        self._system = system
        self._own_pid = os.getpid() if own_pid is None else own_pid
        self._own_elevated = None
        self._last_pid = None
        self._told = set()

    def poll(self):
        system = self._system
        if system is None:
            return None
        if self._own_elevated is None:
            try:
                self._own_elevated = bool(system.own_elevated())
            except OSError as error:      # never seen; then a notice may be one too many
                _log.warning('own elevation unknown (%s)', error)
                self._own_elevated = False
        if self._own_elevated:
            return None
        front = system.foreground()
        if front is None or not front.pid or front.pid == self._own_pid or front.pid == self._last_pid:
            return None
        self._last_pid = front.pid
        elevated, path = inspect(front.pid, system)
        if not elevated:
            return None
        program = ntpath.basename(path) if path else None
        key = 'file:' + program.lower() if program else 'class:' + front.window_class
        if key in self._told:
            return None
        self._told.add(key)
        _log.info('the program in front runs as administrator: %s', key)
        offer = self._offer
        if program:
            title = translate('elevated_window', TITLE).format(program=program)
            message = translate('elevated_window', OFFER_MESSAGE if offer else MESSAGE).format(
                program=program)
        else:
            title = translate('elevated_window', UNNAMED_TITLE)
            message = translate('elevated_window', UNNAMED_OFFER_MESSAGE if offer else UNNAMED_MESSAGE)
        if offer is not None:
            self._notify(title, message, offer)
        else:
            self._notify(title, message)
        return key


class _Win32:
    """The Windows calls Watcher makes (Windows only)."""

    PROCESS_QUERY_LIMITED_INFORMATION = 0x1000
    TOKEN_QUERY = 0x0008
    TOKEN_ELEVATION = 20

    def __init__(self):
        import ctypes
        from ctypes import wintypes
        self._ctypes = ctypes
        self._w = wintypes
        user32 = ctypes.WinDLL('user32', use_last_error=True)
        kernel32 = ctypes.WinDLL('kernel32', use_last_error=True)
        advapi32 = ctypes.WinDLL('advapi32', use_last_error=True)
        user32.GetForegroundWindow.restype = wintypes.HWND
        user32.GetWindowThreadProcessId.argtypes = [wintypes.HWND, ctypes.POINTER(wintypes.DWORD)]
        user32.GetWindowThreadProcessId.restype = wintypes.DWORD
        user32.GetClassNameW.argtypes = [wintypes.HWND, wintypes.LPWSTR, ctypes.c_int]
        kernel32.OpenProcess.argtypes = [wintypes.DWORD, wintypes.BOOL, wintypes.DWORD]
        kernel32.OpenProcess.restype = wintypes.HANDLE
        kernel32.GetCurrentProcess.restype = wintypes.HANDLE
        kernel32.CloseHandle.argtypes = [wintypes.HANDLE]
        kernel32.QueryFullProcessImageNameW.argtypes = [
            wintypes.HANDLE, wintypes.DWORD, wintypes.LPWSTR, ctypes.POINTER(wintypes.DWORD)]
        advapi32.OpenProcessToken.argtypes = [
            wintypes.HANDLE, wintypes.DWORD, ctypes.POINTER(wintypes.HANDLE)]
        advapi32.GetTokenInformation.argtypes = [
            wintypes.HANDLE, ctypes.c_int, ctypes.c_void_p, wintypes.DWORD,
            ctypes.POINTER(wintypes.DWORD)]
        self._user32, self._kernel32, self._advapi32 = user32, kernel32, advapi32

    def _error(self):
        return self._ctypes.WinError(self._ctypes.get_last_error())

    def own_elevated(self):
        return self.token_elevation(self._kernel32.GetCurrentProcess())

    def foreground(self):
        ctypes, w = self._ctypes, self._w
        hwnd = self._user32.GetForegroundWindow()
        if not hwnd:
            return None
        pid = w.DWORD()
        self._user32.GetWindowThreadProcessId(hwnd, ctypes.byref(pid))
        window_class = ctypes.create_unicode_buffer(256)
        self._user32.GetClassNameW(hwnd, window_class, 256)
        return Foreground(pid.value, window_class.value)

    def open_process(self, pid):
        handle = self._kernel32.OpenProcess(self.PROCESS_QUERY_LIMITED_INFORMATION, False, pid)
        if not handle:
            raise self._error()
        return handle

    def image_path(self, handle):
        ctypes, w = self._ctypes, self._w
        buffer = ctypes.create_unicode_buffer(1024)
        size = w.DWORD(1024)
        if not self._kernel32.QueryFullProcessImageNameW(handle, 0, buffer, ctypes.byref(size)):
            raise self._error()
        return buffer.value

    def token_elevation(self, handle):
        ctypes, w = self._ctypes, self._w
        token = w.HANDLE()
        if not self._advapi32.OpenProcessToken(handle, self.TOKEN_QUERY, ctypes.byref(token)):
            raise self._error()
        try:
            elevation = w.DWORD()
            size = w.DWORD()
            if not self._advapi32.GetTokenInformation(token, self.TOKEN_ELEVATION, ctypes.byref(elevation),
                                                      ctypes.sizeof(elevation), ctypes.byref(size)):
                raise self._error()
            return elevation.value
        finally:
            self._kernel32.CloseHandle(token)

    def close(self, handle):
        self._kernel32.CloseHandle(handle)


def default_system():
    """The real Windows calls on Windows, None elsewhere."""
    return _Win32() if sys.platform == 'win32' else None
