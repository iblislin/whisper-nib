# Copyright 2026 Iblis Lin <iblis@apache.org>
# SPDX-License-Identifier: Apache-2.0
"""
An opt-in trace of the mouse cursor, for the stuck resize cursor of #120 (docs/debug-cursor-trace.md).

On Windows 11 a resize cursor (left-right or up-down arrows) stays inside the window after the
first transcript completes, when the pointer enters across the left, right or bottom edge. What
Qt believes (the widget under the mouse, its cursor) and what Windows shows (the HCURSOR, the
HWND under the pointer) are the two things to compare, so this module writes both, side by side,
to `cursor-trace.log` in the log folder.

It is a debugging aid for someone with no debugger, so it is:

- OFF until the user turns it on: the switch on the 診斷 page, or `--trace-cursor` on the
  command line (a shortcut can carry it). Until then no timer runs, no event filter is installed
  and no file is created;
- self-limiting: it switches itself off after `AUTO_OFF_MS` (10 minutes), removes its event
  filter when it stops, and the file rotates at `LOG_MAX_BYTES` with `LOG_BACKUPS` old file, so
  it never holds more than about 2 MB;
- free of personal content. It writes class names, object names, cursor shapes, window flags and
  numbers; never a widget's text, a tooltip, a transcript, a file path or a media name. The one
  title it may write is the title of a window of THIS process (win32 `GetWindowTextW`); every
  window of another process is written as `other-process`, class and title alike.

While on, it samples every `SAMPLE_MS` and on every Enter / Leave / CursorChange / HoverEnter
event that reaches the application (an application-wide event filter), and writes a line only
when something changed:

    HH:MM:SS.mmm S pos=x,y | under=<widget chain> | cur=<shape> set=<0|1> | override=<shape|-> |
                  win=<class#name flags vis=<0|1>> | tops=<class#name WxH flags; ...> | native: ...
    HH:MM:SS.mmm P x,y                    only the (rounded) pointer position moved
    HH:MM:SS.mmm E Enter QPushButton#x    one Qt event of the watched kinds

The `native:` part exists on Windows only (a fake layer in the tests): the cursor Windows shows
(`GetCursorInfo`, named by comparing with `LoadCursorW(None, IDC_*)`), the HWND under the pointer
(`WindowFromPoint`: class, title, whether it is ours), the capture (`GetCapture`) and the child
HWNDs of the main window (`EnumChildWindows`), which make a stray native child, a capture or an
override visible, and any mismatch between Qt's belief and the screen.

Only ctypes from the standard library is used, and only on Windows.
"""
import logging
import logging.handlers
import os
import platform
import sys
import time

from PySide6.QtCore import QEvent, QObject, Qt, QTimer, Signal
from PySide6.QtGui import QCursor
from PySide6.QtWidgets import QApplication

from whisperwriter import app_paths
from whisperwriter.ui.widgets.widget_lists import top_level_widgets

FLAG = '--trace-cursor'
LOG_FILE = 'cursor-trace.log'
LOG_MAX_BYTES = 1_000_000       # one file; with LOG_BACKUPS old file the folder holds <= ~2 MB
LOG_BACKUPS = 1
SAMPLE_MS = 100
AUTO_OFF_MS = 10 * 60 * 1000
POSITION_STEP = 4               # the pointer position is rounded to this many pixels
CHAIN_LIMIT = 12                # ancestors written for the widget under the mouse
TITLE_LIMIT = 80
OTHER_PROCESS = 'other-process'

# The Qt events that make a sample at once, and are written as `E` lines.
WATCHED = frozenset({QEvent.Enter, QEvent.Leave, QEvent.CursorChange, QEvent.HoverEnter})

_WINDOW_TYPES = {0: 'Widget', 1: 'Window', 2: 'Dialog', 3: 'Sheet', 4: 'Drawer', 5: 'Popup',
                 6: 'Tool', 7: 'ToolTip', 8: 'SplashScreen', 9: 'Desktop', 0xb: 'SubWindow',
                 0xc: 'ForeignWindow', 0xd: 'CoverWindow'}
# the window hints worth seeing, with the short name written for each (the Qt::WindowType member)
_HINTS = (('FramelessWindowHint', 'Frameless'), ('WindowStaysOnTopHint', 'OnTop'),
          ('WindowStaysOnBottomHint', 'OnBottom'), ('WindowTransparentForInput', 'NoInput'),
          ('WindowDoesNotAcceptFocus', 'NoFocus'), ('NoDropShadowWindowHint', 'NoShadow'),
          ('CustomizeWindowHint', 'Customize'), ('MSWindowsFixedSizeDialogHint', 'FixedDialog'),
          ('X11BypassWindowManagerHint', 'X11Bypass'), ('BypassWindowManagerHint', 'BypassWM'),
          ('WindowTitleHint', 'Title'), ('WindowSystemMenuHint', 'SysMenu'),
          ('WindowMinMaxButtonsHint', 'MinMax'), ('WindowCloseButtonHint', 'Close'))


def requested(argv=None):
    """Whether the command line asks for the trace (`--trace-cursor`)."""
    return FLAG in list(sys.argv[1:] if argv is None else argv)


# -- the Windows side ------------------------------------------------------------------------------

# The standard cursors compared with, by the `IDC_*` resource id of LoadCursorW.
STANDARD_CURSORS = (
    ('ARROW', 32512), ('IBEAM', 32513), ('WAIT', 32514), ('CROSS', 32515), ('UPARROW', 32516),
    ('SIZENWSE', 32642), ('SIZENESW', 32643), ('SIZEWE', 32644), ('SIZENS', 32645),
    ('SIZEALL', 32646), ('NO', 32648), ('HAND', 32649), ('APPSTARTING', 32650),
)
CURSOR_SHOWING = 0x1


class CtypesApi:
    """The raw Win32 calls, nothing else: one method per call, plain Python values in and out.
    The tests give `Win32Probe` a fake of this class; on Windows the real one is built with
    `CtypesApi()`. `dll` is only for a test: an object with `user32` and `kernel32` attributes."""

    def __init__(self, dll=None):
        import ctypes
        from ctypes import wintypes
        self._ctypes = ctypes
        self._wintypes = wintypes
        if dll is None:
            self._user32 = ctypes.WinDLL('user32', use_last_error=True)
            self._kernel32 = ctypes.WinDLL('kernel32', use_last_error=True)
        else:
            self._user32, self._kernel32 = dll.user32, dll.kernel32

        class CURSORINFO(ctypes.Structure):
            _fields_ = [('cbSize', wintypes.DWORD), ('flags', wintypes.DWORD),
                        ('hCursor', wintypes.HANDLE), ('ptScreenPos', wintypes.POINT)]
        self._cursor_info = CURSORINFO
        # WINFUNCTYPE exists on Windows only; the tests build the layer on Linux with a fake DLL
        function_type = getattr(ctypes, 'WINFUNCTYPE', ctypes.CFUNCTYPE)
        self._enum_proc = function_type(wintypes.BOOL, wintypes.HWND, wintypes.LPARAM)
        user32 = self._user32
        user32.GetCursorInfo.argtypes = [ctypes.POINTER(CURSORINFO)]
        user32.GetCursorInfo.restype = wintypes.BOOL
        user32.LoadCursorW.argtypes = [wintypes.HINSTANCE, ctypes.c_void_p]
        user32.LoadCursorW.restype = wintypes.HANDLE
        user32.WindowFromPoint.argtypes = [wintypes.POINT]
        user32.WindowFromPoint.restype = wintypes.HWND
        user32.GetClassNameW.argtypes = [wintypes.HWND, wintypes.LPWSTR, ctypes.c_int]
        user32.GetClassNameW.restype = ctypes.c_int
        user32.GetWindowTextW.argtypes = [wintypes.HWND, wintypes.LPWSTR, ctypes.c_int]
        user32.GetWindowTextW.restype = ctypes.c_int
        user32.GetWindowThreadProcessId.argtypes = [wintypes.HWND, ctypes.POINTER(wintypes.DWORD)]
        user32.GetWindowThreadProcessId.restype = wintypes.DWORD
        user32.GetCapture.argtypes = []
        user32.GetCapture.restype = wintypes.HWND
        user32.EnumChildWindows.argtypes = [wintypes.HWND, self._enum_proc, wintypes.LPARAM]
        user32.EnumChildWindows.restype = wintypes.BOOL
        self._kernel32.GetCurrentProcessId.argtypes = []
        self._kernel32.GetCurrentProcessId.restype = wintypes.DWORD

    def get_cursor_info(self):
        """(showing, hcursor, (x, y)) of the pointer in physical pixels, or None on failure."""
        info = self._cursor_info()
        info.cbSize = self._ctypes.sizeof(self._cursor_info)
        if not self._user32.GetCursorInfo(self._ctypes.byref(info)):
            return None
        return (bool(info.flags & CURSOR_SHOWING), int(info.hCursor or 0),
                (int(info.ptScreenPos.x), int(info.ptScreenPos.y)))

    def load_standard_cursor(self, resource_id):
        """The shared HCURSOR of `IDC_*` `resource_id` (MAKEINTRESOURCE), as an int."""
        return int(self._user32.LoadCursorW(None, self._ctypes.c_void_p(resource_id)) or 0)

    def window_from_point(self, x, y):
        return int(self._user32.WindowFromPoint(self._wintypes.POINT(x, y)) or 0)

    def class_name(self, hwnd):
        buffer = self._ctypes.create_unicode_buffer(256)
        self._user32.GetClassNameW(hwnd, buffer, len(buffer))
        return buffer.value

    def window_text(self, hwnd):
        buffer = self._ctypes.create_unicode_buffer(256)
        self._user32.GetWindowTextW(hwnd, buffer, len(buffer))
        return buffer.value

    def window_pid(self, hwnd):
        pid = self._wintypes.DWORD(0)
        self._user32.GetWindowThreadProcessId(hwnd, self._ctypes.byref(pid))
        return int(pid.value)

    def current_pid(self):
        return int(self._kernel32.GetCurrentProcessId())

    def get_capture(self):
        return int(self._user32.GetCapture() or 0)

    def child_windows(self, hwnd):
        """Every descendant HWND of `hwnd` (EnumChildWindows walks the whole tree), as ints."""
        found = []

        def collect(child, _lparam):
            found.append(int(child or 0))
            return True
        callback = self._enum_proc(collect)          # held in a local for the call's duration
        self._user32.EnumChildWindows(hwnd, callback, 0)
        return found


class Win32Probe:
    """What Windows shows, as plain text, from a `CtypesApi` (or a fake of it). The redaction of
    other processes' windows is done here, before anything leaves the probe."""

    def __init__(self, api):
        self.api = api
        self._names = {}
        for name, resource in STANDARD_CURSORS:
            handle = api.load_standard_cursor(resource)
            if handle:
                self._names[handle] = name

    def cursor_name(self, hcursor, showing=True):
        if not showing:
            return 'hidden'
        if not hcursor:
            return 'none'
        return self._names.get(hcursor) or f'other(0x{hcursor:x})'

    def _window(self, hwnd):
        """`hwnd 0x.. ours cls=.. title='..'`, or `hwnd 0x.. other-process`, or `none`."""
        if not hwnd:
            return 'none'
        if self.api.window_pid(hwnd) != self.api.current_pid():
            return f'hwnd 0x{hwnd:x} {OTHER_PROCESS}'
        title = ' '.join(self.api.window_text(hwnd).split())[:TITLE_LIMIT]
        return f"hwnd 0x{hwnd:x} ours cls={self.api.class_name(hwnd)} title='{title}'"

    def read(self, main_hwnd=0):
        """The text of one reading: the cursor Windows shows, the window under the pointer, the
        capture and the child windows of `main_hwnd` (their classes counted)."""
        info = self.api.get_cursor_info()
        if info is None:
            return 'cursor=unreadable'
        showing, hcursor, (x, y) = info
        parts = [f'cursor={self.cursor_name(hcursor, showing)}',
                 f'under=({self._window(self.api.window_from_point(x, y))})',
                 f'capture=({self._window(self.api.get_capture())})']
        if main_hwnd:
            classes = {}
            for child in self.api.child_windows(main_hwnd):
                name = self.api.class_name(child) if self.api.window_pid(child) == \
                    self.api.current_pid() else OTHER_PROCESS
                classes[name] = classes.get(name, 0) + 1
            listing = ' '.join(f'{name}*{count}' for name, count in sorted(classes.items()))
            parts.append(f'children={sum(classes.values())} [{listing}]')
        else:
            parts.append('children=n/a')
        return ' '.join(parts)


# -- what Qt believes ------------------------------------------------------------------------------

def describe(obj):
    """`Class#objectName` of a QObject: the names the program gave, never a text."""
    if obj is None:
        return '-'
    name = obj.objectName() if hasattr(obj, 'objectName') else ''
    return f'{type(obj).__name__}#{name}' if name else type(obj).__name__


def chain(widget):
    """The widget and its parents up to its window, innermost first, `<` between them."""
    parts = []
    while widget is not None and len(parts) < CHAIN_LIMIT:
        parts.append(describe(widget))
        widget = widget.parentWidget()
    return ' < '.join(parts) if parts else '-'


def flags_text(flags):
    """`Window|Frameless|Title` and the number, from a window's windowFlags()."""
    value = getattr(flags, 'value', None)
    if value is None:
        value = int(flags)
    names = [_WINDOW_TYPES.get(value & 0xff, f'type{value & 0xff}')]
    for member, short in _HINTS:
        if value & getattr(Qt.WindowType, member).value:
            names.append(short)
    return f"{'|'.join(names)}(0x{value:x})"


def shape_name(cursor):
    return '-' if cursor is None else cursor.shape().name


def _safe(read):
    """`read()`, or `!ExceptionType` when it fails: one field going wrong never ends the trace,
    and an exception's message (which could carry anything) is never written."""
    try:
        return read()
    except Exception as error:  # noqa: BLE001
        return f'!{type(error).__name__}'


class TraceLog:
    """cursor-trace.log: a RotatingFileHandler used directly (no logging.Logger), created on the
    first line. A folder that cannot be made disables it; the application goes on."""

    def __init__(self, folder, max_bytes=LOG_MAX_BYTES, backups=LOG_BACKUPS):
        self.path = os.path.join(folder, LOG_FILE)
        self.error = None
        self._handler = None
        try:
            os.makedirs(folder, exist_ok=True)
            handler = logging.handlers.RotatingFileHandler(
                self.path, maxBytes=max_bytes, backupCount=backups, encoding='utf-8', delay=True)
        except OSError as error:
            self.error = error
            return
        handler.setFormatter(logging.Formatter('%(message)s'))
        self._handler = handler

    def write(self, line):
        if self._handler is not None:
            self._handler.handle(logging.LogRecord(
                'cursor-trace', logging.INFO, __file__, 0, line, None, None))

    def close(self):
        handler, self._handler = self._handler, None
        if handler is not None:
            handler.close()


_AUTO = object()


class CursorTracer(QObject):
    """The trace. `start()` / `stop()`; `activeChanged(bool)` follows them, so the switch on the
    診斷 page shows a trace the command line began, and the 10-minute auto-off.

    folder: the log folder (default: `app_paths.log_dir()` at start); win: a Win32Probe (default:
    a real one on Windows, none elsewhere; None for none); clock: time.time; timeout_ms,
    sample_ms, max_bytes, backups: the limits, given short by the tests."""

    activeChanged = Signal(bool)

    def __init__(self, folder=None, win=_AUTO, clock=time.time, timeout_ms=AUTO_OFF_MS,
                 sample_ms=SAMPLE_MS, max_bytes=LOG_MAX_BYTES, backups=LOG_BACKUPS, parent=None):
        super().__init__(parent)
        self._folder = folder
        self._win_choice = win
        self._clock = clock
        self.timeout_ms = timeout_ms
        self.sample_ms = sample_ms
        self._max_bytes = max_bytes
        self._backups = backups
        self.active = False
        self.path = None
        self.error = None            # why no file could be made, when it could not
        self._log = None
        self._win = None
        # made once and only started and stopped: nothing runs until start(), and a timer that
        # is deleted from inside its own timeout (the auto-off) crashed PySide
        self._sample_timer = QTimer(self)
        self._sample_timer.timeout.connect(self.sample)
        self._off_timer = QTimer(self)
        self._off_timer.setSingleShot(True)
        self._off_timer.timeout.connect(self._auto_off)
        self._busy = False
        self._last_state = None
        self._last_pos = None

    # -- life ------------------------------------------------------------------------------------
    def start(self):
        """Begin: open the file, install the event filter, start the sample and auto-off timers,
        write the header and the first state. A second call while on does nothing."""
        if self.active:
            return
        folder = self._folder if self._folder is not None else app_paths.log_dir()
        self._log = TraceLog(folder, self._max_bytes, self._backups)
        self.path, self.error = self._log.path, self._log.error
        self._win = self._make_win()
        self._last_state = self._last_pos = None
        self.active = True
        app = QApplication.instance()
        if app is not None:
            app.installEventFilter(self)
        self._sample_timer.setInterval(self.sample_ms)
        self._sample_timer.start()
        self._off_timer.setInterval(self.timeout_ms)
        self._off_timer.start()
        self._write_header(app)
        self.sample()
        self.activeChanged.emit(True)

    def stop(self, reason='stopped'):
        """End: remove the event filter, stop both timers, write the last line, close the file."""
        if not self.active:
            return
        self.active = False
        app = QApplication.instance()
        if app is not None:
            app.removeEventFilter(self)
        self._sample_timer.stop()
        self._off_timer.stop()
        self._line(f'# stopped: {reason}')
        self._log.close()
        self.activeChanged.emit(False)

    def _auto_off(self):
        self.stop('auto-off')

    def _make_win(self):
        if self._win_choice is not _AUTO:
            return self._win_choice
        if sys.platform != 'win32':
            return None
        try:
            return Win32Probe(CtypesApi())
        except Exception as error:  # noqa: BLE001
            self._line(f'# the Windows probe could not start: {type(error).__name__}')
            return None

    # -- writing ---------------------------------------------------------------------------------
    def _stamp(self):
        now = self._clock()
        return time.strftime('%H:%M:%S', time.localtime(now)) + f'.{int(now * 1000) % 1000:03d}'

    def _line(self, text):
        if self._log is not None:
            self._log.write(text)

    def _write_header(self, app):
        screens = ','.join(f'{screen.devicePixelRatio():g}' for screen in app.screens()) \
            if app is not None else '-'
        from PySide6 import __version__ as pyside_version
        self._line(
            f'# cursor trace {time.strftime("%Y-%m-%d %H:%M:%S", time.localtime(self._clock()))} | '
            f'{platform.platform()} | PySide6 {pyside_version} | '
            f'qt-platform={app.platformName() if app is not None else "-"} | '
            f'screen-scales={screens} | sample={self.sample_ms}ms auto-off={self.timeout_ms // 1000}s | '
            f'native={"yes" if self._win is not None else "no"}')

    # -- the event filter ------------------------------------------------------------------------
    def eventFilter(self, obj, event):
        """Never consumes an event. A watched one is written, and the state is sampled at once."""
        try:
            if self.active and not self._busy and event.type() in WATCHED:
                self._busy = True
                try:
                    self._line(f'{self._stamp()} E {event.type().name} {describe(obj)}')
                    self.sample()
                finally:
                    self._busy = False
        except Exception as error:  # noqa: BLE001
            self._line(f'# event filter: {type(error).__name__}')
        return False

    # -- sampling --------------------------------------------------------------------------------
    def _main_hwnd(self):
        """The HWND of the main window (AppWindow) when it is shown; 0 otherwise. The QWindow's
        id, never `winId()` of a widget, which would create a native window."""
        for widget in top_level_widgets():
            if type(widget).__name__ == 'AppWindow' and widget.isVisible():
                handle = widget.windowHandle()
                return int(handle.winId()) if handle is not None else 0
        return 0

    def _read_qt(self, position):
        under = QApplication.widgetAt(position)
        window = under.window() if under is not None else None
        tops = sorted(
            f'{describe(w)} {w.width()}x{w.height()} {flags_text(w.windowFlags())}'
            for w in top_level_widgets() if w.isVisible())
        return {
            'under': _safe(lambda: chain(under)),
            'cur': _safe(lambda: f'{under.cursor().shape().name} '
                                 f'set={int(under.testAttribute(Qt.WA_SetCursor))}'
                         if under is not None else '-'),
            'override': _safe(lambda: shape_name(QApplication.overrideCursor())),
            'win': _safe(lambda: f'{describe(window)} {flags_text(window.windowFlags())} '
                                 f'vis={int(window.isVisible())}' if window is not None else '-'),
            'tops': _safe(lambda: '; '.join(tops) if tops else '-'),
        }

    def sample(self):
        """Read the state now; write a full line when anything but the position changed, a short
        one when only the rounded position did, nothing when neither."""
        if not self.active:
            return
        point = QCursor.pos()
        step = POSITION_STEP
        position = (round(point.x() / step) * step, round(point.y() / step) * step)
        fields = _safe(lambda: self._read_qt(point))
        if isinstance(fields, str):
            fields = {'error': fields}
        if self._win is not None:
            hwnd = _safe(self._main_hwnd)
            fields['native'] = _safe(lambda: self._win.read(hwnd if isinstance(hwnd, int) else 0))
        state = tuple(fields.items())
        if state != self._last_state:
            text = ' | '.join(f'{key}={value}' for key, value in fields.items())
            self._line(f'{self._stamp()} S pos={position[0]},{position[1]} | {text}')
        elif position != self._last_pos:
            self._line(f'{self._stamp()} P {position[0]},{position[1]}')
        self._last_state, self._last_pos = state, position


_default = None


def default():
    """The process's one tracer: the command line, the 診斷 page's switch and the application's
    exit all talk to it."""
    global _default
    if _default is None:
        _default = CursorTracer()
    return _default
