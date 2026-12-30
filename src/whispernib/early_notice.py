# Copyright 2026 Iblis Lin <iblis@apache.org>
# SPDX-License-Identifier: Apache-2.0
"""
The sign of life of a second launch that waits for a starting copy (#138): one system
notification, "WhisperNib is starting ... the window opens by itself".

Design and the reasons for each choice: docs/single-instance-design.md §6.4.

Hard rules, all of them from #57 (.claude/rules/startup-fast-paths.md):
- no Qt, no PySide, no third-party package: this runs in the waiting second launch, before the
  program's imports, on the machine whose disk is slowest. Windows talks to the shell through
  ctypes, Linux runs `gdbus` or `notify-send` as a child process. Every import that costs
  anything (ctypes, subprocess) is inside the function that needs it, so a launch that never
  shows the notice imports neither;
- best effort: every failure is swallowed, and the claim loop goes on exactly as without it;
- never blocks the wait loop: the Windows calls are single, non-waiting shell calls; the Linux
  child is started detached and looked at on later ticks, and killed when it runs too long.

macOS is not supported: nothing is made there.
"""
import os
import sys

# How long the wait must have lasted before the notice appears. A copy that is ready within
# this time is woken at once and nothing was shown (the issue's "none when the first copy becomes
# ready almost at once"). 1.5 s: the claim loop ticks every 0.5 s while the holder is starting,
# so it shows between 1.5 and 2.0 s; the system's own latency (about 0.5 to 1 s for a Windows
# balloon) puts it in front of the user near 3 s after the click, which is where a click starts to
# look ignored. A warm start is woken in under a second and a cold one takes many.
NOTICE_DELAY_S = 1.5
# The Linux child that asks the notification daemon is killed when it runs longer than this.
LINUX_CHILD_LIMIT_S = 5.0
# How long the Linux notification may stay when nobody closes it (a crashed second launch).
LINUX_EXPIRE_MS = 15000

APP_NAME = 'WhisperNib'


def QT_TRANSLATE_NOOP(context, text):  # noqa: N802 -- the name lupdate looks for
    """Mark `text` for lupdate; the real catalogue is Qt's, which this module must not load."""
    return text


TITLE = QT_TRANSLATE_NOOP('early_notice', 'WhisperNib is starting')
TEXT = QT_TRANSLATE_NOOP(
    'early_notice', 'This can take a minute or more right after the computer has started. '
                    'The window opens by itself when it is ready.')
# The zh-TW texts, copied from translations/whispernib_zh_TW.ts: the Qt translator cannot be
# used here. tests/test_early_notice.py checks that the two agree, so the .ts stays the one source.
ZH_TW = {
    TITLE: 'WhisperNib 正在啟動',
    TEXT: '電腦剛開機時可能要一分多鐘，好了會自動打開視窗。',
}
LANGUAGES = ('zh_TW', 'en')
CONFIG_SCAN_LIMIT = 1 << 20


# ---------------------------------------------------------------------------------------------
# the user's language, without Qt's translator
# ---------------------------------------------------------------------------------------------

def saved_language(path=None):
    """`misc.ui_language` of the saved configuration when it names a language ('zh_TW' / 'en'),
    else None (unset, 'auto', no file, anything unreadable).

    A read-only scan of the YAML lines, never ConfigManager (which may upgrade and rewrite the
    file the running copy owns, main.report_not_responding) and never a YAML import (the file is
    one the program writes itself: a top-level `misc:` and an indented `ui_language:` below it)."""
    try:
        if path is None:
            from whispernib import app_paths
            path = app_paths.user_config_path()
        with open(path, encoding='utf-8') as f:
            lines = f.read(CONFIG_SCAN_LIMIT).splitlines()
    except (OSError, ValueError, ImportError):
        return None
    section = None
    for raw in lines:
        stripped = raw.strip()
        if not stripped or stripped.startswith('#'):
            continue
        if not raw[0].isspace():
            section = stripped.split(':', 1)[0].strip()
            continue
        if section == 'misc':
            key, _, value = stripped.partition(':')
            if key.strip() == 'ui_language':
                value = value.split('#', 1)[0].strip().strip('\'"')
                return value if value in LANGUAGES else None
    return None


MUI_LANGUAGE_NAME = 0x8


def _windows_ui_languages(kernel32=None):
    """The user's display languages, most preferred first (what Qt's uiLanguages() reads):
    GetUserPreferredUILanguages, called twice (size, then the multi-string)."""
    import ctypes
    k = kernel32 or ctypes.WinDLL('kernel32')
    count, size = ctypes.c_ulong(0), ctypes.c_ulong(0)
    if not k.GetUserPreferredUILanguages(MUI_LANGUAGE_NAME, ctypes.byref(count), None,
                                         ctypes.byref(size)) or not size.value:
        return []
    buffer = ctypes.create_unicode_buffer(size.value)
    if not k.GetUserPreferredUILanguages(MUI_LANGUAGE_NAME, ctypes.byref(count), buffer,
                                         ctypes.byref(size)):
        return []
    return [tag for tag in ctypes.wstring_at(buffer, size.value).split('\0') if tag]


def _posix_ui_languages(environ):
    """The first of LANGUAGE, LC_ALL, LC_MESSAGES, LANG that is set, as Qt reads them: the tag
    `zh_TW.UTF-8@x` becomes `zh_TW`."""
    for name in ('LANGUAGE', 'LC_ALL', 'LC_MESSAGES', 'LANG'):
        value = environ.get(name)
        if value:
            first = value.split(':')[0]
            for separator in '.@':          # the codeset and the modifier
                first = first.split(separator, 1)[0]
            return [first]
    return []


def system_ui_languages(platform=None, environ=None, kernel32=None):
    platform = sys.platform if platform is None else platform
    if platform == 'win32':
        return _windows_ui_languages(kernel32)
    return _posix_ui_languages(os.environ if environ is None else environ)


def choose_language(platform=None, environ=None, config_path=None, kernel32=None):
    """'zh_TW' or 'en', by the rule i18n.choose_language applies once Qt is up: the saved
    setting when it names a language, else the system's first display language (Traditional
    Chinese gives zh_TW, anything else English). Never raises."""
    try:
        saved = saved_language(config_path)
        if saved:
            return saved
        from whispernib.language_tags import is_traditional_chinese
        languages = system_ui_languages(platform, environ, kernel32)
        if languages and is_traditional_chinese(languages[0]):
            return 'zh_TW'
    except Exception:  # noqa: BLE001 -- best effort: English
        pass
    return 'en'


def texts(language):
    """(title, text) in `language`."""
    if language == 'zh_TW':
        return ZH_TW[TITLE], ZH_TW[TEXT]
    return TITLE, TEXT


# ---------------------------------------------------------------------------------------------
# Windows: Shell_NotifyIconW through ctypes
# ---------------------------------------------------------------------------------------------

HWND_MESSAGE = -3               # a message-only window: no taskbar button, no broadcast
NIM_ADD, NIM_MODIFY, NIM_DELETE = 0, 1, 2
NIF_ICON, NIF_TIP, NIF_INFO = 0x2, 0x4, 0x10
NIIF_USER, NIIF_NOSOUND, NIIF_LARGE_ICON, NIIF_RESPECT_QUIET_TIME = 0x4, 0x10, 0x20, 0x80
ICON_ID = 1

_nid_class = None


def notify_icon_data_class():
    """NOTIFYICONDATAW (Vista layout, with hBalloonIcon): 976 bytes on 64-bit Windows. Built on
    first use so that a launch that never shows the notice does not import ctypes."""
    global _nid_class
    if _nid_class is None:
        import ctypes
        from ctypes import c_uint32, c_void_p, c_wchar

        class GUID(ctypes.Structure):
            _fields_ = [('Data1', c_uint32), ('Data2', ctypes.c_uint16),
                        ('Data3', ctypes.c_uint16), ('Data4', ctypes.c_ubyte * 8)]

        class NOTIFYICONDATAW(ctypes.Structure):
            _fields_ = [
                ('cbSize', c_uint32), ('hWnd', c_void_p), ('uID', c_uint32),
                ('uFlags', c_uint32), ('uCallbackMessage', c_uint32), ('hIcon', c_void_p),
                ('szTip', c_wchar * 128), ('dwState', c_uint32), ('dwStateMask', c_uint32),
                ('szInfo', c_wchar * 256), ('uTimeout', c_uint32), ('szInfoTitle', c_wchar * 64),
                ('dwInfoFlags', c_uint32), ('guidItem', GUID), ('hBalloonIcon', c_void_p)]

        _nid_class = NOTIFYICONDATAW
    return _nid_class


def windows_icon_path():
    """The program's own icon: the exe's icon resource when frozen (WhisperNib.exe), else the
    logo .ico of the checkout."""
    from whispernib import app_paths
    if app_paths.is_frozen():
        return sys.executable
    return os.path.join(app_paths.bundle_dir(), 'assets', 'whispernib-logo.ico')


class WindowsBackend:
    """A tray icon with a balloon, from a hidden message-only window of this process.

    Windows 10 and 11 show a balloon as a toast. Added with NIM_ADD only when the notice is due,
    removed with NIM_DELETE in close() (also after an exception half way: each step is
    undone only if it was done, each in its own try). No sound, the logo as the balloon's icon,
    and NIIF_RESPECT_QUIET_TIME: under Focus Assist or Do Not Disturb the system shows
    nothing, which is fine."""

    def __init__(self, icon_path=None, user32=None, shell32=None):
        self.icon_path = icon_path
        self._user32, self._shell32 = user32, shell32
        self.hwnd = None
        self.added = False
        self.icons = []

    def _dlls(self):
        if self._user32 is None or self._shell32 is None:
            import ctypes
            from ctypes import c_int, c_uint, c_uint32, c_void_p, c_wchar_p
            user32 = ctypes.WinDLL('user32')
            user32.CreateWindowExW.restype = c_void_p
            user32.CreateWindowExW.argtypes = [
                c_uint32, c_wchar_p, c_wchar_p, c_uint32, c_int, c_int, c_int, c_int,
                c_void_p, c_void_p, c_void_p, c_void_p]
            user32.DestroyWindow.argtypes = [c_void_p]
            user32.DestroyIcon.argtypes = [c_void_p]
            shell32 = ctypes.WinDLL('shell32')
            shell32.Shell_NotifyIconW.restype = c_int
            shell32.Shell_NotifyIconW.argtypes = [c_uint32, c_void_p]
            shell32.ExtractIconExW.restype = c_uint
            shell32.ExtractIconExW.argtypes = [c_wchar_p, c_int, c_void_p, c_void_p, c_uint]
            self._user32, self._shell32 = user32, shell32
        return self._user32, self._shell32

    def show(self, title, text):
        import ctypes
        user32, shell32 = self._dlls()
        # "STATIC" is a system window class: nothing to register, nothing to pump.
        self.hwnd = user32.CreateWindowExW(0, 'STATIC', None, 0, 0, 0, 0, 0, HWND_MESSAGE,
                                           None, None, None)
        if not self.hwnd:
            return
        large, small = ctypes.c_void_p(), ctypes.c_void_p()
        shell32.ExtractIconExW(self.icon_path or windows_icon_path(), 0, ctypes.byref(large),
                               ctypes.byref(small), 1)
        self.icons = [h for h in (large.value, small.value) if h]
        nid = notify_icon_data_class()()
        nid.cbSize = ctypes.sizeof(nid)
        nid.hWnd = self.hwnd
        nid.uID = ICON_ID
        nid.uFlags = NIF_ICON | NIF_TIP
        nid.hIcon = small.value or large.value
        nid.szTip = APP_NAME
        if not shell32.Shell_NotifyIconW(NIM_ADD, ctypes.byref(nid)):
            return
        self.added = True
        nid.uFlags = NIF_INFO
        nid.szInfoTitle = title[:63]
        nid.szInfo = text[:255]
        nid.dwInfoFlags = NIIF_USER | NIIF_NOSOUND | NIIF_LARGE_ICON | NIIF_RESPECT_QUIET_TIME
        nid.hBalloonIcon = large.value or small.value
        shell32.Shell_NotifyIconW(NIM_MODIFY, ctypes.byref(nid))

    def poll(self, now):
        """Nothing to look at: the shell calls are single and do not wait."""

    def close(self):
        """Take the notification and its icon away. Safe to call twice and after any failure."""
        import ctypes
        user32, shell32 = self._dlls()
        if self.added:
            self.added = False
            try:
                nid = notify_icon_data_class()()
                nid.cbSize = ctypes.sizeof(nid)
                nid.hWnd = self.hwnd
                nid.uID = ICON_ID
                shell32.Shell_NotifyIconW(NIM_DELETE, ctypes.byref(nid))
            except Exception:  # noqa: BLE001
                pass
        hwnd, self.hwnd = self.hwnd, None
        if hwnd:
            try:
                user32.DestroyWindow(hwnd)
            except Exception:  # noqa: BLE001
                pass
        icons, self.icons = self.icons, []
        for icon in icons:
            try:
                user32.DestroyIcon(icon)
            except Exception:  # noqa: BLE001
                pass


# ---------------------------------------------------------------------------------------------
# Linux: org.freedesktop.Notifications through gdbus or notify-send
# ---------------------------------------------------------------------------------------------

NOTIFICATIONS = 'org.freedesktop.Notifications'
NOTIFICATIONS_PATH = '/org/freedesktop/Notifications'


def _parse_id(output):
    """The id in what gdbus prints, `(uint32 12,)`; None when it is not there. No `re`: the
    import alone costs more than everything else here."""
    marker = 'uint32 '
    start = output.find(marker)
    if start < 0:
        return None
    digits = ''
    for char in output[start + len(marker):]:
        if not char.isdigit():
            break
        digits += char
    return int(digits) if digits else None


def _gvariant_string(value):
    """A GVariant text-format string, so that no character of the text is read as syntax."""
    return "'" + value.replace('\\', '\\\\').replace("'", "\\'") + "'"


def linux_icon():
    """The logo file of the checkout or the bundle when it is there, else a theme icon name. In
    the AppImage (#33) that is a file on this launch's own mount: it exists for as long as this
    launch waits, which is as long as the notification is up, and the daemon, a program of the
    same user, can read it."""
    try:
        from whispernib import app_paths
        path = os.path.join(app_paths.bundle_dir(), 'assets', 'whispernib-logo.png')
        if os.path.isfile(path):
            return path
    except Exception:  # noqa: BLE001
        pass
    return 'whispernib'


def host_environment():
    """What gdbus or notify-send, programs of the host, are started with: None (this process's own
    environment) except in the AppImage (#33), whose loader variables would make them load the
    bundle's libraries. main.py cleans the environment only after the claim, so this takes a
    cleaned copy. `appimage` needs nothing but `os`."""
    if not (getattr(sys, 'frozen', False) and sys.platform == 'linux'):
        return None
    from whispernib import app_paths, appimage
    environ = dict(os.environ)
    appimage.clean_child_environment(app_paths.bundle_dir(), environ)
    return environ


class LinuxBackend:
    """`gdbus call ... Notify` when gdbus is there (it returns the notification's id, so that
    close() can ask the daemon to close it), else `notify-send` (no id: it expires by itself after
    `expire_ms`). The child is started detached and never waited on: later ticks look at it
    (poll), and one that has run for LINUX_CHILD_LIMIT_S is killed, so a hung notification daemon
    costs the wait loop nothing."""

    def __init__(self, tool, icon=None, popen=None):
        self.tool = tool                    # the path of gdbus or notify-send
        self.is_gdbus = os.path.basename(tool) == 'gdbus'
        self.icon = icon
        self._popen = popen
        self.child = None
        self.started = None
        self.notification_id = None
        self.expire_ms = LINUX_EXPIRE_MS

    @classmethod
    def detect(cls, environ=None, which=None, exists=os.path.exists, popen=None):
        """A backend, or None: no session bus to talk to, or neither tool installed."""
        environ = os.environ if environ is None else environ
        if which is None:
            import shutil
            which = shutil.which
        if not (environ.get('DBUS_SESSION_BUS_ADDRESS') or exists(f'/run/user/{os.getuid()}/bus')):
            return None
        tool = which('gdbus') or which('notify-send')
        return cls(tool, popen=popen) if tool else None

    def _spawn(self, command, wants_output):
        import subprocess
        popen = self._popen or subprocess.Popen
        return popen(command, stdin=subprocess.DEVNULL,
                     stdout=subprocess.PIPE if wants_output else subprocess.DEVNULL,
                     stderr=subprocess.DEVNULL, start_new_session=True, text=True,
                     env=host_environment())

    def show(self, title, text):
        icon = linux_icon() if self.icon is None else self.icon      # '': none
        if self.is_gdbus:
            command = [self.tool, 'call', '--session', '--timeout', '5',
                       '--dest', NOTIFICATIONS, '--object-path', NOTIFICATIONS_PATH,
                       '--method', NOTIFICATIONS + '.Notify', APP_NAME, '0',
                       _gvariant_string(icon), _gvariant_string(title), _gvariant_string(text),
                       '[]', '{}', str(self.expire_ms)]
        else:
            command = [self.tool, '-a', APP_NAME, '-i', icon, '-t', str(self.expire_ms),
                       title, text]
        self.child = self._spawn(command, wants_output=self.is_gdbus)
        self.started = None         # set by the first poll(): the clock is the caller's

    def poll(self, now):
        child = self.child
        if child is None:
            return
        if self.started is None:
            self.started = now
        if child.poll() is None:
            if now - self.started >= LINUX_CHILD_LIMIT_S:
                child.kill()
                self.child = None
            return
        self.child = None
        self._collect(child)

    def _collect(self, child):
        """The id gdbus printed, `(uint32 12,)`, of a child that has finished."""
        if self.is_gdbus and child.returncode == 0 and child.stdout is not None:
            self.notification_id = _parse_id(child.stdout.read() or '')

    def close(self):
        """Ask the daemon to close the notification when its id is known (a child that finished
        since the last tick is read first); kill a child still running."""
        child, self.child = self.child, None
        if child is not None:
            if child.poll() is None:
                child.kill()
            else:
                self._collect(child)
        nid, self.notification_id = self.notification_id, None
        if nid is not None:
            self._spawn([self.tool, 'call', '--session', '--timeout', '5',
                         '--dest', NOTIFICATIONS, '--object-path', NOTIFICATIONS_PATH,
                         '--method', NOTIFICATIONS + '.CloseNotification', str(nid)],
                        wants_output=False)


# ---------------------------------------------------------------------------------------------
# what claim() uses
# ---------------------------------------------------------------------------------------------

class StartingNotice:
    """Show the notice once, `delay_s` after `since`; close() takes it away. The clock is the
    caller's (claim's), so tests run on a fake one. Every method swallows every failure."""

    def __init__(self, backend, since, delay_s=NOTICE_DELAY_S, language=choose_language):
        self.backend = backend
        self.since = since
        self.delay_s = delay_s
        self.language = language
        self.shown = False
        self.closed = False

    def tick(self, now):
        if self.closed:
            return
        try:
            if not self.shown:
                if now - self.since < self.delay_s:
                    return
                self.shown = True       # once: a failed show is not retried
                self.backend.show(*texts(self.language()))
            else:
                self.backend.poll(now)
        except Exception:  # noqa: BLE001 -- best effort, silently
            pass

    def close(self):
        """Once and for good (the notice is never shown again after it): called when the holder
        says it is ready, and whichever way the claim ends."""
        if self.closed:
            return
        self.closed = True
        if self.shown:
            try:
                self.backend.close()
            except Exception:  # noqa: BLE001
                pass


def make_notice(now, platform=None, environ=None, delay_s=NOTICE_DELAY_S):
    """A StartingNotice for this platform, or None (macOS, no notification tool, no session
    bus). Never raises."""
    try:
        platform = sys.platform if platform is None else platform
        if platform == 'win32':
            backend = WindowsBackend()
        elif platform.startswith('linux'):
            backend = LinuxBackend.detect(environ)
        else:
            backend = None
        return None if backend is None else StartingNotice(backend, now, delay_s)
    except Exception:  # noqa: BLE001
        return None
