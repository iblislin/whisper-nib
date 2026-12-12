# Copyright 2026 Iblis Lin <iblis@apache.org>
# SPDX-License-Identifier: Apache-2.0
"""
What the process looks like when a font will not load (0.3.0-rc.5 follow-up).

The program that msiexec starts again after an in-app update could not load the bundled font's
woff2 files (`Qt could not load font ...`) although the files were whole and readable (Qt on
Windows cannot decode WOFF2 at all; fomantic-qt 0.3.1 ships TrueType instead), and a normal start
of the same exe is the control. This module writes down, as lines of text, the things that can
differ between the two: the Qt platform and font database, the environment (names always, values
only for an allow-list of non-secret variables), the Windows session, integrity level and user,
and whether Qt takes the bundled faces from their path, from memory, and a system TrueType file
as a control. `collect()` never raises; every probe that fails says so in its own line.

Used by `ui/theme.latin_family` (logged when the font does not load) and by `--font-diag <file>`
(main.py, CI only: the same lines from a normal start, for comparison).
"""
import getpass
import os
import sys

# Values printed as they are; every other variable is listed by name only.
_VALUE_PREFIXES = ('QT_', '_PYI', 'PYINSTALLER')
_VALUE_NAMES = ('TEMP', 'TMP', 'USERPROFILE', 'APPDATA', 'LOCALAPPDATA', 'SYSTEMROOT', 'WINDIR',
                'SESSIONNAME', 'USERNAME', 'USERDOMAIN', 'PROCESSOR_ARCHITECTURE', 'OS',
                'COMPUTERNAME', 'HOMEDRIVE', 'HOMEPATH')
_CONTROL_FONTS = (
    os.path.join(os.environ.get('SystemRoot', r'C:\Windows'), 'Fonts', 'arial.ttf'),
    os.path.join(os.environ.get('SystemRoot', r'C:\Windows'), 'Fonts', 'segoeui.ttf'),
    '/usr/share/fonts/TTF/DejaVuSans.ttf',
    '/usr/share/fonts/dejavu/DejaVuSans.ttf',
    '/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf',
)


def _environment():
    lines = []
    shown = []
    for name in sorted(os.environ):
        upper = name.upper()
        if upper.startswith(_VALUE_PREFIXES) or upper in _VALUE_NAMES:
            shown.append(f'{name}={os.environ[name]}')
    lines.append('env values: ' + ('; '.join(shown) or '(none)'))
    lines.append(f'PATH length: {len(os.environ.get("PATH", ""))}')
    lines.append(f'env names ({len(os.environ)}): ' + ' '.join(sorted(os.environ)))
    return lines


def _windows_identity():
    """Session id and integrity level of this process (Windows only)."""
    import ctypes
    from ctypes import wintypes
    kernel32 = ctypes.WinDLL('kernel32', use_last_error=True)
    advapi32 = ctypes.WinDLL('advapi32', use_last_error=True)
    session = wintypes.DWORD()
    kernel32.ProcessIdToSessionId(os.getpid(), ctypes.byref(session))
    kernel32.GetCurrentProcess.restype = wintypes.HANDLE
    advapi32.OpenProcessToken.argtypes = [wintypes.HANDLE, wintypes.DWORD,
                                          ctypes.POINTER(wintypes.HANDLE)]
    token = wintypes.HANDLE()
    if not advapi32.OpenProcessToken(kernel32.GetCurrentProcess(), 0x8, ctypes.byref(token)):
        return f'session {session.value}, token not opened (error {ctypes.get_last_error()})'
    advapi32.GetTokenInformation.argtypes = [wintypes.HANDLE, ctypes.c_int, ctypes.c_void_p,
                                             wintypes.DWORD, ctypes.POINTER(wintypes.DWORD)]
    size = wintypes.DWORD()
    advapi32.GetTokenInformation(token, 25, None, 0, ctypes.byref(size))     # TokenIntegrityLevel
    buf = ctypes.create_string_buffer(size.value)
    if not advapi32.GetTokenInformation(token, 25, buf, size, ctypes.byref(size)):
        return f'session {session.value}, integrity level unknown'
    sid = ctypes.cast(buf, ctypes.POINTER(ctypes.c_void_p))[0]
    advapi32.GetSidSubAuthorityCount.argtypes = [ctypes.c_void_p]
    advapi32.GetSidSubAuthorityCount.restype = ctypes.POINTER(ctypes.c_ubyte)
    advapi32.GetSidSubAuthority.argtypes = [ctypes.c_void_p, wintypes.DWORD]
    advapi32.GetSidSubAuthority.restype = ctypes.POINTER(wintypes.DWORD)
    count = advapi32.GetSidSubAuthorityCount(sid)[0]
    rid = advapi32.GetSidSubAuthority(sid, count - 1)[0]
    names = {0x1000: 'low', 0x2000: 'medium', 0x3000: 'high', 0x4000: 'system'}
    return f'session {session.value}, integrity {names.get(rid & 0xF000, hex(rid))} ({rid:#x})'


def _identity():
    lines = [f'process: pid {os.getpid()}, cwd {os.getcwd()!r}, exe {sys.executable!r}']
    try:
        user = getpass.getuser()
    except Exception as e:
        user = f'unknown ({e!r})'
    lines.append(f'user: {user}')
    if sys.platform == 'win32':
        try:
            lines.append('windows: ' + _windows_identity())
        except Exception as e:
            lines.append(f'windows: identity not read ({e!r})')
    return lines


def _fonts():
    from fomantic_qt import fonts as fqt_fonts
    from PySide6.QtGui import QFontDatabase, QGuiApplication
    lines = []
    app = QGuiApplication.instance()
    lines.append(f'platform: {app.platformName() if app else "(no QGuiApplication)"}')
    try:
        from PySide6 import __version__ as pyside_version
        from PySide6.QtCore import qVersion
        lines.append(f'Qt {qVersion()}, PySide6 {pyside_version}')
    except Exception as e:
        lines.append(f'Qt version not read ({e!r})')
    lines.append(f'font families: {len(QFontDatabase.families())}')
    control = next((p for p in _CONTROL_FONTS if os.path.isfile(p)), None)
    if control is None:
        lines.append('control: no system TrueType file found')
    else:
        font_id = QFontDatabase.addApplicationFont(control)
        lines.append(f'control: {control}: addApplicationFont id {font_id}')
        if font_id >= 0:
            QFontDatabase.removeApplicationFont(font_id)
    for name in (*fqt_fonts.FONT_FILES, fqt_fonts.ITALIC_FILE):
        path = os.path.join(fqt_fonts.FONT_DIR, name)
        try:
            with open(path, 'rb') as f:
                data = f.read()
        except OSError as e:
            lines.append(f'{name}: not readable ({e!r})')
            continue
        by_path = QFontDatabase.addApplicationFont(path)
        by_data = QFontDatabase.addApplicationFontFromData(data)
        lines.append(f'{name}: {len(data)} bytes, addApplicationFont id {by_path}, '
                     f'from memory id {by_data}, magic {data[:4]!r}')
        # Not removed again: the same face may be the one the application font is using.
    return lines


def collect():
    """The lines described in the module docstring; never raises."""
    lines = []
    for part in (_identity, _environment, _fonts):
        try:
            lines.extend(part())
        except Exception as e:
            lines.append(f'{part.__name__}: failed ({e!r})')
    return lines


def cli_main(argv):
    """`WhisperNib.exe --font-diag <file>` (CI only): start Qt the way the program does, write
    `collect()` and the outcome of the application font to <file> (the windowed exe has no
    stdout), exit 0. The normal-start side of the comparison with the log of a relaunch."""
    from PySide6.QtWidgets import QApplication
    path = argv[argv.index('--font-diag') + 1]
    app = QApplication.instance() or QApplication(sys.argv)
    from whisperwriter.ui import theme
    lines = [f'font-diag: argv {app.arguments()!r}']
    lines.extend(collect())
    family = theme.latin_family(log=lines.append)
    lines.append(f'latin_family: {family!r}')
    with open(path, 'w', encoding='utf-8') as f:
        f.write('\n'.join(lines) + '\n')
    return 0
