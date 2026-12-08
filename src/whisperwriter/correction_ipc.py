# Copyright 2026 Iblis Lin <iblis@apache.org>
# SPDX-License-Identifier: Apache-2.0
"""
The facts the running app, a second launch and `bin/whisper-correct` must agree on: where the
local socket is, and (single_instance.py) where the single-instance lock is.

Kept in a module of its own, with no Qt import, so the tiny client script can read it
without loading the application. Two copies of this expression in two files would
drift the first time one of them is edited.

Both are a function of the user and the host alone (0.2.1, docs/single-instance-design.md §5):
on Linux the uid, its passwd home directory and the host's identity (its machine-id, else its
name), never $HOME, $XDG_RUNTIME_DIR or $TMPDIR. A launch with a different environment (sudo -u, env -i, a session without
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
# host identity. Never set in production; they replace the values default_posix_paths()
# derives, so a process test still goes through that derivation (round 3, review I3).
TEST_PASSWD_HOME_ENV = 'WHISPERWRITER_TEST_PASSWD_HOME'
TEST_HOST_ID_ENV = 'WHISPERWRITER_TEST_HOST_ID'

# Where a host's identity is read, in order (round 4, n2): systemd's machine-id survives a
# rename of the host, unlike its name; then the D-Bus copy; then gethostname().
MACHINE_ID_FILES = ('/etc/machine-id', '/var/lib/dbus/machine-id')

NAME_SAM_COMPATIBLE = 2     # EXTENDED_NAME_FORMAT: "DOMAIN\user"


def _note(message):
    """One diagnostic line; this module has no logger and its client has no window."""
    print(message, file=sys.stderr)


# The derivations, once per process (round 5, code review): a fallback warning prints once,
# and the lock and the socket can never come from two different derivations in one run.
_cache = {}


def reset_cache():
    """Forget the memoized derivations (tests that change the environment or pwd)."""
    _cache.clear()


def windows_user(secur32=None, advapi32=None):
    """The user of this process's token, with its domain ("DOMAIN\\user", GetUserNameExW), so a
    local bob and CORP\\bob in one session stay apart; then GetUserNameW; then USERNAME.
    Asked once per process; passing the dlls (tests) bypasses the memo."""
    if secur32 is None and advapi32 is None:
        if 'windows_user' not in _cache:
            _cache['windows_user'] = _windows_user(None, None)
        return _cache['windows_user']
    return _windows_user(secur32, advapi32)


def _windows_user(secur32, advapi32):
    import ctypes
    size = ctypes.c_uint32(257)
    buffer = ctypes.create_unicode_buffer(size.value)
    try:
        if secur32 is None:
            secur32 = ctypes.windll.secur32
            # BOOLEAN (one byte), not BOOL: the default int restype would read garbage bytes.
            secur32.GetUserNameExW.restype = ctypes.c_ubyte
        # An empty name counts as a failure, whatever the call returned (round 4, n1).
        if secur32.GetUserNameExW(NAME_SAM_COMPATIBLE, buffer, ctypes.byref(size)) \
                and buffer.value:
            return buffer.value
    except (AttributeError, OSError):
        pass
    size.value = 257
    buffer.value = ''
    try:
        advapi32 = advapi32 or ctypes.windll.advapi32
        if advapi32.GetUserNameW(buffer, ctypes.byref(size)) and buffer.value:
            return buffer.value
    except (AttributeError, OSError):
        pass
    return os.environ.get('USERNAME') or 'user'


def run_dir_usable(path):
    """True for a directory owned by this uid and closed to everyone else (mode 0700)."""
    try:
        st = os.stat(path)
    except OSError:
        return False
    import stat
    return (stat.S_ISDIR(st.st_mode) and st.st_uid == os.getuid()
            and st.st_mode & 0o077 == 0)


def host_tag(host_id):
    """12 hex digits naming the host in file names: a salted hash of its identity.

    Fixed length, so the 106-byte socket rule depends on the home path only, and the
    machine-id itself (confidential per machine-id(5)) never appears in a file name."""
    import hashlib
    return hashlib.sha256(b'whisperwriter-host\0' + (host_id or '').encode()).hexdigest()[:12]


def posix_paths(uid, home, host_id, run_dir_ok=None):
    """(socket, lock) for `uid` on the host `host_id`, whose passwd home is `home`.

    Both are <home>/.config/WhisperWriter/whisperwriter-<uid>-<host tag>.{sock,lock}. The host
    is in the name because a home directory may be shared (NFS) while a Unix socket only
    reaches processes on its own host (round 3, review I2). When the socket path is longer
    than Qt accepts, the socket moves to /run/user/<uid> when that directory is ours and
    private; otherwise it is None, no socket (round 4, n4: never a bare name, which Qt would
    put in the shared temp dir). The lock never leaves the home directory."""
    run_dir_ok = run_dir_ok or run_dir_usable       # looked up now, so a test can patch it
    tag = host_tag(host_id)
    base = os.path.join(home, APP_DIR, f'whisperwriter-{uid}-{tag}')
    sock, lock = base + '.sock', base + '.lock'
    if len(sock.encode()) > MAX_SOCKET_PATH:
        run = f'/run/user/{uid}'
        sock = None
        if run_dir_ok(run):
            sock = os.path.join(run, f'whisperwriter-{uid}-{tag}.sock')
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


def host_id(files=MACHINE_ID_FILES):
    """This host's identity: the first readable, non-empty machine-id, else its name.

    A machine-id survives a rename of the host; gethostname() is the fallback where there is
    none. Never raises, and never reads the environment outside the test seam."""
    seam = os.environ.get(TEST_HOST_ID_ENV)
    if seam:
        return seam
    for path in files:
        try:
            with open(path, encoding='ascii', errors='replace') as handle:
                value = handle.read().strip()
        except OSError:
            continue
        if value and value != 'uninitialized':
            return 'machine-id:' + value
    import socket
    try:
        return 'hostname:' + socket.gethostname()
    except OSError:
        return 'hostname:localhost'


def default_posix_paths():
    """(socket, lock) for this process, or None when the uid has no home at all. The socket
    alone is None when its path is too long and /run/user/<uid> is not usable.

    Derived once per process; while a test seam is set it is derived afresh every time."""
    seamed = os.environ.get(TEST_PASSWD_HOME_ENV) or os.environ.get(TEST_HOST_ID_ENV)
    if not seamed and 'posix_paths' in _cache:
        return _cache['posix_paths']
    uid = os.getuid()
    home = _passwd_home(uid)
    paths = None if home is None else posix_paths(uid, home, host_id())
    if not seamed:
        _cache['posix_paths'] = paths
    return paths


def ipc_name(environ=None, platform=None):
    """The local socket: an absolute per-user path (Linux) or a per-user pipe name (Windows).

    None on Linux when there is no safe place for the socket (no passwd entry and no absolute
    $HOME; or a path too long for Qt with no usable /run/user/<uid>): callers run without it."""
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


def legacy_ipc_name(environ=None, platform=None):
    """The socket name WhisperWriter before 0.2.1 listened on, exactly as its ipc_name() built it.

    A bare QLocalServer name (Qt resolves it under QDir::tempPath(), i.e. /tmp/whisperwriter-<uid>
    on Linux; a named pipe on Windows) built from the uid, or from %USERNAME% on Windows.

    It exists only for the upgrade window: after a source update a still-running older
    WhisperWriter keeps answering `bin/whisper-correct` on this name until it is restarted.
    The client tries it once when the new socket is not there; the app itself never listens
    on it. Remove this function, and the client's fallback, after 0.3.0.
    """
    environ = os.environ if environ is None else environ
    platform = sys.platform if platform is None else platform
    override = environ.get(IPC_NAME_ENV)
    if override:
        return override
    # Windows has no os.getuid; the user name served the same purpose there.
    user = environ.get('USERNAME', 'user') if platform == 'win32' else os.getuid()
    return f'whisperwriter-{user}'


def legacy_socket_path(temp_dir, environ=None, platform=None, getuid=None, lstat=None):
    """The absolute path of the pre-0.2.1 socket, only when it is safe to talk to; else None.

    The old name sits in the shared temp directory, where any local user could create it first
    and receive what the client sends (socket squatting). So the client connects only to a path
    that is a real socket (not a symlink) owned by this uid. `temp_dir` is QDir::tempPath() as
    the client's Qt resolves it, passed in because this module imports no Qt.

    None on Windows (a pipe name is global to the machine and cannot be checked for its owner;
    the updater already waits for the old process to exit), and while the name is overridden
    by WHISPERWRITER_IPC_NAME (a test instance has no legacy socket). Removable after 0.3.0
    with legacy_ipc_name().
    """
    environ = os.environ if environ is None else environ
    platform = sys.platform if platform is None else platform
    if platform == 'win32' or environ.get(IPC_NAME_ENV):
        return None
    import stat
    getuid = getuid or os.getuid
    lstat = lstat or os.lstat
    path = os.path.join(temp_dir, legacy_ipc_name(environ, platform))
    try:
        info = lstat(path)
    except OSError:
        return None
    if stat.S_ISLNK(info.st_mode) or not stat.S_ISSOCK(info.st_mode) \
            or info.st_uid != getuid():
        return None
    return path
