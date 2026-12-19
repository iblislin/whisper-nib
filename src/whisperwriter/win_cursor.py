# Copyright 2026 Iblis Lin <iblis@apache.org>
# SPDX-License-Identifier: Apache-2.0
"""
Windows: the main window sets its own cursor on WM_SETCURSOR (#120).

The symptom (Windows 11, after the first transcript has finished): the pointer comes into the
window across its left, right or bottom edge and keeps the resize shape (<-> or up-down) the
frame gave it, until it passes over a widget with a cursor of its own.

What is known, and what is not:

- Windows asks the window under the pointer for its cursor with WM_SETCURSOR on every move.
  For the client area (hit test HTCLIENT) DefWindowProc falls back to the window class's
  cursor, and Qt registers its window classes without one; Qt itself only answers
  WM_SETCURSOR while an override cursor is set. So the cursor in the client area is whatever
  Qt last passed to SetCursor, and Qt calls SetCursor when it sees the pointer enter the
  window or when the cursor of the widget under it changes. Coming in from the frame without
  Qt seeing an enter, over a widget with the default arrow, nobody resets the frame's resize
  cursor. Across the top edge the title bar (HTCAPTION) is DefWindowProc's, which sets the
  arrow, so that edge is fine, as the issue reports.
- What makes Qt miss the enter after the first transcript is NOT established: there is no
  Windows trace yet (docs/debug-cursor-trace.md). A mouse capture that is never released
  would also explain it, and this fix does not help then, because Windows sends no
  WM_SETCURSOR while a window holds the capture.

So this is a mitigation that does not depend on Qt's enter bookkeeping: for the client area
of the main window, answer WM_SETCURSOR the way Windows expects an application to, with the
shape of the widget under the pointer. Every other case is left to Qt and Windows exactly as
before: another hit-test value (the frame draws its own resize cursors), another window, an
override cursor (Qt answers WM_SETCURSOR itself then), a shape without a system cursor
(bitmap, blank, the drag shapes).

The decision is pure (cursor_id, effective_shape) so it is tested on Linux; only ClientCursor
calls user32, and that is passed in by the tests.
"""
import ctypes
import sys
from ctypes import wintypes

from PySide6.QtCore import QAbstractNativeEventFilter, Qt
from PySide6.QtGui import QCursor
from PySide6.QtWidgets import QApplication

WM_SETCURSOR = 0x0020
HTCLIENT = 1

# Qt shape -> the system cursor (IDC_*) Qt's Windows plugin uses for it. A shape missing here
# (BlankCursor, the split/hand/drag shapes, BitmapCursor) is one Qt builds itself: left to Qt.
IDC_FOR_SHAPE = {
    Qt.ArrowCursor: 32512,          # IDC_ARROW
    Qt.IBeamCursor: 32513,          # IDC_IBEAM
    Qt.WaitCursor: 32514,           # IDC_WAIT
    Qt.CrossCursor: 32515,          # IDC_CROSS
    Qt.UpArrowCursor: 32516,        # IDC_UPARROW
    Qt.SizeFDiagCursor: 32642,      # IDC_SIZENWSE
    Qt.SizeBDiagCursor: 32643,      # IDC_SIZENESW
    Qt.SizeHorCursor: 32644,        # IDC_SIZEWE
    Qt.SizeVerCursor: 32645,        # IDC_SIZENS
    Qt.SizeAllCursor: 32646,        # IDC_SIZEALL
    Qt.ForbiddenCursor: 32648,      # IDC_NO
    Qt.PointingHandCursor: 32649,   # IDC_HAND
    Qt.BusyCursor: 32650,           # IDC_APPSTARTING
    Qt.WhatsThisCursor: 32651,      # IDC_HELP
}


def cursor_id(message, hit_test, hwnd, window_hwnd, override_active, shape):
    """The IDC_* to set for this message, or None to leave it to Qt and Windows."""
    if message != WM_SETCURSOR or hit_test != HTCLIENT:
        return None
    if not window_hwnd or hwnd != window_hwnd:
        return None
    if override_active:
        return None
    return IDC_FOR_SHAPE.get(shape)


def effective_shape(widget):
    """The cursor shape Qt shows over `widget`: its own when it set one and is enabled,
    otherwise the nearest such ancestor's, otherwise the arrow."""
    current = widget
    while current is not None:
        if current.testAttribute(Qt.WA_SetCursor) and current.isEnabled():
            return current.cursor().shape()
        if current.isWindow():
            break
        current = current.parentWidget()
    return Qt.ArrowCursor


def _user32():
    """A private user32 handle with 64-bit-safe prototypes (the shared ctypes.windll.user32
    would truncate a HCURSOR to int, and setting prototypes on it would change them for
    every other caller)."""
    user32 = ctypes.WinDLL('user32')
    user32.LoadCursorW.restype = wintypes.HANDLE
    user32.LoadCursorW.argtypes = [wintypes.HINSTANCE, ctypes.c_void_p]
    user32.SetCursor.restype = wintypes.HANDLE
    user32.SetCursor.argtypes = [wintypes.HANDLE]
    return user32


class ClientCursor(QAbstractNativeEventFilter):
    """Answers WM_SETCURSOR for the client area of `window` (see the module docstring)."""

    def __init__(self, window, user32=None, widget_at=None):
        super().__init__()
        self.window = window
        self._user32 = user32
        self._widget_at = widget_at or (lambda: QApplication.widgetAt(QCursor.pos()))
        self._handles = {}

    def _api(self):
        if self._user32 is None:
            self._user32 = _user32()
        return self._user32

    def _window_hwnd(self):
        try:
            return int(self.window.internalWinId() or 0)
        except RuntimeError:            # the window's C++ object is gone
            return 0

    def decide(self, hwnd, lparam):
        """The IDC_* for a WM_SETCURSOR to `hwnd` with `lparam`, or None."""
        hit_test = lparam & 0xFFFF
        if hit_test != HTCLIENT:        # cheap exit before any widget lookup
            return None
        window_hwnd = self._window_hwnd()
        if not window_hwnd or hwnd != window_hwnd:
            return None
        widget = self._widget_at()
        if widget is None or widget.window() is not self.window:
            return None
        return cursor_id(WM_SETCURSOR, hit_test, hwnd, window_hwnd,
                         QApplication.overrideCursor() is not None, effective_shape(widget))

    def nativeEventFilter(self, event_type, message):
        # PySide6 reads the return value as (filtered, result); see win_hotkey.WinHotkey.
        if bytes(event_type) != b'windows_generic_MSG':
            return False, 0
        msg = wintypes.MSG.from_address(int(message))
        if msg.message != WM_SETCURSOR:
            return False, 0
        idc = self.decide(int(msg.hWnd or 0), int(msg.lParam))
        if idc is None:
            return False, 0
        api = self._api()
        handle = self._handles.get(idc)
        if handle is None:
            handle = self._handles[idc] = api.LoadCursorW(None, idc)
        api.SetCursor(handle)
        return True, 1                  # TRUE: the cursor is set, DefWindowProc stays out


def install(window, app=None, platform=None):
    """On Windows, install a ClientCursor for `window` and return it (the caller keeps it);
    elsewhere return None. Never raises: a cursor fix must not stop the program starting."""
    if (platform or sys.platform) != 'win32':
        return None
    try:
        app = app or QApplication.instance()
        cursor_filter = ClientCursor(window)
        app.installNativeEventFilter(cursor_filter)
        return cursor_filter
    except Exception as error:  # noqa: BLE001
        print(f'client cursor: not installed ({type(error).__name__})')
        return None
