# Copyright 2026 Iblis Lin <iblis@apache.org>
# SPDX-License-Identifier: Apache-2.0
"""
The facts the running app, a second launch and `bin/whisper-correct` must agree on: where the
local socket is, and (single_instance.py) where the single-instance lock is.

Kept in a module of its own, with no Qt import, so the tiny client script can read it
without loading the application. Two copies of this expression in two files would
drift the first time one of them is edited.

Both are a function of the user and the host alone (0.2.1, docs/single-instance-design.md §5):
on Linux the uid, its passwd home directory and the host name, never $HOME, $XDG_RUNTIME_DIR or
$TMPDIR. A launch with a different environment (sudo -u, env -i, a session without
pam_systemd) must still find the same lock and the same socket, or it becomes a second
primary. The host is in the name because an NFS home is shared and a Unix socket is not. A
socket NAME would be resolved by Qt under QDir::tempPath(), i.e. $TMPDIR, so the socket is an
absolute path. On Windows the pipe namespace does not depend on the environment, and the user
("DOMAIN\\user") comes from the process token. Nothing here raises: a uid without a passwd
entry falls back, with a printed line (round 3).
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


# Test-only seams for what a test cannot change in a child process: the passwd home and the
# host name. Never set in production; they replace the values default_posix_paths() derives,
# so a process test still goes through that derivation (round 3, review I3).
TEST_PASSWD_HOME_ENV = 'WHISPERWRITER_TEST_PASSWD_HOME'
TEST_HOSTNAME_ENV = 'WHISPERWRITER_TEST_HOSTNAME'

NAME_SAM_COMPATIBLE = 2     # EXTENDED_NAME_FORMAT: "DOMAIN\user"


def _note(message):
    """One diagnostic line; this module has no logger and its client has no window."""
    print(message, file=sys.stderr)


def windows_user(secur32=None, advapi32=None):
    """The user of this process's token, with its domain ("DOMAIN\\user", GetUserNameExW), so a
    local bob and CORP\\bob in one session stay apart; then GetUserNameW; then USERNAME."""
    import ctypes
    size = ctypes.c_uint32(257)
    buffer = ctypes.create_unicode_buffer(size.value)
    try:
        secur32 = secur32 or ctypes.windll.secur32
        if secur32.GetUserNameExW(NAME_SAM_COMPATIBLE, buffer, ctypes.byref(size)):
            return buffer.value
    except (AttributeError, OSError):
        pass
    size.value = 257
    try:
        advapi32 = advapi32 or ctypes.windll.advapi32
        if advapi32.GetUserNameW(buffer, ctypes.byref(size)):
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


def host_tag(host):
    """`host` as a file-name part: letters, digits, '.', '_' and '-' only."""
    import re
    return re.sub(r'[^A-Za-z0-9._-]', '_', host or '') or 'localhost'


def posix_paths(uid, home, host, run_dir_ok=run_dir_usable):
    """(socket, lock) for `uid` on `host`, whose passwd home is `home`.

    Both are <home>/.config/WhisperWriter/whisperwriter-<uid>-<host>.{sock,lock}. The host is
    in the name because a home directory may be shared (NFS) while a Unix socket only reaches
    processes on its own host (round 3, review I2). When the socket path is longer than Qt
    accepts, the host part becomes a hash, the same for lock and socket; if it is still too
    long the socket moves to /run/user/<uid> when that directory is ours and private, and the
    last resort is a bare name (Qt's temp dir, which depends on $TMPDIR). The lock never
    leaves the home directory."""
    import hashlib

    def build(tag):
        base = os.path.join(home, APP_DIR, f'whisperwriter-{uid}-{tag}')
        return base + '.sock', base + '.lock'

    tag = host_tag(host)
    sock, lock = build(tag)
    if len(sock.encode()) > MAX_SOCKET_PATH:
        hashed = 'h' + hashlib.sha1(tag.encode()).hexdigest()[:12]
        if len(hashed) < len(tag):
            tag = hashed
            sock, lock = build(tag)
    if len(sock.encode()) > MAX_SOCKET_PATH:
        run = f'/run/user/{uid}'
        if run_dir_ok(run):
            sock = os.path.join(run, f'whisperwriter-{uid}-{tag}.sock')
        else:
            sock = f'whisperwriter-{uid}-{tag}'
    return sock, lock


def _passwd_home(uid):
    """The passwd home of `uid`, or None; never raises.

    A uid without a passwd entry (a container run with --user <uid>, a failed LDAP/SSSD
    lookup) has no home the uid alone can name: then, and only then, the process's own
    $HOME is used if it is absolute. Without that there is no home at all, and None means
    "no lock, no socket": never a predictable name in the shared temp dir, which another
    local user could create first, or point elsewhere with a symlink. Each fallback is
    reported. In the normal case nothing here reads the environment."""
    seam = os.environ.get(TEST_PASSWD_HOME_ENV)
    if seam:
        return seam
    try:
        import pwd
        return pwd.getpwuid(uid).pw_dir
    except (KeyError, ImportError, OSError) as error:
        home = os.path.expanduser('~')
        if os.path.isabs(home):
            _note(f'WhisperWriter: no passwd entry for uid {uid} ({error!r}); the '
                  f'single-instance lock and the local socket use {home} instead.')
            return home
        _note(f'WhisperWriter: no passwd entry for uid {uid} ({error!r}) and no home '
              'directory; running without the single-instance lock and the local socket.')
        return None


def _hostname():
    seam = os.environ.get(TEST_HOSTNAME_ENV)
    if seam:
        return seam
    import socket
    try:
        return socket.gethostname()
    except OSError:
        return 'localhost'


def default_posix_paths():
    """(socket, lock) for this process, or None when the uid has no home at all."""
    uid = os.getuid()
    home = _passwd_home(uid)
    if home is None:
        return None
    return posix_paths(uid, home, _hostname())


def ipc_name(environ=None, platform=None):
    """The local socket: an absolute per-user path (Linux) or a per-user pipe name (Windows).

    None on Linux when the uid has neither a passwd entry nor an absolute $HOME: there is then
    no safe place for the socket, and callers run without it."""
    environ = os.environ if environ is None else environ
    platform = sys.platform if platform is None else platform
    override = environ.get(IPC_NAME_ENV)
    if override:
        return override
    if platform == 'win32':
        # A pipe name may not contain a backslash; "DOMAIN\\user" becomes "DOMAIN_user".
        return f'whisperwriter-{windows_user()}'.replace('\\', '_')
    paths = default_posix_paths()
    return None if paths is None else paths[0]
