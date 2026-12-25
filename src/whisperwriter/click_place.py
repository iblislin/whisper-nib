# Copyright 2026 Iblis Lin <iblis@apache.org>
# SPDX-License-Identifier: Apache-2.0
"""
Whose window a mouse press landed on, for last_paste.py (#343).

A click on a window of ours or on the taskbar cannot move the caret in the window that got the last
paste; a click into that window can. So `at(x, y, target)` answers one of

- OWN: a window of this process;
- TASKBAR: the taskbar with its previews (Windows), a panel (X11: a window of the type "dock");
- OTHER: a window of a program that is neither of these nor the target's;
- None: the target's program, or nobody can tell. The caller takes that for "the caret may have moved".

On Windows this runs inside the low-level mouse hook, before the click is delivered: the window is the
one that will get it, and the whole desktop waits. So only calls that read what the kernel knows are
allowed here: nothing that sends a message or opens a process.

On X11 it runs a moment after the press, on the listener's thread, and nobody waits for it.
"""
import ctypes
import os
import sys
import threading

OWN, TASKBAR, OTHER = 'own', 'taskbar', 'other'


class UnknownDesktop:
    """Nobody can tell anything: every click counts, as before #343 (Wayland, tests)."""

    def at(self, x, y, target):
        """OWN, TASKBAR, OTHER or None: see the module."""
        return None

    def foreground(self):
        """The window in front, in the form of active_window_id(), or None."""
        return None

    def dragging(self):
        """Whether something may be on its way out of a window of ours, to be dropped elsewhere."""
        return True

    def unseen_input(self):
        """Whether there is a touch screen or a pen: a tap need not arrive as a mouse click, so the
        caret may have moved without anybody telling us."""
        return True


# -- Windows ---------------------------------------------------------------------------------------

# Top-level windows of the shell on which a click only picks or shows a window, or opens a menu. Not in the
# list, because their entries act: the Start menu, jump lists, the menus themselves.
SHELL_CLASSES = frozenset({
    'Shell_TrayWnd', 'Shell_SecondaryTrayWnd',      # the taskbar; the one of a further screen
    'TaskListThumbnailWnd',                         # its previews, Windows 10
    'MultitaskingViewFrame',                        # Alt+Tab and Win+Tab, Windows 10
    'XamlExplorerHostIslandWindow',                 # previews, Alt+Tab and Win+Tab, Windows 11
    'NotifyIconOverflowWindow',                     # the hidden tray icons, Windows 10
    'TopLevelWindowForOverflowXamlIsland',          # the same, Windows 11
})
GA_ROOT = 2
GWL_EXSTYLE = -20
WS_EX_TRANSPARENT = 0x20        # the mouse goes through it (the status label)
SM_DIGITIZER = 94
TOUCH_OR_PEN = 0x0F             # NID_INTEGRATED_TOUCH | EXTERNAL_TOUCH | INTEGRATED_PEN | EXTERNAL_PEN
PER_MONITOR_AWARE = 2


class _User32:
    """The few calls, each a plain Python value."""

    def __init__(self):
        from ctypes import wintypes as w

        class GuiThreadInfo(ctypes.Structure):
            _fields_ = [('cbSize', w.DWORD), ('flags', w.DWORD), ('hwndActive', w.HWND),
                        ('hwndFocus', w.HWND), ('hwndCapture', w.HWND), ('hwndMenuOwner', w.HWND),
                        ('hwndMoveSize', w.HWND), ('hwndCaret', w.HWND), ('rcCaret', w.RECT)]
        self._info, self._dword, self._point = GuiThreadInfo, w.DWORD, w.POINT
        # WindowFromPoint may ask a window of its own thread, so it lets go of the GIL (WinDLL). The
        # others only read; PyDLL keeps the GIL, because to get it back in a busy process takes longer
        # (up to 5 ms each) than the call. x64 has one calling convention, so PyDLL fits.
        asks, reads = ctypes.WinDLL('user32'), ctypes.PyDLL('user32')
        self._window_from_point = self._declare(asks.WindowFromPoint, w.HWND, w.POINT)
        self._ancestor = self._declare(reads.GetAncestor, w.HWND, w.HWND, w.UINT)
        self._thread_process = self._declare(
            reads.GetWindowThreadProcessId, w.DWORD, w.HWND, ctypes.POINTER(w.DWORD))
        self._class_name = self._declare(reads.GetClassNameW, ctypes.c_int, w.HWND, w.LPWSTR, ctypes.c_int)
        self._window_long = self._declare(
            reads.GetWindowLongPtrW, ctypes.c_ssize_t, w.HWND, ctypes.c_int)
        self._gui_thread_info = self._declare(
            reads.GetGUIThreadInfo, w.BOOL, w.DWORD, ctypes.POINTER(GuiThreadInfo))
        self._foreground = self._declare(reads.GetForegroundWindow, w.HWND)
        self._shell = self._declare(reads.GetShellWindow, w.HWND)
        self._metrics = self._declare(reads.GetSystemMetrics, ctypes.c_int, ctypes.c_int)
        self._context = self._declare(reads.GetThreadDpiAwarenessContext, ctypes.c_void_p)
        self._awareness = self._declare(
            reads.GetAwarenessFromDpiAwarenessContext, ctypes.c_int, ctypes.c_void_p)

    @staticmethod
    def _declare(function, result, *arguments):
        function.restype, function.argtypes = result, arguments
        return function

    def window_from_point(self, x, y):
        return self._window_from_point(self._point(x, y)) or 0

    def root_of(self, window):
        return self._ancestor(window, GA_ROOT) or 0

    def process_of(self, window):
        process = self._dword()
        self._thread_process(window, ctypes.byref(process))
        return process.value

    def class_of(self, window):
        name = ctypes.create_unicode_buffer(256)
        self._class_name(window, name, 256)
        return name.value

    def mouse_goes_through(self, window):
        return bool(self._window_long(window, GWL_EXSTYLE) & WS_EX_TRANSPARENT)

    def capture(self):
        """The window that has the mouse captured, in the thread in front; 0: none, or no answer."""
        info = self._info(cbSize=ctypes.sizeof(self._info))
        return (info.hwndCapture or 0) if self._gui_thread_info(0, ctypes.byref(info)) else 0

    def foreground(self):
        return self._foreground() or 0

    def shell_window(self):
        return self._shell() or 0

    def digitizer(self):
        return self._metrics(SM_DIGITIZER)

    def per_monitor_aware(self):
        """Whether the hook's coordinates and WindowFromPoint's are the same on every screen."""
        return self._awareness(self._context()) == PER_MONITOR_AWARE


class WindowsDesktop:
    def __init__(self, api=None, own_process=None):
        self._api = api or _User32()
        self._own = own_process or os.getpid()

    def at(self, x, y, target):
        api = self._api
        if not api.per_monitor_aware():
            return None
        window = api.window_from_point(x, y)
        root = api.root_of(window) if window else 0
        if not root:
            return None
        processes = {api.process_of(window), api.process_of(root)}
        # The target comes first: a dictation can go into a window of our own, and a click there moves its
        # caret. (The content of a Store app's window belongs to another process than its frame; the root
        # tells.)
        targets = api.process_of(int(target)) if target else 0
        if 0 in processes or targets in processes or target and root == int(target):
            return None
        if processes == {self._own}:
            return None if api.mouse_goes_through(root) else OWN
        if not targets:
            return None
        # any program can name its window like that, so it must also be the shell's
        if api.class_of(root) in SHELL_CLASSES and processes == {api.process_of(api.shell_window())}:
            return TASKBAR
        return OTHER

    def foreground(self):
        window = self._api.foreground()
        return str(window) if window else None

    def dragging(self):
        """While a text is being selected, or a window moved, the mouse is captured by a window of Qt's;
        a drag has it captured by a window of OLE's."""
        window = self._api.capture()
        return not (window and self._api.process_of(window) == self._own
                    and self._api.class_of(window).startswith('Qt'))

    def unseen_input(self):
        return bool(self._api.digitizer() & TOUCH_OR_PEN)


# -- X11 -------------------------------------------------------------------------------------------

DEEPEST = 32
DIRECT_TOUCH = 1


class X11Desktop:
    """Over a connection of its own, made at the first question. An error drops it, answers "cannot tell",
    and the next question tries again."""

    def __init__(self, open_display=None, own_process=None):
        self._open = open_display
        self._own = own_process or os.getpid()
        self._display = None
        self._lock = threading.Lock()       # the listener's thread and the look after an Alt+Tab

    def _ask(self, question, *arguments, cannot_tell=None):
        with self._lock:
            try:
                if self._display is None:
                    if self._open is None:
                        from Xlib.display import Display
                        self._open = Display
                    self._display = self._open()
                return question(self._display, *arguments)
            except Exception:       # the window has gone, an extension is missing, the server went away
                display, self._display = self._display, None
                try:
                    if display is not None:
                        display.close()
                except Exception:
                    pass
                return cannot_tell

    def at(self, x, y, target):
        return self._ask(self._at, x, y, target)

    def _at(self, display, x, y, target):
        root = display.screen().root
        chain, window = [], root
        while len(chain) < DEEPEST:
            # (the server skips windows the mouse goes through)
            child = window.translate_coords(root, x, y).child
            if not child:
                break
            window = child
            chain.append(window)
        if not chain:
            return None
        processes = {self._process_of(display, each.id) for each in chain}
        target = int(target) if target else 0
        targets = self._process_of(display, target) if target else None
        if targets in processes:
            return None
        if self._own in processes:
            return OWN
        if targets is None:
            return None
        kind, dock = (display.intern_atom(name)
                      for name in ('_NET_WM_WINDOW_TYPE', '_NET_WM_WINDOW_TYPE_DOCK'))
        for each in chain:
            types = each.get_full_property(kind, 0)
            if types is not None and dock in types.value:
                return TASKBAR
        # A title bar belongs to the window manager: what counts is the program inside the frame.
        inside = {self._process_of(display, each.id) for each in chain[0].query_tree().children}
        if targets in inside:
            return None
        if self._own in inside:
            return OWN
        return OTHER

    @staticmethod
    def _process_of(display, window):
        """The process the X server knows for the client that made `window` (not _NET_WM_PID, which is the
        program's own word). For a client on another computer a negative number, the same for all its
        windows."""
        from Xlib.ext import res
        for each in display.res_query_client_ids(
                [{'client': window, 'mask': res.LocalClientPIDMask}]).ids:
            if each.value:
                return int(each.value[0])
        return -(window & ~display.display.info.resource_id_mask)

    def foreground(self):
        return self._ask(self._foreground)

    @staticmethod
    def _foreground(display):
        found = display.screen().root.get_full_property(display.intern_atom('_NET_ACTIVE_WINDOW'), 0)
        return str(found.value[0]) if found is not None and found.value[0] else None

    def dragging(self):
        """Whoever drags owns the selection XdndSelection. Qt keeps it after the drop, so after the first
        drag this stays True: on the safe side."""
        return self._ask(self._dragging, cannot_tell=True)

    def _dragging(self, display):
        owner = display.get_selection_owner(display.intern_atom('XdndSelection'))
        return bool(owner) and self._process_of(display, owner.id) == self._own

    def unseen_input(self):
        return self._ask(self._unseen_input, cannot_tell=True)

    @staticmethod
    def _unseen_input(display):
        from Xlib.ext import xinput
        display.xinput_query_version()
        return any(each.type == xinput.TouchClass and each.mode == DIRECT_TOUCH
                   for device in display.xinput_query_device(xinput.AllDevices).devices
                   for each in device.classes)


def this_desktop():
    from whisperwriter.wayland.session import is_wayland
    if sys.platform == 'win32':
        try:
            return WindowsDesktop()
        except (AttributeError, OSError):       # a Windows too old for one of the calls
            return UnknownDesktop()
    return UnknownDesktop() if is_wayland() else X11Desktop()
