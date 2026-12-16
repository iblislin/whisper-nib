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


class RunningFile:
    """
    The .AppImage file this process runs from, held open since the start. The kernel keeps the
    path of an open file up to date when the file is renamed or moved on its filesystem, so
    path() answers for a file the user tidied away while the program ran; it is None for one
    that was deleted, replaced by another file, or moved to another disk.
    """

    def __init__(self, path):
        self.started_as = os.path.realpath(path)        # a link stays a link to the new version
        self._fd = os.open(self.started_as, os.O_RDONLY | os.O_CLOEXEC)

    def path(self):
        for candidate in (self._link(), self.started_as):
            try:
                if candidate and os.path.samestat(os.stat(candidate), os.fstat(self._fd)):
                    return candidate
            except OSError:
                pass
        return None

    def _link(self):
        try:
            return os.readlink(f'/proc/self/fd/{self._fd}')
        except OSError:
            return None

    def close(self):
        os.close(self._fd)


_running = None


def remember_running_file(executable, environ):
    """Called once, at the start of the frozen program."""
    global _running
    image = appimage_file(executable, environ)
    try:
        _running = RunningFile(image) if image else None
    except OSError as error:
        print(f'AppImage: cannot open {image}: {error}')
        _running = None
    return _running


def running_file():
    """The RunningFile, or None: not an AppImage, or an unpacked one (squashfs-root/AppRun)."""
    return _running


def current_file(executable, environ):
    """Where the .AppImage file of this process is now, or None."""
    return appimage_file(executable, environ) if _running is None else _running.path()


def is_extracted(environ):
    """Whether the runtime unpacked the image instead of mounting it."""
    return os.path.basename((environ.get(APPDIR_ENV) or '').rstrip('/')).startswith(EXTRACTED_PREFIX)


def restart_command(executable, args, environ):
    """
    (program, args, working folder, variables to set) that start this program again after it has
    exited. From an AppImage that is the .AppImage file: the executable is on a mount that goes
    away with this process. A run that was unpacked because the host cannot mount it is unpacked
    again. The working folder is never the bundle, or the new process would keep the old mount busy.
    """
    home = environ.get('HOME') or '/'
    image = current_file(executable, environ)
    if image is None:
        return executable, list(args), home, {}
    return image, list(args), home, ({EXTRACT_ENV: '1'} if is_extracted(environ) else {})


def environment_for_a_new_start(environ):
    """A copy of `environ` to start an .AppImage file with: nothing in it names this one's mount."""
    appdir = environ.get(APPDIR_ENV)
    env = {k: v for k, v in environ.items() if k not in (APPIMAGE_ENV, APPDIR_ENV)}
    if appdir:
        env['PATH'] = os.pathsep.join(p for p in env.get('PATH', os.defpath).split(os.pathsep)
                                      if not _inside(p or '.', appdir))
    if is_extracted(environ):
        env[EXTRACT_ENV] = '1'
    return env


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
