# Copyright 2026 Iblis Lin <iblis@apache.org>
# SPDX-License-Identifier: Apache-2.0
"""
One WhisperWriter per user: an atomic lock decides who is primary, the correction socket wakes it.

Design, prior art and the platform behaviour relied on: docs/single-instance-design.md.

- The lock is only ever TRIED, never waited on. Linux: `flock(LOCK_EX | LOCK_NB)` on a per-user
  file, which the kernel drops when the holder dies for any reason, so there is no PID to compare
  and no stale-lock heuristic. Windows: a `Local\\` named mutex, created-or-opened in one call
  (`ERROR_ALREADY_EXISTS`), destroyed by the kernel when its last handle closes.
- A launch that loses the lock connects to the primary's correction socket, sends `show` and
  waits for `ok`. It retries both the lock and the connection until WAKE_TIMEOUT_S: the
  primary may still be starting, or (restart, update) still exiting. It holds nothing while it
  retries, and the primary never waits on it, so there is no circular wait.
- Three outcomes, never a silent one: PRIMARY (go on starting), WOKE (exit 0) and
  NOT_RESPONDING (tell the user; the other process is never killed).

No Qt import at module level: the lock needs none, and a Qt application object is created
only once a socket is actually needed (`ensure_app`). main.py claims before its own heavy imports
(`claim_at_entry`, #57), so the wake path loads QtCore and QtNetwork only, never QtWidgets.
"""
import os
import sys
import time

from whisperwriter.correction_ipc import ipc_name

PRIMARY = 'primary'
WOKE = 'woke'
NOT_RESPONDING = 'not_responding'
# Another WhisperWriter holds the lock, but this user has no local socket to wake it with
# (its path is too long for Qt and /run/user/<uid> is not usable): told so, never PRIMARY,
# which would make a second instance (round 5, code review).
CANNOT_WAKE = 'cannot_wake'
# #33: this is the AppImage and the WhisperNib that runs is a source install's. The lock is shared
# on purpose (two programs on one hotkey type everything twice), but their settings and recordings
# are not, so bringing the other one's window up would pass it off as this one's.
OTHER_INSTALL = 'other_install'

# How long a launch that lost the lock keeps trying. Chromium's ProcessSingleton waits 20 s for
# its ACK; it must also cover the primary's own startup (model load before its event loop runs).
WAKE_TIMEOUT_S = 20.0
RETRY_INTERVAL_S = 0.2
CONNECT_WAIT_MS = 200
ACK_WAIT_MS = 200

# The request on the correction socket (main.on_ipc_ready) and the primary's answer.
SHOW_REQUEST = 'show'
SHOW_ACK = b'ok\n'

# The exit status of a launch that found a primary it could not wake (NOT_RESPONDING or
# CANNOT_WAKE); the systemd unit does not restart on it.
EXIT_NOT_RESPONDING = 3

ERROR_ACCESS_DENIED = 5
ERROR_ALREADY_EXISTS = 183

LOCK_SUFFIX = '.lock'


def instance_name(environ=None, platform=None):
    """The correction socket's name; the Windows mutex is named after it."""
    return ipc_name(environ=environ, platform=platform)


def lock_path(environ=None):
    """The POSIX lock file: a function of the uid and the host (correction_ipc.posix_paths),
    <passwd home>/.config/WhisperWriter/whisperwriter-<uid>-<host tag>.lock. Under the test
    override (an absolute socket path) the lock sits beside that socket. Raises OSError when
    the uid has no home at all; claim() then runs without the guard."""
    from whisperwriter import correction_ipc
    environ = os.environ if environ is None else environ
    override = environ.get(correction_ipc.IPC_NAME_ENV)
    if override and os.path.isabs(override):
        return override + LOCK_SUFFIX
    if override:
        home = correction_ipc._passwd_home(os.getuid())
        if home is not None:
            return os.path.join(home, correction_ipc.APP_DIR, override + LOCK_SUFFIX)
    else:
        paths = correction_ipc.default_posix_paths()
        if paths is not None:
            return paths[1]
    raise OSError('no home directory for the single-instance lock')


def mutex_name(name=None):
    """`Local\\<name>`: the session namespace (one per logon session), and the name carries the
    token's user name, so it is per user and per session; no backslash may follow the prefix."""
    return 'Local\\' + (name or instance_name()).replace('\\', '_')


class PosixLock:
    """flock on a per-user file. The file is never deleted (unlink + recreate lets two
    processes each lock a different inode of one path)."""

    def __init__(self, path):
        self.path = path
        self.fd = None

    def try_acquire(self):
        """True when this process now holds the lock; False when another process holds it.
        Any other failure raises OSError."""
        import fcntl
        if self.fd is not None:
            return True
        os.makedirs(os.path.dirname(self.path), mode=0o700, exist_ok=True)
        # Python fds are not inheritable (PEP 446): no child can keep the lock alive.
        fd = os.open(self.path, os.O_RDWR | os.O_CREAT, 0o600)
        try:
            fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            os.close(fd)
            return False
        except BaseException:
            os.close(fd)
            raise
        self.fd = fd
        try:
            # For a person looking at the file; nothing reads it to decide anything.
            os.ftruncate(fd, 0)
            os.write(fd, f'{os.getpid()}\n'.encode('ascii'))
        except OSError:
            pass
        return True

    def release(self):
        fd, self.fd = self.fd, None
        if fd is not None:
            os.close(fd)        # closing the only fd of the open file drops the flock


class WindowsMutex:
    """A named mutex used for its existence only: never owned, never waited on."""

    def __init__(self, name, kernel32=None):
        self.name = name
        self.handle = None
        self._k = kernel32

    def _kernel32(self):
        if self._k is None:
            import ctypes
            k = ctypes.WinDLL('kernel32', use_last_error=True)
            k.CreateMutexW.restype = ctypes.c_void_p
            k.CreateMutexW.argtypes = [ctypes.c_void_p, ctypes.c_int, ctypes.c_wchar_p]
            k.CloseHandle.restype = ctypes.c_int
            k.CloseHandle.argtypes = [ctypes.c_void_p]
            k.get_last_error = ctypes.get_last_error
            self._k = k
        return self._k

    def try_acquire(self):
        if self.handle is not None:
            return True
        k = self._kernel32()
        # NULL attributes: the handle is not inheritable. bInitialOwner FALSE: no ownership.
        handle = k.CreateMutexW(None, False, self.name)
        error = k.get_last_error()
        if not handle:
            if error == ERROR_ACCESS_DENIED:
                return False            # it exists and is not ours to open: someone holds it
            raise OSError(error, f'CreateMutexW({self.name}) failed')
        if error == ERROR_ALREADY_EXISTS:
            # Close at once: a loser's own handle would keep the object alive after the primary
            # exits, and every retry of a hand-over would then see ALREADY_EXISTS.
            k.CloseHandle(handle)
            return False
        self.handle = handle
        return True

    def release(self):
        handle, self.handle = self.handle, None
        if handle is not None:
            self._kernel32().CloseHandle(handle)


def make_lock(platform=None, environ=None, kernel32=None):
    platform = sys.platform if platform is None else platform
    if platform == 'win32':
        return WindowsMutex(mutex_name(instance_name(environ, platform)), kernel32=kernel32)
    return PosixLock(lock_path(environ))


# The QCoreApplication _ensure_qt_app made, if it made one; claim() shuts it down again.
_core_app = None


def _load_msvc_runtime_before_qt():
    """Windows, a source install: the system's MSVC runtime must be loaded before Qt brings its
    own, older copy, or loading a CTranslate2 model crashes (the same import as at the top of
    main.py). The claim now runs before that import, so a launch that waits and then becomes
    the primary (a restart's hand-over) would otherwise load Qt first. The MSI excludes
    ctranslate2, so there the import fails at once and costs nothing."""
    if sys.platform == 'win32':
        try:
            import ctranslate2  # noqa: F401
        except ImportError:
            pass


def _ensure_qt_app():
    """The application object Qt's sockets want, from QtCore alone (#57): the wake path must
    not load QtWidgets. A QCoreApplication cannot become the QApplication the program needs
    later, so claim() shuts down the one made here before it returns (_drop_core_app)."""
    global _core_app
    _load_msvc_runtime_before_qt()
    from PySide6.QtCore import QCoreApplication
    app = QCoreApplication.instance()
    if app is None:
        app = _core_app = QCoreApplication(sys.argv)
    return app


def _drop_core_app():
    """Shut down the QCoreApplication _ensure_qt_app made, so that WhisperWriterApp (PRIMARY)
    or the not-responding dialog can create the QApplication; one made by anyone else is left
    alone."""
    global _core_app
    app, _core_app = _core_app, None
    if app is not None:
        app.shutdown()


def allow_foreground():
    """Windows: hand this launch's right to take the foreground on to the primary (ASFW_ANY),
    or its window only flashes in the taskbar; the same call as bin/whisper-correct."""
    if sys.platform == 'win32':
        import ctypes
        ctypes.windll.user32.AllowSetForegroundWindow(-1)


class Waker:
    """Ask the primary to come to the front; one connection, kept while it is open."""

    def __init__(self, name=None, ensure_app=_ensure_qt_app, allow_foreground=allow_foreground):
        self.name = name or instance_name()
        self.ensure_app = ensure_app
        self.allow_foreground = allow_foreground
        self.allowed = False
        self.sock = None
        self.buffer = b''

    def step(self):
        """One short attempt; True once the primary has answered."""
        if not self.allowed:
            self.allowed = True
            self.allow_foreground()
        if self.sock is None:
            # Before Qt is imported here: on Windows it loads the MSVC runtime first.
            self.ensure_app()
        from PySide6.QtNetwork import QLocalSocket
        if self.sock is None:
            sock = QLocalSocket()
            sock.connectToServer(self.name)
            if not sock.waitForConnected(CONNECT_WAIT_MS):
                sock.abort()
                return False
            self.sock, self.buffer = sock, b''
            sock.write(SHOW_REQUEST.encode('ascii') + b'\n')
            sock.waitForBytesWritten(CONNECT_WAIT_MS)
        sock = self.sock
        sock.waitForReadyRead(ACK_WAIT_MS)
        self.buffer += bytes(sock.readAll())
        if SHOW_ACK in self.buffer:
            return True
        if sock.state() == QLocalSocket.UnconnectedState:
            # The server went away (an old primary shutting down): start over, closing this
            # one rather than merely forgetting it.
            self.close()
        return False

    def close(self):
        sock, self.sock = self.sock, None
        if sock is not None:
            sock.abort()


def primary_executable(name):
    """
    The program listening on the socket `name` (Linux), or None when that cannot be told: no
    listener yet, another system. The kernel names the process (SO_PEERCRED), not the lock file or
    the other program, so it is right for every older version too. The connection says nothing;
    the primary drops it (main.IPC_CLIENT_DEADLINE_MS).
    """
    import socket
    import struct
    try:
        with socket.socket(socket.AF_UNIX) as sock:
            sock.settimeout(CONNECT_WAIT_MS / 1000)
            sock.connect(name)
            pid = struct.unpack('3i', sock.getsockopt(
                socket.SOL_SOCKET, socket.SO_PEERCRED, struct.calcsize('3i')))[0]
        return os.readlink(f'/proc/{pid}/exe')
    except (OSError, AttributeError, TypeError):
        return None


def is_other_install(name, executable_of=primary_executable):
    """For the AppImage: whether the running primary is some other kind of WhisperNib. Its own kind
    has the same program name, on another mount."""
    if not (getattr(sys, 'frozen', False) and sys.platform == 'linux'):
        return False
    other = executable_of(name)
    return other is not None and os.path.basename(other) != os.path.basename(sys.executable)


_held = None    # the lock this process holds as the primary


def held():
    return _held


def release():
    """Let go of the primary lock (cleanup before exit or restart); harmless when not held."""
    global _held
    lock, _held = _held, None
    if lock is not None:
        lock.release()


def claim(timeout_s=WAKE_TIMEOUT_S, lock=None, waker=None, clock=time.monotonic,
          sleep=time.sleep, log=print, ensure_app=_ensure_qt_app):
    """Become the primary, or wake the one that is.

    Returns PRIMARY, WOKE, NOT_RESPONDING, CANNOT_WAKE or OTHER_INSTALL. Fails open (PRIMARY, one log line) on
    any unexpected exception, in the lock or in the waking (design note §5.3)."""
    global _held
    deadline = clock() + timeout_s
    waker_made = waker
    try:
        # Fail open (design note §5.3): a guard that stops WhisperWriter from starting at all
        # is worse than the bug it fixes. Any exception counts, not only OSError: building the
        # lock path can raise KeyError from pwd, for example (round 3, review B2).
        try:
            lock = lock or make_lock()
        except Exception as e:  # noqa: BLE001
            log(f'Single instance: cannot build the lock ({e!r}); the guard is off for this run.')
            return PRIMARY
        while True:
            try:
                if lock.try_acquire():
                    _held = lock
                    return PRIMARY
            except Exception as e:  # noqa: BLE001
                log(f'Single instance: cannot take the lock ({e!r}); the guard is off for this run.')
                return PRIMARY
            if clock() >= deadline:
                log(f'Single instance: another WhisperNib holds the lock but is not responding '
                    f'(no answer within {timeout_s:g} s).')
                return NOT_RESPONDING
            try:
                if waker is None:
                    name = instance_name()
                    if name is None:
                        log('Single instance: another WhisperNib holds the lock, but it cannot '
                            'be woken: this user has no local socket.')
                        return CANNOT_WAKE
                    # asked before every new connection: there may be no listener yet
                    if getattr(waker_made, 'sock', None) is None and is_other_install(name):
                        log('Single instance: the WhisperNib of a source install is running.')
                        return OTHER_INSTALL
                    waker_made = waker_made or Waker(name, ensure_app=ensure_app)
                woke = waker_made.step()
            except Exception as e:  # noqa: BLE001 -- the same fail-open rule as the lock
                log(f'Single instance: cannot reach the running WhisperNib ({e!r}); the guard '
                    'is off for this run.')
                return PRIMARY
            if woke:
                log('Single instance: WhisperNib is already running; it was brought to the front.')
                return WOKE
            sleep(RETRY_INTERVAL_S)
    finally:
        if waker_made is not None:
            waker_made.close()
        # After the socket is gone; whatever the outcome, the application object the rest of
        # the program needs is a QApplication (design note §6.1).
        _drop_core_app()


# The launches that never take part in the guard (design note §6.2, §6.3): the headless CI
# modes, and a --replay run, a guest next to the real app (debug_trace.REPLAY_FLAG).
HEADLESS_FLAGS = ('--selftest', '--update-check', '--update-from-file')
GUEST_FLAG = '--replay'


def guarded(argv):
    """Whether a launch with this argument list (sys.argv[1:]) claims the lock."""
    if any(flag in argv for flag in HEADLESS_FLAGS):
        return False
    return not any(item == GUEST_FLAG or item.startswith(GUEST_FLAG + '=') for item in argv)


def claim_at_entry(argv, claim_fn=None):
    """The claim as the first thing src/whisperwriter/main.py does, before its heavy imports (#57): None for
    a launch outside the guard, else claim()'s outcome. Imports nothing beyond this module,
    correction_ipc and, only while it waits for a primary, QtCore and QtNetwork."""
    if not guarded(argv):
        return None
    return (claim_fn or claim)()
