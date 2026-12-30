# Copyright 2026 Iblis Lin <iblis@apache.org>
# SPDX-License-Identifier: Apache-2.0
"""
Is a window of ours where the user is, and how does it come there (#564)? The one place for both.

Qt cannot say it: for Qt a window on a virtual desktop that is not shown is "visible", and after a request
for the keyboard that the window manager refused it is even the active one (measured, awesome and i3).
`this_system()` gives the object of the platform:

- `can_tell`: whether this system can be asked at all. If not (Wayland), the caller does what it did before
  there was this question.
- `look(window, front)`: HERE, AWAY (another virtual desktop, or minimised), or None: no answer this time.
  The caller takes that for AWAY: a window that comes once too often is harmless, one that is closed unseen
  is not. The monitor is not in it: see `monitor_of`.
- `foreground()`: the window in front, for who has no xdotool.
- `bring(window, front)`: ask for the window to come to the desktop that is shown. Gives a function that
  answers True (asked), False (cannot be asked) or None (not yet). `front` is the window in front.
- `place_of(window)`: (x, y, width, height) in pixels of the screen, or None.

**X11.** A window that the server calls not viewable is AWAY: awesome, i3 and openbox take the windows of a
hidden desktop off the screen. KWin leaves them viewable, so the numbers are compared too. The numbers alone
are not enough. awesome and i3 count the desktops of each monitor apart, and name as the current one that of
the window in front, or the first one when nothing is in front. So with two monitors a window can be in sight
under another number, and out of sight under the same one. A window of another number that is in sight is
called AWAY as well: to bring it does no harm, it only gets the number of the desktop that is shown.
What brings it is the request of the EWMH for another desktop (`_NET_WM_DESKTOP`). awesome, i3, openbox and
KWin follow it. To ask only for the keyboard is ignored by the first three, and KWin takes the user to the
window instead. (tools/wm-test/run.sh --summon)

**Windows.** `IVirtualDesktopManager`, the documented interface. It asks the shell, which can stand still, so a
thread of its own does it and the window waits LIMIT_S at most. The number of the desktop that is shown is
nowhere documented; it is that of the window in front.

**Wayland.** A program cannot ask.
"""
import ctypes
import queue
import sys
import threading

from whispernib.click_place import X11Desktop

HERE, AWAY = 'here', 'away'
EVERYWHERE = 0xFFFFFFFF     # _NET_WM_DESKTOP of a window that is on all desktops
FROM_A_PROGRAM = 1          # the source of a request, EWMH
LIMIT_S = 0.15              # how long the window waits for the Windows shell


def this_system(platform_name):
    """The object for `platform_name`, what QGuiApplication.platformName() says."""
    from whispernib.wayland.session import is_wayland
    if platform_name == 'windows' and sys.platform == 'win32':
        return WindowsDesktops()
    if platform_name == 'xcb' and not is_wayland():
        return X11Desktops()
    return UnknownDesktops()


def monitor_of(place, monitors):
    """Which of `monitors` a window at `place` is on (its index): the one that it covers most of. None when
    it is on none, or lies over several as a desktop's background does. All are (x, y, width, height)."""
    if place is None:
        return None
    x, y, width, height = place

    def shared(monitor):
        left, top, wide, high = monitor
        return (max(0, min(x + width, left + wide) - max(x, left))
                * max(0, min(y + height, top + high) - max(y, top)))
    covered = [n for n, (left, top, wide, high) in enumerate(monitors)
               if x <= left + wide // 2 < x + width and y <= top + high // 2 < y + height]
    if len(covered) > 1:
        return None
    best = max(range(len(monitors)), key=lambda n: shared(monitors[n]), default=None)
    return best if best is not None and shared(monitors[best]) else None


class UnknownDesktops:
    """Nobody can tell anything (Wayland, tests)."""
    can_tell = False

    def look(self, window, front):
        return None

    def foreground(self):
        return None

    def bring(self, window, front):
        return lambda: False

    def place_of(self, window):
        return None


# -- X11 -------------------------------------------------------------------------------------------

class X11Desktops(X11Desktop):
    """Over click_place's kind of connection: its own, and an error answers "cannot tell"."""
    can_tell = True

    def look(self, window, front):
        return self._ask(self._look, int(window), front)

    @classmethod
    def _look(cls, display, number, front):
        from Xlib import X
        window = display.create_resource_object('window', number)
        if window.get_attributes().map_state != X.IsViewable:
            return AWAY
        if front == str(number):
            return HERE
        its = cls._number(display, window, '_NET_WM_DESKTOP')
        shown = cls._number(display, display.screen().root, '_NET_CURRENT_DESKTOP')
        return HERE if None in (its, shown) or its in (shown, EVERYWHERE) else AWAY

    @staticmethod
    def _number(display, window, name):
        found = window.get_full_property(display.intern_atom(name), 0)
        return found.value[0] if found is not None and len(found.value) else None

    def bring(self, window, front):
        asked = self._ask(self._bring, int(window), cannot_tell=False)
        return lambda: asked

    @classmethod
    def _bring(cls, display, number):
        from Xlib import X
        from Xlib.protocol import event
        root = display.screen().root
        shown = cls._number(display, root, '_NET_CURRENT_DESKTOP')
        if shown is None:
            return False
        window = display.create_resource_object('window', number)
        if cls._number(display, window, '_NET_WM_DESKTOP') != EVERYWHERE:   # it stays on all of them
            root.send_event(event.ClientMessage(
                window=window, client_type=display.intern_atom('_NET_WM_DESKTOP'),
                data=(32, [shown, FROM_A_PROGRAM, 0, 0, 0])),
                event_mask=X.SubstructureRedirectMask | X.SubstructureNotifyMask)
            display.sync()      # before what Qt asks for next, over its own connection
        return True

    def place_of(self, window):
        return self._ask(self._place_of, window) if window else None

    @staticmethod
    def _place_of(display, window):
        window = display.create_resource_object('window', int(window, 0))
        size, corner = window.get_geometry(), display.screen().root.translate_coords(window, 0, 0)
        return corner.x, corner.y, size.width, size.height


# -- Windows ---------------------------------------------------------------------------------------

class WindowsDesktops:
    """`manager` and `user32` are the tests' stand-ins."""
    can_tell = True

    def __init__(self, manager=None, user32=None):
        self._make = manager or _DesktopManager
        self._user32 = user32 or _User32()
        self._manager = None        # the thread's own
        self._questions = None

    def foreground(self):
        return None         # input_simulation.active_window_id asks Windows itself

    def look(self, window, front):
        window = int(window)
        if self._user32.is_minimised(window):
            return AWAY
        on_it = self._later(lambda manager: manager.is_on_shown_desktop(window)).wait(LIMIT_S)
        return None if on_it is None else HERE if on_it else AWAY

    def bring(self, window, front):
        """Not waited for: the shell may have to ask our window, whose thread this is."""
        def move(manager):
            desktop = manager.desktop_of(int(front)) if front else None
            if desktop is None:         # nothing in front, or only the desktop itself
                return False
            manager.move(int(window), desktop)
            return True
        answer = self._later(move)
        return lambda: False if answer.failed else answer.value

    def place_of(self, window):
        return self._user32.place_of(int(window)) if window else None

    def close(self):
        """End the thread (tests; in the program it lives as long as the program)."""
        if self._questions is not None:
            self._questions.put(None)
            self._thread.join()

    def _later(self, question):
        if self._questions is None:
            self._questions = queue.SimpleQueue()
            self._thread = threading.Thread(target=self._work, args=(self._questions,), daemon=True,
                                            name='virtual desktops')
            self._thread.start()
        answer = _Answer()
        self._questions.put((question, answer))
        return answer

    def _work(self, questions):
        while (asked := questions.get()) is not None:
            question, answer = asked
            try:
                if self._manager is None:
                    self._manager = self._make()
                answer.give(question(self._manager))
            except Exception:       # an old Windows, a window that has gone, a shell that was started again
                self._manager = None
                answer.give(None, failed=True)


class _Answer:
    def __init__(self):
        self._there = threading.Event()
        self.value, self.failed = None, False

    def give(self, value, failed=False):
        self.value, self.failed = value, failed
        self._there.set()

    def wait(self, seconds):
        self._there.wait(seconds)
        return self.value


class _User32:
    """Calls that only read what the kernel knows."""

    def __init__(self):
        from ctypes import wintypes as w
        self._rect = w.RECT
        user32 = ctypes.WinDLL('user32')
        self._minimised, self._window_rect = user32.IsIconic, user32.GetWindowRect
        self._minimised.argtypes, self._minimised.restype = [w.HWND], w.BOOL
        self._window_rect.argtypes, self._window_rect.restype = [w.HWND, ctypes.POINTER(w.RECT)], w.BOOL

    def is_minimised(self, window):
        return bool(self._minimised(window))

    def place_of(self, window):
        rect = self._rect()
        if not self._window_rect(window, ctypes.byref(rect)):
            return None
        return rect.left, rect.top, rect.right - rect.left, rect.bottom - rect.top


class Guid(ctypes.Structure):
    _fields_ = [('a', ctypes.c_uint32), ('b', ctypes.c_uint16), ('c', ctypes.c_uint16), ('d', ctypes.c_ubyte * 8)]

    @classmethod
    def of(cls, text):
        import uuid
        return cls.from_buffer_copy(uuid.UUID(text).bytes_le)


class _DesktopManager:
    """IVirtualDesktopManager (shobjidl_core.h), for the thread that makes it. A call that fails raises OSError."""

    CLASS = 'aa509086-5ca9-4c25-8f95-589d3c07b48a'
    INTERFACE = 'a5cd92ff-29be-454c-8d04-d82879fb3f1b'
    # Their places in the interface, after the three of IUnknown.
    IS_ON_SHOWN, DESKTOP_OF, MOVE = 3, 4, 5
    ALL_CONTEXTS = 23           # CLSCTX_ALL
    MULTITHREADED = 0           # the thread has no message loop

    def __init__(self):
        from ctypes import wintypes as w
        ole32 = ctypes.OleDLL('ole32')
        ole32.CoInitializeEx(None, self.MULTITHREADED)      # (again in the same thread: "already", no error)
        self._object = ctypes.c_void_p()
        ole32.CoCreateInstance(ctypes.byref(Guid.of(self.CLASS)), None, self.ALL_CONTEXTS,
                               ctypes.byref(Guid.of(self.INTERFACE)), ctypes.byref(self._object))

        def method(place, name, *arguments):
            return ctypes.WINFUNCTYPE(ctypes.HRESULT, *arguments)(place, name)
        self._bool = w.BOOL
        self._is_on_shown = method(self.IS_ON_SHOWN, 'IsWindowOnCurrentVirtualDesktop',
                                   w.HWND, ctypes.POINTER(w.BOOL))
        self._desktop_of = method(self.DESKTOP_OF, 'GetWindowDesktopId', w.HWND, ctypes.POINTER(Guid))
        self._move = method(self.MOVE, 'MoveWindowToDesktop', w.HWND, ctypes.POINTER(Guid))

    def is_on_shown_desktop(self, window):
        found = self._bool()
        self._is_on_shown(self._object, window, ctypes.byref(found))
        return bool(found.value)

    def desktop_of(self, window):
        """None for a window that belongs to no desktop, as the taskbar."""
        found = Guid()
        self._desktop_of(self._object, window, ctypes.byref(found))
        return found if any(bytes(found)) else None

    def move(self, window, desktop):
        self._move(self._object, window, ctypes.byref(desktop))
