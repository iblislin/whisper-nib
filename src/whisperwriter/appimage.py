# Copyright 2026 Iblis Lin <iblis@apache.org>
# SPDX-License-Identifier: Apache-2.0
"""
What the frozen Linux build (the AppImage, #33, docs/linux-appimage.md) needs beyond app_paths.

Used only when the program is frozen AND runs on Linux; the Windows build and the source install
never import this module. Standard library only, and pure functions of their arguments, so the
rules are tested without an AppImage.

An AppImage is a file that mounts itself (FUSE) on a folder like /tmp/.mount_WhispXYZ for as
long as it runs, or, on a host that cannot mount it, unpacks itself to
/tmp/appimage_extracted_<hash> (--appimage-extract-and-run). Two things follow:

- a program started FROM the running one must not point into that folder when it is to outlive
  it: restart_command(); nor may it inherit what keeps the mount alive:
  close_files_in_children();
- the loader and Qt variables that make the bundle find its own libraries must not reach the
  host's programs (xdg-open, gsettings, the file manager), which would load the bundle's older
  or newer copies: clean_child_environment().
"""
import os

# Set by the AppImage runtime: the .AppImage file itself, and the folder it is mounted on.
APPIMAGE_ENV = 'APPIMAGE'
APPDIR_ENV = 'APPDIR'
# Read by the runtime: unpack and run instead of mounting (a host without FUSE).
EXTRACT_ENV = 'APPIMAGE_EXTRACT_AND_RUN'
EXTRACTED_PREFIX = 'appimage_extracted_'

# PyInstaller's bootloader prepends the bundle to LD_LIBRARY_PATH and keeps the caller's value here
LOADER_VARIABLES = ('LD_LIBRARY_PATH',)
ORIGINAL_SUFFIX = '_ORIG'
# set to folders of the bundle by PyInstaller's PySide6 hook; Qt finds both without them, since
# the bundle keeps the wheel's layout
BUNDLE_PATH_VARIABLES = ('QT_PLUGIN_PATH', 'QML2_IMPORT_PATH')


def _inside(path, folder):
    path, folder = os.path.abspath(path), os.path.abspath(folder)
    return path == folder or path.startswith(folder.rstrip(os.sep) + os.sep)


def appimage_file(executable, environ):
    """The .AppImage this process was started from, or None (an unpacked AppDir, or variables
    inherited from another AppImage, e.g. a terminal that is one: its APPDIR does not hold
    `executable`)."""
    image, appdir = environ.get(APPIMAGE_ENV), environ.get(APPDIR_ENV)
    if not image or not appdir or not _inside(executable, appdir):
        return None
    return image if os.path.isfile(image) else None


def restart_command(executable, args, environ):
    """
    (program, args, working folder, variables to set) that start this program again after it has
    exited. From an AppImage that is the .AppImage file: the executable is on a mount that goes
    away with this process. A run that was unpacked because the host cannot mount it is unpacked
    again. The working folder is never the bundle, or the new process would keep the old mount busy.
    """
    home = environ.get('HOME') or '/'
    image = appimage_file(executable, environ)
    if image is None:
        return executable, list(args), home, {}
    extracted = os.path.basename(environ[APPDIR_ENV].rstrip('/')).startswith(EXTRACTED_PREFIX)
    return image, list(args), home, ({EXTRACT_ENV: '1'} if extracted else {})


def close_files_in_children(folder='/proc/self/fd'):
    """
    Mark every open file above stderr close-on-exec. The AppImage runtime leaves two of its own
    open in the program: a pipe that keeps the image mounted until the last copy of it is closed,
    and the mount folder. A browser opened from the app, or the app restarting itself, would
    inherit them and keep the old mount and its process for as long as it runs (measured: one
    more mount per restart). subprocess closes them by itself, QProcess does not.
    """
    for name in os.listdir(folder):
        fd = int(name)
        if fd > 2:
            try:
                os.set_inheritable(fd, False)
            except OSError:     # the folder's own descriptor, closed when listdir returned
                pass


def clean_child_environment(bundle, environ):
    """
    Make `environ` (os.environ) safe to hand to programs of the host. This process is not
    affected: its loader read LD_LIBRARY_PATH when it started. whisper-server, ffmpeg and
    xdotool find their libraries through their own $ORIGIN run path.
    """
    for name in LOADER_VARIABLES:
        original = environ.pop(name + ORIGINAL_SUFFIX, None)
        if original:
            environ[name] = original
        else:
            entries = [p for p in environ.get(name, '').split(os.pathsep)
                       if p and not _inside(p, bundle)]
            if entries:
                environ[name] = os.pathsep.join(entries)
            else:
                environ.pop(name, None)
    for name in BUNDLE_PATH_VARIABLES:
        value = environ.get(name)
        if value is None:
            continue
        entries = [p for p in value.split(os.pathsep) if p and not _inside(p, bundle)]
        if entries:
            environ[name] = os.pathsep.join(entries)
        else:
            del environ[name]
