# Copyright 2026 Iblis Lin <iblis@apache.org>
# SPDX-License-Identifier: Apache-2.0
"""
The facts the running app, a second launch and `bin/whisper-correct` must agree on: where the
local socket is, and (single_instance.py) where the single-instance lock is.

Kept in a module of its own, with no Qt import, so the tiny client script can read it
without loading the application. Two copies of this expression in two files would
drift the first time one of them is edited.

Both are a function of the user alone (0.2.1, docs/single-instance-design.md §5): on Linux the
uid and its passwd home directory, never $HOME, $XDG_RUNTIME_DIR or $TMPDIR. A launch with a
different environment (sudo -u, env -i, a session without pam_systemd) must still find the same
lock and the same socket, or it becomes a second primary. A socket NAME would be resolved by Qt
under QDir::tempPath(), i.e. $TMPDIR, so the socket is an absolute path. On Windows the pipe
namespace does not depend on the environment, and the user name comes from the process token.
"""
import os
import sys

# Overridable so a test instance never collides with the real service. Not set in
# production. An absolute path puts the socket there and the lock beside it.
IPC_NAME_ENV = 'WHISPERWRITER_IPC_NAME'

# The longest socket path Qt's QLocalServer accepts on Linux (sun_path is 108 bytes):
# measured with PySide6 6.12.1, 106 bytes listen and 107 fail with "Name error".
MAX_SOCKET_PATH = 106

APP_DIR = os.path.join('.config', 'WhisperWriter')


def windows_user():
    """The user of this process's token (GetUserNameW), not the USERNAME variable."""
    try:
        import ctypes
        size = ctypes.c_uint32(257)
        buffer = ctypes.create_unicode_buffer(size.value)
        if ctypes.windll.advapi32.GetUserNameW(buffer, ctypes.byref(size)):
            return buffer.value
    except (AttributeError, OSError):
        pass
    return os.environ.get('USERNAME', 'user')


def run_dir_usable(path):
    """True for a directory owned by this uid and closed to everyone else (mode 0700)."""
    try:
        st = os.stat(path)
    except OSError:
        return False
    import stat
    return (stat.S_ISDIR(st.st_mode) and st.st_uid == os.getuid()
            and st.st_mode & 0o077 == 0)


def posix_paths(uid, home, run_dir_ok=run_dir_usable):
    """(socket, lock) for `uid` whose passwd home is `home`.

    Both live in <home>/.config/WhisperWriter. A socket path longer than Qt accepts moves to
    /run/user/<uid> when that directory is ours and private; with neither, the last resort
    is a bare name (Qt's temp dir, which depends on $TMPDIR). The lock never moves."""
    base = os.path.join(home, APP_DIR, f'whisperwriter-{uid}')
    lock = base + '.lock'
    sock = base + '.sock'
    if len(sock.encode()) > MAX_SOCKET_PATH:
        run = f'/run/user/{uid}'
        if run_dir_ok(run):
            sock = os.path.join(run, f'whisperwriter-{uid}.sock')
        else:
            sock = f'whisperwriter-{uid}'
    return sock, lock


def _passwd_home(uid):
    import pwd
    return pwd.getpwuid(uid).pw_dir


def default_posix_paths():
    uid = os.getuid()
    return posix_paths(uid, _passwd_home(uid))


def ipc_name(environ=None, platform=None):
    """The local socket: an absolute per-user path (Linux) or a per-user pipe name (Windows)."""
    environ = os.environ if environ is None else environ
    platform = sys.platform if platform is None else platform
    override = environ.get(IPC_NAME_ENV)
    if override:
        return override
    if platform == 'win32':
        return f'whisperwriter-{windows_user()}'
    return default_posix_paths()[0]
