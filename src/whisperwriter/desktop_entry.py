# Copyright 2026 Iblis Lin <iblis@apache.org>
# SPDX-License-Identifier: Apache-2.0
"""
The program's own .desktop file in the user's applications folder (#49 step 8,
docs/wayland-design.md section 9), named after its application id. A Wayland desktop gives a hotkey
only to a program it knows by the name of such a file.

Written only when the user presses "Set up" for the hotkey. A file of that name that somebody else
put there (the user, a package) is used as it is and never changed; ours carries MARK. At a start
ours is brought up to date, because the .AppImage may have been moved.
"""
import os
import shutil
import sys

from whisperwriter import app_paths
from whisperwriter.wayland.portal import APP_ID

FILE_NAME = APP_ID + '.desktop'
# what development builds before 0.4.0 wrote; removed (when it is ours) as the new one is written
OLD_FILE_NAME = 'whispernib.desktop'
# WM_CLASS of the frozen program's windows, by which a desktop finds the icon of a window. A source
# install has the name of a Python file there, which says nothing.
WM_CLASS = 'WhisperNib'
MARK = 'X-WhisperNib-Written=true'
ICON_NAME = 'whispernib.png'


def program_file(executable=None, environ=None, frozen=None):
    """What starts this program again: the .AppImage file, or bin/whispernib of the source tree.
    None when neither is there (an AppImage that was unpacked by hand, or deleted)."""
    if app_paths.is_frozen(frozen):
        from whisperwriter import appimage
        return appimage.current_file(executable or sys.executable,
                                     os.environ if environ is None else environ)
    path = os.path.join(app_paths.bundle_dir(frozen), 'bin', 'whispernib')
    return path if os.path.isfile(path) else None


def _data_folders(environ):
    home = environ.get('XDG_DATA_HOME') or os.path.join(environ.get('HOME') or '/', '.local', 'share')
    shared = environ.get('XDG_DATA_DIRS') or '/usr/local/share:/usr/share'
    return [home] + [folder for folder in shared.split(':') if folder]


def own_path(environ=None):
    environ = os.environ if environ is None else environ
    return os.path.join(_data_folders(environ)[0], 'applications', FILE_NAME)


def quoted(argument):
    """One argument of `Exec`, as the Desktop Entry Specification quotes it; `%` starts a field
    code there, and a backslash is escaped once more for the value itself."""
    for character in '\\"`$':
        argument = argument.replace(character, '\\' + character)
    return '"' + argument.replace('\\', '\\\\').replace('%', '%%') + '"'


def text(program, icon=None, frozen=None):
    """The file. No line break of `program` can end a line early: such a path is refused."""
    if '\n' in program or '\r' in program:
        raise ValueError('the path of the program contains a line break')
    lines = ['[Desktop Entry]', 'Type=Application', 'Name=WhisperNib',
             'Comment=Speech-to-text dictation', f'Exec={quoted(program)}', 'Terminal=false',
             'StartupNotify=false', 'Categories=Utility;Accessibility;', MARK]
    if app_paths.is_frozen(frozen):
        lines.insert(-1, f'StartupWMClass={WM_CLASS}')
    if icon:
        lines.insert(5, 'Icon=' + icon.replace('\\', '\\\\'))
    return '\n'.join(lines) + '\n'


def _read(path):
    try:
        with open(path, encoding='utf-8') as file:
            return file.read()
    except (OSError, UnicodeDecodeError):
        return None


def _is_ours(content):
    return content is not None and MARK in content.splitlines()


def _icon(environ):
    """A copy in the data folder: the bundle's own file is gone when the AppImage ends."""
    source = os.path.join(app_paths.bundle_dir(), 'assets', 'whispernib-logo.png')
    target = os.path.join(app_paths.user_data_dir(environ), ICON_NAME)
    try:
        if not os.path.isfile(target):
            os.makedirs(os.path.dirname(target), exist_ok=True)
            shutil.copyfile(source, target)
    except OSError:
        return None
    return target


def _write(path, content):
    if _read(path) == content:
        return
    os.makedirs(os.path.dirname(path), exist_ok=True)
    temporary = f'{path}.{os.getpid()}.tmp'
    with open(temporary, 'w', encoding='utf-8') as file:
        file.write(content)
    os.replace(temporary, path)


def install(environ=None, program=None):
    """Make sure the desktop can know the program. True when a file was newly written; False when
    there was one, whoever wrote it. OSError / ValueError when it cannot be written."""
    environ = os.environ if environ is None else environ
    for folder in _data_folders(environ):
        if _read(os.path.join(folder, 'applications', FILE_NAME)) is not None:
            refresh(environ, program)
            return False
    program = program or program_file(environ=environ)
    if program is None:
        raise ValueError('there is no file that starts this program')
    path = own_path(environ)
    _write(path, text(program, _icon(environ)))
    old = os.path.join(os.path.dirname(path), OLD_FILE_NAME)
    if _is_ours(_read(old)):
        try:
            os.remove(old)
        except OSError:
            pass                        # a second menu entry, nothing worse
    return True


def refresh(environ=None, program=None):
    """Our file, if it is there, names the program where it is now."""
    environ = os.environ if environ is None else environ
    path = own_path(environ)
    program = program or program_file(environ=environ)
    if program is None or not _is_ours(_read(path)):
        return
    _write(path, text(program, _icon(environ)))
